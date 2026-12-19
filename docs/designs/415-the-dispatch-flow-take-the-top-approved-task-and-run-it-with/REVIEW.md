# Review: #415 — The dispatch flow: take the top approved task and run it

**Design:** [design.md](design.md)

## What This Does

You approve tasks and walk away. Dispatch is an ordinary flow, run on Temporal like every other.

- **It starts on events, not on a 10 minute poll:** a task is approved, a blocker is done, or a task's run ends or waits
  for you. A check every 30 minutes catches anything an event missed.
- **One dispatch runs at a time.** Ten approvals in a row make one run and one more, not ten.
- **An agent judges each task it takes,** reading the task and the code: simple, standard or complex, and the red flags.
  Size is only a hint.
- It is off until you turn it on from the Backlog, and off again in one click.

## The entire flow

```
 task approved │ blocker done │ a run ended or waits for you │ every 30 min │ "Dispatch now"
                                        │
 DISPATCH   look (script) ─▶ triage (agent) ─▶ start (script: guard)
              └ nothing to do: end, no model call      │
                                                       ▼  same action as the Start button
 simple             quick-change:      design → build → checks → code review → PR
 standard, complex  feature-delivery:  design → design review → report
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
| simple | one local change, a clear ask, easy to prove | no (quick change has none) |
| standard | a known pattern over a few files, no red flag | skipped if the design review agrees |
| complex | any red flag, new structure, or several areas | yes |

Red flags: stored data, a public interface, security, money, hard to undo, a decision that is yours. The criteria are
words in a skill (`triage-tasks`) you can edit. Code only holds the ceiling: a flag means complex. You approve every
merge.

## Is this the best practice

Yes: events for speed, a slow check as a safety net, one decider at a time, and the limit enforced where a run is
recorded. The run limit was not the reason for polling. A freed place is itself an event. The old design polled only
because two events could start two dispatchers, which this one prevents.

## Flow or new code

- **In the flow and its words (you can change them):** when it wakes, its steps, how a task is judged and routed, when
  the design review lets a design through.
- **New engine parts any flow can use:** one run at a time with wake-ups, "a run ended" and "a run waits" events, a step
  that starts other flows, the run limit, a skippable approval, a worktree only when needed.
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
- `engine/engine/desk/`: the Backlog strip, the page that turns dispatch on, "Approved automatically".

The full list is the design's Files table.

## Key Decisions

- Why does pausing the flow's schedule also stop the events? One switch turns dispatch off.
- Why does a run waiting for you not count against the limit? With a limit of one, one unanswered approval would stop
  all work.
- Why never restart a run you stopped or rejected? It would undo your answer.
- Why judge twice, before the work and after the design? The design shows what the task really takes.

## Open Questions

- Which levels may skip your design approval? Recommended: simple and standard. This replaces "up to size M".
- One agent step to pick and judge? Recommended: one.
- A task that fails twice is held, and nobody is told. Recommended: alerts come with the support flow (#417).
- A setting for the 30 minute check? Recommended: no.
- Split into three tasks? Recommended: keep one.
- Waiting runs hold no place? Recommended: yes, they hold none.
- `quality-fix` always asks about its plan. Recommended: accept.
- A Desk form for the limits? Recommended: not now.
- This repo cannot take page looks yet. Recommended: accept here.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
