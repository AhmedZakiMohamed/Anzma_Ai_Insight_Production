"""Parity for the documented 014 <-> alert-engine vocabulary translation (ADR-0001 D-14). No database."""
from __future__ import annotations

import json
from pathlib import Path
import unittest

from app.adapters.database import db_adapter
from app.boxes.analytics.impl.operations import integrity_rules
from app.boxes.analytics.impl.operations.event_vocabulary import CLASS_TRANSLATION, DIVERGENT_CLASSES, VOCABULARY_TRANSLATION

ROOT = Path(__file__).resolve().parents[2]
CATALOGUE = json.loads((ROOT / "tests/fixtures/event_catalog_014.json").read_text(encoding="utf-8"))["catalogue"]


def engine_class(engine_type):
    found = {cls for events in integrity_rules.EVENT_CATALOG.values()
             for name, (cls, _unit) in events.items() if name == engine_type}
    assert len(found) == 1, engine_type
    return next(iter(found))


class VocabularyTranslationTests(unittest.TestCase):
    def test_table_covers_exactly_the_014_catalogue(self):
        self.assertEqual(set(VOCABULARY_TRANSLATION), set(CATALOGUE))

    def test_014_class_matches_the_catalogue_fixture(self):
        for name, (cls014, _engine, _legacy) in VOCABULARY_TRANSLATION.items():
            self.assertEqual(cls014, CATALOGUE[name]["event_class"], name)

    def test_engine_names_match_event_map(self):
        for name, (_cls, engine, _legacy) in VOCABULARY_TRANSLATION.items():
            self.assertEqual(engine, db_adapter.EVENT_MAP[name][0] if name in db_adapter.EVENT_MAP else None, name)

    def test_engine_class_matches_integrity_rules(self):
        for name, (_cls, engine, legacy) in VOCABULARY_TRANSLATION.items():
            self.assertEqual(legacy, engine_class(engine) if engine else None, name)

    def test_class_translation_holds_except_the_declared_divergences(self):
        divergent = set()
        for name, (cls014, engine, legacy) in VOCABULARY_TRANSLATION.items():
            if engine and CLASS_TRANSLATION[cls014] != legacy:
                divergent.add(name)
        self.assertEqual(divergent, set(DIVERGENT_CLASSES))
        for name in DIVERGENT_CLASSES:
            self.assertEqual(VOCABULARY_TRANSLATION[name][0], "ACTIVITY")
            self.assertEqual(VOCABULARY_TRANSLATION[name][2], "FAULT")


if __name__ == "__main__":
    unittest.main()
