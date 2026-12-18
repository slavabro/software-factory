# #365: Script steps report a named outcome and route through exits: a merge conflict gets its own short path

**Design:** awaiting review

## Description

A human step routes by outcome (`exits`); a script step can only say "failed, go back to X" (`on_fail`), whatever the reason. Run e7d0 of #346 went back to Build after the merge approval because `merge-gate` failed with `GATE #364 FIX: merge conflict with main`: Build, Docs, Verify, Complete and the review ran again for a conflict, and the head-bound approval was cancelled. The change: a script block declares the outcome words it can report (`outcomes = ["conflict"]`); the command writes the word into its result file like a summary; the step's `exits` table, the one human steps already use, routes it. `feature-delivery` (and so `quality-fix`, which extends it) routes `conflict` to a short path: merge main, resolve, re-check, push, ask for the merge again.

Prior art, short. Every engine routes on a result: Temporal workflows branch in code on an activity's result or error type ([detecting activity failures](https://docs.temporal.io/encyclopedia/detecting-activity-failures)); Airflow's `BranchPythonOperator` returns the id of the task to follow ([branching](https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/dags.html#branching)); LangGraph's conditional edges map a returned word to a node ([conditional edges](https://langchain-ai.github.io/langgraph/concepts/low_level/#conditional-edges)); Step Functions has `Choice` for a result and `Catch` for a named error, each with a default branch ([error handling](https://docs.aws.amazon.com/step-functions/latest/dg/concepts-error-handling.html), [Choice](https://docs.aws.amazon.com/step-functions/latest/dg/state-choice.html)). The shape here is the common one: a closed set of named results, a table word to next step, a default for the rest. We already have the table (human `exits`); we extend it to a second step kind.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/flow.py` | Modify | The script entry carries `exits` and `outcomes`; `_after` routes a script's result through one table; `_execute` records the reported word; a step reached by an outcome route is "sent back" (feedback, catch-up merge). |
| 2 | `plugins/factory/sfactory/outputs.py` | Modify | `read_outcome(out)`: the `outcome` word of the result file. |
| 3 | `plugins/factory/sfactory/runlog.py` | Modify | `Run.reported(step, word)`: how often the step reported the word (bounds a loop). No schema change. |
| 4 | `plugins/factory/sfactory/sdlc.py` | Modify | `script` accepts `exits`; block key `outcomes`; catalog `script_outcomes`; `exits` validated per kind; `sdlc check` refuses an unknown word. |
| 5 | `plugins/factory/sdlc/catalog.toml` | Modify | `script_outcomes = ["conflict"]`, the closed vocabulary. |
| 6 | `plugins/factory/sdlc/blocks/merge-gate.toml` | Modify | `outcomes = ["conflict"]`; the `does` text says it reports it. |
| 7 | `plugins/factory/sfactory/merge/model.py` | Modify | `Gate.outcome: str = ""`. |
| 8 | `plugins/factory/sfactory/merge/decide.py` | Modify | The conflict `fix(...)` sets `outcome = "conflict"`. |
| 9 | `plugins/factory/sfactory/merge/land.py` | Modify | `bring_current` failing (the forge could not merge the base in) sets `outcome = "conflict"`. |
| 10 | `plugins/factory/sfactory/merge/cli.py` | Modify | `gate` writes `{"summary", "outcome"}` to `$FACTORY_RESULT` when it ends FIX with an outcome. |
| 11 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | `name-in-pr` `exits.ok` jumps the short path; new steps `sync`, `recheck`, `repush`; `merge-gate` `exits.conflict`. |
| 12 | `docs/factory-sdlc.md` | Modify | The script settings row, the catalog row, a short "Outcomes of a script step" paragraph. |
| 13 | `tests/test_script_outcomes.py` | Create | End to end through the real flow runner, plus the routing units. |
| 14 | `tests/test_sdlc.py` | Modify | Validation: unknown word, undeclared word, `exits` on a script. |
| 15 | `tests/test_merge.py` | Modify | The gate reports `conflict`, and the CLI writes it. |

15 files, 11 of them small edits; one cohesive slice, no split. Engine and Temporal: no change (see Decisions).

## Technical Design

### The shape

```
 script block (merge-gate.toml)      outcomes = ["conflict"]            what it CAN report
 command  (factory pr gate)          writes $FACTORY_RESULT {"summary": "...", "outcome": "conflict"}
 runner   (flow._execute)            command failed + word declared  ->  row.result = "conflict"
                                     command failed, no/unknown word ->  row.result = "failed"  (today)
 router   (flow._after)              exits[result]  ->  next | end | step id        (one table)
                                     no entry: ok -> next; failed -> on_fail (today)
```

Routing in `_after`, one table for both kinds. `exits` keys of a script: `ok`, `failed` and the block's declared outcomes. Defaults when the table has no entry: `ok` goes on, `failed` follows `on_fail` exactly as now, so no existing flow changes behaviour and `on_fail` is the default of `exits.failed`, not a second mechanism: `_after` asks one function for the target of a (step, word). A word the step did not declare is never recorded (the runner downgrades it to `failed`), so an unknown outcome is today's failed path.

### Why the word is the row's `result`

A human row already stores its outcome word (`approved`, `changes`) in `steps.result`, a free string; the run store needs no new column, so no store bump (`stores.py`). Readers that mean "the step's work failed" test `result == "failed"` (`runlog.failures`, `transients`, `doctor`, `resumable`); a conflict row is neither a failure of the work to retry nor a transient, which is right: its own counter bounds it (`Run.reported`). A routed word counts against `catalog.max_retries` (5): the sixth `conflict` at the same step ends the run `failed`, so a main that moves faster than the path cannot loop forever.

### The short path

`feature-delivery` order, new steps in bold:

```
open-pr -> name-in-pr --ok--> report-merge -> approve-merge -> release -> merge-gate --conflict--> sync
                 (exits.ok jumps over)                                                               |
          **sync** (agent) -> **recheck** (verify) -> **repush** (open-pr) -> report-merge (next) ---+
```

- `name-in-pr` gets `exits: {"ok": "report-merge"}`: the normal pass jumps over the three steps. This is the only place that needs `ok` in a script's table; it is why `ok` is a key.
- `sync`: block `factory:implement-feature`, `model: sonnet`, `budget_minutes: 30`, `instructions`: resolve the merge conflicts with main and nothing else. It is reached by an outcome route, so it counts as sent back (below): the factory runs the catch-up merge of #362 (`outputs.catch_up`) before it, leaves the conflicts in the tree, tells the agent why in `feedback.md`, and commits what the agent resolved after it. No new block, no new subsystem.
- `recheck`: block `factory:verify`, `on_fail: {"back_to": "sync", "retries": 1}`: the project's gate on the merged tree. A conflict in main's own change that breaks verify goes back to `sync` once, then the run fails.
- `repush`: block `factory:open-pr`, the same inputs as `open-pr` (`hold: "true"` re-holds the PR: the merge gate answers ASK until the approval below). It pushes the new head and updates the PR.
- Then `report-merge` writes the brief and `approve-merge` (`asks: always`, `binds: head`) asks again for the new head; the old yes is bound to the old head and is not reused. `release`, `merge-gate`, `merge` follow as before. `quality-fix` extends `feature-delivery` and skips only `review` and `watch`, so it inherits the whole path unchanged.
- A conflict that reappears (main moved again) goes round again, at most five times.

### A step reached by an outcome route is sent back

`flow._reasons` and `feedback` answer for a step that ran before. A step that never ran but is entered because the row before it ended with a script outcome word is also sent back: `_reasons` takes the previous row's note as the reason (`- Wait for the merge gate: conflict: merge conflict with main`), `sent_back` is true, so `_begin` runs `catch_up` (engine executor only, as today) and the agent is told to resolve what it leaves. The sentence "Read also previous.md and changes.md" is appended only when `reentry_files` is non-empty (a first entry has none).

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where the word lives | `steps.result` of the row, as human outcomes do | No new column: no store version bump. |
| Who names the word | The command writes `"outcome"` in `$FACTORY_RESULT`; the block declares the words it may | Same channel as `summary`; any language can do it; the closed set is checked statically and again at run time. |
| Closed vocabulary | Catalog `script_outcomes = ["conflict"]`; block `outcomes` is a subset; step `exits` keys are `ok`, `failed` or a declared word | Same pattern as `human_outcomes`; `sdlc check` refuses a typo; a project adds words in `.factory.toml [sdlc]` like the other catalog lists. |
| `on_fail` vs `exits.failed` | `on_fail` stays the default of `exits.failed`; both may exist, `exits.failed` wins | Task wording; every shipped flow and the Desk editor (`engine/ops.py`) keep working. Full migration is an open question. |
| Failure only | A word is read only when the command failed (non-zero) | Success needs no word; a passing step that wrote one is ignored. |
| Loop bound | `max_retries` per (step, word) | One existing ceiling, no new setting. |
| Engine | Unchanged | The workflow loops `flow_next` -> `flow_execute` and takes the next step from `flow.advance`; a script that returns not ok already just feeds `advance`. `engine/ops.py` and `desk/pages.py` read `on_fail` and human `exits` by kind and are untouched. The Desk shows a script's exits through `flowgraph` (it already lists any `exits`). If the build finds the workflow stops on a not-ok script before asking `advance`, that is the one unavoidable engine change: stop and report. |
| Short path placement | Steps after `name-in-pr`, jumped by `exits.ok` | The flow is a list; a loop back to a step that is later in the list needs a skip, and a one-line `exits.ok` is the least thing that does it. |

### Code Examples

```python
# plugins/factory/sfactory/outputs.py: next to read_result
def read_outcome(out: Path) -> str:
    """The outcome word a script step left in its result file ("" when none, or the file is not the agreed shape)."""
    try:
        data = json.loads(result_path(out).read_text())
    except (OSError, ValueError):
        return ""
    word = data.get("outcome", "") if isinstance(data, dict) else ""
    return word if isinstance(word, str) else ""
```

```python
# plugins/factory/sfactory/runlog.py: in Run, beside failures()
    def reported(self, step: str, word: str) -> int:
        """How many times the step ended with this outcome word."""
        return sum(s.step == step and s.result == word for s in self.steps)
```

```python
# plugins/factory/sfactory/flow.py: entry (the script branch of _entry) gains the table and the words
    elif block.kind == "script":
        commands = list(block.run) or list(getattr(project.cfg, block.run_from, None) or []) if block.run_from or block.run else []
        entry.update(commands=commands, run_from=block.run_from, on_fail=value.get("on_fail", "stop"), announce=value.get("announce", ""),
                     transient_exits=list(value.get("transient_exits", [])),
                     transient_retries=value.get("transient_retries", 0),
                     exits=dict(value.get("exits", {})), outcomes=list(block.outcomes))
```

```python
# plugins/factory/sfactory/flow.py: _after. The human branch and the script branch share _go; replaces the
# `if kind == "human"` block through the end of the function.
    if kind == "human":
        target = (entry.get("exits") or {}).get(result, "next" if result == "approved" else "end")
        return _go(order, last.step, target, "ok" if result == "approved" else result)
    routes = entry.get("exits") or {}
    if result == "ok":
        return _go(order, last.step, routes.get("ok", "next"), "ok")
    if last.cause == runlog.TRANSIENT:  # the world failed, not the work: the same step again, never back to earlier work
        return last.step if run.transients(last.step) <= entry.get("transient_retries", 0) else ("end", "failed")
    if kind == "script":
        if result in routes and result != "failed":  # a reported outcome: the table says where, bounded
            if run.reported(last.step, result) > max_reported:
                return ("end", "failed")
            return _go(order, last.step, routes[result], "failed")
        on_fail = entry.get("on_fail", "stop")
        if "failed" in routes:  # exits.failed overrides on_fail's target, with its retries (1 when on_fail names none)
            retries = on_fail.get("retries", 1) if isinstance(on_fail, dict) else 1
            return _go(order, last.step, routes["failed"], "failed") if run.failures(last.step) <= retries else ("end", "failed")
        if isinstance(on_fail, dict):
            return on_fail["back_to"] if run.failures(last.step) <= on_fail.get("retries", 1) else ("end", "failed")
        if on_fail == "continue":
            return _following(order, last.step) or ("end", "ok")
    return ("end", "failed")


def _go(order: list[str], step: str, target: str, ended: str) -> str | tuple[str, str]:
    """An exit's target: `end` (the run ends `ended`), `next`, or a step id."""
    if target == "end":
        return ("end", ended)
    return (_following(order, step) or ("end", "ok")) if target == "next" else target
```

`_after` takes one more parameter, `max_reported` (the catalog's `max_retries`), passed by `advance` beside `sleep_retries`. The `ok` branch above replaces the existing `if result == "ok": return _following(...)` line (the human branch returns first, so human steps are unaffected).

```python
# plugins/factory/sfactory/flow.py: _execute, the end of the function (replaces its last runlog.end call)
    ok, found = _close_outputs(project, run, row, entry, ok, problem or ("" if ok else _why(results)))
    word = "" if ok else outputs.read_outcome(outputs.folder(run.id, step, row.attempt))
    word = word if word in entry.get("outcomes", ()) else ""  # an undeclared word is the failed path
    runlog.end(run_id, "ok" if ok else word or "failed", cause="" if ok or word else cause(entry, results))
    return {"step": step, "ok": ok, "result": "ok" if ok else word or "failed", "hooks": results, "outputs": found,
            "announce": entry.get("announce", "") if ok else "",
            "events": outputs.read_events(outputs.folder(run.id, step, row.attempt)) if ok else []}
```

```python
# plugins/factory/sfactory/flow.py: _reasons, the first lines (a step that never ran, entered by an outcome route)
    rows = [r for r in run.steps if r.ended]
    mine = [i for i, r in enumerate(rows) if r.step == entry["id"]]
    if not mine:
        kinds = {e["id"]: e for e in plan(project, run.process)}
        prev = rows[-1] if rows else None
        said = next((str(o.get("note") or "").strip() for o in runlog.outputs(run.id) if prev and o["seq"] == prev.seq), "")
        if prev and prev.result in (kinds.get(prev.step) or {}).get("outcomes", ()):
            return [f"- {kinds[prev.step]['name']} reported `{prev.result}`" + (f": {said[:700]}" if said else "") + "."]
        return []
```

`feedback` returns "" only when `not mine and not why` (it already has `why`); `context` appends the previous.md sentence only when `reentry_files(run, entry, attempt)` is non-empty. `_reasons`'s final loop also names a routed outcome row of a step that ran before (`r.result` in that step's `outcomes`), like `failed`.

```python
# plugins/factory/sfactory/merge/cli.py: in the `gate` branch, after `code` is known (both arms)
        if g.outcome and os.environ.get("FACTORY_RESULT"):
            Path(os.environ["FACTORY_RESULT"]).write_text(json.dumps({"summary": " ".join(g.reasons) or g.fix,
                                                                       "outcome": g.outcome}))
        return code
```

```python
# plugins/factory/sfactory/merge/model.py: Gate gains a field (beside `fix`)
    outcome: str = ""  # a named reason a FIX step may route on (the catalog's script_outcomes): "conflict"
```

```python
# plugins/factory/sfactory/merge/decide.py: the conflict branch (around line 116); fix() sets g.verdict and g.fix
    if pr.mergeable == "CONFLICTING":
        g = fix(f"merge conflict with {base}",
                f"Merge origin/{base} into the branch, resolve the conflicts, run the project's checks, push.")
        g.outcome = "conflict"
        return g
```

```python
# plugins/factory/sfactory/merge/land.py: bring_current, after the FIX is set
    g.outcome = "conflict"
```

```toml
# plugins/factory/sdlc/catalog.toml: after human_outcomes
script_outcomes = ["conflict"]                # the words a script step may report (a block's `outcomes`, a step's `exits`)
```

```toml
# plugins/factory/sdlc/blocks/merge-gate.toml: one added line, and the end of `does`: " Reports `conflict` when the branch conflicts with the base, so a flow can take a short path."
outcomes = ["conflict"]
```

```python
# plugins/factory/sfactory/sdlc.py
KIND_SETTINGS["script"] = frozenset({"on_fail", "announce", "env", "makes", "inputs", "transient_exits",
                                     "transient_retries", "exits"})
BLOCK_KEYS = frozenset({..., "outcomes"})   # the existing set, plus "outcomes"
# Catalog: a field `script_outcomes: list[str]`, read like human_outcomes (add it to `lists`, the constructor, and the
# catalog.toml above). Block: a field `outcomes: list[str]`, read from the block's TOML; each word must be in
# catalog.script_outcomes (block problem: "outcomes: `x` is not one of conflict").

# _setting_problems, key == "exits": the allowed words depend on the kind
        allowed = catalog.human_outcomes if kind == "human" else ["ok", "failed", *catalog.script_outcomes]
        found = [f"exits: `{o}` is not an outcome ({', '.join(allowed)})" for o in value if o not in allowed]

# _step_problems, after the settings loop: a script step routes only what its block reports
    if kind == "script":
        found += [f"exits: `{o}` is not reported by block `{ref}` (it reports {', '.join(block.outcomes) or 'nothing'})"
                  for o in (step.get("exits") or {}) if o not in ("ok", "failed") and o not in block.outcomes]
```

The `ids` line (`exits` checks its targets against `top_ids`) already covers a script's `exits` targets.

```json
// plugins/factory/sdlc/flows/feature-delivery.json: name-in-pr gains exits; three steps follow it; merge-gate gains exits
{"id": "name-in-pr", "block": "factory:task-name-in-pr", "description": "Name the task in the PR: merging closes it",
 "exits": {"ok": "report-merge"}},
{"id": "sync", "block": "factory:implement-feature", "stage": "Land", "description": "Merge main and resolve the conflict",
 "model": "sonnet", "budget_minutes": 30,
 "instructions": "The branch conflicts with main. The factory has merged main into the tree and left the conflicts: resolve them keeping both sides' intent, change nothing else, and do not commit."},
{"id": "recheck", "block": "factory:verify", "description": "The project's gate on the merged tree",
 "on_fail": {"back_to": "sync", "retries": 1}},
{"id": "repush", "block": "factory:open-pr", "description": "Push the merged branch, held for you again",
 "inputs": {"body": {"from": "gate", "file": "review-gate.md"}, "hold": "true"}},
...
{"id": "merge-gate", "block": "factory:merge-gate", "description": "Wait for the merge gate: CI green on the exact head",
 "inputs": {"wait_minutes": "40"}, "on_fail": {"back_to": "build", "retries": 1}, "exits": {"conflict": "sync"}}
```

### Constraints & Verification

- Names: `outputs.read_outcome`, `runlog.Run.reported`, `flow._go`, `Gate.outcome`, catalog `script_outcomes`, block key `outcomes`. No new module.
- Unknown word: a block or step naming a word outside `script_outcomes`, a step routing a word its block does not report, and `exits` targets that are not steps (or `next`/`end`) are refused by `sdlc check`. At run time a word the block did not declare is recorded `failed`.
- A passing command's `outcome` is ignored. A result file that is not JSON gives no word (today's note path stays).
- A flow with no `exits` on a script behaves exactly as before; no shipped flow other than `feature-delivery` changes (`task-intake`, `design-to-main`, `doctor`, the process JSONs keep `on_fail`).
- Do not change `runlog.SCHEMA`, `stores.py`, `engine/` or `runtime/`.
- Do not name a project's paths, people or words in code; `conflict` is a git word, in the catalog.
- The gate: `factory verify`, which runs the unit tests, `skillcheck --strict`, the OS check and the plugin validation.

## Testing Approach

| # | Test | File | Tier | Description |
|---|------|------|------|-------------|
| 1 | End to end: a real conflict takes the short path and asks again | `tests/test_script_outcomes.py` | integration (real flow runner, temp run log, real git repo and worktree) | See below. No mocks of `flow`, `runlog`, `outputs` or git. |
| 2 | Routing table: a declared word routes; `ok` jump; `exits.failed` over `on_fail`; unknown word is `failed`; loop ends `failed` after `max_retries` | `tests/test_script_outcomes.py` | unit | Through `flow.advance` on a real run log. |
| 3 | A shipped flow keeps its behaviour | `tests/test_script_outcomes.py` | unit | `verify` failing with `on_fail.back_to` goes back, `retries` ends it, `continue` goes on: the three `on_fail` forms through `_after`. |
| 4 | A conflict row sends the next agent step "back" (feedback and catch-up) | `tests/test_script_outcomes.py` | integration | `sync` is told why; the tree holds the conflict markers `catch_up` leaves. |
| 5 | `feature-delivery` and `quality-fix` both plan the conflict route | `tests/test_script_outcomes.py` | unit | `flow.plan` of each: `merge-gate` exits `conflict -> sync`; `name-in-pr` exits `ok -> report-merge`; `sdlc check` is clean. |
| 6 | Validation | `tests/test_sdlc.py` | unit | Unknown word in `outcomes`; `exits` word the block does not report; `exits` on a human step unchanged; a bad target. |
| 7 | The gate reports `conflict` and writes it | `tests/test_merge.py` | unit | `decide` on a CONFLICTING PR gives FIX with `outcome == "conflict"`; `bring_current` failing too; the CLI writes `$FACTORY_RESULT`; red CI gives no outcome. |

**Test 1 in detail** (a temp repo from `make_project` with its bare origin, an `executor="engine"` run with a worktree, as `tests/test_reentry.py` does; no model, no forge, no paid call). A test flow: `work` (agent), `check` (script, block declares `outcomes = ["conflict"]`, `exits {"conflict": "sync", "ok": "ask"}`, command: a real `git merge --no-commit --no-ff origin/main` probe that, on conflict, aborts it, writes `{"outcome": "conflict"}` to `$FACTORY_RESULT` and exits 1), `sync` (agent), `recheck` (script), `repush` (script, `git push`), `ask` (human, `binds: head`, `asks: always`). Steps: (1) `work` edits `a.txt` and ends ok; main on origin edits the same line. (2) `flow.execute("check")` ends with result `conflict`, not `failed`; `advance` names `sync`. (3) `flow.begin("sync")` runs the real catch-up merge: `git status` shows `a.txt` unmerged; the context says `check reported conflict`; the test resolves the file, `flow.end("sync", "ok")` commits the merge (a merge commit with two parents). (4) `recheck`, `repush` run; `advance` names `ask`; the human step is asked again: the previous approval row (given before, at the old head) has a different `basis` than `version(run)` now, and `advance` returns the ask rather than passing it. (5) The same run with a command that fails with no word ends `failed` and takes `on_fail`. (6) Each of the five conflicts in a row ends the sixth `failed`. Reuse `Base`, `make_project`, `git`, `SHOP` from `tests/test_flow.py`, and `Engine` from `tests/test_reentry.py`.

## Implementation Checklist

1. Add `script_outcomes = ["conflict"]` to `plugins/factory/sdlc/catalog.toml`.
2. Modify `plugins/factory/sfactory/sdlc.py`: the `Catalog` field, the block key and field `outcomes`, `exits` in the script `KIND_SETTINGS`, the per-kind `exits` words and the block check.
3. Add `Run.reported` to `plugins/factory/sfactory/runlog.py`.
4. Add `read_outcome` to `plugins/factory/sfactory/outputs.py`.
5. Modify `plugins/factory/sfactory/flow.py`: the script entry, `_go`, `_after` (and its caller `advance`), `_execute`, `_reasons`, `feedback`, `context`.
6. Add `Gate.outcome` in `plugins/factory/sfactory/merge/model.py`; set it in `decide.py` and `land.py`; write it in `cli.py`.
7. Modify `plugins/factory/sdlc/blocks/merge-gate.toml`: `outcomes` and the `does` sentence.
8. Modify `plugins/factory/sdlc/flows/feature-delivery.json`: the `exits`, three steps.
9. Modify `docs/factory-sdlc.md`: script settings row (`exits`, `outcomes`), the catalog table row, one paragraph on outcomes and the conflict path, and the `feature-delivery` step list.
10. Create `tests/test_script_outcomes.py` (tests 1 to 5); add the cases to `tests/test_sdlc.py` and `tests/test_merge.py`.
11. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `plugins/factory/sdlc/catalog.toml` has `script_outcomes`; `sdlc check` refuses a block `outcomes` word, or a script step's `exits` word, outside it or outside the block's `outcomes` (`tests/test_sdlc.py`).
- [ ] `flow._after` has one routing table for human and script steps; a failing script that reports a declared word goes to its `exits` target; any other failure takes `on_fail` as before (`tests/test_script_outcomes.py` 2 and 3).
- [ ] A reported word is the step row's `result`; `runlog.SCHEMA` and `stores.py` are unchanged; `engine/` and `runtime/` are unchanged.
- [ ] `factory pr gate` on a conflicting PR exits 1 and writes `outcome: conflict` to `$FACTORY_RESULT`; red CI or a missing review block writes none (`tests/test_merge.py`).
- [ ] In `feature-delivery` and `quality-fix`, a conflict at `merge-gate` runs `sync`, `recheck`, `repush`, then `report-merge` and `approve-merge`; the earlier steps (`build`, `docs`, `verify`, `complete`, `gate`) do not run again (end to end test).
- [ ] The head-bound approval is asked again after the merge: the run stops at `approve-merge` with the new head, and the old decision is not reused (end to end test).
- [ ] Five conflicts in a row end the run `failed`, not a loop.
- [ ] Every existing flow and test passes unchanged.
- [ ] `docs/factory-sdlc.md` documents the outcome words, the table and the short path.

## Open Questions

- [ ] Migrate `on_fail` into `exits.failed` completely (one spelling in every flow, the Desk editor `engine/engine/ops.py`, `flowgraph`, `callflow`)? Recommended: not in this task, because `on_fail` also carries `retries` and `continue`, the Desk edits it, and it touches the engine; here `on_fail` is the default of `exits.failed` through one router, which is the single mechanism the task asks for. Do it as a follow-up if the principal wants one spelling.
- [ ] Should the conflict path run `sync` as an agent, or ask a person? Recommended: an agent on `sonnet` with the factory's own merge before it, because a conflict is mechanical; the review after (`recheck`, CI, and the approval you give on the new head) still gates it.
- [ ] Should `recheck` also re-run the review gate on the merged tree? Recommended: no; verify and CI run on it, and the approval shows the diff; a larger conflict can be sent to Build by the person with `changes`.
- [ ] Is five repeats of `conflict` the right ceiling? Recommended: yes, it is the catalog's existing `max_retries`; a separate setting is not worth a knob.
