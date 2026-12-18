# Review: #387 — Both executors stay, configurable and enforced where a run starts, and one record of a wait puts every person's decision in the inbox

**Design:** [design.md](design.md)

## What This Does

Makes "where a flow runs" a setting that every way of starting a run obeys, and makes a run waiting for a person show up in the inbox the same way whether the engine or a session holds it.

- A flow's own `runs_in` says where it may run; a flow that says nothing takes one project default (`[sdlc] runs_in`, `engine` unless changed through the existing settings change).
- One function decides whether a run may start in an executor. `factory sdlc run start`, the engine, the Desk, `factory task run` and schedules all ask it, and a refusal names the command that starts the flow where it may run.
- One function records "this run waits for a person". The session path now calls it when it reaches a human step, so the decision is in `factory inbox` and the Desk inbox with its brief and answer command, even after the conversation ended.
- Runs already open when the setting changes are untouched.

## Data Changes

- Nothing stored changes: a wait is the open human step the engine already writes, so there is no migration. One new config key, `[sdlc] runs_in`.

## New Files

- `plugins/factory/sfactory/starts.py`
  The one owner of "may this run start here" and the only way a run begins.
- `tests/test_starts.py`
  Starts every shipped flow from each executor and proves the refusal and the allowance.
- `tests/test_waits.py`
  Proves both executors record a wait through one function, and that the inbox and status words agree in every state.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  Adds the one wait-recording function; the session's `next` calls it at a human step.
- `plugins/factory/sfactory/brief.py`
  One reader of waits, used by the CLI inbox and the Desk.
- `plugins/factory/sfactory/sdlc.py`
  `run start` goes through the new start check; `factory sdlc check` reports a flow no executor can run.
- `plugins/factory/sfactory/config.py`, `plugins/factory/sfactory/settingskinds.py`
  The project default and its settings change.
- `plugins/factory/sfactory/bindings.py`, `engine/engine/activities/flows.py`, `engine/engine/actions.py`, `engine/engine/ops.py`, `engine/engine/schedules.py`
  Stop reading `runs_in` themselves; ask the one owner. The Desk inbox no longer skips a session run in a repo the engine does not host.
- `engine/engine/cli.py`
  A run at a decision now reads "Waits for you" (it read "Running" before, and a run between steps read as waiting).
- `docs/factory-sdlc.md`, `docs/factory-toml.md`, `plugins/factory/skills/run/SKILL.md`
  State the rule once and point to it.
- Four test files extended.

Totals: 4 new, 16 modified

## Key Decisions

- Why no flag to pick an executor? Each starter already is an executor (`sdlc run start` is the session; the Desk, `factory task run`, schedules and `factory engine flow run` are the engine), so naming the command names the executor.
- Why does a session wait keep its brief without the written views? Those are a paid agent pass; the facts are kept at once and `factory brief RUN` writes the rest on request.
- Why the default `engine`? It is the regular way; a flow that needs a session says so.

## Open Questions

- Which is "the status line's Waiting for you"? Recommended: the engine CLI's run line and the Desk's marks (the only places the words are in this repo), now fed by the one reader.
- Should the Desk have an Answer button for a session run? Recommended: no; show the answer command, as the task asks.
- Should the project default be `engine` only, or both? Recommended: `engine`.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
