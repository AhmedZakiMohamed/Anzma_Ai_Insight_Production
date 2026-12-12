"""``run_tool(name, args, auth_context)``: the single guarded way to execute a registered analytics tool (Task 4).

There is deliberately **no route** here. Chat (or any other caller) imports this function; nothing in this module is
reachable over HTTP, and the model never sees ``auth_context``.

Contract
--------
``run_tool`` ALWAYS returns an ``Envelope``. It never raises for bad input, an unknown tool, a denied building, a tool
failure or an evidence problem. The envelope is one of:

* a normal tool result whose rows all carry evidence references that were resolved against the stored facts of the
  authorized building (``COMPLETE`` / ``PARTIAL``; an empty result has no rows to cite, and says why in
  ``limitations``), or
* a refusal: ``CANNOT_COMPUTE`` with no rows and one limitation giving a stable ``code``, a message and details.

Guards, in order (the tool's own code is reached only after steps 1-6)
----------------------------------------------------------------------
1. ``name`` is a string and ``args`` a mapping (else ``INVALID_PARAMETER``).
2. ``auth_context`` is a trusted ``AuthContext`` (else ``BUILDING_NOT_AUTHORIZED``: with no context no building is
   authorized).
3. The tool exists and is building-scoped, i.e. it requires a ``building`` argument (else ``TOOL_UNAVAILABLE``).
4. ``building`` is a non-empty string (else ``INVALID_PARAMETER``).
5. The building authorization seam allows ``auth_context`` to read exactly that building code
   (else ``BUILDING_NOT_AUTHORIZED``). The comparison is exact, the same string the tool's SQL will use, so there is no
   gap between what was authorized and what is queried.
6. Evidence verification is available (else ``TOOL_UNAVAILABLE``); the call fails closed instead of running a tool
   whose answer could not be checked.
7. The registry validates the arguments and runs the tool. An exception inside the tool becomes ``TOOL_UNAVAILABLE``.
8. Result guard: every row of a ``COMPLETE`` / ``PARTIAL`` result must carry evidence (``EVIDENCE_MISSING``), the result
   must be scoped to the requested building, and each reference must exist, belong to that building and match the
   stored timestamp / type / value (``EVIDENCE_NOT_VERIFIED``), using the same validator as ``tool_answer_guard``.
   A failed result is replaced by a refusal: unverified rows are never returned.

Refusals deliberately reveal nothing about other buildings (no list of authorized codes, no hint whether a denied
building exists).
"""
from __future__ import annotations

import logging
import os
import traceback
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Callable, Collection, Mapping, Protocol

from app.boxes.analytics.impl.evidence.envelope_evidence import EvidenceCode, validate_envelope_evidence
from app.boxes.analytics.impl.tools.envelope import (Envelope, Limitation, LimitationCode, ResultStatus, canonical_json,
                                       cannot_compute, jsonable)
from app.boxes.analytics.impl.tools.registry import DEFAULT_REGISTRY, ToolRegistry
from app.boxes.analytics.impl.tools.spec import ToolSpec

BUILDING_ARGUMENT = "building"
MAX_ECHOED_PARAMETER_CHARS = 4000
MAX_TOOL_LABEL_CHARS = 100
logger = logging.getLogger("anzma.analytics.tools")


# ------------------------------------------------------------------------------------------ authorization seam
@dataclass(frozen=True)
class AuthContext:
    """Trusted, server-built description of who is calling and which buildings they may read.

    Build it from the authenticated session, never from model output or request arguments. Today the deployment has a
    single shared bearer token and no per-user ACL (KNOWN_ISSUES KI-005), so the honest caller is a deployment-level
    context listing the buildings that deployment serves; a per-user ACL later replaces how this object is filled
    (or the ``BuildingAuthorizer`` below) without touching ``run_tool`` or any tool.
    """
    subject: str                              # who is calling, for the audit log
    authorized_buildings: frozenset[str]      # exact building codes; empty = nothing is authorized

    def __post_init__(self):
        if not isinstance(self.subject, str) or not self.subject.strip():
            raise ValueError("AuthContext needs a non-empty subject")
        buildings = self.authorized_buildings
        if isinstance(buildings, (str, bytes)) or not isinstance(buildings, Collection):
            raise ValueError("authorized_buildings must be a collection of building codes, not a string")
        if not all(isinstance(code, str) and code.strip() for code in buildings):
            raise ValueError("authorized_buildings must contain non-empty strings")
        object.__setattr__(self, "authorized_buildings", frozenset(buildings))


class BuildingAuthorizer(Protocol):
    """The seam. Replace the default to plug in per-user / per-role building access."""
    def is_authorized(self, auth_context: AuthContext, building_code: str) -> bool: ...


