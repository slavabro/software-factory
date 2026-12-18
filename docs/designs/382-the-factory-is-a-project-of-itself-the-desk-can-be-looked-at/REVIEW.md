# Review: #382 — A project with a UI and no way to serve it is found before a run is spent

**Design:** [design.md](design.md)

## What This Does

Any managed project that cannot be looked at (no `[look] serve` in `.factory.toml`) stops failing a run after the Design step has spent minutes on it. The same generic rule covers every project; the factory's repo is just one of them.

- The Health check gets one more check. If a project has a UI and no `[look] serve`, the check says so in one line, naming the setting.
- The Design step avoids the trap itself. When `[look] serve` is empty, the design asks for no looks, so the check after it has nothing to fail on. It lists its visual criteria under Open Questions, recommending that someone add `serve`. This also works when the factory cannot tell the project has a UI.
- A project with no UI is never asked for `serve`.
- Nothing names the factory or any other project.
- The check only reads settings and starts nothing. That the app really starts is still proven by the look itself.

## What Changed From The First Design

- The first design built a look mode for the factory's own Desk, across 21 files. It is dropped, as you asked: this is now 10 files and the engine does not change.
- After review, the Design step gets no blocking check before the agent runs. A blocking check would have stopped every design of a UI project, even designs that touch no page, and it would still miss a server-rendered UI like the factory's.

## New Files

- `plugins/factory/sfactory/look/ready.py`
  The check: the project has a UI (the `frontend` practice applies) and `[look] serve` is empty.
- `plugins/factory/sdlc/blocks/check-look.toml`
  The Health check step that runs it (`factory look --ready`).
- `tests/test_look_ready.py`
  The check's cases and the command.

## Modified Files

- `plugins/factory/sfactory/look/cli.py`
  Adds `factory look --ready`. It needs no design file.
- `plugins/factory/sdlc/flows/doctor.json`
  The Health check runs the new check just before its report.
- `plugins/factory/skills/design-task/SKILL.md`
  When `[look] serve` is empty, the design declares no looks and lists its visual criteria under Open Questions.
- `tests/test_doctor.py`
  The Health check shows the new check by name. The tests stop pinning the total number of checks, so adding the next check breaks none of them.
- `tests/test_practices.py`
  Fails if the `frontend` practice is renamed. A rename would quietly turn the check into a pass.
- `docs/factory-toml.md`, `docs/factory-sdlc.md`
  Describe the check.

Totals: 3 new, 7 modified

## Key Decisions

- Why does the factory decide that a project has a UI from the `frontend` practice? That practice already owns this fact. A project whose UI the factory cannot detect says so with `[[lens]] name = "frontend" enabled = true`, and a project can say it has no UI the same way.
- Why not block the Design step up front? Only the design knows whether it changes a page, so a gate in front of it would block unrelated work.

## Open Questions

- Should the factory's own Desk get a way to be served for a look, in a task of its own? Recommended: yes. Until then, factory designs declare no looks and carry their visual criteria as open questions. The factory's Health check also stays silent about looks: its server-rendered UI has no `frontend` marker. That task should also turn on the `frontend` practice for the factory's repo.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
