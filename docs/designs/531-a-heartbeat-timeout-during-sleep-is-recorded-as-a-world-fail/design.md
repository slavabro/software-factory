# #531: A heartbeat timeout during sleep is recorded as a world failure, not interrupted

**Design:** approved

## Description

When the machine sleeps during an agent step, the worker's heartbeats stop reaching Temporal. Once the retries are spent
the step ends with a `TimeoutError` of type HEARTBEAT (or SCHEDULE_TO_CLOSE), and the workflow records it as a `world`
failure. The engine already knows the machine slept (the marker `activities/agent.slept_marker`), and it already turns a
START_TO_CLOSE timeout into `interrupted` (no verdict) through `flow_wait`. The heartbeat route has no such check, so
the same sleep is reported as a failure that counts toward a run of failures and can pause the flow's schedules. The fix
puts the sleep verdict in one place that both routes use, and reads it from a record that exists when the timeout
reaches the workflow: the killed attempt writes its marker only when it wakes, which can be after the verdict.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `engine/engine/models.py` | Modify | `FlowStepInput.lost`, `FlowStepInput.heartbeat`; `FlowStepResult.interrupted` |
| 2 | `engine/engine/activities/agent.py` | Modify | the heartbeat also carries `slept` and `awake`; one rule `within_budget` for a marker and for a heartbeat; `slept_by_heartbeat` |
| 3 | `engine/engine/activities/flows.py` | Modify | one `_slept_through` verdict (marker or last heartbeat) used by `flow_wait` and `flow_end` |
| 4 | `engine/engine/workflows/flow.py` | Modify | a timeout that is not the budget goes to `flow_end` as `lost` with its last heartbeat; an interrupted step runs again; docstrings |
| 5 | `engine/tests/test_flow_engine.py` | Modify | a real marker, and a heartbeat with no marker, each end the step interrupted and it runs again |
| 6 | `engine/tests/test_agent_budget.py` | Modify | the lost-route predicate |
| 7 | `engine/tests/test_activities.py` | Modify | `slept_by_heartbeat` reads the heartbeat by the same rule as the marker |

## Scope

```toml
files = [
  "engine/engine/models.py",
  "engine/engine/activities/agent.py",
  "engine/engine/activities/flows.py",
  "engine/engine/workflows/flow.py",
  "engine/tests/test_flow_engine.py",
  "engine/tests/test_agent_budget.py",
  "engine/tests/test_activities.py",
]
```

No rules file changes.

## Technical Design

Root cause: the verdict "the machine slept, so there is no verdict" is taken in one route only (`flow_wait` with
`timed_out`, reached only for START_TO_CLOSE). The workflow's `except ActivityError` branch sets `cause = WORLD` for every
other timeout without asking whether the machine slept. A sleep can surface as any of the timeouts (heartbeat, or the
retry window), so the class is "an activity timeout the machine slept through", not "the heartbeat one".

