"""MQTT instance settings (runtime ``settings``; the password is a secret reference resolved by the runtime, never a setting).

Policy boundary (enforced here and in ``transport.py``):
  * ``tls`` defaults to true (certificate and host name verified). ``tls=false`` is refused unless ``allow_cleartext=true`` is ALSO set,
    and even then the transport refuses a broker whose address is public/global: cleartext carries the password and is for a trusted
    site network only. TLS is allowed to any port because the password is sent only after the server proves its identity.
  * ``client_id`` is derived from the runtime's INSTANCE id (plus broker, port, username), so it is stable across restarts for the same instance,
    different for every instance (even with identical settings), and needs no configuration; an explicit ``client_id`` setting overrides it.
  * discovery is off without ``topic_layout`` (``discovery.py``); ``discover_seconds`` (default 60, 1 to 300) is its listen window.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Mapping

from .discovery import Layout, parse_layout
from .transport import parse_broker

_BOOL = {"true": True, "false": False}
_EXPLICIT_ID = re.compile(r"[A-Za-z0-9_-]{1,20}")      # MQTT 3.1.1 guarantees acceptance of 1-23 characters; the client adds "-p"/"-h"


def _flag(raw: Any, default: bool) -> bool:
    value = default if raw is None else (_BOOL[raw.lower()] if isinstance(raw, str) else raw)
    if not isinstance(value, bool):
        raise ValueError
    return value


def derive_client_id(instance_id: str | None, host: str, port: int, username: str) -> str:
    """Deterministic: the same instance id, broker and user always give the same id; another instance id gives another one."""
    digest = hashlib.sha256("\x1f".join((instance_id or "", host.lower(), str(port), username)).encode("utf-8")).hexdigest()
    return "anzma-" + digest[:10]


@dataclass(frozen=True)
class MqttConfig:
    host: str
    port: int
    username: str
    client_id: str
    tls: bool = True
    allow_cleartext: bool = False
    ca_file: str | None = None
    listen_seconds: float = 5.0
    timeout: float = 5.0
    max_messages: int = 5000
    keepalive: int = 30
    topic_layout: Layout | None = None
    discover_seconds: float = 60.0

    def __post_init__(self) -> None:
        if not 0.1 <= self.listen_seconds <= 60 or not 0.1 <= self.timeout <= 60 or not 1 <= self.max_messages <= 100000:
            raise ValueError("listen_seconds, timeout_seconds or max_messages out of range")
        if not 1 <= self.discover_seconds <= 300:
            raise ValueError("discover_seconds must be from 1 to 300")
        if isinstance(self.keepalive, bool) or not isinstance(self.keepalive, int) or not 1 <= self.keepalive <= 600:
            raise ValueError("keepalive_seconds must be an integer from 1 to 600")
        if not self.username or len(self.username) > 128 or not self.client_id.isascii() or not 1 <= len(self.client_id) <= 20:
            raise ValueError("username and client_id must be 1-128 / 1-20 ASCII characters")
        if not self.tls and not self.allow_cleartext:
            raise ValueError("tls=false needs allow_cleartext=true (the password would travel unencrypted)")

    @classmethod
    def from_settings(cls, settings: Mapping[str, Any], instance_id: str | None = None) -> "MqttConfig":
        try:
            tls = _flag(settings.get("tls"), True)
            host, port = parse_broker(settings["broker"], tls)
            username, ca = str(settings["username"]), settings.get("ca_file")
            explicit = settings.get("client_id")
            if explicit is not None and not (isinstance(explicit, str) and _EXPLICIT_ID.fullmatch(explicit)):
                raise ValueError
            client_id = explicit or derive_client_id(instance_id, host, port, username)
            return cls(host, port, username, client_id, tls, _flag(settings.get("allow_cleartext"), False), str(ca) if ca else None,
                       float(settings.get("listen_seconds", 5.0)), float(settings.get("timeout_seconds", 5.0)),
                       int(settings.get("max_messages", 5000)), settings.get("keepalive_seconds", 30),
                       parse_layout(settings["topic_layout"]) if "topic_layout" in settings else None,
                       float(settings.get("discover_seconds", 60.0)))
        except (KeyError, TypeError, ValueError):
            raise ValueError("invalid MQTT settings (broker, username, tls/allow_cleartext, ca_file, listen_seconds, timeout_seconds, "
                             "max_messages, keepalive_seconds, client_id, topic_layout, discover_seconds)") from None
