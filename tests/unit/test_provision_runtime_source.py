"""Key-file handover of scripts/provision_runtime_source.py (offline; the database side is exercised by tests/e2e/test_runtime_core_e2e.py)."""
import os
import stat

import pytest

from connectors.runtime.secret_files import FileSecretStore
from scripts.provision_runtime_source import ProvisionError, write_secret_file

KEY = "azk_aaaaaaaaaaaa_" + "k" * 40


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes, symlinks or locking (Linux only)")
def test_the_key_file_is_owner_read_only_and_the_runtime_store_can_read_it(tmp_path):
    path = write_secret_file(str(tmp_path), "site-a-core-key", KEY)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o400
    assert FileSecretStore(str(tmp_path)).resolve("site-a-core-key") == KEY
    assert [p.name for p in tmp_path.iterdir()] == ["site-a-core-key"]          # no temporary file left behind


def test_an_existing_key_file_is_never_overwritten(tmp_path):
    write_secret_file(str(tmp_path), "k", KEY)
    with pytest.raises(ProvisionError) as caught:
        write_secret_file(str(tmp_path), "k", "azk_bbbbbbbbbbbb_" + "x" * 40)
    assert KEY not in str(caught.value)
    assert FileSecretStore(str(tmp_path)).resolve("k") == KEY


@pytest.mark.parametrize("ref", ["../x", "a/b", ".hidden", "", "a..b", "x" * 200])
def test_an_unsafe_reference_is_refused(tmp_path, ref):
    with pytest.raises(ProvisionError):
        write_secret_file(str(tmp_path), ref, KEY)


def test_a_missing_directory_is_refused(tmp_path):
    with pytest.raises(ProvisionError):
        write_secret_file(str(tmp_path / "nope"), "k", KEY)
