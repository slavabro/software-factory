# #527: Left by the review of The Desk's Overview and Inbox are still slow, and every page stalls during a rollout (#512)

**Design:** awaiting review

## Description

The review of #512 left fourteen minor findings in the Desk's readings layer, the Overview, the Inbox and their tests: a
failed first read of the run log still reads "Nothing is broken", the remove-repo page prints an empty "()" while the engine
is being read, a down engine is asked about every 60 s instead of 15 s, one failing read hides the reason of two others,
the "being read" value is forgotten by the top bar rather than by the readings layer, and so on. Each is a place where a page
says something it does not know, or one fact has two owners. This change closes all of them (one is already fixed in the
tree, see the table in Technical Design) so the Overview and Inbox never state a zero or a "nothing" they have not read.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `engine/engine/readings.py` | Modify | `Unanswered` (a read with no answer yet, nothing kept); `Kept` fetches may return `T \| Stamped[T]`; `every` uses `retry` for a reading with an error; three readers replace `overview.record` |
| 2 | `engine/engine/health.py` | Modify | The being-read state is key `reading`, drawn with the `queued` look (`look()`) |
| 3 | `engine/engine/desk/overview.py` | Modify | `still_reading`, `waits_sentence`, `broken_unread` (replaces `broken_reading`), per-part reads of the run log, machine registry and deploy plan |
| 4 | `engine/engine/desk/pages.py` | Modify | Remove-repo page says "being read" while the engine is; the top bar draws the health key through `engine_health.look` |
| 5 | `engine/engine/desk/server.py` | Modify | `live` keeps the read on a down engine and drops its `cast`; `framed` uses `Unanswered`; `inbox_reading` is the one inbox read; three overview reads replace `_record_read` |
| 6 | `engine/engine/desk/inbox_pages.py` | Modify | The answered fold is a live region |
| 7 | `engine/tests/test_readings.py` | Modify | `every`, `Unanswered`, `Stamped` through `Kept.get`; the quick/slow `first` split |
| 8 | `engine/tests/test_desk.py` | Modify | Failing record parts, remove-repo while reading, down-engine cadence, Inbox live region, the renamed and the background down-engine tests |
| 9 | `engine/tests/test_health.py` | Modify | The being-read state's key and look |
| 10 | `engine/tests/test_overview.py` | Modify | A failed first read of the run log is never "nothing broken"; one sentence helper for the queue |

## Scope

```toml
files = [
  "engine/engine/readings.py",
  "engine/engine/health.py",
  "engine/engine/desk/overview.py",
  "engine/engine/desk/pages.py",
  "engine/engine/desk/server.py",
  "engine/engine/desk/inbox_pages.py",
  "engine/tests/test_readings.py",
  "engine/tests/test_desk.py",
  "engine/tests/test_health.py",
  "engine/tests/test_overview.py",
]
```

## Technical Design

No rules file, skill or flow changes. All state is in-memory readings: no stored data, no migration, no new action (the
Desk only reads; engineering rule: a face changes nothing here).

### The fourteen findings, one decision each

| # | Finding | Decision |
|---|---------|----------|
| 1 | Failed first read of `overview.record` says "Nothing is broken" | `broken_unread` covers a first read that is under way *or* failed; the finding and the vitals say "being read" or "couldn't be fully read" with why |
| 2 | Remove-repo page prints "()" while reading | `confirm_remove_repo` branches on `live.reading` |
| 3 | Down engine carries no `read`, so pages ask every 60 s | `live` attaches `read=got` to every `Live`; `every` uses `retry` for a reading with an error |
| 4 | One failing part of the record fails all three | `overview.record` is split into three readers (run log, machine registry, deploy plan); each carries its own reason in its `Reading.error` (the existing `unread`/`as_of` say it) |
| 5 | Top bar checks for "being read" and forgets it in the frame | A fetch raises `Unanswered`: nothing is stored, what was kept stays; `framed` loses its `forget` |
| 6 | `live()` needs a `cast` | `Kept` fetch type widened to `T \| Stamped[T]`; `live` holds a `Kept[pages.Live]` |
| 7 | Being-read health drawn with `unknown` | key `reading`, drawn with `queued` through `health.look` (one owner of the mapping) |
| 8 | Inbox "Reading…" stays until reload | The answered fold is `live_region("answered", readings.every(got), …)` |
| 9 | No test fails the record read | Tests patch `ops.fleet` / `ops.deploy_plan` / `runlog.started_since` to raise, one at a time |
| 10 | `go.wait()` without `addCleanup(go.set)` | **Already fixed** in the tree (`test_heavy_readers_share_their_slots` has it); no change, verified by reading |
| 11 | Quick half depends on `first=0.2` | The quick half uses its own `Kept` with `first=5.0`; the slow half keeps `first=0.2` |
| 12 | `finding` repeats the queue-unread condition | `still_reading` is the one owner of "under way, not failed"; `waits_sentence` picks the queue's sentence from it |
| 13 | Two down-engine tests prove less than they say | Rename the inline one; add one in background mode with a bound on each look |
| 14 | `overview_reads` reads `inbox` directly, not through `inboxed()` | `inbox_reading` returns the `Reading`; `inboxed` and `overview_reads` both build from it |


