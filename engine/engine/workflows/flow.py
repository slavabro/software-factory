"""FlowWorkflow: a project's SDLC process run by the engine (docs/designs/flow-slice.md; the session executor is
/factory:run). A thin durable loop over the same state machine as a session (sfactory/flow.py `advance`, in the
flow_next activity), so what runs next (the same step again, a person's answer, the end) has one owner:

    flow_start (budgets, one run per subject, a run in the run log) → loop:
        before a step that needs the code (in every workflow: a start, an answer, a resume, a step that needs no
                     code before it): flow_place, the run limit; with no free place the run waits its turn, held in
                     the run log, until the `place_free` signal (sent by every change that frees a place, and again
                     by the upkeep pass when one is free: ops.tell_waiters). It keeps the place until it waits on a
                     person or an event, or ends: a step that merely needs no code gives nothing back
        before the first step that needs the code: prepare_worktree (a run that never reaches one has no worktree; one
                     that can't be made ends the run failed, and a resume makes it again)
        agent step:  flow_hold (the spend switch: while it is off the run waits here, held in the run log, until the
                     `spend_on` signal, sent when it turns on and again by the upkeep pass) → flow_begin (cost cap, `before` actions) →
                     run_agent_session (its prompt and model; a revision resumes the session of the step it revises)
                     → flow_check (its `after` checks; a failing one goes back to the same session, by its ID, once
                     for each cause: one that failed the same way again asks the person, and the step's budget, which
                     covers all its attempts in the run, and the cost cap bound the rest) → flow_end (on the last check's
                     result). A step a person's discussion already did (engine/discuss.py) runs no first session.
                     Every session returns the step's result: none, and the same session is asked once more, then the
                     step fails `contract`; blocked, and flow_wait opens the wait with the step still open and the
                     workflow ends: the answer goes back to that session (flow_next's `resume`). Past its budget the
                     same way: the session is stopped where it was and kept, and the person says continue (the same
                     session goes on with a fresh budget) or stop (the step fails `budget`). A session the world
                     failed (a crash, a signal, a hang, a worker that died: Temporal tries it once) waits the world's
                     pause and runs again in its own session (`after_world`, once for each cause: the same cause
                     again asks the person); it never counts against the change.
        script step: flow_exec (its commands; then what it announces starts the flows listening). A step whose
                     command says it waits for an event stays open: the run holds no place, its record says what it
                     waits for, and the workflow waits for the `event` signal (no timer), then runs it again
        human step:  flow_wait, and the workflow ends — the run waits in the inbox, holding nothing open; the answer
                     starts a new FlowWorkflow on the same run (trigger "answer"), which goes on from there
    done → deliver_report (once, when an agent ran) → remove_worktree (unpushed work is kept) → flow_close (a run of
           failures pauses the flow's schedules)
    An agent session that times out while the machine slept ends the step `interrupted`: no verdict, it runs again.

Started by hand (`factory engine flow run`), by a Temporal Schedule (a `schedule:` trigger, engine/schedules.py) or
by an event (`emit_event`: an `event:` trigger). A `coalesce` flow has one workflow, `<prefix>/one`: a start while it
is open signals `again`, and it continues as new once its pass ends (flow_wake hands a Schedule's tick to it)."""

from __future__ import annotations

from datetime import timedelta
from collections.abc import Callable
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior
from temporalio.exceptions import ActivityError, ApplicationError, CancelledError, TimeoutError, TimeoutType

with workflow.unsafe.imports_passed_through():
    from factory_runtime.process.steps import MAX_DURATION_SECONDS
    from engine.models import (
        FlowCheck,
        FlowHold,
        FlowInput,
        FlowNext,
        FlowRef,
        FlowResult,
        FlowStart,
        FlowStepInput,
        FlowStepResult,
        RunPaths,
        StepInput,
        StepResult,
    )

