"""The shared status words and shapes (sfactory/status.py): a state is never told by colour alone."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import status  # noqa: E402


class StatusTest(unittest.TestCase):
    def test_every_state_has_a_word_a_glyph_and_an_icon(self):
        for s in status.STATUSES.values():
            self.assertTrue(s.word and s.glyph and "<" in s.icon, s.key)
            self.assertIn(s.tone, status.URGENCY)

    def test_states_in_the_same_tone_still_differ_by_shape_or_word(self):
        seen: dict[tuple[str, str], str] = {}
        for s in status.STATUSES.values():
            self.assertNotIn((s.glyph, s.word), seen, s.key)
            seen[(s.glyph, s.word)] = s.key

    def test_run_outcomes_and_budget_states_are_covered(self):
        for key in ("done", "failed", "interrupted", "skipped", "running", "active", "paused",
                    "within", "approaching", "near", "over"):  # engine.models.Outcome and F-33's budget states
            self.assertIn(key, status.STATUSES)
        self.assertNotEqual(status.status("done").glyph, status.status("failed").glyph)

    def test_a_mark_carries_icon_and_escaped_word(self):
        html = status.mark("failed", "<script>alert(1)</script>")
        self.assertIn('class="mark negative"', html)
        self.assertIn('data-state="failed"', html)
        self.assertIn("<svg", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)

    def test_what_went_well_has_a_tone_of_its_own_and_a_pill_is_a_mark(self):
        """Test 10."""
        self.assertEqual({s.key for s in status.STATUSES.values() if s.tone == status.DONE}, {"done", "passed"})
        self.assertIn('class="mark done pill"', status.mark("passed", cls="pill"))
        self.assertIn('class="mark done"', status.mark("done"))
        self.assertNotIn("<b>", status.mark("done", cls="<b>"))

    def test_an_unknown_state_reads_as_unknown(self):
        self.assertEqual(status.status("exploded").key, "unknown")
        self.assertEqual(status.text("exploded"), "? Unknown")
        self.assertEqual(status.text("paused", "Paused after 3 failures"), "‖ Paused after 3 failures")

    def test_a_first_read_under_way_has_a_state_of_its_own(self):
        reading = status.status("reading")
        self.assertEqual(reading.key, "reading")  # known: not the `unknown` fallback
        self.assertEqual(reading.tone, status.NEUTRAL)
        self.assertNotIn(reading.word, (status.status("queued").word, status.status("unknown").word))
        self.assertIn('data-state="reading"', status.mark("reading", "Reading…"))

    def test_the_design_system_draws_a_first_read_under_way_as_being_read(self):
        from sfactory.ui import html as ui
        for drawn in (ui.reading("3", None), ui.as_of(None, "GitHub"), ui.read_note("Spend", None, "the cost log")):
            self.assertIn('data-state="reading"', drawn)
            self.assertNotIn('data-state="queued"', drawn)

    def test_the_stylesheet_styles_every_tone_in_light_and_dark(self):
        for tone in status.URGENCY:
            self.assertIn(f".mark.{tone}{{", status.MARK_CSS)
            self.assertIn(f".mark.pill.{tone}{{", status.MARK_CSS)
        from sfactory.ui import html as ui

        self.assertIn(status.MARK_CSS, ui.CSS)  # every page takes the marks with the tokens
        self.assertIn("prefers-color-scheme:dark", ui.CSS)


if __name__ == "__main__":
    unittest.main()
