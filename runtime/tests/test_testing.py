"""The test kit builds workers the way production does, and lets a test override that."""

import asyncio
import os
import sys
import unittest
import unittest.mock
import uuid
from datetime import timedelta
from pathlib import Path

from temporalio.api.enums.v1 import EventType
from temporalio.worker import UnsandboxedWorkflowRunner
from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner

from factory_runtime.temporal import BASE_PASSTHROUGH_MODULES, STRICT_IMPORT_POLICY, TemporalSettings, WorkerDefinition
from factory_runtime.temporal.liveness import Liveness
from factory_runtime.testing import TEST_PASSTHROUGH_MODULES, local_env, make_worker
from tests.workflows import LostWorker, PriceOrder, price


class FakeClient:
    """Enough of a Client for Worker.__init__: the worker reads its service client and config but connects later."""


class MakeWorkerTest(unittest.TestCase):
    def build(self, **kwargs):
        captured = {}

        def fake_worker(client, **kw):
            captured.update(kw)
            return "worker"

        with unittest.mock.patch("factory_runtime.testing.Worker", fake_worker):
            make_worker(FakeClient(), task_queue="q", workflows=[PriceOrder], activities=[price], **kwargs)
        return captured

    def test_production_runner_with_strict_policy_and_test_modules(self):
        runner = self.build(passthrough=["myproduct.models"])["workflow_runner"]
        self.assertIsInstance(runner, SandboxedWorkflowRunner)
        modules = runner.restrictions.passthrough_modules
        self.assertTrue({*BASE_PASSTHROUGH_MODULES, *TEST_PASSTHROUGH_MODULES, "myproduct.models"} <= modules)
        self.assertEqual(runner.restrictions.import_notification_policy, STRICT_IMPORT_POLICY)

    def test_an_explicit_runner_wins(self):
        mine = UnsandboxedWorkflowRunner()
        self.assertIs(self.build(workflow_runner=mine)["workflow_runner"], mine)

    def test_every_worker_carries_the_one_liveness_rule_and_one_given_is_kept(self):
        [rule] = [i for i in self.build()["interceptors"] if isinstance(i, Liveness)]
        self.assertEqual(rule.heartbeat_timeout, timedelta(seconds=TemporalSettings.heartbeat_timeout_seconds))
        mine = Liveness(timedelta(seconds=7))
        self.assertEqual(self.build(interceptors=[mine])["interceptors"], [mine])


class DefinitionLivenessTest(unittest.TestCase):
    def test_a_definitions_worker_and_replayer_carry_the_rule_at_its_settings_bound(self):
        settings = TemporalSettings(task_queue="q", heartbeat_timeout_seconds=7)
        definition = WorkerDefinition(task_queues=("q",), workflows=(PriceOrder,), settings=settings)
        [rule] = definition._liveness()
        self.assertEqual(rule.heartbeat_timeout, timedelta(seconds=7))
        given = Liveness(timedelta(seconds=9))
        self.assertEqual(WorkerDefinition(task_queues=("q",), workflows=(PriceOrder,), interceptors=(given,))
                         ._liveness(), [])  # the definition's own is the one
        self.assertEqual([type(i) for i in definition.replayer().config()["interceptors"]], [Liveness])

    def test_the_bound_is_a_setting_read_from_the_environment(self):
        with unittest.mock.patch.dict(os.environ, {"TEMPORAL_TASK_QUEUE": "q", "TEMPORAL_HEARTBEAT_TIMEOUT_SECONDS": "7"}):
            self.assertEqual(TemporalSettings.from_env().heartbeat_timeout_seconds, 7)


