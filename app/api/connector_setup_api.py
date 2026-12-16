"""Narrow, reference-only guided connection check for the G1 setup flow.

Core never runs the vendor probe: it forwards the request to the connector runner over HTTP
(docs/BLACK_BOX_ARCHITECTURE.md section 9). The bearer token is held in memory for this one call only.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from app.boxes.config.api import SYSTEM_CODES, config_box
from app.boxes.identity.api import IdentityAPI

log = logging.getLogger("anzma.connectors.setup")


class ConnectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connector_id: str = Field(min_length=1, max_length=80)
    endpoint_url: str = Field(min_length=8, max_length=512)
    bearer_token: SecretStr
    building_code: str | None = Field(default=None, min_length=1, max_length=64)
    system_code: str | None = Field(default=None, min_length=1, max_length=64)


MAX_REQUEST_BYTES = 8192
MAX_RUNNER_RESPONSE_BYTES = 65536
SECRET_HEADER = "X-Anzma-Runner-Secret"
_CAPABILITY_NAME = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")
_PACKAGED_MANIFEST = Path(__file__).resolve().parents[2] / "connectors" / "reference_rest" / "manifest.json"


def _manifest_declaration(path: Path) -> tuple[str, frozenset[str]]:
    """(connector id, capability names) the packaged connector's manifest declares.

    Core imports no connectors CODE (it calls the runner over HTTP), so the manifest is read as DATA. A manifest that is
    missing or malformed stops Core at import rather than silently showing an empty or invented capability list. The
    vocabulary check against the SDK lives in tests (tests/unit/test_sdk_vnext.py), where importing connectors is allowed.
    """
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        connector_id, caps = doc["id"], doc["capabilities"]
        ok = (isinstance(connector_id, str) and connector_id and isinstance(caps, list) and len(set(caps)) == len(caps)
              and all(isinstance(c, str) and _CAPABILITY_NAME.fullmatch(c) for c in caps))
    except (OSError, ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise RuntimeError("the packaged connector manifest is missing or invalid")
    return connector_id, frozenset(caps)


# The only capability names Core shows are the ones the packaged connector's manifest declares; anything else from the runner is
# dropped (was a hard-coded literal; tests/unit/test_connector_setup_runner_call.py still pins it to the manifest).
CONNECTOR_ID, KNOWN_CAPABILITIES = _manifest_declaration(_PACKAGED_MANIFEST)
# Runner 422 codes Core relays (the code only; the text is Core's own, never the runner's).
_RUNNER_422 = {
    "REQUEST_INVALID": "Provide a connector ID, approved endpoint origin, and bearer credential.",
    "CONNECTOR_UNAVAILABLE": "Only the synthetic reference connector is available in this setup preview.",
    "CREDENTIAL_INVALID": "The credential is empty, too long, or contains unsupported characters.",
    "ENDPOINT_INVALID": "Enter a valid HTTP(S) origin without a path or embedded credentials.",
    "ENDPOINT_NOT_APPROVED": "This endpoint is not approved by the system operator.",
    "HTTPS_REQUIRED": "The system operator has not approved HTTP for this endpoint.",
}


def _runner_unavailable() -> HTTPException:
    return HTTPException(503, detail={"code": "RUNNER_UNAVAILABLE", "message": "The connector service is not reachable."})


def _denied() -> HTTPException:
    # The middleware already wrote an access_granted audit row for this request; no clean audit helper exists for a
    # handler-level denial yet (G-133), so the denial is only logged.
    log.warning("test-connection denied by the building/system scope check")
    return HTTPException(403, detail={"code": "CONNECTOR_SCOPE_DENIED",
        "message": "Your role must be allowed to test connectors for the selected building and system."})


async def _check_scope(identity: IdentityAPI, request: Request, building_code: str | None, system_code: str | None) -> None:
    """Policy connectors.test scoped to building + system (rbac.py:157), from the authorization the middleware loaded.

    The middleware already refused users without connectors.test and narrowed ``scopes`` to the roles that grant it.
    Here the building code is resolved to an id through the Identity box and checked
    with ``Authorization.allows_scope``. Fails closed: no authorization, missing or unknown scope, DB error = no test.
    """
    principal = getattr(request.state, "principal", None)
    if principal is None:  # authentication switched off (local demo): same as before
        return
    authz = getattr(request.state, "authorization", None)
    if (principal.kind != "user" or authz is None or not authz.allows("connectors.test")
            or not building_code or not system_code):
        raise _denied()
    system = {"NETWORK": "NETWORKING", "ACCESS": "ACCESS_CONTROL"}.get(system_code.upper(), system_code.upper())
    if system not in SYSTEM_CODES:
        raise HTTPException(422, detail={"code": "SYSTEM_INVALID", "message": "Choose a supported system."})
    try:
        building_id = await asyncio.to_thread(identity.building_id, building_code)
    except Exception as exc:  # noqa: BLE001 - type name only
        log.warning("test-connection scope check unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, detail={"code": "AUTHZ_UNAVAILABLE",
            "message": "Authorization could not be verified. Try again shortly."}) from None
    if building_id is None:
        # An account that may test this system in any building is told the code is wrong; others see the generic 403 (no oracle).
        if authz.allows_scope(None, system):
            raise HTTPException(422, detail={"code": "BUILDING_UNKNOWN", "message": "Choose an existing building."})
        raise _denied()
    if not authz.allows_scope(building_id, system):
        raise _denied()


async def _ask_runner(payload: dict) -> dict:
    """POST the check to the runner and return a validated result; every failure becomes a sanitized HTTPException."""
    settings = config_box().connectors()
    if not settings.runner_url or not settings.runner_secret:
        log.error("connector runner is not configured (ANZMA_RUNNER_URL / ANZMA_RUNNER_SECRET)")
        raise _runner_unavailable()

    async def post() -> tuple[int, bytes]:
        async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=settings.runner_timeout_seconds,
                                     verify=settings.runner_ca_file or True) as client:
            async with client.stream("POST", f"{settings.runner_url}/v1/test-connection", json=payload,
                                     headers={SECRET_HEADER: settings.runner_secret}) as response:
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > MAX_RUNNER_RESPONSE_BYTES:
                        raise ValueError("runner response too large")
                return response.status_code, bytes(raw)

    try:  # hard overall deadline; the httpx timeout is per network operation
        status, raw = await asyncio.wait_for(post(), settings.runner_timeout_seconds)
    except Exception as exc:  # noqa: BLE001 - type name only: the text could carry the URL or the credential
        log.warning("connector runner call failed (%s)", type(exc).__name__)
        raise _runner_unavailable() from None
    try:
        data = httpx.Response(status, content=raw).json()
    except ValueError:
        data = None
    data = data if isinstance(data, dict) else {}
    detail = data.get("detail") if isinstance(data.get("detail"), dict) else {}
    code = detail.get("code")
    if status == 200:
        caps = data.get("capabilities")
        if data.get("connector_id") == CONNECTOR_ID and isinstance(data.get("ok"), bool) and isinstance(caps, list):
            # Only names from the fixed list survive: no runner text reaches the user.
            return {"ok": data["ok"], "capabilities": sorted({c for c in caps if isinstance(c, str)} & KNOWN_CAPABILITIES)}
    elif status == 422 and code in _RUNNER_422:
        raise HTTPException(422, detail={"code": code, "message": _RUNNER_422[code]})
    elif status == 503 and code == "RUNNER_BUSY":
        raise HTTPException(503, detail={"code": "RUNNER_BUSY", "message": "The connector service is busy; try again shortly."})
    elif status == 401:
        log.error("connector runner refused the service secret (check ANZMA_RUNNER_SECRET on both sides)")
    else:
        log.warning("connector runner answered HTTP %s", status)
    raise _runner_unavailable()


def _approved_origin(endpoint: str) -> str:
    try:
        parsed = urlsplit(endpoint)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                parsed.path not in {"", "/"} or parsed.query or parsed.fragment or
                parsed.netloc.endswith(":") or
                any(ord(ch) < 32 or ord(ch) == 127 for ch in endpoint)):
            raise ValueError
        port = parsed.port
        if port is not None and not 1 <= port <= 65535:
            raise ValueError
        host = parsed.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        origin = f"{parsed.scheme.lower()}://{host}"
        if port is not None and port != (443 if parsed.scheme == "https" else 80):
            origin += f":{port}"
    except ValueError:
        raise HTTPException(422, detail={"code": "ENDPOINT_INVALID",
                                          "message": "Enter a valid HTTP(S) origin without a path or embedded credentials."}) from None

    connectors = config_box().connectors()
    approved = connectors.allowed_origins
    if origin not in approved:
        raise HTTPException(422, detail={"code": "ENDPOINT_NOT_APPROVED",
                                          "message": "This endpoint is not approved by the system operator."})
    if parsed.scheme == "http" and origin not in connectors.allow_http_origins:
        raise HTTPException(422, detail={"code": "HTTPS_REQUIRED",
                                          "message": "The system operator has not approved HTTP for this endpoint."})
    return origin


def create_router(identity: IdentityAPI) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/connectors/test-connection", summary="Test an approved reference connector")
    async def test_connection(request: Request):
        payload = bytearray()
        async for chunk in request.stream():
            if len(payload) + len(chunk) > MAX_REQUEST_BYTES:
                raise HTTPException(413, detail={"code": "REQUEST_TOO_LARGE",
                                                  "message": "Connection-check request exceeds the size limit."})
            payload.extend(chunk)
        try:
            body = ConnectionRequest.model_validate_json(bytes(payload))
        except ValidationError:
            # Pydantic errors can contain submitted values; never return them for a
            # request that includes a credential.
            raise HTTPException(422, detail={"code": "REQUEST_INVALID",
                                              "message": "Provide a connector ID, approved endpoint origin, and bearer credential."}) from None
        if body.connector_id != "anzma.reference-rest":
            raise HTTPException(422, detail={"code": "CONNECTOR_UNAVAILABLE",
                                              "message": "Only the synthetic reference connector is available in this setup preview."})
        await _check_scope(identity, request, body.building_code, body.system_code)
        credential = body.bearer_token.get_secret_value()
        if not credential or len(credential) > 4096 or any(
                ord(char) < 32 or ord(char) == 127 for char in credential):
            raise HTTPException(422, detail={"code": "CREDENTIAL_INVALID",
                                              "message": "The credential is empty, too long, or contains unsupported characters."})
        origin = _approved_origin(body.endpoint_url)
        started = monotonic()
        checked_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        result = await _ask_runner({"connector_id": body.connector_id, "endpoint_url": origin, "bearer_token": credential})
        ok = result["ok"]
        # Core never relays runner or vendor text: fixed messages only.
        return {"connector_id": body.connector_id, "ok": ok, "checked_at": checked_at,
                "latency_ms": max(0, int((monotonic() - started) * 1000)),
                "capabilities": result["capabilities"],
                "error_code": None if ok else "CONNECTION_FAILED",
                "message": ("Connection check passed." if ok else
                            "The endpoint did not pass the reference history/read-access check.")}

    return router
