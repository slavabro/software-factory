# #512: The Desk's Overview and Inbox are still slow, and every page stalls during a rollout

**Design:** approved

## Description

#479 put five reads behind the Desk's reading layer (`engine/readings.py`), yet the Overview and `/inbox` are no faster live and every page stalled 9 to 25 s in a rollout. Measured in-process, the same code answers in 0.05 to 0.3 s, so the time is spent in what the layer still lets a page wait for, not in the reads: a cold or expired key makes the page wait for the whole read, a failed engine read is forgotten so every look repeats a 5 to 10 s connect, every refresh of a transcript reader runs at once in its own thread, and the Overview still makes four direct reads per look. The fix is in the layer: a page waits at most a declared half second for any read, heavy readers share two slots, a failure is kept for its retry window, and the four direct reads become declared readers.

## Evidence

All from the code on `main` (541abf8). The numbers named here are what the build step captures live, before and after (the "Measure" paragraph under Constraints); this sandbox has no engine, run log or Temporal, so nothing below is a live number.

**1. A rollout stalls every page (9 to 25 s).** `Desk.live` (`engine/engine/desk/server.py:333`) is read by `framed()`'s `frame.health` and by every page that shows the engine (lines 466, 647, 665, 743, 817, 878, 917, 956). When the engine's Temporal server is down or restarting, `_read` waits `CONNECT_TIMEOUT` (5 s) for the client and again for `check_health` (5 s, line 305-308). `live()` then calls `kept.forget(settings.repos)` for a failed read (line 340), so the reader holds nothing: the next look takes `Kept.get`'s cold path, which waits for a full read under the key's lock (`readings.py` `get`, last branch), and `engine.state` has `retry=0`, so it is never held back after a failure. Eight pages in a minute are eight serial 5 to 10 s waits. That is the 9 to 25 s measured at 16:09, with in-process reads (engine up) at 0.05 to 0.3 s. The same cold path makes every key wait on a fresh Desk process (a rollout starts one): `frame`, `inbox`, `flows.catalogue` and `engine.state` are `get`, not `ask`.

**2. `/inbox` and the Overview vary from 0.05 to 0.95 s warm.** Every reader marked `local` (`frame`, `inbox`, `flows.catalogue`, `flow.runs`, `backlog.counts`, ...) is expired by `Readings.changed()`, and `changed()` is called after every Desk action (`server.py:1155`) and after **every acting API call** (line 1344), which includes the agents of running flows. An expired key makes the next look `reread` and wait for the full read (`readings.py` `get` first branch): a git-backed read of 0.3 to 0.9 s lands on whichever person looks next. A person's own action should show at once; an agent's must not make a person's page wait.

**3. The Overview still reads four things on every look** (`overview_reads`, `server.py:464-490`): `ops.answered` (parses the whole actions log), `runlog.started_since` (a SQLite query), `ops.fleet` (registry read) and `ops.deploy_plan` (deploy state). `/inbox` reads `ops.answered` again (line 522). Each is small; together with the layer's waits they are most of the 0.10 to 0.80 s the Overview takes when its kept reads are all ready.

**4. 1.5 GB after four minutes.** `warm()` (line 434) starts one thread per refresh with no bound: `costs`, `flows.figures` and one `flow.usage` per project and flow all parse the session transcripts at the same moment (`ops.costs_view` -> `cost.session_records`; `factory_flow.usage`; `flows_figures` -> `usage_of`). N parsers at once hold N copies of the parsed transcripts and compete for the GIL with the request threads, which is also why in-process (one reader at a time) is 0.27 s and live is up to 0.8 s. Evidence the build captures (it decides whether this is the whole cause): RSS at 1, 2 and 4 minutes before and after, with `tracemalloc` top sizes at 4 minutes in a one-off run.

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `engine/engine/readings.py` | Modify | `Reader.first` and `Reader.heavy`; `get` waits at most `first`, honours `retry` for a cold key, an expired key keeps its old value while it is read again; `changed(wait=False)`; heavy readers share `HEAVY_WORKERS` slots; `engine.state` gets `retry=15`; readers `answered` and `overview.record` |
| 2 | `engine/engine/desk/server.py` | Modify | `live()` keeps a failed read; the Overview and `/inbox` read `answered` and `overview.record` through the layer; an acting API call expires with `wait=False`; `warm()` primes the two new readers |
| 3 | `engine/tests/test_readings.py` | Modify | The layer's new guarantees, by name |
| 4 | `engine/tests/test_desk.py` | Modify | Engine down: one read, pages answer at once; the Overview makes no direct read; replace #479's "a failed read is not kept" test |
| 5 | `docs/designs/platform.md` | Modify | §5's guarantee "a face never waits for a slow read it has made before" now says: a face waits at most a reader's `first`, whether or not it has read before |

