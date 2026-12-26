"""Flows run by the engine (FlowWorkflow, engine/activities/flows.py, ops.py) against a real local Temporal server,
the real worker and activities, a real git repo with an origin, and a stand-in agent (a shell command that records
its arguments): a run to a person's decision, the inbox, the answer that continues it, the step's own model on the
agent's command line, a check, an event that starts the flow listening for it, schedule triggers as Temporal
Schedules, the spend switch, a flow that runs one at a time, work a step hands over, and the factory's dispatch flow."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import io
import re
import inspect
import json
import os
import subprocess
import sys
import uuid
import tempfile
import threading
import time
import types
import unittest
from typing import Any
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.testing import ActivityEnvironment
from temporalio.worker import UnsandboxedWorkflowRunner

from factory_runtime.temporal import data_converter
from factory_runtime.testing import local_env
import isolation
from engine import attributes
from engine import actions, backlog, behind, handover, ops, process, schedules
from engine import worker as worker_mod
from engine.activities import flows as flow_acts
from engine.activities import repo as repo_acts
from engine.cli import COMMANDS, parser, run_line
from engine.activities import agent as agent_acts
from engine.factory import agentsession, brief, dispatch, flowstats, install, outputs, runlog, tasks_model, tasks_store
from engine.factory import config as factory_config
from engine.factory import flow as factory_flow
from engine.factory import locks as factory_locks
from engine.factory import sdlc as factory_sdlc
from engine.factory import starts as factory_starts
from engine.models import CiControlResult, EmitInput, EmitResult, FlowInput, FlowRef, FlowStepInput, StepInput, SweepResult
from engine.settings import NAMESPACE, TASK_QUEUE, EngineSettings
from engine.worker import make_worker
from engine.workflows import flow as flow_wf
from tests.repo_fixture import git
from tests import worker_fixture

AGENT = ("printf '%s\\036' \"$*\" >> \"$REPO/../agent-calls.log\"; "
         "case \"$*\" in *fail-resume*--resume*) exit 4 ;; esac; "  # a resume the client could not make
         # an agent that crashes on its first call (an API error: the world's), then works
         "case \"$*\" in *crash-once*) test -e \"$REPO/../crashed\" || { touch \"$REPO/../crashed\"; exit 1; } ;; esac; "
         # an agent whose first session hangs (the machine asleep: no heartbeat reaches the server), then works
         "case \"$*\" in *hang-once*) test -e \"$REPO/../hung\" || { touch \"$REPO/../hung\"; sleep 60; } ;; esac; "
         "case \"$*\" in *build-note*) echo built > built ;; esac; "
         "case \"$*\" in *'The check `gate`'*) echo fixed > fixed ;; esac; "  # a check sent back: the agent fixes it
         # a file the step must make, in the folder it is told to keep files in; or one a check asks for
         "case \"$*\" in *'must save there: plan.md'*) "
         "echo plan > \"$(printf '%s' \"$*\" | sed -n 's/.*who decides) in \\([^;]*\\);.*/\\1/p')/plan.md\" ;; esac; "
         "case \"$*\" in *'; change nothing else.'*) "
         "echo saved > \"$(printf '%s' \"$*\" | sed -n 's/^Save \\([^ ]*\\) in \\([^;]*\\); change nothing else\\..*/\\2\\/\\1/p')\" ;; esac; "
         # the step's result, on its last line (a text client's): a question for `ask-note` until it is answered; none
         # from `say-nothing`, even asked again; none from `late-result` until it is asked again; else done
         "case \"$*\" in "
         "*'The person answered'*) echo \"$*\" > answered; echo '{\"status\": \"done\"}' ;; "
         "*ask-note*) echo '{\"status\": \"blocked\", \"question\": \"Which table is the source?\"}' ;; "
         "*say-nothing*) echo 'I looked around.'; touch silent ;; "
         "*late-result*) echo 'Done, I think.' ;; "
         "*'You ended without returning'*) test -e silent || echo '{\"status\": \"done\"}' ;; "
         "*) echo '{\"status\": \"done\"}' ;; esac")
SESSION_ARGS = '\nsession_args = ["--session-id", "{session}"]\nresume_args = ["--resume", "{session}"]\n'  # a client that names and resumes
BLOCKS = {
    "plan.toml": 'kind = "agent"\nname = "Plan"\ndoes = "Plans."\nskill = "write-plan"\nruns_in = ["engine", "session"]\n',
    "build.toml": 'kind = "agent"\nname = "Build"\ndoes = "Builds."\nskill = "build-note"\nruns_in = ["engine", "session"]\n',
    "ask.toml": 'kind = "agent"\nname = "Ask"\ndoes = "Asks."\nskill = "ask-note"\nruns_in = ["engine"]\n',
    "silent.toml": 'kind = "agent"\nname = "Silent"\ndoes = "Says nothing."\nskill = "say-nothing"\nruns_in = ["engine"]\n',
    "late.toml": 'kind = "agent"\nname = "Late"\ndoes = "Says it late."\nskill = "late-result"\nruns_in = ["engine"]\n',
    "crash.toml": 'kind = "agent"\nname = "Crash"\ndoes = "Crashes once."\nskill = "crash-once"\nruns_in = ["engine"]\n',
    "hang.toml": 'kind = "agent"\nname = "Hang"\ndoes = "Hangs once."\nskill = "hang-once"\nruns_in = ["engine"]\n',
}
RESULTS = {  # one agent step each: blocked until answered, then the run goes on; no result ever; a result once asked again
    "asks": {"name": "Asks", "runs_in": ["engine"], "triggers": [{"manual": True}],
             "steps": [{"id": "ask", "block": "repo:ask"}, {"id": "build", "block": "repo:build"}]},
    "silent": {"name": "Silent", "runs_in": ["engine"], "triggers": [{"manual": True}],
               "steps": [{"id": "look", "block": "repo:silent"}]},
    "late": {"name": "Late", "runs_in": ["engine"], "triggers": [{"manual": True}],
             "steps": [{"id": "look", "block": "repo:late"}]},
    "crash": {"name": "Crash", "runs_in": ["engine"], "triggers": [{"manual": True}],
              "steps": [{"id": "look", "block": "repo:crash"}]},
    "hang": {"name": "Hang", "runs_in": ["engine"], "triggers": [{"manual": True}],
             "steps": [{"id": "look", "block": "repo:hang"}]},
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


REVISE = {  # a decision whose Revise resumes the plan's session; the review between them does not run again
    "name": "Revise", "runs_in": ["engine"], "triggers": [{"manual": True, "on": "task"}],
    "steps": [{"id": "plan", "block": "repo:plan"},
              {"id": "review", "block": "repo:build"},
              {"id": "approve", "block": "factory:approve", "exits": {"revise": "revise-plan"}},
              {"id": "revise-plan", "block": "repo:plan", "side": True, "resume": "plan",
               "instructions": "Change only what the person asked for.", "exits": {"ok": "approve"}}],
}
CHECKED = {"checked": checked_flow(GATE), "passing": checked_flow("true"),
           "stubborn": checked_flow("echo 'line one of why'; echo 'the gate says no'; exit 3"),
           "capped": checked_flow("echo 'the gate says no'; exit 3", budget_usd=1)}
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
        f'command = ["sh", "-c", {json.dumps(AGENT)}, "agent", "{{prompt}}"]\n' + SESSION_ARGS)
    for skill in ("write-plan", "build-note", "ask-note", "say-nothing", "late-result", "crash-once", "hang-once"):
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
    (repo / ".factory/processes/revise.json").write_text(json.dumps(REVISE, indent=2))
    for name, flow in {**CHECKED, **RESULTS}.items():
        (repo / f".factory/processes/{name}.json").write_text(json.dumps(flow, indent=2))
    (repo / ".gitignore").write_text("built\nfixed\n")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    git("remote", "add", "origin", str(origin), cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)
    return repo


class EngineCase(unittest.IsolatedAsyncioTestCase):
    """A real local Temporal server, the real worker and activities, and a repo of flows."""

    engine_settings: dict[str, Any] = {}  # a case's own engine.toml values

    def make_repo(self) -> Path:
        return make_flow_repo(self.base)

    async def asyncSetUp(self):
        self.env = await local_env(search_attributes=attributes.KEYS,
            namespace=NAMESPACE, data_converter=data_converter())
        self.addAsyncCleanup(self.env.shutdown)
        self.client: Client = self.env.client
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = self.make_repo()
        self.toml = self.base / "engine.toml"
        self.toml.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nunattended = true\n')
        for patch in (mock.patch.object(install, "SETTINGS", self.toml),
                      mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                                   "FACTORY_RUNS_DB": str(self.base / "runs.db")})):
            patch.start()
            self.addCleanup(patch.stop)
        # the world's pause: a second, not a minute
        self.settings = EngineSettings(repos=(str(self.repo),), time_zone="UTC", world_pause_seconds=1,
                                       **self.engine_settings)
        tasks_store.TaskStore().apply("local/demo", "memory", [  # the tasks its runs are on (targets.check finds them)
            tasks_model.Task(key=f"T-{n}", title=f"Task {n}", updated="2026-12-01T00:00:00Z") for n in range(1, 5)])
        self.build = f"test-{uuid.uuid4().hex[:8]}"
        self.ends = worker_fixture.Ends()  # each activity's end, which a wait for the engine's state looks again at
        self.worker = make_worker(self.client, self.settings, build=self.build,  # Pinned workflows need versioning
                                  interceptors=[self.ends])

    async def current(self) -> None:
        await worker_fixture.current(self, self.client, self.settings, self.build)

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
        return [c.splitlines()[0] + " " + " ".join(re.sub(r"--(add-dir|session-id|resume) \S+", "", c).split()[-2:])
                for c in self.prompts()]

    @staticmethod
    def session(call: str) -> tuple[str, str]:
        """(how, id) of one call: ("new", id) named by the factory, ("resume", id), or ("", "")."""
        found = re.search(r"--(session-id|resume) (\S+)", call)
        return ({"session-id": "new", "resume": "resume"}[found[1]], found[2]) if found else ("", "")

    def commit(self, files: dict[str, str]) -> None:
        for rel, text in files.items():
            (self.repo / rel).write_text(text)
        git("add", "-A", cwd=self.repo)
        git("commit", "-q", "-m", "change", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)

    async def until(self, true, what: str) -> None:  # noqa: ANN001
        """Wait for `true()` (a check, or a coroutine function: a workflow's query) to hold, up to a minute."""
        for _ in range(600):
            said = true()
            if inspect.isawaitable(said):
                said = await said
            if said:
                return
            await asyncio.sleep(0.1)
        self.fail(f"never: {what}")


class FlowEngineTest(EngineCase):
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
            # the run held nothing while it waited: the answer's face holds the machine from before the workflow
            # starts until the worker recorded the answer (its own hold on by then), so no moment is left unheld
            seen: list[tuple[str, bool]] = []
            face = object()

            def answered() -> bool:
                return any(s.step == "approve" and s.result for s in runlog.get(run_id).steps)

            def hold(pid: int) -> object:
                seen.append(("held", answered()))
                return face

            def release(held: object) -> None:
                if held is face:
                    seen.append(("let go", answered()))

            with mock.patch.object(process, "keep_awake", hold), mock.patch.object(process, "stop", release):
                second = await ops.answer_flow(self.client, self.settings, run_id, "approve", "approved",
                                               ticked={0, 1})
            self.assertEqual(seen, [("held", False), ("let go", True)])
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
            # the answer is recorded, and the run is the answer's workflow's: its next read fails
            with mock.patch.object(factory_flow, "advance", side_effect=factory_flow.FlowError("the flow cannot be read")):
                ended = await self.result(await ops.answer_flow(self.client, self.settings, second["run_id"], "approve", "approved", ticked={0, 1}))
            self.assertEqual((ended["state"], ended["summary"].count("cannot be read")), ("failed", 1))
            run = runlog.get(second["run_id"])
            self.assertEqual((run.result, bool(run.ended), run.open_step), ("failed", True, None))  # closed: the Desk does not say Running
            # no step is to blame: the run keeps why, and goes on from where it was once the engine can
            self.assertIn("cannot be read", runlog.why(run))
            said = await ops.resume_run(self.client, self.settings, run.id)
            self.assertEqual(said["after"], "approve")
            done = await self.result(f"flow/local/demo/demo/{run.id}/resume-2")
            self.assertEqual((done["state"], done["run_id"]), ("ok", run.id))
            self.assertEqual([(s.step, s.result) for s in runlog.get(run.id).steps], [
                ("plan", "ok"), ("approve", "approved")])  # the flow as merged now: its build and the rest are gone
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
        runlog.end(broke.id, "failed", cause=runlog.CHANGE)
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
            got = await as_workflow("w").run(acts.flow_start, inp)
        self.assertEqual((got.ok, got.behind), (False, True))
        self.assertIsNone(runlog.busy("local/demo", "demo", "task", "T-9"))  # no run was opened: nothing to fail
        with mock.patch("engine.activities.flows.install.newer_reads", return_value=False):
            with self.assertRaises(Exception):  # the repo's own mistake: refused, as before
                await as_workflow("w").run(acts.flow_start, inp)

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
            def held() -> list[runlog.Run]:
                return [r for r in runlog.runs("local/demo", "demo") if r.held == "spend"]

            async def says_it_waits() -> bool:  # the workflow's own state follows the run log a moment later
                return (await handle.query("status"))["state"] == "plan: waits for the spend switch"

            handle = self.client.get_workflow_handle(wid)
            await self.until(held, "it starts, and waits at its first agent step, held in the run log")
            await self.until(says_it_waits, "the workflow says it waits for the spend switch")
            [run] = held()
            self.assertEqual((run.open_step, self.calls()), (None, []))  # no agent session started
            self.toml.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nunattended = true\n')
            self.assertEqual(await ops.release_held(self.client, self.settings), [run.id])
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
        merged = {"number": 7, "state": "closed", "head": {"ref": "f/x"}, "title": "x", "html_url": "u",
                  "merged_at": "now"}  # as the REST list of pull requests gives it
        with mock.patch.dict(os.environ, {"PATH": f"{gh_dir}:{os.environ['PATH']}", "FAKE_GH_STATE": str(state)}):
            from engine.activities.flows import FlowActivities

            acts = FlowActivities(self.client, self.settings)
            async with self.worker:
                await self.current()
                state.write_text(json.dumps({"api -X": [merged]}))
                self.assertEqual((await acts.poll_events()).started, [])  # the first read takes stock
                state.write_text(json.dumps({"api -X": [merged, dict(merged, number=8)]}))
                second = await acts.poll_events()
                self.assertEqual(len(second.started), 1)
                self.assertTrue(second.started[0].startswith("flow/local/demo/on-merge/pr.merged-"))
                self.assertEqual((await acts.poll_events()).started, [])  # fired once
                run = await self.result(second.started[0])
                self.assertEqual(runlog.get(run["run_id"]).steps[0].step, "note")

    async def test_schedule_triggers_become_temporal_schedules(self):
        report = await schedules.reconcile(self.client, self.settings)
        sid = "schedule/local/demo/flow-after-0"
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
        every = schedules.ui_fmt.duration(self.settings.heartbeat_timeout_seconds)  # once per liveness bound
        self.assertIn(f"created {schedules.SWEEP_SCHEDULE} (every {every}: leftover test servers stopped, owed news sent, "
                      "waiting runs told what they missed)", report)
        self.assertFalse(any(schedules.SWEEP_SCHEDULE in line for line in await schedules.reconcile(
            self.client, self.settings)))  # there: left alone
        desc = await self.client.get_schedule_handle(schedules.SWEEP_SCHEDULE).describe()
        self.assertEqual(desc.schedule.action.workflow, "TestServerSweep")
        self.assertEqual(ops.test_server_sweeps(self.settings), ops.TestServerSweeps())
        self.assertEqual(sweep_lines(ops.test_server_sweeps(self.settings)), [])  # nothing stopped: nothing said
        self.assertIn("None left behind so far", pages.sweeps_html(ops.test_server_sweeps(self.settings), self.settings))
        # which servers are leftovers is factory_runtime's to test (runtime/tests/test_test_servers.py); here: what
        # the engine does with what a sweep stopped
        found = Stopped(4242, "Temporal dev server", "Fri Dec  4 10:00:00 2026", "its test run had ended")
        # the same pass is the one net for a signal or news that could not be sent (ops.tell_waiters, send_owed)
        told = mock.AsyncMock(return_value=["run-7"])
        owed = mock.AsyncMock(return_value=[])
        with mock.patch.object(upkeep.servers, "sweep", return_value=([found], [])), \
                mock.patch.object(ops, "tell_waiters", told), mock.patch.object(flow_acts, "send_owed", owed):
            async with self.worker:
                await self.current()
                handle = await self.client.start_workflow("TestServerSweep", id="upkeep/test-servers-test",
                                                         task_queue=TASK_QUEUE, result_type=SweepResult)
                res = await asyncio.wait_for(handle.result(), timeout=60)
        self.assertEqual(res, SweepResult(stopped=[str(found)], told=["run-7"]))
        self.assertEqual((told.await_count, owed.await_count), (1, 1))
        sweeps = ops.test_server_sweeps(self.settings)
        self.assertEqual((sweeps.stopped, sweeps.failed), (1, ()))
        self.assertIn("test servers: stopped 1 left behind by test runs that ended", sweep_lines(sweeps)[0])
        shown = pages.sweeps_html(sweeps, self.settings)
        self.assertIn("Stopped 1 test server, left behind", shown)  # every one stopped: no window counted for you
        self.assertIn("(latest <time datetime=", shown)  # a time, not its markup escaped as text
        # the lock files of step attempts a crash left go, never one held
        folder = factory_flow.held_folder()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "run-9.build.1").touch()
        with factory_locks.held(folder / "run-8.build.1"), \
                mock.patch.object(upkeep.servers, "sweep", return_value=([], [])):  # a quiet sweep logs nothing
            self.assertEqual(await upkeep.sweep_test_servers(), SweepResult())
            self.assertEqual(sorted(p.name for p in folder.iterdir()), ["run-8.build.1"])
        self.assertEqual(ops.test_server_sweeps(self.settings), sweeps)
        with mock.patch.object(upkeep.servers, "sweep", return_value=([], ["Temporal dev server (pid 9): did not stop"])):
            await upkeep.sweep_test_servers()
        self.assertEqual(ops.test_server_sweeps(self.settings).failed, ("Temporal dev server (pid 9): did not stop",))
        with mock.patch.object(upkeep.servers, "sweep", return_value=([found], [])):  # the next sweep stopped it
            await upkeep.sweep_test_servers()
        self.assertEqual(ops.test_server_sweeps(self.settings).failed, ())  # a failure is the latest sweep's, not old
        self.assertEqual(ops.test_server_sweeps(self.settings).stopped, 2)
        failed = ops.TestServerSweeps(failed=("Temporal dev server (pid 9): did not stop",))
        self.assertIn("✕ Could not stop", sweep_lines(failed)[0])  # a shape and a word, never a colour alone
        self.assertIn("Could not stop 1", pages.sweeps_html(failed, self.settings))

    async def test_the_upkeep_sweep_removes_retired_worker_logs_past_the_run_log_retention(self):
        from engine.activities import upkeep

        share = Path(tempfile.mkdtemp())
        with mock.patch.object(install, "SHARE", share), mock.patch.object(upkeep.servers, "sweep", return_value=([], [])):
            install.retired_logs().mkdir(parents=True)
            old, young = install.retired_logs() / "worker-b1.log", install.retired_logs() / "worker-b2.log"
            old.write_text("the stall, as it ran")
            young.write_text("the build before")
            past = time.time() - (self.settings.retention_days * 86400 + 60)
            os.utime(old, (past, past))
            await upkeep.sweep_test_servers()
            self.assertEqual(sorted(p.name for p in install.retired_logs().iterdir()), ["worker-b2.log"])

    async def test_a_run_failing_the_way_an_earlier_one_in_a_row_did_pauses_the_flows_schedules(self):
        """Once for each cause, across runs: the second run that fails as the first did pauses the schedules."""
        await schedules.reconcile(self.client, self.settings)
        handle = self.client.get_schedule_handle("schedule/local/demo/flow-after-0")
        await handle.unpause(note="resumed")
        async with self.worker:
            await self.current()
            ids = []
            for n in range(2):  # `after` fails in its own worktree (no `built`): the same failed check each time
                res = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "after"))
                self.assertEqual(res["state"], "failed")
                ids.append(res["run_id"])
                state = (await handle.describe()).schedule.state
                self.assertEqual(state.paused, n == 1, n)
        self.assertIn(f"paused: run {ids[1]} failed the way run {ids[0]} did", state.note)
        self.assertEqual([r.id for r in runlog.failed_row("local/demo", "after")], ids[::-1])

    async def test_worktrees_that_cannot_be_made_the_same_way_twice_pause_the_flows_schedules(self):
        self.commit({".factory.toml": (self.repo / ".factory.toml").read_text() + '\n[worktree]\nsetup = ["exit 7"]\n'})
        await schedules.reconcile(self.client, self.settings)
        handle = self.client.get_schedule_handle("schedule/local/demo/flow-after-0")
        await handle.unpause(note="resumed")
        async with self.worker:
            await self.current()
            for n in range(2):
                res = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "after"))
                run = runlog.get(res["run_id"])
                self.assertEqual((res["state"], run.result, run.steps), ("failed", "failed", []))
                self.assertFalse(Path(run.root).exists())
                self.assertEqual((await handle.describe()).schedule.state.paused, n == 1, n)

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
        how, named = self.session(first)
        self.assertEqual((how, self.session(second)), ("new", ("resume", named)))  # the same session, by its ID
        self.assertTrue(second.startswith("The check `gate` ran after you said you were done and failed (exit 3)"))
        self.assertIn("fixed is missing: write it", second)  # what it printed
        self.assertEqual([(s.step, s.result) for s in run.steps], [("plan", "ok")])  # one step attempt
        self.assertEqual(self.gates(run.id), [3, 0])  # each check ran once per turn, not again at the end

    async def test_a_check_that_passes_at_once_costs_one_session(self):
        res, run = await self.checked_run("passing")
        self.assertEqual((res["state"], len(self.prompts()), self.gates(run.id)), ("ok", 1, [0]))

    async def test_a_check_that_fails_the_same_way_again_asks_the_person_naming_both_tries(self):
        async with self.worker:
            await self.current()
            res = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "stubborn"))
            self.assertEqual(res["state"], "waiting")
            run = runlog.get(res["run_id"])
            self.assertEqual((len(self.prompts()), self.gates(run.id)), (2, [3, 3]))  # one send back, then the same
            self.assertEqual(run.open_step.step, "plan")  # the step stays open, its session kept
            [item] = ops.inbox(self.settings)
            self.assertEqual((item["step"], item["outcomes"]), ("plan", ["continue", "stop"]))
            for said in ("`plan` failed the same way again",
                         "Try 1 (attempt 1): `gate` failed (exit 3): … the gate says no", "Try 2 (attempt 1)"):
                self.assertIn(said, item["question"])
            done = await self.result(await ops.answer_flow(self.client, self.settings, run.id, "plan", "stop"))
        self.assertEqual(done["state"], "stopped")
        self.assertEqual(len(self.prompts()), 2)  # nothing ran after the stop
        self.assertEqual(runlog.get(run.id).result, "stopped")

    async def test_no_extra_turn_once_the_runs_cost_cap_is_reached(self):
        def cost(run: runlog.Run) -> float:  # spent the cap once the step's check has run
            return 5.0 if any(h["phase"] == "after" for h in runlog.hooks(run.id)) else 0.0

        with mock.patch.object(factory_flow, "run_cost", cost):
            res, run = await self.checked_run("capped")
        self.assertEqual((res["state"], len(self.prompts()), self.gates(run.id)), ("failed", 1, [3]))
        self.assertIn("the gate says no\n(the run's cost cap is reached)", res["summary"])

    async def revised(self, note: str, before: Callable[[str], None] = lambda run_id: None) -> runlog.Run:
        """A run of the revise flow: plan and review, then `revise` at the decision with `note` (after `before(run)`),
        then an approval once it asks again. The run, ended."""
        async with self.worker:
            await self.current()
            first = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "revise", "task", "T-1"))
            run_id = first["run_id"]
            before(run_id)
            again = await self.result(await ops.answer_flow(self.client, self.settings, run_id, "approve", "revise",
                                                            note=note))
            self.assertEqual(again["state"], "waiting")  # asked again
            done = await self.result(await ops.answer_flow(self.client, self.settings, run_id, "approve", "approved"))
            self.assertEqual(done["state"], "ok")
        run = runlog.get(run_id)
        assert run is not None
        return run

    async def test_a_build_that_widened_the_approved_scope_is_asked_about_then_goes_on_in_its_own_session(self):
        """The build lists a rules file the approved plan did not; the step after it reports `widened` and the run goes
        back to the approval, asked again; once approved, the build's own session goes on to do what is left."""
        once = self.base / "widened-once"
        report = ("test -e " + str(once) + " || { touch " + str(once) + "; printf '%s' '{\"summary\": \"the "
                  "Scope now lists `.factory.toml`, which the approved design did not\", \"outcome\": \"widened\"}' "
                  "> \"$FACTORY_RESULT\"; }")
        self.commit({".factory/blocks/scope.toml": 'kind = "script"\nname = "Scope"\ndoes = "Says what widened."\n'
                                                  f'run = [{json.dumps(report)}]\nruns_in = ["engine"]\n'
                                                  'outcomes = ["widened"]\n',
                     ".factory/processes/widen.json": json.dumps({
                         "name": "Widen", "runs_in": ["engine"], "triggers": [{"manual": True, "on": "task"}],
                         "steps": [{"id": "approve", "block": "factory:approve"},
                                   {"id": "build", "block": "repo:build"},
                                   {"id": "scope", "block": "repo:scope", "exits": {"widened": "approve"}}]})})
        async with self.worker:
            await self.current()
            first = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "widen", "task", "T-1"))
            run_id = first["run_id"]
            again = await self.result(await ops.answer_flow(self.client, self.settings, run_id, "approve", "approved"))
            self.assertEqual((again["state"], [i["step"] for i in ops.inbox(self.settings)]), ("waiting", ["approve"]))
            done = await self.result(await ops.answer_flow(self.client, self.settings, run_id, "approve", "approved"))
            self.assertEqual(done["state"], "ok")
        run = runlog.get(run_id)
        self.assertEqual([(s.step, s.result, s.cause) for s in run.steps],
                         [("approve", "approved", ""), ("build", "ok", ""), ("scope", "ok", "widened"),
                          ("approve", "approved", ""), ("build", "ok", ""), ("scope", "ok", "")])
        built, going_on = self.prompts()
        self.assertEqual(self.session(going_on), ("resume", self.session(built)[1]))  # its own session, by its ID
        self.assertIn("Scope reported widened: the Scope now lists `.factory.toml`", going_on)
        self.assertNotIn("/build-note", going_on)  # what is left, not the whole step again

    async def test_temporal_holds_what_finds_a_run_what_it_is_doing_and_what_its_steps_made(self):
        """Its search attributes (project, flow, trigger at start; its run once made), a memo of its state and run read
        with no worker, and each step's links in the step's completed activity: the record is Temporal's to give."""
        made = "printf '%s' '{\"summary\": \"made\", \"links\": [{\"label\": \"PR\", \"url\": \"https://x.example/1\"}]}' > \"$FACTORY_RESULT\""
        self.commit({".factory/blocks/make.toml": 'kind = "script"\nname = "Make"\ndoes = "Makes a thing."\n'
                                                 f'run = [{json.dumps(made)}]\nruns_in = ["engine"]\n',
                     ".factory/processes/make.json": json.dumps({
                         "name": "Make", "runs_in": ["engine"], "triggers": [{"manual": True, "on": "task"}],
                         "steps": [{"id": "make", "block": "repo:make"}]})})
        async with self.worker:
            await self.current()
            wid = await ops.run_flow(self.client, self.settings, str(self.repo), "make", "task", "T-1")
            done = await self.result(wid)
            handle = self.client.get_workflow_handle(wid)
            described = await handle.describe()
            history = await handle.fetch_history()
        self.assertEqual(done["state"], "ok")
        found = described.typed_search_attributes
        self.assertEqual((found.get(attributes.PROJECT), found.get(attributes.PROCESS), found.get(attributes.TRIGGER),
                          found.get(attributes.RUN)), ("local/demo", "make", "manual", done["run_id"]))
        self.assertEqual(await described.memo_value("run"), done["run_id"])
        self.assertTrue(await described.memo_value("state"))
        listed = [w.id async for w in self.client.list_workflows(f"FactoryRun = '{done['run_id']}'")]
        self.assertEqual(listed, [wid])  # found by its run, as visibility indexes it
        links = []
        for event in history.events:
            if event.HasField("activity_task_completed_event_attributes"):
                payloads = event.activity_task_completed_event_attributes.result.payloads
                if payloads:
                    got = (await self.client.data_converter.decode(payloads))[0]
                    links += list(getattr(got, "links", None) or (got.get("links", []) if isinstance(got, dict) else []))
        self.assertIn({"label": "PR", "url": "https://x.example/1"}, links)

    def step_note(self, run: runlog.Run, step: str) -> str:
        return next(o["note"] for o in runlog.outputs(run.id) if o["step"] == step)

    async def test_a_revision_resumes_the_writing_steps_session_by_its_id_and_nothing_between_runs_again(self):
        run = await self.revised("Name the risks in one line")
        plan, review, revise = self.prompts()  # the review did not run again
        self.assertTrue(plan.startswith("/write-plan T-1") and review.startswith("/build-note T-1"))
        how, plan_id = self.session(plan)
        self.assertEqual((how, self.session(revise)), ("new", ("resume", plan_id)))
        self.assertNotEqual(self.session(review)[1], plan_id)  # every step its own session
        self.assertIn("in these words: Name the risks in one line", revise)
        self.assertEqual([(s.step, s.result) for s in run.steps], [
            ("plan", "ok"), ("review", "ok"), ("approve", "revise"), ("revise-plan", "ok"), ("approve", "approved")])
        self.assertEqual(self.step_note(run, "revise-plan"), "session: resumed the plan step's session")
        # the ID is kept in the state folder only, and goes with the run
        db = Path(os.environ["FACTORY_RUNS_DB"])
        for f in [*db.parent.glob(db.name + "*"), *[f for f in outputs.root().rglob("*") if f.is_file()]]:
            self.assertNotIn(plan_id.encode(), f.read_bytes(), f)
        self.assertFalse(Path(run.root).exists())  # its worktree is removed, as for any run that ended ok
        self.assertFalse(agentsession.folder(run.id).exists())

    async def test_a_revision_with_no_session_to_resume_starts_fresh_and_says_so(self):
        run = await self.revised("Shorter", before=agentsession.forget)  # the record is lost: the run's record is enough
        revise = self.prompts()[-1]
        self.assertEqual(self.session(revise)[0], "new")
        self.assertTrue(revise.startswith("/write-plan T-1"))  # the whole prompt: the words and what it left
        self.assertIn("in these words: Shorter", revise)
        self.assertEqual(self.step_note(run, "revise-plan"), "session: started fresh: no session to resume")

    async def test_a_resume_that_fails_having_changed_nothing_runs_once_more_fresh(self):
        run = await self.revised("fail-resume: shorter")
        plan, _, resumed, fresh = self.prompts()
        self.assertEqual(self.session(resumed), ("resume", self.session(plan)[1]))
        self.assertEqual(self.session(fresh)[0], "new")
        self.assertEqual(fresh.split(" --model ")[0], resumed.split(" --model ")[0])  # the same prompt, a new session
        self.assertEqual([(s.step, s.result) for s in run.steps if s.step == "revise-plan"], [("revise-plan", "ok")])
        self.assertEqual(self.step_note(run, "revise-plan"), "session: started fresh: the session could not be resumed")

    async def test_a_client_that_cannot_resume_gets_the_whole_prompt_and_the_checks_feedback(self):
        toml = (self.repo / ".factory.toml").read_text()
        self.commit({".factory.toml": toml.replace('resume_args = ["--resume", "{session}"]', "resume_args = []")})
        res, run = await self.checked_run("checked")
        self.assertEqual(res["state"], "ok")
        first, second = self.prompts()
        self.assertEqual((self.session(first)[0], self.session(second)[0]), ("new", "new"))
        self.assertTrue(second.startswith("/write-plan"), second)  # the step's prompt again
        self.assertIn("The check `gate` ran after you said you were done and failed (exit 3)", second)


