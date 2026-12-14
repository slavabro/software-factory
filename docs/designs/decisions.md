# Decisions: the one place a person's yes or no lives

Status: proposed; the build plan, revised after five reviews, is [decisions-module.md](decisions-module.md) (F-13, the decisions module). Principle 5 of the vision, "decisions arrive as decisions, one inbox,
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

## What FamilyOffice already does (the one working answer in our stack)

FamilyOffice's `common/models/decision_models.py` and `workflows/decisions/` are this design, built and in
production use: *"Decisions are workflows, not just database records."*

- **A workflow per decision** (`DecisionWorkflow`): long-running, waits for a person, `wait_condition` with a deadline
  (`timeout_days`), cancellation recorded as `CANCELLED`.
- **Validated Updates** (`approve`, `reject`, `rework`, `choose_option`, `supersede`, `complete`, `record_execution`),
  each with a validator that refuses an illegal move (`_require_pending`) and returns the post-state to the caller;
  signals of the same names kept as fire-and-forget aliases; queries for status, content, history; every handler
  idempotent.
- **A database row** (`HumanDecision`) written by activities as the queryable record behind the inbox and lists
  (`GET /decisions`, a `DecisionSummary` allowlist), the workflow being the writer: the row is a projection.
- **A closed set of statuses with a spec table** (`DECISION_STATUSES`: PENDING, APPROVED, REJECTED, REWORK, EXPIRED,
  EXECUTED, NO_ACTION, CANCELLED, SUPERSEDED, WITHHELD): what each means to readers (its outcome for a process step, whether
  it is open, whether it declined), pinned by a test; readers never branch on a status.
- **Who raised it** (`origin`: department, meeting, principal, chat, agent session, office), **what it decides**
  (`subject`, polymorphic `content`: actions, options, a memo *at a version*), **why** (`insight`), **what it belongs to**
  (`matter_id`, `process_workflow_id`).
- **One open proposal per topic** (`topic_key`: a newer proposal supersedes the pending one) and **a memory of "no"**
  (`kept_refusal`: exact or matching, so the same proposal is withheld instead of asked again).
- **A process step** (`decision` in a YAML process) that starts it as a child and maps its status to an outcome
  (`approved`, `rejected`, `rework`, `expired`, `no_action`, `superseded`, `withheld`).

What it lacks for the factory: it lives inside FamilyOffice (the factory cannot install it), it names no "who may answer"
beyond the API's login, it has no windows beyond the dashboard, and it is not about a PR, a release or a design.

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
- **search attributes** (`DecisionStatus`, `Project`, `Subject`, `AskedAt`) serve operations queries; the **inbox reads the
  store** (visibility is eventually consistent and expires with the namespace's retention, which the record must outlive).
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

## How other systems do it, and what we take

| System | The mechanism | What we take |
|---|---|---|
| **Temporal's approval pattern** | a timed wait for a Signal; approver, reason and time recorded; timeout to rejection or escalation | the shape, with Updates (validated, return the result), as FamilyOffice does |
| **Camunda 8** | a *user task* is an entity apart from the process: assignee, claim, complete, a lifecycle with events, its own API and Tasklist; job-worker tasks hide their lifecycle from the engine, so the docs advise keeping the lifecycle in the engine | a decision is an entity with a lifecycle, not a step's side effect; one API for every window |
| **AWS Step Functions** | `.waitForTaskToken`: the engine pauses and hands out a token; whoever holds it answers once | an answer is bound to one pending decision; a second answer finds it closed |
| **Azure Durable Functions** | wait for an external event raced against a durable timer; cancel the timer on answer | timeouts as timers in the workflow, never polling |
| **Airflow 3 HITL** | an `awaiting_input` task state; a validated form; the response stored with the task; a `response_timeout` with a default answer | a decision has a form; a default answer on expiry is a recorded answer |
| **LangGraph** | `interrupt()` saves state in a checkpointer; on resume the node re-runs from its start | durable pause and resume, kept at step boundaries so nothing re-runs |
| **GitHub environments** | required reviewers on a deployment, the approval kept with the deployment | who may answer, and the approval stays with what it approved |

Every one of them separates *the pending decision* from *the process waiting on it*, records who and when, and times out
by timer. None keeps the record in a file a step can edit.

## Slices

1. **Lift FamilyOffice's decisions into the runtime module** (F-13, modules.md): the model, the status spec table, the
   `DecisionWorkflow` with its Updates and validators, the activities behind ports (a store, a notifier, a clock), a
   conformance suite. FamilyOffice moves onto it in the same change, its tests and its Temporal tier unchanged.
2. **Add what the factory needs to the record**: the subject *at a version* (a head SHA, a content hash), who may
   answer, the window it came through, a projection into the factory's run log. Stored in the module's own store
   (Postgres for a product, the engine's database for the factory: the store is a port).
3. **Flows use it**: a human step starts a decision workflow and waits on it; `requires` and the `decision` input (#257)
   read it; the Desk's inbox and `factory inbox` read the projection.
4. **The merge gate and the rollout** ask the module (is there an `approved` decision for this PR at this head?); the
   `hold` label stays until a GitHub window exists, then becomes a mirror; the rollout signal stays as an alias.
5. **Windows**: Telegram, a PR review; mirrors (a label, a ticked box) written from the record.
6. **Agents ask**: `factory decision ask`, a step state "waiting on the decision", resume with the answer.

## Open questions

- **Version binding**: by content hash (exact, but a typo fix asks again) or by name with a "still approved?" check on
  change? Recommended: hash, with a one-click "re-approve unchanged meaning" for a reviewer.
- **Who may answer**: only the principal today. Delegation (a second approver, a role) is in the record from day one
  but off by default.
- **Expiry**: no default expiry for a design or a merge; a production wave expires, because the world it was approved
  for does.
- **Retention**: the record outlives the workflow's history; the projection keeps it.
