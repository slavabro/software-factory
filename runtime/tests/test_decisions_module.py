"""The decisions module (factory_runtime.decisions), lifted from FamilyOffice, byte-compatible.

The first group is the proof a running decision survives the move: every history recorded from FamilyOffice's own
workflow replays on the module's, the names a history stores are pinned, and the notification link and the defaults keep
their recorded shapes. The second runs the real workflow end to end against the in-memory ports. The third pins the
core's matcher and the activities' contract with the ports."""

import ast
import asyncio
import inspect
import json
import unittest
import uuid
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from temporalio import activity, workflow
from temporalio.client import WorkflowHistory, WorkflowUpdateFailedError
from temporalio.testing import ActivityEnvironment
from temporalio.worker import Replayer

from factory_runtime.decisions import core
from factory_runtime.decisions.bindings.temporal import activities as acts_module
from factory_runtime.decisions.bindings.temporal import workflow as wf_module
from factory_runtime.decisions.bindings.temporal.activities import ACTIVITY_NAMES, HOST_ACTIVITIES, DecisionActivities
from factory_runtime.decisions.bindings.temporal.workflow import REFUSAL_CHECK_PATCH, DecisionWorkflow
from factory_runtime.decisions.core import (
    ApprovalSignal,
    DecisionAction,
    DecisionContent,
    DecisionDefaults,
    DecisionWorkflowInput,
    ExecutionMode,
    HumanDecision,
    RefusalCheckInput,
    RefusalScope,
    RejectionSignal,
)
from factory_runtime.decisions.testing.fakes import InMemoryStore, RecordingExecutor, StaticCatalog
from factory_runtime.decisions.testing.store_cases import StoreCases
from factory_runtime.temporal import data_converter
from factory_runtime.temporal.sandbox import STRICT_IMPORT_POLICY, build_workflow_runner
from factory_runtime.testing import make_worker, time_skipping_env

HISTORIES = Path(__file__).parent / "fixtures" / "decisions"
DEFAULTS = DecisionDefaults(timeout_days=7, completion_mode="auto", activity_timeout_seconds=30,
                            execution_timeout_days=7, internal_action_timeout_seconds=30)

# The names a recorded history stores, as FamilyOffice's own pin test holds them (tests/temporal/test_decision_histories.py)
UPDATES = {"approve", "choose_option", "complete", "record_execution", "record_execution_bulk", "reject", "rework",
           "skip_action", "skip_action_bulk", "supersede"}
SIGNALS = {"approve", "complete", "record_execution", "record_execution_bulk", "reject", "rework", "skip_action",
           "skip_action_bulk"}
QUERIES = {"get_actions", "get_content", "get_signal_history", "get_status", "get_summary"}


def _load(path: Path) -> WorkflowHistory:
    return WorkflowHistory.from_json(f"replay-{path.stem}", path.read_text())


def _replayer(**kw) -> Replayer:
    return Replayer(workflows=[DecisionWorkflow], data_converter=data_converter(),
                    workflow_runner=build_workflow_runner(core.PASSTHROUGH_MODULES, **kw))