class StepResultTest(EngineCase):
    """Every agent step returns its result: done; blocked with a question, which waits in the inbox with the step
    open until a person answers, and the answer goes back to the same session; none, and the same session is asked once
    more, then the step fails with the contract's cause."""

    async def run_of(self, process: str) -> dict:
        return await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), process))

    async def test_a_blocked_step_waits_in_the_inbox_and_the_answer_goes_back_to_its_session(self):
        async with self.worker:
            await self.current()
            first = await self.run_of("asks")
            self.assertEqual(first["state"], "waiting")
            run_id = first["run_id"]
            run = runlog.get(run_id)
            self.assertEqual((run.open_step.step, run.open_step.attempt), ("ask", 1))  # the step stays open
            [item] = ops.inbox(self.settings)
            self.assertEqual((item["run"], item["step"], item["outcomes"]), (run_id, "ask", ["answered"]))
            self.assertEqual(item["case"]["headline"], "Which table is the source?")
            self.assertIn(run_id, ops.waiting_ids(self.settings))  # every reader says it waits for you
            self.assertEqual(brief.load(run_id, "ask")["question"], "Which table is the source?")
            with self.assertRaisesRegex(ops.OpError, "your answer is its words"):
                await ops.answer_flow(self.client, self.settings, run_id, "ask", "answered")
            with self.assertRaisesRegex(ops.OpError, "an answer is one of answered"):
                await ops.answer_flow(self.client, self.settings, run_id, "ask", "approved")
            done = await self.result(await ops.answer_flow(self.client, self.settings, run_id, "ask", "answered",
                                                           note="The orders table"))
            self.assertEqual((done["state"], done["run_id"]), ("ok", run_id))
            asked, answered, build = self.prompts()
            how, named = self.session(asked)
            self.assertEqual((how, self.session(answered)), ("new", ("resume", named)))  # the same session, by its ID
            self.assertTrue(answered.startswith("You stopped to ask: Which table is the source?"), answered)
            self.assertIn("The orders table", answered)
            self.assertTrue(build.startswith("/build-note"))
            run = runlog.get(run_id)
            self.assertEqual([(s.step, s.result) for s in run.steps], [("ask", "ok"), ("build", "ok")])  # one attempt
            self.assertIn("asked “Which table is the source?”, answered “The orders table”",
                          next(o["note"] for o in runlog.outputs(run_id) if o["step"] == "ask"))
            self.assertEqual(ops.inbox(self.settings), [])

    async def test_no_result_is_asked_once_more_in_the_same_session_then_fails_with_the_contracts_cause(self):
        async with self.worker:
            await self.current()
            res = await self.run_of("silent")
        self.assertEqual(res["state"], "failed")
        first, again = self.prompts()
        self.assertEqual(self.session(again), ("resume", self.session(first)[1]))
        self.assertTrue(again.startswith("You ended without returning the step's result."), again)
        run = runlog.get(res["run_id"])
        self.assertEqual([(s.step, s.result, s.cause) for s in run.steps], [("look", "failed", runlog.CONTRACT)])
        self.assertIn("without returning the step's result", res["summary"])

    async def test_a_result_given_when_asked_once_more_is_the_steps(self):
        async with self.worker:
            await self.current()
            res = await self.run_of("late")
        self.assertEqual((res["state"], len(self.prompts())), ("ok", 2))
        self.assertEqual([(s.step, s.result) for s in runlog.get(res["run_id"]).steps], [("look", "ok")])