class AllowListBuildingAuthorizer:
    """Default: the building must be listed, character for character, in ``auth_context.authorized_buildings``."""
    def is_authorized(self, auth_context: AuthContext, building_code: str) -> bool:
        return building_code in auth_context.authorized_buildings


DEFAULT_AUTHORIZER = AllowListBuildingAuthorizer()


# ------------------------------------------------------------------------------------------------- refusals
def _safe_parameters(args: Any) -> dict[str, Any]:
    """What a refusal may echo back: the caller's own arguments in JSON-safe form, size-capped."""
    if not isinstance(args, Mapping):
        return {}
    try:
        safe = jsonable(dict(args))
        if len(canonical_json(safe)) > MAX_ECHOED_PARAMETER_CHARS:
            return {"_omitted": "arguments are too large to echo"}
        return safe
    except (TypeError, ValueError, RecursionError):
        return {"_omitted": "arguments are not JSON-representable"}


def _refusal(name: Any, args: Any, spec: ToolSpec | None, code: LimitationCode, message: str,
             details: Mapping[str, Any] | None = None) -> Envelope:
    label = spec.name if spec is not None else (name[:MAX_TOOL_LABEL_CHARS] if isinstance(name, str) and name else "unknown")
    return cannot_compute(tool=label, query_version=spec.version if spec is not None else "0",
                          parameters=_safe_parameters(args),
                          limitation=Limitation(code, message, dict(details or {})))


def _audit(auth_context: Any, name: Any, args: Any, envelope: Envelope) -> None:
    subject = auth_context.subject if isinstance(auth_context, AuthContext) else "-"
    building = args.get(BUILDING_ARGUMENT) if isinstance(args, Mapping) else None
    logger.info("tool_call subject=%s tool=%s building=%s status=%s limitations=%s result_id=%s",
                subject, envelope.tool, building if isinstance(building, str) else "-", envelope.status.value,
                ",".join(lim.code for lim in envelope.limitations) or "-", envelope.result_id)


# --------------------------------------------------------------------------------------------- result guard
def _guard_result(envelope: Envelope, spec: ToolSpec, args: Mapping[str, Any], building: str,
                  auth_context: AuthContext, evidence_cursor_factory: Callable[[], AbstractContextManager] | None
                  ) -> Envelope | None:
    """None = the result may be returned; otherwise the refusal that replaces it."""
    if envelope.status not in (ResultStatus.COMPLETE, ResultStatus.PARTIAL) or not envelope.rows:
        return None                      # refusals/unsupported carry a reason; an empty result has nothing to cite
    without = sum(1 for row in envelope.rows if not row.evidence_refs)
    if without:
        return _refusal(spec.name, args, spec, LimitationCode.EVIDENCE_MISSING,
                        "The tool returned rows without evidence references, so the result is refused.",
                        {"rows_without_evidence": without, "rows": len(envelope.rows)})
    if envelope.parameters.get(BUILDING_ARGUMENT) != building:
        return _refusal(spec.name, args, spec, LimitationCode.EVIDENCE_NOT_VERIFIED,
                        "The result is not scoped to the requested building, so it is refused.",
                        {"issues": ["RESULT_BUILDING_MISMATCH"]})
    if evidence_cursor_factory is None:                       # only when the caller opted out explicitly
        return None
    try:
        with evidence_cursor_factory() as cur:
            check = validate_envelope_evidence(cur, envelope,
                                               authorized_building_codes=auth_context.authorized_buildings)
    except Exception as exc:                                  # driver/connection failure: fail closed
        logger.warning("evidence verification failed to run: %s", type(exc).__name__)
        return _refusal(spec.name, args, spec, LimitationCode.EVIDENCE_NOT_VERIFIED,
                        "Evidence references could not be checked against the stored facts, so the result is refused.",
                        {"issues": ["EVIDENCE_LOOKUP_FAILED"]})
    if check.ok:
        return None
    issues = sorted({issue.code for issue in check.blocking_issues})
    code = LimitationCode.EVIDENCE_MISSING if EvidenceCode.ROW_WITHOUT_EVIDENCE in issues else LimitationCode.EVIDENCE_NOT_VERIFIED
    return _refusal(spec.name, args, spec, code,
                    "The result's evidence did not verify against the stored facts, so it is refused.",
                    {"issues": issues})


