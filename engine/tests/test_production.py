"""The Production pages and reads: every product's instances, releases and health, from its record (engine/production.py)."""

from __future__ import annotations

import asyncio
import os
import unittest
from unittest import mock
from urllib.parse import urlencode

from engine import api, production, registry
from engine import settings as settings_mod
from engine.factory import install
from engine.readings import Readings
from tests.repo_fixture import make_repo
from tests.test_desk import Isolated, Served

DEPLOY = '''
[deploy]
record = "factory-engine"
order = ["production"]
[deploy.environments.production.instances.default]
places = [{ kind = "machine", machine = "home-mbp" }]
record_name = "engine"
'''


class ProductionTest(unittest.TestCase, Isolated, Served):
    def setUp(self):
        self.isolate(self)
        self.repo, _, tmp = make_repo("true", DEPLOY)
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.environ.pop, "FACTORY_ENGINE_STATE", None)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nserver_port = 1\nmachine = "home-mbp"\n')
        self.settings = settings_mod.load()
        for build, commit in (("b-old", "1111111aaaaa"), ("b-new", "2222222bbbbb")):
            (install.BUILDS / build).mkdir(parents=True)
            (install.BUILDS / build / install.COMMIT).write_text(commit + "\n")
        install.CURRENT.write_text("b-new")
        registry.machines(self.settings)
        registry.set_machine(self.settings, "home-mbp", label="Home MacBook Pro")
        self.serve(self)
        self.sign_in()

    def test_a_product_shows_where_it_runs_what_it_runs_and_its_rollouts(self):
        prod = production.read(self.settings, Readings(background=False))
        [p] = prod.products
        [v] = p.instances
        self.assertEqual((p.project, v.running.version, v.running.outcome), ("local/demo", "2222222bbbbb", "deployed"))
        status, _, page = self.get("/production")
        self.assertEqual(status, 200)
        self.assertIn("Home MacBook Pro", page)  # the fleet's name for the machine, never its id or "this machine"
        self.assertIn("2222222", page)
        self.assertIn("no health check in [deploy]", page)
        self.assertIn("1 product: demo&#x27;s health isn&#x27;t checked.", page)  # not "unknown": none is declared
        self.assertIn('data-live', page)
        status, _, page = self.get("/production/project?project=local/demo")
        self.assertEqual(status, 200)
        self.assertIn("Production runs 2222222 on Home MacBook Pro, its health isn&#x27;t checked.", page)
        self.assertIn("Replaced since", page)  # the older build, superseded
        self.assertNotIn("shares its machine with the factory", page)  # the engine IS the control plane's
        self.assertEqual(self.get("/production/project?project=nobody/else")[0], 404)

    def test_the_api_reads_production_with_each_readings_age(self):
        ctx = api.Ctx(self.settings, "cli", lambda op: None)
        data = api.run(api.READS["production"], ctx, {})
        rollouts = data["products"][0]["instances"][0]["rollouts"]
        self.assertEqual((rollouts["reading"]["source"], rollouts["value"][0]["outcome"]),
                         ("the deploy record", "deployed"))


if __name__ == "__main__":
    unittest.main()


ASKED = '''
[deploy]
record = "github-deployments"
deployer = "requests"
order = ["production"]
[deploy.environments.production]
waves = [["internal"], ["eu"]]
[deploy.environments.production.instances.internal]
places = [{ kind = "machine", machine = "home-mbp" }]
[deploy.environments.production.instances.eu]
places = [{ kind = "machine", machine = "home-mbp" }]
gate = "ask"
'''


def rollout(version: str, outcome: str, day: int, rid: str = "") -> object:
    from engine.factory import deploy_model
    return deploy_model.Rollout(version=version * 6, started=f"2026-12-0{day}T10:00:00+00:00", outcome=outcome,
                                id=rid or f"{version}{day}")


class Record:
    """A record that takes requests, kept in memory: its rollouts per environment, its pauses, what it was asked."""

    takes_requests = True

    def __init__(self) -> None:
        self.kept = {"production/internal": [rollout("3333333", "deployed", 4), rollout("2222222", "superseded", 3),
                                             rollout("1111111", "superseded", 2)],
                     "production/eu": [rollout("2222222", "deployed", 3)]}
        self.pauses: dict[str, str] = {}
        self.asked: list[tuple[str, str, bool]] = []

    def rollouts(self, root, record_name, limit):
        return self.kept.get(record_name, [])

    def request(self, root, record_name, version, rollback, by):
        self.asked.append((record_name, version, rollback))
        return {"id": "9", "commit": version, "url": "https://example/deployments/9"}

    def paused(self, root, record_name):
        return self.pauses.get(record_name)

    def set_paused(self, root, record_name, reason):
        if reason is None:
            self.pauses.pop(record_name, None)
        else:
            self.pauses[record_name] = reason