class FailureClassTest(EngineCase):
    """A failure's class is set where it happens. The world's is tried again after a pause and goes nowhere earlier: an
    agent session that crashed goes on in its own session (Temporal's retry), a script step the world failed runs
    again, once for each cause. The change's takes the step's `on_fail`; the contract's ends the step
    (StepResultTest)."""

    async def test_an_agent_that_crashed_goes_on_in_its_own_session_without_using_a_try(self):
        async with self.worker:
            await self.current()
            res = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "crash"))
        self.assertEqual(res["state"], "ok")
        crashed, again = self.prompts()
        self.assertEqual(self.session(again), ("resume", self.session(crashed)[1]))  # its own session, by its ID
        run = runlog.get(res["run_id"])  # Temporal tried it once: the world's failure, and the rule's one rerun
        self.assertEqual([(s.step, s.result, s.cause) for s in run.steps],
                         [("look", "failed", runlog.WORLD), ("look", "ok", "")])
        self.assertEqual((run.failures("look"), run.caused("look", runlog.WORLD)), (0, 1))  # no try of the change

    async def test_a_script_step_the_world_failed_runs_again_after_a_pause_and_counts_no_failure(self):
        flaky = f"test -e {self.base}/flaked || {{ touch {self.base}/flaked; exit 75; }}"
        self.commit({".factory/blocks/flaky.toml": light(flaky),
                     ".factory/processes/flaky.json": json.dumps({
                         "name": "Flaky", "runs_in": ["engine"], "triggers": [{"manual": True}],
                         "steps": [{"id": "check", "block": "repo:flaky"}]})})
        async with self.worker:
            await self.current()
            res = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "flaky"))
        self.assertEqual(res["state"], "ok")
        run = runlog.get(res["run_id"])
        self.assertEqual([(s.result, s.cause) for s in run.steps], [("failed", runlog.WORLD), ("ok", "")])
        self.assertEqual((run.failures("check"), run.caused("check", runlog.WORLD)), (0, 1))
        waited = (runlog.parse_ts(run.steps[1].begun) - runlog.parse_ts(run.steps[0].ended)).total_seconds()
        self.assertGreaterEqual(waited, 1)  # the pause

    async def test_a_script_step_a_signal_stopped_runs_again_and_never_goes_back_to_earlier_work(self):
        # a waiting step (`landed`) stopped by a shutdown or a restart: the world's, whatever exit codes it names
        killed = f"test -e {self.base}/killed || {{ touch {self.base}/killed; kill -TERM $$; }}"
        self.commit({".factory/blocks/before.toml": light("true"), ".factory/blocks/waits.toml": light(killed),
                     ".factory/processes/waits.json": json.dumps({
                         "name": "Waits", "runs_in": ["engine"], "triggers": [{"manual": True}],
                         "steps": [{"id": "build", "block": "repo:before"},
                                   {"id": "landed", "block": "repo:waits", "transient_exits": [],
                                    "on_fail": {"back_to": "build"}}]})})
        async with self.worker:
            await self.current()
            res = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "waits"))
        self.assertEqual(res["state"], "ok")
        run = runlog.get(res["run_id"])
        self.assertEqual([(s.step, s.result, s.cause) for s in run.steps],
                         [("build", "ok", ""), ("landed", "failed", runlog.WORLD), ("landed", "ok", "")])
        self.assertEqual(run.failures("landed"), 0)

    async def test_a_step_waiting_on_a_pull_request_starts_its_projects_listener_which_ends_when_it_goes_on(self):
        from engine import prlisten

        url = "https://forge.example/pull/7"  # a forge with no event stream: the listener says so, the poll hears it
        wait = json.dumps({"summary": "#7 is open", "waits": {"pr": "7"}, "about": url})
        script = f"test -e {self.base}/merged || echo '{wait}' > \"$FACTORY_RESULT\""
        self.commit({".factory/blocks/pr.toml": light(script) + 'waits = ["pr.merged"]\n',
                     ".factory/processes/pr.json": json.dumps({
                         "name": "Pr", "runs_in": ["engine"], "triggers": [{"manual": True}],
                         "steps": [{"id": "merged", "block": "repo:pr"}]})})
        async with self.worker:
            await self.current()
            started = await ops.run_flow(self.client, self.settings, str(self.repo), "pr")
            listener = self.client.get_workflow_handle(prlisten.workflow_id(factory_config.load(self.repo).project))

            async def serves() -> bool:
                try:
                    return (await listener.query("status"))["serving"] == [url]
                except Exception:  # noqa: BLE001 — not started yet
                    return False
            await self.until(serves, "the listener serves the pull request the step waits on")
            (self.base / "merged").touch()
            happened = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(timespec="microseconds")
            await flow_acts.emit(self.client, self.settings, EmitInput(event="pr.merged", repo=str(self.repo),
                                                                       data={"pr": "7"}, id="pr.merged:#7", at=happened))
            res = await self.result(started)
            await asyncio.wait_for(listener.result(), timeout=60)  # no run waits on a pull request: it ended
            # the event that woke the wait is in the run's history: when it happened, and how long until it was heard
            woke = await ops.run_woke(self.client, res["run_id"])
        self.assertEqual(res["state"], "ok")
        [row] = woke
        waited = runlog.get(res["run_id"]).steps[0]
        self.assertEqual((row["seq"], row["phase"], row["name"], row["ts"]), (waited.seq, ops.WOKE, "pr.merged", happened))
        self.assertGreaterEqual(row["seconds"], 300)
        self.assertIn(row, ops.run_actions(res["run_id"], woke))

    async def test_a_failure_of_the_change_counts_against_its_tries(self):
        self.commit({".factory/blocks/broken.toml": light("exit 1"),
                     ".factory/processes/broken.json": json.dumps({
                         "name": "Broken", "runs_in": ["engine"], "triggers": [{"manual": True}],
                         "steps": [{"id": "check", "block": "repo:broken"}]})})
        async with self.worker:
            await self.current()
            res = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "broken"))
        run = runlog.get(res["run_id"])
        self.assertEqual((res["state"], [(s.result, s.cause) for s in run.steps]), ("failed", [("failed", "change")]))
        self.assertEqual(run.failures("check"), 1)


