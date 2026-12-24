"""Chat's fixed read-only reads (TRANSITIONAL, outside CONTRACT_VERSION). Step 3: no SQL lives here any more. Every number
comes from the DB box's shared operational reads (``app.boxes.db.api``: the same functions the Dashboard overview and the
Alerts API call), run on one read-only transaction of the operational connection, inside one explicit scope:
``building_code`` (None = all buildings) and ``allowed_systems`` (None = all systems). A scope the session cannot honour
(unknown building) answers with nothing, never with unscoped data."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.boxes.db import api as da   # the shared reads and get_alert (the stored alert in the API shape)


class ChatReadsImpl:
    """One ``ChatReads`` session over one dict-row cursor, bound to one scope."""

    def __init__(self, cur, building_code: str | None = None, allowed_systems=None):
        self.cur = cur
        self.allowed_systems = None if allowed_systems is None else tuple(allowed_systems)
        self.building_code = building_code
        self.building_id = None
        self.unknown_building = False
        if building_code:
            self.building_id = self._ro(da.building_id_for_code, cur, building_code)
            self.unknown_building = self.building_id is None

    # -- one read-only transaction per read (5 s statement timeout), as Chat's reads always ran
    def _ro(self, fn, *args, **kwargs):
        cur = self.cur
        try:
            cur.execute("BEGIN")
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '5s'")
            return fn(*args, **kwargs)
        except Exception:
            cur.connection.rollback()
            raise

    def _scope(self) -> dict:
        return {"building_id": self.building_id, "allowed_systems": self.allowed_systems}

    def system_allowed(self, system_code: str) -> bool:
        return self.allowed_systems is None or system_code in self.allowed_systems

    # -- readings (temperature / humidity)
    def metric_latest(self, metric_name, needle):
        if self.unknown_building:
            return None, "no_data"
        return self._ro(da.latest_metric_reading, self.cur, metric_name, needle, **self._scope())

    def crac_latest_temperature(self):
        if self.unknown_building:
            return []
        return self._ro(da.latest_crac_temperature, self.cur, **self._scope())

    def latest_high_temp_alert(self, asset_id):
        if self.unknown_building:
            return []
        _, rows = self._ro(da.alert_record_page, self.cur, limit=1, rule_id="HVAC_HIGH_TEMP", asset_id=asset_id,
                           building_id=self.building_id, allowed_systems=self.allowed_systems)
        return [{"alert_id": r["id"], "severity": r["severity"], "title": r["title"], "first_ts": r["first_ts"],
                 "last_ts": r["last_ts"], "asset_id": r["asset_id"]} for r in rows]

    # -- cameras
    def camera_status(self) -> dict:
        """{"as_of", "offline": [rows], "online": n, "unknown": [names]}; as_of None = no camera status event stored."""
        empty = {"as_of": None, "offline": [], "online": 0, "unknown": []}
        if self.unknown_building:
            return empty
        try:
            return self._ro(da.camera_status, self.cur, **self._scope())
        except da.NoDataError:
            return empty

    # -- alerts: two different metrics, never interchangeable
    def alert_window(self, hours):
        """(start, end) of the last ``hours`` counted back from NOW (owner decision 2026-12-23: never from the newest stored
        record), or None when the database holds no data or ``hours`` is None (= all stored records)."""
        if hours is None:
            return None
        try:
            self._ro(da.overview_window, self.cur, 1)          # only to know whether any data exists
        except da.NoDataError:
            return None
        end = datetime.now(timezone.utc)
        return end - timedelta(hours=hours), end

    def data_freshness(self) -> dict | None:
        if self.unknown_building:
            return None
        return self._ro(da.data_freshness, self.cur, **self._scope())

    def alert_records(self, *, severity=None, statuses=None, hours=None, limit=0, system_code=None):
        """(total, rows, window): rows of the ``alerts`` table, newest first. ``hours`` windows ``first_ts`` on the
        Dashboard window. window is None for all-time, ``False`` when ``hours`` was asked but the database is empty."""
        if self.unknown_building:
            return 0, [], None
        window = self.alert_window(hours)
        if hours is not None and window is None:
            return 0, [], False
        since, until = window if window else (None, None)
        total, rows = self._ro(da.alert_record_page, self.cur, limit=limit, severity=severity, statuses=statuses,
                               since=since, until=until, system_code=system_code, building_id=self.building_id,
                               allowed_systems=self.allowed_systems)
        return total, rows, window

    def alert_event_counts(self, hours, system_code=None):
        """The Dashboard KPIs ``alerts_raised`` / ``critical_alerts`` over the Dashboard window of ``hours`` (None when the
        database holds no data)."""
        if self.unknown_building:
            return None
        window = self.alert_window(hours)
        if window is None:
            return None
        counts = self._ro(da.alert_event_counts, self.cur, building_id=self.building_id, system_code=system_code,
                          allowed_systems=self.allowed_systems, start=window[0], end=window[1])
        return {**counts, "start": window[0], "end": window[1]}

    # -- incidents (status and scope exactly as the Dashboard "Open incidents" tile)
    def open_incidents(self):
        if self.unknown_building:
            return []
        return self._ro(da.open_incident_rows, self.cur, limit=6, **self._scope())

    def open_incident_count(self):
        if self.unknown_building:
            return 0
        return self._ro(da.open_incident_counts, self.cur, **self._scope())["open"]

    def get_alert(self, alert_id):
        """The stored alert in the API shape, only if it lies inside the session scope (else None, as if absent)."""
        if self.unknown_building:
            return None
        total, _ = self._ro(da.alert_record_page, self.cur, limit=0, alert_id=alert_id, building_id=self.building_id,
                            allowed_systems=self.allowed_systems)
        return da.get_alert(self.cur, alert_id) if total else None

    def name_lexicon(self):
        """All asset and zone names of the deployment (unscoped) for the reply verifier's detection list only."""
        return self._ro(da.name_lexicon, self.cur)
