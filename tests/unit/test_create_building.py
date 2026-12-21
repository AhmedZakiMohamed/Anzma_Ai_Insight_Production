"""scripts/create_building.py with a fake cursor (no database), and the static checks of the schema/seed split."""
from pathlib import Path

import pytest

from scripts.create_building import BuildingError, create_building

ROOT = Path(__file__).resolve().parents[2]


class FakeCursor:
    """Holds the buildings table as a list of (name, code); answers the three statements the script runs."""
    def __init__(self, rows=()):
        self.rows, self.inserted, self._result = list(rows), [], None

    def execute(self, sql, params=()):
        if sql.startswith("SELECT name FROM buildings WHERE building_code"):
            self._result = next(({"name": n} for n, c in self.rows if c == params[0]), None)
        elif sql.startswith("SELECT building_code FROM buildings WHERE name"):
            self._result = next(({"building_code": c} for n, c in self.rows if n == params[0]), None)
        elif sql.startswith("INSERT INTO buildings"):
            self.inserted.append(params)
        else:
            raise AssertionError(f"unexpected statement: {sql}")

    def fetchone(self):
        return self._result


def test_a_new_building_is_inserted_once():
    cur = FakeCursor()
    assert create_building(cur, code="SITE-A", name="  Head Office ") is True
    assert cur.inserted == [("Head Office", "SITE-A")]


def test_the_same_code_and_name_again_is_a_no_op():
    cur = FakeCursor([("Head Office", "SITE-A")])
    assert create_building(cur, code="SITE-A", name="Head Office") is False
    assert cur.inserted == []


def test_the_same_code_with_another_name_is_refused():
    cur = FakeCursor([("Head Office", "SITE-A")])
    with pytest.raises(BuildingError):
        create_building(cur, code="SITE-A", name="Other")
    assert cur.inserted == []


def test_a_name_that_belongs_to_another_code_is_refused():
    cur = FakeCursor([("Head Office", "SITE-A")])
    with pytest.raises(BuildingError):
        create_building(cur, code="SITE-B", name="Head Office")
    assert cur.inserted == []


@pytest.mark.parametrize("code", ["", " ", "-x", ".x", "a b", "a/b", "a;DROP", "x" * 65, "é", None])
def test_a_bad_code_is_refused_before_any_statement(code):
    cur = FakeCursor()
    with pytest.raises(BuildingError):
        create_building(cur, code=code, name="Head Office")
    assert cur.inserted == [] and cur._result is None


@pytest.mark.parametrize("name", ["", "   ", None, "n" * 201])
def test_a_bad_name_is_refused(name):
    with pytest.raises(BuildingError):
        create_building(FakeCursor(), code="SITE-A", name=name)


# ---- the schema/seed split of db/init and the compose files that load it (text checks, no database) ----
def _read(path):
    return (ROOT / path).read_text(encoding="utf-8")


DEMO_TABLES = ("buildings", "locations", "assets", "telemetry_records", "event_records")


@pytest.mark.parametrize("table", DEMO_TABLES)
def test_the_schema_file_inserts_no_demo_rows(table):
    assert f"INSERT INTO {table}" not in _read("db/init/anzma_schema.sql")


@pytest.mark.parametrize("table", DEMO_TABLES)
def test_the_seed_file_holds_the_demo_rows(table):
    assert f"INSERT INTO {table}" in _read("db/init/anzma_demo_seed.sql")


@pytest.mark.parametrize("table", ("system_types", "metric_types", "event_types", "metric_type_system_compat", "event_type_system_compat"))
def test_the_reference_rows_stay_in_the_schema_file_only(table):
    assert f"INSERT INTO {table}" in _read("db/init/anzma_schema.sql")
    assert f"INSERT INTO {table}" not in _read("db/init/anzma_demo_seed.sql")


def test_the_base_compose_loads_the_schema_and_no_seed():
    base = _read("deploy/compose/docker-compose.yml")
    assert "anzma_schema.sql:/docker-entrypoint-initdb.d/01a-schema.sql" in base
    assert "demo_seed" not in base and "anzma_schema_and_seed" not in base


def test_the_overlay_loads_the_seed_between_the_schema_and_the_first_migration():
    overlay = _read("deploy/compose/docker-compose.demo-seed.yml")
    assert "anzma_demo_seed.sql:/docker-entrypoint-initdb.d/01b-demo-seed.sql" in overlay
    assert "01a-schema.sql" < "01b-demo-seed.sql" < "02-incidents.sql"   # byte order; the names differ at a letter, so punctuation rules cannot change it


def test_the_runner_and_the_demo_load_the_seed_unless_told_not_to():
    runner = _read("scripts/test/run_integration.sh")
    assert 'ANZMA_RUNNER_NO_SEED:-}" = 1 ] || FILES+=(-f deploy/compose/docker-compose.demo-seed.yml)' in runner
    assert "docker-compose.demo-seed.yml" in _read("scripts/install_demo.ps1")
    assert "docker-compose.demo-seed.yml" in _read("tests/e2e/test_runtime_core_e2e.py")