class WorldTimeoutTest(EngineCase):
    """An agent step whose session timed out (its worker lost: its beats stopped reaching the server, with no sleep) on
    Temporal's one try failed because of the world. The step runs again by itself after a pause, in its own session,
    and no person is asked."""

    engine_settings = {"heartbeat_timeout_seconds": 10}  # a lost worker noticed in seconds, not minutes

    async def asyncSetUp(self):
        real, sent = agent_acts.activity.heartbeat, []

        def lost(*details):  # the session's first beat reaches the server; the rest are lost, as a dead worker's
            if details and isinstance(details[0], dict) and "pid" in details[0]:  # the session's own word
                if sent:
                    return
                sent.append(details)
            real(*details)

        short = (  # the workflow's own numbers, read as it runs: outside the sandbox, which imports its own copy
                 mock.patch.object(worker_mod, "build_workflow_runner", lambda *_: UnsandboxedWorkflowRunner()),
                 mock.patch.object(agent_acts.activity, "heartbeat", lost))
        for patch in short:
            patch.start()
            self.addCleanup(patch.stop)
        await super().asyncSetUp()

    async def test_the_step_runs_again_in_its_own_session_and_the_run_ends_ok(self):
        async with self.worker:
            await self.current()
            res = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "hang"))
        self.assertEqual(res["state"], "ok")  # nobody resumed it
        run = runlog.get(res["run_id"])
        self.assertEqual([(s.step, s.result, s.cause) for s in run.steps],
                         [("look", "failed", runlog.WORLD), ("look", "ok", "")])
        self.assertEqual((run.failures("look"), run.caused("look", runlog.WORLD)), (0, 1))  # no try of the change
        hung, again = self.prompts()
        self.assertEqual(self.session(again), ("resume", self.session(hung)[1]))  # its own session, by its ID
        self.assertIn(factory_flow.WORLD_GO_ON, again)



class SleptCase(EngineCase):
    """A step whose activity's first own beat reaches the server and the rest are lost, as in a sleep (`nap`, recorded
    just after that beat; None: the machine stayed awake). `flow` is the flow run; `own` says which beats are the
    step's own word."""

    engine_settings = {"heartbeat_timeout_seconds": 10}  # a lost worker noticed in seconds, not minutes
    flow = "hang"

    @staticmethod
    def own(word: dict) -> bool:
        return "pid" in word  # the agent session's own word

    async def asyncSetUp(self):
        real = agent_acts.activity.heartbeat
        sent: list[tuple] = []
        self.nap: tuple[float, float] | None = (0.0, 0.1)  # the sleep, from just after the beat that reaches the server
        self.addCleanup(isolation.SLEPT.clear)

        def once(*details):  # the step's first beat reaches the server, the rest are lost as in a sleep
            if details and isinstance(details[0], dict) and self.own(details[0]):
                if sent:
                    return
                sent.append(details)
                real(*details)
                if self.nap is not None:
                    now = time.time()
                    isolation.slept(now + self.nap[0], now + self.nap[1])
                return
            real(*details)

        patches = (mock.patch.object(worker_mod, "build_workflow_runner", lambda *_: UnsandboxedWorkflowRunner()),
                   mock.patch.object(agent_acts.activity, "heartbeat", once))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        await super().asyncSetUp()

    async def ran(self) -> runlog.Run:
        async with self.worker:
            await self.current()
            res = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), self.flow))
        return runlog.get(res["run_id"])


class SleptTimeoutTest(SleptCase):
    """An agent step whose session the server timed out (its heartbeats stopped) while the machine slept ends
    `interrupted`: no verdict, no failure counted, and it runs again. The evidence is the machine's own record of its
    sleep (engine/sleeps.py), read when the step ends; the attempt keeps none of its own."""

    async def test_a_session_lost_while_the_machine_slept_ends_interrupted_and_runs_again(self):
        run = await self.ran()
        self.assertEqual([(s.step, s.result) for s in run.steps], [("look", "interrupted"), ("look", "ok")])
        self.assertEqual((run.failures("look"), run.caused("look", runlog.WORLD)), (0, 0))  # no failure of any class
        slept = ops.run_slept(self.settings, run.id)
        self.assertEqual(slept.step if slept else None, "look")  # the run page says it, from the same record
        lost, again = self.prompts()
        self.assertEqual(self.session(again), ("resume", self.session(lost)[1]))  # its own session goes on, by its ID
        self.assertIn(factory_flow.SLEPT_GO_ON, again)

    async def test_a_session_lost_with_no_sleep_in_it_is_the_worlds_failure(self):
        self.nap = None  # a hang: the machine stayed awake
        isolation.slept(time.time() - 7200, time.time() - 3600)  # an earlier sleep, before the step: not this one's
        run = await self.ran()
        self.assertEqual([(s.step, s.result, s.cause) for s in run.steps][0], ("look", "failed", runlog.WORLD))
        self.assertIsNone(ops.run_slept(self.settings, run.id))

    async def test_a_sleep_that_began_after_the_session_was_lost_is_not_why_it_was_lost(self):
        self.nap = None  # a hang: the machine stayed awake until the server gave the session up
        real, slept = flow_acts.FlowActivities._slept_since, []

        def then_asleep(acts, begun, until=""):  # noqa: ANN001 — it sleeps after the loss, before the end reads it
            if not slept:  # half a second, over before the rerun (the world's one-second pause here)
                slept.append(time.time())
                isolation.slept(slept[0], slept[0] + 0.5)
            return real(acts, begun, until)

        self.enterContext(mock.patch.object(flow_acts.FlowActivities, "_slept_since", then_asleep))
        run = await self.ran()
        self.assertEqual([(s.step, s.result, s.cause) for s in run.steps][0], ("look", "failed", runlog.WORLD))


class SleptScriptStepTest(SleptCase):
    """A script step whose `flow_exec` the server timed out (its beats stopped) takes the agent step's rule: the
    machine slept through it, it ends `interrupted` and runs again; it did not, it is the world's failure and the
    flow's rule runs it again. Never the run's end by the engine."""

    flow = "hang-script"

    @staticmethod
    def own(word: dict) -> bool:
        return str(word.get("what", "")).startswith("running ")  # what flow_exec says while its commands run

    async def asyncSetUp(self):
        await super().asyncSetUp()
        hang = f"test -e {self.base}/hung || {{ touch {self.base}/hung; sleep 60; }}"  # its first run outlasts the beats
        self.commit({".factory/blocks/hang-script.toml": light(hang),
                     ".factory/processes/hang-script.json": json.dumps({
                         "name": "Hang script", "runs_in": ["engine"], "triggers": [{"manual": True}],
                         "steps": [{"id": "look", "block": "repo:hang-script"}]})})

    async def test_a_script_step_lost_while_the_machine_slept_runs_again(self):
        run = await self.ran()
        self.assertEqual(run.result, "ok")
        self.assertEqual([(s.step, s.result) for s in run.steps], [("look", "interrupted"), ("look", "ok")])
        self.assertEqual((run.failures("look"), run.caused("look", runlog.WORLD)), (0, 0))  # no failure of any class
        slept = ops.run_slept(self.settings, run.id)
        self.assertEqual(slept.step if slept else None, "look")

    async def test_a_script_step_lost_with_no_sleep_is_the_worlds_failure_and_runs_again(self):
        self.nap = None  # a hang: the machine stayed awake
        run = await self.ran()
        self.assertEqual(run.result, "ok")  # not ended by the engine
        self.assertEqual([(s.step, s.result, s.cause) for s in run.steps],
                         [("look", "failed", runlog.WORLD), ("look", "ok", "")])
        self.assertEqual((run.failures("look"), run.caused("look", runlog.WORLD)), (0, 1))  # no try of the change
        self.assertIsNone(ops.run_slept(self.settings, run.id))

    async def test_a_lost_try_whose_commands_ended_ok_still_starts_the_flow_listening_for_what_it_announces(self):
        """The server gave the try up after its commands ended ok, before its activity sent what the step owes: the
        step ends ok, and what it announces still starts the flow listening for it."""
        self.nap = None
        self.commit({".factory/blocks/quick.toml": light("true"), ".factory/blocks/note.toml": light("true"),
                     ".factory/processes/says-script.json": json.dumps({
                         "name": "Says", "runs_in": ["engine"], "triggers": [{"manual": True}],
                         "steps": [{"id": "look", "block": "repo:quick", "announce": "demo.said"}]}),
                     ".factory/processes/heard.json": json.dumps({
                         "name": "Heard", "runs_in": ["engine"], "triggers": [{"event": "demo.said"}],
                         "steps": [{"id": "note", "block": "repo:note"}]})})
        real, tries, asked_again = factory_flow.execute, [], threading.Event()
        self.addCleanup(asked_again.set)

        def lost_after(*args, **kwargs):  # noqa: ANN002,ANN003 — its commands end ok, then its activity is lost
            tries.append(kwargs.get("attempt"))
            if len(tries) > 1:
                asked_again.set()
                return real(*args, **kwargs)
            done = real(*args, **kwargs)
            asked_again.wait()  # the first try's worker holds on until the step is asked again, its result dropped
            return done

        self.enterContext(mock.patch.object(factory_flow, "execute", lost_after))
        async with self.worker:
            await self.current()
            res = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "says-script"))
            run = runlog.get(res["run_id"])
            self.assertEqual((run.result, [(s.step, s.result) for s in run.steps]), ("ok", [("look", "ok")]))
            self.assertEqual(tries, [1, 1])  # the same attempt, asked again: its record, its commands run once
            heard = [w async for w in self.client.list_workflows("WorkflowType = 'FlowWorkflow'")
                     if w.id.startswith("flow/local/demo/heard/demo.said-")]
            self.assertEqual(len(heard), 1)
            self.assertEqual((await self.result(heard[0].id))["state"], "ok")


