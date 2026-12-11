"""Role and scope policy for customer-facing Anzma operations.

This is a default-deny policy catalogue, independent of connector/vendor type.
Anzma Support Engineer and connector service identities are intentionally not
customer roles; they use separate trust boundaries.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet


ALL = "*"
PERSONNEL_CATEGORY = "personnel"


@dataclass(frozen=True)
class RoleDefinition:
    code: str
    label: str
    permissions: FrozenSet[str]


ROLE_DEFINITIONS: dict[str, RoleDefinition] = {
    "administrator": RoleDefinition("administrator", "Administrator", frozenset({
        "users.read", "users.manage", "roles.assign", "buildings.read", "buildings.manage",
        "systems.read", "systems.manage", "connectors.read", "connectors.manage",
        "mappings.review", "sync.manage", "source_health.read", "operations.read",
        "alerts.read", "incidents.read", "reports.read", "security.events.read",
        "security.alerts.read", "security.alerts.manage", "incidents.manage", "support.case.create",
    })),
    "integration_administrator": RoleDefinition("integration_administrator", "Integration Administrator", frozenset({
        "buildings.read", "systems.read", "connectors.read", "connectors.manage",
        "mappings.review", "sync.manage", "source_health.read", "support.case.create",
    })),
    "security_administrator": RoleDefinition("security_administrator", "Security Administrator", frozenset({
        "buildings.read", "systems.read", "security.events.read", "security.alerts.read",
        "security.alerts.manage", "incidents.read", "incidents.manage", "reports.security.read",
        "support.case.create",
    })),
    "security_guard": RoleDefinition("security_guard", "Security Guard", frozenset({
        "buildings.read", "systems.read", "security.events.read", "security.alerts.read",
        "incidents.read", "incidents.acknowledge", "support.case.create",
    })),
    "maintenance_engineer": RoleDefinition("maintenance_engineer", "Maintenance Engineer", frozenset({
        "buildings.read", "systems.read", "operations.read", "assets.read", "telemetry.read",
        "alerts.read", "incidents.read", "incidents.acknowledge", "support.case.create",
    })),
    "operations_manager": RoleDefinition("operations_manager", "Operations Manager", frozenset({
        "buildings.read", "systems.read", "operations.read", "assets.read", "telemetry.read",
        "alerts.read", "incidents.read", "incidents.acknowledge", "incidents.manage",
        "reports.read", "support.case.create",
    })),
    "operation_team": RoleDefinition("operation_team", "Operation Team", frozenset({
        "buildings.read", "systems.read", "operations.read", "assets.read", "alerts.read",
        "incidents.read", "incidents.acknowledge", "support.case.create",
    })),
    "executive": RoleDefinition("executive", "Executive", frozenset({
        "buildings.read", "systems.read", "operations.aggregate.read", "reports.aggregate.read",
        "support.case.create",
    })),
}


@dataclass(frozen=True)
class RoleGrant:
    """One role assignment with explicit building, system, and data-category scope.

    A wildcard must be granted explicitly. Empty scopes grant no access.
    """

    role_code: str
    building_codes: FrozenSet[str]
    system_codes: FrozenSet[str]
    data_categories: FrozenSet[str]


def is_authorized(grants: tuple[RoleGrant, ...] | list[RoleGrant], permission: str, *,
                  building_code: str | None, system_code: str | None,
                  data_category: str | None) -> bool:
    """Return true only when a role grants the permission and every requested scope.

    Unspecified resource dimensions are denied because the caller has not
    demonstrated the scope of the data it is about to expose.
    """
    if not permission or not building_code or not system_code or not data_category:
        return False
    if data_category.strip().lower() == PERSONNEL_CATEGORY:
        return False  # Personnel access requires a separate approved policy.

    for grant in grants:
        role = ROLE_DEFINITIONS.get(grant.role_code)
        if role is None or permission not in role.permissions:
            continue
        if _contains(grant.building_codes, building_code) and \
                _contains(grant.system_codes, system_code) and \
                _contains(grant.data_categories, data_category):
            return True
    return False


def permitted_systems(grants: tuple[RoleGrant, ...] | list[RoleGrant], permission: str, *,
                      building_code: str, data_category: str,
                      known_systems: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """List only explicitly authorized systems for one building and data category."""
    return tuple(system for system in known_systems
                 if is_authorized(grants, permission, building_code=building_code,
                                  system_code=system, data_category=data_category))


def _contains(allowed: FrozenSet[str], requested: str) -> bool:
    return requested in allowed or ALL in allowed


def scope_is_subset(requested: FrozenSet[str], allowed: FrozenSet[str]) -> bool:
    """Prevent an administrator from delegating beyond their own scope."""
    return bool(requested) and (ALL in allowed or (ALL not in requested and requested.issubset(allowed)))


def role_definition(role_code: str) -> RoleDefinition | None:
    """Return a customer role template. Vendor/service identities are not included."""
    return ROLE_DEFINITIONS.get(role_code)


__all__ = ["ALL", "PERSONNEL_CATEGORY", "ROLE_DEFINITIONS", "RoleDefinition", "RoleGrant",
           "is_authorized", "permitted_systems", "role_definition", "scope_is_subset"]
