"""The engine's operations (engine/ops.py) against a real local Temporal server: each action's effect is checked
through `snapshot()`, the read the CLI and the desk share, and each change lands in the action log."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from temporalio.client import Client
from temporalio.service import RPCError

from factory_runtime.temporal import data_converter
from factory_runtime.testing import local_env
from engine import cli, ops, schedules, settings as settings_mod
from engine.desk import overview, pages
from engine.factory import enginesource, install, runlog
from engine.settings import NAMESPACE, EngineSettings
from engine.worker import make_worker
from tests import STATE
from tests.repo_fixture import QA_SCHEDULE, git, make_repo

SID = QA_SCHEDULE


class Isolated:
    """engine.toml, the builds and the state in a temp dir, never the machine's own install."""

    def isolate(self, case: unittest.TestCase) -> Path:
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        for target, name, value in ((install, "SETTINGS", base / "engine.toml"),
                                    (install, "BUILDS", base / "builds"), (install, "CURRENT", base / "current"),
                                    (install, "DESK_TOKEN", base / "desk.token"), (install, "SOURCE", base / "source"),
                                    (install, "DEPLOY_SOURCE", base / "deploy-source.toml"),
                                    (install, "DEPLOY_CLONE", base / "deploy-clone"),
                                    (install, "AUTO_DEPLOY", base / "auto-deploy")):
            patch = mock.patch.object(target, name, value)
            patch.start()
            case.addCleanup(patch.stop)
        return base


