# Review #749: red CI rerun once, not on every call

## What is wrong
By hand, `factory pr checks N` forgets it already asked for a rerun, so each call reruns red CI again (9 reruns in 90 minutes on one PR).

## The fix
Ask the CI system instead of a file: a run that was rerun is on attempt 2 or more. `check_once` reads that through a new forge question, `reran(head)`. A rerun still going means wait. The file keeps only the "rerun has not shown yet" note between reads.

## What changes
- `forge.py`, `github.py`: the new question.
- `checks.py`: the rule reads it, the same in a flow run and by hand.
- `tests/test_merge.py`: the CLI path called twice reruns once.

## Decisions for you
- A rerun pressed by a person on GitHub uses up the one automatic rerun (recommended: yes).
- If `gh run list` lacks `attempt`, use the API's `run_attempt` inside the same method.

## Modified Files

- `plugins/factory/sfactory/merge/forge.py`
  Port: `reran(head)`, whether CI already ran a run of the head again
- `plugins/factory/sfactory/merge/github.py`
  `reran` from `gh run list --commit HEAD --json attempt`
- `plugins/factory/sfactory/merge/checks.py`
  Read the re-run from the forge; the file keeps only the wait for it to show
- `tests/test_merge.py`
  FakeForge `reran`; CLI path (`out=None`) twice on a red head reruns once; a GitHub forge test

Totals: 0 new, 4 modified, 0 deleted
