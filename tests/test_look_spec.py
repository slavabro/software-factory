"""sfactory/look/spec.py: a design's `## Looks` block read into looks, with the project's defaults where the design is
silent, each wrong value a named problem, and every `look:ID` citation checked against the block."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
from sfactory.look import spec  # noqa: E402
from sfactory.look.settings import LookSettings  # noqa: E402

DEFAULTS = LookSettings(widths=(1280, 390), schemes=("light", "dark"), settle_ms=700)


def design(block: str, criteria: str = "", after: str = "## Open Questions\n\nNone.\n") -> str:
    return (f"# A design\n\n## Acceptance Criteria\n\n{criteria}\n\n## Looks\n\n```toml\n{block}```\n\n{after}")


class ReadTest(unittest.TestCase):
    def test_a_block_gives_looks_with_the_project_defaults_where_the_design_is_silent(self):
        text = design('[[look]]\nid = "backlog"\npage = "/backlog"\n\n'
                      '[[look]]\nid = "run-2"\npage = "/runs/2?tab=x"\nwidths = [390]\nschemes = ["dark"]\n'
                      'wait = ".panel"\nsettle_ms = 0\n', "- [ ] No sideways scroll (look:backlog, look:run-2)")
        looks, problems = spec.read(text, DEFAULTS)
        self.assertEqual(problems, [])
        self.assertEqual(looks, [spec.Look("backlog", "/backlog", (1280, 390), ("light", "dark"), "", 700),
                                 spec.Look("run-2", "/runs/2?tab=x", (390,), ("dark",), ".panel", 0)])

    def test_the_section_ends_at_the_next_heading(self):
        self.assertNotIn("Open Questions", spec.section(design('[[look]]\nid = "a"\npage = "/"\n')))
        self.assertEqual(spec.section("# x\n\n## Other\n"), "")

    def test_each_bad_block_is_a_named_problem(self):
        cases = {
            "two blocks": (design('[[look]]\nid = "a"\npage = "/"\n', after="```toml\n[[look]]\n```\n"), "exactly one"),
            "bad toml": (design("[[look]\n"), "not valid toml"),
            "duplicate id": (design('[[look]]\nid = "a"\npage = "/"\n[[look]]\nid = "a"\npage = "/b"\n'), "used twice"),
            "full url": (design('[[look]]\nid = "a"\npage = "https://example.com/"\n'), "`page`"),
            "no leading slash": (design('[[look]]\nid = "a"\npage = "backlog"\n'), "`page`"),
            "protocol-relative": (design('[[look]]\nid = "a"\npage = "//example.com/"\n'), "`page`"),
            "narrow width": (design('[[look]]\nid = "a"\npage = "/"\nwidths = [100]\n'), "`widths`"),
            "sepia": (design('[[look]]\nid = "a"\npage = "/"\nschemes = ["sepia"]\n'), "`schemes`"),
            "long settle": (design('[[look]]\nid = "a"\npage = "/"\nsettle_ms = 20000\n'), "`settle_ms`"),
            "unknown key": (design('[[look]]\nid = "a"\npage = "/"\nmobile = true\n'), "unknown keys mobile"),
            "unknown top key": (design('title = "x"\n[[look]]\nid = "a"\npage = "/"\n'), "unknown key `title`"),
            "bad id": (design('[[look]]\nid = "Back Log"\npage = "/"\n'), "`id`"),
        }
        for name, (text, said) in cases.items():
            with self.subTest(name):
                looks, problems = spec.read(text, DEFAULTS)
                self.assertTrue(problems)
                self.assertTrue(any(said in p for p in problems), problems)

    def test_a_bad_look_is_dropped_and_the_good_ones_kept(self):
        looks, problems = spec.read(design('[[look]]\nid = "a"\npage = "/"\n[[look]]\nid = "b"\npage = "x"\n'), DEFAULTS)
        self.assertEqual([look.id for look in looks], ["a"])
        self.assertEqual(len(problems), 1)


class CitationTest(unittest.TestCase):
    def test_a_citation_with_no_section_is_a_problem(self):
        looks, problems = spec.read("# x\n\n## Acceptance Criteria\n\n- [ ] Reads at phone width (look:backlog)\n", DEFAULTS)
        self.assertEqual(looks, [])
        self.assertEqual(problems, ["`look:backlog` is cited but the design has no `## Looks` section"])

    def test_a_citation_with_no_matching_id_is_a_problem(self):
        looks, problems = spec.read(design('[[look]]\nid = "a"\npage = "/"\n', "- [ ] x (look:a) (look:b)"), DEFAULTS)
        self.assertEqual([look.id for look in looks], ["a"])
        self.assertEqual(problems, ["`look:b` is cited but no [[look]] has that id"])

    def test_only_a_criterion_cites_a_look(self):
        """A citation means "this criterion holds when that look is taken": the same rule for the check and for what
        each look verifies. `look:home` written elsewhere (a test's expected text, the checklist) cites nothing."""
        text = ('# x\n\n## Testing Approach\n\nstderr holds "look:home page /sub".\n\n## Implementation Checklist\n\n'
                '- [ ] build it (look:a)\n\n## Acceptance Criteria\n\n- [ ] it works\n')
        self.assertEqual(spec.read(text, DEFAULTS), ([], []))
        self.assertEqual(spec.cited(text), set())
        self.assertEqual(spec.cited(CriteriaTest.TEXT), {"a", "b"})

    def test_no_section_and_no_citation_is_no_looks_and_no_problems(self):
        self.assertEqual(spec.read("# x\n\n## Acceptance Criteria\n\n- [ ] it works\n", DEFAULTS), ([], []))


class CriteriaTest(unittest.TestCase):
    TEXT = ('# x\n\n## Implementation Checklist\n\n- [ ] build it (look:a)\n\n## Acceptance Criteria\n\n'
            '- [ ] No sideways scroll at\n  phone width (look:a)\n- [x] Reads in both themes (look:a, look:b)\n'
            '- a plain note (look:b)\n  and its wrap\n\nProse after the list.\n\n## Open Questions\n\n- [ ] Is it (look:b)?\n')

    def test_a_wrapped_item_is_one_line_and_only_the_criteria_section_counts(self):
        self.assertEqual(spec.criteria(self.TEXT),
                         ["No sideways scroll at phone width (look:a)", "Reads in both themes (look:a, look:b)"])
        self.assertEqual(spec.criteria("# x\n\n- [ ] no such section\n"), [])

    def test_each_look_comes_with_the_criteria_that_cite_it(self):
        a, b, c = (spec.Look(i, f"/{i}", (390,), ("dark",), "", 0) for i in "abc")
        self.assertEqual(spec.cited_by(self.TEXT, [a, b, c]), [
            (a, ["No sideways scroll at phone width (look:a)", "Reads in both themes (look:a, look:b)"]),
            (b, ["Reads in both themes (look:a, look:b)"]),
            (c, [])])


def heading(body: str) -> str:
    """A design with a `## Looks` heading followed by `body` and no toml block of its own."""
    return f"# A design\n\n## Acceptance Criteria\n\n- [ ] it works\n\n## Looks\n\n{body}\n## Open Questions\n\nNone.\n"


class NoLooksTest(unittest.TestCase):
    def test_a_heading_with_nothing_usable_is_a_problem_that_says_to_omit_the_section(self):
        cases = {
            "empty section": heading(""),
            "prose only": heading("None.\n"),
            "no [[look]] table": design("# nothing here\n"),
            "two blocks": design('[[look]]\nid = "a"\npage = "/"\n', after="```toml\n[[look]]\n```\n"),
        }
        for name, text in cases.items():
            with self.subTest(name):
                looks, problems = spec.read(text, DEFAULTS)
                self.assertEqual(looks, [])
                self.assertTrue(any("omits the section" in p for p in problems), problems)

    def test_no_heading_is_the_one_form_of_no_looks(self):
        self.assertEqual(spec.read("# x\n\n## Open Questions\n\nNone.\n", DEFAULTS), ([], []))


if __name__ == "__main__":
    unittest.main()
