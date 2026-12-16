"""Operator CLI: ``python -m connectors.ebo_ews discover --out local_out/discovery.json``.

Writes assets and points to a LOCAL JSON file and prints ONLY counts. It never prints an id, a name or the host.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

from .client import ALLOWED_OPERATIONS, EwsError, ZeepEwsClient
from .config import ConfigError, EboConfig
from .connector import EboEwsConnector
from .diagnostics import DiagnosticRecorder, write_private_json
from .discovery import ITEM_BATCH
from . import mapping as site_mapping
from . import history_recover
from . import ops_probe
from . import runner
from . import probe as probes
from .ops_request import build_history_request, build_requests, build_single_value_request
from .inventory import DEFAULT_SOURCE_CODE, build_snapshot, write_snapshot
from connectors.sdk import InventoryValidationError

PAGE = 100
_KEY = re.compile(r"[a-z0-9_]{1,32}")


def _safe(key: object) -> str:
    """Counter keys come from the server (type names). Anything that is not a plain short token is shown as 'other'."""
    text = str(key).lower()
    return text if _KEY.fullmatch(text) else "other"


def _counts(title: str, counter: dict) -> None:
    merged: dict[str, float] = {}
    for key, value in counter.items():
        merged[_safe(key)] = merged.get(_safe(key), 0) + value
    print(f"{title}: " + (", ".join(f"{k}={v}" for k, v in sorted(merged.items())) or "none"))


_PATTERN = re.compile(r"[a-z_<> ]{1,100}")


def _patterns(counter: dict) -> None:
    """Redacted word shapes of vendor error messages (ids, paths, numbers and known site names already replaced by <x>)."""
    if not counter:
        print("error message patterns: none")
        return
    print("error message patterns (review before sharing):")
    for shape, count in sorted(counter.items(), key=lambda kv: -kv[1]):
        print(f"  {count} x {shape if _PATTERN.fullmatch(shape) else '(unprintable)'}")


def dry_run(config: EboConfig) -> int:
    print("DRY RUN: nothing is sent. A live run would call these read-only operations, in this order:")
    print("  endpoint: <scheme>://<host>:<port>/EcoStruxure/DataExchange (HTTP Digest SHA-256, TLS verify=" + str(config.verify_tls).lower() + ")")
    print("  1. GetWebServiceInformation" + (" (skipped: EBO_ROOT_ID is set)" if config.root_id else " (once, to find the root)"))
    print("  2. GetContainerItems, breadth first, %d container id(s) per request, then one retry per id that times out" % config.container_batch)
    print("  3. GetItems, %d ids per request, for the value items of each asset" % ITEM_BATCH)
    print("  GetEnums is allowlisted but not called in this phase.")
    print(f"  caps: max_nodes={config.max_nodes}, max_depth={config.max_depth}, request_delay={config.request_delay}s")
    print("  allowlist: " + ", ".join(sorted(ALLOWED_OPERATIONS)) + "; every other operation is refused in code.")
    print("  password: " + ("set" if os.environ.get("EBO_PASSWORD") else "NOT SET (required for a live run)"))
    return 0


def discover(config: EboConfig, out: Path, source_code: str = DEFAULT_SOURCE_CODE, diagnose_out: Path | None = None) -> int:
    connector = EboEwsConnector(config)
    recorder = DiagnosticRecorder() if diagnose_out else None
    if recorder:
        connector.set_diagnostics(recorder)
    try:
        return _discover(connector, out, source_code)
    finally:  # written even when the run stops early (e.g. an authentication failure), never printed
        if recorder:
            write_private_json(recorder.as_document(), diagnose_out)
            print(f"diagnostics: {len(recorder.records)} error record(s) written to the diagnostic file (0600), {recorder.dropped} dropped; request ledger: {len(recorder.requests)} request(s), {recorder.requests_dropped} dropped")
            for title, key in (("by operation", "by_operation"), ("by code", "by_code"), ("by phase", "by_phase")):
                _counts("diagnostic errors " + title, recorder.summary()[key])
            _counts("diagnostic errors by relation (prefix_relation)", {k.replace(":", "_"): v for k, v in recorder.summary()["by_relation"].items()})


def _discover(connector, out: Path, source_code: str) -> int:
    started = time.monotonic()
    assets, points, complete = [], [], True
    cursor = None
    while True:
        page = connector.discover_assets(cursor=cursor, limit=PAGE)
        assets.extend(page.items)
        complete = complete and page.complete
        cursor = page.next_cursor
        if cursor is None:
            break
    asset_complete = complete
    for asset in assets:
        cursor = None
        while True:
            page = connector.discover_points(asset.external_id, cursor=cursor, limit=PAGE)
            points.extend(page.items)
            complete = complete and page.complete
            cursor = page.next_cursor
            if cursor is None:
                break
    rep = connector.report
    try:
        snapshot = build_snapshot(assets, points, rep, discovery_complete=complete, source_code=source_code)
    except InventoryValidationError as exc:  # fixed texts only: never an id or a name; nothing is written
        print(f"inventory snapshot rejected, no file written: {exc}", file=sys.stderr)
        return 4
    write_snapshot(snapshot, out)
    complete = snapshot.complete
    print(f"wrote {len(assets)} assets and {len(points)} points to the output file; complete={str(complete).lower()}")
    _counts("assets by type", rep.assets_by_type)
    _counts("points by data type", rep.points_by_data_type)
    _counts("containers listed by type", rep.containers_by_type)
    _counts("skipped items", rep.skipped)
    _counts("incomplete reasons", rep.incomplete_reasons)
    _counts("error results by code", rep.error_codes)
    _counts("error ids not requested (prefix:relation)", {k.replace(":", "_"): v for k, v in rep.error_relations.items()})
    _patterns(rep.error_patterns)
    print(f"snapshot: {snapshot.contract_version}, blocking issues: {len(snapshot.blocking_issues)}, hash {snapshot.content_hash[7:19]}...")
    _counts("requests", rep.requests)
    print(f"nodes seen: {rep.nodes_seen}; retries: {rep.retries}; assets complete: {str(asset_complete).lower()}")
    print(f"request time: {rep.request_seconds:.1f}s (slowest {rep.max_request_seconds:.1f}s); wall time: {time.monotonic() - started:.1f}s")
    return 0 if complete else 3


def probe(args) -> int:
    """Capped read-only probes chosen by record index from a diagnostic file. Counts only on the terminal."""
    try:
        records, ledger = probes.load_document(args.diag_in)
        if args.list:
            print("\n".join(probes.describe_ranges(records) + probes.describe_ledger(ledger)) or "no records")
            return 0
        plans = probes.build_plan(records, args.probe or [], ledger)
    except probes.ProbeError as exc:
        print(f"probe configuration error: {exc}", file=sys.stderr)
        return 2
    if args.dry_run:
        print(f"DRY RUN: nothing is sent. {len(plans)} probe(s), at most {2 * len(plans)} GetContainerItems request(s) (one retry only after a TIMEOUT).")
        for n, p in enumerate(plans, 1):
            print(f"  probe {n}: " + (f"ledger request member, position {p.selector.split('@')[1]}" if p.source_code == "LEDGER" else f"source record kind {p.source_code.lower()}, mode {p.mode}") + ", one id")
        return 0
    if not args.probe_out:
        print("probe configuration error: --probe-out is required for a live probe", file=sys.stderr)
        return 2
    if args.probe_out.resolve() in {args.diag_in.resolve()}:
        print("probe configuration error: --probe-out must differ from --diag-in", file=sys.stderr)
        return 2
    if args.probe_out.exists() or args.probe_out.is_symlink():
        print("probe configuration error: --probe-out already exists; evidence is never overwritten, use a new file name", file=sys.stderr)
        return 2
    if not args.wsdl_file:
        print("probe configuration error: --wsdl-file (the SAVED WSDL) is required for a live probe; it is never fetched", file=sys.stderr)
        return 2
    if args.wsdl_file.is_symlink() or not args.wsdl_file.is_file():
        print("probe configuration error: --wsdl-file must be an existing regular file", file=sys.stderr)
        return 2
    config = EboConfig.from_env()  # only a live probe needs the connection settings
    results = probes.run_probes(ZeepEwsClient(config, wsdl_file=args.wsdl_file), plans, request_delay=config.request_delay)
    write_private_json({"format": probes.PROBE_FORMAT, "sensitive": True,
                        "note": "Contains real ids from the source system. Keep local; never commit or share.",
                        "results": results}, args.probe_out)
    summary = probes.summarize(results)
    print(f"probe: {summary['requests_sent']} request(s) sent; results written to the probe file (0600)")
    _counts("probe outcomes", summary["by_outcome"])
    print(f"items returned: {summary['items_returned']}; stray errors: {summary['stray_errors']}")
    return 1 if "auth_failed" in summary["by_outcome"] else 0


def wsdl_shape(config: EboConfig | None, wsdl_file: Path | None = None) -> int:
    """Print the request/response STRUCTURE (names, types, occurrence) of the allowlisted and phase-2 read operations. No data,
    no SOAP call. With ``wsdl_file`` the structure comes from a SAVED WSDL and nothing touches the network."""
    if wsdl_file is not None:
        from .client import describe_wsdl_file
        print("\n".join(describe_wsdl_file(wsdl_file)))
        return 0
    print("\n".join(ZeepEwsClient(config).describe_wsdl()))
    return 0


def _load(args):
    mapping = site_mapping.load_mapping(args.mapping)
    snapshot = site_mapping.load_snapshot(args.inventory)
    return mapping, snapshot


def mapping_check(args) -> int:
    """Offline: validate the mapping and cross-check it against the inventory snapshot. Prints counts and entry numbers, never ids."""
    try:
        mapping, snapshot = _load(args)
    except site_mapping.MappingError as exc:
        print(f"mapping rejected: {exc}", file=sys.stderr)
        return 2
    problems = site_mapping.check_against_inventory(mapping, snapshot)
    print(f"mapping: {len(mapping.points)} point(s), {len(mapping.alarm_sources)} alarm source(s); origin={mapping.origin}; digest {mapping.digest[7:19]}...")
    print(f"review: {'APPROVED for this content' if mapping.approved else 'NOT approved for this content (draft, wrong approver, or changed after approval)'}")
    for line in problems:
        print(f"  problem: {line}")
    print(f"inventory cross-check: {len(problems)} problem(s)")
    return 0 if not problems else 3


def mapping_gaps_cmd(args) -> int:
    """Offline: discovered-but-unmapped inventory. Counts on the terminal; detail (real ids) only in a local 0600 file."""
    try:
        mapping, snapshot = _load(args)
    except site_mapping.MappingError as exc:
        print(f"mapping rejected: {exc}", file=sys.stderr)
        return 2
    counts, detail = site_mapping.mapping_gaps(mapping, snapshot)
    for key, value in counts.to_mapping().items():
        print(f"{key}: {value}")
    if args.out:
        ops_probe.ensure_local_out(args.out)
        write_private_json({"format": "ebo-ews-mapping-gaps/1", "sensitive": True, "counts": counts.to_mapping(), "detail": detail}, args.out)
        print("detail written to the local file (0600)")
    return 0


def ops_probe_cmd(args) -> int:
    """Operational probe. DRY RUN by default; --execute needs a separate explicit approval from Ahmed Zaki and verified WSDL shapes.
    With --history-from-recovery the probe is HISTORY ONLY: one GetHistory request for the recovered history item, nothing else."""
    history_only = args.history_from_recovery is not None
    single = args.single_value_index is not None
    try:
        from datetime import datetime, timezone
        if single:
            if history_only or args.list or args.value_index or args.history_index is not None:
                raise ValueError("--single-value-index cannot be combined with --history-from-recovery, --list or the other index options")
            if not args.inventory:
                raise ValueError("--inventory is required with --single-value-index")
            snapshot = site_mapping.load_snapshot(args.inventory)
            timeout_ids = [r["id"] for r in probes.load_records(args.diag_in) if r["code"] == "TIMEOUT"] if args.diag_in else []
            requests = build_single_value_request(ops_probe.select_single_value_id(snapshot.points, args.single_value_index, timeout_ids))
        elif history_only:
            if args.inventory or args.diag_in or args.list or args.value_index or args.history_index is not None:
                raise ValueError("--history-from-recovery cannot be combined with --inventory, --diag-in, --list or index options")
            requests = build_history_request(history_recover.load_recovered_history_id(args.history_from_recovery, args.origin),
                                             datetime.now(timezone.utc))
        else:
            if not args.inventory:
                raise ValueError("--inventory is required (or use --history-from-recovery)")
            snapshot = site_mapping.load_snapshot(args.inventory)
            timeout_ids = [r["id"] for r in probes.load_records(args.diag_in) if r["code"] == "TIMEOUT"] if args.diag_in else []
            if args.list:
                print("\n".join(ops_probe.describe_candidates(snapshot.points, timeout_ids)))
                return 0
            values, history = ops_probe.select_probe_ids(snapshot.points, args.value_index or [], args.history_index, timeout_ids)
            requests = build_requests(values, history, datetime.now(timezone.utc))
    except (site_mapping.MappingError, probes.ProbeError, ops_probe.OpsProbeError, ValueError) as exc:
        print(f"ops-probe configuration error: {exc}", file=sys.stderr)
        return 2
    print(f"{len(requests)} read operation(s): " + ", ".join(r.operation for r in requests) + f"; at most {len(requests) * (1 + ops_probe.MAX_RETRIES_PER_OPERATION)} SOAP request(s) (a retry only after a timeout); the WSDL is read from a saved file, never fetched; nothing is sent to Core")
    if not args.execute:
        print("DRY RUN: nothing is sent. --execute needs a separate explicit approval and verified WSDL shapes.")
        return 0
    if not args.out or not args.origin or not args.wsdl_file:
        print("ops-probe configuration error: --out, --origin and --wsdl-file are required with --execute", file=sys.stderr)
        return 2
    if args.wsdl_file.is_symlink() or not args.wsdl_file.is_file():
        print("ops-probe configuration error: --wsdl-file must be an existing regular file", file=sys.stderr)
        return 2
    try:
        ops_probe.ensure_local_out(args.out)
    except ops_probe.OpsProbeError as exc:
        print(f"ops-probe configuration error: {exc}", file=sys.stderr)
        return 2
    from .ops_request import PHASE2_READ_OPERATIONS
    config = EboConfig.from_env()
    rows = ops_probe.run_ops_probe(ZeepEwsClient(config, extra_operations=(frozenset({"GetValues"}) if single else frozenset({"GetHistory"}) if history_only else PHASE2_READ_OPERATIONS),
                                                              wsdl_file=args.wsdl_file), requests)
    ops_probe.write_results(rows, args.out, origin=args.origin)
    summary = ops_probe.summarize(rows)
    print(f"ops-probe: {summary['requests_sent']} request(s) sent; results written to the local file (0600)")
    _counts("outcomes", summary["by_outcome"])
    return 1 if "auth_failed" in summary["by_outcome"] else 0


def recover_history_cmd(args) -> int:
    """Recover the identity (Id, Name, Type, Unit, ValueItemId) of the history item(s) a discovery request listed but did not keep.
    DRY RUN by default: reads the local diagnostics file only. --execute makes ONE read-only GetContainerItems request (separate approval)."""
    try:
        plan = history_recover.plan_from_ledger(args.diag_in, args.ordinal)
        print(f"plan: 1 GetContainerItems request for {len(plan.container_ids)} container(s) taken from the ledger row of request ordinal {plan.ordinal}; "
              f"the ledger records {plan.expected_history_items} history item(s) there; at most 2 requests (a retry only after a timeout); "
              "the WSDL is read from a saved file; GetHistory is never called; nothing is sent to Core")
        if not args.execute:
            print("DRY RUN: nothing is sent. --execute needs a separate explicit approval.")
            return 0
        if not args.out or not args.origin or not args.wsdl_file:
            raise history_recover.RecoveryError("--out, --origin and --wsdl-file are required with --execute")
        if args.wsdl_file.is_symlink() or not args.wsdl_file.is_file():
            raise history_recover.RecoveryError("--wsdl-file must be an existing regular file")
        target = ops_probe.ensure_local_out(args.out)
        if target.exists():
            raise history_recover.RecoveryError("the output file already exists; use a new file name")
        config = EboConfig.from_env()
    except (history_recover.RecoveryError, ops_probe.OpsProbeError) as exc:
        print(f"recover-history refused: {exc}", file=sys.stderr)
        return 2
    outcome = history_recover.run_recovery(ZeepEwsClient(config, wsdl_file=args.wsdl_file), plan)
    history_recover.write_recovery(plan, outcome, args.out, origin=args.origin)
    counts = history_recover.summary_counts(plan, outcome)
    print("recover-history: " + ", ".join(f"{k}={v}" for k, v in counts.items() if k != "errors_by_code") + "; result written to the local file (0600)")
    _counts("errors", counts["errors_by_code"] or {})
    return 0 if outcome.outcome == "ok" else (1 if outcome.outcome == "auth_failed" else 3)


def ops_process_cmd(args) -> int:
    """Offline: process a SAVED GetValues/GetHistory response into validated Core batches, normalised records and evidence.
    DRY RUN by default (nothing is written); --write stores four 0600 files under local_out/. Never contacts EBO or Core."""
    try:
        retrieved_at = runner.parse_retrieved_at(args.retrieved_at)
        report = runner.process_file(args.operation, args.response, args.mapping, origin=args.origin, source_code=args.source_code,
                                     retrieved_at=retrieved_at, requested_ids=args.requested_id,
                                     history_recovery=args.history_recovery, recovery_sha256=args.recovery_sha256)
        if args.write:
            if not args.out_dir:
                raise runner.RunnerError("--out-dir is required with --write")
            runner.write_outputs(report, args.out_dir)
    except (runner.RunnerError, site_mapping.MappingError, ops_probe.OpsProbeError) as exc:
        print(f"ops-process refused: {exc}", file=sys.stderr)
        return 2
    ev = report.result.evidence.to_mapping()
    print(f"{report.operation}: origin={report.mapping.origin}; mapping digest {report.mapping.digest[7:19]}... (approved)")
    print(f"read={ev['records_read']} mapped={ev['records_mapped']} batches={len(report.result.batches)}")
    _counts("dropped", dict(report.result.dropped))
    _counts("id errors", ev["id_errors_by_code"])
    print("outputs written to the local directory (0600); nothing is sent to EBO or Core" if args.write
          else "DRY RUN: nothing written, nothing sent. Add --write --out-dir DIR to store the outputs under local_out/.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m connectors.ebo_ews", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("discover", help="read-only discovery of assets and points")
    d.add_argument("--out", type=Path, default=Path("local_out/discovery.json"))
    d.add_argument("--source-code", default=DEFAULT_SOURCE_CODE, help="source identifier recorded in the snapshot")
    d.add_argument("--diagnose-out", type=Path, help="opt-in: write every error id, code, relation, request ordinal and operation to this LOCAL file (0600); never printed")
    d.add_argument("--dry-run", action="store_true", help="list what would be called; send nothing")
    d.add_argument("--max-nodes", type=int)
    d.add_argument("--max-depth", type=int)
    pr = sub.add_parser("probe", help="capped read-only probes (max 3 ids) chosen by index from a --diagnose-out file")
    pr.add_argument("--diag-in", type=Path, required=True, help="the diagnostic file written by discover --diagnose-out")
    pr.add_argument("--list", action="store_true", help="show record index ranges per request ordinal and code (no ids); sends nothing")
    pr.add_argument("--wsdl-file", type=Path, help="the SAVED WSDL, required for a live probe: it is loaded from disk and never fetched")
    pr.add_argument("--probe", action="append", metavar="INDEX:id|parent|ORDINAL@POSITION", help=f"repeatable, at most {probes.MAX_PROBES} in total; ORDINAL@POSITION picks a requested container from the request ledger")
    pr.add_argument("--probe-out", type=Path, help="local result file (0600); holds real ids")
    pr.add_argument("--dry-run", action="store_true", help="show the plan; send nothing")
    ws = sub.add_parser("wsdl-shape", help="print the WSDL structure of the allowlisted and phase-2 read operations (no data)")
    ws.add_argument("--wsdl-file", type=Path, help="read a SAVED WSDL instead of fetching it; fully offline, no credentials needed")
    for name, text in (("mapping-check", "validate a site mapping and cross-check it against an inventory snapshot (offline)"),
                       ("mapping-gaps", "count discovered-but-unmapped inventory (offline)")):
        mc = sub.add_parser(name, help=text)
        mc.add_argument("--mapping", type=Path, required=True)
        mc.add_argument("--inventory", type=Path, required=True, help="an inventory snapshot file (inventory/1.0 or 1.1)")
        if name == "mapping-gaps":
            mc.add_argument("--out", type=Path, help="local detail file under local_out/ (0600); holds real ids")
    op = sub.add_parser("ops-probe", help="bounded read-only probe of GetValues/GetHistory/GetAlarmEvents; dry run unless --execute")
    op.add_argument("--inventory", type=Path, help="inventory snapshot (required unless --history-from-recovery)")
    op.add_argument("--history-from-recovery", type=Path, help="HISTORY-ONLY probe: read the single recovered history item id from a recover-history result file; one GetHistory request, one-hour window")
    op.add_argument("--diag-in", type=Path, help="discovery diagnostics file, to keep ids away from containers that timed out")
    op.add_argument("--list", action="store_true", help="show candidate indexes by data type and unit class (no ids); sends nothing")
    op.add_argument("--value-index", type=int, action="append", help="exactly 5, repeatable: inventory point indexes for GetValues")
    op.add_argument("--single-value-index", type=int, help="SINGLE-POINT probe: one GetValues request for ONE inventory point index (needs --inventory); nothing else is built")
    op.add_argument("--history-index", type=int, help="optional: inventory point index of a usable history item")
    op.add_argument("--origin", choices=site_mapping.EVIDENCE_ORIGINS, help="required with --execute; never defaulted, so lab and live cannot be mixed up")
    op.add_argument("--out", type=Path, help="result file under local_out/ (0600)")
    op.add_argument("--wsdl-file", type=Path, help="the SAVED WSDL, required with --execute: it is loaded from disk and never fetched from the server")
    op.add_argument("--execute", action="store_true", help="SEND the requests. Needs separate explicit approval; default is a dry run")
    pc = sub.add_parser("ops-process", help="OFFLINE: turn a saved GetValues/GetHistory response into Core batches, records and evidence; dry run unless --write")
    pc.add_argument("--operation", choices=("GetValues", "GetHistory", "GetAlarmEvents"), required=True, help="GetAlarmEvents is refused in this phase")
    pc.add_argument("--response", type=Path, required=True, help="saved response (JSON object, or an ops-probe result file)")
    pc.add_argument("--mapping", type=Path, required=True, help="the approved site mapping file")
    pc.add_argument("--origin", choices=site_mapping.EVIDENCE_ORIGINS, required=True, help="never defaulted; must equal the mapping's origin")
    pc.add_argument("--source-code", required=True, help="must equal the mapping's source_code")
    pc.add_argument("--retrieved-at", required=True, help="when the response was retrieved, RFC 3339 with zone; metadata only, never observed_at")
    pc.add_argument("--requested-id", action="append", help="GetHistory: the one requested item id (required). GetValues: optional, repeatable; counts ids that never came back")
    pc.add_argument("--history-recovery", type=Path, help="GetHistory by history id: the saved recover-history file (format /1) that pairs the requested 03/ id with its 11/ ValueItemId; needs --recovery-sha256 and an ops-probe result file as --response")
    pc.add_argument("--recovery-sha256", help="the SHA-256 (64 lowercase hex) of that recovery file, pinned by the operator when it was written; a modified file is refused")
    pc.add_argument("--out-dir", type=Path, help="new directory under local_out/ for the four output files (with --write)")
    pc.add_argument("--write", action="store_true", help="store the outputs locally (0600); default is a dry run")
    rh = sub.add_parser("recover-history", help="recover the identity of the history item(s) a discovery request listed; dry run unless --execute")
    rh.add_argument("--diag-in", type=Path, required=True, help="the discovery diagnostics file with the request ledger")
    rh.add_argument("--ordinal", type=int, required=True, help="request ordinal in the ledger (never defaulted)")
    rh.add_argument("--origin", choices=site_mapping.EVIDENCE_ORIGINS, help="required with --execute; never defaulted")
    rh.add_argument("--wsdl-file", type=Path, help="the SAVED WSDL, required with --execute; never fetched")
    rh.add_argument("--out", type=Path, help="NEW result file under local_out/ (0600); holds real ids")
    rh.add_argument("--execute", action="store_true", help="SEND the one request. Needs separate explicit approval; default is a dry run")
    args = parser.parse_args(argv)
    try:
        if args.command == "wsdl-shape":
            return wsdl_shape(None if args.wsdl_file else EboConfig.from_env(), args.wsdl_file)
        if args.command == "mapping-check":
            return mapping_check(args)
        if args.command == "mapping-gaps":
            return mapping_gaps_cmd(args)
        if args.command == "ops-probe":
            return ops_probe_cmd(args)
        if args.command == "recover-history":
            return recover_history_cmd(args)
        if args.command == "ops-process":
            return ops_process_cmd(args)
        if args.command == "probe":
            return probe(args)
        config = EboConfig.from_env(require_password=not args.dry_run).with_caps(max_nodes=args.max_nodes, max_depth=args.max_depth)
        if args.diagnose_out and args.diagnose_out.resolve() == args.out.resolve():
            print("configuration error: --diagnose-out must differ from --out", file=sys.stderr)
            return 2
        return dry_run(config) if args.dry_run else discover(config, args.out, args.source_code, args.diagnose_out)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    except EwsError as exc:  # fixed texts only: no ids, names or credentials
        print(f"discovery stopped: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
