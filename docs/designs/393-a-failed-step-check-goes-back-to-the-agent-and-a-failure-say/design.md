# #393: A failed step check goes back to the agent, and a failure says which check and why

**Design:** awaiting review

## Description

A step's `after` checks run only after the agent has said it is done (`flow.end` → `_end`, `plugins/factory/sfactory/flow.py`).
When one fails the step fails: the model time is spent, and the reason (`_why(results)`: the check's name, exit code and one
line) goes only into the step's output note (`_close_outputs`), never into the engine log, the workflow's result or the step
row, so a person finds it only by re-running the hook by hand (task 380, twice, 4.5 minutes each). The engine now runs the
checks while the agent's session is still resumable, sends a failing check's name and output back as the next prompt of the
same session, up to a bound, and a step that still fails says which check and why where the run is read.

## Where it is lost today

1. `workflows/flow.py` `_drive`: `flow_end` is called once and its `FlowStepResult` is not read; `flow_end`
   (`activities/flows.py`) returns `message=str(ended["result"])`, i.e. the word `failed`, and the check's output (`ended["hooks"]`)
   is dropped. Nothing writes it to the engine log (`inp.paths.log`).
2. `_why` keeps one line (`cause_line`, 400 chars), enough for a name but not for a checker that prints a paragraph.
3. The step row's `cause` is a routing word (`runlog.TRANSIENT`, a block's reported word; empty means "the work": `on_fail`
   retries count on it, `Run.failures`). It is not the place for prose: this design leaves it alone and puts the reason in the
   step's note, the log and the workflow's result, and the Desk/inbox/run log show the note (build step 1 proves where each
   reads, and fixes a reader that does not).

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `plugins/factory/sfactory/flow.py` | Modify | `check()`: run a step's `after` actions without closing it; `_end` takes `checked` and skips re-running; `_why` keeps the check's output (bounded) |
| 2 | `plugins/factory/sfactory/sdlc.py` | Modify | `limits.check_retries` (0 to 5, default `CHECK_RETRIES = 2`) accepted by `validate_process` |
| 3 | `plugins/factory/sfactory/config.py` | Modify | `[agent] resume_args` (default `["--continue"]`) |
| 4 | `plugins/factory/sfactory/runner.py` | Modify | `agent_argv(..., resume=True)` appends `resume_args` |
| 5 | `engine/engine/models.py` | Modify | `StepInput.resume`, `FlowStepInput.checked`, `FlowCheck` result |
| 6 | `engine/engine/activities/agent.py` | Modify | pass `inp.resume` to `agent_invocation` |
| 7 | `plugins/factory/sfactory/runner.py` | Modify | `agent_invocation(..., resume=False)` passes it on (same file as 4) |
| 8 | `engine/engine/activities/flows.py` | Modify | new activity `flow_check`; `flow_end` honours `checked`, writes the failure to the engine log |
| 9 | `engine/engine/activities/__init__.py` | Modify | register `flows.flow_check` |
| 10 | `engine/engine/workflows/flow.py` | Modify | the acceptance loop; the failed step's problem becomes `FlowResult.summary` when the run ends there |
| 11 | `docs/factory-toml.md`, `docs/factory-sdlc.md` | Modify | document `resume_args` and `limits.check_retries` (find the limits table with grep) |
| 12 | `tests/test_flow.py`, `tests/test_runner.py` (or the file holding `agent_argv` tests), `engine/tests/test_flow_engine.py` | Modify | tests below |

(Rows 4 and 7 are one edit; the build lists it once.)

## Technical Design

```
agent ok ─► flow_check ─ passes ─► flow_end(result=ok, checked)
               │fails
               ├─ tries left, cap not reached, step budget left ─► run_agent_session(prompt=feedback, resume) ─► flow_check …
               └─ else ─► flow_end(result=failed, problem=check name + output)
```

| Decision | Choice | Rationale |
|---|---|---|
| Where the loop lives | The workflow, around existing activities | Rule 9 and the workflows practice: the loop is flow logic (replayable, each attempt visible in history); the activities stay single effects |
| Same session | `[agent] resume_args`, default `--continue`, appended like `model_args` | The agent command is the project's config, not ours to hard-code; the worktree is one run's, so "continue" is the run's session. A client with no resume leaves `[]`: the feedback then goes as a fresh prompt that carries the check's output |
| Feedback prompt | Built in code from the check's name, exit code and tail; no new skill | One owner for the words: `flow.check_feedback()` |
| Bound | `limits.check_retries`, default 2 extra attempts | The issue's setting; a process `limits` key like `budget_usd` |
| Cost and budget | Before each re-prompt: stop when `run_cost(run) >= limits.budget_usd`, and give the session the step's budget minus the time already spent (`workflow.now()`); out of either, fail with the check's output and the reason it stopped | The issue: counts against the run's cap and the step's budget |
| Final result | The last check's result is the step's: `flow_end` is told `checked` and does not run the checks a second time (a `factory verify` or `look` can take minutes) | One run of each check per attempt |
| `cause` column | Unchanged | It is a routing word (see above) |
| Compatibility | None needed: `FlowWorkflow` is `PINNED`, a run in flight finishes on its own build | No shim |

