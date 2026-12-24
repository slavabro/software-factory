# #531: A heartbeat timeout during sleep is recorded as a world failure, not interrupted

**Design:** awaiting review

## Description

When the machine sleeps during an agent step, the worker's heartbeats stop reaching Temporal. Once the retries are spent
the step ends with a `TimeoutError` of type HEARTBEAT (or SCHEDULE_TO_CLOSE), and the workflow records it as a `world`
failure. The engine already knows the machine slept (the marker `activities/agent.slept_marker`), and it already turns a
START_TO_CLOSE timeout into `interrupted` (no verdict) through `flow_wait`. The heartbeat route has no such check, so
the same sleep is reported as a failure that counts toward a run of failures and can pause the flow's schedules. The fix
puts the sleep verdict in one place that both routes use.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `engine/engine/models.py` | Modify | `FlowStepInput.lost`; `FlowStepResult.interrupted` |
| 2 | `engine/engine/activities/flows.py` | Modify | one `_slept_through` verdict used by `flow_wait` and `flow_end` |
| 3 | `engine/engine/workflows/flow.py` | Modify | a timeout that is not the budget goes to `flow_end` as `lost`; an interrupted step runs again; docstrings |
| 4 | `engine/tests/test_flow_engine.py` | Modify | the sleep through a heartbeat timeout ends the step interrupted and it runs again |
| 5 | `engine/tests/test_agent_budget.py` | Modify | the docstring claim of `over_budget` is kept by a test of the lost-route predicate |

## Scope

```toml
files = [
  "engine/engine/models.py",
  "engine/engine/activities/flows.py",
  "engine/engine/workflows/flow.py",
  "engine/tests/test_flow_engine.py",
  "engine/tests/test_agent_budget.py",
]
```

No rules file changes.

## Technical Design

Root cause: the verdict "the machine slept, so there is no verdict" is taken in one route only (`flow_wait` with
`timed_out`, reached only for START_TO_CLOSE). The workflow's `except ActivityError` branch sets `cause = WORLD` for every
other timeout without asking whether the machine slept. A sleep can surface as any of the timeouts (heartbeat, or the
retry window), so the class is "an activity timeout the machine slept through", not "the heartbeat one".

Fix: the workflow marks every timeout that is not the budget as `lost` and sends it to `flow_end`. `flow_end` asks the
same function `flow_wait` asks (`_slept_through`, which reads the marker with `slept_in_budget`). If the machine slept,
the step ends `interrupted` and the workflow continues, so `flow_next` runs it again (`sleep_retries` in
`sfactory/flow.py` bounds it, then the run ends `interrupted`). If it did not sleep, a hung or dead worker stays a `world`
failure exactly as today (WorldTimeoutTest keeps passing).

| Decision | Choice | Rationale |
|---|---|---|
| Where the verdict lives | `flow_end` with `lost`, sharing `_slept_through` with `flow_wait` | one owner of the sleep rule; no second marker read |
| Which timeouts | any `TimeoutError` cause that is not `over_budget` | the class, not the heartbeat symptom |
| Marker check | existing `slept_in_budget` | a hang after an early nap stays a failure; no new setting |
| Signalling "interrupted" back | `FlowStepResult.interrupted` | the workflow must not read the message text |

```python
# engine/engine/models.py  (FlowStepInput and FlowStepResult: the added lines)
class FlowStepResult(BaseModel):
    ok: bool
    message: str = ""
    discussed: bool = False  # flow_begin: a discussion already did this step's work, so no first session runs
    interrupted: bool = False  # flow_end: the machine slept through the step's session: it ended interrupted, no verdict

# in FlowStepInput, beside `timed_out`:
    # an agent step's session was lost to a timeout that is not its budget (a heartbeat that stopped, a retry window
    # spent): flow_end ends it interrupted when the machine slept through it, else it is the world's failure
    lost: bool = False
```

```python
# engine/engine/activities/flows.py  (flow_wait, the timed_out block, whole)
            question, over = inp.note, False
            if inp.timed_out:
                slept, minutes = self._slept_through(inp)
                if slept:
                    with merged(inp.ref, inp.run_id) as project:
                        factory_flow.end(project, inp.run_id, inp.step, "interrupted", attempt=inp.attempt,
                                         checked=True)
                    return FlowStepResult(ok=False, message="interrupted: the machine slept through its budget")
                question, over = factory_flow.over_budget_question(minutes), True
```

