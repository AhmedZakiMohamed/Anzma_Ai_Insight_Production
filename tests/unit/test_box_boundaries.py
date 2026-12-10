"""Import guard for the black-box architecture (docs/BLACK_BOX_ARCHITECTURE.md section 4).

Static only: files are parsed with ``ast``; nothing under ``app/`` or ``connectors/`` is imported.
Stdlib only.

Rules (each violation is a triple: rule, importer file, imported module or forbidden call):

  EDGE            box A imports box B and the section 4 matrix does not allow A -> B
  R0-IMPL         a file outside ``app/boxes/<X>/`` imports ``app.boxes.<X>.impl`` (only
                  ``app/shell/container.py`` may, besides box X itself)
  R0-PUBLIC       a file outside box X imports a module of X other than ``api`` (``api.py`` is
                  the only public module of a box), or a name other than ``api``/``errors`` straight from
                  the bare package (``from app.boxes.X import name``: reaching into ``impl`` or a re-export)
  BOX-INIT        a non-empty ``__init__.py`` under ``app/boxes/`` (boxes expose their API only through ``api.py``)
  DB-INTERNAL     (transitional, today's layout only) a non-DB file imports the DB adapter or a
                  repository instead of ``database_api``; replaced by R0-IMPL once the DB box has
                  ``app/boxes/db/``
  DRIVER          ``psycopg`` / ``psycopg2`` imported outside ``app/boxes/db/`` (step 8: not even by the old DB-box files)
  ENV             ``os.getenv`` / ``os.environ`` / ``dotenv.load_dotenv`` used outside Config
  ROUTER-PRIVATE  a private (leading underscore) name of an ``app.api.*`` module used by another
                  module
  CORE-CONNECTORS ``app/`` imports ``connectors``
  CONNECTORS-APP  ``connectors/`` imports ``app``

Known violations live in ``box_boundaries_allowlist.txt`` and may only shrink: a new violation
fails, and so does an allowlisted one that no longer exists (delete that line).
Every ``app/`` file must be assigned a box: today in MODULE_BOX below (doc section 8), in the
target layout automatically by its folder (``app/boxes/<box>/``, ``app/shell/``).

Not covered (by design): SQL text in strings, ``importlib``/``__import__`` dynamic imports,
``scripts/`` and ``tests/``. Routers (``app/api/``) are checked against their owner box
(doc section 8) so the section 4 seed list is counted; "routers import only api.py" cannot be
enforced until ``app/boxes/<box>/api.py`` exists (R0-IMPL / R0-PUBLIC then apply).
"""
from __future__ import annotations

import ast
import functools
import re
from pathlib import Path
from typing import Iterable, Mapping

REPO = Path(__file__).resolve().parents[2]
ALLOWLIST_FILE = Path(__file__).with_name("box_boundaries_allowlist.txt")

TARGET_BOXES = ("config", "db", "model", "identity", "ingestion", "analytics", "alerts", "chat",
                "dashboards", "ui")
# Doc section 4 matrix: importer -> boxes whose API it may import (same box is always fine).
ALLOWED = {
    "config": set(),
    "db": {"config"},
    "model": {"config"},
    "identity": {"config", "db"},
    "ingestion": {"config", "db", "identity"},
    "analytics": {"config", "db", "identity"},
    "alerts": {"config", "db", "model", "identity", "analytics"},
    "chat": {"config", "model", "identity", "analytics"},
    "dashboards": {"config", "db", "identity", "analytics"},
}
DRIVERS = {"psycopg", "psycopg2", "psycopg_pool"}
CONTAINER = "app/shell/container.py"
DB_PUBLIC_TODAY = "app/services/database_api.py"  # the existing A_DB call point (doc 2.2)

