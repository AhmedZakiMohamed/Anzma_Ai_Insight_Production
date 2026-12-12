"""G-103: the scripts' shared fail-closed PGPASSWORD rule."""
import pytest

from scripts._pg import MESSAGE, pg_password


def test_password_wins_blank_is_local_only_otherwise_it_fails_closed():
    assert pg_password({"PGPASSWORD": "s"}) == "s"
    assert pg_password({"ANZMA_ENVIRONMENT": "local"}) == ""
    for env in ({}, {"PGPASSWORD": ""}, {"ANZMA_ENVIRONMENT": "development"}):
        with pytest.raises(SystemExit) as exc:
            pg_password(env)
        assert exc.value.code == MESSAGE
    with pytest.raises(ValueError):
        pg_password({}, fail=lambda m: (_ for _ in ()).throw(ValueError(m)))

def test_freshness_job_missing_password_raises_valueerror_with_message():
    from scripts import freshness_job
    env = {"PGHOST": "h", "PGPORT": "5432", "PGDATABASE": "d", "PGUSER": "u"}
    with pytest.raises(ValueError, match="PGPASSWORD is not set"):
        freshness_job.connect_from_env(env)
