# Review: #387 — Both executors stay, configurable and enforced where a run starts, and one record of a wait puts every person's decision in the inbox

**Design:** [design.md](design.md)

## What This Does

Makes "where a flow runs" a setting that every way of starting a run obeys, and makes a run waiting for a person show up in the inbox the same way whether the engine or a session holds it.

- A flow's own `runs_in` says where it may run; a flow that says nothing takes one project default (`[sdlc] runs_in`, `engine` unless changed through a settings change). The Desk's "Runs in" can show a flow as "Project default" and put it back on it.
- One function decides whether a run may start in an executor. `factory sdlc run start`, the engine, the Desk and `factory task run` all ask it; schedules and bindings read the same setting. A refusal names the command that starts the flow where it may run.
- One function records "this run waits for a person", used by both executors. A session now records the wait as soon as it reaches a human step, so the decision is in `factory inbox` and the Desk inbox with its brief and answer command, even after the conversation ended (the #365 case).
- One function reads waits: the inbox, the Desk's "Waits for you" marks and the engine CLI's run line all come from it, so they can no longer disagree.
- Runs already open when the setting changes are untouched. A wait has no deadline (as today); the inbox shows how long it has waited.

## Data Changes

- Nothing stored changes: a wait is the open human step the engine already writes, so there is no migration. One new config key, `[sdlc] runs_in`.

## New Files

- `plugins/factory/sfactory/starts.py`
  The one owner of "may this run start here" and the only way a run begins.
- `tests/test_starts.py`
  Starts every shipped flow from each executor and proves the refusal and the allowance; checks no code reads `runs_in` or inserts a run around it.
- `tests/test_waits.py`
  Reproduces #365 first (it fails on today's code), then proves the session side of the one wait function and that the reader holds up when one run can't be read.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  Adds the one wait-recording function and the session's "move on" that calls it at a human step. The shared "what runs next" stays free of side effects, so the engine's retried step does not write a wait.
- `plugins/factory/sfactory/brief.py`
  The one reader of waits, used by the CLI inbox and the Desk.
- `plugins/factory/sfactory/sdlc.py`
  Session start, next and answer go through the new start check and wait recording; `factory sdlc check` reports a flow no executor can run and an unknown name in the project default; `sdlc show` prints the executors a flow really gets.
- `plugins/factory/sfactory/config.py`, `plugins/factory/sfactory/settingskinds.py`
  The project default and its settings change; the list of executors stays only in the catalog.
- `plugins/factory/sfactory/doctor.py`
  Its self-test starts through the same start function.
- `plugins/factory/sfactory/bindings.py`, `engine/engine/actions.py`, `engine/engine/schedules.py`
  Stop reading `runs_in` themselves; ask the one owner.
- `engine/engine/activities/flows.py`
  The engine's start and wait call the shared functions; if the flow can't be read the run still waits, and any other error is retried.
- `engine/engine/ops.py`
  The Desk inbox and its "Waits for you" marks read through the one reader, and no longer skip a session run in a repo the engine does not host; the block picker and the "Runs in" field honour the project default.
- `engine/engine/cli.py`
  A run at a decision now reads "Waits for you" (it read "Running" before, and a run between steps read as waiting).
- `docs/factory-sdlc.md`, `docs/factory-toml.md`, `plugins/factory/skills/run/SKILL.md`
  State the rule once and point to it.
- Seven test files extended, root and engine suites each testing their own side.

Totals: 3 new, 21 modified

## Key Decisions

- Why does each executor record the wait itself, not the shared "what runs next"? The engine runs that shared step as a retried activity; giving it a write would record the wait twice and build the brief twice. Both executors still record through the one function.
- Why no flag to pick an executor? Each starter already is an executor (`sdlc run start` is the session; the Desk, `factory task run`, schedules and `factory engine flow run` are the engine), so naming the command names the executor.
- Why does a session wait keep its brief without the written views? Those are a paid agent pass; the facts are kept at once and `factory brief RUN` writes the rest on request.

## Open Questions

- Which is "the status line's Waiting for you"? Recommended: the engine CLI's run line and the Desk's marks (the only places the words are in this repo), now fed by the one reader.
- Should the Desk have an Answer button for a session run? Recommended: no; show the answer command, as the task asks.
- Should the project default be `engine` only, or both? Recommended: `engine`.
- Should a recorded wait have a deadline (remind or escalate)? Recommended: not here; a follow-up task adds it on the one wait function, for both executors.
- Should the project default also pick the executor for a flow that allows both? Recommended: no; every starter already names its own.
- Does a person need a flag to name an executor? Recommended: no; the command names it.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
