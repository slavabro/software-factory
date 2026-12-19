# Review: #393 — A failed step check goes back to the agent, and a failure says which check and why

**Design:** [design.md](design.md)

## What This Does

When a step's closing check fails, the agent is told what failed and gets another go in the same session, and a step that still fails says which check and why.

- The engine runs the checks itself after the agent says it is done, and sends a failing check's name and output back.
- Two extra turns by default (a setting per flow), within the run's cost cap and the step's time budget.
- A failure records the check's name, exit code and output in the step's note, the engine log and the run's result, not only by re-running it by hand.

## Data Changes

- No stored data changes. Two settings are added: `limits.check_retries` (per flow) and `[agent] resume_args`.

## Modified Files

- `engine/engine/workflows/flow.py`
  The loop: run the agent, check, send back, check again.
- `plugins/factory/sfactory/flow.py`
  Runs the checks without closing the step; keeps more of a failing check's output.
- `engine/engine/activities/flows.py`
  A new check activity; the failure written to the log.
- `plugins/factory/sfactory/runner.py`, `config.py`, `sdlc.py`
  The resume option and the bound.

## Risks and Open Points

- The step row's `cause` is a retry-routing word, so the reason goes in the step's note instead; where the Desk shows it was not traced and is the first build step.
- Whether `--continue` resumes the right session is proved in the build.
