# Review: #309 — Tests use the user's real state folder

**Design:** [design.md](design.md)

## What This Does

Lets the engine's tests pass inside an agent's box and makes the box digest recognise sqlite's refusal. It starts from the earlier run's finding (PR #720): the state leak does not reproduce, and the one failing test reads the process table the box hides.

- The deploy-lock Desk test skips inside a run, as two other tests already do for the same cause.
- The box digest also recognises "unable to open database file" in a failed command, with a test that the same words elsewhere are not.
- The four Desk tests and the Temporal test are left alone: they did not reproduce.

## Modified Files

- `plugins/factory/sfactory/agentresult.py`
  `BOX_SIGNATURES["claude-stream"]` also matches sqlite's `unable to open database file`
- `tests/test_agentresult.py`
  A failed shell result with that text is a box refusal; the same text in a passing command or the agent's own words is not
- `engine/tests/__init__.py`
  Export `IN_A_RUN` beside `STATE`
- `engine/tests/test_desk.py`
  Skip `test_a_second_deploy_is_refused_while_one_runs` inside a run

Totals: 0 new, 4 modified, 0 deleted

## Open Questions

- The earlier review dropped the sqlite signature (the text also appears for a folder never made). You asked for it; recommended: add it, scoped to a failed shell result.
- PR #720 is closed as superseded by this run's PR.
