import unittest

from app.adapters.database import db_adapter as da
from scripts.apply_migrations import _connect_with_retry, _validate_target


class ApplyMigrationsGuardTests(unittest.TestCase):
    def _validate(self, host, **overrides):
        options = {
            "allow_host_target": None,
            "yes": False,
            "dry_run": False,
            "inside_container": False,
        }
        options.update(overrides)
        return _validate_target(host, "anzma", **options)

    def test_local_aliases_refused_without_matching_override(self):
        for host in ("localhost", "127.0.0.1", "[::1]", "host.docker.internal"):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "Refusing local host target"):
                self._validate(host, yes=True)

    def test_local_target_requires_exact_database_override(self):
        with self.assertRaisesRegex(ValueError, "exactly match PGDATABASE"):
            self._validate("localhost", allow_host_target="other", yes=True)
        with self.assertRaisesRegex(ValueError, "Non-container.*requires --yes"):
            self._validate("localhost", allow_host_target="anzma")
        self.assertIsNone(self._validate("localhost", allow_host_target="anzma", yes=True))

    def test_container_target_keeps_existing_invocation_compatible(self):
        self.assertIsNone(self._validate("db", inside_container=True))

    def test_host_execution_requires_confirmation_except_dry_run(self):
        with self.assertRaisesRegex(ValueError, "requires --yes"):
            self._validate("db")
        self.assertIsNone(self._validate("db", dry_run=True))
        self.assertIsNone(self._validate("db", yes=True))


class ConnectRetryTests(unittest.TestCase):
    """The runner waits for a database that is still starting instead of failing the install."""

    def test_retries_until_the_database_accepts_connections(self):
        attempts, slept = [], []

        def connect():
            attempts.append(1)
            if len(attempts) < 3:
                raise da.DatabaseUnavailable("connection refused")
            return "conn"

        self.assertEqual(_connect_with_retry(connect, timeout_seconds=30, delay_seconds=2, sleep=slept.append,
                                             clock=lambda: 0.0), "conn")
        self.assertEqual(len(attempts), 3)
        self.assertEqual(slept, [2, 2])

    def test_gives_up_after_the_timeout_with_the_last_error(self):
        now = [0.0]

        def connect():
            raise da.DatabaseUnavailable("connection refused")

        def sleep(seconds):
            now[0] += seconds

        with self.assertRaisesRegex(da.DatabaseUnavailable, "refused"):
            _connect_with_retry(connect, timeout_seconds=10, delay_seconds=2, sleep=sleep, clock=lambda: now[0])
        self.assertGreaterEqual(now[0], 10)


if __name__ == "__main__":
    unittest.main()
