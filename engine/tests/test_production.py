"""The Production pages and reads: every product's instances, releases and health, from its record (engine/production.py)."""

from __future__ import annotations

import asyncio
import html
import re
import time
import unittest
from datetime import datetime, timezone
from unittest import mock
from urllib.parse import urlencode

from engine import api, ops, production, registry
from engine import settings as settings_mod
from engine.factory import install
from engine.readings import Reading, Readings
from tests.repo_fixture import make_repo
from tests.test_actions import settings_change_here
from tests.test_desk import Isolated, Served

def spent(project: str = "local/demo", this: float = 0.0, before: float = 0.0) -> ops.CostsView:
    """A costs view: the project's agent spend over the last 7×24 hours and the 7×24 hours before."""
    return ops.CostsView(days=30, total={}, today=0.0, by_day=[], by_department=[], by_project=[], by_model=[],
                         by_task=[], meters=[], weeks={project: (this, before)})


def no_transcripts(case: unittest.TestCase) -> None:
    """The Desk's costs read from a fixed view, never this machine's own transcripts."""
    patch = mock.patch.object(ops, "costs_view", lambda settings, days=30: spent())
    patch.start()
    case.addCleanup(patch.stop)


DEPLOY = '''
[deploy]
record = "factory-engine"
order = ["production"]
[deploy.environments.production]
'''


class ProductionTest(unittest.TestCase, Isolated, Served):
    def setUp(self):
        self.isolate(self)
        self.repo, _, tmp = make_repo(self, "true", DEPLOY)
        self.addCleanup(tmp.cleanup)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nserver_port = 1\nmachine = "home-mbp"\n')
        self.settings = settings_mod.load()
        for build, commit in (("b-old", "1111111aaaaa"), ("b-new", "2222222bbbbb")):
            (install.BUILDS / build).mkdir(parents=True)
            (install.BUILDS / build / install.COMMIT).write_text(commit + "\n")
        install.CURRENT.write_text("b-new")
        registry.machines(self.settings)
        registry.set_machine(self.settings, "home-mbp", label="Home MacBook Pro")
        no_transcripts(self)
        self.serve(self)
        self.sign_in()

    def decided(self, releases, gate: str = ""):
        """What delivery decides for the engine product, with CI's verdicts on its releases as given."""
        from dataclasses import replace
        from engine import delivery
        from engine.factory import deploy_releases
        with mock.patch.dict(deploy_releases.SOURCES, {"merges": lambda root, branch, ci_gate, running=(): releases}):
            [p] = production.read(self.settings, Readings(background=False), None, lambda project, d: True, False).products
        [n] = delivery.decide(replace(p, rollouts={}))
        return n

    def test_the_engine_ships_like_any_product_the_newest_merge_that_passed_ci(self):
        from engine import delivery
        from engine.factory import deploy_releases as r
        # the engine runs 2222222bbbbb (its current build); 3333333 passed CI after it, 4444444 is still running
        newer = [r.Release("4444444dddd", r.RUNNING), r.Release("3333333cccc", r.PASSED, 9, "A merge"),
                 r.Release("2222222bbbbb", r.PASSED)]
        n = self.decided(newer)
        self.assertEqual((n.state, n.version), (delivery.SHIPS, "3333333cccc"))  # by itself: the gate defaults to auto
        self.assertEqual(self.decided(newer[2:]).state, delivery.CURRENT)  # nothing newer passed: up to date
        self.assertEqual(self.decided([r.Release("4444444dddd", r.FAILED)] + newer[2:]).state, delivery.CURRENT)

    def test_a_release_that_waits_only_for_its_ci_to_ship_by_itself_is_on_its_way(self):
        from dataclasses import replace

        from engine import delivery
        from engine.factory import deploy_releases as r

        def coming(releases, gate="auto"):
            with mock.patch.dict(r.SOURCES, {"merges": lambda root, branch, ci_gate, running=(): releases}):
                [p] = production.read(self.settings, Readings(background=False), None, lambda project, d: True,
                                      False).products
            envs = tuple(replace(e, gate=gate) for e in p.deploy.environments)
            p = replace(p, deploy=replace(p.deploy, environments=envs), rollouts={})
            return delivery.on_its_way(p, delivery.decide(p))

        runs = r.Release("2222222bbbbb", r.PASSED)  # what the engine runs
        landed = r.Release("4444444dddd", r.RUNNING)  # merged to main, its CI still running
        self.assertTrue(coming([landed, runs]))  # it ships by itself the minute CI passes
        self.assertFalse(coming([landed, runs], gate="ask"))  # it waits for a person, not for the machine
        self.assertFalse(coming([r.Release("4444444dddd", r.FAILED), runs]))
        self.assertFalse(coming([runs]))  # up to date
        self.assertTrue(coming([r.Release("3333333cccc", r.PASSED), runs]))  # ships now
        self.assertFalse(coming([runs, r.Release("1111111aaaaa", r.RUNNING)]))  # older than what runs: never back

    def test_delivery_holds_the_machine_awake_while_a_release_is_on_its_way(self):
        from engine import awake, delivery

        said = []
        with mock.patch.object(delivery, "on_its_way", lambda p, nexts: True), \
                mock.patch.object(delivery, "ships_alone", lambda d: True), \
                mock.patch.object(awake, "work", lambda: said.append("work")), \
                mock.patch.object(production, "rollout_run", mock.AsyncMock(return_value=None)):
            asyncio.run(delivery.deliver(mock.AsyncMock(), self.settings, Readings(background=False)))
        self.assertEqual(said, ["work"])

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
        self.assertIn("Production runs <code>2222222</code> on Home MacBook Pro, its health isn&#x27;t checked.", page)
        self.assertIn("Replaced", page)  # the older build, superseded
        self.assertNotIn("shares its machine with the factory", page)  # the engine IS the control plane's
        self.assertEqual(self.get("/production/project?project=nobody/else")[0], 404)

    def test_the_api_reads_production_with_each_readings_age(self):
        ctx = api.Ctx(self.settings, "cli", lambda op: None)
        data = api.run(api.READS["production"], ctx, {})
        rollouts = data["products"][0]["instances"][0]["rollouts"]
        self.assertEqual((rollouts["reading"]["source"], rollouts["value"][0]["outcome"]),
                         ("the deploy record", "deployed"))


