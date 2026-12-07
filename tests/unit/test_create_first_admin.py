import unittest

from scripts.create_first_admin import FirstAdminError, create_first_admin, normalize_email


class FakeCursor:
    """Records SQL and answers the few queries create_first_admin makes."""

    def __init__(self, *, role=True, active_admins=0, email_taken=False):
        self.role, self.active_admins, self.email_taken = role, active_admins, email_taken
        self.executed, self._last = [], None

    def execute(self, sql, params=None):
        self.executed.append((" ".join(sql.split()), params))
        self._last = " ".join(sql.split())

    def fetchone(self):
        q = self._last
        if q.startswith("SELECT role_id"):
            return {"role_id": 7} if self.role else None
        if q.startswith("SELECT count(*)"):
            return {"n": self.active_admins}
        if q.startswith("SELECT 1 AS x"):
            return {"x": 1} if self.email_taken else None
        if q.startswith("INSERT INTO users"):
            return {"user_id": 42}
        return None

    def sql(self):
        return [q for q, _ in self.executed]


def run(cur):
    return create_first_admin(cur, email="a@b.co", display_name="A", password_hash="h", actor="cli:test")


class CreateFirstAdminTests(unittest.TestCase):
    def test_happy_path_creates_user_role_and_audit_in_order(self):
        cur = FakeCursor()
        self.assertEqual(run(cur), 42)
        kinds = [q.split(" (")[0].split(" VALUES")[0] for q in cur.sql() if q.startswith("INSERT")]
        self.assertEqual(kinds, ["INSERT INTO users", "INSERT INTO user_roles", "INSERT INTO audit_log"])
        self.assertTrue(any("pg_advisory_xact_lock" in q for q in cur.sql()))
        role_insert = [p for q, p in cur.executed if q.startswith("INSERT INTO user_roles")][0]
        self.assertEqual(role_insert, (42, 7))

    def test_refuses_without_migration(self):
        cur = FakeCursor(role=False)
        with self.assertRaises(FirstAdminError):
            run(cur)
        self.assertFalse(any(q.startswith("INSERT") for q in cur.sql()))

    def test_refuses_when_active_admin_exists(self):
        cur = FakeCursor(active_admins=1)
        with self.assertRaises(FirstAdminError):
            run(cur)
        self.assertFalse(any(q.startswith("INSERT") for q in cur.sql()))

    def test_refuses_duplicate_email(self):
        cur = FakeCursor(email_taken=True)
        with self.assertRaises(FirstAdminError):
            run(cur)
        self.assertFalse(any(q.startswith("INSERT") for q in cur.sql()))

    def test_email_is_lowercased_and_validated(self):
        self.assertEqual(normalize_email("  Admin@Example.COM "), "admin@example.com")
        for bad in ("", "no-at", "a@b", "a b@c.d"):
            with self.assertRaises(FirstAdminError):
                normalize_email(bad)


if __name__ == "__main__":
    unittest.main()
