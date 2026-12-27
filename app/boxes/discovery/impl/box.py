"""The Discovery box implementation (private): the engine's pure functions around the DB box's store, one transaction per run."""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from time import perf_counter
from typing import Any, Mapping, Sequence

from app.boxes.db import api as db_api
from app.boxes.db.api import OPERATIONAL_ERRORS, ConnectionProvider, DbUnavailable
from app.boxes.discovery.errors import DiscoveryError
from app.boxes.discovery.impl import adapter, engine, site
from app.boxes.discovery.impl.attempts import Attempts
from app.boxes.discovery.impl.qualify import qualify
from app.boxes.discovery.types import (MAX_LABEL_LENGTH, MAX_NODES, STATUS_ACTIVE, STATUS_MISSING, VIEWS, DiscoveryRun, DiscoveryState, DiscoveryTree, Gap, RawNode, RunDiff,
                                       SourceHealth, TreeNode)

logger = logging.getLogger("anzma.discovery")
DB_ERRORS = (*OPERATIONAL_ERRORS, DbUnavailable)
EVIDENCE_ORIGINS = ("live_customer_site", "lab_restored_backup")
MAX_USER_ID = 2**63 - 1    # BIGINT


def _not_found(code: str, message: str) -> DiscoveryError:
    return DiscoveryError(404, code, message)


def _raw(row: dict[str, Any]) -> RawNode:
    return RawNode(row["external_id"], row["parent_external_id"], row["vendor_type"], row["name"], row["path"], row["point_count"],
                   row["listing_complete"], row.get("labels"))


def _tree(row: dict[str, Any]) -> TreeNode:
    return TreeNode(row["external_id"], row["parent_external_id"], row["kind"], row["confidence"], row["status"], tuple(row["gap_reasons"]),
                    row["vendor_type"], row["name"], row["path"], row["point_count"], row.get("labels"))


def _run(source_code: str, row: dict[str, Any]) -> DiscoveryRun:
    return DiscoveryRun(row["run_id"], source_code, row["created_at"], row["complete"], row["node_count"], row["new_count"],
                        row["changed_count"], row["missing_count"], row["gap_count"], row["returned_count"], row["test_data"])


def _user_id(value: Any) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_USER_ID:
        raise DiscoveryError(422, "DECIDED_BY_INVALID", "The user id must be a whole number, 1 or more.")


def _row(node: Any) -> dict[str, Any]:
    return dict(vars(node))


