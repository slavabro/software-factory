# Review: #479 — The Desk answers slowly

**Design:** [design.md](design.md)

## What This Does

Makes the Desk's pages answer at once by keeping three slow reads behind the pages, as every other slow read already is.

- The engine's state (Overview, Projects, Engine, Flows) is re-read whole on each load, and eight loads queue on the Desk's one Temporal loop (measured: 0.7 to 2.0 s each).
- The Production page recomposes its view on every load (20 git calls) though a kept reading for it exists; the Inbox opens each waiting run's files and every project's support log on every load (0.18 to 0.30 s). Same class of cause, same layer.
- Each is now read through the Desk's reading layer: a page takes the last answer at once and a refresh runs behind it. An action makes the next look read again.
- A down engine is never kept: the pages show it down within about a minute (the look after the refresh that follows a read older than a minute; they say how old the read they show is), and the health probe (`/api/v1/health`) reads the engine on every call.

## Modified Files

- `engine/engine/readings.py`
  Declares the `inbox` reading (expired by any action).
- `engine/engine/desk/server.py`
  `live()`, `/production`, `waiting()` and the Inbox page read through the readings; `warm()` primes them.
- `engine/tests/test_desk.py`
  Several requests make one read, per page; a change reads again; a failure is not kept.

Also in the design folder: `timing.py`, which times the pages in-process (once and 8 at once) so the PR shows the same table on main and on the branch.

Totals: 0 new, 3 modified

## Promises That Change

- The engine's view, the Production page and the Inbox may be up to a minute (the inbox 15 s) old unless you changed something; a change shows at once.

## Open Questions

- One declared reading (`inbox`) is added; the others already existed.
- The Inbox's own time could not be split further in the sandbox; the person answering times it on the engine's machine after rollout.
