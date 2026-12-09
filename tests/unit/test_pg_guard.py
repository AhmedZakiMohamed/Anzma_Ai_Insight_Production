"""R3-15 guard matrix (tests/integration/pg_guard.py): no database, no Docker.

Covers: the host rule (PGHOST/PGPORT explicit, port 18000-19999) and the single in-container exception
(PGHOST=db, PGPORT=5432, inside a container, random marker equal in two env vars). Uses the in_container= injection.
"""
from __future__ import annotations

import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integration"))
import pg_guard  # noqa: E402

TOKEN = "0123456789abcdef0123456789abcdef"
OTHER = "fedcba9876543210fedcba9876543210"


def env(host="db", port="5432", marker=TOKEN, confirm=TOKEN):
    values = {"PGHOST": host, "PGPORT": port}
    if marker is not None:
        values[pg_guard.RUNNER_MARKER_ENV] = marker
    if confirm is not None:
        values[pg_guard.RUNNER_CONFIRM_ENV] = confirm
    return values


class RunnerMatrix(unittest.TestCase):
    def accepted(self, values, in_container):
        try:
            return pg_guard.disposable_pg_target(values, in_container=in_container)
        except RuntimeError:
            return None

    def test_valid_marker_in_container_on_db_5432_is_accepted(self):
        self.assertEqual(self.accepted(env(), True), ("db", 5432))
        self.assertTrue(pg_guard.is_isolated_runner(env(), in_container=True))

    def test_full_matrix_only_one_cell_is_accepted(self):
        markers = {"valid": (TOKEN, TOKEN), "missing": (None, None), "marker_only": (TOKEN, None),
                   "confirm_only": (None, TOKEN), "mismatch": (TOKEN, OTHER),
                   "fixed_string": ("anzma-boxes-it", "anzma-boxes-it"), "short_hex": ("abcd", "abcd"),
                   "upper_hex": (TOKEN.upper(), TOKEN.upper())}
        targets = {"db:5432": ("db", "5432"), "db:5433": ("db", "5433"), "localhost:5432": ("localhost", "5432"),
                   "127.0.0.1:5432": ("127.0.0.1", "5432"), "other:5432": ("other-db", "5432")}
        for (mname, (m, c)), (tname, (h, p)), in_container in itertools.product(
                markers.items(), targets.items(), (True, False)):
            expect_ok = mname == "valid" and tname == "db:5432" and in_container
            got = self.accepted(env(h, p, m, c), in_container)
            self.assertEqual(got is not None, expect_ok, f"marker={mname} target={tname} in_container={in_container}")

    def test_valid_marker_cannot_open_a_non_runner_target_in_a_container(self):
        for host, port in (("localhost", "5432"), ("db", "5433"), ("127.0.0.1", "5432"), ("db", "8000")):
            self.assertIsNone(self.accepted(env(host, port), True), (host, port))


class HostRule(unittest.TestCase):
    def refused(self, values):
        with self.assertRaises(RuntimeError) as ctx:
            pg_guard.disposable_pg_target(values, in_container=False)
        return str(ctx.exception)

    def test_unset_host_or_port_is_refused(self):
        self.assertIn("PGHOST and PGPORT", self.refused({}))
        self.assertIn("PGHOST and PGPORT", self.refused({"PGHOST": "127.0.0.1"}))
        self.assertIn("PGHOST and PGPORT", self.refused({"PGPORT": "18432"}))

    def test_non_integer_port_is_refused(self):
        self.assertIn("not an integer", self.refused({"PGHOST": "127.0.0.1", "PGPORT": "abc"}))

    def test_ports_outside_range_are_refused(self):
        for port in ("5432", "8000", "25443", "17999", "20000", "11434"):
            self.assertIn("outside 18000-19999", self.refused({"PGHOST": "127.0.0.1", "PGPORT": port}), port)

    def test_ports_inside_range_are_accepted(self):
        for port in ("18000", "18432", "19999"):
            self.assertEqual(pg_guard.disposable_pg_target({"PGHOST": "127.0.0.1", "PGPORT": port},
                                                           in_container=False), ("127.0.0.1", int(port)))

    def test_runner_marker_does_not_help_on_a_host(self):
        self.assertIn("outside", self.refused(env("db", "5432")))

    def test_is_isolated_runner_handles_bad_port(self):
        self.assertFalse(pg_guard.is_isolated_runner({"PGHOST": "db", "PGPORT": "x"}, in_container=True))
        self.assertFalse(pg_guard.is_isolated_runner({}, in_container=True))


if __name__ == "__main__":
    unittest.main()