ASKED = '''
[deploy]
record = "github-deployments"
order = ["production"]
[deploy.environments.production]
gate = "ask"
waves = [["internal"], ["eu"]]
[deploy.environments.production.groups.late]
gate = "ask"
'''


def rollout(version: str, outcome: str, day: int, rid: str = "", says: str = "") -> object:
    """A rollout of `version` (its commit, the digit six times over), its PR #4x by its first digit, as GitHub's
    record keeps it."""
    from engine.factory import deploy_model
    return deploy_model.Rollout(version=version * 6, started=f"2026-12-0{day}T10:00:00+00:00", outcome=outcome,
                                ended=f"2026-12-0{day}T10:05:00+00:00", id=rid or f"{version}{day}",
                                pr=40 + int(version[0]), title=f"change {version[0]}", says=says)


def releases(*passed: str, running: str = "") -> list:
    """Main's newest commits as releases, newest first: `running` still in CI, then each that passed, PR #4x."""
    from engine.factory import deploy_releases as r
    out = [r.Release(running * 6, r.RUNNING)] if running else []
    return out + [r.Release(v * 6, r.PASSED, 40 + int(v[0]), f"change {v[0]}") for v in passed]


class Record:
    """A record that takes requests and keeps instances, in memory: the instances that joined (`members`, per
    environment in join order; eu labelled late), their rollouts, their pauses, what it was asked."""

    can = frozenset({"request", "pause", "join"})

    def __init__(self) -> None:
        self.members = {"production": ["internal", "eu"]}
        self.gone: list = []  # instances whose deployer stopped checking in
        self.retired: dict = {}  # what was retired here, by record name
        self.kept = {"production/internal": [rollout("3333333", "deployed", 4), rollout("2222222", "superseded", 3),
                                             rollout("1111111", "superseded", 2)],
                     "production/eu": [rollout("2222222", "deployed", 3)]}
        self.pauses: dict[str, str] = {}
        self.asked: list[tuple[str, str, bool]] = []
        self.by_id: dict = {}  # rollouts read by their id, past what `rollouts` lists

    def rollouts(self, root, record_name, limit):
        return self.kept.get(record_name, [])

    def rollout(self, root, record_name, rid):
        return next((r for r in self.kept.get(record_name, []) if r.id == rid), None) or self.by_id.get(rid)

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

    def entries(self, root, environment):
        from engine.factory import deploy_inventory, deploy_settings
        out = [deploy_inventory.Entry(environment, n, deploy_settings.Place("machine", {"machine": "home-mbp"}),
                                      ("late",) if n == "eu" else (), holder="home-mbp", generation=1,
                                      since=f"2026-12-0{i + 1}T00:00:00Z", seen=deploy_inventory.now())
               for i, n in enumerate(self.members.get(environment, []))]
        return [e for e in out + [e for e in self.gone if e.environment == environment]
                if e.record_name not in self.retired] + [e for e in self.retired.values()
                                                         if e.environment == environment]

    def put(self, root, entry):
        self.retired[entry.record_name] = entry

    def entry(self, root, record_name):
        env, _, name = record_name.partition("/")
        return next((e for e in self.entries(root, env) if e.instance == name), None)


