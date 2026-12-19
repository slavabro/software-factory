# Review: #415 — The dispatch flow: take the top approved task and run it

**Design:** [design.md](design.md)

## What This Does

You approve tasks and walk away: a flow takes them from the top of Approved · To do and starts each one.

- Every ten minutes it looks. With nothing to start, or nothing new since it last chose, no model is called.
- An agent picks from the top, up to your limit (one at a time by default), and names each task's flow.
- Code checks the choice, then starts it the same way the Start button does.
- It is off until you turn it on from the Backlog, on a page that says first what it allows. Turning it off is one
  click: nothing new starts, and runs already started go on.
- Tasks of size M or smaller skip your design approval, but only when the design review says nothing blocks. The run's
  page then reads "Approved automatically". You still approve every merge.

**It needs #407 (the Approved stage) merged first.** #407 is built, in pull request #423, and not merged yet.

## Data Changes

- `.factory.toml [dispatch]`
  The project's limit, retries, kinds taken and which sizes skip the design approval.
- `engine.toml`
  `max_parallel`: the machine's limit across projects.

## New Files

- `plugins/factory/sfactory/dispatch.py` and `dispatch_steps.py`
  Which tasks may start, and the two script steps.
- `plugins/factory/sdlc/flows/dispatch.json`, three blocks, and the `dispatch-tasks` skill
  The flow you can read and change.
- `engine/engine/handover.py`
  Lets a flow step start other flows. It is general, so the support flow (#417) can use it too.
- `tests/test_dispatch.py` and `tests/test_runlog.py`
  The queue's rules, and the limit when two processes start at once.

## Modified Files

- `plugins/factory/sfactory/runlog.py`
  Counts the runs at work in the same write that records a new one, so the limit holds during a deploy too.
- `plugins/factory/sfactory/flow.py` and `sdlc.py`
  A successful step can end a run early; a run can carry a pre-approval.
- `engine/engine/workflows/flow.py` and `engine/engine/activities/flows.py`
  The worktree is made only when a step needs it, so idle ticks stay cheap. This changes every flow. A worktree that
  can't be made now counts towards pausing a flow's schedule.
- `plugins/factory/sdlc/flows/feature-delivery.json`
  The design approval can be skipped for a dispatched task.
- `engine/engine/desk/backlog_pages.py`, `server.py` and `pages.py`
  A strip on the Backlog (on or off, running, next up), the page that turns it on, and the automatic approval's words.

Totals: 10 new, 36 modified

## Key Decisions

- Why does a run waiting for you not count against the limit? With a limit of one, one unanswered approval would stop
  all work.
- Why never restart a run you stopped or rejected? It would undo your answer ten minutes later.
- Why must the review say nothing blocks, rather than say what does? A review that forgets then asks you, instead of
  building unseen.

## Open Questions

- #407 is not merged, and its pull request has no `board.APPROVED`, which this design expects. Recommended: merge
  it first; this build reads the column id `approved` and adds that constant.
- The milestone says a twice-failed task is parked *and escalated*; this design only holds it. Recommended: escalation
  comes with the support flow (#417).
- The milestone says the interval is a setting; here it is a fixed ten minutes in the flow file. Recommended: accept.
- Split into three tasks? It is 46 files now. Recommended: keep one; the general parts are built and tested first.
- Waiting runs hold no slot? Recommended: yes, they hold none.
- One agent step for picking and routing? Recommended: one.
- Start at once on approval? Recommended: not now.
- Sizes that skip the design approval? Recommended: up to M.
- Small bug fixes (`quality-fix`) always ask you about their plan, since that flow has no design review. Recommended:
  accept.
- Idle ticks show in Runs? Recommended: accept.
- A Desk form for the limits? Recommended: not now.
- This repo cannot take page looks yet. Recommended: accept here.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
