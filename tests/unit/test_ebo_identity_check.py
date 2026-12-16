"""scripts/ebo_identity_check.py: counts-only comparison of WorkStation names with EWS error-id names. Synthetic data."""
from __future__ import annotations

import os
import importlib.util
import json
import stat
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("ebo_identity_check", Path(__file__).resolve().parents[2] / "scripts" / "ebo_identity_check.py")
chk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chk)

NAMES = ["Alpha 1", "Bravo 2", "Charlie 3", "Delta 4", "Écho 5"]


def diag(tmp_path, names=NAMES, ordinal=4):
    recs = [{"ordinal": ordinal, "id": f"00/{n}", "code": "TIMEOUT"} for n in names] + [{"ordinal": 12, "id": "03/Srv/x/Trend", "code": "INVALID_REFERENCE"}]
    p = tmp_path / "diag.json"
    p.write_text(json.dumps({"format": chk.DIAG_FORMAT, "records": recs}))
    return p


def run(tmp_path, capsys, names_text, *extra, suffix=".txt", **dkw):
    names = tmp_path / f"names{suffix}"
    names.write_text(names_text, encoding="utf-8")
    code = chk.main(["--diag", str(diag(tmp_path, **dkw)), "--names", str(names), *extra])
    out = capsys.readouterr()
    return code, out.out + out.err


def test_exact_one_to_one(tmp_path, capsys):
    code, text = run(tmp_path, capsys, "\n".join(NAMES) + "\n")
    assert code == 0 and "one_to_one_exact: true" in text and "VERDICT: one-to-one EXACT match" in text
    assert "exact_matches: 5" in text and "names_only_in_workstation: 0" in text and "names_only_in_ews: 0" in text


def test_nothing_sensitive_is_ever_printed(tmp_path, capsys):
    for names_text in ("\n".join(NAMES), "alpha 1\nQwertyuiop\n", "Alpha 1\nAlpha 1\n"):
        _, text = run(tmp_path, capsys, names_text)
        assert not any(n.lower() in text.lower() for n in ("Alpha", "Bravo", "Charlie", "Delta", "Écho", "Qwertyuiop", "Srv", "Trend"))
        assert str(tmp_path) not in text


def test_equal_counts_alone_do_not_pass(tmp_path, capsys):
    code, text = run(tmp_path, capsys, "A1\nB2\nC3\nD4\nE5\n")
    assert code == 1 and "workstation_names: 5" in text and "ews_distinct_names: 5" in text
    assert "exact_matches: 0" in text and "names_only_in_workstation: 5" in text and "names_only_in_ews: 5" in text and "NOT one-to-one" in text


def test_case_whitespace_and_unicode_differences_are_not_exact(tmp_path, capsys):
    code, text = run(tmp_path, capsys, "alpha   1\nBRAVO 2\ncharlie 3 \nDELTA 4\nÉcho 5\n")
    assert code == 1 and "exact_matches: 0" in text and "case_insensitive_only_matches: 5" in text
    assert "one_to_one_after_case_insensitive_normalisation: true" in text and "one-to-one only after case/whitespace normalisation" in text


def test_missing_and_extra_names_are_counted_both_ways(tmp_path, capsys):
    code, text = run(tmp_path, capsys, "Alpha 1\nBravo 2\nZulu 9\nYankee 8\nXray 7\nWhiskey 6\n")
    assert code == 1 and "exact_matches: 2" in text and "names_only_in_workstation: 4" in text and "names_only_in_ews: 3" in text


def test_duplicates_and_ambiguity_block_the_verdict(tmp_path, capsys):
    code, text = run(tmp_path, capsys, "\n".join(NAMES) + "\nAlpha 1\n")
    assert code == 1 and "duplicate_names_in_workstation: 1" in text and "one_to_one_exact: false" in text
    code, text = run(tmp_path, capsys, "\n".join(NAMES) + "\nALPHA 1\n")
    assert code == 1 and "ambiguous_keys_in_workstation: 1" in text and "one_to_one_after_case_insensitive_normalisation: false" in text
    code, text = run(tmp_path, capsys, "\n".join(NAMES), names=NAMES + ["Alpha 1"])
    assert code == 1 and "duplicate_names_in_ews: 1" in text and "ews_error_ids: 6" in text and "one_to_one_exact: false" in text


def test_csv_column_blank_lines_bom_and_other_ordinals_are_handled(tmp_path, capsys):
    csv_text = "﻿name,status\n" + "\n".join(f'"{n}",Error' for n in NAMES) + "\n"
    code, text = run(tmp_path, capsys, csv_text, suffix=".csv")
    assert code == 1 and "workstation_names: 6" in text  # the header row is a name unless you remove it
    code, text = run(tmp_path, capsys, csv_text.split("\n", 1)[1], suffix=".csv")
    assert code == 0 and "exact_matches: 5" in text
    code, text = run(tmp_path, capsys, "x,Alpha 1\n", "--column", "2", suffix=".csv")
    assert "workstation_names: 1" in text and "exact_matches: 1" in text
    code, text = run(tmp_path, capsys, "Alpha 1\n\n\n  \nBravo 2\n")
    assert "workstation_names: 2" in text
    assert chk.main(["--diag", str(diag(tmp_path)), "--names", str(tmp_path / "names.txt"), "--ordinal", "12"]) == 1  # one id in ordinal 12


def test_bad_inputs_are_clean_errors(tmp_path, capsys):
    assert chk.main(["--diag", str(tmp_path / "none.json"), "--names", str(tmp_path / "n.txt")]) == 2
    (tmp_path / "e.txt").write_text("\n \n")
    assert chk.main(["--diag", str(diag(tmp_path)), "--names", str(tmp_path / "e.txt")]) == 2
    assert chk.main(["--diag", str(diag(tmp_path)), "--names", str(tmp_path / "e.txt"), "--ordinal", "99"]) == 2
    (tmp_path / "w.json").write_text('{"format":"other","records":[]}')
    assert chk.main(["--diag", str(tmp_path / "w.json"), "--names", str(tmp_path / "e.txt")]) == 2
    err = capsys.readouterr().err
    assert "input error" in err and str(tmp_path) not in err


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_output_files_are_0600_atomic_and_never_the_inputs(tmp_path, capsys):
    (tmp_path / "names.txt").write_text("\n".join(NAMES[:3]) + "\nZulu\n")
    d = diag(tmp_path)
    report, details = tmp_path / "o" / "r.json", tmp_path / "o" / "d.json"
    report.parent.mkdir()
    report.write_text("old")
    report.chmod(0o644)
    code = chk.main(["--diag", str(d), "--names", str(tmp_path / "names.txt"), "--report-out", str(report), "--details-out", str(details)])
    capsys.readouterr()
    assert code == 1
    for f in (report, details):
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert sorted(p.name for p in report.parent.iterdir()) == ["d.json", "r.json"]
    rep, det = json.loads(report.read_text()), json.loads(details.read_text())
    assert rep["counts"]["exact_matches"] == 3 and "Zulu" not in report.read_text()  # the report file is counts only
    assert det["sensitive"] is True and det["only_in_workstation"] == ["Zulu"] and det["only_in_ews"] == ["Delta 4", "Écho 5"]
    before = d.read_text()
    assert chk.main(["--diag", str(d), "--names", str(tmp_path / "names.txt"), "--report-out", str(d)]) == 2
    assert d.read_text() == before  # inputs are never overwritten
