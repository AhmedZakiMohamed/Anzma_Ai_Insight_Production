"""Deterministic capture of the connectors' offline processing output (Universal Connector Platform, Phase 0).

``capture()`` drives the PUBLIC offline entry points of the EBO connector (``connectors.ebo_ews.pipeline``) and of the Reference
REST connector (``fetch_events`` over a loopback server, ``canonical_batch``, the checkpointed sync with a recording push)
using only existing synthetic fixtures. Nothing contacts EBO, a real vendor or Core. Volatile values (uuid4 batch ids, the wall
clock) are replaced with a checked placeholder; every other field is compared exactly.

``golden.json`` is the output of the pre-refactor code. ``tests/unit/test_connector_baseline.py`` re-captures and compares; a
difference means observable behaviour changed. Regenerate ONLY by deliberate decision: ``python -m tests.fixtures.connector_baseline.capture --write``.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

GOLDEN = Path(__file__).with_name("golden.json")
_UUID4 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_SENT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def _err(call: Callable[[], Any]) -> dict[str, str]:
    try:
        call()
    except Exception as exc:  # noqa: BLE001 - the type and the message are the behaviour being frozen
        return {"type": type(exc).__name__, "message": str(exc)}
    return {"type": "NO_ERROR", "message": ""}


def _result(res) -> dict[str, Any]:
    return {"batches": res.batches, "records": res.records, "dropped": dict(res.dropped), "evidence": res.evidence.to_mapping()}


# ------------------------------------------------------------------------------------------------------------- EBO
def capture_ebo() -> dict[str, Any]:
    from connectors.ebo_ews import mapping as sm
    from connectors.ebo_ews import pipeline as pl
    from tests.fixtures.ebo_ews.synthetic import SOURCE, approve, mapping_doc
    from tests.unit import test_ebo_pipeline as t   # the synthetic responses the existing pipeline tests already use

    counter = iter(range(1, 10_000))
    new_id = lambda: f"00000000-0000-4000-8000-{next(counter):012d}"  # noqa: E731
    kw = dict(origin=t.ORIGIN, source_code=SOURCE, retrieved_at=t.RETRIEVED, sent_at=t.RETRIEVED, new_id=new_id)
    mapping = t.approved()
    out: dict[str, Any] = {"mapping_digest": mapping.digest, "mapping_approved": mapping.approved}
    ids = [t.TEMP, t.POWER, "01/Synth/Plant/Asset9/Other", "01/Synth/Plant/Asset5/Bad", "01/Synth/Plant/Asset5/Missing"]
    out["values"] = _result(pl.process_values(t.VALUES, mapping, requested_ids=ids, **kw))
    out["values_delivery_backfill"] = _result(pl.process_values(t.VALUES, mapping, delivery_mode="BACKFILL", **kw))
    out["values_nothing_mappable"] = _result(pl.process_values({"GetValuesItems": {"ValueItem": [t.vitem("01/x", "1")]}}, mapping, **kw))
    window = (t.T - timedelta(minutes=5), t.T + timedelta(hours=1, minutes=5))
    out["history_more_data"] = _result(pl.process_history(t.history(more=True, ref="r"), mapping, requested_id=t.TEMP, requested_window=window, **kw))
    out["history_complete"] = _result(pl.process_history(t.history(), mapping, requested_id=t.TEMP, **kw))
    out["history_unit_mismatch"] = _result(pl.process_history(t.history(unit="degC"), mapping, requested_id=t.TEMP, **kw))
    out["history_unit_unreported"] = _result(pl.process_history(t.history(unit=None), mapping, requested_id=t.TEMP, **kw))
    for policy in ("occurrence", "transition"):
        out[f"alarms_{policy}"] = _result(pl.process_alarms(t.ALARMS, mapping, policy=pl.AlarmTimePolicy(policy, sm.APPROVER), **t.WINDOW, **kw))
    # refusals (fail-closed behaviour is part of the contract)
    draft = sm.parse_mapping(t.doc())
    changed = approve(t.doc())
    changed["points"][0]["quality_rules"]["0"] = "BAD"
    live = approve({**t.doc(), "origin": "live_customer_site"})
    out["refusals"] = {
        "draft_mapping": _err(lambda: pl.process_values(t.VALUES, draft, **kw)),
        "changed_after_approval": _err(lambda: pl.process_values(t.VALUES, sm.parse_mapping(changed), **kw)),
        "lab_mapping_live_run": _err(lambda: pl.process_values(t.VALUES, mapping, **{**kw, "origin": "live_customer_site"})),
        "other_source_code": _err(lambda: pl.process_values(t.VALUES, mapping, **{**kw, "source_code": "EBO-OTHER"})),
        "live_mapping_lab_run": _err(lambda: pl.process_values(t.VALUES, sm.parse_mapping(live), **kw)),
        "malformed_values": _err(lambda: pl.process_values({"GetValuesItems": {"ValueItem": [{"State": 0}]}}, mapping, **kw)),
        "history_other_item": _err(lambda: pl.process_history(t.history(item=t.POWER), mapping, requested_id=t.TEMP, **kw)),
        "bad_delivery_mode": _err(lambda: pl.process_values(t.VALUES, mapping, **{**kw, "delivery_mode": "NOPE"})),
        "alarm_window_naive": _err(lambda: pl.process_alarms(t.ALARMS, mapping, policy=t.POLICY, window_start=t.T.replace(tzinfo=None), window_end=t.T + timedelta(hours=1), **kw)),
    }
    # unit conversions of the closed table, each applied to a fixed input
    # Only the ORIGINAL eight conversions are frozen here: later catalogue versions add conversions (they must not change these).
    original = ("identity_C", "identity_percent", "identity_kW", "identity_percent_per_m", "identity_fps", "degF_to_C", "K_to_C", "W_to_kW")
    out["conversions"] = {name: [spec[0], spec[1], spec[2](100.0)] for name, spec in sorted(sm.CONVERSIONS.items()) if name in original}
    return out


# ------------------------------------------------------------------------------------------------------ Reference REST
def _shape(batch: dict[str, Any]) -> dict[str, Any]:
    """Replace the two volatile envelope fields with a checked placeholder."""
    assert _UUID4.fullmatch(batch["batch_id"]), "batch_id must be a uuid4"
    assert _SENT.fullmatch(batch["sent_at"]), "sent_at must be RFC 3339 UTC seconds with Z"
    return {**batch, "batch_id": "<uuid4>", "sent_at": "<utc-seconds-z>"}


def capture_reference_rest() -> dict[str, Any]:
    from connectors.reference_rest import connector, server
    from connectors.reference_rest.checkpoint import SyncCheckpointStore
    from connectors.sdk import CanonicalEvent

    start, end = "2026-11-01T00:00:00Z", "2026-11-07T00:00:00Z"
    out: dict[str, Any] = {}
    with patch.dict(os.environ, {"REFERENCE_API_TOKEN": "baseline-secret"}):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{httpd.server_port}"
            with patch.object(connector, "PAGE_LIMIT", 2):
                events, complete = connector.fetch_events(base, "baseline-secret", start, end)
                out["fetch_complete"] = complete
                out["fetch_events"] = [[e.external_event_id, e.asset_external_id, e.event_type, e.observed_at, e.quality, e.severity,
                                        e.received_at, dict(e.details or {}), dict(e.source_metadata or {})] for e in events]
                out["canonical_batch"] = _shape(connector.canonical_batch(events, "ref-src", "MAIN-TOWER"))
                out["canonical_batch_status"] = _shape(connector.canonical_batch(
                    events[:2], "ref-src", "MAIN-TOWER", connector_status={"upstream_page_complete": True, "upstream_has_next_page": False}))
                pushed: list[dict[str, Any]] = []

                def accept(_url, _token, batch):
                    pushed.append(batch)
                    n = len(batch["records"])
                    return {"batch_id": batch["batch_id"], "status": "ACCEPTED", "counts": {"received": n, "accepted": n, "duplicate": 0, "rejected": 0}}

                with tempfile.TemporaryDirectory() as directory:
                    store = SyncCheckpointStore(Path(directory) / "s.sqlite3")
                    adapter = connector.ReferenceRESTConnector(base, "baseline-secret")
                    result = connector.run_checkpointed_sync(adapter, store, "ref-src", "MAIN-TOWER", start, end, "http://core.invalid", "k", push=accept)
                    again = connector.run_checkpointed_sync(adapter, store, "ref-src", "MAIN-TOWER", start, end, "http://core.invalid", "k", push=accept)
                    out["sync_result"] = {k: v for k, v in result.items() if k != "core_results"}
                    out["sync_core_results_count"] = len(result["core_results"])
                    out["sync_pushed_batches"] = [_shape(b) for b in pushed]
                    out["sync_rerun"] = {k: v for k, v in again.items() if k != "core_results"}
                    final = store.state("ref-src", "MAIN-TOWER")
                    out["sync_final_state"] = {k: final[k] for k in ("status", "page_count", "next_cursor", "complete_so_far", "visited_cursors", "pending_batch")}
        finally:
            httpd.shutdown(), httpd.server_close(), thread.join(timeout=2)
    # canonical_batch failure behaviour
    ev = lambda **o: CanonicalEvent(**{"external_event_id": "e", "asset_external_id": "a", "event_type": "door_opened", "observed_at": "2026-11-02T18:00:00Z", **o})  # noqa: E731
    out["canonical_batch_refusals"] = {
        "unknown_type": _err(lambda: connector.canonical_batch([{"event_type": "UNMAPPED", "id": "x"}], "s", "B")),
        "non_utc": _err(lambda: connector.canonical_batch([{"event_type": "DOOR_OPENED", "id": "x", "asset_external_id": "a", "observed_at": "2026-11-02T18:00:00+02:00"}], "s", "B")),
        "bad_event_id": _err(lambda: connector.canonical_batch([ev(external_event_id="x" * 129)], "s", "B")),
        "not_an_event": _err(lambda: connector.canonical_batch(["nope"], "s", "B")),
    }
    out["full_acceptance"] = {
        "partial_rejected": _err(lambda: connector.require_full_acceptance({"counts": {"rejected": 1}, "batch_id": "b"})),
        "no_counts": _err(lambda: connector.require_full_acceptance({})),
        "bad_status": _err(lambda: connector.require_full_acceptance({"counts": {"rejected": 0}, "status": "REJECTED"})),
        "ok": _err(lambda: connector.require_full_acceptance({"counts": {"rejected": 0}, "status": "PARTIAL"})),
    }
    return out


def capture() -> dict[str, Any]:
    return json.loads(json.dumps({"ebo": capture_ebo(), "reference_rest": capture_reference_rest()}, sort_keys=True, default=str))


if __name__ == "__main__":
    data = capture()
    if "--write" in sys.argv:
        GOLDEN.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {GOLDEN}")
    else:
        print(json.dumps(data, indent=1, sort_keys=True)[:2000])
