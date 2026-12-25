"""The projection of each project's tasks (docs/designs/backlog.md, section 3): the last state read from its tracker,
the feed's cursor and when it read. The only code with SQL for tasks; it owns the schema.

A projection, not a record: the tracker is the record, and everything here is rebuilt by reading it again. So the
schema has no migrations: a database from another schema version is emptied and the next read fills it. SQLite in
WAL mode: a feed writes a batch and its cursor in one transaction while the Desk reads (backlog.md section 3 says why
SQLite). `$FACTORY_TASKS_DB` names the file; by default `tasks.db` in the factory's state folder.

`apply` returns what moved, so the caller (the feed) fires `task.*` events for flows to follow; no rule about what a
move means lives here.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .. import stores
from .model import Task
from .port import Bucket

# 2: a task carries its comments
SCHEMA_VERSION = 2  # source: the version of SCHEMA below, kept in the file (PRAGMA user_version)
SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(
  project TEXT NOT NULL, key TEXT NOT NULL, status TEXT NOT NULL, kind TEXT NOT NULL, bucket TEXT NOT NULL,
  priority TEXT NOT NULL, updated TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(project, key));
CREATE INDEX IF NOT EXISTS tasks_by_status ON tasks(project, status, bucket);
CREATE TABLE IF NOT EXISTS buckets(
  project TEXT NOT NULL, name TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(project, name));
CREATE TABLE IF NOT EXISTS feeds(
  project TEXT PRIMARY KEY, source TEXT NOT NULL, cursor TEXT NOT NULL DEFAULT '', read_at TEXT NOT NULL DEFAULT '',
  reconciled_at TEXT NOT NULL DEFAULT '', changed_at TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
  error_at TEXT NOT NULL DEFAULT '', reads INTEGER NOT NULL DEFAULT 0);
"""


def db_path() -> Path:
    if override := os.environ.get("FACTORY_TASKS_DB"):
        return Path(override).expanduser()
    return Path(os.environ.get("FACTORY_ENGINE_STATE", "~/.local/state/solo")).expanduser() / "tasks.db"


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Feed:
    """How current a project's projection is."""
    project: str
    source: str  # the tracker in words (`GitHub Issues · owner/repo`)
    cursor: str = ""
    read_at: str = ""  # the last read that succeeded
    reconciled_at: str = ""  # the last full read
    changed_at: str = ""  # the last read that found a change
    error: str = ""  # why the last read failed ("" when it didn't)
    error_at: str = ""
    reads: int = 0


@dataclass(frozen=True)
class Moved:
    """A task the read found new or changed: its status before ("" when new) and now."""
    task: Task
    before: str

    @property
    def event(self) -> str:
        """The event a flow can follow: task.created, task.approved, task.started, task.done, task.dropped,
        task.reopened, or task.changed (the same status or an approval taken back, other fields)."""
        now_ = self.task.status
        if not self.before:
            return "task.created"
        if self.before == now_ or (self.before, now_) == ("approved", "open"):
            return "task.changed"
        return {"approved": "task.approved", "in_progress": "task.started", "done": "task.done",
                "dropped": "task.dropped"}.get(now_, "task.reopened")


class TaskStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or db_path()

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        con = stores.open_db(self.path, f"{SCHEMA}\nPRAGMA user_version={SCHEMA_VERSION};", timeout=10)
        try:
            if con.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                with con:  # another schema: a projection is rebuilt, never migrated
                    for table in ("tasks", "buckets", "feeds"):
                        con.execute(f"DROP TABLE IF EXISTS {table}")
                    con.executescript(SCHEMA)
                    con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            yield con
        finally:
            con.close()

    # ---- writes: the feed's (and a task step's own read back) ---------------------------------------------------

    def apply(self, project: str, source: str, tasks: Iterable[Task], cursor: str | None = None, *,
              full: bool = False, buckets: Iterable[Bucket] | None = None) -> list[Moved]:
        """Write what a read found, with the cursor it reached, in one transaction. A full read (`full`) also removes
        what the tracker no longer has. Returns what is new or changed (by `updated`, else by content)."""
        stamp = now()
        moved: list[Moved] = []
        with self._db() as con, con:
            before = {k: (s, d) for k, s, d in con.execute("SELECT key, status, data FROM tasks WHERE project=?",
                                                         (project,))}
            seen = set()
            for task in tasks:
                data = json.dumps(task.to_dict(), sort_keys=True)
                seen.add(task.key)
                old = before.get(task.key)
                if old is not None and old[1] == data:
                    continue
                con.execute("INSERT OR REPLACE INTO tasks VALUES(?,?,?,?,?,?,?,?)",
                            (project, task.key, task.status, task.kind, task.bucket, task.priority, task.updated, data))
                moved.append(Moved(task=task, before=old[0] if old else ""))
            if full:
                for key in set(before) - seen:
                    con.execute("DELETE FROM tasks WHERE project=? AND key=?", (project, key))
            if buckets is not None:
                con.execute("DELETE FROM buckets WHERE project=?", (project,))
                con.executemany("INSERT INTO buckets VALUES(?,?,?)",
                                [(project, b.name, json.dumps(b.to_dict())) for b in buckets])
            con.execute("INSERT INTO feeds(project, source) VALUES(?,?) ON CONFLICT(project) DO UPDATE SET source=?",
                        (project, source, source))
            con.execute("UPDATE feeds SET read_at=?, error='', error_at='', reads=reads+1"
                        + (", cursor=?" if cursor is not None else "") + (", reconciled_at=?" if full else "")
                        + (", changed_at=?" if moved else "") + " WHERE project=?",
                        (stamp, *([cursor] if cursor is not None else []), *([stamp] if full else []),
                         *([stamp] if moved else []), project))
        return moved

    def failed(self, project: str, source: str, error: str) -> None:
        """A read failed: the projection stays as it was, with why and when."""
        with self._db() as con, con:
            con.execute("INSERT INTO feeds(project, source) VALUES(?,?) ON CONFLICT(project) DO UPDATE SET source=?",
                        (project, source, source))
            con.execute("UPDATE feeds SET error=?, error_at=? WHERE project=?", (error[:500], now(), project))

    def forget(self, project: str) -> None:
        """Drop a project's projection (its tracker changed): the next read is a full one."""
        with self._db() as con, con:
            for table in ("tasks", "buckets", "feeds"):
                con.execute(f"DELETE FROM {table} WHERE project=?", (project,))

    # ---- reads --------------------------------------------------------------------------------------------------

    def tasks(self, project: str, statuses: Iterable[str] | None = None) -> list[Task]:
        wanted = list(statuses or [])
        query = "SELECT data FROM tasks WHERE project=?"
        if wanted:
            query += f" AND status IN ({','.join('?' * len(wanted))})"
        with self._db() as con:
            return [Task.from_dict(json.loads(d)) for (d,) in con.execute(query, (project, *wanted))]

    def get(self, project: str, key: str) -> Task | None:
        with self._db() as con:
            row = con.execute("SELECT data FROM tasks WHERE project=? AND key=?", (project, key)).fetchone()
        return Task.from_dict(json.loads(row[0])) if row else None

    def buckets(self, project: str) -> list[Bucket]:
        with self._db() as con:
            return [Bucket(**json.loads(d)) for (d,) in con.execute("SELECT data FROM buckets WHERE project=?",
                                                                    (project,))]

    def feed(self, project: str) -> Feed | None:
        with self._db() as con:
            con.row_factory = sqlite3.Row
            row = con.execute("SELECT * FROM feeds WHERE project=?", (project,)).fetchone()
        return Feed(**dict(row)) if row else None

    def feeds(self) -> list[Feed]:
        with self._db() as con:
            con.row_factory = sqlite3.Row
            return [Feed(**dict(r)) for r in con.execute("SELECT * FROM feeds ORDER BY project")]
