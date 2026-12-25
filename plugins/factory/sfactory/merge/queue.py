"""The lane's own record: the order changes land in, written at the moment of the yes, and what became of each.

One row per pull request of a project: its place (when it was queued, and whether it is marked to go first), the head
the yes was given for, and its state:

    queued   waiting its turn
    testing  its candidate (the base plus the change) is built and its checks run
    landed   the default branch moved to its candidate; `landed` is that commit
    out      put out of the lane: `reason` says why and `log` what CI printed; its own run takes it back
    gone     closed, or landed outside the lane

A change put out and queued again keeps its place. A lane holds (`hold`) while its base is red: the reason is kept
until it clears. Store: SQLite `lane.v<N>.db` in the factory's state folder (sfactory/stores.py owns the name and the
version; FACTORY_LANE_DB names another file). The only code that touches it.
"""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any

from .. import stores

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries(project TEXT, pr INTEGER, title TEXT DEFAULT '', head TEXT, queued TEXT,
    priority INTEGER DEFAULT 0, by TEXT DEFAULT '', state TEXT, reason TEXT DEFAULT '', outcome TEXT DEFAULT '', log TEXT DEFAULT '',
    candidate TEXT DEFAULT '', base TEXT DEFAULT '', reruns INTEGER DEFAULT 0, landed TEXT DEFAULT '',
    landed_at TEXT DEFAULT '', revert_of INTEGER DEFAULT 0, rollout TEXT DEFAULT '', rollout_state TEXT DEFAULT '',
    updated TEXT, PRIMARY KEY(project, pr));
