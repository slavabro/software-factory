"""A script step that waits for an event (engine/workflows/flow.py `_exec_until_done`, activities/flows.py `wake`):
the run holds no place and no awake hold while it waits (flow_exec's result ends its turn), no timer ends the wait,
the step runs again within one delivery of the event, an event before the wait began is seen by the read the wait
starts with, and a signal sent twice never moves the step twice. The workflow on a time-skipping server with stand-in
activities; the wake against a real run log with a stand-in Temporal client."""

from __future__ import annotations

import asyncio
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from temporalio import activity
from temporalio.worker import Worker

from factory_runtime.testing import time_skipping_env
from engine import attributes
from engine.activities import flows as flow_acts
from engine.factory import runlog
from engine.models import EmitInput, FlowInput, FlowNext, FlowRef, FlowStepInput, FlowStepResult
from engine.workflows.flow import FlowWorkflow, turn_ended
from factory_runtime.temporal.liveness import Liveness
from engine.settings import EngineSettings
from tests.test_actions import PROJECT, Base, Engine
from tests.test_flow_hold import PATHS, World

WAITS = {"events": ["lane.landed", "lane.out"], "match": {"pr": "7"}, "says": "#7 is not settled"}


class Lane(World):
    """A run at its `landed` step (needing no code, or `code`), then done. The lane settles once `settled`."""

    def __init__(self, code: bool = False) -> None:
        super().__init__(on=True)
        self.settled = False
        self.execs = 0
        self.code = code
        self.plan = [FlowNext(state="step", step="landed", kind="script", how="exec", paths=PATHS, code=code),
                     FlowNext(state="done", result="ok", paths=PATHS)]
        self.on_read = lambda: None  # what happens in the world while a read is under way

    def activities(self) -> list:
        acts = [a for a in super().activities() if getattr(a, "__temporal_activity_definition").name != "flow_exec"]

        @activity.defn(name="flow_exec")
        async def execute(inp: FlowStepInput) -> FlowStepResult:
            self.execs += 1
            self.calls.append(f"exec {inp.step}")
            said = FlowStepResult(ok=True) if self.settled else FlowStepResult(ok=False, message="waiting", waits=WAITS)
            self.on_read()
            return said

        return [*acts, execute]


class StepWaitsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = await time_skipping_env(search_attributes=attributes.KEYS)
        self.addAsyncCleanup(self.env.shutdown)

    async def start(self, world: World) -> Any:
        queue = f"flow-{uuid.uuid4().hex[:6]}"
        worker = Worker(self.env.client, task_queue=queue,
                        interceptors=[Liveness.of(EngineSettings())],  # as engine/worker.py
                        workflows=[FlowWorkflow], activities=world.activities())
        await worker.__aenter__()
        self.addAsyncCleanup(worker.__aexit__, None, None, None)
        ref = FlowRef(repo="/repo", project_id="acme/app", process="demo")
        return await self.env.client.start_workflow(
            FlowWorkflow.run, FlowInput(ref=ref, target="task", subject="T-1", who="desk"),
            id=f"flow/acme/app/demo/task-T-1-{uuid.uuid4().hex[:4]}", task_queue=queue)

    async def waiting(self, handle: Any, world: Lane, execs: int = 2) -> None:
        for _ in range(100):
            if world.execs >= execs and "waiting" in (await handle.query(FlowWorkflow.status))["state"]:
                return
            await asyncio.sleep(0.05)
        self.fail("the run never waited for the event")

    async def test_a_waiting_step_holds_nothing_and_no_time_ends_its_wait(self):
        world = Lane()
        handle = await self.start(world)
        await self.waiting(handle, world)
        await self.env.sleep(timedelta(days=30).total_seconds())  # a month: no timer reads it again
        self.assertEqual(world.execs, 2)  # its read, then once more now the wait is recorded; then nothing
        self.assertEqual(world.places, [])  # it took no place to wait
        self.assertEqual((await handle.query(FlowWorkflow.status))["state"], "landed: waiting")
        world.settled = True
        await handle.signal(FlowWorkflow.an_event_came)
        got = await handle.result()
        self.assertEqual((got.state, world.execs), ("ok", 3))  # one delivery: one read, and it went on

    async def test_an_event_before_the_wait_began_is_seen_by_its_first_read(self):
        world = Lane()
        world.on_read = lambda: setattr(world, "settled", True)  # the lane settles it while the first read is under way
        with self.env.auto_time_skipping_disabled():
            got = await asyncio.wait_for((await self.start(world)).result(), timeout=60)
        self.assertEqual((got.state, world.execs), ("ok", 2))  # no signal ever came: the read at the wait's start saw it

    async def test_a_signal_twice_reads_again_and_never_moves_the_step_twice(self):
        world = Lane()
        handle = await self.start(world)
        await self.waiting(handle, world)
        await handle.signal(FlowWorkflow.an_event_came)  # not settled yet: it reads, and waits again
        await handle.signal(FlowWorkflow.an_event_came)
        await self.waiting(handle, world, execs=3)
        world.settled = True
        await handle.signal(FlowWorkflow.an_event_came)
        await handle.signal(FlowWorkflow.an_event_came)  # the same event, sent again
        got = await handle.result()
        self.assertEqual(got.state, "ok")
        self.assertEqual([c for c in world.calls if c.startswith("exec")].count("exec landed"), world.execs)
        self.assertLessEqual(world.execs, 6)
        self.assertEqual(world.calls[-1], "flow_close")  # one end: the run went on once

    async def test_a_start_of_a_coalesced_flow_meanwhile_reads_again(self):
        world = Lane()
        handle = await self.start(world)
        await self.waiting(handle, world)
        await handle.signal(FlowWorkflow.look_again)  # what the flow reads changed (a change queued, its hourly net)
        await self.waiting(handle, world, execs=3)  # read once more, and it waits again: no event needed
        self.assertEqual(world.execs, 3)

    async def test_a_step_that_needs_the_code_takes_a_place_again_before_it_reads(self):
        world = Lane(code=True)
        handle = await self.start(world)
        await self.waiting(handle, world)
        self.assertEqual(world.places, ["landed"])  # taken before its first read
        world.settled = True
        await handle.signal(FlowWorkflow.an_event_came)
        self.assertEqual((await handle.result()).state, "ok")
        self.assertEqual(world.places, ["landed", "landed"])

    def test_a_wait_ends_the_runs_turn_and_a_done_script_step_does_not(self):
        self.assertTrue(turn_ended("flow_exec", FlowStepResult(ok=False, waits=WAITS)))
        self.assertFalse(turn_ended("flow_exec", FlowStepResult(ok=True)))
        self.assertFalse(turn_ended("flow_exec", FlowStepResult(ok=False, message="failed")))


