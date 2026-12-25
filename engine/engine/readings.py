"""Readings: every live read the Desk (and, next, the API) shows, the one way (docs/designs/platform.md §5).

A reading is a value plus where it came from, when it was read, and why the last try failed (if it did). Each kind of
reading is declared once in READERS: its source in the reader's words and how long it stays fresh. A page calls it
stale once its refresh has not come back within the liveness bound after that (engine.toml's
`heartbeat_timeout_seconds`): no number of its own. No page decides any of these.

No page waits a set time for a read. A key a person's change expired (`Readings.changed`) is read before the next
page, to the read's end: they see what they did. Any other key with no value, or an old one, is read behind the
page, which shows what is kept (none: being read) and asks again when a read ends (`Readings.settle`, the Desk's
/settled), never on a timer. After that a face gets the last answer at once; one older than `fresh` starts a single
refresh in the background, and the page shows its answer when it ends. A failed read
keeps the last good value with the reason it failed, and is tried again after `fresh`, as any read is, or at once
when a person asks (`Readings.again`, the reading-again action). How fresh is engine.toml's
`[readings."<kind>"] fresh_seconds` when set (`Readings.tune`), else the reader's own.
"""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable, Hashable, Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, replace
from typing import Any, Generic, TypeVar

from engine.factory import atonce, install

T = TypeVar("T")

@dataclass(frozen=True)
class Reader:
    """One kind of reading, declared once."""

    kind: str
    source: str  # where it comes from, as a page says it: "GitHub", "the session transcripts"
    fresh: float  # seconds: read again behind the page after this long
    local: bool = False  # read from the factory's own record: a change makes the next look read it again
    heavy: bool = False  # parses every transcript: shares the machine's `at_once.local` slots with the others
    bound: float = install.Shared.heartbeat_timeout_seconds  # the liveness bound (`Readings.tune` gives engine.toml's)

    @property
    def stale(self) -> float:
        """Past this age a page calls the value stale: its refresh, due at `fresh`, has not come back within the
        liveness bound, so it is failing or slow. No number of its own."""
        return self.fresh + self.bound


# its builds, schedules and what waits for you
ENGINE = Reader("engine.state", "the engine",
                fresh=60,  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
                local=True)
