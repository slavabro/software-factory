# Review: #381 — A quick flow for simple tasks, and an agent that chooses between it and the full flow

**Design:** [design.md](design.md)

## What This Does

A new flow, Quick change, for small tasks, which you pick per task.

- One short design step, then the build. No design review, report or approval of the design.
- A merge conflict takes the main flow's short path (merge main, re-check, ask you again).
- The gate, the review gate, your approval of the merge, the merge gate and the deploy watch stay.
- Start it from the Desk's Run menu or `factory task run KEY --flow quick-change`. No kind runs it by default.
- The agent that chooses between quick and full is left for a follow-up.

## New Files

- `plugins/factory/sdlc/flows/quick-change.json`
  The flow, written out whole.
- `plugins/factory/sdlc/blocks/quick-change.toml`, `plugins/factory/skills/quick-change/SKILL.md`
  The build step: a plan of a few lines, the change and its tests; it stops and says so when the task is not small.

## Modified Files

- `tests/test_delivery_flow.py`, `tests/test_sdlc.py`, `tests/test_reentry.py`
  Tests for the new flow, the block card's list, and the re-entry phrase.
- `docs/factory-sdlc.md`
  Lists the flow and says how to pick it.

Totals: 3 new (and this design folder), 5 modified

## Open Questions

- The chooser agent: a follow-up task, after a few real quick runs.
- UI changes are not screenshotted in the quick flow (the looks step needs a design). Recommended: the quick build writes a small looks block later.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
