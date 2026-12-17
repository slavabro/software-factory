# Review: #346 — Flows as a first-class part of the Desk

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

A new Flows page shows every flow in the system by department, says which projects use each, and lets you attach a
flow to a project or detach it.

- A flow from the factory's library can be attached to any number of projects; each holds a one-line reference, so
  there is one definition and no copies to drift.
- Attaching and detaching are flow runs that open a pull request; nothing changes until you merge it.
- The detach button says what the project loses: "Detach…" for a library flow, "Drop changes…" for a project's
  changes to a flow every project has, "Delete…" for a project's own flow.
- A project's card says "11 flows: Engineering 1, Upkeep 2 …" instead of one long line of names, and its counts match
  what the Flows page shows.

## Data Changes

- `<project>/.factory/processes/<id>.json`
  Attaching adds this file, holding only the reference; detaching removes it. No database changes.
- The factory's ten shipped flows that lack a department get one.

## New Files

- `plugins/factory/sfactory/flowlib.py`
  Lists flows across projects and holds the attach and detach rules, each flow's department and the words for what
  detaching loses; it reads and never writes.
- `plugins/factory/sfactory/flowsteps.py`
  The step that makes the change and opens the pull request, kept apart from the rules.
- `plugins/factory/sdlc/flows/flow-apply.json`, `plugins/factory/sdlc/blocks/flow-apply.toml`
  The one-step flow that opens the pull request.
- `engine/engine/desk/flows_pages.py`
  The Flows page and one flow's page.
- `tests/test_flowlib.py`, `engine/tests/test_flows_desk.py`
  Tests, including the failure paths and a retried step.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  A retried step opens one pull request; department becomes a setting of a project's own flow.
- `plugins/factory/sfactory/targets.py`, `engine/engine/actions.py`
  The lists of flows a project can attach or detach; such a list no longer has to pretend to be an outside system.
- `plugins/factory/sfactory/cli.py`, `engine.py`, `tasks/steps.py`, `sdlc/catalog.toml`
  The two actions and their step; one shared way for a step to find the project's checkout.
- `engine/engine/ops.py`, `api.py`, `factory.py`
  Read every flow with its projects, and offer it in the API. This read is kept apart from schedules, so a fault in it
  can never stop a project's schedules.
- `engine/engine/desk/pages.py`, `server.py`
  Flows in the menu; the shorter project card.
- `tests/test_design_system.py`, `docs/factory-sdlc.md`, `docs/designs/desk.md`, `docs/BACKLOG.md`

Totals: 7 new, 24 modified

## Key Decisions

- Why can only library flows be attached to several projects? A project's own flow runs that repo's own skills, which
  another repo doesn't have. Copying it would give two definitions that drift apart.
- Why can't a project change a library flow's department? A flow has one department everywhere, so the card and the
  Flows page never disagree; the library's is changed in the library.
- Why a pull request and not an instant switch? Flows are read from each project's main branch, so this is how every
  flow change already lands, and it works in sessions and CI too.

## Open Questions

- Should a project's own flow be attachable elsewhere? Recommended: no; share it by adding it to the library.
- Should the Desk create new library flows? Recommended: not now; they land by pull request in the factory.
- Should there be an on/off switch per flow? Recommended: no; pause its schedule or detach it.
- This is XL. Recommended split: (1) the Flows page, (2) attach and detach, (3) the project card. The design covers all
  three; no sub-tasks were filed.
- Two older Desk changes (add a flow, publish a draft) open pull requests without a flow run, and the new department
  setting uses the second. Recommended: a separate task, named in the decision record as this change's dependency.
- Existing copies of a shipped flow will once say "the factory has moved on". Recommended: accept.
- Should you edit which flow each kind of task starts from here? Recommended: a follow-up task.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
