"""Proposes Core assets for an equipment node by name or code similarity. Pure; it only ever returns candidates (Discovery never
writes Core rows). Exact normalised name or code = 1.0; otherwise a similarity of at least ``MIN_SCORE``; at most ``MAX_CANDIDATES``.
shortcut: difflib against every asset of the building, fine for a few thousand assets; index by tokens if a building has far more."""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any, Sequence

MIN_SCORE, MAX_CANDIDATES = 0.8, 3


def _norm(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _numbers(text: str) -> list[int]:
    return [int(d) for d in re.findall(r"\d+", text)]


def index_assets(assets: Sequence[dict[str, Any]]) -> list[tuple[int, str, str]]:
    return [(a["asset_id"], _norm(a["name"]), _norm(a["asset_code"])) for a in assets]


def candidates(name: str | None, index: Sequence[tuple[int, str, str]]) -> list[dict[str, Any]]:
    want = _norm(name)
    if not want:
        return []
    scored = []
    for asset_id, asset_name, code in index:
        # a fuzzy candidate whose numbers differ (Chiller 3 vs Chiller 1) is a different machine: dropped
        score = 1.0 if want in (asset_name, code) else max([SequenceMatcher(None, want, f).ratio() for f in (asset_name, code)
                                                            if _numbers(f) == _numbers(want)], default=0.0)
        if score >= MIN_SCORE:
            scored.append({"asset_id": asset_id, "score": round(score, 3)})
    return sorted(scored, key=lambda c: (-c["score"], c["asset_id"]))[:MAX_CANDIDATES]
