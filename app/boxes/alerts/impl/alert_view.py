"""How a stored alert row is shown to the page and to the live feed (moved from ``app/api/frontend_api.py``, unchanged)."""

# database system code <-> name used by the page / API contract
SYSTEM_TO_UI = {"HVAC": "HVAC", "NETWORKING": "NETWORK", "ACCESS_CONTROL": "ACCESS", "CCTV": "CCTV",
                "FIRE_ALARM": "FIRE_ALARM"}


def _iso(moment):
    return moment.isoformat().replace("+00:00", "Z")


def alert_view(r):
    return {"id": r["id"], "rule_id": r["rule_id"], "detection_method": r["detection_method"].upper(),
            "severity": r["severity"].upper(), "status": r["status"].upper(), "title": r["title"],
            "summary": r["summary"], "first_ts": _iso(r["first_ts"]), "last_ts": _iso(r["last_ts"]),
            "detected_ts": _iso(r["detected_ts"]), "incident_id": r["incident_id"],
            "asset_id": r["asset_id"], "asset_name": r["asset_name"], "zone": r["zone"],
            "system_type": SYSTEM_TO_UI[r["system"]]}
