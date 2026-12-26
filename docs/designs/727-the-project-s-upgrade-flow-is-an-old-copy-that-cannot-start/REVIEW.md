# #727 review

**Verdict:** a one-file change; low risk.

The project's upgrade flow was a stale one-step copy that could not start. It becomes a reference to the shipped flow, so it plans, upgrades, files tasks, opens the PR and waits for checks, and follows future changes. The weekly schedule stays the same.

**Decision for you:** the old $10 budget cap is dropped, since the shipped flow owns its limits. Say so if you want it kept as a patch.

## Modified Files

- `.factory/processes/upgrade.json`
  Replace the copy with the one-line reference `{"extends": "factory:upgrade"}`. This is a project rules file (the SDLC folder); the task asks for exactly this change.

Totals: 0 new, 1 modified, 0 deleted
