"""The factory's versioned stores in its state folder: the one owner of their names and versions.

A store's format (its tables) is never migrated. A change to it is a new version, and the version is in the file's name
(`<name>.v<N><suffix>`), so code of another version (an older build still finishing the runs pinned to it) keeps its
own file and nothing reads across versions. Every store whose format has a version is listed in STORES, and its code
takes its path from `path` (a test refuses a `.v<N>` name built anywhere else), so a new store is cleaned up like the
others without anyone remembering to.

`factory engine upgrade` deletes a store's older files (sfactory/engine.py, `prune_stores`; `prune` here): every
version older than the current build's that no installed build uses, and `<name><suffix>`, the name a store had before
its name carried a version, a database with its SQLite companions (-wal, -shm, -journal). A newer version is never
deleted (a rollback to older code leaves a newer schema's file alone), nor a file an environment variable names for a
store (`env`). A store with `children` (the run log's `outputs/<run>` folders) loses, with an older file, each child
no remaining file of the store still names. Nothing is backed up and nothing is moved across: in development, a
session's CLI that isn't upgraded loses its old file at the next upgrade and starts a new one.

Standard library only and imports nothing of the factory: an upgrade loads an installed build's own copy of this file
by its path to learn which files that build uses.
An index that only speeds a read is not format: a store declares its indexes apart from its tables, and `open_db`
makes them in place (`CREATE INDEX IF NOT EXISTS`), so a store gains one with no new version, an older file keeps its
rows, and an older build neither sees nor needs it. An index that is a rule (UNIQUE) is format.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import tempfile
from collections.abc import Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

SIDECARS = ("-wal", "-shm", "-journal")  # SQLite's files beside a database


@dataclass(frozen=True)
class Store:
    name: str
    version: int
    suffix: str = ""  # ".db": a SQLite database; "": a folder
    owner: str = ""  # the code that reads and writes it
    env: str = ""  # an environment variable that names another file for it (tests, a second log)
    children: str = ""  # a folder beside it with one entry per row of `ids` (the run log's outputs/<run>)
    ids: str = ""  # the SQL that lists the ids its children are named by

    @property
    def file(self) -> str:
        return f"{self.name}.v{self.version}{self.suffix}"


STORES = (
    # a change to runlog.SCHEMA is a new version
    Store("runs", 5, ".db", "sfactory/runlog.py", "FACTORY_RUNS_DB", "outputs", "SELECT id FROM runs"),
    # the last run number each flow took in each second on this machine, which every run log's version numbers on
    # from: its form never changes (a new version would number from 0 again)
    Store("run-ids", 1, ".db", "sfactory/runlog.py"),
    # retired: a flow's reads at its trigger are Temporal's (engine/attributes.py READ). No code makes version 2, so an
    # upgrade deletes version 1 as any older version
    Store("trigger-reads", 2, ".db"),
    Store("api", 1, ".db", "engine/tokens.py"),
    # what was seen, by project: one JSON file each; 2: the newest succeeded rollout too
    Store("production-events", 2, "", "engine/watch.py"),
    Store("agent-proof", 1, ".json", "sfactory/agentprobe.py"),  # what the agent probe last proved, by project
    Store("lane", 1, ".db", "sfactory/merge/queue.py", "FACTORY_LANE_DB"),  # the landing lane's order and outcomes
    Store("line", 1, ".db", "sfactory/limits.py"),  # the crossings a person ended the stop for
    Store("support", 1, ".db", "runtime/factory_runtime/support/bindings/sqlite/store.py", "FACTORY_SUPPORT_DB"),
)
BY_NAME = {s.name: s for s in STORES}


def path(state: Path, name: str) -> Path:
    """The file (or folder) of the store `name`: the one its environment variable names, else its current version's
    in the state folder `state`."""
    store = BY_NAME[name]
    named = os.environ.get(store.env) if store.env else None
    return Path(named).expanduser() if named else state / store.file


_INDEXED: set[tuple[str, int, str]] = set()  # (file, its inode, its indexes) this process made sure of


def busy() -> float:
    """How long a store waits on another's write lock: the one liveness bound (runner.liveness_bound), as no writer
    holds it longer while alive. Read at each open."""
    from . import runner

    return runner.liveness_bound()


def open_db(path: Path, schema: str, indexes: str = "") -> sqlite3.Connection:
    """A connection to the SQLite store at `path`. A new file is made whole before anyone can open it: built under a
    name of its own (WAL journal, then `schema`), then linked into place, which fails when another process got there
    first, and theirs is kept. So no connection ever switches a file's journal mode while another holds it, the one
    change SQLite refuses at once (database is locked) whatever the wait, and a file in place never changes form. A
    busy lock is waited on for the liveness bound (`busy`): a writer that holds it longer is taken as gone.
    `schema` is the store's format, its tables (and any index that is a rule, a UNIQUE one): a change to it is a new
    version. `indexes` are access aids (`CREATE INDEX IF NOT EXISTS`): made in place the first time this process opens
    the file, with no new version, so an older file gains them and keeps every row, and an older build neither sees nor
    needs them."""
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
            for name in (made, *(made + s for s in SIDECARS)):
                Path(name).unlink(missing_ok=True)
    con = sqlite3.connect(path, timeout=busy())
    if indexes and (key := (str(path), os.stat(path).st_ino, indexes)) not in _INDEXED:
        con.executescript(indexes)
        _INDEXED.add(key)
    return con


def named(envs: Iterable[Mapping[str, str]]) -> dict[str, set[Path]]:
    """Each store's files that its environment variable names in any of `envs` (resolved): never deleted."""
    out: dict[str, set[Path]] = {}
    for env in envs:
        for s in STORES:
            if s.env and env.get(s.env):
                out.setdefault(s.name, set()).add(Path(env[s.env]).expanduser().resolve())
    return out


