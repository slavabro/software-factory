"""Activities of a flow run in the engine (FlowWorkflow): the same plan, state machine, actions and run log as a
developer's session (sfactory/flow.py, runlog.py), with the project read from its default branch at every step, so
a run always follows what is merged (D-14). Worktrees and agent sessions are the repo activities (repo.py,
agent.py), under `flow-<process>` in the state's worktrees and logs.

    flow_start   the subject and the flow's take on it (targets.check), the spend switch for a trigger's run with
                 agents (refused, recorded why), budgets, then a run in the run log, one per subject (runlog.busy); a
                 run that takes a run place is recorded waiting for one
    flow_place   before the first step that works, in every workflow that goes on with a run (a start, an answer, a
                 resume): the run limit (runlog.take); with no free place the run waits its turn, a resume before a
                 new start, and the run log says who holds the places
    flow_next    what the run does next (flow.advance), with the prompt and model of an agent step, and whether the
                 step needs a worktree that is not there yet
    flow_hold    before an agent step: the spend switch; while it is off the run is held (the run log says so) and
                 the workflow waits for it
    flow_begin   an agent step starts: the run's cost cap, then its `before` actions; a revise step a person's
                 discussion already did (engine/discuss.py) starts from the tree the discussion started from, and runs
                 no first session
    flow_check   the agent said it is done: its `after` actions, the step left open, so a failing one goes back to
                 the agent (the workflow's loop), within the run's cost cap
    flow_end     it ends: its `after` actions when the agent succeeded, unless flow_check ran them; a failure's
                 reason is written to the run's engine log; a discussion's record goes once its work is committed
    flow_exec    a script step's commands, then the event it announces (every flow listening starts) and the work it
                 hands over (engine/handover.py); a production block's act instead, through the deploy record, once
                 the safety rule lets it
    flow_wait    a human step opens: the run waits for an answer from the inbox, and the workflow ends
    flow_answer  the answer, when a new workflow continues the run; a run that takes a place waits for one again
    flow_close   the run has ended (sfactory/flow.py `close`, the one end of every run), or the workflow failed
                 outside a step (an unreadable configuration, a lost repo) and it ends failed here, with why: a run of
                 failures pauses the flow's schedules, and its end is told as events; its agent session records go,
                 unless it failed (a failed run can be resumed). A person's stop (ops.stop_run) owes the same
    flow_resume  a run the engine failed between steps opens again and goes on
    flow_wake    a schedule's tick of a coalesced flow: its one run is asked to look
    emit_event   an event: every flow listening for it starts (to the catalog's chain depth)
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import json
import logging
import math
import subprocess
import uuid
from collections.abc import Collection
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from temporalio import activity
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import ApplicationError, WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from engine import behind, discuss, factory
from engine import prlisten, process, sleeps
from engine.activities.repo import HEARTBEAT_EVERY, gone_on
from engine import settings as settings_mod
from engine.recorded import confirmed
from engine.factory import agentsession, config, identity, install
from engine.factory import brief as factory_brief
from engine.factory import flow as factory_flow
from engine.factory import events as factory_events
from engine.factory import flowstats, runlog, runner, targets
from engine.factory import outputs as factory_outputs
from engine.factory import starts as factory_starts
from engine.models import (
    EmitInput,
    EmitResult,
    FlowCheck,
    FlowInput,
    FlowHold,
    FlowNext,
    FlowRef,
    FlowStart,
    FlowStepInput,
    FlowStepResult,
    PrListenInput,
    PrListenResult,
    RunPaths,
)
from engine.settings import TASK_QUEUE, EngineSettings

log = logging.getLogger(__name__)


def flow_paths(settings: EngineSettings, ref: FlowRef, run_id: str) -> RunPaths:
    """A run's worktree, branch and log, all named by its run log id (an answer continues in the same worktree), as
    `runner.run_place` names every flow run's, a session's too."""
    place = runner.run_place(settings.state, ref.project_id, ref.process, run_id)
    return RunPaths(worktree=str(place.worktree), branch=place.branch, log=str(place.log), report=str(place.report))


@contextmanager
def merged(ref: FlowRef, run_id: str = "") -> Iterator[Any]:
    """The project as its default branch has it (fetched by flow_start). A run reads it as it was when the run started
    (the commit flow_start pinned it to), never as the branch is now: a step of a run that began on one build must not meet a
    configuration written for the next. Without a run (a start, a page), the branch as fetched."""
    root = Path(ref.repo)
    at = factory_flow.pinned(root, run_id) or f"origin/{config.default_branch(root)}"
    with factory_flow.at_ref(root, at) as project:
        yield project


def report_current(ref: FlowRef, run_id: str) -> None:
    """Keep the work's report current after a change to its run (reports/fill.py): the engine writes the engine's blocks, so the
    Desk, the terminal and a link all read the same facts. Never fails a step: a report is read, a run does not depend on it."""
    try:
        run = runlog.get(run_id)
        if run is None or not run.subject or not run.target:
            return
        with merged(ref, run_id) as project:
            factory.report_fill.refresh(project, run)
    except Exception as e:  # noqa: BLE001
        activity.logger.warning("the report of run %s was not refreshed: %s", run_id, str(e)[:200])


def _flow_error(e: Exception) -> ApplicationError:
    return ApplicationError(str(e), type="FlowRefused", non_retryable=True)


def world_pause(settings: EngineSettings, retry_after: str, now: dt.datetime) -> int:
    """Seconds a step the world failed waits before its one rerun: until the failure's own `retry_after` when that
    is later, else the engine's `world_pause_seconds`. Never a person's wait or an event's: those wait on their own."""
    try:
        until = dt.datetime.fromisoformat(retry_after) if retry_after else None
    except ValueError:
        until = None
    if until is not None and until.tzinfo is not None and until > now:
        return math.ceil((until - now).total_seconds())
    return settings.world_pause_seconds


def _cause(run: Any) -> str:
    """Why a run that did not end well ended so: `interrupted` (the machine slept: no verdict), `budget` (its cost cap),
    or its failure's class as the run log recorded it where it happened (flowstats.failure_class)."""
    if run.result == "interrupted":
        return "interrupted"
    return str(runlog.BUDGET if run.result == "budget" else flowstats.failure_class(run))


def _cause_of_all(row: list[Any]) -> str:
    """Of the flow's failed runs in a row that paused it (runlog.failed_row), `world` when the world failed every one,
    else `change`."""
    from engine.support import catalog

    return str(runlog.WORLD if all(_cause(r) in catalog.WORLD_RUN for r in row) else runlog.CHANGE)


def started_by(run: Any) -> str:
    """What started an event's run, for its agent's prompt (names, numbers, links only): the event and its data, all
    but the run that sent it, its slot and the run's own subject, which opens the prompt already."""
    if not run.event:
        return ""
    own = targets.BY_KEY[run.target].data if run.target in targets.BY_KEY else ""
    given = ", ".join(f"{k} {v}" for k, v in sorted(run.data.items()) if k not in ("run", runlog.SLOT, own))
    return f"\n\nStarted by {run.event}" + (f": {given}" if given else "")


def _wall(iso: str) -> float:
    """A run log time as wall-clock seconds."""
    parsed = runlog.parse_ts(iso)
    assert parsed is not None
    seconds: float = parsed.timestamp()
    return seconds


