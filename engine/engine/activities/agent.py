"""The agent session: a supervised process, not model calls inside workflow code (docs/designs/engine.md, section 3).

- One session per worktree: an exclusive lock, held for the whole session. A stale agent a dead worker left behind
  (the pidfile names it, with its start time) is stopped before the new one starts.
- Its own process group, killed as a group on cancel; the activity ends only once the group is gone (the workflow
  waits: WAIT_CANCELLATION_COMPLETED).
- Temporal's timeouts are server wall-clock timers; the worker keeps the machine awake meanwhile (engine/awake.py).
- A heartbeat every 30 s with progress, which is also how a cancel arrives. If the machine slept anyway (lid closed
  on battery), a marker next to the run's log says so, and the run is recorded as interrupted, not failed. Why the
  machine may sleep anyway (on battery) is said in the run's log once, and again only when it changes (`power_note`).
- The flow's budget is checked in that same loop, on a monotonic clock (a sleep does not spend it): past it the agent is
  stopped and the step fails `AgentOverBudget`, which is not retried. An agent that exits failed (`AgentFailed`) or
  is stopped by a signal (`AgentInterrupted`) is the world's failure, not the change's: Temporal tries it again after a
  pause (workflows/flow.py `agent_options`), in the step's own session. Whatever the way out (done, budget, cancel,
  signal) what the agent printed is settled into the run's digest first, so a stopped step keeps what it was doing.
- A flow step's session is kept by its ID (sfactory/agentsession.py) before the process starts when the factory names
  it, else as soon as the client's output reports it, so a worker that dies loses nothing. A check sent back resumes
  the step's own session by that ID; a revision the newest of its own and the step it revises. A resume that exits
  failed having changed nothing runs once more, fresh, in the same budget: no client's error text is read.
- A flow step's agent returns its result through the client's structured output (agentresult.SCHEMA): done, or blocked
  with a question, which the workflow takes to the person. None is the contract's failure (runlog.CONTRACT), with the
  prompt that asks the same session once more (agentresult.ASK_AGAIN): the workflow asks it, once. So is a review gate's
  done whose block has no report from a lens it chose (sfactory/flow.py `gate_contract`), asked again with `gate_again`.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from temporalio import activity
from temporalio.exceptions import ApplicationError

from engine import process
from engine.activities.repo import _repo_config, run_env
from engine.factory import agentresult, agentsession, config, designscope, flow, outputs, rulesguard, runlog, runner
from engine.models import StepInput, StepResult

HEARTBEAT_EVERY = 30.0
CLOCK = time.monotonic  # the budget's clock; a test stands in its own, so no test sleeps
LOCK_WAIT = 120.0  # a previous attempt still unwinding on this machine
SLEPT_SUFFIX = ".slept"
POWER_SUFFIX = ".power"  # next to the run's log: why the machine may sleep anyway, as last said there ("" the hold holds)
HELD_AGAIN = "the machine is held awake again: what let it sleep anyway has gone"


def slept_marker(log: str) -> Path:
    """Next to the run's log: {"slept": seconds, "awake": seconds, "step": its id, "wall": the watch's last wall-clock
    reading} of the latest attempt that noticed a sleep (the Desk's run page says it)."""
    return Path(log + SLEPT_SUFFIX)


def power_note(log: str, caveat: str) -> str:
    """What the run's log says of the power as a step starts: why the machine may sleep anyway (on battery, a Mac) the
    first time, and again only when it changes; that the hold holds again once it no longer does; else nothing."""
    marker = Path(log + POWER_SUFFIX)
    try:
        was: str | None = marker.read_text()
    except OSError:
        was = None  # nothing said yet in this run
    if caveat == (was or ""):
        if was is None:
            marker.write_text(caveat)
        return ""
    marker.write_text(caveat)
    return f"\nfactory engine: {caveat}; this step waits while it sleeps" if caveat else f"\nfactory engine: {HELD_AGAIN}"


def within_budget(seen: dict[str, Any], budget_minutes: int) -> bool:
    """The machine slept during the attempt that timed out, and was awake for less than the budget: without the
    sleep it would not have timed out. A hang after an early nap is still a failure. The one rule, for any record
    of the attempt (its marker, its last heartbeat)."""
    try:
        return int(seen["slept"]) > 0 and int(seen["awake"]) < budget_minutes * 60
    except (KeyError, TypeError, ValueError):
        return False


def slept_in_budget(marker: Path, budget_minutes: int) -> bool:
    """The attempt's marker says it (written when the attempt noticed the sleep)."""
    try:
        return within_budget(json.loads(marker.read_text()), budget_minutes)
    except (OSError, ValueError):
        return False


def slept_after_beat(marker: Path, beat: dict[str, Any], step: str, budget_minutes: int) -> bool:
    """A lost session's marker says the machine slept after its last heartbeat (`beat`): the marker is this step's
    and, read later than that beat, counts more sleep than the beat carried. A marker an earlier step or session left,
    or a nap the beat already carried (a hang after it), is no evidence the sleep lost it; nor is any marker when no
    beat arrived, since nothing then ties it to this session (it stays the world's failure)."""
    try:
        seen = json.loads(marker.read_text())
        if seen.get("step") != step or not beat:
            return False
        if not (float(seen["wall"]) >= float(beat["wall"]) and float(seen["slept"]) > float(beat["slept"])):
            return False
        return within_budget(seen, budget_minutes)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def slept_by_heartbeat(beat: dict[str, Any], budget_minutes: int) -> bool:
    """A lost session's last heartbeat says the machine slept after it, read against now (the watch's own arithmetic,
    resumed from the beat's reading). Only a sleep after the beat counts: one it already carried did not stop it. Only
    on the worker that sent it (the monotonic clock is that process's)."""
    try:
        if beat["worker"] != os.getpid():
            return False
        unseen = process.SleepWatch(since=(float(beat["wall"]), float(beat["mono"]))).tick()
        return unseen > 0 and within_budget(
            {"slept": float(beat["slept"]) + unseen, "awake": float(beat["awake"]) + (time.monotonic() - float(beat["mono"]))},
            budget_minutes)
    except (KeyError, TypeError, ValueError):
        return False


def _note_sleep(watch: process.SleepWatch, log: str, step: str = "") -> None:
    """A sleep noticed: said in the run's log as it is seen, kept in the marker, and the machine, which may be only in
    a dark wake (woken for a moment, about to sleep again), brought to a full wake, where its hold holds."""
    gap = watch.tick()
    if gap:
        process.wake_up()
        with open(log, "a") as out:
            out.write(f"\nfactory engine: the machine slept {_minutes(gap)} during this step (its work waited; "
                      f"{_minutes(watch.slept)} asleep in this attempt so far)\n")
    if watch.slept:
        slept_marker(log).write_text(json.dumps({"slept": int(watch.slept), "awake": int(watch.awake), "step": step,
                                                     "wall": watch.reading()[0]}))


def _minutes(seconds: float) -> str:
    return f"{round(seconds / 60)} min" if seconds >= 90 else f"{int(seconds)} s"


def _resume_watch() -> process.SleepWatch:
    """A previous attempt in this same worker process left its last clock reading in its heartbeat: compare from
    there, so a sleep that killed that attempt before it could notice is still seen."""
    details = activity.info().heartbeat_details
    last = details[0] if details else None
    if isinstance(last, dict) and last.get("worker") == os.getpid() and "wall" in last and "mono" in last:
        return process.SleepWatch(since=(float(last["wall"]), float(last["mono"])))
    return process.SleepWatch()


@activity.defn(name="run_agent_session")
async def run_agent_session(inp: StepInput) -> StepResult:
    worktree = Path(inp.paths.worktree)
    if not worktree.is_dir():
        raise ApplicationError(f"no worktree at {worktree}", type="WorktreeMissing")

    main = _repo_config(inp.repo, worktree.name)
    # the fence, the lenses and the replacements are what the default branch says, and which branch that is the project's word
    # (its main checkout), never the branch the agent works on
    wcfg = await asyncio.to_thread(config.trusted, worktree, main.default_branch, worktree.name)
    kept = bool(inp.run_id and inp.step)  # a flow step: its session is kept by ID (a bare session has none to keep)
    # the rules files the run's approved design declares are its to write (decision 3), and no other rule
    allowed = await asyncio.to_thread(designscope.allowed, inp.run_id, worktree, main.default_branch)
    attempt = activity.info().attempt
    own = inp.resume or (kept and attempt > 1)  # tried again after the world failed it: it goes on in its own session
    wanted = own or bool(inp.resume_from)

    def choose(fresh: bool) -> agentsession.Choice:
        if not kept:
            return agentsession.Choice("", False, "")
        return agentsession.choose(inp.run_id, inp.step, inp.resume_from, own, wcfg.agent_client,
                                   bool(wcfg.agent_resume_args), bool(wcfg.agent_session_args), fresh)

    def resolve(chosen: agentsession.Choice) -> tuple[list[str], dict[str, str]] | None:
        # resumed: the prompt continues it; wanted and not resumed: the fresh one carries what it needs
        prompt = inp.prompt if chosen.resume or not wanted else inp.fallback_prompt or inp.prompt
        result: tuple[list[str], dict[str, str]] | None = runner.agent_invocation(
            wcfg, prompt, worktree, run_env(main, inp.paths, worktree.name), inp.model,
            dirs=(str(outputs.root() / Path(inp.paths.log).stem),),  # where the step is told to save its files (the report's brief is one)
            read_only=inp.read_only,
            edits_rules=inp.edits_rules,  # the project's rules are not writable; a block that keeps skills true may write those
            session=chosen.session, resume=chosen.resume,  # by the client's own `[agent] session_args` / `resume_args`
            result=kept,  # a flow step returns its result (`[agent] result_args`)
            allowed=allowed,
        )
        return result

    chosen = await asyncio.to_thread(choose, False)
    invocation = await asyncio.to_thread(resolve, chosen)
    if invocation is None:
        raise ApplicationError("the agent command is not on PATH", type="AgentMissing", non_retryable=True)

    lock = process.WorktreeLock(worktree)
    stale = await asyncio.to_thread(process.kill_stale, worktree)  # an agent a dead worker or attempt left running
    if not await asyncio.to_thread(lock.acquire, LOCK_WAIT):
        raise ApplicationError(f"another session holds {worktree}", type="WorktreeBusy")
    out_path = runner.agent_raw_path(Path(inp.paths.log))  # what the client printed; settled into the digest below
    log_path = Path(inp.paths.log)
    folder = outputs.root() / log_path.stem
    started = time.time()
    deadline = CLOCK() + inp.budget_minutes * 60 if inp.budget_minutes > 0 else None
    before = await asyncio.to_thread(outputs.snapshot, worktree)  # what "the step produced something" is judged against
    # the rules as they stand as the step begins: what it changes is measured from here, never from how far the branch lags main
    rules_before = await asyncio.to_thread(rulesguard.snapshot, worktree, wcfg, inp.edits_rules)
    stop: str | None = None  # why the engine stopped the agent: budget, cancelled or signal; None when it ended on its own
    code: int | None = None
    result = agentresult.AgentResult(message="")

    def keep(session: str) -> None:
        if kept:
            agentsession.keep(inp.run_id, inp.step, wcfg.agent_client, session)

    def tell(said: str) -> None:
        """A revision's step says which session it ran in (its note, as it ends)."""
        if kept and inp.resume_from and said:
            path = agentsession.how(inp.run_id, inp.step)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(said)

    try:
        while True:  # once; a resume that failed having changed nothing once more, fresh
            argv, env = invocation
            began_at = out_path.stat().st_size if out_path.exists() else 0  # one file holds every step's output: this one's starts here
            await asyncio.to_thread(keep, chosen.session)  # named before it starts: a dead worker loses nothing
            await asyncio.to_thread(tell, chosen.said)
            reported = bool(chosen.session)

            def settle() -> agentresult.AgentResult:
                """A small file write, called straight (never awaited): a second cancel cannot skip it."""
                return runner.settle_agent_output(wcfg, log_path, stop, began_at, attempt, inp.budget_minutes)

            caveat = await asyncio.to_thread(process.sleeps_anyway)  # what keeping the machine awake can't do now
            with open(inp.paths.log, "a") as log:
                log.write(f"\nfactory engine: attempt {attempt}"
                          + (f", stopped a stale agent (pid {stale})" if stale else "")
                          + power_note(inp.paths.log, caveat)
                          + f"\n$ {' '.join(argv)}  (output → {out_path})\n")
            with open(out_path, "a") as out:
                proc = await asyncio.create_subprocess_exec(
                    *argv, cwd=worktree, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True
                )
            await asyncio.to_thread(process.write_pidfile, worktree, proc.pid)
            watch = _resume_watch()
            try:
                while True:
                    try:
                        code = await asyncio.wait_for(proc.wait(), timeout=HEARTBEAT_EVERY)
                        stop = "signal" if code < 0 else None  # killed from outside: a shutdown, a reboot, a stop
                        break
                    except asyncio.TimeoutError:
                        _note_sleep(watch, inp.paths.log, inp.step)
                        if deadline is not None and CLOCK() >= deadline:
                            stop = "budget"
                            break
                        if kept and not reported:  # the client names its own session: kept once its output says it
                            reported = await asyncio.to_thread(_keep_reported, wcfg.agent_result, out_path, began_at, keep)
                        size = out_path.stat().st_size if out_path.exists() else 0
                        wall, mono = watch.reading()
                        activity.heartbeat({"pid": proc.pid, "output_bytes": size, "seconds": int(time.time() - started),
                                            "worker": os.getpid(), "wall": wall, "mono": mono,
                                            "slept": int(watch.slept), "awake": int(watch.awake)})
            except asyncio.CancelledError:
                # Temporal's own timeout (the flow's budget plus its grace) arrives here too: past this activity's own deadline
                # it is the budget, else a person or the engine cancelled
                stop = "budget" if deadline is not None and CLOCK() >= deadline else "cancelled"
                _note_sleep(watch, inp.paths.log, inp.step)  # a cancel right after waking: still see the sleep
                raise
            finally:
                result = settle()  # first: nothing awaited before it can be cancelled away
                keep(result.session or chosen.session)
                _note_sleep(watch, inp.paths.log, inp.step)
                # Background processes the agent left behind (a dev server, a watcher) go with the session.
                await asyncio.to_thread(process.kill_group, proc.pid, 10.0 if stop is None else 0.0)
                await asyncio.to_thread(process.clear_pidfile, worktree, proc.pid)
            if not (chosen.resume and stop is None and code != 0) or \
                    await asyncio.to_thread(runner.did_work, worktree, before, [folder], started):
                break
            with open(inp.paths.log, "a") as log:
                log.write(f"\nfactory engine: resuming session {chosen.session} exited {code} having changed nothing: "
                          "once more, in a fresh session\n")
            chosen = await asyncio.to_thread(choose, True)
            again = await asyncio.to_thread(resolve, chosen)
            if again is None:
                raise ApplicationError("the agent command is not on PATH", type="AgentMissing", non_retryable=True)
            invocation = again
    finally:
        lock.release()
    if stop == "budget":
        raise ApplicationError(
            f"the agent ran past its {inp.budget_minutes}-minute budget and was stopped; what it did is in "
            f"{runner.agent_output_path(log_path)}", type="AgentOverBudget", non_retryable=True)
    assert code is not None  # a stop by the budget was raised above; every other way out has an exit code
    if stop == "signal":  # not the agent's own failure, worth a retry
        raise ApplicationError(f"the agent was stopped by signal {-code}; output {out_path}", type="AgentInterrupted")
    if code != 0:  # the agent crashed (an API error, a limit): the world's, tried again after a pause
        raise ApplicationError(f"the agent exited with {code}; output {runner.agent_output_path(log_path)}",
                               type="AgentFailed")
    changed = await asyncio.to_thread(
        lambda: rulesguard.violations(worktree, wcfg, rules_before, inp.edits_rules, rulesguard.remote_tip(worktree, main.default_branch),
                                      allowed))
    if changed:  # by any route: a tool, git plumbing, a ref moved: what judges the work is not the step's to change
        said = "the step changed the project's rules, which no step may: " + ", ".join(changed)
        with open(inp.paths.log, "a") as log:
            log.write(f"\nfactory engine: {said}\n")
        return StepResult(ok=False, message=said, cause=runlog.CHANGE)
    if result.denials:
        said = agentresult.blocked(result.denials, wcfg.agent_allowed_tools)
        worked = await asyncio.to_thread(runner.did_work, worktree, before, [folder], started)
        with open(inp.paths.log, "a") as log:
            log.write(f"\nfactory engine: {said}" + ("; the step produced its work another way, so it goes on" if worked else "") + "\n")
        if wcfg.agent_on_denied == "fail" and not worked:
            # nothing produced: failed naming what was refused. The step's setup refused it (its allowed tools), not
            # the world: a retry changes nothing, so it is the contract's and goes to a person at once
            return StepResult(ok=False, message=said, cause=runlog.CONTRACT)
    took = f"agent finished in {int(time.time() - started) // 60} min"
    if not kept:
        return StepResult(ok=True, message=took)
    if result.answer is None:
        said = "the agent ended without returning the step's result (done, or blocked with its question)"
        with open(inp.paths.log, "a") as log:
            log.write(f"\nfactory engine: {said}\n")
        return StepResult(ok=False, message=said, cause=runlog.CONTRACT, feedback=agentresult.ASK_AGAIN)
    if result.answer.status == "done" and (broken := await asyncio.to_thread(_gate_broken, wcfg, inp.run_id, inp.step)):
        with open(inp.paths.log, "a") as log:  # a gate whose lenses did not report has not reviewed: not done
            log.write(f"\nfactory engine: {broken}\n")
        return StepResult(ok=False, message=broken, cause=runlog.CONTRACT, feedback=flow.gate_again(broken))
    if result.answer.status == "blocked":
        with open(inp.paths.log, "a") as log:
            log.write(f"\nfactory engine: the agent is blocked and asks: {result.answer.question}\n")
    return StepResult(ok=True, message=took, status=result.answer.status, question=result.answer.question)


def _gate_broken(cfg: config.Config, run_id: str, step: str) -> str:
    """Why the step's open attempt, when it kept the review gate's block, has not kept the gate's contract
    (sfactory/flow.py `gate_contract`); "" when it has, or kept none."""
    run = runlog.get(run_id)
    row = run.open_step if run is not None else None
    return flow.gate_contract(cfg, run, row) if run is not None and row is not None and row.step == step else ""


def _keep_reported(fmt: str, out_path: Path, since: int, keep: Callable[[str], None]) -> bool:
    """The session ID the client's output reports so far (from `since`), kept; whether there was one."""
    try:
        with open(out_path, "rb") as f:
            f.seek(since)
            text = f.read().decode(errors="replace")
    except OSError:
        return False
    session = agentresult.read(fmt, text).session
    keep(session)
    return bool(session)
