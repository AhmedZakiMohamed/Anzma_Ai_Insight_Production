-- 038_ticket_solutions.sql
-- Tickets stage 4 (docs/plans/specs/tickets/PLAN_STAGE4.md): a team leader or the Administrator approves a resolved ticket's
-- "cause and what was done" as a solution. Additive; safe to run twice. Existing tickets are not approved.
BEGIN;

ALTER TABLE tickets ADD COLUMN IF NOT EXISTS solution_approved_at TIMESTAMPTZ;
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS solution_approved_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL;
-- an approval cannot outlive the resolution it was given for
ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_tickets_solution;
ALTER TABLE tickets ADD CONSTRAINT ck_tickets_solution CHECK
    (solution_approved_at IS NULL OR (status = 'resolved' AND reason IS NOT NULL));

INSERT INTO schema_migrations(version) VALUES ('038_ticket_solutions')
ON CONFLICT (version) DO NOTHING;

COMMIT;

-- Manual rollback (never run automatically; DESTROYS the approvals):
--   BEGIN;
--   ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_tickets_solution;
--   ALTER TABLE tickets DROP COLUMN IF EXISTS solution_approved_at;
--   ALTER TABLE tickets DROP COLUMN IF EXISTS solution_approved_by;
--   DELETE FROM schema_migrations WHERE version = '038_ticket_solutions';
--   COMMIT;