# Doc section 8: every current app/ file -> exactly one box ("shell" = App shell).
_M: dict[str, tuple[str, ...]] = {
    "db": ("app/adapters/database/db_adapter.py", "app/repositories/dashboard_core_pg.py",
           "app/repositories/equipment_health_pg.py", "app/repositories/tool_readonly_pg.py",
           "app/repositories/alert_queries_pg.py", "app/services/database_api.py"),
    "model": ("app/adapters/model_providers/ollama_provider.py",
              "app/adapters/model_providers/ai_explainer.py", "app/domain/ai/model_provider.py"),
    "identity": ("app/security.py", "app/domain/rbac.py", "app/domain/auth_service.py",
                 "app/domain/account_tokens.py", "app/domain/passwords.py",
                 "app/domain/authorization.py", "app/services/email_service.py",
                 "app/services/rate_limit.py", "app/services/managed_identity.py",
                 "app/api/auth_api.py", "app/api/admin_api.py", "app/api/managed_auth_api.py"),
    "ingestion": ("app/services/ingestion.py", "app/domain/identity/__init__.py",
                  "app/repositories/identity_pg.py", "app/api/connector_setup_api.py",
                  "app/api/connector_management_api.py"),
    "analytics": ("app/domain/evidence/evidence.py", "app/domain/evidence/envelope_evidence.py",
                  "app/domain/evidence/numeric_integrity.py", "app/domain/evidence/tool_answer_guard.py",
                  "app/domain/evidence/validation.py", "app/domain/analytics/equipment_health.py",
                  "app/domain/tools/coverage.py", "app/domain/tools/default_tools.py",
                  "app/domain/tools/devices_offline_frequency.py", "app/domain/tools/doors_after_hours.py",
                  "app/domain/tools/envelope.py", "app/domain/tools/maintenance_candidates.py",
                  "app/domain/tools/periods.py", "app/domain/tools/production_coverage.py",
                  "app/domain/tools/registry.py", "app/domain/tools/spec.py",
                  "app/services/analytics/__init__.py", "app/services/analytics/canonical.py",
                  "app/services/analytics/use_case.py", "app/services/analytics/operational.py",
                  "app/services/tool_runner.py", "app/domain/operations/event_vocabulary.py",
                  "app/domain/operations/integrity_rules.py", "app/api/analytics_api.py"),
    "alerts": ("app/domain/ai/explanation.py", "app/domain/ai/recommendations.py",
               "app/domain/evidence/grounding.py", "app/domain/alerts/alert_config.py",
               "app/domain/alerts/alert_engine.py", "app/domain/incidents/incident_engine.py",
               "app/domain/asset_state.py", "app/services/asset_state.py", "app/services/pipeline.py",
               "app/services/freshness.py", "app/api/freshness_api.py", "app/api/alert_stream_api.py"),
    "chat": ("app/api/chat_lite.py",),
    "dashboards": ("app/api/dashboard_builder_api.py",),
    "shell": ("app/main.py",),
}
MODULE_BOX: dict[str, tuple[str, ...]] = {p: (box,) for box, paths in _M.items() for p in paths}
# Split file (doc 8.1): /dashboard/* -> Dashboards, /alerts* -> Alerts. It may act as, and be
# imported as, either box until step 15/17 splits it.
MODULE_BOX["app/api/frontend_api.py"] = ("dashboards", "alerts")


# --------------------------------------------------------------------------- helpers
def _module_of(path: str) -> str:
    parts = path[:-3].split("/")
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def boxes_of(path: str, box_map: Mapping[str, tuple[str, ...]] = MODULE_BOX) -> tuple[str, ...] | None:
    """Box(es) a file belongs to, or None when it is not assigned."""
    m = re.match(r"app/boxes/([^/]+)/", path)
    if m:
        return (m.group(1),) if m.group(1) in TARGET_BOXES else None
    if path.startswith("app/shell/"):
        return ("shell",)
    if path.startswith("connectors/"):
        return ("connectors",)
    return box_map.get(path)


def _inside_box(path: str, box: str) -> bool:
    return path.startswith(f"app/boxes/{box}/")


def _is_router(path: str) -> bool:
    return path.startswith("app/api/")


def _private(name: str) -> bool:
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


class _Index:
    def __init__(self, paths: Iterable[str]):
        self.modules: dict[str, str] = {}
        self.packages: set[str] = set()
        for p in paths:
            self.modules[_module_of(p)] = p
            parts = p.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                self.packages.add(".".join(parts[:i]))

    def known(self, module: str) -> bool:
        return module in self.modules or module in self.packages