# Temporal tries each of the flow's activities once: a failure is the flow's to decide (a step's failure by the one rule,
# once for each cause, sfactory/flow.py `_failed_again`; one outside a step ends the run failed by the world, `_fail`)
ONCE = RetryPolicy(maximum_attempts=1)
HEARTBEAT_TIMEOUT = timedelta(minutes=3)
SETTLE_GRACE = timedelta(minutes=2)  # past a step's budget, for the activity to stop the agent and keep what it did


WORLD = "world"  # the failure class the workflow sets (sfactory/causes.py; a test keeps them equal); `budget` is a person's


def agent_options(budget: timedelta) -> dict[str, Any]:
    """How an agent step is scheduled, from its budget alone: the one place the numbers meet. The activity stops the agent at
    `budget`; Temporal's own timeout is one grace later, the backstop for a worker that died. Temporal tries a session
    once: whatever ends it otherwise (the agent crashed or a signal stopped it, its worker died) ends the step failed
    with the world's class, and the flow's rule runs it again once for each cause, in its own session (sfactory/flow.py
    `_failed_again`, `world_retry`). Past its budget is the person's to decide."""
    return {
        "start_to_close_timeout": budget + SETTLE_GRACE,
        "heartbeat_timeout": HEARTBEAT_TIMEOUT,
        "retry_policy": ONCE,
        "cancellation_type": workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
    }


def over_budget(e: ActivityError) -> bool:
    """The agent step ran past its budget: stopped by its own activity (`AgentOverBudget`), or, with no worker left to
    do it, by Temporal's own timeout one grace later. One test, so a step has one route to `timed_out`. A heartbeat that
    stopped (a worker that died) or a retry window spent is the world's, unless the machine slept (flow_end)."""
    cause = e.cause
    return isinstance(cause, TimeoutError) and cause.type == TimeoutType.START_TO_CLOSE or \
        isinstance(cause, ApplicationError) and cause.type == "AgentOverBudget"


def is_lost(e: ActivityError) -> bool:
    """The session was lost to a timeout that is not its budget (a heartbeat that stopped, a retry window spent)."""
    return not over_budget(e) and isinstance(e.cause, TimeoutError)


STATE = timedelta(minutes=2)  # a state activity: git reads and the run log
WAIT = timedelta(minutes=8)  # a decision opens: its brief, with its one cheap agent pass (5 minutes at most)
# source: Temporal requires every activity to have a start_to_close or a schedule_to_close timeout (temporalio,
# workflow.execute_activity). A script step's commands have no time of their own: the activity takes the longest
# duration there is (factory_runtime's MAX_DURATION_SECONDS) and is held alive by its heartbeats alone.
UNTIL_IT_ENDS = timedelta(seconds=MAX_DURATION_SECONDS)


def turn_ended(activity: str, result: object) -> bool:
    """After this activity the run has no work in flight (engine/awake.py): it is done, it waits on a person (an
    answer; the spend switch, flow_hold), on another run (a run place, flow_place), on an event (a script step that
    waits, flow_exec) or on the engine's build (flow_start behind), or it goes on in another workflow (flow_next
    moved: that one's activities hold it). A flow_wait that did not open a wait (the machine slept through the budget)
    goes on."""
    if activity == "flow_close":
        return True
    if activity == "flow_next":
        return isinstance(result, FlowNext) and result.state == "moved"
    if activity == "flow_wait":
        return isinstance(result, FlowStepResult) and result.ok
    if activity == "flow_exec":  # a script step that waits for an event: the run holds nothing until it comes
        return isinstance(result, FlowStepResult) and bool(result.waits)
    return isinstance(result, FlowHold) and not result.go or isinstance(result, FlowStart) and result.behind


