# Review: #450 — Flow figures in the Desk: see where time, money and rework go, and act on them

**Design:** [design.md](design.md)

## What This Does

Puts the figures you need to decide which steps to cut or change on the pages that already exist, each one a link to the runs behind it.

- The Flows list gains median time start to finish, the share of runs that finish and the share of approvals sent back. Each is sortable, and each is a link in the table and on the cards.
- A flow's page gains a "Time and rework" part under its cost sentence. It holds one sentence on where the time goes, the three figures, and the tasks tracking the flow with baseline, now and target. When fewer than three runs finished, it says how few instead of guessing.
- Each step's panel gains "Time and rework", kept closed, with its time and failure share on the closed line. Inside: median and slowest time, failed and retried share, or for a person's step the typical wait, the share sent back and the answers. It also shows the recorded reason for each failure or send-back, and the settings just below that move these figures.
- Clicking any figure lists exactly the runs it counts, across every project the figure sums. The page says in words what they are ("13 runs that did not finish"), and each run links to its step on the run page.
- A task can carry a baseline and a target for one figure. The flow's page compares them with the figure now.

## Data Changes

- Nothing stored changes. The figures are read from the run log, like spend. The words kept with a failed step or an answer are already there; they are now read for the whole window.

## New Files

- `plugins/factory/sfactory/flowstats.py`
  The arithmetic and the one list of figures. Each figure is one row: its label, unit, the step kinds it applies to, what it counts and the settings that move it. Nothing in it names a flow or a step.
- `plugins/factory/sfactory/goals.py`
  Reads the baseline-and-target block of a task, and refuses a broken one out loud.
- `engine/engine/desk/figures.py`
  The words and small parts the pages use for these figures.
- `tests/test_flowstats.py`, `tests/test_goals.py`
  Each figure checked against a value worked out by hand. One test proves that the runs a figure links to are exactly the runs it counts.

## Modified Files

- `plugins/factory/sfactory/runlog.py`
  Read the kept words of a window of runs in one query.
- `plugins/factory/sfactory/flow.py`
  Measure the runs it already reads and carry the result with the spend.
- `plugins/factory/sfactory/ui/html.py`, `engine/engine/desk/design_page.py`
  One new part (baseline, now, target), and samples on the design page of everything new a person sees: the list's figure columns and card lines, the flow page's part, step sections and the head of the runs page, each in its hard states (no figure, few runs, a long reason, a goal in every state). The screenshot server can open only the design page, so these samples stand in for screenshots of the live pages, and a test checks that every state is there and every sample link works.
- `engine/engine/desk/flows_pages.py`, `engine/engine/desk/pages.py`, `engine/engine/desk/server.py`, `engine/engine/ops.py`
  The list columns and card line, the flow page part, the step section, the run page's step anchor, and the page of runs behind a figure.
- `engine/engine/api.py`, `engine/engine/factory.py`
  The API gives each figure's value and how many runs it rests on, not the raw timings.
- `docs/tasks.md`, `plugins/factory/skills/draft-task/SKILL.md`, `docs/designs/desk.md`
  Describe the goal block once, and point the task-drafting skill at it.
- Tests in `tests/` and `engine/tests/` for each of the above, all on a fixed clock.

Totals: 5 new, 22 modified

## Key Decisions

- Figures are worked out when read from the run log, not kept in a new table.
  A second record could drift from the log. The spend figures beside them already work this way.
- The goal is a small block in the task's own text, not a new tracker field.
  It travels with the task in any tracker. This is a new format other tools read, so it is described in one place, `docs/tasks.md`.
- The live Flows list and flow page are not screenshotted; their samples on the design page are.
  The screenshot server runs with sample data and serves only the design page. The samples are built by the same code the live pages call, and the Desk tests check the live pages' words.
- A figure that few runs back says how few, in what it counts ("2 answers"). Below three finished runs, the where-the-time-goes sentence does not name a step.

## Open Questions

- Split into smaller tasks? Recommended: no. The parts share one list of figures and none is useful alone. If it must be cut: model and list, then step section and runs page, then goals.
- Keep the figures as a stored projection instead? Recommended: no, for the drift reason above.
- "Skip when" cannot be named beside the figures, because it is not a setting you can change in the Desk yet. Recommended: a separate task makes it one.
- Some failure paths may leave no reason. Recommended: the page says "no reason recorded", and after this lands, each such path becomes its own task.
- Goal values are in seconds and shares from 0 to 1. Recommended: keep it so for now; accepting "2 h" or "35%" can follow.
- A run a person stopped counts as not finished. Recommended: yes, as the baseline counted it.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
