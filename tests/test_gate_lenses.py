"""The review gate is code around the lenses (engineering rule 7): `factory lenses --plan` writes the inputs, the plan
(full or incremental, which lenses run, in batches of `[review] lenses_at_once`) and each lens's whole prompt; the gate's agent
only launches the planned prompts as parallel subagents, on its own model; `--check-lens` holds every planned lens to
a valid answer file; `--report` consolidates them, carries the lenses the plan carries, and writes review.json.
Run: python3 -m unittest discover -s tests -p 'test_gate_lenses.py'"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import config, flow, lenses  # noqa: E402
from test_flow import git, make_project  # noqa: E402

SKILL = ROOT / "plugins/factory/skills/review-code/SKILL.md"
CODE = {"severity": "major", "place": "a.py:1", "finding": "It hides the failure.", "fix": "Raise it."}


class Gate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = make_project(self.base)
        git("checkout", "-qb", "factory/t", cwd=self.repo)
        (self.repo / "CLAUDE.md").write_text("# rules\n")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "CLAUDE.md").write_text("# src rules\n")
        (self.repo / "src" / "a.py").write_text("x = 1\n")
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "work", cwd=self.repo)
        self.out = self.base / "out"
        self.out.mkdir()

    def cfg(self, toml: str = "") -> config.Config:
        if toml:
            (self.repo / ".factory.toml").write_text((self.repo / ".factory.toml").read_text() + toml)
        return config.load(self.repo)

    def plan(self, toml: str = "", rereview: dict | None = None) -> dict:
        return lenses.write_plan(self.cfg(toml), self.repo, self.out, rereview=lambda chosen: rereview)

    def answer(self, plan: dict, name: str, findings: list[dict], looked: str = "the diff") -> None:
        entry = next(e for e in plan["lenses"] if e["name"] == name)
        Path(entry["answer"]).write_text(json.dumps({"findings": findings, "looked_at": looked}))

    def test_the_plan_names_every_chosen_lens_with_its_whole_prompt_and_all_in_one_batch(self):
        plan = self.plan()
        names = [e["name"] for e in plan["lenses"]]
        self.assertIn("code", names)
        self.assertEqual(plan["batches"], [[e["name"] for e in plan["lenses"] if e["rerun"]]])  # all at once
        self.assertEqual(json.loads((self.out / lenses.PLAN).read_text()), plan)
        prompt = Path(plan["lenses"][0]["prompt"]).read_text()
        for part in (plan["inputs"] + "/diff.patch", "CLAUDE.md", "src/CLAUDE.md", plan["lenses"][0]["answer"],
                     "Read only", '"findings"'):
            self.assertIn(part, prompt)
        self.assertEqual((Path(plan["inputs"]) / "files.txt").read_text().split(), ["CLAUDE.md", "src/CLAUDE.md", "src/a.py"])

    def test_how_many_lenses_run_at_once_is_the_projects_setting(self):
        plan = self.plan("\n[review]\nlenses_at_once = 1\n")
        self.assertTrue(all(len(b) == 1 for b in plan["batches"]))
        self.assertEqual(sum(plan["batches"], []), [e["name"] for e in plan["lenses"] if e["rerun"]])
        for bad in ("0", "-1", '"all"'):
            with self.subTest(bad=bad), self.assertRaisesRegex(config.ConfigError, "review.lenses_at_once"):
                config.parse(self.repo, f"[review]\nlenses_at_once = {bad}\n", self.repo / ".factory.toml")

    def test_a_lens_never_launched_and_an_answer_off_the_shape_are_each_named(self):
        plan = self.plan()
        planned = [e["name"] for e in plan["lenses"] if e["rerun"]]
        self.assertEqual(lenses.check_lenses(self.out), [f"{n}: no answer at {self.out / f'lens-{n}.json'}"
                                                         for n in planned])  # none launched: each is named
        self.answer(plan, "code", [{"severity": "high", "place": "x"}])
        said = lenses.check_lenses(self.out)
        self.assertTrue(any(s.startswith("code: ") and "severity" in s for s in said), said)
        for name in planned:
            self.answer(plan, name, [CODE] if name == "code" else [])
        self.assertEqual(lenses.check_lenses(self.out), [])

    def test_a_lens_that_died_is_named_alone_and_only_it_runs_again(self):
        """A lens whose subagent died mid-run (a stuck call, the session's limit) left no answer: the check names it
        alone, so the same session relaunches only it; and the step's next attempt, at the same head, keeps the
        answers the lenses already gave to the same prompts and launches only the missing ones."""
        plan = self.plan()
        planned = [e["name"] for e in plan["lenses"] if e["rerun"]]
        self.assertGreater(len(planned), 1)
        dead, alive = planned[-1], planned[:-1]
        for name in alive:
            self.answer(plan, name, [])
        self.assertEqual(lenses.check_lenses(self.out), [f"{dead}: no answer at {self.out / f'lens-{dead}.json'}"])
        again = lenses.write_plan(self.cfg(), self.repo, self.base / "attempt-2", before=[self.out])
        self.assertEqual(sum(again["batches"], []), [dead])  # only the missing lens is launched
        self.assertEqual(lenses.check_lenses(self.base / "attempt-2"),
                         [f"{dead}: no answer at {self.base / 'attempt-2' / f'lens-{dead}.json'}"])
        (self.repo / "src" / "a.py").write_text("x = 2\n")
        git("commit", "-qam", "moved", cwd=self.repo)
        moved = lenses.write_plan(self.cfg(), self.repo, self.base / "attempt-3", before=[self.out])
        self.assertEqual(sum(moved["batches"], []), planned)  # another head: every answer is asked again

    def test_the_report_is_built_by_code_from_the_answers(self):
        plan = self.plan()
        planned = [e["name"] for e in plan["lenses"] if e["rerun"]]
        for name in planned:
            same = {**CODE, "finding": "it  hides the failure.", "severity": "blocking"} if name != "code" else CODE
            self.answer(plan, name, [CODE] if name == "code" else [same])
        report = lenses.build_report(self.cfg(), self.out)
        self.assertEqual(json.loads((self.out / lenses.REPORT).read_text()), report)
        self.assertEqual((report["head"], report["base"], report["review"]), (plan["head"], plan["base"], "full"))
        [merged] = report["findings"]  # one place, one problem: merged, at the highest severity, every lens named
        self.assertEqual((merged["severity"], sorted(merged["lenses"])), ("blocking", sorted(planned)))
        self.assertEqual([e["name"] for e in report["lenses"]], planned)
        self.assertTrue(all(e["reported"] and e["looked_at"] for e in report["lenses"]))

    def test_a_carried_lens_stands_as_the_earlier_report_has_it(self):
        earlier = {"head": "abc", "lenses": [{"name": "code", "reported": True}, {"name": "architect", "reported": True}],
                   "findings": [{**CODE, "lenses": ["architect"], "severity": "minor"}]}
        (self.base / "earlier.json").write_text(json.dumps(earlier))
        chosen = [e["name"] for e in lenses.write_plan(self.cfg(), self.repo, self.base / "first")["lenses"]]
        rereview = {"review": "incremental", "why": "an earlier review ended ok and the branch moved since",
                    "lenses": [{"name": n, "rerun": n != "architect", "why": "w"} for n in chosen],
                    "earlier": str(self.base / "earlier.json"), "words": "Name it", "since": "abc"}
        plan = self.plan(rereview=rereview)
        self.assertNotIn("architect", sum(plan["batches"], []))
        code_prompt = Path(next(e for e in plan["lenses"] if e["name"] == "code")["prompt"]).read_text()
        self.assertIn("This is a re-review.", code_prompt)
        self.assertIn("Name it", code_prompt)
        for name in sum(plan["batches"], []):
            self.answer(plan, name, [])
        report = lenses.build_report(self.cfg(), self.out)
        architect = next(e for e in report["lenses"] if e["name"] == "architect")
        self.assertTrue(architect["carried"])
        self.assertEqual([f["lenses"] for f in report["findings"]], [["architect"]])
        self.assertEqual(architect["why"], "w")  # the plan's reason, on the PR's block and the run's page
        self.assertIn("- architect: carried forward, because w: 1 finding", lenses.render(report, ("blocking",)))
        self.assertEqual(report["review"], "incremental")

    def test_the_agent_only_launches_on_its_own_model(self):
        text = SKILL.read_text()
        for gone in ("## 6. Consolidate", "git diff \"$BASE\"...HEAD", "## 2b.", "half of"):
            self.assertNotIn(gone, text)
        for kept in (lenses.PLAN, "batches", "pass no model", "factory lenses --plan", "factory lenses --report"):
            self.assertIn(kept, text)
        block = (ROOT / "plugins/factory/sdlc/blocks/review-code.toml").read_text()
        self.assertNotIn("model", block)  # every lens runs on the model the gate ran on before: its own, inherited
        self.assertIn("factory lenses --plan", block)
        self.assertIn("factory lenses --check-lens", block)
        self.assertIn("factory lenses --report", block)

    def test_every_flow_with_a_review_gate_plans_checks_and_reports_the_same_way(self):
        """By its block, never by a flow: any flow that has the gate, a new one too, gets the plan, the check and the
        report as they are, and no flow overrides them."""
        with flow.at_ref(self.repo, "origin/main") as project:
            gates = [(name, e) for name in project.processes for e in flow.plan(project, name)
                     if e["block"] == "factory:review-code"]
        self.assertTrue(gates)
        for name, e in gates:
            with self.subTest(flow=name, step=e["id"]):
                self.assertEqual([a["run"] for a in e["before"]], ['factory lenses --plan "$FACTORY_OUT"'])
                self.assertEqual([a["run"] for a in e["after"]], ['factory lenses --check-lens "$FACTORY_OUT"',
                                                                  'factory lenses --report "$FACTORY_OUT"'])
                self.assertIn(lenses.REPORT, e["makes"])


if __name__ == "__main__":
    unittest.main()
