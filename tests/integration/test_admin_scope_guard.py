"""PostgreSQL proof of migration 024: the Administrator role keeps its all-data scope (checked at COMMIT).

Opt in only against an isolated disposable database, same gate as test_personal_access.py
(ANZMA_PERSONAL_ACCESS_TESTS=1, PGHOST=db, PGDATABASE=anzma_personal_access_test or anzma_account_tokens_test).
The tests restore every row they touch; they never leave the Administrator role without its scope.
"""
from __future__ import annotations

import os
import unittest
from uuid import uuid4

from app.boxes.identity.impl.security import default_connection

ENABLED = (os.getenv("ANZMA_PERSONAL_ACCESS_TESTS") == "1"
           and os.getenv("PGDATABASE") in {"anzma_personal_access_test", "anzma_account_tokens_test"}
           and os.getenv("PGHOST") == "db")
ALL_SCOPE = "building_id IS NULL AND system_type_code IS NULL"


def _pgcode(exc):
    return getattr(exc, "pgcode", None) or getattr(exc, "sqlstate", None)


@unittest.skipUnless(ENABLED, "requires an explicitly named disposable PostgreSQL test database")
class AdministratorAllScopeGuardTests(unittest.TestCase):
    def setUp(self):
        self.conn = default_connection()
        self.addCleanup(self.conn.close)
        with self.conn.cursor() as cur:
            cur.execute("SELECT role_id FROM roles WHERE is_system AND name='Administrator'")
            self.admin_role = cur.fetchone()["role_id"]
        self.conn.commit()
        self.assertEqual(self._admin_all_rows(), 1, "migration 024 should have established the all-scope row")
        self.extra_roles: list[int] = []
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        self.conn.rollback()
        with self.conn.cursor() as cur:
            for role_id in self.extra_roles:
                cur.execute("DELETE FROM roles WHERE role_id=%s AND NOT is_system", (role_id,))
            cur.execute(f"INSERT INTO role_scopes(role_id,building_id,system_type_code) SELECT %s,NULL,NULL "
                        f"WHERE NOT EXISTS (SELECT 1 FROM role_scopes WHERE role_id=%s AND {ALL_SCOPE})",
                        (self.admin_role, self.admin_role))
        self.conn.commit()

    def _admin_all_rows(self) -> int:
        with self.conn.cursor() as cur:
            cur.execute(f"SELECT count(*) AS n FROM role_scopes WHERE role_id=%s AND {ALL_SCOPE}", (self.admin_role,))
            n = cur.fetchone()["n"]
        self.conn.rollback()
        return n

    def test_removing_the_all_scope_fails_at_commit_and_leaves_the_row(self):
        with self.conn.cursor() as cur:
            cur.execute(f"DELETE FROM role_scopes WHERE role_id=%s AND {ALL_SCOPE}", (self.admin_role,))   # row-level: allowed
        with self.assertRaises(Exception) as caught:
            self.conn.commit()                                                                           # deferred check fires here
        self.assertEqual(_pgcode(caught.exception), "23514")
        self.conn.rollback()
        self.assertEqual(self._admin_all_rows(), 1)

    def test_changing_the_all_scope_into_a_narrower_one_fails_at_commit(self):
        with self.conn.cursor() as cur:
            cur.execute("SELECT building_id FROM buildings ORDER BY building_id LIMIT 1")
            building = cur.fetchone()["building_id"]
            cur.execute(f"UPDATE role_scopes SET building_id=%s WHERE role_id=%s AND {ALL_SCOPE}", (building, self.admin_role))
        with self.assertRaises(Exception) as caught:
            self.conn.commit()
        self.assertEqual(_pgcode(caught.exception), "23514")
        self.conn.rollback()
        self.assertEqual(self._admin_all_rows(), 1)

    def test_replacing_all_scope_rows_inside_one_transaction_succeeds(self):
        with self.conn.cursor() as cur:                                                                   # what update_role does
            cur.execute("DELETE FROM role_scopes WHERE role_id=%s", (self.admin_role,))
            cur.execute("INSERT INTO role_scopes(role_id,building_id,system_type_code) VALUES (%s,NULL,NULL)", (self.admin_role,))
        self.conn.commit()
        self.assertEqual(self._admin_all_rows(), 1)

    def test_other_roles_are_unaffected(self):
        with self.conn.cursor() as cur:
            cur.execute("INSERT INTO roles(name,description,is_system) VALUES (%s,'scope guard test',false) RETURNING role_id",
                        (f"Guard test {uuid4().hex}",))
            role_id = cur.fetchone()["role_id"]
            self.extra_roles.append(role_id)
            cur.execute("INSERT INTO role_scopes(role_id,building_id,system_type_code) VALUES (%s,NULL,NULL)", (role_id,))
        self.conn.commit()
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM role_scopes WHERE role_id=%s", (role_id,))                           # may lose its all-scope
        self.conn.commit()
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM roles WHERE role_id=%s", (role_id,))                                  # ON DELETE CASCADE path
        self.conn.commit()
        self.assertEqual(self._admin_all_rows(), 1)


if __name__ == "__main__":
    unittest.main()
