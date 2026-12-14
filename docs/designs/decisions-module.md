# Design: the decisions module (the lift, then the factory)

Status: revised after five independent reviews (Temporal replay, module layering, migration safety, the factory's own
consumers, authority and security; the log is at the end). Builds [decisions.md](decisions.md) (what and why) on the module
contract ([modules.md](modules.md)). The source is FamilyOffice's decision subsystem (`common/models/decision_models.py`,
`common/data/decision_data.py`, `workflows/decisions/`, the YAML `decision` step): about 3,400 lines and 70 tests, in
production.

## 0. The shape of the work

**The module is generic.** The factory is not aware of any product it manages, and neither is its runtime: nothing in
`factory_runtime/decisions/` (code, comments, tests, fixtures) names a product or its domain. What a product brings, it
brings through two open seams. *Fields*: the models that cross the workflow and the store allow extra fields
(`extra="allow"`), kept as given through the input, an action, the content and the stored record, so a product's own
link or reference rides along and a recorded history that carries one still builds; the product types them in a
subclass. *Conventions*: the origin a process stands for (`origin_for(metadata)`), what an action is called and what it
applies to (`ActionCatalog`), how a write happens (the store), how an action runs (the executor). The first adopter is
named in this document as an example only.

Two things are being done and they must not be mixed in one change:

1. **The lift** (§1 to §6): move FamilyOffice's decision workflow into `factory_runtime.decisions`, **byte-compatible and
   behaviour-neutral**. No new field, no new command, no changed command order. FamilyOffice behaves exactly as before.
2. **The extensions** (§7 to §9): the additions the factory needs (outcomes per decision, version binding, identity,
   session runs, the engine's store), each a separate additive change on top of a module that has already soaked.

A running decision can wait weeks. Anything that changes what a recorded history means can strand it. So the lift is
proved against recorded histories before it moves, and the extensions come after.

## 1. What must never change

| Frozen | How it is held |
|---|---|
| the workflow type `DecisionWorkflow` | `@workflow.defn(name="DecisionWorkflow")`, explicit |
| all 13 handler names (update, signal and query forms: `approve`, `reject`, `rework`, `complete`, `choose_option`, `supersede`, `record_execution[_bulk]`, `skip_action[_bulk]`, `get_status`, `get_actions`, `get_content`, `get_summary`, `get_signal_history`) | every decorator carries `name=`; a test reads them with `WorkerDefinition.handlers` (replay_check cannot see queries) |
| the activities the **module registers** (`resolve_decision_defaults_activity`, `persist_decision_activity`, `update_decision_status_activity`, `find_refusal_activity`, `supersede_topic_decision_activity`, `execute_batch_internal_actions_activity`, `process_external_execution_activity`, `process_bulk_external_executions_activity`) | `@activity.defn(name=…)` on methods of one class; names, argument and result shapes frozen |
| the **host activities** the workflow calls by name and the product keeps (`send_notification_activity`, `emit_changes_activity`; FamilyOffice-only: `supersede_matter_decisions_activity`, `execute_internal_action_activity`) | listed as external activity names for `replay_check`; the module never registers them |
| `REFUSAL_CHECK_PATCH = "decision-refusal-check"` and `CANCEL_SETTLE_PATCH = "decision-cancel-settle"`, their exact guard expressions and positions | kept until `patch_report` says `can_remove` |
| the command order of `run()`: defaults, refusal check, persist, notify, wait, persist, actions, drain | the run loop is copied verbatim (§3) |
| the `DecisionWorkflowInput` / `Result` JSON: field names, the string forms of enum values, every default | a new field is optional with a neutral default; an old field is read forever; `run` and `__init__` keep `Dict[str, Any]` |
| workflow-id formats (`decision-{origin}-{process}-{uid}`, the meeting and matter forms), the visibility query `WorkflowType = 'DecisionWorkflow'` | tests; `DecisionWorkflow.__name__` stays |
| the table `human_decisions`, its constraint names, its seven inbound foreign keys, its migrations | the product owns the schema; **the module ships no DDL** |
| the task queue rule: a child runs on its parent's queue | one registration helper, tested for every queue a product runs processes on |

## 2. What the evidence is, and what is missing (corrected)

The first draft said FamilyOffice's six golden decision runs replay the workflow. They do not: they are histories of the
three *process* workflows with `DecisionWorkflow` stubbed as a child (`GoldenDecisionWorkflow`); they guard the YAML
`decision` step. The only recorded `DecisionWorkflow` history is `decision_pre_refusal_check.json` (one reject, no
patch marker). The other 70 tests run live and replay nothing.

So **step 0 is to build the missing proof, before any code moves**: record real `DecisionWorkflow` histories from
FamilyOffice's own Temporal test environment, one per path (approve; approve with an internal batch and `emit_changes`;
approve with an external action, `record_execution`, skip, and both bulk forms; flexible and wait-all completion; reject
with and without a kept refusal; rework; choose_option; supersede by topic and by matter; withheld; expiry; cancel; the
no-action path; an update delivered in the first task), with the refusal patch marker both present and absent; plus two or
three redacted histories from the production namespace. They replay through `factory_runtime.temporal.replay_check` in the
module's CI and in FamilyOffice's, and the six process goldens stay where they are as the guard for the step.

