# Review: #283 — factory sdlc show names, per step, the guidance and the block replacement in force

**Design:** [design.md](design.md)

## What This Does

`factory sdlc show` will tell you when a project has changed what a flow step runs.

- Under a step that has a guidance file, `show` prints `guidance <path>`.
- Under a step whose block the project swapped, `show` prints `replaced by <block>`.
- A step with neither looks as it does today.
- With `--json`, every step has `guidance` and `replaced_by` (empty text when none).

## Promises that change

- `show` names a step's guidance file and its replacing block when it has them, and nothing otherwise.
- For a replaced step the guidance shown is the replacement's, as that is what runs.

## Modified Files

- `plugins/factory/sfactory/sdlc.py`
  The step rows move into one function and gain the two fields.
- `tests/test_sdlc.py`
  Four cases: guidance, replacement, both, neither.
- `docs/factory-sdlc.md`
  Says what `show` lists, in the command summary and in its paragraph.

## Risks

- The new `step_rows` function only builds what `show` prints; the Desk keeps reading `flow.plan`, so there is still one source per reader.
- None for stored data; output of `show` gains lines only for steps a project changed.

## Open Questions

- The task could not be read through `factory task` in this run; the ask came from the GitHub issue.
- Whether the Desk's Flow page should show the same: recommended as a separate task, adding `replaced_by` to the plan the Desk already reads (`flow.plan`), not reading `show`'s rows.
- The block card says `Replaces: skill:mine` for the same pair `show` prints as `replaced by skill:mine`, so it reads backwards: recommended as a follow-up that relabels the card.
