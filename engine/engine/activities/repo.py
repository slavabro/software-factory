"""Repo-side steps of a run, built on the factory's runner (sfactory/runner.py): prepare the worktree, deliver the
report, clean up. Each is safe to repeat, and none blocks the worker's event loop."""

from __future__ import annotations

import asyncio
import contextlib
import json
import subprocess
import sys
from pathlib import Path
from collections.abc import AsyncIterator
from typing import Any

from temporalio import activity
from temporalio.exceptions import ApplicationError

from engine import process, steps
from factory_runtime.temporal import liveness
from factory_runtime.temporal.liveness import heard
from engine.factory import config, runner
from engine.factory import flow as factory_flow
from engine.models import RunPaths, StepInput, StepResult

NOT_OPTED_IN = steps.NOT_OPTED_IN



@contextlib.asynccontextmanager
async def gone_on(run_id: str) -> AsyncIterator[str]:
    """Where an activity changes the run `run_id` only while its workflow is the run's (flow.driving): the run's lock is
    taken on a thread and held for the block, so a take-over (an answer, a resume) waits for it. Yields "" while the
    run is this workflow's, else the workflow it went on in, and the block then changes nothing. "" run_id: no run."""
    stack = contextlib.ExitStack()
    other = ""
    if run_id:
        try:
            await asyncio.to_thread(stack.enter_context, factory_flow.driving(run_id, activity.info().workflow_id))
        except factory_flow.Moved as e:
            other = e.workflow
    with stack:
        yield other


def run_env(cfg: Any, paths: RunPaths, run_name: str) -> dict[str, str]:
    return steps.run_env(cfg, paths, run_name)


def _repo_config(repo: str, run: str) -> Any:
    root = Path(repo)
    if not (root / ".git").exists():
        raise ApplicationError(f"{repo} is not a git checkout", type="RepoMissing", non_retryable=True)
    try:
        return config.load_committed(root, run)  # what is merged, never a stale checkout (D-14), as the run started
    except config.ConfigError as e:
        raise ApplicationError(str(e), type="ConfigInvalid", non_retryable=True) from None


@activity.defn(name="prepare_worktree")
async def prepare_worktree(inp: StepInput) -> StepResult:
    """The worktree and the repo's setup, in a child process (killed as a group on cancel). A result a rerun can't
    change (not opted in, invalid config) comes back as ok=False; anything else that failed raises: Temporal tries it
    once, and the run fails as the world's, for the flow's rule (once for each cause) to decide."""
    await asyncio.to_thread(process.kill_stale, Path(inp.paths.worktree))  # an agent a dead worker left in it
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "engine.steps", "prepare",
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
    )
    liveness.says(lambda: heard("making the worktree and running the repo's setup", Path(inp.paths.log)))
    task = asyncio.ensure_future(proc.communicate(inp.model_dump_json().encode()))
    try:
        out, err = await task  # until it ends: its worker beats for it meanwhile (factory_runtime/temporal/liveness.py)
    except asyncio.CancelledError:
        await asyncio.to_thread(process.kill_group, proc.pid)
        task.cancel()
        raise
    if proc.returncode:
        raise ApplicationError(f"prepare crashed: {err.decode()[-1000:]}", type="PrepareCrashed")
    result = json.loads(out.decode().strip().splitlines()[-1])
    code, message = int(result["code"]), str(result["message"])
    if code == 0:
        return StepResult(ok=True)
    if code in steps.FINAL:
        return StepResult(ok=False, message=message, permanent=True)
    raise ApplicationError(message, type="PrepareFailed")  # the world's (a network, a flaky setup)


@activity.defn(name="deliver_report")
async def deliver_report(inp: StepInput) -> StepResult:
    """The agent's digest (its report file, else its last message), sent with the repo's `[report] with`, which runs
    until it ends in its own process group: its worker beats for it meanwhile, saying so with its log's age
    (factory_runtime/temporal/liveness.py), and a stop takes the group. Not once another workflow took the run over (`gone_on`): that
    one sends it at its end."""
    log, report, worktree = Path(inp.paths.log), Path(inp.paths.report), Path(inp.paths.worktree)

    def collect() -> tuple[str | None, dict[str, str], Path]:
        cfg = _repo_config(inp.repo, worktree.name)
        runner.collect_report(worktree, log, report)
        if not report.is_file() or not report.stat().st_size:
            return None, {}, cfg.root
        env = run_env(cfg, inp.paths, log.stem)
        return runner.report_command(cfg, report, worktree, env), env, cfg.root

    async with gone_on(inp.run_id) as other:
        if other:
            return StepResult(ok=True, message=f"the run goes on in {other}")
        cmd, env, root = await asyncio.to_thread(collect)
        if not report.is_file():
            return StepResult(ok=True, message="the run wrote no report")
        if cmd:
            liveness.says(lambda: heard("sending the run's report", log))
            with open(log, "a") as out:
                out.write(f"\n$ {cmd}\n")
                out.flush()
                proc = await asyncio.create_subprocess_shell(cmd, cwd=root, env=env, stdout=out,
                                                             stderr=subprocess.STDOUT, start_new_session=True)
            try:
                await proc.wait()
            except asyncio.CancelledError:
                await asyncio.to_thread(process.kill_group, proc.pid)
                raise
        return StepResult(ok=True, message=f"report {report}")


@activity.defn(name="remove_worktree")
async def remove_worktree(inp: StepInput) -> StepResult:
    """Stop any agent still in the worktree, then remove it and its local branches unless a commit would be lost; a
    missing worktree is success. Not once another workflow took the run over (`gone_on`): the worktree is that one's."""

    def go() -> StepResult:
        cfg = _repo_config(inp.repo, Path(inp.paths.worktree).name)
        stale = process.kill_stale(Path(inp.paths.worktree))
        Path(inp.paths.log).parent.mkdir(parents=True, exist_ok=True)
        with open(inp.paths.log, "a") as log:
            if stale:
                log.write(f"\nfactory engine: stopped an agent still running in the worktree (pid {stale})\n")
            return StepResult(ok=True, message=runner.cleanup(cfg, Path(inp.paths.worktree), inp.paths.branch, log))

    async with gone_on(inp.run_id) as other:
        return StepResult(ok=True, message=f"the run goes on in {other}") if other else await asyncio.to_thread(go)