class FlowActivities:
    def __init__(self, client: Client, settings: EngineSettings) -> None:
        self.client = client
        self.settings = settings

    @activity.defn(name="flow_start")
    async def flow_start(self, inp: FlowInput) -> FlowStart:
        loop = asyncio.get_running_loop()
        me = activity.info().workflow_id or ""

        def running(workflow_id: str) -> bool:
            return asyncio.run_coroutine_threadsafe(behind.is_open(self.client, workflow_id), loop).result()

        def go() -> FlowStart:
            ref = inp.ref
            branch = config.default_branch(Path(ref.repo))
            subprocess.run(["git", "fetch", "--quiet", "origin", branch], cwd=ref.repo, capture_output=True, timeout=120)
            if not config.committed(Path(ref.repo), f"origin/{branch}"):
                return FlowStart(ok=False, reason=f"not opted in: no .factory.toml on {branch}")
            work = behind.flow_key(ref.project_id, ref.process, inp.target, inp.subject)
            try:
                with merged(ref):
                    pass
            except Exception as e:  # noqa: BLE001 — a refused key, a flow field: the reader's own words
                if install.newer_reads(Path(ref.repo), f"origin/{branch}"):
                    # one waiter per piece of work (a coalesced flow's next start looks again, so it never waits)
                    if not inp.coalesce and (waiter := behind.wait(self.settings, work, me, running)):
                        return FlowStart(ok=False, reason=f"an earlier start of {ref.process} on this waits for the "
                                         f"engine's build that reads the repo ({waiter}): this one joins it")
                    return FlowStart(ok=False, behind=True, reason="the repo is ahead of this engine build: "
                                     "it waits for the deploy that puts it right (" + str(e)[:200] + ")")
                raise
            behind.went_on(self.settings, work, me)  # the build reads it: no longer waits
            with merged(ref) as project:
                if inp.coalesce and inp.trigger != "manual" and asyncio.run_coroutine_threadsafe(
                        switched_off(self.client, ref), loop).result():
                    return FlowStart(ok=False, reason="its schedule is paused: the flow is off")
                kinds = ("event",) if inp.trigger == "event" else targets.BY_HAND
                # every check a start passes (starts.check): the flow, the executor, the subject, what its blocks
                # need: a schedule's or an event's start too, before any spend
                if said := factory_starts.check(project, ref.process, "engine", inp.target, inp.subject, kinds):
                    return FlowStart(ok=False, reason=said)
                # a flow that decides at its trigger (sdlc.trigger_read): an event's or a schedule's start that its first
                # step's own read finds idle records no run; any other answer, or a failed read, records it as before
                if inp.trigger in ("event", "schedule") and (answer := factory_flow.read_at_trigger(
                        project, ref.process, target=inp.target, subject=inp.subject, data=inp.data, who=inp.who,
                        trigger=inp.trigger, event=inp.event)) is not None:
                    read.append(answer)
                    if answer.idle:
                        return FlowStart(ok=False, idle=True, reason=f"nothing to do: {answer.said}")
                light = not factory_flow.needs_checkout(project, ref.process)
                if factory_flow.start_ref(project, ref.process, inp.data) is None:
                    named = project.processes[ref.process]["starts_at"]
                    return FlowStart(ok=False, reason=f"{ref.process} starts at the branch in `{named}`, and it was given none")
                spends = factory_flow.has_agents(project, ref.process)
                if spends and inp.trigger in ("schedule", "event") and not settings_mod.load().unattended:
                    # no one is there to turn it on: a run a trigger asks for doesn't start, and says so (D-22). A run a
                    # person started is held at its agent step instead (flow_hold).
                    said = "the spend switch is off, and this flow runs agents: it didn't start"
                    if runlog.started_by(activity.info().workflow_run_id) is None:  # tried again: recorded once
                        runlog.refused(ref.project_id, ref.process, target=inp.target, subject=inp.subject, who=inp.who,
                                       trigger=inp.trigger, event=inp.event, data=inp.data, says=said, depth=inp.depth,
                                       execution=activity.info().workflow_run_id)
                    return FlowStart(ok=False, reason=said)
                over = factory.cost.run_blockers(Path(ref.repo), f"flow-{ref.process}")
                if over:
                    return FlowStart(ok=False, reason="budget " + "; ".join(over))
                # work on a task that needs the code takes a run place, however it started (flow_place); a light run
                # (an approval, an edit) does not
                holds = inp.target == targets.TASK.key and not light
                try:  # one open run per subject (runlog.busy, checked with the insert): a person's or a schedule's
                    run = factory_starts.begin(
                        project, ref.process, "engine", target=inp.target, subject=inp.subject, kinds=kinds, root="",
                        who=inp.who, session="", billing="plan", event=inp.event,
                        data={**inp.data, **({runlog.SLOT: runlog.TAKES} if holds else {})}, depth=inp.depth,
                        workflow=activity.info().workflow_id,
                        trigger="manual" if inp.trigger == "answer" else inp.trigger, person=inp.person,
                        execution=activity.info().workflow_run_id)
                except (runlog.Busy, factory_starts.StartRefused) as e:
                    return FlowStart(ok=False, reason=str(e))
            paths = flow_paths(self.settings, ref, run.id)  # the worktree is named after the run
            Path(paths.log).parent.mkdir(parents=True, exist_ok=True)
            Path(paths.worktree).mkdir(parents=True, exist_ok=True)  # where steps before the checkout run
            runlog.set_root(run.id, paths.worktree)
            factory_flow.pin_run(Path(ref.repo), run.id, f"origin/{branch}")  # the flow this run follows, to its end
            report_current(ref, run.id)
            return FlowStart(ok=True, run_id=run.id, paths=paths)

        read: list[factory_flow.TriggerAnswer] = []  # the read at the trigger, when the flow decides there

        def recorded() -> FlowStart:
            """The start, and the trigger's read with how it ended: every read is recorded (runlog.read_at_trigger)."""
            started = go()
            if read:
                said = read[0].said if started.ok or read[0].idle else f"{read[0].said}; not started: {started.reason}"
                runlog.read_at_trigger(inp.ref.project_id, inp.ref.process, inp.trigger, inp.event, read[0].idle, said,
                                       started.run_id)
            return started

        return await asyncio.to_thread(recorded)

    @activity.defn(name="flow_next")
    async def flow_next(self, inp: FlowStepInput) -> FlowNext:
        filed: list[dict[str, Any]] = []  # what the run's end filed (flow.close), told once the activity is out of it

        def go() -> FlowNext:
            run = runlog.get(inp.run_id)
            if run is None:
                raise _flow_error(ValueError(f"no run {inp.run_id}"))
            with merged(inp.ref, inp.run_id) as project:
                try:
                    nxt = factory_flow.advance(project, run, activity.info().workflow_id)
                except factory_flow.Moved as e:  # answered in a workflow of its own: this one moves nothing more
                    return FlowNext(state="moved", workflow=e.workflow)
                process = project.processes[inp.ref.process]
                light = not factory_flow.needs_checkout(project, inp.ref.process)
                paths = None if light else flow_paths(self.settings, inp.ref, run.id)
                checkout, start_ref = False, ""
                code = nxt["state"] == "step" and factory_flow.step_needs_checkout(project, nxt["step"])
                if code and paths:
                    # `.git` is there before the repo's setup has run: only a step that began on it proves it finished
                    used = factory_flow.used_checkout(project, run)
                    checkout = not (used and (Path(paths.worktree) / ".git").exists())
                    start_ref = factory_flow.start_ref(project, run.process, run.data) or ""
            if nxt["state"] == "done":
                filed.extend(nxt.get("events") or [])
                return FlowNext(state="done", result=str(nxt.get("result") or ""), paths=paths)
            entry = nxt["step"]
            after_world = not nxt["open"] and factory_flow.world_retry(run, entry["id"])
            after_sleep = not nxt["open"] and factory_flow.slept_retry(run, entry["id"])
            prompt = model = resume_from = fallback = ""
            minutes = 30
            if entry["kind"] == "agent":
                prompt = f"/{entry['skill']} {run.subject}".strip()
                prompt += started_by(run)
                if project.catalog.unattended:  # the engine's runs have nobody to ask (the catalog's one standing note)
                    prompt += "\n\n" + project.catalog.unattended
                if entry.get("instructions"):
                    prompt += "\n\n" + entry["instructions"]
                prompt += "\n\n" + factory_flow.context(project, entry, run, int(nxt["attempt"]))
                model = entry.get("model", "")  # every engine step is its own session: the step's model applies
                minutes = factory_flow.budget_left(run, entry, process, self._asleep)  # all its attempts, awake
                resume_from = entry.get("resume", "")  # a revision continues the session of the step it revises
                if nxt["open"] and (answered := factory_flow.answer_prompt(run.id, entry["id"])):
                    # a person answered the step's question: their words go back to its own session
                    prompt, fallback = answered, f"{prompt}\n\n{answered}"
                elif after_world:  # the world failed its last try, not the work: its own session goes on from there
                    prompt, fallback = factory_flow.WORLD_GO_ON, prompt
                elif after_sleep:  # the machine slept through its last try: its own session goes on, at once
                    prompt, fallback = factory_flow.SLEPT_GO_ON, prompt
                elif not nxt["open"] and (going_on := factory_flow.goes_on(project, run, entry)):
                    # back with nothing sent back (a wider scope a person approved): its session does what is left
                    prompt, fallback = going_on, prompt
            return FlowNext(state="step", step=entry["id"], kind=entry["kind"], how=nxt["how"], prompt=prompt,
                            resume=bool(fallback), fallback_prompt=fallback,
                            world_pause=world_pause(self.settings, factory_flow.world_retry_after(run, entry["id"]),
                                                    dt.datetime.now(dt.timezone.utc)) if after_world else 0,
                            after_world=after_world, question=str(nxt.get("question") or ""),
                            attempt=int(nxt["attempt"]), resume_from=resume_from,
                            model=model, edits_rules=bool(entry.get("edits_rules")),
                            read_only=bool(entry.get("read_only")), budget_minutes=minutes, paths=paths,
                            checkout=checkout, code=code, start_ref=start_ref)

        nxt = await asyncio.to_thread(go)
        run = runlog.get(inp.run_id)
        for i, ev in enumerate(filed):  # its id: told again, it starts nothing twice
            await self._tell(None, run, EmitInput(
                event=ev["event"], repo=inp.ref.repo, data={"run": inp.run_id, **ev["data"]},
                depth=(run.depth if run else 0) + 1, id=f"{inp.run_id}/end/{i}"))
        return nxt

    @activity.defn(name="flow_hold")
    async def flow_hold(self, inp: FlowStepInput) -> FlowHold:
        """Before an agent step: with the spend switch on the run goes on (and is no longer held); off, the run log
        says it waits for the switch and the workflow waits (D-22: only agent sessions spend)."""
        def go() -> FlowHold:
            run = runlog.get(inp.run_id)
            assert run is not None
            on = settings_mod.load().unattended
            want = "" if on else "spend"
            if run.held != want:
                runlog.hold(run.id, want)
            return FlowHold(go=on, held=want, says="" if on else runlog.HOLDS["spend"])

        return await asyncio.to_thread(go)

    @activity.defn(name="flow_place")
    async def flow_place(self, inp: FlowStepInput) -> FlowHold:
        """Before a run's first step that works, in every workflow that goes on with it (a start, an answer, a resume):
        the one check of the run limit (runlog.take). With no free place the run log says it waits for one, and the
        workflow waits until it is told one may be free (`place_free`); the words name who holds them."""
        def go() -> FlowHold:
            from engine import ops  # it imports this module

            run = runlog.get(inp.run_id)
            if run is not None and run.data.get(runlog.SLOT) == runlog.AWAY:  # back from a wait for an event
                runlog.wait_for_place(run.id)
                run = runlog.get(inp.run_id)
            if run is None or run.held != runlog.PLACE:  # it takes no place, or holds its own: no count to read
                return FlowHold(go=True)
            with merged(inp.ref, inp.run_id) as project:
                limit = project.cfg.dispatch.max_parallel
            place = runlog.take(inp.run_id, runlog.Slots(limit, settings_mod.load().max_parallel,
                                                         ops.waiting_ids(self.settings)))
            if not place.go:
                report_current(inp.ref, inp.run_id)
            return FlowHold(go=place.go, held="" if place.go else runlog.PLACE, says=place.says)

        return await asyncio.to_thread(go)

    @activity.defn(name="flow_begin")
    async def flow_begin(self, inp: FlowStepInput) -> FlowStepResult:
        def go() -> FlowStepResult:
            run = runlog.get(inp.run_id)
            assert run is not None
            # a person's discussion did this step's work: it only reads the record, so a second try answers the same
            talked = discuss.record(run.id)
            base = str(talked["base"]) if talked and talked.get("answered") and talked["step"] == inp.step else ""
            with merged(inp.ref, inp.run_id) as project:
                cap = project.processes[inp.ref.process].get("limits", {}).get("budget_usd")
                if cap and run.open_step is None and not base:  # ending the run would lose the discussion's work
                    spent = factory_flow.run_cost(run)
                    if spent >= float(cap):
                        factory_flow.close(project, run.id, "budget", workflow=activity.info().workflow_id)
                        return FlowStepResult(ok=False, message=f"the run's cost cap is reached: ${spent:.2f} of ${cap}")
                try:
                    began = factory_flow.begin(project, run.id, inp.step, own_session=True, attempt=inp.attempt,
                                               base=base)
                except factory_flow.FlowError as e:
                    raise _flow_error(e) from None
            failed = [h for h in began["hooks"] if h["code"] and h["blocking"]]
            report_current(inp.ref, run.id)
            return FlowStepResult(ok=bool(began["ok"]), discussed=bool(base) and bool(began["ok"]), message="; ".join(
                [*([began["problem"]] if began.get("problem") else []),
                 *(f"{h['name']} exited {h['code']}" for h in failed)]))

        return await asyncio.to_thread(go)

    @activity.defn(name="flow_check")
    async def flow_check(self, inp: FlowStepInput) -> FlowCheck:
        """The agent said it is done: its step's `after` actions run, the step stays open. A failure comes back with
        the prompt that sends it to the agent, and whether the run's cost cap leaves room for that; one that failed the
        same way again in this run comes back with the question its step now waits on instead (flow.check)."""
        def go() -> FlowCheck:
            with merged(inp.ref, inp.run_id) as project:
                try:
                    done = factory_flow.check(project, inp.run_id, inp.step, attempt=inp.attempt,
                                              discussed=inp.discussed)
                except factory_flow.FlowError as e:
                    raise _flow_error(e) from None
                run = runlog.get(inp.run_id)
                assert run is not None
                cap = project.processes[inp.ref.process].get("limits", {}).get("budget_usd")
                capped = bool(cap) and not done["ok"] and factory_flow.run_cost(run) >= float(cap)
            return FlowCheck(ok=bool(done["ok"]), why=done["why"], feedback=done["feedback"], asks=done["asks"],
                             capped=capped)

        return await asyncio.to_thread(go)

    def _asleep(self, begun: str, ended: str) -> float:
        """Seconds the machine slept between two run log times, by its record (engine/sleeps.py)."""
        return sleeps.Record(self.settings.state).slept(_wall(begun), _wall(ended))

    def _slept_through(self, inp: FlowStepInput) -> tuple[bool, int]:
        """Whether the machine slept through this step's open attempt, from its start until the server gave its session
        up (`gave_up`), while its budget, counted awake across all its attempts in the run (flow.budget_left), is not
        used up: without the sleep it would not have run out of time. A sleep after the loss is not why it was lost.
        By the machine's record (engine/sleeps.py); where the OS keeps none, it did not, as far as anyone can say. And
        the step's budget in minutes."""
        with merged(inp.ref, inp.run_id) as project:
            entry = next(e for e in factory_flow.plan(project, inp.ref.process) if e["id"] == inp.step)
            process = project.processes[inp.ref.process]
            minutes = factory_flow.step_minutes(entry, process)
        run = runlog.get(inp.run_id)
        row = run.open_step if run is not None else None
        if run is None or row is None or row.step != inp.step:
            return False, minutes
        slept = self._asleep(row.begun, inp.gave_up or runlog.now()) > 0
        return slept and factory_flow.budget_left(run, entry, process, self._asleep) > 0, minutes

    def _slept_since(self, begun: str) -> bool:
        """Whether the machine slept since `begun` (a step's start in the run log), by its record."""
        return sleeps.Record(self.settings.state).slept(_wall(begun)) > 0

    @activity.defn(name="flow_end")
    async def flow_end(self, inp: FlowStepInput) -> FlowStepResult:
        """Ends the step on its result. A session lost to a timeout that is not its budget (`lost`) the machine slept
        through ends `interrupted` (no verdict, it runs again); otherwise it is the world's failure, as sent."""
        def go() -> FlowStepResult:
            result, cause, problem = inp.result or "failed", inp.cause, inp.problem
            slept = inp.lost and self._slept_through(inp)[0]
            if slept:
                result, cause = "interrupted", ""
            elif inp.lost and not sleeps.Record(self.settings.state).known:
                problem = f"{problem}\n(whether the machine slept through it is unknown: this OS keeps no record of sleep)"
            with merged(inp.ref, inp.run_id) as project:
                try:
                    ended = factory_flow.end(project, inp.run_id, inp.step, result, problem, attempt=inp.attempt,
                                             checked=inp.checked, cause=cause)
                except factory_flow.FlowError as e:
                    raise _flow_error(e) from None
            discuss.done(inp.run_id, inp.step)  # its work is committed now: the discussion's record goes
            note = str((ended.get("outputs") or {}).get("note") or "")
            if not ended["ok"] and note and not ended.get("already"):  # why, where the run's log is read (once)
                with open(flow_paths(self.settings, inp.ref, inp.run_id).log, "a") as engine_log:
                    engine_log.write(f"\nfactory engine: step {inp.step} {ended['result']}: {note}\n")
            report_current(inp.ref, inp.run_id)
            # what was recorded, not this try's reading: a retry of this activity says what the first try ended
            return FlowStepResult(ok=bool(ended["ok"]), message=str(ended["result"]),
                                  interrupted=ended["result"] == "interrupted")

        return await asyncio.to_thread(go)

    @activity.defn(name="flow_close")
    async def flow_close(self, inp: FlowStepInput) -> FlowStepResult:
        """A run's end, in the engine. With `problem` the workflow failed outside any step: the run ends `failed` here
        (flow.close: its open step too, and why, where a person reads it), so it never stays open (the Desk would say
        Running for ever and refuse a new run on the work). Then what the engine owes an end (`after_end`). Not once
        another workflow took the run over (a resume or an answer meanwhile): the run goes on there."""
        if inp.problem:
            workflow_id = activity.info().workflow_id

            def fail() -> None:
                if runlog.get(inp.run_id) is None:
                    return
                activity.logger.warning("run %s failed outside a step: %s", inp.run_id, inp.problem[:300])
                with merged(inp.ref, inp.run_id) as project:
                    factory_flow.close(project, inp.run_id, "failed", workflow=workflow_id, cause=runlog.ENGINE,
                                       says=f"the engine failed this run: {inp.problem[:500]}")

            try:
                await asyncio.to_thread(fail)
            except factory_flow.Moved as e:
                return FlowStepResult(ok=True, message=f"the run goes on in {e.workflow}")
        async with gone_on(inp.run_id) as other:
            if other:
                return FlowStepResult(ok=True, message=f"the run goes on in {other}")
            return await self.after_end(inp)

    async def after_end(self, inp: FlowStepInput) -> FlowStepResult:
        """What the engine owes a run that ended (flow.close recorded it, filed what it kept and wrote its report), by
        whatever ended it: once it failed the way an earlier failed run of the process in a row did (once for each
        cause, flow.failed_before), its schedules pause with a note (a person looks, then resumes them); its end is told,
        as events, and to the runs waiting for its place; its pin goes, and its sessions' records unless it can be
        resumed."""
        try:
            closed = await self._close(inp)
            await self._freed(inp.ref, inp.run_id, "run.ended")
            return closed
        finally:
            await asyncio.to_thread(factory_flow.unpin_run, Path(inp.ref.repo), inp.run_id)
            run = runlog.get(inp.run_id)
            if run is None or run.result != "failed":
                await asyncio.to_thread(agentsession.forget, inp.run_id)

    async def _close(self, inp: FlowStepInput) -> FlowStepResult:
        run = runlog.get(inp.run_id)
        if run is None:
            return FlowStepResult(ok=True, message=f"no run {inp.run_id}")
        folder = Path(run.root)
        if folder.is_dir() and not (folder / ".git").exists() and not any(folder.iterdir()):
            folder.rmdir()  # a light run's own folder, left empty: its steps wrote nothing there
        row = await asyncio.to_thread(runlog.failed_row, run.project, run.process)
        earlier = await asyncio.to_thread(factory_flow.failed_before, row) if row and row[0].id == run.id else None
        if earlier is None:
            await self.ended(inp)
            return FlowStepResult(ok=True, message=f"{len(row)} failed in a row, each a new way")
        with merged(inp.ref, inp.run_id) as project:
            indexes = [i for pid, i, _ in factory_flow.scheduled(project.processes) if pid == inp.ref.process]
        paused = 0
        for i in indexes:
            try:
                await self.client.get_schedule_handle(inp.ref.schedule_id(i)).pause(
                    note=f"paused: run {run.id} failed the way run {earlier.id} did")
                paused += 1
            except RPCError as e:
                if e.status != RPCStatusCode.NOT_FOUND:
                    raise
        await self.ended(inp)
        if paused:
            await self._tell(inp, run, EmitInput(
                event="schedule.paused", repo=inp.ref.repo, id=f"paused:{run.id}:{run.ended}", at=run.ended or "",
                depth=run.depth + 1, data={"run": run.id, "flow": run.process, "subject": run.subject,
                                           "cause": await asyncio.to_thread(_cause_of_all, row)}))
        return FlowStepResult(ok=True, message=f"run {run.id} failed the way run {earlier.id} did: paused {paused} "
                                               "schedule(s)")

    async def ended(self, inp: FlowStepInput) -> None:
        """A run's end as events: run.succeeded, or run.failed with whether the world failed it."""
        run = runlog.get(inp.run_id)
        if run is None or run.result not in ("ok", "failed", "interrupted", "budget"):
            return
        data = {"run": run.id, "flow": run.process, "subject": run.subject}
        if run.result != "ok":
            data |= {"cause": "refused" if inp.permanent else _cause(run),
                     "step": run.steps[-1].step if run.steps else ""}
        await self._tell(inp, run, EmitInput(
            event="run.succeeded" if run.result == "ok" else "run.failed", repo=inp.ref.repo, data=data,
            depth=run.depth + 1, id=f"run:{run.id}:{run.ended}", at=run.ended or ""))

    async def _tell(self, inp: FlowStepInput | None, run: Any, event: EmitInput) -> None:
        """News about a run: never lost, and never failing the run it is about. What is owed goes first; news that
        can't be sent now (the server, or a repo ahead of this build) is owed, and the next pass sends it."""
        event = event if event.id else event.model_copy(update={"id": uuid.uuid4().hex})  # owed: sent again as itself
        await send_owed(self.client, self.settings)
        try:
            await emit(self.client, self.settings, event)
        except Exception as e:  # noqa: BLE001 — a cancellation is no Exception and still ends the activity
            activity.logger.warning("run %s: %s is owed, sent at the next pass: %s", run.id, event.event, str(e)[:200])
            await asyncio.to_thread(owe, self.settings, event)

    @activity.defn(name="flow_wake")
    async def flow_wake(self, inp: FlowInput) -> None:
        """A schedule's tick of a coalesced flow goes to the flow's one run."""
        await start_flow(self.client, inp, ONE)

    async def _freed(self, ref: FlowRef, run_id: str, event: str) -> None:
        """Tell the runs waiting for a run place that a run ended or began to wait, and the listening flows when it is
        on a task.
        The id makes a retry start nothing twice; a run that is resumed and ends again has more steps, so another id.
        News that can't be sent now never fails the run it is about: it is owed (`_tell`)."""
        run = runlog.get(run_id)
        if run is None:
            return
        if run.data.get(runlog.SLOT):  # it held a place, or waited for one: whatever its subject, a place may be free
            await place_free(self.client)
        if run.target != targets.TASK.key:
            return
        await self._tell(None, run, EmitInput(
            event=event, repo=ref.repo, id=f"{run.id}/{event}/{len(run.steps)}", depth=run.depth + 1,
            data={"run": run.id, "task": run.subject, "flow": run.process, "result": run.result or ""}))

    async def _held_back(self, ref: FlowRef, run: Any) -> str:
        """Why the run may hand nothing over now, "" when it may: the chain of flows starting each other is at its
        limit, or nobody started the run by hand and its flow has been turned off since."""
        with merged(ref, run.id) as project:
            limit = project.catalog.chain_depth
            coalesce = bool(project.processes[ref.process].get("coalesce"))
        if run.depth + 1 > limit:
            return f"the chain of flows starting each other stopped at depth {limit}"
        automatic = run.trigger == "schedule" or (coalesce and run.trigger == "event")
        if automatic and await switched_off(self.client, ref):
            return "its schedule was paused meanwhile"
        return ""

    @activity.defn(name="flow_resume")
    async def flow_resume(self, inp: FlowStepInput) -> FlowStepResult:
        """A run the engine failed between steps goes on in this workflow, on the flow as merged now (its pin went
        when it ended). Tried again, it finds the run open and only says so again."""
        workflow_id = activity.info().workflow_id

        def go() -> None:
            try:  # it takes the run over: a workflow still cleaning up after the run's end leaves it be (gone_on)
                with factory_flow.taking_over(inp.run_id, workflow_id):
                    runlog.reopen(inp.run_id)
            except runlog.RunLogError as e:
                raise _flow_error(e) from None
            factory_flow.pin_run(Path(inp.ref.repo), inp.run_id, f"origin/{config.default_branch(Path(inp.ref.repo))}")
            report_current(inp.ref, inp.run_id)

        await asyncio.to_thread(go)
        return FlowStepResult(ok=True, message="resumed")

    @activity.defn(name="flow_exec")
    async def flow_exec(self, inp: FlowStepInput) -> FlowStepResult:
        loop = asyncio.get_running_loop()

        def act(entry: dict[str, Any], run: Any, given: dict[str, str]) -> tuple[bool, str]:
            """A production block, through the Production page's own functions (engine/production.py); a release
            starts its rollout on this engine."""
            from engine import production

            who = f"flow {run.process} run {run.id} ({run.who or 'factory'})"

            def roll_out(release: str) -> dict[str, Any]:
                # a flow's request is no person's yes to the rollout's first wave: its gates still ask
                return asyncio.run_coroutine_threadsafe(production.deploy(
                    self.client, self.settings, run.project, run.subject, release, who, asked=False), loop).result()
            if run.target != targets.ENVIRONMENT.key or not run.subject:
                return False, "a production step acts on the run's environment, and this run acts on none"
            return production.step_act(self.settings, run.project, run.subject, entry["production"], given, who,
                                       roll_out)

        # the command's process group is recorded with the run's outputs (never in a light run's folder, which
        # stays empty), so a later attempt stops one a dead worker left, and a cancel stops the one running now
        record = factory_outputs.root() / inp.run_id
        pids: list[int] = []

        def running(pid: int) -> None:
            pids.append(pid)
            process.write_pidfile(record, pid)

        def go() -> dict[str, Any]:
            with merged(inp.ref, inp.run_id) as project:
                try:
                    done: dict[str, Any] = factory_flow.execute(project, inp.run_id, inp.step, act,
                                                                 attempt=inp.attempt, slept=self._slept_since,
                                                                 started=running)
                    return done
                except factory_flow.FlowError as e:
                    raise _flow_error(e) from None
                finally:
                    for pid in pids:
                        process.clear_pidfile(record, pid)

        await asyncio.to_thread(process.kill_stale, record)  # a command a dead worker left running
        was = await asyncio.to_thread(lambda: runlog.waiting(r) if (r := runlog.get(inp.run_id)) else None)
        # the commands run until they end: the activity says it is alive while they run, and a cancel (the run
        # stopped, the worker shutting down) takes the running command's whole group
        task = asyncio.ensure_future(asyncio.to_thread(go))
        try:
            while not task.done():
                if activity.in_activity():  # called as a plain function too (a test, a step run again by hand)
                    activity.heartbeat()
                await asyncio.wait({task}, timeout=HEARTBEAT_EVERY)
        except asyncio.CancelledError:
            await asyncio.to_thread(process.kill_stale, record)
            raise
        done = task.result()
        await asyncio.to_thread(report_current, inp.ref, inp.run_id)
        run = runlog.get(inp.run_id)
        assert run is not None
        if (done.get("waits") or {}).get("about") or (was and was.about):  # it began or stopped waiting on a PR
            await prlisten.look(self.client, run.project)
        if waits := done.get("waits"):  # the step waits for an event, holding nothing: the runs waiting for a place go
            if done.get("gave_place"):
                await place_free(self.client)
            for ev in done.get("events") or []:  # what it owes meanwhile (the lane's word on a change it settled)
                word = json.dumps(ev, sort_keys=True).encode()  # its id: the same word read again starts nothing twice
                await emit(self.client, self.settings, EmitInput(
                    event=ev["event"], repo=inp.ref.repo, data={"run": run.id, **ev["data"]}, depth=run.depth + 1,
                    id=f"{run.id}/{inp.step}/{inp.attempt}/{hashlib.sha256(word).hexdigest()}"))
            return FlowStepResult(ok=False, message=f"waiting: {waits.get('says') or ', '.join(waits['events'])}",
                                  waits=waits)
        message = str(done["result"])
        # the step is ok: what it announces, and the events it left (a task step's task.*), start every listening
        # flow, one level deeper
        on = targets.BY_KEY.get(run.target)
        subject = {on.data: run.subject} if on and on.data and run.subject else {}
        events = ([{"event": done["announce"], "data": {"run": run.id, **subject}}] if done.get("announce")
                  else []) + list(done.get("events") or [])
        for i, ev in enumerate(events):
            started = await emit(self.client, self.settings, EmitInput(  # its id: sent again, it starts nothing
                event=ev["event"], repo=inp.ref.repo, data={"run": run.id, **ev["data"]}, depth=run.depth + 1,
                id=f"{run.id}/{inp.step}/{inp.attempt}/{i}"))
            message += f"; {ev['event']}: started {len(started.started)}"
        if done.get("starts"):
            from engine import handover  # it imports the action service, which imports this module

            said = await handover.hand_over(self.client, self.settings, run.project,
                                            f"{run.id}.{inp.step}.{inp.attempt}", done["hands_over"], done["starts"],
                                            run.depth + 1, await self._held_back(inp.ref, run))
            row = next(s for s in reversed(run.steps) if s.step == inp.step)
            await asyncio.to_thread(runlog.output_end, run.id, row.seq, note="; ".join(said))
            message += "; " + "; ".join(said)
        return FlowStepResult(ok=bool(done["ok"]), message=message)

    @activity.defn(name="flow_wait")
    async def flow_wait(self, inp: FlowStepInput) -> FlowStepResult:
        """The human step opens through the one writer of a wait (flow.wait_for_person, the session's too): its brief is
        written while the run's worktree is there (the same as `factory brief`; its written views come from one cheap
        agent pass, kept per head commit), and the run waits in the inbox. Asking again (a retry) changes nothing. A
        brief that can't be made never stops the run from waiting. With `note`, an agent step is blocked on that
        question: the wait is its own open step, the same way. With `timed_out`, the agent step ran past its budget:
        it asks whether to go on (flow.over_budget_question), unless the machine slept through the budget, when the
        step ends `interrupted` (no verdict) and nothing waits (not ok). A question a step recorded as it ended (it
        failed the same way again) may be answered before this wait: the answer took the run over in a workflow of its
        own, and this one records nothing and tells nobody (not ok; its next read says where the run went)."""
        workflow_id = activity.info().workflow_id

        def go() -> FlowStepResult:
            run = runlog.get(inp.run_id)
            assert run is not None
            if run.held == runlog.PLACE:  # answered and asking again before it worked: it waits for the person only
                runlog.hold(run.id, "")
            question, over = inp.note, False
            if inp.timed_out:
                slept, minutes = self._slept_through(inp)
                if slept:
                    with merged(inp.ref, inp.run_id) as project:
                        factory_flow.end(project, inp.run_id, inp.step, "interrupted", attempt=inp.attempt,
                                         checked=True)
                    return FlowStepResult(ok=False, message="interrupted: the machine slept through its budget")
                question, over = factory_flow.over_budget_question(minutes), True
            with contextlib.ExitStack() as stack:
                flow: Any = None
                try:  # only opening the merged flow falls back; any other error reaches Temporal and fails the run
                    flow = stack.enter_context(merged(inp.ref, inp.run_id))
                except Exception as e:  # noqa: BLE001 — the flow can't be read: the run still waits, through the same writer
                    unread = f": {str(e)[:200]}"
                else:
                    unread = ""
                on = flow is not None and settings_mod.load().unattended  # its written views are an agent pass
                try:
                    note = "; " + factory_flow.wait_for_person(
                        run.id, inp.step, flow, write_views=on,
                        unwritten="" if on or flow is None else factory_brief.SPEND_OFF, question=question,
                        over_budget=over, workflow=workflow_id) + unread
                except factory_flow.Moved as e:
                    return FlowStepResult(ok=False, message=f"answered before it waited: {e}")
            report_current(inp.ref, inp.run_id)
            return FlowStepResult(ok=True, message=f"waiting for an answer to {inp.step}{note}")

        waits = await asyncio.to_thread(go)
        if waits.ok:
            await self._freed(inp.ref, inp.run_id, "run.waiting")
            await self._asks_again(inp)
        return waits

    async def _asks_again(self, inp: FlowStepInput) -> None:
        """A run that waits on whether it goes on after failing the same way again (flow.asks_again) is news, as a
        failed run is (`ended`): run.again, with the failure's class. Its id is the ask's, so a retried wait tells once."""
        run = runlog.get(inp.run_id)
        step = factory_flow.asks_again(run) if run is not None else ""
        if run is None or not step:
            return
        asked = str(agentsession.asks(run.id, step)[-1]["asked"])
        await self._tell(inp, run, EmitInput(
            event="run.again", repo=inp.ref.repo, depth=run.depth + 1, id=f"again:{run.id}:{step}:{asked}", at=asked,
            data={"run": run.id, "flow": run.process, "subject": run.subject, "step": step,
                  "cause": factory_flow.again_class(run.id, step)}))

    @activity.defn(name="flow_answer")
    async def flow_answer(self, inp: FlowStepInput) -> FlowStepResult:
        def go() -> FlowStepResult:
            with merged(inp.ref, inp.run_id) as project:
                try:  # the run goes on in this workflow now: the answer records it as the run's
                    factory_flow.answer(project, inp.run_id, inp.step, inp.outcome, inp.who, inp.person, inp.note,
                                        workflow=activity.info().workflow_id)
                except factory_flow.FlowError as e:
                    raise _flow_error(e) from None
            runlog.wait_for_place(inp.run_id)  # it goes on: it takes a run place again before it works (flow_place)
            report_current(inp.ref, inp.run_id)
            return FlowStepResult(ok=True, message=inp.outcome)

        return await asyncio.to_thread(go)

    @activity.defn(name="emit_event")
    async def emit_event(self, inp: EmitInput) -> EmitResult:
        if not inp.id:  # the same activity tried again is the same event: it starts its listeners once
            info = activity.info()
            inp = inp.model_copy(update={"id": f"{info.workflow_run_id}/{info.activity_id}"})
        return await emit(self.client, self.settings, inp)

    @activity.defn(name="pr_wanted")
    async def pr_wanted(self, project: str) -> list[str]:
        """The pull requests the project's open runs wait on that can be heard (runlog.listened)."""
        return sorted(await asyncio.to_thread(runlog.listened, project))

    @activity.defn(name="pr_listen")
    async def pr_listen(self, inp: PrListenInput) -> PrListenResult:
        """One stream on each of the pull requests (engine/prlisten.py `serve`), as the project's forge streams them;
        each attach and each event reads the pull request (events.read_pr) and sends what it found through `emit`,
        under the poll's ids. Its set follows the run log's on each poke (`pr_poke`); it ends once no stream is left
        (none waited on, or the forge refused the rest)."""
        from engine.factory import merge_github

        found = [(root, name) for root, name in repo_refs(self.settings) if name == inp.project]
        if not found:
            return PrListenResult(refused={u: "its project is not served here" for u in inp.urls})
        root = found[0][0]
        with merged(FlowRef(repo=str(root), project_id=inp.project, process="")) as project:
            wanted = github_wanted(project)
        forge = merge_github.GitHubForge(root)  # the merge gate's forge; its `listen` says None off github.com

        async def read(url: str) -> None:
            (number,) = factory_events.pr_numbers([url])
            for ev in await asyncio.to_thread(factory_events.read_pr, root, number, wanted):
                await emit(self.client, self.settings, EmitInput(event=ev.name, repo=str(root), data=ev.data, id=ev.id,
                                                                 at=ev.at))

        async def now() -> set[str]:
            return await asyncio.to_thread(runlog.listened, inp.project)

        poked = prlisten.POKES[inp.project] = asyncio.Event()  # `pr_poke` reaches it here
        task = asyncio.ensure_future(prlisten.serve(set(inp.urls), forge.listen, read, now, poked,
                                                    at_once=self.settings.at_once.streams))
        try:
            while not task.done():
                if activity.in_activity():
                    activity.heartbeat()
                await asyncio.wait({task}, timeout=HEARTBEAT_EVERY)
        except asyncio.CancelledError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise
        finally:
            if prlisten.POKES.get(inp.project) is poked:
                del prlisten.POKES[inp.project]
        return PrListenResult(refused=task.result().refused)

    @activity.defn(name="pr_poke")
    async def pr_poke(self, project: str) -> bool:
        """Tell the project's running streams, when they run in this worker, to reconcile with what runs wait on
        now (prlisten.poke); False when they don't run here (the workflow starts them again)."""
        return prlisten.poke(project)

    @activity.defn(name="send_missed")
    async def send_missed(self) -> list[str]:
        """The upkeep pass's net for what could not be sent when it happened: the news owed (`send_owed`), then the
        signals a waiting run missed (ops.tell_waiters). The runs told."""
        from engine import ops  # it imports this module

        await send_owed(self.client, self.settings)
        return await ops.tell_waiters(self.client, self.settings)

    @activity.defn(name="poll_events")
    async def poll_events(self) -> EmitResult:
        """GitHub's events for every repo whose flows, or whose support, want any (sfactory/events.py): each new one
        fires once. What was seen is kept only once all of it is sent."""
        from engine.support import catalog

        def read_all() -> list[tuple[str, list[factory_events.Event], Path, list[str]]]:
            found = []
            for root, name in repo_refs(self.settings):
                ref = FlowRef(repo=str(root), project_id=name, process="")
                with merged(ref) as project:
                    wanted = github_wanted(project)
                if not wanted:
                    continue
                branch = config.default_branch(root)
                seen_path = self.settings.state / "events" / f"{identity.slug(name)}.json"
                waited = factory_events.pr_numbers(runlog.listened(name))  # heard however far back they are
                try:
                    events = factory_events.read(root, branch, wanted, waited=waited)
                except factory_events.EventReadError as e:
                    activity.logger.warning(f"{name}: {e}")
                    continue
                fresh, seen = factory_events.new(events, factory_events.load_seen(seen_path), wanted)
                found.append((str(root), fresh, seen_path, seen))
            return found

        repos = await asyncio.to_thread(read_all)
        started: list[str] = []
        failed: list[str] = []
        for repo, fresh, seen_path, seen in repos:
            try:
                for ev in fresh:  # its id: sent again, it starts and records nothing
                    result = await emit(self.client, self.settings, EmitInput(event=ev.name, repo=repo, data=ev.data,
                                                                               id=ev.id, at=ev.at))
                    started += result.started
            except Exception as e:  # noqa: BLE001 — one repo's failure holds back no other
                failed.append(f"{repo}: {str(e)[:200]}")
                continue
            factory_events.save_seen(seen_path, seen)  # only once all of it is sent: a failed send is read again
        if failed:
            raise ApplicationError("events not sent, read again next time: " + "; ".join(failed), non_retryable=True)
        return EmitResult(started=started)


