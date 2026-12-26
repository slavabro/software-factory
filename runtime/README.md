# factory-runtime

Building blocks a product installs instead of rebuilding. Design and order: `docs/designs/foundation.md`.

```
factory-runtime @ https://github.com/slavabro/solo/archive/<commit>.tar.gz#subdirectory=runtime
```

Pin the same commit as the project's `slavabro/solo@<commit>` action, and keep a test that checks the
two are equal (a product's own pin test). The archive URL needs no git and no
login, so it installs in slim Docker images too.

## `factory_runtime.temporal`

| Piece | Use |
|-------|-----|
| `TemporalSettings` | server, namespace, task queue, payload limits, the liveness bound (`heartbeat_timeout_seconds`); pass your own values or `TemporalSettings.from_env()` |
| `get_client(settings)`, `cached_client`, `set_client` | the process-wide client for those settings, with the shared data converter |
| `data_converter(min_bytes, warn_bytes)` | Pydantic JSON + zlib for large payloads; every client, worker and test env uses it |
| `build_workflow_runner(passthrough=…)` | the sandbox runner; the product names its own pure modules to pass through |
| `activity_idempotency_key()`, `DATA_SHAPE_ERRORS` | inside activities: a key stable across retries; errors a retry can't fix |
| `get_run_failure(client, …)` | one line on why a closed run failed |
| `signal_with_start(client, …)` | start a workflow or join its run, delivering a signal atomically |

`factory_runtime.testing`: `make_worker` (the production runner with the strict import policy), `time_skipping_env`,
`local_env`, `after_each_task` and `query_eventually` (a check of a run made again after each workflow task its history
records, never on a timer; the liveness bound only turns a hang into a failure).

**Every worker that runs the runtime's workflows carries `Liveness`** (`temporal/liveness.py`): its activities have no
time of their own, the worker beats for each while it runs, and one whose worker died goes to its retry policy within
the bound. `WorkerDefinition.worker`/`replayer` and `make_worker` add it (at `settings.heartbeat_timeout_seconds`)
unless you pass one; a worker you build with `Worker(...)` yourself must pass `interceptors=[Liveness.of(settings)]`. `factory_runtime.testing.golden`: the process engine's golden runs (below).

**Test servers never outlive their test run.** Start every Temporal test server through `local_env(**kwargs)`
(`WorkflowEnvironment.start_local`) or `time_skipping_env()`, never the SDK directly: a run killed midway (a timeout,
a closed agent session, `kill -9`) can't stop its server, and macOS never stops a child when its parent dies, so it
would run for weeks. Through the kit, a watcher stops the server the moment its run is gone, each server is recorded
with its run, and the first server a run starts sweeps leftovers from earlier runs first.
`factory_runtime.testing.servers.sweep()` is the same sweep for a long-running host to call on a timer (the factory
engine does, every 10 minutes). Only an SDK-downloaded test server of this user whose run is gone is ever stopped.

The package never reads a product's config: everything comes in as arguments. `TemporalSettings` covers a local
server and Temporal Cloud (`tls`, `api_key`); anything else `Client.connect` takes goes through `get_client`.
`cached_client` / `set_client` read or put the process's client without connecting (health checks, tests).

## Safe deploys: the worker definition, the replay check, the patch report

Design: `docs/designs/safe-deploys.md`. A product keeps one worker on the newest code and checks every open run
before each deploy and rollback.

**One definition** (`factory_runtime.temporal.WorkerDefinition`), exposed once at module level; the worker and the
check both build from it, so they can't disagree about what is registered:

```python
DEFINITION = WorkerDefinition(
    task_queues=(settings.task_queue,),
    workflows=(OrderWorkflow, ...),
    activity_names=activity_names(ACTIVITIES),   # names only: the check never builds activities
    workflow_runner=build_workflow_runner(passthrough=...),
    data_converter=data_converter(settings.compress_min_bytes, settings.warn_bytes),
    interceptors=(...), workflow_failure_exception_types=(...),
    settings=settings,                           # where connect() and the check connect by default
)
client = await DEFINITION.connect()                                    # the definition's data converter
worker = DEFINITION.worker(client, activities=build_activities(...))  # raises if the activities differ
```

`external_activity_names` names activity types the workflows call that other workers serve (not local activities:
those run on this worker and must be in `activity_names`). `replayer()` gives the matching `Replayer`. So the two
can't drift, `worker()` refuses a client whose data converter isn't the definition's, a client carrying worker
plugins or worker interceptors that aren't the first of the definition's `interceptors` (`Worker` would add them),
and the `Worker` options that change how workflow code runs (`REPLAY_OPTIONS`: workflows, runners, interceptors,
plugins, failure types); put those in the definition. A test environment's client carries an interceptor of its own:
workers in tests connect with `definition.connect(env.client.service_client.config.target_host)`.

**`python -m factory_runtime.temporal.replay_check MODULE:ATTR [--server HOST:PORT] [--namespace NS]
[--tls | --no-tls] [--json]`** (ATTR: the definition or a function returning it; flags override
`definition.settings`; an API key comes from the settings or a non-empty `$TEMPORAL_API_KEY` and turns TLS on unless
`--no-tls`). It builds the definition's replayer first, then lists every open run in the namespace with no type
filter (the runs one listing and the schedules name, each described and kept while it runs) and, for the
definition's queues, fails a run whose type isn't registered, replays
each history through the definition's `Replayer` (nondeterminism reported apart from other replay failures), and
checks what runs call next: each pending activity's type, each local activity the code starts while replaying (one
in flight at the end of the history included), each received signal's and update's handler, and each schedule's
workflow type on those queues. Runs and schedules on other queues are counted for information; one of a type the
definition registers fails. Runs are matched by workflow id and reported under the run id visibility lists (a reset
run's history names the run it was reset from). The report gives counts per type and each failure's kind, workflow
id, type, run id and error message, never payloads. Exit **0** pass, **1** runs would break, or the definition
didn't load or no replayer can be built from it: reject the release, **2** couldn't check (Temporal or visibility
unreachable): retry, **64** bad command line. In code: `await check_open_runs(client,
definition)` returns the `ReplayReport`.

Replay proves only that recorded commands come out the same: not options, payloads, nor code past the end of a
history (golden tests cover those), and not the queries a client sends (they leave no history; pin handler names in
a product test).

**`python -m factory_runtime.temporal.patches MODULE:ATTR [same options]`** (`await patch_report(client,
definition)`): replays open runs, recording each patch call's answer at the workflow instance (so any import style,
a module passed through the sandbox and an unsandboxed runner are all seen), and reports per patch id the runs on its
old side (`patched` or `deprecate_patch` answered False while replaying), the runs carrying a non-deprecated marker,
and the rest, with the step the lifecycle allows: keep `patched(id)` → `deprecate_patch(id)` once no run is on the
old side → remove the call once no run carries a non-deprecated marker. **This report is the gate for each step.**
The replay check also fails a premature step, but only when the two sides issue different commands: a patch that
changes only a value in workflow state replays either way. Exit 1 when runs had to be left out (replay failed, type
unregistered, a run of a registered type on a queue the definition doesn't serve).

## `factory_runtime.process`

Processes written as a list of YAML steps, run by Temporal workflows, and the schedules and on-demand runs that
start them. Design: `docs/designs/process-engine.md`.

| Piece | Use |
|-------|-----|
| `ProcessWorkflowBase` | declare each `@workflow.defn` class on it, with `@workflow.run` calling `run_linear` or `run_parallel`; it brings the query `get_step_results`, the update and signal `resume_step`, and `once(key, fetch)` |
| `BUILTIN_STEP_TYPES`, `StepType`, `StepContext` | step types: `activity`, `workflow`, `pause`/`approval`, `for_each`; add your own as `{**BUILTIN_STEP_TYPES, "x": StepType(fn, for_each=True, required=…, optional=…)}` in the class's `step_types` |
| `validate_process`, `process_problems`, `ProcessValidationError` | check a definition: every problem, each naming its step (below) |
| `resolve_argument`, `evaluate_condition`, `safe_eval_condition` | `{{results.…}}`, `{{input.…}}`, `{{item.…}}` placeholders and `condition:` expressions |
| `files`: `load_process`, `process_interpreter`, `discover_processes`, `discover_schedules` | process files under `ProcessSettings.project_root`, by its globs; `load_process(path, settings)` validates against `settings.step_types` (and `settings.interpreters`) |
| `schedules`: `ScheduleDefinition`, `build_schedule`, `ScheduleManager` | Temporal Schedules from the files: a sync that converges (and deletes `retired_schedules:`), list, runs, pause, resume, trigger |
| `runs`: `start_process_run`, `describe_process_run` | start a process under a workflow id or join its run; how it stands (`RunState`) |
| `settings.ProcessSettings` | root, the product's `step_types` (required: the map its classes run, so a file never loads against the built-ins alone), the `interpreters` a file may name (None: unchecked), the parallel ones, globs, default interpreter and time zone, cron jitter (none by default: a schedule starts when its cron says), overlap, catchup window (a schedule's own `catchup_window_seconds` wins: how late a missed run still starts, and with `buffer_all` how many are replayed), runs listed |

