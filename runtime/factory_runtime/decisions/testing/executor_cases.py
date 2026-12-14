"""What every `ActionExecutor` must report, in the words a recorded history carries: the workflow reads these results and
stores them, so an adapter that words them differently changes what a decision records.

Subclass with `make_executor(known=...)`: an executor that knows exactly the action types in `known`, and whose action
`test.fail` raises when executed."""

import unittest
import uuid

from factory_runtime.decisions.core import DecisionAction, ExecutionMode, ExecutionRun


def action(kind: str) -> DecisionAction:
    return DecisionAction(action_type=kind, execution_mode=ExecutionMode.INTERNAL, target_type="t", parameters={})


class ExecutorCases:
    def make_executor(self, known: set[str]):  # pragma: no cover - supplied by the subclass
        raise NotImplementedError

    def execute(self, executor, actions):
        beats = []
        out = executor.run_internal(actions, ExecutionRun("decision-x", "origin", lambda *a, **k: beats.append(a)))
        return out, beats

    def test_a_batch_reports_how_many_it_processed_and_one_result_per_action(self):
        executor = self.make_executor({"test.ok"})
        out, beats = self.execute(executor, [action("test.ok"), action("test.ok")])
        self.assertEqual(out["processed"], 2)
        self.assertEqual([r["status"] for r in out["results"]], ["applied", "applied"])
        self.assertEqual(len(beats), 2)  # a heartbeat per action keeps a long batch alive

    def test_an_unknown_action_type_fails_that_action_with_the_recorded_words(self):
        out, _ = self.execute(self.make_executor({"test.ok"}), [action("test.nope"), action("test.ok")])
        self.assertEqual(out["results"][0]["status"], "failed")
        self.assertEqual(out["results"][0]["error"], "Unknown action type: test.nope")
        self.assertEqual(out["results"][1]["status"], "applied")  # one failure never stops the batch

    def test_a_failing_action_is_reported_not_raised(self):
        out, _ = self.execute(self.make_executor({"test.ok", "test.fail"}), [action("test.fail")])
        self.assertEqual(out["results"][0]["status"], "failed")
        self.assertIn("error", out["results"][0])

    def test_an_external_side_effect_for_an_unknown_type_says_so_in_the_recorded_words(self):
        import asyncio
        out = asyncio.run(self.make_executor({"test.ok"}).after_external({"action_type": "test.nope"}, {}))
        self.assertEqual(out, {"applied": False, "reason": "no_spec_for_test.nope"})

    def test_an_external_side_effect_that_applies_says_applied(self):
        import asyncio
        out = asyncio.run(self.make_executor({"test.ok"}).after_external({"action_type": "test.ok"}, {}))
        self.assertTrue(out["applied"])


_ = (unittest, uuid)
