-- 035_rejection_replays.sql
-- Charts stage 4 (docs/plans/specs/charts/design.md): which refused records Core has already replayed, and in which batch.
-- ingestion_rejections itself is never changed. Additive; re-running is safe.
BEGIN;

CREATE TABLE IF NOT EXISTS ingestion_rejection_replays (
    rejection_id       BIGINT PRIMARY KEY REFERENCES ingestion_rejections(rejection_id) ON DELETE RESTRICT,
    ingestion_batch_id BIGINT NOT NULL REFERENCES ingestion_batches(ingestion_batch_id) ON DELETE RESTRICT,
    replayed_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO schema_migrations(version) VALUES ('035_rejection_replays')
ON CONFLICT (version) DO NOTHING;

COMMIT;
