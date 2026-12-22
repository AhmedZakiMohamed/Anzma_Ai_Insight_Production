"""Static-source checks of the estate panel (step 4.13): untrusted API text never becomes markup, no external requests, honest empty states."""
import re
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "app/dashboard/static"
JS = (STATIC / "estate.js").read_text(encoding="utf-8")
HTML = (STATIC / "dashboard.html").read_text(encoding="utf-8")


class EstatePageTests(unittest.TestCase):
    def test_js_has_no_markup_sinks(self):
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "setTimeout(\"", "createContextualFragment", "srcdoc",
                     " Function(", "window.open", "import(", "DOMParser", "setInterval(\"", "location ="):
            self.assertNotIn(sink, JS)
        self.assertNotRegex(JS, r"\.href\s*=")
        self.assertNotRegex(JS, r"set(Timeout|Interval)\(\s*[\"'`]")
        self.assertNotRegex(JS, r"\[\s*[\"'`+][^\]]*(inner|outer)")
        self.assertEqual(set(re.findall(r"setAttribute\(\s*([^,)]*)", JS)), {'"aria-label"'})
        self.assertNotRegex(JS, r"\bon[a-z]+\s*=\s*[\"'`]")

    def test_no_external_requests(self):
        self.assertNotRegex(JS, r"https?://|//cdn\.")
        self.assertNotRegex(JS, r"localStorage|sessionStorage|document\.cookie")

    def test_script_referenced_and_no_new_inline_handlers(self):
        self.assertEqual(HTML.count('src="/static/estate.js"'), 1)
        self.assertIn('id="estatePanel"', HTML)
        self.assertNotRegex(HTML.split('id="estatePanel"')[1].split("</section>")[0], r"\son[a-z]+=")

    def test_ids_are_never_plain_object_keys_and_urls_escaped(self):
        self.assertIn("new Map()", JS)
        self.assertNotRegex(JS, r"loaded\[")
        self.assertIn("encodeURIComponent(source)", JS)
        self.assertNotRegex(JS, r"\+\s*source\b(?!\s*\))")  # a raw source never joins a URL

    def test_wording(self):
        for text in ("No data points listed", "Readings are not linked yet", "Discovery has not run yet", "No data sources to show yet.",
                     "Safety item", "Auto-confirmed, not checked by a person", "Not healthy", "Needs review", "Missing now", "Load more"):
            self.assertIn(text, JS)
        self.assertNotIn("no recent readings", JS.lower())
        self.assertIn("No data yet", HTML)
        self.assertIn("summary.window === null", HTML)

    def test_healthy_comes_only_from_the_server(self):
        self.assertIn("s.healthy === true", JS)


if __name__ == "__main__":
    unittest.main()


def test_auto_confirmed_mark_needs_the_server_saying_nobody_checked():
    js = (Path(__file__).resolve().parents[2] / "app/dashboard/static/estate.js").read_text(encoding="utf-8")
    assert 'n.proposal_state === "auto_approved"' in js      # a person-approved safety item is never marked unchecked
    assert 'n.kind_source === "classified"' not in js


def test_item_list_is_offered_only_with_the_equipment_permission():
    js = (Path(__file__).resolve().parents[2] / "app/dashboard/static/estate.js").read_text(encoding="utf-8")
    assert '"/auth/me"' in js and '"equipment.view"' in js
    assert "Your role cannot open the item list." in js


def test_the_counts_show_the_items_not_yet_classified_so_they_add_up():
    js = (Path(__file__).resolve().parents[2] / "app/dashboard/static/estate.js").read_text(encoding="utf-8")
    assert 'row("Not yet classified", c.other)' in js
    assert 'row("Point items", c.point)' in js   # counts point items, not the points a device lists


def test_test_data_is_labelled_on_the_panel_and_the_review_page():
    static = Path(__file__).resolve().parents[2] / "app/dashboard/static"
    assert "s.run.test_data" in (static / "estate.js").read_text(encoding="utf-8")
    assert "run.test_data" in (static / "discovery.js").read_text(encoding="utf-8")


def test_tree_reads_the_server_and_offers_changes_only_with_sources_manage():
    assert '"/api/v1/estate/tree?building=" + encodeURIComponent(code)' in JS
    assert '"/api/v1/discovery/" + encodeURIComponent(source)' in JS
    assert '"placements"' in JS and '"safety-confirmations"' in JS
    assert 'permissions.includes("sources.manage")' in JS and "canManage = false" in JS
    assert "if (!ctx.canManage) return li;" in JS   # no place or confirm control without it


def test_tree_shows_test_data_unhealthy_sources_and_the_server_message():
    for text in ("data.test_data", "Test data, not a customer site.", "s.healthy === true", "listing incomplete", "no discovery result",
                 "detail.message", "Needs placing", "Systems found", "Not checked by a person", "Unlabelled"):
        assert text in JS



def test_a_missing_building_is_marked_and_health_text_no_longer_mentions_classification():
    assert 'b.items.filter(i => i.safety === true || i.status === "missing")' in JS
    for name in ("estate.js", "discovery.js"):
        assert "classification is degraded" not in (STATIC / name).read_text(encoding="utf-8")
