# Review: #407 — Approval is a fact on a task: Approved · To do

**Design:** [design.md](design.md)

## What This Does

You can say "build this" on a task, and the board shows those tasks in a new stage, Approved · To do.

- Approve or un-approve by button or drag on the Desk, `factory task approve`, or the API
- Your tracker keeps it (on GitHub, the label `status:approved`)
- Only a person can do it through the factory; scripts and flow steps are refused, and a preview tells them so
- The task's list of runs says "Approve" or "Un-approve", and who did it
- Nothing takes work from the stage yet; that is the dispatch task later

## Data Changes

- Task
  Adds one yes/no, "approved". No who or when on the task: the run that approved it records both.

## New Files

- `plugins/factory/sdlc/flows/task-approval.json`
  The flow "Task approval", which both approve and un-approve run.

## Modified Files

- `plugins/factory/sfactory/tasks/`
  The task model, the tracker port, its four providers, the change event, the flow step and the CLI.
- `plugins/factory/sdlc/catalog.toml`, `sfactory/sdlc.py`, `engine/engine/actions.py`, `engine/engine/api.py`
  The two actions, the event, and the person-only rule, checked in one place for every face.
- `sfactory/runlog.py`, `sfactory/flow.py`
  One shared answer to "did a person start this run?", used by approval and by production steps.
- `plugins/factory/sfactory/board.py`, `engine/engine/backlog.py`, `engine/engine/desk/backlog_pages.py`
  The new stage, drag to and from it, the Approve link, who started each run.
- `plugins/factory/sfactory/guard.py`
  An unattended agent may not change any issue's labels, nor create an issue already labelled approved.
- Tests and docs
  Contract tests on each provider, approval from every face and its refusals end to end, and the docs that describe tasks.

Totals: 1 new, 29 modified

## Key Decisions

- Why no who/when field, when the task's text asks for one? Your later note says the flow already shows who started it, and a GitHub label cannot hold them.
- Why does the board change beyond the new stage? Run ▸ would have offered "Task approval" as work that always fails, and approving a task after a failed run would have hidden its Stopped mark. So the flows that only change a task's record (change, drop, approve) are left out of Run ▸, of a card's place and of its Stopped mark.
- Why a fix outside this feature? A run started from the command line inside a flow step was recorded as a person's, which would let an agent approve its own work.

## Open Questions

- Store only yes/no on the task? Recommended: yes; who and when stay on the approval run.
- Does a label you add by hand on GitHub count? Recommended: yes, so you can approve from your phone. It also means anyone who can label issues can approve.
- May an agent in your own interactive session approve on your word? Recommended: yes, as with other human decisions today.
- When an agent creates an issue, only labels containing "approved" are blocked, so one renamed to another word slips through. Recommended: accept; it is a backstop.
- Clear approval when a task closes? Recommended: no.
- Jira support now? Recommended: later, when a Jira project turns dispatch on.
- Auto-approval for support fixes? Recommended: decide in that later task.
- This repo has no setting that serves the Desk for automatic screenshots, so the phone-width and dark-theme check stays unproven. Recommended: accept it here; the mockup shows both widths.
- A comment on the task says "no model field". Is one yes/no on the task acceptable? Recommended: yes; it is what keeps the stage.
- An unattended agent could add the label with `gh api … -f`, which the guard does not refuse (read from its code, not run). Recommended: refuse it too, with a test.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