### Code Examples

```python
# plugins/factory/sfactory/flow.py  (new, beside end/_end)
CHECK_RETRIES = 2  # extra agent turns a failing `after` check may cause (`limits.check_retries`)
WHY_LINES = 25     # lines of a failed check's output kept: a checker's explanation is a paragraph, not a line


def check(project: sdlc.Project, run_id: str, step: str, attempt: int = 0) -> dict[str, Any]:
    """An agent step said it is done: run its `after` actions, recorded as hooks, and leave the step open.
    {ok, hooks, why, feedback, retries}: `why` names the failing check and its output, `feedback` is the prompt that
    sends it back to the agent."""
    with _one(run_id, step, attempt):
        run = _reload(run_id)
        open_step = run.open_step
        if open_step is None or open_step.step != step:
            raise FlowError(f"step `{step}` is not the open step of run `{run_id}`")
        entry = {e["id"]: e for e in plan(project, run.process)}[step]
        given = input_values(project, run, entry, open_step.attempt)
        ok, results = _actions(run, open_step.seq, open_step.attempt, step, "after", entry.get("after", []), given)
        limits = project.processes[run.process].get("limits", {})
        return {"ok": ok, "hooks": results, "why": "" if ok else _why(results),
                "feedback": "" if ok else check_feedback(results),
                "retries": int(limits.get("check_retries", CHECK_RETRIES))}


def check_feedback(results: list[dict[str, Any]]) -> str:
    """The next prompt to the agent when a check failed: which check, and what it printed."""
    failed = next((r for r in reversed(results) if r["code"] != 0 and r["blocking"]), None)
    if failed is None:
        return ""
    shown = "\n".join(failed["tail"][-WHY_LINES:])
    return (f"The check `{failed['name']}` ran after you said you were done and failed (exit {failed['code']}). "
            f"Its output:\n\n{shown}\n\nFix what it names, then say you are done; the check runs again.")
```

```python
# plugins/factory/sfactory/flow.py  (_why and _end, whole functions)
def _why(results: list[dict[str, Any]]) -> str:
    """Why the actions stopped: the blocking one that failed, its exit code and what it printed (the last WHY_LINES
    lines, 1500 characters at most), so a person reads the reason without re-running the hook."""
    failed = next((r for r in reversed(results) if r["code"] != 0 and r["blocking"]), None)
    if failed is None:
        return ""
    said = "\n".join(failed["tail"][-WHY_LINES:]).strip()
    return f"`{failed['name']}` failed (exit {failed['code']})" + (f":\n{said}" if said else "")[:1500]


def _end(project: sdlc.Project, run_id: str, step: str, result: str, problem: str, checked: bool = False) -> dict[str, Any]:
    run = _reload(run_id)
    open_step = run.open_step
    if open_step is None or open_step.step != step:
        raise FlowError(f"step `{step}` is not the open step of run `{run_id}`")
    entry = {e["id"]: e for e in plan(project, run.process)}[step]
    results: list[dict[str, Any]] = []
    if result == "ok" and not checked:
        given = input_values(project, run, entry, open_step.attempt)
        ok, results = _actions(run, open_step.seq, open_step.attempt, step, "after", entry.get("after", []), given)
        result = "ok" if ok else "failed"
        problem = problem or _why(results)
    ok, found = _close_outputs(project, run, open_step, entry, result == "ok", problem)
    if result == "ok" and not ok:
        result = "failed"
    runlog.end(run_id, result)
    return {"step": step, "ok": result == "ok", "result": result, "hooks": results, "outputs": found}
```

`end(...)` gains `checked: bool = False` and passes it to `_end`. The `cause_line` helper stays (script steps use `_why` through
`begin`/`execute`, which now also show more lines: intended).

```python
# plugins/factory/sfactory/runner.py  (agent_argv: add `resume`; agent_invocation passes it)
def agent_argv(cfg: Config, prompt: str, model: str = "", tools: list[str] | None = None,
               deny: tuple[str, ...] = (), dirs: tuple[str, ...] = (), settings: Path | None = None,
               resume: bool = False) -> list[str]:
    # ... existing body unchanged up to the model args, then:
    if resume:  # the same session as the step's first prompt: the client's own "continue" (`[agent] resume_args`)
        out += list(cfg.agent_resume_args)
    # ... the dir, plugin and isolation args follow as today
```
```python
# plugins/factory/sfactory/config.py  (field beside agent_model_args; read where agent_model_args is read, [agent] resume_args)
    agent_resume_args: list[str] = field(default_factory=lambda: ["--continue"])
```

