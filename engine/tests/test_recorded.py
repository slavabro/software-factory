"""Read your writes (engine/recorded.py) and the readings a change makes old."""

from __future__ import annotations

import ast
import asyncio
import unittest
import uuid
from pathlib import Path
from unittest import mock

from temporalio import activity, workflow
from temporalio.client import WorkflowUpdateFailedError
from temporalio.service import RPCError, RPCStatusCode
from temporalio.worker import Worker

from factory_runtime.testing import time_skipping_env

from engine import process, recorded
from engine.models import FeedRef, FeedResult, FeedState, RolloutInput
from engine.readings import Readings
from engine.workflows.feed import FeedWorkflow
from engine.workflows.rollout import RolloutWorkflow
from engine.recorded import confirmed
from factory_runtime.temporal.liveness import Liveness
from engine.settings import EngineSettings
from tests.test_rollout import World


class RecordedTest(unittest.IsolatedAsyncioTestCase):
    def test_after_a_change_the_next_look_at_the_factorys_record_reads_it_again(self):
        readings, now = Readings(background=False), {"runs": 1, "prs": 1}
        self.assertEqual(readings.ask("flow.runs", "p", lambda: now["runs"]).value, 1)
        self.assertEqual(readings.ask("github.prs", "p", lambda: now["prs"]).value, 1)
        now.update(runs=2, prs=2)
        self.assertEqual(readings.ask("flow.runs", "p", lambda: now["runs"]).value, 1)  # kept while nothing changed
        readings.changed()
        self.assertEqual(readings.ask("flow.runs", "p", lambda: now["runs"]).value, 2)  # no second look needed
        self.assertEqual(readings.ask("github.prs", "p", lambda: now["prs"]).value, 1)  # a slow source keeps its pace

    async def test_a_write_is_confirmed_by_the_workflow_itself_and_by_nothing_when_no_worker_runs(self):
        """`confirmed`: the workflow's `recorded` Update answers once its record shows the change. With no worker
        polling, nothing could answer: not seen yet, at once, and nothing is sent. A workflow of an older build that
        has no such Update, or one that ended, answers at once too."""
        class Client:
            namespace = "default"

            def __init__(self, pollers: int, update: Exception | None = None, says: object = None) -> None:
                self.asked: list[str] = []
                self.update, self.says = update, says
                outer = self

                class Service:
                    async def describe_task_queue(self, req: object) -> object:
                        return mock.Mock(pollers=[object()] * pollers)
                self.workflow_service = Service()

                class Handle:
                    async def execute_update(self, name: str) -> object:
                        outer.asked.append(name)
                        if outer.update is not None:
                            raise outer.update
                        return outer.says
                self.handle = Handle()

            def get_workflow_handle(self, workflow_id: str) -> object:
                return self.handle

        with mock.patch.object(process, "keep_awake", return_value=object()), mock.patch.object(process, "stop"):
            idle = Client(pollers=0)
            self.assertFalse(await confirmed(idle, "w"))  # type: ignore[arg-type]
            self.assertEqual(idle.asked, [])
            working = Client(pollers=1)
            self.assertTrue(await confirmed(working, "w"))  # type: ignore[arg-type]
            self.assertEqual(working.asked, ["recorded"])
            handed = Client(pollers=1, says=False)  # it went on as new before it read: the next run's, not yet seen
            self.assertFalse(await confirmed(handed, "w"))  # type: ignore[arg-type]
            older = Client(pollers=1, update=WorkflowUpdateFailedError(Exception("no handler for recorded")))
            self.assertFalse(await confirmed(older, "w"))  # type: ignore[arg-type]
            ended = Client(pollers=1, update=RPCError("workflow execution already completed", RPCStatusCode.NOT_FOUND, b""))
            self.assertTrue(await confirmed(ended, "w"))  # type: ignore[arg-type]

    def test_no_page_waits_on_a_run(self):
        """A face returns once the change is recorded; the run's page shows how it goes on. No HTTP request waits on a
        run's result, however light the run."""
        root = Path(__file__).resolve().parents[1] / "engine"
        for path in [root / "settings_change.py", *sorted((root / "desk").glob("*.py"))]:
            tree = ast.parse(path.read_text())
            waits = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                     and n.func.attr == "result" and not n.args and "handle" in ast.unparse(n.func.value)]
            self.assertEqual(waits, [], path.name)

    def test_every_service_change_waits_for_its_record(self):
        """A service function that starts or signals a workflow waits for the record, or says here why it need not:
        the wait is also what holds the machine until the worker holds it (recorded)."""
        exempt = {"move_upkeep": "the engine's own upkeep: no page waits",
                  "_tell_held": "the signal alone: release_held waits for its record; the upkeep pass has no page"}
        missing = []
        for name in ("ops.py", "actions.py", "backlog.py", "production.py"):
            tree = ast.parse((Path(__file__).resolve().parents[1] / "engine" / name).read_text())
            for fn in (n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)):
                calls = {c.func.attr if isinstance(c.func, ast.Attribute) else getattr(c.func, "id", "")
                         for c in ast.walk(fn) if isinstance(c, ast.Call)}
                if calls & {"start_flow", "start_workflow", "signal", "poke", "emit"} and not calls & {"started", "confirmed"}:
                    if fn.name not in exempt:
                        missing.append(f"{name}:{fn.name}")
        self.assertEqual(missing, [], "confirm with engine.recorded before returning, so the next read shows the change")

    def test_a_face_never_times_or_polls_a_workflows_record(self):
        """The workflow's own state answers (its `recorded` Update): the faces' wait has no clock, no look interval and
        no give-up time, and every workflow a face starts or signals answers it."""
        source = Path(recorded.__file__).read_text()
        tree = ast.parse(source)
        self.assertFalse([n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call)
                          and ast.unparse(n.func) in ("asyncio.sleep", "loop.time", "asyncio.wait_for")])
        self.assertFalse([t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets
                          if isinstance(t, ast.Name) and isinstance(n.value, ast.Constant)
                          and isinstance(n.value.value, (int, float))])
        self.assertEqual([n for n in dir(recorded) if not n.startswith("_") and callable(getattr(recorded, n))
                          and getattr(getattr(recorded, n), "__module__", "") == recorded.__name__],
                         ["confirmed", "serving"])
        for wf in (FeedWorkflow, RolloutWorkflow):
            self.assertIn("recorded", {d.name for n in dir(wf) if (d := getattr(getattr(wf, n), "_defn", None))
                                       and isinstance(d, workflow._UpdateDefinition)}, wf.__name__)


