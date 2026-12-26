# Review: #726 the engine's silent rescue

**Verdict.** The rescue could stay silent for ten different reasons; each is now a named reason carried in the delivery feed's own result and shown on the Desk's "engine is older" finding. The likely cause of the 18 hours is fixed too: the rescue judged CI with a default policy instead of the repo's own gate. Retired worker logs are kept, and the repeated `rollout.succeeded` is fixed by remembering rollout ids.

**What you decide**
- Approve that the old state file is seeded from what it already told (its `failed`/`healthy` lists), so no minute is missed: a rollout appearing in the first read after the upgrade is sent once.
- Approve that the "needs you" line of `reconcile` stays as it is; the finding on the Desk, API and CLI carries the reason.

**Big picture**
- No new store: the reason is the delivery feed's `FeedResult.message`, already shown by the Desk, the API and the CLI. The repo's "engine is older" finding adds that message.
- Eight silent exits, ten causes, twelve typed reasons (the ten, a new `gate`, and `shipping`). One test each, and a test that fails when a reason has none.
- The cause: the rescue judged CI as if every check gates. It now reads the repo's `[ci] gate` and plumbing with the deploy source's own code (kept per source commit), so a red plumbing check no longer blocks shipping, and a red gating check holds with its reason.
- The burst was 107 distinct rollouts read in one turn: the state kept 3, the read returned the whole history when it could not find the release before the current one (a fresh build). Rollouts are now told by id, kept for the run-log retention; no start-time mark, no store version bump.
- A retired build's worker log moves to `logs/retired/`; the existing upkeep pass removes it past `retention_days`.

**Zoom.** Ruled out from disk: a non-descendant, a commit already tried (no deploy record 25 Dec 09:17Z to 26 Dec 06:42Z), head equal to running. What is left, `unpassed` through the default policy, fits "CI green but nothing shipped".

**Open questions:** see the design.

## New Files

- `engine/engine/rescue.py`
  `Reason`, `Verdict`, `judge` (the old `rescue`, one reason per cause, CI judged by the repo's own gate), `explain` (the rescue's last verdict on the "engine behind" finding)
- `engine/tests/test_rescue.py`
  one test per `Reason`; each through the Desk finding; the 25 Dec replay; plumbing red ships, gating red holds

## Modified Files

- `engine/engine/feedkinds.py`
  `rescue` and its body leave; `_delivery_read` calls `rescue.judge` and puts the verdict's line first in the feed's message and keeps it apart as `FeedResult.verdict`
- `engine/engine/ops.py`
  `snapshot` reads the delivery feed's message and passes each repo's problem through `rescue.explain`, so the Desk, API and CLI say the reason
- `plugins/factory/sfactory/engine.py`
  `READS_CODE` also prints the repo's `[ci]`; `source_reads` (the one runner of the source's code) returns it, `newer_reads` is its yes/no; `retire` moves the worker log to `logs/retired/`; `prune_retired_logs`
- `engine/engine/activities/upkeep.py`
  the upkeep pass (`sweep_test_servers`) calls `prune_retired_logs` at `settings.retention_days`
- `engine/engine/watch.py`
  a rollout is news by its id: told ids are kept (bounded by the retention), seeded from the old `failed`/`healthy` memory when `told` is absent, a read that widens sends none twice; `watch` passes the retention
- `engine/tests/test_feeds.py`
  the `RescueTest` cases move to `test_rescue.py`; the delivery read test asserts the message
- `engine/tests/test_production_flows.py`
  same rollout twice is one event; interleaved times both sent; a wide read after a narrow one sends nothing; the bounded-memory test follows the retention
- `engine/tests/test_flow_engine.py`
  the upkeep sweep prunes retired worker logs at the settings' retention
- `tests/test_engine_install.py`
  `retire` keeps the log; `prune_retired_logs`; `source_reads` returns the repo's `[ci]` from the one subprocess `newer_reads` already ran
- `engine/engine/schedules.py`
  `Committed.source_ci`: a behind repo's `[ci]` as the source's code read it, kept with the read per repo and source commit; `_read_committed` calls `install.source_reads`
- `engine/tests/test_ops.py`
  the patch of `install.newer_reads` in `schedules` becomes one of `install.source_reads`
- `docs/designs/engine.md`
  the rescue paragraph (D-52): the reasons, the repo's own CI gate, the message; production events: told ids; retired logs

Totals: 2 new, 12 modified, 0 deleted
