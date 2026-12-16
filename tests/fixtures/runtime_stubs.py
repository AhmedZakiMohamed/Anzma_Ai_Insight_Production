"""Stub adapters for the runtime tests. They implement the SDK lifecycle only and are registered like any other adapter."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from connectors.runtime import AdapterRegistration, SyncOutcome
from connectors.sdk import (AdapterDescriptor, ConnectionTest, ConnectorHealth, ConnectorManifest, ConnectorFailure,
                            ErrorCategory)

T0 = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)


def manifest(adapter_id: str) -> ConnectorManifest:
    return ConnectorManifest(adapter_id, "0.1.0", "connector-manifest/1.0", "stub-vendor", ("building_management",),
                             ("history.events",), ("bearer",), "none", "historical_poll", "0.1.0")


def descriptor(adapter_id: str, *, config=None, capabilities=("events.history",)) -> AdapterDescriptor:
    return AdapterDescriptor.from_mapping({
        "descriptor_contract": "adapter-descriptor/1.0", "adapter_id": adapter_id, "adapter_version": "0.1.0",
        "capabilities": [{"name": c, "limitations": []} for c in capabilities], "collection_modes": ["poll"],
        "timestamps": {"availability": "provided", "source": "source_system"},
        "quality": {"availability": "unknown", "source": "unknown"}, "max_batch_size": 10, "operation_policy": "read_only",
        "required_config": config or [{"name": "endpoint", "secret": False}, {"name": "key", "secret": True}]})


class StubConnector:
    """Connector whose behaviour a test scripts: ``plan`` is a list consumed one call at a time (None = ok, else an exception)."""

    def __init__(self, adapter_id, settings, secrets, plan=None):
        self.manifest, self.settings, self._secrets = manifest(adapter_id), settings, secrets
        self.plan, self.calls, self.closed = list(plan or []), 0, False

    def _next(self):
        self.calls += 1
        step = self.plan.pop(0) if self.plan else None
        if isinstance(step, BaseException):
            raise step
        return step

    def test_connection(self):
        self._next()
        return ConnectionTest(True, T0.isoformat(), self.manifest.capabilities, 1)

    def health(self):
        self._next()
        return ConnectorHealth("CONNECTED", T0.isoformat(), T0.isoformat())

    def close(self):
        self.closed = True


def stub_registration(adapter_id="stub.one", *, plan=None, sync=None, built=None, config=None):
    """``built`` collects every connector the registration builds. ``sync`` is a job(RunContext)->SyncOutcome."""
    def build(settings, secrets):
        c = StubConnector(adapter_id, settings, secrets, plan)
        if built is not None:
            built.append(c)
        return c
    return AdapterRegistration(manifest(adapter_id), descriptor(adapter_id, config=config), build,
                               (lambda connector, settings: sync) if sync else None,
                               optional_settings=("interval_hint",))


def failure(category: ErrorCategory, text="boom"):
    return ConnectorFailure(category, text)
