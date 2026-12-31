"""Public contract of the DB box (docs/BLACK_BOX_ARCHITECTURE.md section 2.2).

The only module other code may import. Both drivers (psycopg2, psycopg v3) stay behind ``impl/``.
The dashboard KPI, stored-alert and freshness SQL lives in ``impl/stored_reads.py`` and ``impl/dashboard_core.py`` (step 20 slice 3).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, ContextManager, Protocol, TypedDict

from app.boxes.config.api import DbSettings
from app.boxes.db.errors import DbError, DbUnavailable  # noqa: F401  (re-exported)
from app.boxes.db.impl import connection as _connection
from app.boxes.db.impl.alert_rows import (  # noqa: F401  (re-exported: cursor functions of the Alerts/Analytics boxes)
    enum_to_db, get_alert, get_asset, latest_ts, load_context, save_explanation, store_alerts)
from app.boxes.db.impl.connection import guard  # noqa: F401  (a lost/unreachable database -> DbUnavailable)
from app.boxes.db.impl.event_map import EVENT_MAP  # noqa: F401  (re-exported: not part of the Protocol)
from app.boxes.db.impl.provider import INTEGRITY_ERRORS, OPERATIONAL_ERRORS, PgDatabase, json_param  # noqa: F401
from app.boxes.db.impl.inventory_rows import (  # noqa: F401  (re-exported: inventory snapshot store, migration 025, T2)
    authoritative_generated_at, find_inventory_snapshot, insert_inventory_snapshot, inventory_schema_ready, inventory_state,
    lock_inventory_source, set_inventory_authority)
from app.boxes.db.impl.connector_rows import (  # noqa: F401  (re-exported: connector manifest registry and status/mapping review, migration 026, G2)
    MAX_STATUS_SOURCES, get_manifest_row, latest_snapshot, list_manifest_rows, manifests_schema_ready, mapping_counts,
    mapping_review_points, register_manifest_row, source_status_rows)
from app.boxes.db.impl.connection_rows import (  # noqa: F401  (re-exported: saved BMS connections, encrypted credentials, test history, migration 032)
    MAX_CONNECTIONS, MAX_TEST_HISTORY, connection_secret, connections_schema_ready, delete_connection, get_connection_row,
    claim_connection_test, insert_connection, insert_connection_audit, insert_test_result, last_test_row, list_connection_rows, name_taken,
    recent_test_rows, record_connection_status, update_connection)
from app.boxes.db.impl.discovery_rows import (  # noqa: F401  (re-exported: Discovery runs, nodes, tree, audit, migration 027; plus the inventory read that feeds them)
    MAX_INVENTORY_NODES, discovery_raw_nodes, discovery_schema_ready, discovery_tree_nodes, find_source_id, get_discovery_run,
    insert_discovery_audit, insert_discovery_nodes, insert_discovery_run, inventory_nodes, lock_discovery_source,
    recent_discovery_runs, discovery_label_counts, discovery_item_settings, save_discovery_item_setting, discovery_has_system,
    building_source_codes)
from app.boxes.db.impl.asset_sync_rows import (  # noqa: F401  (re-exported: assets and links created from an inventory, migration 034)
    asset_sync_locations, asset_sync_mapping, asset_sync_schema_ready, asset_sync_source, insert_connector_setup_audit,
    insert_discovered_asset, insert_discovered_mapping, insert_location, live_discovery_run_exists, lock_asset_sync,
    asset_code_in_building, has_links, source_has_run, update_discovered_asset)
from app.boxes.db.impl.replay_rows import (  # noqa: F401  (re-exported: replay of refused records, migration 035)
    active_source_scopes, lock_replay_source, mark_replayed, pending_replay, replay_schema_ready)
from app.boxes.db.impl.ticket_rows import (  # noqa: F401  (re-exported: ticket teams, migration 036)
    building_ids_by_code, clear_default_team, delete_team_row, insert_team, known_system_codes, lock_teams,
    pass_on_role_grant, search_active_people, set_team_members, set_team_rules, team_member_rows, team_people,
    team_rows, team_rule_rows, update_team, incidents_without_ticket, insert_ticket, insert_ticket_history,
    insert_ticket_message, lock_ticket, open_ticket_id, outgrown_ticket_rows, set_ticket_helpers, team_has_tickets,
    ticket_helper_rows, ticket_history_rows, ticket_message_rows, ticket_rows, update_ticket,
    block_ticket_emails, claim_ticket_email, finish_ticket_email, insert_ticket_email, pending_ticket_emails,
    begin_read_only, incident_alert_scopes,
    building_schedule_rows, mark_ticket_escalated, set_team_schedule, team_schedule_rows,
    incident_recovery_rows, waiting_incident_ticket_ids,
    administrator_ids, equipment_systems, setup_counts)
from app.boxes.db.impl.device_rows import (  # noqa: F401  (re-exported: Device problems, migration 051)
    device_asset_rows, device_event_rows, device_incident_ticket_ids, device_last_data_rows, device_review_rows,
    insert_device_review, lock_device)
from app.boxes.db.impl.dashboard_core import (  # noqa: F401  (re-exported: the cursor-style KPI core, step 20 slice 3)
    asset_status_rows, format_ts, get_dashboard_summary as core_dashboard_summary, open_readonly)
from app.boxes.db.impl.equipment_health import EquipmentHealthData  # noqa: F401
from app.boxes.db.impl.operational_reads import (  # noqa: F401  (re-exported: the shared Chat / Dashboard / Alerts reads, step 3)
    alert_event_counts, alert_record_page, building_id_for_code, camera_status, incident_kpi_systems, latest_crac_temperature,
    latest_metric_reading, name_lexicon, open_incident_counts, open_incident_rows, overview_window,
    data_freshness)
from app.boxes.db.impl.stored_reads import (  # noqa: F401  (re-exported: dashboard KPI, stored-alert and freshness reads)
    DashboardError, NoDataError, check_ready, get_alert_detail, get_alert_page, get_alert_scope_map, get_alerts_after,
    get_building_codes, get_building_id, get_data_gap_page, get_dashboard_filter_options, get_dashboard_overview,
    get_dashboard_summary, get_dashboard_trends, get_equipment_health_data, get_freshness_page, get_latest_alert_cursor,
    get_source_liveness_page)


# ---- row shapes of the freshness / liveness / data-gap / alert-scope reads (G-86, G-145; annotations only, the rows stay plain dicts)
class SnapshotRow(TypedDict):
    """Newest evaluation times of the two snapshot tables (None = table empty)."""
    series_at: datetime | None
    source_at: datetime | None


class FreshnessCountRow(TypedDict):
    freshness: str
    count: int


class FreshnessRow(TypedDict):
    building_code: str | None
    source_code: str | None
    asset_code: str
    record_kind: str
    metric_code: str | None
    event_type: str | None
    freshness: str
    last_observed_at: datetime | None
    last_received_at: datetime | None
    age_seconds: int | None
    expected_interval_seconds: int | None
    evaluated_at: datetime
    open_gap_start: datetime | None
    open_gap_detected_at: datetime | None
    open_gap_expected_interval: int | None
    open_gap_opened_in_work_hours: bool | None
    open_gap_cause: str | None


class SourceLivenessRow(TypedDict):
    building_code: str
    source_code: str
    state: str
    reason_code: str | None
    reason_message: str | None
    evaluated_at: datetime
    last_received_at: datetime | None
    age_seconds: int | None
    expected_interval_seconds: int | None
    active_series_count: int
    stale_series_count: int
    missing_series_count: int
    mass_stale: bool
    last_success_at: datetime | None
    last_error_at: datetime | None
    last_error: str | None
    connector_status: Any


class DataGapRow(TypedDict):
    gap_id: int
    building_code: str
    source_code: str | None
    asset_code: str
    record_kind: str
    metric_code: str | None
    event_type: str | None
    gap_start: datetime
    gap_end: datetime | None
    detected_at: datetime
    expected_interval_seconds: int | None
    opened_in_work_hours: bool | None
    cause: str
    cause_updated_at: datetime | None
    closed_by: str | None
    closed_at: datetime | None
    last_evaluated_at: datetime | None


class DataGapCauseChange(TypedDict):
    gap_id: int
    old_cause: str | None
    new_cause: str
    changed_at: datetime


class AlertScope(TypedDict):
    building_id: int
    system_code: str


# None = an explicitly selected building code does not exist
FreshnessPage = tuple[SnapshotRow, int, list[FreshnessCountRow], list[FreshnessRow]]
SourceLivenessPage = tuple[SnapshotRow, int, list[SourceLivenessRow]]
DataGapPage = tuple[list[DataGapRow], int, list[DataGapCauseChange]]

CONTRACT_VERSION = "4.9.0"   # 4.9.0: 7 re-exported names of Device problems (migration 051; MINOR, additive). 4.8.0: ticket rows carry solution_approved_at and update_ticket writes the approval (migration 038; MINOR, additive). 4.7.0: team_schedule_rows, set_team_schedule, building_schedule_rows, mark_ticket_escalated; team rules and ticket rows carry the stage 3 columns (migration 037; MINOR, additive). 4.6.0: begin_read_only, incident_alert_scopes (chat ticket reads; MINOR, additive). 4.5.0: ticket team and ticket rows (migration 036; 28 re-exports, MINOR, additive). 4.4.0: data_freshness, the newest stored record per system and the global stale limits (Chat freshness warnings; MINOR, additive). 4.3.0: 5 re-exported names of the replay of refused records (migration 035; MINOR, additive). 4.2.0: building_source_codes (asset creation after discovery; MINOR, additive). 4.1.0: INTEGRITY_ERRORS and 14 re-exported names of the asset sync (migration 034: asset_external_ids.origin; MINOR, additive). 4.0.0: the 13 names of the Discovery classification store removed (MAJOR; the migration 029 / 030 tables stay, no longer written). 3.8.0: discovery_has_system, discovery_label_counts, discovery_item_settings, save_discovery_item_setting; discovery nodes carry labels and inventory_nodes reads them (migration 033; MINOR, additive). 3.7.0: insert_inventory_snapshot stores the inventory/1.3 labels (migration 031; MINOR, additive: no signature change). 3.6.1: after migration 030 insert_proposals stores a safety row as auto_approved (no signature change; PATCH). 3.6.0: 13 re-exported names of the Discovery classification store (migration 029: class runs, proposals; building_assets and source_building_id are read-only Core reads; MINOR, additive). 3.5.0: insert_inventory_snapshot stores contract_version and the per-asset holds_points (migration 028; MINOR, additive: no signature change, a missing contract_version means inventory/1.1). 3.4.0: 12 re-exported names of the Discovery store (migration 027: runs, raw nodes, tree, audit) and the inventory_nodes read (MINOR, additive). 3.3.0: 9 re-exported names of the connector manifest registry and the read-only status / mapping review (migration 026, G2; MINOR, additive). 3.2.0: two additive groups of re-exported names (MINOR): 6 inventory snapshot cursor functions (migration 025, T2) and 10 shared operational reads (operational_reads: alert_event_counts, alert_record_page, building_id_for_code, camera_status, incident_kpi_systems, latest_crac_temperature, latest_metric_reading, open_incident_counts, open_incident_rows, overview_window; step 3, Chat = Dashboard reads). 3.1.0: row TypedDicts of the freshness / liveness / data-gap / alert-scope reads, annotations only (step 22c, MINOR). 3.0.0: store_alerts_legacy removed (step 21, G-138; MAJOR: a public name that 2.1.0 added; no caller). 2.3.0: the dashboard KPI, stored-alert/freshness and cursor SQL lives in impl/ (step 20 slice 3); new names, none removed (MINOR). 2.2.0: connect() forwarder for the shell, security and the ops scripts (MINOR). 2.1.0: repository-style cursor functions for the Alerts box (MINOR). 2.0.0: health() returns plain data instead of BoxHealth (MAJOR, no consumer yet)


class DbAPI(Protocol):
    """Stable part of the contract (slice 1: only health; the ADB read/write API arrives with step 20)."""

    def health(self) -> dict:
        """Plain data like the Config box: {"box", "status", "contract_version", "checks": [{name, ok, latency_ms, message}]}."""


class ConnectionProvider(Protocol):
    """TRANSITIONAL (A_DB_Session), not under CONTRACT_VERSION: deleted in step 20 when the SQL moves behind ADB."""

    def connection(self, *, connect_timeout: int = 5) -> Any:
        """Dict-row connection on the selected driver (psycopg2 first, ANZMA_DRIVER forces one). Raises DbUnavailable."""

    def readonly_cursor(self, statement_timeout_ms: int = 15_000) -> ContextManager[Any]:
        """Dict-row cursor in a READ ONLY transaction with a statement timeout (psycopg v3); rolled back on exit."""

    def dashboard_connection(self) -> Any:
        """psycopg v3 dict-row connection, session in UTC, not read-only (what dashboard_core_pg.open_readonly returned)."""


# Cursor functions (step 20): they run on the caller's cursor, never commit, and return plain data. Same SQL, same
# parameters as the old ``db_adapter``; the code is in ``impl/alert_rows.py`` and ``impl/connection.py``.

Json = json_param   # JSONB parameter for the cursor's driver


def connect(connect_timeout=5, **overrides):
    """Dict-row connection from the PG* settings read now; ``overrides`` replace single DbSettings fields (host, port,
    dbname, user, password). Raises DbUnavailable. Looked up per call, so tests patch ``impl.connection.connect`` once."""
    return _connection.connect(connect_timeout, **overrides)


def db_box(settings: DbSettings) -> PgDatabase:
    """The real implementation, for the given DB settings section (it reads no environment itself)."""
    return PgDatabase(settings, CONTRACT_VERSION)
