"""Static-source checks of the Discovery page: untrusted API text never becomes markup, no external requests, linked from the dashboard."""
import re
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "app/dashboard/static"
JS = (STATIC / "discovery.js").read_text(encoding="utf-8")
HTML = (STATIC / "discovery.html").read_text(encoding="utf-8")


class DiscoveryPageTests(unittest.TestCase):
    def test_js_has_no_markup_sinks(self):
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "setTimeout(\"", "createContextualFragment", "srcdoc",
                     " Function(", "window.open", "import(", "DOMParser", "setInterval(\"", "location ="):
            self.assertNotIn(sink, JS)
        self.assertNotRegex(JS, r"\.href\s*=")
        self.assertNotRegex(JS, r"set(Timeout|Interval)\(\s*[\"'`]")
        self.assertNotRegex(JS, r"\[\s*[\"'`+][^\]]*(inner|outer)")   # bracket or concatenated access to innerHTML
        self.assertEqual(set(re.findall(r"setAttribute\(\s*([^,)]*)", JS)), {'"aria-label"'})
        self.assertNotRegex(JS, r"\bon[a-z]+\s*=\s*[\"'`]")   # no inline handler strings; handlers are assigned as functions

    def test_no_external_requests_and_no_inline_script(self):
        for text in (JS, HTML):
            self.assertNotRegex(text, r"https?://|//cdn\.")
        self.assertEqual(re.findall(r"<script[^>]*>", HTML), ['<script src="/static/auth.js">', '<script src="/static/discovery.js">'])
        self.assertNotRegex(HTML, r"\son[a-z]+=")

    def test_ids_are_never_plain_object_keys(self):
        self.assertIn("new Map()", JS)
        self.assertNotIn("loaded = {}", JS)
        self.assertNotRegex(JS, r"loaded\[")

    def test_discover_now_has_timeout_and_review_rows_show_id(self):
        self.assertIn("AbortController", JS)
        self.assertIn("DISCOVER_TIMEOUT_MS", JS)
        self.assertIn('" [id: " + p.external_id', JS)

    def test_untrusted_text_rule_and_url_escape(self):
        self.assertIn("textContent", JS)
        self.assertIn("encodeURIComponent(source)", JS)

    def test_shown_states_and_linked_from_dashboard(self):
        for text in ("Discovery has not run yet", "Asset, no data", "Safety item", "Needs review", "Not healthy"):
            self.assertIn(text, JS)
        self.assertIn('href="/static/discovery.html"', (STATIC / "dashboard.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
