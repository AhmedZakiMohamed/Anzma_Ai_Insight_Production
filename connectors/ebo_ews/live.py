"""Scheduled, read-only ``GetValues`` for one EBO instance. Adapter-side only; nothing here knows the runtime or Core.

This is the live read path behind the EBO sync job. It sends ONLY ``GetValues``, for ids that the approved Site Mapping lists, using the
verified request shape and the probe budgets (``ops_request``): requests of exactly five ids, and single-id requests for the remainder,
so no probe rule is changed. It returns what EBO answered and a count of everything that went wrong; it never repairs, defaults or
substitutes a value, a time or a quality. Turning readings into records (and dropping those without a source time or an explicit
quality rule) is the shared normalisation's job, not this module's.

A request-level failure is counted against the ids it carried (``failed``). A per-id error that EBO itself reports (for example an
id whose server it could not reach) is counted in ``id_errors``: that is EBO speaking, not our transport failing, and it says nothing
about whether a field device is online.
"""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from connectors.sdk import ConnectorFailure, ErrorCategory

from . import wire
from .client import AuthenticationFailed, EwsError, EwsSchemaMismatch, EwsTimeout, OperationNotAllowed
from .ops_request import VALUE_IDS, OpsRequest
from .readings import EwsReading

MAX_POINTS = 1000                       # per run; the mapping may not list more points than one run reads
MAX_CONSECUTIVE_FAILED_REQUESTS = 3     # then stop: a dead endpoint must not cost one full timeout per remaining request


@dataclass
class ValuesRead:
    requested: int
    readings: list[EwsReading] = field(default_factory=list)
    id_errors: Counter = field(default_factory=Counter)     # EBO-reported per-id error codes (TIMEOUT, INVALID_ID, ...)
    failed: Counter = field(default_factory=Counter)        # request-level reasons, counted per id
    requests: int = 0                                       # SOAP requests actually sent
    answered: int = 0                                       # requests that returned a parseable response


def plan_requests(ids: tuple[str, ...]) -> list[OpsRequest]:
    """Requests of exactly ``VALUE_IDS`` ids, then single-id requests for the remainder (the probe budget allows nothing else)."""
    full = len(ids) - len(ids) % VALUE_IDS
    requests = [OpsRequest("GetValues", ids=ids[i:i + VALUE_IDS]) for i in range(0, full, VALUE_IDS)]
    requests.extend(OpsRequest("GetValues", ids=(i,), single=True) for i in ids[full:])
    return requests


def _check_ids(ids: Iterable[str]) -> tuple[str, ...]:
    ids = tuple(ids)
    if not ids:
        raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, "no point ids to read", retryable=False)
    if len(ids) > MAX_POINTS:
        raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, f"at most {MAX_POINTS} points per read", retryable=False)
    if len(set(ids)) != len(ids) or any(not isinstance(i, str) or not i or len(i) > 1024 for i in ids):
        raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, "point ids must be unique, non-empty strings", retryable=False)
    return ids


def read_values(client: Any, ids: Iterable[str], *, request_delay: float = 0.0, sleep: Callable[[float], None] = time.sleep,
                cancelled: Callable[[], bool] = lambda: False) -> ValuesRead:
    ids = _check_ids(ids)
    read_raw = getattr(client, "read_raw", None)
    if read_raw is None:
        raise ConnectorFailure(ErrorCategory.UNSUPPORTED_CAPABILITY, "this EBO client cannot read values", retryable=False)
    out = ValuesRead(requested=len(ids))
    consecutive_failures = 0
    requests = plan_requests(ids)
    for n, request in enumerate(requests):
        remaining = sum(len(r.ids) for r in requests[n:])
        if cancelled():
            out.failed["not_attempted_cancelled"] += remaining
            break
        if consecutive_failures >= MAX_CONSECUTIVE_FAILED_REQUESTS:
            out.failed["not_attempted_endpoint_failing"] += remaining
            break
        if n and request_delay:
            sleep(request_delay)
        out.requests += 1
        reason = None
        try:
            parsed = wire.parse_values(read_raw(request))
        except AuthenticationFailed:
            raise ConnectorFailure(ErrorCategory.AUTHENTICATION, "EBO rejected the credentials") from None
        except (OperationNotAllowed, EwsSchemaMismatch):
            raise ConnectorFailure(ErrorCategory.UNSUPPORTED_CAPABILITY, "the EBO client is not enabled for GetValues",
                                   retryable=False) from None
        except EwsTimeout:
            reason = "request_timeout"
        except EwsError:
            reason = "transport_error"
        except wire.WireShapeError:
            reason = "response_shape"
        if reason is not None:
            out.failed[reason] += len(request.ids)
            consecutive_failures += 1
            continue
        consecutive_failures = 0
        out.answered += 1
        asked = set(request.ids)
        got = set()
        for reading in parsed.readings:
            if reading.id not in asked:
                out.failed["unrequested"] += 1            # EBO returned something we did not ask for: never used
            elif reading.id in got:
                out.failed["duplicate_id"] += 1           # the first answer for an id is kept
            else:
                got.add(reading.id)
                out.readings.append(reading)
        errored = set()
        for item_id, code in parsed.errors:
            if item_id in asked and item_id not in got and item_id not in errored:
                errored.add(item_id)
                out.id_errors[code] += 1
        missing = len(asked - got - errored)
        if missing:
            out.failed["not_returned"] += missing                 # a zero is never recorded: an empty tally means a clean read
    if out.requests and not out.answered:
        if out.failed["request_timeout"]:
            category, message = ErrorCategory.TIMEOUT, "EBO did not answer in time"
        elif out.failed["transport_error"]:
            category, message = ErrorCategory.CONNECTION, "EBO could not be reached or did not answer as expected"
        else:
            category, message = ErrorCategory.PROTOCOL, "EBO answered in a way the verified shape does not allow"
        raise ConnectorFailure(category, message)
    return out


def read_history(client: Any, request: OpsRequest, *, cancelled: Callable[[], bool] = lambda: False) -> Any:
    """ONE ``GetHistory`` request (one id, one-hour window: the probe budget, validated by the wire builder at send time). Returns the raw
    reply for the shared pipeline to verify and normalise, or None when the run was cancelled before the request was sent. A failure is
    classified, never counted: with a single request there is nothing partial to report."""
    read_raw = getattr(client, "read_raw", None)
    if read_raw is None:
        raise ConnectorFailure(ErrorCategory.UNSUPPORTED_CAPABILITY, "this EBO client cannot read history", retryable=False)
    if request.operation != "GetHistory":
        raise ConnectorFailure(ErrorCategory.UNCLASSIFIED, "only a GetHistory request is read here", retryable=False)
    if cancelled():
        return None
    try:
        return read_raw(request)
    except AuthenticationFailed:
        raise ConnectorFailure(ErrorCategory.AUTHENTICATION, "EBO rejected the credentials") from None
    except (OperationNotAllowed, EwsSchemaMismatch):
        raise ConnectorFailure(ErrorCategory.UNSUPPORTED_CAPABILITY, "the EBO client is not enabled for GetHistory", retryable=False) from None
    except EwsTimeout:
        raise ConnectorFailure(ErrorCategory.TIMEOUT, "EBO did not answer in time") from None
    except EwsError:
        raise ConnectorFailure(ErrorCategory.CONNECTION, "EBO could not be reached or did not answer as expected") from None

