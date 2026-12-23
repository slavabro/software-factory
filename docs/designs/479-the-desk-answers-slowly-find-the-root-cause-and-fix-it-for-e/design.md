# #479: The Desk answers slowly: find the root cause and fix it for every page

**Design:** awaiting review

## Description

Every Desk page that reads something slow does it again on every request, because that read is not behind the Desk's reading layer (`engine/readings.py`, which keeps a slow read and refreshes it behind the page). Three reads were left out: the engine's snapshot (`Desk.live`: Temporal calls plus a git read per repo, run on the Desk's one Temporal loop, so eight loads queue), the production view (`/production` calls `production_read` itself instead of the declared `production` reader) and the inbox (`ops.inbox` and every project's support board, which open each waiting run's checkout and run git). The fix puts the three behind the layer, so a page takes the last answer at once and a refresh runs behind it.

## Evidence

**Measured on the engine's machine** (by the person who asked; `curl` `time_total`, signed in, 5 sequential loads each, warm, the live Desk):

| Page | Seconds | Calls `live()`? |
|---|---|---|
| `/` | 0.23 to 0.88 (2.8 cold) | yes |
| `/projects` | 0.15 to 0.17 | yes |
| `/engine` | 0.14 to 1.33 | yes |
| `/flows` | 0.17 to 0.59 | yes (part of its pages) |
| `/production` | 0.11 | no |
| `/inbox` | 0.18 to 0.30 | no |
| `/costs` | 0.004 | no (kept) |

Eight parallel loads of `/`: 0.70 to 1.97 s each. They queue because `ops.snapshot` runs git inside a coroutine on the Desk's one Temporal loop, so the loop is held for every look.

**Measured here, from the sandbox** (this machine's real config, two repos, one build; no Temporal and no readable run log, so these show which reads repeat, not the engine machine's totals). Each is the cost of one call of what the request makes:

| Read on the request path | Time here | Kept behind the pages? |
|---|---|---|
| `ops._repo_view`, per repo, inside `live()` | 0.11 and 0.14 s, serial | no |
| Temporal calls inside `live()` (health, N describes, per build counts, task queue poll) | not reachable here; at least 5 + N round trips, serial | no |
| `/inbox`: `support.board` for all repos | 0.05 s: 8 subprocess calls (4 `git remote get-url`, 2 `git rev-parse`, 2 `git show` of `.factory.toml`) | no |
| `/inbox`: `ops.inbox` | the run log cannot be opened in the sandbox; its work per waiting run: `flow_acts.merged` opens the run's project at its ref (git), then `form_boxes`, `case`, `discuss.state` read files | no |
| `/inbox`: `ops.answered` | 0.002 s | no, and not worth keeping |
| `/production`: `production_read` with every inner read already kept | 0.12 s, 20 subprocess calls (`git rev-parse` per `read_committed`, `git remote get-url` per `identity.of`, `git -C` reads) | **the page does not use the `production` reader** |
| `/costs` | kept | yes |

So `/inbox` and `/production` are **the same class of cause**: a read of git or the factory's files made on the request path that the reading layer does not keep. `/production` is the sharpest case: the reader `production` is declared, warmed at start and used by the Overview, and the `/production` page itself bypasses it, so the "kept" inner reads (`deploy.record`, `instance.health`) still sit behind a per-request recompose of 20 git calls. `/inbox` has no reader at all. `/costs` is 50x faster because it is the one of the three kinds already read through the layer (`peek`/`ask`). `engine.state` (the snapshot) is declared in `readings.py` and has no caller.

**Cause** (code path): `Desk.live` (`engine/engine/desk/server.py`) -> `_on_loop(_read)` -> `ops.snapshot` + `ops.pollers`, called at lines 427, 564 (frame health), 587, 602, 680, 751, 815, 854, 893 and 1205; `Desk.page` `/production` -> `production_read` direct; `Desk.inbox` -> `waiting()` (`ops.inbox`) + `support()` (`support_service.board` per repo), and `waiting()` again from the Overview (line 439) and `decide`. Every other slow read already goes through `Readings`; these three were missed.

**Before and after, reproducible:** `timing.py` in this design's folder times `Desk.handle` in-process for `/`, `/projects`, `/engine`, `/flows`, `/inbox`, `/costs` and `/production`, once and with 8 requests at once, with a stand-in `Desk._read` that holds the loop 0.15 s (what the real snapshot costs). Run on main in the sandbox (seconds; median of 5 looks, 8 at once is the slowest of 8; `/costs` answered 500 here, no transcripts):

| Page | Once | 8 at once |
|---|---|---|
| `/` | 0.377 | 2.423 |
| `/projects` | 0.313 | 2.337 |
| `/engine` | 0.367 | 2.170 |
| `/flows` | 0.107 | 0.846 |
| `/inbox` | 0.071 | 0.217 |
| `/costs` | (500 here) | |
| `/production` | 0.073 | 0.211 |

The queue reproduces (eight looks of `/` take 2.4 s), so the stand-in is faithful to the cause. The build step runs it again on the branch and puts both tables in the PR; the live numbers after rollout are taken on the engine's machine by the person answering.

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `engine/engine/readings.py` | Modify | Declare the `inbox` reader (local: an action expires it) |
| 2 | `engine/engine/desk/server.py` | Modify | `live()` reads through `engine.state`; `/production` reads through `production`; `waiting()` and the inbox page read through `inbox`; `warm()` primes the three |
| 3 | `engine/tests/test_desk.py` | Modify | Call-count tests: many requests, one read, per page; a change reads again; a failure is not kept |

## Scope

```toml
files = [
  "engine/engine/readings.py",
  "engine/engine/desk/server.py",
  "engine/tests/test_desk.py",
]
```

## Technical Design

One layer, three reads put behind it; no new cache, setting or per-page case. A page takes the kept value at once; a value older than its reader's `fresh` starts one refresh behind the page; a reader declared `local` is expired by `Readings.changed()` (called after every action), so the next look after a change reads again and a person sees what they did.

1. **`engine.state` (`live()`).** `Readings.get("engine.state", settings.repos, ...)`. A failed read (`snap is None`) is returned so the page says why, and is forgotten, so a recovered engine shows as recovered at once. `frame.health` keeps asking `live()` and now shares the kept read.
2. **`production` (`/production`, `/production/project`).** The page reads `Readings.get("production", "all", production_read)`, the key the Overview and `warm()` already use. The reader is not `local` (its inner reads probe health over the network, and a change would make every next page wait). So an action on a product forgets the `production` key together with the inner reads it already forgets (`deploy.record`, `deploy.paused`, `rollout.run`): the next page shows what the action did.
3. **`inbox` (`/inbox`, `waiting()`).** A new declared reader: `Reader("inbox", "the run log, the repos and the case logs", fresh=15, stale=120, retry=15, local=True)`, the numbers of `frame` and `flow.runs`, which read the same record. Its value is `(items, boards)`: `ops.inbox(settings)` and the support boards built from those items, one read, key `settings.repos`. `waiting()` returns the items from it, so the Overview and `decide` share the kept read. It is `local`: answering a decision, an action's `changed()` expires it, and the next look reads again, so the answered decision leaves the page at once. A run that moves on by itself shows up to 15 s late at most; an answer to a step no longer waiting is refused by `answer_flow` ("is not waiting for"), as today. `ops.answered` (0.002 s) stays a direct read.

| Decision | Choice | Rationale |
|---|---|---|
| Where the fix lives | The reading layer, three reads | Same cause, one owner; no page learns about caching (principles.root-cause) |
| Mechanism | `Readings` with the declared readers `engine.state`, `production`, and one new declared `inbox` | The layer's own way: every slow read declared once in `READERS`; no new cache |
| New reader | One, `inbox`, not one per page | The inbox, the Overview and `decide` need the same read; one key |
| `production` freshness | Not `local`; the action forgets the key | A change must not make every page wait on health probes; the action already forgets its inner reads |
| Failed `live()` | Returned, forgotten | Never shows an old healthy state over a down engine |
| `ops.answered` | Left direct | 0.002 s; keeping it would add a reader for nothing |

### Code Examples

```python
# engine/engine/readings.py: in READERS, after the `frame` reader
    Reader("inbox", "the run log, the repos and the case logs", fresh=15, stale=120, retry=15, local=True),  # what waits for you, and support
```

```python
# engine/engine/desk/server.py: in class Desk, replacing `live`
    def _live_read(self, settings: EngineSettings) -> pages.Live:
        try:
            return self._on_loop(self._read(settings))
        except TimeoutError as e:
            return pages.Live(None, _short(e))

    def live(self, settings: EngineSettings) -> pages.Live:
        """What the engine is now, kept behind the pages (`engine.state`): a look takes the last answer at once and a
        refresh runs behind it. A read that failed is shown as it is and not kept, so the next look asks again."""
        kept = self.readings.of("engine.state")
        got = kept.get(settings.repos, partial(self._live_read, settings))
        live = got.value or pages.Live(None, got.error or "the engine was not read")
        if live.snap is None:
            kept.forget(settings.repos)
        return live
```

```python
# engine/engine/desk/server.py: in class Desk, replacing `waiting`, and the start of `inbox`
    def _inbox_read(self, settings: EngineSettings) -> tuple[list[dict[str, Any]], list[support_service.Board]]:
        items = ops.inbox(settings)
        return items, self.support(settings, items)

    def inboxed(self, settings: EngineSettings) -> tuple[list[dict[str, Any]], list[support_service.Board]]:
        """What waits for a person and every project's support, kept behind the pages (`inbox`): read-only for the
        callers, who share it. Not read yet or failed: nothing waits, as a read that failed always said."""
        return self.readings.get("inbox", settings.repos, partial(self._inbox_read, settings)).value or ([], [])

    def waiting(self) -> list[dict[str, Any]]:
        try:
            return self.inboxed(self.load_settings())[0]
        except Exception:  # noqa: BLE001 — the inbox never fails the overview
            return []

    def inbox(self, settings: EngineSettings, args: dict[str, str], form: str) -> str:
        items, boards = self.inboxed(settings)
        notice = ""
        # ...the rest of the method as it is, down to the last statement, which now ends:
        return inbox_pages.inbox_page(settings, items, ops.answered(settings), form, notice, chosen, open_, detail,
                                      titles, boards)
```

```python
# engine/engine/desk/server.py: in Desk.page, `/production` branch, replacing `prod = self.production_read(settings)`
            read = self.readings.get("production", "all", partial(self.production_read, settings))
            if read.value is None:
                return Response(500, pages.error_page(settings, "Production", read.error or "not read"))
            prod = read.value
```

```python
# engine/engine/desk/server.py: in the action's redirect, `production-` branch, after the inner kinds are forgotten
            self.readings.of("production").forget("all")  # the next page composes the view again, from what the action changed
```

```python
# engine/engine/desk/server.py: in Desk.warm, after the `production` line
        self.readings.of("engine.state").refresh(settings.repos, partial(self._live_read, settings))
        self.readings.of("inbox").refresh(settings.repos, partial(self._inbox_read, settings))
```

(`self.readings.of("production").refresh("all", ...)` is already in `warm()`.)

## Principles

- principles.reuse: `Readings` with the declared readers `engine.state` and `production`; one new declared reader (`inbox`) because none holds the inbox; a TTL cache in front of a page was weighed and refused.
- principles.a-flow: no behaviour change; reads only.
- principles.generic: no project named; holds for any repos list.
- principles.root-cause: timed the request path page by page; the cause is three slow reads left out of the one layer that keeps slow reads, fixed there for every page, not per page.
- principles.simple: three functions changed, one reader declared, two lines in `warm`; no cache, setting or flag.
- principles.prior-art: the Desk's own `Readings` (stale-while-revalidate), as HTTP's `stale-while-revalidate`; nothing new.
- principles.scales: one kept read per repos list, not per page, project or run.
- principles.a-setting: `fresh`/`stale` are each reader's declared numbers; the new reader copies those of the readers over the same record.
- principles.one-owner: `Readings` owns freshness; the pages stop owning it by accident.
- principles.one-pattern: the same declared-reader pattern as every other slow read.
- principles.decision-first: no page change; the PR carries before/after tables first.

## Constraints & Verification

- No page, template or `ops.py` change; no new setting or file besides the one declared reader.
- `live()` returns a `pages.Live` as today; callers are untouched.
- Failure cases: a timeout or down engine returns `Live(None, why)` and is forgotten; a failed inbox read says “Couldn’t read” with its reason, still reads each project's support on its own, and is read again after `retry` (15 s); a decision opened that the kept list lacks is read again first; a failed `production` read is a 500 page with the reason.
- The inbox value is shared between requests: pages read it and never change it.
- Do not add a cache, timeout or special case to any page; do not make `production` `local`.
- The PR body carries the before and after tables from `timing.py` (main and the branch, in-process stand-in `_read` of 0.15 s), first thing in the body.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | Many requests, one snapshot | `engine/tests/test_desk.py` | unit | Patch `Desk._read` with a counting coroutine returning a `Live` with a snapshot (`snapshot()`, line 76); GET `/`, `/projects`, `/engine` three times each: the count is 1 (the pin) |
| 2 | A change reads again | `engine/tests/test_desk.py` | unit | After `desk.readings.changed()` the next look makes a second read |
| 3 | A failed read is not kept | `engine/tests/test_desk.py` | unit | `_read` returns `Live(None, "down")` then a good one: the second look shows the good one |
| 4 | Inbox: one read | `engine/tests/test_desk.py` | unit | Patch `ops.inbox` and `Desk.support` with counters; GET `/inbox` and `/` three times: one read each; after `changed()` a second |
| 5 | Production: one read | `engine/tests/test_desk.py` | unit | Patch `Desk.production_read` with a counter returning an empty `production.Production`; GET `/production` three times: one read |

Reuse: `Served`, the `test_desk.py` snapshot builder and `Desk(background=False)`.

## Looks

```toml
[[look]]
id = "design"
page = "/design"
```

## Implementation Checklist

1. [x] Modify `engine/engine/readings.py`: declare the `inbox` reader.
2. [x] Modify `engine/engine/desk/server.py`: replace `live` by `_live_read` and the kept `live`.
3. [x] Modify `engine/engine/desk/server.py`: add `_inbox_read` and `inboxed`; make `waiting()` and `inbox()` read through them.
4. [x] Modify `engine/engine/desk/server.py`: make `/production` read through the `production` reader and forget its key on a `production-` action.
5. [x] Modify `engine/engine/desk/server.py`: prime `engine.state` and `inbox` in `warm`.
6. [x] Modify `engine/tests/test_desk.py`: add tests 1 to 5.
7. [x] Run `timing.py` (this design's folder) on main and on the branch, and put both tables in the PR.
8. [x] Run the tests named in Testing Approach and fix what they report.

## Acceptance Criteria

- [x] `Desk.live` in `engine/engine/desk/server.py` reads through `readings.of("engine.state")` (test 1: three requests to each of three pages cause one snapshot read).
- [x] An action's `Readings.changed()` makes the next look read again (test 2).
- [x] A failed engine read is shown with its reason and not kept (test 3).
- [x] `/inbox` and `waiting()` read through the `inbox` reader declared in `engine/engine/readings.py`: repeated requests make one read, an action makes the next look read again (test 4).
- [x] `/production` reads through the `production` reader: repeated requests make one read (test 5).
- [ ] The Desk's design page (the one page the look server serves: sample data, no engine) still renders after the change (look:design). The other pages are not served by it; their rendering from the kept reads is proved by tests 1, 4 and 5 and the before/after tables in the PR.
- [ ] The PR shows `timing.py`'s table on main and on the branch (once and 8 at once, all seven pages).

## Open Questions

- [ ] One reader is added (`inbox`); the ask said "the existing Readings layer with the declared reader". Recommended: keep it, because the inbox has no declared reader and its reads are the same class; `ops.inbox` and the support boards have no other way to be kept without a per-page cache.
- [ ] `ops.inbox`'s time could not be split further here (the run log cannot be opened in the sandbox). Recommended: after rollout, the person answering takes `/inbox` on the engine's machine; if it is still slow with the read kept, the refresh itself is slow and `ops.inbox` is the next thing to look at, with those numbers.
- [ ] `ops.snapshot` makes its describes and builds serially and runs git inside the coroutine. Recommended: leave it, because the read is now off the request path; change it only if the refresh itself proves slower than `fresh`.
- [x] Looks: `look:design` only, as committed (the person's decision).
- [ ] (build) Two more reads sit on the request path outside the layer, found by timing the branch: `/engine` calls `ops.feed_views` through `on_engine` on every request (a Temporal call on the Desk's one loop: 0.01 s once, up to 1.2 s with 8 at once here, while no snapshot read is made), and `/flows` calls `ops.flows_view` on every request (0.17 s of git, 8 subprocess calls). Neither is in this design's files or readers, so neither is built here. Recommended: a follow-up task puts both behind declared readers in the same way (same cause, same layer); `/flows` and `/engine` with 8 at once stay as on main until then.
- [ ] (build) Step 7 says "put both tables in the PR": the PR is opened by a later step from the run's record, so the build puts both tables first in `build.md` and in `timing-tables.md` beside it, for the PR's body. Recommended: the step that opens the PR puts `timing-tables.md` at the top of the body, as the person asked.
