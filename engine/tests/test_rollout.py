"""Production actions: a release rolled out wave by wave (workflows/rollout.py), and the record's requests
(sfactory/deploy/records.py): the factory asks, the product's deployer acts and reports."""

from __future__ import annotations

import unittest
import uuid
from unittest import mock

from temporalio import activity
from temporalio.client import WorkflowExecutionStatus
from temporalio.service import RPCError
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker

from factory_runtime.testing import time_skipping_env
from engine import attributes
from engine.factory import deploy_records, gh
from engine.models import RolloutCheck, RolloutInput, RolloutPlan, RolloutProgress, RolloutWave
from engine.workflows.rollout import RolloutWorkflow, rollout_id
from factory_runtime.temporal.liveness import Liveness
from engine.settings import EngineSettings


class World:
    """Waves internal, then eu and us. What the delivery feed holds of each asked instance (watch.py) changes at each of
    its turns, and each turn tells the rollout to look: an asked instance runs the release from the feed's first turn
    after it was asked. `bad` fails, `sick` is held down (its debounced health), `paused` is paused, `undone` is rolled
    back after it deployed, `unaskable` can't be asked and `silent`'s deployer never reports."""

    def __init__(self, bad: str = "", sick: str = "", paused: str = "", undone: str = "", unaskable: str = "",
                 asks: bool = False, soak: int = 30, replaced: str = "", unknown: str = "",
                 first_asks: bool = False, silent: str = "") -> None:
        self.asked: list[str] = []
        self.attempts: dict[str, int] = {}
        self.replaced, self.unknown, self.silent = replaced, unknown, silent
        self.turns: dict[str, int] = {}  # the feed's turns since each instance was asked
        self.reads: dict[str, int] = {}
        self.ended: list[RolloutProgress] = []
        self.shown: list[dict[str, str]] = []  # what the rollout said it asked, at each of the feed's turns
        self.waited: list[int] = []  # the waves that said they wait for a yes (production_waits)
        self.bad, self.sick, self.paused, self.undone, self.unaskable = bad, sick, paused, undone, unaskable
        self.asks, self.soak, self.first_asks = asks, soak, first_asks

    def activities(self) -> list:
        @activity.defn(name="production_request")
        async def request(project: str, key: str, version: str, by: str) -> str:
            self.attempts[key] = self.attempts.get(key, 0) + 1
            if key == self.unaskable:
                raise ApplicationError("GitHub said: Resource not accessible (HTTP 403)", non_retryable=True)
            self.asked.append(key)
            self.turns[key] = 0
            return f"id-{key}"  # the record's own id: what the check reads by, whatever the version was (a tag)

        @activity.defn(name="production_held")
        async def held(project: str, key: str, rollout: str) -> RolloutCheck:
            assert rollout == f"id-{key}"
            self.reads[key] = self.reads.get(key, 0) + 1
            turns = self.turns[key]
            if key == self.silent or not turns:
                return RolloutCheck(outcome="running" if turns else "none", health="healthy")
            if key == self.replaced:
                return RolloutCheck(outcome="superseded", health="healthy")
            if key == self.unknown:
                return RolloutCheck(outcome="deployed", health="unknown")
            if key == self.bad:
                return RolloutCheck(outcome="failed", health="healthy")
            outcome = "deployed"
            if key == self.undone and turns > 3:
                outcome = "superseded"
            return RolloutCheck(outcome=outcome, health="down" if key == self.sick else "healthy",
                                paused="a migration is being checked" if key == self.paused else "")

        @activity.defn(name="production_waits")
        async def waits(project: str, environment: str, progress: RolloutProgress) -> None:
            self.waited.append(progress.wave)

        @activity.defn(name="production_done")
        async def done(project: str, environment: str, progress: RolloutProgress) -> None:
            self.ended.append(progress)

        return [request, held, waits, done]

    def plan(self) -> RolloutPlan:
        """Read with the request, before the rollout starts (production.deploy): it is fixed for the rollout's life."""
        return RolloutPlan(waves=[RolloutWave(instances=["production/internal"], asks=self.first_asks),
                                  RolloutWave(instances=["production/eu", "production/us"], asks=self.asks)],
                           soak_minutes=self.soak, yes_within_days=7)

    def turn(self) -> None:
        """One turn of the delivery feed: what it holds of each asked instance moves on."""
        for key in self.turns:
            self.turns[key] += 1


class RolloutTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = await time_skipping_env(search_attributes=attributes.KEYS)  # the shared data converter
        self.addAsyncCleanup(self.env.shutdown)

    async def start(self, world: World, version: str = "v1.4", yes: int = 1):
        queue = f"rollout-{uuid.uuid4().hex[:6]}"
        worker = Worker(self.env.client, task_queue=queue,
                        interceptors=[Liveness.of(EngineSettings())],  # as engine/worker.py
                        workflows=[RolloutWorkflow], activities=world.activities())
        await worker.__aenter__()
        self.addAsyncCleanup(worker.__aexit__, None, None, None)
        return await self.env.client.start_workflow(
            RolloutWorkflow.run, RolloutInput(project="acme/app", environment="production", version=version, by="desk",
                                              yes=yes, plan=world.plan()),
            id=rollout_id("acme/app", f"production-{uuid.uuid4().hex[:6]}"), task_queue=queue)

    async def roll(self, world: World, version: str = "v1.4") -> RolloutProgress:
        handle = await self.start(world, version)
        return await self.feed(handle, world)

    async def feed(self, handle, world: World) -> RolloutProgress:
        """The delivery feed's turns, a minute apart, each telling the rollout to look, until it ends."""
        await self.turns(handle, world, 10_000)
        return await handle.result()

    async def turns(self, handle, world: World, turns: int) -> None:
        for _ in range(turns):
            if (await handle.describe()).status != WorkflowExecutionStatus.RUNNING:
                break
            await self.env.sleep(60)
            try:
                asked = (await handle.query(RolloutWorkflow.progress)).asked
            except RPCError:
                break
            if asked and asked not in world.shown:
                world.shown.append(asked)
            world.turn()
            try:
                await handle.signal(RolloutWorkflow.look)
            except RPCError:
                break  # it ended meanwhile: nothing waits for a look

    async def test_waves_go_one_after_another_each_healthy_for_its_soak_and_a_tag_is_followed_by_its_request(self):
        world = World()
        got = await self.roll(world)
        self.assertEqual((got.outcome, got.reached), ("done", ["production/internal", "production/eu",
                                                               "production/us"]))
        self.assertEqual(world.asked, ["production/internal", "production/eu", "production/us"])
        # each wave's requests by id, shown while it runs (the feed reads one by id when its listing lost it)
        self.assertEqual(world.shown, [{"production/internal": "id-production/internal"},
                                       {"production/eu": "id-production/eu", "production/us": "id-production/us"}])
        self.assertEqual(got.asked, {})
        self.assertGreater(world.turns["production/internal"], 30)  # the feed's turns went on through its soak
        self.assertEqual([p.outcome for p in world.ended], ["done"])  # logged how it ended

    async def test_a_rollout_no_one_asked_for_waits_at_a_first_wave_whose_gate_asks(self):
        world = World(first_asks=True)
        handle = await self.start(world, yes=0)  # started by delivery control: no person's yes yet
        while (await handle.query(RolloutWorkflow.progress)).doing != "waiting":
            await self.env.sleep(60)
        got = await handle.query(RolloutWorkflow.progress)
        self.assertEqual((got.doing, got.wave, world.asked), ("waiting", 1, []))
        await handle.signal(RolloutWorkflow.approve, 1)
        self.assertEqual((await self.feed(handle, world)).outcome, "done")

    async def test_the_page_reads_a_finished_rollout_from_the_engine(self):
        from engine import production
        world = World()
        queue = f"rollout-{uuid.uuid4().hex[:6]}"
        env_name = f"production-{uuid.uuid4().hex[:6]}"
        worker = Worker(self.env.client, task_queue=queue,
                        interceptors=[Liveness.of(EngineSettings())],  # as engine/worker.py
                        workflows=[RolloutWorkflow], activities=world.activities())
        await worker.__aenter__()
        self.addAsyncCleanup(worker.__aexit__, None, None, None)
        handle = await self.env.client.start_workflow(
            RolloutWorkflow.run, RolloutInput(project="acme/app", environment=env_name, version="v1.4", by="desk",
                                              plan=world.plan()),
            id=rollout_id("acme/app", env_name), task_queue=queue)
        await self.feed(handle, world)
        got = await production.rollout_run(self.env.client, "acme/app", env_name)  # as the Desk reads it, ended
        self.assertEqual((type(got).__name__, got.outcome, got.version), ("RolloutProgress", "done", "v1.4"))
        self.assertIsNone(await production.rollout_run(self.env.client, "acme/app", "never"))

    async def test_nothing_is_read_on_a_clock_and_a_deployer_that_never_reports_is_waited_for_saying_who_and_since(self):
        # No deadline of the factory's own: the deploy's end is its record's to report. Until it does, the rollout
        # says who hasn't reported since when, and a person stops it.
        world = World(silent="production/internal")
        handle = await self.start(world)
        while (await handle.query(RolloutWorkflow.progress)).doing != "deploying":
            await self.env.sleep(1)
        await self.env.sleep(3 * 3600)  # no look: the feed's turns stopped
        self.assertEqual(world.reads["production/internal"], 1)  # read once, when it began to wait: never on a clock
        await self.turns(handle, world, 300)  # five hours of turns, each a look, and still nothing reported
        got = await handle.query(RolloutWorkflow.progress)
        self.assertEqual(got.doing, "deploying")
        self.assertIn("production/internal hasn't reported v1.4 yet", got.says)
        kept = await (await handle.describe()).memo_value("progress", type_hint=RolloutProgress)
        self.assertEqual(kept.says, got.says)  # kept by the server: a page reads who hasn't reported with no worker
        self.assertEqual(world.reads["production/internal"], 301)  # once at the start, then once per look
        await handle.terminate("a person stops it")

    async def test_a_soak_passes_by_its_own_time_with_no_look_in_it(self):
        world = World(soak=180)
        handle = await self.start(world)
        while (await handle.query(RolloutWorkflow.progress)).doing != "soaking":  # one look: internal runs it
            await self.env.sleep(60)
            world.turn()
            await handle.signal(RolloutWorkflow.look)
        reads = world.reads["production/internal"]
        await self.env.sleep(180 * 60 + 60)  # no look in its soak: its minutes end by themselves
        self.assertEqual(world.asked, ["production/internal", "production/eu", "production/us"])
        self.assertEqual(world.reads["production/internal"], reads + 1)  # read once more, when the soak ended
        self.assertEqual((await self.feed(handle, world)).outcome, "done")


    async def test_where_it_is_is_kept_by_the_server_so_a_page_reads_it_with_no_worker(self):
        world = World(asks=True)
        handle = await self.start(world)
        while (await handle.query(RolloutWorkflow.progress)).doing != "waiting":  # the feed's turns, each a look
            await self.env.sleep(60)
            world.turn()
            await handle.signal(RolloutWorkflow.look)
        kept = await (await handle.describe()).memo_value("progress", type_hint=RolloutProgress)
        self.assertEqual(kept, await handle.query(RolloutWorkflow.progress))

    async def test_a_failed_instance_stops_the_rollout_where_it_is(self):
        got = await self.roll(World(bad="production/eu"))
        self.assertEqual((got.outcome, got.reached), ("failed", ["production/internal"]))
        self.assertIn("production/eu failed", got.says)

    async def test_an_instance_held_down_in_its_soak_fails_the_rollout_to_the_person_and_the_next_wave_waits(self):
        world = World(sick="production/internal")
        got = await self.roll(world)
        self.assertEqual(got.outcome, "failed")
        self.assertIn("production/internal is down in its soak", got.says)
        self.assertNotIn("production/eu", world.asked)
        self.assertEqual([p.outcome for p in world.ended], ["failed"])  # said where a person reads it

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

    async def test_an_instance_given_another_release_first_stops_it_at_once(self):
        got = await self.roll(World(replaced="production/internal"))
        self.assertEqual(got.outcome, "stopped")
        self.assertIn("got another release before this one ran", got.says)

    async def test_a_health_that_cant_be_read_is_no_fall_the_feed_says_why_it_cant(self):
        got = await self.roll(World(unknown="production/internal"))
        self.assertEqual(got.outcome, "done")

    async def test_a_wave_nobody_answers_waits_until_its_policys_days_then_stops_saying_why(self):
        world = World(asks=True)
        handle = await self.start(world)
        while (await handle.query(RolloutWorkflow.progress)).doing != "waiting":
            await self.env.sleep(60)
            world.turn()
            await handle.signal(RolloutWorkflow.look)
        waiting = await handle.query(RolloutWorkflow.progress)
        self.assertRegex(waiting.says, r"waits for your yes until \d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC")
        await self.env.sleep(6 * 86400)  # before the plan's yes_within_days runs out: still waiting
        self.assertEqual((await handle.query(RolloutWorkflow.progress)).doing, "waiting")
        got = await self.feed(handle, world)
        self.assertEqual(got.outcome, "stopped")
        self.assertIn("had no yes within 7 days ([deploy] yes_within_days)", got.says)

    async def test_a_wave_whose_gate_asks_waits_for_a_yes_to_that_wave(self):
        world = World(asks=True)
        handle = await self.start(world)
        while (await handle.query(RolloutWorkflow.progress)).doing != "waiting":
            await self.env.sleep(60)
            world.turn()
            await handle.signal(RolloutWorkflow.look)
        waiting = await handle.query(RolloutWorkflow.progress)
        self.assertEqual((waiting.wave, waiting.reached), (2, ["production/internal"]))
        self.assertNotIn("production/eu", world.asked)
        await handle.signal(RolloutWorkflow.approve, 3)  # a yes to another wave is no yes to this one
        await self.env.sleep(600)
        self.assertEqual((await handle.query(RolloutWorkflow.progress)).doing, "waiting")
        await handle.signal(RolloutWorkflow.approve, 2)
        got = await self.feed(handle, world)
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

    def test_a_rollout_is_read_by_its_id_whatever_came_after_it(self):
        """By id, never found among the newest few: one deployment and its statuses; one of another environment, or
        one GitHub doesn't have, is none."""
        sha = "abc1234" + "0" * 33

        def fake(root, path, method="GET", **_):
            if path.endswith("/deployments/7"):
                return {"id": 7, "sha": sha, "environment": "production/eu", "created_at": "2026-12-06T10:00:00Z"}
            if path.endswith("/deployments/8"):
                return {"id": 8, "sha": sha, "environment": "staging/default", "created_at": "2026-12-06T10:00:00Z"}
            if "/deployments/7/statuses" in path:
                return [{"state": "success", "created_at": "2026-12-06T10:05:00Z", "description": "out"}]
            if "/pulls" in path:
                return []
            raise gh.GhError("GitHub said: Not Found (HTTP 404)")

        record = deploy_records.GitHubDeployments()
        with mock.patch.object(deploy_records.gh, "api", side_effect=fake):
            got = record.rollout(".", "production/eu", "7")
            self.assertEqual((got.id, got.outcome, got.version), ("7", "deployed", sha))
            self.assertIsNone(record.rollout(".", "production/eu", "8"))  # another environment's
            self.assertIsNone(record.rollout(".", "production/eu", "9"))  # none such


if __name__ == "__main__":
    unittest.main()