def github_wanted(project: Any) -> set[str]:
    """The GitHub events a project needs read: what its flows start on, what their steps wait on, and its support's
    (catalog.wanted). The poll and a pull request's stream read the same."""
    from engine.support import catalog

    return catalog.wanted(project.processes, project.cfg.support, factory_flow.events_waited(project)) \
        & set(factory_events.GITHUB_EVENTS)


def owed_folder(settings: EngineSettings) -> Path:
    """News that could not be sent yet, one file per event id, until a pass sends it (`send_owed`)."""
    return settings.state / "events" / "owed"


def owe(settings: EngineSettings, event: EmitInput) -> None:
    """Keep `event` (it has an id) until a pass sends it: owed twice, it is kept once."""
    folder = owed_folder(settings)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{hashlib.sha256(event.id.encode()).hexdigest()[:32]}.json").write_text(event.model_dump_json())


async def send_owed(client: Client, settings: EngineSettings) -> list[str]:
    """Send the news owed, oldest first, each under its own id (sent twice, it starts nothing twice): the ids sent.
    What still can't be sent stays owed; news for a repo the engine no longer serves, or a file that can't be read,
    has no one to go to and goes, said in the log."""
    folder = owed_folder(settings)
    if not folder.is_dir():
        return []
    served = set(settings.repo_paths())
    sent = []
    for path in sorted(folder.glob("*.json"), key=lambda f: f.stat().st_mtime_ns):
        try:
            event = EmitInput.model_validate_json(path.read_text())
        except (OSError, ValueError) as e:
            activity.logger.warning("owed news %s can't be read, dropped: %s", path.name, e)
            path.unlink(missing_ok=True)
            continue
        if event.repo and Path(event.repo).resolve() not in served:
            activity.logger.warning("owed news %s is for %s, which the engine no longer serves: dropped", event.event,
                                    event.repo)
            path.unlink(missing_ok=True)
            continue
        try:
            await emit(client, settings, event)
        except Exception as e:  # noqa: BLE001 — still owed: the next pass sends it
            activity.logger.warning("owed news %s still not sent: %s", event.event, str(e)[:200])
            continue
        path.unlink(missing_ok=True)
        sent.append(event.id)
    return sent


