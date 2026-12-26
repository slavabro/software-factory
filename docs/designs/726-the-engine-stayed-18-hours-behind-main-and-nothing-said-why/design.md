# #726: The engine stayed 18 hours behind main and nothing said why: delivery's rescue returned silently every minute

**Design:** drafting

## Description

`feedkinds.rescue` ships the engine to a repo that merged ahead of it, but it has eight silent `return []` statements,
so on 25 Dec the engine sat 18 hours behind `main` while the delivery feed read `ok` with an empty message about a
thousand times. The fix makes "behind" a stated verdict with one typed reason per cause, carried in the delivery feed's
own result (`FeedResult.message`, which the Desk, the API and the CLI already read) and shown on the Desk's "engine is
older" finding. It also removes the likely cause (the rescue judged CI with a default policy, where a check the repo
calls plumbing blocks shipping for ever), keeps a retired build's worker log for the run-log retention, and stops
`production-event` re-sending rollouts a widened read only makes look new (the 100-event burst).

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `engine/engine/rescue.py` | Create | `Reason`, `Verdict`, `judge` (the old `rescue`, one reason per cause, CI judged by the repo's own gate), `explain` (the feed's message on the "engine behind" finding) |
| 2 | `engine/engine/feedkinds.py` | Modify | `rescue` and its body leave; `_delivery_read` calls `rescue.judge` and puts the verdict's line first in the feed's message |
| 3 | `engine/engine/ops.py` | Modify | `snapshot` reads the delivery feed's message and passes each repo's problem through `rescue.explain`, so the Desk, API and CLI say the reason |
| 4 | `plugins/factory/sfactory/engine.py` | Modify | `source_ci_gate` (the source's code reads the repo's `[ci]`, kept per source commit); `retire` moves the worker log to `logs/retired/`; `prune_retired_logs` |
| 5 | `engine/engine/activities/upkeep.py` | Modify | the upkeep pass (`sweep_test_servers`) calls `prune_retired_logs` at `settings.retention_days` |
| 6 | `engine/engine/watch.py` | Modify | a rollout is news by its id: told ids are kept (bounded by the retention), a read that widens sends none twice; `watch` passes the retention |
| 7 | `engine/tests/test_rescue.py` | Create | one test per `Reason`; each through the Desk finding; the 25 Dec replay; plumbing red ships, gating red holds |
| 8 | `engine/tests/test_feeds.py` | Modify | the `RescueTest` cases move to `test_rescue.py`; the delivery read test asserts the message |
| 9 | `engine/tests/test_production_flows.py` | Modify | same rollout twice is one event; interleaved times both sent; a wide read after a narrow one sends nothing; the bounded-memory test follows the retention |
| 10 | `engine/tests/test_flow_engine.py` | Modify | the upkeep sweep prunes retired worker logs at the settings' retention |
| 11 | `tests/test_engine_install.py` | Modify | `retire` keeps the log; `prune_retired_logs`; `source_ci_gate` reads the repo's gate with the source's code and is kept per source commit |
| 12 | `docs/designs/engine.md` | Modify | the rescue paragraph (D-52): the reasons, the repo's own CI gate, the message; production events: told ids; retired logs |

No rules file (skills, `.factory.toml`, `.factory/`) changes. No store is added or versioned: `stores.py` is untouched.

## Technical Design

### What was wrong (research, with the evidence)

