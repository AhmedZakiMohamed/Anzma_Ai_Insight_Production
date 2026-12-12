"""Ingestion box types and the identity mapping policy (public-side module; api.py re-exports from here, impl imports it too).

Asset identity mapping: canonical, source-scoped identities used by ingestion and access-control analytics.

This first version covers buildings, sources, assets, and door aliases. Person identity is deliberately out of scope:
the current schema has no person identity table and no personnel authorization model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import ContextManager, Protocol

from app.boxes.ingestion.errors import IdentityConflict, IdentityNotFound, InvalidExternalId

SOURCE_KEY = re.compile(r"^azk_([0-9a-f]{12})_([A-Za-z0-9_-]{40,})$")


def parse_key_prefix(token: str) -> str | None:
    match = SOURCE_KEY.fullmatch(token or "")
    return match.group(1) if match else None


@dataclass(frozen=True)
class BuildingIdentity:
    building_id: int
    building_code: str


@dataclass(frozen=True)
class SourceIdentity:
    source_id: int
    source_code: str
    building_id: int
    building_code: str


@dataclass(frozen=True)
class AssetIdentity:
    asset_id: int
    asset_code: str
    asset_name: str
    system_code: str
    building_id: int
    building_code: str


@dataclass(frozen=True)
class ExternalAssetMapping:
    source_id: int
    source_code: str
    external_id: str
    asset_id: int
    asset_code: str
    asset_name: str
    system_code: str
    building_id: int
    building_code: str
    system_type_id: int | None = None


@dataclass(frozen=True)
class MappingResult:
    mapping: ExternalAssetMapping
    created: bool


@dataclass(frozen=True)
class MapRequest:
    source_code: str
    external_id: str
    asset_code: str
    door: bool = False          # True => target must be an ACCESS_CONTROL asset


@dataclass(frozen=True)
class MapItemResult:
    index: int
    request: MapRequest
    # WOULD_CREATE | CREATED | EXISTS | DUPLICATE_INPUT | INVALID | NOT_FOUND | CONFLICT
    status: str
    error: str | None = None


@dataclass(frozen=True)
class MapManyResult:
    dry_run: bool
    ok: bool            # every item is acceptable
    applied: bool       # True only when rows were written (and kept)
    items: tuple[MapItemResult, ...]
    error: str | None = None


_MAP_OK = {"WOULD_CREATE", "CREATED", "EXISTS", "DUPLICATE_INPUT"}

class IdentityStore(Protocol):
    """Persistence operations required by the identity service; implementations must not reassign mappings."""

    def get_building(self, building_code: str) -> BuildingIdentity | None: ...
    def get_source(self, source_code: str) -> SourceIdentity | None: ...
    def get_asset_in_building(self, asset_code: str, building_id: int) -> AssetIdentity | None: ...
    def get_external_mapping(self, source_id: int, external_id: str) -> ExternalAssetMapping | None: ...
    def insert_external_mapping(self, source: SourceIdentity, external_id: str,
                                asset: AssetIdentity) -> tuple[ExternalAssetMapping, bool]: ...


class IdentityMappings:
    """Application policy for immutable, source-scoped external asset and door IDs.

    Mapping means adding an alias. Repeating the same mapping is idempotent; assigning that external ID to a
    different canonical asset is rejected. The database primary key and building trigger provide uniqueness and
    same-building protection; immutability is enforced by this write interface (no UPDATE is issued).
    """

    def __init__(self, store: IdentityStore):
        self._store = store

    def building(self, building_code: str) -> BuildingIdentity:
        found = self._store.get_building(building_code)
        if found is None:
            raise IdentityNotFound(f"Unknown building code {building_code!r}.")
        return found

    def source(self, source_code: str) -> SourceIdentity:
        found = self._store.get_source(source_code)
        if found is None:
            raise IdentityNotFound("Unknown source code.")
        return found

    def map_asset(self, *, source_code: str, external_id: str, asset_code: str) -> MappingResult:
        return self._map(source_code=source_code, external_id=external_id, asset_code=asset_code)

    def map_door(self, *, source_code: str, external_id: str, asset_code: str) -> MappingResult:
        """Map an external door/controller ID to an ACCESS_CONTROL canonical asset alias."""
        return self._map(source_code=source_code, external_id=external_id, asset_code=asset_code,
                         required_system_code="ACCESS_CONTROL")

    def resolve_asset(self, *, source_code: str, external_id: str) -> ExternalAssetMapping | None:
        source = self.source(source_code)
        return self._store.get_external_mapping(source.source_id, external_id)

    def resolve_door(self, *, source_code: str, external_id: str) -> ExternalAssetMapping | None:
        mapping = self.resolve_asset(source_code=source_code, external_id=external_id)
        return mapping if mapping is None or mapping.system_code == "ACCESS_CONTROL" else None

    def map_many(self, requests, *, dry_run: bool = True) -> MapManyResult:
        """All-or-nothing batch mapping. Planning is read-only; writes happen only when dry_run=False and every
        item is acceptable, inside store.atomic() (a SAVEPOINT) so the caller's transaction is never committed."""
        seen: dict[tuple[int, str], int] = {}
        items = [self._plan(i, req, seen) for i, req in enumerate(requests)]
        ok = all(item.status in _MAP_OK for item in items)
        if dry_run or not ok:
            return MapManyResult(dry_run, ok, False, tuple(items))
        atomic = getattr(self._store, "atomic", None)
        if atomic is None:
            raise TypeError("map_many(dry_run=False) requires a store that provides atomic().")
        applied: list[MapItemResult] = []
        try:
            with atomic():
                for item in items:
                    if item.status != "WOULD_CREATE":
                        applied.append(item)
                        continue
                    req = item.request
                    result = self._map(source_code=req.source_code, external_id=req.external_id,
                                       asset_code=req.asset_code,
                                       required_system_code="ACCESS_CONTROL" if req.door else None)
                    applied.append(replace(item, status="CREATED" if result.created else "EXISTS"))
        except (IdentityConflict, IdentityNotFound, InvalidExternalId) as exc:  # e.g. lost a concurrent race
            return MapManyResult(False, False, False, tuple(items), error=str(exc))
        return MapManyResult(False, True, True, tuple(applied))

    def _plan(self, index: int, req: MapRequest, seen: dict) -> MapItemResult:
        def out(status, error=None):
            return MapItemResult(index, req, status, error)
        try:
            if not isinstance(req.external_id, str) or not req.external_id.strip() or len(req.external_id) > 128:
                raise InvalidExternalId("external_id must contain 1 through 128 non-whitespace characters.")
            source = self.source(req.source_code)
            asset = self._store.get_asset_in_building(req.asset_code, source.building_id)
            if asset is None:
                return out("NOT_FOUND", "Unknown asset code in the source's building.")
            if req.door and asset.system_code != "ACCESS_CONTROL":
                return out("CONFLICT", "Door mapping requires a ACCESS_CONTROL asset.")
            key = (source.source_id, req.external_id)
            if key in seen:  # first occurrence wins; input order makes this deterministic
                if seen[key] == asset.asset_id:
                    return out("DUPLICATE_INPUT")
                return out("CONFLICT", "External ID appears earlier in this batch with a different asset.")
            seen[key] = asset.asset_id
            current = self._store.get_external_mapping(*key)
            if current is None:
                return out("WOULD_CREATE")
            if current.asset_id != asset.asset_id:
                return out("CONFLICT", "External ID is already mapped to a different asset.")
            return out("EXISTS")
        except InvalidExternalId as exc:
            return out("INVALID", str(exc))
        except IdentityNotFound as exc:
            return out("NOT_FOUND", str(exc))

    def _map(self, *, source_code: str, external_id: str, asset_code: str,
             required_system_code: str | None = None) -> MappingResult:
        if not isinstance(external_id, str) or not external_id.strip() or len(external_id) > 128:
            raise InvalidExternalId("external_id must contain 1 through 128 non-whitespace characters.")
        source = self.source(source_code)
        asset = self._store.get_asset_in_building(asset_code, source.building_id)
        if asset is None:
            raise IdentityNotFound("Unknown asset code in the source's building.")
        if required_system_code and asset.system_code != required_system_code:
            raise IdentityConflict(f"Door mapping requires a {required_system_code} asset.")

        current = self._store.get_external_mapping(source.source_id, external_id)
        if current is not None:
            if current.asset_id != asset.asset_id:
                raise IdentityConflict("External ID is already mapped to a different asset; mapping was not changed.")
            return MappingResult(current, created=False)

        # The store uses INSERT .. ON CONFLICT DO NOTHING and reads the winner back, covering concurrent attempts.
        mapping, created = self._store.insert_external_mapping(source, external_id, asset)
        if mapping.asset_id != asset.asset_id:
            raise IdentityConflict("External ID is already mapped to a different asset; mapping was not changed.")
        return MappingResult(mapping, created=created)


__all__ = ["AssetIdentity", "BuildingIdentity", "ExternalAssetMapping", "IdentityConflict", "IdentityMappings",
           "IdentityNotFound", "IdentityStore", "InvalidExternalId", "MappingResult", "SourceIdentity"]