CREATE TABLE IF NOT EXISTS holds(project TEXT PRIMARY KEY, reason TEXT, since TEXT);
"""
# access aids (stores.open_db), each for a read of `entries`, so it reads what it asks for and not the lane's history:
INDEXES = """
CREATE INDEX IF NOT EXISTS entries_state ON entries(project, state, landed_at);  -- waiting; landed, since a time
CREATE INDEX IF NOT EXISTS entries_by ON entries(project, by);  -- the entry of a run
CREATE INDEX IF NOT EXISTS entries_updated ON entries(project, updated);  -- the latest, newest first
"""
QUEUED, TESTING, LANDED, OUT, GONE = "queued", "testing", "landed", "out", "gone"
STATES = (QUEUED, TESTING, LANDED, OUT, GONE)
WAITING = (QUEUED, TESTING)
CASE_KEY = "landing"  # support's case while the lane holds; `landing:<pr>` for a change made by hand it put out


@dataclass(frozen=True)
class Entry:
    project: str
    pr: int
    title: str = ""
    head: str = ""  # the commit the yes was given for
    queued: str = ""  # when: its place in the lane
    priority: int = 0  # marked to go first (and to pass a held lane): a revert, an urgent fix
    by: str = ""  # who put it in the queue
    state: str = QUEUED
    reason: str = ""  # why it is where it is, in words
    outcome: str = ""  # why it was put out, as a word its own run routes on: conflict, checks, or rules (lane.OUTCOMES)
    log: str = ""  # what failed CI printed, when that is why it was put out
    candidate: str = ""  # the commit under test: the base plus the change (the head itself when already current)
    base: str = ""  # the commit the candidate was built on; once put out, the base it failed against
    reruns: int = 0  # times the candidate's failed checks were run again
    landed: str = ""  # the commit the default branch moved to
    landed_at: str = ""
    revert_of: int = 0  # the pull request this one reverts
    rollout: str = ""  # the rollout that carries the change
    rollout_state: str = ""  # that rollout's outcome, as its record says
    updated: str = ""


COLUMNS = tuple(f.name for f in fields(Entry))


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds")


def db_path() -> Path:
    state = Path(os.environ.get("FACTORY_ENGINE_STATE", "~/.local/state/solo")).expanduser()
    return stores.path(state, "lane")


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    with closing(stores.open_db(db_path(), SCHEMA, indexes=INDEXES)) as con:
        with con:
            yield con


def _entry(row: tuple) -> Entry:
    return Entry(**dict(zip(COLUMNS, row)))


def get(project: str, pr: int) -> Entry | None:
    with _db() as con:
        row = con.execute(f"SELECT {', '.join(COLUMNS)} FROM entries WHERE project=? AND pr=?", (project, pr)).fetchone()
    return _entry(row) if row else None


def queue(project: str, pr: int, head: str, title: str = "", by: str = "", priority: bool = False,
          revert_of: int = 0) -> Entry:
    """Put a pull request in the lane at `head`, the commit the yes was for. A new one takes the last place; one put
    out and queued again keeps its place, and one still waiting at another head starts again from its new head. A
    second yes for the same head changes nothing."""
    at = now()
    with _db() as con:
        row = con.execute(f"SELECT {', '.join(COLUMNS)} FROM entries WHERE project=? AND pr=?", (project, pr)).fetchone()
        was = _entry(row) if row else None
        if was and was.state in WAITING and was.head == head and was.priority >= int(priority):
            return was
        if was and was.state == LANDED:
            return was
        entry = Entry(project, pr, title or (was.title if was else ""), head,
                      was.queued if was and was.state != GONE else at, max(int(priority), was.priority if was else 0),
                      by, QUEUED, "waiting its turn", revert_of=revert_of or (was.revert_of if was else 0), updated=at)
        con.execute(f"INSERT OR REPLACE INTO entries({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
                    tuple(getattr(entry, c) for c in COLUMNS))
    return entry


def put(entry: Entry, **changes: object) -> Entry:
    """Write what became of an entry."""
    entry = replace(entry, **changes, updated=now())
    sets = [c for c in COLUMNS if c not in ("project", "pr")]
    with _db() as con:
        con.execute(f"UPDATE entries SET {', '.join(f'{c}=?' for c in sets)} WHERE project=? AND pr=?",
                    (*(getattr(entry, c) for c in sets), entry.project, entry.pr))
    return entry


def entries(project: str, states: tuple[str, ...] = (), *, prs: tuple[int, ...] = (), by: str = "",
            rollout_in: tuple[str, ...] = (), rollout_not_in: tuple[str, ...] = (), landed_since: str = "",
            newest_first: bool = False, limit: int = 0, offset: int = 0) -> list[Entry]:
    """The project's entries that match, read through the lane's indexes: in `states`, of the pull requests `prs`,
    of the run `by`, whose rollout state is (`rollout_in`) or is not (`rollout_not_in`) one of these, landed at
    `landed_since` or later; in their order in the lane (first the ones marked to go first, then by when they were
    queued), or the latest change first; at most `limit` (0 all), after the first `offset` (a page of them). The one
    read of the lane's record, so a reader asks
    for what it needs and never loads its history."""
    where, args = ["project=?"], [project]

    def among(column: str, values: tuple[Any, ...], negate: bool = False) -> None:
        if values:
            where.append(f"{column} {'NOT IN' if negate else 'IN'} ({', '.join('?' * len(values))})")
            args.extend(values)

    among("state", states)
    among("pr", prs)
    among("rollout_state", rollout_in)
    among("rollout_state", rollout_not_in, negate=True)
    if by:
        where.append("by=?")
        args.append(by)
    if landed_since:
        where.append("landed_at >= ?")
        args.append(landed_since)
    order = "updated DESC" if newest_first else "priority DESC, queued, pr"
    with _db() as con:
        rows = con.execute(f"SELECT {', '.join(COLUMNS)} FROM entries WHERE {' AND '.join(where)} ORDER BY {order}"
                           + (" LIMIT ? OFFSET ?" if limit else ""), [*args, *([limit, offset] if limit else [])]).fetchall()
    return [_entry(r) for r in rows]


def waiting(project: str) -> list[Entry]:
    return entries(project, WAITING)


def hold(project: str, reason: str) -> None:
    """Hold the lane with `reason`, or let it go on ("")."""
    with _db() as con:
        if reason:
            con.execute("INSERT INTO holds(project, reason, since) VALUES (?, ?, ?) ON CONFLICT(project) DO UPDATE "
                        "SET reason=excluded.reason WHERE holds.reason != excluded.reason", (project, reason, now()))
        else:
            con.execute("DELETE FROM holds WHERE project=?", (project,))


def held(project: str) -> tuple[str, str]:
    """(why the lane holds, since when); ("", "") while it goes on."""
    with _db() as con:
        row = con.execute("SELECT reason, since FROM holds WHERE project=?", (project,)).fetchone()
    return (row[0], row[1]) if row else ("", "")
