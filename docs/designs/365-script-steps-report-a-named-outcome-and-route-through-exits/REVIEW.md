# Review: #365 — Script steps report a named outcome and route through exits

**Design:** [design.md](design.md)

## What This Does

A merge conflict at the end of a delivery run no longer sends the work back to Build.

- A script step can now name why it failed with one word its block declares (today only the merge gate, with `conflict`), and the flow routes that word through the same `exits` table a person's answer uses.
- `feature-delivery` and `quality-fix` handle `conflict` with a short path: the factory merges main, an agent resolves the conflict, the project's gate runs, the existing PR step pushes and re-holds, and you are asked for the merge again on the new head.
- Every other failure behaves as before: `on_fail` is untouched. `design-to-main`, which builds nothing, keeps sending a conflict back to Design.

## New Files

- `tests/test_script_outcomes.py`
  The end-to-end test on a real git conflict through the real flow runner (no model, no forge), plus the routing and edge cases on the shipped flows.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  One routing table for human and script steps; the reported word is recorded as the failure's cause; a step entered by such a word is told why and starts from current main.
- `plugins/factory/sfactory/runlog.py`
  The counter of transient failures becomes a counter of any named cause: it bounds the loop.
- `plugins/factory/sfactory/outputs.py`
  Reads the word from the step's result file.
- `plugins/factory/sfactory/sdlc.py`
  A script block may declare `outcomes`; a script step may have `exits`; the check refuses a word the block does not report.
- `plugins/factory/sfactory/merge/model.py`, `decide.py`, `cli.py`
  The gate names `conflict` for a conflicting PR and writes it to the step's result.
- `plugins/factory/sdlc/blocks/merge-gate.toml`
  Declares `conflict`.
- `plugins/factory/sdlc/flows/feature-delivery.json`
  Two new side steps (`sync`, `recheck`), entered only by the conflict route; the normal pass goes on past them.
- `plugins/factory/sdlc/flows/design-to-main.json`
  Leaves the new path out, so that flow behaves as today.
- `docs/factory-sdlc.md`, `tests/test_sdlc.py`, `tests/test_merge.py`
  Docs and tests.

Totals: 1 new, 13 modified. Engine, Desk, Temporal and the run store untouched.

## Key Decisions

- Why record the word as the failure's cause, not as a new result? The run log already has a cause column meaning "why it failed, when not the work"; the row stays "failed", so every page, report and resume rule that reads failures stays right and nothing stored changes.
- Why no shared list of words in the catalog, and no `exits.failed`? The block that runs the command is the one place that declares its words, and `on_fail` already routes a plain failure: one spelling for each route.
- Why reuse the existing PR step instead of a new push step? Re-running it rewrites the PR body, and the next step puts the task's closing reference back; a separate push step would have lost it.

## Open Questions

- Fold `on_fail` into `exits` everywhere? Recommended: not in this task, a follow-up if you want one spelling.
- Resolve the conflict with an agent or ask you? Recommended: an agent on Sonnet; the gate, CI and your approval still check it.
- Give the resolving step a skill of its own? Recommended: not now; the build skill's re-run section already does this on finished work.
- Re-run the review gate after the merge? Recommended: no; verify, CI and your approval cover it.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