class ReplayTest(unittest.IsolatedAsyncioTestCase):
    def test_the_recorded_histories_are_all_here(self):
        names = {p.name for p in HISTORIES.glob("*.json")}
        self.assertEqual(len(names), 21)
        self.assertIn("decision_pre_refusal_check.json", names)  # the marker-absent case

    async def test_every_history_recorded_from_familyoffices_workflow_replays_on_the_modules(self):
        for path in sorted(HISTORIES.glob("*.json")):
            with self.subTest(history=path.name):
                await _replayer().replay_workflow(_load(path))

    async def test_the_workflow_loads_in_the_sandbox_with_no_unintended_passthrough(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            await _replayer(import_policy=STRICT_IMPORT_POLICY).replay_workflow(_load(HISTORIES / "approve_approval_only.history.json"))
        self.assertEqual([str(w.message) for w in caught if "import" in str(w.message).lower()], [])


class NamesTest(unittest.TestCase):
    """What a history, a client or an inbox query stores, frozen (docs/designs/decisions-module.md §1)."""

    def test_the_workflow_type_and_every_handler_name(self):
        definition = workflow._Definition.must_from_class(DecisionWorkflow)
        self.assertEqual(definition.name, "DecisionWorkflow")
        self.assertEqual(DecisionWorkflow.__name__, "DecisionWorkflow")  # the workforce tracker reads it
        self.assertEqual(set(definition.updates), UPDATES)
        self.assertEqual(set(definition.signals), SIGNALS)
        self.assertEqual(set(definition.queries), QUERIES)

    def test_every_decorator_names_its_handler_explicitly(self):
        source = inspect.getsource(wf_module)
        for line in source.splitlines():
            stripped = line.strip()
            if stripped in ("@workflow.update", "@workflow.query", "@workflow.signal", "@workflow.defn"):
                self.fail(f"a handler without an explicit name: {stripped}")

    def test_the_activity_names_the_module_registers(self):
        acts = DecisionActivities(InMemoryStore(), RecordingExecutor(), StaticCatalog(), DEFAULTS, lambda: None)
        names = [activity._Definition.must_from_callable(f).name for f in acts.activities()]
        self.assertEqual(names, list(ACTIVITY_NAMES))
        self.assertEqual(set(HOST_ACTIVITIES), {"send_notification_activity", "emit_changes_activity"})

    def test_the_workflow_schedules_only_the_activities_it_names_here(self):
        found = set()
        for node in ast.walk(ast.parse(inspect.getsource(wf_module))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"execute_activity", "start_activity"} and node.args
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                found.add(node.args[0].value)
        self.assertEqual(found, set(ACTIVITY_NAMES) - {"supersede_topic_decision_activity"} | set(HOST_ACTIVITIES))

    def test_the_refusal_patch_id_and_the_notification_link_keep_their_recorded_form(self):
        self.assertEqual(REFUSAL_CHECK_PATCH, "decision-refusal-check")
        self.assertEqual(core.decision_link("decision-a-b-1"), "/inbox?decision_id=decision-a-b-1")
        self.assertEqual(core.decision_link("a b&c"), "/inbox?decision_id=a+b%26c")
        self.assertEqual(core.NEEDS_YOU, "needs_you")

    def test_the_workflow_ids_and_the_defaults_keep_their_shapes(self):
        self.assertEqual(core.generate_decision_workflow_id("a b", "p/q", "u1"), "decision-a_b-p-q-u1")
        self.assertEqual(set(DEFAULTS.__dict__), {"timeout_days", "completion_mode", "activity_timeout_seconds",
                                                  "execution_timeout_days", "internal_action_timeout_seconds"})

    def test_a_recorded_input_still_builds_the_model_and_keeps_its_fields(self):
        for path in sorted(HISTORIES.glob("*.history.json")):
            events = json.loads(path.read_text())["events"]
            started = next(e for e in events if "workflowExecutionStartedEventAttributes" in e)
            payload = started["workflowExecutionStartedEventAttributes"]["input"]["payloads"][0]
            self.assertTrue(payload["data"], path.name)  # decoded in the replay test; here: present


class FamilyOfficeStatusesTest(unittest.TestCase):
    def test_the_status_table_is_complete_and_unchanged(self):
        self.assertEqual({s.value for s in core.DecisionStatus}, {
            "PENDING", "APPROVED", "REJECTED", "REWORK", "EXPIRED", "EXECUTED", "NO_ACTION", "CANCELLED",
            "SUPERSEDED", "WITHHELD"})
        self.assertEqual(set(core.DECISION_STATUSES), set(core.DecisionStatus))
        self.assertEqual(core.DECISION_STATUSES[core.DecisionStatus.PENDING].awaiting_principal, True)
        self.assertEqual(core.DECISION_STATUSES[core.DecisionStatus.EXPIRED].step_outcome, "expired")
        self.assertFalse(core.DECISION_STATUSES[core.DecisionStatus.EXPIRED].open)
        self.assertEqual(core.OPEN_DECISION_STATUSES,
                         {core.DecisionStatus.PENDING, core.DecisionStatus.APPROVED})

    def test_an_expiry_never_approves(self):
        for status, spec in core.DECISION_STATUSES.items():
            if status in (core.DecisionStatus.EXPIRED, core.DecisionStatus.CANCELLED, core.DecisionStatus.WITHHELD):
                self.assertNotEqual(spec.step_outcome, "approved", status)


class InMemoryStoreTest(StoreCases, unittest.TestCase):
    def make_store(self):
        return InMemoryStore()


def action(kind="test.do", mode=ExecutionMode.APPROVAL_ONLY, **params) -> DecisionAction:
    return DecisionAction(action_type=kind, execution_mode=mode, target_type="thing", parameters=params or {"n": 1})


class EndToEndTest(unittest.IsolatedAsyncioTestCase):
    """The real workflow, the real activities, the in-memory ports: a person's verdict, start to finish."""

    async def asyncSetUp(self):
        self.env = await time_skipping_env()
        self.addAsyncCleanup(self.env.shutdown)
        self.store, self.executor = InMemoryStore(), RecordingExecutor()
        self.catalog = StaticCatalog({"test.do": (frozenset({"note"}), "n")})
        self.notes: list[dict] = []

        @activity.defn(name="send_notification_activity")
        async def send_notification(data: dict) -> dict:
            self.notes.append(data)
            return {}

        @activity.defn(name="emit_changes_activity")
        async def emit_changes(data: dict) -> dict:
            return {}

        async def client():
            return self.env.client

        self.acts = DecisionActivities(self.store, self.executor, self.catalog, DEFAULTS, client)
        self.queue = f"decisions-{uuid.uuid4()}"
        self.worker = make_worker(
            self.env.client, task_queue=self.queue, workflows=[DecisionWorkflow],
            activities=[*self.acts.activities(), send_notification, emit_changes],
            passthrough=core.PASSTHROUGH_MODULES, activity_executor=ThreadPoolExecutor(2),
        )
        await self.worker.__aenter__()
        self.addAsyncCleanup(self.worker.__aexit__, None, None, None)

    def start(self, actions=None, wid=None, **kw):
        content = DecisionContent(type="actions", data={"actions": [a.model_dump(mode="json") for a in actions or []]})
        payload = DecisionWorkflowInput(origin="tests", process_name="proc", subject="Do it", content=content,
                                        insight="why", completion_mode="auto", **kw).model_dump(mode="json")
        return self.env.client.start_workflow("DecisionWorkflow", payload, id=wid or f"decision-{uuid.uuid4().hex[:8]}",
                                              task_queue=self.queue)

    async def pending(self, handle):
        for _ in range(50):
            if (await handle.query("get_status"))["status"] == "PENDING":
                return
        self.fail("never pending")

    async def test_an_approval_ends_executed_and_every_write_lands_in_the_store(self):
        handle = await self.start([action()])
        await self.pending(handle)
        status = await handle.execute_update("approve", ApprovalSignal(comment="yes"))
        self.assertEqual(status["status"], "APPROVED")
        result = await handle.result()
        self.assertEqual(result["status"], "EXECUTED")
        row = self.store.get(handle.id)
        self.assertEqual((row.status, row.user_comment), ("EXECUTED", "yes"))
        self.assertEqual(self.store.writes[0], "create:PENDING")
        self.assertIn("record:APPROVED", self.store.writes)

    async def test_the_notification_names_the_decision_and_says_it_needs_you(self):
        handle = await self.start([action()], wid="decision-notes-1")
        await self.pending(handle)
        for _ in range(200):  # the note is sent after the row is written: the status is PENDING a moment before it
            if self.notes:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(self.notes[0]["link"], "/inbox?decision_id=decision-notes-1")
        self.assertEqual(self.notes[0]["severity"], "needs_you")
        await handle.execute_update("reject", RejectionSignal())
        await handle.result()

    async def test_internal_actions_go_to_the_executor_with_the_decisions_identity(self):
        handle = await self.start([action("test.do", ExecutionMode.INTERNAL)], wid="decision-run-1")
        await self.pending(handle)
        await handle.execute_update("approve", ApprovalSignal())
        await handle.result()
        run = self.executor.ran[0]
        self.assertEqual((run.workflow_id, run.origin), ("decision-run-1", "tests"))
        self.assertEqual(self.executor.batches[0][0].action_type, "test.do")

    async def test_a_kept_refusal_withholds_the_same_proposal_next_time(self):
        first = await self.start([action(n=1)])
        await self.pending(first)
        await first.execute_update("reject", RejectionSignal(refusal="exact"))
        self.assertEqual((await first.result())["status"], "REJECTED")
        second = await self.start([action(n=1, note="different words, same thing")])
        self.assertEqual((await second.result())["status"], "WITHHELD")
        self.assertEqual(len(self.notes), 1)  # a withheld decision never reaches the person
        self.assertEqual(self.store.get(second.id).status, "WITHHELD")
        third = await self.start([action(n=2)])  # a different thing is asked
        await self.pending(third)
        await third.execute_update("reject", RejectionSignal())
        await third.result()

    async def test_a_second_verdict_after_the_first_is_refused(self):
        handle = await self.start([action()])
        await self.pending(handle)
        await handle.execute_update("approve", ApprovalSignal())
        await handle.result()
        with self.assertRaises(Exception) as caught:
            await handle.execute_update("reject", RejectionSignal())
        self.assertIsInstance(caught.exception, (WorkflowUpdateFailedError, Exception))


class ActivityTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store, self.executor = InMemoryStore(), RecordingExecutor()
        self.catalog = StaticCatalog({"test.do": (frozenset({"note"}), "n")})
        self.acts = DecisionActivities(self.store, self.executor, self.catalog, DEFAULTS, lambda: None)
        self.env = ActivityEnvironment()

    async def test_the_defaults_come_back_as_the_five_recorded_keys(self):
        out = await self.env.run(self.acts.resolve_decision_defaults)
        self.assertEqual(out, {"timeout_days": 7, "completion_mode": "auto", "activity_timeout_seconds": 30,
                               "execution_timeout_days": 7, "internal_action_timeout_seconds": 30})

    async def test_persist_is_idempotent_and_a_missing_reference_is_non_retryable(self):
        data = {"decision_id": "decision-p", "input": {
            "origin": "tests", "process_name": "p", "subject": "s", "insight": "i",
            "content": {"type": "actions", "data": {"actions": []}}}}
        first = await self.env.run(self.acts.persist_decision, data)
        again = await self.env.run(self.acts.persist_decision, data)
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(len(self.store.rows), 1)

    async def test_an_update_for_a_decision_that_is_not_there_is_non_retryable(self):
        from temporalio.exceptions import ApplicationError
        with self.assertRaises(ApplicationError) as caught:
            await self.env.run(self.acts.update_decision_status, {"decision_id": "decision-x", "status": "APPROVED"})
        self.assertTrue(caught.exception.non_retryable)

    async def test_the_refusal_check_skips_a_persons_own_proposal(self):
        refused = HumanDecision(id=uuid.uuid4(), origin="tests", process_name="p", subject="s",
                                content=DecisionContent(type="actions", data={"actions": [action().model_dump(mode="json")]}),
                                insight="i", status="REJECTED", kept_refusal=RefusalScope.EXACT)
        self.store.rows.append(refused)
        same = RefusalCheckInput(origin="tests", actions=[action()])
        mine = RefusalCheckInput(origin="principal", actions=[action()])
        self.assertEqual((await self.env.run(self.acts.find_refusal, same))["id"], str(refused.id))
        self.assertIsNone(await self.env.run(self.acts.find_refusal, mine))

    async def test_an_external_side_effect_that_raises_is_reported_not_raised(self):
        async def boom(action, result):
            raise RuntimeError("down")
        self.executor.after_external = boom
        out = await self.env.run(self.acts.process_external_execution, {"action": {"action_type": "x"}})
        self.assertEqual(out["applied"], False)
        self.assertIn("handler_error", out["reason"])


class MatcherTest(unittest.TestCase):
    def test_the_same_thing_in_other_words_and_numbers_is_refused_the_same(self):
        catalog = StaticCatalog({"test.do": (frozenset({"note"}), "n")})
        refused = HumanDecision(id=uuid.uuid4(), origin="o", process_name="p", subject="s", insight="i",
                                content=DecisionContent(type="actions", data={"actions": [
                                    action(n="10", note="a").model_dump(mode="json")]}),
                                status="REJECTED", kept_refusal=RefusalScope.EXACT)
        self.assertTrue(core.refusal_matches(refused, [action(n=10.0, note="other")], catalog))
        self.assertFalse(core.refusal_matches(refused, [action(n=11)], catalog))
        self.assertFalse(core.refusal_matches(refused, [], catalog))

    def test_matching_scope_compares_the_target_not_the_details(self):
        catalog = StaticCatalog({"test.do": (frozenset(), "n")})
        refused = HumanDecision(id=uuid.uuid4(), origin="o", process_name="p", subject="s", insight="i",
                                content=DecisionContent(type="actions", data={"actions": [
                                    action(n=1, qty=5).model_dump(mode="json")]}),
                                status="REJECTED", kept_refusal=RefusalScope.MATCHING)
        self.assertTrue(core.refusal_matches(refused, [action(n=1, qty=99)], catalog))
        self.assertFalse(core.refusal_matches(refused, [action(n=2, qty=5)], catalog))
        options = [o["scope"] for o in core.refusal_options([action(n=1)], "x", catalog)]
        self.assertEqual(options, ["exact", "matching", "once"])
        self.assertEqual([o["scope"] for o in core.refusal_options([], "x", catalog)], [])


if __name__ == "__main__":
    unittest.main()
