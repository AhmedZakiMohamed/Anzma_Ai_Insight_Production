"""Production secrets from mounted files (owner decision D3): one file per secret reference in a secrets directory.

Operations, not code, supply the files (a Docker or Kubernetes secret mount, or a root-owned directory). Recommended: the directory owned
by the account the runtime runs as, mode 0700, files mode 0400 (or 0440 with a dedicated group), on a memory-backed mount where possible.
A file readable by group or others is allowed (some mounts force 0644) but logged as a warning. Rotation: replace the file, then
stop, reset and start the instance: the value is read when the instance is initialised, and a stop alone keeps the built connector
(see ``Instance.initialize``). A reference is mapped to a file name ONLY if it is a plain name (letters, digits, ``_ . -``, no ``..``);
anything else (a slash, a colon, a leading dot, ``..``) is refused, and the resolved file must stay inside the directory.
"""
from __future__ import annotations

import logging
import os
import re

from .config import ConfigurationError

log = logging.getLogger("anzma.connectors.runtime")
SAFE_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
MAX_SECRET_BYTES = 8192
_UNRESOLVED = "a secret reference could not be resolved"


class FileSecretStore:
    def __init__(self, directory: str):
        self._directory = directory
        self._warned: set[str] = set()

    def resolve(self, reference: str) -> str:
        if not isinstance(reference, str) or not SAFE_REFERENCE.fullmatch(reference) or ".." in reference:
            raise ConfigurationError(_UNRESOLVED)
        root = os.path.realpath(self._directory)
        path = os.path.realpath(os.path.join(root, reference))    # follows symlinks (mounts use them), then must still be inside the directory
        if not path.startswith(root + os.sep):
            raise ConfigurationError(_UNRESOLVED)
        try:
            if not os.path.isfile(path):
                raise ConfigurationError(_UNRESOLVED)
            mode = os.stat(path).st_mode
            with open(path, "rb") as handle:
                raw = handle.read(MAX_SECRET_BYTES + 1)
            value = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            raise ConfigurationError(_UNRESOLVED) from None
        if len(raw) > MAX_SECRET_BYTES:
            raise ConfigurationError(_UNRESOLVED)
        if mode & 0o077 and reference not in self._warned:
            self._warned.add(reference)
            log.warning("secret file for reference %s is readable by group or others; use owner-only permissions where the mount allows", reference)
        value = value.removesuffix("\n").removesuffix("\r")
        if not value:
            raise ConfigurationError(_UNRESOLVED)
        return value

    def __repr__(self) -> str:
        return "FileSecretStore(...)"