READERS: dict[str, Reader] = {r.kind: r for r in (
    replace(ENGINE, kind="flow.reads", local=False),  # a flow's reads at its trigger, counted: kept as the engine's state
    replace(ENGINE, kind="run.woke", local=False),  # the events that woke a run's waits, from its history: the same
    replace(ENGINE, kind="run.heard", local=False),  # what a run's running step was last heard doing: the same
    Reader("github.ci", "GitHub",  # main's latest CI run, per project
           fresh=600),  # chosen: GitHub sends no change: its calls against a value's age are a person's
    Reader("github.prs", "GitHub",  # the factory's open PRs, per project
           fresh=600),  # chosen: GitHub sends no change: its calls against a value's age are a person's
    Reader("ci.snapshot", "GitHub Actions",  # a project's CI: targets, runs, runners
           fresh=30),  # chosen: GitHub Actions sends no change: its calls against a value's age are a person's
    Reader("flow.usage", "the session transcripts", heavy=True,  # a project's spend, every flow's part
           fresh=120),  # chosen: no event says new spend, and a read parses every transcript: a person's
    Reader("costs", "the session transcripts", heavy=True,  # the costs page
           fresh=120),  # chosen: no event says new spend, and a read parses every transcript: a person's
    Reader("flows.figures", "the session transcripts and the run log", heavy=True,  # every flow's runs and spend
           fresh=120),  # chosen: no event says new spend, and a read parses every transcript: a person's
    Reader("flows.catalogue", "the repos' flows", local=True,  # every flow, at its merge
           fresh=30),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    ENGINE,
    Reader("engine.feeds", "the engine", local=True,  # every running feed and what it last read
           fresh=60),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("deploy.record", "the deploy record", local=True,  # an instance's rollouts
           fresh=120),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("rollout.run", "the engine", local=True,  # an environment's rollout, as it goes
           fresh=15),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("deploy.releases", "GitHub",  # what can ship, with CI's verdict on each
           fresh=60),  # chosen: GitHub sends no change: its calls against a value's age are a person's
    Reader("deploy.paused", "the deploy record", local=True,  # an instance paused, and why
           fresh=60),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("deploy.inventory", "the deploy record",  # the instances that joined
           fresh=60),  # chosen: a joining machine sends no change: its calls against a value's age are a person's
    Reader("instance.health", "its health check",  # an instance's health, from outside
           fresh=30),  # chosen: a health check sends no change: its calls against a value's age are a person's
    Reader("flow.runs", "the run log", local=True,  # a project's open flow runs, named
           fresh=15),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("flow.steps", "the project's flows",  # each flow's step names, by id
           fresh=300),  # chosen: a project's repo sends no change: its calls against a value's age are a person's
    Reader("environment.flows", "the project's flows and the run log", local=True,  # Start… on one
           fresh=30),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("machine.report", "each machine's own report",  # silent past `stale`: said so
           fresh=30),  # chosen: a machine sends no change: its calls against a value's age are a person's
    Reader("backlog.counts", "the tracker", local=True,  # a project's tasks: open, waiting, blocked
           fresh=60),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("production", "each product's record and health check",  # every product, at once
           fresh=30),  # chosen: a health check sends no change: its calls against a value's age are a person's
    Reader("frame", "the repos and the run log", local=True,  # the sidebar and top bar
           fresh=15),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("inbox", "the run log, the repos and the case logs",  # what waits for you, and every project's support
           local=True,
           fresh=15),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("answered", "the action log", local=True,  # decisions answered, by days back
           fresh=15),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("overview.runs", "the run log", local=True,  # the Overview's run trend
           fresh=15),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("fleet", "the machine registry", local=True,  # every machine and its roles
           fresh=15),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("overview.plan", "the deploy record", local=True,  # its deploy plan
           fresh=15),  # chosen: the Desk hears its own writes, not a worker's: how old one may look is a person's
    Reader("frame.health", "the engine",  # its health, on every page: not `local`, since a change would make every
           fresh=30),  # chosen: the engine sends no change: its calls against a value's age are a person's
    # next page wait for the engine to answer
)}


def every(*reads: "Reading[Any]") -> float:
    """How often a page showing these readings asks again while it is open: as often as its freshest reader, sooner
    failed or not; 0 while one is being read for the first time: the page
    asks again when a read ends (`Readings.settle`), not on a timer. The engine's own state when it shows none."""
    def wait(r: "Reading[Any]") -> float:
        assert r.reader is not None
        if r.under_way or r.rereading:
            return 0.0
        return r.reader.fresh
    return min((wait(r) for r in reads if r.reader), default=READERS["engine.state"].fresh)


@dataclass(frozen=True)
class Reading(Generic[T]):
    """One kept read: the last good value and when it was read, why the latest try failed ("" if it didn't), and the
    reader it belongs to (None for a value made without one, as in tests)."""

    value: T | None = None
    read_at: float | None = None
    error: str = ""
    tried_at: float = 0.0
    reader: Reader | None = None
    rereading: bool = False  # what a face was given while a read of it runs behind the page: it asks again at its end

    def age(self, now: float | None = None) -> float | None:
        return None if self.read_at is None else (time.time() if now is None else now) - self.read_at

    def stale(self, now: float | None = None) -> bool:
        """Older than its reader allows: a page says so rather than show it as current."""
        age = self.age(now)
        return age is not None and self.reader is not None and age > self.reader.stale

    @property
    def source(self) -> str:
        return self.reader.source if self.reader else ""

    @property
    def under_way(self) -> bool:
        """Its first read is under way: nothing has come back and no try has failed. The one owner of "being read"
        as against "couldn't be read"."""
        return self.read_at is None and not self.error


