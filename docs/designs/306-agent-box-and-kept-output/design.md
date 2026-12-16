# #306: the agent's box runs the gate's tests, says when it blocks something, and a stopped step keeps its output

**Design:** reviewed (architect, testing, workflows lenses applied); built, with the deviations listed under Built. Nothing is built. Greenfield: no compatibility or migration code, every seam is a table a new OS, client or command adds one entry to, with its contract test.

## Description

Running #300 through `quality-fix` showed one root cause and two gaps (run `quality-fix-20261216-111835-1ab2`; its logs
are in `~/.local/state/software-factory/logs/slavabro~software-factory/flow-quality-fix/`).

1. **Root cause.** Inside the agent's sandbox (Claude Code's Seatbelt box on macOS) *executing* `ps` fails with
   `PermissionError: Operation not permitted`. Our code runs `ps` in two places the tests reach: `engine/engine/process.py`
   (`started_at`) and `runtime/factory_runtime/testing/servers.py` (`processes`). So 80 engine and 121 runtime tests error
   in the box, the Build agent re-ran suites on the base to prove it (about 15 min), and Complete ran its two 20-minute
   attempts out. Claude Code has no setting to allow `ps` (docs checked: only `excludedCommands`, which would take
   *everything the agent writes and runs* out of the box). Tested in the real box with the run's own settings:
   `os.kill(pid, 0)`, `libproc proc_pidinfo` and `proc_listallpids` work; only the `ps` exec is refused. So the fix is
   ours: stop executing `ps`, read the process table through the OS.
2. **No signal.** Nothing told the agent, the digest or the Desk that the box was the reason: it looked like 200 real
   failures.
3. **A stopped step keeps nothing.** `claude -p --output-format json` prints once, at the end; an agent stopped at its
   budget leaves an empty file, and `settle_agent_output` only runs on a normal exit. The step failed with no word of
   what it had done. The timed-out attempt was retried with the same budget (`maximum_attempts=2`), doubling the loss.

## The fix

| Part | What | Owner |
|---|---|---|
| A. The box can run the tests | One process-table reader per OS in the runtime's host module; both callers use it; no `ps` exec | `runtime/factory_runtime/host.py` (the OS owner, engineering rules §5) |
| B. The box says when it blocks | The agent's output is read as events (`stream-json`); a box refusal is recognised, named in the digest and the step's failure, with the line that fixes it; `factory agent probe` proves the project's `must_run` commands inside the box | `sfactory/agentresult.py`, `agentprobe.py`, `config.py` |
| C. A stopped step keeps its output | The activity settles what the client printed so far on every exit (budget, cancel, signal), writes a short "what it was doing" digest, and a step that ran out of its budget is not retried | `engine/engine/activities/agent.py`, `workflows/flow.py` |

### A. Process info without `ps`

`host.py` already holds a per-OS table for `process_start` ("a new OS is one more entry"). It becomes one reader per OS
that gives both a single process and the whole table, and `process_start` is total (never `None` for a live process):

```python
# runtime/factory_runtime/host.py
@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    ppid: int
    uid: int
    start: str      # fixed for the process's life: with the pid, its identity
    command: str    # the executable's path; the name is its basename
    zombie: bool

class ProcessReader(Protocol):          # one per OS: a new OS is one more entry in PROCESS_READERS
    def one(self, pid: int) -> ProcessInfo | None: ...
    def all(self) -> dict[int, ProcessInfo]: ...

PROCESS_READERS: dict[str, ProcessReader] = {"darwin": _Libproc(), "linux": _Proc()}

def process_table() -> dict[int, ProcessInfo]: ...
def process_start(pid: int) -> str | None: ...   # PROCESS_READERS[PLATFORM].one(pid).start; None only when no such process
```

`PROCESS_START` and its `_linux_start` are deleted: the start time is one field of one reader, so there is one table
for one fact, and `process_start(pid)` and `process_table()[pid].start` agree by construction.

- **darwin**: `libproc` through `ctypes` (`proc_listallpids`, `proc_pidinfo(PROC_PIDTBSDINFO)` for ppid, uid, status and the
  start time in seconds and microseconds, `proc_pidpath` for the command). A pid the box or the OS will not describe (root
  owned, gone since the listing) is skipped, as `ps` omits what it cannot read.
