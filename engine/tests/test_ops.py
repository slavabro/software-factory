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
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from temporalio.client import Client
from temporalio.service import RPCError

from factory_runtime.temporal import data_converter
from factory_runtime.testing import local_env
from engine import attributes
from engine import cli, ops, schedules, settings as settings_mod
from engine.activities import upkeep
from engine.desk import overview, pages
from engine.factory import flowstats as factory_flowstats
from engine.factory import install, runlog
from engine.settings import NAMESPACE, EngineSettings
from engine.worker import make_worker
from engine.models import FlowRef
from tests.repo_fixture import PROJECT, QA_FLOW, QA_SCHEDULE, git, make_repo
from tests.test_flows_desk import API, WEB, Fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
from test_runlog import write_run  # noqa: E402 — runs written at given times (tests/test_runlog.py)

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
                                    (install, "DEPLOY_CLONE", base / "deploy-clone")):
            patch = mock.patch.object(target, name, value)
            patch.start()
            case.addCleanup(patch.stop)
        return base


class OpsServerTest(unittest.IsolatedAsyncioTestCase, Isolated):
    async def asyncSetUp(self):
        self.env = await local_env(search_attributes=attributes.KEYS,
            namespace=NAMESPACE, data_converter=data_converter())
        self.addAsyncCleanup(self.env.shutdown)
        self.client: Client = self.env.client
        self.base = self.isolate(self)
        self.repo, self.state, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\n')
        self.settings = settings_mod.load()

    def actions(self) -> list[ops.Change]:
        return ops.read_actions(self.settings)

    async def test_the_namespace_keeps_history_as_the_setting_says_and_has_the_engines_search_attributes(self):
        from dataclasses import replace

        from temporalio.api.operatorservice.v1 import ListSearchAttributesRequest
        from temporalio.api.workflowservice.v1 import DescribeNamespaceRequest

        async def kept() -> int:
            got = await self.client.workflow_service.describe_namespace(DescribeNamespaceRequest(namespace=NAMESPACE))
            return got.config.workflow_execution_retention_ttl.ToTimedelta().days
        said = await ops.ensure_namespace(self.client, replace(self.settings, retention_days=12))
        self.assertEqual((await kept(), len(said)), (12, 1))  # set; the attributes the env declared stand
        self.assertEqual(await ops.ensure_namespace(self.client, replace(self.settings, retention_days=12)), [])
        self.assertEqual(await ops.ensure_namespace(self.client, replace(self.settings, retention_days=7)),
                         [f"updated namespace {NAMESPACE}: history kept 7 days (was 12)"])
        listed = await self.client.operator_service.list_search_attributes(
            ListSearchAttributesRequest(namespace=NAMESPACE))
        self.assertLessEqual({k.name for k in attributes.KEYS}, set(listed.custom_attributes))

    async def test_every_engine_schedule_skips_overlap_so_a_machine_that_slept_runs_each_once(self):
        """A flow's schedule leaves its catchup window to Temporal's own, so a tick missed while the machine slept runs
        on waking however long it slept; overlap SKIP makes that one run. Unchanged, nothing is set again."""
        from temporalio.client import ScheduleOverlapPolicy

        report = await ops.reconcile(self.client, self.settings)
        ids = [s.id async for s in await self.client.list_schedules()]
        self.assertIn(SID, ids)
        self.assertIn(schedules.SWEEP_SCHEDULE, ids)
        for sid in ids:
            desc = await self.client.get_schedule_handle(sid).describe()
            self.assertEqual(desc.schedule.policy.overlap, ScheduleOverlapPolicy.SKIP, sid)
        self.assertTrue(report)
        self.assertFalse([x for x in await ops.reconcile(self.client, self.settings)
                          if x.startswith(("created", "updated"))])  # the server's catchup window is no drift

    async def test_a_machine_schedule_ticks_as_its_setting_says_and_follows_a_change(self):
        await ops.reconcile(self.client, self.settings)
        sweep = await self.client.get_schedule_handle(schedules.SWEEP_SCHEDULE).describe()
        self.assertEqual([i.every for i in sweep.schedule.spec.intervals],
                         [timedelta(seconds=self.settings.heartbeat_timeout_seconds)])  # the net: once per bound
        sid = "test/every"
        made = await schedules.ensure_every(self.client, sid, "EventPoll", timedelta(seconds=60), True, "made", "")
        self.assertEqual(made, f"created {sid} (made)")
        self.assertEqual(await schedules.ensure_every(self.client, sid, "EventPoll", timedelta(seconds=60), True,
                                                      "made", ""), "")  # as set: left alone
        said = await schedules.ensure_every(self.client, sid, "EventPoll", timedelta(seconds=45), True, "made", "")
        self.assertEqual(said, f"updated {sid} (made)")
        desc = await self.client.get_schedule_handle(sid).describe()
        self.assertEqual([i.every for i in desc.schedule.spec.intervals], [timedelta(seconds=45)])
        from dataclasses import replace
        ticking = replace(self.settings, poll_seconds=30)  # the one tick where GitHub sends a laptop no event
        await schedules.ensure_event_poll(self.client, True, ticking)
        await schedules.ensure_ci_control(self.client, True, ticking)
        for sid in (schedules.EVENTS_SCHEDULE, schedules.CI_SCHEDULE):
            desc = await self.client.get_schedule_handle(sid).describe()
            self.assertEqual([i.every for i in desc.schedule.spec.intervals], [timedelta(seconds=30)], sid)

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
        self.assertIn(SID, [f.schedule.schedule_id for f in snap.repos[0].flows])  # still shown, still its own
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
        (qa,) = [f for f in repo.flows if f.process == "qa"]
        self.assertEqual((qa.process, qa.index, qa.schedule.schedule_id), ("qa", 0, SID))
        self.assertEqual((qa.schedule.paused, qa.schedule.note), (True, schedules.NEW_FLOW_NOTE))
        self.assertIsNotNone(qa.schedule.next_run)
        self.assertEqual({s.schedule_id for s in snap.schedules}, {f.schedule.schedule_id for f in repo.flows})
        (b,) = snap.builds
        self.assertEqual((b.build_id, b.commit, b.current, snap.current_build), ("abc123", "f00d", True, "abc123"))
        assert b.server is not None
        self.assertFalse(b.server.known)

    async def test_a_schedule_shows_its_last_run_from_temporal(self):
        """The audit's item: each schedule's last run is Temporal's own (recent_actions), read in the same describe
        that reads its args, shown in each face; none before it has run."""
        from engine import cli
        from engine.desk import pages

        await ops.reconcile(self.client, self.settings)
        snap = await ops.snapshot(self.client, self.settings)
        self.assertIsNone(next(s for s in snap.schedules if s.schedule_id == SID).last_run)
        await self.client.get_schedule_handle(SID).trigger()
        for _ in range(50):  # the server records the action as it starts it
            qa = next(s for s in (await ops.snapshot(self.client, self.settings)).schedules if s.schedule_id == SID)
            if qa.last_run is not None:
                break
            await asyncio.sleep(0.1)
        self.assertIsNotNone(qa.last_run)
        self.assertIn(f"last {qa.last_run.isoformat(timespec='minutes')}", cli.schedule_line(qa))
        flow = ops.FlowSchedule("local/demo", "qa", 0, qa)
        self.assertIn("last ran", pages.schedule_words([flow], self.settings, ""))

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
        other, _, tmp = make_repo(self, "true")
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
        self.assertIn(SID, [s.schedule_id for s in snap.schedules])  # left alone, not deleted
        (repo,) = snap.repos
        assert repo.problem is not None
        self.assertEqual((repo.project, repo.problem.kind, repo.processes), ("local/demo", "settings", {}))
        self.assertIn(SID, [f.schedule.schedule_id for f in repo.flows])  # still shown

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
        with mock.patch.object(schedules.install, "source_reads",  # the source reads it
                               lambda root, ref: install.SourceRead({"gate_check": "CI OK", "non_gating": []})):
            report = await ops.reconcile(self.client, self.settings)
            snap = await ops.snapshot(self.client, self.settings)
        said = next(line for line in report if line.startswith("needs you: local/demo — the engine is older"))
        self.assertIn("Deploy the engine", said)
        self.assertNotIn("Fix .factory.toml", said)  # the repo is not at fault
        (repo,) = snap.repos
        assert repo.problem is not None
        self.assertEqual(repo.problem.kind, "engine behind")
        self.assertIn(SID, [s.schedule_id for s in snap.schedules])  # its schedules stay as they were

    async def test_the_deploy_source_is_one_action_for_every_face(self):
        with mock.patch.object(install, "DEPLOY_SOURCE", Path(tempfile.mkdtemp()) / "deploy-source.toml"):
            change = ops.set_deploy_source(self.settings, {"from": "checkout"}, who="desk")
            self.assertEqual((change.who, change.action), ("desk", "deploy-source-setting"))
            self.assertEqual(install.deploy_source_config().source, "checkout")
            with self.assertRaises(ops.OpError):
                ops.set_deploy_source(self.settings, {"from": "ftp"})
            self.assertEqual(install.deploy_source_config().source, "checkout")  # a refused change writes nothing
            ops.set_deploy_source(self.settings, {"from": "origin"})
            self.assertFalse(install.DEPLOY_SOURCE.exists())  # back to the defaults: no file

    async def test_a_wrong_answer_at_a_revisable_decision_is_refused_before_any_flow_starts(self):
        """T5b (#456): Revise without words or by a script's token, and a note with an approval bound to the head, are
        the service's refusals: no flow starts and the run still waits for the same decision."""
        (self.repo / ".claude/skills/write-plan").mkdir(parents=True)
        (self.repo / ".claude/skills/write-plan/SKILL.md").write_text("---\nname: write-plan\ndescription: x\n---\n")
        (self.repo / ".factory/blocks").mkdir()
        (self.repo / ".factory/blocks/plan.toml").write_text(
            'kind = "agent"\nname = "Plan"\ndoes = "Plans."\nskill = "write-plan"\nruns_in = ["engine"]\n')
        (self.repo / ".factory/processes/merge.json").write_text(json.dumps({
            "name": "Merge", "runs_in": ["engine"], "triggers": [{"manual": True}],
            "steps": [{"id": "plan", "block": "repo:plan"},
                      {"id": "approve", "block": "factory:approve", "binds": "head",
                       "exits": {"revise": "revise-plan"}},
                      {"id": "revise-plan", "block": "repo:plan", "side": True, "resume": "plan",
                       "instructions": "Change only what the person asked for.", "exits": {"ok": "approve"}}]}))
        git("add", "-A", cwd=self.repo)
        git("commit", "-q", "-m", "a decision bound to the head", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        run = runlog.start("local/demo", str(self.repo), "merge", target="task", subject="T-1", executor="engine")
        runlog.begin(run.id, "approve")
        (item,) = [i for i in ops.inbox(self.settings) if i["run"] == run.id]
        self.assertIn("revise", item["outcomes"])
        self.assertFalse(item["approve_note"])  # bound to the head: nothing changes the work after it
        started = mock.patch.object(ops.flow_acts, "start_flow", side_effect=AssertionError("a flow started"))
        for outcome, person, note, said in (("revise", True, "", "revise is a person's, with what to change"),
                                            ("revise", True, "   ", "revise is a person's, with what to change"),
                                            ("revise", False, "Shorten the summary.", "revise is a person's"),
                                            ("approved", True, "Mind the docs.", "this approval takes no note")):
            with self.subTest(outcome=outcome, person=person, note=note), started as start:
                with self.assertRaises(ops.OpError) as caught:
                    await ops.answer_flow(self.client, self.settings, run.id, "approve", outcome, person=person,
                                          note=note)
                self.assertIn(said, str(caught.exception))
                start.assert_not_called()
                self.assertEqual([(i["run"], i["step"]) for i in ops.inbox(self.settings)], [(run.id, "approve")])
                still = runlog.get(run.id)
                assert still is not None and still.open_step is not None
                self.assertEqual((still.ended, still.open_step.step, still.open_step.result), (None, "approve", None))
        blind = mock.patch.object(ops.flow_acts, "merged", side_effect=OSError("the checkout is mid-update"))
        with blind, started as start:  # its wait can't be read: listed as unknown, with why, and never answered
            (item,) = [i for i in ops.inbox(self.settings) if i["run"] == run.id]
            self.assertIn("the checkout is mid-update", item["unread"])
            self.assertNotIn(run.id, ops.waiting_ids(self.settings))
            with self.assertRaises(ops.OpError) as caught:
                await ops.answer_flow(self.client, self.settings, run.id, "approve", "approved", ticked=True)
            self.assertIn("is unknown: OSError: the checkout is mid-update", str(caught.exception))
            start.assert_not_called()
        self.assertFalse([a for a in self.actions() if a.action == "flow-answer"])  # nothing was answered
        workflows = [w async for w in self.client.list_workflows()]
        self.assertEqual(workflows, [])  # and no flow reached Temporal

    def merge_flows(self, **flows: dict) -> None:
        """Each flow given as .factory/processes/<id>.json on the default branch (QA_FLOW's steps unless it names its
        own), pushed: what reconcile reads next."""
        for pid, body in flows.items():
            (self.repo / f".factory/processes/{pid}.json").write_text(json.dumps(
                {"name": pid, "runs_in": ["engine"], "steps": QA_FLOW["steps"], **body}, indent=2))
        git("add", ".", cwd=self.repo)
        git("commit", "-qm", "flows", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)

    async def flow_states(self, *flows: str) -> dict[str, tuple[bool, str]]:
        """Each schedule of these flows (default qa): (paused, note)."""
        snap = await ops.snapshot(self.client, self.settings)
        return {s.schedule_id: (s.paused, s.note) for s in snap.schedules
                if any(s.schedule_id.startswith(f"schedule/{PROJECT}/flow-{f}-") for f in flows or ("qa",))}

    async def test_adding_removing_or_reordering_an_event_trigger_leaves_every_schedule_id_and_paused_state(self):
        cron, events = {"schedule": "0 2 * * *"}, [{"event": "rollout.failed"}, {"event": "rollout.succeeded"}]
        await ops.reconcile(self.client, self.settings)
        await ops.resume(self.client, self.settings, SID, "on")
        for triggers in ([*events, cron, {"manual": True}], [events[1], cron, events[0]], [{"manual": True}, cron],
                         [cron]):
            self.merge_flows(qa={"triggers": triggers})
            report = await ops.reconcile(self.client, self.settings)
            self.assertFalse([x for x in report if x.startswith(("created", "deleted"))], (triggers, report))
            self.assertEqual(await self.flow_states(), {SID: (False, "on")}, triggers)

    async def test_reconcile_never_changes_a_schedules_paused_state_except_a_flow_that_is_new(self):
        await ops.reconcile(self.client, self.settings)
        await ops.resume(self.client, self.settings, SID, "on")
        # its cron edited, a second schedule added: the flow stays on, each of its schedules with it
        self.merge_flows(qa={"triggers": [{"schedule": "0 3 * * *"}, {"manual": True}, {"schedule": "0 4 * * 1"}]})
        await ops.reconcile(self.client, self.settings)
        second = f"schedule/{PROJECT}/flow-qa-1"
        self.assertEqual(await self.flow_states(), {SID: (False, "on"), second: (False, "on")})
        # turned off by hand, then its first schedule removed: the one left is still off
        for sid in (SID, second):
            await ops.pause(self.client, self.settings, sid, "off for now")
        self.merge_flows(qa={"triggers": [{"manual": True}, {"schedule": "0 4 * * 1"}]})
        await ops.reconcile(self.client, self.settings)
        self.assertEqual(await self.flow_states(), {SID: (True, "off for now")})
        # only a flow that had no schedule before starts paused, waiting for a first run by hand
        self.merge_flows(nightly={"triggers": [{"event": "rollout.failed"}, {"schedule": "0 1 * * *"}]})
        await ops.reconcile(self.client, self.settings)
        self.assertEqual(await self.flow_states("nightly"),
                         {f"schedule/{PROJECT}/flow-nightly-0": (True, schedules.NEW_FLOW_NOTE)})

    async def test_the_first_reconcile_moves_the_ids_numbered_among_all_triggers_with_their_state(self):
        # as the engine had them on 24 Dec: numbered by place among all of a flow's triggers
        before = {"landing": (3, True, schedules.NEW_FLOW_NOTE), "dispatch": (5, False, "first run was good"),
                  "upgrade": (0, False, "")}
        events = [{"event": "rollout.failed"}, {"event": "rollout.succeeded"}]
        self.merge_flows(
            landing={"triggers": [{"manual": True}, *events, {"schedule": "*/5 * * * *"}], "coalesce": True},
            dispatch={"triggers": [{"manual": True}, *events, *events, {"schedule": "*/10 * * * *"}]},
            upgrade={"triggers": [{"schedule": "0 6 * * 1"}, {"manual": True}]})
        for pid, (index, paused, note) in before.items():
            ref = FlowRef(repo=str(self.repo), project_id=PROJECT, process=pid)
            await self.client.create_schedule(ref.schedule_id(index), schedules.build(
                schedules.Desired(ref, index, "0 0 * * *"), paused=paused, note=note))
        report = await ops.reconcile(self.client, self.settings)
        self.assertEqual(await self.flow_states(*before), {
            f"schedule/{PROJECT}/flow-landing-0": (True, schedules.NEW_FLOW_NOTE),
            f"schedule/{PROJECT}/flow-dispatch-0": (False, "first run was good"),
            f"schedule/{PROJECT}/flow-upgrade-0": (False, "")})
        self.assertIn(f"deleted schedule/{PROJECT}/flow-landing-3 (no longer in config)", report)
        self.assertIn(f"deleted schedule/{PROJECT}/flow-dispatch-5 (no longer in config)", report)
        self.assertIn(f"updated schedule/{PROJECT}/flow-upgrade-0 (0 6 * * 1)", report)
        again = await ops.reconcile(self.client, self.settings)
        self.assertFalse([x for x in again if x.startswith(("created", "deleted", "updated"))], again)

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


class CommittedReadTest(unittest.TestCase, Isolated):
    def test_a_checkouts_merged_read_is_kept_for_its_latest_commit_only(self):
        """A commit never changes, and only a checkout's latest is read again: one kept read per checkout, however
        many commits it has merged."""
        self.isolate(self)
        repo, _, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        first = schedules.read_committed(repo)
        self.assertIs(schedules.read_committed(repo), first)  # the same commit: read once
        for n in range(3):
            (repo / f"note{n}").write_text("x")
            git("add", ".", cwd=repo)
            git("commit", "-qm", f"note {n}", cwd=repo)
            git("push", "-q", "origin", "main", cwd=repo)
            git("fetch", "-q", cwd=repo)
            schedules.read_committed(repo)
        kept = [k for k in schedules._COMMITTED if k == repo.resolve()]
        self.assertEqual(len(kept), 1)
        self.assertIsNot(schedules.read_committed(repo), first)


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


class EngineOffCliTest(unittest.TestCase, Isolated):
    def test_a_command_that_needs_the_server_says_the_engine_is_off_in_one_sentence(self):
        self.isolate(self)
        refused = RuntimeError("Failed client connect: Server connection error: tcp connect error, Connection refused")
        with mock.patch.object(cli, "get_client", side_effect=refused):
            with self.assertRaises(SystemExit) as caught:
                asyncio_run(cli.run(["status"]))
        message = str(caught.exception.code)
        self.assertEqual(message.count("\n"), 0)
        self.assertIn("the engine is off", message)
        self.assertIn("factory engine start", message)
        self.assertNotIn("Traceback", message)


def asyncio_run(coro):  # type: ignore[no-untyped-def]
    return asyncio.run(coro)


class ActionsLogTest(unittest.TestCase):
    """The actions log read newest first from its end: whole changes only, as read_actions reads them, and a reader
    with a window stops at its edge."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = mock.Mock(state=Path(tmp.name))
        self.log = Path(tmp.name) / ops.ACTIONS_LOG

    def write(self, changes: list[ops.Change], torn: bool = False) -> None:
        with open(self.log, "a") as f:
            for c in changes:
                f.write(json.dumps(c.__dict__) + "\n")
                if torn:
                    f.write('{"time": "cut off' + "\n")

    def test_it_reads_every_whole_change_newest_first_across_blocks(self):
        self.assertEqual(list(ops.actions_newest(self.settings)), [])  # no log yet
        block = os.stat(self.log.parent).st_blksize or io.DEFAULT_BUFFER_SIZE
        changes = [ops.Change(f"2026-12-0{1 + i % 9}T00:00:{i % 60:02d}+00:00", "cli", "a", f"t{i}", None,
                              "x" * (block * 3 if i == 7 else i)) for i in range(300)]  # one line spans blocks
        self.write(changes, torn=True)
        self.assertEqual(list(ops.actions_newest(self.settings)), ops.read_actions(self.settings)[::-1])
        self.assertEqual(list(ops.actions_newest(self.settings)), changes[::-1])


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

    def test_a_draining_builds_reader_skips_a_key_it_does_not_know_and_the_current_one_refuses_it(self):
        """The one writer and the current build validate; an older build, draining, never acts on a newer setting, so
        its reader leaves a key it doesn't know aside and says so in its log, instead of refusing the whole file."""
        from engine import settings as settings_mod
        from engine.factory import install
        with tempfile.TemporaryDirectory() as folder:
            builds = Path(folder) / "builds"
            mine = builds / "old1" / "engine" / "engine" / "settings.py"
            with mock.patch.object(install, "BUILDS", builds), \
                 mock.patch.object(install, "current_build", return_value="new2"):
                self.assertFalse(settings_mod.current_reader(mine))
                self.assertTrue(settings_mod.current_reader(builds / "new2" / "engine" / "engine" / "settings.py"))
                self.assertTrue(settings_mod.current_reader(Path(folder) / "checkout" / "engine" / "settings.py"))
            text = 'machine = "home-mbp"\nnewer_key = 1\n'
            with mock.patch.object(settings_mod, "current_reader", return_value=False), \
                 self.assertLogs("engine.settings", "WARNING") as said:
                self.assertEqual(self.load(text).machine, "home-mbp")
            self.assertIn("newer_key", said.output[0])
            with mock.patch.object(settings_mod, "current_reader", return_value=True), self.assertRaises(ValueError):
                self.load(text)

    def test_the_machines_limit_on_runs_is_a_whole_number_of_at_least_one(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "engine.toml"
            for text, limit in (("", os.cpu_count() or 1), ("max_parallel = 3\n", 3)):  # by default, its cores
                path.write_text(f"repos = []\n{text}")
                self.assertEqual(settings_mod.load(path).max_parallel, limit)
            for bad in ("0", "true", '"2"', "1.5"):
                with self.subTest(bad):
                    path.write_text(f"repos = []\nmax_parallel = {bad}\n")
                    with self.assertRaisesRegex(ValueError, "max_parallel is a whole number of at least 1"):
                        settings_mod.load(path)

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


class FlowFiguresOpsTest(unittest.TestCase):
    """#450 test 23: the settings a figure names are ones the Settings form offers."""

    def test_moves_are_step_fields(self):
        plan = [{"id": "make", "kind": "agent", "name": "Make", "settings": {"model": {"value": "sonnet"}}},
                {"id": "check", "kind": "script", "name": "Check", "on_fail": {"back_to": "make"}},
                {"id": "ok", "kind": "human", "name": "OK"},
                {"id": "call", "kind": "flow", "name": "Call"}]
        view = ops.FlowView("p", "", "f", "F", "origin/main", plan, {}, ("opus", "sonnet"), engine=True)
        offered = {f.key for entry in plan for f in ops.step_fields(view, entry)}
        moves = {k for m in factory_flowstats.METRICS for k in m.moves}
        self.assertTrue(moves)
        self.assertLessEqual(moves, offered, moves - offered)


class RunsBehindTest(Fixture, unittest.TestCase):
    """#450 test 26: the runs behind a figure, of one project or of every project a catalogue flow's row sums."""

    def test_runs_behind_project_and_home(self):
        now = datetime.now(timezone.utc)
        day = 86400
        write_run([
            {"id": "w1", "project": WEB, "process": "upgrade", "started": 7200, "ended": 3600, "result": "ok",
             "steps": [{"step": "upgrade", "begun": 7200, "ended": 6000, "result": "failed", "note": "web broke"},
                       {"step": "upgrade", "begun": 6000, "ended": 3600, "result": "ok"}]},
            {"id": "w-old", "project": WEB, "process": "upgrade", "started": 40 * day, "ended": 40 * day - 60,
             "result": "failed", "steps": [{"step": "upgrade", "begun": 40 * day, "ended": 40 * day - 60,
                                            "result": "failed"}]},
            {"id": "a1", "project": API, "process": "upgrade", "started": 5000, "ended": 4000, "result": "failed",
             "steps": [{"step": "upgrade", "begun": 5000, "ended": 4000, "result": "failed"}]},
        ], now)
        metric, runs, times, name = ops.runs_behind(self.settings, "upgrade", "failed", "upgrade", home="", now=now,
                                                  days=30)  # w-old is outside it
        self.assertEqual(metric.key, "failed")
        self.assertEqual([(r.id, r.project) for r in runs], [("a1", API), ("w1", WEB)])  # newest first, each its own
        self.assertEqual((times.failed, times.attempts), (2, 3))
        row = ops.flows_figures(self.settings, ops.flows_view(self.settings), now, 30).by_flow[("", "upgrade")]
        self.assertEqual(metric.value(row.times.steps["upgrade"]), metric.value(times))  # what the list row shows
        self.assertEqual([(w.project, w.text) for w in times.whys], [(API, ""), (WEB, "web broke")])
        self.assertTrue(name)
        _, mine, own, _ = ops.runs_behind(self.settings, "upgrade", "failed", "upgrade", project=WEB, now=now,
                                         days=30)
        self.assertEqual(([r.id for r in mine], own.failed), (["w1"], 1))
        _, unfinished, whole, _ = ops.runs_behind(self.settings, "upgrade", "finish", home="", now=now, days=30)
        self.assertEqual(([r.id for r in unfinished], whole.ended, whole.finished), (["a1"], 2, 1))
        _, every, _, _ = ops.runs_behind(self.settings, "upgrade", "failed", "upgrade", home="", now=now)
        self.assertEqual([r.id for r in every], ["a1", "w1", "w-old"])  # no window picked: every run
        for why, call in (
                ("unknown figure", lambda: ops.runs_behind(self.settings, "upgrade", "speed", home="", now=now)),
                ("both", lambda: ops.runs_behind(self.settings, "upgrade", "finish", project=WEB, home="", now=now)),
                ("neither", lambda: ops.runs_behind(self.settings, "upgrade", "finish", now=now)),
                ("a flow figure with a step",
                 lambda: ops.runs_behind(self.settings, "upgrade", "finish", "upgrade", home="", now=now)),
                ("a step figure without one", lambda: ops.runs_behind(self.settings, "upgrade", "failed", home="",
                                                                      now=now)),
                ("no such step", lambda: ops.runs_behind(self.settings, "upgrade", "failed", "nope", home="",
                                                         now=now))):
            with self.subTest(why), self.assertRaises(ops.OpError):
                call()


if __name__ == "__main__":
    unittest.main()
