-- 039_ticket_handover_validation.sql
-- Tickets stage 5 (docs/plans/specs/tickets/PLAN_STAGE5.md): separate "all team tickets" from "my tickets", hand a ticket
-- on, and confirm a fix before it counts as resolved. Additive; safe to run twice. Resolved tickets stay resolved.
BEGIN;

ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_tickets_status;
ALTER TABLE tickets ADD CONSTRAINT ck_tickets_status CHECK (status IN ('new','in_progress','waiting','resolved'));

ALTER TABLE tickets ADD COLUMN IF NOT EXISTS validated_at TIMESTAMPTZ;
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS validated_by BIGINT REFERENCES users(user_id) ON DELETE SET NULL;
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS validation TEXT;
ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_tickets_validation;
ALTER TABLE tickets ADD CONSTRAINT ck_tickets_validation CHECK (validation IN ('person','system'));

ALTER TABLE ticket_emails DROP CONSTRAINT IF EXISTS ck_ticket_emails_kind;
ALTER TABLE ticket_emails ADD CONSTRAINT ck_ticket_emails_kind CHECK
    (kind IN ('assigned','question','answer','due_soon','due','resolved','reopened','escalated',
              'handed_over','sent_back','validate','returned'));

INSERT INTO permissions (permission_code, category, description, is_sensitive) VALUES
  ('tickets.manage', 'tickets', 'See every ticket of the teams the user belongs to (the Tickets tab)', false),
  ('tickets.work',   'tickets', 'Work on assigned tickets (the My tickets tab)',                       false)
ON CONFLICT (permission_code) DO NOTHING;

-- The Administrator gets both: nobody can give out a role holding a permission they lack. Default grants, once: a second run must not undo what an administrator changed on the Roles screen.
INSERT INTO role_permissions (role_id, permission_code)
SELECT r.role_id, 'tickets.manage' FROM roles r
 WHERE r.is_system AND r.name = 'Administrator'
   AND NOT EXISTS (SELECT 1 FROM schema_migrations WHERE version = '039_ticket_handover_validation')
ON CONFLICT DO NOTHING;

INSERT INTO role_permissions (role_id, permission_code)
SELECT rp.role_id, 'tickets.work' FROM role_permissions rp
 WHERE rp.permission_code = 'tickets.view'
   AND NOT EXISTS (SELECT 1 FROM schema_migrations WHERE version = '039_ticket_handover_validation')
ON CONFLICT DO NOTHING;

INSERT INTO schema_migrations(version) VALUES ('039_ticket_handover_validation')
ON CONFLICT (version) DO NOTHING;

COMMIT;

-- Manual rollback (never run automatically; DESTROYS the confirmations):
--   BEGIN;
--   UPDATE tickets SET status='in_progress', reason=NULL, resolved_by=NULL, resolved_at=NULL WHERE status='waiting';
--   ALTER TABLE tickets DROP CONSTRAINT IF EXISTS ck_tickets_status;
--   ALTER TABLE tickets ADD CONSTRAINT ck_tickets_status CHECK (status IN ('new','in_progress','resolved'));
--   ALTER TABLE tickets DROP COLUMN IF EXISTS validated_at, DROP COLUMN IF EXISTS validated_by, DROP COLUMN IF EXISTS validation;
--   DELETE FROM ticket_emails WHERE kind IN ('handed_over','sent_back','validate','returned');
--   ALTER TABLE ticket_emails DROP CONSTRAINT IF EXISTS ck_ticket_emails_kind;
--   ALTER TABLE ticket_emails ADD CONSTRAINT ck_ticket_emails_kind CHECK
--       (kind IN ('assigned','question','answer','due_soon','due','resolved','reopened','escalated'));
--   DELETE FROM role_permissions WHERE permission_code IN ('tickets.manage','tickets.work');
--   DELETE FROM permissions WHERE permission_code IN ('tickets.manage','tickets.work');
--   DELETE FROM schema_migrations WHERE version = '039_ticket_handover_validation';
--   COMMIT;
