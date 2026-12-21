"""source_health (Discovery 1.6.0): the single ``healthy`` rule as a truth table. The real box with its reads replaced by plain data (no database)."""
import itertools
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # tests/ (for fakes.*)
from app.boxes.discovery import api  # noqa: E402
from app.boxes.discovery.api import DiscoveryError, DiscoveryRun, DiscoveryState, DiscoveryTree, SourceHealth  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from fakes.discovery import NOW, FakeDiscovery  # noqa: E402

STATES = ("never_run", "retrying", "failed", "unverified", "ok")


def box(status, complete=True, *, run=True, proposals=True, degraded=False, state_fails=False):
    b = api.discovery_box(FakeDb())

    def state(_):
        if state_fails:
            raise RuntimeError("boom")
        return DiscoveryState(status, 1, None, None, None, None, 0)

    def tree(_, view="physical"):
        if not run:
            raise DiscoveryError(404, "NO_DISCOVERY_RUN", "none")
        return DiscoveryTree(DiscoveryRun(1, "S1", NOW, complete, 0, 0, 0, 0, 0), (), view)

    def props(_, st=None):
        if not proposals:
            raise DiscoveryError(404, "NO_CLASSIFICATION", "none")
        return []

    b.discovery_state, b.latest_tree, b.proposals = state, tree, props
    b.health = lambda: {"checks": [{"name": "classification", "ok": not degraded}, {"name": "sources", "ok": False}]}   # "sources" never counts
    return b


@pytest.mark.parametrize("status,complete,cls", list(itertools.product(STATES, (True, False), ("not_run", "ok", "degraded"))))
def test_truth_table_healthy_only_when_ok_complete_and_classification_ok(status, complete, cls):
    h = box(status, complete, proposals=cls != "not_run", degraded=cls == "degraded").source_health("S1")
    assert isinstance(h, SourceHealth) and h.classification == cls and h.discovery.status == status
    assert h.healthy is (status == "ok" and complete and cls == "ok") and h.run.complete is complete


def test_never_run_source_is_not_healthy_and_has_no_run():
    h = box("never_run", run=False).source_health("S1")
    assert (h.healthy, h.run, h.classification, h.discovery.status) == (False, None, "not_run", "never_run")


def test_state_read_failure_is_unverified_never_healthy():
    h = box("ok", state_fails=True).source_health("S1")
    assert (h.healthy, h.discovery.status) == (False, "unverified")


def test_other_errors_propagate():
    b = box("ok")
    b.proposals = lambda *_: (_ for _ in ()).throw(DiscoveryError(503, "SERVICE_UNAVAILABLE", "down"))
    with pytest.raises(DiscoveryError) as exc:
        b.source_health("S1")
    assert exc.value.code == "SERVICE_UNAVAILABLE"


def test_fake_answers_the_same_shape():
    h = FakeDiscovery().source_health("S1")
    assert (h.healthy, h.run, h.classification) == (False, None, "not_run")
