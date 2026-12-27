"""Saved BMS connections (connection phase only): the catalogue of implemented connection profiles, validation of the form values,
credential handling, the retry guard, and the classification of a connector-runtime test result.

Core never imports connector code and never connects to a building system: it validates the SHAPE of a connection, stores it, and asks
the connector runtime (HTTP, by the router) to test it. The runtime re-validates everything with the adapter's own rules and applies the
destination policy; this module is the first line, not the authority.

Secrets: a profile field with ``secret=True`` is write-only. It is encrypted in PostgreSQL (see ``db.impl.connection_rows``), is never in
a response, a log line, an audit row or an error, and leaves the box only through ``prepare_test`` for one runtime call.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Mapping
from urllib.parse import urlsplit

from app.boxes.config.api import config_box
from app.boxes.db import api as db_api
from app.boxes.ingestion.errors import IngestionError

logger = logging.getLogger("anzma.ingestion.connections")

HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9._-]{0,251}[A-Za-z0-9])?")
CA_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
USERNAME_MAX = 128
SECRET_MIN, SECRET_MAX = 1, 4096
NAME_MAX = 120
TEST_COOLDOWN_SECONDS = 5
FAILURE_COOLDOWN_SECONDS = 15
STATUSES = ("untested", "connected", "connected_with_warnings", "connection_failed", "authentication_failed", "configuration_invalid",
            "connection_lost")
# Test outcome -> saved status. A failed stage decides it (the runtime names the stage and a category).
_CONFIG_STAGES = {"configuration", "destination"}


def _field(name: str, label: str, kind: str, *, group: str, required: bool = False, default: Any = None, help: str = "", secret: bool = False,
           minimum: float | None = None, maximum: float | None = None, placeholder: str = "", show_when: tuple[str, Any] | None = None) -> dict[str, Any]:
    return {"name": name, "label": label, "kind": kind, "group": group, "required": required, "default": default, "help": help,
            "secret": secret, "min": minimum, "max": maximum, "placeholder": placeholder,
            "show_when": None if show_when is None else {"field": show_when[0], "equals": show_when[1]}}


# One entry per IMPLEMENTED connector. ``vendor_support`` is stated separately from ``protocol``: a protocol adapter does not imply
# that any particular vendor's product is supported. ``verified_with`` says what real-world evidence exists (nothing here is claimed live).
PROFILES: tuple[dict[str, Any], ...] = (
    {"profile_id": "ebo-ews", "adapter_id": "anzma.ebo-ews", "title": "Schneider Electric EcoStruxure Building Operation (EWS)",
     "protocol": "EcoStruxure Web Services (SOAP over HTTPS)", "vendor": "Schneider Electric", "product": "EcoStruxure Building Operation",
     "vendor_support": "vendor-specific",
     "summary": "Vendor-specific connector for EBO's EcoStruxure Web Services.",
     "authentication": ["HTTP Digest (SHA-256) with a user name and password"],
     "limitations": ["Read-only: the connection check calls GetWebServiceInformation and nothing else.",
                     "Certificate verification is always on. A private CA is supplied as a CA certificate reference.",
                     "Verified against a lab EBO 6.0.4.90 with one live call; not verified with other versions or sites."],
     "fixed": {"endpoint": "/EcoStruxure/DataExchange", "auth_method": "HTTP Digest SHA-256"},
     "fields": [
         _field("host", "Server host or IP address", "text", group="connection", required=True, placeholder="ebo.example.site",
                help="The EBO server's name or IPv4 address, without https:// or a path."),
         _field("port", "Port", "number", group="connection", required=True, default=443, minimum=1, maximum=65535,
                help="HTTPS port of the EcoStruxure Web Services (usually 443)."),
         _field("username", "User name", "text", group="authentication", required=True, help="An EBO account with permission to use Web Services."),
         _field("password", "Password", "password", group="authentication", required=True, secret=True,
                help="Stored encrypted. It is never shown again; leave blank when editing to keep the saved password."),
         _field("ca_file", "CA certificate reference", "text", group="security", placeholder="my-site-root-ca.pem",
                help="File name of the PEM certificate of the authority that signed the EBO server certificate, placed by your administrator in the "
                     "connector runtime's CA folder. Leave blank if the certificate is signed by a public authority."),
         _field("timeout", "Request timeout (seconds)", "number", group="advanced", default=30, minimum=1, maximum=60,
                help="Per request. The connection test itself is capped at 10 seconds.")]},
    {"profile_id": "bacnet-ip", "adapter_id": "anzma.bacnet-ip", "title": "BACnet/IP",
     "protocol": "BACnet/IP (UDP)", "vendor": None, "product": None, "vendor_support": "protocol-only",
     "summary": "Vendor-neutral protocol connector. It does not imply support for any particular vendor's product.",
     "authentication": ["None: BACnet/IP has no credentials"],
     "limitations": ["Unicast Who-Is to the listed device addresses only; there is no broadcast sweep, no BBMD and no foreign-device registration.",
                     "The local network interface is chosen by the connector runtime host, not configured here.",
                     "Verified against the simulator only, not against a real device."],
     "fixed": {}, "fields": [
         _field("device_addresses", "Device addresses", "text", group="connection", required=True, placeholder="10.20.1.15, 10.20.1.16:47809",
                help="Comma-separated device IP addresses or host names, each optionally with a UDP port (default 47808). Up to 64."),
         _field("timeout_seconds", "Answer timeout (seconds)", "number", group="advanced", default=3, minimum=0.05, maximum=60,
                help="How long to wait for each device. The connection test caps this at 5 seconds."),
         _field("retries", "Retries", "number", group="advanced", default=1, minimum=0, maximum=5,
                help="Extra attempts per device. The connection test uses at most 1.")]},
    {"profile_id": "mqtt", "adapter_id": "anzma.mqtt", "title": "MQTT broker",
     "protocol": "MQTT 3.1.1 (TCP, TLS by default)", "vendor": None, "product": None, "vendor_support": "protocol-only",
     "summary": "Vendor-neutral protocol connector for a customer's MQTT broker.",
     "authentication": ["User name and password"],
     "limitations": ["MQTT 3.1.1 only; anonymous brokers are not supported; no Sparkplug B decoding.",
                     "Topics are not part of a connection. They belong to the Site Mapping, which is a separate step.",
                     "Verified against the simulator only, not against a real broker."],
     "fixed": {}, "fields": [
         _field("host", "Broker host or IP address", "text", group="connection", required=True, placeholder="broker.example.site"),
         _field("port", "Port", "number", group="connection", required=True, default=8883, minimum=1, maximum=65535,
                help="Usually 8883 with TLS, 1883 without."),
         _field("tls", "Use TLS (recommended)", "boolean", group="security", default=True,
                help="The broker's certificate and host name are verified."),
         _field("allow_cleartext", "I understand the user name and password will be sent unencrypted", "boolean", group="security", default=False,
                show_when=("tls", False),
                help="Only for a trusted, isolated site network. A broker on a public address is refused."),
         _field("ca_file", "CA certificate reference", "text", group="security", placeholder="my-site-root-ca.pem", show_when=("tls", True),
                help="File name of the PEM certificate of the broker's certificate authority, placed by your administrator in the runtime's CA folder."),
         _field("username", "User name", "text", group="authentication", required=True),
         _field("password", "Password", "password", group="authentication", required=True, secret=True,
                help="Stored encrypted. It is never shown again; leave blank when editing to keep the saved password."),
         _field("timeout_seconds", "Connect timeout (seconds)", "number", group="advanced", default=5, minimum=0.1, maximum=60,
                help="The connection test caps this at 10 seconds.")]},
)
_BY_ID = {p["profile_id"]: p for p in PROFILES}


def profiles() -> list[dict[str, Any]]:
    return json.loads(json.dumps(list(PROFILES)))      # a deep copy: callers cannot mutate the catalogue


def _invalid(errors: dict[str, str]) -> IngestionError:
    err = IngestionError(422, "CONNECTION_INVALID", "Some fields need attention.")
    err.field_errors = errors     # type: ignore[attr-defined]  - field name -> fixed message (never the submitted value)
    return err


def _number(value: Any, spec: Mapping[str, Any]) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value) if isinstance(value, str) else value
    except ValueError:
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    if spec["min"] is not None and number < spec["min"] or spec["max"] is not None and number > spec["max"]:
        return None
    return int(number) if float(number).is_integer() and spec["name"] in ("port", "retries", "timeout") else number


def _host_problem(host: str) -> str | None:
    if not HOST.fullmatch(host) or len(host) > 253:
        return "Enter a host name or IPv4 address only: no https://, path, port or spaces."
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved:
        return "This address can never be used for a building system connection."
    return None


def validate_values(profile_id: str, values: Mapping[str, Any], *, creating: bool, has_secret: bool = False) -> tuple[dict[str, Any], dict[str, str] | None]:
    """``(settings, secrets)`` for the connector runtime from the form values. Raises ``CONNECTION_INVALID`` (422) with per-field messages.

    ``secrets`` is None when no new credential was supplied (editing: keep the saved one). Unknown fields are refused, so nothing the
    profile does not define can reach the runtime."""
    profile = _BY_ID.get(profile_id)
    if profile is None:
        raise IngestionError(422, "PROFILE_UNKNOWN", "Choose one of the supported connectors.")
    if not isinstance(values, Mapping):
        raise _invalid({"_form": "The connection values are malformed."})
    specs = {f["name"]: f for f in profile["fields"]}
    errors: dict[str, str] = {name: "This field is not used by this connector." for name in values if name not in specs}
    clean: dict[str, Any] = {}
    for name, spec in specs.items():
        raw = values.get(name)
        if spec["secret"]:
            if raw in (None, ""):
                if spec["required"] and (creating or not has_secret):
                    errors[name] = "Required."
                continue
            if not isinstance(raw, str) or not SECRET_MIN <= len(raw) <= SECRET_MAX or any(ord(c) < 32 or ord(c) == 127 for c in raw):
                errors[name] = "Enter 1 to 4096 characters without control characters."
                continue
            clean[name] = raw
            continue
        if raw is None or raw == "":
            raw = spec["default"]
        if raw is None or raw == "":
            if spec["required"]:
                errors[name] = "Required."
            continue
        if spec["kind"] == "boolean":
            if not isinstance(raw, bool):
                errors[name] = "Choose on or off."
            else:
                clean[name] = raw
        elif spec["kind"] == "number":
            number = _number(raw, spec)
            if number is None:
                errors[name] = f"Enter a number between {spec['min']:g} and {spec['max']:g}."
            else:
                clean[name] = number
        else:
            if not isinstance(raw, str) or any(ord(c) < 32 or ord(c) == 127 for c in raw) or len(raw) > 1024:
                errors[name] = "Enter plain text."
                continue
            clean[name] = raw.strip()
    if errors:
        raise _invalid(errors)
    problems: dict[str, str] = {}
    if profile_id in ("ebo-ews", "mqtt"):
        if "host" in clean and (message := _host_problem(clean["host"])):
            problems["host"] = message
        if not clean.get("username") or len(clean["username"]) > USERNAME_MAX:
            problems["username"] = f"Enter a user name of up to {USERNAME_MAX} characters."
        if clean.get("ca_file") and not CA_NAME.fullmatch(clean["ca_file"]):
            problems["ca_file"] = "Enter only the certificate's file name, for example my-site-root-ca.pem (no folder)."
    if profile_id == "mqtt":
        if clean.get("tls", True) is False and clean.get("allow_cleartext") is not True:
            problems["allow_cleartext"] = "Confirm that the credentials may be sent unencrypted, or turn TLS on."
        if clean.get("tls", True) is not False and clean.get("allow_cleartext"):
            problems["allow_cleartext"] = "Not needed while TLS is on."
        if clean.get("tls") is False and clean.get("ca_file"):
            problems["ca_file"] = "A CA certificate only applies when TLS is on."
    if profile_id == "bacnet-ip":
        parts = [p.strip() for p in clean["device_addresses"].split(",") if p.strip()]
        if not 1 <= len(parts) <= 64 or len(set(parts)) != len(parts):
            problems["device_addresses"] = "Enter 1 to 64 different device addresses."
        else:
            for part in parts:
                host, _, port = part.partition(":")
                bad = _host_problem(host) if host else "Each address needs a host."
                if not bad and port and (not port.isdigit() or not 1 <= int(port) <= 65535):
                    bad = "The UDP port must be 1 to 65535."
                if bad:
                    problems["device_addresses"] = f"'{part[:60]}': {bad}"
                    break
    if problems:
        raise _invalid(problems)
    return _settings(profile_id, clean), ({k: v for k, v in clean.items() if specs[k]["secret"]} or None)


def _settings(profile_id: str, v: Mapping[str, Any]) -> dict[str, Any]:
    if profile_id == "ebo-ews":
        port = int(v["port"])
        out: dict[str, Any] = {"base_url": f"https://{v['host']}" + ("" if port == 443 else f":{port}"), "user": v["username"]}
        if v.get("ca_file"):
            out["ca_file"] = v["ca_file"]
        if v.get("timeout") is not None and v["timeout"] != 30:
            out["timeout"] = v["timeout"]
        return out
    if profile_id == "mqtt":
        tls = v.get("tls", True) is not False
        out = {"broker": f"{v['host']}:{int(v['port'])}", "username": v["username"], "tls": tls}
        if not tls:
            out["allow_cleartext"] = True
        if tls and v.get("ca_file"):
            out["ca_file"] = v["ca_file"]
        if v.get("timeout_seconds") is not None and v["timeout_seconds"] != 5:
            out["timeout_seconds"] = v["timeout_seconds"]
        return out
    out = {"device_addresses": ", ".join(p.strip() for p in v["device_addresses"].split(",") if p.strip())}
    for key, default in (("timeout_seconds", 3), ("retries", 1)):
        if v.get(key) is not None and v[key] != default:
            out[key] = v[key]
    return out


def form_values(profile_id: str, settings: Mapping[str, Any]) -> dict[str, Any]:
    """The non-secret form values that produced ``settings`` (the inverse of ``_settings``), so the wizard can edit a saved connection."""
    if profile_id == "ebo-ews":
        parts = urlsplit(str(settings.get("base_url", "")))
        return {"host": parts.hostname or "", "port": parts.port or 443, "username": settings.get("user", ""),
                "ca_file": settings.get("ca_file", ""), "timeout": settings.get("timeout", 30)}
    if profile_id == "mqtt":
        host, _, port = str(settings.get("broker", "")).partition(":")
        tls = settings.get("tls", True) is not False
        return {"host": host, "port": int(port) if port.isdigit() else (8883 if tls else 1883), "tls": tls,
                "allow_cleartext": bool(settings.get("allow_cleartext", False)), "ca_file": settings.get("ca_file", ""),
                "username": settings.get("username", ""), "timeout_seconds": settings.get("timeout_seconds", 5)}
    return {"device_addresses": settings.get("device_addresses", ""), "timeout_seconds": settings.get("timeout_seconds", 3),
            "retries": settings.get("retries", 1)}


def _iso(value: Any) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if hasattr(value, "isoformat") else value


def _credentials_name(profile_id: str) -> str | None:
    return "username" if any(f["secret"] for f in _BY_ID[profile_id]["fields"]) else None


def _guard(row: Mapping[str, Any], now: datetime) -> dict[str, Any] | None:
    """Why a test must not run now, or None. A failed authentication is never retried with the same credentials: a wrong password sent
    again can lock the account on the building system."""
    if row["status"] == "authentication_failed" and row["last_test_credentials_version"] == row["credentials_version"]:
        return {"code": "AUTH_RETRY_BLOCKED", "retry_after_seconds": None,
                "message": "The last test failed authentication. Save a changed user name or password before testing again, so the account is not locked out."}
    tested = row["last_tested_at"]
    if tested is not None:
        wait = (FAILURE_COOLDOWN_SECONDS if row["status"] in ("connection_failed", "connection_lost", "configuration_invalid") else TEST_COOLDOWN_SECONDS)
        remaining = wait - (now - tested).total_seconds()
        if remaining > 0:
            return {"code": "TEST_TOO_SOON", "retry_after_seconds": int(remaining) + 1,
                    "message": f"A test ran moments ago. Wait {int(remaining) + 1} seconds before testing again."}
    return None


def _public(row: Mapping[str, Any], last_test: Mapping[str, Any] | None, now: datetime) -> dict[str, Any]:
    profile = _BY_ID.get(row["profile_id"])
    guard = _guard(row, now)
    return {"connection_id": row["connection_id"], "name": row["name"], "profile_id": row["profile_id"], "adapter_id": row["adapter_id"],
            "protocol": profile["protocol"] if profile else row["adapter_id"], "vendor": row["vendor"], "product_model": row["product_model"],
            "building_code": row["building_code"], "values": form_values(row["profile_id"], row["settings"]) if profile else {},
            "secrets": {f["name"]: bool(row["has_secret"]) for f in (profile["fields"] if profile else []) if f["secret"]},
            "status": row["status"], "last_tested_at": _iso(row["last_tested_at"]), "last_success_at": _iso(row["last_success_at"]),
            "config_version": row["config_version"], "can_test": guard is None, "test_blocked": guard,
            "last_test": None if last_test is None else _public_test(last_test),
            "created_at": _iso(row["created_at"]), "updated_at": _iso(row["updated_at"])}


def _public_test(row: Mapping[str, Any]) -> dict[str, Any]:
    return {"test_id": row["test_id"], "tested_at": _iso(row["tested_at"]), "duration_ms": row["duration_ms"], "status": row["status"], "ok": row["ok"],
            "category": row["category"], "code": row["code"], "failed_stage": row["failed_stage"], "warnings": list(row["warnings"] or []),
            "stages": row["stages"], "config_version": row["config_version"]}


def _clean_details(value: Any, depth: int = 0) -> Any:
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, str):
        return value[:200]
    if depth < 2 and isinstance(value, (list, tuple)):
        return [_clean_details(v, depth + 1) for v in list(value)[:8]]
    if depth < 2 and isinstance(value, Mapping):
        return {str(k)[:40]: _clean_details(v, depth + 1) for k, v in list(value.items())[:10]}
    return None


def classify(result: Mapping[str, Any], previous_status: str, secrets: Mapping[str, str]) -> dict[str, Any]:
    """The saved outcome of a runtime test document: fixed keys only, details reduced to scalars, any credential text redacted."""
    stages = []
    for s in result.get("stages", []) if isinstance(result.get("stages"), list) else []:
        if not isinstance(s, Mapping):
            continue
        stages.append({"id": str(s.get("id", ""))[:40], "status": str(s.get("status", ""))[:20], "message": str(s.get("message", ""))[:300],
                       "category": s.get("category") if isinstance(s.get("category"), str) else None,
                       "code": s.get("code") if isinstance(s.get("code"), str) else None,
                       "hint": str(s["hint"])[:400] if isinstance(s.get("hint"), str) else None, "details": _clean_details(s.get("details") or {}),
                       "started_at": s.get("started_at") if isinstance(s.get("started_at"), str) else None,
                       "duration_ms": s.get("duration_ms") if isinstance(s.get("duration_ms"), int) else None})
    text = json.dumps(stages)
    for value in secrets.values():
        if value and value in text:
            stages = json.loads(text.replace(json.dumps(value)[1:-1], "[redacted]"))
    ok = result.get("ok") is True
    warnings = [w for w in result.get("warnings", []) if isinstance(w, str)][:8] if isinstance(result.get("warnings"), list) else []
    failed = result.get("failed_stage") if isinstance(result.get("failed_stage"), str) else None
    category = result.get("category") if isinstance(result.get("category"), str) else None
    if ok:
        status = "connected_with_warnings" if warnings else "connected"
    elif category == "authentication":
        status = "authentication_failed"
    elif failed in _CONFIG_STAGES:
        status = "configuration_invalid"
    elif previous_status in ("connected", "connected_with_warnings", "connection_lost"):
        status = "connection_lost"
    else:
        status = "connection_failed"
    return {"status": status, "ok": ok, "category": None if ok else category, "code": None if ok else (result.get("code") if isinstance(result.get("code"), str) else None),
            "failed_stage": None if ok else failed, "warnings": warnings, "stages": stages,
            "duration_ms": result.get("duration_ms") if isinstance(result.get("duration_ms"), int) else 0}


class ConnectionsMixin:
    """Methods of ``IngestionImpl`` for saved connections. ``self.db`` is its ConnectionProvider."""

    def _connection_session(self, fn):
        from app.boxes.ingestion.impl.box import DB_ERRORS
        try:
            conn = self.db.connection()
            try:
                with conn.cursor() as cur:
                    if not db_api.connections_schema_ready(cur):
                        raise IngestionError(503, "CONNECTIONS_SCHEMA_NOT_APPLIED", "Apply database migration 032 before using connections.")
                    out = fn(conn, cur)
                    return out
            finally:
                conn.close()
        except DB_ERRORS as exc:
            logger.error("connection store unavailable (%s)", type(exc).__name__)
            raise IngestionError(503, "SERVICE_UNAVAILABLE", "The connection store is temporarily unavailable.", retryable=True) from None

    @staticmethod
    def _key() -> tuple[str, str]:
        settings = config_box().connectors()
        if len(settings.encryption_key) < 32:
            raise IngestionError(503, "SECRET_STORAGE_NOT_CONFIGURED",
                                 "Credential storage is not configured. Ask the system administrator to set ANZMA_CONNECTOR_ENCRYPTION_KEY (at least 32 characters).")
        return settings.encryption_key, settings.encryption_key_id

    @staticmethod
    def _visible(row: Mapping[str, Any] | None, building_ids) -> bool:
        return row is not None and (building_ids is None or row["building_id"] in building_ids)

    def connection_profiles(self) -> list[dict[str, Any]]:
        return profiles()

    def list_connections(self, *, building_ids) -> list[dict[str, Any]]:
        def run(conn, cur):
            now = datetime.now(timezone.utc)
            return [_public(r, db_api.last_test_row(cur, r["connection_id"]), now) for r in db_api.list_connection_rows(cur, building_ids)]
        return self._connection_session(run)

    def get_connection(self, connection_id: str, *, building_ids) -> dict[str, Any]:
        def run(conn, cur):
            row = db_api.get_connection_row(cur, connection_id)
            if not self._visible(row, building_ids):
                raise IngestionError(404, "CONNECTION_NOT_FOUND", "The connection was not found.")
            out = _public(row, db_api.last_test_row(cur, connection_id), datetime.now(timezone.utc))
            out["history"] = [_public_test(t) for t in db_api.recent_test_rows(cur, connection_id)]
            return out
        return self._connection_session(run)

    def create_connection(self, body: Mapping[str, Any], *, building_id: int | None, actor: Mapping[str, Any]) -> dict[str, Any]:
        profile_id = body.get("profile_id")
        name = self._text(body.get("name"), "name", required=True)
        vendor, model = self._text(body.get("vendor"), "vendor"), self._text(body.get("product_model"), "product_model")
        settings, secrets = validate_values(profile_id if isinstance(profile_id, str) else "", body.get("values") or {}, creating=True)
        adapter_id = _BY_ID[profile_id]["adapter_id"]
        key = self._key() if secrets else ("", "")

        def run(conn, cur):
            if db_api.name_taken(cur, name):
                raise _invalid({"name": "A connection with this name already exists."})
            new_id = db_api.insert_connection(cur, name=name, profile_id=profile_id, adapter_id=adapter_id, vendor=vendor, product_model=model,
                                              building_id=building_id, settings=settings, secret_json=json.dumps(secrets) if secrets else None,
                                              key=key[0], key_id=key[1], user_id=actor.get("user_id"))
            db_api.insert_connection_audit(cur, actor_user_id=actor.get("user_id"), actor_email=actor.get("email"), action="connection.created",
                                           connection_id=new_id, detail={"profile_id": profile_id, "name": name, "has_secret": bool(secrets)})
            conn.commit()
            return new_id
        new_id = self._connection_session(run)
        return self.get_connection(new_id, building_ids=None)

    def update_connection(self, connection_id: str, body: Mapping[str, Any], *, building_id: int | None, building_ids, actor: Mapping[str, Any]) -> dict[str, Any]:
        name = self._text(body.get("name"), "name", required=True)
        vendor, model = self._text(body.get("vendor"), "vendor"), self._text(body.get("product_model"), "product_model")
        expected = body.get("config_version")

        def run(conn, cur):
            row = db_api.get_connection_row(cur, connection_id, lock=True)
            if not self._visible(row, building_ids):
                raise IngestionError(404, "CONNECTION_NOT_FOUND", "The connection was not found.")
            if isinstance(expected, int) and expected != row["config_version"]:
                raise IngestionError(409, "CONNECTION_CHANGED", "Someone else changed this connection. Reload it and apply your changes again.")
            settings, secrets = validate_values(row["profile_id"], body.get("values") or {}, creating=False, has_secret=row["has_secret"])
            if db_api.name_taken(cur, name, connection_id):
                raise _invalid({"name": "A connection with this name already exists."})
            key = self._key() if secrets else ("", "")
            user_changed = settings.get("user", settings.get("username")) != row["settings"].get("user", row["settings"].get("username"))
            db_api.update_connection(cur, connection_id, name=name, vendor=vendor, product_model=model, building_id=building_id, settings=settings,
                                     replace_secret_json=json.dumps(secrets) if secrets else None, key=key[0], key_id=key[1],
                                     credentials_changed=bool(secrets) or user_changed, user_id=actor.get("user_id"))
            db_api.insert_connection_audit(cur, actor_user_id=actor.get("user_id"), actor_email=actor.get("email"), action="connection.updated",
                                           connection_id=connection_id, detail={"credentials_changed": bool(secrets) or user_changed,
                                                                                 "password_replaced": bool(secrets)})
            conn.commit()
        self._connection_session(run)
        return self.get_connection(connection_id, building_ids=building_ids)

    def delete_connection(self, connection_id: str, *, building_ids, actor: Mapping[str, Any]) -> None:
        def run(conn, cur):
            row = db_api.get_connection_row(cur, connection_id, lock=True)
            if not self._visible(row, building_ids):
                raise IngestionError(404, "CONNECTION_NOT_FOUND", "The connection was not found.")
            db_api.delete_connection(cur, connection_id)
            db_api.insert_connection_audit(cur, actor_user_id=actor.get("user_id"), actor_email=actor.get("email"), action="connection.deleted",
                                           connection_id=connection_id, detail={"name": row["name"], "profile_id": row["profile_id"]})
            conn.commit()
        self._connection_session(run)

    def prepare_connection_test(self, connection_id: str, *, building_ids) -> dict[str, Any]:
        """Check the retry guard, claim the test slot (so two requests cannot both pass it) and return what the runtime needs.
        The credential leaves here in memory only: the caller must send it to the runtime and drop it."""
        def run(conn, cur):
            row = db_api.get_connection_row(cur, connection_id, lock=True)
            if not self._visible(row, building_ids):
                raise IngestionError(404, "CONNECTION_NOT_FOUND", "The connection was not found.")
            guard = _guard(row, datetime.now(timezone.utc))
            if guard:
                raise IngestionError(409 if guard["code"] == "AUTH_RETRY_BLOCKED" else 429, guard["code"], guard["message"],
                                     retryable=guard["code"] == "TEST_TOO_SOON", retry_after=guard["retry_after_seconds"])
            secrets: dict[str, str] = {}
            if row["has_secret"]:
                try:
                    plain = db_api.connection_secret(cur, connection_id, self._key()[0])
                except IngestionError:
                    raise
                except Exception as exc:    # noqa: BLE001 - a wrong key or a damaged value: type only
                    logger.error("stored credential could not be decrypted (%s)", type(exc).__name__)
                    conn.rollback()
                    raise IngestionError(503, "SECRET_UNREADABLE", "The saved credential could not be read. Save the password again.") from None
                secrets = json.loads(plain) if plain else {}
            db_api.claim_connection_test(cur, connection_id)
            conn.commit()
            return {"adapter_id": row["adapter_id"], "settings": dict(row["settings"]), "secrets": secrets, "config_version": row["config_version"],
                    "credentials_version": row["credentials_version"], "previous_status": row["status"]}
        return self._connection_session(run)

    def record_connection_test(self, connection_id: str, prepared: Mapping[str, Any], result: Mapping[str, Any], *, actor: Mapping[str, Any]) -> dict[str, Any]:
        outcome = classify(result, prepared["previous_status"], prepared["secrets"])

        def run(conn, cur):
            row = db_api.get_connection_row(cur, connection_id, lock=True)
            if row is None or row["config_version"] != prepared["config_version"]:
                return None      # the connection changed or was deleted while the test ran: the result describes a configuration that is gone
            db_api.insert_test_result(cur, connection_id, status=outcome["status"], ok=outcome["ok"], category=outcome["category"], code=outcome["code"],
                                      failed_stage=outcome["failed_stage"], warnings=outcome["warnings"], stages=outcome["stages"],
                                      duration_ms=outcome["duration_ms"], config_version=prepared["config_version"],
                                      credentials_version=prepared["credentials_version"], user_id=actor.get("user_id"))
            db_api.record_connection_status(cur, connection_id, status=outcome["status"], credentials_version=prepared["credentials_version"])
            db_api.insert_connection_audit(cur, actor_user_id=actor.get("user_id"), actor_email=actor.get("email"), action="connection.tested",
                                           connection_id=connection_id, detail={"status": outcome["status"], "failed_stage": outcome["failed_stage"],
                                                                                 "code": outcome["code"]})
            conn.commit()
            return True
        self._connection_session(run)
        return self.get_connection(connection_id, building_ids=None)

    def record_connection_test_unavailable(self, connection_id: str, *, actor: Mapping[str, Any], code: str) -> None:
        """The runtime could not be asked. Nothing is claimed about the building system; only the audit trail records the attempt."""
        def run(conn, cur):
            db_api.insert_connection_audit(cur, actor_user_id=actor.get("user_id"), actor_email=actor.get("email"), action="connection.test_unavailable",
                                           connection_id=connection_id, detail={"code": code})
            conn.commit()
        try:
            self._connection_session(run)
        except IngestionError:
            pass

    @staticmethod
    def _text(value: Any, name: str, *, required: bool = False) -> str | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            if required:
                raise _invalid({name: "Required."})
            return None
        if not isinstance(value, str) or len(value.strip()) > NAME_MAX or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise _invalid({name: f"Enter up to {NAME_MAX} characters of plain text."})
        return value.strip()
