# Review: #367 — The Flows page opens a step's details in the side panel, read only

**Design:** [design.md](design.md)

## What This Does

A step on a flow's page in the Desk (Flows) opens the same side panel as it does on a project's flow page. The panel is read only, and no project has to be picked first.

- Every box in the flow picture becomes a link that opens its panel from the right. ×, the backdrop, Esc and the address all work as they do on the project page.
- The panel shows:
  - what the step does
  - its kind
  - its settings, and where each one comes from: set in this flow, the block's default, or the catalog's default ("a project may set its own")
- Spend, recent runs, access and the last output belong to a project. The panel says so and links to the same step in each project that has the flow.
- The panel says whose copy of the flow it shows, as a sentence, for example "Read from software-factory’s copy of the library flow."
- Both pages build their panels from one shared module, so the component exists once.

## New Files

- `engine/engine/desk/step_panel.py`
  The parts both pages share: the read sections (sentence, settings, skill, what it's asked, checks, inputs, what you see, output contract) and the fixed order they appear in. Each page builds its own panel from these parts.
- `engine/engine/desk/markup.py`
  The small HTML helpers and word tables the shared sections use, moved out of `pages.py` so the modules never import each other in a circle.
- `engine/tests/test_step_panel.py`
  Checks that a step reads the same through a project's flow and through a Flows entry, using the real loaders, and that each source is named in the right words.

## Modified Files

- `engine/engine/ops.py`
  `EntryPlan` (a flow's steps as the Flows page reads them) now also carries: where the flow may run, the models and decision views, which project's copy was read, and whether that project has the flow attached. A shared read-only protocol lets the panel read either a project's flow or a Flows entry.
- `engine/engine/desk/pages.py`
  The panel's read parts move to the new module. The project page keeps its forms and its "default" tag, and its panels stay the same.
- `engine/engine/desk/flows_pages.py`
  - Boxes link to their panels, with one panel per step.
  - This page builds its own panel, adding the "Depends on the project" section and the read-from line.
  - The "Read only here" line is replaced.
- `engine/tests/test_flows_desk.py`, `engine/tests/test_flow_desk.py`
  - New tests for the flow page's panels: setting sources, project links, called steps, a step with nothing filled in, and the skill link.
  - A check that the project page keeps its sections and forms.
- `docs/factory-sdlc.md`
  One sentence about the Flows page.

Totals: 3 new, 6 modified

## Key Decisions

- **Why not add a read-only flag to the project panel?** The design shares one module of sections instead. The two pages differ in what they can know, not in how a step reads, and a flag would grow into a second renderer.
- **Why no project numbers on this page?** A step belongs to the flow, but cost, runs and access belong to a project. Showing one project's values would be a guess, so the panel says these depend on the project and links to each one.
- **Why no "Read the whole skill" link for a flow that no project has attached?** The skill page reads through an attached flow. The panel still shows the skill's name and what it does, and adding a second way to read a skill for one link is not worth it.

## Open Questions

- **Should a call box (a step that runs another flow) open a panel?** Recommended: no. Link to the called flow instead, as the project page does.
- **Should the flow page show the last run's output?** Recommended: no. Show only what the step must make; the last run belongs to a project.
- **Should the skill link work for a flow that no project has attached?** Recommended: no, for the reason under Key Decisions.
- **Is there a follow-up task for editing from the flow page?** Not yet. Recommended: draft it after this one merges.
- **Is the task fully read?** The task store could not be opened during the design run, so the ask was read from the GitHub issue. Recommended: re-read the task before building.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