The race: on a heartbeat timeout the server ends the attempt while the machine sleeps. The killed attempt writes
`.slept` only when it wakes (`_note_sleep`), so `flow_end` can run first and find no marker for a real sleep. The verdict
therefore cannot rest on the marker alone. It needs a record that exists when the timeout reaches the workflow: the
attempt's own last heartbeat. It already carries the worker's wall and monotonic readings (`_resume_watch` reads them
back), and Temporal's `TimeoutError.last_heartbeat_details` hands it to the workflow. The heartbeat gains `slept` and
`awake` (the attempt's totals at that beat, the fields the marker has), so the same rule reads either record.

Fix: the workflow marks every timeout that is not the budget as `lost` and sends it to `flow_end` with
`last_heartbeat_details[0]`. `flow_end` asks the same function `flow_wait` asks (`_slept_through`). That function is
true when the marker says the machine slept, or when the heartbeat, read against now on the same worker, says it did:
`slept = beat.slept + ((now_wall - beat.wall) - (now_mono - beat.mono))` when that gap is over the watch threshold
(a gap is the sleep the attempt never got to see), `awake = beat.awake + (now_mono - beat.mono)`; then the one rule
`awake < budget` applies (`within_budget`, today's `slept_in_budget` body). The reading is used only when
`beat.worker == os.getpid()` (the monotonic clock is comparable only inside one process, as `_resume_watch` already
requires); otherwise the marker alone decides. If the machine slept, the step ends `interrupted` and the workflow
continues, so `flow_next` runs it again (`sleep_retries` in `sfactory/flow.py` bounds it, then the run ends
`interrupted`). No sleep read from either record: a hung or dead worker stays a `world` failure as today
(WorldTimeoutTest keeps passing). The START_TO_CLOSE (over-budget) route is unchanged: no over-budget question on this
route.

| Decision | Choice | Rationale |
|---|---|---|
| Where the verdict lives | `flow_end` with `lost`, sharing `_slept_through` with `flow_wait` | one owner of the sleep rule; no second marker read |
| Which timeouts | any `TimeoutError` cause that is not `over_budget` | the class, not the heartbeat symptom |
| Evidence | the marker, or the last heartbeat read against now | the marker can be written after the verdict; the heartbeat exists before it |
| Rule | one `within_budget(seen, minutes)`; the marker and the heartbeat each build the `seen` record | one owner of "slept, and awake under the budget"; a hang after an early nap stays a failure; no new setting |
| Other worker | marker only, and only for a sleep after the last beat (this step's marker, read later than the beat, more sleep than it carried) | monotonic readings are not comparable across processes; a stale marker or a nap the beat carried is not the cause (review gate) |
| No heartbeat at all | the world's failure, as before | nothing ties the run's one marker to the lost session (review gate) |
| Signalling "interrupted" back | `FlowStepResult.interrupted` | the workflow must not read the message text |

```python
# engine/engine/models.py  (FlowStepInput and FlowStepResult: the added lines; the typing import becomes `from typing import Any, Literal`)
class FlowStepResult(BaseModel):
    ok: bool
    message: str = ""
    discussed: bool = False  # flow_begin: a discussion already did this step's work, so no first session runs
    interrupted: bool = False  # flow_end: the machine slept through the step's session: it ended interrupted, no verdict

# in FlowStepInput, beside `timed_out`:
    # an agent step's session was lost to a timeout that is not its budget (a heartbeat that stopped, a retry window
    # spent): flow_end ends it interrupted when the machine slept through it, else it is the world's failure
    lost: bool = False
    # the lost attempt's last heartbeat ({} when none arrived): the record of a sleep that exists before the attempt wakes
    heartbeat: dict[str, Any] = Field(default_factory=dict)
```

```python
# engine/engine/activities/agent.py  (slept_in_budget replaced by these three; imports gain `Any`)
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


def slept_by_heartbeat(beat: dict[str, Any], budget_minutes: int) -> bool:
    """The attempt's last heartbeat says it, read against now: what was asleep after that beat is the gap between the
    wall clock and the monotonic one since it. Only on the worker that sent it (the monotonic clock is that process's)."""
    try:
        if beat["worker"] != os.getpid():
            return False
        gap = (time.time() - float(beat["wall"])) - (time.monotonic() - float(beat["mono"]))
        unseen = gap if gap > process.SleepWatch().threshold else 0.0
        return within_budget({"slept": float(beat["slept"]) + unseen,
                              "awake": float(beat["awake"]) + (time.monotonic() - float(beat["mono"]))},
                             budget_minutes)
    except (KeyError, TypeError, ValueError):
        return False
```

```python
# engine/engine/activities/agent.py  (the heartbeat call in run_agent_session, whole)
                        wall, mono = watch.reading()
                        activity.heartbeat({"pid": proc.pid, "output_bytes": size, "seconds": int(time.time() - started),
                                            "worker": os.getpid(), "wall": wall, "mono": mono,
                                            "slept": int(watch.slept), "awake": int(watch.awake)})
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
        the sleep it would not have timed out), and the budget in minutes: by the attempt's marker, or by its last
        heartbeat (`inp.heartbeat`, empty on the budget route) when the attempt was killed before it could write one."""
        with merged(inp.ref, inp.run_id) as project:
            entry = next(e for e in factory_flow.plan(project, inp.ref.process) if e["id"] == inp.step)
            minutes = factory_flow.step_minutes(entry, project.processes[inp.ref.process])
        marker = slept_marker(flow_paths(self.settings, inp.ref, inp.run_id).log)
        return slept_in_budget(marker, minutes) or slept_by_heartbeat(inp.heartbeat, minutes), minutes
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


def last_beat(e: ActivityError) -> dict[str, Any]:
    """The lost attempt's last heartbeat as Temporal kept it ({} when none arrived or it is not ours)."""
    details = e.cause.last_heartbeat_details if isinstance(e.cause, TimeoutError) else []
    first = details[0] if details else None
    return first if isinstance(first, dict) else {}
```

```python
# engine/engine/workflows/flow.py  (the except branch and the flow_end call, in the agent loop)
                    except ActivityError as e:  # every try failed: past its budget, or the world's (not the change's)
                        result, timed_out = "failed", over_budget(e)
                        lost = is_lost(e)  # a timeout that is not the budget: the machine may have slept through it
                        beat = last_beat(e) if lost else {}  # the attempt's own record of its last moment
                        problem, cause = str(e.cause or e)[:500], WORLD
                        ...unchanged below...
```

`lost` and `beat` are initialised with the others (`timed_out, problem, cause, asks = False, "", "", ""` gets
`lost, beat = False, {}` on the next line), and the `flow_end` call becomes:

```python
# engine/engine/workflows/flow.py
            ended = await self._state("flow_end", this.model_copy(update={
                "result": result, "problem": problem, "cause": cause, "lost": lost, "heartbeat": beat,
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

- principles.reuse: reuses `slept_marker`, the rule of `slept_in_budget` (now `within_budget`), the heartbeat's own wall/monotonic readings that `_resume_watch` reads, the `interrupted` result, `sleep_retries` in `flow_next`; no new mechanism, one function now serves both routes.
- principles.a-flow: no flow or step changes; the engine code the flow already runs gets the same verdict on both routes.
- principles.generic: names no project, flow or client; the marker is the engine's.
- principles.root-cause: root cause is the sleep verdict taken on one timeout type only, and from a record the killed attempt writes after the verdict; the fix covers every non-budget timeout, not the heartbeat symptom.
- principles.simple: two fields and one shared function; no new activity, no new state.
- principles.prior-art: Temporal's own docs treat heartbeat timeout as a lost worker; the engine's sleep marker is what tells a lost worker from a sleeping machine, so it is read, nothing else is taken.
- principles.scales: applies to every flow and step by construction.
- principles.a-setting: no new tunable; the budget and `sleep_retries` are existing settings.
- principles.one-owner: `within_budget` owns the rule, `_slept_through` the verdict; `flow_wait` and `flow_end` read it; the marker and the heartbeat are two records read by one rule.
- principles.one-pattern: no page.
- principles.decision-first: no page or report.

## Constraints & Verification

- `lost` is set only for a `TimeoutError` cause that is not `over_budget`; an `ApplicationError` (`AgentFailed`, `AgentInterrupted`) is never `lost`.
- No marker and no usable heartbeat (none arrived, another worker process, a missing field), or awake time at or over the budget: `flow_end` records the world failure as today.
- The heartbeat's `worker` must equal `os.getpid()`; `flow_end` runs in the worker that ran the agent. A restarted worker has no comparable clock: marker only.
- `FlowStepInput.heartbeat` is only read through `slept_by_heartbeat`; the workflow never interprets it.
- `interrupted` steps run again at most `sleep_retries` times (existing rule in `sfactory/flow.py`), then the run ends interrupted.
- Do not add a branch on the timeout type to `flow_end`; the workflow decides `lost`, the activity decides sleep.
- No compatibility shim: `flow_wait` loses its inline marker read. `slept_in_budget(marker, minutes)` keeps its signature (its callers and test stay).

## Testing Approach

| # | Test | File | Kind | Description |
|---|------|------|------|-------------|
| 1 | `WorldTimeoutTest.test_a_hang_with_no_sleep_stays_a_world_failure` (existing test, unchanged) | `engine/tests/test_flow_engine.py` | engine | no marker, an ordinary heartbeat: world failure, runs again |
| 2 | `SleptTimeoutTest.test_a_timeout_with_the_marker_ends_interrupted_and_runs_again` | `engine/tests/test_flow_engine.py` | engine | `HEARTBEAT_EVERY` small; the agent's `SleepWatch` starts from a reading an hour old (so the real `_note_sleep` finds the sleep and writes the real `.slept` marker); heartbeats after the first are dropped so the server times the attempt out; no patching of `slept_in_budget`: steps `[look interrupted, look ok]`, no failure counted |
| 3 | `SleptTimeoutTest.test_a_timeout_with_no_marker_but_a_heartbeat_showing_the_sleep_ends_interrupted` | `engine/tests/test_flow_engine.py` | engine | the race: as test 2 but `_note_sleep` is a no-op, so no marker exists at `flow_end` (the test asserts `slept_marker(log)` is absent) and the only evidence is the first heartbeat's readings an hour behind `time.time()`: still `[look interrupted, look ok]` |
| 4 | `LostRoute.test_only_a_timeout_that_is_not_the_budget_is_lost` | `engine/tests/test_agent_budget.py` | unit | HEARTBEAT and SCHEDULE_TO_CLOSE are lost; START_TO_CLOSE and ApplicationErrors are not; `last_beat` returns the first heartbeat detail when it is a dict, else `{}` |
| 5 | `SleptByHeartbeatTest` (a heartbeat of this worker an hour behind in wall time: true; awake past the budget: false; another worker pid, a missing field, no sleep: false) | `engine/tests/test_activities.py` | unit | the heartbeat is read by the same rule as the marker test beside it |

Reuse the `EngineCase` fixtures and the `hang` fake agent of `WorldTimeoutTest`, and the marker test of
`test_activities.py` (`slept_in_budget`). To drop heartbeats after the first, wrap `agent_acts.activity.heartbeat` with a
function that calls the real one once.

## Implementation Checklist

1. [x] Modify `engine/engine/models.py`: add `FlowStepInput.lost`, `FlowStepInput.heartbeat` and `FlowStepResult.interrupted`.
2. [x] Modify `engine/engine/activities/agent.py`: add `slept` and `awake` to the heartbeat; add `within_budget` and `slept_by_heartbeat`; make `slept_in_budget` call `within_budget`.
3. [x] Modify `engine/engine/activities/flows.py`: add `_slept_through` (marker or heartbeat), use it in `flow_wait`, give `flow_end` the `lost` handling.
4. [x] Modify `engine/engine/workflows/flow.py`: add `is_lost(e)` and `last_beat(e)`, set `lost` and `beat`, pass both to `flow_end`, continue on `ended.interrupted`, fix the `over_budget` docstring.
5. [x] Modify `engine/tests/test_activities.py`: test 5.
6. [x] Modify `engine/tests/test_agent_budget.py`: test 4.
7. [x] Modify `engine/tests/test_flow_engine.py`: tests 2 and 3.
8. [x] Run `(cd engine && python -m unittest tests.test_activities tests.test_agent_budget tests.test_flow_engine.WorldTimeoutTest tests.test_flow_engine.SleptTimeoutTest)` and `(cd engine && python -m mypy engine)`, and fix what they report.

## Acceptance Criteria

- [x] A step whose session is lost to a heartbeat timeout while the marker says the machine slept ends `interrupted` and runs again (test 2).
- [x] The same, with no marker at `flow_end` time but the last heartbeat showing the sleep (the race), ends `interrupted` and runs again (test 3).
- [x] The same timeout without a sleep marker is still a `world` failure that runs again after the pause (test 1).
- [x] `FlowActivities._slept_through` is the only reader of the marker and the heartbeat for step verdicts, both through `within_budget`; `flow_wait` and `flow_end` call it.
- [x] `is_lost` is false for `AgentFailed`, `AgentInterrupted` and START_TO_CLOSE (test 4).

## Open Questions

- [x] The race with the killed attempt's marker: closed from the last heartbeat (the worker's own wall/monotonic readings), not from the marker alone.
- [ ] A step interrupted by sleep repeatedly: `sleep_retries` bounds it. Recommended: keep the existing bound, because it already governs the START_TO_CLOSE route.
- [ ] A session lost before its first heartbeat while the machine slept stays a `world` failure (the review gate found the run's one marker could be an earlier session's). Recommended: keep it so; tying the marker to the session (the workflow passing the session's start) is a later change if it shows up in practice.
