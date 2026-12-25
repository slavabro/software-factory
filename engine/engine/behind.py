"""Runs that wait for the engine's build to catch up with their repo: the repo's config or flow needs a newer build than
the one the run is pinned to (sfactory/engine.py `newer_reads`), and only a deploy puts that right.

A waiter is recorded before it waits (`wait`), in `state/builds/waiting`, and the deploy that makes a new build current
tells every recorded waiter after it has done so (`tell`, from ops.set_current): whichever of the two comes first, the
waiter is told, or it finds the new build already current itself (its workflow reads that from the server). It then
goes on as new on the current build. No time decides any of it: a waiter holds nothing while it waits, and says so.

One waiter per piece of work: a second start of the same flow on the same subject joins the open waiter instead of
waiting beside it (the one-open-run rule, applied at the start). A waiter that ended without going on (stopped by
hand) is replaced by the next start; one the server no longer has is forgotten when the next build is made current."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.service import RPCError, RPCStatusCode

from engine.factory import locks
from engine.settings import EngineSettings

SIGNAL = "build_current"  # what a waiter is told: a new build is current, go on as new on it


def folder(settings: EngineSettings) -> Path:
    return settings.state / "builds" / "waiting"


def flow_key(project: str, process: str, target: str, subject: str) -> str:
    """The work a flow's start is for: a second start of it joins the first's wait."""
    return f"flow\n{project}\n{process}\n{target}\n{subject}"


def _lock(settings: EngineSettings) -> Path:
    return folder(settings) / ".lock"


def _path(settings: EngineSettings, key: str) -> Path:
    return folder(settings) / f"{hashlib.sha256(key.encode()).hexdigest()[:32]}.json"


def _read(path: Path) -> str:
    try:
        return _read_text(path.read_text())
    except OSError:
        return ""


def _read_text(text: str) -> str:
    try:
        return str(json.loads(text)["workflow"])
    except (ValueError, KeyError, TypeError):
        return ""


def wait(settings: EngineSettings, key: str, workflow_id: str, is_open: Callable[[str], bool]) -> str:
    """Record `workflow_id` as the one waiting for the build for `key`; "" when it is that one now, else the open
    waiter it joins. `is_open`: whether a workflow the record names is still running (the server's word)."""
    path = _path(settings, key)
    with locks.held(_lock(settings)):
        held = _read(path)
        if held and held != workflow_id and is_open(held):
            return held
        path.write_text(json.dumps({"key": key, "workflow": workflow_id}))
        return ""


def went_on(settings: EngineSettings, key: str, workflow_id: str) -> None:
    """`workflow_id` no longer waits for the build for `key` (it reads the repo now): its record goes; another's stays."""
    path = _path(settings, key)
    if not path.exists():
        return
    with locks.held(_lock(settings)):
        if _read(path) == workflow_id:
            path.unlink(missing_ok=True)


def waiters(settings: EngineSettings) -> list[str]:
    """The workflows recorded as waiting for the build."""
    return [w for p in sorted(folder(settings).glob("*.json")) if (w := _read(p))]


async def is_open(client: Client, workflow_id: str) -> bool:
    """Whether the server has `workflow_id` running."""
    try:
        described = await client.get_workflow_handle(workflow_id).describe()
    except RPCError as e:
        if e.status == RPCStatusCode.NOT_FOUND:
            return False
        raise
    return described.status == WorkflowExecutionStatus.RUNNING


async def tell(client: Client, settings: EngineSettings) -> list[str]:
    """A new build is current: tell every recorded waiter, once. Each record goes before its waiter is told, so a
    waiter that goes on as new and is still behind records itself afresh for the next build; one that can't be told
    now is recorded again, unless it already was; one the server no longer has is forgotten. Which were told."""
    told = []
    for path in sorted(folder(settings).glob("*.json")):
        with locks.held(_lock(settings)):
            text = path.read_text() if path.exists() else ""
            path.unlink(missing_ok=True)
        workflow_id = _read_text(text)
        if not workflow_id:
            continue
        try:
            await client.get_workflow_handle(workflow_id).signal(SIGNAL)
            told.append(workflow_id)
        except RPCError as e:
            if e.status == RPCStatusCode.NOT_FOUND:
                continue
            with locks.held(_lock(settings)):
                if not path.exists():
                    path.write_text(text)
    return told
