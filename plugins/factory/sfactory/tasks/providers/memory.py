"""The in-memory tracker: the port's reference adapter. The conformance suite always runs against it, and a test of
anything above the port uses it. Tasks live in a board shared by name (`[tracker] board`), for this process only."""

from __future__ import annotations

import datetime as dt
import threading
from dataclasses import replace
from pathlib import Path

from ..model import Change, Draft, Task, applied, change_problems, draft_problems
from ..port import Adapter, Bucket, NotFound, Option, Refused, register
from ..settings import TaskSettings

MAP_KEYS = frozenset({"in_progress", "approved", "kind", "priority", "size", "bucket"})


class Board:
    def __init__(self) -> None:
        self.tasks: dict[str, Task] = {}
        self.buckets: dict[str, Bucket] = {}
        self.log: list[str] = []  # the key changed at each tick: the cursor is an index into it
        self.lock = threading.Lock()


BOARDS: dict[str, Board] = {}


def board(name: str) -> Board:
    return BOARDS.setdefault(name, Board())


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class MemoryTracker:
    kind = "memory"
    can = frozenset({"create", "update", "rank", "parent", "blocked_by", "changes", "closes_on_merge", "setup"})

    def __init__(self, settings: TaskSettings, root: Path) -> None:
        self.settings = settings
        self.name = str(settings.tracker.get("board", "default"))
        self.board = board(self.name)

    def where(self) -> str:
        return f"In memory · {self.name}"

    def link(self) -> str:
        return ""

    def check(self) -> list[str]:
        return [f"[tracker.map] {k}: not a field this tracker maps ({', '.join(sorted(MAP_KEYS))})"
                for k in self.settings.map if k not in MAP_KEYS]

    def setup(self) -> list[str]:
        made = []
        with self.board.lock:
            for name in self.settings.order:
                if name not in self.board.buckets:
                    self.board.buckets[name] = Bucket(name=name)
                    made.append(f"bucket {name}")
        return made

    def _check(self, problems: list[str]) -> None:
        if problems:
            raise Refused("; ".join(problems))

    def _known(self, refs: list[str]) -> None:
        self._check([f"no task {r}" for r in refs if r and r not in self.board.tasks])

    def tasks(self) -> list[Task]:
        with self.board.lock:
            return list(self.board.tasks.values())

    def buckets(self) -> list[Bucket]:
        with self.board.lock:
            return list(self.board.buckets.values())

    def get(self, key: str) -> Task:
        with self.board.lock:
            if key not in self.board.tasks:
                raise NotFound(f"no task {key}")
            return self.board.tasks[key]

    def create(self, draft: Draft) -> Task:
        self._check(draft_problems(draft, self.settings.kind_ids or None))
        with self.board.lock:
            self._known([draft.parent, *draft.blocked_by])
            key = str(len(self.board.tasks) + 1)
            now = _now()
            values = {k: v for k, v in draft.values().items()}
            task = Task(key=key, url=f"memory://{self.name}/{key}", created=now, updated=now,
                        closed=now if draft.status in ("done", "dropped") else "", **values)
            if task.bucket and task.bucket not in self.board.buckets:
                self.board.buckets[task.bucket] = Bucket(name=task.bucket)
            self.board.tasks[key] = task
            self.board.log.append(key)
            return task

    def update(self, key: str, change: Change) -> Task:
        self._check(change_problems(change, self.settings.kind_ids or None))
        with self.board.lock:
            if key not in self.board.tasks:
                raise NotFound(f"no task {key}")
            self._known([change.values.get("parent", ""), *change.values.get("blocked_by", ())])
            self._check([f"{key} can't be blocked by itself" for b in change.values.get("blocked_by", ()) if b == key])
            task = applied(self.board.tasks[key], change, _now())
            self.board.tasks[key] = task
            self.board.log.append(key)
            return task

    def changes(self, since: str) -> tuple[list[Task], str]:
        with self.board.lock:
            start = int(since) if since.isdigit() else 0
            keys = dict.fromkeys(self.board.log[start:])
            return [self.board.tasks[k] for k in keys], str(len(self.board.log))

    def reference(self, key: str, closing: bool) -> str:
        return f"Closes {key}" if closing else f"Part of {key}"

    # for tests: the tracker changed by someone else
    def outside_edit(self, key: str, **values: object) -> Task:
        with self.board.lock:
            task = replace(self.board.tasks[key], **values, updated=_now())  # type: ignore[arg-type]
            self.board.tasks[key] = task
            self.board.log.append(key)
            return task

    def outside_comment(self, key: str, author: str, body: str) -> Task:
        with self.board.lock:
            now = _now()
            task = self.board.tasks[key]
            task = replace(task, comments=(*task.comments, {"author": author, "at": now, "body": body}), updated=now)
            self.board.tasks[key] = task
            self.board.log.append(key)
            return task


@register(Adapter("memory", "In memory (tests)", (Option("board", "Board", "a name: trackers with the same name share tasks"),), {}))
def make(settings: TaskSettings, root: Path, project: str = "") -> MemoryTracker:
    return MemoryTracker(settings, root)
