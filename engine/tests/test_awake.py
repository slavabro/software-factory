"""The machine is held while some run has work in flight, and no longer: by state alone (engine/awake.py)."""

from __future__ import annotations

import asyncio
import inspect
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import isolation
from engine import awake, sleeps
from engine.models import BEHIND, FlowHold, FlowNext, FlowStart, FlowStepResult
from engine.workflows import UPKEEP, WORKFLOWS, feed, flow, rollout, support


class Held:
    def __init__(self) -> None:
        self.released = False

    def poll(self) -> int | None:
        return 0 if self.released else None


class Next:
    """The activity the interceptor wraps: it returns `result` after running `body` (which may say `awake.work`), or
    waits for `go` first."""

    def __init__(self, result: Any = None, body: Any = None, wait: bool = False) -> None:
        self.result, self.body, self.go = result, body, asyncio.Event()
        if not wait:
            self.go.set()

    async def execute_activity(self, input: object) -> Any:
        await self.go.wait()
        if self.body is not None:
            self.body()
        return self.result


class TestAwake(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.holds: list[Held] = []
        self.closed: set[str] = set()  # the workflows Temporal says are no longer open
        self.woken: list[bool] = []  # whether a hold was on each time the machine was woken
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.addCleanup(isolation.SLEPT.clear)
        self.record = sleeps.Record(state.name, 30)
        self.awake = self.holder()

    def holder(self) -> awake.Awake:
        return awake.Awake(self.is_open, self.record, self.hold, self.release, lambda: self.woken.append(self.held()))

    async def is_open(self, workflow_id: str) -> bool:
        return workflow_id not in self.closed

    def hold(self, pid: int) -> Held:  # type: ignore[override]
        self.holds.append(Held())
        return self.holds[-1]

    def release(self, held: Held) -> None:  # type: ignore[override]
        held.released = True

    def held(self) -> bool:
        return bool(self.holds) and not self.holds[-1].released

    async def act(self, run: str, name: str, result: Any = None, workflow: type = flow.FlowWorkflow,
                  body: Any = None) -> Any:
        info = mock.Mock(workflow_id=run, workflow_type=workflow.__name__, activity_type=name)
        with mock.patch.object(awake.activity, "info", return_value=info):
            said = await self.awake.intercept_activity(Next(result, body)).execute_activity(mock.Mock())  # type: ignore[arg-type]
        await self.awake.settled()
        return said

    async def test_a_person_wait_lets_go_at_once_while_another_runs_retry_wait_stays_held(self) -> None:
        await self.act("a", "flow_next")
        await self.act("b", "run_agent_session")  # b's session failed: Temporal waits, then tries again
        await self.act("a", "flow_wait", FlowStepResult(ok=True))  # a waits on a person
        self.assertTrue(self.held())  # b's retry backoff is in flight, however long it lasts
        self.assertEqual(self.awake.in_flight(), {"b"})
        await self.act("b", "flow_close", FlowStepResult(ok=True))  # b ends
        self.assertEqual(self.awake.in_flight(), set())
        self.assertEqual([h.released for h in self.holds], [True])

    async def test_while_any_run_has_an_activity_in_flight_a_hold_exists(self) -> None:
        for workflow in WORKFLOWS:
            if workflow in UPKEEP:
                continue
            self.holds.clear()
            self.awake = self.holder()
            step = Next(wait=True)
            info = mock.Mock(workflow_id="r", workflow_type=workflow.__name__, activity_type="any")
            with mock.patch.object(awake.activity, "info", return_value=info):
                going = asyncio.ensure_future(
                    self.awake.intercept_activity(step).execute_activity(mock.Mock()))  # type: ignore[arg-type]
                await asyncio.sleep(0)
            await self.act("other", "flow_close", FlowStepResult(ok=True))  # another run's end changes nothing
            self.assertTrue(self.held(), workflow.__name__)
            step.go.set()
            await going

    async def test_once_every_run_waits_on_a_person_or_is_done_no_hold_remains(self) -> None:
        waits = [
            ("a", "flow_wait", FlowStepResult(ok=True), flow.FlowWorkflow),  # a person's answer
            ("b", "flow_hold", FlowHold(go=False, held="spend"), flow.FlowWorkflow),  # the spend switch
            ("c", "flow_place", FlowHold(go=False, held="place"), flow.FlowWorkflow),  # a run place: another run holds
            ("d", "flow_start", FlowStart(ok=False, behind=True), flow.FlowWorkflow),  # the engine's build
            ("e", "flow_close", FlowStepResult(ok=True), flow.FlowWorkflow),  # the engine failed it
            ("f", "production_waits", None, rollout.RolloutWorkflow),  # a wave's yes
            ("g", "production_done", None, rollout.RolloutWorkflow),
            ("h", "support_take", BEHIND, support.SupportSignal),  # the engine's build
            ("i", "support_sweep", [], support.SupportSignal),
        ]
        for run, _, _, workflow in waits:
            await self.act(run, "begun", None, workflow)
        self.assertTrue(self.held())
        for run, name, result, workflow in waits:
            await self.act(run, name, result, workflow)
        self.assertEqual(self.awake.in_flight(), set())
        self.assertFalse(self.held())

    async def test_a_run_another_workflow_took_over_ends_its_turn_in_this_one(self) -> None:
        await self.act("a", "flow_next", FlowNext(state="moved", workflow="b"))  # a person's answer goes on in b
        self.assertEqual(self.awake.in_flight(), set())

    async def test_an_agent_step_that_slept_through_its_budget_goes_on_held(self) -> None:
        await self.act("a", "flow_wait", FlowStepResult(ok=False, message="interrupted"))  # nothing waits: it runs again
        self.assertEqual(self.awake.in_flight(), {"a"})

    async def test_a_run_terminated_from_outside_is_dropped_at_the_next_reconcile(self) -> None:
        await self.act("a", "flow_next")  # then a person terminates its workflow: it never says its turn ended
        self.closed.add("a")
        self.assertTrue(self.held())
        await self.act("feed/tasks", "feed_read", None, feed.FeedWorkflow)  # any activity's end reconciles
        self.assertEqual(self.awake.in_flight(), set())
        self.assertFalse(self.held())

    async def test_a_hold_killed_from_outside_is_taken_again(self) -> None:
        await self.act("a", "flow_next")
        self.holds[-1].released = True  # the hold was killed from outside
        await self.act("a", "flow_exec")
        self.assertEqual([h.released for h in self.holds], [True, False])

    async def test_an_upkeep_pass_holds_from_the_pass_that_says_it_is_work_to_the_first_that_does_not(self) -> None:
        awake.work()  # outside an activity: nothing to hold, and no error
        await self.act("feed/delivery", "feed_read", None, feed.FeedWorkflow)
        self.assertEqual(self.holds, [])
        await self.act("feed/delivery", "feed_read", None, feed.FeedWorkflow, body=awake.work)  # a release on its way
        self.assertTrue(self.held())  # between passes too, whatever the feed's interval
        await self.act("feed/delivery", "feed_read", None, feed.FeedWorkflow, body=awake.work)
        self.assertTrue(self.held())
        await self.act("feed/delivery", "feed_read", None, feed.FeedWorkflow)  # nothing on its way now
        self.assertFalse(self.held())

    async def test_a_sleep_seen_while_holding_is_in_the_record_before_the_next_activity_body_runs(self) -> None:
        await self.act("a", "flow_next")  # held
        isolation.slept(time.time() - 600, time.time() - 5)
        seen: list[int] = []
        await self.act("a", "flow_exec", body=lambda: seen.append(len(self.record._read())))
        self.assertEqual(seen, [1])
        self.assertEqual(self.woken, [True])  # it may be only in a dark wake: woken to a full one, where the hold holds
        await self.act("a", "flow_end")
        self.assertEqual((len(self.record._read()), self.woken), (1, [True]))  # once per sleep

    async def test_a_sleep_seen_holding_nothing_wakes_nothing(self) -> None:
        isolation.slept(time.time() - 600, time.time() - 5)
        await self.act("feed/tasks", "feed_read", None, feed.FeedWorkflow)  # upkeep, nothing in flight
        self.assertEqual((len(self.record._read()), self.woken), (1, []))

    async def test_a_heartbeat_the_worker_relays_reads_the_record(self) -> None:
        sent: list[tuple[Any, ...]] = []

        class Out:
            def heartbeat(self, *details: Any) -> None:
                sent.append(details)

        class Beating(Next):
            def init(self, outbound: Any) -> None:
                self.out = outbound

        inbound = self.awake.intercept_activity(Beating())  # type: ignore[arg-type]
        inbound.init(Out())  # type: ignore[arg-type]
        await self.act("a", "run_agent_session", body=lambda: None)
        isolation.slept(time.time() - 600, time.time() - 5)
        inbound.next.out.heartbeat({"pid": 1})  # type: ignore[attr-defined]
        await self.awake.noticed()
        self.assertEqual((sent, len(self.record._read()), self.woken), ([({"pid": 1},)], 1, [True]))

    def test_the_hold_is_a_function_of_state_only_no_constant_of_time_decides_it(self) -> None:
        source = Path(awake.__file__).read_text()
        for clock in (r"\btimedelta\b", r"\bimport time\b", r"\btime\.", r"\bsleep\(", r"\bcall_later\b",
                      r"\bcall_at\b", r"\bwait_for\b", r"\btimeout\b", r"\bLINGER\b"):
            self.assertIsNone(re.search(clock, source), clock)

    def test_every_workflow_that_holds_says_when_its_turn_ends_by_activities_it_has(self) -> None:
        for w in WORKFLOWS:
            if w in UPKEEP:
                continue
            module = sys.modules[w.__module__]
            self.assertTrue(callable(getattr(module, "turn_ended", None)), w.__name__)
            rule = inspect.getsource(module.turn_ended)
            rest = inspect.getsource(module).replace(rule, "")
            for name in re.findall(r'"([a-z]+_[a-z_]+)"', rule):
                self.assertIn(f'"{name}"', rest, f"{w.__name__}: no activity {name}")


class TestRelease(unittest.TestCase):
    """process.stop, the release every hold goes through (awake, recorded): a hold has nothing to save, so it ends by
    KILL, which no process refuses, and the stop returns once the holder has exited: no grace waited, none needed."""

    def test_a_hold_ends_by_kill_and_is_gone_when_the_stop_returns(self) -> None:
        import signal
        import subprocess

        from engine import process

        holder = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: holder.poll() is None and holder.kill())
        process.stop(holder)
        self.assertEqual(holder.returncode, -signal.SIGKILL)
        process.stop(holder)  # an ended hold: nothing to do
        process.stop(None)  # this OS had no way to hold


if __name__ == "__main__":
    unittest.main()
