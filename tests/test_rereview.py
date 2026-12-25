"""A review gate that runs again is told by code, from state, what to review: full or incremental, and which lenses run
again (`lenses.plan_review`). The skill only reviews. What moved since the last review is the branch's own change: what
the catch-up merge of the default branch brought in is one line, never counted as the branch's (changes.md).
Run: python3 -m unittest discover -s tests -p 'test_rereview.py'"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import config, flow, lenses, outputs, runlog  # noqa: E402
from test_flow import git, make_project  # noqa: E402
import test_reentry  # noqa: E402

CHOSEN = [{"name": n, "why": "reviews every change"} for n in ("code", "architect", "designer")]
EARLIER = {"lenses": [{"name": "code", "reported": True}, {"name": "architect", "reported": True}],
           "findings": [{"lenses": ["code"], "severity": "major", "place": "a.py", "finding": "x", "fix": "y"}]}


def planned(**given) -> dict:
    args = {"earlier": EARLIER, "asked_full": False, "moved": ["a.py"], "moved_calls": {"code"}, "rules_moved": False,
            "bar": ("blocking", "major")}
    return lenses.plan_review(CHOSEN, **(args | given))


def runs(plan: dict) -> dict[str, bool]:
    return {e["name"]: e["rerun"] for e in plan["lenses"]}


class ThePlan(unittest.TestCase):
    def test_full_when_no_earlier_review_ended_ok_or_the_person_asked_or_the_move_is_unknown(self):
        for given, why in (({"earlier": None}, "no earlier review ended ok"),
                           ({"asked_full": True}, "the person asked for a full review"),
                           ({"moved": None}, "what moved since the last review cannot be told")):
            with self.subTest(why=why):
                plan = planned(**given)
                self.assertEqual((plan["review"], plan["why"]), ("full", why))
                self.assertTrue(all(runs(plan).values()))

    def test_incremental_runs_again_a_lens_with_a_finding_a_new_one_and_one_whose_area_moved(self):
        plan = planned(moved_calls={"designer"})
        self.assertEqual(plan["review"], "incremental")
        self.assertEqual(runs(plan), {"code": True, "architect": False, "designer": True})
        why = {e["name"]: e["why"] for e in plan["lenses"]}
        self.assertEqual(why["code"], "it had 1 finding at the bar at the last review")
        self.assertEqual(why["architect"], "no finding at the last review, and nothing it covers moved")
        self.assertEqual(why["designer"], "it was not in the last review")

    def test_a_lens_whose_findings_were_all_below_the_bar_is_carried_unless_its_area_moved(self):
        # QF537 rounds 3-4 ran every lens again though round 3 left only minors
        minor = {**EARLIER, "findings": [{**EARLIER["findings"][0], "severity": "minor"}]}
        self.assertEqual(runs(planned(earlier=minor, moved_calls=set()))["code"], False)
        self.assertEqual(runs(planned(earlier=minor, moved_calls={"code"}))["code"], True)

    def test_a_move_of_the_projects_rules_runs_every_lens_again(self):
        self.assertTrue(all(runs(planned(moved_calls=set(), rules_moved=True)).values()))

    def test_nothing_moved_carries_every_lens_forward(self):
        plan = planned(moved=[], moved_calls=set())
        self.assertEqual((plan["review"], plan["why"]), ("incremental", "nothing moved since the last review"))
        self.assertFalse(any(runs(plan).values()))

    def test_the_skill_decides_none_of_it(self):
        text = (ROOT / "plugins/factory/skills/review-code/SKILL.md").read_text()
        for gone in ("half of", "more changed lines", "Review in full (sections 3 to 7 as written) when any of these"):
            self.assertNotIn(gone, text)
        self.assertIn("lens-plan.json", text)  # it launches the plan `factory lenses --plan` wrote


class ChangesAfterACatchUp(unittest.TestCase):
    """changes.md lists the branch's own change between two attempts; what main brought in is counted, not listed."""

    def test_a_catch_up_merge_shows_only_the_branchs_own_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            repo = make_project(base)
            git("checkout", "-qb", "factory/t", cwd=repo)
            (repo / "a.py").write_text("x = 1\n")
            git("add", "-A", cwd=repo)
            git("commit", "-qm", "build 1", cwd=repo)
            before = git("rev-parse", "HEAD", cwd=repo)  # the review's first attempt ended here
            other = base / "other"  # main moves meanwhile
            subprocess.run(["git", "clone", "-q", str(base / "origin.git"), str(other)], check=True)
            for key, value in (("user.name", "t"), ("user.email", "t@t")):
                git("config", key, value, cwd=other)
            for i in range(3):
                (other / f"m{i}.py").write_text("main\n")
            git("add", "-A", cwd=other)
            git("commit", "-qm", "main moved", cwd=other)
            git("push", "-q", "origin", "main", cwd=other)
            (repo / "a.py").write_text("x = 2\n")  # the build's second round
            git("commit", "-qam", "build 2", cwd=repo)
            git("fetch", "-q", "origin", cwd=repo)
            git("merge", "-q", "--no-edit", "origin/main", cwd=repo)  # the factory's catch-up merge
            head, now = git("rev-parse", "HEAD", cwd=repo), outputs.snapshot(repo)
            text = flow._changes_text(_Project(repo), repo, before, now, head)
        self.assertIn("1 path(s) changed.", text)
        self.assertIn("- a.py: changed (+1 -1)", text)
        self.assertNotIn("m0.py", text)
        self.assertIn("The merge of origin/main brought in 3 path(s) besides: not this branch's change.", text)


