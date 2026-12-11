import unittest
import os
from datetime import timedelta
from unittest import mock

from app.boxes.identity.impl import account_tokens as tokens, auth_service
from app.boxes.identity.impl.passwords import verify_password
from tests.unit.auth_fakes import NOW


class Cursor:
    def __init__(self):
        self.row = None
        self.calls = []
        self.token_row = None
        self.user_update = None
        self.used_at = None
        self.revoked_sibling_params = None

    def execute(self, sql, params=None):
        params = params or ()
        q = " ".join(sql.split())
        self.calls.append((q, params))
        self.row = None
        if q.startswith("SELECT t.account_token_id"):
            if self.token_row and self.token_row["token_hash"] == params[0]:
                self.row = dict(self.token_row)
        elif q.startswith("INSERT INTO account_tokens"):
            self.token_row = {"user_id": params[0], "purpose": params[1], "token_hash": params[2],
                              "created_at": params[3], "expires_at": params[4], "used_at": None,
                              "revoked_at": None, "account_token_id": 1}
        elif q.startswith("UPDATE users SET password_hash"):
            self.user_update = params
        elif q.startswith("UPDATE account_tokens SET used_at"):
            self.used_at = params[0]
            if self.token_row:
                self.token_row["used_at"] = params[0]
        elif q.startswith("UPDATE account_tokens SET revoked_at=%s WHERE user_id=%s AND purpose='password_reset'"):
            self.revoked_sibling_params = params
        elif q == "UPDATE account_tokens SET revoked_at=%s WHERE user_id=%s AND purpose=%s AND used_at IS NULL AND revoked_at IS NULL":
            if self.token_row and self.token_row["user_id"] == params[1] and self.token_row["purpose"] == params[2]:
                self.token_row["revoked_at"] = params[0]
        elif q == "UPDATE user_sessions SET revoked_at = %s WHERE user_id = %s AND revoked_at IS NULL RETURNING session_id":
            pass
        elif q.startswith("INSERT INTO audit_log"):
            pass
        else:
            raise AssertionError(f"Unmodelled SQL: {q}")

    def fetchone(self):
        return self.row

    def fetchall(self):
        return []


class AccountTokenUnitTests(unittest.TestCase):
    def test_issued_invitation_is_256_bit_and_only_sha256_is_persisted(self):
        cur = Cursor()
        issued = tokens.issue(cur, user_id=7, purpose="invite", created_by=2, now=NOW)
        self.assertEqual(len(issued.raw_token), 43)
        self.assertEqual(cur.token_row["token_hash"], auth_service.hash_token(issued.raw_token))
        self.assertNotEqual(cur.token_row["token_hash"], issued.raw_token)
        self.assertEqual(issued.expires_at - NOW, timedelta(hours=72))

    def test_invite_is_activated_once_and_replay_is_rejected(self):
        cur = Cursor()
        issued = tokens.issue(cur, user_id=7, purpose="invite", created_by=2, now=NOW)
        cur.token_row.update(email="new@example.test", status="pending")
        user_id = tokens.accept(cur, raw_token=issued.raw_token, password="correct horse battery",
                                purpose="invite", now=NOW + timedelta(minutes=1))
        self.assertEqual(user_id, 7)
        self.assertEqual(cur.used_at, NOW + timedelta(minutes=1))
        self.assertTrue(verify_password("correct horse battery", cur.user_update[0]))
        self.assertEqual(cur.user_update[1:], ("invite", 7))
        with self.assertRaises(tokens.AccountTokenError):
            tokens.accept(cur, raw_token=issued.raw_token, password="correct horse battery",
                          purpose="invite", now=NOW + timedelta(minutes=2))

    def test_expired_and_malformed_tokens_are_rejected_without_password_echo(self):
        cur = Cursor()
        with self.assertRaises(tokens.AccountTokenError) as malformed:
            tokens.accept(cur, raw_token="bad", password="correct horse battery", purpose="invite", now=NOW)
        self.assertEqual(malformed.exception.code, "ACCOUNT_TOKEN_INVALID")
        issued = tokens.issue(cur, user_id=7, purpose="invite", created_by=2, now=NOW)
        cur.token_row.update(email="new@example.test", status="pending")
        with self.assertRaises(tokens.AccountTokenError):
            tokens.accept(cur, raw_token=issued.raw_token, password="correct horse battery", purpose="invite",
                          now=issued.expires_at + timedelta(seconds=1))

    def test_resend_revokes_old_open_invite_before_creating_replacement(self):
        cur = Cursor()
        old = tokens.issue(cur, user_id=7, purpose="invite", created_by=2, now=NOW)
        old_hash = auth_service.hash_token(old.raw_token)
        new = tokens.issue(cur, user_id=7, purpose="invite", created_by=2, now=NOW + timedelta(minutes=1))
        self.assertNotEqual(old_hash, auth_service.hash_token(new.raw_token))
        self.assertEqual(sum(1 for q, _ in cur.calls if q.startswith("UPDATE account_tokens SET revoked_at")), 2)

    def test_invalid_expiry_rejected(self):
        with self.assertRaises(tokens.AccountTokenError):
            tokens.issue(Cursor(), user_id=1, purpose="invite", created_by=1,
                         expires_at=NOW - timedelta(seconds=1), now=NOW)

    def test_invitation_and_reset_lifetimes_have_separate_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            invitation = tokens.issue(Cursor(), user_id=7, purpose="invite", created_by=2, now=NOW)
            reset = tokens.issue(Cursor(), user_id=7, purpose="password_reset", created_by=None, now=NOW)
        self.assertEqual(invitation.expires_at - NOW, timedelta(hours=72))
        self.assertEqual(reset.expires_at - NOW, timedelta(minutes=30))

    def test_reset_consumption_revokes_sibling_links_and_user_sessions(self):
        cur = Cursor()
        issued = tokens.issue(cur, user_id=7, purpose="password_reset", created_by=None, now=NOW)
        cur.token_row.update(email="user@example.test", status="active")
        tokens.accept(cur, raw_token=issued.raw_token, password="correct horse battery",
                      purpose="password_reset", now=NOW + timedelta(minutes=1))
        self.assertEqual(cur.revoked_sibling_params, (NOW + timedelta(minutes=1), 7, 1))
        self.assertIn(("UPDATE user_sessions SET revoked_at = %s WHERE user_id = %s AND revoked_at IS NULL RETURNING session_id",
                       (NOW + timedelta(minutes=1), 7)), cur.calls)


if __name__ == "__main__":
    unittest.main()
