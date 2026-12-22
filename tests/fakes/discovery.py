"""Fakes for the Discovery box: ``FakeDiscovery`` (the DiscoveryAPI for other boxes' tests and the contract test) and
``MemoryStore`` (an in-memory stand-in for the DB box's discovery functions, so the real box code runs with no database)."""
from __future__ import annotations

from datetime import datetime, timezone

from app.boxes.discovery.api import ClassificationRun, DiscoveryError, DiscoveryRun, DiscoveryState, DiscoveryTree, Proposal, RunDiff, SourceHealth

CONTRACT_VERSION = "1.10.0"
NOW = datetime(2026, 12, 17, tzinfo=timezone.utc)
RUN = DiscoveryRun(1, "fake", NOW, True, 0, 0, 0, 0, 0)


class FakeDiscovery:
    """Records every call and answers canned data. ``fail_with`` (a DiscoveryError) is raised instead of answering;
    ``down=True`` makes health() report down."""

    def __init__(self, *, fail_with: Exception | None = None, down: bool = False):
        self.fail_with, self.down, self.calls = fail_with, down, []

    def _go(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        if self.fail_with is not None:
            raise self.fail_with

    def run_discovery_from_nodes(self, source_code, nodes, *, unmapped_points=None):
        self._go("run_discovery_from_nodes", source_code, nodes, unmapped_points=unmapped_points)
        return RUN

    def run_discovery_from_inventory(self, source_code, *, evidence_origin="live_customer_site"):
        self._go("run_discovery_from_inventory", source_code, evidence_origin=evidence_origin)
        return RUN

    def latest_tree(self, source_code, view="physical"):
        self._go("latest_tree", source_code, view)
        return DiscoveryTree(RUN, (), view)

    def diff_runs(self, source_code, base_run_id=None, other_run_id=None):
        self._go("diff_runs", source_code, base_run_id, other_run_id)
        return RunDiff((), (), ())

    def gaps(self, source_code):
        self._go("gaps", source_code)
        return []

    def classify_latest(self, source_code):
        self._go("classify_latest", source_code)
        return ClassificationRun(1, 1, source_code, NOW, 1, False, 0, 0, 0)

    def latest_classification(self, source_code):
        self._go("latest_classification", source_code)
        return ClassificationRun(1, 1, source_code, NOW, 1, False, 0, 0, 0)

    def single_building_run(self, source_code):
        self._go("single_building_run", source_code)
        return 1

    def site_tree(self, source_codes):
        self._go("site_tree", source_codes)
        return {"test_data": False, "sources": [], "buildings": [], "systems": [], "needs_placing": [], "unlabelled": []}

    def place_item(self, source_code, external_id, user_id, *, site_sources, parent_source=None, parent_external_id=None, system=None,
                   confirmed=None):
        self._go("place_item", source_code, external_id, user_id, site_sources=site_sources, parent_source=parent_source,
                 parent_external_id=parent_external_id, system=system, confirmed=confirmed)
        return {"source": source_code, "external_id": external_id, "parent_source": parent_source,
                "parent_external_id": parent_external_id, "system": system}

    def confirm_safety(self, source_code, external_id, user_id, *, confirmed=None):
        self._go("confirm_safety", source_code, external_id, user_id, confirmed=confirmed)
        return {"source": source_code, "external_id": external_id, "safety_confirmed": True}

    def proposals(self, source_code, state=None):
        self._go("proposals", source_code, state)
        return []

    def decide(self, proposal_id, approve, decided_by):
        self._go("decide", proposal_id, approve, decided_by)
        return Proposal(proposal_id, "x", "unknown", 0.0, "fake", "approved" if approve else "rejected", False, (), (), decided_by, NOW)

    def discover_now(self, source_code):
        self._go("discover_now", source_code)
        return RUN

    def discovery_state(self, source_code):
        self._go("discovery_state", source_code)
        return DiscoveryState("never_run", None, None, None, None, None, 0)

    def source_health(self, source_code):
        self._go("source_health", source_code)
        return SourceHealth(DiscoveryState("never_run", None, None, None, None, None, 0), False, "not_run", None)

    def sources_due(self):
        self._go("sources_due")
        return []

    def run_due(self):
        self._go("run_due")
        return {}

    def health(self) -> dict:
        return {"box": "discovery", "status": "down" if self.down else "ok", "contract_version": CONTRACT_VERSION,
                "checks": [{"name": "schema", "ok": not self.down, "latency_ms": None, "message": "fake"}]}


class MemoryStore:
    """Replaces the DB box functions the Discovery box calls. ``sources``: source_code -> source_id. ``snapshots``:
    source_id -> (snapshot dict, inventory rows). Everything is kept per run, nothing is ever removed."""

    def __init__(self, sources=None, snapshots=None, schema_ready=True):
        self.sources, self.snapshots, self.schema_ready = dict(sources or {"S1": 1}), dict(snapshots or {}), schema_ready
        self.runs, self.raw, self.tree, self.audits, self.commits = [], {}, {}, [], 0
        self.settings = {}   # (source_id, test_data, external_id) -> setting columns (migration 033)

    def apply(self, monkeypatch):
        from app.boxes.db import api
        for name in ("discovery_schema_ready", "find_source_id", "lock_discovery_source", "recent_discovery_runs", "get_discovery_run",
                     "insert_discovery_run", "insert_discovery_nodes", "insert_discovery_audit", "discovery_raw_nodes",
                     "discovery_tree_nodes", "latest_snapshot", "inventory_nodes",
                     "discovery_label_counts", "discovery_item_settings", "save_discovery_item_setting",
                     "discovery_has_system"):
            monkeypatch.setattr(api, name, getattr(self, name))
        return self

    def discovery_schema_ready(self, cur):
        return self.schema_ready

    def find_source_id(self, cur, code):
        return self.sources.get(code)

    def lock_discovery_source(self, cur, source_id):
        pass

    def insert_discovery_run(self, cur, source_id, counts, complete, test_data=False):
        run = {"run_id": len(self.runs) + 1, "source_id": source_id, "created_at": NOW, "complete": complete,
               "node_count": counts["nodes"], "new_count": counts["new"], "changed_count": counts["changed"],
               "missing_count": counts["missing"], "gap_count": counts["gaps"], "returned_count": counts["returned"], "test_data": test_data}
        self.runs.append(run)
        return {"run_id": run["run_id"], "created_at": NOW}

    def insert_discovery_nodes(self, cur, run_id, raw_nodes, tree_nodes):
        self.raw[run_id], self.tree[run_id] = list(raw_nodes), list(tree_nodes)

    def insert_discovery_audit(self, cur, run_id, entry):
        self.audits.append((run_id, entry))

    def recent_discovery_runs(self, cur, source_id, limit, test_data=None):
        return [r for r in reversed(self.runs) if r["source_id"] == source_id and test_data in (None, r["test_data"])][:limit]

    def get_discovery_run(self, cur, source_id, run_id):
        return next((r for r in self.runs if r["source_id"] == source_id and r["run_id"] == run_id), None)

    def discovery_raw_nodes(self, cur, run_id):
        return self.raw[run_id]

    def discovery_tree_nodes(self, cur, run_id):
        return self.tree[run_id]

    def discovery_label_counts(self, cur, run_id):
        labels = [n.get("labels") for n in self.tree[run_id]]
        return sum(x is None for x in labels), sum(x is not None and x["role"] == "building" for x in labels)

    def discovery_item_settings(self, cur, source_id, test_data):
        codes = {i: c for c, i in self.sources.items()}
        return [{"external_id": ext, "parent_source": codes.get(v.get("parent_source_id")),
                 **{k: v.get(k) for k in ("parent_external_id", "system", "safety_confirmed_by", "assigned_number")}}
                for (sid, kind, ext), v in self.settings.items() if (sid, kind) == (source_id, test_data)]

    def discovery_has_system(self, cur, source_id, test_data, run_id, system):
        stored = {k[2]: v.get("system") for k, v in self.settings.items() if k[:2] == (source_id, test_data)}
        return any(n["status"] == "active" and (n.get("labels") or {}).get("role") == "device"
                   and (stored.get(n["external_id"]) or n["labels"]["system"]) == system for n in self.tree[run_id])

    def save_discovery_item_setting(self, cur, source_id, test_data, external_id, values):
        self.settings.setdefault((source_id, test_data, external_id), {}).update(values)

    def latest_snapshot(self, cur, source_id, origin):
        found = self.snapshots.get(source_id)
        return None if found is None else found[0]

    def inventory_nodes(self, cur, source_id, snapshot_pk):
        return self.snapshots[source_id][1]