### Flow

```
page look ──► Kept.get/ask ──► value + error + read_at ──► page says: value | being read | couldn't be read, why
                  ▲
   fetch raises Unanswered ─► nothing stored (frame.health)
   fetch returns Stamped   ─► keeps its own time and error (engine.state)
```

### Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Three readers for the record | Split `overview.record` | The readings layer already carries a reason per reader; a catch-per-part inside one fetch would invent a second way to carry reasons |
| `Unanswered` | An exception a fetch raises | `Kept._read` already turns a fetch's outcome into a stored reading; a sentinel return would force every fetch's type to change |
| Health key | New key `reading`, not a flag on `unknown` | `unknown` already means "couldn't read"; the key is what the probe, tests and top bar branch on |
| `runs_error` | Kept as a `Reads` field, set from the run-log reading's error | `Reads` is built by hand in many tests and means "the last try failed, so the runs are unknown" even when an older value is kept |
| `Readings.get/ask` typing | Unchanged; `live` takes `Kept[pages.Live]` from `readings.of` | A union parameter on a method-level `T` makes mypy infer `T = Stamped[...]`; on the class-level `T` it cannot |
| Mockup | None | Wording and a refresh region only; the two pages are looked at (see Looks) |

### Code Examples

```python
# engine/engine/readings.py  (the Reader list: the "overview.record" entry is replaced by these three)
    Reader("overview.runs", "the run log", fresh=15, stale=120, retry=15, local=True),  # the Overview's run trend
    Reader("overview.fleet", "the machine registry", fresh=15, stale=120, retry=15, local=True),  # its machines
    Reader("overview.plan", "the deploy record", fresh=15, stale=120, retry=15, local=True),  # its deploy plan
```

```python
# engine/engine/readings.py  (after FIRST_READ_SECONDS; replaces `every`)
def every(*reads: "Reading[Any]") -> float:
    """How often a page showing these readings asks again while it is open: as often as its freshest reader, sooner
    while one is being read for the first time and when one's last try failed (its `retry`, `fresh` when 0); the
    engine's own state when it shows none."""
    def wait(r: "Reading[Any]") -> float:
        assert r.reader is not None
        if r.error:
            return r.reader.retry or r.reader.fresh
        return FIRST_READ_SECONDS if r.read_at is None else r.reader.fresh
    return min((wait(r) for r in reads if r.reader), default=READERS["engine.state"].fresh)
```

```python
# engine/engine/readings.py  (new, after `_reason`)
class Unanswered(Exception):
    """Raised by a fetch that has no answer yet (a value that says "being read"): nothing is kept, and what was kept
    stays, so the next look asks again."""
```

```python
# engine/engine/readings.py  (Kept._read replaces the old one; `get`, `ask`, `refresh`, `_refresh` and `reread` take
# `fetch: Callable[[], T | Stamped[T]]` in place of `Callable[[], T]`; nothing else in them changes)
    def _read(self, key: Hashable, fetch: Callable[[], T | Stamped[T]]) -> Reading[T]:
        now = time.time()
        with self._lock:
            have = self._reads.get(key, Reading(reader=self.reader))
        try:
            value = fetch()
            got: Reading[T] = (Reading(value.value, value.read_at, value.error, now, self.reader)
                               if isinstance(value, Stamped) else Reading(value, time.time(), "", now, self.reader))
        except Unanswered:
            return have
        except Exception as e:  # noqa: BLE001 — a read that fails keeps the last good value, with why
            got = Reading(have.value, have.read_at, _reason(e), now, self.reader)
        with self._lock:
            self._reads[key] = got
        return got
```