```python
# engine/engine/models.py  (additions)
class StepInput(BaseModel):
    ...
    resume: bool = False  # the prompt continues the step's session: a failed check sent back

class FlowStepInput(BaseModel):
    ...
    checked: bool = False  # the step's `after` checks already ran (`flow_check`): end it on their result

class FlowCheck(BaseModel):
    ok: bool
    why: str = ""        # the failing check and what it printed
    feedback: str = ""   # the prompt that sends it back to the agent
    retries: int = 0     # the process's bound on extra turns
    capped: bool = False # the run's cost cap is reached: no more turns
```

```python
# engine/engine/activities/flows.py  (new activity, beside flow_end; flow_end passes inp.checked to factory_flow.end and,
# when the step failed, appends `ended["outputs"]["note"]` to the run's engine log: `flow_paths(...).log`)
    @activity.defn(name="flow_check")
    async def flow_check(self, inp: FlowStepInput) -> FlowCheck:
        def go() -> FlowCheck:
            with merged(inp.ref, inp.run_id) as project:
                try:
                    done = factory_flow.check(project, inp.run_id, inp.step, attempt=inp.attempt)
                except factory_flow.FlowError as e:
                    raise _flow_error(e) from None
                run = runlog.get(inp.run_id)
                assert run is not None
                cap = project.processes[inp.ref.process].get("limits", {}).get("budget_usd")
                capped = bool(cap) and not done["ok"] and factory_flow.run_cost(run) >= float(cap)
            return FlowCheck(ok=bool(done["ok"]), why=done["why"], feedback=done["feedback"],
                             retries=done["retries"], capped=capped)

        return await asyncio.to_thread(go)
```

```python
# engine/engine/workflows/flow.py  (_drive: replaces the single run_agent_session + flow_end block, from `budget = ...`)
            budget = timedelta(minutes=nxt.budget_minutes)
            agents += 1
            timed_out, problem, prompt, resume = False, "", nxt.prompt, False
            began_at, turns = workflow.now(), 0
            while True:
                left = budget - (workflow.now() - began_at)
                try:
                    session = await workflow.execute_activity(
                        "run_agent_session",
                        StepInput(repo=ref.repo, paths=paths, prompt=prompt, model=nxt.model, edits_rules=nxt.edits_rules,
                                  budget_minutes=max(1, int(left.total_seconds() // 60)), resume=resume),
                        result_type=StepResult, **agent_options(left),
                        summary=f"agent: {prompt.splitlines()[0][:80]}")
                    result = "ok" if session.ok else "failed"  # not ok: the agent ran but could not do its work
                    problem = "" if session.ok else session.message
                except ActivityError as e:
                    result, timed_out = "failed", over_budget(e)
                    problem = str(e.cause or e)[:500]
                if result != "ok":
                    break
                checked = await self._state("flow_check", this, FlowCheck)
                assert isinstance(checked, FlowCheck)
                if checked.ok:
                    break
                turns += 1
                spent_out = budget - (workflow.now() - began_at) < timedelta(minutes=1)
                if turns > checked.retries or checked.capped or spent_out:
                    stopped = ("the run's cost cap is reached" if checked.capped else
                               "the step's time budget is spent" if spent_out else
                               f"{checked.retries} sends back did not satisfy it")
                    result, problem = "failed", f"{checked.why}\n({stopped})"
                    break
                prompt, resume = checked.feedback, True
            await self._state("flow_end", this.model_copy(update={
                "result": result, "timed_out": timed_out, "problem": problem, "checked": result == "ok" or bool(problem)}),
                FlowStepResult)
```

`flow_end` with `checked` true and `result == "failed"` closes the step failed with `problem` as its note and writes it to the
engine log; with `result == "ok"` it runs no checks. A step with no `after` checks: `flow_check` returns ok at once, no extra turn.

## Constraints & Verification

- Names as above; no new module. `workflows/flow.py` stays deterministic: only `workflow.now()` for time, no I/O.
- Errors: a check that fails and no turns left, cap reached or budget spent → step failed, note and log carry the check's name,
  exit code and output plus the reason it stopped; `FlowResult.summary` carries the same when the run ends on that step.
  `limits.check_retries: 0` restores today's behaviour (fail on first failure) but with the reason shown.
- Do not: give the step row's `cause` prose; re-run the checks in `flow_end` after `flow_check`; hard-code `--continue` in
  the engine; name any project's domain.
