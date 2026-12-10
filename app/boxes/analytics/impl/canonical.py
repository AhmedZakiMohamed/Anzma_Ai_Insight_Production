"""Compatibility facade for the canonical, deterministic domain analytics tools.

The domain tools own every calculation. This module only selects building scope,
combines per-building envelopes, and retains the pre-G1 presentation fields used
by the existing HTTP and chat clients.
"""
from __future__ import annotations

from datetime import date, time
from typing import Any, Sequence
import uuid

from app.boxes.analytics.impl.tools.doors_after_hours import run_doors_after_hours
from app.boxes.analytics.impl.tools.devices_offline_frequency import run_devices_offline_frequency


def _event_metadata(cur, refs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    ids = sorted({int(ref["id"]) for ref in refs if ref.get("id") is not None})
    if not ids:
        return {}
    cur.execute(
        """SELECT e.event_id::text AS event_id, e.source_event_id, e.ts, ds.source_code,
                  a.asset_code, a.name AS asset_name, l.name AS location_name,
                  b.building_code, b.name AS building_name, b.timezone,
                  e.ts AT TIME ZONE b.timezone AS local_ts
             FROM event_records e
             JOIN assets a USING (asset_id)
             JOIN locations l USING (location_id)
             JOIN buildings b USING (building_id)
             LEFT JOIN data_sources ds USING (source_id)
            WHERE e.event_id = ANY(%s)
            ORDER BY e.event_id""", (ids,))
    return {str(row["event_id"]): row for row in cur.fetchall()}


def _ref_with_source(ref: dict[str, Any], metadata: dict[str, dict[str, Any]]) -> dict[str, Any]:
    row = metadata.get(str(ref.get("id")), {})
    event_id = ref.get("id")
    try:
        event_id = int(event_id)
    except (TypeError, ValueError):
        pass
    # `event_id`, `source_event_id`, and `source_code` preserve the existing
    # external response contract; canonical references remain alongside them.
    return {"event_id": event_id, "source_event_id": row.get("source_event_id"),
            "source_code": row.get("source_code"), **ref}


def _legacy_result(analysis: str, envelopes: list[dict[str, Any]], parameters: dict[str, Any], cur) -> dict[str, Any]:
    all_rows = [row for envelope in envelopes for row in envelope["rows"]]
    all_refs = [ref for row in all_rows for ref in row.get("evidence_refs", [])]
    metadata = _event_metadata(cur, all_refs)
    limitations = []
    seen_limits = set()
    for envelope in envelopes:
        for limitation in envelope["limitations"]:
            key = (limitation["code"], limitation["message"])
            if key not in seen_limits:
                seen_limits.add(key)
                limitations.append(limitation)

    if analysis == "doors.after_hours":
        # The old API presented one row per physical opening. Expand the
        # canonical per-door aggregate by its validated evidence references.
        rows = []
        for tool_row in all_rows:
            values = tool_row
            for ref in tool_row.get("evidence_refs", []):
                detail = metadata.get(str(ref.get("id")), {})
                enriched = _ref_with_source(ref, metadata)
                rows.append({
                    "building_code": values.get("building_code"),
                    "building": detail.get("building_name"),
                    "asset_code": values.get("asset_code"),
                    "door": values.get("asset_name"),
                    "location": detail.get("location_name"),
                    "observed_at_utc": detail.get("ts").isoformat().replace("+00:00", "Z") if detail.get("ts") else None,
                    "observed_at_local": detail.get("local_ts").isoformat() if detail.get("local_ts") else None,
                    "timezone": detail.get("timezone"),
                    "evidence_refs": [enriched],
                    "canonical_values": values,
                })
    else:
        rows = []
        for tool_row in all_rows:
            started = tool_row.get("outages_started_in_period", 0)
            if not started:
                continue  # preserve the legacy result rows: only assets with a new incident in-period
            start_refs = []
            for session in tool_row.get("sessions", []):
                if not session.get("started_in_period"):
                    continue
                openers = [ref for ref in session.get("evidence_refs", [])
                           if ref.get("event_type") in {"camera_offline", "link_down"}]
                if openers:
                    start_refs.append(_ref_with_source(openers[0], metadata))
            rows.append({
                "building_code": tool_row.get("building_code"),
                "asset_code": tool_row.get("asset_code"),
                "device": tool_row.get("asset_name"),
                "offline_incidents": started,
                "evidence_refs": start_refs,
                "canonical_values": tool_row,
            })
        rows.sort(key=lambda row: (-row["offline_incidents"], row["asset_code"] or ""))

    total_rows = len(rows)
    legacy_truncated = analysis == "doors.after_hours" and len(rows) > 10000
    if legacy_truncated:
        rows = rows[:10000]

    statuses = {envelope["status"] for envelope in envelopes}
    if statuses == {"COMPLETE"}:
        status = "COMPLETE"
    elif statuses == {"UNSUPPORTED"}:
        status = "UNSUPPORTED"
    elif statuses == {"CANNOT_COMPUTE"}:
        status = "CANNOT_COMPUTE"
    else:
        status = "PARTIAL"
    if legacy_truncated:
        status = "PARTIAL"
    qualities = [envelope["quality"] for envelope in envelopes if envelope.get("quality")]
    quality = next((candidate for candidate in ("BAD", "UNCERTAIN", "GOOD") if candidate in qualities),
                   "SOURCE_RECORDS" if not qualities else qualities[0])
    canonical_source_ids = sorted({source for envelope in envelopes for source in envelope["source_ids"]})
    source_ids = sorted({ref.get("source_code") for row in rows for ref in row.get("evidence_refs", [])
                         if ref.get("source_code")})
    canonical_version = ",".join(sorted({envelope["query_version"] for envelope in envelopes}))
    data_as_of_values = [envelope["data_as_of"] for envelope in envelopes if envelope.get("data_as_of")]
    return {
        "result_id": "res_" + uuid.uuid4().hex,
        "tool": analysis,
        "parameters": parameters,
        "generated_at": envelopes[0]["generated_at"],
        "data_as_of": min(data_as_of_values) if data_as_of_values else None,
        "source_ids": source_ids,
        "canonical_source_ids": canonical_source_ids,
        "trace_id": uuid.uuid4().hex,
        "query_version": "0.1",  # existing API version, retained for its clients
        "canonical_query_version": canonical_version,
        "canonical_result_ids": [envelope["result_id"] for envelope in envelopes],
        "status": status,
        # Keep the legacy `complete: null` meaning UNKNOWN while exposing the
        # canonical boolean independently for new clients.
        "complete": True if status == "COMPLETE" else None,
        "canonical_complete": status == "COMPLETE",
        "completeness": "COMPLETE" if status == "COMPLETE" else "UNKNOWN",
        "quality": quality,
        "truncated": legacy_truncated or any(envelope["truncated"] for envelope in envelopes),
        "columns": ([
            {"key": "building_code", "type": "string"}, {"key": "door", "type": "string"},
            {"key": "location", "type": "string"}, {"key": "observed_at_local", "type": "datetime"},
            {"key": "timezone", "type": "string"}, {"key": "evidence_refs", "type": "array"},
        ] if analysis == "doors.after_hours" else [
            {"key": "building_code", "type": "string"}, {"key": "device", "type": "string"},
            {"key": "offline_incidents", "type": "integer"}, {"key": "evidence_refs", "type": "array"},
        ]),
        "canonical_columns": envelopes[0]["columns"] if envelopes else [],
        "rows": rows,
        "total_rows": total_rows,
        "limitations": ([item["message"] for item in limitations] +
                        (["Result was capped at 10000 rows."] if legacy_truncated else [])),
        "limitation_codes": ([item["code"] for item in limitations] +
                             (["ROWS_TRUNCATED"] if legacy_truncated else [])),
        "limitation_details": (limitations + ([{"code": "ROWS_TRUNCATED",
            "message": "Result was capped at 10000 rows."}] if legacy_truncated else [])),
    }


def legacy_result_from_envelopes(analysis: str, envelopes: list[dict[str, Any]],
                                 parameters: dict[str, Any], cur) -> dict[str, Any]:
    """Adapt guarded tool envelopes to the established v1 HTTP/chat result shape."""
    return _legacy_result(analysis, envelopes, parameters, cur)


def execute_operational_analysis(cur, analysis: str, start_date: date, end_date: date, *,
                                 building_code: str | None = None,
                                 after_local: time = time(20, 0),
                                 systems: Sequence[str] | None = None) -> dict[str, Any]:
    """Run one canonical tool per building; no calculations are performed here."""
    if end_date < start_date:
        raise ValueError("end_date must be on or after start_date")
    cur.execute("SELECT building_code FROM buildings WHERE (%s::text IS NULL OR building_code = %s) ORDER BY building_code",
                (building_code, building_code))
    building_codes = [row["building_code"] for row in cur.fetchall()]
    if building_code and not building_codes:
        raise ValueError("building_code is not registered")
    if not building_codes:
        raise ValueError("no buildings are registered")

    envelopes = []
    for code in building_codes:
        if analysis == "doors.after_hours":
            if systems is not None and "ACCESS_CONTROL" not in systems:
                raise ValueError("doors.after_hours is outside the authorized system scope")
            envelope = run_doors_after_hours(cur, building=code, start=start_date.isoformat(), end=end_date.isoformat(),
                                             after_local=after_local.isoformat(timespec="minutes"))
        elif analysis == "devices.offline_frequency":
            envelope = run_devices_offline_frequency(cur, building=code, start=start_date.isoformat(),
                                                     end=end_date.isoformat(), systems=systems)
        else:
            raise ValueError(f"unsupported analysis: {analysis}")
        envelopes.append(envelope.to_dict())

    parameters = {"start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
                  "building_code": building_code}
    if analysis == "doors.after_hours":
        parameters["after_local"] = after_local.isoformat(timespec="minutes")
    return _legacy_result(analysis, envelopes, parameters, cur)