def repo_refs(settings: EngineSettings, repo: str = "") -> list[tuple[Path, str]]:
    """(root, project id) of every repo the engine serves, or just `repo`, as each default branch names it."""
    out = []
    for root in settings.repo_paths():
        if repo and Path(repo).resolve() != root:
            continue
        try:
            name = config.load_committed(root).project
        except Exception:  # noqa: BLE001 — a repo that can't be read starts nothing
            continue
        out.append((root, name))
    return out


ONE = "one"  # the workflow key of a coalesced flow's only run


async def switched_off(client: Client, ref: FlowRef) -> bool:
    """Whether every schedule of the flow is paused or not made: a coalesced flow is off then, events included."""
    def indexes() -> list[int]:
        with merged(ref) as project:
            return [i for pid, i, _ in factory_flow.scheduled(project.processes) if pid == ref.process]

    for i in await asyncio.to_thread(indexes):
        try:
            if not (await client.get_schedule_handle(ref.schedule_id(i)).describe()).schedule.state.paused:
                return False
        except RPCError as e:
            if e.status != RPCStatusCode.NOT_FOUND:
                raise
    return True


def coalesced(ref: FlowRef) -> bool:
    """Whether the flow, as merged, runs one at a time (`coalesce`)."""
    with merged(ref) as project:
        return bool(project.processes.get(ref.process, {}).get("coalesce"))


