"""Fake Dashboards box (DashboardsAPI) for tests of routers and the shell, and for the contract test: no database, no analytics.

It keeps the real box input rule (``hours`` must be 1..168, else DashboardsInvalid) and its plain-data health; everything else
answers with the scripted replies."""
from __future__ import annotations

from app.boxes.dashboards.errors import DashboardsInvalid
from . import wire_shapes

CONTRACT_VERSION = "2.3.0"


class FakeDashboards:
    """Records every call. ``fail_with`` is raised instead of answering; ``down=True`` makes health() report down."""

    def __init__(self, *, overview: dict | None = None, trends: dict | None = None, summary: dict | None = None,
                 filters: dict | None = None, equipment: dict | None = None, fail_with: Exception | None = None,
                 down: bool = False):
        self.replies = {"overview": overview if overview is not None else wire_shapes.OVERVIEW,
                        "trends": trends if trends is not None else wire_shapes.TRENDS,
                        "summary": summary if summary is not None else wire_shapes.SUMMARY,
                        "filter_options": filters if filters is not None else wire_shapes.FILTERS,
                        "equipment_health": equipment if equipment is not None else wire_shapes.EQUIPMENT,
                        "estate_overview": {"state": "no_sources", "truncated": False, "sources": []},
                        "estate_nodes": {"state": "no_discovery", "items": []},
                        "estate_tree": {"state": "no_sources", "buildings": []}}
        self.fail_with, self.down, self.calls = fail_with, down, []

    def _go(self, name, *args, **kw):
        self.calls.append((name, args, kw))
        if self.fail_with is not None:
            raise self.fail_with
        return dict(self.replies[name])

    @staticmethod
    def _hours(hours):
        if not 1 <= hours <= 168:
            raise DashboardsInvalid("hours must be between 1 and 168.")

    def filter_options(self, authorization=None) -> dict:
        return self._go("filter_options", authorization=authorization)

    def summary(self, *, system_type=None, building_id=None, start_time=None, end_time=None, authorization=None) -> dict:
        return self._go("summary", system_type=system_type, building_id=building_id, start_time=start_time, end_time=end_time,
                        authorization=authorization)

    def overview(self, hours, *, system_code=None, building_code=None, authorization=None) -> dict:
        self._hours(hours)
        return self._go("overview", hours, system_code=system_code, building_code=building_code, authorization=authorization)

    def trends(self, hours, *, system_code=None, building_code=None, authorization=None) -> dict:
        self._hours(hours)
        return self._go("trends", hours, system_code=system_code, building_code=building_code, authorization=authorization)

    def equipment_health(self, hours, *, system_code=None, building_code=None, authorization=None) -> dict:
        self._hours(hours)
        return self._go("equipment_health", hours, system_code=system_code, building_code=building_code,
                        authorization=authorization)

    def estate_overview(self, sources, *, all_buildings=False) -> dict:
        return self._go("estate_overview", sources, all_buildings=all_buildings)

    def estate_tree(self, sources, *, all_buildings=False) -> dict:
        return self._go("estate_tree", sources, all_buildings=all_buildings)

    def estate_nodes(self, source, kind=None, limit=200, offset=0, *, all_buildings=False) -> dict:
        return self._go("estate_nodes", source, kind, limit, offset, all_buildings=all_buildings)

    def health(self) -> dict:
        return {"box": "dashboards", "status": "down" if self.down else "ok", "contract_version": CONTRACT_VERSION,
                "checks": [{"name": "tables", "ok": not self.down, "latency_ms": None, "message": "fake"}]}
