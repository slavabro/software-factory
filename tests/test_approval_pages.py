"""The approval pages and their sentences, made by code from what the run's steps recorded (engineering rules §7): the
merge's, so no agent comes after the review and CI and the head a person approves is the one they judged; the
design's, from the design's own plain-language review (REVIEW.md) and the looks it will get."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

from sfactory import approvalpage, keptpage  # noqa: E402


class Pages(unittest.TestCase):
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


SHOWN = [("looks", "Looks at its pages"), ("evals", "Evals"), ("review", "Review gate")]  # as a step gives them


class MergeBrief(Pages):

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
        summary = approvalpage.merge(lambda k: files.get(k) or given(k), self.out, SHOWN)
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
        summary = approvalpage.merge(self.given(checks="CI on pull request #9 failed on commit abc: failed (1/3).\n"),
                                     self.out, SHOWN)
        page = (self.out / "brief.html").read_text()
        self.assertIn("Not recorded by this run", page)  # looks, evals, review: missing is said, never blank
        self.assertEqual(keptpage.problems(self.out / "brief.html"), [])
        self.assertTrue(summary)

    def test_without_checks_there_is_nothing_to_ask(self):
        with self.assertRaises(approvalpage.PageError):
            approvalpage.merge(self.given(), self.out, SHOWN)

    def test_the_sections_are_what_the_step_is_given_in_its_order_under_its_words(self):
        """A record the flow adds to its merge step is shown, under the name of the step that made it; nothing is
        shown that the step was not given."""
        given = self.given(checks="CI on pull request #9 passed on commit abc: passed (3/3).\n", perf="p95 210 ms\n")
        approvalpage.merge(given, self.out, [("perf", "Load test"), ("evals", "Evals")])
        page = (self.out / "brief.html").read_text()
        self.assertLess(page.index("Load test"), page.index("Evals"))
        self.assertIn("p95 210 ms", page)
        self.assertNotIn("Review gate", page)


REVIEW = """# Review: #7 — Export a table

**Design:** [design.md](design.md)

## What This Does

Lets a person export any table to CSV.

- A button on every table
- The file opens in Excel

## Modified Files

- `app/table.py`
  Add the button.

## Key Decisions

- Why CSV and not XLSX? Because CSV needs no library.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
"""


class DesignPage(Pages):
    def test_the_design_page_is_its_review_with_the_looks_and_the_sentence_says_what_is_approved(self):
        folder = self.base / "docs" / "designs" / "7-export"
        folder.mkdir(parents=True)
        (folder / "design.md").write_text("# Export\n")
        (folder / "REVIEW.md").write_text(REVIEW)
        given = self.given(looks="# Looks\n\nNone can be taken: `[look] serve` is empty. Unverified: look:table.\n")
        summary = approvalpage.design(given, folder / "design.md", "7", self.out)
        self.assertEqual((self.out / "finding.txt").read_text().strip(),
                         "Approve the design of task 7: Lets a person export any table to CSV.")
        page = (self.out / "brief.html").read_text()
        for said in ("What This Does", "A button on every table", "Why CSV and not XLSX?", "None can be taken",
                     "Looks it will get"):
            self.assertIn(said, page)
        self.assertLess(page.index("Why CSV and not XLSX?"), page.index("app/table.py"))  # the decision leads
        self.assertNotIn("Changes requested", page)  # the answer is the ask's buttons, not the file's boxes
        self.assertEqual(keptpage.problems(self.out / "brief.html"), [])
        self.assertIn("REVIEW.md", summary)

    def test_the_step_finds_the_runs_task_design_where_the_tasks_settings_put_it(self):
        import argparse
        import os
        import subprocess
        from unittest import mock

        from sfactory import cli, config, runlog
        from sfactory.tasks import model
        from sfactory.tasks.providers import memory
        root = self.base / "repo"
        folder = root / "docs" / "designs" / "7-export-a-table"
        folder.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        (root / ".factory").mkdir()
        (root / ".factory" / "tasks.toml").write_text(
            'designs = "docs/designs/{key}-{slug}/design.md"\n[tracker]\nkind = "memory"\nboard = "pages"\n'
            '[buckets]\norder = ["Now"]\n[[kinds]]\nid = "feature"\ndepartment = "engineering"\n')
        (folder / "design.md").write_text("# Export\n")
        (folder / "REVIEW.md").write_text(REVIEW)
        memory.BOARDS.clear()
        self.addCleanup(memory.BOARDS.clear)
        memory.board("pages").tasks["7"] = model.Task(key="7", title="Export a Table")
        self.enterContext(mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state")}))
        run = runlog.start("shop", str(root), "feature-delivery", target="task", subject="7")
        result = self.base / "result.json"
        with mock.patch.dict(os.environ, {"FACTORY_RUN": run.id, "FACTORY_OUT": str(self.out),
                                          "FACTORY_RESULT": str(result)}):
            code = cli.step(config.load(root), argparse.Namespace(action="design-brief"))
        self.assertEqual(code, 0, result.read_text() if result.is_file() else "")
        self.assertIn("Approve the design of task 7", (self.out / "finding.txt").read_text())

    def test_a_design_with_no_review_has_nothing_to_show(self):
        with self.assertRaisesRegex(approvalpage.PageError, "REVIEW.md"):
            approvalpage.design(self.given(), self.base / "design.md", "7", self.out)


if __name__ == "__main__":
    unittest.main()
