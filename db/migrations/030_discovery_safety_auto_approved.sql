-- 030_discovery_safety_auto_approved.sql
-- Discovery 1.7.0 (owner decision 2026-12-21): a strong safety item is auto_approved (the safety flag and the audit line stay).
-- Migration 029 forbids that row with CHECK (NOT safety OR state <> 'auto_approved'). This drops exactly that constraint, found by its
-- definition (029 left it unnamed). No row, column or other constraint is touched. It fails loudly if the constraint is not there and
-- this migration was never recorded; running it again after it was recorded does nothing.
BEGIN;

DO $$
DECLARE
    c       record;
    dropped integer := 0;
BEGIN
    FOR c IN SELECT conname FROM pg_constraint
              WHERE conrelid = 'public.discovery_proposals'::regclass AND contype = 'c'
                AND pg_get_constraintdef(oid) LIKE '%safety%auto_approved%'
    LOOP
        EXECUTE format('ALTER TABLE public.discovery_proposals DROP CONSTRAINT %I', c.conname);
        dropped := dropped + 1;
    END LOOP;
    IF dropped = 0 AND NOT EXISTS (SELECT 1 FROM schema_migrations WHERE version = '030_discovery_safety_auto_approved') THEN
        RAISE EXCEPTION 'migration 030: the safety CHECK of discovery_proposals was not found';
    END IF;
END $$;

INSERT INTO schema_migrations(version) VALUES ('030_discovery_safety_auto_approved')
ON CONFLICT (version) DO NOTHING;

COMMIT;
