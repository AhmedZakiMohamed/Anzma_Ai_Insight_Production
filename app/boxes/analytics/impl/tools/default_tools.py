"""``register_default_tools``: the one place the three analytics tools are put into a registry (Task 4 / D12).

    from app.boxes.analytics.impl.tools.default_tools import register_default_tools
    register_default_tools()            # production: DEFAULT_REGISTRY, read-only DB, attested coverage, locked score

Registered, each built exactly once from the same trusted wiring:

* ``doors.after_hours``
* ``devices.offline_frequency``
* ``maintenance.candidates``  (score locked until ``scoring_policy`` carries a recorded approval)

Coverage, timezone provenance, the scoring policy and the database cursor are *server wiring*, never tool arguments.
Importing this module registers nothing and opens no connection; the call does the registering. Nothing here is a
route: Chat consumes the registry through ``app.boxes.analytics.impl.tool_runner.run_tool``.
"""
from __future__ import annotations

from datetime import datetime
from contextlib import AbstractContextManager
from threading import RLock
from typing import Callable

from app.boxes.analytics.impl.tools.coverage import CoverageProvider
from app.boxes.analytics.impl.tools.devices_offline_frequency import TOOL_NAME as DEVICES_TOOL, build_devices_offline_frequency_spec
from app.boxes.analytics.impl.tools.doors_after_hours import TOOL_NAME as DOORS_TOOL, build_doors_after_hours_spec
from app.boxes.analytics.impl.tools.maintenance_candidates import (DEFAULT_SCORING_POLICY, TOOL_NAME as MAINTENANCE_TOOL,
                                                     ScoringPolicy, build_maintenance_candidates_spec)
from app.boxes.analytics.impl.tools.production_coverage import coverage_provider_from_environment
from app.boxes.analytics.impl.tools.registry import DEFAULT_REGISTRY, ToolRegistry, ToolRegistryError
from app.boxes.analytics.impl.tools.spec import ToolSpec

DEFAULT_TOOL_NAMES = (DOORS_TOOL, DEVICES_TOOL, MAINTENANCE_TOOL)
_DEFAULT_REGISTRATION_LOCK = RLock()


def ensure_default_tools_registered(registry: ToolRegistry | None = None) -> tuple[ToolSpec, ...]:
    """Ensure the production tool set is present exactly once.

    Safe for application startup and concurrent first requests. A partially
    populated default registry is treated as a configuration error rather than
    silently leaving some analytics capabilities unavailable.
    """
    target = DEFAULT_REGISTRY if registry is None else registry
    with _DEFAULT_REGISTRATION_LOCK:
        present = tuple(name in target for name in DEFAULT_TOOL_NAMES)
        if all(present):
            return tuple(target.get(name) for name in DEFAULT_TOOL_NAMES)
        if any(present):
            missing = [name for name, exists in zip(DEFAULT_TOOL_NAMES, present) if not exists]
            raise ToolRegistryError(f"default tool registry is incomplete; missing: {missing}")
        return register_default_tools(target)


def register_default_tools(registry: ToolRegistry | None = None, *,
                           cursor_factory: Callable[[], AbstractContextManager] | None = None,
                           coverage_provider: CoverageProvider | None = None,
                           confirmed_timezone_buildings: frozenset[str] = frozenset(),
                           scoring_policy: ScoringPolicy = DEFAULT_SCORING_POLICY,
                           clock: Callable[[], datetime] | None = None) -> tuple[ToolSpec, ...]:
    """Register the three tools and return their specs.

    registry: defaults to ``DEFAULT_REGISTRY``.
    cursor_factory: context manager yielding a dict-row cursor in a READ ONLY transaction. Default: the production
        factory in ``app.boxes.analytics.impl.readonly`` (opened lazily, per call).
    coverage_provider: default is the production attested provider (an empty attestation store confirms nothing).
    scoring_policy: default is the shipped proposal, which has no approval, so maintenance scores stay locked.

    All-or-nothing: if any of the three names is already registered nothing is added and ``ToolRegistryError`` is
    raised, so a second call can never leave the registry half-populated.
    """
    target = DEFAULT_REGISTRY if registry is None else registry          # an empty registry is falsy: compare to None
    taken = [name for name in DEFAULT_TOOL_NAMES if name in target]
    if taken:
        raise ToolRegistryError(f"default tools already registered: {taken}")
    if cursor_factory is None:
        from app.boxes.analytics.impl.readonly import default_readonly_cursor_factory
        cursor_factory = default_readonly_cursor_factory()
    if coverage_provider is None:
        coverage_provider = coverage_provider_from_environment(clock=clock)
    specs = (
        build_doors_after_hours_spec(cursor_factory, coverage_provider=coverage_provider,
                                     confirmed_timezone_buildings=confirmed_timezone_buildings),
        build_devices_offline_frequency_spec(cursor_factory, coverage_provider=coverage_provider,
                                             confirmed_timezone_buildings=confirmed_timezone_buildings, clock=clock),
        build_maintenance_candidates_spec(cursor_factory, coverage_provider=coverage_provider,
                                          confirmed_timezone_buildings=confirmed_timezone_buildings,
                                          clock=clock, scoring_policy=scoring_policy),
    )
    return tuple(target.register(spec) for spec in specs)
