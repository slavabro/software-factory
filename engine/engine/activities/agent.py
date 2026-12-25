"""The agent session: a supervised process, not model calls inside workflow code (docs/designs/engine.md, section 3).

- One session per worktree: an exclusive lock, held for the whole session. A stale agent a dead worker left behind
  (the pidfile names it, with its start time) is stopped before the new one starts.
- Its own process group, killed as a group on cancel; the activity ends only once the group is gone (the workflow
  waits: WAIT_CANCELLATION_COMPLETED).
- Temporal's timeouts are server wall-clock timers; the worker keeps the machine awake meanwhile (engine/awake.py).
- A heartbeat every 30 s with progress, which is also how a cancel arrives. A sleep is the machine's, not the
  step's: the worker keeps its record (engine/sleeps.py) and the step's end reads it (activities/flows.py).
- The flow's budget is checked in that same loop, on a monotonic clock (a sleep does not spend it): past it the agent is
  stopped and the step fails `AgentOverBudget`, which is not retried. An agent that exits failed (`AgentFailed`) or
  is stopped by a signal (`AgentInterrupted`) is the world's failure, not the change's: Temporal tries a session once
  (workflows/flow.py `agent_options`), and the flow runs the step again in its own session, once for each cause. Whatever the way out (done, budget, cancel,
  signal) what the agent printed is settled into the run's digest first, so a stopped step keeps what it was doing.
- A failing call the session makes again, failing the same way, with nothing changed between (agentresult.Repeats,
  read from its own record as the heartbeat loop runs) is a cause under the one rule: the first time it is stopped and
  resumed in its own session, told so; the same again in the step asks the person (flow.stuck). No time decides it.
- A flow step's session is kept by its ID (sfactory/agentsession.py) before the process starts when the factory names
  it, else as soon as the client's output reports it, so a worker that dies loses nothing. A check sent back resumes
  the step's own session by that ID; a revision the newest of its own and the step it revises. A resume that exits
  failed having changed nothing runs once more, fresh, in the same budget: no client's error text is read.
- A flow step's agent returns its result through the client's structured output (agentresult.SCHEMA): done, or blocked
  with a question, which the workflow takes to the person. None is the contract's failure (runlog.CONTRACT), with the
  prompt that asks the same session once more (agentresult.ASK_AGAIN): the workflow asks it, once.
"""

from __future__ import annotations

import asyncio
import codecs
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from temporalio import activity
from temporalio.exceptions import ApplicationError

from engine import process
from engine.activities.repo import _repo_config, run_env
from engine.factory import agentresult, agentsession, config, designscope, outputs, rulesguard, runlog, runner
from engine.factory import flow as factory_flow
from engine.models import StepInput, StepResult

HEARTBEAT_EVERY = 30.0
CLOCK = time.monotonic  # the budget's clock; a test stands in its own, so no test sleeps


