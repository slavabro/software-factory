# Review: #382 — The factory is a project of itself

**Design:** [design.md](design.md)

## What This Does

Makes the factory able to look at its own app, holds its own settings to what its flows need, and finds a missing way to serve a UI before a run is spent.

- The Desk gets a look mode: it serves made-up data on a throwaway folder, with no sign-in, read-only, and refuses to start unless asked for a look on this machine only.
- Every Desk page needs a fixture in one place, and a test fails when a page has none.
- A test loads this repo as a project and fails when a shipped flow needs a setting it does not set.
- The Health check, and the Design step before the agent starts, report a project that has a UI and no way to serve it, naming the setting to add.

## New Files

- `engine/engine/desk/look.py`
  The look-mode entry and its refusals (no `FACTORY_LOOK=1`, bad port, not loopback), and the throwaway state folder.
- `engine/engine/desk/lookdesk.py`
  The Desk without sign-in, GET only, reading fixtures for what is outside the state folder (Temporal, GitHub).
- `engine/engine/desk/fixtures.py`
  Every page with the URL that shows it, and the made-up world they read.
- `plugins/factory/sfactory/look/ready.py`
  The "can this project be looked at" check.
- `plugins/factory/sdlc/blocks/check-look.toml`
  The Health check's new check.
- `engine/tests/test_desk_look.py`, `tests/test_factory_project.py`, `tests/test_look_ready.py`
  The tests for each promise above.
- `docs/designs/382-…/evidence/`
  The kept real look of two pages.

## Modified Files

- `.factory.toml`
  Real `[look]` settings and a browser on the dev machine.
- `plugins/factory/sfactory/look/cli.py`
  `factory look --ready [--start]`.
- `plugins/factory/sdlc/flows/doctor.json`, `plugins/factory/sdlc/flows/feature-delivery.json`
  The new check in the Health check and before the Design step.
- `engine/tests/__init__.py`
  Takes its state-folder environment from the one function the look mode uses.
- `tests/test_doctor.py`, `tests/test_sdlc.py`, `docs/factory-toml.md`, `docs/factory-sdlc.md`, `engine/README.md`
  Tests and docs for the above.

Totals: 11 new, 9 modified

## Key Decisions

- Why run the real page code over seeded data instead of a separate fake Desk? A fake would drift from the real pages; a page that changes is looked at as it is.
- Why not require `[look] serve` for every project that ships feature-delivery? A project with no UI could not attach it. The UI case is the readiness check's, and the factory's own is the new contract test.
- Why check the Design step with a static check only? Starting the app costs seconds and a port; the Health check does the full start.

## Open Questions

- The real look needs a browser outside the agent's box and this design declares no looks: recommended that the principal runs one command if the build cannot.
- A UI the `frontend` practice cannot see is left to its own `[look] serve`, with no new flag, until a second such project exists.
- A table-driven page dispatch is a separate task; the test reads the current `if` chain.
- No `factory engine desk --look` spelling: one documented entry.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
