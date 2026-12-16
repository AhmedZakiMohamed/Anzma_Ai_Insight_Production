"""P7-1 / D3: mounted secret files. A reference never becomes an unsafe path; rotation and permissions behave as documented."""
import logging
import os

import pytest

from connectors.runtime.config import ConfigurationError, EnvSecretStore
from connectors.runtime.secret_files import FileSecretStore, MAX_SECRET_BYTES
from tests.fixtures.service_support import write_secret


@pytest.fixture
def store(tmp_path):
    d = tmp_path / "secrets"
    d.mkdir()
    write_secret(str(d), "db-pass", "s3cret value")
    (tmp_path / "outside").write_text("TOP-SECRET-OUTSIDE")
    return FileSecretStore(str(d)), d, tmp_path


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_resolves_a_plain_reference_and_strips_one_trailing_newline_only(store):
    s, d, _ = store
    assert s.resolve("db-pass") == "s3cret value"
    write_secret(str(d), "nl", "pw\n")
    write_secret(str(d), "crlf", "pw\r\n")
    write_secret(str(d), "spaces", "pw  \n")
    assert (s.resolve("nl"), s.resolve("crlf"), s.resolve("spaces")) == ("pw", "pw", "pw  ")


@pytest.mark.parametrize("ref", ["../outside", "..", "a/b", "/etc/passwd", ".hidden", "x:y", "a..b", "", " ", "db-pass/", "db pass", "é", "a\x00b",
                                 "x" * 129, "../secrets/db-pass", "secrets/../db-pass"])
def test_unsafe_references_are_refused_and_never_read_a_file(store, ref):
    s, _, _ = store
    with pytest.raises(ConfigurationError) as caught:
        s.resolve(ref)
    assert "TOP-SECRET" not in str(caught.value) and str(caught.value) == "a secret reference could not be resolved"


def test_non_string_references_are_refused(store):
    with pytest.raises(ConfigurationError):
        store[0].resolve(None)


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_a_symlink_that_leaves_the_directory_is_refused_but_one_inside_it_works(store):
    s, d, tmp = store
    os.symlink(tmp / "outside", d / "escape")
    with pytest.raises(ConfigurationError):
        s.resolve("escape")
    (d / "..data").mkdir()
    write_secret(str(d / "..data"), "mounted", "via-symlink")
    os.symlink(os.path.join("..data", "mounted"), d / "mounted")       # the layout Kubernetes and Docker secret mounts use
    assert s.resolve("mounted") == "via-symlink"


def test_missing_empty_oversized_directory_and_binary_values_are_refused(store):
    s, d, _ = store
    write_secret(str(d), "empty", "")
    write_secret(str(d), "newline-only", "\n")
    write_secret(str(d), "big", "x" * (MAX_SECRET_BYTES + 1))
    (d / "sub").mkdir()
    (d / "bin").write_bytes(b"\xff\xfe")
    for ref in ("nope", "empty", "newline-only", "big", "sub", "bin"):
        with pytest.raises(ConfigurationError):
            s.resolve(ref)


def test_a_missing_directory_is_refused_without_naming_the_path(tmp_path):
    with pytest.raises(ConfigurationError) as caught:
        FileSecretStore(str(tmp_path / "nope")).resolve("x")
    assert str(tmp_path) not in str(caught.value)


def test_rotation_the_next_resolve_reads_the_new_value(store):
    s, d, _ = store
    assert s.resolve("db-pass") == "s3cret value"
    write_secret(str(d), "db-pass", "rotated")
    assert s.resolve("db-pass") == "rotated"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_group_or_world_readable_files_are_allowed_but_warned_about_once(store, caplog):
    s, d, _ = store
    write_secret(str(d), "loose", "v", mode=0o644)
    with caplog.at_level(logging.WARNING, logger="anzma.connectors.runtime"):
        s.resolve("loose")
        s.resolve("loose")
        s.resolve("db-pass")
    warnings = [r for r in caplog.records if "readable by group or others" in r.getMessage()]
    assert len(warnings) == 1 and "loose" in warnings[0].getMessage() and "v" != warnings[0].getMessage()


def test_repr_hides_the_directory():
    assert repr(FileSecretStore("/very/private/dir")) == "FileSecretStore(...)"


def test_the_environment_store_still_works_for_development_and_tests():
    assert EnvSecretStore({"ANZMA_SECRET_MY_REF": "v"}).resolve("my-ref") == "v"