class FromTheRun(test_reentry.GateReview):
    """`flow.review_plan` reads the plan's inputs from the run: the gate's last ok report, the person's words since and
    the branch's own move since that report's head; `factory lenses --changed` hands it to the gate."""

    def again(self, note: str) -> dict | None:
        run_id = self.run_id = self.start("gate")
        self.agent(run_id, "build", **{"code.py": "x = 1\n"})
        self.gate(run_id)
        flow.answer(self.p, run_id, "approve-merge", "changes", who="p", person=True, note=note)
        self.agent(run_id, "build", **{"code.py": "LIMIT = 1\n"})
        self.assertTrue(flow.begin(self.p, run_id, "gate")["ok"])
        chosen = [{"name": n, "why": "reviews every change"} for n in ("code", "architect")]
        return flow.review_plan(self.p, runlog.get(run_id), "gate", self.repo, chosen)

    def test_a_gate_after_changes_is_incremental_and_runs_again_what_the_move_calls_for(self):
        plan = self.again("Name the constant")
        self.assertEqual(plan["review"], "incremental")
        self.assertTrue(all(e["rerun"] for e in plan["lenses"]), plan)  # both review every change: the move is theirs

    def test_what_moved_is_counted_from_the_commit_the_last_review_left(self):
        """The same rule as the design review's, whose own applied findings are not a move: `since` is the head the
        last ok attempt left (its outputs record), not one a report names."""
        plan = self.again("Name the constant")
        left = [o["head"] for o in runlog.outputs(self.run_id) if o["step"] == "gate"]
        self.assertEqual(plan["since"], left[0])
        self.assertEqual(len(plan["since"]), 40)  # the full commit, as the record has it

    def test_the_persons_words_asking_for_a_full_review_make_it_full(self):
        plan = self.again("Please do a FULL review of it")
        self.assertEqual((plan["review"], plan["why"]), ("full", "the person asked for a full review"))

    def test_a_first_gate_has_no_plan(self):
        run_id = self.start("gate")
        self.agent(run_id, "build", **{"code.py": "x = 1\n"})
        self.assertIsNone(flow.review_plan(self.p, runlog.get(run_id), "gate", self.repo, []))


class _Project:
    """What changes.md reads of the project: its configuration."""

    def __init__(self, repo: Path) -> None:
        self.cfg = config.load(repo)


if __name__ == "__main__":
    unittest.main()
