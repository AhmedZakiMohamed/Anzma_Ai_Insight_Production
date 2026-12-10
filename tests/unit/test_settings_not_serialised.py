"""G-39: Settings hold secrets that are hidden only from ``repr``. Nothing under app/ may dump a Settings object or one of
its sections (asdict / astuple / vars / __dict__ / jsonable_encoder): that would print the password, tokens and keys.
A real AST scan; ``test_scan_catches_what_it_must`` proves it fails on the forbidden forms. If a route ever needs to show
settings, add a wrapper type that lists safe fields explicitly (decision of the pilot review, 2026-12-10)."""
import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DUMPERS = {"asdict", "astuple", "vars", "jsonable_encoder"}
# an expression that names Settings or one of its sections (db, auth, model, login, rate_limit, connectors, ...)
SETTINGS_LIKE = re.compile(r"(?i)settings|(^|\.)(config|cfg)(\(\))?(\.|$)|"
                           r"\.(db|auth|model|login|rate_limit|connectors|freshness|loops|chat|analytics)(\(\))?$|"
                           r"config_box\(\)\.(db|auth|model|connectors|load_settings)\(")


def _name(node: ast.AST) -> str:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def serialisation_sites(source: str) -> list[int]:
    """Line numbers where Settings-like objects are dumped."""
    hits = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and _name(node.func) in DUMPERS and node.args:
            if SETTINGS_LIKE.search(ast.unparse(node.args[0])):
                hits.append(node.lineno)
        elif isinstance(node, ast.Attribute) and node.attr == "__dict__" and SETTINGS_LIKE.search(ast.unparse(node.value)):
            hits.append(node.lineno)
    return hits


def test_nothing_under_app_serialises_settings():
    found = []
    for path in sorted((REPO / "app").rglob("*.py")):
        found += [f"{path.relative_to(REPO).as_posix()}:{n}" for n in serialisation_sites(path.read_text(encoding="utf-8"))]
    assert not found, "Settings (or a section) is serialised; it would expose secrets:\n" + "\n".join(found)


def test_scan_catches_what_it_must():
    bad = ["asdict(SETTINGS)", "dataclasses.asdict(container.settings)", "vars(settings.auth)", "vars(s.db)",
           "container.settings.__dict__", "x = settings.__dict__", "jsonable_encoder(SETTINGS)",
           "astuple(config_box().db())", "vars(self.config.auth())"]
    for code in bad:
        assert serialisation_sites(code), code
    good = ["asdict(row)", "vars(args)", "row.__dict__", "jsonable_encoder(result)", "print(settings.db.host)"]
    for code in good:
        assert not serialisation_sites(code), code