@workflow.defn(name="FlowWorkflow", versioning_behavior=VersioningBehavior.PINNED)
class FlowWorkflow:
    @workflow.init
    def __init__(self, inp: FlowInput) -> None:
        self.state = "starting"
        self.run_id = inp.run_id
        self.spend_on = False  # the `spend_on` signal came while the run was held for the switch
        self.place_free = False  # the `place_free` signal came while the run waited for a run place
        self.again = False  # the `again` signal came: a coalesced flow runs once more after this pass
        self.looks = 0  # how many times it came: a step that waits for an event reads again on each
        self.woken = False  # the `event` signal came: an event the run's script step waits for
        self.build_current = False  # the `build_current` signal came: a new build is current (engine/behind.py)
        # what `recorded` answers by: the start, answer or resume is written; the wait the run is at, and whether what
        # woke it is still being read; the workflow ends (it has written all it will)
        self.written = False
        self.waking: Callable[[], bool] | None = None
        self.reading = False
        self.done = False

    @workflow.signal(name="spend_on")
    def spend_switch_on(self) -> None:
        """The spend switch was turned on: a run held for it reads it again now."""
        self.spend_on = True

    @workflow.signal(name="place_free")
    def a_place_is_free(self) -> None:
        """A run gave its run place back: a run waiting for one reads again now."""
        self.place_free = True

    @workflow.signal(name="build_current")
    def a_new_build_is_current(self) -> None:
        """The deploy made a new build current (engine/behind.py): a start that waits for one goes on as new on it."""
        self.build_current = True

    @workflow.signal(name="event")
    def an_event_came(self) -> None:
        """An event the run's script step waits for came: it reads the state again now."""
        self.woken = True

    @workflow.query
    def status(self) -> dict[str, str]:
        return {"state": self.state, "run": self.run_id}

    @workflow.update(name="recorded")
    async def recorded(self) -> None:
        """Answers once the run log shows what this workflow was told: its start, answer or resume is written, and a
        signal that woke the wait it is at has been read (engine/recorded.py `confirmed`: a face reads its own write).
        A step at work is not waited for: it was told nothing. No time decides it: the workflow's own state does."""
        await workflow.wait_condition(lambda: self.done or self.written and not self.reading
                                      and not (self.waking is not None and self.waking()))

    async def _until(self, woke: Callable[[], bool]) -> None:
        """Wait until `woke`; the read that follows is unread until it returns (`recorded`)."""
        self.waking = woke
        await workflow.wait_condition(woke)
        self.waking, self.reading = None, True

    async def _state(self, name: str, arg: object, result_type: type, timeout: timedelta = STATE) -> object:
        try:
            return await workflow.execute_activity(name, arg, result_type=result_type, start_to_close_timeout=timeout,
                                                   retry_policy=ONCE, summary=name.replace("_", " "))
        finally:
            self.reading = False

    @workflow.signal(name="again")
    def look_again(self) -> None:
        """Something a coalesced flow reads has changed: run once more after this pass (a step of it that waits for
        an event reads again now)."""
        self.again = True
        self.looks += 1

    async def _unprepared(self, ref: FlowRef, paths: RunPaths, step_in: FlowStepInput, why: str,
                          permanent: bool) -> FlowResult:
        """The worktree could not be made: its worktree goes (unpushed work is kept), and the run ends failed (an open
        one would hold its task and a slot), its failure counting towards pausing the flow's schedules."""
        await self._state("remove_worktree", StepInput(repo=ref.repo, paths=paths, run_id=self.run_id), StepResult,
                          timedelta(minutes=5))
        return await self._fail(step_in, why, permanent)

    @workflow.run
    async def run(self, inp: FlowInput) -> FlowResult:
        try:
            return await self._run(inp)
        finally:  # it has written all it will: every `recorded` asked of it answers before it ends or goes on as new
            self.done = True
            await workflow.wait_condition(workflow.all_handlers_finished)

    async def _run(self, inp: FlowInput) -> FlowResult:
        if inp.coalesce and inp.trigger == "schedule" and not workflow.info().workflow_id.endswith("/one"):
            # a Schedule appends the time to the ID, so its tick hands itself to the flow's one run
            await self._state("flow_wake", inp, type(None))
            return FlowResult(state="skipped", summary="handed to the flow's one run")
        result = await self._once(inp)
        if inp.coalesce and self.again:  # a new execution: history stays small; the server replays on a late signal
            workflow.continue_as_new(inp.model_copy(update={
                "run_id": "", "trigger": "schedule" if inp.trigger == "manual" else inp.trigger, "person": False,
                "who": "factory", "data": {}}),
                initial_versioning_behavior=workflow.ContinueAsNewVersioningBehavior.AUTO_UPGRADE)  # on the current build
        return result

    async def _once(self, inp: FlowInput) -> FlowResult:
        ref = inp.ref
        if not inp.run_id:
            asked = self.looks  # before the start reads: an `again` that comes while its trigger read runs is kept
            started = await self._state("flow_start", inp, FlowStart)
            assert isinstance(started, FlowStart)
            self.written = True  # the run is in the run log, or why it made none is the result
            if started.behind and not inp.coalesce:  # a coalesced flow's next start looks again
                # the repo is ahead of this build: its wait is recorded (engine/behind.py), and the deploy that makes a
                # new build current tells it, unless the server says one already is. No time ends it; it holds nothing.
                self.state = "waiting: the engine is catching up with this repo"
                if not workflow.info().is_target_worker_deployment_version_changed():
                    await self._until(lambda: self.build_current)
                workflow.continue_as_new(  # its first task goes to the current build, and is pinned there
                    inp, initial_versioning_behavior=workflow.ContinueAsNewVersioningBehavior.AUTO_UPGRADE)
            # what asked until here is read by this pass; a refused start never repeats itself. A trigger read that
            # found nothing to do read only what came before it: one that came while it read reads again
            self.again = started.idle and self.looks != asked
            if not started.ok or started.paths is None:
                return FlowResult(state="skipped", summary=started.reason)
            self.run_id = started.run_id
        step_in = FlowStepInput(ref=ref, run_id=self.run_id)
        try:
            return await self._drive(inp, step_in)
        except ActivityError as e:
            if isinstance(e.cause, CancelledError):
                raise  # the workflow was cancelled: that is its own end
            # An activity failed outside a step's own result (a configuration the build cannot read, a repo that is gone): the
            # run must not stay open, saying Running for ever and refusing the next run on the work. It ends failed, with why.
            permanent = isinstance(e.cause, ApplicationError) and e.cause.non_retryable
            return await self._fail(step_in, str(e.cause or e)[:500], permanent)

    async def _place(self, step_in: FlowStepInput) -> None:
        """Take a run place (flow_place), or wait for one: woken by `place_free` when a run gives one back, or by the
        upkeep pass when one is free and that signal was missed (ops.tell_waiters). No timer: the signal alone."""
        self.place_free = False  # before each read: a signal that comes while it reads is kept, not lost
        placed = await self._state("flow_place", step_in, FlowHold)
        assert isinstance(placed, FlowHold)
        while not placed.go:
            self.state = placed.says
            await self._until(lambda: self.place_free)
            self.place_free = False
            placed = await self._state("flow_place", step_in, FlowHold)
            assert isinstance(placed, FlowHold)

    async def _exec(self, this: FlowStepInput) -> FlowStepResult:
        self.reading = False  # the step takes up what woke it: its work is not what a face waits for
        done: FlowStepResult = await workflow.execute_activity(
            "flow_exec", this, result_type=FlowStepResult, start_to_close_timeout=UNTIL_IT_ENDS,
            heartbeat_timeout=HEARTBEAT_TIMEOUT, retry_policy=ONCE,
            cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
            summary="flow exec")
        return done

    async def _exec_until_done(self, this: FlowStepInput, code: bool, placed: bool) -> bool:
        """A script step, run until it is done. One whose command says it waits for an event (its result's `waits`)
        stays open, the run held for the event and holding no place (flow_exec, runlog.await_event): a new wait is
        read once more first, now that it is recorded, so an event that came before it is not missed; then the run
        waits for the `event` signal (activities/flows.py `wake`), with no timer, and the step runs again, reading
        the state anew; so does a start of a coalesced flow meanwhile (`again`: what it reads changed). A signal twice
        only reads it once more: what the step does next is the state's. A step that needs the code takes a place
        again before it reads. Whether the run holds a place afterwards."""
        recorded: tuple[Any, Any] | None = None
        while True:
            self.woken, looked = False, self.looks  # before each read: a signal that comes while it reads is kept
            done = await self._exec(this)
            if not done.waits:
                return placed
            placed = False  # waiting, the run gave its place back
            if (done.waits.get("events"), done.waits.get("match")) != recorded:  # what it says may change, not this
                recorded = (done.waits.get("events"), done.waits.get("match"))
                continue
            self.state = f"{this.step}: {done.message}"
            await self._until(lambda: self.woken or self.looks != looked)
            if code:
                await self._place(this)
                placed, recorded = True, None  # held for a place meanwhile: its wait is recorded and read again

    async def _fail(self, step_in: FlowStepInput, problem: str, permanent: bool) -> FlowResult:
        """End the run failed outside any step, with why; `permanent`: trying again cannot help."""
        await self._state("flow_close", step_in.model_copy(update={"problem": problem, "permanent": permanent}),
                          FlowStepResult)
        self.state = "failed"
        return FlowResult(state="failed", run_id=self.run_id, summary=problem)

    async def _drive(self, inp: FlowInput, step_in: FlowStepInput) -> FlowResult:
        ref = inp.ref
        if inp.trigger == "resume":
            await self._state("flow_resume", step_in, FlowStepResult)
        if inp.trigger == "answer" and inp.answer_step:
            await self._state("flow_answer", step_in.model_copy(update={
                "step": inp.answer_step, "outcome": inp.answer, "who": inp.who, "person": inp.person, "note": inp.answer_note}), FlowStepResult)
        self.written = True  # the resume or the answer is in the run log
        paths: RunPaths | None = None
        placed = False  # the run took its run place in this workflow (flow_place)
        agents = 0  # agent sessions this workflow ran: a run that had one delivers its report
        failed = ""  # why the last agent step failed: the run's summary when it ends there
        while True:
            nxt = await self._state("flow_next", step_in, FlowNext)
            assert isinstance(nxt, FlowNext)
            paths = nxt.paths or paths
            this = step_in.model_copy(update={"step": nxt.step, "attempt": nxt.attempt})
            if nxt.state == "moved":  # a person's answer took the run over in its own workflow: the run, its worktree
                self.state = f"goes on in {nxt.workflow}"  # and its report are that one's now
                return FlowResult(state="moved", run_id=self.run_id, summary=f"the run goes on in {nxt.workflow}")
            if nxt.state == "done":
                self.state = "cleaning"
                if paths is not None and agents:  # the run's report, once
                    try:
                        await workflow.execute_activity(
                            "deliver_report", StepInput(repo=ref.repo, paths=paths, run_id=self.run_id),
                            result_type=StepResult,
                            start_to_close_timeout=timedelta(minutes=5), retry_policy=ONCE,
                            summary="collect and send the run's report")
                    except ActivityError:
                        pass  # a report that couldn't be sent never changes the run's result
                if paths is not None:
                    await workflow.execute_activity(
                        "remove_worktree", StepInput(repo=ref.repo, paths=paths, run_id=self.run_id),
                        result_type=StepResult,
                        start_to_close_timeout=timedelta(minutes=5), retry_policy=ONCE,
                        summary="remove the run's worktree (keeps unpushed work)")
                await self._state("flow_close", step_in, FlowStepResult)
                self.state = nxt.result
                return FlowResult(state=nxt.result, run_id=self.run_id, summary=failed if nxt.result == "failed" else "")
            if workflow.patched("places-follow-the-code"):  # a run takes a place at its first step that needs the code
                if nxt.how != "ask" and nxt.code and not placed:  # and keeps it until it waits (a person, an event)
                    placed = True
                    await self._place(this)
            elif nxt.how != "ask" and not placed:
                placed = True
                if workflow.patched("run-places"):  # a run begun before the run limit goes on without it
                    await self._place(this)
            if nxt.checkout:
                assert paths is not None
                self.state = "preparing"
                try:
                    prepared = await workflow.execute_activity(
                        "prepare_worktree",
                        StepInput(repo=ref.repo, paths=paths, process=ref.process, start_ref=nxt.start_ref),
                        result_type=StepResult, start_to_close_timeout=timedelta(minutes=35),
                        heartbeat_timeout=HEARTBEAT_TIMEOUT, retry_policy=ONCE,
                        cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
                        summary="fresh worktree and the repo's setup")
                    unready = "" if prepared.ok else prepared.message or "the worktree could not be prepared"
                    permanent = prepared.permanent
                except ActivityError as e:  # the setup failed on every try
                    if isinstance(e.cause, CancelledError):
                        raise
                    unready = str(e.cause or e)[:500]
                    permanent = isinstance(e.cause, ApplicationError) and e.cause.non_retryable
                if unready:
                    return await self._unprepared(ref, paths, step_in, unready, permanent)
            self.state = f"{nxt.step} ({nxt.how})"
            if nxt.how == "ask":  # a person's step, or a step that failed the same way again (what it asks)
                waited = await self._state("flow_wait", this.model_copy(update={"note": nxt.question})
                                           if nxt.question else this, FlowStepResult, WAIT)
                assert isinstance(waited, FlowStepResult)
                if not waited.ok:
                    continue  # nothing waits: it was answered first, and the next read says where the run went
                self.state = f"waiting for {nxt.step}"
                return FlowResult(state="waiting", run_id=self.run_id, summary=f"waiting for an answer to {nxt.step}")
            failed = ""  # another step runs: the run no longer ends on the failed one
            if nxt.after_world:  # the world failed its last try: a pause first, then the same step (no try of the change)
                self.state = f"{nxt.step}: tried again after a failure outside the change"
                await workflow.sleep(timedelta(seconds=nxt.world_pause))
                self.state = f"{nxt.step} ({nxt.how})"
            if nxt.how == "exec":
                if workflow.patched("step-waits-on-events"):  # a step that waits for an event holds nothing meanwhile
                    placed = await self._exec_until_done(this, nxt.code, placed)
                else:
                    await self._exec(this)
                continue
            self.spend_on = False  # before each read: a signal that comes while it reads is kept, not lost
            held = await self._state("flow_hold", this, FlowHold)
            assert isinstance(held, FlowHold)
            while not held.go:
                self.state = f"{nxt.step}: {held.says}"
                await self._until(lambda: self.spend_on)  # a missed one: the upkeep pass sends it again
                self.spend_on = False
                held = await self._state("flow_hold", this, FlowHold)
                assert isinstance(held, FlowHold)
            self.state = f"{nxt.step} ({nxt.how})"
            began = await self._state("flow_begin", this, FlowStepResult)
            assert isinstance(began, FlowStepResult)
            if not began.ok:
                continue  # a blocking action failed (the step is recorded failed) or the cost cap ended the run
            this = this.model_copy(update={"discussed": began.discussed})  # flow_check and flow_end read it too
            assert paths is not None
            budget = timedelta(minutes=nxt.budget_minutes)
            agents += 1
            timed_out, problem, cause, asks = False, "", "", ""
            lost, gave_up = False, ""
            prompt, resume, fallback = nxt.prompt, nxt.resume, nxt.fallback_prompt  # a person's answer continues its session
            done = began.discussed  # a person's own session did this step's work
            began_at, turns, asked_again = workflow.now(), 0, False
            # one rule for going again: a check that fails some new way goes back to the agent, one that fails the
            # same way again asks the person (flow.check), and the step's budget, which covers all its attempts in the
            # run, bounds the rest: once it is spent the person says continue or stop
            once = workflow.patched("once-per-cause")
            while True:  # the agent works; its `after` checks run; a failing one goes back to it, within its bounds
                left = budget - (workflow.now() - began_at)
                result = "ok"
                if once and not done and left <= timedelta(0):  # nothing left of its budget in this run: ask first
                    timed_out = True
                elif not done:  # a discussion already did this step's first turn
                    try:
                        session = await workflow.execute_activity(
                            "run_agent_session",
                            StepInput(repo=ref.repo, paths=paths, prompt=prompt, model=nxt.model,
                                      edits_rules=nxt.edits_rules, read_only=nxt.read_only, run_id=self.run_id,
                                      step=nxt.step, resume_from="" if resume else nxt.resume_from,
                                      fallback_prompt=fallback,
                                      budget_minutes=max(1, int(left.total_seconds() // 60)), resume=resume),
                            result_type=StepResult, **agent_options(left),
                            summary=f"agent: {prompt.splitlines()[0][:80]}")
                        if not session.ok and session.feedback and not asked_again:  # no result: once more, same session
                            asked_again = True
                            prompt, fallback, resume = session.feedback, f"{nxt.prompt}\n\n{session.feedback}", True
                            continue
                        result = "ok" if session.ok else "failed"  # not ok: the agent ran but could not do its work
                        problem, cause = ("", "") if session.ok else (session.message, session.cause)
                        asks = session.question if session.status == "blocked" else ""
                    except ActivityError as e:  # every try failed: past its budget, or the world's (not the change's)
                        result, timed_out = "failed", over_budget(e)
                        lost = is_lost(e)  # a timeout that is not the budget: the machine may have slept through it
                        gave_up = workflow.now().isoformat()
                        problem, cause = str(e.cause or e)[:500], WORLD
                if timed_out:  # stopped where it was, its session kept: the person says continue or stop
                    asked = await self._state("flow_wait", this.model_copy(update={"timed_out": True, "gave_up": gave_up}),
                                              FlowStepResult, WAIT)
                    assert isinstance(asked, FlowStepResult)
                    if asked.ok:
                        self.state = f"waiting: {nxt.step} ran past its budget"
                        return FlowResult(state="waiting", run_id=self.run_id,
                                          summary=f"{nxt.step} ran past its budget: continue or stop?")
                    break  # the machine slept through it: no verdict, it ended interrupted and runs again
                done = False
                if result != "ok" or asks:
                    break
                checked = await self._state("flow_check", this, FlowCheck)
                assert isinstance(checked, FlowCheck)
                if checked.ok:
                    break
                if once:
                    if checked.capped:  # the run's cost cap: a person's limit, no more turns
                        result, problem = "failed", f"{checked.why}\n(the run's cost cap is reached)"
                        break
                    if checked.asks:  # it failed the same way again: the person says continue or stop
                        asks = checked.asks
                        break
                    prompt, fallback, resume = checked.feedback, f"{nxt.prompt}\n\n{checked.feedback}", True
                    continue
                turns += 1
                spent_out = budget - (workflow.now() - began_at) < timedelta(minutes=1)
                if turns > checked.retries or checked.capped or spent_out:
                    stopped = ("the run's cost cap is reached" if checked.capped else
                               "the step's time budget is spent" if spent_out else
                               f"{checked.retries} sends back did not satisfy it")
                    result, problem = "failed", f"{checked.why}\n({stopped})"
                    break
                prompt, fallback, resume = checked.feedback, f"{nxt.prompt}\n\n{checked.feedback}", True
            if asks:  # blocked: the run waits for the person's answer with the step open, as at a human step
                waited = await self._state("flow_wait", this.model_copy(update={"note": asks}), FlowStepResult, WAIT)
                assert isinstance(waited, FlowStepResult)
                if not waited.ok:
                    continue  # nothing waits: it was answered first, and the next read says where the run went
                self.state = f"waiting for an answer to {nxt.step}"
                return FlowResult(state="waiting", run_id=self.run_id, summary=f"{nxt.step} asks: {asks[:300]}")
            if timed_out:
                continue  # it ended interrupted in flow_wait: flow_next runs it again
            ended = await self._state("flow_end", this.model_copy(update={
                "result": result, "problem": problem, "cause": cause, "lost": lost, "gave_up": gave_up,
                "checked": result == "ok" or bool(problem)}),
                FlowStepResult)
            assert isinstance(ended, FlowStepResult)
            if ended.interrupted:
                continue  # the machine slept through it: no verdict; flow_next runs the step again
            failed = problem if result != "ok" else ""
