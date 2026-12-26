"""Feeds: how the engine keeps a copy of another system current (docs/designs/platform.md §5, "Feeds"; D-43).

Polling alone is the fallback, not the practice. A feed learns of a change by **push** (a signed webhook, when the
control plane has a public address and a secret: hooks.py), by **pull** (a read on an interval), and by **reconcile**
(a full read on a slower one, which corrects what push and pull missed). One `FeedWorkflow` per feed
(workflows/feed.py) does all three, whatever it keeps; what differs is its **kind**, declared once here with its
words, the subjects it exists for, how it reads, and which webhook events concern it. A new
source of change is one `Kind` (feedkinds.py), and every face (the Desk, the CLI, the API, the webhook route) already
knows it.

Intervals are the installation's, never a repo's: `[feeds."<subject>/<kind>"]` in engine.toml (or `[feeds."<subject>"]`
for all of a subject's feeds), changed with `factory engine feeds set`, the API action `feed-set` or the Desk; else
the engine's own, declared once: `poll_seconds` (the one tick where the world sends no event) and
`feed_reconcile_seconds`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.service import RPCError, RPCStatusCode

from engine.models import MACHINE, EmitInput, FeedRef, FeedResult, FeedState
from engine.readings import Readings
from engine.settings import TASK_QUEUE, EngineSettings


@dataclass(frozen=True)
class Subject:
    """Whose a feed is: a project (and its checkout), or the machine."""

    id: str
    repo: str = ""


@dataclass(frozen=True)
class Context:
    """What a read has: the engine's client, the settings as of this read, and the readings kept between reads."""

    client: Client
    settings: EngineSettings
    readings: Readings


Read = Callable[[Context, FeedRef, bool], Awaitable[tuple[FeedResult, list[EmitInput]]]]
Hook = Callable[[EngineSettings, str, dict[str, Any]], list[str]]  # (settings, event, payload) → subjects to read now


@dataclass(frozen=True)
class Kind:
    name: str
    says: str  # what it keeps current, in a page's words
    subjects: Callable[[EngineSettings], Awaitable[list[Subject]]]  # whose feeds should be running now
    read: Read  # a read: what changed since the last (everything when `full`), and the events it fires
    hooks: Mapping[str, Hook] = field(default_factory=dict)  # webhook provider → which subjects an event concerns
    # webhook provider → the readings an event changed, (reading kind, subject): the read it pushes reads them again
    stale: Mapping[str, Callable[[EngineSettings, str, dict[str, Any]], list[tuple[str, str]]]] = \
        field(default_factory=dict)


KINDS: dict[str, Kind] = {}


def register(kind: Kind) -> Kind:
    KINDS[kind.name] = kind
    return kind


def kinds() -> dict[str, Kind]:
    """Every kind, in the order they were declared (feedkinds.py)."""
    from engine import feedkinds  # noqa: F401 — declares them; imported here so the registry has no import cycle

    return KINDS


def intervals(settings: EngineSettings, kind: Kind, subject: str) -> tuple[int, int]:
    """(pull, reconcile) seconds, each from `[feeds."<subject>/<kind>"]`, else `[feeds."<subject>"]`, else the
    engine's: `poll_seconds` (the one tick where the world sends no event) and `feed_reconcile_seconds`."""
    own = {**settings.feeds.get(subject, {}), **settings.feeds.get(f"{subject}/{kind.name}", {})}  # the feed's, per key
    return (int(own.get("pull_seconds", settings.poll_seconds)),
            int(own.get("reconcile_seconds", settings.feed_reconcile_seconds)))


def ref_for(settings: EngineSettings, kind: Kind, subject: Subject) -> FeedRef:
    pull, reconcile = intervals(settings, kind, subject.id)
    return FeedRef(repo=subject.repo, project_id="" if subject.id == MACHINE else subject.id, kind=kind.name,
                   pull_seconds=pull, reconcile_seconds=reconcile)


