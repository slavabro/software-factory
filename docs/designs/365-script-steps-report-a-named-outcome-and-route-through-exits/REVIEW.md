# Review: #365 — Script steps report a named outcome and route through exits

**Design:** [design.md](design.md)

## What This Does

A merge conflict at the end of a delivery run no longer sends the work back to Build.

- A script step can now say why it failed with one word (today only the merge gate, with `conflict`), and the flow routes that word like a person's answer.
- `feature-delivery` and `quality-fix` handle `conflict` with a short path: merge main, resolve, re-check, push, and ask you for the merge again on the new head.
- Every other failure behaves as before; `on_fail` keeps working.

## Data Changes

- Nothing stored changes. The run log's `result` already holds a word per step; no store version bump.

## New Files

- `tests/test_script_outcomes.py`
  The end-to-end test: a real git conflict through the real flow runner, plus the routing cases.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  One routing table for human and script steps; records the reported word; a step entered by such a word is told why and starts from current main.
- `plugins/factory/sfactory/sdlc.py`, `plugins/factory/sdlc/catalog.toml`
  The closed list of words (`conflict`) and the check that refuses a typo or a word the block does not report.
- `plugins/factory/sfactory/merge/` (four files)
  The gate names `conflict` and writes it to the step's result.
- `plugins/factory/sdlc/blocks/merge-gate.toml`, `plugins/factory/sdlc/flows/feature-delivery.json`
  The block declares the word; the flow gets three steps (`sync`, `recheck`, `repush`) and the route.
- `plugins/factory/sfactory/outputs.py`, `plugins/factory/sfactory/runlog.py`
  Read the word; count how often it was reported.
- `docs/factory-sdlc.md`, `tests/test_sdlc.py`, `tests/test_merge.py`
  Docs and tests.

Totals: 1 new, 14 modified. Engine and Temporal untouched.

## Key Decisions

- `on_fail` stays as the default for `failed` rather than being rewritten everywhere: one router, no engine or Desk change. Moving every flow to `exits.failed` is a follow-up.
- The conflict is resolved by a cheap agent after the factory merges main, not by sending you a question; you still approve the result.
- At most five conflicts in a row, then the run fails.

## Risks

- The approval is asked again on every conflict: that is required, since it is bound to the old head.
- Extra steps in `feature-delivery` are jumped over on a normal pass by one `ok` exit; a flow that removes `name-in-pr` must keep that jump.
