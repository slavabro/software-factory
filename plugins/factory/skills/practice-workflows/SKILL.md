---
name: practice-workflows
description: "Best practice for replay-based durable-execution engines (Temporal-style): determinism, effects in activities, idempotency, timeouts, human input, versioning. Use when designing or changing a workflow, activity, schedule or worker."
metadata:
  department: design
---

# Workflows practice

This practice is for replay-based engines (Temporal-style); other engines (task-graph schedulers) get their own practice. The reviewer reads `references/checks.md` (its test is `references/fixture.md`); the project's addendum under "In this project" is shown by `factory practices show workflows`.

## Digest

- workflows.deterministic: workflow code is a pure function of its input and recorded history, so it never reads the clock, randomness, generated ids, environment, files, network or mutable globals except through the engine's replay-safe calls.
- workflows.effects-in-activities: every effect (network, database, file, model call, notification) runs in an activity, never inline in workflow code; a model call in an activity goes through the model gateway service, not a provider SDK in the worker.
- workflows.config-at-start: configuration reaches a workflow through its input or an activity whose result is recorded, never read live from settings in workflow code.
- workflows.one-input: a workflow, activity and message handler each take one object, so fields can be added without breaking open executions.
- workflows.idempotent-activities: an activity with an effect is safe to run twice, using an idempotency key derived from the run and step (never the attempt number) or a check-then-act on the target.
- workflows.timeouts: every activity has a bounded retry policy and a liveness bound (a heartbeat timeout it is beaten for while it runs, or a per-attempt timeout), set once for every call (a worker interceptor) or on each call; never a guess of how long the work takes.
- workflows.error-classes: a permanent failure (bad input, rejected, not found) is non-retryable and a transient one is retryable; the workflow decides what a failure means for the business.
- workflows.human-input: a human decision enters as a validated request that rejects illegal states and returns a result; never as polling or a bare unvalidated signal.
- workflows.human-deadline: every wait for a human has a timeout and a stated timeout path (escalate, default or cancel).
- workflows.drain-handlers: before a workflow returns or continues as new, it waits for its in-flight message handlers to finish.
- workflows.bounded-history: a workflow that loops, waits long or fans out is bounded: it continues as new, pages large work through child workflows, and passes big payloads by reference.
- workflows.cancellation: cleanup on cancel runs in the SDK's non-cancellable scope, persists the final state, then re-raises.
- workflows.stable-ids: a workflow id is a business key for a non-singleton and a fixed id with a use-existing conflict policy for a singleton; a child states what happens to it when its parent closes.
- workflows.versioning: a change to workflow code that can affect open executions is versioned or proven replay-safe against recorded histories.
- workflows.tests: tests run the real workflow on the engine's test environment with time skipping and mocks registered under the real activity names, wait on conditions not sleeps, and replay a recorded history.

## Why and how

**deterministic.** On recovery the engine re-runs the workflow code against recorded history; any divergence (a different branch, a different timer) fails the run. Banned in workflow code: wall clock, `random`, `uuid4`, `os.environ`, file or network I/O, iteration over an unordered set or map that drives commands, threads. Use the engine's `now`, `random`, `uuid`, `sleep`. Replay engines only.

**effects-in-activities.** A model call is an effect: a non-deterministic, slow, paid call belongs in an activity with its own timeout, never in the workflow body. The activity calls the gateway service; the worker never holds the provider credential.

**config-at-start.** (Replay engines only.) A settings change between deploys changes timers and timeouts of runs already open, which then fail replay. Read config once in an activity (recorded) or take it in the input.

**one-input.** `start(wf, a, b)` cannot grow; `start(wf, Input(a, b))` can add an optional field. Same for every handler and activity.

**idempotent-activities.** Activities are at-least-once: a worker can die after the effect and before the result. Key the effect with run id plus activity id (stable across attempts); the target (payment, email, row) rejects a repeat. Heartbeat details can carry a resume point.

**timeouts.** Without a timeout an activity that hangs holds the run forever. Per-attempt timeout bounds one try; a schedule-to-close bounds all tries. A default policy retries without limit: set maximum attempts or an overall deadline. Heartbeat timeout detects a dead worker in seconds, not at the end of the long timeout.

**error-classes.** Retrying a validation error 3 times only delays the failure. Raise it non-retryable; let network and 5xx stay retryable. Compensation (undo earlier steps) is a workflow decision, written as code after the failed call.

**human-input.** A validator rejects a decision that is illegal in the current state before it enters history; the caller gets the error at once. A signal is for fire-and-forget callers only.

**human-deadline.** Wait with a condition and a timeout, then take the timeout path (escalate, default, cancel); a wait with no deadline holds the run forever.

**drain-handlers.** A handler still running when the workflow returns is cut off, or its update is lost.

**bounded-history.** (Replay engines only.) History has hard limits (Temporal: 51,200 events or 50 MB; warnings far earlier). Check the engine's continue-as-new suggestion in loops; carry state in the new input. Do not put documents in payloads: store them and pass the reference.

**cancellation.** A cancelled workflow gets the error at its next await. Cleanup must run in the SDK's non-cancellable construct: Go a disconnected context (`workflow.NewDisconnectedContext`), TypeScript `CancellationScope.nonCancellable`, Python `asyncio.shield` around the cleanup await (Python awaits after the CancelledError is delivered run normally, so shield only calls that must not be cut short). Verify the construct against the SDK version in use.

**stable-ids.** A business-key id deduplicates starts. A singleton has one fixed id, and `use-existing` returns the running one instead of failing or starting twice. A child that must not outlive its parent says so (parent-close policy).

**versioning.** (Replay engines only.) Replay breaks when a deploy adds, removes or reorders a command in a workflow that is open. Options: a patch marker around the change, a worker version pin, or a new workflow type with the old one drained. Prove it by replaying histories exported from the live system in CI. With no open executions nothing needs patching.

**tests.** The test environment skips time, so a 30-day timer runs in milliseconds. Mock under the real activity name or the workflow calls an unregistered one. Waiting with a sleep is flaky: poll a query or await the result with a deadline.

### Temporal

- Python: the sandbox re-imports workflow modules; import pure model modules with `workflow.unsafe.imports_passed_through()` at module top and never an I/O module. Reference activities by string name when the workflow must not import their module.
- Use `workflow.now()`, `workflow.random()`, `workflow.uuid4()`, `workflow.sleep()`; Go `workflow.Now`, `workflow.Sleep`, `workflow.Go`; TypeScript `Date` and `Math.random` are patched but `workflow.uuid4` is the reliable one.
- Updates with `@workflow.update` and `.validator`; `workflow.all_handlers_finished` is the drain; `workflow.info().is_continue_as_new_suggested()` the continue signal.
- Versioning: `workflow.patched(id)` / `deprecate_patch`, or Worker Versioning; replay with `Replayer`.
- Start options: `id_conflict_policy=USE_EXISTING`, `parent_close_policy`, `RetryPolicy(maximum_attempts, non_retryable_error_types)`, `summary=` labels for the UI.
- Tests: `WorkflowEnvironment.start_time_skipping()`.