WATCHER = {"name": "Watcher", "runs_in": ["engine"], "coalesce": True,
           "triggers": [{"manual": True}, {"event": "demo.tick"}, {"schedule": "0 3 1 1 *"}],
           "steps": [{"id": "look", "block": "repo:look"}]}
IDLER = {"name": "Idler", "runs_in": ["engine"], "coalesce": True,  # decides at its trigger (sdlc.trigger_read)
         "triggers": [{"manual": True}, {"event": "demo.tick"}, {"schedule": "0 3 1 1 *"}],
         "steps": [{"id": "look", "block": "repo:idle", "exits": {"idle": "end"}},
                   {"id": "note", "block": "repo:note"}]}
WATCHER_SCHEDULE = "schedule/local/demo/flow-watcher-0"
WATCHER_ID = "flow/local/demo/watcher/one"
ASK = {"name": "Ask", "runs_in": ["engine"], "triggers": [{"manual": True, "on": "task"}],
       "steps": [{"id": "approve", "block": "factory:approve"}]}
HEARS = {"name": "Hears", "runs_in": ["engine"], "triggers": [{"event": "run.ended"}, {"event": "run.waiting"}],
         "steps": [{"id": "note", "block": "repo:note"}]}
ECHO = {"name": "Echo", "runs_in": ["engine"], "triggers": [{"event": "run.ended", "on": "task"}],
        "steps": [{"id": "note", "block": "repo:note"}]}


def light(run: str) -> str:
    return (f'kind = "script"\nname = "Light"\ndoes = "Runs."\nrun = [{json.dumps(run)}]\nruns_in = ["engine"]\n'
            'checkout = false\n')


class OneRunAtATime(EngineCase):
    """A `coalesce` flow (a start while it is open makes it run once more) and the news that a run on a task gave its
    place back, on the server: `watcher`'s one step says it looked, then waits for the file `go`."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.go, self.looks = self.base / "go", self.base / "looks.log"
        self.go.touch()
        look = f"echo look >> {self.looks}; n=0; until [ -e {self.go} ] || [ $n -ge 600 ]; do sleep 0.1; n=$((n+1)); done"
        self.idle = self.base / "idle"  # while it is there, the idler's look reports `idle`
        said = (f'echo look >> {self.looks}; [ -e {self.idle} ] && printf \'{{"summary": "nothing here", '
                f'"outcome": "idle"}}\' > "$FACTORY_RESULT"; '
                f'n=0; until [ -e {self.go} ] || [ $n -ge 600 ]; do sleep 0.1; n=$((n+1)); done')
        self.commit({".factory/blocks/look.toml": light(look), ".factory/blocks/note.toml": light("true"),
                     ".factory/blocks/idle.toml": light(said) + 'outcomes = ["idle"]\n',
                     **{f".factory/processes/{k}.json": json.dumps(v) for k, v in (
                         ("watcher", WATCHER), ("ask", ASK), ("hears", HEARS), ("idler", IDLER))}})
        await schedules.reconcile(self.client, self.settings)
        self.schedule = self.client.get_schedule_handle(WATCHER_SCHEDULE)
        self.acts = flow_acts.FlowActivities(self.client, self.settings)

    def looked(self) -> int:
        return len(self.looks.read_text().splitlines()) if self.looks.exists() else 0

    def runs(self, process: str = "watcher") -> list[runlog.Run]:
        return sorted(runlog.runs("local/demo", process), key=lambda r: r.started)

    async def tick(self, depth: int = 0) -> list[str]:
        return (await flow_acts.emit(self.client, self.settings, EmitInput(
            event="demo.tick", repo=str(self.repo), depth=depth))).started

    async def test_the_same_event_owed_and_sent_twice_starts_one_run(self):
        """What the poll could say twice under one id (a pull request's stand GitHub had not worked out, a CI run
        whose list shows it again changed after it finished) goes the one way news goes: owed, sent from the outbox,
        and started by its id. Sent a second time, it starts nothing."""
        self.commit({".factory/processes/repair.json": json.dumps({
            "name": "Repair", "runs_in": ["engine"], "triggers": [{"event": "pr.conflicted"}],
            "steps": [{"id": "note", "block": "repo:note"}]}), ".factory/processes/retry.json": json.dumps({
                "name": "Retry", "runs_in": ["engine"], "triggers": [{"event": "ci.branch_failed"}],
                "steps": [{"id": "note", "block": "repo:note"}]})})
        twice = [EmitInput(event="pr.conflicted", repo=str(self.repo), id="pr.conflicted:#4:h1:b1",
                           data={"pr": "4", "branch": "factory/fix", "head": "h1", "url": "u"}),
                 EmitInput(event="ci.branch_failed", repo=str(self.repo), id="ci.branch_failed:19",
                           data={"workflow": "CI", "commit": "abc", "url": "r", "branch": "factory/fix", "run": "19",
                                 "cause": "work"})]
        async with self.worker:
            await self.current()
            said = []
            for _ in range(2):  # the same id, owed and sent again, as a second read of it would
                for ev in twice:
                    flow_acts.owe(self.settings, ev)
                said.append(await flow_acts.send_owed(self.client, self.settings))
            for process in ("repair", "retry"):
                await self.until(lambda: len(self.runs(process)) == 1 and self.runs(process)[0].ended,
                                 f"the {process} run ends")
            await asyncio.sleep(1)
            self.assertEqual([len(self.runs(p)) for p in ("repair", "retry")], [1, 1])  # one run each, never two
        first, second = said
        for ev in twice:  # each send says what it started: the second, the run the first started, not a new one
            self.assertEqual(len(first[ev.id].started), 1)
            self.assertEqual(second[ev.id].started, first[ev.id].started)
        self.assertEqual(list(flow_acts.owed_folder(self.settings).glob("*.json")), [])

    async def test_one_event_makes_one_run_and_any_number_during_it_one_more(self):
        async with self.worker:
            await self.current()
            await self.schedule.unpause(note="on")
            self.assertEqual(await self.tick(depth=9), [WATCHER_ID])  # no chain holds it back: it reads the state
            self.assertEqual((await self.result(WATCHER_ID))["state"], "ok")
            [run] = self.runs()  # the signal that started it counts once
            self.assertEqual((run.trigger, run.event, run.depth), ("event", "demo.tick", 0))
            self.go.unlink()
            await self.tick()
            await self.until(lambda: self.looked() == 2, "the second run looks")
            for _ in range(3):
                self.assertEqual(await self.tick(), [WATCHER_ID])
            self.assertEqual(await ops.run_flow(self.client, self.settings, str(self.repo), "watcher"), WATCHER_ID)
            with contextlib.suppress(ops.OpError):  # the action service may say it is running: it never starts a second
                made = await actions.act(self.client, self.settings, "local/demo", "project.doctor", flow="watcher")
                self.assertEqual(made.workflow_id, WATCHER_ID)
            self.go.touch()
            self.assertEqual((await self.result(WATCHER_ID))["state"], "ok")
            self.assertEqual((len(self.runs()), self.looked()), (3, 3))
            for a, b in zip(self.runs(), self.runs()[1:]):
                self.assertLessEqual(a.ended, b.started)  # never two at once
            await self.schedule.trigger()  # a tick, under the Schedule's own workflow ID, goes to the one run
            await self.until(lambda: len(self.runs()) == 4 and self.runs()[-1].ended, "the tick's run")
            last = self.runs()[-1]
            self.assertEqual((last.workflow, last.trigger, last.who), (WATCHER_ID, "schedule", "factory"))

    async def test_an_event_that_finds_nothing_to_do_starts_no_run_and_one_that_finds_work_does(self):
        idler = "flow/local/demo/idler/one"
        async with self.worker:
            await self.current()
            await self.client.get_schedule_handle("schedule/local/demo/flow-idler-0").unpause(note="on")
            self.idle.touch()
            self.assertEqual(await self.tick(), [idler])  # the watcher is off
            got = await self.result(idler)
            self.assertEqual((got["state"], got["summary"]), ("skipped", "nothing to do: nothing here"))
            self.assertEqual(self.runs("idler"), [])  # read at the trigger: no run, no worktree
            self.assertEqual(self.looked(), 1)  # its step's own command read it
            self.idle.unlink()
            await self.tick()
            self.assertEqual((await self.result(idler))["state"], "ok")
            [run] = self.runs("idler")  # work: recorded as any start, and its step reads again in it
            self.assertEqual([(s.step, s.result) for s in run.steps], [("look", "ok"), ("note", "ok")])
            self.idle.touch()
            await ops.run_flow(self.client, self.settings, str(self.repo), "idler")
            self.assertEqual((await self.result(idler))["state"], "ok")
            self.assertEqual(len(self.runs("idler")), 2)  # a person's start is always recorded
            # every read at the trigger is in Temporal: how it ended, found in visibility, and its words in the memo
            got_reads = None
            for _ in range(100):  # visibility indexes a little after the upsert
                got_reads = await ops.trigger_reads_figure(self.client, "local/demo", "idler")  # no window: every one
                if got_reads.looked == 2:
                    break
                await asyncio.sleep(0.1)
            assert got_reads is not None
            self.assertEqual((got_reads.looked, got_reads.started, got_reads.idle, got_reads.last_said),
                             (2, 1, 1, "nothing here"))
            self.assertTrue(got_reads.last_at)
            self.assertEqual(await ops.trigger_reads_figure(self.client, "local/demo", "idler", 1), got_reads)  # a day
            view = await ops.with_reads(self.client, ops.flow_view(self.settings, "local/demo", "idler"))
            self.assertEqual(view.trigger_reads, got_reads)

    async def test_an_event_that_comes_while_the_trigger_reads_idle_is_read_again(self):
        idler = "flow/local/demo/idler/one"
        async with self.worker:
            await self.current()
            await self.client.get_schedule_handle("schedule/local/demo/flow-idler-0").unpause(note="on")
            self.idle.touch()
            self.go.unlink()  # the read holds after it looked, until `go`
            await self.tick()
            await self.until(lambda: self.looked() == 1, "the trigger's read looked")
            self.idle.unlink()  # work came after the read looked, and its event with it
            self.assertEqual(await self.tick(), [idler])
            self.go.touch()
            await self.until(lambda: self.runs("idler") and self.runs("idler")[-1].ended, "the run the event asked for")
            [run] = self.runs("idler")  # the first read's `idle` is not the last word: the event's own read finds work
            self.assertEqual(([(s.step, s.result) for s in run.steps], self.looked()), ([("look", "ok"), ("note", "ok")], 3))

    async def test_off_it_starts_for_nobody_but_a_person(self):
        async with self.worker:
            await self.current()
            self.assertEqual(await self.tick(), [])  # paused, as every schedule is when made
            ref = FlowRef(repo=str(self.repo), project_id="local/demo", process="watcher")
            await flow_acts.start_flow(self.client, FlowInput(ref=ref, trigger="event", event="demo.tick"), "k")
            got = await self.result(WATCHER_ID)  # asked for just before it was turned off: refused, and not repeated
            self.assertEqual((got["state"], got["summary"]), ("skipped", "its schedule is paused: the flow is off"))
            self.assertEqual((self.runs(), self.looked()), ([], 0))
            await ops.run_flow(self.client, self.settings, str(self.repo), "watcher")
            self.assertEqual((await self.result(WATCHER_ID))["state"], "ok")
            self.assertEqual(self.looked(), 1)

    async def test_a_pass_asked_for_before_it_was_turned_off_does_not_run(self):
        async with self.worker:
            await self.current()
            await self.schedule.unpause(note="on")
            self.go.unlink()
            await self.tick()
            await self.until(lambda: self.looked() == 1, "the first run looks")
            await self.tick()
            await self.schedule.pause(note="off")
            self.go.touch()
            self.assertEqual((await self.result(WATCHER_ID))["state"], "skipped")
            self.assertEqual((len(self.runs()), self.looked(), self.prompts()), (1, 1, []))

    async def test_a_repo_ahead_of_the_build_ends_it_at_once(self):
        async with self.worker:
            await self.current()
            await self.schedule.unpause(note="on")
            self.commit({".factory.toml": (self.repo / ".factory.toml").read_text() + "\n[a_section_this_build_predates]\nk = 1\n"})
            with mock.patch("engine.activities.flows.install.newer_reads", return_value=True):
                await self.schedule.trigger()

                async def closed() -> bool:
                    with contextlib.suppress(Exception):  # not started yet
                        return (await self.client.get_workflow_handle(WATCHER_ID).describe()).close_time is not None
                    return False

                for _ in range(300):
                    if await closed():
                        break
                    await asyncio.sleep(0.1)
                got = await asyncio.wait_for(self.client.get_workflow_handle(WATCHER_ID).result(), timeout=5)
            self.assertEqual(got["state"], "skipped")  # not waiting up to two hours on its old build
            self.assertEqual(self.looked(), 0)

    async def test_the_next_pass_runs_on_the_build_that_is_current_then(self):
        async def build_of_latest() -> str:
            info = (await self.client.get_workflow_handle(WATCHER_ID).describe()).raw_description.workflow_execution_info
            return info.versioning_info.deployment_version.build_id

        async with self.worker:
            await self.current()
            await self.schedule.unpause(note="on")
            self.go.unlink()
            await self.tick()
            await self.until(lambda: self.looked() == 1, "the first run looks")
            old, self.build = self.build, f"test-{uuid.uuid4().hex[:8]}"
            self.assertEqual(await build_of_latest(), old)
            async with make_worker(self.client, self.settings, build=self.build):
                await self.current()
                await self.tick()
                self.go.touch()
                self.assertEqual((await self.result(WATCHER_ID))["state"], "ok")
                self.assertEqual((self.looked(), await build_of_latest()), (2, self.build))

    async def test_turning_it_on_wakes_it_and_a_failed_run_of_it_is_started_again_not_resumed(self):
        async with self.worker:
            await self.current()
            await ops.resume(self.client, self.settings, WATCHER_SCHEDULE, "on")
            await self.until(lambda: self.runs() and self.runs()[-1].ended, "it looks at once")
            self.assertEqual(self.looked(), 1)
            await ops.resume(self.client, self.settings, "schedule/local/demo/flow-after-0", "on")  # a plain flow waits
            self.assertEqual(self.runs("after"), [])
        failed = runlog.start("local/demo", str(self.repo), "watcher", executor="engine")
        runlog.finish(failed.id, "failed", says="it broke")
        with self.assertRaisesRegex(ops.OpError, "runs one at a time and reads the state afresh: start it again instead"):
            ops.resume_preview(self.settings, failed.id)

    async def test_a_tasks_run_says_once_that_it_waits_and_that_it_ended(self):
        ref = FlowRef(repo=str(self.repo), project_id="local/demo", process="ask")

        def heard() -> list[tuple[str, dict[str, str]]]:
            return [(r.event, r.data) for r in self.runs("hears") if r.ended]

        async with self.worker:
            await self.current()
            first = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "ask", "task", "T-1"))
            run_id = first["run_id"]
            self.assertNotIn(runlog.SLOT, runlog.get(run_id).data)  # no code: no slot
            told = {"run": run_id, "task": "T-1", "flow": "ask"}
            await self.until(lambda: len(heard()) == 1, "the listener hears it waits")
            self.assertEqual(heard(), [("run.waiting", {**told, "result": ""})])
            again = FlowStepInput(ref=ref, run_id=run_id, step="approve")
            await as_workflow(runlog.get(run_id).workflow).run(self.acts.flow_wait, again)  # it runs twice
            await self.result(await ops.answer_flow(self.client, self.settings, run_id, "approve", "approved"))
            await self.until(lambda: len(heard()) == 2, "the listener hears it ended")
            self.assertEqual(heard()[1], ("run.ended", {**told, "result": "ok"}))
            await self.acts._freed(ref, run_id, "run.ended")
            # a run on the project says neither: the listener's own runs, and this one
            await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "watcher"))
            await asyncio.sleep(1)
            self.assertEqual(len(self.runs("hears")), 2)

    async def test_news_that_cannot_be_sent_never_stops_the_run(self):
        async with self.worker:
            await self.current()
            with mock.patch.object(flow_acts, "emit", side_effect=RuntimeError("the default branch can't be read")):
                first = await self.result(
                    await ops.run_flow(self.client, self.settings, str(self.repo), "ask", "task", "T-1"))
                self.assertEqual(first["state"], "waiting")
                done = await self.result(
                    await ops.answer_flow(self.client, self.settings, first["run_id"], "approve", "approved"))
            self.assertEqual((done["state"], runlog.get(first["run_id"]).result), ("ok", "ok"))
            self.assertEqual(self.runs("hears"), [])

    async def test_news_that_could_not_be_sent_is_owed_and_sent_at_the_next_pass_never_lost(self):
        """A failed emit is owed, kept in the engine's state: the next news told, or the next event poll, sends it
        first, under its own id (so a send that lands twice starts nothing twice)."""
        sent: list[str] = []
        down = [True]

        async def send(client: Any, settings: Any, inp: EmitInput) -> EmitResult:
            if down:
                raise RuntimeError("the server is restarting")
            sent.append(inp.id)
            return EmitResult()

        run = types.SimpleNamespace(id="r-1")
        failed = EmitInput(event="run.failed", repo=str(self.repo), id="run:r-1:1", data={"run": "r-1"})
        with mock.patch.object(flow_acts, "emit", send):
            await self.acts._tell(None, run, failed)  # never raises: news never fails the run it is about
            self.assertEqual(sent, [])
            down.clear()
            await self.acts._tell(None, run, EmitInput(event="run.succeeded", repo=str(self.repo), id="run:r-2:1"))
            self.assertEqual(sent, ["run:r-1:1", "run:r-2:1"])  # the owed news first, then the new
            down.append(True)
            await self.acts._tell(None, run, failed.model_copy(update={"id": "run:r-3:1"}))
            down.clear()
            await self.acts.send_missed()  # the upkeep pass, always there, sends what is owed
            self.assertEqual(sent[2:], ["run:r-3:1"])
            await self.acts.send_missed()
            self.assertEqual(sent[2:], ["run:r-3:1"])  # sent once: nothing is owed any more

    async def test_a_plain_flow_following_its_own_end_stops_at_the_chains_depth(self):
        self.commit({".factory/processes/echo.json": json.dumps(ECHO)})
        async with self.worker:
            await self.current()
            first = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "ask", "task", "T-2"))
            await self.result(await ops.answer_flow(self.client, self.settings, first["run_id"], "approve", "approved"))
            await self.until(lambda: [r.depth for r in self.runs("echo") if r.ended] == [1, 2, 3], "three echoes")
            await asyncio.sleep(1)
            self.assertEqual(len(self.runs("echo")), 3)


# the triaging agent's stand-in: it counts the times it was asked and writes the triage the test gives it
TRIAGER = """
import re, sys
from pathlib import Path
base, prompt = Path(sys.argv[1]), sys.argv[2]
with (base / "asked.log").open("a") as f:
    f.write(prompt.splitlines()[0] + "\\n")
