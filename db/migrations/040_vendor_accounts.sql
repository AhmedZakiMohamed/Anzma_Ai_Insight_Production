-- 040_vendor_accounts.sql
-- Support access (docs/plans/specs/support-access/DESIGN.md): marks the Anzma support accounts. Only such an account may act on
-- another one (enforced by the application). Additive; safe to run twice. No existing account becomes a vendor account.
BEGIN;

ALTER TABLE users ADD COLUMN IF NOT EXISTS is_vendor BOOLEAN NOT NULL DEFAULT false;

INSERT INTO schema_migrations(version) VALUES ('040_vendor_accounts')
ON CONFLICT (version) DO NOTHING;

COMMIT;

-- Manual rollback (never run automatically; the accounts stay, as ordinary administrators):
--   BEGIN;
--   ALTER TABLE users DROP COLUMN IF EXISTS is_vendor;
--   DELETE FROM schema_migrations WHERE version = '040_vendor_accounts';
--   COMMIT;