class ProductionActionsTest(unittest.TestCase, Isolated, Served):
    def setUp(self):
        self.isolate(self)
        self.repo, _, tmp = make_repo("true", ASKED)
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.environ.pop, "FACTORY_ENGINE_STATE", None)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nserver_port = 1\nmachine = "home-mbp"\n')
        self.settings = settings_mod.load()
        registry.machines(self.settings)
        self.record = Record()
        patched = mock.patch.dict(production.RECORDS, {"github-deployments": self.record})
        patched.start()
        self.addCleanup(patched.stop)
        self.serve(self)
        self.sign_in()

    def engine_answers(self):
        """The Desk's engine calls run their op with no client (rollout_run is patched): no Temporal server here."""
        from engine.desk import server
        return mock.patch.object(server.Desk, "on_engine", lambda desk, settings, op, *a: asyncio.run(op(None)))

    def view(self, key: str):
        [p] = production.read(self.settings, Readings(background=False)).products
        return next(v for v in p.instances if v.instance.key == key)

    def test_a_rollback_goes_to_the_release_before_the_current_one_came_even_twice(self):
        self.assertEqual(self.view("production/internal").previous.version[:7], "2222222")
        rolled = self.record.kept["production/internal"]
        rolled.insert(0, rollout("2222222", "deployed", 5))  # rolled back to 2222222: 3333333 is replaced
        rolled[1] = rollout("3333333", "superseded", 4)
        self.assertEqual(self.view("production/internal").previous.version[:7], "1111111")  # back, never forward

    def test_pause_then_resume_from_its_row_through_the_record(self):
        page = self.get("/production/project?project=local/demo")[2]
        self.assertIn("Pause…", page)
        self.assertIn("Roll back to 2222222…", page)
        self.assertIn("Release…", page)
        confirm = self.get("/confirm?" + urlencode({"action": "production-pause", "project": "local/demo",
                                                   "instance": "production/eu"}))[2]
        self.assertIn('name="reason" required', confirm)  # why, given with the yes
        done = self.follow("production-pause", project="local/demo", instance="production/eu", reason="checking",
                           confirmed="yes")
        self.assertEqual(self.record.pauses, {"production/eu": "checking"})
        self.assertIn("Paused", done)
        self.assertIn("Resume…", done)
        confirm = self.get("/confirm?" + urlencode({"action": "production-resume", "project": "local/demo",
                                                   "instance": "production/eu"}))[2]
        self.assertIn("Instance", confirm)
        self.follow("production-resume", project="local/demo", instance="production/eu", confirmed="yes")
        self.assertEqual(self.record.pauses, {})

    def test_a_rollback_is_previewed_in_words_then_asked_of_the_record_by_its_commit(self):
        confirm = self.get("/confirm?" + urlencode({"action": "production-rollback", "project": "local/demo",
                                                   "instance": "production/internal"}))[2]
        self.assertIn("Goes back to", confirm)
        self.assertIn("Runs now", confirm)
        self.follow("production-rollback", project="local/demo", instance="production/internal", confirmed="yes")
        self.assertEqual(self.record.asked, [("production/internal", "2222222" * 6, True)])

    def test_a_release_into_a_paused_environment_is_refused_saying_why(self):
        self.record.pauses["production/eu"] = "checking"
        status, _, page = self.get("/confirm?" + urlencode({"action": "production-deploy", "project": "local/demo",
                                                           "environment": "production", "version": "v1.4"}))
        self.assertEqual(status, 409)
        self.assertIn("production/eu (checking)", page)

    def test_the_release_preview_names_the_waves_and_who_asks_again(self):
        page = self.get("/confirm?" + urlencode({"action": "production-deploy", "project": "local/demo",
                                                 "environment": "production", "version": "v1.4"}))[2]
        self.assertIn("1: internal · 2: eu", page)
        self.assertIn("Asks you again before", page)
        self.assertIn("30 min", page)

    def test_the_page_keeps_the_last_rollout_beside_the_release_button(self):
        from engine.models import RolloutProgress

        async def ended(client, project, env):
            return RolloutProgress(version="abc1234def", by="desk", outcome="failed", doing="ended",
                                   says="wave 2: production/eu failed to deploy abc1234def")

        with mock.patch.object(production, "rollout_run", ended), self.engine_answers():
            page = self.get("/production/project?project=local/demo")[2]
        self.assertIn("Last rollout", page)
        self.assertIn("production/eu failed to deploy", page)
        self.assertIn("Release…", page)  # nothing runs: a release may start

    def test_a_running_rollout_hides_the_release_button_and_a_waiting_one_offers_its_yes(self):
        from engine.models import RolloutProgress

        async def waiting(client, project, env):
            return RolloutProgress(version="abc1234def", by="desk", doing="waiting", wave=2, waves=2,
                                   since="2026-12-05T10:00:00+00:00")

        with mock.patch.object(production, "rollout_run", waiting), self.engine_answers():
            page = self.get("/production/project?project=local/demo")[2]
        self.assertIn("Waits for you", page)
        self.assertIn("Yes to wave 2…", page)
        self.assertNotIn("Release…", page)

    def test_a_second_rollout_through_an_environment_is_refused_while_one_runs(self):
        from temporalio.exceptions import WorkflowAlreadyStartedError

        client = mock.AsyncMock()
        client.start_workflow.side_effect = WorkflowAlreadyStartedError("rollout/local/demo/production", "Rollout")
        with self.assertRaisesRegex(production.ProductionError, "already going through production"):
            asyncio.run(production.deploy(client, self.settings, "local/demo", "production", "v1.4", "desk"))

    def test_a_record_that_refuses_is_said_as_github_said_it(self):
        from engine.factory import gh

        def refuse(*a, **k):
            raise gh.GhError("GitHub said: Resource not accessible by integration (HTTP 403)")

        self.record.set_paused = refuse
        _, _, body = self.post("production-pause", project="local/demo", instance="production/eu", reason="x",
                               confirmed="yes")
        self.assertIn("Resource not accessible", body)  # the Desk says it in its words
        ctx = api.Ctx(self.settings, "test", lambda op: None, None, Readings(background=False))
        with self.assertRaises(api.Refused) as caught:
            api.perform(api.ACTIONS["production-pause"], ctx,
                        {"project": "local/demo", "instance": "production/eu", "reason": "x"})
        self.assertEqual(caught.exception.status, 502)  # the API: GitHub, upstream, refused

    def test_a_deployer_that_polls_is_refused_deploys_and_rollbacks_but_may_be_paused(self):
        from engine.factory import deploy_settings
        polls = deploy_settings.DeploySettings(declared=True, record="github-deployments", deployer="polls")
        for what in ("deploy", "rollback"):
            with self.assertRaisesRegex(production.ProductionError, "acts on no request"):
                production.asks(self.record, polls, what)
        production.asks(self.record, polls, "pause")


