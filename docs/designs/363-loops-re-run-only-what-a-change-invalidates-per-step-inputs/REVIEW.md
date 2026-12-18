# Review: #363 — Loops re-run only what a change invalidates

**Design:** [design.md](design.md)

## What This Does

When you send work back with "changes", a step can keep its result when nothing it reads has changed, and every step that runs again is told why, what it made last time and what changed since.

- A step may say "run only if what I read changed" (`if-changed`). Without that setting it runs every time, as today. When it is kept, the run page shows a row "✓ Kept" with one line saying which attempt's result stands.
- Every step that runs again gets three files: your feedback, its own previous output, and what changed since its last run. The design review uses them to review only what changed and to re-check its earlier findings, the way CodeRabbit and Devin review a new push.
- When you ask for changes you can tick "Run every step again": nothing is kept and the design review runs in full.
- First use: the design review and the report in the design loop. They read the whole working tree, so they are kept only when the round left the work exactly as they last saw it. The merge loop gets the three files only; its incremental review gate is a follow-up.
- Honest expectation: the design step edits the design on almost every round, so most of the saving is the partial review, not kept steps. The pull request must show the cost per step of two real design loops before and after, with kept rounds and review savings counted apart.

## Data Changes

- `steps` (run log table)
  Two new fields on the existing row: what a step read (`reads`, as digests) and why it ran or was kept (`why`). The run log's store moves to version 6, as the repo does for every schema change; nothing is migrated, so runs waiting in the inbox at that deploy should be answered or stopped first.

## New Files

- `plugins/factory/sfactory/rerun.py`
  The one small decision module: the two policies, the six reasons and their wording. No I/O.
- `tests/test_rerun.py`
  The decision's contract tests, then the base, the flow wiring and the shipped design loop tested end to end on a real run log and git repo.
- `engine/tests/test_flow_rerun.py` and `engine/tests/histories/flow-answer-before-363.json`
  The answer path (from the Desk's form) and the run page end to end, and a replay of a workflow history recorded before the change.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  Decides run or keep once, when the run picks its next step; writes the kept row; records what a step read when it ends; writes the three files; takes the "run every step again" flag and owns its one wording.
- `plugins/factory/sfactory/runlog.py`, `stores.py`
  The two new fields and a one-write row for a step the run passes over; the store's new version.
- `plugins/factory/sfactory/sdlc.py`, `outputs.py`
  The `rerun` key, allowed only on a step itself (never as a default), and its checks; a git read of a path's content.
- `plugins/factory/sdlc/flows/feature-delivery.json`
  The design review and the report declare what they read and run only if it changed.
- `plugins/factory/skills/review-design/SKILL.md`
  Keeps its findings and reviews incrementally when it runs again; full review when you force it or the design is largely rewritten.
- `engine/engine/` (`models.py`, `workflows/flow.py`, `activities/flows.py`, `ops.py`, `api.py`)
  Carry the flag from the Desk and the API to the run; refuse it with anything but "changes" before a run starts; a flow error in picking the next step is no longer retried.
- `engine/engine/desk/inbox_pages.py`, `pages.py`
  The box with its help line on both answer forms; the "Kept" mark and the reason line on the run page.
- `docs/factory-sdlc.md`

Totals: 4 new, 15 modified

## Key Decisions

- Why so much less than the first version? You asked to follow the state of the art and not over-engineer. No leading system has a triage step, re-run plans, part providers or a drift counter; the ones that save review cost do it inside the reviewer. Those parts, plus a design-folder path variable and a "words" input, are listed in the design as "deliberately not built", each with what would justify adding it.
- Why read the whole working tree instead of only the design folder? It needs no second copy of where a task's design lives, and in the design loop only the design changes the tree, so it keeps the same steps.
- The Temporal workflow does not change except for forwarding one flag; the decision is made once, in the activity that picks the next step, and a recorded history proves the new code replays the old.

## Open Questions

- Script steps that report an outcome (a merge conflict sent a run back to Build and cost a full round). Recommended: a follow-up task that lets script steps route by outcome through the same `exits` table human steps use, replacing `on_fail.back_to`, so there is one routing mechanism.
- Incremental review gate in the merge loop. Recommended: a follow-up, copying the design review's change once two measured design loops show it saves without missing findings.
- Runs waiting in the inbox when the new run-log version ships are not found by the new build. Recommended: accept it, as every earlier version did, and answer or stop waiting runs before the upgrade.
- Split the task? Recommended: no; build it in four reviewed phases, each with its own end-to-end test.
- Should a mid-run skill edit make a kept step run? Recommended: no; runs are pinned, and the force box covers it.
- When is a design change "large" enough for a full review? Recommended: more than half its lines changed, tuned from the first measured rounds.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
