"""The `decision` step (factory_runtime.decisions.bindings.temporal.step) inside a real process workflow: it starts the
decision as a child that is cancelled with its parent, replaces an open decision on the same topic, turns the child's
status into the step's outcome, and fails on a status it does not know."""

import asyncio
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Optional

from temporalio import activity, workflow
from temporalio.client import WorkflowFailureError

from factory_runtime.decisions import core
from factory_runtime.decisions.bindings.temporal.activities import DecisionActivities
from factory_runtime.decisions.bindings.temporal.step import DECISION_STATUS_ERROR, decision_step_type
from factory_runtime.decisions.bindings.temporal.workflow import DecisionWorkflow
from factory_runtime.decisions.core import ApprovalSignal, DecisionDefaults
from factory_runtime.decisions.testing.fakes import InMemoryStore, RecordingExecutor, StaticCatalog
from factory_runtime.process import BUILTIN_STEP_TYPES, ProcessWorkflowBase
from factory_runtime.process.steps import UNTIL_IT_ENDS
from factory_runtime.testing import make_worker, time_skipping_env


def origin_for(metadata: Dict[str, Any]) -> Optional[str]:
    return f"{metadata['owner']}_team" if metadata.get("owner") else None


@workflow.defn(name="DecisionProcess")
class DecisionProcess(ProcessWorkflowBase):
    step_types = {**BUILTIN_STEP_TYPES, "decision": decision_step_type(origin_for)}

    @workflow.run
    async def run(self, process_def: Dict[str, Any], input_data: Optional[Dict[str, Any]] = None,
                  metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return await self.run_linear(process_def, input_data, metadata)


@workflow.defn(name="DecisionWorkflow")
class UnknownStatusDecision:
    """Stands in for the decision workflow and ends in a status the step has never heard of."""

    @workflow.run
    async def run(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        return {"status": "TELEPORTED"}


DEFAULTS = DecisionDefaults(timeout_days=7, completion_mode="auto", activity_timeout_seconds=30,
                            execution_timeout_days=7, internal_action_timeout_seconds=30)


def process(**step) -> Dict[str, Any]:
    base = {"id": "ask", "type": "decision", "subject": "Do it", "process_name": "proc", "insight": "why",
            "content_type": "actions", "content_data": {"actions": []}}
    return {"metadata": {"owner": "ops"}, "steps": [{**base, **step}]}


class StepTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = await time_skipping_env()
        self.addAsyncCleanup(self.env.shutdown)
        self.store, self.defaults_calls, self.notes = InMemoryStore(), 0, []

        @activity.defn(name="resolve_process_defaults_activity")
        async def process_defaults() -> dict:
            self.defaults_calls += 1
            return {"decision_origin": "default-origin", "decision_process_name": "default-proc",
                    "decision_insight": "default insight", "decision_content_type": "actions"}

        @activity.defn(name="send_notification_activity")
        async def notify(data: dict) -> dict:
            self.notes.append(data)
            return {}

        @activity.defn(name="emit_changes_activity")
        async def emit(data: dict) -> dict:
            return {}

        async def client():
            return self.env.client

        acts = DecisionActivities(self.store, RecordingExecutor(), StaticCatalog(), DEFAULTS, client)
        self.queue = f"step-{uuid.uuid4()}"
        worker = make_worker(self.env.client, task_queue=self.queue, workflows=[DecisionProcess, DecisionWorkflow],
                             activities=[*acts.activities(), process_defaults, notify, emit],
                             passthrough=core.PASSTHROUGH_MODULES, activity_executor=ThreadPoolExecutor(2))
        await worker.__aenter__()
        self.addAsyncCleanup(worker.__aexit__, None, None, None)

    async def run_process(self, definition):
        return await self.env.client.start_workflow("DecisionProcess", definition, id=f"proc-{uuid.uuid4().hex[:8]}",
                                                    task_queue=self.queue)

    async def decision_of(self, topic=None, notified=None):
        """The newest pending decision, once its row is written and its notification sent: a cancel that lands while
        one of its activities is being scheduled wedges the run (docs/designs/decisions-module.md, known issue)."""
        want = notified if notified is not None else len(self.store.rows) + 1 if topic is None else None
        for _ in range(500):
            rows = [r for r in self.store.rows if topic is None or r.topic_key == topic]
            if rows and rows[-1].status == "PENDING" and len(self.notes) >= (want or len(rows)):
                return rows[-1]
            await asyncio.sleep(0.01)
        self.fail("no pending decision")

    async def test_the_child_is_a_decision_named_for_its_origin_and_an_approval_is_the_steps_outcome(self):
        parent = await self.run_process(process())
        row = await self.decision_of()
        self.assertTrue(row.workflow_id.startswith("decision-ops_team-proc-"), row.workflow_id)  # origin_for(metadata)
        await self.env.client.get_workflow_handle(row.workflow_id).execute_update("approve", ApprovalSignal())
        result = await parent.result()
        self.assertEqual(result["ask"]["outcome"], "approved")
        self.assertEqual(result["ask"]["decision_id"], row.workflow_id)
        self.assertEqual(self.defaults_calls, 0)  # the step named everything: no defaults fetched

    async def test_what_a_step_leaves_out_comes_from_the_defaults_fetched_once(self):
        definition = process(process_name=None, insight=None)
        definition["steps"][0].pop("process_name"); definition["steps"][0].pop("insight")
        definition["metadata"] = {}
        parent = await self.run_process(definition)
        row = await self.decision_of()
        self.assertEqual((row.origin, row.process_name, row.insight), ("default-origin", "default-proc", "default insight"))
        self.assertEqual(self.defaults_calls, 1)
        await parent.cancel()

    async def test_cancelling_the_process_cancels_the_pending_decision(self):
        parent = await self.run_process(process())
        row = await self.decision_of()
        await parent.cancel()
        with self.assertRaises(WorkflowFailureError):
            await asyncio.wait_for(parent.result(), 30)
        for _ in range(500):
            if self.store.get(row.workflow_id).status == "CANCELLED":
                break
            await asyncio.sleep(0.01)
        self.assertEqual(self.store.get(row.workflow_id).status, "CANCELLED")  # REQUEST_CANCEL, not terminate

    async def test_a_newer_proposal_on_a_topic_replaces_the_open_one(self):
        first = await self.run_process(process(topic_key="plan"))
        old = await self.decision_of("plan")
        second = await self.run_process(process(topic_key="plan"))
        for _ in range(500):
            if self.store.get(old.workflow_id).status == "SUPERSEDED":
                break
            await asyncio.sleep(0.01)
        self.assertEqual(self.store.get(old.workflow_id).status, "SUPERSEDED")
        self.assertEqual((await first.result())["ask"]["outcome"], "superseded")
        await second.cancel()

    async def test_the_steps_own_activities_run_until_they_end(self):
        """The defaults and the supersede name no time of their own: the worker's liveness bound notices one lost."""
        definition = process(topic_key="plan", process_name=None, insight=None)
        definition["steps"][0].pop("process_name"); definition["steps"][0].pop("insight")
        definition["metadata"] = {}
        parent = await self.run_process(definition)
        await self.decision_of("plan")
        given = {a.activity_type.name: a.start_to_close_timeout.ToTimedelta()
                 for e in (await parent.fetch_history()).events
                 if e.HasField("activity_task_scheduled_event_attributes")
                 for a in (e.activity_task_scheduled_event_attributes,)}
        self.assertEqual(given, {"resolve_process_defaults_activity": UNTIL_IT_ENDS,
                                 "supersede_topic_decision_activity": UNTIL_IT_ENDS})
        await parent.cancel()

    async def test_a_step_without_a_topic_never_looks_for_one_to_replace(self):
        parent = await self.run_process(process())
        await self.decision_of()
        names = [e.activity_task_scheduled_event_attributes.activity_type.name
                 for e in (await parent.fetch_history()).events if e.HasField("activity_task_scheduled_event_attributes")]
        self.assertNotIn("supersede_topic_decision_activity", names)
        await parent.cancel()


class UnknownStatusTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_status_the_step_does_not_know_fails_it_with_a_non_retryable_error(self):
        env = await time_skipping_env()
        self.addAsyncCleanup(env.shutdown)
        queue = f"step-{uuid.uuid4()}"
        worker = make_worker(env.client, task_queue=queue, workflows=[DecisionProcess, UnknownStatusDecision],
                             passthrough=core.PASSTHROUGH_MODULES)
        await worker.__aenter__()
        self.addAsyncCleanup(worker.__aexit__, None, None, None)
        with self.assertRaises(WorkflowFailureError) as caught:
            await env.client.execute_workflow("DecisionProcess", process(), id=f"proc-{uuid.uuid4().hex[:8]}",
                                              task_queue=queue)
        chain, cause = [], caught.exception
        while cause is not None:
            chain.append(f"{type(cause).__name__}:{getattr(cause, 'type', '')}:{cause}")
            cause = cause.__cause__
        self.assertTrue(any(DECISION_STATUS_ERROR in c for c in chain), chain)


if __name__ == "__main__":
    unittest.main()