class ProductionActionsTest(unittest.TestCase, Isolated, Served):
    def setUp(self):
        self.isolate(self)
        self.repo, _, tmp = make_repo(self, "true", ASKED)
        self.addCleanup(tmp.cleanup)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nserver_port = 1\nmachine = "home-mbp"\n')
        self.settings = settings_mod.load()
        registry.machines(self.settings)
        self.record = Record()
        patched = mock.patch.dict(production.RECORDS, {"github-deployments": self.record})
        patched.start()
        self.addCleanup(patched.stop)
        from engine.factory import deploy_releases
        self.releases = releases("4444444", "3333333", running="5555555")
        source = mock.patch.dict(deploy_releases.SOURCES, {"merges": lambda root, branch, gate, running=(): self.releases})
        source.start()
        self.addCleanup(source.stop)
        no_transcripts(self)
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
        self.assertIn("Roll back to #42…", page)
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

    def test_a_silent_instance_is_skipped_and_retired_from_the_page(self):
        from engine.factory import deploy_inventory, deploy_settings
        self.record.gone.append(deploy_inventory.Entry(
            "production", "old", deploy_settings.Place("machine", {"machine": "old-box"}), holder="old-box",
            generation=1, since="2026-12-01T00:00:00Z", seen="2026-12-01T01:00:00Z"))
        view = production.product(self.settings, Readings(background=False), "local/demo")
        self.assertEqual([v.instance.name for v in view.instances], ["internal", "eu"])  # releases skip it
        self.assertEqual([i.name for i in view.silent], ["old"])
        page = self.get("/production/project?project=local/demo")[2]
        self.assertIn("Silent", page)
        self.assertIn("production/old is silent: not seen since 2026-12-01 01:00 UTC", html.unescape(page))
        self.assertIn("Retire…", page)
        done = self.follow("production-retire", project="local/demo", instance="production/old", confirmed="yes")
        self.assertIn("Retired", done)
        self.assertTrue(self.record.retired["production/old"].retired)
        self.assertEqual(self.record.pauses["production/old"], "retired by desk")

    def test_paused_instances_resume_together_from_one_primary_action(self):
        self.record.pauses.update({"production/eu": "checking", "production/internal": "checking too"})
        page = self.get("/production/project?project=local/demo")[2]
        bar = page[page.index('<div class="actions">'):]
        self.assertIn('name="environment" value="production"', bar[:bar.index("</div>")])
        self.assertIn('<button type="submit">Resume…</button>', bar)  # one primary, for the environment
        confirm = self.get("/confirm?" + urlencode({"action": "production-resume", "project": "local/demo",
                                                   "environment": "production"}))[2]
        self.assertIn("Resume releases into production?", confirm)
        self.assertIn("production/eu", confirm)  # what it resumes, before it does
        self.follow("production-resume", project="local/demo", environment="production", confirmed="yes")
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
        self.assertIn("Release #44…", page)  # nothing runs: the newest release that passed CI waits for a yes
        self.assertIn("#44 waits for your yes", page)

    def test_a_running_rollout_hides_the_release_button_and_a_waiting_one_offers_its_yes(self):
        from engine.models import RolloutProgress

        async def waiting(client, project, env):
            return RolloutProgress(version="abc1234def", by="desk", doing="waiting", wave=2, waves=2,
                                   since="2026-12-05T10:00:00+00:00")

        with mock.patch.object(production, "rollout_run", waiting), self.engine_answers():
            page = self.get("/production/project?project=local/demo")[2]
        self.assertIn("Waits for you", page)
        self.assertIn("Yes to wave 2…", page)
        self.assertNotIn("Release #", page)

    def test_a_rollout_names_its_release_as_every_page_does_and_is_said_once(self):
        from engine.models import RolloutProgress

        async def going(client, project, env):
            return RolloutProgress(version="4444444" * 6, by="desk", doing="soaking", wave=1, waves=2,
                                   since="2026-12-05T10:00:00+00:00", soak_minutes=30)

        with mock.patch.object(production, "rollout_run", going), self.engine_answers():
            page = self.get("/production/project?project=local/demo")[2]
        self.assertIn("“change 4” (<strong>#44</strong>) — wave 1 of 2", page)  # its title, then its PR
        self.assertNotIn("Next release:", page)  # the rollout's own line says what ships

    def test_the_api_returns_a_rollout_run_by_its_fields(self):
        from engine.models import RolloutProgress

        async def going(client, project, env):
            return RolloutProgress(version="4444444" * 6, by="cli", doing="soaking", wave=1, waves=2)

        ctx = api.Ctx(self.settings, "cli", lambda op: asyncio.run(op(None)), None, Readings(background=False))
        with mock.patch.object(production, "rollout_run", going):
            data = api.run(api.READS["product-production"], ctx, {"project": "local/demo"})
        run = data["rollouts"]["production"]["value"]
        self.assertEqual((run["outcome"], run["wave"], run["by"]), ("running", 1, "cli"))  # fields, never a repr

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

    def product(self, gate: str = "ask", run: object = None, error: str = ""):
        """The product as delivery decides on it: its environment's gate, and its rollout run as the engine says."""
        from dataclasses import replace

        from engine.readings import Reading
        [p] = production.read(self.settings, Readings(background=False)).products
        envs = tuple(replace(e, gate=gate) for e in p.deploy.environments)
        return replace(p, deploy=replace(p.deploy, environments=envs),
                       rollouts={"production": Reading(run, error=error)})

    def test_what_ships_next_is_decided_from_ci_the_record_the_gate_and_the_pause(self):
        from engine import delivery
        from engine.models import RolloutProgress
        said = lambda p: [(n.state, n.says) for n in delivery.decide(p)]
        self.assertEqual(said(self.product("ask")), [("waits", "#44 waits for your yes")])
        self.assertEqual(said(self.product("auto")), [("ships", "#44 ships by itself within a minute")])
        self.record.pauses["production/eu"] = "checking"
        self.assertEqual(said(self.product("auto")),
                         [("paused", "#44 waits: paused (eu: checking)")])
        self.record.pauses.clear()
        going = RolloutProgress(version="4444444" * 6, by="desk", doing="soaking", wave=1, waves=2)
        self.assertEqual(said(self.product("auto", going)), [("rolling", "#44 is rolling out")])
        failed = RolloutProgress(version="4444444" * 6, by="desk", outcome="failed", doing="ended",
                                 says="wave 1: production/internal failed")
        self.assertEqual(said(self.product("auto", failed))[0][0], "held")  # never retried by itself
        self.assertIn("the next release ships by itself", said(self.product("auto", failed))[0][1])
        self.assertEqual(said(self.product("auto", error="engine down (RPC)")),
                         [("unknown", "the engine can't be read: engine down")])
        for key in ("production/internal", "production/eu"):
            self.record.kept[key].insert(0, rollout("4444444", "deployed", 6))
        self.assertEqual(said(self.product("auto")), [("current", "runs the newest release, #44")])
        self.releases[:] = releases(running="5555555")
        self.assertEqual(said(self.product("auto"))[0][0], "nothing")

    def test_an_environment_with_no_instance_is_never_up_to_date(self):
        from dataclasses import replace

        from engine import delivery
        from engine.readings import Reading
        said = lambda p: [(n.state, n.says) for n in delivery.decide(p)]
        p = replace(self.product("auto"), instances=())
        self.assertEqual(said(p), [("empty", "nothing runs production: no instance has joined it "
                                             "(`factory machine setup` on a machine joins one)")])
        silent = tuple(v.instance for v in self.product("auto").instances)
        self.assertEqual(said(replace(p, silent=silent))[0],
                         ("empty", "nothing ships to production: none of its instances has been seen lately"))
        from engine.desk import pages
        shown = replace(p, next=tuple(delivery.decide(p)))
        self.assertIn("No instance", pages.next_html(shown.next[0], p.project, {}))  # the Overview's word for it
        self.assertNotIn("0 of 0", pages.product_finding(shown, {}, {}))
        unread = replace(p, inventory=Reading(None, error="GitHub said no (HTTP 502)"))
        self.assertEqual(said(unread), [("unknown", "its instances can't be read: GitHub said no")])

    def test_a_release_moves_on_only_once_the_environment_before_runs_it_healthy_past_its_bake_time(self):
        from dataclasses import replace
        from datetime import datetime, timedelta, timezone

        from engine import delivery
        from engine.factory import deploy_model
        from engine.readings import Reading
        p = self.product("auto")
        now = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)

        def staging(version: str, minutes_ago: int):
            ended = (now - timedelta(minutes=minutes_ago)).isoformat()
            done = deploy_model.Rollout(version=version * 6, started=ended, ended=ended, outcome="deployed")
            return [replace(v, instance=replace(v.instance, environment="staging"), rollouts=Reading([done]))
                    for v in p.instances]

        env = replace(p.deploy.environments[0], name="staging")
        p = replace(p, deploy=replace(p.deploy, environments=(env,) + p.deploy.environments))

        def later(views, run=None):
            q = replace(p, instances=tuple(views) + p.instances,
                        rollouts={"staging": Reading(run), "production": Reading(None)})
            return delivery.decide(q, now.timestamp())[1]

        self.assertEqual(later(staging("4444444", 120)).state, "ships")  # runs it, healthy, baked: it moves on
        self.assertEqual(later(staging("4444444", 10)).says, "#44 is baking in staging: 10 of 30 min")
        self.assertEqual(later(staging("3333333", 120)).state, "ships")  # eu still runs 2222222: it gets #43
        self.record.kept["production/internal"].insert(0, rollout("4444444", "deployed", 6))
        self.assertEqual(later(staging("3333333", 120)).says, "runs a release newer than #43")  # never back
        self.record.kept["production/internal"].pop(0)
        mixed = staging("4444444", 120)[:1] + staging("3333333", 120)[1:]
        self.assertEqual(later(mixed).says, "staging doesn't run one release on all its instances yet")

    def test_a_release_about_to_start_is_decided_again_on_fresh_reads(self):
        from dataclasses import replace

        from engine import delivery
        client = mock.AsyncMock()

        async def none(c, project, env):
            return None

        calls = []

        def decide(p, now=None):  # kept reads say it ships; fresh ones, that the rollout just finished
            calls.append(p)
            n = delivery.Next("production", "ships" if len(calls) == 1 else "current", "", "4444444" * 6, "#44")
            return [n]

        with mock.patch.object(production, "rollout_run", none), mock.patch.object(delivery, "decide", decide), \
                mock.patch.object(delivery, "ships_alone", lambda d: True):
            said = asyncio.run(delivery.deliver(client, self.settings, Readings(background=False)))
        self.assertEqual((said, len(calls)), ([], 2))
        client.start_workflow.assert_not_called()

    def test_one_products_failure_never_stops_the_turn(self):
        from engine import delivery
        client = mock.AsyncMock()
        client.start_workflow.side_effect = RuntimeError("GitHub: 502")

        async def none(c, project, env):
            return None

        decide = delivery.decide
        with mock.patch.object(production, "rollout_run", none), \
                mock.patch.object(delivery, "decide", lambda p: decide(self.product("auto"))), \
                mock.patch.object(delivery, "ships_alone", lambda d: True):
            said = asyncio.run(delivery.deliver(client, self.settings, Readings(background=False)))
        self.assertEqual(said, ["local/demo/production: #44 not started: GitHub: 502"])

    def test_delivery_control_starts_only_what_ships_by_itself_and_no_yes_is_assumed(self):
        from engine import delivery
        from engine.models import RolloutProgress
        client = mock.AsyncMock()

        async def none(c, project, env):  # none until it is started
            return RolloutProgress(version="", by="", doing="asking") if client.start_workflow.called else None

        decide = delivery.decide
        with mock.patch.object(production, "rollout_run", none), \
                mock.patch.object(production, "confirmed", mock.AsyncMock(return_value=True)):  # its own Update
            self.assertEqual(asyncio.run(delivery.deliver(client, self.settings, Readings(background=False))), [])
            client.start_workflow.assert_not_called()  # gate ask: nothing ships by itself
            with mock.patch.object(delivery, "decide", lambda p: decide(self.product("auto"))), \
                    mock.patch.object(delivery, "ships_alone", lambda d: True):
                said = asyncio.run(delivery.deliver(client, self.settings, Readings(background=False)))
        self.assertEqual(said, ["local/demo/production: started #44"])
        inp = client.start_workflow.call_args.args[1]
        self.assertEqual((inp.version, inp.by, inp.yes), ("4444444" * 6, delivery.FACTORY, 0))
        # Its plan is read with the request and goes in it: fixed for the rollout's life, never read again by it.
        self.assertEqual(sorted(i for w in inp.plan.waves for i in w.instances), ["production/eu", "production/internal"])
        env = production.setup(self.settings, "local/demo")[1].environment("production")
        self.assertEqual(inp.plan.soak_minutes, env.soak_minutes)

    def test_a_plan_that_cant_be_read_starts_no_rollout_and_says_why(self):
        client = mock.AsyncMock()

        def down(*a, **k):
            raise RuntimeError("GitHub: 502 Bad Gateway")
        with mock.patch.object(production, "live", down), \
                self.assertRaisesRegex(production.ProductionError, "plan can't be read: GitHub: 502"):
            asyncio.run(production.deploy(client, self.settings, "local/demo", "production", "v1.4", "desk"))
        client.start_workflow.assert_not_called()  # the next turn of delivery, or the person, asks again

    def test_the_delivery_policy_is_changed_through_a_preview_and_a_pr(self):
        import tempfile
        from pathlib import Path

        from engine.factory import flow
        page = self.get("/production/project?project=local/demo")[2]
        self.assertIn("How releases reach production", page)
        self.assertIn("Waits for your yes", page)
        self.assertIn('name="production.gate"', page)  # the form, from the registry
        self.assertIn('name="production/late.gate"', page)  # a group (a label) may keep its own
        confirm = self.get("/confirm?" + urlencode({"action": "production-settings", "project": "local/demo",
                                                   "production.gate": "auto", "production.soak_minutes": "30"}))[2]
        self.assertIn("Waits for your yes", confirm)
        self.assertIn("<strong>Ships by itself</strong>", confirm)
        self.assertIn("a release goes out as soon as it is ready", confirm)
        self.assertIn("Open the PR", confirm)
        self.assertNotIn("Bake time", confirm)  # unchanged: not listed
        made: dict = {}

        def publish(cfg, prefix, change, key, gh="gh"):
            made["branch"] = f"{prefix}-{key}"
            with tempfile.TemporaryDirectory() as tree:
                (Path(tree) / ".factory.toml").write_text((self.repo / ".factory.toml").read_text())
                made["paths"], made["title"], made["body"] = change(Path(tree))
                made["text"] = (Path(tree) / ".factory.toml").read_text()
            return {"url": "https://example/pull/7"}

        settings_change_here(self)  # the settings.change run, here: no Temporal server
        with mock.patch.object(flow, "publish_change", publish):
            done = self.follow("production-settings", project="local/demo", confirmed="yes",
                               **{"production.gate": "auto"})
        self.assertIn("its PR is opened in a moment", done)  # started: the page never waits on its run,
        self.assertIn('<a href="/runs">Runs</a> shows its run', done)  # says where to see it,
        self.assertNotIn("Done", done)  # and not done
        self.assertEqual((made["paths"], made["title"]), ([".factory.toml"], "deploy(production): release gate → "
                                                                              "ships by itself"))
        self.assertIn('gate = "auto"', made["text"])
        self.assertIn("Waits for your yes → Ships by itself", made["body"])
        self.assertEqual(made["branch"], "factory/deploy-policy-run-1")  # under the run's key: a retry opens no other
        refused = self.get("/confirm?" + urlencode({"action": "production-settings", "project": "local/demo",
                                                   "production.gate": "ask"}))
        self.assertEqual(refused[0], 409)  # nothing to change
        self.assertIn("nothing to change", refused[2])


