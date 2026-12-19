# Review: #417: The support flow

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

When a run fails, a schedule pauses, CI goes red or production turns unhealthy, the factory notices, groups it into one case per cause and deals with it, coming to you only when it can't.

- Every failure signal lands in one case log. The same cause is one case, and it closes by itself when the signal clears.
- A known cause (the world failed, not the work) is mended without a model: resume, re-run CI, resume schedules, release a stuck hold.
- An unknown cause is diagnosed by an agent that cannot push or file anything; the fix becomes a task that waits for your approval.
- What neither fixes reaches your Inbox once, with a recommendation and a desktop notification.
- Off until a project turns it on. A new kind of trouble, or a different flow for one kind, is a settings line.

## Data Changes

- `support.v1.db`
  A new store of cases, the signals behind them and each attempt. A future format change starts it empty.

## New Files

- `plugins/factory/sfactory/support/`
  Signal kinds, case rules, case log (with an in-memory twin), runbooks, evidence, steps and CLI.
- `plugins/factory/sfactory/notify.py`
  Telling you something waits; Telegram can plug in later.
- `plugins/factory/sdlc/flows/support.json`
  The support flow, plus a small one to close a case by hand and nine step blocks.
- `plugins/factory/skills/support-triage/` and `support-diagnose/`
  How to triage and how to diagnose.
- `engine/engine/support.py`
  Records signals, wakes due cases and runs the runbooks, with its workflow and activities.

## Modified Files

- `engine/engine/activities/flows.py`
  Every event is offered to the case log; runs now announce how they ended; a failed GitHub event send is retried instead of lost.
- `plugins/factory/sfactory/flow.py`
  A step that succeeds can choose where the run goes next.
- `plugins/factory/sfactory/runner.py`
  An agent step can be marked read-only.
- `plugins/factory/sfactory/events.py` and `engine/engine/watch.py`
  CI failures on every branch; production recovery is announced.
- `engine/engine/desk/inbox_pages.py`
  Lists the open cases.

Totals: about 30 new, about 30 modified

## Key Decisions

- Why not start the support flow straight from each failure event? Signals would be lost whenever the flow can't start (spend off, over budget), and a storm would start many runs at once. The log keeps them and they are taken one at a time.
- Why does a known cause skip the agent? It costs nothing and can only do one of four allowed things.
- Why no auto-approval of fix tasks? The approval stage it needs is still being built (#407).

## Open Questions

- Split it? Recommended: no, build it whole; it is really size L, so if the build can't finish, split into case log, then L1, then diagnosis and Inbox.
- Auto-approve some fix kinds? Recommended: add after #407 lands.
- With the spend switch off, should known causes still be mended? Recommended: no, cases wait.
- CI failures on any branch now count as `ci.failed`, not only the default branch. Recommended: accept.
- Open-case count on the Backlog strip? Recommended: with #415, which builds the strip.
- A "dispatch stalled" signal? Recommended: #415 adds it.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
