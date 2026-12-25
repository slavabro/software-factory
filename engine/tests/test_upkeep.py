"""The engine's own upkeep leaves an old build at a deploy (engine/workflows/__init__.py, UPKEEP; ops.move_upkeep,
ops.wait_drained), against a real local Temporal server with two Pinned workers: a feed continues as new onto the
new build, a scheduled pass ends on the old one, and then nothing holds the old build. A feed outlives a read that
fails. Stand-in activities say which build ran them."""

from __future__ import annotations

import asyncio
import unittest
import uuid
from collections.abc import Awaitable, Callable
from unittest import mock

from temporalio import activity
from temporalio.api.enums.v1 import VersioningBehavior, WorkflowExecutionStatus
from temporalio.api.common.v1 import WorkflowExecution
from temporalio.api.workflowservice.v1 import (DescribeWorkerDeploymentRequest, DescribeWorkflowExecutionRequest,
                                              PauseWorkflowExecutionRequest)
from temporalio.client import Client
from temporalio.exceptions import ApplicationError
from temporalio.service import RPCError
from temporalio.worker import Worker

from factory_runtime.temporal import data_converter
from factory_runtime.testing import local_env
from engine import ops
from engine.models import CiControlResult, FeedRef, FeedResult, FeedState
from engine.settings import DEPLOYMENT, NAMESPACE, TASK_QUEUE, EngineSettings
from engine.worker import make_worker
from engine.workflows import CiControl, FeedWorkflow


async def eventually(check: Callable[[], Awaitable[bool]], what: str, tries: int = 150) -> None:
    for _ in range(tries):
        if await check():
            return
        await asyncio.sleep(0.2)
    raise AssertionError(f"never: {what}")


class UpkeepMovesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = await local_env(namespace=NAMESPACE, data_converter=data_converter(),
                                   dev_server_extra_args=["--dynamic-config-value", "frontend.WorkflowPauseEnabled=true"])
        self.addAsyncCleanup(self.env.shutdown)
        self.client: Client = self.env.client
        self.settings = EngineSettings()
        self.reads: list[str] = []  # the build of each feed read, in order
        self.stales: list[list[list[str]]] = []  # the readings each read was told are stale
        self.fail_reads = 0  # reads still to fail
        self.ci_go = asyncio.Event()
        tag = uuid.uuid4().hex[:6]
        self.b1, self.b2 = f"test-{tag}-1", f"test-{tag}-2"

    def worker(self, build: str) -> Worker:
        @activity.defn(name="feed_read")
        async def feed_read(state: FeedState) -> FeedResult:
            self.reads.append(build)
            self.stales.append(state.stale)
            if self.fail_reads:
                self.fail_reads -= 1
                raise ApplicationError(".factory.toml: unknown section [x]", non_retryable=True)
            return FeedResult(ok=True, message=f"read on {build}")

        @activity.defn(name="ci_control")
        async def ci_control() -> CiControlResult:
            await self.ci_go.wait()
            return CiControlResult()

        return make_worker(self.client, self.settings, build=build, activities=[feed_read, ci_control])

    async def current(self, build: str) -> None:
        for _ in range(50):  # the version exists once its worker has polled
            try:
                await ops.set_current(self.client, self.settings, build)
                return
            except Exception:  # noqa: BLE001
                await asyncio.sleep(0.2)
        self.fail(f"build {build} never became current")

    async def on_build(self, workflow_id: str) -> tuple[str, int]:
        info = (await self.client.get_workflow_handle(workflow_id).describe()).raw_description.workflow_execution_info
        return info.versioning_info.deployment_version.build_id, info.versioning_info.behavior

    async def test_a_deploy_moves_the_upkeep_and_then_nothing_holds_the_old_build(self):
        feed = FeedRef(repo="/nowhere", project_id="o/r", pull_seconds=3600)
        async with self.worker(self.b1):
            await self.current(self.b1)
            await self.client.start_workflow(FeedWorkflow.run, FeedState(ref=feed), id=feed.workflow_id,
                                             task_queue=TASK_QUEUE)
            ci = await self.client.start_workflow(CiControl.run, id="ci/control-run", task_queue=TASK_QUEUE)

            async def read_on(build: str) -> bool:
                return build in self.reads

            await eventually(lambda: read_on(self.b1), "the feed read on the first build")
            async with self.worker(self.b2):
                await self.current(self.b2)

                async def held() -> bool:
                    s = await ops.build_status(self.client, self.b1)
                    return (s.pinned, s.upkeep) == (2, 2)

                await eventually(held, "the old build held by the feed and a CI pass, both upkeep")
                status = await ops.build_status(self.client, self.b1)
                self.assertTrue(status.held_by_upkeep)
                self.assertFalse(status.may_stop)

                self.assertEqual(await ops.move_upkeep(self.client),
                                 [f"moving {feed.workflow_id} from build {self.b1} to {self.b2}"])
                await eventually(lambda: read_on(self.b2), "the feed read on the new build")

                async def moved() -> bool:
                    return (await self.on_build(feed.workflow_id))[0] == self.b2

                await eventually(moved, "the feed's new run on the new build")
                self.assertEqual(await self.on_build(feed.workflow_id),
                                 (self.b2, VersioningBehavior.VERSIONING_BEHAVIOR_PINNED))
                self.assertEqual(await ops.move_upkeep(self.client), [])  # on the current build: left alone

                waiting = asyncio.create_task(ops.wait_drained(self.client, [self.b1], patience=60, every=0.2,
                                                               grace=0))
                await asyncio.sleep(1)
                self.assertFalse(waiting.done())  # the CI pass still runs on the old build: waited for
                self.ci_go.set()
                await ci.result()
                drained = (await asyncio.wait_for(waiting, 60))[self.b1]
                self.assertTrue(drained.may_stop)
                self.assertEqual((drained.pinned, drained.upkeep), (0, 0))

                current = await ops.build_status(self.client, self.b2)
                self.assertFalse(current.may_stop)  # the current build never stops

    async def test_a_paused_run_holds_its_build(self):
        async with self.worker(self.b1):
            await self.current(self.b1)
            ci = await self.client.start_workflow(CiControl.run, id="ci/control-run", task_queue=TASK_QUEUE)

            async def started() -> bool:
                return (await ops.build_status(self.client, self.b1)).pinned == 1

            await eventually(started, "the pass pinned to the first build")
            await self.client.workflow_service.pause_workflow_execution(PauseWorkflowExecutionRequest(
                namespace=NAMESPACE, workflow_id=ci.id, reason="test", identity="test"))

            async def paused() -> bool:
                described = await self.client.workflow_service.describe_workflow_execution(  # the SDK's own
                    DescribeWorkflowExecutionRequest(namespace=NAMESPACE,  # describe can't name Paused yet
                                                     execution=WorkflowExecution(workflow_id=ci.id)))
                status = described.workflow_execution_info.status
                return status == WorkflowExecutionStatus.WORKFLOW_EXECUTION_STATUS_PAUSED

            await eventually(paused, "the pass paused")
            async with self.worker(self.b2):
                await self.current(self.b2)
                status = (await ops.wait_drained(self.client, [self.b1], patience=2, every=0.2, grace=0))[self.b1]
                self.assertEqual(status.pinned, 1)  # paused is open: it holds the build
                self.assertFalse(status.may_stop)
            self.ci_go.set()

    async def test_a_build_replaced_moments_ago_is_not_trusted_until_the_grace_is_over(self):
        async with self.worker(self.b1):
            await self.current(self.b1)
            async with self.worker(self.b2):
                await self.current(self.b2)
                status = await ops.build_status(self.client, self.b1)  # the real grace: minutes
                self.assertEqual((status.pinned, status.settled, status.settling, status.may_stop),
                                 (0, False, True, False))
                started = asyncio.get_running_loop().time()
                status = (await ops.wait_drained(self.client, [self.b1], patience=30, every=0.2, grace=2))[self.b1]
                self.assertTrue(status.may_stop)  # waited out the grace, then free
                self.assertGreaterEqual(asyncio.get_running_loop().time() - started, 1)

    async def test_a_feed_outlives_a_read_that_fails(self):
        feed = FeedRef(repo="/nowhere", project_id="o/f", pull_seconds=3600)
        self.fail_reads = 1
        async with self.worker(self.b1):
            await self.current(self.b1)
            handle = await self.client.start_workflow(FeedWorkflow.run, FeedState(ref=feed), id=feed.workflow_id,
                                                      task_queue=TASK_QUEUE)

            async def said_failed() -> bool:
                status = await handle.query(FeedWorkflow.status)
                return status["ok"] is False

            await eventually(said_failed, "the failed read said")
            self.assertIn("unknown section [x]", (await handle.query(FeedWorkflow.status))["message"])
            await handle.signal(FeedWorkflow.poke)

            async def read_again() -> bool:
                return (await handle.query(FeedWorkflow.status))["ok"] is True

            await eventually(read_again, "the next read")
            await handle.signal(FeedWorkflow.stale, [["deploy.record", "o/f"]])  # a pushed event: what it changed
            await handle.signal(FeedWorkflow.poke)

            async def read_stale() -> bool:
                return len(self.stales) >= 3

            await eventually(read_stale, "the pushed read")
            self.assertEqual(self.stales, [[], [], [["deploy.record", "o/f"]]])  # told once, to the read after it
            described = await handle.describe()
            self.assertEqual(described.raw_description.workflow_execution_info.status,
                             WorkflowExecutionStatus.WORKFLOW_EXECUTION_STATUS_RUNNING)


FAST = [  # the server's drainage re-check and its memory of a stopped worker's polls, in seconds, not minutes
    "--dynamic-config-value", 'matching.wv.VersionDrainageStatusRefreshInterval="1s"',
    "--dynamic-config-value", 'matching.wv.VersionDrainageStatusVisibilityGracePeriod="1s"',
    "--dynamic-config-value", 'matching.PollerHistoryTTL="3s"',
]


class ForgetVersionsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = await local_env(namespace=NAMESPACE, data_converter=data_converter(), dev_server_extra_args=FAST)
        self.addAsyncCleanup(self.env.shutdown)
        self.client: Client = self.env.client
        self.settings = EngineSettings()

    async def current(self, build: str) -> None:
        for _ in range(50):
            try:
                await ops.set_current(self.client, self.settings, build)
                return
            except Exception:  # noqa: BLE001
                await asyncio.sleep(0.2)
        self.fail(f"build {build} never became current")

    async def versions(self) -> list[str]:
        try:
            d = await self.client.workflow_service.describe_worker_deployment(
                DescribeWorkerDeploymentRequest(namespace=NAMESPACE, deployment_name=DEPLOYMENT))
        except RPCError:  # no worker has polled yet
            return []
        return sorted(v.deployment_version.build_id for v in d.worker_deployment_info.version_summaries)

    async def test_the_servers_records_of_old_builds_go_once_drained_and_unpolled_never_the_current_or_installed(self):
        for build in ("never", "kept"):  # workers that polled, never current: one no longer installed, one still is
            async with make_worker(self.client, self.settings, build=build, activities=[]):
                for _ in range(50):
                    if build in await self.versions():
                        break
                    await asyncio.sleep(0.2)
        async with make_worker(self.client, self.settings, build="old", activities=[]):
            await self.current("old")
            async with make_worker(self.client, self.settings, build="new", activities=[]):
                await self.current("new")
                await asyncio.sleep(0.5)
            got = await ops.forget_versions(self.client, {"kept"})
            self.assertIn("old", got.kept)  # just replaced, its worker polling: refused, kept for a later upgrade
            self.assertNotIn("new", got.deleted + got.kept)  # the current build is never touched
            deleted = set(got.deleted)
        for _ in range(60):  # workers gone: each goes once drained and no longer polled, in no set order
            got = await ops.forget_versions(self.client, {"kept"})
            deleted |= set(got.deleted)
            if {"never", "old"} <= deleted:
                break
            await asyncio.sleep(1)
        self.assertEqual(deleted, {"never", "old"})
        self.assertEqual(await self.versions(), ["kept", "new"])
        self.assertEqual(await ops.forget_versions(self.client, {"kept"}), ops.Forgotten((), ()))


class WaitDrainedTest(unittest.IsolatedAsyncioTestCase):
    async def statuses(self, *seq: ops.BuildStatus) -> tuple[ops.BuildStatus, int]:
        calls = iter(seq)
        seen = 0

        async def build_status(client: Client, build: str, grace: float) -> ops.BuildStatus:
            nonlocal seen
            seen += 1
            return next(calls)

        with mock.patch.object(ops, "build_status", build_status):
            got = await ops.wait_drained(mock.Mock(), ["b1"], patience=30, every=0)
        return got["b1"], seen

    async def test_only_upkeep_is_waited_for(self):
        upkeep = ops.BuildStatus("b1", True, False, pinned=1, upkeep=1)
        done = ops.BuildStatus("b1", True, False)
        self.assertEqual(await self.statuses(upkeep, upkeep, done), (done, 3))

    async def test_a_persons_or_a_flows_run_is_not_waited_for(self):
        flow = ops.BuildStatus("b1", True, False, pinned=2, upkeep=1)  # one is a flow's run: it ends when it ends
        self.assertEqual(await self.statuses(flow), (flow, 1))
        self.assertFalse(flow.may_stop)
        current = ops.BuildStatus("b1", True, True)
        self.assertEqual(await self.statuses(current), (current, 1))
        self.assertFalse(current.may_stop)
        self.assertTrue(ops.BuildStatus("b1", False, False).may_stop)  # never ran: nothing to wait for

    async def test_a_build_replaced_moments_ago_is_waited_for(self):
        settling = ops.BuildStatus("b1", True, False, settled=False)
        done = ops.BuildStatus("b1", True, False)
        self.assertEqual(await self.statuses(settling, done), (done, 2))

    async def test_builds_share_one_deadline(self):
        held = ops.BuildStatus("b", True, False, pinned=1, upkeep=1)

        async def build_status(client: Client, build: str, grace: float) -> ops.BuildStatus:
            return held

        started = asyncio.get_running_loop().time()
        with mock.patch.object(ops, "build_status", build_status):
            got = await ops.wait_drained(mock.Mock(), ["b1", "b2", "b3"], patience=1, every=0.1)
        self.assertLess(asyncio.get_running_loop().time() - started, 2)  # in parallel, not 1 s each
        self.assertEqual(set(got), {"b1", "b2", "b3"})

    def test_the_patience_is_the_longest_upkeep_run_and_a_minute(self):
        import sys
        from engine.workflows import UPKEEP, UPKEEP_LONGEST

        longest = [sys.modules[w.__module__].LONGEST for w in UPKEEP]
        self.assertEqual(UPKEEP_LONGEST, max(longest))
        self.assertEqual(ops.upkeep_patience(), UPKEEP_LONGEST.total_seconds() + 60)


if __name__ == "__main__":
    unittest.main()