## Scope

```toml
files = [
  "engine/engine/readings.py",
  "engine/engine/desk/server.py",
  "engine/tests/test_readings.py",
  "engine/tests/test_desk.py",
  "docs/designs/platform.md",
]
```

## Technical Design

One layer owns every wait. After this change a Desk page never waits longer than `Reader.first` (0.5 s) for any read, whether the key was never read, expired by a change or is being refreshed; it shows the old value (or "being read") and the next look shows the new one. A read that finishes inside `first` (the common local one) is shown at once, so a person's own action still shows what it did.

| Decision | Choice | Rationale |
|---|---|---|
| Where | `Kept.get` in `readings.py`, for every page | One owner of waiting (principles.root-cause); no page learns about it |
| Wait bound | `Reader.first = 0.5` s, a declared field with a default | Each reader may say otherwise; "no page over 1 s" holds with the page's own work around it |
| Cold or expired key | Start the single refresh, wait up to `first`, return what is kept | The same single-flight refresh `ask` already uses; no second path |
| Failed read of a cold key | Kept with its error; tried again after `retry or fresh` (as `ask` does) | A down engine costs one 5 to 10 s read per window, behind the pages, not one per look |
| Down engine | `_live_read` returns `Stamped(Live, now, error)` and `live()` stops forgetting | `Stamped` already carries "value plus why it failed": retry applies, the page shows the engine down |
| Change by an agent's API call | `changed(wait=False)`: marks the reads old, they refresh behind the next look | A person's page doesn't wait for a flow's step; their own POST keeps `wait=True` |
| Many transcript refreshes | `Reader.heavy`: shared `HEAVY_WORKERS = 2` slots | Bounds parsed copies in memory and GIL competition; threads stay, only the slot is shared |
| Overview's direct reads | Two declared readers, `answered` (shared with `/inbox`) and `overview.record` (run trend, fleet, deploy plan) | The layer's own mechanism; two, not four, since three share one record and one page |
| Persisted readings across restarts | Not built | `platform.md` §5 defers the store until a watched reader needs it; the bounded wait already caps a cold start at `first` per page |

### Code Examples

```python
# engine/engine/readings.py: the imports and the Reader, replacing the header through the end of `class Reader`
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Hashable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, replace
from typing import Any, Generic, TypeVar

T = TypeVar("T")

HEAVY_WORKERS = 2  # reads of every transcript running at once, across all heavy readers


@dataclass(frozen=True)
class Reader:
    """One kind of reading, declared once."""

    kind: str
    source: str  # where it comes from, as a page says it: "GitHub", "the session transcripts"
    fresh: float  # seconds: read again behind the page after this long
    stale: float  # seconds: past this age a page calls the value stale (a refresh is failing or slow)
    retry: float = 0.0  # seconds before a failed read is tried again (0: `fresh`)
    local: bool = False  # read from the factory's own record, quickly: a change makes the next look read it again
    first: float = 0.5  # seconds a page waits for a read it has no current value of; then it shows what is kept
    heavy: bool = False  # parses every transcript: shares HEAVY_WORKERS slots so a start's refreshes don't pile up
```

```python
# engine/engine/readings.py: in READERS, the changed and new lines (every other line stays as it is)
    Reader("flow.usage", "the session transcripts", fresh=120, stale=900, heavy=True),  # a flow's spend and runs
    Reader("costs", "the session transcripts", fresh=120, stale=900, heavy=True),  # the costs page
    Reader("flows.figures", "the session transcripts and the run log", fresh=120, stale=900, heavy=True),  # every flow's runs and spend
    Reader("engine.state", "the engine", fresh=60, stale=300, retry=15, local=True),  # its builds, schedules and what waits for you
    Reader("answered", "the action log", fresh=15, stale=120, retry=15, local=True),  # decisions answered, by days back
    Reader("overview.record", "the run log, the machine registry and the deploy record", fresh=15, stale=120, retry=15,
           local=True),  # the Overview's run trend, fleet and deploy plan
```