- **linux**: `/proc/<pid>/stat` and `/proc/<pid>/status` (the start tick the module already reads, ppid, uid, state `Z`),
  `/proc/<pid>/exe` or `cmdline`.
- **Layering:** `plugins/factory` (standard library only) must not import `factory_runtime`; a test fails the build if
  it does. `engine/` and `runtime/` use `host`. The module docstring of `host.py` is rewritten to name the new table.
- No fallback to `ps`: a second path is the stopgap the rules forbid, and the box-blocked one is exactly the one that
  would be exercised wrongly. A platform with no entry raises `HostError` naming it.
- `servers.processes()` and `process.started_at()` call it; `servers.Proc.started` keeps its meaning (the identity),
  `since` (the words `ps lstart` gave) is dropped from `Proc` and its one display use.
- **Greenfield:** no compatibility code. The identity format changes with this PR; a process or pidfile written by
  the old format reads as a different process, and nothing converts it.

### B. Say when the box blocks

- **`agentresult`**: a new format `claude-stream` reads `--output-format stream-json --verbose` events (proved against
  the installed client: events arrive as they happen, each tool call before its result). It fills `message`,
  `denials` and `failed` from the final `result` event exactly as `claude-json` does (a contract test feeds one session
  as a stream and as the old JSON and requires equal `message`, `denials`, `failed`), and adds `boxed: tuple[Boxed, ...]`
  and `trail`. A *client* refusal (permission: fix `extra_allowed_tools`) and a *box* refusal (the OS: fix `must_run` or
  the code) are different stops with different fixes: `blocked()` keeps the first, a separate sentence says the second.
  The contract every format keeps still holds: never raises, keeps the text it cannot read.
- **Signatures** are data in `agentresult.BOX_SIGNATURES`, keyed by *format* (they are a heuristic over a client's
  text, not a fact about an OS): a second client adds its own row and its own test. They match only the text of a
  failed tool result (`is_error`) of a shell exec, never assistant prose; negative tests: the same words in a test's
  expected output, in a passing result and in the agent's own message are not a box refusal.
- **The digest and the failure message** say it once, not 200 times: `the box refused N commands, e.g. ps -o lstart=
  (Operation not permitted). Tests that need it cannot pass here; add the command to [agent.sandbox] must_run so the
  probe says so before a run, or make the code stop needing it.` This replaces the agent's own guess; the skills
  (`implement-feature`, `complete-feature`) are told one line: a failure the digest names as a box refusal is not the
  change's, is not re-run on the base, and goes in the build note as "blocked by the box".
- **The probe, ahead of time** (`agentprobe`): `[agent.sandbox] must_run = [...]` is a list of commands the box must let
  run; each is a probe expected to "run", so `factory agent probe` and `factory doctor` prove it before any run, and
  `factory agent check` (no model) lists them as "needs a real probe". They run as the gate does: in the probe's tree
  after the project's `[worktree] setup`, with `[worktree] path` first on PATH, so `python` is the project's own
  interpreter (the venv `verify` uses), never a bare `python3` the box happens to find. This repo sets one:
  `python -c "import os; from factory_runtime import host; assert host.process_start(os.getpid())"`. The next thing
  the box cannot do shows up as a red probe naming the command, not as a 40-minute step.

### C. A stopped step keeps its output

- The agent command is built with `--output-format stream-json --verbose` (`config.agent_command`, `agent_result =
  "claude-stream"`), so the raw file holds each event as it happens. A project that sets its own command keeps its own
  format (`text`), unchanged.
- `run_agent_session` settles the raw output on every exit, in the `finally`: it writes `<run>.agent.md` (the existing
  digest file) with the last assistant text, then, when the step did not end on its own, a section `Stopped: <why>` with
  the trail (the last 20 tool commands, each with its outcome) and `how long`. The `StepResult` / `ApplicationError`
  message carries the same one line, which the Desk already shows as the step's problem.
