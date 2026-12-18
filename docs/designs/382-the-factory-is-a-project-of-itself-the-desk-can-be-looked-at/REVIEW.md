# Review: #382 — A project with a UI and no way to serve it is found before a run is spent

**Design:** [design.md](design.md)

## What This Does

One check for every managed project (the factory's repo is just one): if the project has a UI and says nothing about how to serve it (`[look] serve` in `.factory.toml`), it is told so in one line, naming the setting, before the Design step's agent starts, and in the Health check. Today it is found only after the agent has spent minutes, when the design's looks are checked.

- Same code for every project; nothing names the factory.
- A project with no UI is never asked. A project with a UI the factory cannot detect says so with `[[lens]] name = "frontend" enabled = true`.
- It only reads settings. That the app starts is still proved by the look itself.
- The settings every shipped flow needs are already checked for every project by `factory sdlc check`, so nothing is added there.

## What Changed From The First Design

The first design built a look mode for the factory's own Desk (fixtures, a throwaway state folder, a route table, 21 files). That is dropped: this is now 10 files, no engine change. Making the Desk servable is proposed as its own task.

## New Files

- `plugins/factory/sfactory/look/ready.py` — the check.
- `plugins/factory/sdlc/blocks/check-look.toml` — the Health check's block.
- `tests/test_look_ready.py` — its tests.

## Decision For You

Serve the Desk for a look in its own task? Recommended: yes. Until then a factory design that declares looks still fails after the agent runs, so factory designs should declare none.
