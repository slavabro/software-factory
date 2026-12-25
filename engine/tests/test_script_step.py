"""A script step in the engine (activities/flows.py flow_exec): its command runs until it ends, with no time the engine
sets; the activity shows it is alive by heartbeats while the command runs, and a cancel (the run stopped, the worker
shutting down) takes the command's whole process group. A command a dead worker left is stopped before the step runs
again, and a light run's folder is left as it was. No Temporal server: the SDK's activity environment."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import time
from unittest import mock
from pathlib import Path

from temporalio.testing import ActivityEnvironment

from engine import process
from factory_runtime.temporal import liveness
from engine.activities import flows as flow_acts
from engine.factory import outputs, runlog
from engine.models import FlowRef, FlowStepInput
from tests.test_actions import PROJECT, Base, Engine
from tests.test_production_flows import add_flow


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


async def until(check, what: str) -> None:
    """Wait for `check()`, the state the test is about, up to the one deadline a test run has."""
    deadline = time.monotonic() + 20
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError(f"still not {what}")
        await asyncio.sleep(0.05)


class ScriptStepTest(Base):
    def setUp(self):
        super().setUp()
        self.settings_ = self.settings()
        self.repo = Path(self.settings_.repos[0])
        self.tmp = Path(tempfile.mkdtemp())
        self.child = self.tmp / "child"
        (self.repo / ".factory" / "blocks").mkdir(parents=True, exist_ok=True)
        (self.repo / ".factory" / "blocks" / "hang.toml").write_text(
            'kind = "script"\nname = "Hang"\ndoes = "Starts a child and waits for it."\n'
            f'run = ["sleep 60 & echo $! > {self.child}; wait"]\nruns_in = ["session", "engine"]\n')
        add_flow(self.repo, "hang", {"name": "Hang", "runs_in": ["engine"], "triggers": [{"manual": True}],
                                     "steps": [{"id": "go", "block": "repo:hang"}]})
        self.acts = flow_acts.FlowActivities(Engine(), self.settings_)  # type: ignore[arg-type]
        self.worktree = self.tmp / "worktree"
        self.worktree.mkdir()

    def started(self) -> FlowStepInput:
        run = runlog.start(PROJECT, str(self.worktree), "hang", executor="engine")
        ref = FlowRef(repo=str(self.repo), project_id=PROJECT, process="hang")
        return FlowStepInput(ref=ref, run_id=run.id, step="go", attempt=1)

    def test_a_running_command_says_what_it_does_and_a_cancel_takes_its_whole_group(self):
        """While its commands run, the step says so, the word its worker's beats carry (factory_runtime/temporal/liveness.py, which beats
        for every activity), and a cancel takes the command's whole group."""
        async def go() -> list[object]:
            env, says = ActivityEnvironment(), []
            inp = self.started()
            with mock.patch.object(liveness, "says", says.append):
                task = asyncio.create_task(env.run(self.acts.flow_exec, inp))
                await until(lambda: self.child.exists() and self.child.read_text().strip(), "started: the command's child")
                await until(lambda: says and says[-1]()["what"] == f"running {inp.step}'s commands",
                            "what it does, said while the command runs")
            env.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001 — a cancelled activity raises; what matters is what it left
                pass
            return says

        asyncio.run(go())
        self.assertEqual(list(self.worktree.iterdir()), [])  # nothing of the engine's in the run's folder
        child = int(self.child.read_text())
        asyncio.run(until(lambda: not alive(child), "gone: the command's child, after the cancel"))

    def test_a_command_a_dead_worker_left_is_stopped_before_the_step_runs_again(self):
        # the stray is an orphan in its own group, as a dead worker leaves it: not this test's child, so it is reaped by
        # whoever adopts it once it is killed, and not left a zombie only this test could reap
        spawn = "import subprocess; print(subprocess.Popen(['sleep', '60'], start_new_session=True).pid)"
        stray = int(subprocess.run([sys.executable, "-c", spawn], capture_output=True, text=True, check=True).stdout)
        self.addCleanup(lambda: alive(stray) and process.kill_group(stray, 0))
        inp = self.started()
        process.write_pidfile(outputs.root() / inp.run_id, stray)  # as an attempt on a worker that died left it
        self.child.write_text("")

        async def go() -> None:
            env = ActivityEnvironment()
            task = asyncio.create_task(env.run(self.acts.flow_exec, inp))
            await until(lambda: self.child.read_text().strip(), "started: the step's own command")
            await until(lambda: not alive(stray), "gone: the command the dead worker left")
            env.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001
                pass

        asyncio.run(go())
