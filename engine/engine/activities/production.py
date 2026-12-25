"""What the rollout workflow asks of the world (workflows/rollout.py): a request to an instance's record, and how an
instance is doing as the delivery feed holds it (watch.py). Its plan comes in its input (production.rollout_plan)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from temporalio import activity
from temporalio.exceptions import ApplicationError

from engine import ops, production, watch
from engine.activities.repo import HEARTBEAT_EVERY
from engine import settings as settings_mod
from engine.models import RolloutCheck, RolloutProgress
from engine.settings import EngineSettings


def _setup(settings: EngineSettings, project: str) -> tuple[Path, Any, Any]:
    """production.setup, with a refusal that won't change on a retry as non-retryable."""
    try:
        return production.setup(settings, project)
    except production.ProductionError as e:
        raise ApplicationError(str(e), non_retryable=True) from None


def _instance(root: Path, deploy: Any, record: Any, key: str) -> Any:
    try:
        return production.instance(root, deploy, record, key)
    except production.ProductionError as e:
        raise ApplicationError(str(e), non_retryable=True) from None


class ProductionActivities:
    def __init__(self, load: Callable[[], EngineSettings] = settings_mod.load) -> None:
        self.load = load

    @activity.defn(name="production_request")
    async def request(self, project: str, key: str, version: str, by: str) -> str:
        """Ask the instance's record for the release; the id its progress is read by. A record that waits for a deploy
        already running (the engine's own) waits until it ends: the activity beats meanwhile, so a worker that dies
        is the heartbeat's to find."""
        def ask() -> str:
            root, deploy, record = _setup(self.load(), project)
            try:
                production.asks(record, deploy)
            except production.ProductionError as e:
                raise ApplicationError(str(e), non_retryable=True) from None
            inst = _instance(root, deploy, record, key)
            paused = record.paused(root, inst.record_name)
            if paused:
                raise ApplicationError(f"{key} is paused ({paused})", non_retryable=True)
            made = record.request(root, inst.record_name, version, False, by, wait=True)
            if not made.get("id"):
                raise ApplicationError(f"the record made no deployment for {key}: {made}", non_retryable=True)
            return str(made["id"])
        task = asyncio.ensure_future(asyncio.to_thread(ask))
        while not task.done():
            await asyncio.wait({task}, timeout=HEARTBEAT_EVERY)
            if not task.done():
                activity.heartbeat()
        return task.result()

    @activity.defn(name="production_held")
    async def held(self, project: str, key: str, rollout: str) -> RolloutCheck:
        """What the delivery feed holds of the instance for the requested rollout (watch.held): its outcome, the
        instance's debounced health and its pause. Never a read of the record: that is the feed's."""
        return await asyncio.to_thread(watch.held, self.load(), project, key, rollout)

    @activity.defn(name="production_waits")
    async def waits(self, project: str, environment: str, progress: RolloutProgress) -> None:
        """A wave waits for a person's yes, in the action log beside the yes that will come."""
        def log() -> None:
            ops.log_action(self.load(), progress.by, "production-rollout", f"{project}/{environment}",
                           progress.version, f"waiting: {progress.says}")
        await asyncio.to_thread(log)

    @activity.defn(name="production_done")
    async def done(self, project: str, environment: str, progress: RolloutProgress) -> None:
        """How a rollout ended, in the action log beside the yes that started it."""
        def log() -> None:
            ops.log_action(self.load(), progress.by, "production-rollout", f"{project}/{environment}",
                           progress.version, f"{progress.outcome}: {progress.says}")
        await asyncio.to_thread(log)
