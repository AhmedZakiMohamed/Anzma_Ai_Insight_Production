"""The gateway side of D3: with CHAT_MODE=conversation a restricted account may POST /chat (no keyword gate, no keyword-derived system
list); with the default CHAT_MODE=router the original gate is exactly as before. Every other denial still applies."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from app.boxes.config.api import load_settings  # noqa: E402
from app.boxes.identity import api  # noqa: E402
from fakes.config import FakeConfig  # noqa: E402
from fakes.db import FakeDb  # noqa: E402
from test_identity_contract import TABLES, decide  # noqa: E402

DOORS_ONLY = [("chat.use", 7, "ACCESS_CONTROL")]
NO_CHAT = [("alerts.view", 7, "ACCESS_CONTROL")]


def box(mode):
    config = FakeConfig(load_settings({"CHAT_MODE": mode} if mode else {}))
    return api.identity_box(False, FakeDb(rows=[{t: "x" for t in TABLES}]), config)


@pytest.mark.parametrize("message", ["hello", "How many open alerts are there?", "مرحبا", "What is BACnet?"])
def test_conversation_mode_lets_a_restricted_user_talk(message):
    decision, _ = decide(DOORS_ONLY, "POST", "/chat", body={"message": message}, box=box("conversation"))
    assert decision.denied is None and decision.rbac_systems is None and decision.authorization is not None


@pytest.mark.parametrize("mode", [None, "router"])
def test_router_mode_keeps_the_original_keyword_gate(mode):
    decision, _ = decide(DOORS_ONLY, "POST", "/chat", body={"message": "hello", "building_code": "OWN"}, box=box(mode))
    assert decision.denied and "safely scoped" in decision.denied
    decision, _ = decide(DOORS_ONLY, "POST", "/chat", body={"message": "which doors opened", "building_code": "OWN"}, box=box(mode))
    assert decision.denied is None and decision.rbac_systems == ["ACCESS_CONTROL"]


def test_the_route_permission_still_applies_in_conversation_mode():
    decision, _ = decide(NO_CHAT, "POST", "/chat", body={"message": "hello"}, box=box("conversation"))
    assert decision.denied


def test_an_unreadable_chat_mode_means_the_original_router_gate():
    class Broken(FakeConfig):
        def chat(self, environ=None):
            raise RuntimeError("bad")
    identity = api.identity_box(False, FakeDb(rows=[{t: "x" for t in TABLES}]), Broken())
    decision, _ = decide(DOORS_ONLY, "POST", "/chat", body={"message": "hello", "building_code": "OWN"}, box=identity)
    assert decision.denied and "safely scoped" in decision.denied
