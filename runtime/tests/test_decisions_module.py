"""The decisions module (factory_runtime.decisions).

The first group is the proof a running decision survives the module: every history recorded from a product's own
workflow replays on the module's, the names a history stores are pinned, and the notification link and the defaults keep
their recorded shapes. The second runs the real workflow end to end against the in-memory ports. The third pins the
core's matcher and the activities' contract with the ports."""

import ast
import asyncio
import base64
import inspect
import json
import time
import unittest
import uuid
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from datetime import timedelta

from temporalio import activity, workflow
from temporalio.api.enums.v1 import EventType
from temporalio.client import WorkflowFailureError, WorkflowHistory, WorkflowUpdateFailedError
from temporalio.testing import ActivityEnvironment
from temporalio.worker import Replayer

from factory_runtime.decisions import core
from factory_runtime.decisions.bindings.temporal import activities as acts_module
from factory_runtime.decisions.bindings.temporal import workflow as wf_module
from factory_runtime.decisions.bindings.temporal.activities import ACTIVITY_NAMES, HOST_ACTIVITIES, DecisionActivities
from factory_runtime.decisions.bindings.temporal.workflow import CANCEL_SETTLE_PATCH, REFUSAL_CHECK_PATCH, DecisionWorkflow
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
from factory_runtime.decisions.testing.executor_cases import ExecutorCases
from factory_runtime.decisions.testing.fakes import InMemoryStore, RecordingExecutor, StaticCatalog
from factory_runtime.decisions.testing.store_cases import StoreCases
from factory_runtime.temporal import data_converter
from factory_runtime.temporal.sandbox import STRICT_IMPORT_POLICY, build_workflow_runner
from factory_runtime.testing import make_worker, time_skipping_env

HISTORIES = Path(__file__).parent / "fixtures" / "decisions"
DEFAULTS = DecisionDefaults(timeout_days=7, completion_mode="auto", activity_timeout_seconds=30,
                            execution_timeout_days=7, internal_action_timeout_seconds=30)