@dataclass(frozen=True)
class Stamped(Generic[T]):
    """What a fetch returns when its source keeps its own time: a store fed elsewhere (a feed's projection) knows
    when it was last read from upstream, and why its last try failed; the reading takes those, not "now"."""

    value: T
    read_at: float
    error: str = ""


def _reason(e: Exception) -> str:
    return (str(e) or type(e).__name__)[:300]


class Unanswered(Exception):
    """Raised by a fetch that has no answer yet (a value that says "being read"): nothing is kept, and what was kept
    stays, so the next look asks again."""


class Kept(Generic[T]):
    """Reads of one reader by key, shared by request threads; at most one read of a key runs at a time."""

    def __init__(self, reader: Reader, background: bool = True, heavy: AbstractContextManager[Any] | None = None,
                 ended: Callable[[], None] = lambda: None) -> None:
        self.reader, self.background, self._ended = reader, background, ended
        self.declared, self.fresh = reader, reader.fresh
        self._heavy = heavy if reader.heavy else None  # slots shared by every heavy reader (Readings makes them)
        self._lock = threading.Lock()  # guards the dicts
        self._settled = threading.Condition(self._lock)  # a refresh ended: pages waiting on it look again
        self._reads: dict[Hashable, Reading[T]] = {}
        self._key_locks: dict[Hashable, threading.Lock] = {}
        self._refreshing: set[Hashable] = set()
        self._expired: set[Hashable] = set()  # changed since it was read: the next look reads it again (a local one waits for it)
        self._dirty: set[Hashable] = set()  # changed while its read ran: that read may be from before, so it reads again

    def _key_lock(self, key: Hashable) -> threading.Lock:
        with self._lock:
            return self._key_locks.setdefault(key, threading.Lock())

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

    def _refresh(self, key: Hashable, fetch: Callable[[], T | Stamped[T]]) -> None:
        """Read `key`, and again while a change came in during the read: what a read that began before a change
        returns may be from before it, and must not be kept as the answer to it. Pages waiting on it are told once
        the last read is kept."""
        slot: AbstractContextManager[Any] = self._heavy if self._heavy is not None else nullcontext()
        done = False
        try:
            while not done:
                with slot, self._key_lock(key):
                    self._read(key, fetch)
                with self._settled:
                    done = key not in self._dirty
                    self._dirty.discard(key)
                    if done:
                        self._refreshing.discard(key)
                        self._settled.notify_all()
        finally:
            if not done:
                with self._settled:
                    self._refreshing.discard(key)
                    self._dirty.discard(key)
                    self._settled.notify_all()
            self._ended()  # pages that asked to hear of it (Readings.settle)

    def under_way(self) -> bool:
        """A read of some key is running."""
        with self._lock:
            return bool(self._refreshing)

    def _wait(self, key: Hashable, seconds: float | None) -> None:
        """Wait for the refresh of `key` that is under way: to its end, or at most `seconds` (a test's bound)."""
        with self._settled:
            self._settled.wait_for(lambda: key not in self._refreshing, seconds)

    def get(self, key: Hashable, fetch: Callable[[], T | Stamped[T]], until_read: bool = False) -> Reading[T]:
        """What is kept for `key`. Current or merely old: at once (an old one starts a refresh behind the page). Nothing
        kept: the read is started behind the page, which gets what is kept (none: being read) and asks again when a
        read ends. Changed by a person since (`expire`): the page waits for the read to end, so they see what they
        did. `until_read`: a cold key is waited for too, to its read's end (a part of every page that no live region
        keeps current: the frame). A key whose last try failed is not tried again before `fresh` is over, unless a person asked (`again`)."""
        with self._lock:
            have = self._reads.get(key, Reading(reader=self.reader))
            expired = key in self._expired
            self._expired.discard(key)
        now = time.time()
        if have.read_at is not None and not expired:
            if now - have.tried_at >= self.fresh:
                self.refresh(key, fetch)
                if not self.background:
                    return self.peek(key)
                return replace(have, rereading=True)
            return have
        if not expired and have.error and now - have.tried_at < self.fresh:
            return have
        self.refresh(key, fetch)
        if not self.background:
            return self.peek(key)
        if expired or until_read:  # a person changed it, or nothing keeps it current after: read to its end
            self._wait(key, None)
            return self.peek(key)
        return replace(self.peek(key), rereading=True)

    def ask(self, key: Hashable, fetch: Callable[[], T | Stamped[T]]) -> Reading[T]:
        """What is kept for `key`, at once: an old value starts a refresh (as `get`), and a key with no value starts its
        read behind the page, which shows it as being read, or why the last try failed (a page of many slow reads, like
        the Overview, never waits for the slowest). Only a key expired by a change, whether its last try failed or not,
        is read again first: a person sees what they just did."""
        with self._lock:
            have = self._reads.get(key, Reading(reader=self.reader))
            changed = key in self._expired  # only a key tried before is ever expired
        if have.read_at is not None or changed:
            return self.get(key, fetch)
        if not have.error or time.time() - have.tried_at >= self.fresh:
            self.refresh(key, fetch)
        return self.peek(key)

    def refresh(self, key: Hashable, fetch: Callable[[], T | Stamped[T]]) -> None:
        """Read `key` again behind the pages (inline when `background` is off, as in tests); one at a time."""
        with self._lock:
            if key in self._refreshing:
                return
            self._refreshing.add(key)
        if self.background:
            threading.Thread(target=self._refresh, args=(key, fetch), name="desk-refresh", daemon=True).start()
        else:
            self._refresh(key, fetch)

    def reread(self, key: Hashable, fetch: Callable[[], T | Stamped[T]]) -> Reading[T]:
        """Read `key` now and keep it, waiting for it (after a change: the next page shows what it did)."""
        with self._key_lock(key):
            return self._read(key, fetch)

    def peek(self, key: Hashable) -> Reading[T]:
        with self._lock:
            return self._reads.get(key, Reading(reader=self.reader))

    def keys(self) -> list[Hashable]:
        with self._lock:
            return list(self._reads)

    def expire(self, wait: bool = True, of: Callable[[Hashable], bool] = lambda key: True) -> None:
        """Changed (the keys `of` picks; every key by default): `wait`, the next look reads again and waits `first`
        for it (a person sees what they did); not, the reads count as old, and the next look refreshes them behind the
        page. A read under way reads again once it ends, either way."""
        with self._lock:
            self._dirty.update(k for k in self._refreshing if of(k))
            if wait:
                self._expired.update(k for k in self._reads if of(k))
            else:
                self._reads = {k: replace(r, tried_at=0.0) if of(k) else r for k, r in self._reads.items()}

    def again(self) -> int:
        """A person asked to try again: each key whose last try failed is read before it is next shown. How many."""
        with self._lock:
            failed = {k for k, r in self._reads.items() if r.error}
            self._expired.update(failed)
            return len(failed)

    def tune(self, fresh: float, bound: float) -> None:
        """Read again behind the pages after `fresh` seconds (the engine's setting for this reader, or its own), and
        called stale `bound` seconds after that (the liveness bound)."""
        self.reader, self.fresh = replace(self.declared, fresh=fresh, bound=bound), fresh

    def forget(self, key: Hashable) -> None:
        with self._lock:
            self._reads.pop(key, None)