async def _hold(lock: process.WorktreeLock) -> None:
    """The worktree's lock, waited for until its holder lets go (a previous attempt unwinding, a person's session):
    the activity beats meanwhile and says what it waits for, and a cancel gives the wait up."""
    if await asyncio.to_thread(lock.acquire, False):  # free: nothing to wait for or to say
        return
    got = asyncio.ensure_future(asyncio.to_thread(lock.acquire))
    try:
        while not got.done():
            activity.heartbeat({"waits": "for the session that holds the worktree to end"})
            await asyncio.wait({got}, timeout=HEARTBEAT_EVERY)
    except asyncio.CancelledError:
        lock.abandon()  # the thread can't be taken back: what it gets, it lets go
        raise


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
    attempt = activity.info().attempt  # Temporal's, one try (workflows/flow.py ONCE): named in the log
    own = inp.resume  # sent back, answered, or run again after the world failed it: it goes on in its own session
    wanted = own or bool(inp.resume_from)

    def choose(fresh: bool) -> agentsession.Choice:
        if not kept:
            return agentsession.Choice("", False, "")
        return agentsession.choose(inp.run_id, inp.step, inp.resume_from, own, wcfg.agent_client,
                                   bool(wcfg.agent_resume_args), bool(wcfg.agent_session_args), fresh)

    def resolve(chosen: agentsession.Choice, told: str = "") -> tuple[list[str], dict[str, str]] | None:
        # resumed: the prompt continues it; wanted and not resumed: the fresh one carries what it needs; `told`: what
        # its own session is told as it goes on
        prompt = told or (inp.prompt if chosen.resume or not wanted else inp.fallback_prompt or inp.prompt)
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
    await _hold(lock)
    out_path = runner.agent_raw_path(Path(inp.paths.log))  # what the client printed; settled into the digest below
    log_path = Path(inp.paths.log)
    folder = outputs.root() / log_path.stem
    started = time.time()
    deadline = CLOCK() + inp.budget_minutes * 60 if inp.budget_minutes > 0 else None
    before = await asyncio.to_thread(outputs.snapshot, worktree)  # what "the step produced something" is judged against
    # the rules as they stand as the step begins: what it changes is measured from here, never from how far the branch lags main
    rules_before = await asyncio.to_thread(rulesguard.snapshot, worktree, wcfg, inp.edits_rules)
    stop: str | None = None  # why the engine stopped the agent: budget, cancelled, signal or stuck; None when it ended on its own
    # a failing call made again with nothing changed (agentresult.Repeats) is a cause: read from the session's own
    # record, for a flow step whose session can be told and go on
    watch = kept and bool(wcfg.agent_resume_args)
    fact = ""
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
            repeats, read_to = agentresult.Repeats(wcfg.agent_result), began_at
            heard, heard_at, heard_ts = agentresult.Heard(wcfg.agent_result, env), time.monotonic(), runlog.now()
            asked_for: set[str] = set()  # the overdue states asked about, once each in this session
            decode = codecs.getincrementaldecoder("utf-8")(errors="replace").decode  # a character cut between reads

            def settle() -> agentresult.AgentResult:
                """A small file write, called straight (never awaited): a second cancel cannot skip it."""
                return runner.settle_agent_output(wcfg, log_path, stop, began_at, attempt, inp.budget_minutes)

            with open(inp.paths.log, "a") as log:
                log.write(f"\nfactory engine: attempt {attempt}"
                          + (f", stopped a stale agent (pid {stale})" if stale else "")
                          + f"\n$ {' '.join(argv)}  (output → {out_path})\n")
            with open(out_path, "a") as out:
                proc = await asyncio.create_subprocess_exec(
                    *argv, cwd=worktree, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True
                )
            await asyncio.to_thread(process.write_pidfile, worktree, proc.pid)
            try:
                while True:
                    try:
                        code = await asyncio.wait_for(proc.wait(), timeout=HEARTBEAT_EVERY)
                        stop = "signal" if code < 0 else None  # killed from outside: a shutdown, a reboot, a stop
                        break
                    except asyncio.TimeoutError:
                        if deadline is not None and CLOCK() >= deadline:
                            stop = "budget"
                            break
                        if kept and not reported:  # the client names its own session: kept once its output says it
                            reported = await asyncio.to_thread(_keep_reported, wcfg.agent_result, out_path, began_at, keep)
                        if heard.reads:
                            grown, read_to = await asyncio.to_thread(_grown, out_path, read_to)
                            text = decode(grown)
                            if heard.feed(text):
                                heard_at, heard_ts = time.monotonic(), runlog.now()
                                await asyncio.to_thread(_heard, inp.run_id, inp.step, heard.doing, heard_ts, False)
                            elif heard.doing.bound_ms is not None and heard.doing.key not in asked_for \
                                    and (time.monotonic() - heard_at) * 1000 > heard.doing.bound_ms:
                                asked_for.add(heard.doing.key)  # once per session per overdue state
                                await asyncio.to_thread(_heard, inp.run_id, inp.step, heard.doing, heard_ts, True)
                            if watch and (fact := repeats.feed(text)):
                                stop = "stuck"
                                break
                        size = out_path.stat().st_size if out_path.exists() else 0
                        activity.heartbeat({"pid": proc.pid, "output_bytes": size, "seconds": int(time.time() - started)})
            except asyncio.CancelledError:
                # Temporal's own timeout (the flow's budget plus its grace) arrives here too: past this activity's own deadline
                # it is the budget, else a person or the engine cancelled
                stop = "budget" if deadline is not None and CLOCK() >= deadline else "cancelled"
                raise
            finally:
                result = settle()  # first: nothing awaited before it can be cancelled away
                agentsession.withdraw(inp.run_id, inp.step, agentsession.OVERDUE)  # the session is over: none stands
                keep(result.session or chosen.session)
                # Background processes the agent left behind (a dev server, a watcher) go with the session.
                await asyncio.to_thread(process.kill_group, proc.pid, None if stop is None else 0.0)
                await asyncio.to_thread(process.clear_pidfile, worktree, proc.pid)
            if stop == "stuck":
                with open(inp.paths.log, "a") as log:
                    log.write(f"\nfactory engine: {fact}\n")
                asks = await asyncio.to_thread(factory_flow.stuck, inp.run_id, inp.step, fact)
                if asks:  # the same again in this step: the person says go on or stop
                    return StepResult(ok=True, message=fact, status="blocked", question=asks)
                chosen = agentsession.Choice(result.session or chosen.session, True, "")  # its own session, told
                again = await asyncio.to_thread(resolve, chosen, factory_flow.stuck_feedback(fact))
                if again is None:
                    raise ApplicationError("the agent command is not on PATH", type="AgentMissing", non_retryable=True)
                invocation, stop = again, None
                continue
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
        worked = await asyncio.to_thread(runner.did_work, worktree, before, [folder], started)
        said = agentresult.blocked(result.denials, *runner.session_rules(wcfg, inp.read_only), runner.FLOW_DENIED, worked)
        with open(inp.paths.log, "a") as log:
            log.write(f"\nfactory engine: {said}\n")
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
    if result.answer.status == "blocked":
        with open(inp.paths.log, "a") as log:
            log.write(f"\nfactory engine: the agent is blocked and asks: {result.answer.question}\n")
    return StepResult(ok=True, message=took, status=result.answer.status, question=result.answer.question)


def _heard(run_id: str, step: str, doing: agentresult.Doing, at: str, overdue: bool) -> None:
    """What the session was last heard doing, kept for the faces. Heard again, an overdue question goes (the state it
    asked about has moved on); overdue, the bound its own call declared has passed with nothing since: the person is
    asked to stop the run or keep waiting (its session works on meanwhile)."""
    agentsession.hear(run_id, step, doing.what, at, overdue)
    if not overdue:
        agentsession.withdraw(run_id, step, agentsession.OVERDUE)
        return
    if not agentsession.asked(run_id, step):  # a question already waiting is the one the person answers
        agentsession.ask(run_id, step, overdue_question(doing, at), agentsession.OVERDUE)


def overdue_question(doing: agentresult.Doing, at: str) -> str:
    bound = f"{(doing.bound_ms or 0) / 1000:g} s"
    return (f"Nothing heard from its session since {at}: {doing.what}, which declared it would end within {bound}. "
            "Stop the run, or keep waiting?")


def _grown(path: Path, since: int) -> tuple[bytes, int]:
    """What the client printed past `since`, and where it now ends."""
    try:
        with open(path, "rb") as f:
            f.seek(since)
            data = f.read()
    except OSError:
        return b"", since
    return data, since + len(data)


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