def _family(store: Store) -> re.Pattern[str]:
    """Every file of one store, whatever its version: `<name>[.v<N>]<suffix>[<sidecar>]`; `file` is the store's file,
    `v` its version (none: the name before names carried one)."""
    tail = "(?:" + "|".join(map(re.escape, SIDECARS)) + ")?" if store.suffix == ".db" else ""
    return re.compile(rf"(?P<file>{re.escape(store.name)}(?:\.v(?P<v>\d+))?{re.escape(store.suffix)}){tail}")


def _ids(db: Path, sql: str) -> set[str] | None:
    try:
        with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=busy())) as con:
            return {str(row[0]) for row in con.execute(sql)}
    except sqlite3.Error:
        return None


def prune(state: Path, keep: set[str], protect: Mapping[str, set[Path]]) -> list[Path]:
    """What an upgrade deletes in `state`, sorted: each store's files older than its version here, except the files
    in `keep` (`Store.file` of what an installed build uses) and the paths in `protect` (`named`); and, for a store
    with children, the children no remaining file of it names, its protected files included (all kept when one can't
    be read). Deletes nothing."""
    if not state.is_dir():
        return []
    entries = sorted(state.iterdir())
    guarded = set().union(*protect.values()) if protect else set()
    gone: list[Path] = []
    for store in STORES:
        family = _family(store)
        older, remaining, dropped = [], set(), False
        for entry in entries:
            m = family.fullmatch(entry.name)
            if not m:
                continue
            base = m.group("file")
            if (int(m.group("v") or 0) < store.version and base not in keep
                    and (state / base).resolve() not in guarded):
                older.append(entry)
                dropped |= entry.name == base  # the store's file itself, not only a companion left behind
            elif entry.name == base:
                remaining.add(state / base)
        gone += older
        children = state / store.children if store.children else None
        if not dropped or children is None or not children.is_dir():
            continue
        remaining |= {p for p in protect.get(store.name, set()) if p.parent == state.resolve() and p.is_file()}
        listed = sorted(children.iterdir())  # before the ids: a run's row is written before its folder
        known: set[str] = set()
        for db in remaining:
            ids = _ids(db, store.ids)
            if ids is None:
                known = {c.name for c in listed}  # can't tell: every child stays
                break
            known |= ids
        gone += [c for c in listed if c.name not in known]
    return sorted(gone)


def delete(paths: list[Path]) -> None:
    for p in paths:
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink(missing_ok=True)
