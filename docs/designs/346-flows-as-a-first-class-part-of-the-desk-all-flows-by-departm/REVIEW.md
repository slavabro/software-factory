# Review: #346 — Flows as a first-class part of the Desk

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

Each flow is drawn as a flow. One flow can run another as a step. A Flows page shows all of them, even dozens, and lets
you choose which projects have each one, and set what each needs, in one place.

What changed since you sent it back:

- **Smaller boxes, left to right, a step down per stage.** Each step is a small box (148 × 58 px) on a line that wraps
  like text. Each stage starts a new line under its name, so a long stage that wraps stays under its name. A desk fits
  six boxes a line and a phone two, and the design has a table of sizes. A 1 step flow is one box, and 19 steps are a
  few short lines.
- **Each kind its own shape.** Agent a pill, script or code a square box, your decision a hexagon on grey, production an
  octagon with a darker edge, a called flow two stacked boxes. Each also says its kind in a word. A key of the shapes
  sits above the picture.
- **Calmer colours.** Boxes and lines are greys. Colour appears only for a run's state (running, waiting for you,
  failed), always with a mark and a word. Amber, crimson and blue are toned down for the whole Desk.
- **Loops back say where they go.** "↩ Changes: back to 2", readable on a phone, not only in a tooltip.
- **The project settings sidebar is gone.** A flow's page lists every project once, always in view: a tick, how the
  project has the flow, "Needs setup" in words, and "Open steps". When you tick a project that needs a setting, its
  field opens right under its row. One "Review changes…" sends the attach and its setting together, as one pull
  request per project. There is no gear, no drawer over the page and no second table of projects.
- **Checked against n8n, monday.com and Zapier, from their own docs.** All three use small steps, a kind told by icon
  and label, colour mostly for status, and step settings in a side panel. We keep that last one for a step's own
  settings on the flow page. A project's setup is not a step's setting, so it goes on the project's row. We do not copy
  their pan-and-zoom canvas, which fails on a phone.

Unchanged from before:

- Attaching is a one-line reference to the factory's library flow, so there is one definition and no copies to drift.
- Each change is a flow run that opens a pull request; nothing changes until you merge it.
- A run's page shows the same picture with each step's state. It is now the run's own plan, the flow as it was when
  the run started. A called flow holding a live step is shown unfolded.
- "Run a flow" is a new kind of step. Its steps run inside the same run, and you add one from the editor's Add a step
  list.
- A project's card says "11 flows: Engineering 1, Upkeep 2 …" instead of a long line of names.

## Data Changes

- `<project>/.factory/processes/<id>.json`
  Attaching adds this file, holding only the reference; detaching removes it.
- `<project>/.factory.toml`
  A setting typed on a project's row (the verify commands or the CI gate job). For a project being attached, it goes
  in the same pull request as the attach. These are commands runs execute, so they take effect only once you merge.
- The factory's ten shipped flows that lack a department get one.

## New Files

- `plugins/factory/sfactory/callflow.py`, `plugins/factory/sdlc/blocks/flow.toml`
  The call step and its rules: no calling itself, at most three deep, your decisions and safety rules still apply.
- `plugins/factory/sfactory/ui/flowgraph.py`
  Lays out the picture and works out a called flow's state on a run; it draws nothing itself.
- `plugins/factory/sfactory/flowlib.py`
  The rules for flows across projects: attach, detach, one change open at a time, departments, what a project's ticks
  and typed settings ask for. It reads no project file, and is handed the library once per read.
- `plugins/factory/sfactory/flowsteps.py`
  Reads a project's flows, builds the lists an action offers, and runs the step that makes the change and opens the
  pull request.
- `plugins/factory/sdlc/flows/flow-apply.json`, `plugins/factory/sdlc/blocks/flow-apply.toml`
  The one-step flow that opens the pull request.
- `engine/engine/desk/flows_pages.py`
  The Flows page and one flow's page.
