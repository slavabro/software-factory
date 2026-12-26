"""A catalog action on any target, checked before anything runs (engine/actions.py `plan`): an environment's action
against the project's [deploy] and its record, a task's against its tracker, the flow bound by the target's filter
value, one run per subject, and the spend switch, which holds agent steps and never refuses a run. No Temporal: a
plan starts nothing."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import asyncio
from typing import Any

from temporalio.client import WorkflowExecutionStatus
from temporalio.service import RPCError, RPCStatusCode
from temporalio.testing import ActivityEnvironment

from engine import attributes
from engine import actions, api, attachments, ops, tokens
from engine.activities import flows as flow_acts
from engine.factory import config as factory_config, deploy_records, install, runlog, sdlc, stores
from engine.models import EmitInput, FlowInput, FlowRef, FlowStepInput
from engine.settings import EngineSettings
from tests.repo_fixture import git, read_only_record
from tests import worker_fixture

PROJECT = "local/demo"
DEPLOY = """
[deploy]
record = "{record}"
order = ["staging", "production"]

[deploy.environments.staging]

[deploy.environments.production]
"""
APPROVE = [{"id": "approve", "block": "factory:approve"}]
FLOWS = {
    "restart": {"name": "Restart", "runs_in": ["engine"], "steps": APPROVE,
                "triggers": [{"manual": True, "on": "environment", "environments": ["production"]},
                             {"event": "rollout.failed", "on": "environment"}]},
    "nightly": {"name": "Nightly", "runs_in": ["engine"], "steps": APPROVE,
                "triggers": [{"schedule": "0 6 * * 1", "on": "environment", "environments": ["staging"]}]},
    "tidy": {"name": "Tidy", "runs_in": ["engine"], "steps": APPROVE, "triggers": [{"manual": True}]},
    "watch": {"name": "Watch", "runs_in": ["engine"], "steps": [{"id": "look", "block": "repo:look"}],
              "triggers": [{"event": "rollout.failed", "on": "environment"}]},
    "careful": {"name": "Careful restart", "runs_in": ["engine"], "steps": APPROVE,
                "triggers": [{"manual": True, "on": "environment"}]},
    "probe": {"name": "Probe", "runs_in": ["engine"], "steps": [{"id": "look", "block": "repo:look"}],
              "triggers": [{"manual": True, "on": "environment"}]},
    "proven": {"name": "Proven", "runs_in": ["engine"], "steps": [{"id": "gate", "block": "factory:verify"}],
               "triggers": [{"manual": True}]},
}
ACTIONS = {  # environment actions, beside the catalog's own
    "env.restart": {"name": "Restart", "does": "restarts it", "on": "environment", "flow": "restart",
                    "inputs": [{"name": "instance", "label": "Instance", "type": "choice", "of": "instances"}]},
    "env.deploy": {"name": "Deploy", "does": "asks for a release", "on": "environment", "flow": "careful",
                   "needs": "request"},
    "env.probe": {"name": "Probe", "does": "looks at it", "on": "environment", "flow": "probe"},
    "proj.tidy": {"name": "Tidy", "does": "tidies the project", "on": "project", "flow": "tidy"},
    "proj.prove": {"name": "Prove", "does": "proves the project", "on": "project", "flow": "proven"},
}


def make_repo(base: Path, record: str) -> Path:
    origin, repo = base / "origin.git", base / "demo"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=base)
    git("init", "-q", "-b", "main", str(repo), cwd=base)
    for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git("config", key, value, cwd=repo)
    (repo / ".factory.toml").write_text('\n[agent]\ncommand = ["true"]\n' + DEPLOY.format(record=record))
    (repo / ".factory/processes").mkdir(parents=True)
    for pid, process in FLOWS.items():
        (repo / f".factory/processes/{pid}.json").write_text(json.dumps(process))
    (repo / ".factory/blocks").mkdir()
    (repo / ".factory/blocks/look.toml").write_text('kind = "agent"\nname = "Look"\ndoes = "Looks."\n'
                                                    'skill = "look"\nruns_in = ["engine"]\n')
    (repo / ".claude/skills/look").mkdir(parents=True)
    (repo / ".claude/skills/look/SKILL.md").write_text("---\nname: look\ndescription: x\n---\n")
    (repo / ".factory/actions.toml").write_text('[env.restart]\nstaging = "careful"\n')
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    git("remote", "add", "origin", str(origin), cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)
    return repo


def settings_change_here(case: unittest.TestCase, key: str = "run-1") -> None:
    """For a face's tests with no Temporal server: the Desk's engine calls run with no client, and the settings.change
    run is its step, here (settingskinds.publish under one key, with the `gh` on PATH)."""
    from engine import settings_change
    from engine.desk import server
    from engine.factory import config, settingskinds

    async def change(client: Any, settings: EngineSettings, project_id: str, kind: str, name: str,
                     fields: dict[str, str], who: str, person: bool) -> dict[str, str]:
        try:
            made = settingskinds.publish(config.load(ops.repo_root(settings, project_id)), kind, name, fields, key)
        except settingskinds.KindError as e:
            raise ops.OpError(f"Change a setting failed: {e}") from None
        case.opened = made["url"]  # type: ignore[attr-defined]  # the PR the stand-in run opened
        return {"workflow": f"flow/{project_id}/settings-change/{key}"}
    for patch in (mock.patch.object(settings_change, "change", change),
                  mock.patch.object(server.Desk, "on_engine", lambda desk, settings, op, *a: asyncio.run(op(None)))):
        patch.start()
        case.addCleanup(patch.stop)


class Engine:
    """A stand-in Temporal client: it keeps every workflow started, and every one terminated. No worker polls it, so
    a change is never confirmed by its workflow (engine/recorded.py `confirmed`)."""

    namespace = "default"

    def __init__(self) -> None:
        async def describe_task_queue(_: Any) -> Any:
            return SimpleNamespace(pollers=[])
        self.workflow_service = SimpleNamespace(describe_task_queue=describe_task_queue)
        self.started: list[tuple[str, Any]] = []
        self.terminated: list[str] = []
        self.signalled: list[tuple[str, str]] = []  # (workflow id, signal)

    async def start_workflow(self, fn: Any, inp: Any, id: str, **_: Any) -> None:  # noqa: A002
        self.started.append((id, inp))

    def get_workflow_handle(self, workflow_id: str) -> Any:
        engine = self

        class Handle:
            async def terminate(self, reason: str = "") -> None:
                engine.terminated.append(workflow_id)

            async def signal(self, name: Any, *_: Any) -> None:
                engine.signalled.append((workflow_id, getattr(name, "__name__", name)))

            async def describe(self) -> Any:  # no worker: every run it is told of has already ended, recording nothing
                return SimpleNamespace(status=WorkflowExecutionStatus.COMPLETED, run_id="stand-in")

            async def result(self) -> Any:
                return SimpleNamespace(state="ok", summary="")
        return Handle()

    def get_workflow_handle_for(self, fn: Any, workflow_id: str) -> Any:
        return self.get_workflow_handle(workflow_id)

    def get_schedule_handle(self, schedule_id: str) -> Any:
        """No schedule is made here (no reconcile): Temporal's own answer for one, as a coalesced flow's switch reads it."""
        async def describe() -> Any:
            raise RPCError("schedule not found", RPCStatusCode.NOT_FOUND, b"")
        return SimpleNamespace(describe=describe)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                           "FACTORY_RUNS_DB": str(self.base / "runs.db"),
                                           "FACTORY_TASKS_DB": str(self.base / "tasks.db")})
        env.start()
        self.addCleanup(env.stop)
        real = sdlc.load_catalog

        def with_env_actions(*a, **kw):  # noqa: ANN002,ANN003,ANN202
            catalog = real(*a, **kw)
            catalog.actions = {**catalog.actions, **ACTIONS}
            return catalog
        patch = mock.patch.object(sdlc, "load_catalog", with_env_actions)
        patch.start()
        self.addCleanup(patch.stop)
        joined = {"staging": ["default"], "production": ["eu", "us"]}  # the instances in GitHub's record

        def entries(record, root, environment):  # noqa: ANN001,ANN202
            from engine.factory import deploy_inventory, deploy_settings
            return [deploy_inventory.Entry(environment, n, deploy_settings.Place("machine", {"machine": n}), holder=n,
                                           since=str(i)) for i, n in enumerate(joined.get(environment, []))]
        patch = mock.patch.object(deploy_records.GitHubDeployments, "entries", entries)
        patch.start()
        self.addCleanup(patch.stop)

    def settings(self, record: str = "github-deployments", unattended: bool = True) -> EngineSettings:
        repo = make_repo(self.base, record)
        return EngineSettings(repos=(str(repo),), time_zone="UTC", unattended=unattended)

    def desk(self, settings: EngineSettings) -> Any:
        from engine.desk import repos
        from engine.desk.server import Desk

        desk = Desk(load_settings=lambda: settings, github=repos.GitHub(background=False), background=False)
        self.addCleanup(desk.close)
        return desk


class WaitersAreTold(Base):
    """A run held for the spend switch, or waiting for a run place, waits on no timer: every change that frees a place
    tells the runs waiting for one, and the upkeep pass (`ops.tell_waiters`) tells, from the state alone, each one a
    signal it missed would have let go on, and no other."""

    def a_run(self, settings: EngineSettings, subject: str, wf: str) -> runlog.Run:
        """An engine run on a task that takes a run place, its workflow `wf`."""
        return runlog.start(PROJECT, settings.repos[0], "restart", target="task", subject=subject, executor="engine",
                            workflow=wf, data={runlog.SLOT: runlog.TAKES})

    def switch(self, on: bool) -> None:
        install.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        install.SETTINGS.write_text(f"unattended = {'true' if on else 'false'}\n")  # the tests' own engine.toml
        self.addCleanup(install.SETTINGS.unlink, missing_ok=True)

    def places(self, settings: EngineSettings, count: int) -> list[runlog.Run]:
        """`count` runs that ask for a place in turn, under the project's limit (2) and the machine's (none set: the
        machine's alone in the upkeep pass)."""
        runs = [self.a_run(settings, f"T-{n}", f"wf-{n}") for n in range(count)]
        slots = runlog.Slots(2, settings.max_parallel, frozenset())
        for run in runs:
            runlog.take(run.id, slots)
        return [runlog.get(r.id) for r in runs]  # type: ignore[misc]

    def test_the_upkeep_pass_tells_only_the_runs_a_missed_signal_would_have_let_go_on(self):
        settings = EngineSettings(repos=self.settings().repos, time_zone="UTC", max_parallel=2)  # two places here
        self.switch(False)
        one, two, three = self.places(settings, 3)
        self.assertEqual([r.held for r in (one, two, three)], ["", "", runlog.PLACE])  # the third waits its turn
        held = self.a_run(settings, "T-9", "wf-held")
        runlog.hold(held.id, "spend")
        engine = Engine()
        self.assertEqual(asyncio.run(ops.tell_waiters(engine, settings)), [])  # type: ignore[arg-type]
        self.assertEqual(engine.signalled, [])  # the switch off, every place held: nobody to tell
        self.switch(True)  # turned on with no signal (the engine was not answering)
        for run in (one, two):  # places came free, and no signal said so (the held run keeps the one it took)
            runlog.finish(run.id, "ok")
        told = asyncio.run(ops.tell_waiters(engine, settings))  # type: ignore[arg-type]
        self.assertEqual(sorted(engine.signalled), [("wf-2", "place_free"), ("wf-held", "spend_on")])
        self.assertEqual(sorted(told), sorted([three.id, held.id]))

    def test_a_run_that_ends_on_any_subject_tells_the_runs_waiting_for_a_place(self):
        settings = self.settings()
        _, two, waiter = self.places(settings, 3)
        project_run = runlog.start(PROJECT, settings.repos[0], "restart", target="environment", subject="production",
                                   executor="engine", data={runlog.SLOT: runlog.TAKES})  # not on a task
        engine = Engine()
        acts = flow_acts.FlowActivities(engine, settings)  # type: ignore[arg-type]
        ref = FlowRef(repo=settings.repos[0], project_id=PROJECT, process="restart")
        asyncio.run(ActivityEnvironment().run(acts.flow_close, FlowStepInput(ref=ref, run_id=project_run.id,
                                                                            problem="gone")))
        self.assertIn(("wf-2", "place_free"), engine.signalled)

    def test_the_engine_failing_a_run_ends_it_and_its_open_step_once(self):
        # flow_close with a problem is the engine's one end of a run it failed: the run's one end (flow.close), once
        settings = self.settings()
        run = runlog.start(PROJECT, settings.repos[0], "restart", target="task", subject="T-7", executor="engine")
        runlog.begin(run.id, "restart")
        acts = flow_acts.FlowActivities(Engine(), settings)  # type: ignore[arg-type]
        ref = FlowRef(repo=settings.repos[0], project_id=PROJECT, process="restart")
        failed = FlowStepInput(ref=ref, run_id=run.id, problem="the repo is gone")
        with mock.patch("sfactory.reports.fill.refresh") as wrote:
            for _ in range(2):  # Temporal may run it again: nothing is ended or written twice
                asyncio.run(ActivityEnvironment().run(acts.flow_close, failed))
        ended = runlog.get(run.id)
        assert ended is not None
        self.assertEqual((ended.result, ended.open_step, ended.steps[-1].result, ended.steps[-1].cause),
                         ("failed", None, "failed", runlog.ENGINE))
        self.assertIn("the engine failed this run: the repo is gone", ended.says)
        self.assertEqual(wrote.call_count, 1)

    def test_a_run_a_person_stops_ends_its_open_step_and_is_told_ended(self):
        settings = self.settings()
        one = self.a_run(settings, "T-1", "wf-0")
        runlog.begin(one.id, "restart")
        engine = Engine()
        with mock.patch("sfactory.reports.fill.refresh") as wrote, \
                mock.patch.object(flow_acts, "emit", new_callable=mock.AsyncMock) as told:
            asyncio.run(ops.stop_run(engine, settings, one.id, who="desk"))  # type: ignore[arg-type]
        ended = runlog.get(one.id)
        assert ended is not None
        self.assertEqual((ended.result, ended.open_step, ended.steps[-1].result), ("stopped", None, "stopped"))
        self.assertEqual(wrote.call_count, 1)
        self.assertEqual([c.args[2].event for c in told.call_args_list], ["run.ended"])  # as every end is told

    def test_a_run_a_person_stops_tells_the_runs_waiting_for_a_place(self):
        settings = self.settings()
        one, _, waiter = self.places(settings, 3)
        engine = Engine()
        asyncio.run(ops.stop_run(engine, settings, one.id, who="desk"))  # type: ignore[arg-type]
        self.assertEqual((engine.terminated, engine.signalled), (["wf-0"], [("wf-2", "place_free")]))


class ImagesLiveAsLongAsTheirRun(Base):
    """The images added to an action are kept for the run and no longer: every end of the run removes them, the upkeep
    pass removes a closed run's that are left, and a start whose outcome is unknown keeps them (engine/attachments.py)."""

    PNG = b"\x89PNG\r\n\x1a\n" + b"pixels"

    def staged(self, settings: EngineSettings, workflow: str = "flow/x/start-1",
               pending: bool = False) -> tuple[Path, str]:
        """A folder of staged images (for the start of `workflow`; its start over unless `pending`), and what a run's
        data keeps of it."""
        kept = attachments.stage(settings, attachments.encode([("shot.png", "image/png", self.PNG)]), workflow)
        if not pending:
            attachments.settle(settings, {"images": kept}, ["images"])
        [image] = attachments.listed(kept)
        return Path(str(image["path"])).parent, kept

    def held_run(self, settings: EngineSettings, kept: str) -> runlog.Run:
        subject = f"T-{len(runlog.runs(PROJECT)) + 1}"  # one run at a time on a task
        return runlog.start(PROJECT, settings.repos[0], "restart", target="task", subject=subject, executor="engine",
                            data={"images": kept})

    def test_a_run_that_failed_or_was_stopped_loses_its_images_like_one_that_ended_well(self):
        settings = self.settings()
        acts = flow_acts.FlowActivities(Engine(), settings)  # type: ignore[arg-type]
        ref = FlowRef(repo=settings.repos[0], project_id=PROJECT, process="restart")
        for how in ("failed by the engine", "stopped", "ok"):
            folder, kept = self.staged(settings)
            run = self.held_run(settings, kept)
            runlog.begin(run.id, "restart")
            with mock.patch("sfactory.reports.fill.refresh"):
                if how == "stopped":
                    asyncio.run(ops.stop_run(Engine(), settings, run.id, who="desk"))  # type: ignore[arg-type]
                elif how == "ok":
                    runlog.finish(run.id, "ok")
                    asyncio.run(ActivityEnvironment().run(acts.after_end, FlowStepInput(ref=ref, run_id=run.id)))
                else:
                    asyncio.run(ActivityEnvironment().run(acts.flow_close, FlowStepInput(ref=ref, run_id=run.id,
                                                                                        problem="gone")))
            self.assertEqual(runlog.get(run.id).result, {"failed by the engine": "failed"}.get(how, how))  # type: ignore[union-attr]
            self.assertFalse(folder.exists(), how)

    def test_the_upkeep_pass_removes_the_folder_of_a_run_the_log_shows_closed_and_no_other(self):
        settings = self.settings()
        closed_folder, closed_kept = self.staged(settings)
        open_folder, open_kept = self.staged(settings)
        unknown_folder, _ = self.staged(settings)  # a start whose outcome is unknown: no run holds it yet
        closed = self.held_run(settings, closed_kept)
        self.held_run(settings, open_kept)
        runlog.finish(closed.id, "failed")
        asked = []

        def may_begin(workflow: str, staged: float) -> bool:
            asked.append(workflow)
            return True  # Temporal has an open run of this start that began after the files were staged

        self.assertEqual(attachments.sweep(settings, may_begin), [closed_folder.name])
        self.assertEqual((closed_folder.exists(), open_folder.exists(), unknown_folder.exists()), (False, True, True))
        self.assertEqual(asked, ["flow/x/start-1"])  # only the folder no run holds was asked about
        self.assertEqual(attachments.sweep(settings, may_begin), [])
        self.assertEqual(attachments.sweep(EngineSettings(repos=(), time_zone="UTC", state=self.base / "none"),
                                           may_begin), [])

    def test_a_start_that_never_made_a_run_loses_its_folder_and_one_that_may_still_begin_keeps_it(self):
        settings = self.settings()
        never, _ = self.staged(settings, "flow/x/never")
        began, _ = self.staged(settings, "flow/x/began")
        unmarked, _ = self.staged(settings)
        (unmarked / attachments.START).unlink()  # a folder with no mark: nothing says its start may begin
        self.assertEqual(attachments.sweep(settings, lambda workflow, staged: workflow == "flow/x/began"),
                         sorted([never.name, unmarked.name]))
        self.assertEqual((never.exists(), began.exists(), unmarked.exists()), (False, True, False))

    def test_a_start_still_being_made_keeps_its_folder_whatever_temporal_says_until_it_is_settled(self):
        settings = self.settings()
        folder, kept = self.staged(settings, "flow/x/starting", pending=True)  # staged; start_flow not answered yet
        asked = []

        def never_made(workflow: str, staged: float) -> bool:
            asked.append(workflow)
            return False  # Temporal: no such workflow (not made yet looks the same as never made)

        self.assertEqual(attachments.sweep(settings, never_made), [])
        self.assertEqual((folder.exists(), asked), (True, []))
        attachments.settle(settings, {"images": kept}, ["images"])  # the start's call ended
        self.assertEqual(attachments.sweep(settings, never_made), [folder.name])
        gone, _ = self.staged(settings, "flow/x/crashed", pending=True)  # its process died before settling
        mark = json.loads((gone / attachments.START).read_text())
        mark["pending"] = 2 ** 22 + 12345  # a pid no process holds
        (gone / attachments.START).write_text(json.dumps(mark))
        with mock.patch("os.kill", side_effect=ProcessLookupError):
            self.assertEqual(attachments.sweep(settings, never_made), [gone.name])

    def test_a_run_is_found_by_its_temporal_run_id_not_by_a_workflow_id_a_later_run_reused(self):
        settings = self.settings()
        first = runlog.start(PROJECT, settings.repos[0], "restart", target="task", subject="T-1", executor="engine",
                             workflow="flow/x/task-T-1", execution="exec-1")
        runlog.finish(first.id, "ok")
        second = runlog.start(PROJECT, settings.repos[0], "restart", target="task", subject="T-1", executor="engine",
                              workflow="flow/x/task-T-1", execution="exec-2")
        self.assertEqual(runlog.started_by("exec-1").id, first.id)
        self.assertEqual(runlog.started_by("exec-2").id, second.id)
        self.assertIsNone(runlog.started_by("exec-3"))  # a start whose run is not recorded yet is not the earlier one

    def test_the_run_log_is_asked_by_the_path_a_run_holds_and_a_refused_start_spares_what_a_run_holds(self):
        settings = self.settings()
        mine, mine_kept = self.staged(settings)
        theirs, theirs_kept = self.staged(settings)
        run = self.held_run(settings, theirs_kept)
        self.assertEqual([r.id for r in runlog.holding(str(theirs) + "/")], [run.id])
        self.assertEqual(runlog.holding(str(mine) + "/"), [])
        attachments.forget_unheld(settings, {"images": mine_kept}, ["images"])
        attachments.forget_unheld(settings, {"images": theirs_kept}, ["images"])
        self.assertEqual((mine.exists(), theirs.exists()), (False, True))


class ARunNeedsWhatItsBlocksNeed(Base):
    """A block's `needs` are checked when a run is asked for, by step, so a project that has not stated its gate is told so
    before any agent runs (docs/designs/delivery-flow.md)."""

    def test_a_flow_whose_block_needs_a_setting_the_project_has_not_stated_is_refused_by_step(self):
        settings = self.settings()
        plan = actions.plan(settings, PROJECT, "proj.prove")
        self.assertIn("proven cannot start here: step `gate` (factory:verify) needs `verify` set in .factory.toml", plan.refused)

    def test_a_schedules_or_an_events_start_is_refused_for_it_too_before_any_spend(self):
        settings = self.settings()
        ref = FlowRef(repo=settings.repos[0], project_id=PROJECT, process="proven")
        got = asyncio.run(ActivityEnvironment().run(flow_acts.FlowActivities(None, settings).flow_start,  # type: ignore[arg-type]
                                                    FlowInput(ref=ref, trigger="manual", who="factory")))
        self.assertFalse(got.ok)
        self.assertIn("cannot start here: step `gate` (factory:verify) needs `verify`", got.reason)
        self.assertEqual(runlog.runs(PROJECT, "proven"), [])  # no run was made for it

    def test_the_same_flow_starts_once_the_project_states_it(self):
        settings = self.settings()
        repo = Path(settings.repos[0])
        (repo / ".factory.toml").write_text((repo / ".factory.toml").read_text() + '\n[verify]\ncommands = ["true"]\n')
        git("add", "-A", cwd=repo)
        git("commit", "-q", "-m", "state the gate", cwd=repo)
        git("push", "-q", "origin", "main", cwd=repo)
        self.assertEqual(actions.plan(settings, PROJECT, "proj.prove").refused, "")


class ActionPlanTest(Base):
    def test_an_environment_action_runs_its_flow_on_a_named_environment_with_its_instances(self):
        settings = self.settings()
        p = actions.plan(settings, PROJECT, "env.restart", "production", given={"instance": "eu"})
        self.assertEqual((p.refused, p.target, p.subject, p.flow), ("", "environment", "production", "restart"))
        self.assertEqual(p.inputs[0].options, (("eu", "eu"), ("us", "us")))
        refused = actions.plan(settings, PROJECT, "env.restart", "production", given={"instance": "default"})
        self.assertEqual(refused.refused, "Instance: one of eu, us")
        # bound by the environment's name: staging runs the careful flow
        self.assertEqual(actions.plan(settings, PROJECT, "env.restart", "staging").flow, "careful")
        self.assertIn("acts on an environment: name it", actions.plan(settings, PROJECT, "env.restart").refused)

    def test_an_environment_the_deploy_section_lacks_is_refused(self):
        p = actions.plan(self.settings(), PROJECT, "env.restart", "qa")
        self.assertEqual(p.refused, "local/demo's [deploy] names no environment 'qa' (it has staging, production)")

    def test_a_flow_that_doesnt_take_the_environment_is_refused(self):
        p = actions.plan(self.settings(), PROJECT, "env.restart", "staging", flow="restart")
        self.assertIn("flow `restart` doesn't take an environment (staging)", p.refused)

    def test_needs_is_checked_against_the_environments_record(self):
        self.assertEqual(actions.plan(self.settings(), PROJECT, "env.deploy", "production").refused, "")

    def test_a_record_that_takes_no_requests_refuses_what_needs_one(self):
        p = actions.plan(self.settings(record=read_only_record(self)), PROJECT, "env.deploy", "production")
        self.assertEqual(p.refused, "its deploy record (read-only) can't take a deploy request")

    def test_a_task_action_needs_the_tracker_an_environment_action_does_not(self):
        settings = self.settings()
        self.assertIn("no task 7", actions.plan(settings, PROJECT, "task.start", "7").refused)
        self.assertIn("keeps no tasks in a tracker yet",
                      actions.plan(settings, PROJECT, "task.create", given={"title": "x"}).refused)
        self.assertEqual(actions.plan(settings, PROJECT, "env.restart", "production").refused, "")

    def test_an_environment_keeps_back_only_the_same_flow_on_it(self):
        settings = self.settings()
        runlog.start(PROJECT, "/x", "careful", target="environment", subject="production", executor="engine")
        self.assertEqual(actions.plan(settings, PROJECT, "env.restart", "production").refused, "")  # not exclusive
        runlog.start(PROJECT, "/x", "restart", target="environment", subject="production", executor="engine")
        busy = actions.plan(settings, PROJECT, "env.restart", "production")
        self.assertEqual(busy.refused, "Restart is running on production; it finishes first")
        self.assertEqual((busy.running.process, busy.running_name), ("restart", "Restart"))
        self.assertEqual(actions.plan(settings, PROJECT, "env.restart", "staging").refused, "")

    def test_the_spend_switch_off_holds_agent_steps_and_refuses_nothing(self):
        settings = self.settings(unattended=False)
        p = actions.plan(settings, PROJECT, "env.probe", "production")
        self.assertEqual((p.refused, p.spends, p.spend_switch, p.held_for_spend), ("", True, False, True))
        light = actions.plan(settings, PROJECT, "env.restart", "production")
        self.assertFalse(light.held_for_spend)  # no agent step: nothing to hold

    def test_the_workflow_key_is_the_subject(self):
        p = actions.plan(self.settings(), PROJECT, "env.restart", "production")
        self.assertEqual(actions.workflow_key(p), "environment-production")


class StartTest(Base):
    """Every start of a run passes the one check; a trigger's run with agents doesn't start with the switch off; an
    open run can be stopped; an event a person sends is that person's."""

    def run_flow(self, settings: EngineSettings, process: str, *args: Any, **kw: Any) -> Engine:
        engine = Engine()
        asyncio.run(ops.run_flow(engine, settings, settings.repos[0], process, *args, **kw))  # type: ignore[arg-type]
        return engine

    def test_a_run_by_hand_on_a_missing_environment_or_one_the_flow_doesnt_take_never_starts(self):
        settings = self.settings()
        with self.assertRaisesRegex(ops.OpError, "names no environment 'qa'"):
            self.run_flow(settings, "restart", "environment", "qa")
        with self.assertRaisesRegex(ops.OpError, "doesn't take an environment \\(staging\\)"):
            self.run_flow(settings, "restart", "environment", "staging")
        [(_, inp)] = self.run_flow(settings, "restart", "environment", "production", who="desk").started
        self.assertEqual((inp.target, inp.subject, inp.who, inp.person), ("environment", "production", "desk", True))

    def test_run_once_now_runs_as_its_schedule_would(self):
        [(_, inp)] = self.run_flow(self.settings(), "nightly", schedule=0).started
        self.assertEqual((inp.target, inp.subject, inp.trigger), ("environment", "staging", "manual"))
        with self.assertRaisesRegex(ops.OpError, "no schedule 3"):
            self.run_flow(self.settings_again(), "nightly", schedule=3)

    def settings_again(self) -> EngineSettings:
        return EngineSettings(repos=(str(self.base / "demo"),), time_zone="UTC")

    def test_a_triggers_run_with_agents_doesnt_start_with_the_switch_off_and_says_why(self):
        settings = self.settings()
        install.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        install.SETTINGS.write_text("unattended = false\n")  # the tests' own engine.toml (tests/__init__.py)
        self.addCleanup(install.SETTINGS.unlink)
        ref = FlowRef(repo=settings.repos[0], project_id=PROJECT, process="watch")
        start = flow_acts.FlowActivities(None, settings).flow_start  # type: ignore[arg-type]
        asked = FlowInput(ref=ref, trigger="event", event="rollout.failed", target="environment", subject="production",
                          who="factory")
        env = ActivityEnvironment()
        got = asyncio.run(env.run(start, asked))
        self.assertFalse(got.ok)
        self.assertIn("the spend switch is off", got.reason)
        asyncio.run(env.run(start, asked))  # tried again: still recorded once
        [run] = runlog.runs(PROJECT, "watch")
        self.assertEqual((run.result, run.trigger, run.subject, run.says),
                         ("skipped", "event", "production", got.reason))

    def test_an_open_run_is_stopped_where_it_is(self):
        settings = self.settings()
        run = runlog.start(PROJECT, "", "restart", target="environment", subject="production", executor="engine",
                           workflow="flow/local/demo/restart/environment-production")
        runlog.begin(run.id, "approve")
        said = ops.stop_preview(settings, run.id)
        self.assertEqual((said["on"], said["at"]), ("environment production", "approve"))
        engine = Engine()
        asyncio.run(ops.stop_run(engine, settings, run.id, who="desk"))  # type: ignore[arg-type]
        self.assertEqual(engine.terminated, ["flow/local/demo/restart/environment-production"])
        got = runlog.get(run.id)
        self.assertEqual((got.result, got.steps[-1].result), ("stopped", "stopped"))
        with self.assertRaisesRegex(ops.OpError, "has ended"):
            ops.stop_preview(settings, run.id)

    def test_an_event_a_person_sends_starts_runs_recorded_as_theirs(self):
        settings = self.settings()
        engine = Engine()
        asyncio.run(flow_acts.emit(engine, settings, EmitInput(  # type: ignore[arg-type]
            event="rollout.failed", repo=settings.repos[0], data={"environment": "production", "pr": "9"},
            who="token:ops", person=True)))
        got = {inp.ref.process: inp for _, inp in engine.started}
        self.assertEqual(sorted(got), ["restart", "watch"])
        self.assertEqual((got["watch"].who, got["watch"].person, got["watch"].subject),
                         ("token:ops", True, "production"))


class ConfirmTest(Base):
    """The Desk's confirm page and its way back, for any target: the page its target names, never one target's."""

    def test_an_environments_and_the_projects_act_go_back_to_their_targets_pages(self):
        from engine.desk import act_pages

        settings = self.settings()
        desk = self.desk(settings)
        page = desk.confirm({"action": "act", "project": PROJECT, "act": "env.restart", "environment": "production"},
                            settings, "f").body
        self.assertIn("Restart: production?", page)
        self.assertIn('name="environment" value="production"', page)
        self.assertIn('value="/production/project?project=local%2Fdemo"', page)  # back: the target's page
        page = desk.confirm({"action": "act", "project": PROJECT, "act": "proj.tidy"}, settings, "f").body
        self.assertIn('value="/projects"', page)
        refused = desk.confirm({"action": "act", "project": PROJECT, "act": "nope", "environment": "production"},
                               settings, "f")
        self.assertEqual(refused.status, 409)
        self.assertIn("/production/project?project=local%2Fdemo", refused.body)  # the error goes back there too
        plan = actions.plan(settings, PROJECT, "proj.tidy")
        acted = actions.Acted(plan=plan, workflow_id="w")
        self.assertEqual(desk.after("act", {"back": ""}, acted, settings),
                         "/projects?" + "done=act&flow_name=Tidy&what=Tidy")  # a `?`, not a bare `&`
        run = actions.Acted(plan=plan, workflow_id="w", run="r1")  # a run it started: the Desk opens its page
        self.assertEqual(desk.after("act", {"back": "", "open": "run"}, run, settings),
                         f"/run?project={PROJECT.replace('/', '%2F')}&process=tidy&id=r1")
        self.assertEqual(desk.after("act", {"back": "/backlog?project=x", "open": "run"}, run, settings),
                         f"/run?project={PROJECT.replace('/', '%2F')}&process=tidy&id=r1")
        self.assertEqual(desk.after("act", {"back": "/projects"}, run, settings),  # no `open`: its notice and way back
                         "/projects?done=act&flow_name=Tidy&what=Tidy")
        self.assertEqual(api.encode(run)["destination"],  # the API names it too; the CLI prints `run`
                         {"kind": "run", "project": PROJECT, "flow": "tidy", "run": "r1"})
        self.assertIsNone(api.encode(acted)["destination"])
        self.assertEqual(act_pages.with_query("/backlog?project=x#c", {"done": "act"}),
                         "/backlog?project=x&done=act")


class PromptTest(unittest.TestCase):
    def test_what_started_an_event_run_keeps_every_subject_but_its_own(self):
        run = runlog.Run(id="r", project=PROJECT, root="", process="watch", target="environment",
                         subject="production", who="factory", session="", executor="engine", billing="plan",
                         started="", event="rollout.failed", data={"environment": "production", "task": "7",
                                                                   "run": "x"})
        self.assertEqual(flow_acts.started_by(run), "\n\nStarted by rollout.failed: task 7")


class TokenKindTest(unittest.TestCase):
    def test_a_token_is_a_persons_or_a_scripts_and_what_it_starts_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = EngineSettings(state=Path(tmp))
            mine, theirs = tokens.make(settings, "laptop", "act", "person"), tokens.make(settings, "ci", "act", "script")
            self.assertEqual([(t.name, t.kind) for t in tokens.listed(settings)],
                             [("ci", "script"), ("laptop", "person")])
            self.assertTrue(tokens.check(settings, mine).person)
            self.assertFalse(tokens.check(settings, theirs).person)
            with self.assertRaises(tokens.TokenError):
                tokens.make(settings, "x", "act", "robot")
            with self.assertRaises(tokens.TokenError):
                tokens.make(settings, "x", "act", "machine")  # a machine's kind is a joined machine's only

    def test_the_store_is_named_by_its_schema_and_another_schemas_file_is_never_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = EngineSettings(state=Path(tmp))
            other = Path(tmp) / "api.db"
            other.write_bytes(b"not this schema's")
            token = tokens.make(settings, "laptop", "read", "person")
            self.assertEqual(sorted(p.name for p in Path(tmp).glob("api*.db")),
                             ["api.db", stores.BY_NAME["api"].file])
            self.assertEqual(other.read_bytes(), b"not this schema's")
            self.assertEqual(tokens.check(settings, token).kind, "person")


SETTINGS_GH = """#!/bin/sh
case "$1 $2" in
  "pr list") echo "[]" ;;
  "pr create") echo https://github.com/o/demo/pull/7 ;;
esac
"""


class ASaveIsAFlowRun(unittest.IsolatedAsyncioTestCase):
    """#311: a face's settings save is the settings.change flow's run, against a real local Temporal server and the
    real worker: the run's step opens the PR and leaves its link in the run log; a bad kind ends the run failed, with
    the reason said back to the face."""

    async def asyncSetUp(self):
        from factory_runtime.temporal import data_converter
        from factory_runtime.testing import local_env
        from engine.settings import NAMESPACE
        from engine.worker import make_worker
        from tests.test_desk import Isolated

        self.base = Isolated().isolate(self).resolve()
        self.env = await local_env(search_attributes=attributes.KEYS,
                                   namespace=NAMESPACE, data_converter=data_converter())
        self.addAsyncCleanup(self.env.shutdown)
        self.client = self.env.client
        self.repo = make_repo(self.base, "github-deployments")
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nunattended = true\n')
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        (bin_dir / "factory").symlink_to(Path(__file__).resolve().parents[2] / "home" / "bin" / "factory")
        (bin_dir / "gh").write_text(SETTINGS_GH)
        (bin_dir / "gh").chmod(0o755)
        patch = mock.patch.dict(os.environ, {
                "PATH": f"{bin_dir}:{os.environ['PATH']}", "FACTORY_ENGINE_CONFIG": str(install.SETTINGS),
                "FACTORY_ENGINE_STATE": str(self.base / "state"), "FACTORY_RUNS_DB": str(self.base / "runs.db"),
                "FACTORY_TASKS_DB": str(self.base / "tasks.db")})
        patch.start()
        self.addCleanup(patch.stop)
        host, port = self.client.service_client.config.target_host.rsplit(":", 1)
        self.settings = EngineSettings(repos=(str(self.repo),), time_zone="UTC", unattended=True, server_host=host,
                                       server_port=int(port))
        self.build = f"test-{os.urandom(4).hex()}"
        self.worker = make_worker(self.client, self.settings, build=self.build)

    async def current(self) -> None:
        await worker_fixture.current(self, self.client, self.settings, self.build)

    async def test_a_tasks_save_runs_settings_change_and_a_bad_kind_fails_its_run(self):
        from engine import settings_change
        from engine.workflows.flow import FlowWorkflow

        async with self.worker:
            await self.current()
            made = await settings_change.change(self.client, self.settings, PROJECT, "tasks", "",
                                                {"tracker_kind": "github", "tracker.repo": "o/demo"}, "desk", True)
            [run] = runlog.runs(PROJECT, "settings-change")  # on record when the change returns: no wait for its end
            self.assertEqual((run.workflow, run.who), (made["workflow"], "desk"))
            self.assertEqual((await self.client.get_workflow_handle_for(FlowWorkflow.run, made["workflow"]).result()).state,
                             "ok")
            self.assertEqual([link["url"] for o in runlog.outputs(run.id) for link in o["links"]],
                             ["https://github.com/o/demo/pull/7"])
            changed = subprocess.run(["git", "diff", "--name-only", "origin/main",
                                      f"origin/factory/tasks-settings-{run.id}"], cwd=self.repo, capture_output=True,
                                     text=True, check=True).stdout.split()
            self.assertEqual(changed, [".factory/tasks.toml"])  # the PR changes only tasks.toml
            bad = await settings_change.change(self.client, self.settings, PROJECT, "secrets", "", {}, "desk", True)
            ended = await self.client.get_workflow_handle_for(FlowWorkflow.run, bad["workflow"]).result()
            self.assertEqual(ended.state, "failed")
            [failed] = [r for r in runlog.runs(PROJECT, "settings-change") if r.id != run.id]
            self.assertEqual(failed.result, "failed")
            self.assertIn("no kind of settings 'secrets'", ended.summary or runlog.why(failed))


class TheFacesOwnSavesOpenTheKindsPR(Base):
    """#311: the CI and Tasks faces' own save functions (ops.ci_settings_save, backlog.settings_save), with the
    settings.change run here (the real settingskinds.publish and a fake `gh`): the PR is on the kind's branch and
    changes only the kind's files, the action log keeps the run, and a change to nothing is refused, with no PR."""

    def setUp(self):
        super().setUp()
        self.s = self.settings()
        self.repo = Path(self.s.repos[0])
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        (bin_dir / "gh").write_text(SETTINGS_GH)
        (bin_dir / "gh").chmod(0o755)
        path = mock.patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"})
        path.start()
        self.addCleanup(path.stop)
        settings_change_here(self)

    def changed(self, branch: str) -> list[str]:
        return subprocess.run(["git", "diff", "--name-only", "origin/main", f"origin/{branch}"], cwd=self.repo,
                              capture_output=True, text=True, check=True).stdout.split()

    def merged(self, branch: str) -> None:
        """The PR merged: origin's main is its branch, and the checkout follows."""
        git("push", "-q", "origin", f"origin/{branch}:refs/heads/main", cwd=self.repo)
        git("pull", "-q", "--ff-only", "origin", "main", cwd=self.repo)

    def logged(self, action: str) -> list[Any]:
        return [c.after for c in ops.read_actions(self.s) if c.action == action]

    def test_a_ci_save_opens_its_pr_on_the_ci_branch_and_refuses_a_change_to_nothing(self):
        made = asyncio.run(ops.ci_settings_save(None, self.s, PROJECT, {"stall_minutes": "17"}, who="desk"))  # type: ignore[arg-type]
        self.assertEqual((made, self.opened), ({"workflow": f"flow/{PROJECT}/settings-change/run-1"},
                                               "https://github.com/o/demo/pull/7"))
        self.assertIn(".factory.toml", self.changed("factory/ci-settings-run-1"))
        self.assertEqual(self.logged("ci-settings"), [made])
        self.merged("factory/ci-settings-run-1")
        with self.assertRaisesRegex(ops.OpError, "nothing to change: the form matches the project's \\[ci\\]"):
            asyncio.run(ops.ci_settings_save(None, self.s, PROJECT, {"stall_minutes": "17"}, who="desk"))  # type: ignore[arg-type]
        self.assertEqual(len(self.logged("ci-settings")), 1)  # a refusal logs nothing

    def test_a_tasks_save_opens_its_pr_on_the_tasks_branch_and_refuses_a_change_to_nothing(self):
        from engine import backlog

        form = {"tracker_kind": "github", "tracker.repo": "o/demo"}
        made = asyncio.run(backlog.settings_save(None, self.s, PROJECT, form, who="desk"))  # type: ignore[arg-type]
        self.assertEqual(self.opened, "https://github.com/o/demo/pull/7")
        self.assertEqual(self.changed("factory/tasks-settings-run-1"), [".factory/tasks.toml"])
        self.assertEqual(self.logged("tasks-settings"), [made])
        self.merged("factory/tasks-settings-run-1")
        settings_change_here(self, "run-2")  # the next save is its own run (the same key is a retry of the first)
        with self.assertRaisesRegex(ops.OpError, "nothing to change: the form matches .factory/tasks.toml"):
            asyncio.run(backlog.settings_save(None, self.s, PROJECT, form, who="desk"))  # type: ignore[arg-type]
        self.assertEqual(len(self.logged("tasks-settings")), 1)  # a refusal logs nothing

    def test_a_save_comes_back_to_its_run_and_shows_the_pr_once_the_run_records_it(self):
        """#587: no face waits on the settings.change run. Every face whose save is one redirects with the run's
        workflow, and its notice reads the run's record: started, then the PR its step recorded, or that it opened
        none."""
        from engine.desk import pages

        desk = self.desk(self.s)
        for action in ("settings-set", "ci-settings", "tasks-settings", "template-override", "production-settings",
                       "practice-set"):
            with self.subTest(action):
                back = desk.after(action, {"project": PROJECT, "name": "design"}, {"workflow": "flow/w 1"}, self.s)
                self.assertIn("workflow=flow%2Fw+1", back)
        workflow = "flow/local/demo/settings-change/run-9"
        self.assertIn("Started", pages.change_started(workflow=workflow))  # its run not recorded yet
        run = runlog.start(PROJECT, str(self.repo), "settings-change", executor="engine", workflow=workflow)
        self.assertIn(f'href="{pages.run_url_of(PROJECT, "settings-change", run.id)}"'.replace("&", "&amp;"),
                      pages.change_started(workflow=workflow))
        step = runlog.begin(run.id, "change")
        runlog.output_begin(run.id, step.seq, "change", 1, "")
        runlog.output_end(run.id, step.seq, links=[{"label": "PR #7", "url": "https://github.com/o/demo/pull/7"}])
        opened = pages.change_started("CI", workflow)
        self.assertIn('<a href="https://github.com/o/demo/pull/7">PR #7</a> is open', opened)
        self.assertIn("CI: ", opened)
        failed = runlog.start(PROJECT, str(self.repo), "settings-change", executor="engine", workflow="flow/w 2",
                              parallel=True)
        runlog.finish(failed.id, "failed", says="the form no longer matches")
        self.assertIn("opened no PR", pages.change_started(workflow="flow/w 2"))

    def test_a_project_settings_save_opens_its_pr_reads_back_and_its_desk_form_shows_every_setting(self):
        from engine.desk import settings_pages

        shown = {r["name"]: r for r in ops.project_settings(self.s, PROJECT)["settings"]}
        self.assertEqual(set(shown), set(factory_config.declared()))
        self.assertEqual((shown["limits.window"]["written"], shown["limits.window"]["writable"]), (None, True))
        self.assertFalse(shown["ci.gate"]["writable"])  # CI's own form changes it
        with self.assertRaisesRegex(ops.OpError, "nothing to change"):
            ops.project_settings_preview(self.s, PROJECT, {"limits.window": str(shown["limits.window"]["value"])})
        self.assertEqual(ops.project_settings_preview(self.s, PROJECT, {"limits.window": "31"}),
                         [("limits.window", "default", "31")])
        made = asyncio.run(ops.project_settings_save(None, self.s, PROJECT, {"limits.window": "31"}, who="desk"))  # type: ignore[arg-type]
        self.assertTrue(self.opened)  # the run opened the PR; the save logged its run, as every face's save does
        self.assertEqual(self.changed("factory/settings-run-1"), [".factory.toml"])
        self.assertEqual(self.logged("settings-set"), [made])
        self.merged("factory/settings-run-1")
        now = {r["name"]: r for r in ops.project_settings(self.s, PROJECT)["settings"]}
        self.assertEqual((now["limits.window"]["value"], now["limits.window"]["written"]), (31, 31))
        html = settings_pages.settings_page(self.s, PROJECT, ops.project_settings(self.s, PROJECT), "", "tok", "")
        self.assertIn('action="/act/settings-set"', html)
        for name, row in now.items():  # each setting is a field of its section's form; CI's own are shown
            with self.subTest(name):
                self.assertIn(f'name="{name}"' if row["writable"] else f"<strong>{name.split('.', 1)[-1]}</strong>",
                              html)
        self.assertTrue(now["lens"]["writable"] and now["ci.suites"]["writable"])  # a table, as its TOML
        lens = '[[lens]]\nname = "data"\nskill = "factory:lens-code"\nmode = "code"\nwhen = ["data/**"]\n'
        self.assertEqual([r[0] for r in ops.project_settings_preview(self.s, PROJECT, {"lens": lens})], ["lens"])
        with self.assertRaisesRegex(ops.OpError, "give only lens"):
            ops.project_settings_preview(self.s, PROJECT, {"lens": "[limits]\nwindow = 3\n"})

    def test_practices_lenses_and_rules_are_read_and_an_addendum_is_saved_as_a_pr_from_every_face(self):
        """CLAUDE.md rule 12: the practices (whether each applies, its rules, the addendum), the lenses (where each
        comes from) and the factory's rules are reads of the one table, drawn on the Desk; the addendum, waivers and
        all, changes by `practice-set` through the settings.change flow; the factory's rules are shown only."""
        from engine import api
        from engine.desk import review_pages

        ctx = api.Ctx(self.s, "desk", lambda op: None, None, None)
        read = api.perform(api.READS["practices"], ctx, {"project": PROJECT})
        testing = next(x for x in read["practices"] if x["name"] == "testing")
        self.assertTrue(testing["changeable"])
        self.assertIn("testing.one-tier", [r["id"] for r in testing["rules"]])
        lenses = api.perform(api.READS["lenses"], ctx, {"project": PROJECT})["lenses"]
        self.assertIn("the factory", [x["from"] for x in lenses])
        rules = api.perform(api.READS["rules"], ctx, {})
        self.assertIn("a PR to the factory", rules["changes"])
        addendum = "Owners: `tests/CLAUDE.md`.\nwaive: testing.one-tier — one tier here\n"
        shown = api.perform(api.ACTIONS["practice-set"], ctx, {"project": PROJECT, "name": "testing",
                                                                "addendum": addendum}, preview=True)
        self.assertEqual(shown["changes"], [{"what": ".factory/practices/testing.md", "now": "none",
                                             "after": "2 lines, 1 waiver (testing.one-tier)"}])
        with self.assertRaisesRegex(api.Refused, "gives no reason"):
            api.perform(api.ACTIONS["practice-set"], ctx, {"project": PROJECT, "name": "testing",
                                                            "addendum": "waive: testing.one-tier\n"}, preview=True)
        made = asyncio.run(ops.practice_save(None, self.s, PROJECT, "testing", addendum, who="desk"))  # type: ignore[arg-type]
        self.assertEqual(self.changed("factory/practice-testing-run-1"), [".factory/practices/testing.md"])
        self.assertEqual(self.logged("practice-set"), [made])
        self.merged("factory/practice-testing-run-1")
        now = next(x for x in ops.practices_view(self.s, PROJECT)["practices"] if x["name"] == "testing")
        self.assertEqual(next(r["waived"] for r in now["rules"] if r["id"] == "testing.one-tier"), "one tier here")
        html = review_pages.review_page(self.s, PROJECT, ops.practices_view(self.s, PROJECT),
                                        ops.lenses_view(self.s, PROJECT), "", "tok", "", "")
        self.assertIn('action="/act/practice-set"', html)
        self.assertIn("one tier here", html)
        self.assertIn("testing.one-tier", html)
        page = review_pages.rules_page(self.s, ops.rules_view())
        self.assertIn("Foundation first, no technical debt", page)
        self.assertNotIn("<form", page)  # shown only: they change by a PR to the factory


class ThePersonsOwnSettings(Base):
    """CLAUDE.md rule 12 for ~/.config/solo/factory.toml: the `user-settings` read shows every setting of it, and
    `user-set` changes it from every face, directly and logged, as the engine's own settings are; the Desk draws
    spend, budgets and the org on Costs and this machine's [machine] on Machines."""

    def setUp(self):
        super().setUp()
        self.s = self.settings()
        from engine.factory import costconfig
        self.file = self.base / "factory.toml"
        self.file.write_text('[cost]\nplan_monthly_usd = 200  # the plan\n')
        patch = mock.patch.object(costconfig, "USER_CONFIG", self.file)
        patch.start()
        self.addCleanup(patch.stop)

    def test_shown_changed_logged_and_drawn(self):
        from engine import api
        from engine.desk import user_pages

        ctx = api.Ctx(self.s, "desk", lambda op: None, None, None)
        read = api.perform(api.READS["user-settings"], ctx, {})
        rows = {r["name"]: r for r in read["settings"]}
        self.assertEqual(rows["cost.plan_monthly_usd"]["written"], 200)
        shown = api.perform(api.ACTIONS["user-set"], ctx, {"cost.plan_monthly_usd": "100"}, preview=True)
        self.assertEqual(shown["changes"], [{"what": "cost.plan_monthly_usd", "now": "200", "after": "100"}])
        self.assertIn("plan_monthly_usd = 200", self.file.read_text())  # a preview writes nothing
        with self.assertRaisesRegex(api.Refused, "a number"):
            api.perform(api.ACTIONS["user-set"], ctx, {"cost.stale_hours": "soon"}, preview=True)
        api.perform(api.ACTIONS["user-set"], ctx, {"cost.plan_monthly_usd": "100"})
        self.assertIn("plan_monthly_usd = 100  # the plan", self.file.read_text())
        self.assertEqual([c.before for c in ops.read_actions(self.s) if c.action == "user-set"],
                         [[["cost.plan_monthly_usd", "200", "100"]]])
        read = api.perform(api.READS["user-settings"], ctx, {})
        costs = user_pages.user_part(read, ("cost", "budgets", "org"), "tok", "costs")
        self.assertIn('action="/act/user-set"', costs)
        self.assertIn('name="cost.plan_monthly_usd" value="100"', costs)
        self.assertIn('name="budgets"', costs)
        self.assertNotIn('name="machine.package_manager"', costs)
        machine = user_pages.user_part(read, ("machine",), "tok", "fleet")
        self.assertIn('name="machine.package_manager"', machine)
        self.assertNotIn("<form", user_pages.user_part(read, ("machine",), "", "fleet"))  # read-only, signed out


if __name__ == "__main__":
    unittest.main()