- Gate: `factory verify` (it runs the root, `runtime/` and `engine/` suites listed by `factory verify --list`).

## Testing Approach

| # | Test | File | Tier | Description |
|---|---|---|---|---|
| 1 | check fails once, passes after feedback | `engine/tests/test_flow_engine.py` | engine, stub agent and clock | second session gets `resume` and the feedback; step ok; one extra turn |
| 2 | check never passes | same | engine | stops after `check_retries` extra turns; failed; note and engine log name the check and output |
| 3 | cost cap reached mid-loop | same | engine | no further turn; reason says the cap |
| 4 | step budget spent mid-loop | same | engine | no further turn; reason says the budget |
| 5 | check passes at once | same | engine | exactly one session |
| 6 | `check` runs actions without closing; `_end(checked=True)` runs none | `tests/test_flow.py` | unit | hooks recorded once per attempt |
| 7 | `_why` keeps the output, bounded | `tests/test_flow.py` | unit | 25 lines, 1500 chars |
| 8 | `agent_argv(resume=True)` appends `resume_args`; `[]` appends nothing | `tests/test_runner.py` (existing `agent_argv` tests) | unit | |
| 9 | `limits.check_retries` validation | `tests/test_sdlc.py` (existing limits tests) | unit | rejects `-1`, `6`, `true` |

Reuse the stub agent and fake clock the existing `test_flow_engine.py` and `test_agent_budget.py` use. Per the testing practice,
write tests 1 and 2 first and see them fail; test 2 doubles as the proof of where the reason was lost (it fails today on the
log and the result).

## Implementation Checklist

1. [x] Add a failing engine test for a failing `after` check (tests 1 and 2) in `engine/tests/test_flow_engine.py`; find where the Desk run page, the inbox and `factory flow show` read a failed step's reason and note it in the build's report.
2. [x] Add `limits.check_retries` to `plugins/factory/sfactory/sdlc.py` and its validation test.
3. [x] Add `[agent] resume_args` to `plugins/factory/sfactory/config.py` and `resume` to `agent_argv`/`agent_invocation` in `plugins/factory/sfactory/runner.py`, with tests.
4. [x] Add `check`, `check_feedback`, the `checked` flag and the longer `_why` to `plugins/factory/sfactory/flow.py`, with unit tests.
5. [x] Add the models to `engine/engine/models.py`; pass `resume` in `engine/engine/activities/agent.py`.
6. [x] Add `flow_check` and the log write to `engine/engine/activities/flows.py`; register it in `engine/engine/activities/__init__.py`.
7. [x] Write the loop in `engine/engine/workflows/flow.py`; make tests 1 to 5 pass.
8. [x] Make the Desk, inbox or run log show the step note where step 1 found they do not (same files, listed in the build's report).
9. [x] Document the two settings in `docs/factory-toml.md` and `docs/factory-sdlc.md`.
10. [x] Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] A step whose `after` check fails once and passes after the agent is sent the check's name and output ends `ok` after one extra turn in the same session (tests 1, 5).
- [ ] A step whose check never passes ends `failed` after exactly `limits.check_retries` extra turns (default 2), and its note, the engine log and `FlowResult.summary` name the check, its exit code and its output (test 2).
- [ ] No extra turn starts once the run's `limits.budget_usd` is reached or the step's budget is spent (tests 3, 4).
- [ ] `flow_end` does not run the `after` checks again after `flow_check` (test 6).
- [ ] The step row's `cause` semantics are unchanged (`tests/test_flow_causes.py` passes untouched).
- [ ] `factory verify` passes.

## Open Questions

- [ ] Where the Desk and inbox read a failed step's reason from was not traced (the task store was not readable in this run). Recommended: build step 1 finds it; if they read only `cause`, show the step's note beside it rather than writing prose into `cause`, because `cause` routes retries.
- [ ] Is `--continue` the right resume for the default client? Recommended: yes for `claude -p` (continues the latest conversation in the worktree, which is one run's); the build verifies with a real call in the box (`factory agent probe`) and falls back to a stored session id only if it does not.
- [ ] The re-prompt re-reads the whole session context (cost). Recommended: accept; it is cheaper than a fresh run and the bound is two.
- [ ] (build) A check's output is kept as its last `TAIL_LINES` (20) lines by `run_action`, so `WHY_LINES` (25) keeps at most 20 in practice. Recommended: raise `TAIL_LINES` to 25 in a follow-up if 20 proves short; the build left it, as the design does not change it.
- [ ] (build) `factory doctor` prints a failed step's note in its table: the longer `_why` now spans lines there too (the design calls this intended). Recommended: accept; `tests/test_doctor.py` now matches the reason across lines.
