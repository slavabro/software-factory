# Review: #479 — The Desk answers slowly

**Design:** [design.md](design.md)

## What This Does

Makes the Desk's pages answer at once by keeping the engine's state behind the pages, as every other slow read already is.

- Every page that shows the engine re-read it whole on each load: a Temporal health check, one call per schedule, a git read per repo and per-build counts, one after another. The kept reading for it was declared and never used.
- `live()` now returns the last answer at once and refreshes behind the page; a change (pause, resume) makes the next look read again.
- A down engine is still shown as down at once and is never kept.

## Modified Files

- `engine/engine/desk/server.py`
  `live()` reads through the existing `engine.state` reading; `warm()` primes it.
- `engine/tests/test_desk.py`
  Several requests make one engine read; a change reads again; a failure is not kept.
- `engine/tests/test_readings.py`
  Every declared reading must be used, so this cannot be missed again.

Totals: 0 new, 3 modified

## Promises That Change

- The Desk's engine view may be up to a minute old unless you changed something; a change shows at once.

## Open Questions

- The engine's own round trips could not be timed from the build sandbox: the build step times them on the engine's machine and the PR shows before and after.
