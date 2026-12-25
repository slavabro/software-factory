"""How many things run at once: the one owner of every concurrency limit (engineering rules §6).

Wherever several things run at once, how many is a setting, never a number in the code: the person may raise or lower
it, and its default is derived from what the machine is (its cores), from what is planned (all of it), or from a cited
outside limit. The machine's settings are engine.toml's (sfactory/engine.py SETTINGS):

```toml
max_parallel = 10         # run places: task runs working at once on this machine; default: its cores. Each holds a
                          # worktree, an agent session and the project's environment (a venv, its tools)

[at_once]                 # every key may be left out: its default is derived
local = 10                # work on this machine's cores at once: git and other subprocesses, transcript parsing
remote = 100              # calls to a forge or a package registry at once (GitHub allows no more than 100)
temporal = 50             # calls to the engine's Temporal server at once; default: every one that is planned
streams = 20              # PR-listener streams held at once; the rest are heard by the event reader's poll
activities = 100          # the engine worker's activities at once (Temporal's own default slots)
workflow_tasks = 100      # its workflow tasks at once
local_activities = 100    # its local activities at once
```

A pool of threads or processes, a slot count and a fan-out are made here (`run`, `slots`) or, for async code and
workflows, by factory_runtime/fanout.py `gather`: tests/test_at_once_guard.py holds every other place to that."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, fields
from typing import Any, TypeVar

T = TypeVar("T")
R = TypeVar("R")

# GitHub's secondary rate limits: "No more than 100 concurrent requests are allowed", shared by the REST and GraphQL APIs
# source: GitHub REST API docs, "Rate limits for the REST API", About secondary rate limits
FORGE_CONCURRENT = 100
# source: temporalio WorkerTuner.create_fixed: "Any unspecified slot numbers will default to 100"
TEMPORAL_SLOTS = 100


def cores() -> int:
    """This machine's cores, as the OS counts them (at least one)."""
    return os.cpu_count() or 1


@dataclass(frozen=True)
class AtOnce:
    """engine.toml `[at_once]`: how many of each kind of work run at once on this machine. None: every one planned."""
    local: int = field(default_factory=cores)  # subprocesses and parsing on this machine
    remote: int = FORGE_CONCURRENT  # calls to a forge or a package registry
    temporal: int | None = None  # calls to the engine's Temporal server
    streams: int | None = None  # PR-listener streams (engine/prlisten.py); the rest are left to the poll
    activities: int = TEMPORAL_SLOTS  # the engine worker's Temporal slots, each kind
    workflow_tasks: int = TEMPORAL_SLOTS
    local_activities: int = TEMPORAL_SLOTS


@dataclass(frozen=True)
class Count:
    """One count, as the Desk, the API and the CLI show it: its key in engine.toml, what it bounds, and what its
    default is derived from."""
    key: str  # `max_parallel`, else a key of [at_once]
    label: str
    means: str
    derived: str  # what the default is, in words


COUNTS = (
    Count("max_parallel", "Run places", "task runs working at once on this machine, over every project; each holds a "
          "worktree, an agent session and the project's environment (a venv, its tools)", "this machine's cores"),
    Count("local", "Work on this machine", "git and other subprocesses, and transcript parsing, at once",
          "this machine's cores"),
    Count("remote", "Calls to a forge", "calls to GitHub or a package registry at once",
          "GitHub's limit on concurrent requests"),
    Count("temporal", "Calls to Temporal", "calls to the engine's Temporal server at once", "every one that is planned"),
    Count("streams", "Pull-request streams", "pull requests heard as they change at once; the rest are read by the poll",
          "one for each pull request a run waits on"),
    Count("activities", "Worker activities", "activities the engine's worker runs at once (agent sessions among them)",
          "Temporal's own default"),
    Count("workflow_tasks", "Worker workflow tasks", "workflow tasks the engine's worker runs at once",
          "Temporal's own default"),
    Count("local_activities", "Worker local activities", "local activities the engine's worker runs at once",
          "Temporal's own default"),
)


@dataclass(frozen=True)
class Shown:
    """A count as it stands: in effect, whether the person set it, and its derived default."""
    count: Count
    value: int | None  # None: every one that is planned
    chosen: bool  # the person set it in engine.toml
    default: int | None


def shown(raw: dict[str, Any]) -> list[Shown]:
    """Every count from engine.toml's whole table `raw`: what is in effect and what it would be left to itself."""
    table = raw.get("at_once") or {}
    given, derived = parse(table, "engine.toml"), AtOnce()
    out = [Shown(COUNTS[0], places(raw), "max_parallel" in raw, cores())]
    for c in COUNTS[1:]:
        out.append(Shown(c, getattr(given, c.key), c.key in table, getattr(derived, c.key)))
    return out


def changed(raw: dict[str, Any], changes: dict[str, str]) -> dict[str, Any]:
    """engine.toml's whole table with `changes` made (key → a whole number, or "" for its derived default); ValueError
    says what is wrong. What is written is what every reader reads."""
    known = {c.key for c in COUNTS}
    if not changes or set(changes) - known:
        raise ValueError(f"give one or more of {', '.join(sorted(known))}: a whole number of at least 1, or nothing "
                         "for its default")
    out = {**raw, "at_once": dict(raw.get("at_once") or {})}
    for key, text in changes.items():
        where = out if key == "max_parallel" else out["at_once"]
        if not text.strip():
            where.pop(key, None)
        elif not text.strip().isdigit() or int(text) < 1:
            raise ValueError(f"{key} is a whole number of at least 1, or nothing for its default")
        else:
            where[key] = int(text)
    if not out["at_once"]:
        out.pop("at_once")
    parse(out.get("at_once"), "engine.toml")
    return out


def parse(raw: object, where: str) -> AtOnce:
    """`[at_once]` as written; ValueError names what is wrong. Each count is a whole number of at least 1."""
    if raw is None:
        return AtOnce()
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: [at_once] is a table")
    known = {f.name for f in fields(AtOnce)}
    if unknown := sorted(set(raw) - known):
        raise ValueError(f"{where}: [at_once] has no {', '.join(unknown)} (it has {', '.join(sorted(known))})")
    for key, value in raw.items():
        if type(value) is not int or value < 1:
            raise ValueError(f"{where}: at_once.{key} is a whole number of at least 1")
    return AtOnce(**raw)


def places(raw: dict[str, Any]) -> int:
    """engine.toml `max_parallel` (its whole table given): the run places on this machine, by default its cores."""
    return int(raw.get("max_parallel") or cores())


def machine() -> AtOnce:
    """This machine's `[at_once]`, read from engine.toml (the defaults when there is none)."""
    from . import engine

    return parse(engine.settings().get("at_once"), str(engine.SETTINGS))


def run(fn: Callable[[T], R], items: Iterable[T], n: int | None, processes: bool = False) -> list[R]:
    """`fn` over each item, at most `n` at once (None: every one), in their order. `processes`: each in a process of
    its own (work that holds the interpreter, such as parsing), else a thread (work that waits)."""
    items = list(items)
    width = min(n or len(items), len(items))
    if width <= 1:
        return [fn(i) for i in items]
    with (ProcessPoolExecutor if processes else ThreadPoolExecutor)(max_workers=width) as pool:
        return list(pool.map(fn, items))


def slots(n: int | None) -> AbstractContextManager[Any]:
    """A slot count shared by the threads that hold it: `with` one waits for a free slot (None: never waits)."""
    return nullcontext() if n is None else threading.Semaphore(n)
