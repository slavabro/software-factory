# Decisions: the one place a person's yes or no lives

Status: proposed (F-13, the decisions module). Principle 5 of the vision, "decisions arrive as decisions, one inbox,
answered from any window", written down as a design.

## The problem

A person's decision is stored in seven places today, each with its own reader and its own rules:

| Where | What it records | Who can read it |
|---|---|---|
| A flow's human step | the outcome, in the run log | the Desk, `factory inbox`; no later step (until #257) |
| `- [x] Approved` in REVIEW.md | the design gate's yes, copied by hand | a script; an agent can edit it |
| The `hold` label on a PR | "the principal has not decided" | the merge gate |
| The rollout workflow's `approve` signal | a production wave's yes | that workflow only |
| The runtime process engine's `approval` step | a FamilyOffice process pause | that product only |
| The spend switch, trust ("until trusted") | standing decisions, as settings | the engine |
| A chat message | anything said in a session | nothing |

Each re-solves who may answer, what is shown, how long it waits and what a "no" does. Each loses something the others
keep: the label has no author, the checkbox no time, the signal no inbox. A person looking for "what is waiting on me"
has to ask each of them, and the first end-to-end run showed the cost: the gate said yes and the next step could not
see it.

## The principle

**A decision is a record with one owner. A checkbox, a label, a button and a chat reply are windows onto it; a step
that needs it is a consumer of it. Nothing else stores it.**

## The record

One append-only record per question:

- **what**: the question, the options (outcomes), the recommendation and its reason; the evidence shown (files, the PR,
  the run), each by content hash.
- **about**: the project, and the subject (a run's step, a PR, a release wave, a task) *at a version*: the head SHA, the
  design's hash. An answer is for that version; a changed subject makes the decision stale and asks again.
- **who may answer**: a person, a role, or "anyone with the token"; a flow step, a script or an agent never can (the
  rule the flows already keep, `flow.inside_step`, moves here, once).
- **state**: `pending` → `answered` | `expired` | `withdrawn` | `superseded`.
- **the answer**: outcome, the form's ticks, a note, who, through which window, when, and the version it was given for.
- **how it was made**: by a person, or by policy (`asks = never`, a trusted step, a standing rule): still a decision
  record with `who = policy`, so the audit is complete and the trust streak counts from the same data.

## Where Temporal fits

Temporal is the right owner of the *waiting*; the record is what the waiting produces. Each decision is a small
workflow, `decision/<project>/<id>`:

- it starts when something asks, and waits (`wait_condition` with a deadline) for one **Update**, `answer`. An Update, not
  a Signal: its validator refuses a wrong outcome, an unauthorised caller, a stale version or an already-answered
  decision, and it returns the recorded decision to the window that sent it, so no window ever shows a yes that was not
  taken.
- **timers** do reminders, escalation (to a second person or channel) and expiry, as ordinary workflow code; nothing
  polls.
- **search attributes** (`DecisionStatus`, `Project`, `Subject`, `AskedAt`) make the inbox a visibility query across
  every project, with no table of its own to keep in step.
- its **history is the audit**: who asked, who was reminded, who answered.
- the asker (a flow step, a rollout wave, the merge gate, a script) either awaits it as a child workflow or just
  receives the module's event, `decision.answered` (modules emit events and never call each other, modules.md).
- the run log keeps a **projection** (what the Desk and `factory brief` read, as runs already are), never a second
  source.

The run log alone cannot be the owner: it is per run, has no timers, and a merge gate or a rollout is not a run. A
database table with signals would hold the waiting twice, in Temporal and beside it. A workflow per decision costs one
more workflow, and thousands are cheap.

## Windows and consumers

Every window calls one API: `answer(decision, outcome, note, ticks, version)`. The Desk's inbox, `factory inbox`,
Telegram, the chat window and a PR review are the same call with a different `via`. A window may *mirror* the state
(the `hold` label on a PR, a ticked box in REVIEW.md) so people see it where they work; a mirror is written from the
record and read by no logic.

Consumers read the record: `requires` and the `decision` input (#257), the merge gate asking "is there an `approved`
decision for this PR at this head?", `decision.answered` events starting flows. No consumer reads a window.

## Policy and agents

*Whether* a person is needed is one function at the request (`asks`: always, never, until trusted; a risk rule; the
production checkpoint) that returns either "ask" or an automatic answer recorded as a decision. An agent that needs a
person's input asks through `factory decision ask` (an outward command, allowed in the sandbox), its step ends
"waiting on the decision", and the flow starts it again with the answer as an input. Resuming at step granularity
avoids the replay-on-resume hazards of an interrupt inside a running graph (LangGraph, see below).

## Shape, per the module contract (modules.md)

A framework-free **core** (the model, the state machine, the policy, ports for the clock, notifications and the
projection); a **Temporal binding** (the workflow, its Update and timers, the search attributes); a **conformance
suite** every binding passes. FamilyOffice installs the same module and drops its own `approval` pause step.

## How others do it, and what we take

- **Temporal's approval pattern**: a timed wait for a Signal, the approver's identity, reason and time recorded, a
  timeout path to rejection or escalation. We take it and use an Update, which is validated and answers the caller.
- **LangGraph**: `interrupt()` saves state in a checkpointer and resumes when told; the node re-runs from its start on
  resume. We take durable pause and resume, and keep it at step boundaries so nothing re-runs.
- **GitHub environments**: required reviewers on a deployment. We take the shape (a gate that names who may approve and
  keeps the approval with the deployment) and bind every approval to the version it was given for.
- **Camunda user tasks** (not researched here): a task is an entity with an assignee and a form, separate from the process
  that waits on it. The same split.

## Slices

1. The core: model, state machine, policy, ports, fake adapters, conformance tests. No behaviour change.
2. The Temporal binding: the workflow, the Update and its validator, timers, search attributes; projection into the run
   log. The Desk and `factory inbox` read the projection.
3. Flows' human steps become decision requests; `requires` and the `decision` input read the module (#257's API stays).
4. The rollout approval and the merge gate move: the gate asks the module about (PR, head SHA); the `hold` label becomes
   a mirror.
5. Windows: Telegram, a PR review, the mirrors (label, checkbox) written from the record.
6. Agents ask: `factory decision ask`, "waiting on the decision" as a step state, resume with the answer.
7. FamilyOffice installs the module and drops its `approval` step.

## Open questions

- **Version binding**: by content hash (exact, but a typo fix asks again) or by name with a "still approved?" check on
  change? Recommended: hash, with a one-click "re-approve unchanged meaning" for a reviewer.
- **Who may answer**: only the principal today. Delegation (a second approver, a role) is in the record from day one
  but off by default.
- **Expiry**: no default expiry for a design or a merge; a production wave expires, because the world it was approved
  for does.
- **Retention**: the record outlives the workflow's history; the projection keeps it.