```python
# engine/engine/readings.py: class Kept, replacing __init__, _read's tail, _refresh, get, refresh and expire
    def __init__(self, reader: Reader, background: bool = True, heavy: threading.Semaphore | None = None) -> None:
        self.reader, self.background = reader, background
        self.fresh, self.retry = reader.fresh, reader.retry
        self._heavy = heavy if reader.heavy else None  # slots shared by every heavy reader (Readings makes them)
        self._lock = threading.Lock()  # guards the dicts
        self._settled = threading.Condition(self._lock)  # a refresh ended: pages waiting on it look again
        self._reads: dict[Hashable, Reading[T]] = {}
        self._key_locks: dict[Hashable, threading.Lock] = {}
        self._refreshing: set[Hashable] = set()
        self._expired: set[Hashable] = set()  # changed since it was read: the next look reads it again, waiting `first`

    def _refresh(self, key: Hashable, fetch: Callable[[], T]) -> None:
        slot: AbstractContextManager[Any] = self._heavy if self._heavy is not None else nullcontext()
        try:
            with slot, self._key_lock(key):
                self._read(key, fetch)
        finally:
            with self._settled:
                self._refreshing.discard(key)
                self._settled.notify_all()

    def _wait(self, key: Hashable, seconds: float) -> None:
        """Wait for the refresh of `key` that is under way, at most `seconds`."""
        with self._settled:
            self._settled.wait_for(lambda: key not in self._refreshing, seconds)

    def get(self, key: Hashable, fetch: Callable[[], T]) -> Reading[T]:
        """What is kept for `key`. Current or merely old: at once (an old one starts a refresh behind the page). Nothing
        kept, or changed since: the read is started and the page waits for it at most `first`; past that it gets what
        is kept (the old value, or none with why the last try failed) and the next look gets the new one. A key whose
        last try failed is not tried again before its retry window ends."""
        with self._lock:
            have = self._reads.get(key, Reading(reader=self.reader))
            expired = key in self._expired
            self._expired.discard(key)
        now = time.time()
        if have.read_at is not None and not expired:
            if now - have.tried_at >= (self.retry if have.error and self.retry else self.fresh):
                self.refresh(key, fetch)
                if not self.background:
                    return self.peek(key)
            return have
        if not expired and have.error and now - have.tried_at < (self.retry or self.fresh):
            return have
        self.refresh(key, fetch)
        if self.background:
            self._wait(key, self.reader.first)
        return self.peek(key)

    def expire(self, wait: bool = True) -> None:
        """Changed: `wait`, the next look reads again and waits `first` for it (a person sees what they did); not, the
        reads count as old, and the next look refreshes them behind the page."""
        with self._lock:
            if wait:
                self._expired.update(self._reads)
            else:
                self._reads = {k: replace(r, tried_at=0.0) for k, r in self._reads.items()}
```

```python
# engine/engine/readings.py: class Readings, replacing __init__ and changed
    def __init__(self, background: bool = True, readers: dict[str, Reader] | None = None) -> None:
        heavy = threading.Semaphore(HEAVY_WORKERS)
        self._kept: dict[str, Kept[Any]] = {k: Kept(r, background, heavy) for k, r in (readers or READERS).items()}

    def changed(self, wait: bool = True) -> None:
        """A change was made: what is read from the factory's own record is read again. `wait`: before it is next
        shown (a person's own change); not: behind the next look (a flow's step, an agent's call)."""
        for kept in self._kept.values():
            if kept.reader.local:
                kept.expire(wait)
```

`server.py` imports `Stamped` from `engine.readings` beside `Reading`. `Kept.reread`, `ask`, `refresh`, `peek`, `keys` and `forget` stay as they are. Note on `refresh`: it starts its thread as today; the heavy slot is taken inside `_refresh`.

```python
# engine/engine/desk/server.py: class Desk, replacing _live_read and live
    def _live_read(self, settings: EngineSettings) -> Stamped[pages.Live]:
        try:
            live = self._on_loop(self._read(settings))
        except TimeoutError as e:
            live = pages.Live(None, _short(e))
        return Stamped(live, time.time(), live.error if live.snap is None else "")

    def live(self, settings: EngineSettings) -> pages.Live:
        """What the engine is now, kept behind the pages (`engine.state`): a look takes the last answer at once and a
        refresh runs behind it. A down engine is kept too, with why, and asked again after the reader's retry: a look
        never waits for a connect that is known to fail."""
        got = self.readings.get("engine.state", settings.repos, partial(self._live_read, settings))
        live = got.value or pages.Live(None, got.error or "the engine is being read")
        return live if live.snap is None else replace(live, read=got)  # the pages say how old it is (pages.as_of)
```