class UpdatesTest(unittest.IsolatedAsyncioTestCase):
    """What the faces' `confirmed` asks of the upkeep workflows they tell: each answers by its own state."""

    async def asyncSetUp(self):
        self.env = await time_skipping_env()
        self.addAsyncCleanup(self.env.shutdown)
        self.queue = f"recorded-{uuid.uuid4().hex[:6]}"

    async def worker(self, workflows: list, activities: list) -> None:
        worker = Worker(self.env.client, task_queue=self.queue,
                        interceptors=[Liveness.of(EngineSettings())],  # as engine/worker.py
                        workflows=workflows, activities=activities)
        await worker.__aenter__()
        self.addAsyncCleanup(worker.__aexit__, None, None, None)

    async def test_a_feed_answers_once_the_read_after_what_it_was_told_has_ended(self):
        reads: list[float] = []
        held = asyncio.Event()

        @activity.defn(name="feed_read")
        async def feed_read(state: FeedState) -> FeedResult:
            reads.append(state.reconciled_at)
            if len(reads) == 2:
                await held.wait()
            return FeedResult(ok=True)
        await self.worker([FeedWorkflow], [feed_read])
        ref = FeedRef(project_id=f"o/{uuid.uuid4().hex[:6]}", pull_seconds=3600)
        handle = await self.env.client.start_workflow(FeedWorkflow.run, FeedState(ref=ref), id=ref.workflow_id,
                                                      task_queue=self.queue)
        self.assertIs(await handle.execute_update("recorded"), True)  # its first read, which a start asks for
        self.assertEqual(len(reads), 1)
        await handle.signal(FeedWorkflow.poke)
        answer = asyncio.create_task(handle.execute_update("recorded"))
        while len(reads) < 2:
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)
        self.assertFalse(answer.done())  # the read it was told of is in flight
        held.set()
        self.assertIs(await answer, True)
        self.assertEqual(len(reads), 2)  # by state: no timer fired, no read was added
        self.assertIs(await handle.execute_update("recorded"), True)  # nothing told since: at once

    async def test_a_poke_its_run_moves_on_before_reading_is_answered_not_yet_and_read_by_the_next_run(self):
        reads: list[float] = []
        held = asyncio.Event()

        @activity.defn(name="feed_read")
        async def feed_read(state: FeedState) -> FeedResult:
            reads.append(state.reconciled_at)
            if len(reads) == 1:
                await held.wait()
            return FeedResult(ok=True)
        await self.worker([FeedWorkflow], [feed_read])
        ref = FeedRef(project_id=f"o/{uuid.uuid4().hex[:6]}", pull_seconds=3600)
        handle = await self.env.client.start_workflow(FeedWorkflow.run, FeedState(ref=ref), id=ref.workflow_id,
                                                      task_queue=self.queue)
        while not reads:
            await asyncio.sleep(0.05)
        await handle.signal(FeedWorkflow.poke)
        await handle.signal(FeedWorkflow.move)  # a deploy moves it after the read in flight
        answer = asyncio.create_task(handle.execute_update("recorded"))
        await asyncio.sleep(0.3)
        held.set()
        self.assertIs(await answer, False)  # the poke is the next run's first read: sent, not yet seen
        while len(reads) < 2:
            await asyncio.sleep(0.05)

    async def test_a_rollout_answers_once_it_has_acted_on_its_start_and_on_a_yes(self):
        world = World(asks=True)
        await self.worker([RolloutWorkflow], world.activities())
        handle = await self.env.client.start_workflow(
            RolloutWorkflow.run, RolloutInput(project="acme/app", environment="production", version="v1", by="desk",
                                              yes=1, plan=world.plan()),
            id=f"rollout/acme/app/{uuid.uuid4().hex[:6]}", task_queue=self.queue)
        await handle.execute_update("recorded")
        self.assertNotEqual((await handle.query(RolloutWorkflow.progress)).doing, "planning")  # its plan is acted on
        while (await handle.query(RolloutWorkflow.progress)).doing != "waiting":  # the feed's turns, each a look
            await self.env.sleep(60)
            world.turn()
            await handle.signal(RolloutWorkflow.look)
        await handle.signal(RolloutWorkflow.approve, 3)  # a yes to another wave tells it nothing: answered at once
        await handle.execute_update("recorded")
        self.assertEqual((await handle.query(RolloutWorkflow.progress)).doing, "waiting")
        await handle.signal(RolloutWorkflow.approve, 2)
        await handle.execute_update("recorded")
        got = await handle.query(RolloutWorkflow.progress)
        self.assertNotEqual((got.doing, got.wave), ("waiting", 2))  # the yes is acted on


if __name__ == "__main__":
    unittest.main()
