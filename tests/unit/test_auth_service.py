import json
import unittest
from datetime import timedelta
from unittest import mock

from app.boxes.identity.impl import auth_service as svc
from app.boxes.identity.impl import passwords
from tests.unit.auth_fakes import NOW, FakeCursor, make_user

GOOD = "correct horse battery"
CFG = svc.AuthSettings(max_failures=5, lock_minutes=15, session_hours=8, touch_seconds=60)


def login(cur, password=GOOD, email="ops@example.com", now=NOW, **kw):
    return svc.login(cur, email=email, password=password, source_ip="10.0.0.9", user_agent="UA/1",
                     settings=CFG, now=now, **kw)


class LoginTests(unittest.TestCase):
    def test_success_creates_hashed_session_resets_counters_and_audits(self):
        cur = FakeCursor([make_user(failed=3)])
        out = login(cur)
        self.assertTrue(out.ok)
        self.assertEqual(out.code, svc.OK)
        self.assertEqual(len(out.token), svc.SESSION_TOKEN_LENGTH)
        row = next(iter(cur.sessions.values()))
        self.assertEqual(row["token_hash"], svc.hash_token(out.token))
        self.assertNotIn(out.token, json.dumps({k: str(v) for k, v in row.items()}))
        self.assertEqual(out.expires_at, NOW + timedelta(hours=8))
        self.assertEqual(cur.user()["failed_login_count"], 0)
        self.assertEqual(cur.user()["last_login_at"], NOW)
        self.assertEqual(cur.actions(), ["auth.login_success"])
        self.assertEqual(out.principal.user_id, 1)

    def test_email_is_trimmed_and_case_insensitive(self):
        self.assertTrue(login(FakeCursor([make_user()]), email="  OPS@Example.COM ").ok)

    def test_wrong_password_counts_and_is_generic(self):
        cur = FakeCursor([make_user()])
        out = login(cur, password="wrong password here")
        self.assertEqual((out.ok, out.code), (False, svc.INVALID_CREDENTIALS))
        self.assertEqual(cur.user()["failed_login_count"], 1)
        self.assertEqual(cur.sessions, {})
        self.assertEqual(cur.actions(), ["auth.login_failed"])

    def test_unknown_email_is_the_same_answer_and_still_spends_hash_time(self):
        cur = FakeCursor([make_user()])
        with mock.patch.object(svc, "verify_password", wraps=svc.verify_password) as spy:
            out = login(cur, email="nobody@example.com")
        self.assertEqual((out.ok, out.code), (False, svc.INVALID_CREDENTIALS))
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(cur.user()["failed_login_count"], 0)

    def test_an_attempted_non_email_is_never_stored_in_the_audit_row(self):
        cur = FakeCursor([make_user()])
        login(cur, email="my secret password 123")
        self.assertIsNone(cur.audit[0][2])

    def test_sso_only_user_cannot_sign_in_with_a_password(self):
        user = make_user(provider="oidc", password_hash=None)
        user["external_subject"] = "sub-1"
        cur = FakeCursor([user])
        with mock.patch.object(svc, "verify_password", wraps=svc.verify_password) as spy:
            out = login(cur)
        self.assertEqual(out.code, svc.INVALID_CREDENTIALS)
        self.assertEqual(spy.call_count, 1)

    def test_oversized_password_is_rejected_without_hashing_it(self):
        cur = FakeCursor([make_user()])
        out = login(cur, password="x" * 5000)
        self.assertEqual(out.code, svc.INVALID_CREDENTIALS)

    def test_rehashes_an_old_hash_after_a_successful_login(self):
        salt = b"0123456789abcdef"
        old = "$".join(["scrypt", str(2 ** 14), "8", "1", passwords.base64.b64encode(salt).decode(),
                        passwords.base64.b64encode(passwords._scrypt(GOOD, salt, 2 ** 14, 8, 1, 32)).decode()])
        cur = FakeCursor([make_user(password_hash=old)])
        self.assertTrue(passwords.needs_rehash(old))
        self.assertTrue(login(cur).ok)
        self.assertFalse(passwords.needs_rehash(cur.user()["password_hash"]))
        self.assertTrue(passwords.verify_password(GOOD, cur.user()["password_hash"]))


