-- 051_device_reviews.sql
-- Device problems (docs/plans/specs/device-health/DESIGN.md): the only stored state. 'solved' / 'removed' take a device off the
-- list until it disconnects again; 'ticket' links a ticket to its device (tickets hold no device). Additive; safe to run twice.
BEGIN;

CREATE TABLE IF NOT EXISTS device_reviews (
    review_id  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id   BIGINT NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
    action     TEXT NOT NULL,
    reason     TEXT NOT NULL DEFAULT '',
    ticket_id  BIGINT REFERENCES tickets(ticket_id) ON DELETE CASCADE,
    user_id    BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_device_reviews_action CHECK (action IN ('solved','removed','ticket')),
    CONSTRAINT ck_device_reviews_reason CHECK (action <> 'removed' OR btrim(reason) <> ''),
    CONSTRAINT ck_device_reviews_ticket CHECK ((action = 'ticket') = (ticket_id IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_device_reviews_asset ON device_reviews (asset_id);
-- "Not reporting" reads each device's newest sample on every refresh.
CREATE INDEX IF NOT EXISTS idx_telemetry_asset_ts ON telemetry_records (asset_id, ts);

INSERT INTO schema_migrations(version) VALUES ('051_device_reviews')
ON CONFLICT (version) DO NOTHING;

COMMIT;

-- Manual rollback (never run automatically; DESTROYS the review history; devices reappear on the list):
--   BEGIN;
--   DROP TABLE IF EXISTS device_reviews;
--   DELETE FROM schema_migrations WHERE version = '051_device_reviews';
--   COMMIT;
