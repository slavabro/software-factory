"""Production actions: a release rolled out wave by wave (workflows/rollout.py), and the record's requests
(sfactory/deploy/records.py): the factory asks, the product's deployer acts and reports."""

from __future__ import annotations

import unittest
import uuid
from unittest import mock

from temporalio import activity
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker

from factory_runtime.testing import time_skipping_env
from engine.factory import deploy_records, gh
from engine.models import RolloutCheck, RolloutInput, RolloutPlan, RolloutProgress, RolloutWave
from engine.workflows.rollout import RolloutWorkflow, rollout_id


class World:
    """Waves internal, then eu and us; each asked instance runs the release from its second read. `bad` fails, `sick`
    stays unhealthy, `paused` is paused, `undone` is rolled back after it deployed, `unaskable` can't be asked."""

    def __init__(self, bad: str = "", sick: str = "", paused: str = "", undone: str = "", unaskable: str = "",
                 asks: bool = False, soak: int = 30, replaced: str = "", blip: str = "", unknown: str = "",
                 first_asks: bool = False) -> None:
        self.asked: list[str] = []
        self.attempts: dict[str, int] = {}
        self.replaced, self.blip, self.unknown = replaced, blip, unknown
        self.reads: dict[str, int] = {}
        self.ended: list[RolloutProgress] = []
        self.waited: list[int] = []  # the waves that said they wait for a yes (production_waits)
        self.bad, self.sick, self.paused, self.undone, self.unaskable = bad, sick, paused, undone, unaskable
        self.asks, self.soak, self.first_asks = asks, soak, first_asks

    def activities(self) -> list:
        @activity.defn(name="production_plan")
        async def plan(project: str, environment: str) -> RolloutPlan:
            return RolloutPlan(waves=[RolloutWave(instances=["production/internal"], asks=self.first_asks),
                                      RolloutWave(instances=["production/eu", "production/us"], asks=self.asks)],
                               soak_minutes=self.soak)

        @activity.defn(name="production_request")
        async def request(project: str, key: str, version: str, by: str) -> str:
            self.attempts[key] = self.attempts.get(key, 0) + 1
            if key == self.unaskable:
                raise ApplicationError("GitHub said: Resource not accessible (HTTP 403)", non_retryable=True)
            self.asked.append(key)
            return f"id-{key}"  # the record's own id: what the check reads by, whatever the version was (a tag)

        @activity.defn(name="production_check")
        async def check(project: str, key: str, rollout: str) -> RolloutCheck:
            assert rollout == f"id-{key}"
            self.reads[key] = self.reads.get(key, 0) + 1
            if key == self.blip and self.reads[key] == 1:
                raise RuntimeError("GitHub: 502 Bad Gateway")  # a blip: read again, never asked again
            if key == self.replaced:
                return RolloutCheck(outcome="superseded", health="healthy")
            if key == self.unknown and self.reads[key] > 1:
                return RolloutCheck(outcome="deployed", health="unknown")
            if key == self.bad:
                return RolloutCheck(outcome="failed", health="healthy")
            outcome = "deployed" if self.reads[key] > 1 else "running"
            if key == self.undone and self.reads[key] > 3:
                outcome = "superseded"
            return RolloutCheck(outcome=outcome, health="down" if key == self.sick else "healthy",
                                paused="a migration is being checked" if key == self.paused else "")

        @activity.defn(name="production_waits")
        async def waits(project: str, environment: str, progress: RolloutProgress) -> None:
            self.waited.append(progress.wave)

        @activity.defn(name="production_done")
        async def done(project: str, environment: str, progress: RolloutProgress) -> None:
            self.ended.append(progress)

        return [plan, request, check, waits, done]


class RolloutTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = await time_skipping_env()  # the shared data converter
        self.addAsyncCleanup(self.env.shutdown)

    async def start(self, world: World, version: str = "v1.4", yes: int = 1):
        queue = f"rollout-{uuid.uuid4().hex[:6]}"
        worker = Worker(self.env.client, task_queue=queue, workflows=[RolloutWorkflow], activities=world.activities())
        await worker.__aenter__()
        self.addAsyncCleanup(worker.__aexit__, None, None, None)
        return await self.env.client.start_workflow(
            RolloutWorkflow.run, RolloutInput(project="acme/app", environment="production", version=version, by="desk",
                                              yes=yes),
            id=rollout_id("acme/app", f"production-{uuid.uuid4().hex[:6]}"), task_queue=queue)

    async def roll(self, world: World, version: str = "v1.4") -> RolloutProgress:
        handle = await self.start(world, version)
        return await handle.result()

    async def test_waves_go_one_after_another_each_healthy_for_its_soak_and_a_tag_is_followed_by_its_request(self):
        world = World()
        got = await self.roll(world)
        self.assertEqual((got.outcome, got.reached), ("done", ["production/internal", "production/eu",
                                                               "production/us"]))
        self.assertEqual(world.asked, ["production/internal", "production/eu", "production/us"])
        self.assertGreater(world.reads["production/internal"], 30)  # read through its 30 minutes' soak first
        self.assertEqual([p.outcome for p in world.ended], ["done"])  # logged how it ended

    async def test_a_rollout_no_one_asked_for_waits_at_a_first_wave_whose_gate_asks(self):
        world = World(first_asks=True)
        handle = await self.start(world, yes=0)  # started by delivery control: no person's yes yet
        while (await handle.query(RolloutWorkflow.progress)).doing != "waiting":
            await self.env.sleep(60)
        got = await handle.query(RolloutWorkflow.progress)
        self.assertEqual((got.doing, got.wave, world.asked), ("waiting", 1, []))
        await handle.signal(RolloutWorkflow.approve, 1)
        self.assertEqual((await handle.result()).outcome, "done")

    async def test_the_page_reads_a_finished_rollout_from_the_engine(self):
        from engine import production
        world = World()
        queue = f"rollout-{uuid.uuid4().hex[:6]}"
        env_name = f"production-{uuid.uuid4().hex[:6]}"
        worker = Worker(self.env.client, task_queue=queue, workflows=[RolloutWorkflow], activities=world.activities())
        await worker.__aenter__()
        self.addAsyncCleanup(worker.__aexit__, None, None, None)
        handle = await self.env.client.start_workflow(
            RolloutWorkflow.run, RolloutInput(project="acme/app", environment=env_name, version="v1.4", by="desk"),
            id=rollout_id("acme/app", env_name), task_queue=queue)
        await handle.result()
        got = await production.rollout_run(self.env.client, "acme/app", env_name)  # as the Desk reads it, ended
        self.assertEqual((type(got).__name__, got.outcome, got.version), ("RolloutProgress", "done", "v1.4"))
        self.assertIsNone(await production.rollout_run(self.env.client, "acme/app", "never"))

    async def test_where_it_is_is_kept_by_the_server_so_a_page_reads_it_with_no_worker(self):
        world = World(asks=True)
        handle = await self.start(world)
        while (await handle.query(RolloutWorkflow.progress)).doing != "waiting":
            await self.env.sleep(60)
        kept = await (await handle.describe()).memo_value("progress", type_hint=RolloutProgress)
        self.assertEqual(kept, await handle.query(RolloutWorkflow.progress))

    async def test_a_soak_longer_than_the_deploy_deadline_still_finishes(self):
        got = await self.roll(World(soak=180))
        self.assertEqual(got.outcome, "done")

    async def test_a_failed_instance_stops_the_rollout_where_it_is(self):
        got = await self.roll(World(bad="production/eu"))
        self.assertEqual((got.outcome, got.reached), ("failed", ["production/internal"]))
        self.assertIn("production/eu failed", got.says)

    async def test_an_instance_that_never_stays_healthy_stops_the_next_wave(self):
        world = World(sick="production/internal")
        got = await self.roll(world)
        self.assertEqual(got.outcome, "stopped")
        self.assertNotIn("production/eu", world.asked)

    async def test_a_paused_instance_stops_it(self):
        got = await self.roll(World(paused="production/internal"))
        self.assertEqual(got.outcome, "stopped")
        self.assertIn("paused (a migration is being checked)", got.says)

    async def test_an_instance_rolled_back_during_its_soak_stops_it(self):
        world = World(undone="production/internal")
        got = await self.roll(world)
        self.assertEqual(got.outcome, "stopped")
        self.assertIn("no longer runs", got.says)
        self.assertNotIn("production/eu", world.asked)

    async def test_an_instance_that_cant_be_asked_stops_it_with_why_and_is_asked_once(self):
        world = World(unaskable="production/internal")
        got = await self.roll(world)
        self.assertEqual(got.outcome, "stopped")
        self.assertIn("Resource not accessible", got.says)
        self.assertEqual(world.attempts["production/internal"], 1)  # a request is never retried

    async def test_a_read_that_blips_is_read_again_and_the_instance_is_never_asked_twice(self):
        world = World(blip="production/internal")
        got = await self.roll(world)
        self.assertEqual(got.outcome, "done")
        self.assertEqual(world.attempts["production/internal"], 1)

    async def test_an_instance_given_another_release_first_stops_it_at_once(self):
        got = await self.roll(World(replaced="production/internal"))
        self.assertEqual(got.outcome, "stopped")
        self.assertIn("got another release before this one ran", got.says)

    async def test_a_health_that_cant_be_read_is_said_as_such(self):
        got = await self.roll(World(unknown="production/internal"))
        self.assertEqual(got.outcome, "stopped")
        self.assertIn("its health can't be read (production/internal unknown)", got.says)

    async def test_a_wave_with_no_yes_within_a_week_stops(self):
        handle = await self.start(World(asks=True))
        got = await handle.result()
        self.assertEqual(got.outcome, "stopped")
        self.assertIn("had no yes within 7 days", got.says)

    async def test_a_wave_whose_gate_asks_waits_for_a_yes_to_that_wave(self):
        world = World(asks=True)
        handle = await self.start(world)
        while (await handle.query(RolloutWorkflow.progress)).doing != "waiting":
            await self.env.sleep(60)
        waiting = await handle.query(RolloutWorkflow.progress)
        self.assertEqual((waiting.wave, waiting.reached), (2, ["production/internal"]))
        self.assertNotIn("production/eu", world.asked)
        await handle.signal(RolloutWorkflow.approve, 3)  # a yes to another wave is no yes to this one
        await self.env.sleep(600)
        self.assertEqual((await handle.query(RolloutWorkflow.progress)).doing, "waiting")
        await handle.signal(RolloutWorkflow.approve, 2)
        got = await handle.result()
        self.assertEqual(got.outcome, "done")
        self.assertEqual(world.waited, [2])  # said once, where it began to wait: the machine is not held for it


