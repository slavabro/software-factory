# Review: #726 the engine's silent rescue

**Verdict.** The rescue could stay silent for nine reasons; the fix makes each one a named reason shown on the Desk, the API, the CLI and the feed's message while it holds. It also keeps retired worker logs and stops the repeated `rollout.succeeded`.

**What you decide**
- Approve typing the rescue's outcome (one module, one stored verdict, no new setting or page).
- Approve that the build does not change how the rescue judges CI: the 18 hours cannot be pinned from disk (the log is gone). The likeliest cause is the default CI policy; the first held verdict will name it, and then a follow-up reads the repo's `[ci]` by the source's code.

**Big picture**
- Every exit of `rescue` returns a reason; only one of eleven values starts a deploy.
- The Desk's "engine is older" finding gets the reason and what to do; the feed message says it.
- The worker log of a retired build moves to `logs/retired/` and is removed after the run-log retention.
- The 100+ events in one second were one read, not one event many times: a widened window made old rollouts look new. A high-water mark fixes the class.

**Zoom.** Ruled out from disk: a non-descendant (git says it descends), a commit already tried (no deploy record 25 Dec 09:17Z to 26 Dec 06:42Z), head equal to running.

**Open questions:** see the design.

## New Files

- `engine/engine/rescue.py`
  `Reason`, `Verdict`, `judge` (the old `rescue` logic, one reason per exit), `keep`/`read` of the verdict, `explain` (the verdict as the finding's words)
- `engine/tests/test_rescue.py`
  contract: one test per reason, each also through the Desk finding; the 25 Dec replay

## Modified Files

- `engine/engine/feedkinds.py`
  `rescue` and its body leave; `_delivery_read` calls `rescue.run` and puts a held verdict in the feed's message
- `plugins/factory/sfactory/stores.py`
  the `rescue` store (the verdict, one JSON file; owner `engine/rescue.py`)
- `engine/engine/ops.py`
  `_repo_view` and `reconcile` pass an "engine behind" problem through `rescue.explain`, so the Desk, API, CLI and reconcile say the reason
- `plugins/factory/sfactory/engine.py`
  `retire` moves the worker log to `logs/retired/` and removes retired logs older than `Shared.retention_days`
- `engine/engine/watch.py`
  a rollout is news only when it is past the newest one already seen (high-water mark), not whenever it is absent from the last window
- `engine/tests/test_feeds.py`
  the `rescue` tests move to `test_rescue.py`; the delivery read test asserts the message
- `engine/tests/test_production.py`
  the burst: a window that widens sends no old rollout
- `tests/test_engine_install.py`
  `retire` keeps the log, prunes by retention
- `docs/designs/engine.md`
  the rescue paragraph (D-52) says the verdict and its reasons; production events say the high-water mark

Totals: 2 new, 9 modified, 0 deleted
