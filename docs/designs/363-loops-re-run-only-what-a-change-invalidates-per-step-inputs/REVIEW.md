# Review: #363 — Loops re-run only what a change invalidates

**Design:** [design.md](design.md)

## What This Does

When you send work back with "changes", a step can keep its result when nothing it reads has changed, and every step that runs again is told why, what it made last time and what changed since.

- A step may say "run only if what I read changed" (`if-changed`). Without that setting it runs every time, as today. When it is kept, the run page shows a row "✓ Kept" with one line saying why and which attempt's result stands.
- Every step that runs again gets three files: your feedback, its own previous output, and what changed since its last run. The design review and the review gate use them to review only what changed and to re-check their earlier findings, the way CodeRabbit and Devin review a new push.
- When you ask for changes you can tick "Run every step again": nothing is kept and the reviews run in full.
- First use: the design review and the report in the design loop. The merge loop gets the incremental review gate.
- Honest expectation: the design step edits the design on almost every round, so most of the saving is the partial review, not kept steps. The pull request must show the cost per step of two real loops before and after.

## Data Changes

- `steps` (run log table)
  Two new fields on the existing row: what a step read (`reads`, as digests) and why it ran or was kept (`why`). The run log's store moves to version 6, as the repo does for every schema change; nothing is migrated.

## New Files

- `plugins/factory/sfactory/rerun.py`
  The one small decision module: the two policies, the six reasons and their wording. No I/O.
- `tests/test_rerun.py`
  The decision's contract tests, then the base and the flow wiring tested end to end on a real run log and git repo.
- `engine/tests/test_flow_rerun.py` and `engine/tests/histories/flow-answer-before-363.json`
  The answer path and the Desk end to end, and a replay of a workflow history recorded before the change.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  Decides run or keep when the run enters a step, writes the kept row, records what a step read when it ends, writes the three files, takes the "run every step again" flag.
- `plugins/factory/sfactory/runlog.py`, `stores.py`
  The two new fields and a one-write row for a step the run passes over; the store's new version.
- `plugins/factory/sfactory/sdlc.py`, `outputs.py`
  The `rerun` setting, a `words` input (your words at an answer), a `{design}` path for the task's design folder, and their checks; a git read of a path's content.
- `plugins/factory/sdlc/flows/feature-delivery.json`
  The design review and the report declare what they read and run only if it changed.
- `plugins/factory/skills/review-design/SKILL.md`, `review-code/SKILL.md`
  Keep their findings and review incrementally when they run again; full review when you force it or the change is large.
- `engine/engine/` (`models.py`, `workflows/flow.py`, `activities/flows.py`, `ops.py`, `api.py`)
  Carry the flag from the Desk and the API to the run; refuse it with anything but "changes" before a run starts.
- `engine/engine/desk/inbox_pages.py`, `pages.py`
  The box on both answer forms; the "Kept" mark and the reason line on the run page.
- `tests/test_delivery_flow.py`, `docs/factory-sdlc.md`

Totals: 4 new, 17 modified

## Key Decisions

- Why so much less than the first version? You asked to follow the state of the art and not over-engineer. No leading system has a triage step, re-run plans, part providers or a drift counter; the ones that save review cost do it inside the reviewer. Those parts are listed in the design as "deliberately not built", each with what would justify adding it.
- Why keep any engine change at all? Keeping a step whose reads are identical is cheap and safe (unknown means run), and the three files are what lets a reviewer work incrementally.
- The Temporal workflow does not change except for forwarding one flag; every decision is made in the activity that picks the next step, and a recorded history proves the new code replays the old.

## Open Questions

- Script steps that report an outcome (a merge conflict sent a run back to Build and cost a full round). Recommended: a follow-up task that lets script steps route by outcome through the same `exits` table human steps use, replacing `on_fail.back_to`, so there is one routing mechanism.
- Split the task? Recommended: no; build it in four reviewed phases, each with its own end-to-end test.
- Should a mid-run skill edit make a kept step run? Recommended: no; runs are pinned, and the force box covers it.
- When is a design change "large" enough for a full review? Recommended: more than half its lines changed, tuned from the first measured rounds.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
