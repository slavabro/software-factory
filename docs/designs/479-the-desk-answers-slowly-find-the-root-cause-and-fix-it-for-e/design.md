# #479: The Desk answers slowly: find the root cause and fix it for every page

**Design:** awaiting review

## Description

Every Desk page that shows the engine (Overview, Projects, Engine, Flows' pages, Backlog and CI headers, `/api/health`) calls `Desk.live()`, which runs a whole engine snapshot on each request: a Temporal health check, a schedule list plus one `describe` per schedule, one git read per repo, per-build visibility counts and a task-queue poll, one after another on the page's own thread. Its reader `engine.state` is declared in `engine/readings.py` and used by nothing, so it is the one live read the Desk's reading layer never keeps. The fix puts `live()` behind that reader like every other slow read, so a page takes the last answer at once and a refresh runs behind it.

## Evidence

Measured here, from the server's side, on this machine's real config (two repos, one installed build); each is one call of the function the request makes:

| Read on the request path | Time | Kept behind the pages? |
|---|---|---|
| `ops.frame_state` (sidebar, every page) | 0.05 s | yes (`frame`) |
| `ops.inbox` | 0.05 s | no, local file read |
| `ops.deploy_plan`, `ops.fleet`, `ops.answered` | under 0.01 s | no, local |
| `ops._repo_view` for one repo (inside every snapshot) | 0.11 s and 0.14 s, serial | **no: part of `live()`** |
| Temporal: `check_health`, `list_schedules`, N x `describe`, per build 2 x `count_workflows` + 1 `describe_worker_deployment_version`, `describe_task_queue` | not measurable from the sandbox (no Temporal reachable); at least 5 + N round trips, serial | **no: `live()`** |

Not measured here, so the build step measures it before the change and again after (same script, in the PR): each page's wall time over the Desk's HTTP port (`/`, `/projects`, `/engine`, `/flows`, `/costs`, `/inbox`, one project's backlog and CI) from the server (a timing log line per request is already possible in `Handler.log_request`), and in the browser (Navigation Timing: `responseEnd - requestStart`) on the look server. The expectation to confirm: pages that call `live()` cost the snapshot (0.25 s of git alone plus the round trips) every load and every auto-refresh (`ui.live` regions re-ask every `fresh` seconds), pages that do not (`/costs`, `/inbox`) answer in milliseconds.

**Cause** (code path): `engine/engine/desk/server.py` `Desk.live` -> `_on_loop(_read)` -> `ops.snapshot` (`engine/engine/ops.py`: `schedule_views`, `_repo_view` per repo, `builds`) + `ops.pollers`. Called at `server.py` lines 427 (Overview), 564 (frame health, in the background), 587 (`/projects`), 602, 680, 751 (`/engine`), 815, 854, 893, 1205 (`/api/health`). `READERS["engine.state"]` (`readings.py`) names the intended owner and has no caller. Every other slow read (CI, costs, flow runs, production, backlog counts) already goes through `Readings`; this one was missed, so one overview load makes `live()` run and, when the sidebar's health reading is old, a second one behind it.

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `engine/engine/desk/server.py` | Modify | `live()` reads through `engine.state`; `warm()` primes it |
| 2 | `engine/tests/test_desk.py` | Modify | A call-count test: many requests, one snapshot read; a failure is not kept |
| 3 | `engine/tests/test_readings.py` | Modify | Conformance: every declared reader has a caller in the engine's source |

## Scope

```toml
files = [
  "engine/engine/desk/server.py",
  "engine/tests/test_desk.py",
  "engine/tests/test_readings.py",
]
```

## Technical Design

`Desk.live(settings)` becomes `Readings.get("engine.state", settings.repos, ...)`: the first look waits for one read, every later look gets the kept value at once, a value older than `fresh` (60 s) starts one refresh behind the page. The reader is already `local=True`, so `Readings.changed()` (called after every action) expires it and the next look after a change reads again: a person who pauses a schedule sees it. `warm()` primes it at start, as it does the other reads. `frame.health` keeps asking `live()`; it now shares the same kept read instead of starting its own snapshot.

A failed read (`snap is None`: server down, timeout, snapshot error) is returned as it is, so the page says why, but is **not kept**: the key is forgotten, so the next look reads again and a recovered engine shows as recovered at once. That is how a down engine behaves today (it is read per request); only a healthy engine is now served from the keep.

| Decision | Choice | Rationale |
|---|---|---|
| Where the fix lives | `Desk.live`, the one function every page reads the engine through | One owner; no page changes (principles.root-cause) |
| Mechanism | the existing `Readings` + the declared `engine.state` reader | Already built, tested, expired by `changed()`; no new cache |
| Staleness | `fresh=60`, `stale=300` as declared | A change expires it; schedules and builds move slowly. The reader's numbers are its own setting, unchanged |
| Failed read | returned, forgotten | Never shows an old healthy state over a down engine |
| Class fix | a test that every `READERS` kind has a caller | A declared-but-unused reader is how this was missed |

### Code Examples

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
# engine/engine/desk/server.py: in Desk.warm, after the `production` line
        self.readings.of("engine.state").refresh(settings.repos, partial(self._live_read, settings))
```

## Principles

- principles.reuse: `Readings` and the declared `engine.state` reader, expired by `Readings.changed()`; a TTL cache in front of one page was weighed and refused.
- principles.a-flow: no behaviour change; reads only.
- principles.generic: no project named; holds for any repos list.
- principles.root-cause: measured the request path; the cause is one uncached shared read in `Desk.live`, fixed there for every page, plus a conformance test for its class.
- principles.simple: one function changed and one line in `warm`.
- principles.prior-art: the Desk's own `Readings` (stale-while-revalidate), as HTTP's `stale-while-revalidate`; nothing new.
- principles.scales: one kept read per repos list, not per page or project.
- principles.a-setting: `fresh`/`stale` are the reader's declared numbers, unchanged.
- principles.one-owner: `Readings` owns freshness; `live()` stops owning it by accident.
- principles.one-pattern: no page.
- principles.decision-first: no page; the PR carries before/after numbers first.

## Constraints & Verification

- No page, template or `ops.py` change; no new reader, setting or file.
- `live()` returns a `pages.Live` as today; callers are untouched.
- Failure cases: timeout or down engine returns `Live(None, why)` and is forgotten; a failing refresh behind a good value is replaced by the failed `Live` at the next look, then forgotten.
- Do not add a cache, timeout or special case to any page.
- The PR body carries the before and after timing table from the build step (the same script run twice, pages named in Evidence).

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | Many requests, one snapshot | `engine/tests/test_desk.py` | unit | Patch `Desk._read` with a counting coroutine returning a `Live` with a snapshot (`test_desk.py` helper at line 76); GET `/`, `/projects`, `/engine` three times each: count is 1 |
| 2 | A change reads again | `engine/tests/test_desk.py` | unit | After `desk.readings.changed()` the next look makes a second read |
| 3 | A failed read is not kept | `engine/tests/test_desk.py` | unit | `_read` returns `Live(None, "down")` then a good one: the second look shows the good one |
| 4 | Every declared reader is used | `engine/tests/test_readings.py` | unit | For each `READERS` kind, its name appears quoted in a call in `engine/engine` outside `readings.py` |

Reuse: `Served`, the `test_desk.py` snapshot builder and `Desk(background=False)`.

## Looks

```toml
[[look]]
id = "design"
page = "/design"
```

## Implementation Checklist

1. Modify `engine/engine/desk/server.py`: replace `live` by `_live_read` and the kept `live` above.
2. Modify `engine/engine/desk/server.py`: prime `engine.state` in `warm`.
3. Modify `engine/tests/test_desk.py`: add tests 1 to 3.
4. Modify `engine/tests/test_readings.py`: add test 4.
5. Measure the pages before (checkout of main) and after, and put the table in the PR.
6. Run the tests named in Testing Approach and fix what they report.

## Acceptance Criteria

- [ ] `Desk.live` in `engine/engine/desk/server.py` reads through `readings.of("engine.state")` (test 1: three requests to each of three pages cause one snapshot read).
- [ ] An action's `Readings.changed()` makes the next look read again (test 2).
- [ ] A failed engine read is shown with its reason and not kept (test 3).
- [ ] Every kind in `READERS` has a caller (test 4).
- [ ] The Desk's design page (the one page the look server serves: sample data, no engine) still renders after the change (look:design). The Overview, Projects and Engine pages are not served by it; their rendering from the kept read is proved by test 1 and the before/after table in the PR.
- [ ] The PR shows each page's server and browser time before and after the change.

## Open Questions

- [ ] The Temporal round trips could not be timed from the build sandbox. Recommended: the build step times them on the engine's machine (a Temporal is up there) and puts them in the PR; if after the fix a page that does not call `live()` is still slow, reopen the cause with those numbers rather than guess.
- [ ] `ops.snapshot` makes its describes and build counts serially. Recommended: leave it, because the read is now off the request path; make it concurrent only if the refresh itself proves slower than `fresh`.
