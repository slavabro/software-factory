"""The flows that ask the principal to approve a design or a merge write the report page first, so the page they open to decide
already holds the words and the decision (block `factory:report`, skill `report`)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
from sfactory import sdlc  # noqa: E402
DELIVERS = {"factory:design-task", "factory:implement-feature"}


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

    def test_a_report_step_checks_the_contract_of_what_it_wrote(self):
        for name, flow in self.flows().items():
            for step in flow["steps"]:
                if step["block"] == "factory:report":
                    self.assertTrue(any("factory report check" in h["run"] for h in step.get("after", [])), f"{name}.{step['id']}")


if __name__ == "__main__":
    unittest.main()
