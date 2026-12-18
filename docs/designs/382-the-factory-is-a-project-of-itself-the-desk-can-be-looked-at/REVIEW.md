# Review: #382 — The factory is a project of itself

**Design:** [design.md](design.md)

## What This Does

Makes the factory able to look at its own app, holds its own settings to what its flows need, and finds a missing way to serve a UI before a run is spent.

- The Desk gets a look mode. It serves made-up data from a throwaway folder, with no sign-in, and it is read-only. It refuses to start unless it is asked for a look on this machine only. Nothing of this machine can be reached from it: no runs, tasks, costs, agent transcripts or the real engine.
- The Desk's pages are looked up in one table, and every entry needs a made-up page in one place. A test fails when a page has none. The made-up world includes empty, failed and unreadable states, so a later look can show them.
- A test loads this repo as a project and fails when a shipped flow needs a setting it does not set. Another test starts this repo's real look command.
- The Health check, and the Design step before the agent starts, report a project that has a UI and no way to serve it, naming the setting to add.

## New Files

- `engine/engine/isolation.py`
  The one place that says where an engine state folder of its own lives; the engine's tests and the look mode both use it.
- `engine/engine/desk/look.py`
  The look-mode entry: its refusals (no `FACTORY_LOOK=1`, bad or busy port, not loopback), a throwaway folder that also covers the home folder and the agent transcripts, and a clean stop that removes it.
- `engine/engine/desk/lookdesk.py`
  The Desk without sign-in, GET only, with made-up answers for what lies outside the folder (the engine, GitHub).
- `engine/engine/desk/fixtures.py`
  Every page and confirm page with the address that shows it, and the made-up world: a full project and an empty one, and runs that passed and failed.
- `plugins/factory/sfactory/look/ready.py`
  The "can this project be looked at" check.
- `plugins/factory/sdlc/blocks/check-look.toml`
  The Health check's new check.
- `engine/tests/test_desk_look.py`, `tests/test_factory_project.py`, `tests/test_look_ready.py`
  The tests for each promise above. They write only to temporary folders.
- `docs/designs/382-…/evidence/`
  The kept real look of two pages.

## Modified Files

- `engine/engine/desk/server.py`
  The page lookup becomes a table: about 200 lines are moved, and each page's code is unchanged. The sign-in path is untouched.
- `engine/tests/__init__.py`
  Takes its state-folder settings from the new shared module; the settings are the same as today.
- `.factory.toml`
  Real `[look]` settings and a browser on the dev machine.
- `plugins/factory/sfactory/look/cli.py`
  `factory look --ready [--start]`. Without `--start` it says the setting is there, not that the app runs.
- `plugins/factory/sdlc/flows/doctor.json`, `plugins/factory/sdlc/flows/feature-delivery.json`
  The new check in the Health check and before the Design step.
- `tests/test_doctor.py`, `tests/test_sdlc.py`, `docs/factory-toml.md`, `docs/factory-sdlc.md`, `engine/README.md`
  Tests and docs for the above.

Totals: 10 new, 11 modified

## Key Decisions

- Why turn the page lookup into a table in this task? The alternative was a test that reads the code's `if` chain. That would be a stopgap, and it already missed pages: the inbox, two backlog pages and every confirm page. The table lets the test match pages to their fixtures exactly.
- Why run the real page code over seeded data instead of a separate fake Desk? A fake would drift from the real pages; a page that changes is looked at as it is.
- Why not require `[look] serve` for every project that ships feature-delivery? A project with no UI could not attach it. The UI case is the readiness check's, and the factory's own case is the new test.

## Open Questions

- The real look needs a browser outside the agent's box, and this design declares no looks. Recommended: the principal runs one command if the build cannot.
- The page-table change makes this task bigger. Recommended: do it here, because the alternative is a stopgap.
- A UI the `frontend` practice cannot see is left to set its own `[look] serve`, with no new flag, until a second such project exists.
- No `factory engine desk --look` spelling: one documented entry.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