async def start_flow(client: Client, inp: FlowInput, key: str, once: bool = False) -> str:
    """Start a flow run under `flow/<repo>/<process>/<key>`; the id is free to reuse once that run has closed, unless
    `once`: then a second start under it (an event sent again) is refused by Temporal for as long as it keeps the
    first (the namespace's retention). A coalesced flow has one id, whoever starts it: an open run is told to run once
    more (signal-with-start), so `key` and `once` do not apply, and it starts at depth 0 (it reads the state, not the
    event)."""
    from engine.workflows.flow import FlowWorkflow

    if not inp.run_id and (inp.coalesce or await asyncio.to_thread(coalesced, inp.ref)):  # a tick says it itself
        inp = inp.model_copy(update={"coalesce": True, "depth": 0})
        workflow_id = f"{inp.ref.workflow_prefix}/{ONE}"
        await client.start_workflow(FlowWorkflow.run, inp, id=workflow_id, task_queue=TASK_QUEUE, start_signal="again",
                                    id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
                                    id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING)
        return workflow_id
    workflow_id = f"{inp.ref.workflow_prefix}/{key}"
    await client.start_workflow(FlowWorkflow.run, inp, id=workflow_id, task_queue=TASK_QUEUE,
                                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE if once
                                else WorkflowIDReusePolicy.ALLOW_DUPLICATE)
    return workflow_id