```python
# engine/engine/desk/server.py: class Desk, new, after production_read
    def _record_read(self, settings: EngineSettings) -> tuple[Any, str, Any, Any]:
        """What the Overview shows from the factory's own record: the run trend (with why it can't be read), the fleet
        and the deploy plan."""
        try:
            runs, runs_error = runlog.started_since(overview.since_trend()), ""
        except Exception as e:  # noqa: BLE001 — a run log that can't be read is said where runs show, never a dead page
            runs, runs_error = [], _short(e)
        return runs, runs_error, ops.fleet(settings), ops.deploy_plan(settings)

    def answered(self, settings: EngineSettings, days: int) -> list[dict[str, Any]]:
        """Decisions answered in the last `days`, kept behind the pages (`answered`); none while it is first read."""
        got = self.readings.ask("answered", days, lambda: ops.answered(settings, days=days))
        return got.value or []
```

```python
# engine/engine/desk/server.py: overview_reads, replacing from `projects = ...` through the `return overview.Reads(` line's first argument group
        projects = [r.project for r in live.snap.repos if r.project] if live.snap else []
        record = self.readings.ask("overview.record", settings.repos, partial(self._record_read, settings))
        runs, runs_error, machines, plan = record.value or ([], record.error or "being read", [], None)
        return overview.Reads(
            live=live, github=github, waiting=self.waiting(),
            answered_today=overview.answered_today(self.answered(settings, 1), settings),
            runs=runs, runs_error=runs_error,
            # running, steps, ci, costs, production and backlog: as they are
            machines=machines, plan=plan, now=time.time())
```

```python
# engine/engine/desk/server.py: Desk.inbox, the last statement's `ops.answered(settings)` argument
        return inbox_pages.inbox_page(settings, items, self.answered(settings, ops.ANSWERED_DAYS), form, notice, chosen,
                                      open_, detail, titles, boards, "" if items else failed)
```

```python
# engine/engine/desk/server.py: Desk.api, the acting branch (line 1343-1344)
            if acting:
                self.readings.changed(wait=False)  # a flow's or an agent's change: a person's page doesn't wait for it
```

```python
# engine/engine/desk/server.py: Desk.warm, after the `inbox` line
        self.readings.of("answered").refresh(1, lambda: ops.answered(settings, days=1))
        self.readings.of("answered").refresh(ops.ANSWERED_DAYS, lambda: ops.answered(settings, days=ops.ANSWERED_DAYS))
        self.readings.of("overview.record").refresh(settings.repos, partial(self._record_read, settings))
```

## Principles

- principles.reuse: `Readings`/`Kept` and `Stamped`, the layer every slow read already uses; the single-flight `refresh` that `ask` has serves the cold path too. Weighed and refused: a TTL cache in front of the Desk, a persisted store (`platform.md` §5 defers it), a second pool for pages. Two new declared readers (`answered`, `overview.record`) because no reader holds the action log or the run trend.
- principles.a-flow: reads only; no behaviour a person changes.
- principles.generic: no project named; holds for any repos list and any reader.
- principles.root-cause: the root cause is that the layer lets a page wait for a whole read (cold, expired, failed and forgotten) and runs every heavy refresh at once; fixed once in `Kept.get`/`refresh`/`expire`, so any current or later reader gets it. Not a timeout or retry added to one page.
- principles.simple: one wait bound, one slot count, one retry rule, two readers; no new class, cache, store or setting file.
- principles.prior-art: stale-while-revalidate (HTTP `Cache-Control` RFC 5861) with a bounded wait for a cold key, as a CDN serves stale content while revalidating, and a bulkhead (a shared limit on heavy work) as in Hystrix/resilience4j; a persisted cache across restarts (as a browser's HTTP cache) was left for the store `platform.md` plans.
- principles.scales: bounds are per reader, not per page or project; a hundred projects share two heavy slots instead of making a hundred parsers.
- principles.a-setting: `first`, `heavy`, `retry` are declared per reader in `READERS`, the layer's own table; `HEAVY_WORKERS` is a module constant (open question below).
- principles.one-owner: `readings.py` owns how long anyone waits; pages stop owning it by accident.
- principles.one-pattern: every read through the one declared-reader pattern; the Overview's four direct reads join it.
- principles.decision-first: no page change; the PR body opens with the before/after table of live numbers.

## Constraints & Verification

- No page, template or style change; `overview.Reads`, `pages.Live` and `inbox_page` keep their shapes.
- `get` never waits longer than `reader.first` (plus the time to start a thread); `background=False` (tests, the CLI) still reads inline and in full.
- Errors: a failed read keeps its last good value with why; a cold key with no value returns `Reading(None, None, error)` and callers show "being read" or why (they already do: `framed`, `inboxed`, `live`); a down engine shows as down, never the last healthy snapshot (`live()` returns `Live(None, why)` while the reading has an error: `Stamped` carries the error, `got.value` is that `Live`).
- Do not add a timeout, retry or cache to any page or to `Desk`; do not make `production` or `frame.health` `local`.
- A new reader goes in `READERS` with its source, `fresh < stale`; `test_every_reader_says_its_source_and_how_fresh_and_stale_it_is` covers it.
- The API's acting calls use `changed(wait=False)`; the Desk's own POST (`act`, line 1155) stays `changed()`.
- **Measure** (done-when 1 and 3): on the engine's machine, signed in, warm, 5 loads each of `/`, `/inbox`, `/projects`, `/production`: `curl -s -o /dev/null -w '%{time_total}\n'`; for a rollout, the same loop on `/`, `/inbox` and `/engine` for the whole of a deploy, and the Desk's RSS (`ps -o rss= -p PID`) at 1, 2 and 4 minutes after a start. Tables before (on `main`) and after (on the branch) first in the PR body, with each cause above confirmed or struck by its number. Where a number cannot be taken in the sandbox the PR says so; nobody writes a live figure from the sandbox.
- SIGTERM and the `factory engine get` hang: the issue's correction ties those to the laptop's sleep (PR #524); not in this design.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | `test_a_cold_key_waits_at_most_first_and_is_read_behind` | `engine/tests/test_readings.py` | unit | A fetch that blocks on an Event, `first=0.05`: `get` returns `(None, None, "")` inside 0.5 s; after the Event, the next `get` returns the value |
| 2 | `test_a_failed_cold_read_is_not_tried_again_inside_its_window` | `engine/tests/test_readings.py` | unit | `retry=0`, `fresh=60`; a failing fetch counted: five `get` calls make one read |
| 3 | `test_an_expired_key_shows_the_new_value_when_the_read_is_quick_the_old_when_slow` | `engine/tests/test_readings.py` | unit | After `expire()`: fast fetch returns the new value; a fetch blocked on an Event returns the old one inside `first` |
| 4 | `test_a_change_without_waiting_refreshes_behind_the_next_look` | `engine/tests/test_readings.py` | unit | `changed(wait=False)`: the next `get` returns the old value at once and a second read happens |
| 5 | `test_heavy_readers_share_their_slots` | `engine/tests/test_readings.py` | unit | Five heavy keys refreshed with fetches that count concurrent runs: the peak is `HEAVY_WORKERS` |
| 6 | `test_the_overview_makes_no_direct_read` | `engine/tests/test_desk.py` | unit | Patch `runlog.started_since`, `ops.answered`, `ops.fleet`, `ops.deploy_plan` with counters; GET `/` and `/inbox` three times: one call each |
| 7 | `test_a_down_engine_costs_one_read_and_pages_answer_at_once` | `engine/tests/test_desk.py` | unit | `Desk._read` counts and returns `Live(None, "down", reachable=False)`: five GETs of `/`, `/engine`, `/projects` make one read and the pages say the engine is down; after the retry window a good read shows the engine up. Replaces #479's "a failed read is not kept" test |
| 8 | `test_an_api_change_does_not_make_a_page_wait` | `engine/tests/test_desk.py` | unit | After an acting API call, a slow inbox read does not hold `/inbox` past `first` |

Reuse: `Kept(..., background=False)` and the thread/Event helpers in `test_readings.py`; `Served`, `snapshot()` and `Desk(background=False)` in `test_desk.py`.

## Looks

The pages do not change; the look proves they still render, in both themes and at phone width, from the kept reads.

```toml
[[look]]
id = "overview"
page = "/"

[[look]]
id = "inbox"
page = "/inbox"
```

## Implementation Checklist

- [x] 1. Modify `engine/engine/readings.py`: add `Reader.first` and `Reader.heavy`, `HEAVY_WORKERS`, the two readers, `retry=15` on `engine.state`, `heavy=True` on the three transcript readers.
- [x] 2. Modify `engine/engine/readings.py`: rewrite `Kept.__init__`, `_refresh`, `_wait`, `get`, `expire` and `Readings.__init__`/`changed` as in the examples.
- [x] 3. Modify `engine/engine/desk/server.py`: `_live_read` and `live()`; `_record_read` and `answered`; `overview_reads` and `inbox` use them; the API's acting branch calls `changed(wait=False)`; `warm()` primes the new readers.
- [x] 4. Modify `engine/tests/test_readings.py`: tests 1 to 5.
- [x] 5. Modify `engine/tests/test_desk.py`: tests 6 to 8; remove #479's failure-not-kept test the new rule replaces.
- [x] 6. Modify `docs/designs/platform.md`: §5's guarantee, as in the Files table.
- [x] 7. Run the tests named in Testing Approach (`cd engine && python -m unittest tests.test_readings tests.test_desk`) and `cd engine && python -m mypy engine`, and fix what they report.

## Acceptance Criteria

- [x] `engine/engine/readings.py`: `Kept.get` returns within `reader.first` plus thread start for a cold, expired or failed key (tests 1, 3).
- [x] A failed read of a cold key is not tried again before `retry or fresh` (test 2); `engine.state` has `retry=15`.
- [x] `Readings.changed(wait=False)` refreshes behind the next look; the API's acting calls use it and the Desk's POST does not (tests 4, 8).
- [x] The three transcript readers are `heavy` and at most `HEAVY_WORKERS` run at once (test 5).
- [x] `Desk.live` does not forget a failed read; five looks at a down engine make one read (test 7).
- [x] The Overview and `/inbox` make no direct read of the action log, run log, fleet or deploy plan (test 6).
- [ ] The PR body has live before/after tables for `/`, `/inbox`, a rollout window and the Desk's RSS, each cause confirmed or struck with its number; the Overview and `/inbox` under 0.1 s warm and no page over 1 s in a rollout, or the shortfall said with its cause.
- [x] `docs/designs/platform.md` §5 states the bounded wait.
- [ ] The Overview and the Inbox render with no sideways scroll at phone width and read in both themes (look:overview, look:inbox)

## Open Questions

- [ ] The 1.5 GB: unproven here. Recommended: take the build's RSS and `tracemalloc` figures (Measure) before and after the `heavy` slots; if memory is still high, file a follow-up for the transcript parser itself (it should stream, not keep every record), because this design only bounds how many run at once.
- [ ] `HEAVY_WORKERS = 2` and `first = 0.5` as constants/defaults in `readings.py`. Recommended: keep them there, because they are the layer's own limits and every reader may override `first`; make them `engine.toml` settings only if a second value is ever wanted (principles.a-setting).
- [ ] SIGTERM not ending `factory engine get` and the 13 to 34 minute hang (the issue's first comment). Recommended: a separate task; the second comment shows the hang was the laptop asleep, and PR #524 keeps it awake.
- [ ] A restarted Desk starts cold. Recommended: leave it to the persisted store `platform.md` §5 plans; the bounded wait caps a cold start at 0.5 s per page for now.
- [ ] `_live_read` now returns `Stamped[Live]`, so `engine/tests/test_health.py` (not in Scope) had to change: its two `_live_read` stubs return `Stamped(live(...), 0.0)`. Recommended: keep it; the stub follows the signature the design sets, and the test still checks the probe reads now, never kept. Done that way.
- [ ] `Readings.get` is typed `Callable[[], T] -> Reading[T]`, so for a fetch returning `Stamped[Live]` mypy sees `Reading[Stamped[Live]]`, while `Kept._read` keeps the `Live` itself. Recommended: one `cast(Reading[pages.Live], ...)` in `Desk.live` with a comment, not a typing change to the layer the design leaves as is; if a second reader ever returns `Stamped`, type `fetch` as `Callable[[], T | Stamped[T]]` in `readings.py`. Done with the cast.
- [ ] The merge review's six major findings (review gate, issue #527) are fixed in the shared layer, outside this design's Scope: `engine/engine/health.py` (a `READING` vitals, unknown, never degraded), `engine/engine/desk/pages.py` (`Live.reading`), `engine/engine/desk/overview.py` and `engine/engine/desk/inbox_pages.py` (the `overview.record` and `answered` readings passed through, shown as being read or why), and `engine/tests/test_desk_design.py` (the top bar's neutral word is now "Engine being read"). Recommended: keep them in this change, since each finding breaks this task's own start-up and rollout window. Done that way.
