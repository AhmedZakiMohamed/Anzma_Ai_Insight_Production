"""SQL of the replay of refused records (Ingestion box; migration 035).

Cursor functions: they run on the caller's cursor, never commit and return plain data.
"""
from __future__ import annotations

from typing import Any


def replay_schema_ready(cur) -> bool:
    cur.execute("SELECT to_regclass('public.ingestion_rejection_replays') IS NOT NULL AS ok")
    return bool(cur.fetchone()["ok"])


def lock_replay_source(cur, source_code: str) -> dict[str, Any] | None:
    """The source, its row locked until the transaction ends (the lock ingestion takes): one replay or batch of a source at a time.
    First, no discovery run can be inserted until then, so what the runs say about test data stays true up to the commit (taken
    before the row: inserting a run takes the table, then the source row)."""
    cur.execute("SET LOCAL lock_timeout = '5s'")
    cur.execute("LOCK TABLE discovery_runs IN SHARE MODE")
    cur.execute("""SELECT s.source_id, s.source_code, s.building_id, s.status, s.max_backdate_days,
                          (SELECT b.building_code FROM buildings b WHERE b.building_id = s.building_id) AS building_code
                   FROM data_sources s WHERE s.source_code = %s FOR UPDATE""", (source_code,))
    row = cur.fetchone()
    return dict(row) if row else None


def active_source_scopes(cur, source_id: int) -> list[str]:
    """What the source's keys that still work may ingest."""
    cur.execute("""SELECT DISTINCT unnest(scopes) AS scope FROM source_credentials
                   WHERE source_id = %s AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())""", (source_id,))
    return [r["scope"] for r in cur.fetchall()]


def pending_replay(cur, source_id: int, building_id: int, record_types: list[str], limit: int) -> list[dict[str, Any]]:
    """Records of this source refused as ASSET_UNRESOLVED, not yet replayed, whose external id is now linked to an asset of the
    source's building. The same record refused several times is one row, with its first receipt. Oldest first."""
    cur.execute("""SELECT array_agg(r.rejection_id ORDER BY r.rejection_id) AS rejection_ids, r.payload,
                          min(b.received_at) AS first_received_at
                   FROM ingestion_rejections r
                   JOIN ingestion_batches b ON b.ingestion_batch_id = r.ingestion_batch_id
                   JOIN asset_external_ids x ON x.source_id = r.source_id AND x.external_id = r.external_id
                   JOIN assets a ON a.asset_id = x.asset_id
                   JOIN locations l ON l.location_id = a.location_id
                   WHERE r.source_id = %s AND r.reason_code = 'ASSET_UNRESOLVED' AND r.external_id IS NOT NULL
                     AND b.connector_name <> 'anzma.core-replay'   -- what a replay refused is final, so repeating ends
                     AND l.building_id = %s AND r.record_type = ANY(%s)
                     AND NOT EXISTS (SELECT 1 FROM ingestion_rejection_replays p WHERE p.rejection_id = r.rejection_id)
                   GROUP BY r.payload
                   ORDER BY min(r.rejection_id)
                   LIMIT %s""", (source_id, building_id, record_types, limit))
    return [dict(r) for r in cur.fetchall()]


def mark_replayed(cur, rejection_ids: list[int], batch_pk: int) -> None:
    cur.execute("""INSERT INTO ingestion_rejection_replays (rejection_id, ingestion_batch_id)
                   SELECT unnest(%s::bigint[]), %s""", (rejection_ids, batch_pk))
