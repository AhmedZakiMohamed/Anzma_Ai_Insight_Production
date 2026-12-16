"""P7-1 / D1: versioned JSON instance files. One file per instance; a bad file never blocks the others; secrets stay references."""
import json
import os

import pytest

from connectors.runtime.config import ConfigurationError
from connectors.runtime.instance_files import FORMAT, MAX_FILE_BYTES, config_digest, load_directory, parse_instance_file
from tests.fixtures.runtime_stubs import stub_registration
from tests.fixtures.service_support import instance_doc, registry_of, write_instance

REG = registry_of(stub_registration("stub.one"))


def test_a_valid_file_loads_with_defaults_and_a_digest(tmp_path):
    write_instance(tmp_path, "site-a")
    loaded, errors = load_directory(str(tmp_path), REG)
    assert errors == [] and [l.config.instance_id for l in loaded] == ["site-a"]
    c = loaded[0].config
    assert c.adapter_id == "stub.one" and c.interval_seconds == 300.0 and c.max_consecutive_failures == 5 and c.secret_refs == {"key": "stub-key"}
    assert len(loaded[0].digest) == 64 and loaded[0].file == "site-a.json"


def test_the_digest_ignores_key_order_and_int_versus_float_but_not_content():
    a = parse_instance_file(json.dumps(instance_doc("x", interval_seconds=60)).encode(), "x", REG)
    reordered = dict(reversed(list(instance_doc("x", interval_seconds=60.0).items())))
    b = parse_instance_file(json.dumps(reordered).encode(), "x", REG)
    assert config_digest(a) == config_digest(b)
    for change in ({"settings": {"endpoint": "https://other.example"}}, {"interval_seconds": 61}, {"secret_refs": {"key": "other"}},
                   {"max_consecutive_failures": 6}):
        c = parse_instance_file(json.dumps(instance_doc("x", **{"interval_seconds": 60, **change})).encode(), "x", REG)
        assert config_digest(c) != config_digest(a), change


def test_the_digest_holds_no_secret_value():
    c = parse_instance_file(json.dumps(instance_doc("x")).encode(), "x", REG)
    assert len(config_digest(c)) == 64 and set(config_digest(c)) <= set("0123456789abcdef")


BAD = {
    "not-json": b"{nope",
    "array": b"[1]",
    "nan": b'{"format":"anzma-instance/1","instance_id":"nan","adapter_id":"stub.one","interval_seconds":NaN}',
    "wrong-format": json.dumps({**instance_doc("wrong-format"), "format": "anzma-instance/9"}).encode(),
    "no-format": json.dumps({k: v for k, v in instance_doc("no-format").items() if k != "format"}).encode(),
    "extra-field": json.dumps({**instance_doc("extra-field"), "password": "x"}).encode(),
    "wrong-id": json.dumps(instance_doc("someone-else")).encode(),
    "unknown-adapter": json.dumps(instance_doc("unknown-adapter", adapter_id="acme.none")).encode(),
    "cred-in-settings": json.dumps(instance_doc("cred-in-settings", settings={"endpoint": "e", "key": "plain-secret-value"})).encode(),
    "missing-setting": json.dumps(instance_doc("missing-setting", settings={})).encode(),
    "missing-secret-ref": json.dumps(instance_doc("missing-secret-ref", secret_refs={})).encode(),
    "bad-interval": json.dumps(instance_doc("bad-interval", interval_seconds=0)).encode(),
    "id-not-text": json.dumps({**instance_doc("id-not-text"), "instance_id": 5}).encode(),
    "invalid-utf8": b'\xff\xfe{"a":1}',
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_an_invalid_file_is_refused_with_a_message_that_names_fields_not_values(name):
    with pytest.raises(ConfigurationError) as caught:
        parse_instance_file(BAD[name], name, REG)
    assert "plain-secret-value" not in str(caught.value) and len(str(caught.value)) < 400


def test_one_bad_file_never_blocks_the_valid_ones(tmp_path):
    write_instance(tmp_path, "good-1")
    write_instance(tmp_path, "good-2")
    for name, raw in BAD.items():
        (tmp_path / f"{name}.json").write_bytes(raw)
    loaded, errors = load_directory(str(tmp_path), REG)
    assert [l.config.instance_id for l in loaded] == ["good-1", "good-2"]
    assert sorted(e.file for e in errors) == sorted(f"{n}.json" for n in BAD)
    assert all("plain-secret-value" not in e.error for e in errors)


def test_oversized_and_non_regular_files_are_reported_and_skipped(tmp_path):
    write_instance(tmp_path, "ok")
    (tmp_path / "huge.json").write_bytes(b" " * (MAX_FILE_BYTES + 1))
    os.mkdir(tmp_path / "dir.json")
    loaded, errors = load_directory(str(tmp_path), REG)
    assert [l.config.instance_id for l in loaded] == ["ok"] and sorted(e.file for e in errors) == ["dir.json", "huge.json"]


def test_other_files_and_hidden_names_are_ignored(tmp_path):
    write_instance(tmp_path, "ok")
    (tmp_path / "notes.txt").write_text("hello")
    (tmp_path / ".hidden.json").write_text("{}")
    (tmp_path / "..data").mkdir()
    loaded, errors = load_directory(str(tmp_path), REG)
    assert len(loaded) == 1 and errors == []


def test_an_empty_directory_is_valid_and_a_missing_one_is_fatal(tmp_path):
    assert load_directory(str(tmp_path), REG) == ([], [])
    with pytest.raises(ConfigurationError):
        load_directory(str(tmp_path / "missing"), REG)


def test_the_format_marker_is_the_documented_one():
    assert FORMAT == "anzma-instance/1"
