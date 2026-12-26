# #747: A script step the machine slept through ends the whole run failed: it should run again, as an agent step does

**Design:** approved

## Description

A script step runs as the `flow_exec` activity. When the machine sleeps, its heartbeats stop and Temporal times the activity out. Unlike an agent step, `_exec` does not catch that `ActivityError`, so it reaches `run`'s outer handler and `_fail` ends the whole run failed with cause `engine` (#744's `checks` step). The fix gives a script step the agent step's rule: a lost heartbeat goes to `flow_end`, which ends the step `interrupted` if the machine slept (it runs again) and failed with the world's cause otherwise (the flow's world retry runs it again). The run no longer ends.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `engine/engine/workflows/flow.py` | Modify | `_exec` catches a lost `flow_exec` and ends the step through `flow_end`, behind `workflow.patched("script-step-lost")`; `_drive` and `_exec_until_done` go on when the step ended interrupted or failed |
| 2 | `engine/tests/test_flow_engine.py` | Modify | Tests: a script step lost while the machine slept runs again; one lost awake is the world's failure, retried |
| 3 | `plugins/factory/sfactory/flow.py` | Modify | `end` lets the step's kind decide; `_close_script` is the tail `_execute` and a lost script step share |
| 4 | `engine/engine/activities/flows.py` | Modify | `flow_end` passes the one sleep window (`_slept_since(begun, until)`) |
| 5 | `tests/test_flow_causes.py` | Modify | A lost script step that moved HEAD ends `world`, not `contract`; `end` waits for a try still running |

## Technical Design

Root cause: the workflow handled "an activity lost to a timeout" only at the agent step's call site, so the same loss at the script step's call site fell through to the run-level handler meant for "an activity failed outside a step". The class is "any step activity lost to a timeout". The fix gives both call sites one shared path, so the step's end is decided in one place (`flow_end`) for both.

Prior art: Temporal's own guidance is that a heartbeat timeout is retried by the caller's policy; this repo's rule is the flow's world retry (`_failed_again`, `world_retry`), which `flow_end` already feeds.

Data flow, script step:

1. `flow_exec` opens the step row (`factory_flow.execute` → `runlog.begin`) and runs the commands. The worker's heartbeats stop (sleep).
2. Temporal raises `ActivityError` with `TimeoutError` cause in `_exec`.
3. `_exec` (new): if `is_lost(e)`, call `flow_end` with `result="failed"`, `cause=WORLD`, `problem`, `lost=True`, `gave_up=now`, exactly as the agent step does. `flow_end` already reads the machine's sleep record (`_slept_through`) and ends the step `interrupted` (slept) or `failed`/world (not). It returns `interrupted` in its result.
4. `_exec` returns a `FlowStepResult` with `ok=False`, no `waits`. `_exec_until_done` returns, `_drive` goes on to `flow_next`, which runs the step again (`interrupted`), or applies the world retry (a pause, then the same step, no try of the change counted).

A `flow_exec` lost before it opened its step row (no open step): `flow_end` raises "not the open step". That error goes up to `run`'s handler as today; nothing worse than now. Any other `ActivityError` (not a timeout) is unchanged: it still goes up.

A step lost mid-command leaves a command's process group; the next `flow_exec` already calls `process.kill_stale` on it, and a script step reads its state anew, so running it again is safe (the ask says so).

| Decision | Choice | Rationale |
|---|---|---|
| Where to decide | Reuse `flow_end` (`lost`, `gave_up`) | One owner of the sleep rule; the sleep record, `interrupted` result and world cause are already there and tested |
| Where to catch | `_exec`, the one place every script step runs | Covers the plain and the event-waiting path (`_exec_until_done`) alike |
| New setting or timer | None | The signal is the lost heartbeat plus the machine's sleep record (no magic value) |
| Old runs | `workflow.patched("script-step-lost")` | A history that replays with the old path keeps the old command sequence |
| Agent judgment | None | Whole path is code: no agent step is added or changed |

### Code Examples

```python
# engine/engine/workflows/flow.py  (the whole method; `_exec_until_done` and `_drive` are unchanged)
    async def _exec(self, this: FlowStepInput) -> FlowStepResult:
        self.reading = False  # the step takes up what woke it: its work is not what a face waits for
        try:
            done: FlowStepResult = await workflow.execute_activity(
                "flow_exec", this, result_type=FlowStepResult, retry_policy=STEP_RETRY,
                cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
                summary="flow exec")
        except ActivityError as e:
            if not (is_lost(e) and workflow.patched("script-step-lost")):
                raise  # not a lost heartbeat, or a history from before: the run's outer handler, as it was
            # a heartbeat that stopped: the machine may have slept through the step; as an agent step does, flow_end
            # says (the machine's own record of its sleep) whether it ends interrupted (it runs again) or the world's
            ended = await self._state("flow_end", this.model_copy(update={
                "result": "failed", "problem": str(e.cause or e)[:500], "cause": WORLD, "lost": True,
                "gave_up": workflow.now().isoformat(), "checked": True}), FlowStepResult)
            assert isinstance(ended, FlowStepResult)
            return ended
        return done
```

`ended` has `waits` unset, so `_exec_until_done` returns and `_drive`'s loop reads `flow_next`. Its `interrupted` flag is read only by the agent path; for a script step `flow_next` already sees `result == "interrupted"` on the last row and returns the same step (plugins/factory/sfactory/flow.py, the `result == "interrupted"` branch).

## Principles

- principles.reuse: reuses `is_lost`, `flow_end`'s sleep rule (`_slept_through`), `sleeps.Record`, `flow_next`'s interrupted/world routes; no new mechanism.
- principles.a-flow: no new behaviour a person tunes; the world retry stays the flow's rule (`_failed_again`).
- principles.generic: holds for every script step in every project; names none.
- principles.root-cause: the class is "a step activity lost to a timeout is handled only at one call site"; both call sites now share `flow_end`, so no step kind falls to the run's `engine` end.
- principles.simple: one `try/except` in one method plus its tests.
- principles.prior-art: Temporal heartbeat timeouts retried by the caller; the agent step's own handling in this file.
- principles.scales: any number of script steps and flows, no list.
- principles.a-setting: none needed.
- principles.one-owner: the sleep decision stays in `flow_end`; the workflow copies none of it.
- principles.one-pattern: no page.
- principles.decision-first: no page or report.
- principles.no-magic-values: signal is the lost heartbeat and the machine's sleep record; no number or timer added; tests drive the sleep by the record, not by waiting.
- principles.code-over-agent: all code; no agent step.

## Constraints & Verification

- The change is only in `_exec`, behind `workflow.patched("script-step-lost")`; no other call to `flow_exec` is added.
- Only `is_lost(e)` is caught; other `ActivityError`s propagate unchanged.
- A lost heartbeat awake ends the step `failed` with cause `world`, retried by the flow's rule; never `engine`.
- No new setting, no sleep or poll in the workflow, no change to `flow_end` or the activities.
- Do not run the whole suite; run only the tests named below.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | `test_a_script_step_lost_while_the_machine_slept_runs_again` | `engine/tests/test_flow_engine.py` | engine (Temporal test server) | A script step whose `flow_exec` beats stop with a recorded sleep: steps `[("look","interrupted"),("look","ok")]`, no failure counted, run ok |
| 2 | `test_a_script_step_lost_with_no_sleep_is_the_worlds_failure_and_runs_again` | `engine/tests/test_flow_engine.py` | engine | Same, no sleep: first row `("look","failed",world)`, then ok; run not ended `engine` |

Reuse `SleptTimeoutTest` (`heartbeat_timeout_seconds: 10`, `isolation.slept`, `nap`, `UnsandboxedWorkflowRunner`) and `FailureClassTest`'s script-step fixtures (`light(...)`, the `hang` flow shape with a `kind = "script"` block whose first run waits past the heartbeat timeout, once). The beats to lose are `flow_exec`'s (`liveness` heartbeats), patched the way the agent test patches `activity.heartbeat`. Add the cases as a subclass or sibling of `SleptTimeoutTest` so the setup is shared.

## Implementation Checklist

- [x] 1. Modify `engine/engine/workflows/flow.py`: replace `_exec` with the code example.
- [x] 2. Modify `engine/tests/test_flow_engine.py`: add a script-step block that hangs once, a flow using it, and the two tests.
- [x] 3. Run `(cd engine && python -m unittest tests.test_flow_engine.SleptTimeoutTest)` and the new test class and fix what they report.

## Acceptance Criteria

- [x] `FlowWorkflow._exec` in `engine/engine/workflows/flow.py` ends a step whose `flow_exec` was lost to a timeout through `flow_end` (`lost=True`, `cause=world`), behind `workflow.patched("script-step-lost")`.
- [x] A script step lost while the machine slept ends `interrupted`, counts no failure, runs again and the run ends ok (test 1).
- [x] A script step lost with no sleep ends `failed` with cause `world`, runs again by the flow's rule, and the run is never failed with cause `engine` (test 2).
- [x] An `ActivityError` that is not a timeout still goes up to the run's outer handler (read the code).

## Open Questions

- [ ] A `flow_exec` lost before its step row opened makes `flow_end` raise and the run ends `engine` as now. Recommended: leave it, because no step ran and no observed case needs more.
- [ ] The review's bar found that `flow_end` ended a lost script step by the agent's rules (`_end`: HEAD moved means `contract`, no script round, a second sleep window). Recommended, and built: `flow.end` lets the step's kind decide. A lost script step ends through `_close_script`, the tail `_execute` now shares. The sleep decision for both kinds is made in `flow.end` and `_close_script` from the one window the activity gives (`_slept_since(begun, until)`). This widens the Files table by `plugins/factory/sfactory/flow.py`, `engine/engine/activities/flows.py` and `tests/test_flow_causes.py` (Modify).
- [ ] The review's bar also found that the old `flow_exec` may still run when the step is ended as lost, and could end the new attempt's row. Recommended, and built: `end` runs under the step attempt's lock (`_one`), so it waits for a try still running and returns what that try recorded; the next attempt begins only after it.
- [ ] The review's bar found that a lost try whose commands ended ok went on without what it owes (its announce, events, handover), and that a lost try that had asked a person or was held for an event was closed a second time. Recommended, and built: `_lost_script` returns a try's own open answer (`asks`, `waiting`) without closing it; when the lost end says ok or waiting, `_exec` asks `flow_exec` again for the same attempt, so its one owner (which reads the try's record, ids by attempt) sends what the step owes.
- [ ] The review's bar found that `waiting` was read from the run's event hold alone, which a woken step's re-read leaves in place, so a re-read lost mid-command reported `waiting` and was rerun at once with no record and no bound. Recommended, and built: `_lost_script` says `waiting` only when the lost try's own commands said it (their result file's `waits`, which each read removes as it starts) and the run is held for the event; else the row closes as lost (`_close_script`: the world's failure, or interrupted).