found = re.search(r"for the person who decides\\) in (.+?); repo", prompt)
if "triage-tasks" in prompt.splitlines()[0]:
    (Path(found.group(1)) / "triage.json").write_text((base / "triage.json").read_text())
print('{"status": "done"}')  # the step's result, on its last line
"""
DELIVER = {"name": "Deliver", "runs_in": ["engine"], "triggers": [{"manual": True, "on": "task"}],
           "steps": [{"id": "work", "block": "repo:work"}]}
THINK = {"name": "Think", "runs_in": ["engine"], "triggers": [{"manual": True, "on": "task"}],
         "steps": [{"id": "plan", "block": "repo:plan"}]}
GIVER = {"name": "Giver", "runs_in": ["engine"], "coalesce": True,
         "triggers": [{"manual": True}, {"event": "task.approved"}, {"schedule": "0 3 1 1 *"}],
         "steps": [{"id": "give", "block": "repo:give"}]}


class Dispatching(EngineCase):
    """A step that hands work over (engine/handover.py), and the factory's own `dispatch` flow to the end, on a project
    with tasks in a stand-in tracker. `deliver` is what the project runs on a feature: a script that needs the code,
    waits for the file `go`, and fails while the file `broken` is there."""

    def make_repo(self) -> Path:
        from tests.test_backlog_engine import make_backlog_repo

        repo = make_backlog_repo(self.base)
        agent = self.base / "triager.py"
        agent.write_text(TRIAGER)
        self.go = self.base / "go"
        self.go.touch()
        work = (f"n=0; until [ -e {self.go} ] || [ $n -ge 600 ]; do sleep 0.1; n=$((n+1)); done; "
                f"test ! -e {self.base}/broken")
        (repo / ".factory.toml").write_text(
            f'\n[verify]\ncommands = ["true"]\n\n[agent]\ncommand = '
            f'{json.dumps([sys.executable, str(agent), str(self.base), "{prompt}"])}\n')
        (repo / ".claude/skills/write-plan").mkdir(parents=True)
        (repo / ".claude/skills/write-plan/SKILL.md").write_text("---\nname: write-plan\ndescription: x\n---\n")
        for name, text in {
                "blocks/work.toml": light(work).replace("checkout = false\n", ""), "blocks/plan.toml": BLOCKS["plan.toml"],
                "blocks/give.toml": light(f"cat {self.base}/starts.json > $FACTORY_RESULT; n=0; until [ -e {self.go} ] || "
                                          "[ $n -ge 600 ]; do sleep 0.1; n=$((n+1)); done") + 'hands_over = ["task.start"]\n',
                "processes/deliver.json": json.dumps(DELIVER), "processes/think.json": json.dumps(THINK),
                "processes/giver.json": json.dumps(GIVER),
                "actions.toml": '[task.start]\nfeature = "deliver"\nquality = "think"\n'}.items():
            (repo / ".factory" / name).write_text(text)
        git("add", "-A", cwd=repo)
        git("commit", "-q", "-m", "flows", cwd=repo)
        git("push", "-q", "origin", "main", cwd=repo)
        return repo

    async def asyncSetUp(self):
        await super().asyncSetUp()
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        (bin_dir / "factory").symlink_to(Path(__file__).resolve().parents[2] / "home" / "bin" / "factory")
        (bin_dir / "gh").write_text(FAKE_GH)
        (bin_dir / "gh").chmod(0o755)
        (self.base / "gh.json").write_text("{}")
        env = mock.patch.dict(os.environ, {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "FACTORY_ENGINE_CONFIG": str(self.toml),
            "FACTORY_TASKS_DB": str(self.base / "tasks.db"), "FAKE_GH_STATE": str(self.base / "gh.json")})
        env.start()
        self.addCleanup(env.stop)
        self.toml.write_text(self.toml.read_text() + "max_parallel = 2\n")  # two run places, whatever its cores
        self.settings = EngineSettings(repos=(str(self.repo),), time_zone="UTC", unattended=True, max_parallel=2)
        self.acts = flow_acts.FlowActivities(self.client, self.settings)

    async def act(self, action: str, subject: str = "", **given: str) -> str:
        made = await actions.act(self.client, self.settings, "local/demo", action, subject, given=given)
        self.assertEqual((await self.result(made.workflow_id))["state"], "ok")
        return made.workflow_id

    async def task(self, title: str, kind: str = "feature") -> str:
        before = {t.key for t in tasks_store.TaskStore().tasks("local/demo")}
        await self.act("task.create", title=title, kind=kind)
        [key] = {t.key for t in tasks_store.TaskStore().tasks("local/demo")} - before
        return key

    def runs(self, process: str) -> list[runlog.Run]:
        return sorted(runlog.runs("local/demo", process), key=lambda r: r.started)

    def item(self, subject: str, action: str = "task.start", flow: str = "", **given: str) -> dict:
        return {"action": action, "subject": subject, "flow": flow, "given": given, "data": {"design_preapproved": "yes"},
                "note": "because <it fits>"}

    async def give(self, source: str, *items: dict, settings: EngineSettings | None = None, held: str = "",
                   allowed: tuple[str, ...] = ("task.start", "task.create")) -> list[str]:
        return await handover.hand_over(self.client, settings or self.settings, "local/demo", source, allowed, items,
                                        depth=1, held=held)

    async def test_each_start_is_the_factorys_own_and_one_refused_leaves_the_others(self):
        self.toml.write_text(self.toml.read_text().replace("max_parallel = 2", "max_parallel = 1"))  # one place
        async with self.worker:
            await self.current()
            first, second, thinks = await self.task("One"), await self.task("Two"), await self.task("Three", "quality")
            self.go.unlink()
            said = await self.give("r.s.1", self.item("", "task.create", title="Made", kind="feature"),
                                   self.item(first), self.item(second), self.item("", "project.doctor"), self.item("T-99"))
            self.assertIn("task.create started in ", said[0])
            self.assertIn(f"{first} started in deliver", said[1])
            self.assertIn(f"{second} started in deliver", said[2])  # it waits for the place the first holds
            self.assertEqual(said[3], "project.doctor not started: this step may not start project.doctor")
            self.assertIn("T-99 not started: ", said[4])
            await self.until(lambda: runlog.get(self.runs("deliver")[1].id).held == "place", "the second waits")
            run, waits = self.runs("deliver")
            self.assertEqual((run.held, waits.subject, waits.steps), ("", second, []))
            self.assertEqual((run.subject, run.who, run.person, run.depth, run.trigger), (first, "factory", False, 1, "manual"))
            self.assertEqual({k: run.data[k] for k in ("handover", "started_because", "design_preapproved", runlog.SLOT)},
                             {"handover": "r.s.1.1", "started_because": "because <it fits>", "design_preapproved": "yes",
                              runlog.SLOT: "yes"})
            [made] = [r for r in runlog.runs("local/demo") if r.data.get("handover") == "r.s.1.0"]
            self.assertEqual((made.data["target"], made.data["title"], runlog.SLOT in made.data), ("project", "Made", False))
            off = dataclasses.replace(self.settings, unattended=False)
            self.assertEqual(await self.give("r.s.2", self.item(thinks), settings=off),
                             [f"{thinks} not started: the spend switch is off"])
            self.assertEqual(await self.give("r.s.3", self.item(second), held="why"), [f"{second} not started: why"])
            # tried again: what started is found, also when the schedule was paused in between
            self.assertEqual(await self.give("r.s.1", self.item("", "task.create", title="Made", kind="feature"),
                                             self.item(first), held="its schedule was paused meanwhile"),
                             ["task.create started", f"{first} started"])
            with mock.patch.object(handover, "_done", return_value=False):  # asked for, and no run of it is recorded
                self.assertEqual(await self.give("r.s.1", self.item("", "task.create", title="Made", kind="feature")),
                                 ["task.create was already handed over: see Runs"])
            self.go.touch()
            await self.until(lambda: all(r.ended for r in self.runs("deliver")), "both deliveries end")
            self.assertEqual([r.subject for r in self.runs("deliver")], [first, second])

    async def test_every_start_takes_a_run_place_and_a_third_waits_for_one_named_by_the_read(self):
        """Two run places on the machine (set above): three starts by a person, as the Desk and the command line make
        them. The third is recorded and waits, saying who holds the places, and goes on once one is given back: told
        by the `place_free` signal, long before its recheck."""
        turned = threading.Event()  # a run the count sends to wait reaches its workflow only once the test says
        self.addCleanup(turned.set)
        take = runlog.take

        def held_back(run_id: str, slots: runlog.Slots) -> runlog.Place:
            place = take(run_id, slots)
            if not place.go:
                turned.wait()
            return place

        self.enterContext(mock.patch.object(runlog, "take", held_back))
        async with self.worker:
            await self.current()
            keys = [await self.task(title) for title in ("One", "Two", "Three")]
            self.go.unlink()
            for key in keys:
                await actions.act(self.client, self.settings, "local/demo", "task.start", key)
            await self.until(lambda: len(self.runs("deliver")) == 3 and self.runs("deliver")[2].held == "place"
                             and all(r.open_step for r in self.runs("deliver")[:2]), "two work and the third waits")
            one, two, three = self.runs("deliver")
            self.assertEqual(three.steps, [])
            held = (f"this machine's 2 held by deliver on task {keys[0]} ({one.id}); "
                    f"deliver on task {keys[1]} ({two.id})")
            status = self.client.get_workflow_handle(three.workflow).query
            # the run log says it waits as the count is made; its workflow says so once the count reaches it
            self.assertNotIn(held, (await status("status"))["state"])
            turned.set()

            async def named() -> bool:
                return held in (await status("status"))["state"]

            await self.until(named, "the third's workflow names who holds the places")
            places = ops.places(self.settings)
            [demo] = [x for x in places.projects if x.project == "local/demo"]
            self.assertEqual((demo.limit, [h.run for h in demo.holders], [w.run for w in demo.waiting], places.used),
                             (None, [one.id, two.id], [three.id], 2))  # no count of its own: the machine's
            self.go.touch()
            await self.until(lambda: all(r.ended for r in self.runs("deliver")), "all three end")
            one, two, three = self.runs("deliver")
            self.assertEqual([r.result for r in (one, two, three)], ["ok", "ok", "ok"])
            self.assertGreaterEqual(three.steps[0].begun, min(one.ended or "", two.ended or ""))  # after a place came free

    async def test_a_step_hands_over_and_says_so_unless_its_schedule_was_paused_or_the_chain_is_at_its_end(self):
        await schedules.reconcile(self.client, self.settings)
        schedule = self.client.get_schedule_handle("schedule/local/demo/flow-giver-0")
        ref = FlowRef(repo=str(self.repo), project_id="local/demo", process="giver")
        async with self.worker:
            await self.current()
            first, second = await self.task("One"), await self.task("Two")
            (self.base / "starts.json").write_text(json.dumps({"starts": [self.item(first), self.item("T-99")]}))
            await ops.run_flow(self.client, self.settings, str(self.repo), "giver")
            self.assertEqual((await self.result("flow/local/demo/giver/one"))["state"], "ok")
            [run] = self.runs("giver")
            [note] = [o["note"] for o in runlog.outputs(run.id)]
            self.assertIn(f"{first} started in deliver", note)
            self.assertIn("T-99 not started: ", note)
            [delivery] = self.runs("deliver")
            self.assertEqual((delivery.subject, delivery.depth, delivery.data["handover"]),
                             (first, run.depth + 1, f"{run.id}.give.1.0"))
            await self.until(lambda: runlog.get(delivery.id).ended, "the delivery ends")
            # the activity runs again: what it recorded is handed over again, and starts nothing twice
            again = await self.acts.flow_exec(FlowStepInput(ref=ref, run_id=run.id, step="give", attempt=1))
            self.assertIn(f"{first} started", again.message)
            self.assertEqual(len(self.runs("deliver")), 1)
            # a run nobody started by hand, and its schedule paused while it works
            await schedule.unpause(note="on")
            self.go.unlink()
            (self.base / "starts.json").write_text(json.dumps({"starts": [self.item(second)]}))
            await self.act("task.approve", second)
            await self.until(lambda: len(self.runs("giver")) == 2 and self.runs("giver")[1].open_step, "the giver works")
            await schedule.pause(note="off")
            self.go.touch()
            await self.until(lambda: self.runs("giver")[1].ended, "the giver ends")
            [note] = [o["note"] for o in runlog.outputs(self.runs("giver")[1].id)]
            self.assertEqual(note, f"{second} not started: its schedule was paused meanwhile")
            deep = runlog.start("local/demo", "", "giver", depth=3)
            self.assertEqual(await self.acts._held_back(ref, deep),
                             "the chain of flows starting each other stopped at depth 3")
            self.assertEqual(len(self.runs("deliver")), 1)

    # ---- the factory's dispatch flow ----------------------------------------------------------------------------

    def asked(self) -> list[str]:
        log = self.base / "asked.log"
        return log.read_text().splitlines() if log.exists() else []

    def triage(self, *keys: str) -> None:
        (self.base / "triage.json").write_text(json.dumps({"starts": [
            {"task": f"#{k}", "flow": "deliver", "level": "simple", "flags": [], "why": "one file"} for k in keys]}))

    async def turn_on(self) -> None:
        """By the schedule's own handle: `ops.resume` would wake it, and here an event must."""
        await schedules.reconcile(self.client, self.settings)
        [sid] = await ops.flow_schedule_ids(self.client, str(self.repo), "dispatch")
        self.schedule = self.client.get_schedule_handle(sid)
        state = (await self.schedule.describe()).schedule.state
        self.assertEqual((state.paused, state.note), (True, schedules.NEW_FLOW_NOTE))  # off until a person turns it on
        await self.schedule.unpause(note="on")
        self.assertEqual(self.runs("dispatch"), [])

    async def ended(self, process: str, n: int) -> None:
        """Until `n` runs of `process` have ended and no run is open: what a test of a chain of runs waits for, looked
        at after each activity's end (worker_fixture.Ends), never after a quiet time, which a slow machine outlasts."""
        await self.ends.until(lambda: len([r for r in self.runs(process) if r.ended]) == n and not runlog.open_runs(),
                              f"{n} {process} runs to end, and no run open", self.settings.heartbeat_timeout_seconds)

    async def test_a_dispatch_run_with_nothing_approved_costs_no_agent_and_no_worktree(self):
        async with self.worker:
            await self.current()
            wid = await ops.run_flow(self.client, self.settings, str(self.repo), "dispatch")
            got = await self.result(wid)
            self.assertEqual(got["state"], "ok")
            run = runlog.get(got["run_id"])
            self.assertEqual([(s.step, s.result, s.cause) for s in run.steps], [("look", "ok", "idle")])
            self.assertFalse(Path(run.root).exists())
            history = await self.client.get_workflow_handle(wid).fetch_history()
            ran = {e.activity_task_scheduled_event_attributes.activity_type.name for e in history.events} - {""}
            self.assertEqual(ran & {"prepare_worktree", "run_agent_session"}, set())
            self.assertEqual(self.asked(), [])

    async def test_an_approval_starts_the_top_task_and_its_end_the_next(self):
        self.toml.write_text(self.toml.read_text().replace("max_parallel = 2", "max_parallel = 1"))  # one place
        async with self.worker:
            await self.current()
            top, after = await self.task("Top"), await self.task("After")
            self.triage(top, after)
            await self.act("task.approve", after)  # off: nothing starts and nothing is recorded
            await self.turn_on()
            await self.act("task.approve", top)
            await self.ended("deliver", 2)
            first = self.runs("dispatch")[0]
            self.assertEqual((first.trigger, first.event), ("event", "task.approved"))
            one, two = self.runs("deliver")
            self.assertEqual([(r.subject, r.who, r.person, r.result) for r in (one, two)],
                             [(top, "factory", False, "ok"), (after, "factory", False, "ok")])
            self.assertLessEqual(one.ended, two.started)  # one slot: the first gave its place back
            self.assertEqual((one.data["design_preapproved"], one.data["started_because"]),
                             ("yes", "dispatch judged it simple: one file"))
            approvals = self.runs("task-apply")
            self.assertFalse([r for r in approvals if runlog.SLOT in r.data])  # an approval's own run takes no slot
            self.assertEqual(len(self.asked()), 2)
            for a, b in zip(self.runs("dispatch"), self.runs("dispatch")[1:]):
                self.assertLessEqual(a.ended, b.started)

    async def test_a_malformed_triage_goes_back_once_then_asks_the_person(self):
        async with self.worker:
            await self.current()
            key = await self.task("Top")
            (self.base / "triage.json").write_text("{}")
            await self.turn_on()
            await self.act("task.approve", key)
            stopped: list[str] = []
            since = 0
            for _ in range(900):  # each run that waits for a person is told stop, until no run is open and none follows
                for run_id in sorted(set(ops.waiting_ids(self.settings)) - set(stopped)):
                    run = runlog.get(run_id)
                    self.assertEqual([(s.step, s.result) for s in run.steps], [
                        ("look", "ok"), ("triage", "ok"), ("start", "failed"), ("triage", "ok"), ("start", None)])
                    [item] = [i for i in ops.inbox(self.settings) if i["run"] == run_id]
                    self.assertEqual((item["step"], item["outcomes"]), ("start", ["continue", "stop"]))
                    self.assertIn("`start` failed the same way again", item["question"])
                    await self.result(await ops.answer_flow(self.client, self.settings, run_id, "start", "stop"))
                    stopped.append(run_id)
                since = 0 if runlog.open_runs() else since + 1
                if since >= 20:
                    break
                await asyncio.sleep(0.1)
            else:
                self.fail("runs kept coming")
            self.assertIn(len(stopped), (1, 2))  # the approval, and the end of the run that made it
            self.assertEqual({runlog.get(r).result for r in stopped}, {"stopped"})
            self.assertEqual(self.runs("deliver"), [])

    async def test_a_task_that_fails_the_same_way_is_tried_twice_then_left_alone(self):
        (self.base / "broken").touch()
        async with self.worker:
            await self.current()
            key = await self.task("Top")
            self.triage(key)
            await self.turn_on()
            await self.act("task.approve", key)
            await self.ended("deliver", 2)
            self.assertEqual([r.result for r in self.runs("deliver")], ["failed", "failed"])
            # nothing triaged again: a look that found nothing to start recorded no run (sdlc.trigger_read)
            self.assertTrue(all("triage" in [s.step for s in r.steps] for r in self.runs("dispatch")))
            held = backlog.dispatch_queue(self.settings, "local/demo").held  # what the Backlog shows, read now
            self.assertEqual([(h.key, h.why) for h in held], [
                (key, "its last run failed the way an earlier one in a row did: start it by hand")])
            self.assertEqual(len(self.asked()), 2)