async def place_free(client: Client, only: Collection[str] | None = None) -> list[str]:
    """Tell every run waiting for a run place (or those of `only`) that one may be free: each takes it in its turn
    (runlog.take) or waits on. A signal that can't be sent never fails the run that freed the place: the upkeep pass
    tells again each run a free place waits for (ops.tell_waiters). Which were told."""
    told = []
    for run in await asyncio.to_thread(runlog.open_runs):
        if run.held != runlog.PLACE or not run.workflow or (only is not None and run.id not in only):
            continue
        try:
            await client.get_workflow_handle(run.workflow).signal("place_free")
            told.append(run.id)
        except Exception as e:  # noqa: BLE001 — a cancellation is no Exception and still ends the activity
            log.warning("run %s was not told a place may be free: %s", run.id, str(e)[:200])
    return told


async def wake(client: Client, settings: EngineSettings, inp: EmitInput) -> list[str]:
    """Tell every open run whose script step waits for this event (runlog.waiting: its name, and data that holds the
    wait's match) that it came: its workflow reads the state again (the `event` signal). Of the projects `inp.repo`
    names, or of every repo. A signal that can't be sent raises, so whoever sent the event sends it again: a wait has
    no time to make up for a lost one. Sent twice, it only makes the step read once more. Each told run's waiting step
    keeps the event's own time (a `runlog.WOKE` hook), so the wait's dead part is measured. Returns the runs told."""
    def waiting() -> list[Any]:
        projects = {name for _, name in repo_refs(settings, inp.repo)}
        return [r for r in runlog.open_runs() if r.workflow and r.project in projects
                and (w := runlog.waiting(r)) is not None and w.wakes(inp.event, inp.data)]

    told = []
    for run in await asyncio.to_thread(waiting):
        try:
            await client.get_workflow_handle(run.workflow).signal(EVENT_CAME)
        except RPCError as e:
            if e.status != RPCStatusCode.NOT_FOUND:  # its workflow is gone: a person stopped it, nothing waits
                raise
            continue
        if run.open_step is not None:  # the event's own time on the step that waited (runlog.WOKE)
            await asyncio.to_thread(runlog.woke, run.id, run.open_step.seq, inp.event, inp.at)
        told.append(run.id)
    return told