A step type is `async def step(wf, step, ctx) -> result`: `wf` is the running workflow (`wf.step_state` is a dict
for per-run state; `await wf.once(key, fetch)` runs `fetch()` at most once per run, steps asking at the same time
awaiting the same call), `step` the YAML dict, `ctx` a `StepContext` with `base_id` (the YAML id), `unique_id`
(`{base_id}_{uuid4}`, `[i]` appended inside `for_each`; its uuid4 is drawn the first time a step reads it),
`results`, `input`, `item`, `process_def`, `metadata` and `ctx.resolve(value)`. Keep per-run state in
`wf.step_state`, never on a module, class or function: the sandbox re-imports modules per run. Its `StepType` names
the keys a step of it must have (`required`) and may have (`optional`, besides `id`, `type`, `condition`,
`on_error`, `description`; None leaves its keys unchecked), and an optional `check(step) -> [problems]`. A step that
finds its definition wrong raises `definition_error(message)` (a non-retryable `ProcessDefinitionError`).

The package `factory_runtime.process` imports only workflow-side code; `files`, `schedules`, `runs` and `settings`
are imported by their own module name. A product passes in its own: `ProcessSettings`, `TemporalSettings` (the task
queue), the process loader, the memo its pages read (`schedule_memo`, the memo of an on-demand run), which new
schedules start paused (`initially_paused`), its `ScheduleDefinition` subclass, and the metadata argument of an
on-demand run.

