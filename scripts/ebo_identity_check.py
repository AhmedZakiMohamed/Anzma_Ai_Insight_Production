#!/usr/bin/env python3
"""Local-only identity check: do the EWS error ids of one request correspond one-to-one to server names you collected
by hand in EBO WorkStation?

Reads (never modifies) a diagnostic file written by ``discover --diagnose-out`` and a plain-text or CSV file of names.
Compares each WorkStation name with the FINAL SEGMENT of every error id recorded for the chosen request ordinal.
Prints COUNTS ONLY: no id, no name, no path. Optional output files hold more detail, are written atomically with mode 0600,
and must stay local (``local_out/`` is gitignored). Sends no request; imports nothing from the connector.

Names file: ``.csv`` is read with the csv module (first column, or --column N); anything else is one name per line.
Equal counts do not prove identity: the verdict needs every name to match, with no duplicates and no leftovers.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import stat
import sys
import unicodedata
from pathlib import Path
from urllib.parse import unquote

MAX_BYTES = 8 * 1024 * 1024
MAX_NAME = 512
DIAG_FORMAT = "ebo-ews-error-diagnostics/1"


class InputError(Exception):
    """Fixed messages only; never a name or an id."""


def normalize(name: str) -> str:
    """Case-insensitive key: %-decoding, Unicode NFC, whitespace collapsed, casefolded."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", unquote(name))).strip().casefold()


def read_ews_names(path: Path, ordinal: int) -> list[str]:
    try:
        if path.stat().st_size > MAX_BYTES:
            raise InputError("diagnostic file is too large")
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise InputError("could not read the diagnostic file") from None
    if not isinstance(doc, dict) or doc.get("format") != DIAG_FORMAT or not isinstance(doc.get("records"), list):
        raise InputError("not an ebo-ews error diagnostics file")
    names = []
    for r in doc["records"]:
        if not (isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("ordinal"), int)):
            raise InputError("diagnostic file has a malformed record")
        if r["ordinal"] == ordinal:
            names.append(r["id"].rsplit("/", 1)[-1])
    if not names:
        raise InputError("the diagnostic file has no error records for that request ordinal")
    return names


def read_names(path: Path, column: int) -> list[str]:
    try:
        if path.stat().st_size > MAX_BYTES:
            raise InputError("names file is too large")
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        raise InputError("could not read the names file as UTF-8 text") from None
    if path.suffix.lower() == ".csv":
        try:
            rows = [row[column - 1] if len(row) >= column else "" for row in csv.reader(text.splitlines())]
        except csv.Error:
            raise InputError("the names file is not valid CSV") from None
    else:
        rows = text.splitlines()
    names = [r.strip() for r in rows if r.strip()]
    if not names:
        raise InputError("the names file contains no names")
    if any(len(n) > MAX_NAME for n in names):
        raise InputError("a name in the names file is unreasonably long (wrong column or file?)")
    return names


def compare(ews: list[str], ws: list[str]) -> dict:
    E, W = set(ews), set(ws)
    nE: dict[str, set[str]] = {}
    nW: dict[str, set[str]] = {}
    for n in E:
        nE.setdefault(normalize(n), set()).add(n)
    for n in W:
        nW.setdefault(normalize(n), set()).add(n)
    exact_e = {n for n in E if n in W}
    ci_e = {n for n in E - exact_e if normalize(n) in nW}
    only_ews = {n for n in E if normalize(n) not in nW}
    only_ws = {n for n in W if normalize(n) not in nE}
    ws_exact = {n for n in W if n in E}
    ws_ci = {n for n in W - ws_exact if normalize(n) in nE}
    counts = {
        "ews_error_ids": len(ews), "ews_distinct_names": len(E), "workstation_names": len(ws), "workstation_distinct_names": len(W),
        "exact_matches": len(exact_e), "case_insensitive_only_matches": len(ci_e),
        "names_only_in_workstation": len(only_ws), "names_only_in_ews": len(only_ews),
        "duplicate_names_in_ews": len(ews) - len(E), "duplicate_names_in_workstation": len(ws) - len(W),
        "ambiguous_keys_in_ews": sum(1 for v in nE.values() if len(v) > 1),
        "ambiguous_keys_in_workstation": sum(1 for v in nW.values() if len(v) > 1),
    }
    clean = counts["duplicate_names_in_ews"] == counts["duplicate_names_in_workstation"] == 0
    counts["one_to_one_exact"] = bool(clean and counts["exact_matches"] == len(E) == len(W))
    counts["one_to_one_after_case_insensitive_normalisation"] = bool(
        clean and not counts["ambiguous_keys_in_ews"] and not counts["ambiguous_keys_in_workstation"]
        and len(nE) == len(nW) == len(set(nE) & set(nW)))
    detail = {"only_in_workstation": sorted(only_ws), "only_in_ews": sorted(only_ews), "case_insensitive_only_in_ews": sorted(ci_e),
              "case_insensitive_only_in_workstation": sorted(ws_ci)}
    return {"counts": counts, "detail": detail}


def write_private(document: dict, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(document, handle, ensure_ascii=False, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--diag", type=Path, default=Path("local_out/diag/errors_run2.json"))
    ap.add_argument("--ordinal", type=int, default=4, help="request ordinal whose error ids are compared (default 4)")
    ap.add_argument("--names", type=Path, required=True, help="your WorkStation names: .txt one per line, or .csv")
    ap.add_argument("--column", type=int, default=1, help="CSV column holding the name (1-based)")
    ap.add_argument("--report-out", type=Path, help="write the counts as JSON (0600)")
    ap.add_argument("--details-out", type=Path, help="write the unmatched / near-matched NAMES (sensitive, 0600) so you can read them locally")
    args = ap.parse_args(argv)
    try:
        if args.column < 1:
            raise InputError("--column must be 1 or more")
        ews, ws = read_ews_names(args.diag, args.ordinal), read_names(args.names, args.column)
        outs = {p.resolve() for p in (args.report_out, args.details_out) if p}
        if outs & {args.diag.resolve(), args.names.resolve()} or (args.report_out and args.report_out == args.details_out):
            raise InputError("output files must differ from the inputs and from each other")
    except InputError as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    if os.name == "posix" and stat.S_IMODE(args.names.stat().st_mode) & 0o077:
        print("note: the names file is readable by other users; consider `chmod 600` on it (not changed by this tool)")
    result = compare(ews, ws)
    c = result["counts"]
    for key, value in c.items():
        print(f"{key}: {str(value).lower() if isinstance(value, bool) else value}")
    print("VERDICT: " + ("one-to-one EXACT match" if c["one_to_one_exact"] else
                         "one-to-one only after case/whitespace normalisation" if c["one_to_one_after_case_insensitive_normalisation"] else
                         "NOT one-to-one (see the counts; equal totals alone do not prove identity)"))
    if args.report_out:
        write_private({"format": "ebo-identity-check-counts/1", "ordinal": args.ordinal, "counts": c}, args.report_out)
    if args.details_out:
        write_private({"format": "ebo-identity-check-details/1", "sensitive": True,
                       "note": "Contains real names. Keep local; never commit or share.", **result["detail"]}, args.details_out)
    return 0 if c["one_to_one_exact"] else 1


if __name__ == "__main__":
    sys.exit(main())
