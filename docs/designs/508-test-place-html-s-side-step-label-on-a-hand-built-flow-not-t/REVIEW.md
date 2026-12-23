# Review: #508 — Test place_html's side-step label on a hand-built flow

**Design:** [design.md](design.md)

## What This Does

Pins the Desk's "n of N" and "side step" label on a flow the test builds, so a change to the shipped feature-delivery flow can no longer silently stop testing it.

- A new test checks the label on the hand-built fixture: normal steps numbered 1 to 3 of 3, the two fix steps called side steps
- The shipped-flow test keeps only the check that the panel's numbers match the picture's

## Modified Files

- `engine/tests/test_flow_desk.py`: the new test (and an `import re`).
- `engine/tests/test_flows_desk.py`: the old test narrowed to the agreement with the picture.

No product code changes.
