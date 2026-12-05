"""Production actions: a release rolled out wave by wave (workflows/rollout.py), and the record's requests
(sfactory/deploy/records.py): the factory asks, the product's deployer acts and reports."""

from __future__ import annotations

import unittest
import uuid
from unittest import mock

from temporalio import activity
from temporalio.worker import Worker

from factory_runtime.testing import time_skipping_env
from engine.factory import deploy_records, gh
from engine.models import RolloutCheck, RolloutInput, RolloutPlan, RolloutResult, RolloutWave
from engine.workflows.rollout import RolloutWorkflow


class World:
    """Two waves; each instance runs the release from the second read; `bad` fails, `sick` stays unhealthy."""

    def __init__(self, bad: str = "", sick: str = "") -> None:
        self.asked: list[str] = []
        self.reads: dict[str, int] = {}
        self.bad, self.sick = bad, sick

    def activities(self) -> list:
        @activity.defn(name="production_plan")
        async def plan(project: str, environment: str) -> RolloutPlan:
            return RolloutPlan(waves=[RolloutWave(instances=["production/internal"], record_names=["internal"]),
                                      RolloutWave(instances=["production/eu", "production/us"],
                                                  record_names=["eu", "us"])], soak_minutes=30)

        @activity.defn(name="production_request")
        async def request(project: str, key: str, version: str, by: str) -> str:
            self.asked.append(key)
            return f"https://example/{key}"

        @activity.defn(name="production_check")
        async def check(project: str, key: str, version: str) -> RolloutCheck:
            self.reads[key] = self.reads.get(key, 0) + 1
            if key == self.bad:
                return RolloutCheck(outcome="failed", health="healthy")
            outcome = "deployed" if self.reads[key] > 1 else "running"
            return RolloutCheck(outcome=outcome, health="down" if key == self.sick else "healthy")

        return [plan, request, check]


class RolloutTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = await time_skipping_env()  # the shared data converter
        self.addAsyncCleanup(self.env.shutdown)

    async def roll(self, world: World) -> RolloutResult:
        queue = f"rollout-{uuid.uuid4().hex[:6]}"
        async with Worker(self.env.client, task_queue=queue, workflows=[RolloutWorkflow],
                          activities=world.activities()):
            return await self.env.client.execute_workflow(
                RolloutWorkflow.run, RolloutInput(project="acme/app", environment="production", version="abc1234",
                                                  by="desk"),
                id=f"rollout-{uuid.uuid4().hex[:6]}", task_queue=queue, result_type=RolloutResult)

    async def test_waves_go_one_after_another_each_healthy_for_its_soak(self):
        world = World()
        got = await self.roll(world)
        self.assertEqual((got.outcome, got.reached), ("done", ["production/internal", "production/eu",
                                                               "production/us"]))
        self.assertEqual(world.asked, ["production/internal", "production/eu", "production/us"])
        self.assertGreater(world.reads["production/internal"], 30)  # read through its 30 minutes' soak first

    async def test_a_failed_instance_stops_the_rollout_where_it_is(self):
        world = World(bad="production/eu")
        got = await self.roll(world)
        self.assertEqual((got.outcome, got.reached), ("failed", ["production/internal"]))
        self.assertIn("production/eu failed", got.says)

    async def test_an_instance_that_never_stays_healthy_stops_the_next_wave(self):
        world = World(sick="production/internal")
        got = await self.roll(world)
        self.assertEqual(got.outcome, "stopped")
        self.assertNotIn("production/eu", world.asked)  # the next wave was never asked


class RecordRequestTest(unittest.TestCase):
    def test_a_request_is_a_deployment_and_pausing_is_the_environments_variable(self):
        calls = []

        def fake(root, *args, method="GET", fields=None, run_=None, body=None):
            calls.append((method, args[0], body))
            if method == "GET":
                raise gh.GhError("GitHub said: Not Found (HTTP 404)")
            return {"url": "https://api.github.com/repos/acme/app/deployments/7"}

        record = deploy_records.GitHubDeployments()
        with mock.patch.object(deploy_records.gh, "api", side_effect=fake):
            url = record.request(".", "production", "abc1234", True, "desk")
            self.assertIsNone(record.paused(".", "production"))
            record.set_paused(".", "production", "a migration is being checked")
            record.set_paused(".", "production", None)
        self.assertTrue(url.endswith("/deployments/7"))
        method, path, body = calls[0]
        self.assertEqual((method, path, body["ref"], body["environment"], body["payload"]),
                         ("POST", "repos/{owner}/{repo}/deployments", "abc1234", "production",
                          {"requested_by": "desk", "rollback": True}))
        self.assertIn(("POST", "repos/{owner}/{repo}/environments/production/variables",
                       {"name": "FACTORY_DEPLOY_PAUSED", "value": "a migration is being checked"}), calls)
        self.assertEqual(calls[-1][0], "DELETE")


if __name__ == "__main__":
    unittest.main()
