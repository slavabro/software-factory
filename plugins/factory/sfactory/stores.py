"""The factory's versioned stores in its state folder: the one owner of their names and versions.

A store's format is never migrated. A change to it is a new version, and the version is in the file's name
(`<name>.v<N><suffix>`), so code of another version (an older build still finishing the runs pinned to it, a
session's CLI not yet upgraded) keeps its own file and nothing reads across versions. Every store whose format has a
version is listed in STORES, and its code takes its path from `path` (a test refuses a `.v<N>` name built anywhere
else), so a new store is cleaned up like the others without anyone remembering to.

`factory engine upgrade` deletes the files of a store's other versions once no installed build uses them
(sfactory/engine.py, `prune_stores`): `<name>.v<N><suffix>` for each N not kept, and `<name><suffix>`, the name a store
had before its name carried a version. A database goes with its SQLite companions (-wal, -shm, -journal).

Standard library only and imports nothing of the factory: an upgrade loads an installed build's own copy of this file
by its path to learn which files that build uses.
"""

from __future__ import annotations

import os
import re
import shutil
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

    @property
    def file(self) -> str:
        return f"{self.name}.v{self.version}{self.suffix}"


STORES = (
    Store("runs", 4, ".db", "sfactory/runlog.py", "FACTORY_RUNS_DB"),  # a change to runlog.SCHEMA is a new version
    Store("api", 1, ".db", "engine/tokens.py"),
    Store("production-events", 1, "", "engine/watch.py"),  # what was seen, by project: one JSON file each
)
BY_NAME = {s.name: s for s in STORES}


def path(state: Path, name: str) -> Path:
    """The file (or folder) of the store `name`: the one its environment variable names, else its current version's
    in the state folder `state`."""
    store = BY_NAME[name]
    named = os.environ.get(store.env) if store.env else None
    return Path(named).expanduser() if named else state / store.file


def _family(store: str, suffix: str) -> re.Pattern[str]:
    """Every file of one store, whatever its version: `<name>[.v<N>]<suffix>[<sidecar>]`; group 1 is the store's file."""
    sidecars = "|".join(map(re.escape, SIDECARS)) if suffix == ".db" else ""
    tail = f"(?:{sidecars})?" if sidecars else ""
    return re.compile(rf"({re.escape(store)}(?:\.v\d+)?{re.escape(suffix)}){tail}")


def stale(state: Path, keep: set[str], families: dict[str, str]) -> list[Path]:
    """The entries of `state` that belong to a store in `families` (name → suffix) but to none of the files in `keep`
    (a store's file, as `Store.file`) nor to a file this code uses (`path`, which an environment variable may name),
    sorted. Nothing outside those stores' names is ever matched."""
    if not state.is_dir():
        return []
    keep = keep | {p.name for p in (path(state, s.name) for s in STORES) if p.parent.resolve() == state.resolve()}
    found = []
    for entry in state.iterdir():
        for name, suffix in families.items():
            m = _family(name, suffix).fullmatch(entry.name)
            if m and m.group(1) not in keep:
                found.append(entry)
                break
    return sorted(found)


def delete(paths: list[Path]) -> None:
    for p in paths:
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink(missing_ok=True)
