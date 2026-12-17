# Review: #346 — Flows as a first-class part of the Desk

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

Each flow is drawn as a flow. One flow can run another as a step. A Flows page shows all of them, even dozens, and
lets you attach a flow to a project or detach it.

- A flow's page is a diagram from start to done. Each kind of step has its own shape and word, and a key on the page
  explains the shapes. A loop back is drawn on the left and also said in words.
- A run shows the same picture with each step's state. A called flow that holds the step that is running, waiting
  for you or failed is shown unfolded, so a live step is never hidden.
- "Run a flow" is a new kind of step. The called flow's steps run inside the same run, and you can unfold them in
  place. You add one from the editor's Add a step list.
- The Flows page shows cards in departments you can fold. Each card has the flow's shape and what it calls or is
  called by. A flow's own entry page draws its steps too, even when no project has it yet.
- A flow from the factory's library can be attached to any number of projects. Each project holds a one-line
  reference, so there is one definition and no copies to drift.
- Attaching and detaching are flow runs that open a pull request; nothing changes until you merge it. The button,
  the confirm page and the "PR open" notice all say what the project loses: "Detach…", "Drop changes…" or "Delete…".
- A project's card says "11 flows: Engineering 1, Upkeep 2 …" instead of a long line of names. Its counts match the
  Flows page.

## Data Changes

- `<project>/.factory/processes/<id>.json`
  Attaching adds this file, holding only the reference; detaching removes it. No database changes.
- The factory's ten shipped flows that lack a department get one.

## New Files

- `plugins/factory/sfactory/callflow.py`, `plugins/factory/sdlc/blocks/flow.toml`
  The call step and its rules: a flow can't call itself, calls go at most three deep, and your decisions and the
  safety rules still apply inside a call.
- `plugins/factory/sfactory/flowgraph.py`
  Lays out the picture and works out a called flow's state on a run; it draws nothing itself.
- `plugins/factory/sfactory/flowlib.py`
  Lists flows across projects and holds the attach and detach rules, each flow's department and the words for what
  detaching loses. It only reasons over what it is given and opens no file.
- `plugins/factory/sfactory/flowsteps.py`
  Reads a project's flow files, builds the lists an action offers, and runs the step that makes the change and opens
  the pull request.
- `plugins/factory/sdlc/flows/flow-apply.json`, `plugins/factory/sdlc/blocks/flow-apply.toml`
  The one-step flow that opens the pull request.
- `engine/engine/desk/flows_pages.py`
  The Flows page and one flow's page.
- `tests/test_callflow.py`, `tests/test_flowgraph.py`, `tests/test_flowlib.py`, `engine/tests/test_flows_desk.py`
  Tests, including a call run end to end by the engine, the failure paths and a retried step.

## Modified Files

- `plugins/factory/sfactory/sdlc.py`
  Everything that reads a flow's steps now sees the called ones. One shared check of a step's name lets a called
  step be referred to. One shared rule decides how a step is drawn, so the card and the page agree.
- `plugins/factory/sfactory/flow.py`
  Runs the expanded flow. A trusted decision stays the trust of the flow that defines it. A retried step opens one
  pull request.
- `plugins/factory/sfactory/ui/html.py`
  The diagram, the one-line shape, the cards and the shapes' key.
- `plugins/factory/sfactory/targets.py`, `engine/engine/actions.py`
  The lists of flows a project can attach or detach; such a list no longer has to pretend to be an outside system.
- `plugins/factory/sfactory/cli.py`, `engine.py`, `tasks/steps.py`, `sdlc/catalog.toml`
  The two actions and their step; one shared way for a step to find the project's checkout.
- `engine/engine/ops.py`, `api.py`, `factory.py`
  Read every flow with its projects, and offer it in the API. This read is kept apart from schedules, so a fault in
  it can never stop a project's schedules. The departments are read once per page.
- `engine/engine/desk/pages.py`, `server.py`
  Flows in the menu, the diagram on the flow and run pages, and the shorter project card.
- `tests/test_design_system.py`, `docs/factory-sdlc.md`, `docs/designs/desk.md`, `docs/BACKLOG.md`

Totals: 12 new, 28 modified

## Key Decisions

- Why does a called flow run inside the caller's run, not as its own? It shares the code, branch, budget and your
  decisions, works in a session and the engine alike, and needs no new engine machinery. The cost: it has no separate
  entry in Runs.
- Why can't you set a flow's department on the Desk? The editor still saves without a flow run, which breaks the
  factory's rule. So this change adds no new setting to it. A flow states its department in its own file, and the
  library's department is the only one shown for a library flow.
- Why can only library flows be attached to several projects? A project's own flow runs that repo's own skills, which
  another repo doesn't have. Copying it would give two definitions that drift apart.

## Open Questions

- Split this into three tasks before building? Recommended: yes. (1) calling a flow, (2) the diagram and the Flows
  page, (3) attach and detach. As one task it may not fit the build step's time; no sub-tasks were filed.
- The Desk's flow editor and setup save without a flow run. Recommended: a separate task that moves the editor onto
  an action, named as this change's dependency. This change adds no new setting to that path. Adding a "Run a flow"
  step uses the editor's existing step list.
- Should a project's own flow be attachable elsewhere? Recommended: no; share it by adding it to the library.
- Should the Desk create new library flows? Recommended: not now; they land by pull request in the factory.
- Should there be an on/off switch per flow? Recommended: no; pause its schedule or detach it.
- Should feature-delivery's landing steps become a shared "Land a change" flow? Recommended: a follow-up task; it
  renames steps that changed copies and trust records point at.
- Should a flow pass inputs to the flow it calls? Recommended: not until a flow needs it.
- Existing copies of a shipped flow will once say "the factory has moved on". Recommended: accept.
- Should you edit which flow each kind of task starts from here? Recommended: a follow-up task.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
