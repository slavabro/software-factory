"""The one liveness rule (factory_runtime/temporal/liveness.py): every activity is scheduled with no time of its own and the engine's one
bound, its worker beats for it while it runs, and a beat carries the activity's own last word, never a new one."""

from __future__ import annotations

import ast
import asyncio
import tempfile
import unittest
import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock

from temporalio import activity, workflow
from temporalio.api.enums.v1 import EventType
from temporalio.worker import UnsandboxedWorkflowRunner, Worker

from factory_runtime.temporal import liveness

from engine import worker as worker_mod
from engine.settings import EngineSettings
from factory_runtime.testing import time_skipping_env

WORKFLOWS = Path(__file__).resolve().parents[1] / "engine" / "workflows"


class Busy:
    """What the activities below share with the test."""

    log: Path
    began: asyncio.Event
    go: asyncio.Event


@activity.defn(name="quiet")
async def quiet() -> str:
    """Never beats itself, and runs past its bound."""
    Busy.began.set()
    await Busy.go.wait()
    return "done"


@activity.defn(name="saying")
async def saying() -> str:
    """Says what it does, over its log, and never beats itself."""
    liveness.says(lambda: liveness.heard("running the repo's setup", Busy.log))
    Busy.began.set()
    await Busy.go.wait()
    return "done"


@workflow.defn(name="Plain", sandboxed=False)
class Plain:
    @workflow.run
    async def run(self, name: str) -> str:
        return str(await workflow.execute_activity(name))  # no time given: the one rule's


class OneRule(unittest.TestCase):
    def test_no_workflow_gives_an_activity_a_time_or_a_liveness_bound_of_its_own(self):
        """A step takes what it takes; Temporal's one bound is the worker's liveness, the engine's one setting."""
        given = []
        for path in sorted(WORKFLOWS.glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Call) and getattr(node.func, "attr", "") in (
                        "execute_activity", "start_activity", "execute_activity_method", "start_activity_method"):
                    given += [f"{path.name}:{node.lineno} {k.arg}" for k in node.keywords
                              if k.arg in ("start_to_close_timeout", "heartbeat_timeout")]
                if isinstance(node, ast.Dict):
                    given += [f"{path.name}:{node.lineno} {k.value}" for k in node.keys
                              if isinstance(k, ast.Constant) and k.value in ("start_to_close_timeout", "heartbeat_timeout")]
        self.assertEqual(given, [])

    def test_a_beat_comes_at_the_sdks_own_throttle_pace(self):
        self.assertEqual(liveness.every(timedelta(seconds=10)), 8.0)
        self.assertIsNone(liveness.every(None))


class EngineWorker(unittest.TestCase):
    def test_the_engines_worker_carries_the_rule_once_at_its_settings_bound(self):
        """Whichever builder runs, one Liveness, at engine.toml's bound: never two, never the runtime's default."""
        with mock.patch.object(worker_mod, "Worker") as built:
            worker_mod.make_worker(mock.Mock(), EngineSettings(heartbeat_timeout_seconds=7), versioned=False,
                                   activities=[])
        rules = [i for i in built.call_args.kwargs["interceptors"] if isinstance(i, liveness.Liveness)]
        self.assertEqual([r.heartbeat_timeout for r in rules], [timedelta(seconds=7)])


class Beats(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = await time_skipping_env()
        self.addAsyncCleanup(self.env.shutdown)
        Busy.log = Path(tempfile.mkdtemp()) / "run.log"
        Busy.log.write_text("cloning\n")
        Busy.began, Busy.go = asyncio.Event(), asyncio.Event()
        self.queue = f"liveness-{uuid.uuid4().hex[:6]}"

    def worker(self, bound: timedelta) -> Worker:
        return Worker(self.env.client, task_queue=self.queue, workflows=[Plain], activities=[quiet, saying],
                      workflow_runner=UnsandboxedWorkflowRunner(), interceptors=[liveness.Liveness(bound)])

    async def pending(self, handle, what: str) -> dict:  # noqa: ANN001
        """Its pending activity's last heartbeat details, once the server has them saying `what`."""
        for _ in range(200):
            described = await handle.describe()
            for p in described.raw_description.pending_activities:
                if p.heartbeat_details.payloads:
                    said = (await self.env.client.data_converter.decode(p.heartbeat_details.payloads))[0]
                    if said["what"] == what:
                        return said
            await asyncio.sleep(0.05)
        self.fail(f"no heartbeat saying {what!r} reached the server")

    async def test_an_activity_that_never_beats_lives_past_its_bound_and_is_scheduled_by_the_one_rule(self):
        async with self.worker(timedelta(seconds=1)):
            handle = await self.env.client.start_workflow("Plain", "quiet", id=f"q-{uuid.uuid4().hex[:6]}",
                                                          task_queue=self.queue)
            await asyncio.wait_for(Busy.began.wait(), 30)
            await self.pending(handle, "quiet")  # its name, and its start: its own last word, not the beat's
            await asyncio.sleep(3)  # real time, three of its bounds: the worker's beats keep it alive
            Busy.go.set()
            self.assertEqual(await handle.result(), "done")
            scheduled = [e.activity_task_scheduled_event_attributes async for e in handle.fetch_history_events()
                         if e.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED]
        self.assertEqual(scheduled[0].heartbeat_timeout.ToTimedelta(), timedelta(seconds=1))
        self.assertEqual(scheduled[0].start_to_close_timeout.ToTimedelta(), liveness.UNTIL_IT_ENDS)

    async def test_a_beat_carries_what_the_activity_says_with_its_logs_last_write(self):
        async with self.worker(timedelta(seconds=2)):
            handle = await self.env.client.start_workflow("Plain", "saying", id=f"s-{uuid.uuid4().hex[:6]}",
                                                          task_queue=self.queue)
            await asyncio.wait_for(Busy.began.wait(), 30)
            said = await self.pending(handle, "running the repo's setup")
            self.assertEqual(said["output_bytes"], len("cloning\n"))
            self.assertEqual(said["at"], liveness.heard("", Busy.log)["at"])  # the log's last write, not the beat's
            Busy.go.set()
            self.assertEqual(await handle.result(), "done")


if __name__ == "__main__":
    unittest.main()