`_slept_through` returns the verdict and the budget in minutes (`over_budget_question` needs it):

```python
# engine/engine/activities/flows.py  (a method of FlowActivities)
    def _slept_through(self, inp: FlowStepInput) -> tuple[bool, int]:
        """Whether the machine slept through this step's session (and was awake for less than its budget, so without
        the sleep it would not have timed out), and the budget in minutes. The one place the rule is applied."""
        with merged(inp.ref, inp.run_id) as project:
            entry = next(e for e in factory_flow.plan(project, inp.ref.process) if e["id"] == inp.step)
            minutes = factory_flow.step_minutes(entry, project.processes[inp.ref.process])
        marker = slept_marker(flow_paths(self.settings, inp.ref, inp.run_id).log)
        return slept_in_budget(marker, minutes), minutes
```

```python
# engine/engine/activities/flows.py  (flow_end, whole)
    @activity.defn(name="flow_end")
    async def flow_end(self, inp: FlowStepInput) -> FlowStepResult:
        """Ends the step on its result. A session lost to a timeout that is not its budget (`lost`) the machine slept
        through ends `interrupted` (no verdict, it runs again); otherwise it is the world's failure, as sent."""
        def go() -> FlowStepResult:
            result, cause = inp.result or "failed", inp.cause
            slept = inp.lost and self._slept_through(inp)[0]
            if slept:
                result, cause = "interrupted", ""
            with merged(inp.ref, inp.run_id) as project:
                try:
                    ended = factory_flow.end(project, inp.run_id, inp.step, result, inp.problem, attempt=inp.attempt,
                                             checked=inp.checked, cause=cause)
                except factory_flow.FlowError as e:
                    raise _flow_error(e) from None
            discuss.done(inp.run_id, inp.step)  # its work is committed now: the discussion's record goes
            note = str((ended.get("outputs") or {}).get("note") or "")
            if not ended["ok"] and note and not ended.get("already"):  # why, where the run's log is read (once)
                with open(flow_paths(self.settings, inp.ref, inp.run_id).log, "a") as engine_log:
                    engine_log.write(f"\nfactory engine: step {inp.step} {ended['result']}: {note}\n")
            report_current(inp.ref, inp.run_id)
            return FlowStepResult(ok=bool(ended["ok"]), message=str(ended["result"]), interrupted=slept)

        return await asyncio.to_thread(go)
```

```python
# engine/engine/workflows/flow.py  (new, beside over_budget)
def is_lost(e: ActivityError) -> bool:
    """The session was lost to a timeout that is not its budget (a heartbeat that stopped, a retry window spent)."""
    return not over_budget(e) and isinstance(e.cause, TimeoutError)


```

```python
# engine/engine/workflows/flow.py  (the except branch and the flow_end call, in the agent loop)
                    except ActivityError as e:  # every try failed: past its budget, or the world's (not the change's)
                        result, timed_out = "failed", over_budget(e)
                        lost = is_lost(e)  # a timeout that is not the budget: the machine may have slept through it
                        problem, cause = str(e.cause or e)[:500], WORLD
                        ...unchanged below...
```

`lost` is initialised with the others (`timed_out, problem, cause, asks = False, "", "", ""` gets `lost = False` on the next
line), and the `flow_end` call becomes:

```python
# engine/engine/workflows/flow.py
            ended = await self._state("flow_end", this.model_copy(update={
                "result": result, "problem": problem, "cause": cause, "lost": lost,
                "checked": result == "ok" or bool(problem)}),
                FlowStepResult)
            assert isinstance(ended, FlowStepResult)
            if ended.interrupted:
                continue  # the machine slept through it: no verdict; flow_next runs the step again
            failed = problem if result != "ok" else ""
```

The module docstring line "An agent session that times out while the machine slept ends the step `interrupted`" already
states this behaviour; it becomes true for every timeout. The `over_budget` docstring ends "A heartbeat that stopped ...
is the world's" and gains "unless the machine slept (flow_end)".

## Principles

