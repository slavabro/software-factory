# Review: #407 — Approval is a fact on a task: Approved · To do

**Design:** [design.md](design.md)

## What This Does

You can say "build this" on a task, and the board shows those tasks in a new stage, Approved · To do.

- Approve or un-approve by button or drag on the Desk, `factory task approve`, or the API
- Your tracker keeps it (on GitHub, the label `status:approved`)
- Only a person can do it through the factory; scripts and flow steps are refused
- Nothing takes work from the stage yet; that is the dispatch task later

## Data Changes

- Task
  Adds one yes/no, "approved". No who or when on the task: the run that approved it records both.

## New Files

- `plugins/factory/sdlc/flows/task-approval.json`
  The flow both approve and un-approve run, so each shows by name in the task's runs.

## Modified Files

- `plugins/factory/sfactory/tasks/`
  The task model, the tracker port, its four providers, the change event, the flow step and the CLI.
- `plugins/factory/sdlc/catalog.toml`, `sfactory/sdlc.py`, `engine/engine/actions.py`, `engine/engine/api.py`
  The two actions, the event, and the person-only rule.
- `plugins/factory/sfactory/board.py`, `engine/engine/desk/backlog_pages.py`
  The new stage, drag to and from it, the Approve link.
- `plugins/factory/sfactory/guard.py`
  An unattended agent may not add the approved label itself.
- Tests and docs
  Contract tests on each provider, end-to-end approval, and the docs that describe tasks.

Totals: 1 new, 26 modified

## Key Decisions

- Why no who/when field, when the task's text asks for one? Your later note says the flow already shows who started it, and a GitHub label cannot hold them.
- Why does a label you add by hand on GitHub count? The tracker is the record, so you can approve from your phone. It also means anyone who can label issues can approve.
- Why a fix outside this feature? A run started from the command line inside a flow step was recorded as a person's, which would let an agent approve its own work.

## Open Questions

- Store only yes/no on the task? Recommended: yes; who and when stay on the approval run.
- Does a hand-added tracker label count? Recommended: yes.
- May an agent in your own interactive session approve on your word? Recommended: yes, as with other human decisions today.
- The agent block on the label covers only the default label name and `gh issue`. Recommended: accept as a backstop.
- Clear approval when a task closes? Recommended: no.
- Jira support now? Recommended: later, when a Jira project turns dispatch on.
- Auto-approval for support fixes? Recommended: decide in that later task.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