## 3. Core, ports, and what stays

**Core** (`factory_runtime/decisions/core/`, standard library and pydantic only, **naming no product's domain**): the status spec
table, `CompletionMode`, `ExecutionMode`, `DecisionAction`, `DecisionContent`, the signal payloads, the input and result models, the step shape
(`check_decision_step`), `generate_decision_workflow_id`, the notification link as a **pure function with a template**
(the workflow cannot call a port), and the pure rules the workflow already has: the guard table (which update is legal in
which status), `apply_verdict`, the completion predicates, and the **refusal matcher** (generic text canonicalisation;
only the lookup of an action's description is a port).

**Deliberately not core:** the run loop. The 1,000-line `run()` with its patch gate, fixed deadline, `_needs_persist`,
handler lock, shielded persist on cancel and `all_handlers_finished` drain is exactly what replay pins, and
`modules.md`'s "next actions" interpreter would rewrite it. It is copied verbatim into `bindings/temporal`, and refactored
later, if ever, under the recorded histories and a differential test that replays old and new code over each history
and compares command sequences. A recorded deviation from `modules.md` §3.

**Ports**, all plain synchronous `Protocol`s (the activities call them with `to_thread`; the batch activity stays a sync
`def` on the executor thread pool so heartbeats keep flowing):

| Port | Contract |
|---|---|
| `DecisionStore` | `create` (idempotent on workflow id); **one** `record(ref, status, comment, decided_at, executed_at, actions, chosen_option, kept_refusal)` that merges content inside the adapter's own transaction; `get`; `find(DecisionFilter)`; `kept_refusals`; `lift`. Errors are core types (`DecisionNotFound`, `ReferenceNotFound`, `StateConflict`) the adapter maps its own onto, so retry behaviour does not depend on a product's exception classes. Side effects of a write (the docket following a decision, notes settled) are the adapter's, in its transaction. |
| `ActionExecutor` | `run_internal(actions, run: ExecutionRun(workflow_id, origin, heartbeat))`, `after_external(action, result)`. The shared-resource phases (load once, save once) live in the product's adapter. `ExecutionMode` moves to core, so the product's registry imports it from the module: the layering inversion is gone. |
| `ActionCatalog` | `describe(action_type)` and `may_be_withheld(origin)`, feeding the core's refusal matcher. |

Plus `DecisionDefaults`, a value object (timeouts and the completion mode) returned by `resolve_decision_defaults_activity`
exactly as today, and a `client` argument to the activities (a callable returning a Temporal client) for the supersede
fan-out, a binding argument, not a core port. **Not ports:** `Notifier` (a host activity called by name with today's
payload), `Linker` (a pure core function), `OriginCodec` (the views' business, deferred), `RefusalPolicy` (split above).

**Stays in the product** (the first adopter's list, as the example): the record a decision follows (its `matter_id` and the
code that moves a matter when a decision is written, in the store adapter's transaction), the document a decision presents
(`memo`), its operations and the context they are handed, its origin vocabulary and views, its API routes (until §6, step
3e), its dashboard, its table and migrations. Its typed fields are subclasses of the module's models: an action with
`lot_selection`, a content with `memo`, an input with `matter_id`; the module's open `extra="allow"` carries them through
the workflow, the persist activity (which hands every field the module does not know to the store, as extras) and a
recorded history unchanged.

**Package:**

```
factory_runtime/decisions/
├── __init__.py            empty (the sandbox imports parent packages: no eager imports anywhere above core)
├── core/                  no framework; PASSTHROUGH_MODULES = ("factory_runtime.decisions.core",)
├── ports.py               the three Protocols
├── bindings/temporal/     workflow.py (imports core and temporalio only), activities.py (class DecisionActivities), step.py
└── testing/               fakes, the store conformance cases, the recorded histories (neutral action types)
```

No `fastapi/` and no store binding in slice 1: a product keeps its table; the engine's own store lives in the engine
(§9). The module's extras are `factory-runtime[decisions]` (pydantic) and `[temporal]`.

## 4. Proof gates (what "unchanged" means)

- **CI of the module:** every recorded history replays; a differential test over each history; the frozen-names test;
  a load of the workflow under `build_workflow_runner` with `STRICT_IMPORT_POLICY` that fails on any warning; the store
  conformance cases against a fake; a test that `import factory_runtime.decisions.core` works with no `temporalio`,
  `sqlalchemy` or `common` importable; mypy.
- **Contract check (F-43, minimal):** one stdlib test, `runtime/tests/test_module_contract.py`, walking `ast`: `core`,
  `ports.py` and `events.py` import only the standard library, pydantic and their own core; bindings import core, never
  the reverse; no module imports another except `factory_runtime.temporal` and the process module's public step-type API
  (the exception `modules.md` §3 needs and does not state); no read of `os.environ` or a product's settings in core. It
  applies to packages that have a `core/`; the older `process`, `temporal` and `testing` are listed as exempt, visibly.
- **FamilyOffice (step 3):** its tests run **byte-identical** (`git diff --stat -- tests` is empty in the switch PR);
  the whole standalone, temporal and database tiers; `make drift-check`; the six process goldens; an in-flight test
  (start decisions on the old code, swap the worker, send updates, finish them); a snapshot of `GET /decisions` JSON before
  and after; a test that the shim exports a superset of every name FamilyOffice imports today (generated from
  `git grep` over its 138 importing files); a contract test of the module's column and constraint expectations against
  the real schema in the database tier; the unchanged workforce files.
- **Operational:** `factory_runtime.temporal.replay_check` against the live namespace's open runs, before the deploy
  and before any rollback, with FamilyOffice's `replay_check` set to `enforce` for the release.

## 5. The order of the moves

0. **Record the histories** (§2), in FamilyOffice, tests only.
1. **Contract tooling**, in the factory (§4). Independent of the rest.
2. **Add the module**, copy not move; FamilyOffice untouched, no pin change. Its own CI green, including the replays.
3. **Switch FamilyOffice**, branch by abstraction, each its own PR, each revertable alone, all behaviour-neutral:
   - 3a: seams inside FamilyOffice around the existing code (an adapter over `decision_data`, over the registry); no
     workflow change; replayed against the histories.
   - 3b: the models: the product's `decision_models.py` re-exports the module's and **subclasses** `DecisionAction`,
     `ActionsDecisionContent`, `DecisionWorkflowInput` and `HumanDecision*` to add its typed fields (so its JSON is
     byte-identical to what it records today, `matter_id: null` and `memo: null` included), and its `MemoRef` is the
     one class its subclass uses; the status spec's flag `awaiting_principal` is `awaiting_person` in the module, renamed
     at the product's call sites; the pin bumped in its own preparatory PR so tool drift is isolated.
   - 3c: the workflow and activities, registered by the same worker, with the module's passthrough in
     `WORKFLOW_PASSTHROUGH_MODULES`; `workflows/decisions/` keeps its import paths (lazy exports) and
     `workforce_tracker.py`, `definition.py` and the router stay untouched.
   - 3d: the YAML step: `decision_step` re-exported (the same object), shape and check imported from core,
     `PROCESS_STEP_SHAPES` unchanged in identity.
   - 3e: the API router moves later, in its own PR, with the authentication hook (§8).
4. **Delete the copies** only after step 3 has soaked longer than the longest open decision (computed from the namespace,
   not "one deploy"), with the git tag `pre-decisions-module` and a rollback replay (new code reads old histories, old
   code reads new-module histories). Until then a test compares the two copies' public surface and FamilyOffice's copy is
   frozen.

Two worker versions share a queue only if a product deploys that way; FamilyOffice recreates one container, so forward
replay is what matters, but the freeze list keeps both directions safe. Step 3 is expected to take two or more
factory-fix-merge-repin cycles; each bumps the runtime version.

## 6. After the lift: one record serves everyone (slices 2 and on)

Each is a separate, additive change, behind the proof of §4, and none touches a running decision's meaning.

**6.1 Outcomes belong to the decision.** Split the lifecycle state (pending, answered, expired, withdrawn, superseded,
plus FamilyOffice's cancelled and withheld) from the verdict. A decision declares its `options` (FamilyOffice:
approve/reject/rework; the factory: approved/changes/rejected), and a spec table maps each to `approves`, `declines` or
`reopens`. Readers (the gate, trust, `production_refusal`, a flow) branch on those flags, never on a string.
`rework` and `changes` are one verdict with two names, mapped where the flow reads it. An outcome that is an expiry
**never approves**; a late answer to an expired decision is refused and asked again. A form (the boxes to tick) is frozen
into the record at ask time, and "an approving verdict needs every required box ticked" is a validator rule.

**6.2 Identity and authority.** *Windows prove who; the workflow proves it was proved.*
- The authenticated edge yields a `Principal{id, kind: person|policy|script|agent, via}`; nothing in a payload is
  believed. Only a `person` may carry an approving verdict. Policy answers (`asks = never`, a trusted step) are recorded
  with `how = policy` and never count as a person's yes or toward trust; production and merge decisions require
  `how = person`.
- Temporal Updates carry no caller identity, and Temporal access is total authority. So the API signs a short-lived
  `AnswerProof` (HMAC over decision id, run id, outcome, version, principal, via, nonce, expiry) with a key the workflow
  obtains from the defaults activity, never from a payload or history, and the update validator verifies it. The proof's
  key id is recorded. The agent's sandbox has no route to Temporal (not in `domains`; tested).
- A step's agent gets a distinct `agent` token and never the person's; the person's token paths are hidden from the sandbox;
  a `decide` scope exists only for person windows. `inside_step` stays as defence in depth, not the boundary.
- Replays: an answer binds to decision id, run id, version and a nonce consumed once; `update_id` deduplicates; a second
  answer after close returns the recorded one, never a second effect.
- `origin` is set by the server from the principal's kind. A decision an agent asks carries an immutable
  `asked_by{agent, run, step}` shown in every window; an agent may ask only question types its flow declares, bounded in
  count and rate, never one about a merge, a release or a design; `decide` and `approve` are never proposable by an agent.
- A kept refusal is created and lifted only by a person, is scoped by project and subject kind, may expire, records who and
  when, never withholds a production or merge decision, and a withheld proposal still appears in the inbox ("withheld by
  an earlier no, lift?").
- Windows, each with its proof: Desk (session or person token); CLI (person token); Telegram (a bound chat plus a
  per-decision confirm code); a PR review (the review's author equals the bound login, state approved, `commit_id` equals
  the version); chat and any LLM tool route are **never** answerers (a chat reply is read by the agent itself) or go through
  a human confirm page.
- FamilyOffice's `/decisions/*` has **no authentication today** (CORS only; the network is the boundary). The router
  factory takes a required `Authenticator` and fails at start without one; FamilyOffice supplies a real one in step 3e,
  and reads are authenticated and scoped by project too.

**6.3 Version binding.** The asker (a gate, a flow) computes the subject's version: a merge is (repo, PR, head SHA, base
SHA); a design is the hash of the exact bytes shown, and the window renders from the stored evidence. The answer carries
the version the window displayed. Two checks, both required: the service refuses it against the projection before the
update; the validator refuses what the workflow itself knows (`for_version` differs from the version it was started with).
A changed subject is `supersede(subject, new_version)`, driven by the asker; the old decision is closed with a reason, never
mutated. "Re-approve, unchanged meaning" shows the real diff and is a **new** decision (`via = reapprove`, both versions, the
diff hash), never available for production waves.

**6.4 Audit.** The append-only record in the store is the audit, not Temporal's history (namespace retention is days):
asked, shown (by evidence hash), reminded, answered, expired, superseded, withdrawn, refusal kept or lifted, mirror
written, policy-answered, each with who, kind, via, when, version and request id, hash-chained; retention in years for
merge, release and design decisions; teardown of a project deletes no decision rows. The store port splits into a writer
(activities; an answered row cannot change) and a reader (the API), with separate grants.

## 7. The factory as consumer

- **A flow's human step.** `FlowWorkflow` keeps ending at a human step (the run waits in the inbox, holding nothing open;
  the answer starts a new workflow, `trigger = answer`). At that point an activity *creates* the decision
  (`refs = {run, step, attempt}`), and `decision.answered` starts the answer flow by the existing idempotent id. **No flow
  workflow code changes**: the activities `flow_wait` and `flow_answer` do. (The earlier "starts it as a child and
  awaits it" is withdrawn: it would hold a workflow open for days.)
- **Session runs have no Temporal.** `/factory:run` and `factory inbox` work on a laptop with no engine. The core lifecycle
  (the guard table, `apply_verdict`, the spec) is also served by a Temporal-free local binding over the run-log store; a
  session run's human step is a decision in the same store, with no timers. The record stays one.
- **The store.** The factory's own store is the module's table in the engine's SQLite (one schema contract, migrations
  owned by the engine, passing the same conformance cases as a product's), not a second projection of the run log: the
  run log's `steps` rows keep the decision id and a denormalised result, written once by a single projector. The **inbox
  reads the store** (open decisions by state, project, asked time); search attributes serve operations queries only.
- **Trust (D-7, D-8)** stays a consumer: it reads past decisions by (project, step) and counts only `how = person`
  answers that were approved as is; the module has no notion of trust.
- **The merge gate** is a stdlib script that cannot import the module. It asks one read command
  (`factory decision check --subject pr:N --version SHA`, exit code) and a required status check, `factory/decision`,
  set per head SHA by the engine's GitHub app (a new commit resets it; the agent has no token for it), which also closes
  the `gh api … -f state=success` hole in the deny list. The `hold` label keeps its meaning until a GitHub window exists;
  it is then a mirror, and the gate fails closed when a mirror and the record disagree.
- **Rollout.** A wave is a decision (subject = environment and wave, version = release and wave; expiry = today's
  seven days). The rollout workflow awaits it behind `workflow.patched`, and the old `approve` signal stays as an alias for
  running rollouts. A rollout a person started carries the first wave's yes as a person-made record.
- **Agents asking** (last): `factory decision ask` runs in the sandbox (it is outward, allowed, never an answerer); the step
  ends in a `waiting` result and the flow restarts it with the answer as an input; `requires` and the `decision` input
  (#257) name a decision id as well as a step id.

## 8. Slices, in order

0 record histories · 1 contract tooling · 2 add the module · 3 switch FamilyOffice (3a to 3e) · 4 delete the copies ·
5 outcomes per decision, identity and proof, version binding, audit (§6) · 6 the local binding and the engine's store,
the human-step handoff, the inbox from the store (§7) · 7 the gate and the rollout · 8 windows and mirrors ·
9 agents ask.

## 9. Open questions (for the principal)

- Hash or name for version binding (recommended: hash, with the reviewed re-approve above).
- Principal-only answering by default, delegation recorded as a decision and off.
- Production waves expire; designs and merges do not.
- Whether the human-step handoff (§7) may change `flow_wait` and `flow_answer` now or waits for slice 6 (recommended: waits).

## The cancel race, found while testing the lift and fixed after it

**What it was.** A cancel that reached a decision at the instant one of its activities was being scheduled or resolved (its
first write or notification, or the write that records an approval) wedged the run. The workflow cancelled the activity;
the server refused (`ACTIVITY_UNKNOWN`); the workflow task failed and was retried for ever, and the decision never
recorded `CANCELLED`. The timing window was a few milliseconds wide and moved with machine speed: in the module's own
tests a cancel 10 ms after start wedged, one at 5 or 20 ms did not.

**The rule that fixes it, for every activity of the workflow, not one call:** a decision that is cancelled does not
cancel the activity in flight. The activity runs to its end; `run()` then settles (waits for what is in flight, without
cancelling it), adopts a persist that finished while the cancel was being delivered (the row exists even though the code
that awaited it never saw the result), and writes `CANCELLED` last. So no write is lost, none lands after it, and the
server is never asked to cancel an activity it has already resolved. All nine activity calls go through one helper
(`_call`), so a future activity gets the behaviour without anyone remembering it.

**Why it replays.** The new path is behind `workflow.patched("decision-cancel-settle")`, decided at the first call. A
history recorded before it has no marker, `patched` answers False, and the old calls run exactly as recorded: the 21
recorded histories (including a cancel) still replay unchanged. A history recorded after it carries the marker; three
are recorded (`settle_*`): a normal approval, a cancel while the approval is written, a cancel 10 ms after start. A run
that is **already wedged is not released** by this change: it has no marker, so it takes the old path that wedged, and the
Replayer cannot see the server's refusal. It needs a terminate or a reset. The patch id stays until `patch_report` says
`can_remove`.

**What changes for a cancelled decision, said plainly.**
- *Latency.* A cancel no longer interrupts an activity in flight, so it takes effect when that activity ends: bounded by
  the activity's own timeouts and retries (a status write is at most 30 s per attempt; the batch of internal actions 30 s
  per action, 3 attempts). A hung activity without a heartbeat delays the cancel to its start-to-close timeout.
- *Side effects.* A batch of internal actions running when the cancel arrives now finishes and its actions are applied;
  their statuses are not recorded, because the row ends CANCELLED. Before, the cancel interrupted the wait, the error was
  caught and the actions were marked failed. Cancelling mid-batch is rare; cancelling the activity is what wedged runs.
- *Order.* CANCELLED is the last write the workflow makes: the cancel path waits for what is in flight, then writes. It
  rests on the order the SDK runs callbacks in, which the tests exercise; the types do not enforce it. As before this change,
  `all_handlers_finished` is not awaited on the cancel path.
- *Rollback.* A history recorded with the new marker cannot replay on code without it (`TMPRL1100`: a non-deprecated
  patch marker with no matching change). Runs that started on a worker with the patch stay on workers that have it: the
  rule for any `patched` change.

## Review log

Five reviewers, each a different lens. What changed because of them:
- **Replay:** the goldens do not exercise the real workflow (§2); pin every name, split module-registered from host
  activities (§1); the sandbox passthrough and empty package inits; a product's own fields ride as extras (`extra="allow"`) instead of named fields;
  the patch guard and command order are untouchable; a pure-core rewrite of `run()` is out of slice 1.
- **Layering:** four ports (three, plus a value) instead of seven; the store write is one operation with a core error
  contract; sync ports; `ExecutionMode` to core; the matcher into core; no `Linker`/`OriginCodec`/`Notifier` ports; the
  module imports the process module only through its step-type API; the contract check as one `ast` test.
- **Migration:** branch by abstraction in four PRs; byte-identical tests; real schema contract test; enforce the replay
  check; soak by the longest open decision; rollback tag and both-direction replay; the pin in its own PR.
- **Factory consumers:** the human-step handoff keeps the flow workflow unchanged; session runs need a Temporal-free
  binding; outcomes per decision with `approves/declines/reopens`; forms in the record; trust as a consumer; the inbox from
  the store; the gate by a read command; rollout behind a patch.
- **Authority:** identity at the authenticated edge plus a signed proof the workflow verifies (§6.2); agent tokens;
  server-set origin and `asked_by`; version binding by the asker with two checks; no default-approve expiry; refusals
  person-only and visible; mirrors never trusted; append-only hash-chained audit; FamilyOffice's unauthenticated API.
