"""Regression guard: offline EBO and Reference REST processing output must equal the Phase 0 golden capture exactly.

The golden file was captured from the code BEFORE the common-engine refactor. See tests/fixtures/connector_baseline/capture.py.
"""
from __future__ import annotations

import json

from tests.fixtures.connector_baseline.capture import GOLDEN, capture


def test_capture_is_deterministic():
    assert capture() == capture()


def test_offline_outputs_equal_the_frozen_baseline():
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    current = capture()
    for section in golden:
        for key in golden[section]:
            assert current[section][key] == golden[section][key], f"{section}.{key} differs from the baseline"
    assert current == golden
