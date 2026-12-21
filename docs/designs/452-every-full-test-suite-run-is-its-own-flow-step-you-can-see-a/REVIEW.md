# Review: #452 — The full test suite becomes a QA flow that other flows call

**Design:** [design.md](design.md)

## What This Does

The full test suite is now an ordinary flow of the Quality (QA) department, **Full test suite**, which other flows
call. Agents inside flow steps may run only the tests they name.

**Your two change requests**

- "Just a flow I bring from QA": yes. There is no special test setting. Delivery flows call the QA flow, and you can
  remove the call or add it on the Desk, saved as a PR.
- "Why do we touch the engine?": we no longer do. One Desk page file, which lives under `engine/`, changes, because a
  called flow has no Remove button there today.

**What you will see**

- Feature delivery and quick change call the tests after the build and its docs, and after a merge of main.
- After the review gate there is a condition step, "Did the gate change files?". If it did, the flow branches into the
  QA flow; if not, it goes straight to the PR.
- The upgrade flow calls the tests, then a second QA flow for deprecation warnings, then opens one PR.
- The factory refuses the full suite inside an agent step, as the task asks. This guard is the largest new code. An
  ordinary chat is not restricted.

**One thing for you to do after the merge**

- Give this repo's own upgrade flow, `.factory/processes/upgrade.json`, the new steps. No agent may edit that file.
  Until you do, the Monday upgrade does not start and says why.

## New Files

- `plugins/factory/sdlc/flows/test-suite.json`, `deprecation-check.json`
  The two QA flows.
- `plugins/factory/sdlc/blocks/changed-since.toml`, `deprecations.toml`
  The condition step and the deprecation step.
- `plugins/factory/sfactory/suite.py`
  The one rule for what counts as a full run.
- `tests/test_suite_rule.py`, `tests/test_suite_flows.py`
  Their tests.

## Modified Files

- `plugins/factory/sdlc/` (feature delivery, quick change, design-to-main, upgrade)
  Call the QA flows.
- `plugins/factory/sfactory/` and the guard hook
  A call may say where a failure or a pass goes; the suite is refused to agents; a failed step keeps its full output; an
  upgrade flow that would never open its PR does not start.
- `engine/engine/desk/pages.py`
  Move and Remove on a called flow; a condition says where it leads.
- `plugins/factory/skills/`, `CLAUDE.md`, `docs/`, `README.md`
  Ask for named tests only.
- `tests/`, `engine/tests/`
  New cases, and the tests that expect the old steps.

Totals: 7 new, 43 modified

## Key Decisions

- Why a small change to calls? Without it a failing test in a called flow stops the run instead of going back to Build.
- Why one upgrade PR per run, not one per group? A flow cannot repeat its test step for each branch.
- How is the suite recognised? A test runner with no test named, `factory verify`, or a command in the project's gate.
  It stops habit, not a determined agent.

## Open Questions

Yours to decide:

- "Not a dedicated test checkbox": read as "no mechanism made only for tests". Recommended: keep this reading. Say if you
  meant a tick box you saw.
- Is "Quality" the QA department you meant? Recommended: yes.
- One upgrade PR per run? Recommended: yes; several need "for each" in flows, a task of its own.
- Remove `factory run upgrade`? Recommended: yes. A cron job calling it must use the flow.
- Will you update this repo's upgrade flow right after the merge? Recommended: yes, keeping its budget line.

Consequences to accept (recommended: accept each):

- Other projects' own copies of the upgrade flow stop starting until they get the new steps. A project that skips the
  review gate must also skip the two steps after it. The message names the step.
- A test step added back on the Desk stops the run on failure rather than going back to Build.
- A project that removed only the first test step still gets the tests after the gate; they can be removed too.
- The doctor's gate step and newly made flows keep using the verify step directly.
- Unknown gate entries such as `make build` are refused to agents too.
- Only Claude agents are blocked from raw test commands.
- A step cut off at its one-hour limit leaves its processes running, as today: a task of its own.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