```python
# engine/engine/health.py  (changed lines: STATUS, Vitals comment, READING, a new look(); vitals() itself is unchanged
# and still returns READING while `live.reading`)
STATUS = {"running": "healthy", "degraded": "degraded", "stopped": "down", "unknown": "unknown",
          "reading": "unknown"}  # the vitals' word → the probe's
LOOKS = {"reading": "queued"}  # a state drawn with another state's look: a first read is "queued", never "unknown"


def look(key: str) -> str:
    """The look (a design-system mark key) a vitals key is drawn with."""
    return LOOKS.get(key, key)


READING = Vitals("reading", "Engine being read", "", {"temporal": "unknown", "build": "unknown", "worker": "unknown"})
```
(`Vitals.key` comment becomes `running | degraded | stopped | reading (its first read is under way)`; the module's
docstring line "unknown, never degraded" stays true: the probe still answers `unknown`.)

```python
# engine/engine/desk/overview.py  (replace `unread`; add `still_reading`, `part_unread`; delete `record_unread`)
def still_reading(reads: list[Reading[Any]]) -> bool:
    """None of a part's reads has come back, and one has not failed: its first read is under way. The one owner of
    "being read" as against "couldn't be read"."""
    return not any(x.read_at is not None for x in reads) and any(not x.error for x in reads)


def unread(reads: list[Reading[Any]]) -> tuple[str, str] | None:
    """The figure and note of a part none of whose reads has come back: being read, or, once every read has been
    tried and failed, that it couldn't be and why. None once one has come back. Never a zero it doesn't know."""
    if any(x.read_at is not None for x in reads):
        return None
    if still_reading(reads):
        return pages.reading_mark(), ""
    return mark("unknown", COULDNT), e(reads[0].error)


def part_unread(read: Reading[Any] | None) -> tuple[str, str] | None:
    """`unread` of one kept read; None when the page was given its value as it is (tests)."""
    return unread([read]) if read is not None else None


def runs_reading(r: Reads) -> bool:
    """The runs' first read is under way (as against failed)."""
    return r.runs_read is not None and still_reading([r.runs_read])


def runs_unknown(r: Reads) -> tuple[str, str] | None:
    """Why the runs aren't known, as a figure and a note: being read, or the run log couldn't be read and why; None
    when they are known (none in the window is known too)."""
    if (got := part_unread(r.runs_read)) is not None:
        return got[0], f"the run log: {got[1] or pages.FIRST_READ}"
    if r.runs_error:
        return mark("unknown", COULDNT), f"the run log: {e(r.runs_error)}"
    return None
```

```python
# engine/engine/desk/overview.py  (Reads: `record` and its comment are replaced by these three; `machines`, `plan`,
# `runs` and `runs_error` stay as values)
    runs_read: Reading[Any] | None = None  # the run log's runs (overview.runs); runs_error is its last failure
    machines_read: Reading[Any] | None = None  # registry.Machine list (overview.fleet)
    plan_read: Reading[Any] | None = None  # ops.DeployPlan or None (overview.plan)
```