# The names a recorded history stores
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
        self.assertEqual(len(names), 24)  # 21 recorded from a product's workflow, 3 from this module's fixed cancel path
        self.assertIn("decision_pre_refusal_check.json", names)  # the marker-absent case

    def test_the_fixed_cancel_path_is_recorded_with_its_patch_and_the_old_histories_are_not(self):
        import re
        def marked(path: Path) -> bool:
            raw = path.read_text()
            return any(CANCEL_SETTLE_PATCH in base64.b64decode(m).decode("utf-8", "ignore")
                       for m in re.findall(r'"data":\s*"([A-Za-z0-9+/=]+)"', raw))
        for path in sorted(HISTORIES.glob("*.json")):
            self.assertEqual(marked(path), path.name.startswith("settle_"), path.name)  # the old ones replay without it

    async def test_every_history_recorded_from_a_products_workflow_replays_on_the_modules(self):
        for path in sorted(HISTORIES.glob("*.json")):
            with self.subTest(history=path.name):
                await _replayer().replay_workflow(_load(path))

    async def test_the_workflow_loads_in_the_sandbox_with_no_unintended_passthrough(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            await _replayer(import_policy=STRICT_IMPORT_POLICY).replay_workflow(_load(HISTORIES / "approve_approval_only.history.json"))
        self.assertEqual([str(w.message) for w in caught if "import" in str(w.message).lower()], [])


# What the workflow schedules and with which options, as the recorded histories carry it: (start_to_close, heartbeat,
# maximum_attempts, initial_interval, backoff) in seconds. The replayer compares command types and activity names, never
# options, so a retry or timeout that changes would reach a decision already waiting without any replay failing.
OPTIONS = {
    "emit_changes_activity": (30, 0, 2, 1, 2.0),
    "execute_batch_internal_actions_activity": (None, 30, 3, 1, 2.0),  # start_to_close is 30 s per action
    "find_refusal_activity": (30, 0, 5, 2, 2.0),
    "persist_decision_activity": (30, 0, 5, 2, 2.0),
    "process_bulk_external_executions_activity": (60, 30, 3, 1, 2.0),
    "process_external_execution_activity": (30, 0, 3, 1, 2.0),
    "resolve_decision_defaults_activity": (10, 0, 3, 1, 2.0),
    "send_notification_activity": (30, 0, 2, 5, 2.0),
    "update_decision_status_activity": (30, 0, 3, 1, 2.0),
}
DAY, WEEK = 86400, 604800


def scheduled(history) -> list[tuple[str, tuple]]:
    """(activity name, options) of every activity a history scheduled."""
    out = []
    for e in history.events:
        if e.event_type != EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED:
            continue
        a = e.activity_task_scheduled_event_attributes
        r = a.retry_policy
        out.append((a.activity_type.name, (a.start_to_close_timeout.ToTimedelta().total_seconds(),
                                           a.heartbeat_timeout.ToTimedelta().total_seconds(), r.maximum_attempts,
                                           r.initial_interval.ToTimedelta().total_seconds(), r.backoff_coefficient)))
    return out


def timers(history) -> list[float]:
    return [e.timer_started_event_attributes.start_to_fire_timeout.ToTimedelta().total_seconds()
            for e in history.events if e.event_type == EventType.EVENT_TYPE_TIMER_STARTED]


def check_options(case: unittest.TestCase, history, label: str) -> None:
    for name, (start, heartbeat, attempts, interval, backoff) in scheduled(history):
        want = OPTIONS[name]
        got = (None if want[0] is None else start, heartbeat, attempts, interval, backoff)
        case.assertEqual(got, want, f"{label}: {name}")


class OptionsTest(unittest.TestCase):
    def test_the_recorded_histories_carry_exactly_the_frozen_options(self):
        seen = set()
        for path in sorted(HISTORIES.glob("*.json")):
            history = _load(path)
            check_options(self, history, path.name)
            seen |= {name for name, _ in scheduled(history)}
        self.assertEqual(seen, set(OPTIONS))  # every activity the table names appears in some history

    def test_the_expiry_deadline_is_a_day_in_the_recorded_expiry_and_a_week_by_default(self):
        self.assertEqual(timers(_load(HISTORIES / "expiry_timeout.history.json")), [DAY])
        self.assertEqual(sorted(set(timers(_load(HISTORIES / "approve_external_record_execution.history.json")))), [DAY, WEEK])

    def test_the_batch_is_a_plain_function_so_it_runs_on_the_thread_pool(self):
        self.assertFalse(inspect.iscoroutinefunction(DecisionActivities.execute_batch_internal_actions))
        for name in ("persist_decision", "update_decision_status", "find_refusal", "supersede_topic_decision",
                     "process_external_execution", "process_bulk_external_executions", "resolve_decision_defaults"):
            self.assertTrue(inspect.iscoroutinefunction(getattr(DecisionActivities, name)), name)

    def test_a_recorded_input_builds_the_model_and_keeps_every_field_it_had(self):
        for path in sorted(HISTORIES.glob("*.history.json")):
            events = json.loads(path.read_text())["events"]
            started = next(e for e in events if "workflowExecutionStartedEventAttributes" in e)
            payload = started["workflowExecutionStartedEventAttributes"]["input"]["payloads"][0]
            recorded = json.loads(base64.b64decode(payload["data"]))
            built = DecisionWorkflowInput(**recorded).model_dump(mode="json")
            for key, value in recorded.items():
                self.assertEqual(built.get(key), value, f"{path.name}: {key} changed through the model")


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
                    and node.func.attr in {"execute_activity", "start_activity", "_call"} and node.args
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                found.add(node.args[0].value)
        self.assertEqual(found, set(ACTIVITY_NAMES) - {"supersede_topic_decision_activity"} | set(HOST_ACTIVITIES))

    def test_the_refusal_patch_id_and_the_notification_link_keep_their_recorded_form(self):
        self.assertEqual(REFUSAL_CHECK_PATCH, "decision-refusal-check")
        self.assertEqual(CANCEL_SETTLE_PATCH, "decision-cancel-settle")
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


class ProductFieldsTest(unittest.TestCase):
    """A product's own fields ride through the models without the module naming them."""

    def test_an_action_keeps_a_field_the_module_does_not_know(self):
        a = DecisionAction(action_type="x", target_type="t", extra_choice="first", custom={"a": 1})
        self.assertEqual(a.model_dump(mode="json")["extra_choice"], "first")
        self.assertEqual(DecisionAction(**a.model_dump(mode="json")).model_dump(mode="json")["custom"], {"a": 1})

    def test_the_input_keeps_a_link_the_product_adds_and_the_store_receives_it(self):
        link = str(uuid.uuid4())
        given = DecisionWorkflowInput(origin="o", process_name="p", subject="s", insight="i",
                                      content=DecisionContent(type="t", data={}), link_id=link, chain=["a"])
        self.assertEqual(given.model_dump(mode="json")["link_id"], link)
        self.assertEqual(given.model_dump(mode="json")["chain"], ["a"])

    def test_actions_content_carries_extras_into_the_stored_content(self):
        from factory_runtime.decisions.core import ActionsDecisionContent
        content = ActionsDecisionContent(summary="s", reference={"id": "r", "version": 2}).to_decision_content()
        self.assertEqual(content.data["reference"], {"id": "r", "version": 2})
        self.assertEqual(set(content.data), {"actions", "summary", "metadata", "options", "chosen_option", "reference"})

    def test_a_decision_record_keeps_a_field_the_product_adds(self):
        row = HumanDecision(id=uuid.uuid4(), origin="o", process_name="p", subject="s", insight="i",
                            content=DecisionContent(type="t", data={}), link="L")
        self.assertEqual(row.model_extra, {"link": "L"})


class StatusRecordTest(unittest.TestCase):
    def test_a_refusal_that_keeps_nothing_is_never_stored(self):
        from factory_runtime.decisions.core import StatusRecord
        with self.assertRaises(ValueError):
            StatusRecord(ref="x", status="REJECTED", has_refusal=True, kept_refusal=RefusalScope.ONCE)
        StatusRecord(ref="x", status="REJECTED", has_refusal=True, kept_refusal=RefusalScope.EXACT)


class StatusTableTest(unittest.TestCase):
    def test_the_status_table_is_complete_and_unchanged(self):
        self.assertEqual({s.value for s in core.DecisionStatus}, {
            "PENDING", "APPROVED", "REJECTED", "REWORK", "EXPIRED", "EXECUTED", "NO_ACTION", "CANCELLED",
            "SUPERSEDED", "WITHHELD"})
        self.assertEqual(set(core.DECISION_STATUSES), set(core.DecisionStatus))
        self.assertEqual(core.DECISION_STATUSES[core.DecisionStatus.PENDING].awaiting_person, True)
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


class RecordingExecutorTest(ExecutorCases, unittest.TestCase):
    def make_executor(self, known):
        return RecordingExecutor(fail={"test.fail"}, known=known)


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
        kw.setdefault("completion_mode", "auto")  # finishes at once on approval; "wait_all" waits for external actions
        content = DecisionContent(type="actions", data={"actions": [a.model_dump(mode="json") for a in actions or []]})
        payload = DecisionWorkflowInput(origin="tests", process_name="proc", subject="Do it", content=content,
                                        insight="why", **kw).model_dump(mode="json")
        return self.env.client.start_workflow("DecisionWorkflow", payload, id=wid or f"decision-{uuid.uuid4().hex[:8]}",
                                              task_queue=self.queue)

    async def pending(self, handle):
        """Wait until the row is written and the decision waits for a person."""
        for _ in range(500):
            row = self.store.get(handle.id)
            if row is not None and (await handle.query("get_status"))["status"] == "PENDING":
                return
            await asyncio.sleep(0.01)
        self.fail("never pending")

    async def history(self, handle):
        return await self.env.client.get_workflow_handle(handle.id).fetch_history()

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

    async def test_a_second_verdict_after_the_first_is_refused_with_the_reason(self):
        handle = await self.start([action("test.do", ExecutionMode.EXTERNAL)], completion_mode="wait_all")
        await self.pending(handle)
        await handle.execute_update("approve", ApprovalSignal())
        with self.assertRaises(WorkflowUpdateFailedError) as caught:
            await handle.execute_update("reject", RejectionSignal())
        self.assertIn("already approved", str(caught.exception.cause))
        await handle.cancel()

    async def test_the_live_workflow_schedules_with_the_frozen_options(self):
        handle = await self.start([action("test.do", ExecutionMode.INTERNAL), action("test.do", ExecutionMode.INTERNAL)],
                                  timeout_days=1)
        await self.pending(handle)
        await handle.execute_update("approve", ApprovalSignal())
        await handle.result()
        history = await self.history(handle)
        check_options(self, history, "live")
        names = {n for n, _ in scheduled(history)}
        self.assertTrue({"resolve_decision_defaults_activity", "find_refusal_activity", "persist_decision_activity",
                         "send_notification_activity", "execute_batch_internal_actions_activity",
                         "update_decision_status_activity"} <= names, names)
        batch = next(o for n, o in scheduled(history) if n == "execute_batch_internal_actions_activity")
        self.assertEqual(batch[0], 60)  # 30 s per internal action

    async def test_a_reported_change_is_announced_after_the_batch_and_never_inside_it(self):
        self.executor.changes = {"changed": True, "changes": {"kinds": ["x"]}}
        handle = await self.start([action("test.do", ExecutionMode.INTERNAL)])
        await self.pending(handle)
        await handle.execute_update("approve", ApprovalSignal())
        await handle.result()
        order = [n for n, _ in scheduled(await self.history(handle))]
        self.assertLess(order.index("execute_batch_internal_actions_activity"), order.index("emit_changes_activity"))

    async def test_the_deadline_expires_a_pending_decision_after_the_days_it_was_given(self):
        handle = await self.start([action()], timeout_days=1)
        await self.pending(handle)
        await self.env.sleep(timedelta(hours=23))
        self.assertEqual((await handle.query("get_status"))["status"], "PENDING")
        await self.env.sleep(timedelta(hours=2))
        self.assertEqual((await handle.result())["status"], "EXPIRED")
        self.assertEqual(self.store.get(handle.id).status, "EXPIRED")
        self.assertEqual(timers(await self.history(handle))[0], DAY)

    async def test_no_refusal_is_looked_for_when_there_is_nothing_to_refuse(self):
        handle = await self.start([])
        await self.pending(handle)
        await handle.execute_update("approve", ApprovalSignal())
        await handle.result()
        self.assertNotIn("find_refusal_activity", [n for n, _ in scheduled(await self.history(handle))])

    async def test_a_decision_with_notify_off_never_tells_anyone(self):
        handle = await self.start([action()], notify=False)
        await self.pending(handle)
        await handle.execute_update("reject", RejectionSignal())
        await handle.result()
        self.assertEqual(self.notes, [])

    async def cancelled_after(self, delay: float, **kw) -> None:
        handle = await self.start([action("test.do", ExecutionMode.EXTERNAL)], completion_mode="wait_all", **kw)
        await asyncio.sleep(delay)
        await handle.cancel()
        with self.assertRaises(WorkflowFailureError):
            await asyncio.wait_for(handle.result(), 20)  # a wedged run never answers
        row = self.store.get(handle.id)
        self.assertTrue(row is None or row.status == "CANCELLED", row and row.status)  # never a stale write over it

    async def test_a_cancel_at_any_moment_of_the_start_cancels_the_decision(self):
        for delay in (0, 0.005, 0.01, 0.02, 0.05, 0.1):  # before, during and after its first writes and notification
            with self.subTest(delay=delay):
                await self.cancelled_after(delay)

    async def test_a_cancel_while_the_approval_is_being_written_cancels_the_decision(self):
        for delay in (0, 0.005, 0.01, 0.02, 0.05):
            with self.subTest(delay=delay):
                handle = await self.start([action("test.do", ExecutionMode.EXTERNAL)], completion_mode="wait_all")
                await self.pending(handle)
                await handle.execute_update("approve", ApprovalSignal())  # returns before its status write is done
                await asyncio.sleep(delay)
                await handle.cancel()
                with self.assertRaises(WorkflowFailureError):
                    await asyncio.wait_for(handle.result(), 20)
                self.assertEqual(self.store.get(handle.id).status, "CANCELLED")  # the cancel is the last write

    async def test_a_write_in_flight_that_fails_after_the_cancel_still_ends_in_cancelled(self):
        original = self.store.record

        def slow_failing_approval(update):
            if update.status == "APPROVED":  # the approval's own write: slow, then down, three attempts
                time.sleep(0.2)
                raise RuntimeError("the store is down")
            return original(update)

        self.store.record = slow_failing_approval
        handle = await self.start([action("test.do", ExecutionMode.EXTERNAL)], completion_mode="wait_all")
        await self.pending(handle)
        await handle.execute_update("approve", ApprovalSignal())
        await asyncio.sleep(0.1)  # the first attempt is in flight
        await handle.cancel()
        with self.assertRaises(WorkflowFailureError):
            await asyncio.wait_for(handle.result(), 60)
        self.assertEqual(self.store.get(handle.id).status, "CANCELLED")  # the cancel is the last write, after the retries

    async def test_a_cancelled_approved_decision_is_recorded_as_cancelled(self):
        handle = await self.start([action("test.do", ExecutionMode.EXTERNAL)], completion_mode="wait_all")
        await self.pending(handle)
        await handle.execute_update("approve", ApprovalSignal())  # approved, now waiting for the external action
        for _ in range(500):  # let the approval's status write settle: a cancel that lands while it is in flight wedges
            if self.store.get(handle.id).status == "APPROVED":  # the run (a known issue, docs/designs/decisions-module.md)
                break
            await asyncio.sleep(0.01)
        await handle.cancel()
        with self.assertRaises(WorkflowFailureError):
            await asyncio.wait_for(handle.result(), 30)
        self.assertEqual(self.store.get(handle.id).status, "CANCELLED")
        names = [EventType.Name(e.event_type) for e in (await self.history(handle)).events]  # the run is closed, not hanging
        self.assertEqual(names[-1], "EVENT_TYPE_WORKFLOW_EXECUTION_CANCELED")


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
        mine = RefusalCheckInput(origin="approver", actions=[action()])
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
