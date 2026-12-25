# Workflows checks

## Design checks

- Each step that has an effect names where it runs (activity) and what a second run does (`workflows.idempotent-activities`); an effect with no key or target-side check is a finding.
- Every activity states timeout, attempts, and which errors are permanent (`workflows.timeouts`, `workflows.error-classes`); "default retry" is a finding.
- A human step has a decision shape and validation of illegal states (`workflows.human-input`), and a deadline and the timeout path (`workflows.human-deadline`).
- Waiting steps and loops say how history stays bounded: continue-as-new point, paging, payload by reference (`workflows.bounded-history`).
- Configuration, clock and ids are said to arrive by input or activity (`workflows.deterministic`, `workflows.config-at-start`).
- A change to an existing workflow says whether executions are open and how it is versioned or proven replay-safe, or says no executions are open (`workflows.versioning`).
- Starts name the id (business key), the conflict policy, and a child's parent-close behaviour (`workflows.stable-ids`).
- Cancellation: what state is left if the run is cancelled mid-way, and who cleans it (`workflows.cancellation`).
- The test plan covers the happy path, a permanent failure, a timeout and a replay (`workflows.tests`).

## Signs in a diff

Report only what the diff adds or touches. Each sign is a candidate: read the code before reporting.

- Workflow code (inside a `@workflow.defn` class, a workflow function, a `workflows/` file) that calls a clock, random or id source: `datetime.now`, `time.time`, `random.`, `uuid.uuid4`, `Math.random`, `Date.now`, `time.Now`, `rand.` (`workflows.deterministic`).
- A workflow, activity or message handler declared with several positional parameters, or a start call passing several arguments (`workflows.one-input`).
- Workflow code that imports or calls an HTTP client, DB session, ORM, SDK for an outside service, `open(`, `os.environ`, `getenv`, a settings object (`workflows.effects-in-activities`, `workflows.config-at-start`).
- Workflow code that loops over a set or map that decides commands, spawns threads or goroutines outside the engine's primitive, or uses a global that changes (`workflows.deterministic`).
- A model or agent call in an activity with no heartbeat or timeout of its own, or inside workflow code (`workflows.effects-in-activities`, `workflows.timeouts`).
- An activity call with no liveness bound, on the call or from a worker interceptor that sets one for every call (`start_to_close_timeout` / `heartbeat_timeout` and their `StartToCloseTimeout` / `startToCloseTimeout` forms), or a `RetryPolicy` without a maximum attempts or deadline (`workflows.timeouts`).
- An activity that inserts, sends, charges or publishes with no key and no existence check, or a key built from the attempt number or the current time (`workflows.idempotent-activities`).
- `raise Exception` / `ValueError` for bad input in an activity with default retry; no `non_retryable_error_types`, `NonRetryableError`, `ApplicationFailure` non-retryable (`workflows.error-classes`).
- `@workflow.signal` (or its equivalent) that applies a human decision with no validation, or a `while` loop with `sleep` that polls for an answer (`workflows.human-input`); a wait for a human with no timeout (`workflows.human-deadline`).
- A `return` or continue-as-new in a workflow that has handlers, with no `all_handlers_finished` wait (`workflows.drain-handlers`).
- An unbounded `while True`, a large list as input or result, or a fan-out of hundreds of activities in one workflow, with no continue-as-new (`workflows.bounded-history`).
- `except CancelledError` / `catch` of a cancel that awaits cleanup unshielded, or swallows the cancel, with no non-cancellable scope (`workflows.cancellation`).
- Random workflow ids, or a literal id on a non-singleton; a singleton started without `USE_EXISTING` (a literal id is right for a singleton); a child start with no parent-close choice (`workflows.stable-ids`).
- Edits that add, remove or reorder an `execute_activity`, `sleep`, `wait_condition` or child start in an existing workflow without `patched(`, a version gate or a replay test (`workflows.versioning`).
- A workflow test that uses `asyncio.sleep` / `time.sleep` / `setTimeout` to wait, registers mocks under other names than the real activities, or has no time skipping (`workflows.tests`).
