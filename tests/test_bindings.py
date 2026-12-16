"""Which flow an action runs (bindings.resolve) and the catalog's department tables: the contract that keeps a new
department or flow from falling through to nothing (#301)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "factory"))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

from sfactory import bindings, org, sdlc  # noqa: E402

CATALOG = sdlc.load_catalog()
FLOWS = {p.stem: json.loads(p.read_text()) for p in sdlc.action_flows().values()}
DEPARTMENTS = [d.id for d in org.load().departments]
START = CATALOG.actions["task.start"]


def table(**by_department):
    """A one-action catalog whose table is `by_department` (a synthetic one: the check does not know this repo)."""
    return {"task.start": {**START, "by_department": by_department, "unbound_departments": {}}}


class Contract(unittest.TestCase):
    def test_the_real_catalog_binds_or_declares_every_department(self):
        self.assertEqual(bindings.department_table_problems(CATALOG.actions, FLOWS, DEPARTMENTS), [])

    def test_a_department_added_to_the_org_fails_until_it_is_bound_or_declared(self):
        found = bindings.department_table_problems(CATALOG.actions, FLOWS, [*DEPARTMENTS, "legal"])
        self.assertEqual(len(found), 1)
        self.assertIn("department `legal` has no flow", found[0])

    def test_each_wrong_row_is_named(self):
        spec = dict(START["by_department"])
        cases = {
            "not a department of the org": {**spec, "ghost": "decide"},
            "not one of the factory's flows": {**spec, "quality": "nope"},
            "doesn't run in the engine": {**spec, "quality": "quality-fix"},
            "doesn't take a task": {**spec, "quality": "doctor"},
            "not quality's": {**spec, "quality": "decide"},
        }
        for want, by_department in cases.items():
            with self.subTest(want):
                use = dict(FLOWS)
                if want == "doesn't run in the engine":
                    use["quality-fix"] = {**FLOWS["quality-fix"], "runs_in": ["session"]}
                found = bindings.department_table_problems(
                    {"task.start": {**START, "by_department": by_department}}, use, DEPARTMENTS)
                self.assertTrue(any(want in f for f in found), found)

    def test_a_department_both_bound_and_declared_unbound_is_named(self):
        found = bindings.department_table_problems(
            {"task.start": {**START, "unbound_departments": {"quality": "#1"}}}, FLOWS, DEPARTMENTS)
        self.assertTrue(any("both bound and declared unbound" in f for f in found), found)


class Resolve(unittest.TestCase):
    def test_start_has_no_default_flow_and_every_other_action_keeps_its_own(self):
        self.assertNotIn("flow", START)
        for action in ("task.create", "task.update", "task.drop", "task.move", "project.doctor", "environment.run"):
            with self.subTest(action):
                flow, why = bindings.resolve(bindings.Bindings(), action, "x", CATALOG.actions[action])
                self.assertEqual((flow, why), (CATALOG.actions[action]["flow"], ""))

    def test_an_unbound_kind_gets_no_flow_and_a_reason_that_says_how_to_bind_one(self):
        for value in ("product", "", "not-in-tasks-toml"):
            with self.subTest(value):
                flow, why = bindings.resolve(bindings.Bindings(), "task.start", value, START)
                self.assertEqual(flow, "")
                self.assertIn("no flow is bound", why)
                self.assertIn("actions.toml", why)

    def test_one_unbound_kind_among_bound_ones_is_still_refused(self):
        b = bindings.Bindings(by_action={"task.start": {"quality": "quality-fix"}})
        self.assertEqual(bindings.resolve(b, "task.start", "quality", START)[0], "quality-fix")
        self.assertEqual(bindings.resolve(b, "task.start", "product", START)[0], "")

    def test_a_project_that_binds_every_kind_is_never_refused(self):
        b = bindings.parse('[task.start]\n"*" = "decide"\n', "actions.toml")
        for kind in ("feature", "product", "upkeep", ""):
            self.assertEqual(bindings.resolve(b, "task.start", kind, START), ("decide", ""))

    def test_bindings_flow_is_unchanged_it_still_takes_its_default(self):
        self.assertEqual(bindings.Bindings().flow("task.drop", "x", "task-apply"), "task-apply")


class Flows(unittest.TestCase):
    def test_each_department_flow_names_its_department_and_takes_a_task(self):
        for dept, flow in START["by_department"].items():
            with self.subTest(flow):
                self.assertEqual(FLOWS[flow]["department"], dept)
                self.assertTrue(bindings.targets.takes(FLOWS[flow], "task", ""))

    def test_quality_fix_never_settles_a_task_so_only_the_merged_pr_closes_it(self):
        blocks = [s["block"] for s in FLOWS["quality-fix"]["steps"]]
        self.assertNotIn("factory:task-settle", blocks)
        self.assertIn("factory:task-name-in-pr", blocks)

    def test_decide_settles_each_answer_and_a_timeout(self):
        steps = {s["id"]: s for s in FLOWS["decide"]["steps"]}
        self.assertEqual(set(steps["decide"]["exits"]), {"approved", "changes", "rejected", "timeout"})
        self.assertEqual(set(steps["decide"]["exits"].values()), {"settle"})

    def test_a_flow_that_was_renamed_says_what_it_is_now(self):
        self.assertEqual(bindings.RENAMED["review"], "decide")
        self.assertNotIn("review", FLOWS)


if __name__ == "__main__":
    unittest.main()
