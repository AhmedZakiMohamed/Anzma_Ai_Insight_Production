"""Step 21: the removed dead code stays removed (G-138 store_alerts_legacy, the top-level legacy/ package)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REMOVED = re.compile(r"\.store_alerts_legacy\b|def store_alerts_legacy|import[^\n]*store_alerts_legacy|^\s*(?:from|import)\s+legacy\b", re.M)


def test_legacy_folder_is_gone():
    assert not (ROOT / "legacy").exists()


def test_nothing_references_the_removed_names():
    hits = [str(p.relative_to(ROOT)) for top in ("app", "scripts", "tests", "connectors")
            for p in (ROOT / top).rglob("*.py")
            if "__pycache__" not in p.parts and p != Path(__file__) and REMOVED.search(p.read_text(encoding="utf-8"))]
    assert hits == []
