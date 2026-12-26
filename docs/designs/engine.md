# F-50 design: the factory engine on Temporal

The factory's own always-on program. It runs every piece of factory work that isn't a person typing: a project's
flows (its SDLC processes, `.factory/processes/<id>.json`) whose `runs_in` lists `engine`. Each run is a Temporal
workflow, so it survives restarts, retries what failed, waits without holding anything, and shows in one UI. Context
and build order: [foundation.md](foundation.md). What a flow is, its triggers, human steps and trust are owned by
[factory-sdlc.md](../factory-sdlc.md); this doc is how the engine runs them. Practices follow Temporal's
documentation (sources at the end) and the house rules products already use (FamilyOffice's `temporal-workflows`
checklist).

The engine is the factory's development side only; it never runs a product's production (D-15). Standing teams
became flows (D-10).

## 1. One program of its own

The factory's Temporal is separate from every product's: its own server, database, UI, namespace, workers and
history. The factory changes a product only through pull requests; it never talks to a product's Temporal.

| Piece | Runs as | Where |
|-------|---------|-------|
| Temporal server 1.32 (≥ 1.29.1 for Worker Versioning) | Docker Compose project `solo` | home machine (F-06 setting); host port 7243 → container 7233 |
| Postgres 16 | same project, named volume `solo-temporal-db` | history survives restarts |
| Temporal UI 2.60 | same project | host port 8243 → container 8080 |
| Setup (one-shot) | same project, `temporalio/admin-tools` | creates namespace `factory`; the worker then sets its retention (`retention_days`) and the engine's search attributes (`ops.ensure_namespace`) |
| Worker | host process, launchd (macOS) / systemd user service (Linux) | needs git, `gh`, agent CLIs, Orca on the host |
| Solo Desk | host process, service `com.solo.engine.desk`, on the current build | 127.0.0.1:8245 ([desk.md](desk.md)); log `~/.local/state/solo/desk.log` |

Not `temporal server start-dev`: it keeps no history, and a product's dev script may stop every `start-dev` on the
machine (FamilyOffice's `start_all.sh` does). Only host ports change, never the container's; ports and versions are
settings in `~/.config/solo`. `factory engine install | start | stop | status | upgrade` manages the
set, and `status` names any port already taken; after an `upgrade` nothing old is left but what a person's or a
flow's open run still needs (section 6). `factory engine backup` keeps one archive (Temporal's databases, the
state, `engine.toml`; never a token) and `uninstall` removes every piece of the set after one; leaving a machine is
[machines.md](machines.md). The standard-library `factory` CLI never imports the engine: for
engine commands it runs the engine's own virtualenv (`<venv>/bin/python -m engine.cli …`), which uses
`factory_runtime`.

## 2. Code layout and house rules

```
engine/                        its own pyproject + lockfile: factory-runtime (../runtime), temporalio, pydantic
├── engine/models.py           every workflow / activity / message input and output (Pydantic, one per call)
├── engine/workflows/flow.py   FlowWorkflow: one run of a flow
├── engine/workflows/events.py EventPoll: GitHub's events for the flows listening
├── engine/activities/         flows.py (start, next, begin, end, exec, wait, answer, emit, close, events),
│                              repo.py (prepare, deliver, clean), agent.py (the session)
├── engine/schedules.py        each flow's `schedule:` triggers → Temporal Schedules: create / update / delete
├── engine/ops.py              the engine's reads and actions (snapshot, pause, run a flow, answer, emit, deploy, …),
│                              shared with the desk
├── engine/cli.py              flow, inbox, emit, pause, resume, status, spend, … (what `factory engine …` calls), on ops.py
├── engine/desk/               the Solo Desk (docs/designs/desk.md): server.py (safety, reads, changes), pages.py, repos.py (gh)
├── engine/worker.py           the one worker: task queue `factory`, Worker Versioning
└── tests/                     activity tests, flow runs against a local Temporal
```

- Workflow code calls activities **by string name**, always with `result_type=` (without it a Pydantic result comes
  back as a dict), and imports only `engine.models` (passed through the sandbox).
- No I/O, clock, randomness or settings in workflow code: `workflow.now()`, config arrives in the input.
- Every activity call has an explicit bounded `RetryPolicy`, `schedule_to_close_timeout` where a total budget
  applies, and a `summary`; no time of its own. Its liveness is one rule, for every activity (factory_runtime/temporal/liveness.py): the
  worker's interceptor schedules it with no start-to-close of ours (the longest duration there is) and the engine's
  `heartbeat_timeout_seconds`, and beats for it while it runs, carrying its own last word (what it says it does, and
  when it last wrote), which the run page shows with its age. A worker that died is noticed within the bound; a step
  that hangs is seen, quiet since its last word, and a person stops it.
