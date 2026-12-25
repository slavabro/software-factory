"""Which flow an action runs (bindings.resolve) and the catalog's department tables: the contract that keeps a new
department or flow from falling through to nothing (#301)."""

from __future__ import annotations

import dataclasses
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "factory"))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

from sfactory import bindings, config, org, sdlc  # noqa: E402

CATALOG = sdlc.load_catalog()
FLOWS = {p.stem: json.loads(p.read_text()) for p in sdlc.action_flows().values()}
DEPARTMENTS = [d.id for d in org.load().departments]
START = CATALOG.actions["task.start"]
CFG = config.load(Path(__file__).resolve().parent.parent)  # this repo's: its [sdlc] runs_in is the default, ["engine"]


MAIN = START["flow"]


def start_flows() -> dict[str, dict]:
    """Every flow Start can run, whole: the main one and each variant in the table."""
    return {f: sdlc.shipped(f) for f in [MAIN, *START["by_department"].values()]}


class Contract(unittest.TestCase):
    def test_the_real_catalog_holds(self):
        self.assertEqual(bindings.department_table_problems(CFG, CATALOG.actions, FLOWS, DEPARTMENTS), [])

    def test_a_department_added_to_the_org_needs_no_row_it_runs_the_main_flow(self):
        self.assertEqual(bindings.department_table_problems(CFG, CATALOG.actions, FLOWS, [*DEPARTMENTS, "legal"]), [])
        self.assertEqual(bindings.resolve(bindings.Bindings(), "task.start", "legal-review", START), (MAIN, ""))

    def test_each_wrong_row_is_named(self):
        spec = dict(START["by_department"])
        cases = {
            "not a department of the org": {**spec, "ghost": "quality-fix"},
            "not one of the factory's flows": {**spec, "quality": "nope"},
            "doesn't run in the engine": {**spec, "quality": "quality-fix"},
            "doesn't take a task": {**spec, "quality": "doctor"},
            "not a variant of": {**spec, "quality": "task-apply"},
        }
        for want, by_department in cases.items():
            with self.subTest(want):
                use = dict(FLOWS)
                if want == "doesn't run in the engine":
                    use["quality-fix"] = {**FLOWS["quality-fix"], "runs_in": ["session"]}
                found = bindings.department_table_problems(
                    CFG, {"task.start": {**START, "by_department": by_department}}, use, DEPARTMENTS)
                self.assertTrue(any(want in f for f in found), found)

    def test_a_table_without_a_default_flow_is_named(self):
        spec = {k: v for k, v in START.items() if k != "flow"}
        found = bindings.department_table_problems(CFG, {"task.start": spec}, FLOWS, DEPARTMENTS)
        self.assertTrue(any("needs a default `flow`" in f for f in found), found)


class Resolve(unittest.TestCase):
    def test_every_action_has_its_default_flow(self):
        for name, spec in CATALOG.actions.items():
            with self.subTest(name):
                self.assertEqual(bindings.resolve(bindings.Bindings(), name, "x", spec), (spec["flow"], ""))

    def test_an_action_with_no_default_and_no_binding_says_how_to_bind_one(self):
        flow, why = bindings.resolve(bindings.Bindings(), "task.start", "product", {})
        self.assertEqual(flow, "")
        self.assertIn("actions.toml", why)

    def test_bindings_flow_is_unchanged_it_still_takes_its_default(self):
        self.assertEqual(bindings.Bindings().flow("task.drop", "x", "task-apply"), "task-apply")


class Flows(unittest.TestCase):
    def test_variants_keep_the_main_flows_order_of_the_stages_they_share(self):
        main = [name for name, _ in sdlc.stages(sdlc.shipped(MAIN)["steps"])]
        for pid, process in start_flows().items():
            with self.subTest(pid):
                names = [name for name, _ in sdlc.stages(process["steps"])]
                self.assertEqual([n for n in names if n in main], [n for n in main if n in names])

    def test_only_a_merge_you_approve_closes_a_task(self):
        for pid, process in start_flows().items():
            with self.subTest(pid):
                steps = {s["id"]: s for s in process["steps"]}
                merge = next(s for s in process["steps"] if s["block"] == "factory:queue")
                catalog = sdlc.load_catalog()
                ways = sdlc.requirement_ways(merge["requires"])
                for way in ways:  # each is a yes on the head, or a merge the person made themselves
                    approvals = [steps[i] for i, out in way.items() if out == "approved"]
                    yes = any(s["block"] == "factory:approve" and s["binds"] == "head" for s in approvals)
                    self.assertTrue(yes or set(way.values()) <= set(catalog.person_acts), way)
                self.assertTrue(any("approved" in way.values() for way in ways))
                # and the merge can close the task only if the pull request names it
                blocks = [s["block"] for s in process["steps"]]
                self.assertLess(blocks.index("factory:open-pr"), blocks.index("factory:task-name-in-pr"))
                self.assertLess(blocks.index("factory:task-name-in-pr"), blocks.index("factory:queue"))

    def test_this_repos_bindings_hold_and_a_decision_is_written_up(self):
        from sfactory import config

        cfg = config.load(Path(__file__).resolve().parent.parent)
        project = sdlc.load(cfg)
        self.assertEqual(bindings.problems(cfg, project), [])
        self.assertEqual(bindings.load(cfg).flow("task.start", "decision", MAIN), "design-to-main")


def with_default(runs_in: list[str]) -> config.Config:
    """This repo's config with `[sdlc] runs_in` set: where a flow that names no executor runs."""
    return dataclasses.replace(CFG, sdlc=dataclasses.replace(CFG.sdlc, runs_in=runs_in))


class ProjectDefault(unittest.TestCase):
    """Both checks read where a flow runs through starts.allowed: a flow with no `runs_in` takes `[sdlc] runs_in`."""

    def test_a_defaulted_variant_in_a_department_table_runs_where_the_project_says(self):
        flows = {pid: {k: v for k, v in flow.items() if k != "runs_in"} for pid, flow in FLOWS.items()}
        spec = {"task.start": START}
        self.assertFalse([f for f in bindings.department_table_problems(with_default(["engine"]), spec, flows, DEPARTMENTS)
                          if "doesn't run in the engine" in f])
        found = bindings.department_table_problems(with_default(["session"]), spec, flows, DEPARTMENTS)
        self.assertTrue(any("doesn't run in the engine" in f for f in found), found)

    def test_a_bound_flow_with_no_runs_in_runs_where_the_project_says(self):
        project = sdlc.load(CFG)
        project.processes["plain"] = {"name": "Plain", "triggers": [{"manual": True, "on": "task"}],
                                      "steps": [{"id": "approve", "block": "factory:approve"}]}
        bound = bindings.Bindings(by_action={"task.start": {"*": "plain"}}, path=Path("actions.toml"))
        with mock.patch.object(bindings, "load", return_value=bound):
            self.assertEqual(bindings.problems(with_default(["engine"]), project), [])
            found = bindings.problems(with_default(["session"]), project)
        self.assertEqual(found, ["actions.toml: [task.start]: flow `plain` doesn't run in the engine (runs_in)"])


if __name__ == "__main__":
    unittest.main()
