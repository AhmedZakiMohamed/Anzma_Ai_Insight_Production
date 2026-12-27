"""The installer's topic layout (``site/{floor_number}/{room}/{system}/{device}/{point}``) and the labelled tree it gives for topic names.

A topic states no meaning, so every label is a level of the layout the installer wrote; nothing is parsed, repaired or guessed.
``category``, ``safety`` and ``vendor`` are always empty: a topic cannot state them.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from connectors.sdk import ExternalPoint
from connectors.sdk.inventory import MAX_ID_LENGTH
from connectors.sdk.inventory_v13 import LabelledNode

from .codec import valid_topic_filter

PREFIX = "mqtt:"
MAX_TOPIC_LENGTH = MAX_ID_LENGTH - len(PREFIX)
# placeholder -> (kind, order). The order is the only one a layout may use; {system} may stand anywhere before {device}.
_PLACEHOLDERS = {"{building}": ("building", 0), "{building_number}": ("building", 0), "{floor}": ("floor", 1),
                 "{floor_number}": ("floor", 1), "{room}": ("room", 2), "{system}": ("system", None),
                 "{device}": ("device", 3), "{point}": ("point", 4)}


def _usable(segment: str) -> bool:
    return bool(segment.strip()) and segment.isprintable()


@dataclass(frozen=True)
class Layout:
    levels: tuple[str, ...]

    @property
    def filter(self) -> str:
        """The one subscription: every placeholder becomes ``+``."""
        return "/".join("+" if level in _PLACEHOLDERS else level for level in self.levels)

    def segments(self, topic: str) -> list[str] | None:
        """The topic's levels, or None when it does not fit the layout or cannot be used as an id or a label."""
        parts = topic.split("/")
        if len(topic) > MAX_TOPIC_LENGTH or len(parts) != len(self.levels) or not all(map(_usable, parts)):
            return None
        if any(level not in _PLACEHOLDERS and level != part for level, part in zip(self.levels, parts)):
            return None
        return parts


def parse_layout(text: object) -> Layout:
    """``ValueError`` for anything but whole-level placeholders and literal levels, in order, ending in ``{point}``."""
    if not isinstance(text, str):
        raise ValueError("topic_layout must be text")
    layout = Layout(tuple(text.split("/")))
    literals = [level for level in layout.levels if level not in _PLACEHOLDERS]
    found = [_PLACEHOLDERS[level] for level in layout.levels if level in _PLACEHOLDERS]
    kinds = [kind for kind, _ in found]
    order = [rank for _, rank in found if rank is not None]
    if (not all(_usable(level) and not set("{}+#") & set(level) for level in literals)
            or order != sorted(set(order)) or kinds.count("system") > 1
            or layout.levels[-1] != "{point}" or "device" not in kinds
            or ("system" in kinds and kinds.index("system") > kinds.index("device"))
            or (not literals and len(layout.levels) < 3)                      # would subscribe to nearly the whole broker
            or not valid_topic_filter(layout.filter)):
        raise ValueError("invalid topic_layout")
    return layout


def build_tree(layout: Layout, topics: Iterable[str]) -> tuple[tuple[LabelledNode, ...], dict[str, tuple[ExternalPoint, ...]]]:
    """(nodes sorted by id, points by device id). Ids are topic prefixes; a ``{system}`` level above a building, floor or room is
    written ``+`` in that place's id, so one floor is not split into one floor per system."""
    nodes: dict[str, LabelledNode] = {}
    points: dict[str, list[ExternalPoint]] = {}
    for topic in sorted(topics):
        parts = layout.segments(topic)
        if parts is None:
            continue
        parent, system = None, None
        for index, level in enumerate(layout.levels):
            if level not in _PLACEHOLDERS:
                continue
            kind, segment = _PLACEHOLDERS[level][0], parts[index]
            if kind == "system":
                system = segment
            elif kind == "point":
                points.setdefault(parent, []).append(ExternalPoint(PREFIX + topic, parent, "unknown", name=segment))
            else:
                device = kind == "device"
                prefix = parts[:index + 1]
                if not device:
                    prefix = ["+" if above == "{system}" else part for above, part in zip(layout.levels, prefix)]
                node_id = PREFIX + "/".join(prefix)
                nodes[node_id] = LabelledNode(
                    node_id, kind, segment, parent, holds_points=device, role=kind, system=system if device else None,
                    number=segment if level.endswith("_number}") else None)
                parent = node_id
    return tuple(nodes[i] for i in sorted(nodes)), {i: tuple(p) for i, p in points.items()}