class RecordRequestTest(unittest.TestCase):
    def test_a_request_is_a_deployment_and_pausing_is_the_environments_variable(self):
        calls = []

        def fake(root, *args, method="GET", fields=None, run_=None, body=None):
            calls.append((method, args[0], body))
            if method == "GET":
                raise gh.GhError("GitHub said: Not Found (HTTP 404)")
            return {"id": 7, "sha": "abc1234" + "0" * 33, "url": "https://api.github.com/repos/acme/app/deployments/7"}

        record = deploy_records.GitHubDeployments()
        with mock.patch.object(deploy_records.gh, "api", side_effect=fake):
            made = record.request(".", "production", "abc1234", True, "desk")
            self.assertIsNone(record.paused(".", "production"))
            record.set_paused(".", "production", "a migration is being checked")
            record.set_paused(".", "production", None)
        self.assertEqual(made["id"], "7")
        self.assertTrue(made["url"].endswith("/deployments/7"))
        method, path, body = calls[0]
        self.assertEqual((method, path, body["ref"], body["environment"], body["payload"]),
                         ("POST", "repos/{owner}/{repo}/deployments", "abc1234", "production",
                          {"requested_by": "desk", "rollback": True}))
        self.assertIn(("POST", "repos/{owner}/{repo}/environments/production/variables",
                       {"name": "FACTORY_DEPLOY_PAUSED", "value": "a migration is being checked"}), calls)
        self.assertEqual(calls[-1][0], "DELETE")


if __name__ == "__main__":
    unittest.main()
