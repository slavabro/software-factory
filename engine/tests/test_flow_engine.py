"""Flows run by the engine (FlowWorkflow, engine/activities/flows.py, ops.py) against a real local Temporal server,
the real worker and activities, a real git repo with an origin, and a stand-in agent (a shell command that records
its arguments): a run to a person's decision, the inbox, the answer that continues it, the step's own model on the
agent's command line, a check, an event that starts the flow listening for it, schedule triggers as Temporal
Schedules, and the spend switch."""

from __future__ import annotations

import asyncio
import contextlib
import io
import re
import json
import os
import subprocess
import uuid
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from temporalio.client import Client

from factory_runtime.temporal import data_converter
from factory_runtime.testing import local_env
from engine import actions, ops, schedules
from engine.activities import flows as flow_acts
from engine.cli import COMMANDS, parser, run_line
from engine.factory import brief, install, runlog, tasks_model, tasks_store
from engine.factory import config as factory_config
from engine.factory import flow as factory_flow
from engine.factory import sdlc as factory_sdlc
from engine.factory import starts as factory_starts
from engine.models import CiControlResult, FlowInput, FlowRef, FlowStepInput, SweepResult
from engine.settings import NAMESPACE, TASK_QUEUE, EngineSettings
from engine.worker import make_worker
from tests.repo_fixture import git

AGENT = ("printf '%s\\036' \"$*\" >> \"$REPO/../agent-calls.log\"; "
         "case \"$*\" in *build-note*) echo built > built ;; esac; "
         "case \"$*\" in *'The check `gate`'*) echo fixed > fixed ;; esac")  # a check sent back: the agent fixes it
BLOCKS = {
    "plan.toml": 'kind = "agent"\nname = "Plan"\ndoes = "Plans."\nskill = "write-plan"\nruns_in = ["engine", "session"]\n',
    "build.toml": 'kind = "agent"\nname = "Build"\ndoes = "Builds."\nskill = "build-note"\nruns_in = ["engine", "session"]\n',
}
DEMO = {
    "name": "Demo delivery", "runs_in": ["engine", "session"], "triggers": [{"manual": True, "on": "task"}],
    "steps": [
        {"id": "plan", "block": "repo:plan",
         "before": [{"name": "has a task", "run": "test -n \"$FACTORY_SUBJECT\""}]},
        {"id": "approve", "block": "factory:approve", "description": "Approve the plan",
         "review": {"set": "code", "form": "pr-review"}},
        {"id": "build", "block": "repo:build", "model": "haiku"},
        {"id": "verify", "block": "factory:verify"},
        {"id": "announce", "block": "factory:emit", "announce": "demo.built"},
    ],
}
AFTER = {
    "name": "After a build", "runs_in": ["engine"], "triggers": [{"event": "demo.built"}, {"schedule": "0 6 * * 1"}],
    "steps": [{"id": "note", "block": "factory:verify"}],
}


LOOP = {  # a flow that, on its own event, emits it again: a chain the depth guard must stop
    "name": "Loop", "runs_in": ["engine"], "triggers": [{"event": "demo.loop"}],
    "steps": [{"id": "plan", "block": "repo:plan"},
              {"id": "again", "block": "factory:emit", "announce": "demo.loop"}],
}
ON_MERGE = {
    "name": "On merge", "runs_in": ["engine"], "triggers": [{"event": "pr.merged"}],
    "steps": [{"id": "note", "block": "factory:verify"}],
}
GATE = "test -f fixed || { echo 'fixed is missing: write it'; exit 3; }"  # passes once the agent was sent it back


def checked_flow(gate: str, **limits: int | float) -> dict:
    """One agent step whose `after` check is `gate`: the flow a failing check is sent back to the agent in."""
    return {"name": "Checked", "runs_in": ["engine"], "triggers": [{"manual": True}],
            **({"limits": limits} if limits else {}),
            "steps": [{"id": "plan", "block": "repo:plan", "after": [{"name": "gate", "run": gate}]}]}


CHECKED = {"checked": checked_flow(GATE), "passing": checked_flow("true"),
           "stubborn": checked_flow("echo 'line one of why'; echo 'the gate says no'; exit 3"),
           "capped": checked_flow("echo 'the gate says no'; exit 3", budget_usd=1),
           "brief": checked_flow("echo 'the gate says no'; exit 3", budget_minutes=1)}
FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
print(json.dumps(json.load(open(os.environ["FAKE_GH_STATE"])).get(" ".join(sys.argv[1:3]), [])))
"""


def make_flow_repo(base: Path) -> Path:
    origin, repo = base / "origin.git", base / "demo"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=base)
    git("init", "-q", "-b", "main", str(repo), cwd=base)
    for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git("config", key, value, cwd=repo)
    (repo / ".factory.toml").write_text(
        f'\n[verify]\ncommands = ["test -f built"]\n\n[agent]\n'
        f'command = ["sh", "-c", {json.dumps(AGENT)}, "agent", "{{prompt}}"]\n')
    for skill in ("write-plan", "build-note"):
        (repo / ".claude/skills" / skill).mkdir(parents=True)
        (repo / ".claude/skills" / skill / "SKILL.md").write_text(f"---\nname: {skill}\ndescription: x\n---\n")
    (repo / ".factory/blocks").mkdir(parents=True)
    for name, text in BLOCKS.items():
        (repo / ".factory/blocks" / name).write_text(text)
    (repo / ".factory/processes").mkdir()
    (repo / ".factory/processes/demo.json").write_text(json.dumps(DEMO, indent=2))
    (repo / ".factory/processes/after.json").write_text(json.dumps(AFTER, indent=2))
    (repo / ".factory/processes/on-merge.json").write_text(json.dumps(ON_MERGE, indent=2))
    (repo / ".factory/processes/loop.json").write_text(json.dumps(LOOP, indent=2))
    for name, flow in CHECKED.items():
        (repo / f".factory/processes/{name}.json").write_text(json.dumps(flow, indent=2))
    (repo / ".gitignore").write_text("built\nfixed\n")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    git("remote", "add", "origin", str(origin), cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)
    return repo


class FlowEngineTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = await local_env(
            namespace=NAMESPACE, data_converter=data_converter())
        self.addAsyncCleanup(self.env.shutdown)
        self.client: Client = self.env.client
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = make_flow_repo(self.base)
        self.toml = self.base / "engine.toml"
        self.toml.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nunattended = true\n')
        for patch in (mock.patch.object(install, "SETTINGS", self.toml),
                      mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                                   "FACTORY_RUNS_DB": str(self.base / "runs.db")})):
            patch.start()
            self.addCleanup(patch.stop)
        self.settings = EngineSettings(repos=(str(self.repo),), time_zone="UTC")
        tasks_store.TaskStore().apply("local/demo", "memory", [  # the tasks its runs are on (targets.check finds them)
            tasks_model.Task(key=f"T-{n}", title=f"Task {n}", updated="2026-12-01T00:00:00Z") for n in range(1, 5)])
        self.build = f"test-{uuid.uuid4().hex[:8]}"
        self.worker = make_worker(self.client, self.settings, build=self.build)  # Pinned workflows need versioning

    async def current(self) -> None:
        """Route new runs to this worker's build (the version exists once the worker has polled)."""
        args = parser().parse_args(["set-current", "--build-id", self.build])
        for _ in range(50):
            try:
                await COMMANDS["set-current"](self.client, self.settings, args)
                return
            except Exception:  # noqa: BLE001
                await asyncio.sleep(0.2)
        self.fail("the worker's build never became current")

    async def result(self, workflow_id: str) -> dict:
        handle = self.client.get_workflow_handle(workflow_id)
        res = await asyncio.wait_for(handle.result(), timeout=120)
        return res.model_dump() if hasattr(res, "model_dump") else dict(res)

    def prompts(self) -> list[str]:
        """Each agent call's argv as one text: the prompt (on lines), then the model."""
        path = self.base / "agent-calls.log"
        return [c for c in path.read_text().split("\036") if c] if path.exists() else []

    def calls(self) -> list[str]:
        """Each call as its prompt's first line and its model, e.g. `/write-plan T-1 --model sonnet`."""
        return [c.splitlines()[0] + " " + " ".join(re.sub(r"--add-dir \S+", "", c).split()[-2:]) for c in self.prompts()]

    async def test_a_run_waits_for_a_person_then_goes_on_and_starts_the_flow_listening(self):
        async with self.worker:
            await self.current()
            wid = await ops.run_flow(self.client, self.settings, str(self.repo), "demo", "task", "T-1")
            first = await self.result(wid)
            self.assertEqual(first["state"], "waiting")
            run_id = first["run_id"]
            # the inbox has the decision, with what it takes to answer
            [item] = ops.inbox(self.settings)
            self.assertEqual((item["run"], item["step"], item["step_name"], item["executor"]),
                             (run_id, "approve", "Approve the plan", "engine"))
            self.assertIn("approved", item["outcomes"])
            self.assertEqual(item["boxes"], ["Tests cover the change", "No rule of the repository is broken"])
            # its brief was kept when it started waiting, while the worktree was there (no agent pass here: the
            # stand-in agent can't write one, and the decision is asked all the same)
            kept = brief.load(run_id, "approve")
            self.assertEqual((kept["set_name"], kept["form"]["template"]), ("Code review", "pr-review"))
            self.assertIn("not written", kept["written"])
            # in the engine every step is its own session, on its resolved model (here the catalog's default)
            self.assertEqual(self.calls(), ["/write-plan T-1 --model sonnet"])
            # a second run of the same task waits its turn: the first is still open (waiting for a person)
            with self.assertRaisesRegex(ops.OpError, rf"demo is still running on task T-1 \({run_id}\)"):
                await ops.run_flow(self.client, self.settings, str(self.repo), "demo", "task", "T-1")  # said, not "started"
            with self.assertRaises(ops.OpError):
                await ops.answer_flow(self.client, self.settings, run_id, "build", "approved")  # not what it waits for
            with self.assertRaisesRegex(ops.OpError, "tick every box of the form before you approve: No rule"):
                await ops.answer_flow(self.client, self.settings, run_id, "approve", "approved", ticked={0})
            second = await ops.answer_flow(self.client, self.settings, run_id, "approve", "approved", ticked={0, 1})
            done = await self.result(second)
            self.assertEqual((done["state"], done["run_id"]), ("ok", run_id))
            self.assertEqual(self.calls(), ["/write-plan T-1 --model sonnet", "/build-note T-1 --model haiku"])
            self.assertEqual(ops.inbox(self.settings), [])
            run = runlog.get(run_id)
            self.assertEqual([(s.step, s.result, s.model) for s in run.steps], [
                ("plan", "ok", "sonnet"), ("approve", "approved", ""), ("build", "ok", "haiku"), ("verify", "ok", ""),
                ("announce", "ok", "")])
            self.assertEqual((run.executor, run.result, run.target, run.subject, run.who), ("engine", "ok", "task", "T-1", "cli"))
            # every agent is told where to keep files; each step's outputs are recorded as in a session
            self.assertIn(f"/outputs/{run_id}/build-1;", self.prompts()[1])
            left = {o["step"]: o for o in runlog.outputs(run_id)}
            self.assertEqual(sorted(left), ["announce", "build", "plan", "verify"])
            self.assertEqual(left["build"]["files"], [])  # `built` is git-ignored: no repo change
            self.assertTrue(run.root.endswith(f"/worktrees/local~demo/flow-demo/{run_id}"))
            self.assertFalse(Path(run.root).exists())  # removed once done (nothing unpushed)
            actions = runlog.hooks(run_id)
            self.assertEqual([(a["phase"], a["name"], a["code"]) for a in actions][:2],
                             [("before", "has a task", 0), ("run", "test -f built", 0)])
            # the announcing script started the flow listening for demo.built
            started = [w async for w in self.client.list_workflows("WorkflowType = 'FlowWorkflow'")
                       if w.id.startswith("flow/local/demo/after/demo.built-")]
            self.assertEqual(len(started), 1)
            after = await self.result(started[0].id)
            self.assertEqual(after["state"], "failed")  # its own worktree has no `built`: a failed check, recorded
            self.assertEqual(runlog.get(after["run_id"]).steps[0].result, "failed")

    def change_flow_on_origin(self, steps: list[str]) -> None:
        """origin's default branch now has the demo flow with only these steps (as when a flow is edited and merged mid-run)."""
        other = self.base / f"other-{uuid.uuid4().hex[:6]}"
        git("clone", "-q", str(self.base / "origin.git"), str(other), cwd=self.base)
        for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
            git("config", key, value, cwd=other)
        flow = dict(DEMO, steps=[st for st in DEMO["steps"] if st["id"] in steps])
        (other / ".factory/processes/demo.json").write_text(json.dumps(flow, indent=2))
        git("commit", "-qam", "the flow was edited", cwd=other)
        git("push", "-q", "origin", "main", cwd=other)
        git("fetch", "-q", "origin", "main", cwd=self.repo)

    def pins(self) -> list[str]:
        done = subprocess.run(["git", "for-each-ref", "--format=%(refname)", "refs/factory/flows"], cwd=self.repo, capture_output=True, text=True)
        return done.stdout.split()

    async def test_a_run_follows_the_flow_it_started_with_and_one_that_fails_outside_a_step_ends_failed(self):
        async with self.worker:
            await self.current()
            first = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "demo", "task", "T-1"))
            self.assertEqual((first["state"], self.pins()), ("waiting", [f"refs/factory/flows/{first['run_id']}"]))  # pinned at its start
            self.change_flow_on_origin(["plan", "approve"])  # the branch moves: the flow loses its build, verify and announce
            done = await self.result(await ops.answer_flow(self.client, self.settings, first["run_id"], "approve", "approved", ticked={0, 1}))
            self.assertEqual(done["state"], "ok")
            self.assertEqual([s.step for s in runlog.get(first["run_id"]).steps], ["plan", "approve", "build", "verify", "announce"])  # the flow it began with
            self.assertNotIn(f"refs/factory/flows/{first['run_id']}", self.pins())  # and its pin went when it ended
            # a step's activity fails outside the step's own result (here, the flow cannot be read): the run ends failed, not open for ever
            second = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "demo", "task", "T-2"))
            self.assertEqual(second["state"], "waiting")
            with mock.patch.object(factory_flow, "advance", side_effect=factory_flow.FlowError("the flow cannot be read")):
                ended = await self.result(await ops.answer_flow(self.client, self.settings, second["run_id"], "approve", "approved", ticked={0, 1}))
            self.assertEqual((ended["state"], ended["summary"].count("cannot be read")), ("failed", 1))
            run = runlog.get(second["run_id"])
            self.assertEqual((run.result, bool(run.ended), run.open_step), ("failed", True, None))  # closed: the Desk does not say Running
            # no step is to blame: the run keeps why, and goes on from where it was once the engine can
            self.assertIn("cannot be read", runlog.why(run))
            said = await ops.resume_run(self.client, self.settings, run.id)
            self.assertEqual(said["after"], "approve")
            asked = await self.result(f"flow/local/demo/demo/{run.id}/resume-2")
            self.assertEqual((asked["state"], asked["run_id"]), ("waiting", run.id))
            done = await self.result(await ops.answer_flow(self.client, self.settings, run.id, "approve", "approved", ticked={0, 1}))
            self.assertEqual(done["state"], "ok")
            self.assertEqual([(s.step, s.result) for s in runlog.get(run.id).steps], [
                ("plan", "ok"), ("approve", "failed"), ("approve", "approved")])  # the engine failed under the approval: asked again
            with self.assertRaisesRegex(ops.OpError, "ended ok on its own"):
                ops.resume_preview(self.settings, run.id)
            third = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "demo", "task", "T-2"))
            self.assertNotEqual(third["state"], "skipped")  # and the work can be run again

    async def test_a_run_the_machines_sleep_cut_short_can_be_resumed_and_says_its_step_runs_again(self):
        run = runlog.start("local/demo", str(self.repo), "demo", target="task", subject="T-9", executor="engine")
        runlog.begin(run.id, "build", "")
        runlog.end(run.id, "interrupted")
        runlog.finish(run.id, "interrupted")
        said = ops.resume_preview(self.settings, run.id)
        self.assertEqual(said["after"], "build")
        self.assertIn("runs again", said["then"])
        broke = runlog.start("local/demo", str(self.repo), "demo", target="task", subject="T-11", executor="engine")
        runlog.begin(broke.id, "build", "")
        runlog.end(broke.id, "failed")
        runlog.finish(broke.id, "failed")
        self.assertIn("step `build` runs again", ops.resume_preview(self.settings, broke.id)["then"])
        with mock.patch.object(factory_flow, "plan", return_value=[{"id": "build", "face": "production"}]):
            with self.assertRaisesRegex(ops.OpError, "changing production"):  # never a second go at production
                ops.resume_preview(self.settings, broke.id)
        other = runlog.start("local/demo", str(self.repo), "demo", target="task", subject="T-10", executor="engine")
        runlog.finish(other.id, "interrupted")  # ended with no step cut short: nothing to go on from
        with self.assertRaisesRegex(ops.OpError, "machine's sleep cut short"):
            ops.resume_preview(self.settings, other.id)

    async def test_a_repo_ahead_of_the_build_makes_a_start_wait_not_fail_and_a_repo_mistake_still_fails(self):
        from engine.activities.flows import FlowActivities
        from engine.models import FlowInput

        other = self.base / f"ahead-{uuid.uuid4().hex[:6]}"
        git("clone", "-q", str(self.base / "origin.git"), str(other), cwd=self.base)
        for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
            git("config", key, value, cwd=other)
        with (other / ".factory.toml").open("a") as f:
            f.write("\n[a_section_this_build_predates]\nkey = 1\n")
        git("commit", "-qam", "a setting this build cannot read", cwd=other)
        git("push", "-q", "origin", "main", cwd=other)
        inp = FlowInput(ref=FlowRef(repo=str(self.repo), project_id="local/demo", process="demo"), target="task",
                        subject="T-9", who="cli")
        acts = FlowActivities(None, self.settings)  # type: ignore[arg-type]
        with mock.patch("engine.activities.flows.install.newer_reads", return_value=True):
            got = await acts.flow_start(inp)
        self.assertEqual((got.ok, got.behind), (False, True))
        self.assertIsNone(runlog.busy("local/demo", "demo", "task", "T-9"))  # no run was opened: nothing to fail
        with mock.patch("engine.activities.flows.install.newer_reads", return_value=False):
            with self.assertRaises(Exception):  # the repo's own mistake: refused, as before
                await acts.flow_start(inp)

    async def test_a_human_rejection_ends_the_run_and_events_reach_listeners_by_hand(self):
        async with self.worker:
            await self.current()
            wid = await ops.run_flow(self.client, self.settings, str(self.repo), "demo", "task", "T-2")
            run_id = (await self.result(wid))["run_id"]
            done = await self.result(await ops.answer_flow(self.client, self.settings, run_id, "approve", "rejected"))
            self.assertEqual(done["state"], "rejected")
            emitted = await ops.emit_event(self.client, self.settings, "demo.built", str(self.repo), {"task": "T-3"})
            self.assertEqual(len(emitted.started), 1)
            self.assertEqual((await ops.emit_event(self.client, self.settings, "nobody.listens")).started, [])

    async def test_a_chain_of_flows_starting_each_other_stops_at_the_catalogs_depth(self):
        async with self.worker:
            await self.current()
            emitted = await ops.emit_event(self.client, self.settings, "demo.loop", str(self.repo), {"pr": "12"})
            ids = list(emitted.started)
            for _ in range(10):  # follow the chain: each run's announcing script starts the next, one level deeper
                await self.result(ids[-1])
                nxt = [w.id async for w in self.client.list_workflows("WorkflowType = 'FlowWorkflow'")
                       if w.id.startswith("flow/local/demo/loop/") and w.id not in ids]
                if not nxt:
                    break
                ids += nxt
            runs = sorted((r for r in runlog.runs("local/demo", "loop")), key=lambda r: r.depth)
            self.assertEqual([r.depth for r in runs], [0, 1, 2, 3])  # the catalog's chain_depth is 3
            self.assertEqual((runs[0].event, runs[0].data), ("demo.loop", {"pr": "12"}))
            log = "\n".join(self.prompts())  # the agent's argv: the prompt (on lines), then the model
            self.assertIn("/write-plan\n\nStarted by demo.loop: pr 12\n", log)  # what started it
            self.assertIn("/write-plan\n\nStarted by demo.loop\n", log)  # a chained run: no data to give
            self.assertIn("Nobody is here to answer", log)  # the engine's one standing note to every agent step it runs

    async def test_the_spend_switch_off_holds_a_run_at_its_agent_step_until_it_is_on(self):
        self.toml.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nunattended = false\n')
        async with self.worker:
            await self.current()
            wid = await ops.run_flow(self.client, self.settings, str(self.repo), "demo", "task", "T-4")
            for _ in range(300):  # it starts, and waits at its first agent step, held in the run log
                held = [r for r in runlog.runs("local/demo", "demo") if r.held == "spend"]
                if held:
                    break
                await asyncio.sleep(0.2)
            [run] = held
            handle = self.client.get_workflow_handle(wid)
            self.assertEqual((await handle.query("status"))["state"], "plan: waits for the spend switch")
            self.assertEqual((run.open_step, self.calls()), (None, []))  # no agent session started
            self.toml.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nunattended = true\n')
            self.assertEqual(await ops.release_held(self.client), [run.id])
            res = await self.result(wid)
            self.assertEqual(res["state"], "waiting")  # it went on: the agent ran, then the decision waits
            self.assertEqual(self.calls(), ["/write-plan T-4 --model sonnet"])
            self.assertIn("--add-dir", self.prompts()[0])  # the run's output folder, where the step is told to save files
            self.assertEqual(runlog.get(run.id).held, "")

    async def test_a_merged_pr_read_from_github_starts_the_flow_listening_once(self):
        state = self.base / "gh.json"
        gh_dir = self.base / "bin"
        gh_dir.mkdir()
        (gh_dir / "gh").write_text(FAKE_GH)
        (gh_dir / "gh").chmod(0o755)
        merged = {"number": 7, "state": "MERGED", "headRefName": "f/x", "title": "x", "url": "u", "mergedAt": "now"}
        with mock.patch.dict(os.environ, {"PATH": f"{gh_dir}:{os.environ['PATH']}", "FAKE_GH_STATE": str(state)}):
            from engine.activities.flows import FlowActivities

            acts = FlowActivities(self.client, self.settings)
            async with self.worker:
                await self.current()
                state.write_text(json.dumps({"pr list": [merged]}))
                self.assertEqual((await acts.poll_events()).started, [])  # the first read takes stock
                state.write_text(json.dumps({"pr list": [merged, dict(merged, number=8)]}))
                second = await acts.poll_events()
                self.assertEqual(len(second.started), 1)
                self.assertTrue(second.started[0].startswith("flow/local/demo/on-merge/pr.merged-"))
                self.assertEqual((await acts.poll_events()).started, [])  # fired once
                run = await self.result(second.started[0])
                self.assertEqual(runlog.get(run["run_id"]).steps[0].step, "note")

    async def test_schedule_triggers_become_temporal_schedules(self):
        report = await schedules.reconcile(self.client, self.settings)
        sid = "schedule/local/demo/flow-after-1"
        self.assertTrue(any(sid in line for line in report), report)
        desc = await self.client.get_schedule_handle(sid).describe()
        self.assertEqual(desc.schedule.action.workflow, "FlowWorkflow")
        self.assertTrue(desc.schedule.state.paused)
        self.assertEqual(desc.schedule.state.note, schedules.NEW_FLOW_NOTE)
        self.assertEqual(await ops.flow_schedule_ids(self.client, str(self.repo), "after"), [sid])
        await ops.resume(self.client, self.settings, sid, "looked at it")
        self.assertFalse((await self.client.get_schedule_handle(sid).describe()).schedule.state.paused)
        with self.assertRaises(ops.OpError):
            await ops.pause(self.client, self.settings, "team/demo/x")  # only the engine's schedules
        await ops.pause(self.client, self.settings, sid, schedules.NEW_FLOW_NOTE)  # as reconcile left it
        again = await schedules.reconcile(self.client, self.settings)
        self.assertFalse(any(sid in line for line in again), again)  # unchanged: left alone
        self.assertTrue(any("events/poll" in line for line in report), report)  # GitHub's events every 2 min
        poll = await self.client.get_schedule_handle(schedules.EVENTS_SCHEDULE).describe()
        self.assertEqual(poll.schedule.action.workflow, "EventPoll")

    async def test_a_project_declaring_ci_gets_ci_control_every_minute(self):
        report = await schedules.reconcile(self.client, self.settings)
        self.assertFalse(any(schedules.CI_SCHEDULE in line for line in report), report)  # no [ci]: nothing steered
        with open(self.repo / ".factory.toml", "a") as f:
            f.write('\n[ci]\norder = ["hosted"]\n')
        git("commit", "-qam", "ci", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        report = await schedules.reconcile(self.client, self.settings)
        self.assertTrue(any(f"created {schedules.CI_SCHEDULE}" in line for line in report), report)
        desc = await self.client.get_schedule_handle(schedules.CI_SCHEDULE).describe()
        self.assertEqual(desc.schedule.action.workflow, "CiControl")
        ticked: list[Path] = []

        def tick(root, who):  # the CI system is sfactory/ci's to test (tests/test_ci.py); here: who is ticked
            ticked.append(root)
            return ["CI now runs on hosted (was not set): hosted is the first healthy target in the order"]

        from engine.activities import ci as ci_acts

        with mock.patch.object(ci_acts.ci, "tick", tick):
            async with self.worker:
                await self.current()
                handle = await self.client.start_workflow("CiControl", id="ci/control-test", task_queue=TASK_QUEUE,
                                                         result_type=CiControlResult)
                res = await asyncio.wait_for(handle.result(), timeout=60)
        self.assertEqual(ticked, [self.repo])
        self.assertIn("CI now runs on hosted", res.said["local/demo"][0])
        # engine.toml is read at each tick: a repo removed after the worker started is no longer steered
        self.toml.write_text('repos = []\ntime_zone = "UTC"\n')
        ticked.clear()
        with mock.patch.object(ci_acts.ci, "tick", tick):
            self.assertEqual((await ci_acts.CiActivities().ci_control()).said, {})
        self.assertEqual(ticked, [])

    async def test_leftover_test_servers_are_stopped_every_10_minutes_and_said(self):
        from engine.activities import upkeep
        from engine.cli import sweep_lines
        from engine.desk import pages
        from factory_runtime.testing.servers import Stopped

        report = await schedules.reconcile(self.client, self.settings)
        self.assertIn(f"created {schedules.SWEEP_SCHEDULE} (leftover test servers stopped every 10 min)", report)
        self.assertFalse(any(schedules.SWEEP_SCHEDULE in line for line in await schedules.reconcile(
            self.client, self.settings)))  # there: left alone
        desc = await self.client.get_schedule_handle(schedules.SWEEP_SCHEDULE).describe()
        self.assertEqual(desc.schedule.action.workflow, "TestServerSweep")
        self.assertEqual(ops.test_server_sweeps(self.settings), ops.TestServerSweeps())
        self.assertEqual(sweep_lines(ops.test_server_sweeps(self.settings)), [])  # nothing stopped: nothing said
        self.assertIn("None in the last day", pages.sweeps_html(ops.test_server_sweeps(self.settings), self.settings))
        # which servers are leftovers is factory_runtime's to test (runtime/tests/test_test_servers.py); here: what
        # the engine does with what a sweep stopped
        found = Stopped(4242, "Temporal dev server", "Fri Dec  4 10:00:00 2026", "its test run had ended")
        with mock.patch.object(upkeep.servers, "sweep", return_value=([found], [])):
            async with self.worker:
                await self.current()
                handle = await self.client.start_workflow("TestServerSweep", id="upkeep/test-servers-test",
                                                         task_queue=TASK_QUEUE, result_type=SweepResult)
                res = await asyncio.wait_for(handle.result(), timeout=60)
        self.assertEqual(res, SweepResult(stopped=[str(found)]))
        sweeps = ops.test_server_sweeps(self.settings)
        self.assertEqual((sweeps.stopped, sweeps.failed), (1, ()))
        self.assertIn("test servers: stopped 1 left behind by test runs that ended", sweep_lines(sweeps)[0])
        shown = pages.sweeps_html(sweeps, self.settings)
        self.assertIn("Stopped 1 test server in the last day", shown)
        self.assertIn("(latest <time datetime=", shown)  # a time, not its markup escaped as text
        with mock.patch.object(upkeep.servers, "sweep", return_value=([], [])):  # a quiet sweep logs nothing
            self.assertEqual(await upkeep.sweep_test_servers(), SweepResult())
        self.assertEqual(ops.test_server_sweeps(self.settings), sweeps)
        failed = ops.TestServerSweeps(failed=("Temporal dev server (pid 9): did not stop",))
        self.assertIn("✕ Could not stop", sweep_lines(failed)[0])  # a shape and a word, never a colour alone
        self.assertIn("Could not stop 1", pages.sweeps_html(failed, self.settings))

    async def test_three_failed_runs_in_a_row_pause_the_flows_schedules(self):
        await schedules.reconcile(self.client, self.settings)
        handle = self.client.get_schedule_handle("schedule/local/demo/flow-after-1")
        await handle.unpause(note="resumed")
        async with self.worker:
            await self.current()
            for n in range(3):  # `after` fails in its own worktree (no `built`): a failed check each time
                res = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "after"))
                self.assertEqual(res["state"], "failed")
                state = (await handle.describe()).schedule.state
                self.assertEqual(state.paused, n == 2, n)
        self.assertIn("paused after 3 failed runs in a row", state.note)
        self.assertEqual(runlog.failed_in_a_row("local/demo", "after"), 3)

    async def checked_run(self, process: str) -> tuple[dict, runlog.Run]:
        """A run of a one-step flow whose `after` check is sent back to the agent: its result and its run."""
        async with self.worker:
            await self.current()
            res = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), process))
        run = runlog.get(res["run_id"])
        assert run is not None
        return res, run

    def gates(self, run_id: str) -> list[int]:
        return [h["code"] for h in runlog.hooks(run_id) if h["phase"] == "after" and h["name"] == "gate"]

    def engine_log(self, run_id: str) -> str:
        ref = FlowRef(repo=str(self.repo), project_id="local/demo", process=runlog.get(run_id).process)
        return Path(flow_acts.flow_paths(self.settings, ref, run_id).log).read_text()

    async def test_a_failing_check_goes_back_to_the_agent_in_the_same_session_and_passes(self):
        res, run = await self.checked_run("checked")
        self.assertEqual(res["state"], "ok")
        first, second = self.prompts()  # one extra turn
        self.assertNotIn("--continue", first)
        self.assertIn("--continue", second)  # the same session: the client's resume_args
        self.assertTrue(second.startswith("The check `gate` ran after you said you were done and failed (exit 3)"))
        self.assertIn("fixed is missing: write it", second)  # what it printed
        self.assertEqual([(s.step, s.result) for s in run.steps], [("plan", "ok")])  # one step attempt
        self.assertEqual(self.gates(run.id), [3, 0])  # each check ran once per turn, not again at the end

    async def test_a_check_that_passes_at_once_costs_one_session(self):
        res, run = await self.checked_run("passing")
        self.assertEqual((res["state"], len(self.prompts()), self.gates(run.id)), ("ok", 1, [0]))

    async def test_a_check_that_never_passes_fails_after_its_retries_saying_which_check_and_why(self):
        res, run = await self.checked_run("stubborn")
        self.assertEqual(res["state"], "failed")
        self.assertEqual((len(self.prompts()), self.gates(run.id)), (3, [3, 3, 3]))  # 2 extra turns: the default
        self.assertEqual([(s.step, s.result, s.cause) for s in run.steps], [("plan", "failed", "")])  # cause: the work
        why = "`gate` failed (exit 3):\nline one of why\nthe gate says no\n(2 sends back did not satisfy it)"
        self.assertEqual([o["note"] for o in runlog.outputs(run.id)], [why])  # the step's note
        self.assertIn(why, self.engine_log(run.id))  # the engine log
        self.assertIn(why, res["summary"])  # the workflow's result
        self.assertEqual(runlog.why(run), f"step `plan` failed: {why}")  # what the Desk and the run log show

    async def test_no_extra_turn_once_the_runs_cost_cap_is_reached(self):
        def cost(run: runlog.Run) -> float:  # spent the cap once the step's check has run
            return 5.0 if any(h["phase"] == "after" for h in runlog.hooks(run.id)) else 0.0

        with mock.patch.object(factory_flow, "run_cost", cost):
            res, run = await self.checked_run("capped")
        self.assertEqual((res["state"], len(self.prompts()), self.gates(run.id)), ("failed", 1, [3]))
        self.assertIn("the gate says no\n(the run's cost cap is reached)", res["summary"])

    async def test_no_extra_turn_once_the_steps_time_budget_is_spent(self):
        res, run = await self.checked_run("brief")  # a 1-minute step: under a minute is left after its first turn
        self.assertEqual((res["state"], len(self.prompts()), self.gates(run.id)), ("failed", 1, [3]))
        self.assertIn("the gate says no\n(the step's time budget is spent)", res["summary"])


