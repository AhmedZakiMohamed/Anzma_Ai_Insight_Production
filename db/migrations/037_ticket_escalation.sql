-- 037_ticket_escalation.sql
-- Tickets stage 3 (docs/plans/specs/tickets/PLAN_STAGE3.md): escalation to the manager, on-duty schedule, rules by time of day.
-- Additive; safe to run twice. Existing rules become "always", existing teams get an empty schedule and a delay of 0 hours.
BEGIN;

ALTER TABLE teams ADD COLUMN IF NOT EXISTS escalate_after_hours INT NOT NULL DEFAULT 0;
ALTER TABLE teams DROP CONSTRAINT IF EXISTS ck_teams_escalate;
ALTER TABLE teams ADD CONSTRAINT ck_teams_escalate CHECK (escalate_after_hours >= 0);

ALTER TABLE team_rules ADD COLUMN IF NOT EXISTS applies_when TEXT NOT NULL DEFAULT 'always';
ALTER TABLE team_rules DROP CONSTRAINT IF EXISTS ck_team_rules_when;
ALTER TABLE team_rules ADD CONSTRAINT ck_team_rules_when CHECK (applies_when IN ('always','working','outside'));

-- One row per team and ISO weekday (1 = Monday), in the building's time zone. NULL = "On duty now".
CREATE TABLE IF NOT EXISTS team_schedule (
    team_id         BIGINT NOT NULL REFERENCES teams(team_id) ON DELETE CASCADE,
    weekday         INT NOT NULL,
    working_user_id BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    outside_user_id BIGINT REFERENCES users(user_id) ON DELETE SET NULL,
    PRIMARY KEY (team_id, weekday),
    CONSTRAINT ck_team_schedule_weekday CHECK (weekday BETWEEN 1 AND 7)
);

ALTER TABLE tickets ADD COLUMN IF NOT EXISTS escalated_at TIMESTAMPTZ;

ALTER TABLE ticket_emails DROP CONSTRAINT IF EXISTS ck_ticket_emails_kind;
ALTER TABLE ticket_emails ADD CONSTRAINT ck_ticket_emails_kind CHECK
    (kind IN ('assigned','question','answer','due_soon','due','resolved','reopened','escalated'));

INSERT INTO schema_migrations(version) VALUES ('037_ticket_escalation')
ON CONFLICT (version) DO NOTHING;

COMMIT;

-- Manual rollback (never run automatically; DESTROYS the schedules):
--   BEGIN;
--   DROP TABLE IF EXISTS team_schedule;
--   ALTER TABLE teams DROP COLUMN IF EXISTS escalate_after_hours;
--   ALTER TABLE team_rules DROP COLUMN IF EXISTS applies_when;
--   ALTER TABLE tickets DROP COLUMN IF EXISTS escalated_at;
--   DELETE FROM ticket_emails WHERE kind = 'escalated';
--   ALTER TABLE ticket_emails DROP CONSTRAINT IF EXISTS ck_ticket_emails_kind;
--   ALTER TABLE ticket_emails ADD CONSTRAINT ck_ticket_emails_kind CHECK
--       (kind IN ('assigned','question','answer','due_soon','due','resolved','reopened'));
--   DELETE FROM schema_migrations WHERE version = '037_ticket_escalation';
--   COMMIT;
