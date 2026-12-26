# #726: The engine stayed 18 hours behind main and nothing said why: delivery's rescue returned silently every minute

**Design:** drafting

## Description

`feedkinds.rescue` ships the engine to a repo that merged ahead of it, but it has eight silent `return []` exits, so on
25 Dec the engine sat 18 hours behind `main` with a feed that read `ok` with an empty message about a thousand times.
The fix makes "behind" a stated verdict with one typed reason per exit. The verdict is kept, and the Desk's "engine is
older" finding, the API and the CLI show it for as long as it holds. The same change keeps a retired build's worker log
for the run-log retention and stops `production-event` re-sending a rollout history that only looks new (the 100-event
burst).

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `engine/engine/rescue.py` | Create | `Reason`, `Verdict`, `judge` (the old `rescue` logic, one reason per exit), `keep`/`read` of the verdict, `explain` (the verdict as the finding's words) |
| 2 | `engine/engine/feedkinds.py` | Modify | `rescue` and its body leave; `_delivery_read` calls `rescue.run` and puts a held verdict in the feed's message |
| 3 | `plugins/factory/sfactory/stores.py` | Modify | the `rescue` store (the verdict, one JSON file; owner `engine/rescue.py`) |
| 4 | `engine/engine/ops.py` | Modify | `_repo_view` and `reconcile` pass an "engine behind" problem through `rescue.explain`, so the Desk, API, CLI and reconcile say the reason |
| 5 | `plugins/factory/sfactory/engine.py` | Modify | `retire` moves the worker log to `logs/retired/` and removes retired logs older than `Shared.retention_days` |
| 6 | `engine/engine/watch.py` | Modify | a rollout is news only when it is past the newest one already seen (high-water mark), not whenever it is absent from the last window |
| 7 | `engine/tests/test_rescue.py` | Create | contract: one test per reason, each also through the Desk finding; the 25 Dec replay |
| 8 | `engine/tests/test_feeds.py` | Modify | the `rescue` tests move to `test_rescue.py`; the delivery read test asserts the message |
| 9 | `engine/tests/test_production.py` | Modify | the burst: a window that widens sends no old rollout |
| 10 | `tests/test_engine_install.py` | Modify | `retire` keeps the log, prunes by retention |
| 11 | `docs/designs/engine.md` | Modify | the rescue paragraph (D-52) says the verdict and its reasons; production events say the high-water mark |

No rules file (skills, `.factory.toml`, `.factory/`) changes.

## Technical Design

### What was wrong (research)

- **Rescue's exits.** Nine silent exits, not seven: the issue's list, plus `source.head()` is the running commit, plus
  `enginedeploy.start` raising `DeployError` (a deploy running, or the source cannot place the commit). Each returns
  `[]`; the feed then reads `ok`, empty message (`feedkinds._delivery_read`).
- **Which one held on 25 Dec** (the build's worker log is gone; replayed from what is on disk):
  - Not 7 (descendant): `de59673` is an ancestor of `ac446e9` (`git merge-base --is-ancestor`, exit 0).
  - Not 6b (tried): `~/.local/state/solo/deploys/` has no record between `20261225T091738Z` and `20261226T064207Z`
    (the 03:27Z hand upgrade is the first), so nothing was ever started.
  - Not 4 (running is head): head moved from `1ea9ce9` to `ac446e9`.
  - What is left is 2 (source refresh), 3 (judged not behind), 5 (GitHub unreadable), 6a (nothing passed). 6a is the
    one that fits "CI green on almost every merge" yet silent: `rescue` judges CI with `deploy_releases.Policy()`, the
    default (every check gating, no `[ci] gate`, no `non_gating`), because "the repo's own CI gate can't be read by
    this build": that build refuses this repo's config, which is exactly why rescue runs. Delivery itself judges by the
    repo's compiled policy, so a check the repo calls plumbing turns every merge into "not passed" for rescue only.
  - The build cannot prove which from disk, so the fix does not depend on the guess: **the verdict names it**, and the
    replay test (section Testing) pins the 25 Dec line shape against each reason. If the first replay with the real
    GitHub check names shows 6a, the cause is the default policy; the verdict's detail then lists each commit's CI
    verdict and the checks that kept it from passing, which is the evidence the next stall needs.
- **Root cause of the silence (the class):** `rescue` returns a list of sentences for the happy path and nothing for
  every other outcome. "Held" is a state, so it is a typed value, not a missing sentence.
- **The burst** (`actions.jsonl`: 107 at 03:28:35Z, 126 at 07:23:47Z, 127 at 11:40:38Z; one id per rollout, so one
  turn made them, not one event delivered many times). `watch.changes` treats a rollout as new when its key is absent
  from `mine["healthy"]`, and then replaces `mine["healthy"]` with whatever the read returned. The engine record's
  `rollouts(until=through_previous)` stops at the previous release; when the read cannot find one (the running build
  has no finished deploy yet, as in a switch) it returns the whole history. The state held 3 keys, the read returned
  ~100, and every old rollout looked new. The state file now holds 3 again, so the next widening repeats it. The cause
  is comparing against a window; the fix compares against the newest one seen.

### The verdict

`rescue.judge` is the old function with every exit typed. It reads, in order, the facts it needs and stops at the first
that decides, returning a `Verdict(reason, commit, detail)`. `Reason.SHIPPING` is the only one that starts a deploy;
`LEVEL` (every repo reads) and the others are states. Whether the engine is behind is the comparison of the running
commit with the source's newest commit whose checks passed; the reasons are the one thing that stops them being made
equal.

| Reason | The old exit | Said as |
|---|---|---|
| `level` | 1: every repo reads | nothing needs rescue; no finding, nothing fetched |
| `source` | 2: refresh failed | "the deploy source could not be fetched: <error>" |
| `repo` | 3: refused by the source's code too | "the repo's own settings are refused": the finding stays kind "settings" |
| `nohead` | 4a: the source has no head | "the deploy source has no commit" |
| `current` | 4b: head is what runs | "the engine runs the source's newest commit" |
| `github` | 5: CI could not be read | "GitHub could not be read: <error>" |
| `unpassed` | 6a: nothing newer passed | "no commit past <running> has passed its checks (newest: <sha> <state>, <check names that did not pass>)" |
| `tried` | 6b: that commit was tried | "<sha> was already deployed once (<deploy id>): a person decides" |
| `history` | 7: not a descendant | "the running commit is not in <sha>'s history" |
| `busy` | the unlisted exit: `DeployError` | "a deploy cannot start: <error>" |
| `shipping` | ships | "deploying <sha> (<deploy id>)" |

The verdict is kept in the `rescue` store on every judgement (atomic replace; no history: the Desk shows now, the
action log keeps `deploy`). A held verdict is kept with the commit it concerns, so it stays true until the facts
change: it is rewritten by the next read, which is a push or the feed's own pull, never a timer.

**One owner, every face.** The finding is the repo's `Problem` (`ops._repo_view`, `reconcile`), which the Desk, the
API's repo read and `factory engine status` already render. `rescue.explain(settings, problem)` returns that problem
with `detail` extended by the verdict's sentence and its `fix` made specific to the reason when the problem is kind
"engine behind", and returns anything else unchanged. No face has its own copy. The feed's result message carries the
same sentence while the verdict is held, so the feed's status says it too.

**Code over agent / a flow.** No agent step: the judgement is code from state. Delivery is already the flow-bound
feed; this adds no process, only types its outcome.

### Worker log

`engine.retire` moves `worker-<build>.log` to `logs/retired/` and removes files there older than
`Shared.retention_days` (the setting that already says how long the run log is kept: Temporal's closed-run retention,
`engine/engine/settings.py`), by the file's modification time. No new setting: the retention is the log's own.

### Production events

`watch.changes` keeps `mine["through"]`: the newest `started` among healthy rollouts seen, only ever raised. A healthy
rollout is news when its key is not in `mine["healthy"]` **and** its `started` is after `through`. Failed rollouts get
the same mark (`mine["through_failed"]`). `mine["healthy"]` is still the keys of the last read (the "one gone from the
record is not read again" rule is kept), and the store's version goes to 3 (`Store("production-events", 3, ...)`): a
v2 file has no mark, so the first read of v3 takes stock again, once, as the module's "take stock" rule already says.

## Code Examples

```python
# engine/engine/rescue.py
"""The engine's rescue: a repo merged ahead of the engine is one this build refuses, so delivery cannot say what to ship, though
the deploy source's code can. `judge` ships the deploy source's newest commit whose checks all passed, or says the one
reason it does not (`Reason`); the verdict is kept (`keep`) and shown by every face for as long as it holds
(`explain`). Nothing here is silent: every exit is a reason."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

from engine import ops, schedules
from engine.factory import deploy_releases, enginedeploy, enginesource, install, stores
from engine.settings import EngineSettings


class Reason(StrEnum):
    LEVEL = "level"
    SOURCE = "source"
    REPO = "repo"
    NOHEAD = "nohead"
    CURRENT = "current"
    GITHUB = "github"
    UNPASSED = "unpassed"
    TRIED = "tried"
    HISTORY = "history"
    BUSY = "busy"
    SHIPPING = "shipping"


@dataclass(frozen=True)
class Verdict:
    reason: Reason
    commit: str = ""  # the commit the reason is about, when it has one
    detail: str = ""  # the reason in words, with the facts it rests on

    @property
    def held(self) -> bool:
        """The engine is behind a repo and did not ship: a state a person reads."""
        return self.reason not in (Reason.LEVEL, Reason.SHIPPING)

    def says(self) -> str:
        return self.detail


def _checks(release: deploy_releases.Release) -> str:
    return f"{release.version[:7]} {release.ci}"


def judge(settings: EngineSettings) -> Verdict:
    """Decide, and ship when it is shipped. One pass, from facts; never raises."""
    want = schedules.desired(settings)
    if not want.unreadable:
        return Verdict(Reason.LEVEL, detail="every repo reads: nothing is ahead of the engine")
    try:
        source = install.deploy_source()
        source.refresh()  # a repo refused because it is ahead is only seen as such by a source that has the newer code
    except enginesource.SourceError as e:
        return Verdict(Reason.SOURCE, detail=f"the deploy source could not be fetched: {str(e)[:300]}")
    want = schedules.desired(settings)  # judged again against what the source has now
    behind = sorted(project for project, problem in want.unreadable.values() if problem.kind == schedules.BEHIND)
    if not behind:
        return Verdict(Reason.REPO, detail="the deploy source's code refuses the repo too: its own settings are at fault")
    head, build = source.head(), install.current_build()
    running = install.build_commit(build) if build else None
    if head is None:
        return Verdict(Reason.NOHEAD, detail="the deploy source has no commit")
    if head == running:
        return Verdict(Reason.CURRENT, head, f"the engine runs the deploy source's newest commit {head[:7]}")
    try:
        found = deploy_releases.merges(source.root, source.branch(), deploy_releases.Policy(),
                                       running=(running,) if running else ())
    except Exception as e:  # noqa: BLE001 — GitHub unreachable or `gh` missing: said, and read again at the next read
        return Verdict(Reason.GITHUB, detail=f"GitHub could not be read: {str(e)[:300]}")
    passed = next((r.version for r in found if r.ci == deploy_releases.PASSED), None)  # down to what runs: never back
    if passed is None or passed == running:
        newest = ", ".join(_checks(r) for r in found[:3]) or "none"
        return Verdict(Reason.UNPASSED, detail=f"no commit past {(running or 'none')[:7]} has passed its checks "
                                               f"(newest first: {newest})")
    tried = next((d for d in enginedeploy.newest(settings.state) if d.commit == passed), None)
    if tried is not None:
        return Verdict(Reason.TRIED, passed, f"{passed[:7]} was already deployed once ({tried.deploy_id}): "
                                             "a person decides what comes of it")
    if running and enginesource.git(source.root, "merge-base", "--is-ancestor", running, passed).returncode:
        return Verdict(Reason.HISTORY, passed, f"the running commit {running[:7]} is not in {passed[:7]}'s history")
    try:
        run = enginedeploy.start(settings.state, passed)
    except enginedeploy.DeployError as e:
        return Verdict(Reason.BUSY, passed, f"a deploy of {passed[:7]} cannot start: {str(e)[:300]}")
    ops.log_action(settings, "engine", "deploy", str(run.meta.get("source", "")), run.meta.get("commit"), passed)
    return Verdict(Reason.SHIPPING, passed, f"{', '.join(behind)} is ahead of the engine: deploying {passed[:7]} ({run.deploy_id})")


def _path(settings: EngineSettings) -> Path:
    return stores.path(settings.state, "rescue")


def keep(settings: EngineSettings, verdict: Verdict) -> None:
    path = _path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"reason": verdict.reason.value, "commit": verdict.commit, "detail": verdict.detail}))
    os.replace(tmp, path)


def read(settings: EngineSettings) -> Verdict | None:
    """The kept verdict; None before the first judgement or when the file cannot be read."""
    try:
        raw = json.loads(_path(settings).read_text())
        return Verdict(Reason(raw["reason"]), str(raw.get("commit", "")), str(raw.get("detail", "")))
    except (OSError, ValueError, KeyError):
        return None


def run(settings: EngineSettings) -> Verdict:
    """Judge, keep, return: the feed's one call."""
    verdict = judge(settings)
    keep(settings, verdict)
    return verdict


def explain(settings: EngineSettings, problem: schedules.Problem | None) -> schedules.Problem | None:
    """An "engine behind" problem with why the rescue has not shipped, in the verdict's words; any other problem is unchanged."""
    if problem is None or problem.kind != schedules.BEHIND:
        return problem
    verdict = read(settings)
    if verdict is None or not verdict.held:
        return problem
    return replace(problem, detail=f"{problem.detail} | The rescue has not shipped: {verdict.says()}.",
                   fix=f"{problem.fix} Held because: {verdict.says()}.")
```

```python
# engine/engine/feedkinds.py  (imports: add `rescue` to `from engine import backlog, delivery, ops, schedules, watch`;
# the `rescue` function above `_delivery_read` is deleted; `install`, `enginedeploy`, `enginesource` and `deploy_releases`
# stay imported only if still used elsewhere in the file, else removed from the factory import line)
async def _delivery_read(ctx: Context, ref: FeedRef, full_read: bool) -> tuple[FeedResult, list[EmitInput]]:
    """Each environment whose next release ships by itself starts its rollout, then production's changes are sent as
    events (watch.py). A pull, a push and a full read are the same read: what each product is now. A product ahead of
    the engine is shipped to it first (`rescue`), or its reason is the read's message."""
    verdict = await asyncio.to_thread(rescue.run, ctx.settings)
    said = [verdict.says()] if verdict.reason is not rescue.Reason.LEVEL else []
    said += await delivery.deliver(ctx.client, ctx.settings, ctx.readings)
    said += await watch.watch(ctx.client, ctx.settings, ctx.readings)
    return FeedResult(ok=True, changed=len(said), message="; ".join(said[:3])), []
```

```python
# engine/engine/ops.py  (RepoView built in _repo_view: the problem passes through rescue.explain; import `rescue` from engine)
def _repo_view(settings: EngineSettings, entry: str, scheduled: dict[str, ScheduleView],
               known: frozenset[str]) -> RepoView:
    repo = schedules.read_committed(Path(entry))  # never raises: one repo's problem must not fail the page
    merged = sorted(repo.processes.items())
    return RepoView(entry, str(repo.root), repo.project, rescue.explain(settings, repo.problem),
                    flow_schedules(str(repo.root), scheduled),
                    {pid: str(proc.get("name", pid)) for pid, proc in merged},
                    {pid: factory_flowlib.department(pid, proc, known) for pid, proc in merged})
```

```python
# engine/engine/ops.py  (reconcile: the needs-you line says the held reason; `rescue` imports `ops`, so import it
# inside `reconcile` and `_repo_view`, as the file does for its other cycles, or move `log_action` use behind a parameter)
    report = [f"needs you: {name} — {rescue.explain(settings, problem)}"
              for name, problem in sorted(want.unreadable.values(), key=lambda x: x[0])]
```

```python
# plugins/factory/sfactory/stores.py  (in the STORES list, beside "production-events")
    # what was seen, by project: one JSON file each; 3: a mark of the newest rollout seen, so a wider read is no news
    Store("production-events", 3, "", "engine/watch.py"),
    Store("rescue", 1, ".json", "engine/rescue.py"),  # the engine rescue's last verdict: why it shipped, or why not
```

```python
# plugins/factory/sfactory/engine.py  (retire: the log is kept, not deleted; a new `keep_logs` below it)
def retired_logs() -> Path:
    return SHARE / "logs" / "retired"


def keep_worker_log(build: str) -> None:
    """A retired build's worker log moves to logs/retired/, and retired logs older than the run-log retention
    (`Shared.retention_days`, by modification time) are removed: the next stall can be read."""
    folder = retired_logs()
    log = worker_log(build)
    if log.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        os.replace(log, folder / log.name)
    cutoff = time.time() - Shared.retention_days * 86400
    for old in folder.glob("worker-*.log") if folder.is_dir() else ():
        if old.stat().st_mtime < cutoff:
            old.unlink(missing_ok=True)


# in retire(), replacing `worker_log(build).unlink(missing_ok=True)`:
            keep_worker_log(build)
```

```python
# engine/engine/watch.py  (changes(): the rollouts block; `_after(r, mark)` is new, above `changes`)
def _after(r: Any, mark: str) -> bool:
    """The rollout started after the newest one already seen: a window that widened is not news."""
    return str(r.started) > mark


# inside changes(), replacing the `rollouts is not None` block:
        rollouts = v.rollouts.value if not v.rollouts.error else None
        if rollouts is not None:
            failed = [r for r in rollouts if r.outcome == "failed"]
            if "failed" in mine:
                mark = str(mine.get("through_failed", ""))
                for r in reversed(failed):
                    if _key(r) not in mine["failed"] and _after(r, mark):
                        send(inst.key, "rollout.failed", _key(r),
                             {**base, "release": r.release, "version": r.version, "says": r.says, "url": r.url})
            healthy = [r for r in rollouts if r.outcome in HEALTHY]
            if "healthy" in mine:
                mark = str(mine.get("through", ""))
                for r in reversed(healthy):
                    if _key(r) not in mine["healthy"] and _after(r, mark):
                        send(inst.key, "rollout.succeeded", _key(r),
                             {**base, "release": r.release, "version": r.version, "url": r.url})
            mine["failed"] = [_key(r) for r in failed]  # what the record shows: one gone from it isn't read again
            mine["healthy"] = [_key(r) for r in healthy]
            mine["through"] = max([str(mine.get("through", "")), *(str(r.started) for r in healthy)])  # only raised
            mine["through_failed"] = max([str(mine.get("through_failed", "")), *(str(r.started) for r in failed)])
            mine["outcomes"] = {_key(r): r.outcome for r in rollouts}
```

(The removed `mine.pop("succeeded", None)` line is dead with the v3 store: a v2 file is not read.)

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where the reason shows | the repo's `Problem` through `rescue.explain` | the one read every face already renders (principles.one-owner, rule 12); no new read or page |
| Reason set | an enum, one value per cause, `LEVEL`/`SHIPPING` the two non-holds | a typed state, not sentences to parse; a new exit must add a value |
| Keeping it | one JSON file, latest only | the Desk shows now; `ops.log_action` already keeps what shipped |
| Log retention | `Shared.retention_days` | the run log's own retention; no new value (principles.no-magic-values) |
| Burst | high-water mark, not a bigger window | a window changes with the record's state; the newest seen only goes up |
| Policy for CI | unchanged (default); the verdict now says each commit's state | a fix chosen on a guess is a magic fix; the first held verdict names the cause, and if it is `unpassed` for a check the repo calls plumbing, the follow-up is reading `[ci]` from the source's code (see Open Questions) |

## Principles

- principles.reuse: the repo `Problem`, `ops.log_action`, `stores`, `Shared.retention_days` and `watch`'s state are reused; no new page, read or setting.
- principles.a-flow: delivery stays the flow-bound feed; the rescue only types its outcome and starts the deploy as before.
- principles.generic: no project named; any repo ahead of the engine, any deploy source, any record.
- principles.root-cause: silent exits become a typed state (class); the burst's comparison against a window becomes a comparison against the newest seen.
- principles.simple: one module, one store file, one overlay function; no history, no new setting.
- principles.prior-art: Kubernetes' `status.conditions` (a reason and message for every held state) and Temporal's own "workflow task failed cause" are the model: a held state carries a typed reason, shown where the object is.
- principles.scales: a new reason is one enum value and one test; a hundred repos share one verdict because the engine is one.
- principles.a-setting: no new value a person tunes; retention is the existing setting.
- principles.one-owner: `engine/rescue.py` owns the verdict; faces read `explain`; the store names its owner.
- principles.one-pattern: no new UI part; the Desk finding's existing words and "What to do".
- principles.decision-first: the finding states what is wrong and the reason first, then what to do.
- principles.no-magic-values: the verdict follows state (running commit, source head, CI verdicts); retention is the existing setting; no timer decides a hold.
- principles.code-over-agent: all code; no agent step.

## Constraints & Verification

- Names: `engine/engine/rescue.py` (`Reason`, `Verdict`, `judge`, `run`, `keep`, `read`, `explain`); store `rescue`.
- `rescue.judge` never raises on the exits above; an unexpected exception is the feed's own failure (the feed records it), never swallowed to `[]`.
- A held verdict is never silent: `_delivery_read`'s message carries it, and `rescue.explain` changes only an "engine behind" problem.
- Rule 5 (hooks silent when healthy) is untouched: `LEVEL` adds nothing to the message or the Desk.
- Not to do: no timer to retry; no change to `Policy()` on a guess; no second copy of the verdict text in a face; no read of the error's words to classify.
- Change of state: the deploy is still started by `enginedeploy.start` from the feed's flow-bound read; `keep` writes a projection (the verdict), replaced whole and atomically; a read twice writes the same.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | one test per `Reason` | `engine/tests/test_rescue.py` | unit (engine suite) | each exit returns its reason with the facts in `detail`; only `SHIPPING` starts a deploy |
| 2 | each reason on the Desk | `engine/tests/test_rescue.py` | unit | with the verdict kept, `ops._repo_view` for an "engine behind" repo has the reason in `problem.detail` and `fix`, and the overview page text shows it; `level` and `shipping` change nothing; a "settings" problem is unchanged |
| 3 | 25 Dec replay | `engine/tests/test_rescue.py` | unit | a real git repo with a merge line `de59673`-shaped (running commit mid-line, newer commits above), CI verdicts stubbed so no commit passes under the default policy: fails before the fix (returns `[]`, no reason), passes after with `unpassed` naming each commit's state |
| 4 | feed message | `engine/tests/test_feeds.py` | unit | `_delivery_read` returns the held sentence in its message, empty only on `level` |
| 5 | widening window | `engine/tests/test_production.py` | unit | state holds 3 healthy keys; a read of 100 older rollouts sends none; a newer one sends one; the state's `through` never falls; a v2 file takes stock |
| 6 | the log is kept | `tests/test_engine_install.py` | unit | `retire` moves the log to `logs/retired/`; one older than `Shared.retention_days` is removed at the next retire, a younger one stays |

Fixtures reused: `FeedKindsTest`'s patched `schedules.desired`, `deploy_source`, `merges`, `enginedeploy` (test_feeds.py, the `RescueTest` setup moves with its tests); `test_ops.py`'s repo ahead of the engine; the temp-state `EngineSettings`.

## Implementation Checklist

1. Add the `rescue` store and bump `production-events` to 3 in `plugins/factory/sfactory/stores.py`.
2. Create `engine/engine/rescue.py` as in Code Examples.
3. Modify `engine/engine/feedkinds.py`: delete `rescue`, call `rescue.run` in `_delivery_read`, drop imports no longer used.
4. Modify `engine/engine/ops.py`: pass the problem through `rescue.explain` in `_repo_view` and `reconcile`.
5. Modify `plugins/factory/sfactory/engine.py`: add `retired_logs`, `keep_worker_log`; call it in `retire`.
6. Modify `engine/engine/watch.py`: `_after`, the marks, as in Code Examples.
7. Create `engine/tests/test_rescue.py` (tests 1-3) and move the `rescue` tests out of `engine/tests/test_feeds.py`, adding test 4.
8. Modify `engine/tests/test_production.py` (test 5) and `tests/test_engine_install.py` (test 6).
9. Modify `docs/designs/engine.md`: the rescue verdict and reasons, the production-event mark, the retired logs.
10. Run the tests named in Testing Approach and fix what they report.

## Acceptance Criteria

- [ ] `engine/engine/rescue.py` has a `Reason` for every exit of the old `rescue` plus `busy`, and `judge` has no `return []` (read by test 1).
- [ ] Test 3 replays the 25 Dec line shape and fails on the code before this change.
- [ ] A held verdict shows in the feed's result message, the repo's problem on the Desk, and `factory engine status` / the API repo read (tests 2 and 4).
- [ ] `engine.retire` leaves the worker log in `logs/retired/` for `Shared.retention_days` (test 6).
- [ ] A rollout window that widens sends no `rollout.succeeded` or `rollout.failed` for a rollout older than the newest seen (test 5).
- [ ] `docs/designs/engine.md` names the reasons and the mark.

## Open Questions

- [ ] Is the cause of the 18 hours `unpassed` through the default CI policy? Recommended: land the verdict first and read it on the next stall; the log is gone, so no replay from disk can say. If it is, the follow-up task is rescue judging CI with the `[ci]` the deploy source's code reads from the repo (as `newer_reads` reads the repo by the source's code), in a process of its own; not done here because it has no evidence yet.
- [ ] Path 1 (`level`) is not a stall; it shows no finding. Recommended: keep as written, since the rule's "behind" needs a repo the engine cannot read.
- [ ] The engine can also be behind with every repo readable (delivery ships it then, as a rollout of its own). Recommended: out of scope; delivery's own reading says it.