- **The exits.** `rescue` has eight `return []` statements; two decide two things each (head: none or already
  running; passed: nothing passed or this one was tried), so they hold ten causes (the issue's seven paths, plus "head
  is what runs", "tried" apart from "nothing passed", and `DeployError`). The feed then reads `ok` with an empty message
  (`feedkinds._delivery_read`). The typed set is twelve values: those ten, the new `gate`, and `shipping`.
- **Which one held on 25 Dec** (the build's worker log is gone; ruled out from what is on disk):
  - Not `history`: `de59673` is an ancestor of `ac446e9` (`git merge-base --is-ancestor`, exit 0).
  - Not `tried`: `~/.local/state/solo/deploys/` has no record between `20261225T091738Z` and `20261226T064207Z` (the
    03:27Z hand upgrade is the first), so nothing was ever started.
  - Not `current`: head moved from `1ea9ce9` to `ac446e9`.
  - Left: `source`, `repo`, `github`, `unpassed`. **`unpassed` is the one that fits "main's CI green on almost every
    merge" yet nothing shipped**, and the code says why: `rescue` judges CI with `deploy_releases.Policy()`, the default
    (every check gates; no `[ci] gate`, no plumbing globs), while delivery itself judges with the repo's compiled
    policy (`production.py` calls `merge_settings.policy(repo.cfg)`, whose `gate_check` is `[ci] gate` and whose
    `non_gating` is `[ci] plumbing`). A check the repo calls plumbing, red on every merge, is "not passed" for the
    rescue alone, for ever. The old build cannot prove it from disk, so this design fixes it and also names every
    cause, so the next stall reads itself.
- **Root cause of the silence (the class):** `rescue` returns a list of sentences for the happy path and nothing for
  every other outcome. "Held" is a state, so it is a typed value, not a missing sentence.
- **The burst** (`actions.jsonl`: 107 `production-event` rows `rollout.succeeded` for `slavabro/solo/production/engine`
  in the second 03:28:35Z; 126 at 07:23:47Z; 127 at 11:40:38Z). The log rows carry no event id, so they alone cannot
  tell "one event sent many times" from "many events". What tells: the engine record is the deploy folder
  (`records.EngineBuilds.rollouts`), one rollout per deploy id (134 deploy records, the id is the record's own); the
  state file on disk for that instance (`production-events.v2/slavabro~solo.json`) holds **3** healthy keys while the
  record lists far more; and the reader is called with `until=through_previous`, which stops at the release before the
  current one, and **returns the whole history when it cannot find that release** (the build just switched to has no
  finished deploy yet). So the state held 3, one turn's read returned about a hundred, and `watch.changes` treated each
  id absent from the 3 as new: 107 distinct events with distinct ids, one turn, not one event many times and not a
  pruned memory re-sending. The same cause fired again at 07:23Z and 11:40Z, at each switch. The cause is comparing
  against the last window; the fix compares against every id told.

### The verdict

`rescue.judge` is the old function with every cause typed and CI judged by the repo's own gate. It reads the facts it
needs in order, stops at the first that decides, and returns a `Verdict(reason, commit, detail)`. `shipping` is the
only value that starts a deploy; `level` (every repo reads) is not a hold; the others are held states.

| Reason | Old exit | Said as (the feed's line starts `engine rescue <reason>:`) |
|---|---|---|
| `level` | 1: every repo reads | nothing: no line, nothing fetched |
| `source` | 2: refresh failed | the deploy source could not be fetched: <error> |
| `repo` | 3: refused by the source's code too | the deploy source's code refuses the repo too: its own settings are at fault |
| `nohead` | 4a: the source has no head | the deploy source has no commit |
| `current` | 4b: head is what runs | the engine runs the deploy source's newest commit |
| `gate` | new | the deploy source's code could not read the repo's CI gate: <error> |
| `github` | 5: CI could not be read | GitHub could not be read: <error> |
| `unpassed` | 6a: nothing newer passed | no commit past <running> has passed its checks (gate <name or "every check">, <n> plumbing; newest first: <sha> <state> ...) |
| `tried` | 6b: that commit was tried | <sha> was already deployed once (<deploy id>): a person decides |
| `history` | 7: not a descendant | the running commit is not in <sha>'s history |
| `busy` | the unlisted exit: `DeployError` | a deploy of <sha> cannot start: <error> |
| `shipping` | ships | <project> is ahead of the engine: deploying <sha> (<deploy id>) |

Count, once: eight `return []` statements, ten causes, twelve values (the ten, `gate`, `shipping`); one (`level`) says
nothing and one (`shipping`) starts work.

**The cause, fixed.** `install.source_ci_gate(source)` asks the deploy source's own code (a process of its own, the way
`install.newer_reads` does, so it never meets the running build's modules) to read the source repo's `[ci] gate` and
`[ci] plumbing` at `origin/<branch>`, and returns `(gate, plumbing)`. The rescue builds
`deploy_releases.Policy(gate_check=gate, non_gating=plumbing)` and passes that to `merges`: the two fields CI's verdict
depends on (`deploy_releases._SETTLED`'s key is exactly `(gate_check, non_gating)`), with the same `judge` delivery uses.
The read is kept per source commit (the key is `source.head()`), as `schedules.read_committed` keeps a read per commit
of the repo and of the source. It never reads an error's words and adds no setting: the gate is the repo's own.

**One owner, every face.** The reason is `FeedResult.message` of the delivery feed (`feed/machine/delivery`): the
feed workflow keeps it, and `engine.feeds` (the Desk, the API's `/engine/feeds`, `factory engine feeds`) already shows
it. `rescue.explain(problem, message)` puts that same message on the repo's "engine behind" finding (`Problem.detail`
and `fix`), which `engine.snapshot` builds for the Desk's engine page, the API's repo read and `factory engine status`.
No store, no copy: the finding says what the feed says.

**Code over agent / a flow.** No agent step: the judgement is code from state. Delivery stays the flow-bound feed;
this adds no process, only types its outcome.

### Worker log

`engine.retire` moves `worker-<build>.log` to `logs/retired/` instead of deleting it. The existing upkeep pass
(`TestServerSweep`, `activities/upkeep.sweep_test_servers`, a schedule that always runs) calls `prune_retired_logs`
with `settings.retention_days` (the setting that already says how long Temporal keeps a closed run), which removes
retired logs whose file time is older. So the pruning does not wait for another build to retire.

### Production events

`watch.changes` keeps `mine["told"]`: `{rollout id: its start time}` for every healthy or failed rollout it sent or
took stock of. A rollout is news when its id is not in `told` and it started inside the retention (`kept`). An id older
than the retention is dropped from `told` and is not news either, so the two cannot disagree: the memory is bounded by
the retention (the existing setting), not by the last window. A `told` that is absent (a file written before it) takes
stock of this read, as the module's "take stock" rule already says; the file's version does not change (a new version
would start every instance's state empty and open a gap in events; the extra key is ignored by an older build).
`mine["failed"]` and `mine["healthy"]` (the last window) are dropped, `told` replaces them; `outcomes` stays (it is what
a rollout reads, `HELD`).

## Code Examples

```python
# engine/engine/rescue.py
"""The engine's rescue: a repo merged ahead of the engine is one this build refuses, so delivery cannot say what to
ship, though the deploy source's code can. `judge` ships the deploy source's newest commit whose checks passed by the
repo's own CI gate, or says the one reason it does not (`Reason`). The reason is the delivery feed's message (the feed's
result, which every face reads); `explain` puts it on the finding that says the engine is older. Nothing here is
silent: every exit is a reason."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from engine import schedules
from engine.factory import deploy_releases, enginedeploy, enginesource, install
from engine.settings import EngineSettings


class Reason(StrEnum):
    LEVEL = "level"
    SOURCE = "source"
    REPO = "repo"
    NOHEAD = "nohead"
    CURRENT = "current"
    GATE = "gate"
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
    def line(self) -> str:
        """The feed's sentence: empty only when nothing is ahead of the engine."""
        return "" if self.reason is Reason.LEVEL else f"engine rescue {self.reason.value}: {self.detail}"


def judge(settings: EngineSettings) -> Verdict:
    """Decide, and start the deploy when it ships. One pass, from facts. A cause it knows is a `Reason`; anything else
    is the feed's own failure, recorded by the feed, never swallowed."""
    if not schedules.desired(settings).unreadable:
        return Verdict(Reason.LEVEL, detail="every repo reads: nothing is ahead of the engine")
    try:
        source = install.deploy_source()
        source.refresh()  # a repo refused because it is ahead is only seen as such by a source that has the newer code
    except enginesource.SourceError as e:
        return Verdict(Reason.SOURCE, detail=f"the deploy source could not be fetched: {str(e)[:300]}")
    want = schedules.desired(settings)  # judged again against what the source has now (a read is kept per source commit)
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
        gate, plumbing = install.source_ci_gate(source)
    except enginesource.SourceError as e:
        return Verdict(Reason.GATE, detail=f"the deploy source's code could not read the repo's CI gate: {str(e)[:300]}")
    policy = deploy_releases.Policy(gate_check=gate, non_gating=plumbing)
    try:
        found = deploy_releases.merges(source.root, source.branch(), policy, running=(running,) if running else ())
    except Exception as e:  # noqa: BLE001 — GitHub unreachable or `gh` missing: said, and read again at the next read
        return Verdict(Reason.GITHUB, detail=f"GitHub could not be read: {str(e)[:300]}")
    passed = next((r.version for r in found if r.ci == deploy_releases.PASSED), None)  # down to what runs: never back
    if passed is None or passed == running:
        newest = ", ".join(f"{r.version[:7]} {r.ci}" for r in found[:3]) or "none"
        return Verdict(Reason.UNPASSED, detail=f"no commit past {(running or 'none')[:7]} has passed its checks "
                                               f"(gate {gate or 'every check'}, {len(plumbing)} plumbing; newest first: {newest})")
    tried = next((d for d in enginedeploy.newest(settings.state) if d.commit == passed), None)
    if tried is not None:
        return Verdict(Reason.TRIED, passed, f"{passed[:7]} was already deployed once ({tried.deploy_id}): a person decides what comes of it")
    if running and enginesource.git(source.root, "merge-base", "--is-ancestor", running, passed).returncode:
        return Verdict(Reason.HISTORY, passed, f"the running commit {running[:7]} is not in {passed[:7]}'s history")
    try:
        run = enginedeploy.start(settings.state, passed)
    except enginedeploy.DeployError as e:
        return Verdict(Reason.BUSY, passed, f"a deploy of {passed[:7]} cannot start: {str(e)[:300]}")
    from engine import ops  # ops builds the snapshot with this module: imported here, as the file does for its other cycles

    ops.log_action(settings, "engine", "deploy", str(run.meta.get("source", "")), run.meta.get("commit"), passed)
    return Verdict(Reason.SHIPPING, passed, f"{', '.join(behind)} is ahead of the engine: deploying {passed[:7]} ({run.deploy_id})")


def explain(problem: schedules.Problem | None, said: str) -> schedules.Problem | None:
    """An "engine behind" finding with what the delivery feed last said (its result message: the rescue's line first);
    any other finding, and a feed that has said nothing, are unchanged."""
    if problem is None or problem.kind != schedules.BEHIND or not said:
        return problem
    return replace(problem, detail=f"{problem.detail} | The delivery feed's last read: {said}",
                   fix=f"{problem.fix} Why it has not shipped: {said}")
```

```python
# engine/engine/feedkinds.py  (imports: add `rescue` to `from engine import backlog, delivery, ops, schedules, watch`;
# the `rescue` function above `_delivery_read` is deleted; drop `deploy_releases`, `enginedeploy`, `enginesource` and
# `install` from the factory import line unless something else in the file still uses them)
async def _delivery_read(ctx: Context, ref: FeedRef, full_read: bool) -> tuple[FeedResult, list[EmitInput]]:
    """Each environment whose next release ships by itself starts its rollout, then production's changes are sent as
    events (watch.py). A pull, a push and a full read are the same read: what each product is now. A product ahead of
    the engine is shipped to it first (`rescue`), or the reason it is not is the read's message, first."""
    verdict = await asyncio.to_thread(rescue.judge, ctx.settings)
    said = [verdict.line] if verdict.line else []
    said += await delivery.deliver(ctx.client, ctx.settings, ctx.readings)
    said += await watch.watch(ctx.client, ctx.settings, ctx.readings)
    return FeedResult(ok=True, changed=len(said), message="; ".join(said[:3])), []
```

```python
# engine/engine/ops.py  (snapshot: the repos are explained with what the delivery feed last said; the helper is new,
# above `snapshot`; `replace` is already imported from dataclasses in this file, else add it)
async def _delivery_said(client: Client, settings: EngineSettings) -> str:
    """What the delivery feed last said (its result's message, the one every face reads); "" when it has said nothing or
    the server cannot be asked."""
    from engine import feedkinds

    try:
        views = await feed_views(client, settings)
    except RPCError:
        return ""
    return next((v.message for v in views if v.kind == "delivery" and v.subject == feedkinds.MACHINE), "")


async def snapshot(client: Client, settings: EngineSettings) -> EngineSnapshot:
    """Everything the engine is now: schedules, each repo and its flows' schedules, builds, settings (runs are in the
    run log: factory runlog).
    Only Temporal calls run on the event loop; git and file reads run in a thread."""
    from engine import rescue  # it builds on this module

    scheduled = await schedule_views(client)
    by_id = {s.schedule_id: s for s in scheduled}
    names = await asyncio.to_thread(_departments)
    known = frozenset(d for d, _ in names)
    repos = await asyncio.to_thread(lambda: tuple(_repo_view(settings, entry, by_id, known)
                                                  for entry in settings.repos))
    said = await _delivery_said(client, settings)
    repos = tuple(replace(r, problem=rescue.explain(r.problem, said)) for r in repos)
    built = await builds(client)
    return EngineSnapshot(
        settings=settings,
        repos=repos,
        schedules=tuple(scheduled),
        builds=tuple(built),
        current_build=next((b.build_id for b in built if b.current), None) or await asyncio.to_thread(install.current_build),
        department_names=names,
    )
```

```python
# plugins/factory/sfactory/engine.py  (beside READS_CODE and newer_reads; `json` is imported already)
# What the source checkout's own code makes of a repo's CI settings: its gate and its plumbing globs.
CI_GATE_CODE = """
import json, sys
sys.path.insert(0, sys.argv[1])
from sfactory import config
cfg = config.load_ref(sys.argv[2], sys.argv[3])
print(json.dumps({"gate": cfg.ci.gate, "plumbing": list(cfg.ci.plumbing)}))
"""

_CI_GATES: dict[str, tuple[str, tuple[str, ...]]] = {}  # by the source's commit: what it read of the repo's [ci]


def source_ci_gate(source: enginesource.Source) -> tuple[str, tuple[str, ...]]:
    """The deploy source's own `[ci] gate` and `[ci] plumbing`, as its code reads them at its default branch: what the
    running build may not be able to read of a repo ahead of it, and what CI's verdict on a commit depends on. Kept per
    source commit (a commit's config does not change). SourceError says what could not be read. A read of our own code:
    the activity that asks it bounds how long."""
    head = source.head() or ""
    if head and head in _CI_GATES:
        return _CI_GATES[head]
    plugin = source.root / "plugins" / "factory"
    if not (plugin / "sfactory").is_dir():
        raise enginesource.SourceError(f"{source.root} has no plugins/factory/sfactory to read it with")
    try:
        done = subprocess.run([sys.executable, "-c", CI_GATE_CODE, str(plugin), str(source.root), f"origin/{source.branch()}"],
                              capture_output=True, text=True)
    except OSError as e:
        raise enginesource.SourceError(str(e)) from None
    if done.returncode != 0:
        raise enginesource.SourceError((done.stderr or done.stdout).strip()[-300:] or "its code refused the config")
    got = json.loads(done.stdout)
    read = (str(got["gate"]), tuple(str(p) for p in got["plumbing"]))
    if head:
        _CI_GATES[head] = read
    return read
```

```python
# plugins/factory/sfactory/engine.py  (beside worker_log; `retire` below replaces its `worker_log(build).unlink(...)`)
def retired_logs() -> Path:
    return SHARE / "logs" / "retired"


def keep_worker_log(build: str) -> None:
    """A retired build's worker log moves to logs/retired/: the next stall can be read."""
    log = worker_log(build)
    if log.is_file():
        retired_logs().mkdir(parents=True, exist_ok=True)
        os.replace(log, retired_logs() / log.name)


def prune_retired_logs(retention_days: int) -> list[str]:
    """Remove retired worker logs older than the run-log retention (`EngineSettings.retention_days`, by the file's
    modification time); the upkeep pass calls it. The names removed."""
    folder = retired_logs()
    if not folder.is_dir():
        return []
    cutoff = time.time() - retention_days * 86400
    gone = []
    for old in sorted(folder.glob("worker-*.log")):
        if old.stat().st_mtime < cutoff:
            old.unlink(missing_ok=True)
            gone.append(old.name)
    return gone


# in retire(), replacing `worker_log(build).unlink(missing_ok=True)`:
            keep_worker_log(build)
```

```python
# engine/engine/activities/upkeep.py  (in sweep_test_servers' run(), after the locks line)
        if gone := install.prune_retired_logs(settings_mod.load().retention_days):
            activity.logger.info(f"logs: removed {len(gone)} retired worker logs past the retention")
# and the import:  from engine.factory import install
```

```python
# engine/engine/watch.py  (`timedelta` joins the `datetime` import; `_recent` is new, above `changes`)
def _recent(started: str, cutoff: datetime) -> bool:
    """A rollout that started inside the retention: older is neither news nor kept, so the two never disagree."""
    try:
        return datetime.fromisoformat(started) >= cutoff
    except ValueError:
        return True  # a time that can't be read is kept, never dropped


def changes(views: Iterable[Any], state: dict[str, Any], now: datetime, kept: timedelta,
            quiet: Callable[[str, str], bool] = lambda event, environment: False
            ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(the events to send ... the state after) as before; `kept` is the retention (`settings.retention_days`):
    how far back a rollout can be news and a told id is remembered."""
    # the body as it is, except the `rollouts is not None` block inside the loop, which becomes:
        rollouts = v.rollouts.value if not v.rollouts.error else None
        if rollouts is not None:
            cutoff = now - kept
            failed = [r for r in rollouts if r.outcome == "failed" and _recent(str(r.started), cutoff)]
            healthy = [r for r in rollouts if r.outcome in HEALTHY and _recent(str(r.started), cutoff)]
            told: dict[str, str] | None = mine.get("told")  # id -> start, of each rollout sent or taken stock of
            have = {k: s for k, s in (told or {}).items() if _recent(s, cutoff)}
            for r in (*reversed(failed), *reversed(healthy)):
                if told is not None and _key(r) not in have:
                    if r.outcome == "failed":
                        send(inst.key, "rollout.failed", _key(r),
                             {**base, "release": r.release, "version": r.version, "says": r.says, "url": r.url})
                    else:
                        send(inst.key, "rollout.succeeded", _key(r),
                             {**base, "release": r.release, "version": r.version, "url": r.url})
                have[_key(r)] = str(r.started)  # a duplicate in this very read is told once too
            mine["told"] = have
            for old in ("failed", "healthy", "succeeded"):  # an older engine's memory of the last window
                mine.pop(old, None)
            mine["outcomes"] = {_key(r): r.outcome for r in rollouts}
```

```python
# engine/engine/watch.py  (the one caller of changes, at line ~288, passes the retention)
    events, state = changes(views, before, datetime.now(timezone.utc), timedelta(days=settings.retention_days), quiet)
```

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where the reason lives | the delivery feed's `FeedResult.message`, read from `engine.feeds` | the one place every face already reads; no new store (principles.reuse, rule 12) |
| Reason set | an enum, one value per cause; a test per value, and one that fails when a value has no test | a typed state, not sentences to parse; a new exit must add a value |
| The cause | `source_ci_gate`: the source's code reads the repo's `[ci]`; `Policy(gate_check, non_gating)` | the rescue judged by a policy the repo does not have; the source's code can read what the running build cannot |
| Kept per source commit | `_CI_GATES[source.head()]` | the repo's config at a commit does not change; same rule as `schedules.read_committed` |
| Burst identity | told ids, `{id: start}`, bounded by `retention_days` | an id is the rollout's identity; a start-time mark skips a rollout whose time is earlier than another told; retention is the setting that already says how far history is kept |
| Store version | unchanged (v2); `told` is an added key | a new version empties every state and opens a gap in events; an older build ignores the key |
| Worker log | moved at `retire`, pruned by the upkeep pass at `retention_days` | the log is kept as long as the run log; pruning does not wait for another retire |

## Principles

- principles.reuse: the delivery feed's result and `engine.feeds`, the repo `Problem`, `schedules.read_committed`'s per-commit rule, `install.newer_reads`' source-code read, `TestServerSweep`, `Shared`/`retention_days` and `watch`'s state are reused; no store, page, read or setting is added.
- principles.a-flow: delivery stays the flow-bound feed; the rescue only types its outcome and starts the deploy as before.
- principles.generic: no project named; any repo ahead of the engine, any deploy source, any record, any CI gate.
- principles.root-cause: silent exits become a typed state; the wrong CI policy is replaced by the repo's own; the burst's comparison against a window becomes a comparison against every id told, with the evidence (3 keys held, ~100 read, 107 events, distinct ids) in the research.
- principles.simple: one new module, no store; the finding says what the feed says.
- principles.prior-art: Kubernetes' `status.conditions` (a reason and message for every held state, shown where the object is) and Temporal's own failure cause; at-least-once dedupe by id, as the module's outbox already does.
- principles.scales: a new reason is one enum value and one test; the told set is bounded by the retention.
- principles.a-setting: no new value a person tunes; the retention and the repo's `[ci]` are existing settings.
- principles.one-owner: `engine/rescue.py` owns the verdict; the feed's result is the one copy; `install.source_ci_gate` is the one reader of the gate by the source's code.
- principles.one-pattern: no new UI part; the Desk finding's existing words and "What to do".
- principles.decision-first: the finding states the older engine and the reason first, then what to do.
- principles.no-magic-values: the verdict follows state (running commit, source head, the repo's gate, CI verdicts); retention is the existing setting; no timer decides a hold.
- principles.code-over-agent: all code; no agent step.

## Constraints & Verification

- Names: `engine/engine/rescue.py` (`Reason`, `Verdict`, `judge`, `explain`); `install.source_ci_gate`, `install.keep_worker_log`, `install.prune_retired_logs`, `install.retired_logs`.
- `Reason` is a fixed set: `judge` returns no other; a held verdict is never an empty message (`Verdict.line` is empty only for `level`).
- `judge` raises nothing it knows of; an unexpected exception is the feed's own failure (the feed records it), never swallowed to a sentence.
- `source_ci_gate` never reads an error's words to classify; an unreadable gate is `gate`, a fact, not a guess to carry on with (no default policy as a fallback).
- A stale message cannot hold: the feed rewrites it at every read (a push or its pull), never a timer here.
- `told` is written whole with the rest of the state, before the events are sent from the outbox (`flows.owe`), as today; no new write path.
- Rule 5 untouched: `level` adds nothing to the message or the Desk.
- Not to do: no `Reason` read back from words; no second store of the verdict; no start-time mark for rollouts; no store version bump; no timer to retry; no new setting.
- Change of state: the deploy is still started by `enginedeploy.start` from the flow-bound feed read.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | one test per `Reason` | `engine/tests/test_rescue.py` | unit (engine suite) | each cause returns its reason with the facts in `detail`; only `shipping` starts a deploy; a test iterates `Reason` and fails when a value has no case |
| 2 | each reason on the Desk | `engine/tests/test_rescue.py` | unit | `ops.snapshot` with the delivery feed's message stubbed to each verdict's line: an "engine behind" repo's `problem.detail` and `fix` carry it; a "settings" problem and an empty message change nothing; the engine page text shows it |
| 3 | plumbing red ships, gating red holds | `engine/tests/test_rescue.py` | unit | `merges` runs the real `ci` over stubbed check runs: a plumbing check red with the gating checks green is `shipping`; the gating check red is `unpassed` naming it; under the old default `Policy()` the first is `unpassed` (the 25 Dec shape, fails before the fix) |
| 4 | gate read once per source commit | `tests/test_engine_install.py` | unit | `source_ci_gate` returns the source's `[ci] gate`/`plumbing` read by its code (a fixture source with a newer key the running build refuses); a second call at the same head does not run the process; a new head does; an unreadable config raises `SourceError` |
| 5 | feed message | `engine/tests/test_feeds.py` | unit | `_delivery_read`'s message starts with the verdict's line, empty only on `level` |
| 6 | same rollout read twice | `engine/tests/test_production_flows.py` | unit | a rollout id in two reads is one event; a duplicate in one read is one event |
| 7 | interleaved times | `engine/tests/test_production_flows.py` | unit | two rollouts, the later-told one with the earlier start: both sent |
| 8 | widening window | `engine/tests/test_production_flows.py` | unit | state told 3; a read of 100 older rollouts (as the engine switch) sends none; a new id sends one; a state with no `told` takes stock; an id older than the retention is not news and is dropped |
| 9 | bounded memory | `engine/tests/test_production_flows.py` | unit | the existing "what it remembers" test follows the retention: 60 rollouts spaced in time keep only those inside it |
| 10 | log kept, then pruned | `tests/test_engine_install.py` | unit | `retire` moves the log to `logs/retired/`; `prune_retired_logs` removes one whose mtime (set with `os.utime`) is past the retention and keeps a younger |
| 11 | upkeep prunes | `engine/tests/test_flow_engine.py` | unit | `sweep_test_servers` removes a retired log older than `settings.retention_days` |

Fixtures reused: `RescueTest`'s patched `schedules.desired`, `deploy_source`, `merges`, `enginedeploy` (moved with its tests to `test_rescue.py`); `test_production_flows.py`'s `view`, `failed`, `minutes`; `test_flow_engine.py`'s sweep case and `self.settings`; `tests/test_engine_install.py`'s newer-reads source fixture (line ~730); the temp-state `EngineSettings`. No test sleeps.

## Implementation Checklist

1. Add `source_ci_gate`, `retired_logs`, `keep_worker_log`, `prune_retired_logs` and the `retire` change to `plugins/factory/sfactory/engine.py`.
2. Create `engine/engine/rescue.py` as in Code Examples.
3. Modify `engine/engine/feedkinds.py`: delete `rescue`, call `rescue.judge` in `_delivery_read`, drop the imports no longer used.
4. Modify `engine/engine/ops.py`: `_delivery_said` and the explained repos in `snapshot`.
5. Modify `engine/engine/activities/upkeep.py`: prune retired worker logs in the sweep.
6. Modify `engine/engine/watch.py`: `_recent`, `told`, the retention parameter, its caller, and the module docstring's "At least once, never twice" paragraph.
7. Create `engine/tests/test_rescue.py` (tests 1-3) and move the `RescueTest` cases there; modify `engine/tests/test_feeds.py` (test 5).
8. Modify `engine/tests/test_production_flows.py` (tests 6-9), `engine/tests/test_flow_engine.py` (test 11) and `tests/test_engine_install.py` (tests 4, 10).
9. Modify `docs/designs/engine.md`: the reasons and the repo's own gate, the message as the one copy, told ids, retired logs.
10. Run the tests named in Testing Approach and fix what they report.

## Acceptance Criteria

- [ ] `engine/engine/rescue.py` has a `Reason` for each cause of the old `rescue` plus `gate`, and `judge` has no `return []` (test 1).
- [ ] No `rescue` store: `plugins/factory/sfactory/stores.py` is unchanged and the verdict is the delivery feed's `FeedResult.message` (test 5).
- [ ] With a plumbing check red and the gating checks green, `judge` ships; with the gating check red it returns `unpassed` naming it (test 3).
- [ ] `install.source_ci_gate` reads the repo's `[ci]` with the source's code, once per source commit (test 4).
- [ ] A held verdict shows in the "engine behind" finding of `ops.snapshot`, hence the Desk, the API and `factory engine status` (test 2).
- [ ] `retire` leaves the worker log in `logs/retired/`, and the upkeep sweep removes it past `retention_days` (tests 10, 11).
- [ ] The same rollout read twice is one event; two rollouts with interleaved start times are both sent; a widened read sends no told rollout; `production-events` stays version 2 (tests 6-8).
- [ ] `docs/designs/engine.md` names the reasons, the gate, the told ids and the retired logs.

## Open Questions

- [x] Does the rescue find the cause first? Decision (by the person's review): fix the likely cause now (the default `Policy()`), and keep every reason typed so a different cause names itself. The log of the stall is gone, so no replay from disk proves which one held; the design rests on the code's behaviour and the evidence above.
- [ ] A `told` that is absent (a state file written before this change) takes stock of its first read, so a rollout that appears in that one minute is not sent. Recommended: accept; it is the module's existing take-stock rule and the only way not to send the old history once more (the file's version does not change).
- [ ] `reconcile`'s "needs you" report line (`schedules.reconcile`) does not carry the reason, only the Desk/API/CLI snapshot does. Recommended: leave it; the line is a one-off report, and the finding that stays is the snapshot's.
- [ ] Path `level` shows no finding. Recommended: keep, since the finding needs a repo the engine cannot read.
- [ ] The engine can also be behind with every repo readable (delivery ships it then, as a rollout of its own). Recommended: out of scope.
