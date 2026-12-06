"""The design system (sfactory/ui) is the one owner of how a factory page looks and how its figures read: no other
module writes a colour or a font stack, builds a table by hand, or boxes a page section as a card. A page that needs
something the system lacks adds it there, for every page."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory.ui import fmt, html as ui, tokens  # noqa: E402

PAGES = [ROOT / "engine" / "engine" / "desk" / "pages.py", ROOT / "engine" / "engine" / "desk" / "ci_pages.py",
         ROOT / "engine" / "engine" / "desk" / "backlog_pages.py", ROOT / "engine" / "engine" / "desk" / "overview.py",
         ROOT / "plugins" / "factory" / "sfactory" / "costpage.py", ROOT / "plugins" / "factory" / "sfactory" / "status.py"]
COLOUR = re.compile(r"\b(?:hsla?|rgba?)\(|(?<![&\w])#[0-9a-fA-F]{3,8}\b")
FONT_STACK = re.compile(r"(?:Menlo|Georgia|Palatino|Roboto|Segoe UI|system-ui)")
TABLE = re.compile(r"<table\b")
CARD_SECTION = re.compile(r'<section class="card(?! confirm)')  # a confirm page is the one dialog the desk has


class DesignSystemTest(unittest.TestCase):
    def test_colours_and_font_stacks_are_tokens_only(self):
        for path in PAGES:
            text = path.read_text()
            self.assertEqual(COLOUR.findall(text), [], f"{path.name}: a colour belongs in sfactory/ui/tokens.py")
            self.assertEqual(FONT_STACK.findall(text), [], f"{path.name}: a font belongs in sfactory/ui/tokens.py")

    def test_tables_and_sections_come_from_the_components(self):
        for path in PAGES:
            text = path.read_text()
            self.assertEqual(TABLE.findall(text), [], f"{path.name}: build tables with sfactory/ui/html.py table()")
            self.assertEqual(CARD_SECTION.findall(text), [], f"{path.name}: a page section is part(), never a card")

    def test_every_token_reaches_the_stylesheet_in_both_themes(self):
        css = ui.CSS
        for name, (light, dark) in tokens.COLOURS.items():
            self.assertIn(f"--{name}:{light}", css)
            self.assertIn(f"--{name}:{dark}", css)
        for name in tokens.FONTS:
            self.assertIn(f"--{name}:", css)

    def test_a_table_stacks_into_labelled_rows_on_a_phone(self):
        out = ui.table([ui.Col("Check", phone=False), ui.Col("Took", num=True)], [["Engine", "1 min"]])
        self.assertIn('<td class="num" data-label="Took">1 min</td>', out)
        self.assertIn("<td>Engine</td>", out)  # the row's title needs no label
        self.assertIn("table.t td[data-label]::before", ui.CSS)
        self.assertEqual(ui.table([ui.Col("x")], [], empty_text="Nothing yet."), '<p class="empty">Nothing yet.</p>')
        self.assertIn('colspan="2"', ui.table([ui.Col("a"), ui.Col("b")], [ui.Wide("detail")]))

    def test_the_mechanics_are_folded_away_and_the_finding_is_a_block(self):
        self.assertIn("<details", ui.mechanics([("Build", "abc")]))
        self.assertEqual(ui.mechanics([]), "")
        self.assertTrue(ui.lede("x").startswith("<div"))  # a disclosure beside it stays inside it

    def test_figures_are_escaped_where_they_meet_a_page(self):
        self.assertEqual(fmt.usd(0.001), "<$0.01")  # plain text; a page escapes it (pages.usd, ci_pages.duration)
        self.assertEqual(ui.e(fmt.usd(0.001)), "&lt;$0.01")

    def test_long_text_is_clipped_at_a_word_and_says_so(self):
        title = "chore: declare production for the factory ([deploy]); pin software-factory 980b8bd"
        clipped = fmt.clip(title, 70)
        self.assertTrue(clipped.endswith("pin…"), clipped)
        self.assertLessEqual(len(clipped), 70)
        self.assertEqual(fmt.clip("short", 70), "short")


if __name__ == "__main__":
    unittest.main()