VISIBLE_COMMIT = re.compile(r"\b[0-9a-f]{7,40}\b")


def visible(page: str) -> str:
    """The text a person reads, outside links (whose target may be a commit) and the folded technical details."""
    page = re.sub(r"<details\b.*?</details>", " ", page, flags=re.S)
    page = re.sub(r"<a\b[^>]*>.*?</a>", " ", page, flags=re.S)
    page = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


class ConsoleTest(unittest.TestCase, Isolated):
    """One product's Production page as a console (pages.product_production_page): per environment, a strip of
    where it stands, one primary action by its state, what runs now, and the flows that run on it."""

    def setUp(self):
        self.isolate(self)
        self.repo, _, tmp = make_repo(self, "true", ASKED.replace('waves = [["internal"], ["eu"]]', 'waves = [["internal"]]'))
        self.addCleanup(tmp.cleanup)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nmachine = "home-mbp"\n')
        self.settings = settings_mod.load()
        self.record = Record()
        self.record.members = {"production": ["internal"]}
        self.record.kept["production/internal"][0] = rollout("3333333", "deployed", 4,
                                                             says="already running 3333333; verified")
        patch = mock.patch.dict(production.RECORDS, {"github-deployments": self.record})
        patch.start()
        self.addCleanup(patch.stop)
        from engine.factory import deploy_releases
        self.releases = releases("4444444", "3333333", running="5555555")
        source = mock.patch.dict(deploy_releases.SOURCES, {"merges": lambda root, branch, gate, running=(): self.releases})
        source.start()
        self.addCleanup(source.stop)
        self.now = time.time()

    def product(self, run: object = None, health: str = "", parts: dict | None = None, **reading):
        from dataclasses import replace

        from engine import delivery, readings
        from engine.factory import deploy_model
        [p] = production.read(self.settings, Readings(background=False)).products
        if health:
            kept = {"read_at": self.now, **reading}
            p = replace(p, instances=tuple(replace(v, health=Reading(deploy_model.Health(health, parts=parts or {}),
                                                                     reader=readings.READERS["instance.health"],
                                                                     **kept))
                                           for v in p.instances))
        p = replace(p, rollouts={"production": Reading(run)})
        return replace(p, next=tuple(delivery.decide(p, self.now)))

    def machine(self, load: float = 2.0, cores: int = 8, minutes_ago: float = 1) -> registry.Machine:
        at = datetime.fromtimestamp(self.now - minutes_ago * 60, timezone.utc).isoformat()
        return registry.Machine("home-mbp", "Home MacBook Pro", (), at, at, {"load": load, "cores": cores})

    def page(self, p=None, form: str = "f", runs: list | None = None, **kw) -> str:
        from engine.desk import pages
        kw.setdefault("fleet", [self.machine()])
        kw.setdefault("spend", Reading(spent(this=30.0, before=20.0), read_at=self.now))
        kw.setdefault("runs_now", Reading(runs or [], read_at=self.now))
        return pages.product_production_page(self.settings, p or self.product(), {"home-mbp": "Home MacBook Pro"},
                                             "elsewhere", form, "", now=self.now, **kw)

    def strip(self, page: str) -> str:
        return page[page.index('<div class="stats">'):page.index('<div class="stats">') + 6000]

    def deployed_minutes_ago(self, minutes: float) -> None:
        from dataclasses import replace
        at = datetime.fromtimestamp(self.now - minutes * 60, timezone.utc).isoformat()
        kept = self.record.kept["production/internal"]
        kept[0] = replace(kept[0], started=at, ended=at)

    def test_serving_and_releases_are_said_apart_so_a_rollout_never_hides_a_degraded_app(self):
        from engine.models import RolloutProgress
        going = RolloutProgress(version="4444444" * 6, by="desk", doing="soaking", wave=1, waves=2,
                                since="2026-12-06T11:50:00+00:00", soak_minutes=30)
        strip = self.strip(self.page(self.product(going, "degraded", {"web": "healthy", "worker": "down"})))
        self.assertIn("Degraded", strip)
        self.assertIn("worker down", strip)  # the part that isn't healthy, by name
        self.assertIn('its machine may be the cause: <a href="/fleet">Fleet</a>', strip)
        self.assertIn("Rolling out", strip)
        self.assertIn("wave 1 of 2", strip)
        healthy = self.strip(self.page(self.product(None, "healthy", {"web": "healthy", "db": "healthy"})))
        self.assertIn("Healthy", healthy)
        self.assertIn("all 2 services healthy", healthy)

    def test_a_health_read_that_failed_or_is_stale_is_unknown_with_its_last_value(self):
        failed = self.strip(self.page(self.product(None, "healthy", error="timed out")))
        self.assertIn("Unknown", failed)
        self.assertIn("last: ", failed)
        self.assertIn("Healthy", failed)  # the last good value, with its age
        self.assertIn("timed out", failed)
        stale = self.strip(self.page(self.product(None, "healthy", read_at=self.now - 3600)))
        self.assertIn("Unknown", stale)
        self.assertIn("Stale", stale)

    def test_paused_releases_say_why_and_make_resume_the_one_primary_action(self):
        self.record.pauses["production/internal"] = "a migration is being checked"
        page = self.page()
        self.assertIn("Releases paused", self.strip(page))
        self.assertIn("a migration is being checked", self.strip(page))
        self.assertIn('<button type="submit">Resume…</button>', page)  # primary: no quiet class
        self.assertNotIn("Release #44", page)  # refused while paused: not offered
        self.assertNotIn(">Paused<", page)  # never "Paused" alone: releases are, the app serves
        self.assertNotIn("production/internal:", visible(page))  # the lede says why, never the instance's key

    def test_the_primary_action_follows_the_state(self):
        page = self.page()  # #44 passed CI and waits for a yes
        self.assertIn('<button type="submit">Release #44…</button>', page)
        self.assertIn('<button type="submit" class=quiet>Pause…</button>', page)
        self.assertIn('<button type="submit" class=quiet>Roll back to #42…</button>', page)
        self.record.kept["production/internal"].insert(0, rollout("4444444", "deployed", 5))
        current = self.page()
        self.assertIn("Up to date", self.strip(current))
        self.assertNotIn('<button type="submit">', current.split("Release another version")[0])  # no primary
        self.assertNotIn("<button", self.page(form="").split("<main")[1])  # read-only without the form token

    def test_a_recent_release_on_a_down_app_makes_roll_back_the_primary(self):
        self.record.kept["production/internal"].insert(0, rollout("4444444", "deployed", 5))
        self.deployed_minutes_ago(10)  # within the 30 min bake time: the likely cause
        page = self.page(self.product(None, "down"))
        self.assertIn('<button type="submit">Roll back to #43…</button>', page)
        self.deployed_minutes_ago(120)  # long live: the cause is likely elsewhere (the machine)
        page = self.page(self.product(None, "down"))
        self.assertIn('<button type="submit" class=quiet>Roll back to #43…</button>', page)
        self.assertNotIn('<button type="submit">', page.split("Release another version")[0])

    def test_the_machine_is_named_with_one_word_and_fleet_owns_its_numbers(self):
        ok = self.strip(self.page())
        self.assertIn('<a href="/fleet">Home MacBook Pro</a>', ok)
        self.assertIn("OK", ok)
        self.assertNotIn("cores", ok)
        self.assertIn("Overloaded", self.strip(self.page(fleet=[self.machine(load=12.0, cores=8)])))
        self.assertIn("Silent for 1 h", self.strip(self.page(fleet=[self.machine(minutes_ago=75)])))
        self.assertIn("Not in the fleet", self.strip(self.page(fleet=[])))

    def test_fleet_and_production_say_a_machines_state_the_same_way(self):
        from engine.desk import pages
        busy = self.machine(load=12.0, cores=8)
        self.assertEqual(pages.machine_state(busy, self.now)[:2], ("degraded", "Overloaded"))
        self.assertIn("Overloaded", pages.machine_load(busy.report))
        self.assertEqual(pages.machine_state(self.machine(minutes_ago=75), self.now)[1], "Silent for 1 h")
        self.assertEqual(pages.machine_state(self.machine(), self.now)[1], "OK")

    def test_agent_spend_on_the_product_this_week_against_last_week(self):
        strip = self.strip(self.page())
        self.assertIn('<a href="/costs">Agent spend, last 7 days</a>', strip)
        self.assertIn("$30", strip)
        self.assertIn("▲ 50% more than the 7 days before ($20)", strip)
        self.assertIn("not hosting", strip)
        less = self.strip(self.page(spend=Reading(spent(this=10.0, before=20.0), read_at=self.now)))
        self.assertIn("▼ 50% less", less)
        self.assertIn("Reading…", self.strip(self.page(spend=Reading())))  # never read yet: said, never $0

    def test_running_now_lists_the_rollout_and_the_projects_open_flow_runs_in_words(self):
        from engine.models import RolloutProgress
        self.assertNotIn("Running now", self.page())  # nothing runs: no empty section
        runs = [ops.FlowRunNow("run-1", "feature-delivery", "Feature delivery", "task", "2.61", "Approve the design",
                               True, "2026-12-06T11:00:00+00:00"),
                ops.FlowRunNow("run-2", "upgrade", "Upgrade", "project", "", "Implement", False,
                               "2026-12-06T11:30:00+00:00"),
                ops.FlowRunNow("run-3", "probe", "Probe", "environment", "production", "Look", False,
                               "2026-12-06T11:40:00+00:00", who="engine", held="spend")]
        waiting = RolloutProgress(version="4444444" * 6, by="desk", doing="waiting", wave=2, waves=2,
                                  since="2026-12-06T11:50:00+00:00")
        page = self.page(self.product(waiting), runs=runs)
        now = page[page.index("Running now"):]
        self.assertIn("Yes to wave 2…", now)
        self.assertIn("“change 4” (<strong>#44</strong>)", now)  # the release by its title, then its PR
        self.assertIn(">Feature delivery</a>", now)
        self.assertIn("/run?project=local%2Fdemo&amp;process=feature-delivery&amp;id=run-1", now)
        self.assertIn("Approve the design", now)
        self.assertIn("Waits for you", now)
        self.assertIn("Running", now)
        self.assertIn("task 2.61", now)  # what each run is on
        self.assertIn("Waits for the spend switch", now)  # held at its agent step
        locked = self.page(runs_now=Reading(error="database is locked"))
        self.assertIn("Open flow runs:", locked)  # a run log that can't be read says so; the page stands
        self.assertIn("database is locked", locked)

    def test_releases_lead_with_their_title_and_name_their_pr_as_a_small_link(self):
        page = self.page()
        self.assertIn('runs “change 3” (<strong>#43</strong>) on Home MacBook Pro', page)  # the lede
        self.assertIn('<span class="words"><span title="change 3">change 3</span></span>', self.strip(page))
        self.assertIn('<span title="change 2">change 2</span><div class="note"><strong>#42</strong></div>', page)
        self.assertIn("Replaced by #43", visible(page))  # the history says by what, never "since"
        self.assertNotIn("already running", page)  # the deployer's words only restated its outcome
        self.record.kept["production/internal"].insert(1, rollout("3333333", "superseded", 3))  # deployed twice
        again = visible(self.page())
        self.assertIn("Replaced by a later rollout", again)  # the same release: never "by" itself
        self.assertEqual(again.count("Replaced by #43"), 1)  # the rollout of #42, replaced by the first #43
        self.record.kept["production/internal"][0] = rollout("3333333", "deployed", 4, says="smoke test took 3 tries")
        self.assertIn('<div class="note">smoke test took 3 tries</div>', self.page())

    def test_no_commit_is_shown_bare_only_as_a_link_or_a_technical_detail(self):
        from engine.models import RolloutProgress
        failed = RolloutProgress(version="4444444" * 6, by="desk", outcome="failed", doing="ended",
                                 says="wave 1: production/internal failed to deploy 4444444")
        for p in (self.product(), self.product(failed, "healthy")):
            page = self.page(p)
            self.assertEqual(VISIBLE_COMMIT.findall(visible(page)), [], "a commit shown as a name")
            self.assertIn("3333333" * 6, page)  # still there: in the technical details
        self.assertIn("failed to deploy #44", visible(self.page(self.product(failed))))  # the commit, named

    def test_open_flow_runs_are_named_from_their_process_as_merged(self):
        from engine.factory import runlog
        self.assertEqual(ops.open_flow_runs(self.settings, "local/demo"), [])
        run = runlog.start("local/demo", str(self.repo), "qa", target="environment", subject="production", who="desk")
        self.addCleanup(runlog.finish, run.id, "ok")  # the run log may be shared (FACTORY_RUNS_DB): leave none open
        runlog.begin(run.id, "check")
        other = runlog.start("other/app", "/nowhere", "qa")  # another project's: not this one's
        self.addCleanup(runlog.finish, other.id, "ok")
        [now] = ops.open_flow_runs(self.settings, "local/demo")
        self.assertEqual((now.flow, now.target, now.subject, now.who, now.waits_for_you, now.held),
                         ("QA", "environment", "production", "desk", False, ""))
        self.assertTrue(now.step)  # the step by its name from the merged process

    def test_a_projects_step_names_are_read_from_its_flows_as_merged(self):
        names = ops.flow_step_names(self.settings, "local/demo")
        self.assertIn("check", names["qa"])  # by id
        self.assertNotEqual(names["qa"]["check"], "")  # its name, from the merged process
        with self.assertRaises(ops.OpError):
            ops.flow_step_names(self.settings, "other/app")

    def test_the_page_is_built_phone_safe_from_the_design_system(self):
        page = self.page(runs=[ops.FlowRunNow("r", "p", "Flow", "project", "", "Step", False, "2026-12-06T11:00:00+00:00")])
        self.assertEqual(page.count("<table"), page.count('<div class="scroll"><table class="t'))
        self.assertEqual(page.count('<div class="stats">'), 1)  # one strip, never a card per figure
        self.assertNotIn("style=", page)

    def test_flows_on_an_environment_are_read_with_production_each_with_its_start_or_why_not(self):
        from dataclasses import replace

        from engine.desk import pages
        p = self.product()
        flows = p.flows["production"]
        self.assertEqual(flows.source, "the project's flows and the run log")  # a reading: off the page path
        self.assertEqual([(f.name, f.action, f.flow, f.runs_agents, f.touches_production, f.refused)
                          for f in flows.value],
                         [("Write up an incident", "environment.incident", "incident", True, True, "")])
        shown = self.page(p)
        self.assertIn("Flows on this environment", shown)
        self.assertIn("Write up an incident", shown)
        self.assertIn("never run", shown)
        self.assertIn("Runs agents", shown)
        self.assertIn("Touches production", shown)  # a word and a shape (⚠)
        self.assertIn('<button type="submit" class=quiet>Start…</button>', shown)
        self.assertIn('name="act" value="environment.incident"', shown)  # to the act confirm page
        self.assertNotIn("Start…", self.page(p, form=""))  # read only: nothing to start
        row = production.EnvironmentFlow("Restore a backup", "puts last night's backup back", "environment.run",
                                         "restore", last_run="r1", last_result="failed",
                                         last_at="2026-12-04T10:00:00+00:00", runs_agents=False,
                                         refused="restore is still running on environment production")
        shown = self.page(replace(p, flows={"production": Reading((row,), read_at=self.now)}))
        self.assertIn("Failed", shown)  # its last run's outcome, a word and a shape
        self.assertIn("days ago", shown)
        self.assertIn("No agents", shown)
        self.assertIn("Can’t start", shown)
        self.assertIn("restore is still running on environment production", shown)  # in its place, in words
        failed = self.page(replace(p, flows={"production": Reading(None, error="its flows can't be read: boom")}))
        self.assertIn("Unknown", failed)  # a read that failed: unknown, never a 500
        self.assertIn("its flows can&#x27;t be read: boom", failed)
        self.assertEqual(pages.flows_on_html(p.project, "production", Reading((), read_at=self.now), "f"), "")

    def test_the_overview_names_releases_by_their_title_and_pr(self):
        from engine.desk import pages
        prod = production.read(self.settings, Readings(background=False))
        page = pages.production_page(self.settings, prod, {"home-mbp": "Home MacBook Pro"})
        self.assertIn("<strong>#43</strong>", page)
        self.assertIn("change 3", page)
        self.assertEqual(VISIBLE_COMMIT.findall(visible(page)), [])


