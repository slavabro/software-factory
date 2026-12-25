"""How a list shows (sfactory/display.py, listview.fold): what needs the person is always shown, the rest folds after
the person's one display setting, `glance` (values area 10, group E)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import display  # noqa: E402
from sfactory.ui import listview, tokens  # noqa: E402


class WhatNeedsYouIsNeverFolded(unittest.TestCase):
    def test_everything_that_needs_the_person_shows_then_a_glance_of_the_rest(self):
        items = [("a", False), ("b", True), ("c", False), ("d", True), ("e", False), ("f", False)]
        shown, rest = listview.fold(items, lambda x: x[1], 2)
        self.assertEqual([x[0] for x in shown], ["a", "b", "c", "d"])  # in order: both that need you, two that don't
        self.assertEqual([x[0] for x in rest], ["e", "f"])
        many = [(str(i), True) for i in range(9)]
        self.assertEqual(listview.fold(many, lambda x: x[1], 2), (many, []))  # however many need you

    def test_glance_is_the_persons_setting_with_a_cited_default(self):
        self.assertEqual(display.glance({}), tokens.GLANCE)
        self.assertEqual(display.glance({"glance": 7}), 7)
        shown = display.shown({})
        self.assertEqual((shown.value, shown.set, shown.default), (tokens.GLANCE, False, tokens.GLANCE))
        self.assertIn("Cowan", shown.source)
        self.assertEqual(display.changed({"glance": 7, "x": 1}, ""), {"x": 1})  # empty: back to the default
        self.assertEqual(display.changed({}, "6"), {"glance": 6})
        for wrong in ("0", "-1", "many", "2.5"):
            with self.assertRaises(ValueError):
                display.changed({}, wrong)


if __name__ == "__main__":
    unittest.main()
