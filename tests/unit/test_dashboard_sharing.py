"""Pure checks for dashboard sharing (Phase 3): request models, header parsing, search escaping. The database behaviour is in
tests/integration/test_dashboard_sharing_api.py."""
from __future__ import annotations

import unittest

from fastapi import HTTPException
from pydantic import ValidationError

from app.api import dashboard_sharing as sharing
from app.api.dashboard_builder_api import _conflict, _parse_if_match


class IfMatchTests(unittest.TestCase):
    def test_accepts_a_bare_quoted_or_weak_version_number(self):
        for raw, want in (("3", 3), (' 12 ', 12), ('"7"', 7), ('W/"9"', 9)):
            self.assertEqual(_parse_if_match(raw), want)

    def test_absent_means_unconditional(self):
        self.assertIsNone(_parse_if_match(None))
        self.assertIsNone(_parse_if_match("  "))

    def test_anything_else_is_a_400(self):
        for raw in ("abc", "0", "-1", "1.5", "*", "99999999999", "\u00b2", "\u0663"):   # the last two are digits to str.isdigit()
            with self.assertRaises(HTTPException) as caught:
                _parse_if_match(raw)
            self.assertEqual(caught.exception.status_code, 400, raw)

    def test_conflict_carries_a_machine_readable_code_and_the_current_version(self):
        exc = _conflict("DASHBOARD_CONFLICT", "msg", 5)
        self.assertEqual((exc.status_code, exc.detail), (409, {"code": "DASHBOARD_CONFLICT", "message": "msg", "current_version": 5}))


class GrantModelTests(unittest.TestCase):
    def test_valid_and_strict(self):
        ok = sharing.GrantsReplace.model_validate({"grants": [{"grantee_type": "role", "grantee_id": 3, "access": "edit"}]})
        self.assertEqual(ok.grants[0].access, "edit")
        for bad in ({"grants": [{"grantee_type": "team", "grantee_id": 1, "access": "view"}]},
                    {"grants": [{"grantee_type": "user", "grantee_id": 1, "access": "owner"}]},
                    {"grants": [{"grantee_type": "user", "grantee_id": 0, "access": "view"}]},
                    {"grants": [{"grantee_type": "user", "grantee_id": 1, "access": "view", "x": 1}]},
                    {"grants": [], "x": 1}, {}):
            with self.assertRaises(ValidationError):
                sharing.GrantsReplace.model_validate(bad)

    def test_the_recipient_list_is_capped(self):
        many = [{"grantee_type": "user", "grantee_id": n, "access": "view"} for n in range(1, sharing.MAX_GRANTS + 2)]
        with self.assertRaises(ValidationError):
            sharing.GrantsReplace.model_validate({"grants": many})


class SearchTests(unittest.TestCase):
    def test_wildcards_in_a_search_are_taken_literally(self):
        self.assertIsNone(sharing._like(None))
        self.assertIsNone(sharing._like("   "))
        self.assertEqual(sharing._like("ann"), "%ann%")
        self.assertEqual(sharing._like("100%_x\\"), "%100\\%\\_x\\\\%")

    def test_access_ranks_order_view_below_edit_below_owner(self):
        self.assertLess(sharing.RANK["view"], sharing.RANK["edit"])
        self.assertLess(sharing.RANK["edit"], sharing.RANK["owner"])


if __name__ == "__main__":
    unittest.main()