EVENT_CAME = "event"  # the signal a run waiting for an event gets when it comes (workflows/flow.py)


async def started(client: Client, workflow_id: str) -> str:
    """Wait until the run a face just started is in the run log, so the next read shows it. Returns "" once it is (or
    when it is still on its way), else why it made no run: the flow refused to start."""
    from engine.workflows.flow import FlowWorkflow

    handle = client.get_workflow_handle_for(FlowWorkflow.run, workflow_id)
    if not await confirmed(client, workflow_id):  # no worker yet, or an older build: on its way
        return ""
    described = await handle.describe()
    if described.status != WorkflowExecutionStatus.COMPLETED:
        return ""
    ended = await handle.result()
    return ended.summary if ended.state in ("skipped", "failed") else ""


async def emit(client: Client, settings: EngineSettings, inp: EmitInput) -> EmitResult:
    """Start every flow that listens for `inp.event` (in `inp.repo`, or in every repo), unless the chain is too deep.
    Support is told first: an event that is a signal goes into its project's case log.
    A coalesced flow is not bound by the chain (start_flow), and does not start at all while it is off."""
    from engine.support import service

    await service.signal(client, settings, inp)  # the case log takes it whether or not a flow listens, at any depth
    await wake(client, settings, inp)
    if not inp.listeners:
        return EmitResult()

    def listening() -> tuple[list[tuple[FlowRef, str, str, bool]], int]:
        found, depth_limit = [], 3
        for root, name in repo_refs(settings, inp.repo):
            ref0 = FlowRef(repo=str(root), project_id=name, process="")
            with merged(ref0) as project:
                depth_limit = project.catalog.chain_depth
                found += [(FlowRef(repo=str(root), project_id=name, process=pid), target, subject,
                           bool(project.processes[pid].get("coalesce")))
                          for pid, target, subject in factory_flow.listeners(project, inp.event, inp.data)]
        return found, depth_limit

    listening_flows, limit = await asyncio.to_thread(listening)
    started, stopped = [], ""
    key = f"{inp.event}-" + (hashlib.sha256(inp.id.encode()).hexdigest()[:16] if inp.id else uuid.uuid4().hex[:8])
    for ref, target, subject, coalesce in listening_flows:
        if coalesce and await switched_off(client, ref):
            continue
        if not coalesce and inp.depth > limit:
            stopped = f"{inp.event}: the chain of flows starting each other stopped at depth {limit}"
            continue
        flow_in = FlowInput(ref=ref, trigger="event", event=inp.event, data=inp.data, target=target, subject=subject,
                            who=inp.who, person=inp.person, depth=inp.depth)
        try:
            started.append(await start_flow(client, flow_in, key, once=bool(inp.id)))
        except WorkflowAlreadyStartedError:  # this event, sent again, already started this flow
            started.append(f"{ref.workflow_prefix}/{key}")
    return EmitResult(started=started, stopped=stopped)
