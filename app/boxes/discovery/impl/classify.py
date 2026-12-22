"""Deterministic classification rules (slice 3): raw nodes in, one proposal per node out. Pure: no database, no I/O, no model.

Names and types are lower-cased and split on punctuation first, so ``AHU_01`` and ``ahu-01`` are the same words. The first rule that
matches wins; a node nothing matches stays ``unknown`` (confidence 0) and needs review. Safety-relevant nodes follow the same confidence rule (SAFETY_ALWAYS_REVIEW below).
shortcut: raw nodes carry no point units, so metric rules read words only; add unit rules when the tree carries units.
"""
from __future__ import annotations

import re
from typing import Any, Sequence

from app.boxes.discovery.impl import matching
from app.boxes.discovery.types import RawNode

THRESHOLD = 0.85            # auto-approve at or above this confidence (owner decision, 2026-12-20)
AUTO, REVIEW = "auto_approved", "needs_review"
SAFETY_ALWAYS_REVIEW = False   # owner decision 2026-12-21, every client: safety items are auto-confirmed (flag kept, audited). True = old rule.
MULTI_BUILDING = "needs review: multi-building source"
EQUIPMENT_WORDS = (r"(?:ahu|fcu|vav|crac|crah|pdu|ups)\d*|chillers?|boilers?|pumps?|meters?|panels?|generators?|fans?|"
                   r"compressors?|cooling towers?|transformers?|switchgear")
# (rule_id, kind, field, pattern, confidence). field: type = vendor type, name = node name, root_type = type of a node with no
# parent, leaf_name = name of a node with no children.
RULES = (
    ("building.type", "building", "type", r"building|site|campus", 0.95),
    ("floor.type", "floor", "type", r"floor|level|storey", 0.95),
    ("zone.type", "zone", "type", r"room|zone|space|area", 0.95),
    ("equipment.type", "equipment", "type", EQUIPMENT_WORDS, 0.95),
    ("point.type", "point", "type", r"points?|sensors?|analog|binary|multi state|input|output", 0.90),
    ("source.type", "source", "root_type", r"server|system|source", 0.90),
    ("equipment.name", "equipment", "name", EQUIPMENT_WORDS, 0.90),
    ("point.name", "point", "leaf_name", r"temp(?:erature)?|humidity|setpoint|status|alarm|kw|flow|pressure|speed", 0.80),
    ("zone.name", "zone", "name", r"rooms?|offices?|lobby|corridor|zone|area|space", 0.80),   # weak: always needs review
    ("building.name", "building", "name", r"building|tower|campus|block", 0.90),
    ("floor.name", "floor", "name", r"floor|level|storey|basement|roof", 0.90),
    ("floor.token", "floor", "name", r"[lf]\d{1,2}", 0.60),   # bare L1 / F1 can be an electrical phase or a fan: review
    ("folder.type", "folder", "type", r"folder|group|container|directory", 0.90),
)
RULES = tuple((rid, kind, field, re.compile(rf"\b(?:{pat})\b"), conf) for rid, kind, field, pat, conf in RULES)
# Substrings of the text with every space and punctuation mark removed, so FireAlarmPanel, EMERGENCYPOWER and Door01 are caught; over-flagging
# is the safe direction. shortcut: English words only (other languages are out of scope), add words when a site needs them.
# emerg / facp / fsd are abbreviations; epo / ats hit ordinary words as substrings, so they match whole words only. The list must be confirmed
# against a real site. Whole tokens outdoor / indoor are removed first so outdoor-air points are not flagged by "door".
SAFETY = re.compile(r"fire|smoke|sprinkler|emerg|lifesafety|door|access|egress|evac|facp|fsd")
SAFETY_WORDS = re.compile(r"\b(?:epo|ats)\b")
NOT_A_DOOR = re.compile(r"\b(?:outdoors?|indoors?)\b")
# name words -> canonical metric (names and units of metric_types: temperature C, humidity %, power_kw kW, smoke_level %/m)
METRICS = ((re.compile(r"\btemp(?:erature)?\b"), "temperature"), (re.compile(r"\b(?:humidity|rh)\b"), "humidity"),
           (re.compile(r"\b(?:kw|power)\b"), "power_kw"), (re.compile(r"\bsmoke\b"), "smoke_level"))


def _words(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def is_safety(node: RawNode) -> bool:
    words = _words(f"{node.vendor_type} {node.name} {node.path}")
    return bool(SAFETY_WORDS.search(words) or SAFETY.search(NOT_A_DOOR.sub("", words).replace(" ", "")))


def state_for(confidence: float, safety: bool) -> str:
    return REVIEW if safety and SAFETY_ALWAYS_REVIEW or confidence < THRESHOLD else AUTO   # the ONE safety rule


def classify_node(node: RawNode, has_children: bool) -> tuple[str, float, str]:
    """(kind, confidence, reason) for one node."""
    text = {"type": _words(node.vendor_type), "name": _words(node.name)}
    for rule_id, kind, field, pattern, confidence in RULES:
        if field == "root_type" and node.parent_external_id is not None or field == "leaf_name" and has_children:
            continue
        hit = pattern.search(text["name" if field == "leaf_name" else "type" if field == "root_type" else field])
        if hit:
            return kind, confidence, f"{rule_id}: '{hit.group(0)}'"
    if has_children:
        return "folder", 0.60, "folder.structure: has children, no naming signal"
    return "unknown", 0.0, "no rule matched"


def classify_nodes(nodes: Sequence[RawNode], assets: Sequence[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """(one row per node sorted by external_id, multi_building). ``assets``: the Core assets of the source's building, for
    equipment matching (proposal only). More than one building node: those nodes need review (one source = one building)."""
    parents = {n.parent_external_id for n in nodes}
    index = matching.index_assets(assets)
    own = {n.external_id: is_safety(n) for n in nodes}
    up = {n.external_id: n.parent_external_id for n in nodes}
    rows = []
    for n in sorted(nodes, key=lambda x: x.external_id):
        kind, confidence, reason = classify_node(n, n.external_id in parents)
        safety, seen, cur = False, set(), n.external_id
        while cur in own and cur not in seen:   # a safety ancestor makes the node safety even when the vendor path is empty; cycle-safe
            safety, seen, cur = safety or own[cur], seen | {cur}, up[cur]
        found = matching.candidates(n.name, index) if kind == "equipment" else []
        ambiguous = len([c for c in found if c["score"] == found[0]["score"]]) > 1 or bool(found) and found[0]["score"] < 1.0
        words = _words(f"{n.vendor_type} {n.name}")
        rows.append({"external_id": n.external_id, "kind": kind, "confidence": confidence, "reason": reason, "safety": safety,
                     "state": REVIEW if ambiguous else state_for(confidence, safety), "asset_candidates": found,
                     "metric_suggestions": sorted({m for p, m in METRICS if p.search(words)}) if kind in ("point", "equipment") else []})
        if ambiguous:
            rows[-1]["reason"] += "; asset match is not exact or not unique"
    multi = sum(r["kind"] == "building" for r in rows) > 1
    for r in rows:
        if multi and r["kind"] == "building":
            r["state"], r["reason"] = REVIEW, f"{r['reason']}; {MULTI_BUILDING}"
    return rows, multi
