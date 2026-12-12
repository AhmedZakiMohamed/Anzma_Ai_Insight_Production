import unittest

from app.boxes.identity.impl.passwords import hash_password, verify_password
from scripts.manage_users import (LastAdministratorError, disable_user, enable_user,
                                  reset_password)


class FakeCursor:
    def __init__(self, *, status="active", is_admin=True, active_admins=1, email="admin@example.test"):
        self.user = {"user_id": 7, "email": email, "display_name": "Admin", "status": status,
                     "is_admin": is_admin}
        self.active_admins = active_admins
        self.last_query = ""
        self.executed = []

    def execute(self, sql, params=None):
        query = " ".join(sql.split())
        self.last_query = query
        self.executed.append((query, params))

    def fetchone(self):
        if self.last_query.startswith("SELECT u.user_id"):
            return dict(self.user)
        if self.last_query.startswith("SELECT count(*)"):
            return {"n": self.active_admins}
        return None

    def fetchall(self):
        if "UPDATE user_sessions" in self.last_query:
            return [{"session_id": 1}, {"session_id": 2}]
        return []


class ManageUsersTests(unittest.TestCase):
    def test_reset_password_updates_hash_clears_lock_revokes_sessions_and_audits(self):
        cur = FakeCursor()
        new_hash = hash_password("a-strong-recovery-password")
        self.assertEqual(reset_password(cur, email="ADMIN@example.test", password_hash=new_hash, actor="cli:test"), 7)
        self.assertTrue(verify_password("a-strong-recovery-password", new_hash))
        self.assertIn(("UPDATE users SET password_hash=%s,failed_login_count=0,locked_until=NULL WHERE user_id=%s",
                       (new_hash, 7)), cur.executed)
        audit = [params for query, params in cur.executed if query.startswith("INSERT INTO audit_log")][0]
        self.assertIn('"sessions_revoked": 2', audit[3])
        self.assertTrue(any("UPDATE user_sessions" in query for query, _ in cur.executed))

    def test_disabling_last_active_administrator_is_refused_before_update(self):
        cur = FakeCursor(active_admins=1)
        with self.assertRaisesRegex(LastAdministratorError, "last active Administrator.*Activate another"):
            disable_user(cur, email="admin@example.test", actor="cli:test")
        self.assertFalse(any(query.startswith("UPDATE users") for query, _ in cur.executed))
        self.assertFalse(any(query.startswith("INSERT INTO audit_log") for query, _ in cur.executed))

    def test_admin_can_be_disabled_when_another_active_admin_exists(self):
        cur = FakeCursor(active_admins=2)
        user_id, revoked = disable_user(cur, email="admin@example.test", actor="cli:test")
        self.assertEqual((user_id, revoked), (7, 2))
        self.assertTrue(any(query.startswith("UPDATE users SET status='disabled'") for query, _ in cur.executed))
        self.assertTrue(any(params[1] == "user.disabled" for query, params in cur.executed
                            if query.startswith("INSERT INTO audit_log")))

    def test_enable_user_sets_active_and_writes_audit(self):
        cur = FakeCursor(status="disabled", is_admin=False)
        self.assertEqual(enable_user(cur, email="operator@example.test", actor="cli:test"), 7)
        self.assertTrue(any(query.startswith("UPDATE users SET status='active'") for query, _ in cur.executed))
        self.assertTrue(any(params[1] == "user.enabled" for query, params in cur.executed
                            if query.startswith("INSERT INTO audit_log")))
        self.assertTrue(any("UPDATE user_sessions" in query for query, _ in cur.executed))


if __name__ == "__main__":
    unittest.main()
