# Review: #346 — Flows as a first-class part of the Desk

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

A new Flows page shows every flow in the system by department, says which projects use each, and lets you attach a
flow to a project or detach it.

- A flow from the factory's library can be attached to any number of projects; each holds a one-line reference, so
  there is one definition and no copies to drift.
- Attaching and detaching are flow runs that open a pull request; nothing changes until you merge it.
- A project's card says "11 flows: Engineering 1, Upkeep 2 …" instead of one long line of names.

## Data Changes

- `<project>/.factory/processes/<id>.json`
  Attaching adds this file, holding only the reference. No database changes.
- The factory's ten shipped flows that lack a department get one.

## New Files

- `plugins/factory/sfactory/flowlib.py`
  Lists flows across projects and holds the attach and detach rules; nothing does this today.
- `plugins/factory/sdlc/flows/flow-apply.json`, `plugins/factory/sdlc/blocks/flow-apply.toml`
  The one-step flow that opens the pull request.
- `engine/engine/desk/flows_pages.py`
  The Flows page and one flow's page.
- `tests/test_flowlib.py`, `engine/tests/test_flows_desk.py`
  Tests.

## Modified Files

- `plugins/factory/sfactory/` (`flow.py`, `targets.py`, `cli.py`, `engine.py`, `tasks/steps.py`), `sdlc/catalog.toml`
  Two new actions, attach and detach; a retried step opens one pull request; department becomes a flow setting.
- `engine/engine/` (`ops.py`, `schedules.py`, `api.py`, `factory.py`)
  Read every flow with its projects, and offer it in the API.
- `engine/engine/desk/pages.py`, `server.py`
  Flows in the menu; the shorter project card.
- `tests/test_design_system.py`, `docs/factory-sdlc.md`, `docs/designs/desk.md`, `docs/BACKLOG.md`

Totals: 6 new, 26 modified

## Key Decisions

- Why can only library flows be attached to several projects? A project's own flow runs that repo's own skills, which
  another repo doesn't have. Copying it would give two definitions that drift apart.
- Why a pull request and not an instant switch? Flows are read from each project's main branch, so this is how every
  flow change already lands, and it works in sessions and CI too.
- Why no "off" switch? Schedules already pause, and detach removes a flow.

## Open Questions

- Should a project's own flow be attachable elsewhere? Recommended: no; share it by adding it to the library.
- Should the Desk create new library flows? Recommended: not now; they land by pull request in the factory.
- Should there be an on/off switch per flow? Recommended: no.
- This is XL. Recommended split: (1) the Flows page, (2) attach and detach, (3) the project card. The design covers all
  three; no sub-tasks were filed.
- Two older Desk changes (add a flow, publish a draft) open pull requests without a flow run. Recommended: a separate
  task.
- Existing copies of a shipped flow will once say "the factory has moved on". Recommended: accept.
- Should you edit which flow each kind of task starts from here? Recommended: a follow-up task.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
