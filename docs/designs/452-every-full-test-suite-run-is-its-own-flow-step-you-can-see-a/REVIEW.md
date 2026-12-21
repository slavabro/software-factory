# Review: #452 — Every full test suite run is its own flow step

**Design:** [design.md](design.md)

## What This Does

Every full test-suite run becomes a step you can see and remove, and agents inside other steps may run only tests they name.

- Feature delivery and quick change get a second verify step after the review gate. It is skipped when the gate changed nothing.
- The upgrade flow becomes four steps: prepare branches, run the gate on each, check deprecations, open the PRs.
- The factory refuses the full suite inside an agent step, unattended or driven from a chat. An ordinary chat is not restricted.
- A failed step's full output is kept, so the agent that fixes it can read what broke.

## New Files

- `plugins/factory/sfactory/suite.py`
  The one rule for what counts as a full run.
- `plugins/factory/sdlc/blocks/upgrade-verify.toml`, `upgrade-deprecations.toml`, `upgrade-open-prs.toml`
  The upgrade's new steps.
- `tests/test_suite_rule.py`, `tests/test_upgrade_prove.py`
  Their tests.

## Modified Files

- `plugins/factory/sfactory/` (guard, gate, runner, flow, sdlc, upgrade and a few smaller files)
  Refuse, mark agent steps, skip the second verify, prove and open upgrade branches.
- `plugins/factory/sdlc/flows/` and both upgrade flow files
  The new steps. One of them is this repo's own `.factory/processes/upgrade.json`.
- `plugins/factory/skills/` (implement, quick change, review, upgrade, design)
  Ask for named tests only.
- `CLAUDE.md`, `docs/`, `README.md`
  Say the same.

Totals: 6 new, about 35 modified

## Key Decisions

- How is the suite recognised? A test runner with no test named, `factory verify`, or a command in the project's own gate. It stops habit, not a determined agent: a suite hidden in an unlisted script gets through.
- Why remove `factory run upgrade`? Outside a flow it could no longer prove or open anything.
- Why one new step setting (`if_changed`) and not a special case? It shows the skip and its reason in the run, and any flow can use it.

## Open Questions

- Split the work (about 40 files)? Recommended: no, the parts are only safe together.
- Remove `factory run upgrade`? Recommended: yes. A cron job calling it must use the flow.
- Refuse unknown gate entries such as `npm run lint` too? Recommended: yes.
- Other projects' copies of the upgrade flow will fail their check until updated. Recommended: accept.
- A project that removed `verify` will now get the second verify step. Recommended: accept; it can be removed too.
- Only Claude agents are blocked from raw test commands. Recommended: accept for now.
- `fleet` asks PR agents to re-run "standalone tests". Recommended: leave it.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
