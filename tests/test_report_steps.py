"""The flows that ask the principal to approve a design or a merge write the report first: one plain document, `brief.md`,
made by the step `factory:report` (skill `report`) and shown in full by the approval that follows it."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
from sfactory import config, sdlc  # noqa: E402

DELIVERS = {"factory:design-task", "factory:implement-feature"}
SKILL = ROOT / "plugins" / "factory" / "skills" / "report" / "SKILL.md"


class ReportSteps(unittest.TestCase):
    def flows(self):
        return {pid: sdlc.shipped(pid) for pid in sdlc.action_flows()}  # whole: a variant is a patch

    def test_every_approval_of_a_task_flow_has_a_report_written_since_the_last_approval(self):
        checked = 0
        for name, flow in self.flows().items():
            blocks = [s["block"] for s in flow["steps"]]
            if not DELIVERS & set(blocks):
                continue
            wrote = False
            for step in flow["steps"]:
                if step["block"] == "factory:report":
                    wrote = True
                elif step["block"] == "factory:approve":
                    self.assertTrue(wrote, f"{name}: the approval '{step['id']}' comes before any report is written for it")
                    wrote = False
                    checked += 1
        self.assertGreaterEqual(checked, 6)  # three flows, a design and a merge approval each

    def test_a_report_step_makes_the_brief_and_the_next_approval_shows_it_in_full(self):
        seen = 0
        for name, flow in self.flows().items():
            steps = flow["steps"]
            for i, step in enumerate(steps):
                if step["block"] != "factory:report":
                    continue
                where = f"{name}.{step['id']}"
                self.assertEqual(step.get("makes"), ["brief.md"], where)
                self.assertFalse(any("factory report" in h["run"] for h in step.get("after", [])), f"{where}: no contract check")
                approval = next(s for s in steps[i + 1:] if s["block"] == "factory:approve")
                self.assertIn({"from": step["id"], "file": "brief.md"}, approval.get("review", {}).get("files", []),
                              f"{where}: the approval '{approval['id']}' does not show the brief")
                seen += 1
        self.assertGreaterEqual(seen, 2)  # the design approval and the merge approval of feature delivery

    def test_the_shipped_flows_load_without_a_problem_about_the_report(self):
        project = sdlc.load(config.load(ROOT))
        about = [p for p in project.report.errors if "report" in p or "brief" in p]
        self.assertEqual(about, [])

    def test_the_skill_asks_for_what_a_decision_needs_and_fixes_no_template(self):
        text = SKILL.read_text()
        for need in ("Where do things stand", "what is the decision", "proven", "not known", "words", "How is it built", "Where to look"):
            self.assertIn(need.lower(), text.lower(), need)
        for gone in ("factory report write", "JSON", "decisions"):
            self.assertNotIn(gone, text)
        self.assertNotIn("## Verdict", text)  # no fixed heading list: the agent shapes the brief to the task


if __name__ == "__main__":
    unittest.main()