class RolloutLineTest(unittest.TestCase):
    """An environment's rollout on the product page (pages.rollout_run_html): where it is, or how it ended."""

    def line(self, form: str = "f", **kw) -> str:
        from engine.desk import pages
        from engine.models import RolloutProgress
        from engine.readings import Reading
        run = Reading(value=RolloutProgress(version="abc1234def5678", by="desk", **kw))
        return pages.rollout_run_html(run, settings_mod.EngineSettings(), "acme/app", "production", form, {})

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
    """rollout_run: a run as a page shows it, in each state the engine can be in. Read from what the server keeps
    (its memo, its result): a worker that is away answers nothing and is never asked, so no read is timed."""

    def run_of(self, status, memo=None, **handle):
        desc = mock.Mock(status=status)
        desc.memo_value = mock.AsyncMock(return_value=memo)
        h = mock.MagicMock()
        h.describe = mock.AsyncMock(return_value=desc)
        h.query = mock.AsyncMock(side_effect=AssertionError("a query needs a worker: never asked"))
        h.result = mock.AsyncMock(**handle.get("result", {}))
        client = mock.Mock(get_workflow_handle=mock.Mock(return_value=h))
        got = asyncio.run(production.rollout_run(client, "acme/app", "production"))
        for call in (h.describe.call_args, h.result.call_args):
            self.assertNotIn("rpc_timeout", call.kwargs if call else {})
        return got

    def test_each_state_is_said_in_words(self):
        from temporalio.client import WorkflowExecutionStatus as W
        from engine.models import RolloutProgress
        going = RolloutProgress(version="v1", by="desk", doing="soaking")
        self.assertEqual(self.run_of(W.RUNNING, going).doing, "soaking")
        done = RolloutProgress(version="v1", by="desk", outcome="done", doing="ended")
        self.assertEqual(self.run_of(W.COMPLETED, result={"return_value": done}).outcome, "done")
        stopped = self.run_of(W.TERMINATED, going)
        self.assertEqual((stopped.outcome, stopped.says, stopped.version),
                         ("stopped", "it was stopped by hand on the engine", "v1"))
        older = self.run_of(W.RUNNING)  # a run of a build before the memo: running, where unknown
        self.assertEqual(older.outcome, "running")

    def test_none_when_it_never_had_one(self):
        from temporalio.service import RPCError, RPCStatusCode
        h = mock.MagicMock()
        h.describe = mock.AsyncMock(side_effect=RPCError("not found", RPCStatusCode.NOT_FOUND, b""))
        client = mock.Mock(get_workflow_handle=mock.Mock(return_value=h))
        self.assertIsNone(asyncio.run(production.rollout_run(client, "acme/app", "production")))


