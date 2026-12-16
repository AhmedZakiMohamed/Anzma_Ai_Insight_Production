"""Minimal persisted operational state (owner decision D2), in a local state directory.

Only: circuit open/closed, consecutive failures, last success time and last error CATEGORY, per instance, bound to the digest of the
configuration they belong to. Never a secret, payload or error text. Writes are atomic (temp file, fsync, rename). A single-writer lock
(``runtime.lock``) makes a second runtime on the same directory refuse to start (one runtime per site). An unreadable or invalid state
file is a clean start with a prominent warning; the bad file is kept aside as ``state.json.corrupt`` for diagnosis.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Any

from .config import INSTANCE_ID

try:
    import fcntl
except ImportError:      # Windows: the module still loads (store logic, tests), but acquire() fails closed
    fcntl = None

FORMAT = "anzma-runtime-state/1"
MAX_STATE_BYTES = 1_048_576
_FIELDS = {"config_digest", "circuit_open", "consecutive_failures", "last_success_at", "last_error_category"}
_DIGEST = re.compile(r"[0-9a-f]{64}")
_CATEGORY = re.compile(r"[A-Z][A-Z_]{0,39}")


class StateDirectoryBusy(RuntimeError):
    """Another runtime holds this state directory: only one runtime per site may run."""


class LockUnavailable(StateDirectoryBusy):
    """This platform has no POSIX file locking: the runtime is supported on Linux only and never runs without its single-writer lock."""


def _validate(document: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(document, dict) or document.get("format") != FORMAT or not isinstance(document.get("instances"), dict):
        raise ValueError("unsupported layout")
    out: dict[str, dict[str, Any]] = {}
    for instance_id, entry in document["instances"].items():
        if not isinstance(instance_id, str) or not INSTANCE_ID.fullmatch(instance_id) or not isinstance(entry, dict) or set(entry) != _FIELDS:
            raise ValueError("bad entry")
        failures, seen, category = entry["consecutive_failures"], entry["last_success_at"], entry["last_error_category"]
        if not (isinstance(entry["config_digest"], str) and _DIGEST.fullmatch(entry["config_digest"])):
            raise ValueError("bad digest")
        if not isinstance(entry["circuit_open"], bool):
            raise ValueError("bad circuit flag")
        if isinstance(failures, bool) or not isinstance(failures, int) or not 0 <= failures <= 1000:
            raise ValueError("bad failure count")
        if seen is not None:
            if not isinstance(seen, str) or datetime.fromisoformat(seen).tzinfo is None:
                raise ValueError("bad time")
        if category is not None and not (isinstance(category, str) and _CATEGORY.fullmatch(category)):
            raise ValueError("bad category")
        out[instance_id] = dict(entry)
    return out


class StateStore:
    def __init__(self, directory: str):
        self.directory = directory
        self._path = os.path.join(directory, "state.json")
        self._lock_fd: int | None = None

    def acquire(self) -> None:
        if fcntl is None:
            raise LockUnavailable("the runtime needs POSIX file locking and is supported on Linux only; refusing to start without the single-writer lock")
        os.makedirs(self.directory, mode=0o700, exist_ok=True)
        fd = os.open(os.path.join(self.directory, "runtime.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise StateDirectoryBusy("another runtime already holds this state directory (one runtime per site)") from None
        self._lock_fd = fd

    def release(self) -> None:
        if self._lock_fd is not None:
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(self._lock_fd)
                self._lock_fd = None

    def load(self) -> tuple[dict[str, dict[str, Any]], str | None]:
        """``(entries, warning)``. A missing file is a normal first start (no warning); anything unreadable is a clean start WITH a warning."""
        try:
            size = os.stat(self._path).st_size
        except FileNotFoundError:
            return {}, None
        except OSError:
            return {}, "STATE FILE UNREADABLE: starting with a clean state (saved circuits and failure counts were not restored)"
        try:
            if size > MAX_STATE_BYTES:
                raise ValueError("too large")
            with open(self._path, "rb") as handle:
                return _validate(json.loads(handle.read().decode("utf-8"))), None
        except (OSError, ValueError, UnicodeDecodeError):    # JSONDecodeError is a ValueError
            try:
                os.replace(self._path, self._path + ".corrupt")
            except OSError:
                pass
            return {}, ("STATE FILE CORRUPT OR UNSUPPORTED: starting with a clean state (saved circuits and failure counts were not restored); "
                        "the old file was kept as state.json.corrupt")

    def save(self, entries: dict[str, dict[str, Any]]) -> None:
        document = {"format": FORMAT, "saved_at": datetime.now(timezone.utc).isoformat(), "instances": entries}
        temporary = self._path + ".tmp"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self._path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        directory_fd = os.open(self.directory, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