- Input errors raise non-retryable `ApplicationError` (`DATA_SHAPE_ERRORS`, `FlowRefused`); transient errors stay
  retryable.
- Clients, workers and tests use `factory_runtime` (one data converter, one sandbox runner, `make_worker`).

## 3. The flow workflow

### `FlowWorkflow`: one run of a flow, alive only while it has work

A thin durable loop over the same state machine a developer's session uses (`sfactory/flow.py` `advance`, read in
the `flow_next` activity), so what runs next (retries, a person's answer, the end) has one owner. Every step reads
the project from its default branch as fetched, so a run follows what is merged (D-14). The run itself is a row in
the run log (`sfactory/runlog.py`, `runs.v<schema>.db`), not Temporal state.

Workflow ID `flow/<repo>/<process>/<key>`: `manual-<8 hex>` by hand, `schedule-<n>` from a schedule (Temporal
appends the time), `<event>-<8 hex>` from an event, `<run id>/<step>-<attempt>` for an answer. Reuse policy
`ALLOW_DUPLICATE`.

### The steps of one run

Temporal tries each of these activities once (`ONCE`, workflows/flow.py). A failure is the flow's to decide: a step's
by the one rule, once for each cause (`_failed_again`); one outside a step ends the run failed by the world (`_fail`).

| Step | Activity | Timeouts / retries | Safe to repeat because |
|------|----------|--------------------|------------------------|
| start | `flow_start` | once | fetches the default branch; ends the run `skipped` with the reason when the repo isn't opted in, the flow doesn't run in the engine or doesn't take the subject (`targets.check`), a schedule's or an event's run has agent steps and the spend switch is off (recorded in the run log with why), a hard budget is over, or an open run keeps it back (`runlog.busy`, checked with the insert); otherwise opens the run in the run log with its target, subject, who, trigger and workflow |
| prepare | `prepare_worktree` | once, `WAIT_CANCELLATION_COMPLETED`; says its setup's log | runs in a child process killed as a group on cancel (setup included); a complete worktree on the run's branch is reused, anything else at that path is replaced; a stale agent left in it is stopped first; a failure a retry can fix (network, a flaky setup) raises and is retried, while not opted in or an invalid config ends the run |
| next | `flow_next` | once | read only: the next step (with an agent step's prompt and model) or `done` |
| spend switch | `flow_hold` | once | before every agent step: reads the switch; off, the run log marks the run held (`held = "spend"`) and the workflow waits for the `spend_on` signal (`ops.release_held`, sent when the switch turns on; a missed one is sent again by the upkeep pass, `ops.tell_waiters`), with no timer; on, the hold is cleared |
| agent step | `flow_begin` → `run_agent_session` → `flow_end` | begin/end once; the session: no wall time, one attempt (the world failed: `AgentFailed`, the agent exited non-zero; `AgentInterrupted`, a signal; a heartbeat that stopped): the step fails `world` and runs again once for each cause, in its own session; a call past the timeout it declared asks the person; `WAIT_CANCELLATION_COMPLETED`; non-retryable: `AgentMissing` | begin checks the run's cost cap (`limits.budget_usd`) and runs `before` actions; end runs `after` actions and records the result in the run log; one session per worktree (an exclusive lock); the pidfile records pid and start time, so a stale agent is stopped and a reused pid never is |
| check / command | `flow_exec` | once | each command has its own timeout; a production block runs no command: the activity checks the safety rule, then asks the deploy record through engine/production.py (a release starts its rollout on this engine, whose gates still ask); that it is acting is recorded first, so a retried attempt never acts twice, and a failure is said in the step's result |
| event step | `flow_emit` | once | starts every flow listening for the event, one level deeper (section 5) |
| human step | `flow_wait` | once | opens the step in the run log and the workflow ends (below); asking again changes nothing |
| deliver | `deliver_report` | once | once, when the run had an agent step: collects the run's digest and sends it (`[report] with`); a report that can't be sent never changes the run's result. PRs are opened by the agent's skill through the repo's own landing |
| clean | `remove_worktree` | once | stops any agent still in the worktree first; keeps unpushed work; a missing worktree is success |
| close | `flow_close` | once | after three failed engine runs of the flow in a row (`runlog.failed_in_a_row`, `PAUSE_AFTER_FAILURES`), pauses the flow's schedules with a note naming the last run |

**Names.** Everything is named by the run log's id: branch `factory/flow-<process>/<run id>`, worktree
`~/.local/state/solo/worktrees/<repo>/flow-<process>/<run id>`, log and report under
`logs/<repo>/flow-<process>/`. An answer continues in the same worktree.

**The machine is held while some run has work in flight** (`engine/awake.py`; `caffeinate -s -i -w <pid>` on macOS,
`systemd-inhibit` on Linux, both from `sfactory/hostos.py`): Temporal's timeouts are server wall-clock timers, so a
laptop that sleeps mid-run would come back to timeouts that already fired. The hold is a function of state only; no
constant of time decides it (a test pins that). The worker keeps one hold for the runs it has in flight. A run is in
flight from its first activity until its turn ends, which its workflow module says (`turn_ended`): it is done, or it
waits on a person (an answer, the spend switch, a wave's yes), on another run (a run place) or on the engine's build.
The span between includes every wait the engine itself sets between two activities (a retry's backoff, a world
pause, a rollout's look), so none needs a timer to bridge it. A wait on the engine's build is not held: the build comes
from a deploy, which restarts the worker and so ends every hold anyway, and that wait can last hours. A run whose
workflow ends without its turn's end (terminated or reset from outside) is dropped at the next activity's end, when
the holder asks Temporal which of its idle runs are still open (one describe each). A worker that dies releases its
hold, because the hold watches its pid. An upkeep pass holds only while it says it is work (`awake.work`): delivery,
from the pass whose plan has a release on its way to ship by itself (`delivery.on_its_way`) to the first pass whose
plan has none.

- **No gap at a handover.** A run that waits on a person, or one not begun, holds nothing until the worker's first
  activity. Every face's start and signal (an answer, a resume, a start by hand, an action, an event, the spend switch,
  a rollout and its yes) waits for its record (`engine/recorded.py`, read your writes), and that wait holds the
  machine; the record is written by the worker's activity, which holds it by then. A flow's own `recorded` Update
  says when its record shows the change (`confirmed`); with no worker polling, the face is told at once that it is
  not yet seen. A test pins that every such service function waits there, and that no page waits on a run.
- **Held through a dark wake, woken from one only where it may be.** A Mac that slept anyway wakes for maintenance
  every few minutes and goes straight back, and holding off idle sleep (`-i`) does not stop that. So a hold also asks
  for no system sleep (`-s`), which macOS honours on AC only; with no gap between holds, that keeps a Mac that is
  awake awake, and lights no display. The machine is brought to a full wake (`caffeinate -u`, `hostos.wake_up`, which
  lights the display) in one place: the holder, when it sees a sleep while it holds. No test starts either:
  `tests/isolation.py` records what reaches `hostos` instead.
- **One record of the machine's sleeps** (`engine/sleeps.py`, `<state>/sleeps.jsonl`). It is read from the OS's own
  record of its last sleep (`hostos.last_sleep`: macOS keeps when it slept and woke; Linux counts its suspends), never
  guessed from clocks, with no threshold. Each sleep is named by the OS's mark of it, so two workers write it once.
  The holder reads it at every activity start, before the body runs, and at every heartbeat it relays; every reader
  reads it again before it asks. So a sleep is in the record before any step asks, whatever the step's kind. It keeps
  why a hold may not have held (`hostos.sleeps_anyway`: on battery). An OS that keeps no record says that whether the
  machine slept is unknown, and nothing reads it as a sleep. The Desk's run page reads the record against the run's
  steps ("Machine slept", with why); a run from before it keeps the marker its agent step wrote then.

**The agent session is a supervised process,** not model calls inside workflow code. The activity:
- starts the agent CLI through the existing runner (`sfactory/runner.py`) on the step's model, in **its own process
  group**, with a pidfile and a lock in the worktree, so a worker that died can't leave a second agent writing to
  the same branch;
- heartbeats every 30 s with progress, which is also how a cancel reaches it, and kills the process group on cancel,
  finishing only when it is gone (`WAIT_CANCELLATION_COMPLETED`), so `clean` never removes a worktree under a live
  agent; an agent stopped by a signal (a shutdown) is retried, not failed;
- waits for the worktree's lock until its holder lets go (a previous attempt unwinding, a person's session), beating
  meanwhile; a stop gives the group engine.toml's `stop_grace` (30 s, the one chosen time a stop may cost) after TERM,
  then KILLs it, and each member's exit is an event the OS gives (`hostos.watch_exit`), never a poll;
- a timeout during which the machine slept anyway (lid closed on battery) ends the step **interrupted**: no verdict,
  and it doesn't count toward the failures that pause a flow. The step runs again (the catalog's `sleep_retries`, 3);
  past that the run ends `interrupted` and a person resumes it, and the step runs again with the retries restored. The
  evidence is the machine's record: a sleep during the step's attempt, with the machine awake for less than the
  budget. Any other timeout (a hung or over-budget agent) is a failure. A script step that failed while the machine
  slept ends interrupted the same way.

**Large output stays out of history:** logs, diffs and reports live on disk, the run in the run log; payloads carry
paths and short summaries.

**People don't hold the run.** A human step opens in the inbox (`factory engine inbox`, the Desk) and the workflow
ends, holding nothing open. The answer (`factory engine flow answer`, or the Desk) starts a new `FlowWorkflow` on the
same run (trigger `answer`), which records it (`flow_answer`) and goes on. Who is asked, and when a step approves
itself, is trust (D-7, D-8: [factory-sdlc.md](../factory-sdlc.md)).

## 4. Schedules and pausing

- **Declared by the flow** (a `schedule:` trigger) as merged on each repo's default branch. `engine.schedules`
  reconciles one Temporal Schedule per trigger, ID `schedule/<repo>/flow-<process>-<n>`, starting
  `FlowWorkflow` directly: created, updated through `handle.update()`, or deleted to match, whenever `factory
  engine upgrade` or `reconcile` runs. `n` counts the flow's `schedule:` triggers alone (`flow.schedule_triggers`),
  so adding, removing or moving an event or manual trigger renames no schedule. Paused and its note are the flow's
  on/off switch and reconcile never changes it: an update keeps the schedule's own, a schedule made for a flow that
  already has some takes the flow's (off when all are paused, `schedules.carried`), and only a flow with none yet
  starts paused until it has run once by hand. That is also how ids numbered among all triggers (before 24 Dec 2026)
  moved: the first reconcile made the new id with the old one's state and deleted the old one. A repo that can't be read (its checkout or default branch gone, not opted
  in, its `.factory.toml` or flows refused by this build) keeps its schedules untouched and needs a person: the one
  read of a repo as merged (`schedules.read_committed`) says what is wrong and what to do, and reconcile, `factory
  engine status` and the Desk's Needs you all say it in those words. A key a newer factory removed is the usual
  cause: the repo's CI checks it at its own factory pin, the engine at the build it runs. When a
  refusal is that gap, not the repo's mistake, it says so (`install.newer_reads`): the source checkout's own code, run in a
  process of its own, reads the same ref without a refusal, so the problem is "the engine is older than the factory it was
  built from" and the fix is a deploy. It asks the code, never the error's words, so it holds for any key, section or flow
  field the factory adds; with no recorded source, or a source at the running commit, the refusal stays the repo's.
  **Landing a new setting: reader first.** A new key, section or flow field lands in two merges: the code that reads
  it, then (once the engine has deployed that merge, which delivery does by itself) the config that uses it. Landing
  both together leaves a window in which the engine's own build refuses the repo; the rescue (D-52) closes that window
  faster but cannot remove it. A run that starts in the window **waits, it does not fail**: `flow_start` asks the code
  (`install.newer_reads`) whether the repo is only ahead of this build, and if so the workflow says "waiting: the
  engine is catching up with this repo", asks again every 2 minutes, and is skipped with the reason only after 2
  hours without a deploy. A repo's own mistake still fails at once.
  **The engine's own release is not upkeep:** it is a rollout of delivery control, like any product's (§6, "The deploy
  source" and "How the engine ships"); there is no schedule for it (`reconcile` removes an older engine's
  `upkeep/auto-deploy`). An unchanged schedule is left alone and not reported: the server keeps a cron as calendars, so
  each schedule carries a digest of what reconcile built in its action's memo, and only a differing digest (or a drifted
  field) is updated.
