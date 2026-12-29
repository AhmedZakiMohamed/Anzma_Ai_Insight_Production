"""Which team gets an incident (tickets DESIGN.md section 6) and the severity-to-priority map."""
import pytest

from app.boxes.tickets.impl.assignment import PRIORITY, pick_team


def rule(team_id, building_id=None, system=None, min_severity="info"):
    return {"team_id": team_id, "building_id": building_id, "system_type_code": system,
            "min_severity": min_severity}


@pytest.mark.parametrize("only_one", [rule(2, building_id=10), rule(2, system="hvac")])
def test_most_specific_rule_wins(only_one):
    everything, both = rule(1), rule(3, building_id=10, system="hvac")
    assert pick_team([everything, only_one, both], 10, "hvac", "warning") == 3
    assert pick_team([both, only_one, everything], 10, "hvac", "warning") == 3
    assert pick_team([everything, only_one], 10, "hvac", "warning") == 2


@pytest.mark.parametrize("other", [rule(2, building_id=99), rule(2, system="lighting")])
def test_rule_for_another_building_or_system_does_not_match(other):
    assert pick_team([other], 10, "hvac", "critical") is None
    assert pick_team([other, rule(1)], 10, "hvac", "critical") == 1


def test_no_rules_returns_none():
    assert pick_team([], 10, "hvac", "critical") is None


def test_incident_without_building_or_system_only_matches_open_rules():
    assert pick_team([rule(2, building_id=10), rule(3, system="hvac"), rule(1)], None, None, "info") == 1


@pytest.mark.parametrize("severity,expected", [("info", None), ("warning", 1), ("critical", 1)])
def test_severity_must_reach_the_rule_minimum(severity, expected):
    assert pick_team([rule(1, min_severity="warning")], 10, "hvac", severity) == expected


@pytest.mark.parametrize("first,second", [
    (rule(1), rule(2)),
    (rule(1, building_id=10), rule(2, system="hvac")),
    (rule(1, building_id=10, system="hvac"), rule(2, building_id=10, system="hvac", min_severity="critical")),
])
def test_tie_between_two_teams_returns_none(first, second):
    assert pick_team([first, second], 10, "hvac", "critical") is None


def test_two_rules_of_one_team_are_not_a_tie():
    rules = [rule(1, building_id=10), rule(1, system="hvac"), rule(2)]
    assert pick_team(rules, 10, "hvac", "info") == 1


def test_tie_below_the_top_rank_does_not_matter():
    assert pick_team([rule(1), rule(2), rule(3, building_id=10)], 10, "hvac", "info") == 3


def test_priority_from_severity():
    assert PRIORITY == {"critical": "urgent", "warning": "normal", "info": "low"}
