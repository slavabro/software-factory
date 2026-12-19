# Review: #407 — Approval is a stage of a task: Approved · To do

**Design:** [design.md](design.md) · **Mockup:** [mockup.html](mockup.html)

## What This Does

Approval is now just a stage of the ticket, as you asked. You move a task to Approved · To do, and what sits there is
what the dispatch flow will later take.

- Drag it there, or use the Approve link, `factory task approve`, the API, or your tracker itself
- People and agents can both move it; the flow run records who and when
- Start moves it on to In progress, like any open task
- Nothing takes work from the stage yet

## What changed since the version you sent back

- A fifth task status, `approved`, replaces the separate yes/no field
- It runs the existing "Apply a task change" flow, the same way Drop does
- Gone: the person-only rule, the guard rules, the new flow and the new tracker operation
- Added by this review: a Jira project must name its own status first, and the page's headline says how many are approved

## Data Changes

- Task status
  Gains `approved`. No new field, no migration.

## Modified Files

- `plugins/factory/sfactory/tasks/`
  The new status, its two moves, the event, the CLI, and where each tracker keeps it.
- `plugins/factory/sfactory/targets.py`, `engine/engine/actions.py`
  A move from the wrong stage, or on a Jira project that hasn't named its status, is refused before anything runs.
- `plugins/factory/sdlc/`
  The Approve and Un-approve actions and the "task approved" event.
- `plugins/factory/sfactory/board.py`, `engine/engine/desk/backlog_pages.py`
  The new column, drag to and from it, the Approve link, the approved count.
- Tests and docs
  Each tracker, each way of approving, and the documents that describe tasks.

Totals: 0 new, 21 modified

## Key Decisions

- How does each tracker keep it? GitHub: the label `status:approved`. Jira: the workflow status the project
  names, with no default, because a team's own "Approved" may mean something else and would become approved work. The
  commands tracker: the status is passed through.
- Which moves do Approve and Un-approve make? Only Open to Approved, and back. A done or started task is refused, so
  approving can't silently reopen it.

## Open Questions

- Agents may approve, including work they filed themselves. Once dispatch exists, that work runs without your yes. Is
  that what you want? Recommended: yes for now, as your note says; add a rule with dispatch if you want one.
- The task's list of runs says "Apply a task change", not "Approve"; who did it is on the run's page. Enough?
  Recommended: yes.
- Does moving it in the tracker itself count? Recommended: yes, so you can approve from your phone.
- A Jira project must name its status before approval works there. Recommended: yes, with no default name.
- Separate bug noticed on the way: a run started from the command line inside a flow step counts as a person's.
  Recommended: file it on its own.
- This repo can't serve the Desk for automatic screenshots, so the phone-width and dark-theme check stays unproven.
  Recommended: accept it here; the mockup shows both widths and follows your device's theme.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
