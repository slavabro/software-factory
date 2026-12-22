# Design: approve and walk away (milestone "Now · Approve and walk away", D-56 to D-62)

Status: designed 2026-12-19, simplified the same day (four tasks, not fourteen: the principal found it too much). Built: the Approved stage (#407) and the
dispatch flow (#415; where it differs from the sketch below: §2, "What was built"). The principal's ask: "I approve the task (not its design); I always have the
list of all tasks prioritised; an agent constantly takes from the approved list and runs it through the right flow; a
support agent goes over the flows, CI included, and gives L1 or L2 support or escalates to me; all of it for any
project". Builds on [backlog.md](backlog.md) (the tracker and the board), [../factory-sdlc.md](../factory-sdlc.md)
(flows) and [decisions.md](decisions.md) (what waits on the principal); finishes [end-to-end.md](end-to-end.md)'s
"the principal still types the first step".

## 0. The rule that shapes it

CLAUDE.md rule 9: the process is flows, the factory's code supplies the parts. So who picks, which flow fits and how
support triages are **agent or script steps in flows** the principal can open on the Desk, read (skill, model,
budget, instructions), change (a PR through `flow-apply`) and compose (flows call flows). Code owns only what must
never depend on a model's judgment: facts, guards and readers.

## 1. The board: one list, one new stage

```
 BACKLOG ─approve─▶ APPROVED · TO DO ─dispatch flow─▶ DESIGN ─▶ BUILD ─▶ LAND ─▶ DONE      DROPPED
 all open tasks     your order = the       the stages of whichever flow was chosen
 (the board's order) dispatcher's order     (◆ waiting on you, ■ stopped)
```

The backlog stays the one prioritised list. Approving a task moves it into **Approved · To do**; the top of that
stage is what runs next. The placement rule of [backlog.md](backlog.md) §2 gains one line: a run in flight puts the
card on its step's stage; **otherwise an approved task is Approved · To do**; otherwise by status. `approved` is a
fifth status (open, approved, in_progress, done, dropped), kept by the tracker like the others; the task has no new
field. No new page: the Backlog gets a status strip (dispatch on or off, "running 2 of 3", next up).

## 2. The flows

```
 you ──drag the card to Approved──▶ (a move, run as a flow like any other)
 DISPATCH flow (subject: the project; schedule + task.approved + run-ended events)
   look     script  reads the queue and the free capacity; nothing to do ends the run here (no model call)
   pick     AGENT   skill pick-task: from the eligible, ordered list, up to the free slots. Default the top;
                    may skip with a reason (two tasks touching the same area)
   check    script  guard: still eligible, within capacity, spend switch on. Refuses; never trusts the pick
   route    AGENT   skill route-task (hand-over): the flow bound to the kind, or another it may use
                    (quick, bug-fix …); records which and why; the principal can override
   start    flow    starts the chosen flow on the task (one run per task: the existing claim)
 DELIVERY flows (feature-delivery, quick-change, bug-fix …): the design approval's `asks` comes from the project's
 autonomy setting; the merge keeps its trust rule (D-7). A run that ends badly emits run.failed.
 SUPPORT (built: docs/factory-sdlc.md "Support"; design: docs/designs/417-…). Every signal (a run failed or stuck, a
 schedule paused, CI red, a pull request behind or in conflict, production) joins one case per cause; a sweep starts
 the flow the case needs next (support.due), in order, within a capacity; a clear signal closes it.
   support           no model: L1 does the known operation (resume the run or its schedules, release a hold, run CI
                     again, bring the branch up to date); L3 asks you, with the diagnosis and a recommendation
   support-diagnose  L2: a read-only AGENT triages, then finds the cause; the fix is filed as a task that waits
   support-sync      the operation for a branch: merge, resolve, gate, push to the same branch
   support-close     a case closed by hand
```

Every agent flow begins with a script `look` that ends the run when there is nothing to do (D-62), so ticks without
work cost nothing. A project replaces any of these flows by binding its own, as it does for `task.start`.

**What was built for DISPATCH (#415, [design](415-the-dispatch-flow-take-the-top-approved-task-and-run-it-with/design.md)).** Three steps, not
five: `look` (script) → `triage` (one agent step, skill `triage-tasks`, that picks and routes: one model call over a short list) →
`start` (script: the guard, then the hand-over). Events wake it (an approval, a task done, a run that ended or waits), with a check every
30 minutes behind them; it runs one at a time. The agent judges each task simple, standard or complex by written criteria and red flags; a
size is only a hint. The design approval is skipped by level (`[dispatch] auto_approve`), and only when the design review agrees.
A task that failed `max_failures` times in a row is held, with the reason on the Backlog; telling you is the support flow's (#417).
The switch is the flow's schedule: the Backlog's strip turns it on and off.

**Configure and see it.** Each step is on the Flows page with its skill and model. The numbers (runs at once per
project and per machine, interval, kinds the dispatcher may take, failures before a task is parked, support's
allowlist and auto-approve kinds) are settings kinds saved by `settings.change`. The words (how to pick, route and
triage) are skills and step instructions, so changing the policy is editing a skill, never code. What support may do is
`[support] operations`, each `auto`, `ask` or `off`.

## 3. What stays in code, and why

| Part | Why it is not a prompt |
|---|---|
| The queue read: the tasks in the Approved stage, in the board's order, minus any with a live run or an open blocker | one definition for the board and the dispatcher |
| The start guard: the claim, a slot ledger in the run log, the spend switch, the kind has a flow | the pick is a proposal; the guard has the last word |
| The hand-over primitive: a step names the flow that follows, from an allowed set; the engine starts it and records why | an engine capability a flow cannot build itself |
| The signals feed: stock first, debounce, once each, kept before sending (the `watch.py` rules) | agents must not poll |
| The CI provider port: failed-job logs and world-versus-code classification, trimmed by a script | no new credentials; contract tests |
| The case log: dedup, level, attempts, evidence, closes on clear | stops loops; one owner |
| The notification port (Desk, desktop; Telegram stays #107's) | delivery is a binding |

## 4. Decisions

| ID | Decision | Recommendation |
|---|---|---|
| D-56 | Approval: a status or a fact | Just a stage of the backlog, moved like any other (the principal, 2026-12-19: "let's not over engineer"); a fifth status, `approved`, kept by the tracker (a label on GitHub, the status the project names on Jira); no new field. Anyone who can run a task action may move a card there, agents included; the run records who |
| D-57 | Who picks and routes | Agent steps of the dispatch flow with default skills (take the top, its bound flow); guards in code check every pick |
| D-58 | The design approval under dispatch | A setting by kind and size: skipped up to a size (default S and M), asked above it or on a blocking review finding; the merge keeps D-7 |
| D-59 | Concurrency | `max_parallel` per project and per machine, default 1, from a minimal slot ledger (a slice of #154); the parallel task graph stays #148 |
| D-60 | Safety | Off until a project turns it on; the spend switch and budgets apply; a task failing N times (default 2) is parked and escalated; a kill switch on the Desk and CLI |
| D-61 | Support levels, written once for every project | L1 a known cause, an operation from a closed list, no model. L2 a read-only diagnosis; the fix is a task through the same queue and gates, never approved by support. L3 a decision to the principal. A case moves up only after the lower level is tried and recorded |
| D-62 | Idle cost | Every agent flow starts with a script `look` that ends the run when there is nothing to do |

## 5. The tasks (four, in order)

1. **Approved stage** (#407): the stage of the backlog between all open tasks and the flow stages. Dragging a card
   there is the whole of approving it; the order is the board's own; a fifth status, no new field, no rank machinery (the
   run already records who started it). An agent may move a card there too, through the same action.
2. **Dispatch flow** (#415): a flow that reads the Approved stage and starts the flow each task needs, within a
   capacity (runs at once) the principal sets; choosing the flow and how much a dispatched task asks you are its
   steps and settings. Reuses the start path, the claim and the flow-calling step; builds only what is missing.
3. **Support flow** (#417): watches runs and CI through the events and logs that exist; mends known causes (L1),
   diagnoses and files the fix as a task (L2), asks the principal (L3). Builds only what is missing.
4. **Prove it** (#420): approve tasks of three kinds and break things, on stand-ins in CI, then live.

## 6. Done when

On a project that turned it on, the principal approves tasks of three kinds and types nothing else; they run in the
order the principal set, within the capacity set; a transient CI failure mends itself; a code failure becomes a
diagnosed fix task; what support cannot fix reaches the principal once, with a recommendation.

## Out of scope

The parallel task graph (#148); Telegram and the chat window (#107); the product-side support module (#135).
