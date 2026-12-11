"""G-39: Settings hold secrets that are hidden only from ``repr``. Nothing under app/ may dump a Settings object or one of
its sections (asdict / astuple / vars / __dict__ / jsonable_encoder / fields() / pickle / copy / deepcopy), nor pass
connect_kwargs() (plain password) to a logger or print: that would expose the password, tokens and keys.
A real AST scan; ``test_scan_catches_what_it_must`` proves it fails on the forbidden forms. If a route ever needs to show
settings, add a wrapper type that lists safe fields explicitly (decision of the pilot review, 2026-12-10)."""
import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DUMPERS = {"asdict", "astuple", "vars", "jsonable_encoder", "fields", "dumps", "dump", "copy", "deepcopy"}   # G-52
LOG_CALLS = {"print", "debug", "info", "warning", "warn", "error", "exception", "critical", "log"}
# shortcut: a value first stored in a variable and logged later is not followed; upgrade to a taint scan if that is ever needed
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
        if isinstance(node, ast.Call) and _name(node.func) in LOG_CALLS and any(
                "connect_kwargs" in ast.unparse(a) for a in [*node.args, *(k.value for k in node.keywords)]):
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
           "astuple(config_box().db())", "vars(self.config.auth())",
           "[getattr(settings, f.name) for f in fields(settings)]", "dataclasses.fields(container.settings.db)",
           "pickle.dumps(settings)", "pickle.dump(self.settings.auth, fh)", "copy.copy(settings)",
           "copy.deepcopy(container.settings)", "deepcopy(s.db)",
           "logger.info(settings.db.connect_kwargs())", "log.debug('x %s', db.connect_kwargs())",
           "print(self._s.connect_kwargs())", "logger.error(f'bad {self._s.connect_kwargs()}')",
           "print(msg=settings.db.connect_kwargs())"]
    for code in bad:
        assert serialisation_sites(code), code
    good = ["asdict(row)", "vars(args)", "row.__dict__", "jsonable_encoder(result)", "print(settings.db.host)",
            "fields(Row)", "copy.copy(row)", "pickle.dumps(result)", "psycopg2.connect(**self._s.connect_kwargs())",
            "logger.info('connecting')"]
    for code in good:
        assert not serialisation_sites(code), code
