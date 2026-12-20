# Review: #415 — The dispatch flow: take the top approved task and run it

**Design:** [design.md](design.md)

## What This Does

You approve tasks and walk away. Dispatch is an ordinary flow, run on Temporal like every other.

- **It starts on events, not on a 10 minute poll:** a task is approved, a blocker is done, or a task's run ends or waits
  for you. A check every 30 minutes catches anything an event missed.
- **One dispatch runs at a time.** Ten approvals in a row make one run and one more, not ten.
- **An agent judges each task it takes,** reading the task and the code: simple, standard or complex, and the red flags.
  Size is only a hint.
- **It says why.** Each run's page shows how the task was judged, and the Backlog says why a task was passed over.
- It is off until you turn it on. Every button that turns it on first shows what it allows. One click turns it off.

## The entire flow

```
 task approved │ blocker done │ a run ended or waits for you │ every 30 min │ "Run once now…"
                                        │
 DISPATCH   look (script) ─▶ triage (agent) ─▶ start (script: guard)
              └ nothing to do: end, no model call      │
                                                       ▼  same action as the Start button
 simple             quick-change:      design → build → checks → code review → PR
 standard, complex  feature-delivery (or the kind's own flow):  design → design review → report
                                       → your design approval (see the table)
                                       → build → checks → code review → PR
 all                                   → YOU approve the merge → merge
                                                       │
                                        run ended or waits ─▶ dispatch again
```

The step by step version is in the design, "The whole flow".

## Who decides what

| Level | Means | Your design approval |
|---|---|---|
| simple | one local change, a clear ask, easy to prove | no in quick change (it has none); else as standard |
| standard | a known pattern over a few files, no red flag | skipped if the design review agrees |
| complex | any red flag, new structure, or several areas | yes, always: it never runs in a flow that skips it |

Red flags: stored data, a public interface, security, money, hard to undo, a decision that is yours. The criteria are
words in a skill (`triage-tasks`) you can edit. Code only holds the ceiling: a flag means complex. A design you sent back
always comes back to you. You approve every merge.

## Is this the best practice

Yes. Events for speed, a slow check as a safety net, one decider at a time, and the limit enforced where a run is
recorded. The run limit was not the reason for polling. A freed place is itself an event. The old design polled only
because two events could start two dispatchers, which this one prevents.

## Flow or new code

- **In the flow and its words (you can change them):** when it wakes, its steps, how a task is judged and routed, when
  the design review lets a design through.
- **New engine parts any flow can use:** one run at a time with wake-ups, "a run ended" and "a run waits" events, a step
  that starts other flows, the run limit, a skippable approval, a worktree only when needed, and why a run started.
- **Only for dispatch:** reading the queue, the guard, the strip on the Backlog.

## Data Changes

- `.factory.toml [dispatch]`
  The project's limit, retries, kinds taken, and `auto_approve` (the highest level that may skip your design approval).
- `engine.toml`
  `max_parallel`: the machine's limit across projects.

## New Files

- `plugins/factory/sfactory/dispatch.py`, `dispatch_steps.py`: the queue, the guard, the two script steps.
- `plugins/factory/sdlc/flows/dispatch.json`, three blocks, the `triage-tasks` skill: the flow and its criteria.
- `engine/engine/handover.py`: lets a flow step start other flows.
- `tests/test_dispatch.py`, `tests/test_runlog.py`.

## Modified Files

- `engine/engine/activities/flows.py`, `workflows/flow.py`, `schedules.py`: wake-ups, one run at a time, the two events,
  the limit, the worktree on demand. The worktree change affects every flow.
- `plugins/factory/sfactory/flow.py`, `sdlc.py`, `runlog.py`: routed outcomes, a skippable approval, the limit.
- `plugins/factory/sdlc/flows/feature-delivery.json`: the design review says whether you need to see the design.
- `engine/engine/ops.py`: turning dispatch on wakes it at once, from the Desk and the command line.
- `engine/engine/desk/`: the Backlog strip, the page that turns dispatch on, "Approved automatically", why a run started.

The full list is the design's Files table.

## Key Decisions

- Why does pausing the flow's schedule also stop the events? One switch turns dispatch off.
- Why does a run waiting for you not count against the limit? With a limit of one, one unanswered approval would stop
  all work.
- Why never restart a run you stopped or rejected? It would undo your answer.
- What stops an endless loop? A task that fails twice in a row is held.
- Why judge twice, before the work and after the design? The design shows what the task really takes.

## Open Questions

- Which levels may skip your design approval? Recommended: simple and standard. This replaces "up to size M".
- A complex task whose kind has no design approval: use the main flow? Recommended: yes.
- One agent step to pick and judge? Recommended: one.
- A task that fails twice is held. The Backlog says so, but nobody is told. Recommended: alerts come with the support flow (#417).
- A setting for the 30 minute check? Recommended: no.
- Split into three tasks? Recommended: keep one.
- Waiting runs hold no place? Recommended: yes, they hold none.
- `quality-fix` always asks about its plan. Recommended: accept.
- A Desk form for the limits? Recommended: not now.
- This repo cannot take page looks yet. Recommended: accept here.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