- principles.reuse: reuses `slept_marker`/`slept_in_budget`, the `interrupted` result, `sleep_retries` in `flow_next`; no new mechanism, one function now serves both routes.
- principles.a-flow: no flow or step changes; the engine code the flow already runs gets the same verdict on both routes.
- principles.generic: names no project, flow or client; the marker is the engine's.
- principles.root-cause: root cause is the sleep verdict taken on one timeout type only; the fix covers every non-budget timeout, not the heartbeat symptom.
- principles.simple: two fields and one shared function; no new activity, no new state.
- principles.prior-art: Temporal's own docs treat heartbeat timeout as a lost worker; the engine's sleep marker is what tells a lost worker from a sleeping machine, so it is read, nothing else is taken.
- principles.scales: applies to every flow and step by construction.
- principles.a-setting: no new tunable; the budget and `sleep_retries` are existing settings.
- principles.one-owner: `_slept_through` owns the sleep rule; `flow_wait` and `flow_end` read it.
- principles.one-pattern: no page.
- principles.decision-first: no page or report.

## Constraints & Verification

- `lost` is set only for a `TimeoutError` cause that is not `over_budget`; an `ApplicationError` (`AgentFailed`, `AgentInterrupted`) is never `lost`.
- No marker, an unreadable marker, or awake time at or over the budget: `flow_end` records the world failure as today.
- `interrupted` steps run again at most `sleep_retries` times (existing rule in `sfactory/flow.py`), then the run ends interrupted.
- Do not add a branch on the timeout type to `flow_end`; the workflow decides `lost`, the activity decides sleep.
- No compatibility shim: `flow_wait` loses its inline marker read.

## Testing Approach

| # | Test | File | Kind | Description |
|---|------|------|------|-------------|
| 1 | `WorldTimeoutTest.test_a_hang_with_no_sleep_stays_a_world_failure` (existing test, unchanged) | `engine/tests/test_flow_engine.py` | engine | no marker: world failure, runs again |
| 2 | `SleptTimeoutTest.test_a_timeout_the_machine_slept_through_ends_interrupted_and_runs_again` | `engine/tests/test_flow_engine.py` | engine | same setup as WorldTimeoutTest with `flow_acts.slept_in_budget` patched True: steps `[look interrupted, look ok]`, no failure counted |
| 3 | `LostRoute.test_only_a_timeout_that_is_not_the_budget_is_lost` | `engine/tests/test_agent_budget.py` | unit | HEARTBEAT and SCHEDULE_TO_CLOSE are lost; START_TO_CLOSE and ApplicationErrors are not |

Reuse the `EngineCase` fixtures and the `hang` fake agent of `WorldTimeoutTest`.
Test 3 calls `is_lost(e)`, a module function in `workflows/flow.py` that the except branch uses.

## Implementation Checklist

1. Modify `engine/engine/models.py`: add `FlowStepInput.lost` and `FlowStepResult.interrupted`.
2. Modify `engine/engine/activities/flows.py`: add `_slept_through`, use it in `flow_wait`, give `flow_end` the `lost` handling.
3. Modify `engine/engine/workflows/flow.py`: add `is_lost(e)` (`not over_budget(e) and isinstance(e.cause, TimeoutError)`), set `lost`, pass it to `flow_end`, continue on `ended.interrupted`, fix the `over_budget` docstring.
4. Modify `engine/tests/test_agent_budget.py`: test 3.
5. Modify `engine/tests/test_flow_engine.py`: test 2.
6. Run `(cd engine && python -m unittest tests.test_agent_budget tests.test_flow_engine.WorldTimeoutTest tests.test_flow_engine.SleptTimeoutTest)` and `(cd engine && python -m mypy engine)`, and fix what they report.

## Acceptance Criteria

- [ ] A step whose session is lost to a heartbeat timeout while the marker says the machine slept ends `interrupted` and runs again (test 2).
- [ ] The same timeout without a sleep marker is still a `world` failure that runs again after the pause (test 1).
- [ ] `FlowActivities._slept_through` is the only reader of the sleep marker for step verdicts; `flow_wait` and `flow_end` call it.
- [ ] `is_lost` is false for `AgentFailed`, `AgentInterrupted` and START_TO_CLOSE (test 3).

## Open Questions

- [ ] A step interrupted by sleep repeatedly: `sleep_retries` bounds it. Recommended: keep the existing bound, because it already governs the START_TO_CLOSE route.
