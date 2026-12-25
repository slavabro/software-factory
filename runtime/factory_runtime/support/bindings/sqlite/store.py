"""The case log on SQLite: the only SQL for cases. A case is one JSON document, read by field name, beside the few
columns the queries need; each change is one transaction that takes the write lock before it reads."""

from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, fields, replace
from pathlib import Path
from typing import Any

from ...core import model
from ...core.policy import Policy
from ...core.signals import Signal
from ...ports import Rule

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases(
  id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT NOT NULL, key TEXT NOT NULL, state TEXT NOT NULL,
  body TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_case ON cases(project, key) WHERE state != 'closed';  -- a rule: format
CREATE TABLE IF NOT EXISTS signals(
  project TEXT NOT NULL, id TEXT NOT NULL, case_id INTEGER NOT NULL, event TEXT NOT NULL, data TEXT NOT NULL,
  at TEXT NOT NULL, PRIMARY KEY(project, id));
CREATE TABLE IF NOT EXISTS cleared(
  project TEXT NOT NULL, key TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(project, key));
CREATE TABLE IF NOT EXISTS attempts(
  case_id INTEGER NOT NULL, run TEXT NOT NULL, level INTEGER NOT NULL, body TEXT NOT NULL,
  PRIMARY KEY(case_id, run, level));
"""
# access aids, made in place (open_db): a project's cases by key, open or closed, and a project's cases in order
INDEXES = "CREATE INDEX IF NOT EXISTS cases_by_key ON cases(project, key);"
CASE_FIELDS = frozenset(f.name for f in fields(model.Case))
ATTEMPT_FIELDS = frozenset(f.name for f in fields(model.Attempt))


def _body(record: Any) -> str:
    return json.dumps({k: dict(v) if isinstance(v, dict) else v for k, v in asdict(record).items()})


def _case(row: tuple[int, str]) -> model.Case:
    """A field this version does not know is dropped; one the document lacks takes its default."""
    return model.Case(**{**{k: v for k, v in json.loads(row[1]).items() if k in CASE_FIELDS}, "id": row[0]})


def _attempt(body: str) -> model.Attempt:
    return model.Attempt(**{k: v for k, v in json.loads(body).items() if k in ATTEMPT_FIELDS})


_INDEXED: set[tuple[str, int, str]] = set()  # (file, its inode, its indexes) this process made sure of


def open_db(path: Path, schema: str, timeout: float, indexes: str = "") -> sqlite3.Connection:
    """A connection (autocommit) to the SQLite file at `path`. A new file is made whole before anyone can open it:
    built under a name of its own (WAL journal, then `schema`), then linked into place, which fails when another
    process got there first, and theirs is kept. So no connection ever switches a file's journal mode while another
    holds it, the one change SQLite refuses at once (database is locked) whatever the timeout. The runtime's own copy
    of the factory's way (sfactory/stores.py `open_db`): this package imports nothing of the factory. `schema` is the
    format (its tables, and an index that is a rule); `indexes` are access aids, made in place with no new version."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, made = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".new")
        os.close(fd)
        try:
            with closing(sqlite3.connect(made)) as con:
                con.execute("PRAGMA journal_mode=WAL")
                con.executescript(schema + indexes)
            try:
                os.link(made, path)
            except FileExistsError:
                pass  # another process made it first: one file, whole either way
        finally:
            for name in (made, f"{made}-wal", f"{made}-shm", f"{made}-journal"):
                Path(name).unlink(missing_ok=True)
    con = sqlite3.connect(path, isolation_level=None, timeout=timeout)
    if indexes and (key := (str(path), os.stat(path).st_ino, indexes)) not in _INDEXED:
        con.executescript(indexes)
        _INDEXED.add(key)
    return con


class SqliteCaseLog:
    """`busy`: how long a change waits on another's write lock, its caller's liveness bound (the engine's
    heartbeat_timeout_seconds): a writer that holds it longer is taken as gone."""

    def __init__(self, path: Path, busy: float) -> None:
        self.path, self.busy = path, busy

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        con = open_db(self.path, SCHEMA, self.busy, INDEXES)
        try:
            yield con
        finally:
            con.close()

    @contextmanager
    def _change(self) -> Iterator[sqlite3.Connection]:
        with self._open() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")

    @staticmethod
    def _get(con: sqlite3.Connection, case_id: int) -> model.Case | None:
        row = con.execute("SELECT id, body FROM cases WHERE id=?", (case_id,)).fetchone()
        return _case(row) if row else None

    @staticmethod
    def _save(con: sqlite3.Connection, case: model.Case) -> None:
        con.execute("UPDATE cases SET state=?, body=? WHERE id=?", (case.state, _body(case), case.id))

    def take(self, project: str, signal: Signal, now: dt.datetime, policy: Policy) -> tuple[model.Case | None, str]:
        with self._change() as con:
            if row := con.execute("SELECT case_id FROM signals WHERE project=? AND id=?",
                                  (project, signal.id)).fetchone():
                return self._get(con, row[0]), "duplicate"
            mine = [_case(r) for r in con.execute("SELECT id, body FROM cases WHERE project=? AND key=? ORDER BY id",
                                                  (project, signal.key))]
            open_case = next((c for c in mine if c.state != model.CLOSED), None)
            last_closed = max((c for c in mine if c.state == model.CLOSED), key=lambda c: c.closed, default=None)
            row = con.execute("SELECT at FROM cleared WHERE project=? AND key=?", (project, signal.key)).fetchone()
            case, what = model.take(open_case, last_closed, row[0] if row else "", signal, project, now, policy)
            if signal.clears:
                con.execute("INSERT INTO cleared VALUES(?,?,?) ON CONFLICT(project, key) "
                            "DO UPDATE SET at=max(at, excluded.at)", (project, signal.key, signal.at))
            if case is None:
                return None, what
            if case.id:
                self._save(con, case)
            else:
                made = con.execute("INSERT INTO cases(project, key, state, body) VALUES(?,?,?,?)",
                                   (project, case.key, case.state, _body(case)))
                case = replace(case, id=int(made.lastrowid or 0))
            con.execute("INSERT INTO signals VALUES(?,?,?,?,?,?)",
                        (project, signal.id, case.id, signal.event, json.dumps(dict(signal.data)), signal.at))
            return case, what

    def move(self, case_id: int, rule: Rule, attempt: model.Attempt | None = None) -> model.Case | None:
        with self._change() as con:
            held = self._get(con, case_id)
            case = rule(held) if held is not None else None
            if case is None:
                return None
            self._save(con, case)
            if attempt is not None:  # replaced: the newest is last, whichever came first
                con.execute("INSERT OR REPLACE INTO attempts VALUES(?,?,?,?)",
                            (attempt.case, attempt.run, attempt.level, _body(attempt)))
            return case

    def get(self, case_id: int) -> model.Case | None:
        with self._open() as con:
            return self._get(con, case_id)

    def cases(self, project: str, closed: bool = False) -> list[model.Case]:
        where = "" if closed else " AND state != 'closed'"
        with self._open() as con:
            return [_case(r) for r in con.execute(f"SELECT id, body FROM cases WHERE project=?{where} ORDER BY id",
                                                  (project,))]

    def attempts(self, case_id: int) -> list[model.Attempt]:
        with self._open() as con:
            return [_attempt(r[0]) for r in con.execute("SELECT body FROM attempts WHERE case_id=? ORDER BY rowid",
                                                        (case_id,))]
