# Review: #379 — The Desk's step numbering and earlier-step picker skip side steps

**Design:** [design.md](design.md)

## What This Does

The Desk will read a flow the way the flow picture and the runner already do: side steps are off the normal pass.

- A step's "n of N" in its panel counts only normal-pass steps of its stage, so it matches the picture.
- A side step (for example `sync`, `revise-design`, `revise-merge` in feature-delivery) shows "on a side path, no number".
- The earlier-steps picker for a step's inputs no longer offers files from side steps to steps of the normal pass; a side step is offered only to a later step on its own side path.

The issue was checked against today's code: `recheck` is gone, the side steps are now the three above, and the faults are still there, slightly larger than described.

## Promises that change

None: no capability specs in this repo.

## Modified Files

- `plugins/factory/sfactory/sdlc.py`: new `preceding`, the counterpart of `following` (one owner of pass order).
- `engine/engine/ops.py`: the input picker asks `preceding`.
- `engine/engine/desk/pages.py`: the place indicator counts the normal pass and labels side steps.
- `tests/test_sdlc.py`, `engine/tests/test_flow_desk.py`, `engine/tests/test_flows_desk.py`: tests, including one on the shipped `feature-delivery`.

## Risks

- Display only; the flow runner (`flow.py`) is untouched, as the issue requires.
- The numbering stays per stage, as today; the picture numbers the whole flow. Making them identical would be a bigger change not asked for.

## Open Questions

- Should the "Go back to" picker of a failing script step also skip side steps? Recommended no: it names a route target, not a file source; file a task if it misleads.