# A worker that serves `hang` and nothing else, in a process of its own so the test can kill it: no shutdown, no
# goodbye, its beats just stop.
CHILD = """
import asyncio, sys
from temporalio import activity
from temporalio.client import Client
from factory_runtime.temporal.converter import data_converter
from factory_runtime.testing import make_worker

@activity.defn(name="hang")
async def hang() -> None:
    print("started", flush=True)
    await asyncio.Event().wait()

async def main() -> None:
    client = await Client.connect(sys.argv[1], data_converter=data_converter())
    async with make_worker(client, task_queue=sys.argv[2], activities=[hang]):
        print("serving", flush=True)
        await asyncio.Event().wait()

asyncio.run(main())
"""


class DeadWorkerTest(unittest.IsolatedAsyncioTestCase):
    """A worker the runtime builds beats for its activity with no code of the activity's own, and when it dies the
    activity goes to its retry policy within the bound: never pending for the rest of UNTIL_IT_ENDS."""

    BOUND = 2  # the test's liveness bound (seconds): short, so a death is seen quickly

    async def asyncSetUp(self):
        self.env = await local_env()
        self.addAsyncCleanup(self.env.shutdown)

    async def child(self, queue: str) -> asyncio.subprocess.Process:
        env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(Path(__file__).resolve().parents[1]),
                                                             os.environ.get("PYTHONPATH", "")])}
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", CHILD, self.env.client.service_client.config.target_host, queue,
            stdout=asyncio.subprocess.PIPE, env=env)
        self.addAsyncCleanup(self.reap, proc)
        return proc

    @staticmethod
    async def reap(proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()

    async def test_a_killed_workers_activity_is_lost_within_the_bound_not_left_pending(self):
        tag = uuid.uuid4().hex[:6]
        queue = f"q-{tag}"  # the workflow's own: its activities run here, on the child's worker
        rule = Liveness.of(TemporalSettings(task_queue=queue, heartbeat_timeout_seconds=self.BOUND))
        proc = await self.child(queue)
        self.assertEqual(await asyncio.wait_for(proc.stdout.readline(), 60), b"serving\n")
        async with make_worker(self.env.client, task_queue=queue, workflows=[LostWorker], interceptors=[rule]):
            handle = await self.env.client.start_workflow(LostWorker.run, id=f"lost-{tag}", task_queue=queue)
            self.assertEqual(await asyncio.wait_for(proc.stdout.readline(), 60), b"started\n")
            await asyncio.sleep(self.BOUND * 2)  # real time, past its bound: the worker's beats keep it alive
            self.assertIsNone((await handle.describe()).close_time)
            proc.kill()
            await proc.wait()
            self.assertEqual(await asyncio.wait_for(handle.result(), 60), "lost: HEARTBEAT")
            scheduled = await self.scheduled(handle)
        self.assertEqual(scheduled.heartbeat_timeout.ToTimedelta(), timedelta(seconds=self.BOUND))

    async def test_an_activity_sent_to_another_queue_keeps_the_times_its_caller_gave(self):
        """The rule vouches only for beats on its own worker: another queue's worker may not beat."""
        tag = uuid.uuid4().hex[:6]
        queue = f"q-{tag}"
        rule = Liveness.of(TemporalSettings(task_queue=queue, heartbeat_timeout_seconds=self.BOUND))
        async with make_worker(self.env.client, task_queue=queue, workflows=[LostWorker], interceptors=[rule]):
            handle = await self.env.client.start_workflow(LostWorker.run, f"other-{tag}", id=f"else-{tag}",
                                                          task_queue=queue)
            scheduled = await self.scheduled(handle)
            await handle.terminate()
        self.assertEqual(scheduled.heartbeat_timeout.ToTimedelta(), timedelta(0))
        self.assertEqual(scheduled.task_queue.name, f"other-{tag}")

    async def scheduled(self, handle):  # noqa: ANN001
        """Its activity's scheduled event, once the server has it."""
        for _ in range(600):
            found = [e.activity_task_scheduled_event_attributes async for e in handle.fetch_history_events()
                     if e.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED]
            if found:
                return found[0]
            await asyncio.sleep(0.05)
        self.fail("no activity was scheduled")


if __name__ == "__main__":
    unittest.main()