class RequestWaitsTest(unittest.TestCase):
    def test_a_request_that_waits_for_a_running_deploy_beats_until_it_is_made_and_has_no_time_of_its_own(self):
        """A rollout's request may wait as long as the deploy already running (the engine's own record waits for its
        end): the activity beats meanwhile, so a worker that dies is the heartbeat's to find, and the rollout gives it
        no start-to-close time of its own."""
        import ast
        import inspect
        import threading
        from pathlib import Path

        from temporalio.testing import ActivityEnvironment

        from engine.activities import production as production_acts
        from engine.workflows import rollout

        free, asked = threading.Event(), []

        class Waits:
            def request(self, root, record_name, version, rollback, by, wait=False):  # noqa: ANN001
                asked.append(wait)
                free.wait(10)
                return {"id": "d1"}

            def paused(self, root, record_name):  # noqa: ANN001
                return None

        beats: list[object] = []
        env = ActivityEnvironment()
        env.on_heartbeat = lambda *details: beats.append(details)
        inst = mock.Mock(record_name="production/engine")
        with mock.patch.object(production_acts, "_setup", lambda s, p: (Path("."), object(), Waits())), \
                mock.patch.object(production_acts, "_instance", lambda *a: inst), \
                mock.patch.object(production, "asks", lambda r, d: None), \
                mock.patch.object(production_acts, "HEARTBEAT_EVERY", 0.05):
            threading.Timer(0.5, free.set).start()
            got = asyncio.run(env.run(production_acts.ProductionActivities(lambda: None).request,  # type: ignore[arg-type]
                                      "acme/app", "production/engine", "v1", "delivery"))
        self.assertEqual((got, asked), ("d1", [True]))
        self.assertGreater(len(beats), 2)
        call = next(n for n in ast.walk(ast.parse(inspect.getsource(rollout)))
                    if isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant)
                    and n.args[0].value == "production_request")
        given = {k.arg: ast.unparse(k.value) for k in call.keywords}
        self.assertEqual((given["start_to_close_timeout"], given["heartbeat_timeout"]), ("UNTIL_IT_ENDS", "HEARTBEAT_TIMEOUT"))


if __name__ == "__main__":
    unittest.main()
