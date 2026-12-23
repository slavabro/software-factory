# Review: #379 — The Desk's step numbering and earlier-step picker skip side steps

**Design:** [design.md](design.md)

## What This Does

Everything that asks "which steps came before this one" will treat side steps (steps entered only by a route, such as
Revise the design or Sync) as off the normal pass, the way the flow picture and the runner already do.

- A step's "n of N" in its panel leaves out side steps, as the picture does. It still counts within the stage (the
  picture counts the whole flow). In the shipped feature-delivery, Approve the design goes from "6 of 7" to "6 of 6"
  and Landed from "15 of 15" to "13 of 13".
- A side step's panel says "side step, runs only when another step sends work here" in place of a number.
- The inputs picker, the human step's "Files in full" picker and its save no longer offer a side step's file to a step
  of the normal pass: the side step may never have run. A later side step on the same side path still gets it.
- `factory sdlc check` refuses a flow whose normal-pass step takes a file from a side step. No shipped or project flow
  does this today, and no shipped side step makes a file yet, so the picker fault is latent; nothing that passes now
  is refused.

## Modified Files

- `plugins/factory/sfactory/sdlc.py`
  New `preceding`, the counterpart of `following`: the one rule for which earlier steps' files a step may take. The
  `check` of inputs and review files uses it.
- `engine/engine/ops.py`
  New `earlier_steps`, the Desk's one reader of that rule; the inputs picker and the review-files save use it.
- `engine/engine/desk/pages.py`
  The place indicator counts the normal pass and labels side steps; the review-files picker uses `earlier_steps`.
- `tests/test_sdlc.py`, `engine/tests/test_flow_desk.py`, `engine/tests/test_flows_desk.py`
  Tests written first and seen to fail on today's code, including one over the shipped feature-delivery.

Totals: 0 new, 6 modified

## Key Decisions

- Why make `check` stricter too, not only the Desk? Otherwise the Desk would refuse what `check` and the run's start
  check accept: two rules for one fact. Nothing existing is refused.
- Why leave the Revise pickers and the "Go back to" picker alone? They already skip side steps or pick a route target
  (which may be a side step), not a file; and the runner file `flow.py` must not change.
- Why keep numbering per stage? The panel numbers within its stage today; the ask is only to stop counting side steps.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