def _resolve_imports(path: str, tree: ast.AST, index: _Index) -> list[tuple[str, str | None, str]]:
    """(module, imported name if it is not itself a module, name bound in the file)."""
    out: list[tuple[str, str | None, str]] = []
    mod_of_file = _module_of(path)
    pkg = mod_of_file if path.endswith("__init__.py") else mod_of_file.rpartition(".")[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out.append((a.name, None, a.asname or a.name.split(".")[0]))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg.split(".") if pkg else []
                if node.level > 1:
                    base = base[: len(base) - (node.level - 1)]
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
            for a in node.names:
                sub = f"{mod}.{a.name}"
                bound = a.asname or a.name
                if a.name != "*" and index.known(sub):
                    out.append((sub, None, bound))
                else:
                    out.append((mod, a.name, bound))
    return out


def _forbidden_calls(tree: ast.AST) -> set[str]:
    found: set[str] = set()
    os_aliases, dotenv_aliases = {"os"}, {"dotenv"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "os" and a.asname:
                    os_aliases.add(a.asname)
                if a.name == "dotenv" and a.asname:
                    dotenv_aliases.add(a.asname)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            for a in node.names:
                if node.module == "os" and a.name in ("getenv", "environ"):
                    found.add(f"os.{a.name}")
                if node.module == "dotenv" and a.name == "load_dotenv":
                    found.add("dotenv.load_dotenv")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id in os_aliases and node.attr in ("getenv", "environ"):
                found.add(f"os.{node.attr}")
            if node.value.id in dotenv_aliases and node.attr == "load_dotenv":
                found.add("dotenv.load_dotenv")
    return found


def _router_private(path: str, tree: ast.AST, imports) -> set[str]:
    """Private names of ``app.api.*`` modules used by another module: ``from m import _x`` and
    ``m._x`` through a module alias."""
    me = _module_of(path)
    found: set[str] = set()
    alias_to_module: dict[str, str] = {}
    for module, name, bound in imports:
        if not module.startswith("app.api.") or module == me or module.endswith("._http_errors"):
            continue
        if name is None:
            alias_to_module[bound] = module
        elif _private(name):
            found.add(f"{module}.{name}")
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and _private(node.attr) and node.value.id in alias_to_module):
            found.add(f"{alias_to_module[node.value.id]}.{node.attr}")
    return found


Violation = tuple[str, str, str]  # (rule, importer file, imported module or forbidden call)


def analyze(sources: Mapping[str, str], box_map: Mapping[str, tuple[str, ...]] = MODULE_BOX
            ) -> tuple[set[Violation], list[str]]:
    """Return (violations, unmapped app/ files) for ``{repo-relative posix path: source}``."""
    index = _Index(sources)
    violations: set[Violation] = set()
    unmapped: list[str] = []
    for path, src in sorted(sources.items()):
        in_app = path.startswith("app/")
        if path.startswith("app/boxes/") and path.endswith("/__init__.py") and src.strip():
            violations.add(("BOX-INIT", path, "non-empty __init__.py"))
        if in_app and boxes_of(path, box_map) is None and not (path.endswith("__init__.py") and not src.strip()):
            unmapped.append(path)
            continue
        tree = ast.parse(src, filename=path)
        my_boxes = boxes_of(path, box_map) or ()
        imports = _resolve_imports(path, tree, index)

        if in_app:
            if "config" not in my_boxes:
                for call in _forbidden_calls(tree):
                    violations.add(("ENV", path, call))
            for target in _router_private(path, tree, imports):
                violations.add(("ROUTER-PRIVATE", path, target))

        for module, _name, _bound in imports:
            root = module.split(".")[0]
            if in_app and root in DRIVERS and not _inside_box(path, "db"):
                violations.add(("DRIVER", path, root))
            if in_app and root == "connectors":
                violations.add(("CORE-CONNECTORS", path, module))
            if path.startswith("connectors/") and root == "app":
                violations.add(("CONNECTORS-APP", path, module))
            if in_app and (module == "app" or module.startswith("app.")):
                _check_edge(path, my_boxes, module, index, box_map, violations)
            bare = re.fullmatch(r"app[.]boxes[.]([^.]+)", module)
            if in_app and bare and _name and _name not in ("api", "errors") and not _inside_box(path, bare.group(1)):
                violations.add(("R0-PUBLIC", path, f"{module}.{_name}"))
    return violations, unmapped


def _check_edge(path, my_boxes, module, index, box_map, violations):
    m = re.match(r"app\.boxes\.([^.]+)(?:\.([^.]+))?", module)
    if m:  # target layout app/boxes/<box>/...
        target, sub = m.group(1), m.group(2)
        if sub is None:
            return  # bare package
        if sub == "api":
            if target not in ALLOWED or _is_router(path) or "shell" in my_boxes or my_boxes == (target,):
                return
            if not any(target in ALLOWED.get(b, set()) for b in my_boxes):
                violations.add(("EDGE", path, module))
            return
        if _inside_box(path, target) or (path == CONTAINER and sub == "impl"):
            return
        violations.add(("R0-IMPL" if sub == "impl" else "R0-PUBLIC", path, module))
        return
    # today's layout: module -> box through the doc section 8 map
    file = index.modules.get(module)
    their = boxes_of(file, box_map) if file else None
    if not their:
        return
    if "shell" in their:
        if "shell" not in my_boxes and not _is_router(path):
            violations.add(("EDGE", path, module))
        return
    if set(my_boxes) & set(their):
        return
    if "shell" not in my_boxes and not any(t in ALLOWED.get(b, set()) for b in my_boxes for t in their):
        violations.add(("EDGE", path, module))
    elif their == ("db",) and file != DB_PUBLIC_TODAY:
        # Transitional (until app/boxes/db/api.py exists): the only public DB module is the A_DB
        # call point; the adapter and repositories are DB internals (doc section 4 seed list).
        violations.add(("DB-INTERNAL", path, module))


# --------------------------------------------------------------------------- repo + allowlist
def _load_sources() -> dict[str, str]:
    out = {}
    for top in ("app", "connectors"):
        for p in sorted((REPO / top).rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            out[p.relative_to(REPO).as_posix()] = p.read_text(encoding="utf-8")
    return out


def _load_allowlist() -> set[Violation]:
    entries: set[Violation] = set()
    for raw in ALLOWLIST_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        rule, importer, target = (x.strip() for x in line.split("|"))
        entries.add((rule, importer, target))
    return entries


def _fmt(v: Violation) -> str:
    return f"{v[0]} | {v[1]} | {v[2]}"


@functools.lru_cache(maxsize=1)
def _current():
    return analyze(_load_sources())


# --------------------------------------------------------------------------- tests on the real repo
def test_every_app_file_is_assigned_a_box():
    _, unmapped = _current()
    assert not unmapped, (
        "app/ files with no box. Assign each to exactly one box in MODULE_BOX "
        "(tests/unit/test_box_boundaries.py, doc section 8) or place it under app/boxes/<box>/:\n  "
        + "\n  ".join(unmapped)
    )


def test_no_new_boundary_violations():
    found, _ = _current()
    new = sorted(found - _load_allowlist())
    assert not new, (
        "New black-box boundary violation(s) (docs/BLACK_BOX_ARCHITECTURE.md section 4). Fix the import "
        "instead of allowlisting it. Format: RULE | importer | imported module or call\n  "
        + "\n  ".join(_fmt(v) for v in new)
    )


def test_allowlist_has_no_stale_entries():
    found, _ = _current()
    stale = sorted(_load_allowlist() - found)
    assert not stale, (
        f"{len(stale)} allowlisted violation(s) no longer exist. The allowlist may only shrink: delete "
        f"these lines from {ALLOWLIST_FILE.relative_to(REPO).as_posix()}:\n  "
        + "\n  ".join(_fmt(v) for v in stale)
    )


# --------------------------------------------------------------------------- tests of the checker
def test_checker_matrix_and_layout_rules():
    files = {
        "app/boxes/db/api.py": "",
        "app/boxes/db/impl/pg.py": "from app.boxes.analytics.impl import x\n",
        "app/boxes/analytics/api.py": "",
        "app/boxes/analytics/impl/x.py": "from app.boxes.db import api\nfrom app.boxes.alerts import api as a\n",
        "app/boxes/alerts/api.py": "",
        "app/boxes/alerts/errors.py": "",
        "app/boxes/chat/api.py": "from app.boxes.db.api import X\nfrom app.boxes.alerts.errors import E\n",
        "app/api/chat_api.py": "from app.boxes.alerts.api import X\nfrom app.boxes.db.impl.pg import Y\n",
        "app/shell/container.py": "from app.boxes.db.impl.pg import Y\n",
        "app/shell/other.py": "from app.boxes.db.impl.pg import Y\n",
    }
    box_map = dict(MODULE_BOX, **{"app/api/chat_api.py": ("chat",)})
    got = analyze(files, box_map)[0]
    assert got == {
        ("R0-IMPL", "app/boxes/db/impl/pg.py", "app.boxes.analytics.impl.x"),
        ("EDGE", "app/boxes/analytics/impl/x.py", "app.boxes.alerts.api"),
        ("EDGE", "app/boxes/chat/api.py", "app.boxes.db.api"),
        ("R0-PUBLIC", "app/boxes/chat/api.py", "app.boxes.alerts.errors"),
        ("R0-IMPL", "app/api/chat_api.py", "app.boxes.db.impl.pg"),
        ("R0-IMPL", "app/shell/other.py", "app.boxes.db.impl.pg"),
    }, got


def test_checker_today_layout_matrix():
    files = {
        "app/domain/alerts/alert_config.py": "",
        "app/services/database_api.py": "from app.domain.alerts import alert_config\n",
        "app/services/pipeline.py": "from app.services import database_api\n",
        "app/api/chat_lite.py": "from app.services import pipeline\nfrom app.adapters.database import db_adapter\n",
        "app/main.py": "from app.api import chat_lite\nfrom app.adapters.database import db_adapter\n",
        "app/adapters/database/db_adapter.py": "",
        "app/domain/incidents/incident_engine.py": "from app.adapters.database import db_adapter as da\n",
    }
    files["app/services/pipeline.py"] += "from app.adapters.database import db_adapter\n"
    got = analyze(files)[0]
    assert got == {
        ("EDGE", "app/services/database_api.py", "app.domain.alerts.alert_config"),
        ("EDGE", "app/api/chat_lite.py", "app.services.pipeline"),
        ("EDGE", "app/api/chat_lite.py", "app.adapters.database.db_adapter"),  # not also DB-INTERNAL
        ("DB-INTERNAL", "app/main.py", "app.adapters.database.db_adapter"),
        ("DB-INTERNAL", "app/services/pipeline.py", "app.adapters.database.db_adapter"),
        ("DB-INTERNAL", "app/domain/incidents/incident_engine.py", "app.adapters.database.db_adapter"),
    }, got


def test_checker_driver_env_connectors_and_private_helpers():
    files = {
        "app/services/database_api.py": "import psycopg2\nimport os\nx = os.environ\n",
        "app/boxes/db/impl/provider.py": "import psycopg2\nimport psycopg\n",
        "app/domain/rbac.py": "import psycopg2.extras\nfrom os import getenv\nimport os as _o\n_o.getenv('A')\n",
        "app/boxes/config/impl/settings.py": "import os\nos.getenv('A')\nfrom dotenv import load_dotenv\n",
        "app/api/frontend_api.py": "def _alert(): pass\n",
        "app/api/alert_stream_api.py": (
            "from app.api.frontend_api import _alert\nfrom app.api import frontend_api\n"
            "from connectors import sdk\nfrontend_api._alert()\n"
        ),
        "connectors/sdk/__init__.py": "from app.domain import rbac\n",
    }
    got = analyze(files)[0]
    assert ("DRIVER", "app/services/database_api.py", "psycopg2") in got   # old DB-box files too since step 8
    assert not [v for v in got if v[0] == "DRIVER" and v[1].startswith("app/boxes/db/")]
    assert ("ENV", "app/services/database_api.py", "os.environ") in got
    assert ("DRIVER", "app/domain/rbac.py", "psycopg2") in got
    assert ("ENV", "app/domain/rbac.py", "os.getenv") in got
    assert not [v for v in got if v[1] == "app/boxes/config/impl/settings.py"]
    assert ("ROUTER-PRIVATE", "app/api/alert_stream_api.py", "app.api.frontend_api._alert") in got
    assert ("CORE-CONNECTORS", "app/api/alert_stream_api.py", "connectors.sdk") in got
    assert ("CONNECTORS-APP", "connectors/sdk/__init__.py", "app.domain.rbac") in got


def test_checker_reports_unmapped_app_files():
    _, unmapped = analyze({"app/new_thing.py": "x = 1\n", "app/boxes/zzz/api.py": "", "app/__init__.py": ""})
    assert sorted(unmapped) == ["app/boxes/zzz/api.py", "app/new_thing.py"]


def test_checker_flags_bare_package_names_and_non_empty_box_init():
    files = {
        "app/boxes/config/__init__.py": "from app.boxes.config.api import x\n",   # BOX-INIT
        "app/boxes/db/__init__.py": "",                                           # empty is fine
        "app/boxes/config/api.py": "",
        "app/boxes/config/impl/settings.py": "",
        "app/boxes/db/api.py": "from app.boxes.config import impl\nfrom app.boxes.config import load_settings\n",
        "app/api/other_api.py": "from app.boxes.config import errors\nfrom app.boxes.config import api\n",
        "app/boxes/config/impl/own.py": "from app.boxes.config import something\n",    # inside its own box: fine
    }
    box_map = dict(MODULE_BOX, **{"app/api/other_api.py": ("chat",)})
    got = analyze(files, box_map)[0]
    assert ("BOX-INIT", "app/boxes/config/__init__.py", "non-empty __init__.py") in got
    assert not [v for v in got if v[1] == "app/boxes/db/__init__.py"]
    assert ("R0-IMPL", "app/boxes/db/api.py", "app.boxes.config.impl") in got        # the module form
    assert ("R0-PUBLIC", "app/boxes/db/api.py", "app.boxes.config.load_settings") in got  # the bare-package name form
    assert not [v for v in got if v[1] == "app/api/other_api.py" and "api" in v[2].split(".")[-1:]]
    assert not [v for v in got if v[1] == "app/boxes/config/impl/own.py"]
