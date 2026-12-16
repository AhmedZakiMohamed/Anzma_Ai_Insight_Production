"""P7-1 / D2: minimal persisted state: atomic writes, a single-writer lock, a clean start on corruption (with a warning)."""
import json
import os
import stat

import pytest

from connectors.runtime import state_store
from connectors.runtime.state_store import FORMAT, LockUnavailable, StateDirectoryBusy, StateStore

D = "a" * 64
ENTRY = {"config_digest": D, "circuit_open": True, "consecutive_failures": 3, "last_success_at": "2026-12-14T12:00:00+00:00",
         "last_error_category": "AUTHENTICATION"}


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_round_trip_and_file_permissions(tmp_path):
    s = StateStore(str(tmp_path / "st"))
    s.acquire()
    s.save({"inst-1": ENTRY})
    assert s.load() == ({"inst-1": ENTRY}, None)
    assert stat.S_IMODE(os.stat(tmp_path / "st" / "state.json").st_mode) == 0o600
    assert stat.S_IMODE(os.stat(tmp_path / "st").st_mode) == 0o700
    s.release()


def test_without_posix_locking_acquire_fails_closed_and_leaves_no_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(state_store, "fcntl", None)       # as on Windows: the runtime must never run without its single-writer lock
    s = StateStore(str(tmp_path))
    with pytest.raises(LockUnavailable, match="Linux only") as caught:
        s.acquire()
    assert isinstance(caught.value, StateDirectoryBusy) and s._lock_fd is None   # the service's existing startup handler covers it


def test_a_missing_file_is_a_normal_first_start(tmp_path):
    assert StateStore(str(tmp_path)).load() == ({}, None)


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_writes_are_atomic_no_temp_file_is_left_and_the_old_state_survives_a_failed_write(tmp_path, monkeypatch):
    s = StateStore(str(tmp_path))
    s.save({"inst-1": ENTRY})
    assert sorted(os.listdir(tmp_path)) == ["state.json"]
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        s.save({"inst-1": {**ENTRY, "consecutive_failures": 9}})
    monkeypatch.undo()
    assert sorted(os.listdir(tmp_path)) == ["state.json"] and s.load()[0]["inst-1"]["consecutive_failures"] == 3


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_a_second_runtime_on_the_same_directory_is_refused_until_the_first_releases(tmp_path):
    a, b = StateStore(str(tmp_path)), StateStore(str(tmp_path))
    a.acquire()
    with pytest.raises(StateDirectoryBusy):
        b.acquire()
    a.release()
    b.acquire()
    b.release()


CORRUPT = {
    "not-json": b"{nope",
    "empty": b"",
    "binary": b"\xff\xfe\x00",
    "array": b"[]",
    "wrong-format": json.dumps({"format": "x/9", "instances": {}}).encode(),
    "no-instances": json.dumps({"format": FORMAT}).encode(),
    "extra-entry-field": json.dumps({"format": FORMAT, "instances": {"a": {**ENTRY, "message": "boom"}}}).encode(),
    "missing-entry-field": json.dumps({"format": FORMAT, "instances": {"a": {k: v for k, v in ENTRY.items() if k != "circuit_open"}}}).encode(),
    "bad-digest": json.dumps({"format": FORMAT, "instances": {"a": {**ENTRY, "config_digest": "zz"}}}).encode(),
    "bad-circuit-type": json.dumps({"format": FORMAT, "instances": {"a": {**ENTRY, "circuit_open": "yes"}}}).encode(),
    "bool-as-count": json.dumps({"format": FORMAT, "instances": {"a": {**ENTRY, "consecutive_failures": True}}}).encode(),
    "negative-count": json.dumps({"format": FORMAT, "instances": {"a": {**ENTRY, "consecutive_failures": -1}}}).encode(),
    "naive-time": json.dumps({"format": FORMAT, "instances": {"a": {**ENTRY, "last_success_at": "2026-12-14T12:00:00"}}}).encode(),
    "bad-time": json.dumps({"format": FORMAT, "instances": {"a": {**ENTRY, "last_success_at": "yesterday"}}}).encode(),
    "bad-category": json.dumps({"format": FORMAT, "instances": {"a": {**ENTRY, "last_error_category": "free text: boom"}}}).encode(),
    "bad-instance-id": json.dumps({"format": FORMAT, "instances": {"../x": ENTRY}}).encode(),
}


@pytest.mark.parametrize("name", sorted(CORRUPT))
def test_corrupt_or_unsupported_state_is_a_clean_start_with_a_prominent_warning_and_the_file_is_kept(tmp_path, name):
    (tmp_path / "state.json").write_bytes(CORRUPT[name])
    entries, warning = StateStore(str(tmp_path)).load()
    assert entries == {} and warning and warning.startswith("STATE FILE CORRUPT")
    assert (tmp_path / "state.json.corrupt").read_bytes() == CORRUPT[name] and not (tmp_path / "state.json").exists()


def test_an_oversized_state_file_is_treated_as_corrupt(tmp_path):
    (tmp_path / "state.json").write_bytes(b" " * 1_048_577)
    assert StateStore(str(tmp_path)).load()[1].startswith("STATE FILE CORRUPT")


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_the_saved_document_holds_only_the_approved_fields(tmp_path):
    s = StateStore(str(tmp_path))
    s.save({"inst-1": ENTRY})
    doc = json.loads((tmp_path / "state.json").read_text())
    assert set(doc) == {"format", "saved_at", "instances"} and set(doc["instances"]["inst-1"]) == {
        "config_digest", "circuit_open", "consecutive_failures", "last_success_at", "last_error_category"}
