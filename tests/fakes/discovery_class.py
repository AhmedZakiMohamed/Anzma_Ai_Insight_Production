"""In-memory stand-in for the DB box's classification functions (migration 029), on top of ``MemoryStore``. ``reads`` records the
read-only Core reads (there is no Core write function in the DB box for Discovery to call)."""
from __future__ import annotations

from fakes.discovery import NOW, MemoryStore

NAMES = ("discovery_class_schema_ready", "decided_proposals", "source_building_id", "building_assets", "insert_class_run", "insert_proposals", "latest_class_run",
         "class_proposals", "lock_proposal", "set_proposal_state", "prune_class_runs")


class ClassStore(MemoryStore):
    def __init__(self, assets=(), building_id=7, class_schema_ready=True, **kw):
        super().__init__(**kw)
        self.assets, self.building_id, self.class_schema_ready = list(assets), building_id, class_schema_ready
        self.class_runs, self.proposals, self.reads, self.ids = [], [], [], {"run": 0, "proposal": 0}

    def apply(self, monkeypatch):
        from app.boxes.db import api
        super().apply(monkeypatch)
        for name in NAMES:
            monkeypatch.setattr(api, name, getattr(self, name))
        return self

    def discovery_class_schema_ready(self, cur):
        return self.class_schema_ready

    def source_building_id(self, cur, source_id):
        self.reads.append("source_building_id")
        return self.building_id

    def building_assets(self, cur, building_id):
        self.reads.append("building_assets")
        return list(self.assets)

    def insert_class_run(self, cur, source_id, run_id, building_id, multi_building, counts):
        self.ids["run"] += 1
        run = {"class_run_id": self.ids["run"], "source_id": source_id, "run_id": run_id, "created_at": NOW, "building_id": building_id,
               "multi_building": multi_building, "node_count": counts["nodes"], "auto_approved_count": counts["auto_approved"],
               "needs_review_count": counts["needs_review"]}
        self.class_runs.append(run)
        return {"class_run_id": run["class_run_id"], "created_at": NOW}

    def insert_proposals(self, cur, class_run_id, rows):
        for r in rows:
            self.ids["proposal"] += 1
            self.proposals.append({"decided_by": None, "decided_at": None, **r, "proposal_id": self.ids["proposal"], "class_run_id": class_run_id})

    def latest_class_run(self, cur, source_id):
        return next((r for r in reversed(self.class_runs) if r["source_id"] == source_id), None)

    def class_proposals(self, cur, class_run_id, state):
        return [p for p in self.proposals if p["class_run_id"] == class_run_id and state in (None, p["state"])]

    def lock_proposal(self, cur, proposal_id):
        p = next((p for p in self.proposals if p["proposal_id"] == proposal_id), None)
        return None if p is None else {**p, "run_id": next(r["run_id"] for r in self.class_runs if r["class_run_id"] == p["class_run_id"])}

    def decided_proposals(self, cur, class_run_id):
        return [p for p in self.proposals if p["class_run_id"] == class_run_id and p["state"] in ("approved", "rejected")]

    def set_proposal_state(self, cur, proposal_id, state, decided_by):
        p = next(p for p in self.proposals if p["proposal_id"] == proposal_id)
        if p["state"] != "needs_review":   # the real UPDATE has WHERE state = 'needs_review'
            return {}
        p.update(state=state, decided_by=decided_by, decided_at=NOW)
        return p

    def prune_class_runs(self, cur, source_id, keep):
        mine = [r["class_run_id"] for r in self.class_runs if r["source_id"] == source_id]
        gone = set(mine[:-keep]) if len(mine) > keep else set()
        self.proposals = [p for p in self.proposals if p["class_run_id"] not in gone]
        self.class_runs = [r for r in self.class_runs if r["class_run_id"] not in gone]