SOLO = {"name": "Solo", "runs_in": ["session"], "triggers": [{"manual": True}],
        "steps": [{"id": "approve", "block": "factory:approve"}]}
NIGHTLY = {"name": "Nightly", "triggers": [{"schedule": "0 6 * * 2"}],  # no runs_in: the project's default
           "steps": [{"id": "note", "block": "factory:verify"}]}


def steps_table() -> list[tuple]:
    """Every row of the run log's steps, as stored: what a read must leave as it was."""
    con = runlog.connect()
    try:
        return con.execute("SELECT * FROM steps ORDER BY run, seq").fetchall()
    finally:
        con.close()


class StartsAndWaits(unittest.TestCase):
    """Where a run may start and the one record of a wait, on the engine's side, with no Temporal server: every starter
    refuses through starts.check, flow_wait opens the decision through flow.wait_for_person, and the inbox, the
    terminal's run line and the Desk's marks read through brief.waiting (docs/factory-sdlc.md, "Where a run
    executes")."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = make_flow_repo(self.base)
        self.commit({".factory/processes/solo.json": json.dumps(SOLO), ".factory/processes/nightly.json": json.dumps(NIGHTLY)})
        self.toml = self.base / "engine.toml"
        self.toml.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nunattended = false\n')  # no brief agent pass
        for patch in (mock.patch.object(install, "SETTINGS", self.toml),
                      mock.patch.object(flow_acts, "report_current"),  # a report is not what is proven here
                      mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                                   "FACTORY_RUNS_DB": str(self.base / "runs.db"),
                                                   "FACTORY_TASKS_DB": str(self.base / "tasks.db")})):
            patch.start()
            self.addCleanup(patch.stop)
        self.settings = EngineSettings(repos=(str(self.repo),), time_zone="UTC")
        tasks_store.TaskStore().apply("local/demo", "memory", [
            tasks_model.Task(key=f"T-{n}", title=f"Task {n}", updated="2026-12-01T00:00:00Z") for n in range(1, 5)])

    def commit(self, files: dict[str, str]) -> None:
        for rel, text in files.items():
            (self.repo / rel).write_text(text)
        git("add", "-A", cwd=self.repo)
        git("commit", "-q", "-m", "change", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)

    def ref(self, process: str = "demo") -> FlowRef:
        return FlowRef(repo=str(self.repo), project_id="local/demo", process=process)

    def started(self, executor: str, subject: str) -> runlog.Run:
        """A run of the demo flow on a task, begun through the one start, its first (agent) step not begun yet."""
        with flow_acts.merged(self.ref()) as project:
            return factory_starts.begin(project, "demo", executor, target="task", subject=subject, root=str(self.repo),
                                        who="cli")

    def flow_wait(self, run_id: str) -> str:
        done = asyncio.run(flow_acts.FlowActivities(None, self.settings).flow_wait(  # type: ignore[arg-type]
            FlowStepInput(ref=self.ref(), run_id=run_id, step="approve")))
        return done.message

    def test_every_engine_starter_refuses_a_session_only_flow_in_the_same_words(self):
        said = ("flow `solo` doesn't run in the engine (runs_in: session); start it with "
                "factory sdlc run start solo (a Claude session: /factory:run solo)")
        got = asyncio.run(flow_acts.FlowActivities(None, self.settings).flow_start(  # type: ignore[arg-type]
            FlowInput(ref=self.ref("solo"), who="cli", person=True)))
        self.assertEqual((got.ok, got.reason), (False, said))
        self.assertEqual(actions.plan(self.settings, "local/demo", "project.doctor", flow="solo").refused, said)
        with self.assertRaises(ops.OpError) as refused:
            asyncio.run(ops.run_flow(None, self.settings, str(self.repo), "solo"))  # type: ignore[arg-type]
        self.assertEqual(str(refused.exception), said)
        self.assertEqual(runlog.open_runs(), [])

    def test_a_schedule_is_wanted_only_where_the_flow_runs_in_the_engine(self):
        nightly, after = self.ref("nightly").schedule_id(0), self.ref("after").schedule_id(1)
        self.assertLessEqual({nightly, after}, set(schedules.desired(self.settings).schedules))  # default ["engine"]
        toml = (self.repo / ".factory.toml").read_text()
        self.commit({".factory.toml": toml + '\n[sdlc]\nruns_in = ["session"]\n'})
        wanted = set(schedules.desired(self.settings).schedules)
        self.assertNotIn(nightly, wanted)  # a defaulted flow now runs in sessions only
        self.assertIn(after, wanted)  # a flow that says engine still does

    def test_flow_wait_opens_the_decision_through_the_one_writer_once_and_without_the_flow(self):
        run = self.started("engine", "T-1")
        runlog.begin(run.id, "plan")
        runlog.end(run.id, "ok")
        said = self.flow_wait(run.id)
        self.assertTrue(said.startswith("waiting for an answer to approve; its brief is kept"), said)
        self.assertEqual(runlog.get(run.id).open_step.step, "approve")
        self.assertEqual(brief.load(run.id, "approve")["executor"], "engine")
        before = steps_table()
        self.flow_wait(run.id)  # a retry
        self.assertEqual(steps_table(), before)
        other = self.started("engine", "T-2")
        runlog.begin(other.id, "plan")
        runlog.end(other.id, "ok")
        with mock.patch.object(flow_acts, "merged", side_effect=RuntimeError("the clone is gone")):
            said = self.flow_wait(other.id)
        self.assertEqual(said, "waiting for an answer to approve; no brief: the flow could not be read (factory brief "
                               "RUN builds it): the clone is gone")
        self.assertEqual(runlog.get(other.id).open_step.step, "approve")

    def test_the_engines_inbox_lists_a_session_run_in_a_repo_it_does_not_host(self):
        engine_run = self.started("engine", "T-1")
        runlog.begin(engine_run.id, "plan")
        runlog.end(engine_run.id, "ok")
        self.flow_wait(engine_run.id)
        solo = self.base / "solo"  # another clone, so another project the engine does not serve: local/solo
        git("clone", "-q", str(self.base / "origin.git"), str(solo), cwd=self.base)
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = factory_sdlc.main(["run", "start", "solo"], factory_config.load(solo))  # its first step asks
        self.assertEqual(code, 0, err.getvalue())
        session_id = json.loads(out.getvalue())["run"]
        items = {i["run"]: i for i in ops.inbox(self.settings)}
        self.assertEqual(set(items), {engine_run.id, session_id})
        for rid, executor in ((engine_run.id, "engine"), (session_id, "session")):
            self.assertEqual((items[rid]["step"], items[rid]["executor"]), ("approve", executor))
            self.assertLessEqual({"boxes", "case", "title", "answer"}, set(items[rid]))
        self.assertEqual(items[engine_run.id]["boxes"], ["Tests cover the change", "No rule of the repository is broken"])
        self.assertEqual(runlog.get(session_id).project, "local/solo")
        self.assertIn(f"--repo {solo}", items[session_id]["answer"])

    def test_every_reader_agrees_in_every_state_of_either_executor(self):
        runs = {"engine": self.started("engine", "T-1"), "session": self.started("session", "T-2")}

        def readers() -> dict[str, tuple[bool, bool, bool, bool]]:
            listed = {i["run"] for i in brief.waiting()}
            ids = ops.waiting_ids(self.settings)
            marks = {r.id: r.waits_for_you for r in ops.open_flow_runs(self.settings, "local/demo")}
            before = steps_table()
            lines = {r.id: run_line(runlog.get(r.id), ids) for r in runs.values()}
            self.assertEqual(steps_table(), before)  # the run line reads only
            return {x: (r.id in listed, r.id in ids, "Waits for you" in lines[r.id], marks.get(r.id, False))
                    for x, r in runs.items()}

        no, yes = (False,) * 4, (True,) * 4
        for executor, run in runs.items():
            with self.subTest(executor=executor):
                self.assertEqual(readers()[executor], no)  # started, between steps
                runlog.begin(run.id, "plan")
                self.assertEqual(readers()[executor], no)  # an agent step open
                runlog.end(run.id, "ok")
                self.assertEqual(readers()[executor], no)  # between steps, the decision not reached yet
                if executor == "engine":
                    self.flow_wait(run.id)
                else:
                    with flow_acts.merged(self.ref()) as project:
                        factory_flow.session_next(project, runlog.get(run.id))
                self.assertEqual(readers()[executor], yes)  # the decision is open
                runlog.end(run.id, "rejected")
                runlog.finish(run.id, "rejected")
                self.assertEqual(readers()[executor], no)  # ended


if __name__ == "__main__":
    unittest.main()
