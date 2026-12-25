"""The spend switch holds a flow run's agent steps, not the run (engine/workflows/flow.py, `flow_hold`): with it off a
run waits at its agent step, says so in its state, and goes on when the `spend_on` signal comes or, missing it, when
its recheck reads the switch on. The run limit (`flow_place`) holds a run before its first step that works, in every
workflow that goes on with it, the same durable way: it waits saying who holds the places, and goes on when the
`place_free` signal comes or its recheck finds one. The worktree is made before the first step that needs it, once, and a run whose
worktree can't be made ends failed. A time-skipping server and stand-in activities: only the workflow's own logic."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import unittest
import uuid

from temporalio import activity
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker

from factory_runtime.testing import time_skipping_env
from engine import attributes
from engine import behind
from engine.models import (FlowCheck, FlowHold, FlowInput, FlowNext, FlowRef, FlowStart, FlowStepInput, FlowStepResult,
                           RunPaths, StepInput, StepResult)
from engine.workflows.flow import FlowWorkflow
from factory_runtime.temporal.liveness import Liveness
from engine.settings import EngineSettings

PATHS = RunPaths(worktree="/w", branch="factory/b", log="/l", report="/r")


class World:
    """One agent step, then done (or the steps of `plan`, in order); the spend switch as `on`."""

    def __init__(self, on: bool, client: object = None) -> None:
        self.on = on
        self.client = client  # set: the switch turns on, and the signal comes, while the first read is under way
        self.holds = 0
        self.agents: list[str] = []
        self.nexts = 0
        self.session = StepResult(ok=True)  # what the agent session answers
        self.behind = 0  # starts the engine's age refuses before it can read the repo
        self.starts = 0
        self.ends: list[FlowStepInput] = []  # how each agent step ended, as flow_end was told
        self.plan: list[FlowNext] = []  # what flow_next answers, in order; asks for the worktree as each one says
        self.prepare: StepResult | None = StepResult(ok=True)  # what making the worktree answers; None: it fails
        self.calls: list[str] = []  # the worktree's and the run's end's activities, in order
        self.problem = ""  # why the run failed, as flow_close was told
        self.free = True  # a run place is free
        self.places: list[str] = []  # the step before which each read of the run places came
        self.waits: list[FlowStepResult] = []  # what flow_wait answers, in order (then ok)
        self.waited: list[str] = []  # the step of each flow_wait
        self.cleaned: list[tuple[str, str]] = []  # each clean-up of the worktree and report, and the run it names
        self.gate: asyncio.Event | None = None  # set: flow_start, or the agent session, waits for it
        self.gated = "flow_start"  # which of the two waits for the gate

    def activities(self) -> list:
        @activity.defn(name="flow_start")
        async def start(inp: FlowInput) -> FlowStart:
            if self.gate is not None and self.gated == "flow_start":
                await self.gate.wait()
            self.starts += 1
            if self.starts <= self.behind:
                return FlowStart(ok=False, behind=True, reason="the repo is ahead of this engine build")
            return FlowStart(ok=True, run_id="run-1", paths=PATHS)

        @activity.defn(name="flow_next")
        async def nxt(inp: FlowStepInput) -> FlowNext:
            self.nexts += 1
            if self.plan:
                return self.plan[self.nexts - 1]
            if self.agents:
                return FlowNext(state="done", result="ok", paths=PATHS)
            return FlowNext(state="step", step="plan", kind="agent", how="subagent", prompt="/write-plan T-1",
                            paths=PATHS, code=True)

        @activity.defn(name="flow_hold")
        async def hold(inp: FlowStepInput) -> FlowHold:
            self.holds += 1
            if self.client is not None and self.holds == 1:  # read off; turned on and told before the read returns
                self.on = True
                await self.client.get_workflow_handle(activity.info().workflow_id).signal(  # type: ignore[attr-defined]
                    "spend_on")
                return FlowHold(go=False, held="spend", says="waits for the spend switch")
            return FlowHold(go=self.on, held="" if self.on else "spend",
                            says="" if self.on else "waits for the spend switch")

        @activity.defn(name="flow_place")
        async def place(inp: FlowStepInput) -> FlowHold:
            self.places.append(inp.step)
            return FlowHold(go=self.free, held="" if self.free else "place",
                            says="" if self.free else "waits for a run place: this project's 2 held by a, b")

        @activity.defn(name="run_agent_session")
        async def agent(inp: StepInput) -> StepResult:
            if self.gate is not None and self.gated == "agent":
                await self.gate.wait()
            self.agents.append(inp.prompt)
            return self.session

        @activity.defn(name="flow_check")
        async def check(inp: FlowStepInput) -> FlowCheck:  # no `after` check: passes at once
            return FlowCheck(ok=True)

        @activity.defn(name="flow_end")
        async def end(inp: FlowStepInput) -> FlowStepResult:
            self.ends.append(inp)
            return FlowStepResult(ok=inp.result == "ok")

        def ok(name: str):  # noqa: ANN202
            @activity.defn(name=name)
            async def done(inp: FlowStepInput) -> FlowStepResult:
                return FlowStepResult(ok=True)
            return done

        def step_ok(name: str):  # noqa: ANN202
            @activity.defn(name=name)
            async def done(inp: StepInput) -> StepResult:
                self.calls.append(name)
                self.cleaned.append((name, inp.run_id))
                return StepResult(ok=True)
            return done

        @activity.defn(name="prepare_worktree")
        async def prepare(inp: StepInput) -> StepResult:
            self.calls.append("prepare_worktree")
            if self.prepare is None:
                raise ApplicationError("the setup exited 1")
            return self.prepare

        @activity.defn(name="flow_close")
        async def close(inp: FlowStepInput) -> FlowStepResult:
            self.calls.append("flow_close")
            self.problem = inp.problem or self.problem
            return FlowStepResult(ok=True)

        @activity.defn(name="flow_wait")
        async def wait(inp: FlowStepInput) -> FlowStepResult:
            self.waited.append(inp.step)
            return self.waits.pop(0) if self.waits else FlowStepResult(ok=True)

        @activity.defn(name="flow_exec")
        async def execute(inp: FlowStepInput) -> FlowStepResult:
            self.calls.append(inp.step)
            return FlowStepResult(ok=True)

        return [start, nxt, hold, place, agent, ok("flow_begin"), check, end, close, prepare,
                wait, ok("flow_answer"), step_ok("deliver_report"), step_ok("remove_worktree"), execute]


class FlowHoldTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = await time_skipping_env(search_attributes=attributes.KEYS)
        self.addAsyncCleanup(self.env.shutdown)

    async def start(self, world: World, **given: str):  # noqa: ANN201
        queue = f"flow-{uuid.uuid4().hex[:6]}"
        worker = Worker(self.env.client, task_queue=queue,
                        interceptors=[Liveness.of(EngineSettings())],  # as engine/worker.py
                        workflows=[FlowWorkflow], activities=world.activities())
        await worker.__aenter__()
        self.addAsyncCleanup(worker.__aexit__, None, None, None)
        ref = FlowRef(repo="/repo", project_id="acme/app", process="demo")
        return await self.env.client.start_workflow(
            FlowWorkflow.run, FlowInput(ref=ref, target="task", subject="T-1", who="desk", **given),
            id=f"flow/acme/app/demo/task-T-1-{uuid.uuid4().hex[:4]}", task_queue=queue)

    async def held(self, handle, world: World) -> None:  # noqa: ANN001
        for _ in range(100):
            if world.holds and (await handle.query(FlowWorkflow.status))["state"].endswith("spend switch"):
                return
            await self.env.sleep(1)
        self.fail("the run never waited for the spend switch")

    async def test_a_run_waits_at_its_agent_step_and_the_signal_lets_it_go_on(self):
        world = World(on=False)
        handle = await self.start(world)
        await self.held(handle, world)
        self.assertEqual((await handle.query(FlowWorkflow.status))["state"], "plan: waits for the spend switch")
        self.assertEqual(world.agents, [])  # held: no session started
        world.on = True
        await handle.signal(FlowWorkflow.spend_switch_on)
        got = await handle.result()
        self.assertEqual((got.state, world.agents), ("ok", ["/write-plan T-1"]))
        self.assertEqual(world.holds, 2)  # read when the step came, and again when told

    async def test_an_agent_that_could_not_do_its_work_ends_its_step_failed_saying_why(self):
        world = World(on=True)
        world.session = StepResult(ok=False, message="the agent was refused 1 command it needed")
        handle = await self.start(world)
        await handle.result()
        self.assertEqual([(e.result, e.problem) for e in world.ends],
                         [("failed", "the agent was refused 1 command it needed")])

    async def test_a_held_run_reads_the_switch_again_only_when_told_never_by_a_timer(self):
        world = World(on=False)
        handle = await self.start(world)
        await self.held(handle, world)
        world.on = True  # turned on with no signal (the Desk was down): the upkeep pass tells it (ops.tell_waiters)
        await self.env.sleep(timedelta(days=30).total_seconds())
        self.assertEqual((world.holds, world.agents), (1, []))  # no time made it read the switch again
        await handle.signal(FlowWorkflow.spend_switch_on)
        got = await handle.result()
        self.assertEqual((got.state, world.holds, world.agents), ("ok", 2, ["/write-plan T-1"]))

    async def test_a_go_on_that_comes_while_the_switch_is_read_is_not_lost(self):
        world = World(on=False, client=self.env.client)
        with self.env.auto_time_skipping_disabled():  # no 30 minutes pass: only the signal can let it go on
            handle = await self.start(world)
            got = await asyncio.wait_for(handle.result(), timeout=60)
        self.assertEqual((got.state, world.holds, world.agents), ("ok", 2, ["/write-plan T-1"]))

    async def test_with_the_switch_on_a_run_goes_straight_through(self):
        world = World(on=True)
        got = await (await self.start(world)).result()
        self.assertEqual((got.state, world.holds, world.agents), ("ok", 1, ["/write-plan T-1"]))

    async def placing(self, handle, world: World) -> None:  # noqa: ANN001
        for _ in range(100):
            if world.places and "run place" in (await handle.query(FlowWorkflow.status))["state"]:
                return
            await self.env.sleep(1)
        self.fail("the run never waited for a run place")

    async def test_a_run_another_workflow_took_over_ends_here_and_moves_nothing(self):
        """A person's answer takes the run over in a workflow of its own (flow.answer): the next read of the one that
        drove it says so, and that one ends there, leaving the worktree and the run to the other."""
        world = World(on=True)
        world.plan = [FlowNext(state="step", step="verify", kind="script", how="ask", question="go on?", paths=PATHS),
                      FlowNext(state="moved", workflow="flow/acme/app/demo/run-1/verify-2")]
        world.waits = [FlowStepResult(ok=False, message="the run went on in another workflow")]
        got = await (await self.start(world)).result()
        self.assertEqual((got.state, world.nexts, world.waited, world.calls), ("moved", 2, ["verify"], []))
        self.assertIn("flow/acme/app/demo/run-1/verify-2", got.summary)

    async def test_its_clean_up_names_the_run_so_it_acts_only_while_the_run_is_this_workflow_s(self):
        world = World(on=True)
        got = await (await self.start(world)).result()
        self.assertEqual((got.state, world.cleaned), ("ok", [("deliver_report", "run-1"), ("remove_worktree", "run-1")]))

    async def test_an_agent_s_question_answered_before_its_wait_ends_this_workflow_there_too(self):
        world = World(on=True)
        world.plan = [FlowNext(state="step", step="plan", kind="agent", how="subagent", prompt="/write-plan T-1",
                               paths=PATHS, code=True), FlowNext(state="moved", workflow="flow/acme/app/demo/other")]
        world.session = StepResult(ok=True, status="blocked", question="which table?")
        world.waits = [FlowStepResult(ok=False, message="the run went on in another workflow")]
        got = await (await self.start(world)).result()
        self.assertEqual((got.state, world.nexts, world.waited, world.ends), ("moved", 2, ["plan"], []))

    async def test_a_start_with_no_free_place_waits_saying_who_holds_them_and_the_signal_lets_it_go_on(self):
        world = World(on=True)
        world.free = False
        handle = await self.start(world)
        await self.placing(handle, world)
        self.assertEqual((await handle.query(FlowWorkflow.status))["state"],
                         "waits for a run place: this project's 2 held by a, b")
        self.assertEqual((world.agents, world.holds), ([], 0))  # nothing works while it waits
        world.free = True
        await handle.signal(FlowWorkflow.a_place_is_free)
        got = await handle.result()
        self.assertEqual((got.state, world.agents, world.places), ("ok", ["/write-plan T-1"], ["plan", "plan"]))

    async def test_a_run_waiting_for_a_place_reads_again_only_when_told_never_by_a_timer(self):
        world = World(on=True)
        world.free = False
        handle = await self.start(world)
        await self.placing(handle, world)
        world.free = True  # a place came free and no signal said so: the upkeep pass tells it (ops.tell_waiters)
        await self.env.sleep(timedelta(days=30).total_seconds())
        self.assertEqual((len(world.places), world.agents), (1, []))  # no time made it read again
        await handle.signal(FlowWorkflow.a_place_is_free)
        got = await handle.result()
        self.assertEqual((got.state, world.agents), ("ok", ["/write-plan T-1"]))

    async def test_a_run_takes_its_place_before_the_worktree_and_again_when_an_answer_takes_it_on(self):
        world = World(on=True)
        world.plan = self.steps(("approve", "ask", False), ("plan", "subagent", True), ("ok", "ask", False),
                                ("build", "subagent", False))
        first = await (await self.start(world)).result()
        self.assertEqual((first.state, world.places), ("waiting", []))  # it asked before it worked: no place taken
        world.nexts = 1
        second = await (await self.start(world, run_id="run-1", trigger="answer", answer_step="approve",
                                         answer="approved")).result()
        self.assertEqual((second.state, world.places, world.calls), ("waiting", ["plan"], ["prepare_worktree"]))
        world.nexts = 3
        third = await (await self.start(world, run_id="run-1", trigger="answer", answer_step="ok",
                                        answer="approved")).result()
        self.assertEqual((third.state, world.places), ("ok", ["plan", "build"]))  # the resume takes one again

    async def test_a_run_whose_steps_never_wait_keeps_its_place_until_it_ends(self):
        """A place follows the run's state, as the machine's hold does (engine/awake.py): held from its first step with
        code until it waits on a person or an event, or ends. A step that merely needs no code gives nothing back, so
        no other run takes the place halfway and this one never waits for a place it just had."""
        world = World(on=True)
        world.plan = [*self.steps(("build", "subagent", True))[:-1],
                      FlowNext(state="step", step="name-in-pr", kind="script", how="exec", paths=PATHS),  # no code
                      *self.steps(("sync", "subagent", False))]
        got = await (await self.start(world)).result()
        self.assertEqual((got.state, world.places), ("ok", ["build"]))  # taken once, kept through the no-code step
        self.assertEqual(world.calls[:2], ["prepare_worktree", "name-in-pr"])

    def steps(self, *steps: tuple[str, str, bool]) -> list[FlowNext]:
        """Each (step, how, needs the worktree now), then the run's end."""
        return [*(FlowNext(state="step", step=s, kind="human" if how == "ask" else "agent", how=how, prompt=f"/{s}",
                           paths=PATHS, checkout=checkout, code=how != "ask") for s, how, checkout in steps),
                FlowNext(state="done", result="ok", paths=PATHS)]

    async def test_the_worktree_is_made_once_before_the_step_that_needs_it_also_over_an_answer(self):
        world = World(on=True)
        world.plan = self.steps(("plan", "subagent", True), ("approve", "ask", False), ("build", "subagent", False))
        first = await (await self.start(world)).result()
        self.assertEqual((first.state, world.calls), ("waiting", ["prepare_worktree"]))
        again = await (await self.start(world, run_id="run-1", trigger="answer", answer_step="approve",
                                        answer="approved")).result()
        self.assertEqual((again.state, world.agents), ("ok", ["/plan", "/build"]))
        self.assertEqual(world.calls, ["prepare_worktree", "deliver_report", "remove_worktree", "flow_close"])

    async def test_a_run_whose_steps_never_need_the_worktree_has_none_made(self):
        world = World(on=True)
        world.plan = self.steps()
        self.assertEqual((await (await self.start(world)).result()).state, "ok")
        self.assertNotIn("prepare_worktree", world.calls)

    async def test_a_worktree_that_cannot_be_made_ends_the_run_failed_and_goes(self):
        for prepared, why in ((StepResult(ok=False, message="origin/main is gone"), "origin/main is gone"),
                              (None, "the setup exited 1")):  # refused, or raised: tried once either way
            with self.subTest(why=why):
                world = World(on=True)
                world.prepare = prepared
                world.plan = self.steps(("plan", "subagent", True))
                got = await (await self.start(world)).result()
                self.assertEqual((got.state, got.run_id, world.agents), ("failed", "run-1", []))
                self.assertIn(why, got.summary)
                self.assertIn(why, world.problem)
                self.assertEqual(world.calls, ["prepare_worktree", "remove_worktree", "flow_close"])  # one end

    async def test_a_start_the_engines_age_refuses_waits_for_the_new_build_with_no_timer_and_goes_on_when_told(self):
        world = World(on=True)
        world.behind = 1
        handle = await self.start(world)
        await self.env.sleep(timedelta(days=30).total_seconds())  # no time ends the wait, nor reads again
        self.assertEqual((world.starts, (await handle.query(FlowWorkflow.status))["state"]),
                         (1, "waiting: the engine is catching up with this repo"))
        await handle.signal(behind.SIGNAL)  # the deploy made a new build current (engine/behind.py)
        got = await handle.result()  # on as new, on the build now current
        self.assertEqual((got.state, world.starts, world.agents), ("ok", 2, ["/write-plan T-1"]))


    async def test_recorded_answers_once_the_start_is_in_the_run_log(self):
        """A face reads its own write: `recorded` returns once the workflow has written what it was told, and the
        workflow's own state decides when, not a face's timer (engine/recorded.py `confirmed`)."""
        world = World(on=True)
        world.gate = asyncio.Event()
        handle = await self.start(world)
        asked = asyncio.ensure_future(handle.execute_update(FlowWorkflow.recorded))
        await asyncio.sleep(1)
        self.assertEqual((asked.done(), world.starts), (False, 0))  # the start is not written yet: no answer
        world.gate.set()
        await asked
        self.assertEqual(world.starts, 1)
        await handle.result()

    async def test_recorded_answers_once_a_signal_the_run_waits_on_is_read(self):
        world = World(on=False)
        handle = await self.start(world)
        await self.held(handle, world)
        await handle.execute_update(FlowWorkflow.recorded)  # held, nothing told: written already
        self.assertEqual(world.holds, 1)
        world.on = True
        await handle.signal(FlowWorkflow.spend_switch_on)
        await handle.execute_update(FlowWorkflow.recorded)
        self.assertEqual(world.holds, 2)  # the switch was read again before the answer
        self.assertEqual((await handle.result()).state, "ok")

    async def test_recorded_does_not_wait_for_a_step_at_work(self):
        world = World(on=True)
        world.gate, world.gated = asyncio.Event(), "agent"
        handle = await self.start(world)
        await handle.execute_update(FlowWorkflow.recorded)  # the run is written; its agent works on: no wait for it
        self.assertEqual(world.agents, [])
        world.gate.set()
        self.assertEqual((await handle.result()).state, "ok")


if __name__ == "__main__":
    unittest.main()
