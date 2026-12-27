"""Registers the Reference REST adapter with the universal runtime. Adapter-side only: the runtime knows nothing of this module.

Instance settings: ``base_url`` (required) and optional ``timeout_seconds``. Setting ``source_code`` turns on scheduled sync, which
then also needs ``building_code`` and ``state_path`` (the adapter's own durable checkpoint/outbox). Without ``source_code`` the
instance is monitored (connection test and health) only. The only credential is the ``token`` secret reference.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from connectors.engine.errors import ConnectorError
from connectors.engine.records import utc_z
from connectors.reference_rest.checkpoint import SyncCheckpointStore
from connectors.reference_rest.connector import ReferenceRESTConnector, _validate_url, run_checkpointed_sync
from connectors.runtime.lifecycle import RunContext, SyncOutcome
from connectors.runtime.registry import AdapterRegistration
from connectors.sdk import load_descriptor, load_manifest

_DIR = Path(__file__).parent
SYNC_KEYS = ("source_code", "building_code", "state_path")
DEFAULT_LOOKBACK_SECONDS = 90 * 86400   # reaches the made-up November events; Core accepts nothing older than 90 days


def _validate(settings: Mapping[str, Any]) -> None:
    _validate_url(str(settings["base_url"]), "base_url")      # raises ConnectorError (a RuntimeError); normalise below
    if any(k in settings for k in SYNC_KEYS) and not all(k in settings for k in SYNC_KEYS):
        raise ValueError("source_code, building_code and state_path must be given together")


def _validate_settings(settings: Mapping[str, Any]) -> None:
    try:
        _validate(settings)
    except ConnectorError as exc:
        raise ValueError(str(exc)) from None


def _build(settings: Mapping[str, Any], secrets: Mapping[str, str]) -> ReferenceRESTConnector:
    from connectors.runner.service import peer_blocked      # link-local/metadata/unspecified/multicast peers are never contacted
    return ReferenceRESTConnector(str(settings["base_url"]), secrets["token"],
                                  timeout=float(settings.get("timeout_seconds", 10.0)),
                                  peer_check=lambda address: not peer_blocked(address, strict=False))


def _build_sync(connector: ReferenceRESTConnector, settings: Mapping[str, Any]):
    if "source_code" not in settings:
        return None
    source, building = str(settings["source_code"]), str(settings["building_code"])
    store = SyncCheckpointStore(str(settings["state_path"]))
    lookback = timedelta(seconds=float(settings.get("lookback_seconds", DEFAULT_LOOKBACK_SECONDS)))

    def window(now: datetime) -> tuple[str, str] | None:
        try:
            state = store.state(source, building)
        except RuntimeError:
            state = None
        end = now.astimezone(timezone.utc).replace(microsecond=0)
        if state and state["status"] == "RUNNING":          # resume exactly the interrupted range (the checkpoint requires it)
            return state["from_utc"], state["to_utc"]
        start = (datetime.fromisoformat(state["to_utc"].replace("Z", "+00:00"))
                 if state and state["status"] == "COMPLETE" else end - lookback)
        return (utc_z(start), utc_z(end)) if end > start else None

    def job(ctx: RunContext) -> SyncOutcome:
        if ctx.sink is None:
            raise ConnectorError("no Core connection is configured for this runtime")
        bounds = window(ctx.now)
        if bounds is None:
            return SyncOutcome(True, 0, "nothing new to read yet")
        result = run_checkpointed_sync(connector, store, source, building, bounds[0], bounds[1], "", "",
                                       push=lambda _url, _token, batch: dict(ctx.sink.submit(batch)))
        return SyncOutcome(result["status"] == "COMPLETE", len(result["core_results"]), result["status"])
    return job


def registration() -> AdapterRegistration:
    manifest = load_manifest(_DIR / "manifest.json")
    return AdapterRegistration(manifest, load_descriptor(_DIR / "descriptor.json", manifest), _build, _build_sync,
                               optional_settings=("timeout_seconds", "lookback_seconds") + SYNC_KEYS, durable_outbox=False,     # it has its own checkpoint and outbox
                               synthetic=True,           # made-up data, never a customer site
                               validate_settings=_validate_settings)
