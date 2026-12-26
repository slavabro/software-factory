# Review: #747 — A script step the machine slept through ends the whole run failed

**Design:** [design.md](design.md)

## What This Does

A script step that the machine sleeps through runs again, as an agent step does, instead of ending the whole run failed.

- The workflow now catches a script step whose heartbeat stopped and asks the same question the agent step asks: did the machine sleep?
- If it slept, the step runs again with no failure counted; if not, it is a failure outside the change, retried by the flow's usual rule.
- The run is never ended as an engine failure for this.

## Promises that change

- A script step the machine slept through runs again and the run goes on.
- A script step whose heartbeat is lost with no sleep is retried by the flow's rule, not ended as an engine failure.

## Modified Files

- `engine/engine/workflows/flow.py`
  `_exec` catches a lost `flow_exec` and ends the step through `flow_end`, behind `workflow.patched("script-step-lost")`; `_drive` and `_exec_until_done` go on when the step ended interrupted or failed
- `engine/tests/test_flow_engine.py`
  Tests: a script step lost while the machine slept runs again; one lost awake is the world's failure, retried

Totals: 0 new, 2 modified, 0 deleted

## Open Questions

- A step lost before it began is left as it is today (the run ends); recommended, since no step ran.
