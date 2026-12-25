"""The merge question's page and sentence, made by code from what the run's steps recorded (engineering rules §7):
no agent comes after the review and CI, so the head a person approves is the one they judged."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

from sfactory import keptpage, mergebrief  # noqa: E402


class MergeBrief(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.base / "out"
        self.out.mkdir()

    def given(self, **files: str):
        made = {}
        for name, text in files.items():
            path = self.base / name / f"{name}.md"
            path.parent.mkdir()
            path.write_text(text)
            made[name] = str(path)
        return lambda key: made.get(key, "")

    def test_the_page_says_what_each_step_recorded_and_the_sentence_leads_with_the_checks(self):
        given = self.given(
            checks="CI on pull request #576 passed on commit 0c9ce4a9fb61: passed (11/11).\n",
            evals="Tiers asked for: evals.\nNothing ran: this change selects no command of the tiers asked for.\n",
            review="## Review gate\n\nReviewed `0c9ce4a` against `0793586`.\n\n- No findings at the bar.\n")
        looks = self.base / "looks"
        (looks / "looks").mkdir(parents=True)
        (looks / "looks" / "home-390-dark.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        (looks / "looks.md").write_text("# Looks\n\n1 of 1 looks taken, at commit `0c9ce4a9fb61`.\n")
        (looks / "looks.json").write_text(json.dumps({"commit": "0c9ce4a9fb61", "looks": [
            {"id": "home", "page": "/", "width": 390, "scheme": "dark", "ok": True, "file": "home-390-dark.png",
             "overflow_x": False, "scheme_applied": True}]}))
        files = {"looks": str(looks / "looks.md")}
        summary = mergebrief.write(lambda k: files.get(k) or given(k), self.out)
        finding = (self.out / "finding.txt").read_text()
        self.assertEqual(finding.strip(), "CI on pull request #576 passed on commit 0c9ce4a9fb61: passed (11/11).")
        page = (self.out / "brief.html").read_text()
        for said in ("passed (11/11)", "Nothing ran", "1 of 1 looks taken", "Reviewed <code>0c9ce4a</code>",
                     'src="looks/home-390-dark.png"', "look:home at 390 px, dark"):
            self.assertIn(said, page)
        self.assertTrue((self.out / "looks" / "home-390-dark.png").is_file())  # beside the page, as a kept page needs
        self.assertEqual(keptpage.problems(self.out / "brief.html"), [])
        self.assertIn("checks", summary)

    def test_a_step_that_left_nothing_is_said_so_never_left_out(self):
        summary = mergebrief.write(self.given(checks="CI on pull request #9 failed on commit abc: failed (1/3).\n"),
                                   self.out)
        page = (self.out / "brief.html").read_text()
        self.assertIn("Not recorded by this run", page)  # looks, evals, review: missing is said, never blank
        self.assertEqual(keptpage.problems(self.out / "brief.html"), [])
        self.assertTrue(summary)

    def test_without_checks_there_is_nothing_to_ask(self):
        with self.assertRaises(mergebrief.MergeBriefError):
            mergebrief.write(self.given(), self.out)


if __name__ == "__main__":
    unittest.main()
