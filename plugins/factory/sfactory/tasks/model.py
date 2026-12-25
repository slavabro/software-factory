"""The task model: one shape for every tracker (docs/designs/backlog.md, section 2). Types and rules only, no I/O.

A task's record is its tracker; the factory reads it through the tracker port (port.py) and keeps a projection of
it (store.py). Its comments are part of the ask, so every adapter reads their words. `extra` carries every field the tracker returned that the model has no name for, by the tracker's own
name, so a page can show it without the model knowing it exists.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, fields, replace
from types import MappingProxyType
from typing import Any

STATUSES = ("open", "approved", "in_progress", "done", "dropped")  # approved: wanted, waiting to be taken
STATUS_WORDS = {"open": "Open", "approved": "Approved", "in_progress": "In progress", "done": "Done",
                "dropped": "Dropped"}
PRIORITIES = ("P0", "P1", "P2", "P3")
SIZES = ("S", "M", "L", "XL")
CLOSED = frozenset({"done", "dropped"})
# The named moves between two stages: the action → (the status it takes a task from, the status it moves it to)
MOVES = {"task.approve": ("open", "approved"), "task.unapprove": ("approved", "open")}

# What a change may set (a key, a URL and the times are the tracker's).
CHANGEABLE = ("title", "body", "status", "kind", "bucket", "priority", "size", "parent", "blocked_by")
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class TaskError(ValueError):
    """A task, a draft or a change the model refuses; the message says what to fix."""


@dataclass(frozen=True)
class Task:
    key: str
    title: str
    status: str = "open"
    body: str = ""
    kind: str = ""
    bucket: str = ""
    rank: float | None = None
    priority: str = ""
    size: str = ""
    parent: str = ""
    blocked_by: tuple[str, ...] = ()
    design: str = ""  # the repo path of its design: found in the repo by the read model, never kept in the tracker
    url: str = ""
    created: str = ""  # ISO 8601, UTC
    updated: str = ""
    closed: str = ""
    marker: str = ""  # what a move job left on it (the old record it came from), so a rerun skips it
    prs: tuple[Mapping[str, Any], ...] = ()  # the PRs that name it, when the tracker knows: {number, url, state, title}
    comments: tuple[Mapping[str, Any], ...] = ()  # what people added to the ask, oldest first: {author, at, body}
    extra: Mapping[str, Any] = field(default_factory=dict)

    @property
    def is_closed(self) -> bool:
        return self.status in CLOSED

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name in ("prs", "comments"):
                value = [dict(p) for p in value]
            out[f.name] = list(value) if isinstance(value, tuple) else dict(value) if f.name == "extra" else value
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Task":
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in known}
        values["blocked_by"] = tuple(str(b) for b in values.get("blocked_by") or ())
        values["extra"] = MappingProxyType(dict(values.get("extra") or {}))
        values["prs"] = tuple(MappingProxyType(dict(p)) for p in values.get("prs") or ())
        values["comments"] = tuple(MappingProxyType({"author": str(c.get("author") or ""), "at": str(c.get("at") or ""),
                                                     "body": str(c.get("body") or "")})
                                   for c in values.get("comments") or ())
        return cls(**values)


@dataclass(frozen=True)
class Draft:
    """A task to create: the ask, and where it sits."""
    title: str
    body: str = ""
    kind: str = ""
    bucket: str = ""
    priority: str = ""
    size: str = ""
    parent: str = ""
    blocked_by: tuple[str, ...] = ()
    status: str = "open"
    marker: str = ""

    def values(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


@dataclass(frozen=True)
class Change:
    """One change to one task: the fields it sets (CHANGEABLE), each to its new value."""
    values: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))

    def __bool__(self) -> bool:
        return bool(self.values)


def _value_problems(values: Mapping[str, Any], kinds: Iterable[str] | None) -> list[str]:
    problems = []
    if "title" in values and not str(values["title"]).strip():
        problems.append("a task needs a title")
    if "status" in values and values["status"] not in STATUSES:
        problems.append(f"status is one of {', '.join(STATUSES)}, not `{values['status']}`")
    if values.get("priority") and values["priority"] not in PRIORITIES:
        problems.append(f"priority is one of {', '.join(PRIORITIES)}, not `{values['priority']}`")
    if values.get("size") and values["size"] not in SIZES:
        problems.append(f"size is one of {', '.join(SIZES)}, not `{values['size']}`")
    known = list(kinds) if kinds is not None else None
    if values.get("kind") and known is not None and values["kind"] not in known:
        problems.append(f"kind is one of the project's kinds ({', '.join(known) or 'none set'}), not `{values['kind']}`")
    refs = [("parent", values.get("parent") or "")] + [("blocked_by", r) for r in values.get("blocked_by") or ()]
    problems += [f"{where}: `{r}` is not a task key" for where, r in refs if r and not KEY.fullmatch(str(r))]
    return problems


def draft_problems(draft: Draft, kinds: Iterable[str] | None = None) -> list[str]:
    """Why a draft can't be created (empty when it can). `kinds`: the project's, when known."""
    return _value_problems(draft.values(), kinds)


def change_problems(change: Change, kinds: Iterable[str] | None = None) -> list[str]:
    problems = [f"`{k}` can't be changed (changeable: {', '.join(CHANGEABLE)})" for k in change.values
                if k not in CHANGEABLE]
    if not change:
        problems.append("a change sets at least one field")
    return problems + _value_problems(change.values, kinds)


def move_problems(key: str, status: str, action: str) -> list[str]:
    """Why the named move can't be made from `status` (empty when it can, already made, or `action` is no move)."""
    if action not in MOVES or status in MOVES[action]:
        return []
    return [f"{key} is {STATUS_WORDS.get(status, status).lower()}, not {STATUS_WORDS[MOVES[action][0]].lower()}"]


def applied(task: Task, change: Change, now: str) -> Task:
    """The task with the change made (what an adapter that keeps tasks itself stores)."""
    values = dict(change.values)
    if "blocked_by" in values:
        values["blocked_by"] = tuple(values["blocked_by"])
    out = replace(task, **values, updated=now)
    if out.is_closed and not task.is_closed:
        out = replace(out, closed=now)
    elif not out.is_closed:
        out = replace(out, closed="")
    return out


def natural_key(key: str) -> tuple:
    """Sorts keys the way a person reads them: 2 before 10, FO-9 before FO-10."""
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.findall(r"\d+|\D+", key))