class Readings:
    """Every reader's kept reads, by kind: what the Desk's request threads share."""

    def __init__(self, background: bool = True, readers: dict[str, Reader] | None = None) -> None:
        heavy = atonce.slots(atonce.machine().local)  # the heavy readers' reads of every transcript at once
        self._ends = threading.Condition()  # a read ended: pages that asked to hear of it look again
        self._ended = 0  # reads ended, counted: what a waiting page compares
        self._kept: dict[str, Kept[Any]] = {k: Kept(r, background, heavy, self._a_read_ended)
                                            for k, r in (readers or READERS).items()}
        self._until_read = False

    def answering(self) -> "Readings":
        """The same kept reads, for a face that ends with its answer (an API call): a key with no value is read to the
        end of its read, never shown as being read."""
        view = copy.copy(self)
        view._until_read = True
        return view

    def _a_read_ended(self) -> None:
        with self._ends:
            self._ended += 1
            self._ends.notify_all()

    def settle(self) -> None:
        """Return when a read ends, or at once when none is under way: what a page showing a value being read waits on
        before it asks again (the Desk's /settled). A read ends by its source's own bound, so this needs none."""
        with self._ends:
            seen = self._ended
            self._ends.wait_for(lambda: self._ended != seen or not any(k.under_way() for k in self._kept.values()))

    def changed(self, wait: bool = True) -> None:
        """A change was made: what is read from the factory's own record is read again. `wait`: before it is next
        shown (a person's own change); not: behind the next look (a flow's step, an agent's call)."""
        for kept in self._kept.values():
            if kept.reader.local:
                kept.expire(wait)

    def again(self, kind: str = "") -> int:
        """A person asked to try again (the reading-again action): every failed read of `kind`, or of every kind, is
        read before it is next shown. How many."""
        return sum(kept.again() for k, kept in self._kept.items() if not kind or k == kind)

    def tune(self, table: Mapping[str, Mapping[str, int]], bound: float | None = None) -> None:
        """How fresh each reading is kept: engine.toml's `[readings."<kind>"] fresh_seconds`, else the reader's own;
        and the liveness bound past that a reading is stale (engine.toml's `heartbeat_timeout_seconds`), else the
        reader's own."""
        for kind, kept in self._kept.items():
            fresh = (table.get(kind) or {}).get("fresh_seconds", kept.declared.fresh)
            limit = kept.declared.bound if bound is None else bound
            if (fresh, limit) != (kept.reader.fresh, kept.reader.bound):  # changed since it was last tuned
                kept.tune(fresh, limit)

    def overview(self) -> list[dict[str, Any]]:
        """Each reader as it is in force: where it reads, how fresh it is kept (and its own), past what age it is
        stale, and its keys kept now and how many of them failed (what the System page and the readings read show)."""
        out = []
        for kind, kept in self._kept.items():
            reads = [kept.peek(k) for k in kept.keys()]
            r = kept.reader
            out.append({"kind": kind, "source": r.source, "fresh_seconds": kept.fresh,
                        "declared_fresh_seconds": kept.declared.fresh, "stale_seconds": r.stale, "local": r.local,
                        "kept": len(reads), "failed": sum(1 for x in reads if x.error)})
        return out

    def stale(self, kind: str = "", subject: str = "") -> None:
        """An event said these changed: each key of `kind` whose subject is `subject` (the key itself, or a tuple's
        first part) is read again before it is next used. No subject: every key of the kind; no kind: every key kept
        (a full read)."""
        def of(key: Hashable) -> bool:
            return not subject or key == subject or (isinstance(key, tuple) and bool(key) and key[0] == subject)
        for name, kept in self._kept.items():
            if not kind or name == kind:
                kept.expire(True, of)

    def of(self, kind: str) -> Kept[Any]:
        return self._kept[kind]

    def get(self, kind: str, key: Hashable, fetch: Callable[[], T]) -> Reading[T]:
        return self._kept[kind].get(key, fetch, until_read=self._until_read)

    def ask(self, kind: str, key: Hashable, fetch: Callable[[], T]) -> Reading[T]:
        if self._until_read:
            return self._kept[kind].get(key, fetch, until_read=True)
        return self._kept[kind].ask(key, fetch)
