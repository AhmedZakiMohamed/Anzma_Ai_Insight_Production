"""In-memory stand-ins for the users / user_sessions / audit_log tables, shared by the auth unit tests.

FakeCursor answers exactly the statements app.boxes.identity.impl.auth_service issues (matched against its SQL_* constants),
so a test fails loudly if the service starts sending an SQL statement the fake does not model.
"""
from datetime import datetime, timedelta, timezone

from app.boxes.identity.impl import auth_service as svc
from app.boxes.identity.impl.passwords import hash_password

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def norm(sql):
    return " ".join(sql.split())


def make_user(user_id=1, email="ops@example.com", password="correct horse battery", status="active",
              expires_at=None, provider="local", password_hash="__hash__", failed=0, locked_until=None):
    if password_hash == "__hash__":
        password_hash = hash_password(password) if provider == "local" else None
    return {"user_id": user_id, "email": email, "display_name": "Ops User", "password_hash": password_hash,
            "auth_provider": provider, "status": status, "expires_at": expires_at,
            "failed_login_count": failed, "locked_until": locked_until}


class FakeCursor:
    def __init__(self, users=()):
        self.users = {u["user_id"]: dict(u) for u in users}
        self.sessions = {}        # session_id -> row
        self.audit = []           # (action, user_id, email, detail-json, ip)
        self.sql_log = []
        self._next = 1
        self._row = None
        self._rows = []

    # -- helpers for assertions
    def user(self, user_id=1):
        return self.users[user_id]

    def actions(self):
        return [a[0] for a in self.audit]

    def add_session(self, token, user_id=1, created=NOW, last_seen=None, expires=None, revoked=None):
        sid = self._next
        self._next += 1
        self.sessions[sid] = {"session_id": sid, "user_id": user_id, "token_hash": svc.hash_token(token),
                              "created_at": created, "last_seen_at": last_seen or created,
                              "expires_at": expires or created + timedelta(hours=8), "revoked_at": revoked}
        return sid

    # -- DB-API surface
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows

    def execute(self, sql, params=None):
        q, p = norm(sql), params or ()
        self.sql_log.append(q)
        self._row, self._rows = None, []
        if q == norm(svc.SQL_SELECT_USER):
            found = [u for u in self.users.values() if u["email"] == p[0]]
            self._row = dict(found[0]) if found else None
        elif q == norm(svc.SQL_SELECT_USER_BY_ID):
            u = self.users.get(p[0])
            self._row = dict(u) if u else None
        elif q == norm(svc.SQL_SET_PASSWORD):
            self.users[p[1]].update(password_hash=p[0], failed_login_count=0, locked_until=None)
        elif q == norm(svc.SQL_REVOKE_OTHER_SESSIONS):
            for r in self.sessions.values():
                if r["user_id"] == p[1] and r["session_id"] != p[2] and r["revoked_at"] is None:
                    r["revoked_at"] = p[0]
                    self._rows.append({"session_id": r["session_id"]})
        elif q == norm(svc.SQL_SET_FAILURES):
            self.users[p[2]].update(failed_login_count=p[0], locked_until=p[1])
        elif q == norm(svc.SQL_LOGIN_SUCCESS):
            self.users[p[1]].update(failed_login_count=0, locked_until=None, last_login_at=p[0])
        elif q == norm(svc.SQL_REHASH):
            self.users[p[1]]["password_hash"] = p[0]
        elif q == norm(svc.SQL_PURGE_SESSIONS):
            for sid in [s for s, r in self.sessions.items() if r["expires_at"] < p[0]]:
                del self.sessions[sid]
        elif q == norm(svc.SQL_INSERT_SESSION):
            sid = self._next
            self._next += 1
            self.sessions[sid] = {"session_id": sid, "user_id": p[0], "token_hash": p[1], "created_at": p[2],
                                  "last_seen_at": p[3], "expires_at": p[4], "revoked_at": None,
                                  "source_ip": p[5], "user_agent": p[6]}
            self._row = {"session_id": sid}
        elif q == norm(svc.SQL_SELECT_SESSION):
            for r in self.sessions.values():
                if r["token_hash"] == p[0] and r["revoked_at"] is None:
                    u = self.users[r["user_id"]]
                    self._row = {"session_id": r["session_id"], "last_seen_at": r["last_seen_at"],
                                 "session_expires_at": r["expires_at"], "user_id": u["user_id"],
                                 "email": u["email"], "display_name": u["display_name"], "status": u["status"],
                                 "user_expires_at": u["expires_at"]}
        elif q == norm(svc.SQL_TOUCH_SESSION):
            self.sessions[p[1]]["last_seen_at"] = p[0]
        elif q == norm(svc.SQL_REVOKE_SESSION):
            for r in self.sessions.values():
                if r["token_hash"] == p[1] and r["revoked_at"] is None:
                    r["revoked_at"] = p[0]
                    self._row = {"user_id": r["user_id"]}
        elif q == norm(svc.SQL_REVOKE_USER_SESSIONS):
            for r in self.sessions.values():
                if r["user_id"] == p[1] and r["revoked_at"] is None:
                    r["revoked_at"] = p[0]
                    self._rows.append({"session_id": r["session_id"]})
        elif q == norm(svc.SQL_AUDIT):
            self.audit.append((p[2], p[0], p[1], p[4], p[5]))
        else:
            raise AssertionError(f"FakeCursor does not model this SQL: {q[:90]}")


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor
        self.commits = 0
        self.closed = False

    def cursor(self):
        return self._cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        self.closed = True