- **Overlap policy `SKIP`:** a schedule never starts a second run while its last one is open.
- **Catchup window = Temporal's own:** a laptop that slept through 02:00 runs when it wakes, however long it slept;
  with `SKIP`, the ticks it missed are one run, not a replay.
- **Jitter 5 minutes,** so flows don't start on the same second.
- **Time zone:** cron means the engine's time zone (`engine.toml` `time_zone`, default the home machine's);
  Temporal applies daylight-saving changes. (Temporal suggests UTC to avoid surprises; a principal reads "Mondays
  06:00" as local, and the times used are far from the 02:00–03:00 change.)
- **One owner for "paused": the Schedule.** Its pause carries a note with the reason, and reconcile keeps both. New
  schedules start paused (`NEW_FLOW_NOTE`) until the flow has run once by hand; three failed runs in a row pause
  them (`flow_close`). `factory engine pause | resume --repo R --flow P` acts on every schedule of a flow; the Desk
  lists paused ones under Needs you, with Run once now and Resume. A run by hand or by an event is never blocked by
  a paused schedule.

## 5. Events

An `event:` trigger starts a flow when its event is emitted: by hand (`factory engine emit EVENT [--repo R]`), by
an event step of another run, or by the GitHub event reader, the schedule `events/poll` running `EventPoll` every
two minutes while some flow listens for a GitHub event (and deleted when none does), and by a pull request's own
event stream while a step waits on it (`PrListen`, [merge-gate.md](merge-gate.md) "Heard, not polled"). Every
listening flow in the repo starts with the event's data; a chain of flows starting each other stops at the catalog's `chain_depth`. The events
and their data: [factory-sdlc.md](../factory-sdlc.md).

**Production events** come from delivery control (below and [deployments.md](deployments.md) §4): each minute it
reads the products whose flows listen to production, or whose support is on, and sends `production.down`, `production.degraded`,
`rollout.failed` and `release.paused` once per change, with what it saw and what it hasn't sent yet kept in
`<state>/production-events.v<N>/`, named by `sfactory/stores.py` (at least once, deduplicated by each event's id: `emit` starts a listening flow once
per id), so neither the next turn nor a restart sends one twice (`engine/watch.py`). A rollout is news by its id: every
rollout told, or taken stock of, is kept (`told`, its id and start) for the run-log retention (`retention_days`), so a
read that widens (a record that lists its whole history when it cannot find where to stop, as at an engine switch) sends
none twice; an older engine's memory of the last read (`failed`, `healthy`) seeds it once, with every rollout that
ended before the newest of that read started (already past when it was written). Delivery control runs while a
project's [deploy] takes requests or such a flow listens.

**CI control** is the schedule `ci/control`, running `CiControl` every `poll_seconds` (engine.toml) while some served project declares
`[ci]` (kept when a project can't be read, deleted when none declares it): for each such project it routes CI by its
order of targets and re-runs what is stuck ([factory-ci.md](../factory-ci.md)). It starts no agent session, so the
spend switch doesn't hold it.

**Leftover test servers** are stopped by the schedule `upkeep/test-servers`, running `TestServerSweep` every 10
minutes (always there). A Temporal test server whose test run was killed midway can't be stopped by that run, and
macOS never stops a child when its parent dies; every repo's tests start their servers through
`factory_runtime.testing`, which stops a server the moment its run is gone and sweeps when the next run starts, so
this sweep is the layer for a machine where no test runs for a while. It stops only an SDK-downloaded test server of
this user whose test run is gone (`factory_runtime/testing/servers.py` has the rule); what it stopped, or could not,
goes to the action log (who `engine`), and `factory engine status` and the Desk's Engine page say it for a day.

The same pass removes the **lock files of step attempts** a crash left. Each step attempt's lock (`locks/` beside the
run log, flow.py `_one`) goes as its holder ends, removed while still held; whoever gets a lock checks that its path
still names the file it locked, so a waiter on a removed file locks the path anew and never holds it beside a
newcomer (sfactory/locks.py). The sweep removes only a file no one holds.

## 6. Deploying new engine code: Worker Versioning

Every workflow type is **Pinned**: a run finishes on the code it started with, so changing workflow code never
breaks a run in flight and needs no patching. A run that waits for a person has already ended, so it holds no build.

- **Build ID** = a hash of every file the build contains (the paths of `SNAPSHOT`: `engine/`, `runtime/`,
  `plugins/factory/`, minus caches and tests), so what the worker and the Desk read at run time (a report template, a
  flow, a document template, a skill, the server's compose file that each deploy applies) is part of it: it can never
  change without a new build. A merge that changes none
  of those files (docs) deploys nothing.
- **A run is pinned to the flow it started with.** `flow_start` pins the default branch's commit to a git ref per open run
  (`refs/factory/flows/<run>`, `sfactory/flow.py` `pin_run`), and every step, answer and page about the run reads the flow,
  the configuration and the skills at that commit, never at the branch as it is now: a step that runs on the build the run began
  on never meets a configuration written for a later build. A step's own commands and agents read the settings there too
  (`sfactory/config.py` `governing_ref`); only a check of a tree reads the tree's files. The pin goes when the run ends;
  a resumed run takes a new one, of the branch as merged then, so a fix to the flow or its settings applies. A failure of an activity outside a
  step's own result (`flow_fail`) ends the run `failed` with why, so no run stays open saying Running.
- **Each build is frozen:** its committed code is copied to `~/.local/share/solo/engine/builds/<build>`
  with its own virtualenv and its own worker service, so restarting a worker never runs another build's code.
- **Upgrade** (`factory engine upgrade`, which a rollout of delivery control or a person's Deploy starts, or you by hand), in this order: start a
  worker on the new Build ID next to the old one; set it **Current** in Worker Deployment `factory-engine`; restart
  the desk's service onto it (so no build is deleted from under the desk); reconcile, which moves the engine's upkeep
  onto it (below); retire each old build nothing open is pinned to; delete the server's records of old builds
  (below); delete the old stores' files (below). This is the rainbow deployment Worker Versioning requires (rolling
  replacement isn't supported).
- **How the engine ships.** The factory declares itself a product (`[deploy] record = "factory-engine"`), so its
  release is the one CD flow every product has (deployments.md §4): delivery control (the machine's `delivery` feed) takes the
  newest merge to the default branch whose CI gate passed, and, when the environment's **gate** is `auto` (the default:
  it ships by itself) or after a person's yes (`ask`, in the Inbox), starts a **rollout** (`RolloutWorkflow`: ask the
  record, wait until the build runs, soak, stop on a pause or a rollback). All of it is workflows behind the Production
  page, whose settings (gate, soak) are the standard policy, changed by PR like any product's; nothing here is a private
  loop. The record behind it (`EngineBuilds`, deploy/records.py) is what makes the engine different from FamilyOffice's
  GitHub Deployments: a request starts `factory engine upgrade` of that commit (`sfactory/enginedeploy.py`, the same
  deploy a person's Deploy button starts, waiting up to 90 s for one that already runs); each deploy is a rollout with
  the deploy's own id, `deployed` only while its commit is the build that runs, `superseded` once another replaced it
  (so a person's rollback reads as one and nothing redeploys what was rolled back until the next merge), `failed` when
  its upgrade failed or never said how it ended (and delivery then holds that release: never retried by itself). A merge
  that changes no file a worker runs is a no-op upgrade (same Build ID). **Its health is the same mechanism every
  product's is** (sfactory/deploy/health.py): the factory's `[deploy]` declares `health = { path =
  "/api/v1/health", parts = "services" }` and a soak, the record gives the instance its address (the Desk's own:
  capability `address`, so no machine-specific `url` is written into the repo), and `GET /api/v1/health`
  (`engine/health.py`, no token, still Host-checked, facts and never data) answers in the format the probe reads: the
  engine's own vitals, the Temporal server answering (`temporal`), the build that runs being the one the server
  routes to (`build`), and a worker of it polling (`worker`). The Desk's header says the same words, from the same
  function. So the Production page shows the engine's health, a rollout of the engine ends only once its health has
  held for the soak (a build that does not come up healthy stops the rollout, and that release is held: never
  retried by itself), and a change in it is sent as an event for flows that listen (`production.down`, so the
  incident flow). There is no automatic rollback: asking for the older release (the Production page) is it.
  **A product ahead of the engine** (it merged a setting this build predates, so this build refuses its config and
  delivery cannot read what to ship) is the one case delivery cannot handle alone: the `delivery` feed ships the engine
  to it first (`engine/rescue.py`, `judge`): the deploy source's newest commit whose checks passed by the policy
  delivery compiles from the source's own settings (`merge_settings.policy`, its CI fields mapped by one function,
  `merge_settings.ci_fields`: a check the repo calls plumbing never holds it), once
  per commit, never back, never while a deploy runs. A source is **fetched first** whenever any repo cannot be read, and the repos are judged again against it: a source that predates the new setting cannot tell "ahead of the engine" from "wrong", so judging before fetching would never ship the first release that adds a setting (it did not, once). "Ahead" is decided against
  the deploy source's code (`install.source_reads`, the one run of the code a deploy would build: whether it reads the
  repo is its exit code alone; after that it says the repo's CI fields by its own `ci_fields`, or why it cannot), kept
  per commit of the repo and of the source (`Committed.source_ci`). **Behind is a stated
  state, never a silence:** `judge` ships, or returns the one reason it does not (`rescue.Reason`: `source` the source
  could not be fetched, `repo` its code refuses the repo too, `nohead`, `current` the engine runs the source's newest
  commit, `gate` the source's own CI settings cannot be read, `github`, `unpassed` no newer commit passed its checks,
  naming the gate and the newest verdicts, `tried` that commit was deployed once (failed, unknown or done) and a person
  decides, `history` the running commit is not in its history, `busy` a deploy of it runs or cannot start; `level` when
  every repo reads, which says nothing). The reason's line (`engine rescue <reason>: ...`) is the delivery feed's
  `FeedResult.verdict`, kept apart from its news (and leading its message), which `factory engine feeds`, the API and
  the Desk show; `ops.snapshot` puts that verdict alone on the repo's "engine is older" finding
  (the Desk's engine page, the API's repo read, `factory engine status`) for as long as the state holds, rewritten at
  every read. A rollout is pinned to the build it started on,
  so the old build is retired by the first upgrade after the rollout ends. A product's `[ci] gate` decides which merges
  count as releases, so no engine setting says it.
- **The deploy source** (`sfactory/enginesource.py`; `factory engine deploy-source`; the API action
  `deploy-source-set`): where the commit a rollout asks for is **built from**, not which commit ships. By default a
  **deploy-only clone of origin nobody edits**, so what the principal has checked out, edited or committed while working
  never decides what the engine runs, and a merge goes live without anyone pulling it. One machine-wide file beside the
  builds, `deploy-source.toml` (absent: every default; not a key of engine.toml, which an older build would refuse; it
  names no project, so it holds for every repo the engine serves):

  | Key | Options | What it decides |
  |---|---|---|
  | `from` | `origin` (default) · `checkout` | `origin`: a clone of `url` (default: the `origin` of the checkout the engine was installed from) at `path` (default `<share>/deploy-clone`), fetched before each deploy; `checkout`: the checkout at `path` (default: the one the engine was last deployed from) exactly as it is: it can only deploy the commit it is at, never its working tree |
  | `url`, `path` | text | what to clone, and the folder |

  A new way to get the code is one class in `enginesource.SOURCES` keeping the contract in `tests/test_enginesource.py`
  (`Source`: `refresh`, `branch`, `head`, `place`); a new key or option is one entry in the file's
  registry (`SETTINGS`), so the CLI, the API action and the Desk's form all say it. What keeps it safe:

  - **Only merged code.** The clone's tree is always a detached checkout of a commit of `origin/<default>`; `place`
    refuses any other commit (a local-only or unmerged one), and a folder that is not that clone, or is the clone of
    another origin, is refused and never overwritten.
  - **Atomic and untouched while it is used.** The first clone is made beside the folder and renamed (a kill leaves nothing
    a later pass would take for a clone), and nothing touches the clone while a deploy runs from it.
  - **Said and changed on the Desk, the CLI and the API: one action.** The Production page's "How releases reach
    production", for the factory's own product, shows the gate and where the code comes from; **Change…** reviews before
    → after, then applies. The same change is `factory engine deploy-source set K=V` and the API action
    `deploy-source-set` (`POST /api/v1/engine/deploy-source`, with `/preview`), logged as who made it. Because the API
    is the only door (fleet.md §2), it is managed the same way from any machine: `factory fleet do deploy-source-set
    from=checkout` on a joined machine reaches the control plane's engine with that person's token, and so does any
    HTTP client with an `act` token; nothing connects in to a machine.
  - **What this does not reach.** The engine is the control plane's: one per fleet. A machine that only runs the agent
    or a CI runner has no engine to deploy; keeping *its* factory install current is "work its agent pulls" (fleet.md
    §5), which is not built (it is #140's other half: the laptop's skills and hooks follow `main`). A product's own
    production on another machine is already managed from the Desk through its record and delivery policy
    (deployments.md §4), not through this.

- **Retire:** a build may stop once it isn't Current, the server calls it drained (its own drainage status, which
  waits out its visibility's lag after the build stopped being Current) and no open run is pinned to it, counted at
  that moment from the server's visibility in every open status (Running, Paused, and any other that isn't closed:
  `ops.pinned_query`). Its worker is stopped and its directory deleted; its worker log moves to `logs/retired/`, kept
  for the run-log retention (`retention_days`) so a stall can still be read, and the upkeep pass
  (`TestServerSweep`, `install.prune_retired_logs`) removes it after. Each old build is read once
  (`drained`): one not drained yet, including the build the deploy just replaced, stays up, idle, and is retired at
  the first upgrade that finds it drained; nothing waits for it. `factory engine status` and the System page say
  which are kept ("kept: N builds draining (oldest since T)").
- **The server forgets old builds** (`factory engine forget-versions`, `ops.forget_versions`, run by upgrade after
  retire): every version of Worker Deployment `factory-engine` that is neither Current nor installed on this machine,
  drained (or never Current) and with no run pinned to it is deleted from the server. The server refuses a version
  whose worker still polls (it remembers a stopped worker's polls for a few minutes) or whose drainage it hasn't
  re-checked yet; that one is kept and goes at a later upgrade, so a build retired now leaves the server at the next.
  Upgrade's output names the versions deleted.
- **Upkeep moves to the new build.** The engine's own upkeep is never a person's run nor a flow's, so it never keeps
  an old build alive. `engine/workflows/__init__.py` owns the list (`UPKEEP`): the feeds (`FeedWorkflow`), each
  project's pull request streams (`PrListen`) and the scheduled passes (`CiControl`, `EventPoll`, `TestServerSweep`).
  An entity that runs on (a feed, the streams) takes the `move` signal from reconcile (`ops.move_upkeep`, on every deploy and every `reconcile`) and
  continues as new after the read in flight; its next run's first task goes to the Current build and is pinned there,
  so its history is never replayed by other code and nothing is lost (it carries its intervals and its last full
  read). A scheduled pass ends within minutes on its build and the next one starts on the new build. A flow's run
  and a rollout (`RolloutWorkflow`) finish on their own build. A feed never ends on its own either: a read that fails
  is said on its status and tried again next turn, so reconcile only ever starts a feed for a project that has none.
- **No state from an old schema stays.** A store whose format changes takes a new version, in its file's name
  (`<name>.v<N>`), never a migration, so a build still finishing its runs keeps its own file. `sfactory/stores.py`
  owns every versioned store's name and version (`runs`, the run log; `api`, the API's tokens; `production-events`,
  what delivery control saw; `support`, the case log), and code takes the path from it (a test refuses a `.v<N>` name built anywhere else).
  After retire, upgrade deletes, by the current build's own frozen `stores.py`, each store's files in the state
  folder older than its version there (a database with its `-wal`, `-shm` and `-journal`, and the unversioned name a
  store had before its name carried a version), except what another installed build uses (read from its own
  `stores.py`) and any file a store's environment variable (`FACTORY_RUNS_DB`) names in the upgrading process or any
  engine service's environment (engine.toml names no store path). A newer version is never deleted, so a rollback to
  older code never loses a newer schema's run log. When a run log goes, so does each `outputs/<run>` folder no
  remaining run log names (all kept when one can't be read). Nothing is backed up: in development a session's CLI
  that isn't upgraded starts a new file at the next upgrade. Upgrade says what it deleted; while any build's
  `stores.py` can't be read (one older than that file, another shape), nothing is deleted, it says so, and the
  upgrade goes on. Stores rebuilt in place from their source (the tasks projection, the usage cache) and the
  registry aren't versioned by name.
- **First install** sets the first version Current; without that, no workflow tasks reach a versioned worker.

## 7. Observability and failure

- The run log is the record of every run, the engine's and developers' sessions alike: `factory engine status`
  prints the schedules (paused or not, and why), recent runs and the spend switch; the Desk's Runs page reads the
  same, and an engine run's log is at `/log?run=<run id>`.
- The Temporal UI (port 8243) shows every workflow, its activities and their summaries, under the IDs above.
- The engine reports its own health: server reachable, worker polling, schedules matching config, ports free.
- Every change by the CLI or the Desk (pause, resume, run, answer, emit, spend, deploy) is appended to
  `<state>/actions.jsonl`.

## 8. Tests

- **Activities** (`ActivityEnvironment`): a whole run prepare → session → report → clean; worktree reuse and
  replacement; a cancel that kills the setup and the agent's group; stale-agent kill, lock, reused pids; retried vs
  failed agents; sleep detection and when a sleep excuses a timeout.
- **Flows in the engine**, against a local Temporal server with a Pinned worker set Current: a run that waits for a
  person and goes on after the answer; a rejection; events reaching listeners and a chain stopped at its depth; the
  spend switch off holding a run at its agent step until it is on (and, on a time-skipping server, the signal and
  no timer beside it: the upkeep pass sends a missed one again); a merged PR read from GitHub starting its flow once; `schedule:` triggers
  becoming schedules; three failures in a row pausing them.

## Sources

- Workflow ID reuse and conflict policies: https://docs.temporal.io/workflow-execution/workflowid-runid
- Schedules (overlap, catchup, jitter, pause, UTC, workflow IDs): https://docs.temporal.io/schedule
- Long-running activities, heartbeats, cancellation, timeouts:
  https://docs.temporal.io/encyclopedia/detecting-activity-failures
- Worker Versioning (Pinned, rainbow deployments, server ≥ 1.29.1):
  https://docs.temporal.io/production-deployment/worker-deployments/worker-versioning