- `tests/test_callflow.py`, `tests/test_flowgraph.py`, `tests/test_flowlib.py`, `engine/tests/test_flows_desk.py`
  Tests, each labelled unit, integration or end to end.

## Modified Files

- `plugins/factory/sfactory/sdlc.py`
  Everything that reads a flow's steps sees the called ones; one rule decides how a step is drawn.
- `plugins/factory/sfactory/flow.py`
  Runs the expanded flow; a retried step opens one pull request, found by the factory's one PR lookup.
- `plugins/factory/sfactory/delivery.py`
  That lookup becomes shared, and lists a repo's open pull requests.
- `plugins/factory/sfactory/ui/html.py`
  The diagram, the one-line shape, the cards, the key, and the always-visible project list.
- `plugins/factory/sfactory/targets.py`, `engine/engine/actions.py`
  The lists of flows a project can attach, detach or set up. A second change of a flow is refused while its first PR
  is open, however it was asked for. The confirm page names a flow's department as the Flows page does.
- `plugins/factory/sfactory/cli.py`, `engine.py`, `tasks/steps.py`, `sdlc/catalog.toml`
  The three actions (attach takes an optional setting) and their step.
- `engine/engine/ops.py`, `api.py`, `factory.py`
  Read every flow with its projects; draw a run from its own plan; leave the bare call block out of Add a step.
- `engine/engine/desk/pages.py`, `server.py`
  Flows in the menu, the diagram on the flow and run pages, the shorter project card.
- `plugins/factory/sfactory/tomledit.py`, `config.py`
  Write a list on one line; the one list of settings a form may write.
- `plugins/factory/sfactory/board.py`, `reports/fill.py`
  The Backlog sees a called flow's steps; departments come from the same rule as the Flows page.
- `plugins/factory/sfactory/ui/tokens.py`
  Calmer amber, crimson and blue, and a grey for outlines.
- `tests/test_design_system.py`, `docs/designs/design-system.md`, `docs/factory-sdlc.md`, `docs/designs/desk.md`, `docs/BACKLOG.md`

Totals: 12 new, 35 modified

## Key Decisions

- Why a project's setup in place, when n8n, monday.com and Zapier use a side panel? Their panel is for a step's
  settings, and ours stays for that. A project's setup is decided at the moment you attach, and it goes in the same pull
  request. Behind a gear and a drawer it was a second trip and a second pull request.
- Why does each stage start a new line? So a stage's name always heads its steps, at 2 steps or 19. A flow without
  stages stays one wrapping line.
- Why does a called flow run inside the caller's run? It shares the code, branch, budget and your decisions, and needs
  no new engine machinery. The cost: it has no separate entry in Runs.

## Open Questions

- Look at the mockup before approving: no browser could run in the review's sandbox, so nobody has seen it drawn.
  The mockup is built from the design's own code and the repo's tokens. Recommended: open it and say what still looks
  wrong.
- Setup in place rather than in a side panel? Recommended: in place, as above.
- A flow needing two unset settings: the second goes in its own pull request. Recommended: accept; no library flow
  needs two today.
- Every stage on a new line, so three short stages are three short lines? Recommended: keep.
- Use the calmer colours on the whole Desk? Recommended: yes, colours have one owner.
- Draw loops back as lines too? Recommended: no, words only; a line cannot follow a wrapping row.
- Apply ticks with no confirm page? Recommended: no, keep one confirm; unticking takes a flow away.
- Put the project list on every card of the Flows page? Recommended: no, only on the flow's page.
- Split this into three tasks before building? Recommended: yes. (1) calling a flow, (2) the diagram and the Flows
  page, (3) attach and detach. As one task it may not fit the build step's time; no sub-tasks were filed.
- The Desk's flow editor saves without a flow run. Recommended: a separate task, named as this change's dependency.
- Smaller follow-ups (own flows attachable elsewhere, new library flows from the Desk, an on/off switch, a shared
  "Land a change" flow, inputs to a called flow, editing which flow a task kind starts): recommended not now; see
  the design.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