class RolloutLineTest(unittest.TestCase):
    """An environment's rollout on the product page (pages.rollout_run_html): where it is, or how it ended."""

    def line(self, form: str = "f", **kw) -> str:
        from engine.desk import pages
        from engine.models import RolloutProgress
        from engine.readings import Reading
        run = Reading(value=RolloutProgress(version="abc1234def5678", by="desk", **kw))
        return pages.rollout_run_html(run, settings_mod.EngineSettings(), "acme/app", "production", form)

    def test_an_ended_rollout_says_how_with_a_word_and_a_shape(self):
        html = self.line(outcome="stopped", doing="ended", says="wave 2: production/eu was paused (checking)")
        self.assertIn("Last rollout", html)
        self.assertIn("Stopped", html)
        self.assertIn("production/eu was paused", html)

    def test_a_wave_waiting_for_a_yes_says_so_and_offers_it_inside_its_live_line(self):
        html = self.line(outcome="running", doing="waiting", wave=2, waves=3, since="2026-12-05T10:00:00+00:00")
        self.assertIn("Waits for you", html)
        self.assertIn("wave 2 of 3", html)
        self.assertIn("Yes to wave 2…", html)
        self.assertNotIn("Yes to wave", self.line("", outcome="running", doing="waiting", wave=2, waves=3))


class RolloutRunTest(unittest.TestCase):
    """rollout_run: a run as a page shows it, in each state the engine can be in."""

    def run_of(self, status, **handle):
        from temporalio.client import WorkflowExecutionStatus  # noqa: F401
        h = mock.MagicMock()
        h.describe = mock.AsyncMock(return_value=mock.Mock(status=status))
        h.query = mock.AsyncMock(**handle.get("query", {"side_effect": RuntimeError("no worker")}))
        h.result = mock.AsyncMock(**handle.get("result", {}))
        client = mock.Mock(get_workflow_handle=mock.Mock(return_value=h))
        return asyncio.run(production.rollout_run(client, "acme/app", "production"))

    def test_each_state_is_said_in_words(self):
        from temporalio.client import WorkflowExecutionStatus as W
        from engine.models import RolloutProgress
        going = RolloutProgress(version="v1", by="desk", doing="soaking")
        self.assertEqual(self.run_of(W.RUNNING, query={"return_value": going}).doing, "soaking")
        done = RolloutProgress(version="v1", by="desk", outcome="done", doing="ended")
        self.assertEqual(self.run_of(W.COMPLETED, result={"return_value": done}).outcome, "done")
        stopped = self.run_of(W.TERMINATED)
        self.assertEqual((stopped.outcome, stopped.says), ("stopped", "it was stopped by hand on the engine"))

    def test_none_when_it_never_had_one(self):
        from temporalio.service import RPCError, RPCStatusCode
        h = mock.MagicMock()
        h.describe = mock.AsyncMock(side_effect=RPCError("not found", RPCStatusCode.NOT_FOUND, b""))
        client = mock.Mock(get_workflow_handle=mock.Mock(return_value=h))
        self.assertIsNone(asyncio.run(production.rollout_run(client, "acme/app", "production")))