class LockoutTests(unittest.TestCase):
    def fail_times(self, cur, n, start=NOW):
        out = None
        for i in range(n):
            out = login(cur, password="wrong password here", now=start + timedelta(seconds=i))
        return out

    def test_fifth_failure_locks_the_account(self):
        cur = FakeCursor([make_user()])
        self.assertEqual(self.fail_times(cur, 4).code, svc.INVALID_CREDENTIALS)
        out = login(cur, password="wrong password here", now=NOW + timedelta(seconds=4))
        self.assertEqual((out.code, out.retry_after), (svc.ACCOUNT_LOCKED, 15 * 60))
        self.assertEqual(cur.user()["locked_until"], NOW + timedelta(seconds=4, minutes=15))
        self.assertIn("auth.account_locked", cur.actions())

    def test_correct_password_is_refused_while_locked_and_the_lock_is_not_extended(self):
        cur = FakeCursor([make_user()])
        self.fail_times(cur, 5)
        locked_until = cur.user()["locked_until"]
        with mock.patch.object(svc, "verify_password") as spy:
            out = login(cur, now=NOW + timedelta(minutes=5))
        self.assertEqual(out.code, svc.ACCOUNT_LOCKED)
        self.assertEqual(out.retry_after, int((locked_until - (NOW + timedelta(minutes=5))).total_seconds()))
        spy.assert_not_called()
        self.assertEqual(cur.user()["locked_until"], locked_until)
        self.assertEqual(cur.sessions, {})

    def test_after_the_lock_expires_the_right_password_works_and_resets(self):
        cur = FakeCursor([make_user()])
        self.fail_times(cur, 5)
        out = login(cur, now=NOW + timedelta(minutes=16))
        self.assertTrue(out.ok)
        self.assertEqual((cur.user()["failed_login_count"], cur.user()["locked_until"]), (0, None))

    def test_after_the_lock_expires_a_wrong_password_starts_a_fresh_window(self):
        cur = FakeCursor([make_user()])
        self.fail_times(cur, 5)
        out = login(cur, password="wrong password here", now=NOW + timedelta(minutes=16))
        self.assertEqual(out.code, svc.INVALID_CREDENTIALS)
        self.assertEqual(cur.user()["failed_login_count"], 1)

    def test_success_resets_a_partial_count(self):
        cur = FakeCursor([make_user()])
        self.fail_times(cur, 3)
        self.assertTrue(login(cur, now=NOW + timedelta(minutes=1)).ok)
        self.assertEqual(cur.user()["failed_login_count"], 0)


