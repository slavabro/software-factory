# #365: Script steps report a named outcome and route through exits: a merge conflict gets its own short path

**Design:** reviewed

## Description

A human step routes by outcome (`exits`); a script step can only say "failed, go back to X" (`on_fail`), whatever the reason. Run e7d0 of #346 went back to Build after the merge approval because `merge-gate` failed with `GATE #364 FIX: merge conflict with main`: Build, Docs, Verify, Complete and the review ran again for a conflict, and the head-bound approval was cancelled. The change: a script block declares the outcome words it can report (`outcomes = ["conflict"]`); the command writes the word into its result file beside its summary; the step's `exits` table, the one human steps already use, routes it. `feature-delivery` (and so `quality-fix`, which extends it) routes `conflict` to a short path; `design-to-main`, which builds nothing, keeps its own route back to Design: merge main, resolve, re-check, push through the existing `open-pr` step, ask for the merge again.

Prior art, short. Every engine routes on a result: Temporal workflows branch in code on an activity's result or error type ([detecting activity failures](https://docs.temporal.io/encyclopedia/detecting-activity-failures)); Airflow's `BranchPythonOperator` returns the id of the task to follow ([branching](https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/dags.html#branching)); LangGraph's conditional edges map a returned word to a node ([conditional edges](https://langchain-ai.github.io/langgraph/concepts/low_level/#conditional-edges)); Step Functions has `Catch` for a named error with a default branch ([error handling](https://docs.aws.amazon.com/step-functions/latest/dg/concepts-error-handling.html)). The shape here is the common one: a named cause of a failure, a table word to next step, a default (`on_fail`) for the rest. We already have the table (human `exits`) and a named failure cause (`transient`, routed to the same step); we extend both by one word kind, not a new mechanism.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/flow.py` | Modify | The script entry carries `exits` and `outcomes`; `_after` routes a script's `ok` and its named cause through the `exits` table (shared `_go` with the human branch); `cause()` names a failed row's cause, a declared word among them; a step first entered by such a route counts as sent back (feedback, catch-up merge); `_first`: a run starts on the first step of the normal pass; `_sends_back` and `catches_up` (one round per row that sends the run back). |
| 2 | `plugins/factory/sfactory/outputs.py` | Modify | `read_outcome(out)`: the `outcome` word of the result file. |
| 3 | `plugins/factory/sfactory/runlog.py` | Modify | `Run.caused(step, cause)`: how often the step failed with this cause; `transients` becomes `caused(step, TRANSIENT)`; the `StepRow.cause` comment and the `failures` docstring say a cause is a runlog name or a word the step's block reports; the three cause words come from `causes.py` (re-exported, so `runlog.TRANSIENT` reads as before). No schema change. |
| 3b | `plugins/factory/sfactory/causes.py` | Create | The run log's three cause words (`transient`, `resumed`, `engine`), so `sdlc` refuses them as outcome words without importing the run store. |
| 4 | `plugins/factory/sfactory/sdlc.py` | Modify | Block key and field `outcomes`; `exits` allowed on a script; `exits` words checked per kind (human: the catalog's outcomes; script: `ok` and its block's `outcomes`, naming the block that runs when it is a replacement); no script `exits` in a default; the step key `side` (any kind, a call; refused on a parallel group); `following` (the one owner of "the next step"); `side_pruned` (per side path: a path that cannot run here left out whole, one note per path a step routes to, the steps left out); `lap_problems` on `following`, only for a lap through a side step or a script's `exits.ok`; `_dangling` ignores a side step's references; `apply_patch` drops the routes to a side step a patch skips (said by `resolve_patch_flows` as a warning) and `diff_to_patch` does not write that drop back; `process_problems` checks a side step left out for what it says; `check` warns of each route dropped once, naming every flow it is true of; `plan` numbers the normal pass and marks a side step. |
| 4b | `plugins/factory/sfactory/callflow.py` | Modify | `expand` (what every reader of a flow's steps reads) returns `side_pruned`'s steps, notes and the steps left out; a call's `side` makes its steps side steps (refused when the called flow has a parallel group). |
| 4c | `plugins/factory/sfactory/ui/flowgraph.py`, `ui/html.py` | Modify | `Node.side` and `Node.branch`: the Desk's flow picture leaves side steps off the line and out of the numbering, and draws a side path off the step that routes to it (`ol.fc-side`); its loops back are said from that step's number. |
| 5 | `plugins/factory/sdlc/blocks/merge-gate.toml` | Modify | `outcomes = ["conflict"]`; the `does` text says it reports it. |
| 6 | `plugins/factory/sfactory/merge/model.py` | Modify | `Gate.outcome: str = ""`. |
| 7 | `plugins/factory/sfactory/merge/decide.py` | Modify | The `CONFLICTING` `fix(...)` sets `outcome = "conflict"`. |
| 8 | `plugins/factory/sfactory/merge/cli.py` | Modify | `gate` writes `{"summary", "outcome"}` to `$FACTORY_RESULT` when the gate has an outcome. |
| 9 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | New side steps `sync` (with `design_decision` and instructions that keep it to the open merge) and `recheck`; `merge-gate` `exits.conflict`. `name-in-pr` is unchanged. |
| 10 | `plugins/factory/sdlc/flows/design-to-main.json` | Modify | Its patch skips `sync` and `recheck` and removes `merge-gate`'s `exits` (`null`): a conflict keeps going back to Design, as now. |
| 11 | `docs/factory-sdlc.md` | Modify | The script settings row (`exits`), the block key `outcomes`, a short "Outcomes of a script step" paragraph, side steps (what enters one, what is left out, the plan's mark), a call's `side`, the `feature-delivery` step list, and what a patch that drops the path's steps gets. |
| 12 | `tests/test_script_outcomes.py` | Create | End to end through the real flow runner on a real git conflict, plus the routing units. |
| 13 | `tests/test_sdlc.py` | Modify | Validation: a word the block does not report, a bad `outcomes` shape, `exits` on a human step unchanged. |
| 14 | `tests/test_merge.py` | Modify | The gate reports `conflict`, and the CLI writes it. |
| 15 | `tests/test_delivery_flow.py`, `tests/test_callflow.py` | Modify | The shipped step ids gain `sync` and `recheck`; the library-expansion test's project states `[verify] commands`, so every side step can run there. |
| 16 | `tests/test_flowgraph.py`, `tests/test_design_system.py` | Modify | The graph model of a side path (unnumbered, a branch of its route, a stage that opens with one) and its drawing. |

20 files; one cohesive slice, no split. Engine and Temporal: no change (verified, see Decisions); the Desk's picture changes in `sfactory/ui` only.

## Technical Design

### The shape

```
 script block (merge-gate.toml)      outcomes = ["conflict"]                 what it CAN report
 command  (factory pr gate)          writes $FACTORY_RESULT {"summary": "...", "outcome": "conflict"}
 runner   (flow._execute)            commands failed + word declared + routed by exits
                                                              ->  row: result "failed", cause "conflict"
                                     any other failure        ->  row: result "failed", cause as today
 router   (flow._after)              ok        -> exits.ok, else next
                                     transient -> the same step (today)
                                     a cause in exits -> exits[cause], at most catalog max_retries times
                                     any other failure -> on_fail (today)
```

One table (`exits`) for both kinds; `on_fail` stays the route of a plain failure, unchanged. The script's `exits` keys are `ok` and the words its block declares; nothing else. A word becomes the row's cause only when the block declares it **and** the step's `exits` route it; any other word (undeclared, or declared with no exit at this step) is never recorded, so that failure is today's plain one. Why: `Run.failures` skips a row with a cause, so a recorded word with no exit would be taken by `on_fail.back_to` without ever counting against its `retries`: `design-to-main`, which removes `merge-gate`'s `exits`, would go back to Design on every conflict without bound. Unrecorded, it is a plain failure that `on_fail` takes and counts, exactly as today.

### Why the word is the row's `cause`, not its `result`

The run store already has `steps.cause`: "why a failed step failed, when it was not the work" (`transient`, `engine`, `resumed`). A conflict is exactly that: the work is fine, the base moved. So the row stays `result = "failed"` and only `cause` names the word. Every reader of `result == "failed"` stays right with no change: `runlog.why` ("step `merge-gate` failed: merge conflict with main"), `resumable` and `reruns`, `doctor`, `reports/fill.py` ("Failed at ..."), the Desk's `RESULT_MARKS` (a step row shows Failed, not an unknown word). `Run.failures` already skips a row with a cause, so a conflict does not use up `merge-gate`'s `on_fail.retries`. No new column, no new value of `result`: no store bump (`stores.py`; runs are pinned to their build, so an older build never reads the new cause).

The loop bound reuses the transient counter: `transients(step)` is generalised to `caused(step, cause)`. A routed word counts against `catalog.max_retries` (5): the sixth `conflict` at the same step ends the run `failed`. Each round also asks the person again (`approve-merge`), so the bound is a backstop.

### The short path

`feature-delivery` order, new steps in bold:

```
... gate -> open-pr -> name-in-pr -> report-merge -> approve-merge -> release -> merge-gate -> merge
                  (a pass goes on past the side steps sync, recheck)                |
                                                                         --conflict--> **sync**
  **sync** (agent, side) -> **recheck** (verify, side) --ok--> open-pr -> name-in-pr -> report-merge -> ...
```

- `sync` and `recheck` are **side steps** (`"side": true`; a run never starts on one, `flow._first`): a pass from a step of the normal pass goes on past them (`sdlc.following`, the one owner of "the next step": `flow._following`, `lap_problems` and the plan read it); the run enters one only by a route (`exits`, `on_fail.back_to`), or by a pass of the side step before it (side steps in a row are one path: `sync`, an agent with no `exits`, passes on to `recheck`). `name-in-pr` needs no `exits`, so a step a project inserts after it runs on the normal pass.
- What runs (`callflow.expand`, through `sdlc.side_pruned`) works per side path (a run of side steps in a row; a parallel group is never one) and leaves a whole path out, with one reason: a step on it needs an unset project setting, or routes to a step the flow lacks or into another side path; its last step's pass has no `exits.ok`/`exits.approved` saying where the path goes (onto the normal pass: a patch that skips `recheck`, or inserts a normal step after `sync`, would otherwise commit a merge it never pushes; off the end of the flow: a failure routed there would end the run ok); or nothing on the normal pass routes to it (silently); a patch that skips a side step drops the routes to it the same way (`apply_patch`), so `skip: ["sync"]` starts and a conflict is a plain failure; a route to a step left out is dropped (the word is a plain failure again, `on_fail` takes it, as before #365), and so is a route a replacing block cannot take because it does not report the word. So a project patch that passed `check` before stays valid: no `[verify] commands` (the recheck cannot run), the PR steps skipped (the recheck routes to `open-pr`), the merge gate skipped (nothing routes to `sync`), or the gate replaced by a block with no `outcomes`: each runs without the path, as before, and `check` warns of the cases a person may want to know of. A route from the normal pass to a step the flow does not have stays an error. The prune is applied where steps are read, not written into `project.processes`, so the Desk's editor and `detach` never bake it into a patch file.
- `sync`: block `factory:implement-feature`, `model: sonnet`, `budget_minutes: 30`, `inputs: {"design_decision": {"decision": "approve"}}` (the skill requires it), `instructions`: resolve the open merge and nothing else, fix no other finding, do not run `factory verify` (recheck runs the gate); the instructions override the skill's re-run section. It is entered by an outcome route, so it counts as sent back (below): in the engine the factory runs the catch-up merge of #362 (`outputs.catch_up`) before it and leaves the conflicts in the tree; the agent is told why in its context; `_close_outputs` commits the resolved merge after it (`outputs.commit` refuses while a conflict marker is left, so the step fails rather than commit markers).
- `recheck`: block `factory:verify`, `exits: {"ok": "open-pr"}`, `on_fail: {"back_to": "sync", "retries": 1}`: the project's gate on the merged tree, then back to the existing push. `on_fail.retries` counts the step's failures over the whole run (`Run.failures`), every conflict round together: a second red recheck in any round ends the run failed.
- `open-pr` and `name-in-pr` run again, unchanged: `open-pr` re-holds the PR before it pushes (`delivery.open_pr`: `hold` on an open PR adds the label first), pushes the new head and rewrites the PR body from the run's record; `name-in-pr` puts the closing reference back (it is idempotent). A separate push step would have rewritten the body and lost that reference.
- Then `report-merge` writes the brief and `approve-merge` (`asks: always`, `binds: head`) asks again; the new answer records the new head as its `basis`. `release` and `merge` `require` the approval, and `unmet` refuses an approval whose `basis` is not the head now, so the old yes cannot be used. `release`, `merge-gate`, `merge` follow as before. `quality-fix` extends `feature-delivery` and skips only `review` and `watch`, so it inherits the whole path. `design-to-main` also extends it but builds nothing and skips `verify`: its patch skips `sync` and `recheck` and sets `merge-gate`'s `exits` to `null`, so its `on_fail: back_to design` still takes a conflict, as today (`name-in-pr`'s `exits.ok` there just goes to the next step).
- A conflict that reappears (main moved again) goes round again; the second time `sync` ran before, and the existing re-entry rule names the `merge-gate` failure.
- The catch-up merge (#362) runs before a sent-back agent step only when it is the round's first agent step (no agent step has begun since the last row that sent the run back: `flow.catches_up`). A row sends the run back by one rule (`flow._sends_back`, read by `_reasons` too): a person's changes, a rejection, a failure, but not one that runs the same step again (the world's `transient`, the engine's `engine`, a step a person `resumed`) nor one `on_fail: continue` goes past; so a transient failure, or a resume of a step that failed, after the round's push starts no new round. An agent step skipped for its `when` has not begun the round. In the conflict round that is `sync`; `report-merge`, which comes after the round's push, is still told why it runs again but gets no merge, which would have been committed and not pushed, leaving the approval bound to a head the PR does not have.

### A step first entered by an outcome route is sent back

`flow._reasons` answers only for a step that ran before; `sent_back` (and so the engine's catch-up merge in `_begin`) depends on it. One addition: a step that never ran, entered right after a row that failed with a cause its step's `exits` route, gets that row as its reason (`- Wait for the merge gate failed: merge conflict with main.`). A route target whose `when` is unset is skipped, and its `skipped` row then stands between the failure and the step after it, so that step runs as a first entry, not as sent back. Nothing else changes: `feedback` keeps its heading ("This step runs again. What sent it back:", the words the agent skills key their re-run section on), and `context` adds the `previous.md`/`changes.md` sentence only when `reentry_files` is non-empty (a first entry has none).

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where the word lives | `steps.cause` of a failed row | The column already means "why it failed, when not the work"; every `result == "failed"` reader stays right; no store bump. Putting it in `result` would have made `runlog.why`, `reports/fill.py`, `doctor` and the Desk's step marks miss or mislabel the row. |
| Who names the word | The command writes `"outcome"` in `$FACTORY_RESULT`; the block declares the words it may; the step's `exits` decides whether one is a cause here | Same channel as `summary`; any language can do it. The block's list is the only declaration: `sdlc check` holds a step's `exits` to it. The runner records a word only when the step routes it: an unrouted cause would escape `on_fail`'s retry count (`Run.failures` skips a row with a cause), so `design-to-main`, with no `exits` on `merge-gate`, would loop back to Design without bound. |
| Vocabulary | No catalog list | The block that runs the command owns its words; a project block declares its own. A second, catalog-wide list would add a place to keep in step and catch nothing the block check does not. |
| `on_fail` | Unchanged: the route of a failure with no routed cause | No `exits.failed` alias: one spelling per route. Folding `on_fail` into `exits` everywhere is an open question, not this task. |
| Failure only | A word is read only when the step's commands failed (non-zero) | Success needs no word; a passing step that wrote one is ignored, and so is one whose commands passed but that failed after them (a file it `makes` missing): that is the work's failure, which `on_fail` counts. |
| A lap of passes | `sdlc check` refuses steps that lead back round to themselves when each passes (next, a script's `exits.ok`) with no human step that always asks in the lap, only when the lap runs through a side step or a script's `exits.ok` | A script's `ok` exit may point backward, and nothing counts passes: a patch that put `recheck` on the normal pass would run `open-pr`, `name-in-pr`, `recheck`, `open-pr` for ever, paid, with no person. A failure's way back is bounded and a person's answer is a person's; a static check of the one unbounded edge is the least that closes it, with no run-time counter. A lap of a person's own routes (one with `when`, or asking until trusted) passed `check` before #365 and is the flow author's: checking it would refuse flows that were valid. |
| A side path that runs off its end | Left out with a warning naming why, its routes dropped (the conflict is a plain failure, `on_fail`, as before) | The smallest sound rule: a project patch that skips `recheck` or inserts after `sync` keeps running as it did before #365, never with an unpushed merge; refusing it would have been the one way such a patch is refused outright, for a step the factory added. |
| A side path that runs off the end of the flow | Left out the same way: its last step's pass must say where the path goes even when no step follows | Falling off the end ends the run ok, so a failure routed to the path (work fails, fix runs) would end in a successful run that never reached the steps after the route. |
| What `side_pruned` reasons about | The side path (a run of side steps in a row), one pass, one reason per path, one warning per path a step routes to | The earlier per-step fixpoint (~100 lines) said the same thing less plainly. A route from one side path into another leaves the routing path out (new: before, it was followed); no shipped flow or consumer pattern has one, and a path is easier to read when it ends on its own route. |
| `side` on a parallel group, or a side call to a flow with one | Refused by `check` with its own message | Its steps were made side steps but a route named the group's id, which the runner has no step for (a crash). Kept to single steps: a group on a side path is a need nobody has. |
| Where a run starts | The first step of the normal pass (`flow._first`) | A side step first in the list would have run before anything routed to it. One line in the runner, smaller than a new `check` rule. |
| A failure that runs the same step again | `transient`, `engine` and `resumed` send nothing back (`_sends_back`); a skipped agent step begins no round (`catches_up`) | A resume after a step failed after the round's push would otherwise merge main after the push, under an approval bound to the pushed head; a step skipped for its `when` did no work on the branch. |
| An error that names a side step left out | Said plainly, with no added text (`_left_out_said` cut) | The warning of the path left out already says why; rewriting error texts by pattern was a second owner of that reason. |
| A side step a patch skips | Its routes are dropped where the patch is applied, with a warning | `skip: ["sync"]` otherwise left `merge-gate exits.conflict` naming no step: an error in `check` and a crash at `run start`. `diff_to_patch` computes the diff against the base with those routes dropped, so the Desk never writes the drop back as a `set`. |
| The Desk's picture | `flowgraph.Node.side`/`branch`, drawn by `ui.flowchart` | Side steps were drawn inline and numbered ("back to 13"); now they are off the line, unnumbered, a branch of the step that routes to them. In `sfactory/ui` only: `engine/` reads the same model. The step panel's "n of N" (`engine/engine/desk/pages.py place_html`) and the editor's earlier steps for `inputs.from` (`engine/engine/ops.py`) still count side steps: engine code, left for a follow-up ([#379](https://github.com/slavabro/software-factory/issues/379)). |
| A script's `exits` as a default | Refused in a script block's `defaults` and the catalog's `[defaults.script]` | Its targets are the flow's steps and its words are checked per step against the block; a default could be checked for neither. |
| Loop bound | `catalog.max_retries` per (step, cause), through the generalised transient counter | One counter, one existing ceiling, no new setting. |
| Which gate failure is `conflict` | Only `decide`'s `mergeable == "CONFLICTING"` | `land.bring_current` fails for any forge error (auth, network); naming those `conflict` would send them to an agent. A conflicting PR is caught by `decide` before `bring_current` runs. |
| Short path | `sync` and `recheck`, then the existing `open-pr` and `name-in-pr` | Two new steps; the push, hold and closing reference reuse the steps that own them. |
| How the normal pass passes the path | A step setting `side` (entered only by a route), not a jump (`name-in-pr` `exits.ok`) | A jump tied the path to a list position: a project that skipped `name-in-pr` lapped, one that inserted after it never ran its step, one that skipped `open-pr` broke the jump. One structural word, read by the one `following`, has none of those. |
| A side path that cannot run here | Left out whole where steps are read (`callflow.expand` → `sdlc.side_pruned`), with a `check` warning when a step routes to it | Project patches valid before #365 stay valid (no `verify`, no PR steps, no merge gate, a replaced gate) and run as before. Pruning in `load` would have put the pruned flow in `project.processes`, which the Desk editor and `detach` write back as a patch. |
| Catch-up merge in a round | Only before the round's first agent step; a round starts at a row that sends the run back (`_sends_back`) | Later steps work on the branch that step brought current; one may follow the push, and a merge there would be unpushed under a head-bound approval. The cost: in a round sent back, later agent steps do not see commits main gained after it began. A transient failure or a `continue` failure sends nothing back, so it starts no round. |
| The run log's cause words | `sfactory/causes.py`, re-exported by `runlog` | `sdlc` needs the three words to refuse them as outcomes; importing `runlog` loaded the run store (sqlite, `stores`) into every reader of flows. |
| `sync`'s block | `factory:implement-feature`, not a new conflict block and skill | The skill's re-run duty (verify, fix what the paragraph names, verify) covers a conflict on finished work; a dedicated skill is an open question. |
| Inheriting flows | `quality-fix` takes the path; `design-to-main` patches it out | Its tree has nothing built and no `verify`; its conflict stays a Design matter. |
| Engine | Unchanged (verified in the code; no reader under `engine/` computes the next step) | `engine/workflows/flow.py`: after `flow_exec` the loop `continue`s to `flow_next` whatever the result; `flow_exec` (`activities/flows.py`) returns `ok` and a message and routes nothing; `flow_next` asks `flow.advance`. The Desk's flow graph (`ui/flowgraph.py`, the factory's code the engine reads) draws any step's `exits` and, since this change, a side path off its route; `ops.py` edits `on_fail` and human fields and leaves other keys as they are. The Desk's one-line script sentence (`desk/pages.py step_sentence`) names `on_fail` only; the graph shows the conflict route. |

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
# plugins/factory/sfactory/runlog.py: in Run, transients generalised
    def caused(self, step: str, cause: str) -> int:
        """How many times the step failed with this cause (the world's `transient`, or a word its block reports)."""
        return sum(s.step == step and s.result == "failed" and s.cause == cause for s in self.steps)

    def transients(self, step: str) -> int:
        """How many times the step failed because of the world, not its work (a cancelled runner, a network)."""
        return self.caused(step, TRANSIENT)
```

```python
# plugins/factory/sfactory/flow.py: the script branch of _entry gains the table and the words
        entry.update(commands=commands, run_from=block.run_from, on_fail=value.get("on_fail", "stop"), announce=value.get("announce", ""),
                     transient_exits=list(value.get("transient_exits", [])),
                     transient_retries=value.get("transient_retries", 0),
                     exits=dict(value.get("exits", {})), outcomes=list(block.outcomes))
```

```python
# plugins/factory/sfactory/flow.py: _after, from `if kind == "human"` to the end. `max_retries` is a new parameter,
# passed by _advance beside sleep_retries (project.catalog.max_retries).
    routes = entry.get("exits") or {}
    if kind == "human":
        return _go(order, last.step, routes.get(result, "next" if result == "approved" else "end"),
                   "ok" if result == "approved" else result)
    if result == "ok":
        return _go(order, last.step, routes.get("ok", "next"), "ok")
    if last.cause == runlog.TRANSIENT:  # the world failed, not the work: the same step again, never back to earlier work
        return last.step if run.transients(last.step) <= entry.get("transient_retries", 0) else ("end", "failed")
    if kind == "script" and last.cause in routes:  # a word the block reports: the table says where, bounded
        return _go(order, last.step, routes[last.cause], "failed") if run.caused(last.step, last.cause) <= max_retries \
            else ("end", "failed")
    if kind == "script":
        on_fail = entry.get("on_fail", "stop")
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

A routed key is never `ok` here (that branch returned) and never `transient` (`sdlc check` allows only `ok` and the block's words, and a block may not declare `transient`: `sdlc` refuses the runlog cause names as outcome words).

```python
# plugins/factory/sfactory/flow.py: _execute, its last lines
    # the commands' own account of their failure: read only when they ran and failed, before _close_outputs can fail a
    # step whose commands passed (a missing `makes` file is the work's failure)
    word = "" if ok or problem else outputs.read_outcome(outputs.folder(run.id, step, row.attempt))
    ok, found = _close_outputs(project, run, row, entry, ok, problem or ("" if ok else _why(results)))
    runlog.end(run_id, "ok" if ok else "failed", cause="" if ok else cause(entry, results, word))
    # the returned dict is unchanged


def cause(entry: dict[str, Any], results: list[dict[str, Any]], word: str = "") -> str:
    """Why a step failed, when not its work: the word its command reported, when its block declares it and the step's
    `exits` route it; else `transient` when it ended with one of `transient_exits` (the world failed); else "" (the
    work: `on_fail` routes it, and it counts against its retries). The one place that names a failed row's cause."""
    if word and word in entry.get("outcomes", ()) and word in (entry.get("exits") or {}):
        return word
    failed = next((r for r in reversed(results) if r["code"] != 0 and r["blocking"]), None)
    return runlog.TRANSIENT if failed and failed["code"] in entry.get("transient_exits", ()) else ""
```

```python
# plugins/factory/sfactory/flow.py: _reasons, the `if not mine` branch (a step first entered by an outcome route)
    if not mine:
        prev = rows[-1] if rows else None
        by = {e["id"]: e for e in plan(project, run.process)}
        if prev is None or prev.result != "failed" or prev.cause not in (by.get(prev.step) or {}).get("exits", {}):
            return []
        said = next((str(o.get("note") or "").strip() for o in runlog.outputs(run.id) if o["seq"] == prev.seq), "")
        return [f"- {by[prev.step]['name']} failed" + (f": {said[:700]}" if said else "") + "."]
```

`feedback` computes `why` before it returns, and returns "" only when the step never ran and `why` is empty. `context` adds the previous.md/changes.md sentence only when `reentry_files(run, entry, attempt)` is non-empty. The existing loop of `_reasons` already names a `failed` row of any cause, so the second round needs no change.

```python
# plugins/factory/sfactory/merge/cli.py: in the `gate` branch, before `return code` (both arms set `g`)
        if g.outcome and os.environ.get("FACTORY_RESULT"):
            Path(os.environ["FACTORY_RESULT"]).write_text(json.dumps({"summary": " ".join(g.reasons) or (g.fix or ""),
                                                                       "outcome": g.outcome}))
        return code
```

```python
# plugins/factory/sfactory/merge/model.py: Gate gains a field (beside `fix`)
    outcome: str = ""  # FIX: a word the merge-gate block reports, so a flow may route on it ("conflict")
```

```python
# plugins/factory/sfactory/merge/decide.py: the conflict branch; fix() sets g.verdict and g.fix and returns g
    if pr.mergeable == "CONFLICTING":
        g.outcome = "conflict"
        return fix(f"merge conflict with {base}",
                   f"Merge origin/{base} into the branch, resolve the conflicts, run the project's checks, push.")
```

```toml
# plugins/factory/sdlc/blocks/merge-gate.toml: one added line, and the end of `does`: " Reports `conflict` when the branch conflicts with the base, so a flow can take a short path."
outcomes = ["conflict"]
```

```python
# plugins/factory/sfactory/sdlc.py
KIND_SETTINGS["script"] = frozenset({..., "exits"})   # the existing set, plus "exits"
BLOCK_KEYS = frozenset({..., "outcomes"})              # the existing set, plus "outcomes"
# Block: a field `outcomes: list[str]` (script blocks only), read from the TOML. Block problems: not a list of distinct
# lowercase words (INPUT's pattern), or a word that is a runlog cause (transient, engine, resumed), or `ok`/`failed`.

# _setting_problems, key == "exits": the shape and the targets for both kinds; the words for a human step only
        if kind == "human":
            found = [f"exits: `{o}` is not an outcome ({', '.join(catalog.human_outcomes)})" for o in value
                     if o not in catalog.human_outcomes]

# _step_problems, after the settings loop: a script step routes `ok` and what its block reports
    if kind == "script":
        found += [f"exits: `{o}` is not `ok` or a word block `{ref}` reports ({', '.join(block.outcomes) or 'none'})"
                  for o in (step.get("exits") or {}) if o != "ok" and o not in block.outcomes]
```

The `ids` line (`exits` checks its targets against `top_ids`) already covers a script's `exits` targets.

```json
// plugins/factory/sdlc/flows/feature-delivery.json: two side steps follow name-in-pr (unchanged); merge-gate gains exits
{"id": "sync", "block": "factory:implement-feature", "description": "Merge main and resolve the conflict", "side": true,
 "model": "sonnet", "budget_minutes": 30, "inputs": {"design_decision": {"decision": "approve"}},
 "instructions": "The merge gate found the branch in conflict with main. This step does one thing: resolve the open merge. ... fix no other finding, tick nothing, and do not run `factory verify` (the next step, recheck, runs the project's gate on the merged tree). This overrides the skill's section on a step that runs again. ... Do not commit: the factory commits."},
{"id": "recheck", "block": "factory:verify", "description": "The project's gate on the merged tree", "side": true,
 "exits": {"ok": "open-pr"}, "on_fail": {"back_to": "sync", "retries": 1}},
...
{"id": "merge-gate", "block": "factory:merge-gate", "description": "Wait for the merge gate: CI green on the exact head",
 "inputs": {"wait_minutes": "40"}, "on_fail": {"back_to": "build", "retries": 1}, "exits": {"conflict": "sync"}}
```

### Constraints & Verification

- Names: `outputs.read_outcome`, `runlog.Run.caused`, `flow._go`, `Gate.outcome`, block key `outcomes`. No new module, no catalog key.
- `sdlc check` refuses a script `exits` word that is not `ok` or a word its block reports, an `outcomes` word that is not a plain word or is a runlog cause name, and `exits` targets that are not steps (or `next`/`end`), `exits` in a script block's or the catalog's script `defaults`, and a lap of steps that leads back round when each passes with no human step that always asks in it (`sdlc.lap_problems`). At run time a word the block did not declare, or the step does not route, leaves the row's cause as today.
- A passing command's `outcome` is ignored. A result file that is not JSON gives no word (today's note path stays).
- A flow with no `exits` on a script behaves exactly as before. Shipped flows that change: `feature-delivery` (and `quality-fix` through it); `design-to-main` keeps its behaviour through its patch.
- Do not change `runlog.SCHEMA`, `stores.py`, `engine/` or `runtime/`.
- Do not name a project's paths, people or words in code; `conflict` is the merge-gate block's word.
- The gate: `factory verify`.

## Testing Approach

| # | Test | File | Tier | Description |
|---|------|------|------|-------------|
| 1 | End to end: a real conflict takes the short path and asks again | `tests/test_script_outcomes.py` | integration (real flow runner, temp run log, real git repo, bare origin and worktree) | See below. No mock of `flow`, `runlog`, `outputs` or git; no model, no forge, no paid call. |
| 2 | Routing and the word's edges | `tests/test_script_outcomes.py` | unit | Through `flow.advance` on a real run log: a declared word routes to its exit; an `ok` exit routes a pass and a pass goes on past side steps; an undeclared word, and a declared word the step has no exit for, take `on_fail`; the sixth routed word at one step ends the run `failed`; a routed row counts in `caused` and not in `failures`, and `runlog.why` names the step as failed. `read_outcome`: a missing file, not JSON, not an object, a non-text `outcome` each give `""`. `cause()`: a passing step's word is ignored (the row's cause is empty). `_reasons`/`feedback`: a first entry after a plain failure (no routed cause) is not sent back. |
| 3 | Shipped behaviour kept | `tests/test_script_outcomes.py` | unit | A script with no `exits`: `on_fail.back_to` goes back, `retries` ends it, `continue` goes on, a transient cause runs it again. |
| 4 | The shipped flows take the route they mean | `tests/test_script_outcomes.py` | unit | `flow.advance` on the shipped `feature-delivery` and `quality-fix` plans with a real run log: a normal pass from `name-in-pr` goes to `report-merge`; a `failed`/`conflict` row at `merge-gate`, then each step ended `ok` in turn, gives `sync`, `recheck`, `open-pr`, `name-in-pr`, `report-merge`, `approve-merge`. `design-to-main`: no `sync` or `recheck` in its plan, and a failure at `merge-gate` goes back to `design`. `sdlc check` of the shipped flows is clean. |
| 5 | Validation | `tests/test_sdlc.py` | unit | A script `exits` word its block does not report; a bad `outcomes` word (not a word, `transient`, `ok`); a bad target; a human step's `exits` checked as before. |
| 6 | The gate reports `conflict` and writes it | `tests/test_merge.py` | unit | `decide` on a CONFLICTING PR gives FIX with `outcome == "conflict"`; red CI and a failed `bring_current` give none. The CLI on a `FakeForge` whose PR is CONFLICTING, with the injected clock: the arm the block runs (`gate N --wait-minutes M`) exits 1 and writes `outcome: conflict` with a non-empty `summary`; the no-wait arm does the same; a red-CI PR writes no file. |

**Test 1 in detail.** A temp repo from `make_project` with its bare origin, an `executor="engine"` run with a worktree, as `tests/test_reentry.py` does. A test flow shaped like the real one: `work` (agent); `push` (script, `git push`); `name` (script, `true`, `exits {"ok": "ask"}`); `sync` (agent); `recheck` (script, `true`, `exits {"ok": "push"}`); `ask` (human, `asks: always`, `binds: head`); `check` (script; a test block declaring `outcomes = ["conflict"]`; its command fetches origin and tries `git merge --no-commit --no-ff origin/main`, then always runs `git merge --abort` (no merge is left open either way); on a conflict it writes `{"outcome": "conflict"}` to `$FACTORY_RESULT` and exits 1, on a clean merge it exits 0; `exits {"conflict": "sync"}`); `land` (script, `true`, `requires {"ask": "approved"}`). Steps: (1) `work` edits a line of `a.txt` and ends ok; `push`, `name` run; `ask` is answered approved (basis: head H1). (2) A commit on origin's main changes the same line. (3) `flow.execute("check")` leaves a row `failed` with cause `conflict`; `advance` names `sync`. (4) `flow.begin("sync")` runs the real catch-up merge: `git status` shows `a.txt` unmerged, and the context names the gate's failure; the test resolves the file and `flow.end("sync", "ok")` commits a merge commit with two parents (H2). (5) `recheck` runs; `advance` names `push`, then `name`, then `ask`. (6) Before the second answer, `flow.unmet` for `land` says the decision at `ask` must be asked again (basis H1, head H2). (7) Answered approved, `check` now merges cleanly and `land` runs; the run ends ok, and `build`-like earlier steps (`work`) ran once. (8) A second round in a variant of the run: main moves again after (5), `check` reports `conflict` again, and `sync`'s second context names the `merge-gate` failure (the existing re-entry rule). The loop bound and the no-word failure are routing, proven in test 2. Reuse `Base`, `make_project`, `git` from `tests/test_flow.py` and `Engine` from `tests/test_reentry.py`.

## Implementation Checklist

1. [x] Add `Run.caused` to `plugins/factory/sfactory/runlog.py`, make `transients` use it, and update the `StepRow.cause` comment and the `failures` docstring.
2. [x] Add `read_outcome` to `plugins/factory/sfactory/outputs.py`.
3. [x] Modify `plugins/factory/sfactory/sdlc.py`: the block key and field `outcomes` with its checks, `exits` in the script `KIND_SETTINGS`, the per-kind `exits` words.
4. [x] Modify `plugins/factory/sfactory/flow.py`: the script entry, `_go`, `_after` (and `max_retries` from `_advance`), `cause`, `_execute`, `_reasons`, `feedback`, `context`.
5. [x] Add `Gate.outcome` in `plugins/factory/sfactory/merge/model.py`; set it in `decide.py`; write it in `cli.py`.
6. [x] Modify `plugins/factory/sdlc/blocks/merge-gate.toml`: `outcomes` and the `does` sentence.
7. [x] Modify `plugins/factory/sdlc/flows/feature-delivery.json`: the three `exits`, the two steps.
8. [x] Modify `plugins/factory/sdlc/flows/design-to-main.json`: skip `sync` and `recheck`, set `merge-gate` `exits` to `null`.
9. [x] Modify `docs/factory-sdlc.md`: the script settings row (`exits`), the block key `outcomes`, one paragraph on outcomes and the conflict path, the `feature-delivery` step list, where a patch inserts a normal-pass step.
10. [x] Create `tests/test_script_outcomes.py` (tests 1 to 4); add the cases to `tests/test_sdlc.py` and `tests/test_merge.py`.
11. [x] Make `sync` and `recheck` side steps: `side` in `sdlc` (keys, check, `following`, `side_pruned`, `lap_problems`, `_dangling`, `check` warnings, `plan`), `callflow.expand`, `flow._entry`/`_following`/`_go`; drop `name-in-pr`'s `exits`; give `sync` its input and narrower instructions.
12. [x] Run the catch-up merge only before the round's first agent step (`flow.catches_up`, used by `_begin` and `feedback`).
13. [x] Document side steps and the catch-up rule in `docs/factory-sdlc.md`.
14. [x] Run the project's gate (`factory verify`) and fix what it reports.
15. [x] `lap_problems`: check only a lap through a side step or a script's `exits.ok`.
16. [x] `flow._sends_back`: one rule for `_reasons` and `catches_up`; a transient or `continue` failure starts no round.
17. [x] `side_pruned`: leave out a side path that runs off onto the normal pass; a note per route dropped, with why; return the steps left out.
18. [x] `apply_patch`/`diff_to_patch`/`resolve_patch_flows`: a skipped side step drops the routes to it, with a warning, never written back.
19. [x] `process_problems`: check a side step left out for what it says; name the prune in an error about one.
20. [x] `check`: say a note true of several flows once.
21. [x] `sfactory/causes.py` for the cause words; `sdlc` no longer imports `runlog` at module level.
22. [x] `ui/flowgraph.py` and `ui/html.py`: side steps off the line, unnumbered, a branch of their route.
23. [x] `docs/factory-sdlc.md`: what a sent-back round's later steps see, the new prune rules, the lap rule.
24. [x] Refuse `side` on a parallel group and a side call to a flow with one; drop the group mapping from `flow.plan` and `lap_problems`.
25. [x] `side_pruned`: a side path whose last step runs off the end of the flow is left out with a warning.
26. [x] `flow._first`: a run starts on the first step of the normal pass.
27. [x] `flow._sends_back`: `engine` and `resumed` send nothing back; `catches_up` ignores a skipped agent step.
28. [x] Cut `_left_out_said`.
29. [x] Rewrite `side_pruned` per side path, one reason per path; a route into another side path leaves the routing path out.
30. [x] File the Desk follow-up ([#379](https://github.com/slavabro/software-factory/issues/379)).

## Acceptance Criteria

- [x] `sdlc check` refuses a script step's `exits` word that is not `ok` or a word its block's `outcomes` declares, and a bad `outcomes` word (`tests/test_sdlc.py`).
- [x] `sdlc check` refuses `exits` in a script's defaults, and a lap of steps that goes round when each passes with no person in it; the shipped flows pass, and a patch that puts `recheck` on the normal pass (`side: null`) is refused (`tests/test_sdlc.py`, test 4).
- [x] `flow._after` routes human and script steps through one `exits` table; a failing script whose result names a declared word goes to its `exits` target; any other failure takes `on_fail` as before (`tests/test_script_outcomes.py` 2 and 3).
- [x] A reported word is the failed row's `cause` only when the block declares it and the step's `exits` route it, and its `result` stays `failed`; any other word leaves a plain failure that `on_fail` takes and counts (test 1 step 3; test 2: `failures` skips a routed row, `runlog.why` names the step, a declared word with no exit counts against `on_fail.retries`).
- [x] The diff leaves `runlog.SCHEMA`, `stores.py`, `engine/` and `runtime/` untouched (a diff check).
- [x] `factory pr gate` on a conflicting PR, with and without `--wait-minutes`, exits 1 and writes `outcome: conflict` to `$FACTORY_RESULT`; red CI or a failed branch update writes none (`tests/test_merge.py`).
- [x] `design-to-main` plans no `sync` or `recheck`, and a failure at its `merge-gate` still goes back to `design` (test 4).
- [x] In `feature-delivery` and `quality-fix`, a conflict at `merge-gate` runs `sync`, `recheck`, `open-pr`, `name-in-pr`, `report-merge` and `approve-merge`; `build`, `docs`, `verify`, `complete` and `gate` do not run again (test 4 on the shipped flows; test 1 end to end on a flow of the same shape).
- [x] The head-bound approval is asked again after the merge, and the old one no longer meets a step that requires it (test 1, step 6).
- [x] The sixth conflict in a row at one step ends the run `failed` (test 2).
- [x] Every existing flow passes unchanged: a project patch valid before (skip `verify` with no commands, skip `open-pr`+`name-in-pr`, skip `name-in-pr`, insert after `name-in-pr`, skip `merge-gate`, a replaced gate with no `outcomes`) passes `check` and starts (`tests/test_script_outcomes.py` `ConsumerPatches`); `engine/tests/test_backlog_engine.py` needs no change. Two tests changed by design: the shipped step ids gain `sync` and `recheck`, and the library-expansion test states `[verify] commands`.
- [x] A side step is entered only by a route; a pass from the normal pass goes on past it; one that cannot run here is left out with its path and the routes to it (`tests/test_sdlc.py` `SideSteps`).
- [x] A lap whose only human step asks `until-trusted` or `never`, or that runs through a call, is refused (`tests/test_sdlc.py`).
- [x] `sync` gets `design_decision` and instructions that keep it to the open merge (test 4).
- [x] A step after the round's push gets no catch-up merge, and the approval binds the pushed head (test 1, real git).
- [x] `factory sdlc plan` numbers the normal pass and marks each side step with how the run reaches it (`tests/test_sdlc.py`).
- [x] `docs/factory-sdlc.md` documents `outcomes`, a script's `exits` and the short path.
- [x] A lap of a person's own routes that passed `check` before #365 still passes (a human step with `when`, or asking until trusted or never, whose `exits.approved` goes back); a lap through a side step or a script's `exits.ok` with no person who always asks is refused (`tests/test_sdlc.py`).
- [x] A transient failure after the round's push, or a failure `on_fail: continue` goes past, starts no new round: no catch-up merge after the push, and the approval binds the pushed head (`tests/test_script_outcomes.py` `RealConflict`, real git; `CatchUp`).
- [x] A patch that skips `recheck`, or inserts a normal step after `sync`, passes `check` with a warning, leaves the path out and a conflict takes `on_fail` (`ConsumerPatches` (g), (h)); a patch that skips `sync` passes, warns and starts (i).
- [x] A side step left out is still checked for its block and keys (`tests/test_sdlc.py` `SideSteps`).
- [x] A note true of two flows is said once, naming both (`ConsumerPatches`).
- [x] The Desk's flow picture draws side steps off the line, unnumbered, as a branch of the step that routes to them (`tests/test_flowgraph.py`, `tests/test_design_system.py`).
- [x] Every consumer pattern that passed `check` at the base keeps its errors, its `run start` result and its normal-pass order (a probe of 36 patterns × 3 flows against the base: only warnings added).
- [x] `check` refuses `side` on a parallel group and a side call to a flow with one; a group's steps plan on the normal pass (`SideSteps`).
- [x] A side path at the end of the flow with no `exits.ok` is left out with a warning, and its route dropped (`SideSteps`).
- [x] A run never starts on a side step (`tests/test_script_outcomes.py` `SideFirst`).
- [x] A resume after a step failed after the round's push gets no catch-up merge (`RealConflict`, real git); an `engine` or `resumed` failure sends nothing back and a skipped agent step begins no round (`CatchUp`).
- [x] A side path that routes into another is left out with a warning (`SideSteps`).

## Open Questions

- [ ] Fold `on_fail` into `exits` everywhere (one spelling in every flow, the Desk editor `engine/engine/ops.py`, `flowgraph`, `callflow`)? Recommended: not in this task, because `on_fail` also carries `retries` and `continue`, the Desk edits it, and it touches the engine; file it as a follow-up if the principal wants one spelling.
- [ ] Should the conflict path run `sync` as an agent, or ask a person? Recommended: an agent on `sonnet` after the factory's own merge, because a conflict is mechanical; `recheck`, CI and your approval of the new head still gate it.
- [ ] Give `sync` a block and skill of its own (resolve the open merge, nothing else) instead of `factory:implement-feature`? Recommended: not now, because the skill's re-run section already does this on finished work and a new skill is more to keep; do it if a run shows the agent building beyond the conflict.
- [ ] Should `recheck` also re-run the review gate on the merged tree? Recommended: no; verify and CI run on it and the approval shows the diff; a larger conflict can be sent to Build with `changes`.

## Follow-ups

- [#379](https://github.com/slavabro/software-factory/issues/379) The Desk's step numbering and earlier-step picker skip side steps (`engine/engine/desk/pages.py place_html`, `engine/engine/ops.py`).
- A route (`exits`, `on_fail.back_to`) to a parallel group's id passes `check` and crashes the runner (`flow._advance` `by[target]`); true before #365, for any group. Not filed here.