# ------------------------------------------------------------------------------------------------- run_tool
def run_tool(name: str, args: Mapping[str, Any] | None, auth_context: AuthContext | None, *,
             registry: ToolRegistry | None = None, authorizer: BuildingAuthorizer | None = None,
             evidence_cursor_factory: Callable[[], AbstractContextManager] | None = None,
             allow_unverified_evidence: bool = False) -> Envelope:
    """Run one registered tool for ``auth_context`` and return an ``Envelope`` (see the module docstring).

    registry: defaults to ``DEFAULT_REGISTRY`` (filled by ``register_default_tools``).
    authorizer: defaults to the allow-list seam.
    evidence_cursor_factory: context manager yielding a dict-row cursor in a READ ONLY transaction, used to resolve
        evidence. Default: the production factory. ``allow_unverified_evidence=True`` skips only the database
        resolution (rows must still carry evidence); it exists for tests without a database, not for production.
    """
    try:
        envelope = _run_tool(name, args, auth_context, registry, authorizer, evidence_cursor_factory,
                             allow_unverified_evidence)
    except Exception as exc:                                  # last line of defence: the contract is "always an Envelope"
        logger.error("run_tool failed unexpectedly: %s", type(exc).__name__)  # no traceback: it can carry host/user/db
        logger.debug("run_tool failure at %s", failure_locations(exc))        # where only, so operators can find the line
        envelope = _refusal(name, args, None, LimitationCode.TOOL_UNAVAILABLE,
                            f"The tool call failed unexpectedly ({type(exc).__name__}); nothing was returned.")
    _audit(auth_context, name, args, envelope)
    return envelope


def failure_locations(exc: BaseException) -> str:
    """``file.py:line function`` for each frame, outermost first. Never the message, arguments, locals or source text
    (they can carry hosts, users or data)."""
    return " > ".join(f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in traceback.extract_tb(exc.__traceback__))


def _run_tool(name, args, auth_context, registry, authorizer, evidence_cursor_factory, allow_unverified_evidence):
    registry = DEFAULT_REGISTRY if registry is None else registry      # an empty registry is falsy: compare to None
    authorizer = DEFAULT_AUTHORIZER if authorizer is None else authorizer

    # 1. shape of the request
    if not isinstance(name, str) or not name.strip():
        return _refusal(name, args, None, LimitationCode.INVALID_PARAMETER, "A tool name is required.")
    if args is None:
        args = {}
    if not isinstance(args, Mapping):
        return _refusal(name, None, None, LimitationCode.INVALID_PARAMETER, "Tool arguments must be an object.")
    args = dict(args)

    # 2. caller identity
    if not isinstance(auth_context, AuthContext):
        return _refusal(name, args, None, LimitationCode.BUILDING_NOT_AUTHORIZED,
                        "No trusted authorization context was supplied, so no building is authorized.",
                        {"reason": "AUTH_CONTEXT_MISSING"})

    # 3. tool exists and is building-scoped
    spec = registry.get(name)
    if spec is None:
        return _refusal(name, args, None, LimitationCode.TOOL_UNAVAILABLE, "Unknown tool.")
    props = spec.parameters.get("properties", {})
    if BUILDING_ARGUMENT not in props or BUILDING_ARGUMENT not in spec.parameters.get("required", ()):
        return _refusal(name, args, spec, LimitationCode.TOOL_UNAVAILABLE,
                        "This tool is not building-scoped, so it cannot be run through the authorization guard.")

    # 4. the building argument
    building = args.get(BUILDING_ARGUMENT)
    if not isinstance(building, str) or not building:
        return _refusal(name, args, spec, LimitationCode.INVALID_PARAMETER,
                        "A building code is required (missing required argument: building).",
                        {"problems": ["missing required argument: building"]})

    # 5. building authorization seam (anything but an explicit True is a denial)
    try:
        allowed = authorizer.is_authorized(auth_context, building) is True
    except Exception:
        allowed = False
    if not allowed:
        return _refusal(name, args, spec, LimitationCode.BUILDING_NOT_AUTHORIZED,
                        f"Building {building!r} is not authorized for this caller.",
                        {"reason": "BUILDING_NOT_AUTHORIZED"})

    # 6. evidence verification must be available before anything runs
    if evidence_cursor_factory is None and not allow_unverified_evidence:
        try:
            from app.boxes.analytics.impl.readonly import default_readonly_cursor_factory
            evidence_cursor_factory = default_readonly_cursor_factory()
        except Exception:
            return _refusal(name, args, spec, LimitationCode.TOOL_UNAVAILABLE,
                            "Evidence verification is not available, so the tool was not run.")

    # 7. run (the registry validates arguments and returns CANNOT_COMPUTE for bad ones)
    try:
        result = registry.call(spec.name, args)
    except Exception as exc:
        logger.warning("tool %s failed: %s", spec.name, type(exc).__name__)
        return _refusal(name, args, spec, LimitationCode.TOOL_UNAVAILABLE,
                        f"The tool failed to run ({type(exc).__name__}); nothing was returned.")

    # 8. result guard
    refusal = _guard_result(result, spec, args, building, auth_context,
                            None if allow_unverified_evidence else evidence_cursor_factory)
    return refusal if refusal is not None else result