class AccountStateTests(unittest.TestCase):
    def test_pending_disabled_and_expired_are_refused_after_a_correct_password(self):
        cases = [("pending", None, svc.ACCOUNT_PENDING), ("disabled", None, svc.ACCOUNT_DISABLED),
                 ("active", NOW - timedelta(seconds=1), svc.ACCOUNT_EXPIRED),
                 ("active", NOW, svc.ACCOUNT_EXPIRED)]
        for status, expires, code in cases:
            with self.subTest(status=status, expires=expires):
                cur = FakeCursor([make_user(status=status, expires_at=expires, failed=2)])
                out = login(cur)
                self.assertEqual((out.ok, out.code, out.token), (False, code, None))
                self.assertEqual(cur.sessions, {})
                self.assertEqual(cur.actions(), ["auth.login_rejected"])
                self.assertEqual(cur.user()["failed_login_count"], 0)

    def test_a_wrong_password_never_reveals_the_account_state(self):
        for status in ("pending", "disabled"):
            cur = FakeCursor([make_user(status=status)])
            self.assertEqual(login(cur, password="wrong password here").code, svc.INVALID_CREDENTIALS)

    def test_session_never_outlives_the_account(self):
        cur = FakeCursor([make_user(expires_at=NOW + timedelta(hours=1))])
        out = login(cur)
        self.assertEqual(out.expires_at, NOW + timedelta(hours=1))


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.token = "A" * 43
        self.cur = FakeCursor([make_user()])
        self.sid = self.cur.add_session(self.token, last_seen=NOW)

    def resolve(self, token=None, now=NOW):
        return svc.resolve_session(self.cur, token or self.token, settings=CFG, now=now)

    def test_valid_session_resolves_to_the_user(self):
        p = self.resolve()
        self.assertEqual((p.kind, p.user_id, p.email, p.session_id), ("user", 1, "ops@example.com", self.sid))

    def test_last_seen_is_only_touched_once_a_minute(self):
        self.resolve(now=NOW + timedelta(seconds=30))
        self.assertEqual(self.cur.sessions[self.sid]["last_seen_at"], NOW)
        self.resolve(now=NOW + timedelta(seconds=61))
        self.assertEqual(self.cur.sessions[self.sid]["last_seen_at"], NOW + timedelta(seconds=61))

    def test_malformed_tokens_never_touch_the_database(self):
        for bad in (None, "", "short", "A" * 42, "A" * 44, "!" * 43, 12345):
            self.assertIsNone(svc.resolve_session(self.cur, bad, settings=CFG, now=NOW))
        self.assertEqual(self.cur.sql_log, [])

    def test_unknown_token_is_rejected(self):
        self.assertIsNone(self.resolve("B" * 43))

    def test_expired_session_is_rejected(self):
        self.assertIsNone(self.resolve(now=NOW + timedelta(hours=8, seconds=1)))

    def test_revoked_session_is_rejected(self):
        self.cur.sessions[self.sid]["revoked_at"] = NOW
        self.assertIsNone(self.resolve())

    def test_disabling_the_user_cuts_off_an_existing_session_at_once(self):
        self.cur.user()["status"] = "disabled"
        self.assertIsNone(self.resolve())

    def test_a_user_who_expired_after_login_is_cut_off(self):
        self.cur.user()["expires_at"] = NOW + timedelta(minutes=10)
        self.assertIsNotNone(self.resolve(now=NOW + timedelta(minutes=9)))
        self.assertIsNone(self.resolve(now=NOW + timedelta(minutes=10)))

    def test_revoke_session_signs_out_once_and_audits(self):
        self.assertTrue(svc.revoke_session(self.cur, self.token, source_ip="10.0.0.9", now=NOW))
        self.assertIsNone(self.resolve())
        self.assertFalse(svc.revoke_session(self.cur, self.token, now=NOW))
        self.assertEqual(self.cur.actions(), ["auth.logout"])
        self.assertFalse(svc.revoke_session(self.cur, "bad", now=NOW))

    def test_revoke_user_sessions_signs_out_everywhere(self):
        self.cur.add_session("C" * 43, last_seen=NOW)
        self.assertEqual(svc.revoke_user_sessions(self.cur, 1, now=NOW), 2)
        self.assertIsNone(self.resolve())
        self.assertIsNone(self.resolve("C" * 43))

    def test_expired_sessions_are_purged_at_login(self):
        old = self.cur.add_session("D" * 43, created=NOW - timedelta(days=3), expires=NOW - timedelta(days=2))
        self.assertTrue(login(self.cur).ok)
        self.assertNotIn(old, self.cur.sessions)


class SettingsTests(unittest.TestCase):
    def test_bad_values_fall_back_to_safe_defaults(self):
        s = svc.AuthSettings.from_env({"ANZMA_LOGIN_MAX_FAILURES": "0", "ANZMA_LOGIN_LOCK_MINUTES": "abc",
                                       "ANZMA_SESSION_HOURS": "-4"})
        self.assertEqual((s.max_failures, s.lock_minutes, s.session_hours), (5, 15, 8))
        s = svc.AuthSettings.from_env({"ANZMA_LOGIN_MAX_FAILURES": "3", "ANZMA_SESSION_HOURS": "12"})
        self.assertEqual((s.max_failures, s.session_hours), (3, 12))


if __name__ == "__main__":
    unittest.main()