**Process files.** A step is `{id, type, ...}` plus `condition:` (skip the step when false; every interpreter
honours it), `on_error: continue` (a failure stores None and the run goes on) and `description:`. Built-in types:

- `activity`: `activity:` (required), `args:` (its one argument: a one-element list gives its element, a dict or
  other value is passed whole, absent or `[]` passes none; more than one element is an error), `timeout:`
  (start_to_close seconds; none: it runs until it ends, `UNTIL_IT_ENDS`, and a worker that died is noticed by the
  worker's liveness bound, `temporal/liveness.py`),
  `heartbeat_timeout_seconds:`, `retry: {max_attempts, initial_interval_seconds, non_retryable_error_types}`
  (default: Temporal tries it once, `STEP_RETRY`, and the workflow runs it again once for each cause, `once_per_cause`: the same cause twice takes the step's failed path; a step that wants other retries says so), `options:` (execute_activity options: `summary`, `activity_id`, `task_queue`,
  `schedule_to_close_timeout` and `schedule_to_start_timeout` in seconds);
- `workflow`: `workflow_name:` (required), `args:` (its one argument, by the activity's rule; absent or `[]` passes
  `{}`), `workflow_id:` (placeholders filled in; default `{workflow_name}_{uuid4}`, also when it resolves to
  nothing), `task_queue:` (placeholders filled in; default the parent's), `wait_for_result:` (default true; false
  gives `{"child_workflow_id"}`),
  `parent_close_policy:` (`abandon`, `terminate`, `request_cancel`), `execution_timeout:` (seconds);
- `pause` / `approval`: `timeout:` (seconds; then `{"action": "expired", "timeout_seconds"}`); resumed by
  `resume_step(step_id, data)` under its id (`signal_name:` is gone and rejected);
- `for_each`: `items:` (a list; None gives `[]`, a single value is one item) and `step:` (a type flagged
  `for_each`, with no `id`, `condition` or `on_error` of its own: the `for_each` step's `on_error` applies per item).

Placeholders: `{{results.<step>.<path>}}` (an earlier step), `{{input.<path>}}`, `{{item.<path>}}` (inside a
`for_each` inner step). A string that is exactly one placeholder gives the value (a dict stays a dict); a
placeholder inside text is filled in (`"Approve {{input.label}}"`, a non-string as `str(value)`). A missing path is
None. `\{{` is a literal `{{` (`\{{input.x}}` gives the text `{{input.x}}`), and `\\{{input.x}}` a backslash and
the value: a run of backslashes right before `{{` stands for half as many, an odd run making that `{{` literal;
a backslash anywhere else is kept (in a double-quoted YAML string each backslash is doubled). The validator reads
escapes by the same function (`templates.split_escapes`). Other text in braces that doesn't start `results`, `input`
or `item`, nor a near miss of one followed by a path (`{{inputs.x}}`, `{{Result.a}}`: refused), is left as written
(`{{name}}`), and `description:` is never filled in. A condition compares single values (text, numbers,
true/false, None): one that names a whole dict or list, or that the safe evaluator can't evaluate (bad syntax, an
unsupported operator or name), fails the run. `and` / `or` short-circuit as in Python, and a comparison its values
can't support (`{{results.f.n}} > 0` when `f` was skipped, `'5' > 0`, a division by zero inside it, a NaN or
infinite number) is false on its own, logged, so `{{input.n}} == None or {{input.n}} > 0` is true when `n` is
missing; arithmetic that fails outside any comparison makes the whole condition false. In a parallel process
(`run_parallel`) a step can't read another step's result.