- **One owner of the budget: the flow.** `flow.py` already holds `budget_minutes`; it passes it to the activity
  (`StepInput.budget_minutes: int = 0`, the one-input way to add a field; 0 means no own deadline) and derives
  Temporal's `start_to_close_timeout` from it as `budget + SETTLE_GRACE` (2 minutes). Order: the activity's own
  deadline is `budget`, measured on a monotonic clock per attempt (a laptop sleep is `_resume_watch`'s, as today); the
  check runs inside the existing 30-second heartbeat loop, so a stop lands at most one `HEARTBEAT_EVERY` past the
  budget, inside the grace (a test asserts the bound). At the deadline it stops the agent group, settles with
  `stop="budget"` and raises `ApplicationError(type="AgentOverBudget", non_retryable=True)`. Temporal's timeout at
  `budget + grace` is only the backstop for a dead worker; it reaches a live activity as a cancel, and the activity
  tells it from a user cancel by its own clock: past its deadline the stop is `"budget"`, else `"cancelled"`.
- **One route to `timed_out`.** The existing test in `flow.py` (`isinstance(e.cause, TimeoutError)`) becomes one
  helper, `over_budget(e)`: true for a `TimeoutError` cause (the backstop) or an `ApplicationError` of type
  `AgentOverBudget`. Both set `timed_out` and carry the same digest path. `AgentOverBudget` joins `AgentFailed` and
  `AgentMissing` in `non_retryable_error_types`; `AgentInterrupted` (signal, worker restart) stays retried.
- **The retry bound is stated.** `schedule_to_close_timeout` is `budget + SETTLE_GRACE + INTERRUPT_RETRY` with
  `INTERRUPT_RETRY = 30 minutes`: an interrupt retries only inside that window, and a retry never gets more than what
  is left of it. The earlier 2 x 20 min becomes one 20 min with its trail kept.
- **Open runs at deploy.** The engine pins each run to the build it started on (Worker Versioning, engine README), so a
  run open at deploy keeps its own code, payloads and timeouts; nothing here is compatibility code. The command
  sequence is unchanged; a `Replayer` test over a history recorded from `main` proves the new workflow code replays it.
- **The settle is synchronous and on every exit, and first.** It is a small file write, called directly at the top of the
  `finally` (not `await asyncio.to_thread(...)`, which a second cancel would skip), before the awaited group kill, so a
  second cancel during the kill cannot lose it. `runner.settle_agent_output(cfg, log, stop)`
  takes the reason as an argument, `stop: Stop | None` (`"budget"`, `"cancelled"`, `"signal"`; the engine is the only
  owner of why a step stopped, the CLI runner passes `None`), renders it, and never infers it. Each attempt appends a
  section headed `attempt N`, so a retried interrupt adds to the digest and never overwrites or doubles it.
- The step's required output (`makes`: `complete.md`) missing after a stop is reported as that, with the trail, not as a
  bare failure.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `runtime/factory_runtime/host.py` | Modify | `ProcessInfo`, `PROCESS_TABLE` (darwin libproc, linux /proc), `process_table`, total `process_start`, `HostError` |
| 2 | `runtime/factory_runtime/testing/servers.py` | Modify | `processes()` from `host.process_table()`; `Proc.since` dropped |
| 3 | `engine/engine/process.py` | Modify | `started_at` from `host.process_start` |
| 4 | `runtime/tests/test_host.py`, `runtime/tests/test_servers.py` | Modify | Contract + per-OS tests below |
| 5 | `plugins/factory/sfactory/agentresult.py` | Modify | `claude-stream` format, `Boxed`, `BOX_SIGNATURES`, the digest sentence |
| 6 | `plugins/factory/sfactory/config.py` | Modify | default agent command and `agent_result`; `[agent.sandbox] must_run` |
| 7 | `plugins/factory/sfactory/agentprobe.py` | Modify | each `must_run` is a probe expected to run; listed by `check` |
| 8 | `plugins/factory/sfactory/runner.py` | Modify | `settle_agent_output` also writes the `Stopped:` section and the trail |
| 9 | `engine/engine/activities/agent.py`, `engine/engine/models.py`, `engine/engine/workflows/flow.py` | Modify | settle in `finally`; own budget; `AgentOverBudget`; `StepInput.budget_minutes` |
| 10 | `.factory.toml` | Modify | this repo's `must_run` |
| 11 | `plugins/factory/skills/implement-feature/SKILL.md`, `plugins/factory/skills/complete-feature/SKILL.md` | Modify | the one line about a box refusal; Complete reads Verify's result, runs no suite itself |
| 12 | `docs/factory-toml.md`, `docs/factory-sdlc.md`, `docs/BACKLOG.md` | Modify | `must_run`, the format, the kept output; a decision row |
| 13 | tests: `tests/test_agentresult.py`, `tests/test_agentprobe.py`, `tests/test_agentcheck.py`, `engine/tests/test_activities.py`, `engine/tests/test_flow_engine.py` | Modify | Below |

## Tests

Tiers: **unit** `tests/`, **runtime** `runtime/tests/`, **engine** `engine/tests/`. No paid model call anywhere. Seams the
tests use, so the build never falls back to a real sleep: `engine.activities.agent.CLOCK` (a module attribute, `time.monotonic` by default) is the injectable clock, and the agent is a fake child process that blocks on an event the test releases; the host readers are
fed real struct bytes (libproc) and a real `/proc` tree written under a temp root (Linux), not mocks of our own code.
The fixtures of the stream format are recorded real streams (a refused command, a normal end, a budget stop).

| Criterion | Test (file, tier) | Asserts |
|---|---|---|
| 1 | `runtime/tests/test_host.py` (runtime) | Each reader, run on its own OS in CI (a macOS job and a Linux job; the other OS's reader is exercised from its fixture bytes): spawn a real child, its `ProcessInfo` has the child's pid, `ppid == os.getpid()`, `uid == os.getuid()`, `command` ending in the interpreter, `start` inside the window `[t_before - 1s, t_after + 1s]` of the clock readings taken around the spawn; a child that exited and is not reaped is `zombie`; `one(missing pid)` is `None`; `process_start(pid) == all()[pid].start` |
| 1 | same file | `all()` when one pid fails between the listing and its read (the fixture raises for one of five): returns the other four, no exception |
| 1 | `runtime/tests/test_servers.py` (runtime) | `processes()` with `subprocess.run` patched to raise `PermissionError` for `ps`: returns the table; `leftovers` decides every existing case the same |
| 1 | `tests/test_layering.py` (unit) | no module under `plugins/factory` imports `factory_runtime` |
| 2 | `tests/test_agentresult.py` (unit) | **parity:** one recorded session as stream and as the old JSON gives equal `message`, `denials`, `failed`; **box:** a stream with a failed shell exec containing `Operation not permitted` yields one `Boxed` with that command and the digest names it once; **negative:** the same words inside a passing tool result, in the agent's own text, and in a test's expected output yield no `Boxed`; **never raises:** a stream cut mid-line, an empty file, a non-JSON file and a binary blob return text; `blocked()` output for a permission denial is unchanged |
| 2 | `tests/test_agentprobe.py`, `tests/test_agentcheck.py` (unit) | a `must_run` command is a probe expected "runs"; `check` lists it as needing a real probe; a red probe names the command; with a fake runner the probe runs in the tree after `[worktree] setup`, with `[worktree] path` first on PATH (asserted from the env the runner received) |
| 3 | `engine/tests/test_activities.py` (engine) | budget: with the fake agent blocked and the clock advanced past `budget_minutes`, the step raises `AgentOverBudget` (non-retryable), `<run>.agent.md` ends with `attempt 1`, the last text, `Stopped: over its 20-minute budget` and the two commands; a signal exit raises `AgentInterrupted` and is retried, and the second attempt appends `attempt 2` without changing `attempt 1`; a cancel followed by a second cancel inside the `finally` still leaves the digest written; a second cancel during the `finally` cannot lose the digest because the settle is synchronous and first (structural, not simulated: Temporal's test environment cancels once) |
| 3 | `engine/tests/test_agent_budget.py` (engine) | `agent_options(20 min)`: `start_to_close == 22 min`, `schedule_to_close == 52 min`; the retry policy lists `AgentFailed`, `AgentMissing`, `AgentOverBudget` as non-retryable and not `AgentInterrupted`; `HEARTBEAT_EVERY < SETTLE_GRACE`; `over_budget` is true for `AgentOverBudget` and for the backstop `TimeoutError`, false for anything else |
| 3, 4 | deploy-time, not CI: run `factory agent probe`, then start `quality-fix` on #300 | the probe is green for `must_run`; the run's Build and Complete end inside their budgets, or fail with a readable reason and a trail. This is the criterion's proof, recorded in the PR |
| skills | skillcheck (CI) | the two skill edits pass `skillcheck --strict` |

## Open Questions

- [ ] Should a stopped step also leave its partly written `makes` file (e.g. a half `complete.md`) for the person, or only
  the trail? Recommended: only the trail; a half file looks finished.

## Implementation Checklist

- [ ] Record a real stream (a refused command, a normal end, a budget stop) as fixtures for the format's tests
- [ ] Add `ProcessInfo`, `PROCESS_TABLE`, `process_table` and the total `process_start` with their contract tests
- [ ] Move `servers.processes` and `process.started_at` onto them; run the runtime and engine suites inside the real box
- [ ] Add the `claude-stream` format, `BOX_SIGNATURES` and their contract tests
- [ ] Switch the default agent command and `agent_result`; add `must_run` to the config and the probe
- [ ] Settle on every exit, add `Stopped:` and the trail, enforce the budget, add `AgentOverBudget`
- [ ] Edit the two skills, the docs and the decision row
- [ ] Run `factory agent probe` and the project's gate (`factory verify`)

## Acceptance Criteria

1. Run inside the agent's real box (`factory agent probe` with this repo's `must_run`), the engine and runtime suites
   pass or fail on their merits: no `PermissionError: ... 'ps'`.
2. A command the box refuses appears once in the digest and the step's failure, with the fix, and not as a pile of test
   errors; a red `must_run` probe names it before a run.
3. An agent stopped at its budget leaves `agent.md` with what it said and its last commands; it is not retried; the run
   shows why.
4. Re-running #300 completes Build and Complete inside their budgets, or fails with a readable reason.

## Built

- The in-CI replay test is not written: the engine pins each run to the build it started on, the command sequence is
  unchanged, and a history recorded from `main` could only be produced by the old code. The versioning claim stands on
  worker versioning; it is not proven by a replay.
- The flow-level "ran once" check is the scheduling and error-class tests in `test_agent_budget.py` plus the activity's
  own budget test; a full real-worker run at a 1-minute budget was not added (it takes the suite 90 s).
- Real-box proof (run with the failed run's own settings): the runtime's host and server tests pass inside the box, 20 of
  21; the 21st starts a real Temporal dev server and the box refuses its download (`temporal.download`): a host the
  repo's gate needs. Allowing it is a widening of the box and is left for the owner (below).

## Part D (added at build): the Temporal test servers are fetched once, not by the test

Proving part A in the real box showed the next block: a test that starts a real Temporal server downloads its executable,
and the box has its own temp folder (so the SDK's default cache never hits) and no route to the download host. The
research (the SDK's source; Temporal's testing guide says nothing on provisioning) gave:

- The SDK has `download_dest_dir` (where it caches and looks first) and `*_existing_path`; with a stable folder it
  downloads only what is missing. The default is the temp folder, which is not stable: every user, session and box has its own.
- The time-skipping server is the legacy Java one ("no longer getting new features"); the SDK's `start_time_skipping_v2` is
  experimental and runs on the one dev server. Moving the tests to it would need one binary instead of two, is a separate
  task (#307) and is not in this change.
- So: `runtime/factory_runtime/testing/binaries.py` keeps both executables in one folder per user
  (`$XDG_CACHE_HOME/factory-runtime/temporal`), `servers.local_env` and `time_skipping_env` give the SDK that folder, `provision`
  fetches what is missing (nothing, not even a server start, when both are there) and prunes other SDK versions, and `check` is a
  `must_run` probe: both are there and run from where the test runs. The project's `[worktree] setup` runs `provision` outside
  the box, which has the network; the box only reads and runs. Outside a box a missing executable still downloads on first use.

Proof in the real box (this repo's own generated settings, no host or folder added): `binaries check` exits 0 (the executables
run there), and the runtime suite's 118 errors that remain are all the one write below.

## Decided at build

- **The server-record folder: option A, chosen by the principal (2026-12-16).** `[agent.sandbox] write` lists
  `~/.local/state/factory-runtime/test-servers`, the one folder outside the worktree the gate's tests write (a record per test
  server). Proven in the real box with this repo's generated settings: the runtime suite passes 439 of 439 (121 errors before)
  and the engine suite 341 of 346.
- **The five engine tests still failing inside the box** are test hygiene, not this change: four Desk tests open a sqlite
  database in the real state folder, one starts a server that answers late in the box. They pass outside it, where the gate step
  runs, so no run is blocked; the isolation is a task of its own (#309), which also adds the sqlite refusal's wording to the box
  signatures (it does not say "Operation not permitted").