class Signals(Engine):
    """The stand-in client, keeping each signal sent."""

    def __init__(self) -> None:
        super().__init__()
        self.signals: list[tuple[str, str]] = []
        self.came: list[Any] = []

    def get_workflow_handle(self, workflow_id: str) -> Any:
        handle, signals, came = super().get_workflow_handle(workflow_id), self.signals, self.came

        async def signal(name: str, arg: Any = None) -> None:
            signals.append((workflow_id, name))
            came.append(arg)
        handle.signal = signal
        return handle


class WakeTest(Base):
    def waiting_run(self, pr: str) -> str:
        run = runlog.start(PROJECT, str(self.base), "quick-change", target="task", subject=f"T-{pr}", executor="engine",
                           workflow=f"flow/{pr}")
        runlog.begin(run.id, "landed")
        runlog.await_event(run.id, ["lane.landed", "lane.out"], {"pr": pr}, f"#{pr} is not settled")
        return run.id

    def test_an_event_wakes_only_the_runs_whose_wait_it_matches(self):
        settings = self.settings()
        self.waiting_run("7")
        self.waiting_run("8")
        client = Signals()
        told = asyncio.run(flow_acts.wake(client, settings, EmitInput(  # type: ignore[arg-type]
            event="lane.landed", repo=settings.repos[0], data={"pr": "7", "rollout": "healthy"})))
        self.assertEqual(len(told), 1)
        self.assertEqual(client.signals, [("flow/7", flow_acts.EVENT_CAME)])
        asyncio.run(flow_acts.wake(client, settings, EmitInput(event="lane.queued", data={"pr": "8"})))  # type: ignore[arg-type]
        self.assertEqual(len(client.signals), 1)  # not an event the wait is for

    def test_a_wake_tells_the_run_the_event_its_own_time_and_the_step_that_waited(self):
        """The signal carries them, so the run's history holds when it happened and when it was heard (ops.run_woke);
        the run log keeps no copy."""
        settings = self.settings()
        run = self.waiting_run("7")
        seq = runlog.get(run).open_step.seq
        happened = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(timespec="microseconds")
        client = Signals()
        asyncio.run(flow_acts.wake(client, settings, EmitInput(  # type: ignore[arg-type]
            event="lane.landed", repo=settings.repos[0], data={"pr": "7"}, at=happened)))
        self.assertEqual(client.came, [{"event": "lane.landed", "at": happened, "seq": seq}])
        asyncio.run(flow_acts.wake(client, settings, EmitInput(event="lane.landed", data={"pr": "7"})))  # type: ignore[arg-type]
        self.assertTrue(client.came[1]["at"])  # no time from its source: when it was heard
        self.assertEqual([h["phase"] for h in runlog.hooks(run)], [])

    def test_a_run_whose_step_ended_is_no_longer_woken(self):
        settings = self.settings()
        run = self.waiting_run("7")
        runlog.end(run, "ok")
        client = Signals()
        asyncio.run(flow_acts.wake(client, settings, EmitInput(event="lane.landed", data={"pr": "7"})))  # type: ignore[arg-type]
        self.assertEqual(client.signals, [])


class LaneCiIsTheLanes(unittest.TestCase):
    """CI on the lane's candidates is sent so the lane's waiting pass hears it, and it is the lane's own: it puts a
    change out with the log itself, so support opens no case for it."""

    def test_ci_failing_on_a_lane_candidate_opens_no_support_case(self):
        import datetime as dt

        from engine.factory import supportsettings
        from engine.support import service

        on = supportsettings.parse({"enabled": True}, ".factory.toml")
        at = dt.datetime.now(dt.timezone.utc)
        data = {"workflow": "CI", "commit": "c" * 12, "url": "https://ci/9", "branch": "lane/3", "run": "9",
                "cause": "work"}
        self.assertIsNone(service.signal_of(on, "ci.branch_failed", data, "ci.branch_failed:9", at))
        self.assertIsNotNone(service.signal_of(on, "ci.branch_failed", {**data, "branch": "factory/run-1"},
                                               "ci.branch_failed:10", at))  # a run's own branch still does


if __name__ == "__main__":
    unittest.main()
