"""A task from the person's words (sfactory/tasks/intake.py): what the drafting agent reads, the check of its draft,
and the page the person decides on."""

import sys
from dataclasses import replace
import unittest
from pathlib import Path

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
from sfactory.tasks import intake  # noqa: E402
from sfactory.tasks.model import Task  # noqa: E402

KINDS, PLANS = ["feature", "quality"], ["Now", "Later"]
TASKS = [Task(key="7", title="Search the backlog", status="open", body="Find a task by its words."),
         Task(key="3", title="The slice", status="done")]
GOOD = {"title": "Filter the backlog", "body": "**Problem.** No filter.", "kind": "feature", "bucket": "Now",
        "priority": "P1", "size": "S", "duplicates": [{"task": "7", "why": "both find tasks"}],
        "conflicts": [{"pr": 12, "why": "changes the same page"}], "questions": ["Phone too? Yes."]}


class Intake(unittest.TestCase):
    def test_the_agent_reads_the_words_the_choices_the_tasks_and_what_else_waits(self):
        text = intake.backlog_text("let me filter", TASKS, KINDS, PLANS, "- PR 12: Pages", ["another draft"])
        for said in ("let me filter", "feature, quality", "Now, Later", "## 7: Search the backlog",
                     "Find a task by its words.", "- 3 (done): The slice", "PR 12: Pages", "another draft"):
            self.assertIn(said, text)

    def test_the_agent_is_told_where_the_images_the_person_added_are_and_a_task_without_images_reads_as_before(self):
        plain = intake.backlog_text("let me filter", TASKS, KINDS, PLANS, "")
        shown = intake.backlog_text("let me filter", TASKS, KINDS, PLANS, "", images=[("shot.png", "/state/attachments/ab/1.png")])
        self.assertNotIn("Images the person added", plain)
        self.assertIn("- shot.png: /state/attachments/ab/1.png", shown)
        self.assertLess(shown.index("let me filter"), shown.index("shot.png"))
        self.assertLess(shown.index("shot.png"), shown.index("What a task's fields may hold"))
        lost = intake.backlog_text("let me filter", TASKS, KINDS, PLANS, "", gone=["old.png"])
        self.assertIn("Not kept any more", lost)
        self.assertIn("old.png", lost)

    def test_the_agent_reads_every_task_whole(self):
        """backlog.md is a file the agent reads: every closed task and every body, whole."""
        long = "a body " * 300
        tasks = [*TASKS, *(replace(TASKS[0], key=f"C{i}", status="done", title=f"Closed {i}", updated=f"2026-01-{i % 28 + 1:02}")
                           for i in range(60))]
        tasks[0] = replace(tasks[0], body=long)
        text = intake.backlog_text("let me filter", tasks, KINDS, PLANS, "", ["w " * 300])
        self.assertIn(" ".join(long.split()), text)
        self.assertEqual(sum(1 for i in range(60) if f"- C{i} (done): Closed {i}\n" in text), 60)
        self.assertIn(" ".join(("w " * 300).split()), text)

    def test_a_draft_that_fits_passes(self):
        self.assertEqual(intake.check(GOOD, TASKS, KINDS, PLANS), [])

    def test_a_draft_that_does_not_fit_says_each_reason(self):
        bad = {"title": "", "body": "", "kind": "epic", "bucket": "Soon", "priority": "P9", "size": "XXL",
               "parent": "99", "duplicates": [{"task": "99", "why": "x"}], "conflicts": [{"why": "x"}],
               "questions": "none"}
        said = " | ".join(intake.check(bad, TASKS, KINDS, PLANS))
        for part in ("title is required", "body is required", "kind:", "bucket:", "priority:", "size:",
                     "parent: no task 99", "duplicates: no task 99", "conflicts: each entry", "questions:"):
            self.assertIn(part, said)

    def test_a_title_is_one_line_of_any_length(self):
        """A title is a line (the rest is the body); no count of characters refuses a long one."""
        self.assertEqual(intake.check({**GOOD, "title": "A" * 500}, TASKS, KINDS, PLANS), [])
        self.assertIn("title: one line", " | ".join(intake.check({**GOOD, "title": "a\nb"}, TASKS, KINDS, PLANS)))

    def test_a_field_that_is_not_text_is_a_reason_not_a_crash(self):
        self.assertEqual(intake.check({**GOOD, "title": 3}, TASKS, KINDS, PLANS), ["title: text"])
        with self.assertRaisesRegex(ValueError, "not JSON"):
            intake.read("nope")

    def test_the_person_reads_what_may_exist_before_the_task(self):
        page = intake.page(GOOD, TASKS)
        self.assertLess(page.index("Possible duplicates: 1"), page.index("## The task"))
        self.assertIn("task 7 (open): Search the backlog", page)
        self.assertIn("PR 12", page)
        self.assertIn("Conflicts: none found", intake.page({**GOOD, "conflicts": []}, TASKS))
        self.assertEqual(intake.fields(GOOD)["priority"], "P1")


if __name__ == "__main__":
    unittest.main()