Durations (`timeout:`, `heartbeat_timeout_seconds:`, `execution_timeout:`, the `options:` timeouts,
`retry.initial_interval_seconds`) are finite seconds above 0 and at most 10 years: the SDK reads 0 as "no timeout",
never what a file means. `retry.max_attempts` is a whole number of at least 1, `retry.non_retryable_error_types` a
list of names, and `options.summary`, `activity_id` and `task_queue` are text.

**Validation.** `validate_process(definition, step_types, parallel=None, source="", interpreters=None,
default_interpreter=None)` raises
`ProcessValidationError` listing every problem, each naming its step: not a mapping with a `steps:` list, an
`interpreter:` not among `interpreters` (when given), a step without a unique `id`, an unknown type, missing or
unknown keys (on a built-in type, a retired key, `kwargs` or `signal_name`, says what replaced it; a product's own
type may use those names), an unknown `on_error`, an empty or unevaluable `condition`, a type's own `check`, a
`for_each` inner step that can't run there, a duration of 0, and a placeholder that names a later step (or, in a
parallel process, any step) or starts like one (or a near miss of one) but isn't one of the three. A file with no
`interpreter:` is checked as its `default_interpreter` (`load_process` passes the settings' one): parallel when that
is, and one of `interpreters`. A malformed value (a list where a name
belongs, keys of mixed types) is a problem, never a crash. `step_types` is required, as in `ProcessSettings`:
`load_process` runs it with the settings; so does every run before its first step, with its class's `step_types`,
failing the run with a non-retryable `ProcessDefinitionError` (a None definition too, and a check that crashes,
e.g. a product's `check` raising; a Temporal error it raises, such as the sandbox refusing a call, fails the workflow
task instead, so the run waits for fixed code). A product's YAML contract test runs it over every process file.

**Failures.** A definition error fails the run at once whatever `on_error` says. Any other exception a step type
raises that isn't a Temporal failure becomes a non-retryable `ProcessStepError` (so a bug fails the run instead of
retrying its workflow task forever); `on_error: continue` applies to it and to activity and child failures.