SOLO = {"name": "Solo", "runs_in": ["session"], "triggers": [{"manual": True}],
        "steps": [{"id": "approve", "block": "factory:approve"}]}
NIGHTLY = {"name": "Nightly", "triggers": [{"schedule": "0 6 * * 2"}],  # no runs_in: the project's default
           "steps": [{"id": "note", "block": "factory:verify"}]}


def as_workflow(workflow_id: str) -> ActivityEnvironment:
    """Where an activity runs as one of the workflow `workflow_id`'s, outside a worker: it moves a run only while the
    run is that workflow's (flow.advance, flow.wait_for_person)."""
    env = ActivityEnvironment()
    env.info = dataclasses.replace(env.info, workflow_id=workflow_id)
    return env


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
        acts = flow_acts.FlowActivities(None, self.settings)  # type: ignore[arg-type]
        at = FlowStepInput(ref=self.ref(), run_id=run_id, step="approve")
        done = asyncio.run(as_workflow("").run(acts.flow_wait, at))
        return done.message

    def test_a_worktree_is_asked_for_until_a_step_began_on_it(self):
        """`.git` alone proves nothing: a setup that failed leaves it behind, and a failed run resumed needs it made again."""
        run = self.started("engine", "T-1")
        acts = flow_acts.FlowActivities(None, self.settings)  # type: ignore[arg-type]
        folder = Path(flow_acts.flow_paths(self.settings, self.ref(), run.id).worktree)

        def asked() -> tuple[str, bool]:
            got = asyncio.run(as_workflow("").run(acts.flow_next, FlowStepInput(ref=self.ref(), run_id=run.id)))
            return got.step, got.checkout

        self.assertEqual(asked(), ("plan", True))
        (folder / ".git").mkdir(parents=True)
        self.assertEqual(asked(), ("plan", True))  # left by a setup that failed, or stopped half way
        runlog.begin(run.id, "plan")
        runlog.end(run.id, "failed", cause=runlog.CHANGE)
        runlog.finish(run.id, "failed", says="it broke")
        runlog.reopen(run.id)
        runlog.begin(run.id, "plan")
        runlog.end(run.id, "ok")
        self.assertEqual(asked(), ("approve", False))  # a decision needs no code
        runlog.begin(run.id, "approve")
        runlog.end(run.id, "approved")
        self.assertEqual(asked(), ("build", False))  # a step began on it, and it is there
        (folder / ".git").rmdir()
        self.assertEqual(asked(), ("build", True))

    def test_every_engine_starter_refuses_a_session_only_flow_in_the_same_words(self):
        said = ("flow `solo` doesn't run in the engine (runs_in: session); start it with "
                "factory sdlc run start solo (a Claude session: /factory:run solo)")
        got = self.in_workflow("", flow_acts.FlowActivities(None, self.settings).flow_start,  # type: ignore[arg-type]
                               FlowInput(ref=self.ref("solo"), who="cli", person=True))
        self.assertEqual((got.ok, got.reason), (False, said))
        self.assertEqual(actions.plan(self.settings, "local/demo", "project.doctor", flow="solo").refused, said)
        with self.assertRaises(ops.OpError) as refused:
            asyncio.run(ops.run_flow(None, self.settings, str(self.repo), "solo"))  # type: ignore[arg-type]
        self.assertEqual(str(refused.exception), said)
        self.assertEqual(runlog.open_runs(), [])

    def test_a_schedule_is_wanted_only_where_the_flow_runs_in_the_engine(self):
        nightly, after = self.ref("nightly").schedule_id(0), self.ref("after").schedule_id(0)
        self.assertLessEqual({nightly, after}, set(schedules.desired(self.settings).schedules))  # default ["engine"]
        toml = (self.repo / ".factory.toml").read_text()
        self.commit({".factory.toml": toml + '\n[sdlc]\nruns_in = ["session"]\n'})
        wanted = set(schedules.desired(self.settings).schedules)
        self.assertNotIn(nightly, wanted)  # a defaulted flow now runs in sessions only
        self.assertIn(after, wanted)  # a flow that says engine still does

    @staticmethod
    def in_workflow(workflow_id: str, act: Any, inp: Any) -> Any:
        return asyncio.run(as_workflow(workflow_id).run(act, inp))

    def test_a_start_the_engine_s_build_cannot_read_waits_once_per_work_and_forgets_its_wait_once_it_starts(self):
        """A start the build is too old for records its wait before it waits (engine/behind.py), so the deploy that
        makes a new build current tells it; a second start of the same work joins that waiter, and does not wait
        beside it; the waiter that starts on the new build is no longer one."""
        class Open:  # the server says every waiter it is asked about is still running
            def get_workflow_handle(self, workflow_id: str) -> Any:
                async def describe() -> Any:
                    return types.SimpleNamespace(status=WorkflowExecutionStatus.RUNNING)
                return types.SimpleNamespace(describe=describe)

        acts = flow_acts.FlowActivities(Open(), self.settings)  # type: ignore[arg-type]
        start = FlowInput(ref=self.ref(), target="task", subject="T-1", who="cli", person=True)
        with mock.patch.object(flow_acts, "merged", side_effect=RuntimeError("a key this build predates")), \
                mock.patch.object(flow_acts.install, "newer_reads", return_value=True):
            first = self.in_workflow("w1", acts.flow_start, start)
            second = self.in_workflow("w2", acts.flow_start, start)
            other = self.in_workflow("w3", acts.flow_start, start.model_copy(update={"subject": "T-2"}))
        self.assertEqual((first.behind, second.behind, second.ok, other.behind), (True, False, False, True))
        self.assertIn("w1", second.reason)
        self.assertEqual(sorted(behind.waiters(self.settings)), ["w1", "w3"])
        self.assertTrue(self.in_workflow("w1", acts.flow_start, start).ok)  # on the new build, it reads the repo
        self.assertEqual(behind.waiters(self.settings), ["w3"])

    def test_a_workflow_still_cleaning_up_after_its_run_leaves_the_run_a_resume_took_over_be(self):
        """The run ended, and a resume took it over while the workflow that ran it was still cleaning up: that one's
        report, worktree removal, close and failure change nothing; the worktree, the pin and the open run are the
        resume's."""
        with flow_acts.merged(self.ref()) as project:
            run = factory_starts.begin(project, "demo", "engine", target="task", subject="T-1", root=str(self.repo),
                                       who="cli", workflow="first")
        runlog.begin(run.id, "plan")
        runlog.end(run.id, "failed", cause=runlog.CHANGE)
        runlog.finish(run.id, "failed", says="it broke")
        paths = flow_acts.flow_paths(self.settings, self.ref(), run.id)
        kept = Path(paths.worktree) / "work.txt"
        kept.parent.mkdir(parents=True)
        kept.write_text("the resumed run's")
        acts = flow_acts.FlowActivities(None, self.settings)  # type: ignore[arg-type]
        at = FlowStepInput(ref=self.ref(), run_id=run.id)
        self.assertTrue(self.in_workflow("resume", acts.flow_resume, at).ok)
        step = StepInput(repo=str(self.repo), paths=paths, run_id=run.id)
        for act, inp in ((repo_acts.deliver_report, step), (repo_acts.remove_worktree, step), (acts.flow_close, at),
                         (acts.flow_close, at.model_copy(update={"problem": "late"}))):
            self.assertEqual(self.in_workflow("first", act, inp).message, "the run goes on in resume", act)
        now = runlog.get(run.id)
        self.assertEqual((bool(now.ended), now.workflow, kept.read_text()), (False, "resume", "the resumed run's"))
        pins = subprocess.run(["git", "for-each-ref", "--format=%(refname)", "refs/factory/flows"], cwd=self.repo,
                              capture_output=True, text=True, check=True).stdout.split()
        self.assertIn(f"refs/factory/flows/{run.id}", pins)

    def test_an_answer_that_failed_took_nothing_over_and_its_failure_leaves_the_run_waiting(self):
        with flow_acts.merged(self.ref()) as project:
            run = factory_starts.begin(project, "demo", "engine", target="task", subject="T-1", root=str(self.repo),
                                       who="cli", workflow="first")
        runlog.begin(run.id, "plan")
        runlog.end(run.id, "ok")
        acts = flow_acts.FlowActivities(None, self.settings)  # type: ignore[arg-type]
        at = FlowStepInput(ref=self.ref(), run_id=run.id, step="approve")
        self.assertTrue(self.in_workflow("first", acts.flow_wait, at).ok)
        with mock.patch.object(factory_flow, "_advance", side_effect=factory_flow.FlowError("the flow cannot be read")):
            with self.assertRaisesRegex(Exception, "cannot be read"):
                self.in_workflow("answer", acts.flow_answer, at.model_copy(update={
                    "outcome": "approved", "who": "cli", "person": True}))
        failed = self.in_workflow("answer", acts.flow_close, at.model_copy(update={"problem": "cannot be read"}))
        self.assertEqual(failed.message, "the run goes on in first")
        now = runlog.get(run.id)
        self.assertEqual((now.workflow, bool(now.ended), now.open_step.step), ("first", False, "approve"))  # it waits

    def test_a_workflow_an_answer_took_the_run_from_moves_nothing_more(self):
        """The order the engine can't choose: the run's question answered, in a workflow of its own, before the one
        that drove it read on or waited. That one's wait and its next read find the run gone on and change nothing."""
        with flow_acts.merged(self.ref()) as project:
            run = factory_starts.begin(project, "demo", "engine", target="task", subject="T-1", root=str(self.repo),
                                       who="cli", workflow="first")
        runlog.begin(run.id, "plan")
        runlog.end(run.id, "ok")
        acts = flow_acts.FlowActivities(None, self.settings)  # type: ignore[arg-type]
        at = FlowStepInput(ref=self.ref(), run_id=run.id, step="approve")
        in_workflow = self.in_workflow

        self.assertTrue(in_workflow("first", acts.flow_wait, at).ok)
        self.assertTrue(in_workflow("answer", acts.flow_answer, at.model_copy(update={
            "outcome": "approved", "who": "cli", "person": True})).ok)
        before = steps_table()
        waited = in_workflow("first", acts.flow_wait, at)
        self.assertEqual((waited.ok, steps_table()), (False, before))
        self.assertIn("answer", waited.message)
        moved = in_workflow("first", acts.flow_next, FlowStepInput(ref=self.ref(), run_id=run.id))
        self.assertEqual((moved.state, moved.workflow), ("moved", "answer"))
        self.assertEqual(in_workflow("answer", acts.flow_next, FlowStepInput(ref=self.ref(), run_id=run.id)).step,
                         "build")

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

    def test_an_overdue_session_asks_the_person_without_waiting_on_them_and_keep_waiting_starts_nothing(self):
        """Its session works on while the person is asked: the inbox lists the question (stop, or keep waiting), no
        reader takes the run for one that waits on them, every face says what it was last heard doing; keep waiting
        takes the question away and starts no workflow."""
        with flow_acts.merged(self.ref()) as project:
            run = factory_starts.begin(project, "demo", "engine", target="task", subject="T-1", root=str(self.repo),
                                       who="cli", workflow="first")
        runlog.begin(run.id, "plan")
        agentsession.ask(run.id, "plan", "Nothing heard from its session. Stop the run, or keep waiting?",
                         agentsession.OVERDUE)
        item = next(i for i in ops.inbox(self.settings) if i["run"] == run.id)
        self.assertEqual((item["working"], item["outcomes"]), (True, ["continue", "stop"]))
        self.assertNotIn(run.id, ops.waiting_ids(self.settings))
        heard = ops.Heard("plan", "a Bash call in flight: make all", runlog.now(), 120, overdue=True)  # ops.run_heard's
        line = run_line(runlog.get(run.id), ops.waits(self.settings), heard)
        self.assertIn("Running", line)
        self.assertIn("ago: a Bash call in flight: make all (overdue: asked whether to stop it)", line)
        no_engine: Any = None  # keep waiting starts no workflow: the engine is never called
        asyncio.run(ops.answer_flow(no_engine, self.settings, run.id, "plan", "continue"))
        self.assertEqual(agentsession.asked(run.id, "plan"), "")
        now = runlog.get(run.id)
        self.assertEqual((bool(now.ended), now.open_step.step), (False, "plan"))  # its session goes on

    def test_every_reader_agrees_in_every_state_of_either_executor(self):
        runs = {"engine": self.started("engine", "T-1"), "session": self.started("session", "T-2")}

        def readers() -> dict[str, tuple[bool, bool, bool, bool]]:
            listed = {i["run"] for i in brief.waiting()}
            ids = ops.waiting_ids(self.settings)
            marks = {r.id: r.waits_for_you for r in ops.open_flow_runs(self.settings, "local/demo")}
            before = steps_table()
            lines = {r.id: run_line(runlog.get(r.id), ops.waits(self.settings)) for r in runs.values()}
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
