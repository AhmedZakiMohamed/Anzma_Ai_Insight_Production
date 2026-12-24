"""The live gate's own number oracle: written calendar dates are dates; everything else is still a number that must be in the data."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("conversation_gate", Path(__file__).resolve().parents[1] / "live" / "conversation_gate.py")


def load_gate():
    verify = __import__("app.boxes.chat.impl.verifier", fromlist=["verify"])
    original = verify.verify
    try:
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)          # the gate wraps verifier.verify to record drafts
    finally:
        verify.verify = original
    return gate


def test_written_dates_are_not_counts_and_invalid_or_bare_numbers_still_are():
    gate = load_gate()
    for text in ("December 17, 2026", "17 December 2026", "November 24th, 2026", "17 ديسمبر 2026"):
        assert gate.numbers(f"from {text} on") == set(), text
    assert gate.numbers("February 30, 2026") == {"30", "2026"}
    assert gate.numbers("17 doors in December") == {"17"} and gate.numbers("23 offline on December 17, 2026") == {"23"}


def test_the_gate_catches_translated_names_and_misplaced_citations():
    gate = load_gate()
    good = ("Alert records, newest first:\n- [F1] CRITICAL (open): High return air temperature — CRAC Unit 1, Server Room\n"
            "- [F2] WARNING (open): Camera stream lost — Camera 12, Lobby\n- [F3] INFO (open): Filter service due — Chiller 1, Roof Plant")
    assert gate.name_and_citation_faults(good) == []
    assert gate.name_and_citation_faults(good.replace("[F3]", "[F1]"))
    wrong_at_end = good.replace("- [F3] INFO (open): Filter service due — Chiller 1, Roof Plant", "- INFO: Filter service due — Chiller 1, Roof Plant [F1]")
    assert gate.name_and_citation_faults(wrong_at_end)
    assert gate.name_and_citation_faults("فُتح باب المكتب الشمالي في المبنى الرئيسي")
    assert gate.name_and_citation_faults("كاميرا 12 غير متصلة")
