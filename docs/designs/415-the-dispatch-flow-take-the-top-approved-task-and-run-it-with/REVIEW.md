# Review: #415 — The dispatch flow: take the top approved task and run it

**Design:** [design.md](design.md)

## What This Does

You approve tasks and walk away: a flow takes them from the top of Approved · To do and starts each one.

- Every ten minutes it looks. With nothing to start, no model is called.
- An agent picks from the top, up to your limit (one at a time by default), and names each task's flow.
- Code checks the choice, then starts it the same way the Start button does.
- It is off until you press "Turn dispatch on" on the Backlog; the same button turns it off at once.
- Tasks of size M or smaller skip your design approval. You still approve every merge.

**It needs #407 (the Approved stage) built first.** #407 is not built yet.

## Data Changes

- `.factory.toml [dispatch]`
  The project's limit, retries, kinds taken and which sizes skip the design approval.
- `engine.toml`
  `max_parallel`: the machine's limit across projects.

## New Files

- `plugins/factory/sfactory/dispatch.py` and `dispatch_steps.py`
  Which tasks may start and the two script steps.
- `plugins/factory/sdlc/flows/dispatch.json`, three blocks, and the `dispatch-tasks` skill
  The flow you can read and change.
- `engine/engine/handover.py`
  Lets a flow step start other flows within the limit.

## Modified Files

- `plugins/factory/sfactory/flow.py` and `sdlc.py`
  A successful step can end a run early; a run can carry a pre-approval.
- `engine/engine/workflows/flow.py`
  The worktree is made only when a step needs it, so idle ticks cost nothing. This changes every flow.
- `plugins/factory/sdlc/flows/feature-delivery.json`
  The design approval can be skipped for a dispatched task.
- `engine/engine/desk/backlog_pages.py`
  A strip: on or off, running, next up.

Totals: 9 new, 28 modified

## Key Decisions

- Why does a run waiting for you not count against the limit? With a limit of one, one unanswered approval would stop all work.
- Why never restart a run you stopped or rejected? It would undo your answer ten minutes later.
- Why a schedule and not "start when approved"? Two approvals would start two dispatchers at once.

## Open Questions

- #407 is not built. Recommended: build it first.
- Split into three tasks? Recommended: keep one.
- Waiting runs hold no slot? Recommended: yes, they hold none.
- One agent step for picking and routing? Recommended: one.
- Start at once on approval? Recommended: not now.
- Sizes that skip the design approval? Recommended: up to M.
- Idle ticks show in Runs? Recommended: accept.
- A Desk form for the limits? Recommended: not now.
- This repo cannot take page looks yet. Recommended: accept here.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
