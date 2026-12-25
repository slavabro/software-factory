"""A task from the person's words (sfactory/tasks/intake.py): what the drafting agent reads, the check of its draft,
and the page the person decides on."""

import sys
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
        text = intake.backlog_text("let me search the backlog", TASKS, KINDS, PLANS, "- PR 12: Pages", ["another draft"])
        for said in ("let me search the backlog", "feature, quality", "Now, Later", "## 7: Search the backlog",
                     "Find a task by its words.", "PR 12: Pages", "another draft"):
            self.assertIn(said, text)

    def test_the_tasks_that_share_a_telling_word_with_the_ask_are_read_in_full_and_the_rest_are_counted(self):
        """§4.9: no fixed number of tasks or characters. An open task that shares a word with the ask is read whole,
        every other open task by its title; a closed one only when it shares a word, the rest counted. A word in
        more than half the tasks tells none apart. So ten times the history leaves the text as it was."""
        body = "Find a task by its words. " * 40
        recent = [Task(key="7", title="Search the backlog", status="open", body=body),
                  Task(key="9", title="Pay the invoices", status="open", body="Stripe, monthly."),
                  Task(key="4", title="Search by kind", status="done"),
                  Task(key="3", title="The slice", status="done")]
        history = [Task(key=f"h{n}", title=f"Tidy the chore {n}", status="done", updated=f"2025-{n:04}")
                   for n in range(1, 41)]
        ask = "search the backlog by its words"
        text = intake.backlog_text(ask, recent + history, KINDS, PLANS, "", [])
        self.assertIn(body.strip(), text)  # whole, however long
        self.assertIn("- 9: Pay the invoices", text)
        self.assertNotIn("Stripe", text)
        self.assertIn("- 4 (done): Search by kind", text)
        self.assertNotIn("The slice", text)  # "the" is in most tasks: it tells none apart
        self.assertIn("41 closed tasks share no word with the ask", text)
        tenfold = [Task(key=f"g{n}", title=f"Tidy the chore {n}", status="done") for n in range(1, 401)]
        self.assertEqual(len(intake.backlog_text(ask, recent + tenfold, KINDS, PLANS, "", []).splitlines()),
                         len(text.splitlines()))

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
