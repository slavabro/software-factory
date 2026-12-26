"""The tracker port: what the factory calls to read and change a project's tasks, whatever keeps them
(docs/designs/backlog.md, section 4). An adapter (providers/<kind>.py) is the only code that talks to a tracker; it
registers under its kind and must pass the port's conformance suite (tests/test_tracker_port.py).

Capabilities, not assumptions: an adapter declares what it can do in `can`; anything else is refused with the reason
(`Refused`), never a silent no-op, and the faces hide an action whose capability is missing.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from .model import Change, Draft, Task

if TYPE_CHECKING:
    from .settings import TaskSettings

CAPABILITIES = {
    "create": "create a task",
    "update": "change a task's fields and status",
    "rank": "keep an order inside a bucket",
    "parent": "make a task part of another",
    "blocked_by": "say which tasks must be done first",
    "changes": "list what changed since a cursor (else every read is a full one)",
    "closes_on_merge": "close a task when a PR naming it merges",
    "setup": "make what the mapping needs (labels, milestones)",
}


class TrackerError(Exception):
    """The tracker could not be read or written; the message says why, in words."""


class Refused(TrackerError):
    """The tracker can't do this (a capability it lacks, or a value its mapping can't hold)."""


class NotFound(TrackerError):
    """No task with that key."""


@dataclass(frozen=True)
class Bucket:
    """A plan group as the tracker keeps it (a milestone, a sprint, a release)."""
    name: str
    due: str = ""  # YYYY-MM-DD
    state: str = "open"  # open or closed
    description: str = ""
    url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "due": self.due, "state": self.state, "description": self.description,
                "url": self.url}


class Tracker(Protocol):
    kind: str
    can: frozenset[str]
    pace: float  # seconds a caller that writes many (a move) waits between writes: the tracker's own rule; 0 none

    def where(self) -> str:
        """The tracker in words, with where it is (`GitHub Issues · owner/repo`)."""
        ...

    def link(self) -> str:
        """The tracker's own page for the project's tasks, or ""."""
        ...

    def check(self) -> list[str]:
        """Problems with the project's mapping for this tracker (its own vocabulary); empty when it holds."""
        ...

    def setup(self) -> list[str]:
        """Make what the mapping needs (labels, milestones); idempotent. Says what it made."""
        ...

    def tasks(self) -> list[Task]:
        """Every task, open and closed (a reconcile)."""
        ...

    def buckets(self) -> list[Bucket]:
        ...

    def get(self, key: str) -> Task:
        ...

    def create(self, draft: Draft) -> Task:
        ...

    def update(self, key: str, change: Change) -> Task:
        ...

    def changes(self, since: str) -> tuple[list[Task], str]:
        """Tasks changed since an opaque cursor ("" for all), and the cursor to give next time."""
        ...

    def reference(self, key: str, closing: bool) -> str:
        """How a PR's body names the task: closing it on merge, or only mentioning it."""
        ...


def require(tracker: Tracker, capability: str) -> None:
    if capability not in tracker.can:
        raise Refused(f"{tracker.where()} can't {CAPABILITIES.get(capability, capability)}")


Factory = Callable[["TaskSettings", Path, str], Tracker]  # (settings, the repo's root, the project's id)


@dataclass(frozen=True)
class Option:
    """A setting of an adapter (`[tracker] <key>`), as a settings page asks for it."""
    key: str
    label: str
    help: str = ""


@dataclass(frozen=True)
class Adapter:
    """What a settings page shows of an adapter: its name, its options, and where each model field lives by default."""
    kind: str
    name: str
    options: tuple[Option, ...] = ()
    map: Mapping[str, str] = field(default_factory=dict)  # field -> where, by default
    map_help: str = ""  # its mapping's vocabulary, in words


_REGISTRY: dict[str, tuple[Factory, Adapter]] = {}


def register(adapter: Adapter) -> Callable[[Factory], Factory]:
    """Registers an adapter under its kind (`[tracker] kind` in .factory/tasks.toml)."""
    def wrap(factory: Factory) -> Factory:
        _REGISTRY[adapter.kind] = (factory, adapter)
        return factory
    return wrap


def describe(kind: str) -> Adapter:
    kinds()
    if kind not in _REGISTRY:
        raise TrackerError(f"no tracker adapter `{kind}` (known: {', '.join(sorted(_REGISTRY))})")
    return _REGISTRY[kind][1]


def kinds() -> list[str]:
    from . import providers  # noqa: F401 — registers the factory's adapters

    return sorted(_REGISTRY)


def open_tracker(settings: "TaskSettings", root: Path, project: str = "") -> Tracker:
    """The project's tracker, as its settings name it. `project`: the repository's id, when `root` is not a checkout
    of it (a committed tree read at a ref)."""
    known = kinds()
    if settings.tracker_kind not in _REGISTRY:
        raise TrackerError(f"no tracker adapter `{settings.tracker_kind}` (known: {', '.join(known)})")
    return _REGISTRY[settings.tracker_kind][0](settings, root, project)
