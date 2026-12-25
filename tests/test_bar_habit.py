"""The bar habit is code around one judgment (engineering rule 7): a reason the person gives for sending work back is a
lesson for the bar, and given twice it is the bar. Code knows the person's words since the last review
(`flow.review_plan`), runs again the lens whose practice owns the habit (`bar_habit = true` in its practice.toml) and
hands it the open `The bar:` tasks; the lens judges each reason (a rule covers it, or it is the same as an open task) in
its answer's `lessons`; `factory lenses --report` keeps the tasks (a new one, or the open one raised) for the flow to
file. No skill looks up the board or writes the tasks itself.
Run: python3 -m unittest discover -s tests -p 'test_bar_habit.py'"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import config, lenses, practices  # noqa: E402
from sfactory.tasks import steps as task_steps  # noqa: E402
from test_flow import git, make_project  # noqa: E402

SKILLS = ROOT / "plugins" / "factory" / "skills"
OPEN = [("T-7", "The bar: name the signal")]


class Habit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = make_project(self.base)
        git("checkout", "-qb", "factory/t", cwd=self.repo)
        (self.repo / "a.py").write_text("x = 1\n")
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "work", cwd=self.repo)
        self.cfg = config.load(self.repo)
        self.owner = practices.bar_habit_owner(self.cfg)
        self.out = self.base / "out"
        (self.base / "earlier").mkdir()
        (self.base / "earlier" / lenses.REPORT).write_text(json.dumps({"head": "abc", "lenses": [], "findings": []}))

    def plan(self, words: str) -> dict:
        first = [e["name"] for e in lenses.write_plan(self.cfg, self.repo, self.base / "first")["lenses"]]
        rereview = {"review": "incremental", "why": "w", "words": words, "since": "abc", "run": "r-1", "subject": "T-1",
                    "earlier": str(self.base / "earlier" / lenses.REPORT),
                    "lenses": [{"name": n, "rerun": False, "why": "carried"} for n in first]}
        return lenses.write_plan(self.cfg, self.repo, self.out, rereview=lambda chosen: rereview,
                                 bar_tasks=lambda: OPEN)

    def answer(self, plan: dict, lessons: list) -> None:
        for e in plan["lenses"]:
            if e["rerun"]:
                said = {"findings": [], "looked_at": "the diff"}
                Path(e["answer"]).write_text(json.dumps({**said, "lessons": lessons} if e["name"] == self.owner.name
                                                        else said))

    def test_one_practice_owns_the_habit_by_its_declaration(self):
        self.assertIsNotNone(self.owner)
        self.assertEqual([p.name for p in practices.all_practices(self.cfg)[0].values() if p.bar_habit],
                         [self.owner.name])

    def test_the_persons_reasons_run_the_habits_lens_again_with_the_open_bar_tasks(self):
        plan = self.plan("Name the signal you wait on, not a number.")
        entry = next(e for e in plan["lenses"] if e["name"] == self.owner.name)
        self.assertTrue(entry["rerun"])
        self.assertIn(self.owner.name, sum(plan["batches"], []))
        prompt = Path(entry["prompt"]).read_text()
        for part in ("Name the signal you wait on, not a number.", "T-7: The bar: name the signal", '"lessons"'):
            self.assertIn(part, prompt)
        quiet = lenses.write_plan(self.cfg, self.repo, self.base / "quiet")  # no words: nothing to judge
        self.assertNotIn('"lessons"', "".join(Path(e["prompt"]).read_text() for e in quiet["lenses"] if e["prompt"]))

    def test_lessons_become_a_new_bar_task_or_the_open_one_raised_and_a_rules_miss_none(self):
        plan = self.plan("Name the signal. And no magic numbers.")
        self.answer(plan, [
            {"reason": "say why a lens is carried", "words": "Say why.", "rule": "", "same_as": ""},
            {"reason": "name the signal", "words": "Name the signal.", "rule": "", "same_as": "T-7"},
            {"reason": "no magic numbers", "words": "No magic numbers.", "rule": "principles.no-magic-values",
             "same_as": ""}])
        self.assertEqual(lenses.check_lenses(self.out), [])
        lenses.build_report(self.cfg, self.out)
        kept = json.loads((self.out / task_steps.KEPT_TASKS).read_text())["tasks"]
        self.assertEqual([(t["title"], t.get("priority", "")) for t in kept],
                         [(f"{task_steps.BAR}say why a lens is carried", ""),
                          ("The bar: name the signal", task_steps.BAR_TWICE)])
        self.assertIn("Say why.", kept[0]["body"])
        self.assertIn("T-1", kept[0]["body"])

    def test_what_an_earlier_round_kept_is_kept_again(self):
        (self.base / "earlier" / task_steps.KEPT_TASKS).write_text(json.dumps({"tasks": [
            {"title": "The bar: one from before", "body": "Before."}]}))
        plan = self.plan("Name the signal.")
        self.answer(plan, [])
        lenses.build_report(self.cfg, self.out)
        kept = json.loads((self.out / task_steps.KEPT_TASKS).read_text())["tasks"]
        self.assertEqual([t["title"] for t in kept], ["The bar: one from before"])

    def test_lessons_off_their_shape_are_named(self):
        plan = self.plan("Name the signal.")
        self.answer(plan, [{"reason": "", "same_as": 7}])
        said = lenses.check_lenses(self.out)
        self.assertTrue(any(s.startswith(f"{self.owner.name}: lesson 1") for s in said), said)

    def test_no_skill_looks_up_the_board_or_writes_the_bar_tasks(self):
        for skill in ("review-code", "practice-principles"):
            with self.subTest(skill=skill):
                text = (SKILLS / skill / "SKILL.md").read_text()
                self.assertNotIn("factory task board", text)
                self.assertNotIn('"priority": "P1"', text)


if __name__ == "__main__":
    unittest.main()
