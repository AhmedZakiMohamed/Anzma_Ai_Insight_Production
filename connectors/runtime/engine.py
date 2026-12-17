"""The universal runtime: registry + instances + scheduler behind one interface. Adapters -> this runtime -> Core APIs.

Nothing here knows a protocol. It runs whatever is registered through the same calls (add, test, start, stop, health, status),
holds no credentials beyond the lifetime of an instance's connector, and talks to Core only through the injected ``CoreSink``.
"""
from __future__ import annotations

import threading
from concurrent.futures import Future
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from .config import ConfigurationError, InstanceConfig, SecretStore, validate_instance_config
from .core_sink import CoreSink
from .lifecycle import Instance
from .registry import ConnectorRegistry
from .scheduler import Scheduler


class RuntimeEngine:
    def __init__(self, registry: ConnectorRegistry, secrets: SecretStore, sink: CoreSink | None = None, *,
                 sink_factory: Callable[[str], CoreSink] | None = None, max_workers: int = 4, poll_seconds: float = 1.0, clock: Callable[[], datetime] | None = None,
                 outbox_dir: str | None = None):
        self.registry, self._secrets, self._sink, self._sink_factory = registry, secrets, sink, sink_factory
        self._outbox_dir = outbox_dir       # None = no durable outbox (the adapter's sink is used directly)
        self._instances: dict[str, Instance] = {}
        self._lock = threading.Lock()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        kwargs = {"clock": clock} if clock else {}
        self.scheduler = Scheduler(self._snapshot, max_workers=max_workers, poll_seconds=poll_seconds, **kwargs)

    def _snapshot(self) -> list[Instance]:
        with self._lock:
            return list(self._instances.values())

    def _get(self, instance_id: str) -> Instance:
        with self._lock:
            try:
                return self._instances[instance_id]
            except KeyError:
                raise KeyError(f"instance {instance_id!r} does not exist") from None

    # configuration
    def add_instance(self, config: InstanceConfig) -> Instance:
        registration = self.registry.get(config.adapter_id)     # UnknownAdapter if not registered
        validate_instance_config(config, registration)
        instance = Instance(config, registration, self._secrets, self._sink, self._sink_factory, self._outbox_dir, self._clock)
        with self._lock:
            if config.instance_id in self._instances:
                raise ConfigurationError(f"instance {config.instance_id!r} already exists")
            self._instances[config.instance_id] = instance
        return instance

    def remove_instance(self, instance_id: str) -> None:
        instance = self._get(instance_id)
        if not instance.stop():
            raise RuntimeError("the instance still has a run in flight")
        with self._lock:
            self._instances.pop(instance_id, None)

    # lifecycle (same calls for every adapter)
    def test_connection(self, instance_id: str) -> dict[str, Any]:
        return self._get(instance_id).test_connection()

    def start(self, instance_id: str) -> None:
        self._get(instance_id).start(self._clock())

    def stop(self, instance_id: str) -> bool:
        return self._get(instance_id).stop()

    def reset(self, instance_id: str) -> None:
        self._get(instance_id).reset()

    def health(self, instance_id: str) -> dict[str, Any]:
        return self._get(instance_id).health()

    def status(self, instance_id: str) -> Mapping[str, Any]:
        return self._get(instance_id).status()

    def statuses(self) -> list[Mapping[str, Any]]:
        return [i.status() for i in self._snapshot()]

    # scheduling
    def tick(self, now: datetime | None = None) -> list[Future]:
        return self.scheduler.tick(now)

    def run_scheduler(self) -> None:
        self.scheduler.start()

    def shutdown(self) -> None:
        for instance in self._snapshot():
            instance.stop()
        self.scheduler.shutdown()