async def ensure(client: Client, settings: EngineSettings) -> list[str]:
    """A FeedWorkflow running for every subject of every kind; one that runs is left running and told its intervals (a
    changed setting reaches it). Says what it started."""
    from engine.workflows.feed import FeedWorkflow

    said = []
    for kind in kinds().values():
        for subject in await kind.subjects(settings):
            ref = ref_for(settings, kind, subject)
            handle = client.get_workflow_handle(ref.workflow_id)
            try:
                described = await handle.describe()
                if described.status == WorkflowExecutionStatus.RUNNING:
                    await handle.signal(FeedWorkflow.configure, ref)
                    continue
            except RPCError as e:
                if e.status != RPCStatusCode.NOT_FOUND:
                    raise
            await client.start_workflow(FeedWorkflow.run, FeedState(ref=ref), id=ref.workflow_id, task_queue=TASK_QUEUE,
                                        id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
                                        id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING)
            said.append(f"feed {subject.id}/{kind.name}: started")
    return said


async def poke(client: Client, settings: EngineSettings, kind: str, subject: str, full: bool = False,
               stale: list[tuple[str, str]] | None = None) -> bool:
    """Ask the feed to read now (a full read with `full`), first telling it the readings that changed (`stale`), which
    that read reads again. False when it is not running."""
    from engine.workflows.feed import FeedWorkflow

    handle = client.get_workflow_handle(f"feed/{subject}/{kind}")
    try:
        if stale:
            await handle.signal("stale", [list(n) for n in stale])
        await handle.signal(FeedWorkflow.reconcile if full else FeedWorkflow.poke)
    except RPCError as e:
        if e.status != RPCStatusCode.NOT_FOUND:
            raise
        return False
    return True


async def route(client: Client, settings: EngineSettings, provider: str, event: str, payload: dict[str, Any]) -> list[str]:
    """A webhook event, read by every kind that has a hook for the provider; the feeds it concerns are told to read
    now (push). A feed that is not running is not started by a webhook: ensure does that. Says which were told."""
    told = []
    for kind in kinds().values():
        hook = kind.hooks.get(provider)
        if hook is None:
            continue
        names = kind.stale.get(provider)
        stale = await asyncio.to_thread(names, settings, event, payload) if names else []
        for subject in await asyncio.to_thread(hook, settings, event, payload):
            if await poke(client, settings, kind.name, subject, stale=stale):
                told.append(f"{subject}/{kind.name}")
    return told


@dataclass(frozen=True)
class FeedView:
    """One running feed, for a page, the CLI or the API."""

    kind: str
    subject: str
    says: str
    pull_seconds: int
    reconcile_seconds: int
    ok: bool | None  # its last read; None before one
    message: str
    changed: int
    read_at: float | None  # workflow time of its last read (epoch s)
    push: bool  # a webhook tells it of changes, besides the pull
    why_not_push: str  # when it is pull only: why
    verdict: str = ""  # what its last read holds of its subject, apart from its news (FeedResult.verdict)


async def views(client: Client, settings: EngineSettings, push: tuple[bool, str]) -> list[FeedView]:
    """Every running feed with what it last said (its `status` query). `push` is (on, why not): hooks.mode."""
    out = []
    async for wf in client.list_workflows("WorkflowType = 'FeedWorkflow' AND ExecutionStatus = 'Running'"):
        if not wf.id.startswith("feed/"):
            continue
        _, _, rest = wf.id.partition("/")
        subject, _, kind_name = rest.rpartition("/")
        kind = kinds().get(kind_name)
        try:
            got: dict[str, Any] = await client.get_workflow_handle(wf.id).query("status")
        except RPCError:
            got = {}
        on, why = push
        has_hook = kind is not None and bool(kind.hooks)
        out.append(FeedView(
            kind=kind_name, subject=subject, says=kind.says if kind else "", pull_seconds=int(got.get("pull_seconds", 0)),
            reconcile_seconds=int(got.get("reconcile_seconds", 0)), ok=got.get("ok"), message=str(got.get("message", "")),
            changed=int(got.get("changed", 0) or 0), read_at=got.get("read_at"),
            push=on and has_hook, why_not_push=("" if on and has_hook else why if not on else "no webhook concerns it"),
            verdict=str(got.get("verdict", ""))))
    return sorted(out, key=lambda v: (v.kind, v.subject))
