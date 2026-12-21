# Review: #452 — The full test suite becomes a QA flow that other flows call

**Design:** [design.md](design.md)

## What This Does

The full test suite is now an ordinary flow of the Quality (QA) department, **Full test suite**, which other flows
call. Agents inside flow steps may run only the tests they name.

- Feature delivery and quick change call it after the docs, after a merge of main, and after the review gate.
- After the review gate there is a plain condition step, "Did the review gate change anything?". No change, no tests.
- The upgrade flow calls it, then a second QA flow for deprecation warnings, then opens one PR.
- On the Desk you can remove a called flow from a flow, or add it, saved as a PR.
- The factory refuses the full suite inside an agent step, unattended or driven from a chat. An ordinary chat is not restricted.

**What changed since the last version**

- No special skip setting: a flow, a call and a condition step.
- **The engine that runs flows is not touched.** One Desk page file (it lives under `engine/`) gets a Remove button,
  because today a called flow cannot be removed there.
- The machinery for long upgrade checks (time limits, stopping a cut-off command) is gone.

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

- `plugins/factory/sdlc/` (feature delivery, quick change, design-to-main, upgrade) and this repo's upgrade copy
  Call the QA flows.
- `plugins/factory/sfactory/` and the guard hook
  A call may say where a failure or a pass goes; refuse the suite to agents; keep a failed step's full output.
- `engine/engine/desk/pages.py`
  Move and Remove on a called flow.
- `plugins/factory/skills/`, `CLAUDE.md`, `docs/`, `README.md`
  Ask for named tests only.
- `tests/`, `engine/tests/`
  New cases, and the tests that expect the old steps.

## Key Decisions

- Why a small change to calls? Without it a failing test in a called flow stops the run instead of going back to Build.
- One upgrade PR per run, not one per group: a flow cannot repeat its test step for each branch.
- How is the suite recognised? A test runner with no test named, `factory verify`, or a command in the project's gate. It stops habit, not a determined agent.

## Open Questions

- Is "Quality" the QA department you meant? Recommended: yes.
- "Not a dedicated test checkbox": read as "no mechanism made only for tests". Say if you meant a tick box you saw.
- One upgrade PR per run? Recommended: yes; several need "for each" in flows, a task of its own.
- Remove `factory run upgrade`? Recommended: yes. A cron job calling it must use the flow.
- A test step added back on the Desk stops the run on failure rather than going back to Build. Recommended: accept.
- The doctor's gate step keeps using the verify step directly. Recommended: leave it.
- Some projects' own flow changes will fail their check until updated. Recommended: accept; the message names the step.
- A project that removed `verify` still gets the check after the gate. Recommended: accept; it can be removed too.
- Unknown gate entries such as `make build` are refused too. Recommended: yes.
- Only Claude agents are blocked from raw test commands. Recommended: accept for now.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
