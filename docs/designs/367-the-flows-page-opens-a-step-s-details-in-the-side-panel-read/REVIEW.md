# Review: #367 — The Flows page opens a step's details in the side panel, read only

**Design:** [design.md](design.md)

## What This Does

A step on a flow's page in the Desk (Flows) opens the same side panel as on a project's flow page, read only, with no project picked first.

- Every box in the flow picture becomes a link that opens its panel from the right; x, the backdrop, Esc and the address all work as on the project page.
- The panel shows what the step does, its kind, its settings and where each setting comes from (set in this flow, the block's default, the catalog's default).
- Spend, recent runs, access and the last output belong to a project: the panel says so and links the projects that have the flow.
- The panel body becomes one module used by both pages, so there is one component and no copy.

## New Files

- `engine/engine/desk/step_panel.py`
  The one step-panel body (sections in a fixed order); the project page and the Flows page both build their panels from it.
- `engine/engine/desk/markup.py`
  The few HTML helpers the panel needs, moved out of `pages.py` so the two modules do not import each other.
- `engine/tests/test_step_panel.py`
  Tests that one step reads the same on both pages and that the sources are worded right.

## Modified Files

- `engine/engine/ops.py`
  `EntryPlan` carries where the flow runs and which project it was read from, and is renamed to hold `plan`; a shared protocol lets the panel and the settings read either a project's flow or a Flows entry.
- `engine/engine/desk/pages.py`
  The panel's read parts move to the new module; the project page keeps its forms and builds the same panels as before.
- `engine/engine/desk/flows_pages.py`
  Boxes link to their panels, one panel per step, and the "Read only here" line is replaced.
- `engine/engine/desk/server.py`
  Only if the skill link cannot already read a step of a flow no project has yet.
- `engine/tests/test_flows_desk.py`, `engine/tests/test_flow_desk.py`
  New tests for the flow page's panels and a guard that the project page is unchanged.
- `docs/factory-sdlc.md`
  One sentence about the Flows page.

Totals: 3 new, 6 modified

## Key Decisions

- Why one module with named sections instead of a read-only flag on the project panel? The two pages differ in what they can know, not in how a step reads; a flag would grow into a second renderer.
- Why does the panel not show a project's numbers? A step belongs to the flow, but cost, runs and access belong to a project; showing one project's values would be a guess, so the panel says it depends and links each project.

## Open Questions

- Should a call box (a step that runs another flow) open a panel? Recommended: no, link to the called flow, as the project page does.
- Show the last run's output on the flow page? Recommended: no, only what the step must make; the last run is a project's.
- The task could not be read from the task store in this run (sandbox); the ask came from the GitHub issue. Recommended: re-read the task before review.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
