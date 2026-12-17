# Review: #346 — Flows as a first-class part of the Desk

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

Each flow is drawn as a flow. One flow can run another as a step. A Flows page shows all of them, even dozens, and
lets you choose which projects have each one.

- **Attach and detach are one dropdown of all projects.** Tick or untick, review the list of changes, confirm.
- A small gear beside a project opens its settings for that flow in a side panel, and says "needs setup" when
  something is missing. The folded dropdown counts those projects too ("Projects: 1 of 3 · 1 needs setup"), so none
  is hidden. This is written down as a design-system rule and held by a test.
- A project that can't be ticked says why in plain words, naming flows by their names; one whose pull request is
  already open says so.
- A flow is drawn left to right in small boxes, from Start to Done, and wraps onto the next line at any width. A phone
  shows two steps a line. A 1 or 2 step flow is just those boxes; 19 steps are a few lines under stage captions.
- Each kind has its own outline and word: agent a pill, script a square box, your decision a hexagon, production an
  octagon, a called flow a stack. The colours are greys; colour appears only for a run's state.
- A box holds a number, a name and one line. Model, commands and cost moved into the step's panel.
- A loop back is words under the step ("↩ Changes: 2"), with no return lines.
- A project's settings open in a narrow panel: where it stands first, one block per setting, set ones folded away.
- A run shows the same picture with each step's state. A called flow that holds the step that is running, waiting
  for you or failed is shown unfolded, so a live step is never hidden.
- "Run a flow" is a new kind of step. The called flow's steps run inside the same run, and you can unfold them in
  place. You add one from the editor's Add a step list.
- The Flows page shows cards in departments you can fold. Each card has the flow's shape and what it calls or is
  called by. A flow's own entry page draws its steps too, even when no project has it yet.
- A flow from the factory's library can be attached to any number of projects. Each project holds a one-line
  reference, so there is one definition and no copies to drift.
- Each change is a flow run that opens a pull request; nothing changes until you merge it. The confirm page says
  what each unticked project loses.
- Saving a setting in the panel also opens a pull request, editing the project's `.factory.toml`.
- A project's card says "11 flows: Engineering 1, Upkeep 2 …" instead of a long line of names. Its counts match the
  Flows page.

## Data Changes

- `<project>/.factory/processes/<id>.json`
  Attaching adds this file, holding only the reference; detaching removes it. No database changes.
- `<project>/.factory.toml`
  Saving in the side panel sets the verify commands or the CI gate job. These are commands runs execute, so they
  take effect only once you merge.
- The factory's ten shipped flows that lack a department get one.

## New Files

- `plugins/factory/sfactory/callflow.py`, `plugins/factory/sdlc/blocks/flow.toml`
  The call step and its rules: a flow can't call itself, calls go at most three deep, and your decisions and the
  safety rules still apply inside a call.
- `plugins/factory/sfactory/ui/flowgraph.py`
  Lays out the picture and works out a called flow's state on a run; it draws nothing itself.
- `plugins/factory/sfactory/flowlib.py`
  Lists flows across projects and holds the attach, detach and settings rules, each flow's department and the words for what
  detaching loses. It only reasons over what it is given and opens no project file.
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
  The diagram, the one-line shape, the cards, the shapes' key and the projects dropdown.
- `plugins/factory/sfactory/targets.py`, `engine/engine/actions.py`
  The lists of flows a project can attach, detach or set up; such a list no longer has to pretend to be an outside system.
- `plugins/factory/sfactory/cli.py`, `engine.py`, `tasks/steps.py`, `sdlc/catalog.toml`
  The three actions and their step; one shared way for a step to find the project's checkout.
- `engine/engine/ops.py`, `api.py`, `factory.py`
  Read every flow with its projects, and offer it in the API. This read is kept apart from schedules, so a fault in
  it can never stop a project's schedules. The departments are read once per page.
- `engine/engine/desk/pages.py`, `server.py`
  Flows in the menu, the diagram on the flow and run pages, and the shorter project card.
- `plugins/factory/sfactory/tomledit.py`
  Writes a list on one line and adds a missing section.
- `plugins/factory/sfactory/config.py`
  The one list of settings a form may write (the verify commands, the CI gate), beside where each setting lives. The
  CI gate is written by the same code as the Desk's CI form, so both check it the same way.
- `plugins/factory/sfactory/board.py`, `reports/fill.py`
  The Backlog board sees a called flow's steps, so a task waiting at a decision inside a call sits in the right column
  and is marked as waiting for you; its flows' departments come from the same rule as the Flows page.
- `plugins/factory/sfactory/ui/tokens.py`
  A calmer amber, crimson and blue, and a grey for outlines. It changes every Desk page, not only flows.
- `tests/test_design_system.py`, `docs/designs/design-system.md`, `docs/factory-sdlc.md`, `docs/designs/desk.md`, `docs/BACKLOG.md`

Totals: 12 new, 34 modified

## Key Decisions

- Why does a called flow run inside the caller's run, not as its own? It shares the code, branch, budget and your
  decisions, works in a session and the engine alike, and needs no new engine machinery. The cost: it has no separate
  entry in Runs.
- Why can't you set a flow's department on the Desk? The editor still saves without a flow run, which breaks the
  factory's rule. So this change adds no new setting to it. A flow states its department in its own file, and the
  library's department is the only one shown for a library flow.
- Why can only library flows be attached to several projects? A project's own flow runs that repo's own skills, which
  another repo doesn't have. Copying it would give two definitions that drift apart.

## How Other Tools Do It

n8n draws small boxes left to right on a canvas you pan and zoom, and opens a step full screen. monday.com stacks
blocks top to bottom with a side panel. GitHub Actions draws left to right with a status icon on each box. monday.com's
help pages refused to load, so that part is general knowledge, not checked. We take small boxes, left to right, shape
for the kind and a side panel; we leave out the pan-and-zoom canvas.

## Open Questions

- Look at the mockup before approving: no browser runs in the design sandbox, so nobody has seen it drawn. Recommended:
  open it and say what still looks wrong.
- Use the calmer colours on the whole Desk? Recommended: yes, colours have one owner.
- Draw loops back as lines too? Recommended: no, words only; a line cannot follow a wrapping row.
- Apply ticks with no confirm page? Recommended: no, keep one confirm; unticking takes a flow away.
- Put the dropdown on every card of the Flows page too? Recommended: no, only on the flow's page.
- Which settings can the panel change? Recommended: the verify commands and the CI gate job, the two shipped flows
  need. A value written over several lines (this repo's verify commands) is shown read only.
- Should products' frontend rules carry the dropdown rule too? Recommended: no; it is the factory's design system.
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