```python
# engine/engine/desk/overview.py  (replaces `broken_reading`)
class BrokenUnread(NamedTuple):
    reading: bool  # under way (as against failed)
    why: str  # "" while reading; else the first failed read's source and reason, in plain words


def broken_unread(r: Reads) -> BrokenUnread | None:
    """What is broken has not been fully read: the engine's state, the run log or one of `problem_reads` has not come
    back for the first time, so an empty list of problems is not "nothing broken". Under way, or failed and why."""
    firsts = [x for x in (r.runs_read, *problem_reads(r)) if x is not None and x.read_at is None]
    if r.live.reading or any(not x.error for x in firsts):
        return BrokenUnread(True, "")
    if firsts:
        bad = firsts[0]
        return BrokenUnread(False, f"{bad.source}: {bad.error}" if bad.source else bad.error)
    return None
```
(`from typing import Any, NamedTuple` joins the file's typing import.)

```python
# engine/engine/desk/overview.py  (new, before `finding`; `finding` and `vitals` read the queue's sentence from it)
def waits_sentence(r: Reads) -> str:
    """The first sentence of the finding: what waits for the principal; "nothing" only once the queue was read."""
    if r.waiting:
        return f"{plural(len(r.waiting), 'decision')} {'waits' if len(r.waiting) == 1 else 'wait'} for you."
    if waits_unknown(r) is None:
        return "Nothing waits for you."
    return ("What waits for you is being read." if r.inbox is not None and still_reading([r.inbox])
            else "What waits for you couldn’t be read.")


def finding(r: Reads, settings: EngineSettings, broken: list[Problem]) -> str:
    """The first sentence: what waits for the principal, what is broken, the runs, the spend, the switch."""
    said = [waits_sentence(r)]
    failing = [p for p in broken if p.key != "paused"]
    paused = len(broken) - len(failing)
    if failing:
        said.append(f"{plural(len(failing), 'thing')} {'is' if len(failing) == 1 else 'are'} broken (below).")
    elif (unread_ := broken_unread(r)) is not None:
        said.append("What is broken is being read." if unread_.reading
                    else f"What is broken couldn’t be fully read ({unread_.why}).")
    else:
        said.append("Nothing is broken.")
    if paused:
        said.append(f"{plural(paused, 'schedule')} {'is' if paused == 1 else 'are'} paused.")
    queue = ci_queue(r)
    if queue.waiting:
        said.append(f"CI: {plural(queue.waiting, 'job')} {'waits' if queue.waiting == 1 else 'wait'} for a runner, "
                    f"the longest {age(queue.longest)}.")
    if runs_reading(r):
        said.append("The runs are being read.")
    elif runs_unknown(r):
        said.append("The run log couldn’t be read, so the runs are unknown.")
    elif r.day:
        tail = "".join(f", {x}" for x in pages.tally_words(pages.run_tally(r.day)))
        said.append(f"{plural(len(r.day), 'run')} in the last 24 h{tail}.")
    else:
        said.append("No run in the last 24 h.")
    costs = r.costs.value if r.costs else None
    if costs is not None:
        usual = spend_usual(costs)
        said.append(f"{usd(costs.today)} spent today" + (f"; a usual day is {usd(usual)}." if usual is not None
                                                          else "."))
    said.append("Unattended runs are on." if settings.unattended else "Unattended runs are off.")
    return " ".join(said)
```

```python
# engine/engine/desk/overview.py  (in `vitals`, the `needs` choice replaces the two lines that used `broken_reading`;
# the rest of `vitals` is unchanged)
    failing = [p for p in broken if p.key != "paused"]
    if not broken and (unread_ := broken_unread(r)) is not None:  # never "0, nothing broken" before it is read
        needs = ((pages.reading_mark(), f"what is broken: {pages.FIRST_READ}") if unread_.reading
                 else (mark("unknown", COULDNT), f"what is broken: {e(unread_.why)}"))
    else:
        needs = (str(len(broken)), e(ui_fmt.clip(", ".join(p.word.lower() for p in failing or broken), 40))
                 if broken else "nothing broken")
```

Elsewhere in `overview.py`, each `record_unread(r)` becomes the part's own: the deploy plan's two sites
(`coming_html`, `quick_actions`) use `part_unread(r.plan_read)`, `machines_window` uses `part_unread(r.machines_read)`;
`page` replaces `r.record` in `slow` with `r.runs_read, r.machines_read, r.plan_read`.

```python
# engine/engine/desk/server.py  (replaces `live`; imports: `from engine.readings import Kept, Reading, Stamped, Unanswered`
# and `typing.cast` is dropped if nothing else uses it)
    def live(self, settings: EngineSettings) -> pages.Live:
        """What the engine is now, kept behind the pages (`engine.state`): a look takes the last answer at once and a
        refresh runs behind it. A down engine is kept too, with why, and asked again after the reader's retry: a look
        never waits for a connect that is known to fail. One not read yet (its first read is past the reader's
        `first`) is being read: neither up nor down, and its reading makes the page ask again soon (readings.every).
        Every answer carries the reading it came from: its age, and its retry when it failed."""
        kept: Kept[pages.Live] = self.readings.of("engine.state")
        got = kept.get(settings.repos, partial(self._live_read, settings))
        if got.value is None and not got.error:
            return pages.Live(None, reading=True, read=got)
        return replace(got.value or pages.Live(None, got.error), read=got)  # the pages say how old it is (pages.as_of)
```

```python
# engine/engine/desk/server.py  (replaces `_record_read`; three small reads, each its own reader's)
    def _runs_read(self) -> list[Any]:
        return runlog.started_since(overview.since_trend())
```

```python
# engine/engine/desk/server.py  (in `warm`: the `overview.record` line is replaced by these three)
        self.readings.of("overview.runs").refresh(settings.repos, self._runs_read)
        self.readings.of("overview.fleet").refresh(settings.repos, partial(ops.fleet, settings))
        self.readings.of("overview.plan").refresh(settings.repos, partial(ops.deploy_plan, settings))
```

```python
# engine/engine/desk/server.py  (replaces `overview_reads`)
    def overview_reads(self, settings: EngineSettings) -> overview.Reads:
        """Everything the Overview shows, each slow read kept behind the page (readings)."""
        live = self.live(settings)
        github = self.github.repos(self.repo_roots(live))  # not the pins: the Overview doesn't show them
        projects = [r.project for r in live.snap.repos if r.project] if live.snap else []
        runs = self.readings.ask("overview.runs", settings.repos, self._runs_read)
        machines = self.readings.ask("overview.fleet", settings.repos, partial(ops.fleet, settings))
        plan = self.readings.ask("overview.plan", settings.repos, partial(ops.deploy_plan, settings))
        answered = self.answered(settings, 1)
        inbox = self.inbox_reading(settings)
        return overview.Reads(  # the queue not read yet is `inbox`'s to say (overview.waits_unknown), never none
            live=live, github=github, waiting=list(inbox.value[0]) if inbox.value is not None else [], inbox=inbox,
            runs_read=runs, machines_read=machines, plan_read=plan, answered=answered,
            answered_today=overview.answered_today(answered.value or [], settings),
            runs=runs.value or [], runs_error=runs.error,
            running={name: self.readings.ask("flow.runs", name, partial(ops.open_flow_runs, settings, name))
                     for name in projects},  # each project's open runs, named, as the production console reads them
            steps={name: self.readings.ask("flow.steps", name, partial(ops.flow_step_names, settings, name))
                   for name in projects},  # each flow's step names, read behind the page
            ci={name: self.readings.ask("ci.snapshot", name, partial(ops.ci_snapshot, settings, name))
                for name in projects},  # the engine's projects (ops.ci_projects, without reading each repo again)
            costs=self.readings.ask("costs", "costs", lambda: ops.costs_view(settings)),
            production=self.readings.ask("production", "all", partial(self.production_read, settings)),
            backlog={name: self.readings.ask("backlog.counts", name, partial(counted, settings, name))
                     for name in projects},
            machines=machines.value or [], plan=plan.value, now=time.time())
```

```python
# engine/engine/desk/server.py  (replaces `inboxed`; `inbox_reading` is new and is the one read of the queue)
    def inbox_reading(self, settings: EngineSettings,
                      want: Callable[[dict[str, Any]], bool] | None = None) -> Reading[Any]:
        """The kept read of what waits for a person and every project's support (`inbox`), as `Reading`: the value is
        (items, boards), the error says why the latest read failed. `want`: the one item a page opened; missing from
        what is kept (asked since the last read), it is read again."""
        kept, fetch = self.readings.of("inbox"), partial(self._inbox_read, settings)
        read = kept.get(settings.repos, fetch)
        if want is not None and read.value is not None and not any(want(i) for i in read.value[0]):
            read = kept.reread(settings.repos, fetch)
        return read

    def inboxed(self, settings: EngineSettings, want: Callable[[dict[str, Any]], bool] | None = None,
                boards: bool = True) -> tuple[list[dict[str, Any]], list[support_service.Board], str]:
        """What waits for a person and every project's support, kept behind the pages (`inbox_reading`): read-only for
        the callers, who share it; with why the latest read failed ("" when it didn't). Never read: nothing is kept as
        waiting, and with `boards` each project's support is read on its own (a board that can't be read says so)."""
        read = self.inbox_reading(settings, want)
        if read.value is None:
            return [], self.support(settings, []) if boards else [], read.error or "not read"
        return read.value[0], read.value[1], read.error
```

```python
# engine/engine/desk/server.py  (replaces `framed`'s top-bar lines and adds `_frame_health`)
    def _frame_health(self, settings: EngineSettings) -> tuple[str, str]:
        """The engine's health as the top bar shows it: (key, word). While its first read is under way there is no
        answer to keep: the reading says so (`Unanswered`) and the next look asks again."""
        key, word, _ = pages.health(self.live(settings))
        if key == engine_health.READING.key:
            raise Unanswered
        return key, word

    def framed(self, settings: EngineSettings) -> pages.DeskSettings:
        """The settings with what every page's sidebar and top bar show. A change expires the reading (it is local), so
        an answered decision leaves the count at once. A read that fails keeps the projects last read, so they can still
        be opened, and says the count is not read instead of showing the old one."""
        read = self.readings.get("frame", settings.repos, partial(ops.frame_state, settings))
        # never waits: a page that reads the engine itself passes `live`, the others show what was last read
        health = self.readings.ask("frame.health", "engine", partial(self._frame_health, settings))
        reading = (engine_health.READING.key, engine_health.READING.word)  # neither up nor down: never "degraded"
        shell = read.value or ops.FrameState(read=False)
        if read.error:
            shell = replace(shell, waiting=(), read=False)
        return pages.framed(settings, replace(shell, health=health.value or reading))
```

```python
# engine/engine/desk/pages.py  (replaces `confirm_remove_repo`'s opening branch; the rest of the function is unchanged)
def confirm_remove_repo(settings: EngineSettings, live: Live, entry: str, form: str) -> str:
    snap = live.snap
    if snap is None:
        said = ("The engine’s state is still being read, so the schedules this would delete and the runs still open "
                "can't be listed yet. Try again in a moment." if live.reading else
                f"The engine's state could not be read ({e(live.error)}), so the schedules this would delete and the "
                "runs still open can't be listed. Try again when it answers.")
        body = alert("queued" if live.reading else "unknown", "Reading…" if live.reading else "Unknown", said)
        return layout(f"Remove {entry}?", place_of("/projects")[0], settings, live,
                      body + f'<p>{link("/projects", "Back")}</p>')
    repo = next((r for r in snap.repos if r.entry == entry), None)
    project = repo.project if repo else ""
    name = repo.label if repo else Path(entry).name
    gone = [f.schedule for f in repo.flows] if repo else []
    open_ = [r for r in runlog.open_runs() if project and r.project == project]
    scheds = ui_detail.plain_list([f"<code>{e(s.schedule_id)}</code>" for s in gone] or ["none"])
    runs = ui_detail.plain_list([f"{e(r.process)} · {e(r.subject or r.id)}" for r in open_] or ["none"])
    body = (f"<p>Remove <code>{e(entry)}</code> from the engine's repos. Its checkout and its history stay as they "
            f"are.</p><h3>Schedules that will be deleted</h3>{scheds}"
            f'<h3>Runs still open</h3><p class="note">They finish; nothing new starts.</p>{runs}')
    return confirm_page(settings, f"Remove {name}?", body, "remove-repo", {"entry": entry, "project": project},
                        "Remove the repo", form, "/projects")
```

```python
# engine/engine/desk/pages.py  (in the top bar's builder, the health line draws the key through its look)
    key, word, why = health(live) if live is not None else (*shell.health, "")
    if key:
        status += f'<a href="/engine"{FINE if key == "running" else ""}>{mark(engine_health.look(key), word)}</a>'
```

```python
# engine/engine/desk/inbox_pages.py  (replaces `answered_part`; imports `live_region` from .pages and `every` from
# engine.readings, beside the existing `Reading` import)
def answered_part(got: Reading[list[dict[str, Any]]], settings: EngineSettings) -> str:
    """What was answered lately, folded; before its first read comes back, being read or why it couldn't be. A live
    region: the page asks again while it is being read, so "Reading…" never stays until a reload."""
    if got.value is not None:
        fold = details("Answered lately", answered_html(got.value, settings), str(len(got.value)))
    else:
        said = unread_html(got.error) if got.error else being_read("the action log")
        fold = details("Answered lately", f"<p>{said}</p>", "—")
    return live_region("answered", every(got), fold)
```

Tests-side contracts (names in Testing Approach): `go.wait()`-style blocking reads in tests end with `addCleanup(go.set)`.

## Principles

- principles.reuse: Uses `Kept`/`Reading`/`Stamped`, `unread`, `as_of`, `live_region`, `readings.every` and the `queued` mark; the only new mechanisms are `Unanswered` (a fetch's way to say "no answer yet", which no existing return value can say without changing every fetch's type) and two small helpers.
- principles.a-flow: No process or state change: the Desk only reads; no action, no flow.
- principles.generic: Names no project; every reading, page and flow behaves the same for any project.
- principles.root-cause: Each finding names its class: one owner of "under way vs failed" (`still_reading`), one reading per part so reasons are carried by construction, and one owner of the queue's read (`inbox_reading`) and of the health look (`health.look`).
- principles.simple: Three readers instead of a bespoke error-carrying tuple; `Unanswered` is the one new type; no mockup, no new page, no new setting.
- principles.prior-art: Same shape as stale-while-revalidate caches (SWR, HTTP `stale-if-error`): keep the last good value with the error, retry on its own window; `Unanswered` is a cache loader that declines to cache, as a loader returning "no value" does in Caffeine/Guava.
- principles.scales: A fourth part of the Overview's record is a `Reader` entry and one `ask`; nothing is per project or per count.
- principles.a-setting: The cadences are the readers' `fresh`/`retry` in `READERS`, already the one place they are declared; no new constant but the existing `FIRST_READ_SECONDS`.
- principles.one-owner: `still_reading`, `inbox_reading`, `health.look`, `READERS` each own one fact; the duplicate conditions in `finding`, `overview_reads` and `framed` are deleted.
- principles.one-pattern: Uses `live_region`, the `queued` look and `alert`; no page-local style, and the being-read look is fixed once in `health.look`.
- principles.decision-first: The Overview's first sentence says what waits and what is broken, now with "being read" or "couldn't be fully read, and why" instead of a false "nothing".

## Constraints & Verification

- Delete `broken_reading`, `record_unread`, `_record_read`, the `overview.record` reader, `Reads.record` and the `cast` in `live`; leave no alias.
- Names: `Unanswered`, `still_reading`, `part_unread`, `waits_sentence`, `broken_unread`, `BrokenUnread`, `inbox_reading`, `_frame_health`, `_runs_read`, `health.look`; readers `overview.runs`, `overview.fleet`, `overview.plan`.
- `Unanswered` is caught only in `Kept._read`; it is never stored, never sets `tried_at`, never an error.
- A failing part never hides another: a run-log failure leaves the machines and the plan shown; each part's note names its own source.
- A `Reading` with an error is asked again after `retry` (`fresh` when 0), never `fresh`.
- Do not add `Readings.get/ask` union typing; `live` types its `Kept` instead.
- Tests that block a read end with `self.addCleanup(go.set)`; no `time.sleep` to wait for a result where `settled`/`until` exist.
- Do not touch `plugins/factory/sfactory/ui/**`: no design-system part changes.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | `test_every_asks_a_failed_reading_again_at_its_retry` | `engine/tests/test_readings.py` | unit | `every` of a reading with an error and `retry=15` is 15, with `retry=0` it is `fresh`; of one never read without error it is `FIRST_READ_SECONDS`; of a good one `fresh` |
| 2 | `test_an_unanswered_read_keeps_nothing_and_leaves_what_was_kept` | `engine/tests/test_readings.py` | unit | A fetch raising `Unanswered`: no value, no error, `tried_at` unchanged; a prior good value survives |
| 3 | `test_a_fetch_may_return_a_stamped_value` | `engine/tests/test_readings.py` | unit | `Kept.get` with a fetch returning `Stamped` keeps its value, time and error |
| 4 | `test_an_expired_key_shows_the_new_value_when_the_read_is_quick_the_old_when_slow` | `engine/tests/test_readings.py` | unit | Split: the quick half uses `first=5.0`, the slow half `first=0.2`, each its own `Kept` |
| 5 | `test_a_down_engine_is_asked_again_at_its_retry` | `engine/tests/test_desk.py` | integration | A down `Live`: `live().read` is set and the Overview's `data-every` is 15, not 60 |
| 6 | `test_a_first_read_of_the_run_log_that_fails_is_never_nothing_broken` | `engine/tests/test_desk.py` | integration | `runlog.started_since` raises: "What is broken couldn’t be fully read", the reason shows, "Nothing is broken." and "nothing broken" do not |
| 7 | `test_a_failing_part_of_the_record_says_why_and_the_others_still_show` | `engine/tests/test_desk.py` | integration | Patch `ops.fleet` to raise, then `ops.deploy_plan`: that part's note names its reason; "Up to date" does not show for the plan; the other parts read |
| 8 | `test_remove_repo_while_the_engine_is_being_read_says_so` | `engine/tests/test_desk.py` | integration | A slow first engine read: the page says the state is still being read and does not contain "()" |
| 9 | `test_the_inbox_answers_fold_is_a_live_region_that_ends_on_its_value` | `engine/tests/test_desk.py` | integration | While `ops.answered` blocks, the Inbox holds `id="live-answered"` with `data-every="5"`; once read the same region holds the value |
| 10 | `test_a_real_answer_kept_for_the_top_bar_is_not_dropped_by_a_reading` | `engine/tests/test_desk.py` | integration | A kept `frame.health` answer survives an engine that goes back to "being read" (`Unanswered`) |
| 11 | `test_a_down_engine_costs_one_read_across_pages` (renamed) and `test_pages_answer_within_a_bound_while_the_engine_is_down` | `engine/tests/test_desk.py` | integration | The first is the old test, renamed; the second runs `background()` with a down engine and bounds each look (< 1 s) |
| 12 | `test_the_being_read_engine_is_drawn_queued` | `engine/tests/test_health.py` | unit | `READING.key == "reading"`, `look("reading") == "queued"`, the probe document says `unknown`, and the top bar holds the queued look, not the unknown one |
| 13 | `test_the_queue_sentence_comes_from_one_helper` | `engine/tests/test_overview.py` | unit | `waits_sentence` for: waiting, never read, being read, failed, read and empty; `finding` and `vitals` agree with it |

Reuse the `Desk` test fixtures in `test_desk.py` (`self.engine`, `self.look`, `self.background`, `self.slow_engine`,
`self.settled`) and `reads(...)` in `test_overview.py`. `test_the_overview_never_says_nothing_is_broken_before_its_first_reads`
and `test_the_overview_and_inbox_say_what_is_still_being_read` replace `"overview.record"` with `"overview.runs"`,
`"overview.fleet"`, `"overview.plan"` in their `settled` calls. Finding 10 needs no test.

## Looks

```toml
[[look]]
id = "overview"
page = "/"

[[look]]
id = "inbox"
page = "/inbox"
```

## Implementation Checklist

1. Modify `engine/engine/readings.py`: add `Unanswered`, widen `Kept` fetch types and `_read`, replace `every`, replace the `overview.record` reader with `overview.runs`, `overview.fleet` and `overview.plan`.
2. Modify `engine/engine/health.py`: key `reading`, `STATUS`, `LOOKS` and `look()`.
3. Modify `engine/engine/desk/overview.py`: add `still_reading`, `part_unread`, `BrokenUnread`, `broken_unread`, `waits_sentence`; replace `unread`, `runs_reading`, `runs_unknown`, `finding` and the `needs` choice in `vitals`; swap `Reads.record` for the three reads and every `record_unread` caller; delete `broken_reading` and `record_unread`.
4. Modify `engine/engine/desk/pages.py`: `confirm_remove_repo` branch and the top bar's `engine_health.look`.
5. Modify `engine/engine/desk/server.py`: `live`, `_runs_read`, `warm`, `overview_reads`, `inbox_reading` and `inboxed`, `_frame_health` and `framed`; delete `_record_read` and the `cast` import if unused.
6. Modify `engine/engine/desk/inbox_pages.py`: `answered_part` as a live region.
7. Modify `engine/tests/test_readings.py`: tests 1 to 4.
8. Modify `engine/tests/test_health.py`: test 12 and the changed key in the existing being-read test.
9. Modify `engine/tests/test_overview.py`: test 13 and the failed-first-read case of test 6's unit side.
10. Modify `engine/tests/test_desk.py`: tests 5 to 11, the renamed test, and the `settled` kinds.
11. Run the tests named in Testing Approach (`python3 -m unittest` for the modules above from `engine/` in its virtualenv) and `cd engine && python -m mypy engine`, and fix what they report.

## Acceptance Criteria

- [ ] `overview.broken_reading` and `overview.record_unread` no longer exist; a failed first read of the run log yields "What is broken couldn’t be fully read" and the reason, never "Nothing is broken." (test 6).
- [ ] `confirm_remove_repo` with `live.reading` says the state is still being read and prints no "()" (test 8).
- [ ] A down `Live` from `Desk.live` carries `read`, and `readings.every` of a reading with an error is its `retry` (tests 1, 5).
- [ ] `READERS` has `overview.runs`, `overview.fleet`, `overview.plan` and no `overview.record`; each part's failure is shown on its own, the others still read (test 7).
- [ ] `Desk.framed` has no `forget` and `Kept._read` handles `Unanswered`; a kept real answer is not dropped (tests 2, 10).
- [ ] `Desk.live` has no `cast`, and `python -m mypy engine` passes.
- [ ] `health.READING.key == "reading"` and the top bar draws it with the `queued` look (test 12).
- [ ] The Inbox's answered fold is inside `live_region("answered", …)` and its page asks again at 5 s while being read (test 9).
- [ ] `finding` and `vitals` choose the queue's sentence through `waits_sentence` and `still_reading` only (test 13).
- [ ] `Desk.overview_reads` reads the queue through `inbox_reading`, the same call `inboxed` uses.
- [ ] The two test findings are met: the quick half of the expiry test has `first=5.0`; the heavy-slot test keeps `addCleanup(go.set)`; the down-engine tests are renamed and a background one is bounded (test 11).
- [ ] The Overview and the Inbox have no sideways scroll at phone width and read in both themes (look:overview, look:inbox).

## Open Questions

- [x] Is "Fix the class" met by splitting the record into three readers rather than catching per part? Decided yes: the readings layer already carries a reason per reader.
- [ ] Finding 10 (`addCleanup(go.set)` in `test_heavy_readers_share_their_slots`) is already in the tree. Recommended: leave it, and say so in the pull request, because a change would be empty.
- [ ] After a later failed refresh, a kept run list stays shown with its age (as every other reading) beside `runs_error`'s "unknown" figure. Recommended: keep the present behaviour (`runs_error` makes the runs unknown), because it is what the page said before.