class OpsServerTest(unittest.IsolatedAsyncioTestCase, Isolated):
    async def asyncSetUp(self):
        self.env = await local_env(
            namespace=NAMESPACE, data_converter=data_converter())
        self.addAsyncCleanup(self.env.shutdown)
        self.client: Client = self.env.client
        self.base = self.isolate(self)
        self.repo, self.state, tmp = make_repo("true")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.environ.__setitem__, "FACTORY_ENGINE_STATE", STATE)  # back to the tests' own
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\n')
        self.settings = settings_mod.load()

    def actions(self) -> list[ops.Change]:
        return ops.read_actions(self.settings)

    async def test_a_checkout_that_is_gone_keeps_its_schedules_and_needs_you(self):
        await ops.reconcile(self.client, self.settings)
        moved = self.repo.with_name("moved-away")
        self.repo.rename(moved)
        self.addCleanup(moved.rename, self.repo)
        report = await ops.reconcile(self.client, self.settings)  # never raises: the repo can't be read
        self.assertTrue(any(line.startswith("needs you: demo — its checkout is gone") for line in report), report)
        self.assertFalse(any(line.startswith("deleted") for line in report), report)
        await self.client.get_schedule_handle(SID).describe()  # still there, named by the checkout it runs in
        snap = await ops.snapshot(self.client, self.settings)
        self.assertEqual([(r.project, r.label, r.key) for r in snap.repos], [("", "demo", str(self.repo))])
        self.assertEqual([f.schedule.schedule_id for f in snap.repos[0].flows], [SID])  # still shown, still its own
        self.assertEqual(await ops.flow_schedule_ids(self.client, str(self.repo), "qa"), [SID])  # can be paused

    async def test_a_snapshot_shows_the_repos_their_flows_schedules_and_the_builds(self):
        await ops.reconcile(self.client, self.settings)
        build = install.BUILDS / "abc123"
        build.mkdir(parents=True)
        (build / install.COMMIT).write_text("f00d\n")
        install.CURRENT.write_text("abc123")
        snap = await ops.snapshot(self.client, self.settings)
        (repo,) = snap.repos
        self.assertEqual((repo.project, repo.problem), ("local/demo", None))
        (qa,) = repo.flows
        self.assertEqual((qa.process, qa.index, qa.schedule.schedule_id), ("qa", 0, SID))
        self.assertEqual((qa.schedule.paused, qa.schedule.note), (True, schedules.NEW_FLOW_NOTE))
        self.assertIsNotNone(qa.schedule.next_run)
        self.assertEqual([s.schedule_id for s in snap.schedules], [SID])
        (b,) = snap.builds
        self.assertEqual((b.build_id, b.commit, b.current, snap.current_build), ("abc123", "f00d", True, "abc123"))
        assert b.server is not None
        self.assertFalse(b.server.known)

    async def test_a_read_never_fetches(self):
        await ops.reconcile(self.client, self.settings)
        with mock.patch.object(schedules, "fetch_default", side_effect=AssertionError("a read fetched")), \
             mock.patch.object(schedules.subprocess, "run", wraps=schedules.subprocess.run) as run:
            snap = await ops.snapshot(self.client, self.settings)
        self.assertIsNone(snap.repos[0].problem)
        self.assertFalse([c for c in run.call_args_list if "fetch" in c.args[0]])

    async def test_pause_and_resume_show_in_the_snapshot_and_the_log(self):
        await ops.reconcile(self.client, self.settings)
        await ops.resume(self.client, self.settings, SID, "first run was good")
        snap = await ops.snapshot(self.client, self.settings)
        qa = next(s for s in snap.schedules if s.schedule_id == SID)
        self.assertEqual((qa.paused, qa.note), (False, "first run was good"))
        await ops.pause(self.client, self.settings, SID, who="desk")
        snap = await ops.snapshot(self.client, self.settings)
        qa = next(s for s in snap.schedules if s.schedule_id == SID)
        self.assertEqual((qa.paused, qa.note), (True, "paused by hand"))
        last = self.actions()[-1]
        self.assertEqual((last.who, last.action, last.target), ("desk", "pause", SID))
        self.assertEqual((last.before, last.after), ({"paused": False, "note": "first run was good"},
                                                     {"paused": True, "note": "paused by hand"}))

    async def test_pausing_a_schedule_reconcile_has_not_made_is_refused(self):
        with self.assertRaises(ops.OpError) as caught:
            await ops.pause(self.client, self.settings, SID)
        self.assertIn("no such schedule", str(caught.exception))

    async def test_set_current_routes_new_runs_to_a_build_and_is_logged(self):
        build = f"test-{uuid.uuid4().hex[:8]}"
        async with make_worker(self.client, self.settings, build=build):
            for _ in range(50):  # the version exists once the worker has polled
                try:
                    change = await ops.set_current(self.client, self.settings, build)
                    break
                except RPCError:
                    await asyncio.sleep(0.2)
        self.assertEqual((change.action, change.before, change.after), ("set-current", None, build))
        self.assertEqual(self.actions()[-1].action, "set-current")

    async def test_remove_then_add_a_repo(self):
        await ops.reconcile(self.client, self.settings)
        still = runlog.start("local/demo", str(self.repo), "qa", executor="engine")  # a run still open
        removed = await ops.remove_repo(self.client, self.settings, str(self.repo))
        self.assertIn(f"deleted {SID} (no longer in config)", removed.report)
        self.assertEqual([r.id for r in removed.open_runs], [still.id])  # it finishes on its own
        self.assertEqual(settings_mod.load().repos, ())
        snap = await ops.snapshot(self.client, settings_mod.load())
        self.assertEqual((snap.repos, snap.schedules), ((), ()))

        added = await ops.add_repo(self.client, settings_mod.load(), str(self.repo), who="desk")
        self.assertFalse(added.unchanged)
        self.assertIn(f"created {SID} (0 2 * * *, paused until a first run by hand)", added.report)
        snap = await ops.snapshot(self.client, settings_mod.load())
        self.assertEqual([r.project for r in snap.repos], ["local/demo"])
        log = self.actions()
        self.assertEqual([(a.who, a.action) for a in log if a.action.endswith("-repo")],
                         [("cli", "remove-repo"), ("desk", "add-repo")])
        self.assertEqual(log[-1].after, [str(self.repo.resolve())])

        again = await ops.add_repo(self.client, settings_mod.load(), str(self.repo))
        self.assertTrue(again.unchanged)
        self.assertEqual(len(self.actions()), len(log))  # nothing changed, nothing logged

    async def test_a_repo_without_a_factory_toml_on_its_default_branch_is_not_added(self):
        other, _, tmp = make_repo("true")
        self.addCleanup(tmp.cleanup)
        (other / ".factory.toml").unlink()
        git("commit", "-qam", "opt out", cwd=other)
        git("push", "-q", "origin", "main", cwd=other)
        with self.assertRaises(ops.OpError) as caught:
            await ops.add_repo(self.client, self.settings, str(other))
        self.assertIn("not opted in", str(caught.exception))
        with self.assertRaises(ops.OpError):
            await ops.add_repo(self.client, self.settings, str(other / "missing"))
        for relative in (".", "repo", "../repo"):
            with self.assertRaises(ops.OpError) as caught:
                await ops.add_repo(self.client, self.settings, relative)
            self.assertIn("absolute path or a ~/… path", str(caught.exception))
        self.assertEqual(settings_mod.load().repos, (str(self.repo),))

    async def test_a_refused_config_needs_you_everywhere_with_its_fix_and_keeps_its_schedules(self):
        await ops.reconcile(self.client, self.settings)
        toml = self.repo / ".factory.toml"
        toml.write_text(toml.read_text() + '\n[land]\nwith = "skill:land"\n')  # a key a newer factory took away
        git("commit", "-qam", "an old key", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)

        report = await ops.reconcile(self.client, self.settings)
        said = next(line for line in report if line.startswith("needs you: local/demo — its settings are refused: "))
        self.assertIn("origin/main:.factory.toml: unknown section [land]", said)
        self.assertIn("Fix .factory.toml on its default branch in a PR to local/demo", said)
        snap = await ops.snapshot(self.client, self.settings)
        self.assertEqual([s.schedule_id for s in snap.schedules], [SID])  # left alone, not deleted
        (repo,) = snap.repos
        assert repo.problem is not None
        self.assertEqual((repo.project, repo.problem.kind, repo.processes), ("local/demo", "settings", {}))
        self.assertEqual([f.schedule.schedule_id for f in repo.flows], [SID])  # still shown

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            await cli.cmd_status(self.client, self.settings, cli.parser().parse_args(["status"]))
        first = out.getvalue().splitlines()[0]  # what needs the principal comes first
        self.assertTrue(first.startswith("local/demo: ✕ Can’t be read — its settings are refused: origin/main:.factory.toml: "
                                         "unknown section [land]"), first)
        self.assertIn("`factory config` in its checkout shows the same", first)

        needs = overview.needs_html(overview.problems(overview.Reads(pages.Live(snap)), self.settings, "f"))
        self.assertIn('<span>Its settings are refused</span></span> <strong><a href="/projects#repo-local~demo">demo'
                      '</a></strong>', needs)
        self.assertIn('data-state="failed"', needs)
        self.assertIn("<span>Its settings are refused</span>", needs)  # a shape and a word, never colour alone
        self.assertIn("<strong>What to do:</strong> Fix .factory.toml", needs)
        self.assertNotIn("Nothing needs you", needs)
        card = pages.project_card(repo, None, None, full=True, settings=self.settings)
        self.assertIn("Can’t be read", card)
        self.assertIn("not read while its settings are refused (above)", card)  # Flows: says why, never a bare dash
        self.assertIn("As they were before it broke", card)
        self.assertNotIn('href="/flow?', card)  # its flow pages can't be read either: no link to a dead end
        with self.assertRaises(ops.OpError) as caught:
            await ops.run_flow(self.client, self.settings, str(self.repo), "qa")
        self.assertIn("demo: its settings are refused: ", str(caught.exception))
        self.assertEqual(await ops.flow_schedule_ids(self.client, str(self.repo), "qa"), [SID])  # still pausable

    async def test_a_repo_ahead_of_the_engine_says_deploy_not_fix_the_repo(self):
        await ops.reconcile(self.client, self.settings)
        toml = self.repo / ".factory.toml"
        toml.write_text(toml.read_text() + '\n[land]\nwith = "skill:land"\n')  # refused by this build
        git("commit", "-qam", "a key this build predates", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        with mock.patch.object(schedules.install, "newer_reads", lambda root, ref: True):  # the source reads it
            report = await ops.reconcile(self.client, self.settings)
            snap = await ops.snapshot(self.client, self.settings)
        said = next(line for line in report if line.startswith("needs you: local/demo — the engine is older"))
        self.assertIn("Deploy the engine", said)
        self.assertNotIn("Fix .factory.toml", said)  # the repo is not at fault
        (repo,) = snap.repos
        assert repo.problem is not None
        self.assertEqual(repo.problem.kind, "engine behind")
        self.assertEqual([s.schedule_id for s in snap.schedules], [SID])  # its schedules stay as they were

    # ---- the engine deploys itself (ops.auto_deploy): the opt-in, the trigger, and every reason it holds ----------

    def auto(self, *, opted=True, behind=False, pick=None, unfit="", plan=None, refresh=None, deploys=(), cfg=None):
        """Run one pass with the world faked at its edges: the opt-in, the repos, the deploy source, the deploys so far.
        Returns (result, what start_deploy was asked, how often the source was refreshed)."""
        wanted = schedules.Wanted()
        if behind:
            wanted.unreadable["/r"] = ("local/demo", schedules.behind("a key it predates"))
        calls = {"started": [], "refreshed": 0}

        class Source:
            root = Path("/nowhere")

            def refresh(self_):
                calls["refreshed"] += 1
                if refresh:
                    raise refresh

            def unfit(self_):
                return unfit

        plan = plan if plan is not None else ops.DeployPlan("~/clone", "h2", "main", "b1", "h1", None)

        def start(settings, who="desk", commit=None):
            calls["started"].append(commit)
            return ops.DeployRun("d1", "", "running", None, {})
        with mock.patch.object(install, "auto_deploy_on", lambda: opted), \
                mock.patch.object(schedules, "desired", lambda s: wanted), \
                mock.patch.object(install, "deploy_source_config", lambda: cfg or enginesource.Config()), \
                mock.patch.object(install, "deploy_source", lambda c=None: Source()), \
                mock.patch.object(ops, "deploy_plan", lambda s: plan), \
                mock.patch.object(enginesource, "newest", lambda *a, **k: pick or enginesource.Pick()), \
                mock.patch.object(ops, "recent_deploys", lambda s, limit=5: list(deploys)), \
                mock.patch.object(ops, "start_deploy", start):
            return ops.auto_deploy(self.settings), calls["started"], calls["refreshed"]

    def later(self):
        """An hour on: the pause after a deploy it started is over (the log it is read from is the clock here)."""
        (self.settings.state / ops.ACTIONS_LOG).unlink(missing_ok=True)

    def said(self):
        return [c.after for c in ops.read_actions(self.settings) if c.action == "auto-deploy"]

    async def test_a_newer_shippable_merge_is_deployed_by_itself_though_the_engine_can_read_every_repo(self):
        # The reported case: a merge changes the engine's code, nothing makes a repo unreadable, and still it must ship.
        result, started, refreshed = self.auto(pick=enginesource.Pick("c" * 40))
        self.assertEqual((result.started, started, refreshed), ("d1", ["c" * 40], 1))
        self.assertEqual(self.said(), [{"started": "d1", "commit": "c" * 40}])

    async def test_it_is_off_until_opted_in_and_then_silent_while_there_is_nothing_to_ship(self):
        self.assertEqual(self.auto(opted=False, pick=enginesource.Pick("c" * 40))[1:], ([], 0))  # never touched
        result, started, _ = self.auto()
        self.assertEqual((result, started, self.said()), (ops.AutoDeployResult(), [], []))  # healthy: no word, no log

    async def test_when_behind_a_newer_merge_alone_does_not_deploy_but_a_repo_ahead_does(self):
        only_behind, newer = enginesource.Config(when="behind"), enginesource.Pick("c" * 40)
        self.assertEqual(self.auto(cfg=only_behind, pick=newer)[1], [])  # a newer merge, no repo needs it: not asked
        self.assertEqual(self.auto(cfg=only_behind, pick=newer, behind=True)[1], ["c" * 40])

    async def test_a_repo_ahead_with_nothing_shippable_is_held_with_a_reason_said_once(self):
        first = self.auto(behind=True)[0]
        self.assertIn("no merge that may ship", first.held)
        self.auto(behind=True)
        self.assertEqual(len(self.said()), 1)  # said once, not every pass

    async def test_a_deploy_that_runs_now_is_waited_for_and_the_source_is_not_touched(self):
        busy = ops.DeployPlan("~/clone", "h2", "main", "b1", "h1", "a deploy")
        result, started, refreshed = self.auto(pick=enginesource.Pick("c" * 40), plan=busy)
        self.assertEqual((started, refreshed), ([], 0))  # the clone's tree is never moved under a running deploy
        self.assertIn("is running", result.held)

    async def test_a_source_that_cannot_be_reached_is_held_said_once_and_ships_nothing(self):
        down = enginesource.SourceError("fetching git@example.com:o/r.git failed: offline")
        for _ in range(3):
            result, started, _ = self.auto(pick=enginesource.Pick("c" * 40), refresh=down)
        self.assertEqual((started, "offline" in result.held, len(self.said())), ([], True, 1))

    async def test_a_notable_finding_is_held_but_a_quiet_one_is_not(self):
        rewritten = enginesource.Pick(why="the running build was made from abc, which main does not contain: deploy once by hand", notable=True)
        self.assertIn("deploy once by hand", self.auto(pick=rewritten)[0].held)
        self.assertEqual(self.auto(pick=enginesource.Pick(why="none of the last 15 merges has passed CI yet"))[0],
                         ops.AutoDeployResult())  # CI still running is normal, said to no one

    async def test_a_commit_that_deployed_before_is_never_started_again_by_itself(self):
        # A person who rolled back stays rolled back: the next merge ships, this one is not redeployed in 5 minutes.
        done = ops.DeployRun("d0", "", "done", 0, {"head": "c" * 40})
        result, started, _ = self.auto(pick=enginesource.Pick("c" * 40), deploys=[done])
        self.assertEqual((started, "deployed before" in result.held), ([], True))

    async def test_a_commit_whose_deploy_keeps_failing_is_left_to_a_person_after_three_tries(self):
        failed = [ops.DeployRun(f"d{i}", "", "failed", 1, {"head": "c" * 40}) for i in range(ops.AUTO_DEPLOY_ATTEMPTS)]
        result, started, _ = self.auto(pick=enginesource.Pick("c" * 40), deploys=failed[:-1])
        self.assertEqual(started, ["c" * 40])  # fewer than three: tried again (a transient failure heals)
        self.later()
        result, started, _ = self.auto(pick=enginesource.Pick("c" * 40), deploys=failed)
        self.assertEqual((started, "failed 3 times" in result.held), ([], True))
        self.later()
        other, started, _ = self.auto(pick=enginesource.Pick("d" * 40), deploys=failed)
        self.assertEqual(started, ["d" * 40])  # the next merge ships

    async def test_a_deploy_it_started_within_the_hour_that_did_not_cure_it_is_not_followed_by_another(self):
        self.auto(behind=True, pick=enginesource.Pick("c" * 40))
        again = self.auto(behind=True, pick=enginesource.Pick("d" * 40))[0]
        self.assertIn("did not cure", again.held)

    async def test_a_persons_own_checkout_is_not_a_release_unless_a_repo_needs_it(self):
        topic = "the source checkout is on topic, not main"
        self.assertEqual(self.auto(pick=enginesource.Pick("c" * 40), unfit=topic)[0], ops.AutoDeployResult())
        held = self.auto(behind=True, pick=enginesource.Pick("c" * 40), unfit=topic)[0]
        self.assertIn("is on topic", held.held)

    async def test_what_it_last_said_is_one_line_for_the_desk(self):
        self.assertEqual(ops.auto_deploy_says(self.settings), "")
        self.auto(pick=enginesource.Pick("c" * 40))
        self.assertIn("last deployed by itself", ops.auto_deploy_says(self.settings))
        self.auto(behind=True)
        self.assertIn("waiting since", ops.auto_deploy_says(self.settings))

    async def test_the_deploy_source_is_one_action_for_every_face(self):
        with mock.patch.object(install, "DEPLOY_SOURCE", Path(tempfile.mkdtemp()) / "deploy-source.toml"):
            change = ops.set_deploy_source(self.settings, {"ci": "none"}, who="desk")
            self.assertEqual((change.who, change.action), ("desk", "deploy-source-setting"))
            self.assertEqual(install.deploy_source_config().ci, "none")
            with self.assertRaises(ops.OpError):
                ops.set_deploy_source(self.settings, {"ci": "maybe"})
            self.assertEqual(install.deploy_source_config().ci, "none")  # a refused change writes nothing
            ops.set_deploy_source(self.settings, {"ci": "gate"})
            self.assertFalse(install.DEPLOY_SOURCE.exists())  # back to the defaults: no file

    async def test_the_opt_in_is_one_action_for_every_face(self):
        with mock.patch.object(install, "AUTO_DEPLOY", Path(tempfile.mkdtemp()) / "auto-deploy"):
            self.assertFalse(install.auto_deploy_on())
            change = ops.set_auto_deploy(self.settings, True, who="desk")
            self.assertEqual((change.who, change.action, change.before, change.after), ("desk", "auto-deploy-setting", False, True))
            self.assertTrue(install.auto_deploy_on())
            ops.set_auto_deploy(self.settings, False)
            self.assertFalse(install.auto_deploy_on())

    async def test_status_prints_one_line_per_schedule_and_run(self):
        await ops.reconcile(self.client, self.settings)
        run = runlog.start("local/demo", str(self.repo), "qa", target="task", subject="T-1", executor="engine")
        runlog.finish(run.id, "failed")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            await cli.cmd_status(self.client, self.settings, cli.parser().parse_args(["status"]))
        lines = out.getvalue().splitlines()
        self.assertTrue(any(line.startswith(f"{SID}: ‖ Paused ({schedules.NEW_FLOW_NOTE}), next ") for line in lines))
        self.assertIn("demo · qa · T-1: ✕ Failed (engine, started ", "\n".join(lines))
        desk = next(line for line in lines if line.startswith("desk: "))
        self.assertIn(f"{self.settings.desk_url}/ — ", desk)
        self.assertNotIn("token", desk)  # the sign-in link is `factory engine desk`'s alone
        self.assertFalse(install.DESK_TOKEN.exists())  # status never makes the token


class SpendSwitchCliTest(unittest.TestCase, Isolated):
    def test_spend_off_and_on_write_the_file_and_the_log_without_a_server(self):
        self.isolate(self)
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        with mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": state.name}), \
             mock.patch.object(cli, "get_client", side_effect=AssertionError("no server needed")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(asyncio_run(cli.run(["spend", "off"])), 0)
                self.assertEqual(asyncio_run(cli.run(["spend", "off"])), 0)
            self.assertFalse(settings_mod.load().unattended)
            self.assertIn("spend switch off: runs wait at their next agent step", out.getvalue())
            self.assertIn("(it already was)", out.getvalue())
            asyncio_run(cli.run(["spend", "on"]))
            self.assertTrue(settings_mod.load().unattended)
            log = [json.loads(line) for line in (Path(state.name) / ops.ACTIONS_LOG).read_text().splitlines()]
        self.assertEqual([(e["who"], e["action"], e["before"], e["after"]) for e in log],
                         [("cli", "spend", True, False), ("cli", "spend", False, True)])  # the no-op is not logged


def asyncio_run(coro):  # type: ignore[no-untyped-def]
    return asyncio.run(coro)


class SettingsKeysTest(unittest.TestCase):
    def load(self, text: str) -> EngineSettings:
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write(text)
        self.addCleanup(os.unlink, f.name)
        return settings_mod.load(Path(f.name))

    def test_the_desk_listens_on_loopback_and_is_reached_at_its_public_url(self):
        default = EngineSettings()
        self.assertEqual((default.listen_host, default.listen_port, default.desk_url),
                         ("127.0.0.1", 8245, "http://localhost:8245"))
        moved = self.load('listen = "127.0.0.1:9000"\n')
        self.assertEqual(moved.desk_url, "http://localhost:9000")  # follows the port it listens on
        public = self.load('listen = "0.0.0.0:8245"\npublic_url = "https://desk.example.ts.net/"\n')
        self.assertEqual(public.desk_url, "https://desk.example.ts.net")
        said = self.load('public_url = "HTTPS://Desk.Example.TS.net:443/"\n')
        self.assertEqual(said.desk_url, "https://desk.example.ts.net")  # as a browser sends it back: else locked out
        self.assertEqual(self.load('public_url = "http://desk.lan:8245"\n').desk_url, "http://desk.lan:8245")
        self.assertIsNone(public.address_problem())  # https: the token never crosses the network in clear text

    def test_plain_http_beyond_loopback_needs_a_network_that_encrypts(self):
        lan = self.load('listen = "0.0.0.0:8245"\npublic_url = "http://desk.lan:8245"\n')
        self.assertIn("network_encrypts", lan.address_problem() or "")
        tailnet = self.load('listen = "100.64.0.7:8245"\npublic_url = "http://desk.tail:8245"\nnetwork_encrypts = true\n')
        self.assertIsNone(tailnet.address_problem())
        self.assertIn("public_url", self.load('listen = "0.0.0.0:8245"\nnetwork_encrypts = true\n').address_problem() or "")

    def test_addresses_and_the_machine_id_are_checked_when_read(self):
        for text, words in (('listen = "8245"\n', "host:port"), ('listen = "x:99999"\n', "host:port"),
                            ('public_url = "desk.example"\n', "public_url"),
                            ('public_url = "https://desk.example/sub"\n', "no path"),
                            ('public_url = "https://me@desk.example"\n', "no user"),
                            ('public_url = "https://localhost:8245"\n', "loopback"),
                            ('listen = "[::1]:8245"\n', "IPv4"),
                            ('machine = "Home Mac"\n', "fleet id"), ('desk_port = 8245\n', "unknown key")):
            with self.assertRaises(ValueError) as caught:
                self.load(text)
            self.assertIn(words, str(caught.exception), text)
        self.assertEqual(self.load('machine = "home-mbp"\n').machine, "home-mbp")
        self.assertRegex(EngineSettings().machine, r"^[a-z0-9-]+$")  # the default: from the host name

    def test_the_settings_path_has_one_owner(self):
        with mock.patch.object(install, "SETTINGS", Path("/elsewhere/engine.toml")):
            self.assertEqual(settings_mod.config_path(), Path("/elsewhere/engine.toml"))

    def test_a_corrupt_log_line_is_skipped(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        settings = EngineSettings(state=Path(state.name))
        ops.log_action(settings, "cli", "spend", "unattended", True, False)
        with open(Path(state.name) / ops.ACTIONS_LOG, "a") as log:
            log.write('{"time": "torn\n[1, 2]\n')
        ops.log_action(settings, "desk", "spend", "unattended", False, True)
        self.assertEqual([c.who for c in ops.read_actions(settings)], ["cli", "desk"])


if __name__ == "__main__":
    unittest.main()
