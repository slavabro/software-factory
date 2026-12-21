# Review: #452 — Every full test suite run is its own flow step

**Design:** [design.md](design.md)

## What This Does

Every full test-suite run becomes a step you can see and remove, and agents inside other steps may run only tests they name.

- Feature delivery and quick change get a second verify step after the review gate. It is skipped when the gate changed nothing.
- The upgrade flow becomes four steps: prepare branches, run the gate on each, check deprecations, open the PRs.
- The factory refuses the full suite inside an agent step, unattended or driven from a chat. An ordinary chat is not restricted.
- A chat that leaves an agent step open stays restricted until the step or the run is ended. The refusal names the run and the command that ends it.
- A failed step's full output is kept, so the agent that fixes it can read what broke.
- A script step cut off by an engine restart is stopped and run again, never counted as a failed test run.

## New Files

- `plugins/factory/sfactory/suite.py`
  The one rule for what counts as a full run.
- `plugins/factory/sdlc/blocks/upgrade-verify.toml`, `upgrade-deprecations.toml`, `upgrade-open-prs.toml`
  The upgrade's new steps.
- `tests/test_suite_rule.py`, `tests/test_upgrade_prove.py`
  Their tests.

## Modified Files

- `plugins/factory/sfactory/` (guard, gate, runner, run log, flow, called flows, sdlc, upgrade, the command line, two merge texts)
  Refuse the suite, skip the second verify, limit a step's time, prove and open upgrade branches.
- `engine/engine/`
  Marks agent steps, stops a script step that is cut off, and says on the flow page when the second verify is skipped.
- `plugins/factory/hooks/hooks.json`
  The guard also runs while a chat has an agent step open.
- `plugins/factory/sdlc/flows/` and both upgrade flow files
  The new steps. One of them is this repo's own `.factory/processes/upgrade.json`.
- `plugins/factory/skills/` (implement, quick change, review, upgrade, design)
  Ask for named tests only.
- `CLAUDE.md`, `docs/`, `README.md`
  Say the same.
- `tests/` and `engine/tests/`
  New cases, and the existing tests that expect the old steps.

Totals: 6 new, 50 modified (18 of the 56 are tests)

## Key Decisions

- How is the suite recognised? A test runner with no test named, `factory verify`, or a command in the project's own gate. It stops habit, not a determined agent: a suite hidden in an unlisted script gets through.
- Why remove `factory run upgrade`? Outside a flow it could no longer prove or open anything.
- Why does the engine change too? An upgrade check can now run for up to 110 minutes. Without the change, a restart could leave the old check running beside its second try, in the same folder.

## Open Questions

- Split the work (56 files)? Recommended: no, the parts are only safe together.
- Remove `factory run upgrade`? Recommended: yes. A cron job calling it must use the flow.
- Refuse unknown gate entries such as `npm run lint` too? Recommended: yes.
- Other projects' copies of the upgrade flow will fail their check until updated. Recommended: accept.
- A project that removed `verify` will now get the second verify step. Recommended: accept; it can be removed too.
- Only Claude agents are blocked from raw test commands. Recommended: accept for now.
- `fleet` asks PR agents to re-run "standalone tests". Recommended: leave it.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