**Progress.** `get_step_results` gives `{current_step, completed_steps, results}`: `current_step` is the step running
now (in a parallel process the earliest started of those still running), None when none is; `completed_steps` the
steps finished so far, in the order they finished (a skipped step is absent; after a failure, the steps that
finished before it). A `resume_step` signal for a pause step that hasn't started waiting is kept until it does; one
for a pause step that has finished (resumed or expired) is dropped and logged. The update is validated: only a step
waiting now.

**Golden runs** (`factory_runtime.testing.golden`): one harness for the runtime's recordings and a product's, so
they normalize the same way. `GoldenHarness(fixture_dir, interpreters, workflows=…, activities=…, workflow_runner=…,
data_converter=…, stable_task_failure_messages=…, prepare_case=…)` runs a synthetic process file (format: the
module's docstring) in the time-skipping server, normalizes its history to commands, and replays saved histories.
The generic stubs are in `factory_runtime.testing.golden_stubs`; a product adds its interpreters, the stubs of its
own step types, its converter and sandbox runner. A workflow task failure is kept as its exception type, plus the
message only when the product names it stable, so a CPython or temporalio upgrade does not change a golden. A
deliberate change re-records: `GOLDEN_RECORD=1` makes a test call `record_case` before comparing (the runtime's:
`cd runtime && GOLDEN_RECORD=1 python -m unittest tests.test_process_golden`); review the diff of `recorded/`.

**Decisions** (`factory_runtime.decisions`, F-13): the human-in-the-loop decision as a shared module
(docs/designs/decisions-module.md). `core/` (models, the status table, the refusal matcher, the notification link: standard
library and pydantic only), `ports.py` (`DecisionStore`, `ActionExecutor`, `ActionCatalog`, and the `DecisionDefaults`
value), `bindings/temporal/` (`DecisionWorkflow`, the `DecisionActivities` class a product builds with its ports and registers
with its worker, `decision_step_type(origin_for)` for the process engine) and `testing/` (in-memory ports, the store and
executor conformance cases). The module names no product's domain: a product's own fields (a link to what a decision is
about, a reference to the document it presents, an approval chain) ride through the input, the actions, the content and the
stored record as given (`extra="allow"`), and the product types them in its own subclasses. A product registers
`DecisionWorkflow` and `DecisionActivities(...).activities()`, keeps `HOST_ACTIVITIES` (`send_notification_activity`,
`emit_changes_activity`) as its own, and adds `core.PASSTHROUGH_MODULES` to its sandbox. Every name and option a recorded
history stores is frozen and tested: the tests replay histories recorded from a product's own workflow
(`tests/fixtures/decisions/`, never re-recorded to make a failure pass). The layering is checked in CI
(`factory_runtime.testing.contract`).

## `factory_runtime.support`

Failure signals become cases, one per cause; each is mended by an operation from a closed list, diagnosed into a
ticket that waits, or asked to a person (#417). `core/` (cases, signals, operations, policy, the redacted case page:
standard library only), `ports.py` (`CaseLog`, `Operator`, `Tickets`, `Notifier`), `events.py`, `bindings/sqlite/`
(the case log), `bindings/command/` (a declared command as an operation) and `testing/` (in-memory ports and the
conformance cases every implementation passes). A product composes `core.support.Support` with its own catalog,
adapters and driver; the factory's is `engine/engine/support` (docs/factory-sdlc.md, "Support").

**Version:** `factory_runtime.__version__`; a release is the factory tag `v<version>`.

**Tests:** `pip install ./runtime`, then `cd runtime && python -m unittest discover -s tests -t .` (CI runs them
against the installed package, from outside the source tree).
