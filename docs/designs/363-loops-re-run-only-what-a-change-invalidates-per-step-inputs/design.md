# #363: Loops re-run only what a change invalidates: per-step inputs, context and re-run policy in the flow model

**Design:** reviewed

## Description

When a person answers "changes", the run goes back to a named step and every step after it runs again in full. A step
cannot be told to keep its result when nothing it reads has changed, and a re-entered reviewer is not given what
changed or what it found last time, so it reviews everything again. This design adds the smallest generic core: a step
may declare `rerun: "if-changed"` and is then kept (a visible `kept` row) while its declared reads and its definition
are byte-for-byte the same; every step that runs again gets three fixed files (the person's feedback, its previous
output, what changed since); the design review uses them to review incrementally, as CodeRabbit and Devin do; and the
person can tick "Run every step again". With no `rerun` setting a step runs exactly as today.

## Prior art

Read for this design on 2026-12-17 and 2026-12-18. Each row says what the design takes or leaves.

| System | What it does | This design | Source |
|---|---|---|---|
| Anthropic, "Building effective agents" | Start with the simplest thing; add complexity "only when it demonstrably improves outcomes"; evaluator-optimizer when there are clear criteria. | The minimal core; everything else is in "Deliberately not built". | [building-effective-agents](https://www.anthropic.com/engineering/building-effective-agents) |
| Anthropic, harness design for long-running apps | "Every component in a harness encodes an assumption about what the model can't do on its own"; components were removed one at a time to see which carried load; the evaluator became one pass at the end. Solo run $9 / 20 min, full harness $200 / 6 h. | Measure per-step spend before and after; add a part only when the run log shows the need. | [harness-design-long-running-apps](https://www.anthropic.com/engineering/harness-design-long-running-apps) |
| LangGraph | Checkpoints: nodes before the re-entry point are not re-run, nodes after it are. Node cache is opt-in per node: `CachePolicy(key_func, ttl)`, key defaults to a hash of the node's input. | `if-changed` is opt-in per step and keyed by the step's declared reads; the default re-runs. | [time travel](https://docs.langchain.com/oss/python/langgraph/time-travel), [nodes: caching](https://docs.langchain.com/oss/python/langgraph/graph-api-nodes) |
| Dagster | An asset is unsynced when its `code_version` or an input's data version changed; no code version means "assume changed". | The step's definition is part of its reads; anything unreadable means run. | [asset versioning](https://docs.dagster.io/guides/dagster/asset-versioning-and-caching) |
| Bazel, Salsa | Content-addressed keys from declared inputs; early cutoff when a re-run produces the same output. | Reads are content digests. Early cutoff comes for free: reads are recorded when a step ends, so a re-run upstream that leaves them identical keeps the step. | [remote caching](https://bazel.build/remote/caching), [how Salsa works](https://rustc-dev-guide.rust-lang.org/salsa.html) |
| CodeRabbit | `@coderabbitai review` "reviews the commits pushed since CodeRabbit's last review"; `full review` "reviews every file in the pull request again from scratch". | Incremental review lives in the review skills; the force box is the full review. | [review commands](https://docs.coderabbit.ai/reference/review-commands) |
| Devin Review | On a new push it "carries earlier findings forward and checks whether the new commits fixed them", and reviews the whole PR again when the change is large. Auto-Fix triages findings into fix, validate or escalate. | The reviewer gets its previous findings and the diff and re-checks them; a large change means a full review. | [Devin Review](https://docs.devin.ai/work-with-devin/devin-review) |
| CrewAI Flows | `@human_feedback(emit=[...])`: "the human's free-form feedback is interpreted by an LLM and collapsed into one of the specified outcomes", which picks the next `@listen`. | Not built. The person picks the outcome; if routing by words is ever wanted, this is the shape to copy (words mapped to an existing exit), not a model-written re-run plan. | [Flows](https://docs.crewai.com/en/concepts/flows) |
| Claude Managed Agents, outcomes | A grader in a separate context returns an explanation that "is handed back to the agent for the next iteration"; `max_iterations` defaults to 3, maximum 20. | Feedback reaches the step as a file. No round cap: both loops here pass through a person's answer each round. | [define outcomes](https://platform.claude.com/docs/en/managed-agents/define-outcomes) |
| Claude Agent SDK | "Capture the results you need ... as application state and pass them into a fresh session's prompt. This is often more robust" than resuming. | Three files for a fresh agent, not a resumed session. | [sessions](https://code.claude.com/docs/en/agent-sdk/sessions) |
| Temporal | Logic in activities; replay re-uses recorded results; a human answer arrives as a new request. | Decisions are made in the `flow_next` activity; the workflow loop is unchanged. | [events and history](https://docs.temporal.io/workflow-execution/event) |
| GitHub, Gerrit | Stale approvals are dismissed when the code changes (Gerrit copies them only for proven no-code changes). | A kept step never changes the head, so a `binds: head` approval stays valid exactly when the work is the same. | [protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) |

A correction to the earlier version of this design: it said no source turns a person's free-text feedback into routing
with a model. CrewAI does exactly that, and Devin Auto-Fix triages review findings with a model. Neither narrows a
re-run set, which this design no longer tries to do.

## Deliberately not built: add when the run log shows a need

Each item was in the earlier version and is removed on purpose. The run log's per-step rows (with `kept` and the reason
line) are the evidence that would justify adding one back.

| Not built | Why not now | What would justify it |
|---|---|---|
| A triage step and a model-written re-run plan (`rerun-plan.json`, plan binding, "may only add" rules) | Its only job was to narrow the review by the person's words; the reviewer can do that itself given the words and the diff. It added a model call, a JSON contract and a failure mode per round. | Rounds where the reviewer, given feedback and diff, still re-reviews everything. |
| Scoped re-run by parts (part providers, the `lenses` provider, `scope` context) | Incremental review is a reviewer's skill (CodeRabbit, Devin); the engine need not know what a lens is. | A second step kind with parts that no skill can scope. |
| An areas registry (`design`, `repo`) | The existing `path` input form covers both; the shipped steps read the whole working tree (`"."`). | A third named area that a path cannot express. |
| A `{design}` path variable (the task's design folder) | Narrower than the whole tree, but it needs a second copy of where a task's design lives (`factory task design-path` owns that) and only adds keeps in rounds where the design is identical and something else in the tree moved, which the design loop almost never has. | Design rounds where the design came back identical, only other files (or main) moved, and the review ran. |
| A `words` input form (the person's words as a declared read) | No step declares it: the words reach a step that runs again through `feedback.md`. | A step that must run again exactly when the person says something new. |
| Incremental review in `review-code` (the merge loop's gate) | Proven first on `review-design`, whose rounds the run log measures; the gate gets the three files already, and the same change is then a copy. | Measured design rounds show the incremental review saves without missing findings. |
| `full_after` (a full pass after N partial ones) | Incremental reviewers re-check earlier findings, a large change triggers a full review, and the person has the force box. | A kept or partial verdict later contradicted. |
| Policies `once`, `again`, `scoped` | `once` is `if-changed` with reads that do not change; `again` existed only for triage; `scoped` moved into the skills. | A step that needs one and cannot be written with `when` or `if-changed`. |
| A periodic audit (a full run compared with what was kept) | Two policies and a force box; nothing to audit yet. | A step kept on reads that proved incomplete. |
| A separate ledger table, `Ledger`/`Probe` ports, context-item registry, per-step context lists, a `writes` declaration | One store (the run log) already holds the step row; the reads go on it. Three fixed files need no registry; a file nobody reads costs one prompt line. | A second store, or a step that must not see one of the files. |
| A max-rounds cap | Both loops go through a person's answer every round; the automatic loops already have `on_fail.retries`. | An automatic loop (no person) that can go round without end. |

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `plugins/factory/sfactory/rerun.py` | Create | The decision: `POLICIES`, `Reads`, `Before`, `Decision`, `decide`, `digest`, `say` (the one wording of the six reasons). Pure; no I/O. |
| 2 | `tests/test_rerun.py` | Create | Phase A: the decision contract (unit) and the base end to end on a temp run log (integration). Phase B: the flow wiring end to end on a temp run log and git repo. Phase D: the shipped design loop end to end (all integration). |
| 3 | `plugins/factory/sfactory/runlog.py` | Modify | `steps` gains `reads` and `why`; `StepRow` carries them; `begin(..., why)`, `end(..., reads, why)`; `passed(...)`: a passed-over row in one write. |
| 4 | `plugins/factory/sfactory/stores.py` | Modify | `runs` store version 5 → 6 (the repo's rule for a `runlog.SCHEMA` change). |
| 5 | `plugins/factory/sfactory/sdlc.py` | Modify | The step key `rerun` (a step's own, never a default or a block's) and its validation. |
| 6 | `plugins/factory/sfactory/outputs.py` | Modify | `object_id(root, tree, path)`: a path's git object id in a snapshot (its content digest). |
| 7 | `plugins/factory/sfactory/flow.py` | Modify | `entering` and `reads` (the one caller of `rerun.decide`, in `_advance` only), kept rows in `_advance`, `_expect` without deciding, the `_DIGEST` table, the decision handed to the step's row, reads recorded at a step's end, the three re-entry files replacing `reentry`, `answer(..., full=)` and `full_problem` (the one wording of the force rule), `GOES_ON`, `reason(row)` for the run page and `outputs_text`. |
| 8 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | `review` and `report` declare reads and `rerun: "if-changed"`; `review` makes `review-findings.md`. |
| 9 | `plugins/factory/skills/review-design/SKILL.md` | Modify | Keep `review-findings.md`; on re-entry review incrementally from the three files. |
| 10 | `engine/engine/models.py` | Modify | `FlowInput.answer_full: bool = False`, `FlowStepInput.full: bool = False`. |
| 11 | `engine/engine/workflows/flow.py` | Modify | Forward `answer_full` to `flow_answer` (one key in the existing `model_copy` update). |
| 12 | `engine/engine/activities/flows.py` | Modify | `flow_answer` passes `inp.full` to `flow.answer`; `flow_next` turns a `FlowError` from `advance` or `context` into its non-retryable refusal (`_flow_error`), as the other flow activities already do. |
| 13 | `engine/engine/ops.py` | Modify | `answer_flow(..., full=False)`: refuses `full` with any outcome but `changes` (`factory_flow.full_problem`) before `start_flow`; sets `answer_full`. |
| 14 | `engine/engine/api.py` | Modify | The `answer` action gets an optional field `full` (the Desk's form and `factory engine do answer` both go through it). |
| 15 | `engine/engine/desk/inbox_pages.py` | Modify | The "Run every step again" box on the changes path of both answer forms. |
| 16 | `engine/engine/desk/pages.py` | Modify | `RESULT_MARKS["kept"]`; the run page's reason line under the step name (`flow.reason`, imported from `engine.factory`); "—" for what a kept row did not measure. |
| 17 | `engine/tests/histories/flow-answer-before-363.json` | Create | A FlowWorkflow history through an answer, captured from the current code before any engine file changes. |
| 18 | `engine/tests/test_flow_rerun.py` | Create | Phase C: the answer path, the Desk and the replay, end to end on the time-skipping test environment. |
| 19 | `docs/factory-sdlc.md` | Modify | The `rerun` setting, the re-entry files, the `kept` result and the force box. |

19 files, above the 12-15 target. Dropped in review: `review-code/SKILL.md` (the merge loop's incremental gate, now a
follow-up once the design loop's rounds are measured), `tests/test_delivery_flow.py` (phase D's test lives in
`tests/test_rerun.py`), and the `{design}` and `words` additions (no file of their own, but each would have added rows
to four tables and a second owner of where a design lives). What is left cannot drop a file without losing a face
(files 10-16 carry the force box, a stated property of the task, to the Desk, the API and the CLI) or the replay
proof (17, 18).

## Technical Design

### The core in one paragraph

A step's **reads** are its declared `inputs` (the existing forms; none is added) and its **definition** (its planned entry,
as pinned at the run's start). When an `if-changed` step ends, the engine records a digest of each read on the step's
run-log row. When the run enters the step again, `flow_next` (through `flow.advance`) computes the same digests and
asks `rerun.decide`. If every one is equal, the step is **kept**: a row with result `kept`, the reason, and the attempt
whose result stands, written in one statement, and the run goes on. Anything else (a changed read, an unreadable one,
no earlier result, the person's force box) runs the step, which gets three files saying why, what it made last time
and what changed. Steps without the setting behave exactly as today.

### Who owns what

| Layer | Owns |
|---|---|
| `rerun.py` (model) | The policy names, the decision and its order, the reason codes and their words. No I/O. |
| `runlog.py` (store) | The `reads` and `why` columns and the one-write `passed` row; the only SQL. |
| `outputs.py` (provider of git reads) | `object_id`: a path's content id in a snapshot, beside `snapshot` and `changes`. |
| `sdlc.py` (settings) | What a step may declare, and its validation. |
| `flow.py` (service shared by the session and the engine) | Resolving inputs, computing reads, calling `decide`, writing kept rows and reads, writing the re-entry files, taking the force flag. |
| Engine workflow | Unchanged loop; forwards one flag. |
| `review-design` skill | What a review does again: incremental from the three files, full when forced or the change is large. |
| Desk | Renders `kept` and the reason line; carries the box. |

### Determinism and replay (Temporal)

- Every decision is made once, inside the `flow_next` activity (`flow.advance` → `_advance` → `entering`), so its result
  is in the history and replay never recomputes it (`workflows.deterministic`, `workflows.effects-in-activities`). A kept
  step is never returned to the workflow; the workflow only ever sees the next step to run, as today.
- Only `advance` decides and only `advance` writes a `kept` row. `_begin`, `_execute` and `answer` reach the next step
  through `_expect`, which today calls `advance`; it now calls `_advance(project, run, decide=False)`, which passes over
  `when` and auto-approved steps as today but never calls `entering` and never writes a `kept` row. So `flow_begin` and
  `flow_execute` take no second snapshot, cannot keep a step, and cannot fail with "the run's next step is X, not Y"
  because of a second decision. A step begun without `advance` having decided it (a session calling `begin` directly)
  runs: the safe direction.
- A retried `flow_next` changes nothing (`workflows.idempotent-activities`): `advance` holds the run's lock (`_one`),
  re-reads the run, and a kept row is written by `runlog.passed` in one INSERT (begun and ended together), so no retry
  finds a kept step open; it finds the kept row ended and goes on from it. The `when` skip uses `passed` too, closing
  the same two-write gap it has today.
- The only workflow change is one key in the dictionary the workflow already passes to `flow_answer`
  (`"full": inp.answer_full`), and two defaulted model fields. Replay compares commands by type and activity name,
  never activity arguments, so the commands and their order are unchanged and a history recorded before the change
  replays (`workflows.versioning`, proved by test C3 on a history captured before the change). The workflow stays
  `PINNED`: executions open at deploy finish on their build.
- The decision for a step that runs reaches its row through the step's inputs folder, the channel the re-entry files
  already use: `_advance` writes it there as `decision.json`, once per attempt (an existing file is kept), and `_begin`
  or `_execute` reads it into the row (`runlog.begin(..., why=)`). So the reason on the row is the one `flow_next`
  decided, never a second computation after the catch-up merge of #362; with no file the row has no reason and the page
  shows none. No engine model or workflow field carries it, and the session executor takes the same path.
- The re-entry files are written once per step attempt (an existing file is kept), so the prompt built in `flow_next`
  and the session's `_begin` name the same content.
- Cost inside the `STATE` timeout (2 minutes, unchanged): one working-tree snapshot per `if-changed` step entered or
  ended that reads a path (in `flow_next` and at the step's end, never in `flow_begin`), and none for any other step.

### Declaring reads

| Input form | Value the step sees (exists) | Digest (`flow._DIGEST`) |
|---|---|---|
| text | the text | the text |
| data | the run's data value | the value |
| from | a kept file's path | the file's bytes; `None` when missing |
| template | the template copy's path | the template's text; `None` when missing |
| source | the made source's path | `None` (a source is made at the step's start; `sdlc check` refuses it on an `if-changed` step) |
| decision | the outcome | the decision row's seq and outcome; `"none"` before one |
| path | the path in the checkout | `outputs.object_id` of the path in a snapshot of the working tree; `None` when absent |

A `decision` digest includes the answer's seq on purpose: the same outcome given at two rounds is two requests (Salsa
advances a revision on every set, equal or not).

A `path` of `"."` is the whole working tree: its digest is the snapshot's tree id. That is what the shipped steps read:
no flow names a project's folder, no second owner of where a task's design lives is needed, and a wider read only makes
the step run more often (the safe direction).

**The definition** is a digest of the step's planned entry as JSON with sorted keys (block, model, instructions with
the project's guidance, commands, actions, inputs, policy), from the flow pinned at the run's start (#359). The skill's
own text is not part of it: the run is pinned, and an edit to a skill mid-run is rare enough to leave to the force box
(Open Questions).

### Policy

`rerun` is a key of an agent or script step itself, like `when` and `requires`: `"always"` (the default) or
`"if-changed"`. It is not a kind setting, so neither `[defaults.agent]`, `[defaults.script]` nor a block's defaults can
set it: a default would reach steps the check never saw with it (a step with no inputs would then be kept for good). A
human step is always asked; it does not accept the key.

`rerun.decide`, first match wins:

| # | Condition | Decision | `why` |
|---|---|---|---|
| 1 | No ended row of the step in this run, or its latest ended row is neither `ok` nor `kept` | run | `no-result` |
| 2 | A human answer after that row carries the force flag | run | `forced` |
| 3 | Policy `always` | run | `always` |
| 4 | Reads now or before missing or holding `None` | run | `unreadable` |
| 5 | Any digest differs (the definition counts as the read `definition`) | run | `changed` (with the names) |
| 6 | Otherwise | keep | `same` (with the attempt that stands) |

`sdlc check` refuses `rerun` on a human step, and `if-changed` on a step with no inputs (it would never run again),
with a `source` input, or with `requires` (a step gated by a decision checks it every time).

### What a step that runs again receives

Three fixed files in the step's inputs folder (`flow.inputs_folder`), written when the step has an earlier ended attempt
in this run, and named in the prompt in one line ("This step runs again. Read first: ..."):

| File | Holds |
|---|---|
| `feedback.md` | Why it runs again: today's `reentry` text (the person's words with "changes", a failed or rejected step and its note, the catch-up merge note on the engine, the "done on paper" warning), plus "The person asked for every step to run again in full" when forced. |
| `previous.md` | Its last attempt: the attempt number, the output folder, its kept files and its summary. |
| `changes.md` | What changed in the run's work since its last attempt ended: the changed paths with kind and line counts (`outputs.changes` between that attempt's `after` tree and a snapshot now), and the command to see the patch (`git diff <before> <now> -- <path>`), so the agent reads the diff just in time; "Nothing in the work changed since your last attempt" when the trees are equal. |

No per-step setting turns them off: they are paths, read on demand, and the cost of an unread file is one line of the
prompt. `reentry` becomes `feedback(...)` (its text) and `sent_back(...)` (its truth, which the catch-up merge in
`_begin` uses as today).

### Incremental review lives in the design review skill

`review-design` keeps `review-findings.md` in its output folder: per lens, its findings, applied or not and why, and the
attempt. On a re-entry (its prompt names `feedback.md`):

- Full review, as today, when `feedback.md` says the person asked for every step again, when there is no earlier
  `review-findings.md`, or when `changes.md` shows the design rewritten (more than half of its lines changed).
- Otherwise, for each applicable lens: when the change and the feedback touch its domain, or it had open findings, run
  it with the diff, the feedback and its earlier findings, asking it to say for each earlier finding whether it is
  resolved and to review what changed; else carry its earlier findings forward, written in `review-findings.md` as
  "carried forward from attempt N".

The engine knows nothing of lenses. `review-code` gets the three files like every step but keeps its full gate in this
task; the same change in gate mode is a follow-up once the design loop's rounds are measured ("Deliberately not
built").

### The run log and the run page

`steps` gains `reads TEXT NOT NULL DEFAULT ''` (JSON of `rerun.Reads`, on an `if-changed` step's ended or kept row) and
`why TEXT NOT NULL DEFAULT ''` (JSON of `rerun.Decision`: on a step's row, why it ran or was kept; on a human answer
row, `forced` when the person ticked the box). A step that runs gets its `why` from `decision.json` (see "Determinism
and replay"); a step begun without one has `why` `''`. `kept` is a step result; `flow.GOES_ON = ("ok", "skipped", "kept")` is the
one list of results after which the run goes on, used by both branches of `_after` that name them today.

The run page (`run_page`) keeps its nine columns and phone fit. The reason is one muted line under the step name (where
the attempt note sits), worded by `flow.reason(row)` (which calls `rerun.say`; the Desk reaches it as
`flow.reason` from `engine.factory`, which already exports `flow`); it is left out for `no-result` on attempt 1 and for a row with no
`why`, so a first pass looks as today. A `kept` row has an attempt number of its own in the run log (so retries stay
counted), but the page leaves out its "(attempt N)" note: nothing was attempted, and the reason line names the attempt
that stands. In a `changed` reason the read `definition` is worded "its setup" (the step's instructions and settings);
input names are shown as the flow names them. The run page has one run total, as today; no per-round total. A kept
row shows the mark "✓ Kept" (`RESULT_MARKS["kept"] = ("done", "Kept")`: a symbol and a word, never colour alone) and "—" for Took, Model, Tokens and Cost: nothing ran, so nothing was measured, and the total is the sum of the
rows that ran. `flow.outputs_text` (the terminal's `factory sdlc run status` view) prints the same sentence.

| `why` | `rerun.say` |
|---|---|
| `no-result` | Runs: no result of it stands in this run yet. |
| `forced` | You asked for every step to run again. |
| `always` | Runs every time. |
| `unreadable` | Runs: what it reads could not be checked. |
| `changed` | Runs: what it reads changed (work, findings; or "its setup" for the definition). |
| `same` | Kept: what it reads is the same as at attempt 2; that result stands. |

### The force box

`flow.answer(..., full=True)` records the answer row with `why = {"why": "forced"}`; it is refused with any outcome but
`changes`, in the words of `flow.full_problem(outcome, full)`, the one
owner of that rule. `ops.answer_flow` makes the same refusal through `factory_flow.full_problem` before
`start_flow`, so a wrong request starts no workflow; the API's `answer` action carries `full`; the Desk puts the box
inside the inbox's "Ask for changes…" reveal, under the note, and on the decide form in a group labelled "With Ask for
changes". Under the label, in both forms, one muted help line: "Nothing is kept, and the reviews run in full
instead of only on what changed." If the person ticks it and presses another outcome on the decide form, the Desk shows
the refusal as its usual action error, in `full_problem`'s words ("“Run every step again” goes only with Ask for
changes: untick it, or ask for changes."), with the note and the tick still filled in. Forced, every `if-changed`
step runs (rule 2) and `feedback.md` tells the design review to review in full.

### The first consumers

```
design loop:  design (always) → review (if-changed) → report (if-changed) → approve ── changes ──▶ design
merge loop:   build (always) → docs → verify → complete → gate → open-pr → name-in-pr → report-merge → approve-merge ── changes ──▶ build
```

| Step | Reads declared | Policy | What it gets on re-entry |
|---|---|---|---|
| `design` | none new | always | the three files (the person's words in `feedback.md`) |
| `review` | `work`: `{"path": "."}` | if-changed | the three files; reviews incrementally |
| `report` | `work`: `{"path": "."}`, `findings`: `{"from": "review", "file": "review-findings.md"}` | if-changed | the three files |
| merge loop steps | none new | always | the three files |

Reading the whole tree is enough here: in the design loop only `design` (and `review`, whose reads are taken after its
own edits) change the tree; `report` writes its page outside it and `approve` writes nothing. So `review` and `report`
are kept exactly when the round left the work as they last saw it, and run when main was merged in at `design`'s start
(#362) or the design changed.

The merge loop declares no `if-changed` step on purpose: `docs`, `complete` and `gate` all may change the tree, so a
step after one of them would find its tree read changed on almost every round. In this task the merge loop gains the
three files only; its saving (an incremental gate) is the follow-up above.

**Expected saving, stated honestly.** The `design` step runs on every round and almost always edits the design, so
`review` and `report` are kept only in the rare round where the design comes back identical. Most of the saving is
**partial review**: the Opus review re-running only the lenses the change and the feedback touch. This is an
expectation; the acceptance criteria require the measure: the per-step spend (the run log's own, `kept` rows at zero)
of two real design loops before this change and two after, reported in two parts: how many rounds kept a step, and what
the incremental review saved. If kept rows stay near zero, the `if-changed` policy is marked for review, not extended.

### Script steps that report an outcome (raised during this redesign)

Run e7d0 of #346 went back to Build after the merge approval because `merge-gate` failed with a merge conflict: its
`on_fail` is `{back_to: build, retries: 1}` whatever the reason, so a plain conflict repeated Build, Docs, Verify,
Complete and the gate, and cancelled the approval bound to the head. That is routing (`flow._after`), not a re-run
decision, and this design does not change it; it is an Open Question with a follow-up task. The two combine: once a
conflict path merges and returns to `verify`, every `if-changed` step whose reads the merge did not touch is kept. This
design adds no graph feature; the follow-up extends an existing one (`exits`) to script steps rather than adding a
second routing mechanism.

### Code examples

```python
# plugins/factory/sfactory/rerun.py
"""Whether a step the run comes back to runs again or keeps its result (docs/designs/363-*). Pure: no I/O, no clock.

    POLICIES                    always (the default: run on every entry) · if-changed (keep while its reads are the same)
    Reads                       a digest of the step's definition and of each declared input (None: could not be read)
    Before                      the step's latest ended row in the run: its result, attempt, reads, the attempt that stands
    decide(policy, before, now, forced) -> Decision    run or keep, and why (one of WHY)
    say(decision) -> str        the reason in the person's words: the one wording for every page and the terminal
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field

from . import closed

POLICIES = ("always", "if-changed")
DEFAULT = "always"
STANDS = ("ok", "kept")  # a step's results a later entry may keep
WHY = ("no-result", "forced", "always", "unreadable", "changed", "same")


def digest(*parts: str | bytes) -> str:
    """One sha256 of the parts, each length-prefixed so that ("ab", "c") and ("a", "bc") differ."""
    h = hashlib.sha256()
    for part in parts:
        data = part.encode() if isinstance(part, str) else part
        h.update(f"{len(data)}:".encode())
        h.update(data)
    return h.hexdigest()


@dataclass(frozen=True)
class Reads:
    definition: str | None
    inputs: Mapping[str, str | None] = field(default_factory=dict)

    @property
    def readable(self) -> bool:
        return self.definition is not None and all(v is not None for v in self.inputs.values())

    def to_json(self) -> str:
        return json.dumps({"definition": self.definition, "inputs": dict(self.inputs)}, sort_keys=True)

    @staticmethod
    def from_json(text: str) -> Reads | None:
        """The reads a row recorded; None for a row with none, or one that cannot be read (then the step runs)."""
        if not text:
            return None
        try:
            raw = json.loads(text)
        except ValueError:
            return None
        if not isinstance(raw, dict) or not isinstance(raw.get("inputs"), dict):
            return None
        return Reads(raw.get("definition"), dict(raw["inputs"]))


def changed(now: Reads, before: Reads) -> tuple[str, ...]:
    """The names of the reads whose digest differs, `definition` first."""
    names = sorted(n for n in set(now.inputs) | set(before.inputs) if now.inputs.get(n) != before.inputs.get(n))
    return tuple((["definition"] if now.definition != before.definition else []) + names)


@dataclass(frozen=True)
class Before:
    result: str
    attempt: int
    reads: Reads | None
    stands: int  # the attempt whose result stands: its own, or for a kept row the attempt it kept


@dataclass(frozen=True)
class Decision:
    keep: bool
    why: str
    names: tuple[str, ...] = ()
    stands: int = 0

    def to_json(self) -> str:
        return json.dumps({"keep": self.keep, "why": self.why, "names": list(self.names), "stands": self.stands})

    @staticmethod
    def from_json(text: str) -> Decision | None:
        if not text:
            return None
        try:
            raw = json.loads(text)
        except ValueError:
            return None
        if not isinstance(raw, dict) or raw.get("why") not in WHY:
            return None
        return Decision(bool(raw.get("keep")), raw["why"], tuple(raw.get("names") or ()), int(raw.get("stands") or 0))


def decide(policy: str, before: Before | None, now: Reads | None, forced: bool) -> Decision:
    """Run or keep a step being entered. First match wins; the order is the contract (design #363, "Policy")."""
    if policy not in POLICIES:
        raise ValueError(f"no re-run policy `{policy}` (known: {', '.join(POLICIES)})")
    if before is None or before.result not in STANDS:
        return Decision(False, "no-result")
    if forced:
        return Decision(False, "forced")
    if policy == "always":
        return Decision(False, "always")
    if now is None or before.reads is None or not now.readable or not before.reads.readable:
        return Decision(False, "unreadable")
    if names := changed(now, before.reads):
        return Decision(False, "changed", names)
    return Decision(True, "same", stands=before.stands)


_WORDS = closed.covering("rerun._WORDS", WHY, {
    "no-result": "Runs: no result of it stands in this run yet.",
    "forced": "You asked for every step to run again.",
    "always": "Runs every time.",
    "unreadable": "Runs: what it reads could not be checked.",
    "changed": "Runs: what it reads changed ({names}).",
    "same": "Kept: what it reads is the same as at attempt {stands}; that result stands.",
})


def say(decision: Decision) -> str:
    names = ", ".join("its setup" if n == "definition" else n for n in decision.names)
    return _WORDS[decision.why].format(names=names, stands=decision.stands)
```

```python
# plugins/factory/sfactory/runlog.py  (the steps table in SCHEMA; StepRow; _load; begin; end; the new passed)
CREATE TABLE IF NOT EXISTS steps(run TEXT, seq INTEGER, step TEXT, attempt INTEGER, begun TEXT, ended TEXT,
    result TEXT, model TEXT, auto INTEGER NOT NULL, who TEXT NOT NULL, person INTEGER NOT NULL,
    cause TEXT NOT NULL DEFAULT '', basis TEXT NOT NULL DEFAULT '', reads TEXT NOT NULL DEFAULT '',
    why TEXT NOT NULL DEFAULT '', PRIMARY KEY(run, seq));

# StepRow gains, after `basis`:
    reads: str = ""  # an if-changed step's reads (rerun.Reads JSON), recorded when it ends or is kept
    why: str = ""  # why it ran or was kept (rerun.Decision JSON); on a human answer, `forced` when the person asked for every step


def _load(con: sqlite3.Connection, row: tuple) -> Run:
    got = dict(zip(RUN_FIELDS, row))
    run = Run(**{**got, "data": json.loads(got["data"]), "person": bool(got["person"])})
    run.steps = [StepRow(*r[:7], auto=bool(r[7]), who=r[8], person=bool(r[9]), cause=r[10], basis=r[11], reads=r[12],
                         why=r[13])
                 for r in con.execute(
        "SELECT seq, step, attempt, begun, ended, result, model, auto, who, person, cause, basis, reads, why FROM steps "
        "WHERE run=? ORDER BY seq",
        (run.id,))]
    return run


def begin(run_id: str, step: str, model: str = "", why: str = "") -> StepRow:
    run = _need(run_id)
    if run.ended:
        raise RunLogError(f"run `{run_id}` has ended ({run.result})")
    if run.open_step:
        raise RunLogError(f"step `{run.open_step.step}` is still open in run `{run_id}`")
    row = StepRow(seq=len(run.steps) + 1, step=step, attempt=run.attempts(step) + 1, begun=now(), model=model, why=why)
    con = connect()
    try:
        con.execute("INSERT INTO steps(run, seq, step, attempt, begun, ended, result, model, auto, who, person, why) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, row.seq, row.step, row.attempt, row.begun, None, None, row.model, int(row.auto),
                     row.who, int(row.person), why))
        con.commit()
    finally:
        con.close()
    return row


def end(run_id: str, result: str, auto: bool = False, who: str = "", person: bool = False, cause: str = "",
        basis: str = "", reads: str = "", why: str | None = None) -> StepRow:
    """The open step ends. `why` None keeps the reason it began with."""
    run = _need(run_id)
    row = run.open_step
    if row is None:
        raise RunLogError(f"no step is open in run `{run_id}`")
    row.ended, row.result, row.auto, row.who, row.person = now(), result, auto, who, person
    row.cause, row.basis, row.reads = cause, basis, reads
    row.why = row.why if why is None else why
    con = connect()
    try:
        con.execute("UPDATE steps SET ended=?, result=?, auto=?, who=?, person=?, cause=?, basis=?, reads=?, why=? "
                    "WHERE run=? AND seq=?",
                    (row.ended, result, int(auto), who, int(person), cause, basis, reads, row.why, run_id, row.seq))
        con.commit()
    finally:
        con.close()
    return row


def passed(run_id: str, step: str, result: str, why: str = "", reads: str = "") -> StepRow:
    """A step the run passes over without running it (`skipped`: its `when` is not set; `kept`: its result stands):
    its row begun and ended in one write, so a retried `flow_next` never finds it open."""
    run = _need(run_id)
    if run.ended:
        raise RunLogError(f"run `{run_id}` has ended ({run.result})")
    if run.open_step:
        raise RunLogError(f"step `{run.open_step.step}` is still open in run `{run_id}`")
    at = now()
    row = StepRow(seq=len(run.steps) + 1, step=step, attempt=run.attempts(step) + 1, begun=at, ended=at, result=result,
                  reads=reads, why=why)
    con = connect()
    try:
        con.execute("INSERT INTO steps(run, seq, step, attempt, begun, ended, result, model, auto, who, person, reads, why) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, row.seq, step, row.attempt, at, at, result, "", 0, "", 0, reads, why))
        con.commit()
    finally:
        con.close()
    return row
```

```python
# plugins/factory/sfactory/outputs.py  (beside snapshot and changes)
def object_id(root: Path, tree: str, path: str) -> str | None:
    """The git object id of `path` in the snapshot `tree` (a blob for a file, a tree for a folder, `tree` itself for
    "."): a digest of its content. None when it is not there or git cannot tell."""
    if not tree or not path:
        return None
    spec = tree if path.strip("/") in ("", ".") else f"{tree}:{path.strip('/')}"
    done = subprocess.run(["git", "rev-parse", "--verify", "--quiet", spec], cwd=root, capture_output=True, text=True)
    return (done.stdout.strip() or None) if done.returncode == 0 else None
```

```python
# plugins/factory/sfactory/sdlc.py  (changed lines)
COMMON_KEYS = frozenset({"id", "block", "stage", "description", "when", "requires", "rerun"})  # a step's own: no default


def rerun_problems(step: dict[str, Any], kind: str) -> list[str]:
    """`rerun`: always (the default) or if-changed, on an agent or script step, and an if-changed step that can be
    compared."""
    value = step["rerun"]
    if kind == "human":
        return ["rerun: a human step is asked every time; it has no re-run policy"]
    if value not in rerun.POLICIES:
        return [f"rerun: one of {', '.join(rerun.POLICIES)}"]
    if value == "always":
        return []
    inputs = step.get("inputs") or {}
    found = []
    if not inputs:
        found.append("rerun: an if-changed step declares what it reads (`inputs`); with none it would never run again")
    if any(isinstance(i, dict) and "source" in i for i in inputs.values()):
        found.append("rerun: an if-changed step cannot read a `source` (made when the step starts); read its path")
    if step.get("requires"):
        found.append("rerun: a step that `requires` a decision checks it every time; it cannot be if-changed")
    return found
```

`_step_problems` calls `rerun_problems(step, kind)` when `"rerun" in step`, beside its `requires` and `when` checks.
Being a common key, `rerun` is refused by the `[defaults.*]` and block-defaults checks as "not a ... setting".

```python
# plugins/factory/sfactory/flow.py  (in _entry, beside `entry["inputs"]`)
    entry["rerun"] = value.get("rerun", rerun.DEFAULT) if block.kind != "human" else rerun.DEFAULT

# (module level, beside the per-form tables)
GOES_ON = ("ok", "skipped", "kept")  # a step's results after which the run goes on to the following step


def _advance(project: sdlc.Project, run: runlog.Run, decide: bool = True) -> dict[str, Any]:
    """The run's next step. `decide`: run or keep an entered step (only `advance`, the flow_next activity); without it
    (`_expect`) the step is returned undecided and no `kept` row is written."""
    entries = plan(project, run.process)
    by, order = {e["id"]: e for e in entries}, [e["id"] for e in entries]
    while True:
        if run.ended:
            return {"state": "done", "result": run.result, "run": run.id}
        if (open_step := run.open_step) is not None:
            return _view(by[open_step.step], open_step.attempt, True)
        target = order[0] if not run.steps else _after(run, by, order, project.catalog.sleep_retries)
        if isinstance(target, tuple):
            run = runlog.finish(run.id, target[1])
            miss(run, by)
            continue
        entry = by[target]
        if entry.get("when") and not run.data.get(entry["when"]):  # not asked for in this run: passed over
            runlog.passed(run.id, target, "skipped")
            run = _reload(run.id)
            continue
        if entry["kind"] == "human":
            if passes(entry):
                runlog.begin(run.id, target)
                runlog.end(run.id, "approved", auto=True, basis=version(run) if entry.get("binds") == "head" else "")
                run = _reload(run.id)
                continue
            return _view(entry, run.attempts(target) + 1, False)
        attempt = run.attempts(target) + 1
        if not decide:
            return _view(entry, attempt, False)
        verdict, now = entering(project, run, entry)
        if verdict.keep:  # its result stands: a row says so, and the run goes on
            runlog.passed(run.id, target, "kept", why=verdict.to_json(), reads=now.to_json() if now else "")
            run = _reload(run.id)
            continue
        _hand_on(run, target, attempt, verdict)
        return _view(entry, attempt, False)


def _hand_on(run: runlog.Run, step: str, attempt: int, verdict: rerun.Decision) -> None:
    """The decision to run, for the step's row: `decision.json` in its inputs folder, written once per attempt (a retried
    flow_next keeps the first). `_begin` and `_execute` read it (`_decided`); nothing decides a second time."""
    target = inputs_folder(run.id, step, attempt) / "decision.json"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(verdict.to_json())


def _decided(run: runlog.Run, step: str, attempt: int) -> str:
    """The decision `advance` handed on for this attempt; "" when none was (the row then has no reason)."""
    try:
        return (inputs_folder(run.id, step, attempt) / "decision.json").read_text()
    except OSError:
        return ""


def _expect(project: sdlc.Project, run: runlog.Run, step: str, kinds: Iterable[str]) -> dict[str, Any]:
    nxt = _advance(project, run, decide=False)  # never decides, never writes a kept row
    ...  # the rest unchanged


def entering(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> tuple[rerun.Decision, rerun.Reads | None]:
    """Run or keep the step the run is about to enter, and its reads now (None unless it is if-changed). The one caller
    of `rerun.decide`, reached only from `_advance` (the engine's flow_next activity), so the answer is in the history."""
    ended = [r for r in run.steps if r.ended]
    mine = [r for r in ended if r.step == entry["id"]]
    before = None
    if mine:
        last = mine[-1]
        was = rerun.Decision.from_json(last.why)
        before = rerun.Before(last.result or "", last.attempt, rerun.Reads.from_json(last.reads),
                              was.stands if last.result == "kept" and was else last.attempt)
    forced = bool(mine) and any(r.seq > mine[-1].seq and (d := rerun.Decision.from_json(r.why)) is not None
                                and d.why == "forced" for r in ended)
    now = reads(project, run, entry) if entry["rerun"] == "if-changed" else None
    try:
        return rerun.decide(entry["rerun"], before, now, forced), now
    except ValueError as e:  # a pinned flow `sdlc check` would refuse: a permanent failure, named
        raise FlowError(f"step `{entry['id']}`: {e}") from e


def reads(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> rerun.Reads:
    """What the step reads now, as digests: its definition (the planned entry, as pinned at the run's start) and each
    input by its form (`_DIGEST`); None for what cannot be read. One snapshot of the working tree serves every path."""
    items = entry.get("inputs", {})
    tree = ""
    if any(sdlc.input_kind(i) == "path" for i in items.values()):
        try:
            tree = outputs.snapshot(Path(run.root))
        except OSError:
            tree = ""
    definition = rerun.digest(json.dumps(entry, sort_keys=True, default=str))
    return rerun.Reads(definition, {name: _DIGEST[sdlc.input_kind(item)](project, run, item, tree)
                                    for name, item in items.items()})


def _file_digest(path: Path | None) -> str | None:
    try:
        return rerun.digest(path.read_bytes()) if path is not None else None
    except OSError:
        return None


def _decision_digest(project: sdlc.Project, run: runlog.Run, item: Any, tree: str) -> str | None:
    row = decision(run, item["decision"], project.catalog.human_outcomes)
    return rerun.digest(str(row.seq), row.result or "") if row else rerun.digest("none")


def _template_digest(project: sdlc.Project, run: runlog.Run, item: Any, tree: str) -> str | None:
    found = templates.resolve(project.dir, item["template"])
    return rerun.digest(found.text) if found is not None else None


# What each input form is digested from, for an if-changed step; keyed by `sdlc.INPUT_FORMS` (`closed.covering`).
_DIGEST = closed.covering("flow._DIGEST", sdlc.INPUT_FORMS, {
    "text": lambda project, run, item, tree: rerun.digest(item),
    "data": lambda project, run, item, tree: rerun.digest(str(run.data.get(item["data"]) or item.get("default", ""))),
    "from": lambda project, run, item, tree: _file_digest(_latest_kept(run, item["from"], item["file"])),
    "template": _template_digest,
    "source": lambda project, run, item, tree: None,  # made when the step starts; refused on if-changed by sdlc
    "decision": _decision_digest,
    "path": lambda project, run, item, tree: outputs.object_id(Path(run.root), tree, item["path"]),
})
```

No other per-form table changes: no input form is added (`_VALUE`, `_PREPARE` and `_ABOUT` stay as they are).

The re-entry files replace `reentry` (its body moves to `feedback`, unchanged but for the forced line):

```python
# plugins/factory/sfactory/flow.py
REENTRY_FILES = ("feedback.md", "previous.md", "changes.md")


def sent_back(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> bool:
    """The step runs again because something sent it back (the catch-up merge of #362 is for such a step)."""
    return bool(feedback(project, run, entry))


def reentry_files(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any], attempt: int) -> list[Path]:
    """The three files a step that ran before in this run is given, in its inputs folder; [] the first time. Written
    once per attempt: the prompt built in flow_next and a session's begin name the same content."""
    last = next((o for o in reversed(runlog.outputs(run.id)) if o["step"] == entry["id"] and o["attempt"] < attempt),
                None)
    if last is None:
        return []
    folder = inputs_folder(run.id, entry["id"], attempt)
    folder.mkdir(parents=True, exist_ok=True)
    root = Path(run.root)
    try:
        now = outputs.snapshot(root)
    except OSError:
        now = ""
    kept = ", ".join(k["name"] for k in last["kept"]) or "none"
    texts = {
        "feedback.md": feedback(project, run, entry) or "Nothing sent this step back; the run came round to it again.",
        "previous.md": (f"Your last attempt ({last['attempt']}): output folder "
                        f"{outputs.folder(run.id, entry['id'], last['attempt'])}; kept files: {kept}.\n"
                        f"It said: {last['summary'] or 'nothing'}\n"),
        "changes.md": _changes_text(project, root, last["after"], now),
    }
    for name, text in texts.items():
        target = folder / name
        if not target.exists():
            target.write_text(text)
    return [folder / name for name in REENTRY_FILES]


def _changes_text(project: sdlc.Project, root: Path, before: str, now: str) -> str:
    unknown = "What changed since your last attempt could not be told; read the work as it is.\n"
    if not before or not now:
        return unknown
    try:
        files = outputs.changes(root, before, now, outputs.sort_rules(project.cfg))
    except OSError:  # e.g. the earlier snapshot tree was pruned by `git gc` while the run waited for a person
        return unknown
    if not files:
        return "Nothing in the work changed since your last attempt.\n"
    lines = [f"Since your last attempt the work changed in {len(files)} file(s). The patch: git diff {before} {now} -- <path>"]
    lines += [f"- {f['path']}: {f['change']}" + (f" (+{f['added']} -{f['removed']})" if f["added"] is not None else "")
              for f in files]
    return "\n".join(lines) + "\n"
```

`feedback(project, run, entry)` is today's `reentry` body, renamed, with one more reason line when the latest answer
after the step's last row has `why` `forced`: "- The person asked for every step to run again in full." `context()`
replaces its `reentry` call with:

```python
# plugins/factory/sfactory/flow.py  (in context, replacing `if again := reentry(...)`)
    if files := reentry_files(project, run, entry, attempt):
        lines.append("This step runs again. Read first: " + ", ".join(str(f) for f in files)
                     + " (why it runs again, your last attempt, what changed since).")
```

and `_begin`'s catch-up condition becomes `run.executor == "engine" and sent_back(project, run, entry)`.

Where a step starts and ends:

```python
# plugins/factory/sfactory/flow.py  (_begin: the row; _end and _execute: the reads)
    row = runlog.begin(run_id, step, used, why=_decided(run, step, run.attempts(step) + 1))
    ...
    runlog.end(run_id, result, reads=_reads_at_end(project, run, entry))


def _reads_at_end(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> str:
    """An if-changed step's reads as it leaves them: what the next entry compares against (its own edits included)."""
    return reads(project, _reload(run.id), entry).to_json() if entry.get("rerun") == "if-changed" else ""
```

`_execute` begins its row with `runlog.begin(run_id, step, why=_decided(run, step, run.attempts(step) + 1))` and ends it with
`runlog.end(run_id, ..., cause=..., reads=_reads_at_end(project, run, entry))`. In `_after`, the engine-resume branch
reads `last.result in GOES_ON` and `if result == "skipped":` becomes `if result in ("skipped", "kept"):`.

```python
# plugins/factory/sfactory/flow.py  (answer: the force flag)
def answer(project: sdlc.Project, run_id: str, step: str, outcome: str, who: str = "",
           person: bool = False, note: str = "", again: bool = False, full: bool = False) -> dict[str, Any]:
    """A human step's answer: one of the catalog's outcomes, which picks the step's exit; recorded with who gave it
    and whether a person did. `note`: the person's words, kept with the step for the one that runs again. `full`: with
    `changes`, every step the run enters again runs, kept or not. `again`: the engine is trying the same answer a second
    time, so one already recorded stands."""
    if outcome not in project.catalog.human_outcomes:
        raise FlowError(f"an answer is one of {', '.join(project.catalog.human_outcomes)}")
    if problem := full_problem(outcome, full):
        raise FlowError(problem)
    run = _reload(run_id)
    if again and run.steps and (last := run.steps[-1]).ended and (last.step, last.result, last.who) == (step, outcome, who):
        _keep_words(run_id, last, step, note)
        return {"step": step, "ok": True, "result": outcome}
    entry = _expect(project, run, step, ("human",))
    if run.open_step is None:
        runlog.begin(run_id, step)
    basis = version(run) if entry.get("binds") == "head" else ""
    row = runlog.end(run_id, outcome, who=who, person=person, basis=basis,
                     why=rerun.Decision(False, "forced").to_json() if full else "")
    _keep_words(run_id, row, step, note)
    return {"step": step, "ok": True, "result": outcome}


def full_problem(outcome: str, full: bool) -> str:
    """The one rule of the force flag, in its words for every face: it goes only with asking for changes."""
    return ("“Run every step again” goes only with Ask for changes: untick it, or ask for changes."
            if full and outcome != "changes" else "")


def reason(row: runlog.StepRow) -> str:
    """The row's reason line for the run page and the terminal; "" for a first pass or a row with no decision."""
    decision = rerun.Decision.from_json(row.why)
    if decision is None or (decision.why == "no-result" and row.attempt == 1):
        return ""
    return rerun.say(decision)
```

`flow.py` imports `rerun`, which imports nothing of `flow`.

```python
# engine/engine/workflows/flow.py  (in _drive: the one change)
        if inp.trigger == "answer" and inp.answer_step:
            await self._state("flow_answer", step_in.model_copy(update={
                "step": inp.answer_step, "outcome": inp.answer, "who": inp.who, "person": inp.person,
                "note": inp.answer_note, "full": inp.answer_full}), FlowStepResult)
```

```python
# engine/engine/ops.py  (answer_flow: the signature, the refusal and the input; the rest unchanged)
async def answer_flow(client: Client, settings: EngineSettings, run_id: str, step: str, outcome: str,
                      who: Who = "cli", ticked: set[int] | bool = False, person: bool = True, note: str = "",
                      full: bool = False) -> str:
    ...
    if problem := factory_flow.full_problem(outcome, full):
        raise OpError(problem)
    ...
        client, FlowInput(ref=ref, run_id=run_id, target=run.target, subject=run.subject, who=who, person=person,
                          trigger="answer", answer_step=step, answer=outcome, answer_note=note, answer_full=full),
```

The `answer` action in `engine/engine/api.py` gains `Field("full", "with outcome changes: run every step again", required=False)`
and `_answer` passes `full=f.get("full", "") in ("1", "true", "on")`. The box in `inbox_pages.py` is
`<label class="box"><input type="checkbox" name="full" value="1"> Run every step again <span class="note">Nothing is
kept, and the reviews run in full instead of only on what changed.</span></label>`, appended to the changes
reveal's `words` and, on the decide form, in a `<fieldset>` with the legend "With Ask for changes" after `note_field`.

```json
// plugins/factory/sdlc/flows/feature-delivery.json  (the keys merged into the two steps; the rest stays)
{"id": "review", "inputs": {"work": {"path": "."}}, "makes": ["review-findings.md"], "rerun": "if-changed"},
{"id": "report", "inputs": {"work": {"path": "."}, "findings": {"from": "review", "file": "review-findings.md"}},
 "rerun": "if-changed"}
```

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where reads are recorded | On the step's existing run-log row, when it ends | One store; the step's own edits are its baseline, which gives early cutoff without a `writes` declaration |
| Policies | `always` (default), `if-changed` | LangGraph's opt-in node cache; nothing else is needed by the two loops |
| Partial work | In the review skill (`review-design` first) | CodeRabbit and Devin do it in the reviewer; the engine stays ignorant of lenses |
| Re-entry context | Three fixed files, no setting | Agent SDK: pass results to a fresh session; just-in-time paths cost one prompt line |
| What the shipped steps read | The whole working tree (`{"path": "."}`) | No registry, no variable, no second owner of where a design lives; wider reads only run more often |
| Temporal | Decisions in `flow_next` only (`_expect` never decides); one forwarded flag | Replay-safe by construction, proved on a recorded history |
| Stored data | Two columns, runs store v6 | The repo's rule: a schema change is a new store version (stores.py) |

## Constraints & Verification

- Names: module `rerun.py`; step key `rerun`; result `kept`; files `feedback.md`, `previous.md`, `changes.md`,
  `decision.json` (inputs folder), `review-findings.md`; answer flag `full` (`answer_full` on `FlowInput`).
- Imports: `rerun.py` imports only the standard library and `closed`. `sdlc.py` imports `rerun` for `POLICIES`. The
  Desk and the terminal word a reason through `flow.reason` (the Desk through `engine.factory`, which already exports `flow`); only `rerun.say` holds
  the words. The force rule's words are `flow.full_problem`'s alone.
- The new table `_DIGEST` is keyed by `sdlc.INPUT_FORMS` (`closed.covering`): a form added later without its digest
  stops the import.
- Errors: a read that cannot be made is `None` and the step runs (`unreadable`), never an exception; a row whose `reads`
  or `why` cannot be parsed counts as no reads (run); an unknown policy in a pinned flow is a `FlowError` naming the step
  (raised by `entering` from `decide`'s `ValueError`), which `flow_next` turns into its non-retryable refusal (today it
  lets a `FlowError` through as a plain exception, retried three times; this task wraps it with `_flow_error`)
  (and `sdlc check` refuses it first); `full` with any outcome but `changes` is refused by `ops.answer_flow` and `flow.answer`.
- A human step is never kept (it cannot carry `rerun`). A kept step never changes the head, so a `binds: head`
  approval stays valid exactly when the work is the same.
- Stored data: `runs` store version 6. As with every version, executions open at deploy finish on the build they
  started on (stores.py, the engine's retire), and nothing is migrated. A run waiting in the inbox has no open
  execution: its answer starts a workflow on the new build, which reads v6 and does not find it. That is the repo's
  existing rule for every `runs` version, accepted here; the deploy note says to answer or
  stop waiting runs first (Open Questions).
- Not to do: no step-specific code in `flow.py`; no field the workflow reads to choose a branch; no lens name in the
  engine; no project path in a shipped flow; no `kept` without its reason row.
- Gate: `factory verify` (`factory verify --list` shows what it runs), plus the engine's own checks for `engine/`.

## Testing Approach

Contract tests first (rule 1), then one end-to-end test per phase through the real layers: no mock of the part under
test (`testing.real-subject`) and no paid call (`testing.no-live-calls`). Nothing in the factory is faked: in the
session executor the test does what the conversation does for an agent step (writes the files, then `flow.end`); in the
engine the agent is the project's `[agent] command` set to the shell stand-in of `engine/tests/test_flow_engine.py`, so
the real agent activity runs a real process that costs nothing. The one thing no test proves is what a model does with
the three files; the measure in the acceptance criteria covers that.

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| A1 | The decision table | `tests/test_rerun.py` | unit | Each row of the policy table, in order, with the expected `why`, `names` and `stands` |
| A2 | Safety invariants over every combination | `tests/test_rerun.py` | unit | `itertools.product` of policy × before (none, ok, kept, failed, no reads, unreadable reads) × now (equal, changed input, changed definition, unreadable, None) × forced: `keep` only when the policy is `if-changed`, before is ok or kept, not forced, both readable and equal; `always` never keeps |
| A3 | Digests and JSON | `tests/test_rerun.py` | unit | `digest` length-prefixing; `Reads`/`Decision` round-trip; a damaged JSON gives None; `say` words every `WHY` code and names no run-log seq |
| A4 | Base end to end | `tests/test_rerun.py` | integration (temp run log) | `begin`/`end(reads=)` and `passed("kept", why=, reads=)` on a real run log; the reloaded rows carry `reads` and `why`; `decide` on the reloaded rows keeps, then runs after a changed read; `end` with `why=None` keeps the begin reason |
| B1 | Kept when unchanged | `tests/test_rerun.py` | integration (temp run log and git repo) | A test flow write (always) → check (if-changed, reads a path) → ask (human, changes → write): `check` edits the path it reads in round 1 (its own edits are its baseline); after `changes` with the path untouched, `check` gets a `kept` row with `same` and the run goes on to `ask`; a second untouched round keeps it again, and both kept rows say `stands` = 1, the attempt that ran (worked in the test: the first kept row is attempt 2, so a wrong `stands` would read 2) |
| B2 | Runs when changed, forced, failed or unreadable | `tests/test_rerun.py` | integration | A changed path names it in `changed`; `answer(full=True)` runs it (`forced` on both rows); a failed last attempt gives `no-result`; a missing `from` file and a `path` absent from the tree give `unreadable`; a changed step instruction between rounds gives `changed` with names (`definition`,), worded "its setup" by `reason` (B1's keep proves the definition digest is stable across `plan()` calls) |
| B3 | Decisions and the force rule | `tests/test_rerun.py` | integration | The same outcome at two answers changes the `decision` digest; `full` with `approved` is refused with `full_problem`'s words |
| B4 | Re-entry files | `tests/test_rerun.py` | integration | A step sent back gets `feedback.md` (the person's words), `previous.md` (its folder and kept files) and `changes.md` (the changed path) named in `context()`; calling `context()` twice leaves the first files; the first entry gets none; an untouched round's `changes.md` says "Nothing in the work changed", and one whose earlier output has no `after` tree, or an `after` tree not in the object store, says "could not be told" |
| B5 | Retries, passes and one decision | `tests/test_rerun.py` | integration | `advance` twice in a row leaves one kept row and one `decision.json`; a `when`-skipped step is one row; the `why` on a run row equals the one `advance` returned, even when the tree changes between `advance` and `begin`; `begin` on an `if-changed` step whose reads are unchanged writes no `kept` row and does not fail with "the run's next step is"; a script step with `if-changed` is kept on an identical tree |
| B6 | Validation | `tests/test_rerun.py` | unit | `sdlc` refuses an unknown policy, `rerun` on a human step, `if-changed` with no inputs, with a `source`, with `requires`, and `rerun` in `[defaults.agent]` and in a block's defaults |
| B7 | An unknown policy in a pinned flow | `tests/test_rerun.py` | integration | A pinned flow with `rerun: "bogus"` (written past `sdlc check`): `advance` raises a `FlowError` naming the step and writes no row |
| C1 | Answer path end to end | `engine/tests/test_flow_rerun.py` | integration (time-skipping test environment, real workflow and activities, the shell stand-in agent) | The forced case enters where the Desk form posts, the API's `answer` action with `full=on`: the answer row has `forced` and the `if-changed` step runs; without it the step is `kept` and the workflow never begins it; `full=on` with `approved` returns `full_problem`'s words and no workflow starts; a pinned flow with `rerun: "bogus"` fails the run after one `flow_next` attempt (non-retryable), naming the step |
| C2 | Desk | `engine/tests/test_flow_rerun.py` | integration | The box is in the inbox's changes reveal and grouped with the note on the decide form; the run page shows "✓ Kept", the reason line and no "(attempt N)" note on the kept row, "—" in Took/Model/Tokens/Cost of the kept row, and a total of $1.50 for rows of $0.40 and $1.10 and one kept row (0.40 + 1.10, worked in the test); a first-pass row shows no reason line |
| C3 | Replay | `engine/tests/test_flow_rerun.py` | integration | `temporalio.worker.Replayer` replays `engine/tests/histories/flow-answer-before-363.json` on the new workflow code |
| D1 | The shipped design loop | `tests/test_rerun.py` | integration (session executor, temp git repo, the shipped `feature-delivery` flow) | In round 1 the test's `review` edits the design, as the real review applies its findings; round 2, where the test's design step changes nothing, keeps `review` and `report` (so reads are taken at the step's end, not its start); round 3, where it edits the design, runs both, and the review's prompt names the three files with the edited design path in `changes.md`; `factory sdlc check` passes on the shipped flow |

Fixtures to reuse: the temp run log and session-executor setup of `tests/test_flow.py`;
`tests/isolation.py`; `engine/tests/repo_fixture.py`; the test-environment setup of `engine/tests/test_flow_engine.py`.

## Implementation Checklist

**Phase A: the base**

1. Measure first: from the run log, write down the per-step spend of the two most recent design loops (rounds after a "changes" answer) for the pull request's description.
2. Create `tests/test_rerun.py` with A1-A4 and see them fail.
3. Create `plugins/factory/sfactory/rerun.py`; A1-A3 pass.
4. Add `reads` and `why` to `plugins/factory/sfactory/runlog.py` (`SCHEMA`, `StepRow`, `_load`, `begin`, `end`) and `passed`; bump `runs` to 6 in `plugins/factory/sfactory/stores.py`.
5. Review phase A (`/factory:review-code`) and pass A4, the base's end-to-end test.

**Phase B: the flow wiring**

6. Add B1-B7 to `tests/test_rerun.py` and see each fail for its stated cause; then add `rerun` to `COMMON_KEYS` and `rerun_problems` to `plugins/factory/sfactory/sdlc.py`; B6 passes.
7. Add `object_id` to `plugins/factory/sfactory/outputs.py`.
8. Wire `plugins/factory/sfactory/flow.py`: `entry["rerun"]`, `GOES_ON` in `_after`, `_advance(decide=)` with `entering`, `_hand_on` and `_decided`, `_expect` without deciding, `reads`, `_DIGEST`, the `why` at begin and reads at end in `_begin`/`_end`/`_execute`, `feedback`/`sent_back`/`reentry_files` replacing `reentry`, `answer(full=)` and `full_problem`, `reason` used by `outputs_text`.
9. Break the wiring once (have `_begin` decide again) and see B5 fail naming the cause; restore it. Review phase B and pass B1-B7 in `tests/test_rerun.py`, the wiring's end-to-end tests.

**Phase C: the engine and the Desk**

10. Before changing any engine file, capture a FlowWorkflow history through an answer on the test environment (the scenario of `test_a_run_waits_for_a_person_then_goes_on_and_starts_the_flow_listening`, `handle.fetch_history()`, `to_json()`) into `engine/tests/histories/flow-answer-before-363.json`.
11. Create `engine/tests/test_flow_rerun.py` with C1-C3 and see C1 and C2 fail (C3 passes before the change and must keep passing). Add `answer_full` and `full` to `engine/engine/models.py`; forward it in `engine/engine/workflows/flow.py` and `engine/engine/activities/flows.py`, where `flow_next` also wraps a `FlowError` with `_flow_error`; add `full` and its refusal to `engine/engine/ops.py`; add the field to the `answer` action in `engine/engine/api.py`.
12. Add the box to both forms in `engine/engine/desk/inbox_pages.py`; add `RESULT_MARKS["kept"]`, the reason line (`flow.reason`) and the "—" cells to `engine/engine/desk/pages.py`.
13. Review phase C and pass C1-C3 in `engine/tests/test_flow_rerun.py`, the engine's end-to-end tests.

**Phase D: the shipped flow**

14. Add D1 to `tests/test_rerun.py` and see it fail on the shipped flow as it is. Update `plugins/factory/skills/review-design/SKILL.md`: keep `review-findings.md`; incremental on re-entry; full when forced, with no earlier findings, or on a rewrite.
15. Declare reads and `if-changed` on `review` and `report` in `plugins/factory/sdlc/flows/feature-delivery.json`, and `makes: ["review-findings.md"]` on `review`.
16. Document the `rerun` key, the re-entry files, `kept` and the force box in `docs/factory-sdlc.md`.
17. Review phase D and pass D1 in `tests/test_rerun.py`, the shipped flow's end-to-end test.
18. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `plugins/factory/sfactory/rerun.py` exists with `decide`, `Reads`, `Before`, `Decision`, `digest` and `say`, imports only the standard library and `closed`, and its contract tests (A1-A3) pass.
- [ ] A step with no `rerun` setting runs on every entry exactly as before (A2, and the existing flow tests unchanged and green).
- [ ] `decide` keeps a step only when its policy is `if-changed`, its latest ended row is `ok` or `kept`, the answer was not forced, and both its reads are readable and equal (A2).
- [ ] A kept step has a `kept` row written in one statement, with its reason and the attempt that stands, and the run goes on (B1, B5).
- [ ] A `decision` read changes digest on a new answer with the same outcome (B3).
- [ ] Only `advance` decides: `begin` and `execute` never write a `kept` row, and the reason on a run row is the one `advance` decided (B5).
- [ ] `rerun` is accepted only on an agent or script step itself, never in defaults (B6).
- [ ] A step that runs again gets `feedback.md`, `previous.md` and `changes.md`, named in its prompt and written once per attempt (B4).
- [ ] `engine/engine/workflows/flow.py` differs only by forwarding `answer_full`, and a history recorded before the change replays (C3).
- [ ] The Desk shows the box on both answer forms, "✓ Kept" and a one-line reason per step on the run page, and "—" for what a kept row did not measure (C2).
- [ ] `feature-delivery.json`: `review` and `report` are `if-changed` and read the working tree; in the shipped design loop an unchanged round keeps both, and an edited design runs both with the three files (D1).
- [ ] No file under `plugins/factory/` or `engine/` names a project, its folders or a reviewer lens (`tests/test_no_consumer_names.py` stays green).
- [ ] The pull request quotes the per-step spend of two real design loops before this change (checklist item 1) and two after it, read from the run log, in two parts: the rounds that kept a step, and what the incremental review saved.

## Open Questions

- [ ] Script steps that report an outcome (the merge-conflict case of run e7d0, #346). Recommended: a follow-up task after this one, in the merge loop, not part of this design: it is routing (`flow._after`), not a re-run decision. Shape: (1) a script block declares the outcome words it can report (the merge gate: `conflict`), written to its result like a summary; (2) `exits` becomes a setting of script steps too, the same table human steps use, with `failed` defaulting to today's `on_fail` (so `on_fail.back_to` becomes `exits.failed`: one routing mechanism, not two); (3) `feature-delivery` routes `conflict` to a short path (merge main, re-check, ask again). With this design in place, after the conflict is merged every `if-changed` step whose reads the merge did not touch is kept; the head-bound approval is asked again, as it must be.
- [ ] Incremental review in the merge loop's gate (`review-code`). Recommended: a follow-up task, a copy of the `review-design` change, once two measured design loops show the incremental review saves without missing findings; the gate already gets the three files here. Applied in this review to keep the task small.
- [ ] Runs waiting in the inbox across the deploy of `runs` v6 are not found by the new build. Recommended: accept it, as every earlier `runs` bump did, and answer or stop waiting runs before the upgrade; a guard in `factory engine upgrade` would be machinery for a once-per-schema event. Revisit if a bump ever has to keep waiting runs.
- [ ] Split the work? Recommended: no, one task built in the four phases above (each reviewed and proven by its own end-to-end test, one pull request per phase if the reviewer prefers smaller diffs), because each phase alone changes nothing a person sees until D.
- [ ] Should the definition digest include the skill's text? Recommended: no, because runs are pinned to the flow at their start (#359) and a skill edit mid-run is rare; the force box covers it. Revisit if the run log shows a kept step after a skill change that mattered.
- [ ] The design review's "rewrite" threshold (more than half of the design's lines changed means a full review). Recommended: half, as Devin reviews the whole PR when the change is large; tune it from the first measured rounds.
- [x] A per-step switch for the three re-entry files. Decided: not built; they are paths read on demand, so an unread file costs one prompt line.
- [x] A max-rounds cap. Decided: not built; both loops pass through a person's answer every round, and automatic loops already have `on_fail.retries`.
