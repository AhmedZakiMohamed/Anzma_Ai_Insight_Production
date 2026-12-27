"""A user limited to one building on the static dashboard: the page and the chat widget must send that building."""
from pathlib import Path
import unittest

STATIC = Path(__file__).resolve().parents[2] / "app/dashboard/static"
HTML = (STATIC / "dashboard.html").read_text(encoding="utf-8")
WIDGET = (STATIC / "chat-widget.js").read_text(encoding="utf-8")


def between(text, start, end):
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


class ScopedUserPageTests(unittest.TestCase):
    def test_chat_widget_sends_the_selected_building(self):
        body = between(WIDGET, "function buildRequestBody(", "function mergeSessionState(")
        self.assertIn('getElementById("buildingFilter")', body)
        self.assertIn("body.building_code = building", body)

    def test_restricted_user_with_one_building_has_it_selected_before_the_first_load(self):
        options = between(HTML, "async function loadBuildingOptions()", "10. Alert Center Configuration")
        self.assertIn("s.assets === null", options)          # /dashboard/filters hides counts from restricted users only
        self.assertIn("state.building = buildings[0].building_code", options)
        startup = HTML[HTML.index('$("buildingFilter").onchange'):]
        chain = between(startup, "loadBuildingOptions().then(", "});")
        for call in ("load();", "loadInitialAlerts();", "loadIncidents();", "connectAlerts();"):
            self.assertIn(call, chain)
            self.assertEqual(startup.count("\n    " + call), 0, call)

    def test_live_alerts_keep_toast_and_sound_when_the_only_building_is_selected(self):
        handler = between(HTML, "function onNewAlert(alert, isLive = true) {", "17. Load Existing Alerts")
        self.assertIn("if (state.building && !state.onlyBuilding) {", handler)

    def test_denied_alert_replay_reloads_the_list_instead_of_retrying(self):
        cursor = between(HTML, "async function initializeAlertCursor()", "async function loadInitialAlerts()")
        self.assertIn("if (AC.replayDenied) return false;", cursor)
        self.assertIn("response.status === 403", cursor)
        backfill = between(HTML, "async function backfillAlerts() {", "function setAlertStatus")
        denied = between(backfill, "if (AC.replayDenied) {", "}\n")
        self.assertIn("await loadInitialAlerts();", denied)
        self.assertLess(backfill.index("if (AC.replayDenied) {"), backfill.index("Cannot replay alerts"))

    def test_server_error_objects_are_shown_as_their_message(self):
        helpers = between(HTML, "function apiError(", "async function api(path)")
        self.assertIn("detail.message", helpers)
        self.assertIn("apiError(response", between(HTML, "async function api(path)", "4. System Status"))
        self.assertIn("apiError(response", between(HTML, "async function jsonFetch(", "async function loadIncidents()"))
        self.assertIn("error.status === 403", between(HTML, "async function load() {", "function utcValue"))


if __name__ == "__main__":
    unittest.main()
