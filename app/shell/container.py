"""The Container (docs/BLACK_BOX_ARCHITECTURE.md section 5): builds the boxes and hands their APIs to routers and handlers.

The only shell module that may import a box's ``impl/`` (it needs none yet: ``config_box`` / ``db_box`` / ``model_box`` /
``identity_box`` / ``ingestion_box`` / ``analytics_box`` / ``alerts_box`` / ``chat_box`` / ``dashboards_box`` are the public factories). Wiring only, no behaviour of
its own.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Mapping

from app.boxes.alerts.api import alerts_box
from app.boxes.analytics.api import analytics_box
from app.boxes.chat.api import chat_box
from app.boxes.config.api import ConfigAPI, Settings, config_box
from app.boxes.dashboards.api import dashboards_box
from app.boxes.db.api import OPERATIONAL_ERRORS, DbUnavailable, db_box
from app.boxes.discovery.api import discovery_box, http_connector_gateway
from app.boxes.identity.api import InMemoryTokenBucket, identity_box
from app.boxes.ingestion.api import asset_sync, ingestion_box, trusted_inventory_store
from app.boxes.model.api import model_box
from app.boxes.tickets.api import ticket_reads
from app.shell.health import BoxHealth

logger = logging.getLogger("anzma.shell")


class OperationalDb:
    """Connections for the operational routes (what ``main.day2_connect`` was): psycopg2 whatever ANZMA_DRIVER says,
    no connect timeout (0 = no limit there; on psycopg v3 it would mean 130 s). The PG* settings are read at call time,
    as before."""

    def __init__(self, config: ConfigAPI):
        self._config = config

    def connection(self, *, connect_timeout: int = 0):
        return db_box(replace(self._config.db(), driver="psycopg2")).connection(connect_timeout=connect_timeout)


class Container:
    def __init__(self, config: ConfigAPI, settings: Settings, db=None, model=None, ingest=None, analytics=None, alerts=None,
                 chat=None, dashboards=None, identity=None, discovery=None):
        self.config = config
        self.settings = settings            # read once at build; never serialised (tests/unit/test_settings_not_serialised.py)
        self._db = db                       # an override (a fake); None = the real DB box, built per use from the PG* now
        # Identity box: operational connections (health); it reads the scope data through the DB box api, as main.py did
        # The login and account-link per-address limiters are built here from settings.rate_limit (they were module state in auth_api)
        self.identity = identity if identity is not None else identity_box(
            settings.auth.disabled, self.operational_db, config, login_limiter=InMemoryTokenBucket(settings.rate_limit.login),
            account_link_limiter=InMemoryTokenBucket(settings.rate_limit.account_link))
        # Model box: built once from settings.model, as main.py built OllamaProvider.from_env() once at import before
        self.model = model if model is not None else model_box(settings.model)
        # Ingestion box: the per-source rate limiter is built here from settings.rate_limit.ingest (G-62 / G-152)
        self.ingest = ingest if ingest is not None else ingestion_box(self.operational_db,
                                                                      InMemoryTokenBucket(settings.rate_limit.ingest))
        # Analytics box: the operational connections (what AnalyticsUseCase(day2_connect) was handed) and Identity's building lookup
        # (a plain callable: Analytics may not import Identity, G-170); the tools read-only cursor comes from the DB box at call time
        self.analytics = analytics if analytics is not None else analytics_box(self.operational_db, self.identity.building_id, settings.analytics)
        # Alerts box: operational connections, the Model and Analytics boxes (pipeline explanations, incident evidence) and the
        # detect / poll intervals of the live feed
        self.alerts = alerts if alerts is not None else alerts_box(self.operational_db, self.model, self.analytics,
                                                                   settings.loops)
        # Discovery box: the operational connections (it reads inventory and writes its own tables through the DB box). Core assets are
        # written only through Ingestion's asset sync, passed only when ANZMA_DISCOVERY_CREATE_ASSETS=1
        self.discovery = discovery if discovery is not None else discovery_box(self.operational_db,
                                                                                    inventory_store=trusted_inventory_store(self.operational_db),
                                                                                    gateway=http_connector_gateway(settings.discovery),
                                                                                    source_map=settings.discovery.source_map,
                                                                                    accept_test_data=settings.discovery.accept_test_data,
                                                                                    asset_sync=asset_sync(self.operational_db)
                                                                                    if settings.discovery.create_assets else None)
        # Chat box: Model + Analytics + Identity only (no DB box); it is told the DB box's error classes (what main.DB_ERRORS was for the
        # chat route) so a database failure becomes its typed ChatUnavailable. Its discovery tool gets the Discovery API and Ingestion's
        # source_status (Chat may not import either box); Discovery is built first for this.
        # Its ticket tools get the Tickets box's read-only reads and the incident read that holds the stored recommended actions
        self.chat = chat if chat is not None else chat_box(self.model, self.analytics, identity=self.identity,
                                                           use_llm_default=settings.chat.use_llm_default,
                                                           db_errors=(*OPERATIONAL_ERRORS, DbUnavailable),
                                                           mode=settings.chat.mode,
                                                           discovery=self.discovery, source_status=self.ingest.source_status,
                                                           tickets=ticket_reads(self.operational_db),
                                                           incident=self.alerts.get_incident)
        # Dashboards box: operational connections (health), the Analytics box (equipment health) and the Discovery box (estate view, built above); KPI reads stay on database_api
        self.dashboards = dashboards if dashboards is not None else dashboards_box(self.operational_db, self.analytics, self.identity, self.discovery)

    @property
    def db(self):
        """DB box API (health today; the ADB read/write API arrives with step 20)."""
        return self._db if self._db is not None else db_box(self.config.db())

    @property
    def operational_db(self):
        """ConnectionProvider for routers/handlers that still run SQL themselves (transitional, deleted with step 20)."""
        return self._db if self._db is not None else OperationalDb(self.config)

    def health(self) -> dict[str, BoxHealth]:
        """Every box's ``health()`` as BoxHealth. Never raises: a box that fails to answer is reported "down"."""
        report = {}
        for name, box in (("config", self.config), ("db", self.db), ("identity", self.identity), ("model", self.model), ("ingestion", self.ingest),
                           ("analytics", self.analytics), ("alerts", self.alerts), ("chat", self.chat),
                           ("dashboards", self.dashboards), ("discovery", self.discovery)):
            try:
                report[name] = BoxHealth.from_box(box.health())
            except Exception as exc:
                logger.warning("health of box %s failed: %s", name, type(exc).__name__)
                report[name] = BoxHealth.failed(name, type(exc).__name__)
        return report


def build_container(settings: Settings | None = None, *, overrides: Mapping[str, object] | None = None) -> Container:
    """Build order follows the import matrix, bottom up: config -> db -> identity -> model -> ingestion -> analytics -> alerts -> discovery ->
    chat -> dashboards (Chat's discovery tool needs the Discovery box). ``overrides`` swaps in fakes (keys "config", "db", "identity", "model", "ingestion", "analytics", "alerts", "chat",
    "dashboards", "discovery")."""
    overrides = dict(overrides or {})
    unknown = set(overrides) - {"config", "db", "identity", "model", "ingestion", "analytics", "alerts", "chat", "dashboards", "discovery"}
    if unknown:
        raise ValueError(f"unknown box override: {sorted(unknown)}")
    config = overrides.get("config") or config_box()
    return Container(config, settings if settings is not None else config.load_settings(), overrides.get("db"),
                     overrides.get("model"), overrides.get("ingestion"), overrides.get("analytics"), overrides.get("alerts"),
                     overrides.get("chat"), overrides.get("dashboards"), overrides.get("identity"), overrides.get("discovery"))
