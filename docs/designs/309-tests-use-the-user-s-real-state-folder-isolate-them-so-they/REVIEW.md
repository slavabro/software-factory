# Review: #309 — Tests use the user's real state folder

**Design:** [design.md](design.md)

## What This Does

Lets the engine's tests run inside an agent's box, and makes the box's database refusal recognised as the box.

- The box digest also recognises "unable to open database file" as a box refusal, with a test that the same words elsewhere are not.
- The four Desk tests that open a store under the real state folder take their state from the tests' own temp folder.
- A guard test fails, naming the path, whenever a Desk read reaches the user's real state again.
- The Temporal test is changed only if its failure is a state path; if it is the box's allow list, the report says so.

## Modified Files

- `plugins/factory/sfactory/agentresult.py`
  `BOX_SIGNATURES["claude-stream"]` also matches sqlite's "unable to open database file"
- `tests/test_agentresult.py`
  A failed shell result with that wording is a box refusal; the same words in a passing command or the agent's own text are not
- `engine/tests/test_isolation.py`
  A guard: the state, run log, tasks and every store path a Desk test resolves lie under the tests' own state, never under `~/.local/state`
- `engine/tests/test_desk.py`
  The four Desk tests the box run named take their state from `Isolated`/`STATE`, as their neighbours do (the exact lines are found by step 1 of the checklist)
- `engine/tests/test_flow_hold.py`
  Only if the Temporal start in the box is a state leak, not slowness: its server's files go where the tests' state says

Totals: 0 new, 5 modified, 0 deleted

## Open Questions

- The named folder no longer exists in the code and the tests pass outside the box, so the build reproduces in the box first.
