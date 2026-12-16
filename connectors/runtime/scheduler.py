"""Per-instance scheduler: a due-check over instances plus a bounded worker pool. It never runs the same instance twice at once.

``tick(now)`` is deterministic (the clock is passed in), so the scheduling rules are testable without sleeping. ``start`` only
adds a thread that calls ``tick`` every ``poll_seconds``. Overlap is prevented by ``Instance.claim`` (atomic); retries and
backoff are decided by the instance's failure handling, not here.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable, Iterable

from .lifecycle import Instance

log = logging.getLogger("anzma.connectors.runtime")


class Scheduler:
    def __init__(self, instances: Callable[[], Iterable[Instance]], *, max_workers: int = 4, poll_seconds: float = 1.0,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        if not 1 <= max_workers <= 64:
            raise ValueError("max_workers must be from 1 to 64")
        self._instances, self._clock, self._poll = instances, clock, poll_seconds
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="anzma-connector")
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self, now: datetime | None = None) -> list[Future]:
        now = now or self._clock()
        futures = []
        for instance in list(self._instances()):
            if instance.claim(now):                    # the claim is taken here, so the next tick cannot start a second run
                futures.append(self._pool.submit(self._run, instance, now))
        return futures

    @staticmethod
    def _run(instance: Instance, now: datetime) -> dict:
        try:
            return instance.execute(now)
        except Exception as exc:   # noqa: BLE001 - execute() handles adapter errors; this is the last guard for the worker
            log.error("instance %s run crashed (%s)", instance.config.instance_id, type(exc).__name__)
            return {"ok": False, "category": "UNCLASSIFIED"}

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception as exc:   # noqa: BLE001
                    log.error("scheduler tick failed (%s)", type(exc).__name__)
                self._stop.wait(self._poll)
        self._thread = threading.Thread(target=loop, name="anzma-connector-scheduler", daemon=True)
        self._thread.start()

    def shutdown(self, wait: bool = True) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self._pool.shutdown(wait=wait, cancel_futures=True)
