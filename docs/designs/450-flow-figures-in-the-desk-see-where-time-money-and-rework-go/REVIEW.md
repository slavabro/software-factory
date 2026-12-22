# Review: #450 — Flow figures in the Desk: see where time, money and rework go, and act on them

**Design:** [design.md](design.md)

## What This Does

Puts the figures you need to decide which steps to cut or change on the pages that already exist, each one a link to the runs behind it.

- The Flows list gains median time start to finish, the share of runs that finish and the share of approvals sent back, each sortable.
- A flow's page gains one sentence on where the time goes, and says how few runs there are instead of guessing when there are too few.
- Each step's panel gains "Time and rework": median and slowest time, failed and retried share, the answers people gave, the typical wait, the recorded reason for each failure or send-back, and a line naming the settings below it that move these figures.
- A task can carry a baseline and a target for one figure; the flow's page then shows baseline, now, target and whether it moved.

## Data Changes

- Nothing stored changes. The figures are read from the run log, like spend; the words kept with a failed step or an answer are already there and are now read for the whole window.

## New Files

- `plugins/factory/sfactory/flowstats.py`
  The arithmetic and the one list of figures. Nothing in it names a flow or a step, so it works for every flow.
- `plugins/factory/sfactory/goals.py`
  Reads the baseline-and-target block of a task.
- `engine/engine/desk/figures.py`
  The words and small parts the pages use for these figures.
- `tests/test_flowstats.py`, `tests/test_goals.py`
  Each figure checked against a value worked out by hand.

## Modified Files

- `plugins/factory/sfactory/runlog.py`
  Read the kept words of a window of runs in one query.
- `plugins/factory/sfactory/flow.py`
  Measure the runs it already reads and carry the result with the spend.
- `plugins/factory/sfactory/ui/html.py`, `engine/engine/desk/design_page.py`
  One new part (baseline, now, target) and its sample on the design page.
- `engine/engine/desk/flows_pages.py`, `engine/engine/desk/pages.py`, `engine/engine/desk/server.py`, `engine/engine/ops.py`, `engine/engine/api.py`
  The list columns and sorts, the flow and step pages, the run page's step anchor, and the runs behind a figure.
- `docs/tasks.md`, `plugins/factory/skills/draft-task/SKILL.md`, `docs/designs/desk.md`
  Describe the goal block once, and point the task-drafting skill at it.
- Tests in `tests/` and `engine/tests/` for each of the above.

Totals: 5 new, 19 modified

## Key Decisions

- Figures are worked out when read from the run log, not kept in a new table.
  A second record could drift from the log; the spend figures beside them already work this way.
- A figure backed by fewer than three runs shows how few; the where-the-time-goes sentence refuses to name a step then.
  This answers your question about being misleading on few runs.
- "Skip when" is not offered next to the figures.
  It is not a setting you can change in the Desk today; making it one is its own task.

## Open Questions

- Split into smaller tasks? Recommended: no, the parts depend on one list of figures.
- Several failure paths may leave no reason; the page will say so, and each gap becomes its own task.