class DiscoveryImpl:
    def __init__(self, db: ConnectionProvider, contract_version: str, inventory_store: Any = None, gateway: Any = None,
                 source_map: Sequence[tuple[str, str, str]] = (), accept_test_data: bool = False, asset_sync: Any = None):
        self.db = db
        self._asset_sync = asset_sync   # None = this install creates no assets
        self._accept_test_data = accept_test_data
        self._creating = threading.Lock()   # assumes one api process; more workers need a database advisory lock
        self._version = contract_version
        self._seen = None if accept_test_data else False   # which runs readers may see: all, or live data only
        # discover_now / retry / state / due selection (step 2b.10); gateway or store None = runtime link not configured
        self._attempts = Attempts(gateway, inventory_store, source_map, self.run_discovery_from_inventory, self._last_run,
                                 accept_test_data=accept_test_data)

    @contextmanager
    def _session(self):
        """(connection, cursor) with the schema checked; a database failure is a typed 503 without driver text. Leaving the
        block without commit rolls back."""
        try:
            conn = self.db.connection()
            try:
                with conn.cursor() as cur:
                    if not db_api.discovery_schema_ready(cur):
                        raise DiscoveryError(503, "DISCOVERY_SCHEMA_NOT_APPLIED", "Apply database migrations 027 to 033 before using discovery.")
                    yield conn, cur
            finally:
                conn.close()
        except DB_ERRORS as exc:
            logger.warning("discovery database error: %s", type(exc).__name__)
            raise DiscoveryError(503, "SERVICE_UNAVAILABLE", "The database is unavailable.") from None

    @staticmethod
    def _source_id(cur, source_code: str) -> int:
        source_id = db_api.find_source_id(cur, source_code) if isinstance(source_code, str) and 1 <= len(source_code) <= 64 else None
        if source_id is None:
            raise _not_found("SOURCE_NOT_FOUND", "The source was not found.")
        return source_id

    def _store(self, conn, cur, source_id: int, source_code: str, nodes: Sequence[RawNode],
               unmapped_points: Mapping[str, int] | None, test_data: bool = False, complete: bool = True) -> DiscoveryRun:
        engine.validate_nodes(nodes)
        db_api.lock_discovery_source(cur, source_id)
        previous = db_api.recent_discovery_runs(cur, source_id, 1, test_data)   # test data is never compared with live
        before = [_raw(r) for r in db_api.discovery_raw_nodes(cur, previous[0]["run_id"])] if previous else []
        earlier = [_tree(r) for r in db_api.discovery_tree_nodes(cur, previous[0]["run_id"])] if previous else []
        complete = complete and all(n.listing_complete for n in nodes)   # an empty partial listing has no node to say so
        known, unmapped = list(nodes), dict(unmapped_points or {})
        if not complete:
            known = engine.keep_unlisted(nodes, before)
            if len(known) > MAX_NODES:   # nothing expires, so storing it would make the building's tree unreadable for good
                raise DiscoveryError(422, "TOO_MANY_NODES", f"The listing and the items kept from earlier runs exceed {MAX_NODES} nodes.")
            listed = {n.external_id for n in nodes}
            unmapped.update({n.external_id: 1 for n in earlier if n.external_id not in listed and "unmapped_points" in n.gap_reasons})
        tree = engine.carry_missing(engine.build_tree(known, unmapped), earlier)
        diff = engine.diff_nodes(before, known, {n.external_id for n in earlier if n.status == STATUS_MISSING})
        counts = engine.run_counts(tree, diff, complete=complete)
        made = db_api.insert_discovery_run(cur, source_id, counts, counts["complete"], test_data)
        db_api.insert_discovery_nodes(cur, made["run_id"], [_row(n) for n in known], [_row(n) for n in tree])
        db_api.insert_discovery_audit(cur, made["run_id"], engine.audit_entry(made["run_id"], counts))
        self._number(cur, source_id, test_data, made["run_id"], tree)
        flagged = {n.external_id for n in nodes if (n.labels or {}).get("safety") is True}
        if flagged:
            flagged -= {r["external_id"] for r in db_api.discovery_item_settings(cur, source_id, test_data) if r["safety_confirmed_by"]}
        if flagged:   # safety items no person checked: counts only
            db_api.insert_discovery_audit(cur, made["run_id"], {"actor": "discovery", "action": "safety_flagged",
                                                                "message": engine.AUDIT_MESSAGE + " (safety item)", "counts": {"safety": len(flagged)}})
        conn.commit()
        engine.log_run(made["run_id"], counts)
        return DiscoveryRun(made["run_id"], source_code, made["created_at"], counts["complete"], counts["nodes"], counts["new"],
                            counts["changed"], counts["missing"], counts["gaps"], counts["returned"], test_data)

    @staticmethod
    def _number(cur, source_id: int, test_data: bool, run_id: int, tree: Sequence[TreeNode]) -> None:
        """A building or floor the client did not number gets one Anzma number, once: the source's next free one."""
        places = [n for n in tree if n.labels and n.labels["role"] in ("building", "floor")]
        if not places:
            return
        given = {r["external_id"]: r["assigned_number"] for r in db_api.discovery_item_settings(cur, source_id, test_data) if r["assigned_number"]}
        new = [n for n in places if not n.labels.get("number") and n.external_id not in given]
        client = {n.labels["number"].strip() for n in places if n.labels.get("number")}
        last = max((int(v) for v in given.values()), default=0)
        for n in new:
            last += 1
            while str(last) in client:
                last += 1
            db_api.save_discovery_item_setting(cur, source_id, test_data, n.external_id, {"assigned_number": str(last)})
        if new:
            db_api.insert_discovery_audit(cur, run_id, {"actor": "discovery", "action": "numbers_assigned", "message": "numbers assigned by discovery",
                                                        "counts": {"numbers": len(new)}})

    def _visible_run(self, cur, source_code: str, confirmed: Mapping[str, int] | None = None):
        """(source id, newest visible run row or None). ``confirmed`` (a caller who does not hold every building): the run ids the
        one-building rule was checked against; a source that is not in it, or has a newer run since, is "not found"."""
        source_id = self._source_id(cur, source_code)
        runs = db_api.recent_discovery_runs(cur, source_id, 1, self._seen)
        run = runs[0] if runs else None
        if confirmed is not None and (run is None or confirmed.get(source_code) != run["run_id"]):
            raise _not_found("SOURCE_NOT_FOUND", "The source was not found.")
        return source_id, run

    def _load(self, cur, source_codes, confirmed: Mapping[str, int] | None = None):
        """(run headers, [(source_code, tree nodes, settings)]) of the newest visible runs, refused before loading when too large. A
        placement whose parent's run holds the other kind of data (test / live) than the item's is left out."""
        found = [(code, *self._visible_run(cur, code, confirmed)) for code in sorted(set(source_codes))]
        # counted from the run headers, before any node is loaded
        if sum(run["node_count"] + run["missing_count"] for _, _, run in found if run) > MAX_NODES:
            raise DiscoveryError(422, "SITE_TOO_LARGE", f"The building lists more than {MAX_NODES} items; one tree cannot show them.")
        kinds = {code: run["test_data"] for code, _, run in found if run}
        heads, sources = [], []
        for code, source_id, run in found:
            heads.append({"source_code": code, **{k: (run or {}).get(k) for k in ("run_id", "created_at", "complete", "test_data")}})
            if run:
                nodes = [_tree(r) for r in db_api.discovery_tree_nodes(cur, run["run_id"])]
                settings = {r["external_id"]: r if kinds.get(r["parent_source"], run["test_data"]) == run["test_data"]
                            else {**r, "parent_source": None, "parent_external_id": None}
                            for r in db_api.discovery_item_settings(cur, source_id, run["test_data"])}
                sources.append((code, nodes, settings))
        return heads, sources

    def _site(self, cur, source_codes) -> dict:
        heads, sources = self._load(cur, source_codes)
        return {"test_data": any(h["test_data"] for h in heads), "sources": heads, **site.build_site(sources)}

    def site_tree(self, source_codes) -> dict:
        with self._session() as (_, cur):
            return self._site(cur, source_codes)

    def _item(self, cur, source_code: str, external_id: str, confirmed: Mapping[str, int] | None):
        """(source id, newest visible run row, node, stored setting or {}) of one item, with the source locked; 404 when unknown."""
        db_api.lock_discovery_source(cur, self._source_id(cur, source_code))
        source_id, run = self._visible_run(cur, source_code, confirmed)   # re-checked under the lock
        node = next((n for n in map(_tree, db_api.discovery_tree_nodes(cur, run["run_id"])) if n.external_id == external_id), None) if run else None
        if node is None:
            raise _not_found("ITEM_NOT_FOUND", "The item was not found.")
        setting = next((r for r in db_api.discovery_item_settings(cur, source_id, run["test_data"]) if r["external_id"] == external_id), {})
        return source_id, run, node, setting

    def place_item(self, source_code, external_id, user_id, *, site_sources, parent_source=None, parent_external_id=None, system=None,
                   confirmed=None) -> dict:
        _user_id(user_id)
        if parent_external_id is None and system is None:
            if parent_source is None:
                raise DiscoveryError(422, "NOTHING_TO_CHANGE", "Give a floor or room, or a system.")
            raise DiscoveryError(422, "PLACEMENT_INVALID", "parent_source needs parent_external_id.")
        if system is not None and not (isinstance(system, str) and system.strip() and system.isprintable() and len(system) <= MAX_LABEL_LENGTH):
            raise DiscoveryError(422, "PLACEMENT_INVALID", f"system must be printable text of at most {MAX_LABEL_LENGTH} characters.")
        with self._session() as (conn, cur):
            source_id, run, node, setting = self._item(cur, source_code, external_id, confirmed)
            role = (node.labels or {}).get("role")
            if role not in ("room", "device") or (system is not None and role != "device"):
                raise DiscoveryError(409, "ITEM_NOT_PLACEABLE", "Only a room or device can be placed; only a device has a system.")
            values = {}
            if parent_external_id is not None:
                psource = parent_source or source_code
                parent = None
                if psource in site_sources:   # the sources of this Core building that the caller may see
                    _, other = self._visible_run(cur, psource, confirmed)
                    if other and other["test_data"] == run["test_data"]:   # test and live data never mix in a setting
                        rows = db_api.discovery_tree_nodes(cur, other["run_id"])
                        parent = next((n for n in map(_tree, rows) if n.external_id == parent_external_id), None)
                allowed = ("floor",) if role == "room" else ("floor", "room")
                if parent is None or parent.status != STATUS_ACTIVE or (parent.labels or {}).get("role") not in allowed:
                    raise DiscoveryError(409, "PARENT_INVALID", "The parent is not a floor or room of this building.")
                _, loaded = self._load(cur, {*site_sources, source_code}, confirmed)
                if site.sits_under(loaded, (psource, parent_external_id), (source_code, external_id)):
                    raise DiscoveryError(409, "PARENT_INVALID", "The parent sits under this item.")
                if (setting.get("parent_source"), setting.get("parent_external_id")) != (psource, parent_external_id):
                    values = {"parent_source_id": self._source_id(cur, psource), "parent_external_id": parent_external_id}
            if system is not None and system != setting.get("system"):
                used = [self._visible_run(cur, code, confirmed) for code in sorted({*site_sources, source_code})]   # all re-checked first
                if not any(db_api.discovery_has_system(cur, sid, run["test_data"], r["run_id"], system)
                           for sid, r in used if r and r["test_data"] == run["test_data"]):
                    raise DiscoveryError(422, "SYSTEM_UNKNOWN", "The building has no system with this name.")
                values["system"] = system
            if not values:
                raise DiscoveryError(422, "NOTHING_TO_CHANGE", "The item is already placed like this.")
            db_api.save_discovery_item_setting(cur, source_id, run["test_data"], external_id, {**values, "placed_by": user_id})
            db_api.insert_discovery_audit(cur, run["run_id"], {"actor": f"user:{user_id}", "action": "item_placed", "message": "item placed by user",
                                                               "counts": {"user_id": user_id, "external_id": external_id, **values}})
            conn.commit()
            now = {**setting, **values, **({"parent_source": parent_source or source_code} if "parent_external_id" in values else {})}
            if now.get("parent_source") not in (source_code, *site_sources):   # say nothing about a source the caller cannot see
                now = {**now, "parent_source": None, "parent_external_id": None}
        self._create_after(source_code, user_id, drain=False)   # a person is waiting: one replay call per source
        return {"source": source_code, "external_id": external_id,
                **{k: now.get(k) for k in ("parent_source", "parent_external_id", "system")}}

    def confirm_safety(self, source_code, external_id, user_id, *, confirmed=None) -> dict:
        _user_id(user_id)
        with self._session() as (conn, cur):
            source_id, run, node, setting = self._item(cur, source_code, external_id, confirmed)
            if (node.labels or {}).get("safety") is not True or setting.get("safety_confirmed_by"):
                raise DiscoveryError(422, "NOTHING_TO_CHANGE", "The item has no unconfirmed safety flag.")
            db_api.save_discovery_item_setting(cur, source_id, run["test_data"], external_id, {"safety_confirmed_by": user_id})
            db_api.insert_discovery_audit(cur, run["run_id"], {"actor": f"user:{user_id}", "action": "safety_confirmed",
                                                               "message": "safety confirmed by user",
                                                               "counts": {"user_id": user_id, "external_id": external_id}})
            conn.commit()
            return {"source": source_code, "external_id": external_id, "safety_confirmed": True}

    def run_discovery_from_nodes(self, source_code, nodes, *, unmapped_points=None) -> DiscoveryRun:
        engine.validate_nodes(nodes)   # refuse bad input before any connection is opened
        with self._session() as (conn, cur):
            run = self._store(conn, cur, self._source_id(cur, source_code), source_code, nodes, unmapped_points)
        self._create_after(source_code)
        return run

    def run_discovery_from_inventory(self, source_code, *, evidence_origin="live_customer_site") -> DiscoveryRun:
        if evidence_origin not in EVIDENCE_ORIGINS:
            raise DiscoveryError(422, "EVIDENCE_ORIGIN_INVALID", "evidence_origin must be live_customer_site or lab_restored_backup.")
        with self._session() as (conn, cur):
            source_id = self._source_id(cur, source_code)
            snap = db_api.latest_snapshot(cur, source_id, evidence_origin)
            if snap is None:
                raise _not_found("NO_INVENTORY", "The source has no stored inventory snapshot.")
            nodes, unmapped = adapter.nodes_from_inventory(db_api.inventory_nodes(cur, source_id, snap["snapshot_pk"]),
                                                           complete=snap["complete"])
            run = self._store(conn, cur, source_id, source_code, nodes, unmapped, evidence_origin != "live_customer_site",
                              complete=snap["complete"])
        self._create_after(source_code)
        return run

    def create_assets(self, source_code, *, user_id=None) -> dict:
        with self._creating:   # read and write as one step: an older reading must not overwrite a newer placement
            return self._create_assets(source_code, user_id)

    def _create_assets(self, source_code: str, user_id: int | None) -> dict:
        if self._asset_sync is None:
            raise DiscoveryError(503, "ASSET_CREATION_OFF", "This install does not create assets.")
        with self._session() as (_, cur):
            self._source_id(cur, source_code)
            heads, sources = self._load(cur, db_api.building_source_codes(cur, source_code))
            live = db_api.live_discovery_run_exists(cur)
        found = qualify(sources, test_sources={h["source_code"] for h in heads if h["test_data"]},
                        test_switch=self._accept_test_data, live_run_exists=live)
        report = {"sources": [], "devices": [{**f, "outcome": "not_linked"} for f in found]}
        stopped = None
        for head in heads:   # the discovery transaction is over: inside it, a test-data sync would wait on itself
            code = head["source_code"]
            entry = {"source_code": code, "run_id": head["run_id"], "test_data": head["test_data"],
                     "error": None if head["run_id"] else "NO_DISCOVERY_RUN", "counts": None}
            report["sources"].append(entry)
            if head["complete"] is False:   # what is missing may be a second building, and a link can never be removed
                for d in report["devices"]:
                    if d["source_code"] == code and d["reason"] is None:
                        d["reason"] = "listing_incomplete"
            ready = [d for d in report["devices"] if d["source_code"] == code and d["reason"] is None]
            if not ready:
                continue
            if stopped:
                for d in ready:
                    d.update(outcome="not_tried", reason=stopped)
                continue
            try:
                out = self._asset_sync.sync_assets(code, [d["device"] for d in ready], test_data=head["test_data"], user_id=user_id)
            except Exception as exc:   # the Ingestion error, duck-typed; its text is never logged
                entry["error"] = getattr(exc, "code", None) or type(exc).__name__
                logger.warning("asset creation for source %s failed: %s", code, entry["error"])
                for d in ready:
                    d.update(outcome="refused", reason=entry["error"])
                if getattr(exc, "status", None) == 503:   # the database or the table lock: the next source would wait just as long
                    stopped = entry["error"]
                continue
            entry["counts"] = out["counts"]
            logger.info("assets of source %s: %s", code, out["counts"])
            for d, result in zip(ready, out["devices"]):
                d.update(outcome=result["outcome"], reason=result["reason"])
        return report

    def _create_after(self, source_code: str, user_id: int | None = None, *, drain: bool = True) -> None:
        """After a committed run or placement. A failure changes neither; the next run or placement tries again."""
        if self._asset_sync is None:
            return
        try:
            report = self.create_assets(source_code, user_id=user_id)
        except Exception as exc:
            logger.warning("asset creation after discovery of %s failed: %s", source_code, getattr(exc, "code", None) or type(exc).__name__)
            return
        self._replay([s["source_code"] for s in report["sources"] if s["run_id"]], drain)   # not in create_assets: the preview writes nothing

    def _replay(self, source_codes: list[str], drain: bool) -> None:
        """Records refused while their id had no link. Every source, so that ids linked by hand are picked up too. ``drain``:
        call again until a call finds nothing (each call is bounded and marks what it did)."""
        for code in source_codes:
            try:
                while True:
                    out = self._asset_sync.replay_unresolved(code, accept_test_data=self._accept_test_data)
                    if not (out["accepted"] or out["duplicate"] or out["rejected"]):
                        break
                    logger.info("replay of source %s: accepted %d, duplicate %d, rejected %d", code, out["accepted"], out["duplicate"],
                                out["rejected"])
                    if not drain:
                        break
            except Exception as exc:   # its text is never logged
                logger.warning("replay for source %s failed: %s", code, getattr(exc, "code", None) or type(exc).__name__)
                if getattr(exc, "status", None) == 503:
                    return

    def latest_tree(self, source_code, view="physical") -> DiscoveryTree:
        if view not in VIEWS:
            raise DiscoveryError(422, "VIEW_INVALID", "view must be one of: " + ", ".join(VIEWS) + ".")
        with self._session() as (_, cur):
            runs = db_api.recent_discovery_runs(cur, self._source_id(cur, source_code), 1, self._seen)
            if not runs:
                raise _not_found("NO_DISCOVERY_RUN", "The source has no discovery run yet.")
            nodes = [_tree(r) for r in db_api.discovery_tree_nodes(cur, runs[0]["run_id"])]
            return DiscoveryTree(_run(source_code, runs[0]), tuple(engine.logical_view(source_code, nodes) if view == "logical" else nodes), view)

    def diff_runs(self, source_code, base_run_id=None, other_run_id=None) -> RunDiff:
        if (base_run_id is None) != (other_run_id is None):
            raise DiscoveryError(422, "RUN_SELECTION_INVALID", "Give both run ids or neither.")
        with self._session() as (_, cur):
            source_id = self._source_id(cur, source_code)
            if base_run_id is None:
                newest = db_api.recent_discovery_runs(cur, source_id, 1, self._seen)
                runs = db_api.recent_discovery_runs(cur, source_id, 2, newest[0]["test_data"]) if newest else []
                if len(runs) < 2:
                    raise _not_found("NO_DISCOVERY_RUN", "Two runs are needed to compare.")
                base_run_id, other_run_id = runs[1]["run_id"], runs[0]["run_id"]
            for run_id in (base_run_id, other_run_id):
                found = db_api.get_discovery_run(cur, source_id, run_id)
                if found is None or (found["test_data"] and self._seen is False):
                    raise _not_found("RUN_NOT_FOUND", "The run was not found.")
            gone = {r["external_id"] for r in db_api.discovery_tree_nodes(cur, base_run_id) if r["status"] == STATUS_MISSING}
            return engine.diff_nodes([_raw(r) for r in db_api.discovery_raw_nodes(cur, base_run_id)],
                                     [_raw(r) for r in db_api.discovery_raw_nodes(cur, other_run_id)], gone)

    def gaps(self, source_code) -> list[Gap]:
        return engine.gap_list(self.latest_tree(source_code).nodes)

    def _latest_run(self, source_code) -> DiscoveryRun | None:
        """The newest run's header only: no node is read."""
        with self._session() as (_, cur):
            runs = db_api.recent_discovery_runs(cur, self._source_id(cur, source_code), 1, self._seen)
            return _run(source_code, runs[0]) if runs else None

    def _last_run(self, source_code):
        run = self._latest_run(source_code)
        return (run.run_id, run.created_at) if run else None

    def single_building_run(self, source_code) -> int | None:
        with self._session() as (_, cur):
            runs = db_api.recent_discovery_runs(cur, self._source_id(cur, source_code), 1, self._seen)
            if not runs:
                return None
            unlabelled, buildings = db_api.discovery_label_counts(cur, runs[0]["run_id"])   # missing nodes are counted too
            return runs[0]["run_id"] if not unlabelled and buildings <= 1 else None

    def discover_now(self, source_code) -> DiscoveryRun:
        return self._attempts.discover_now(source_code)

    def discovery_state(self, source_code) -> DiscoveryState:
        return self._attempts.state(source_code)

    def source_health(self, source_code) -> SourceHealth:
        try:
            state = self.discovery_state(source_code)
        except Exception:   # never healthy on an unreadable state
            logger.exception("discovery state read failed")
            state = DiscoveryState("unverified", None, None, None, None, None, 0)
        run = self._latest_run(source_code)
        if run is None:
            return SourceHealth(state, False, None)
        return SourceHealth(state, state.status == "ok" and run.complete, run)

    def sources_due(self) -> list[str]:
        return self._attempts.sources_due()

    def run_due(self) -> dict[str, str]:
        return self._attempts.run_due()

    def health(self) -> dict:
        """Never raises; plain data; the message names the failure type only. Checks the discovery schema (027); a source whose discovery
        is retrying or failed makes the box ``degraded`` (counts only in the message)."""
        start = perf_counter()
        try:
            conn = self.db.connection(connect_timeout=2)
            try:
                with conn.cursor() as cur:
                    ready = db_api.discovery_schema_ready(cur)
            finally:
                conn.close()
            check = {"name": "schema", "ok": ready, "latency_ms": round((perf_counter() - start) * 1000, 1),
                     "message": "discovery schema applied" if ready else "migrations 027 to 033 not applied"}
        except Exception as exc:
            check = {"name": "schema", "ok": False, "latency_ms": None, "message": type(exc).__name__}
        checks, status = [check], "ok" if check["ok"] else "down"
        failed, retrying = self._attempts.counts()
        if failed or retrying:
            checks.append({"name": "sources", "ok": False, "latency_ms": None, "message": f"discovery failed: {failed}, retrying: {retrying}"})
            status = "degraded" if status == "ok" else status
        return {"box": "discovery", "status": status, "contract_version": self._version, "checks": checks}
