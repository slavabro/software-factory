# Review: #311 — Move the Tasks settings page onto the generic settings-change action

**Design:** [design.md](design.md)

## What This Does

Saving settings on the Desk or through the API becomes a flow run that opens the pull request, instead of the page
opening it itself.

- The generic settings-change action does not exist yet, so this task builds it.
- Tasks settings, CI settings, the delivery policy and template override all move onto it.
- The pages and the pull requests look as they do now. Each save also shows as a run.

## New Files

- `plugins/factory/sfactory/settingskinds.py`
  The one list of settings that can be changed, and how each is written.
- `plugins/factory/sfactory/tasks/form.py`
  The Tasks form logic, moved down from the engine so the flow step can use it.
- `plugins/factory/sdlc/flows/settings-change.json` and `plugins/factory/sdlc/blocks/settings-change.toml`
  The one-step flow.
- `engine/engine/settings_change.py`
  Starts the flow and returns the pull request link.
- `tests/test_settings_kinds.py`
  Proves no face opens a settings pull request by itself.

## Modified Files

- `engine/engine/backlog.py`, `ops.py`, `production.py`, `api.py` and the Desk
  Save through the flow.
- `plugins/factory/sfactory/flow.py`, `ci/control.py`, `cli.py`, `sdlc.py`, `catalog.toml`
  The new step and action, and a retry that opens no second pull request.

## Key Decisions

- Why build the base here? The task cannot be done without it.
- Why move the other saves too? The task says no face should publish directly.
- Why does the flow take form fields and not file text? So the action cannot be used to write any file.

## Open Questions

- Build the generic action here rather than wait for the report-template task (#317)? Recommended: here.
- Move all the saves, which makes this medium rather than small? Recommended: yes.
- May the command-line template override with a pull request need a running engine? Recommended: yes.
- Also move flow editing, which opens pull requests another way? Recommended: no, as a follow-up task.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
