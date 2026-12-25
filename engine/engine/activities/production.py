"""What the rollout workflow asks of the world (workflows/rollout.py): its plan from the project's merged [deploy], a
request to an instance's record, and how an instance is doing (its rollout of the release, its health, read fresh)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from temporalio import activity
from temporalio.exceptions import ApplicationError

from engine import ops, production
from engine.activities.repo import HEARTBEAT_EVERY
from engine import settings as settings_mod
from engine.factory import deploy_health, deploy_policy, deploy_settings
from engine.models import RolloutCheck, RolloutPlan, RolloutProgress, RolloutWave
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

    @activity.defn(name="production_plan")
    async def plan(self, project: str, environment: str) -> RolloutPlan:
        def read() -> RolloutPlan:
            root, deploy, record = _setup(self.load(), project)
            env = deploy.environment(environment)
            if env is None:
                raise ApplicationError(f"{project} has no environment {environment}", non_retryable=True)
            waves = deploy_settings.waves(env, production.live(root, deploy, record, environment))
            if not waves:
                raise ApplicationError(f"{environment} has no instances: `factory machine setup` on a machine joins "
                                       "one", non_retryable=True)
            return RolloutPlan(waves=[RolloutWave(instances=[i.key for i in wave],
                                                  asks=not all(deploy_policy.alone(i.gate) for i in wave))
                                      for wave in waves], soak_minutes=env.soak_minutes)
        return await asyncio.to_thread(read)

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

    @activity.defn(name="production_check")
    async def check(self, project: str, key: str, rollout: str) -> RolloutCheck:
        """The requested rollout on the instance (by its record id), its health and whether it is paused, fresh."""
        def read() -> RolloutCheck:
            root, deploy, record = _setup(self.load(), project)
            inst = _instance(root, deploy, record, key)
            mine = next((r for r in record.rollouts(root, inst.record_name, 8) if r.id == rollout), None)
            health = deploy_health.probe(inst.health).state if inst.health else "unchecked"
            return RolloutCheck(outcome=mine.outcome if mine else "none", health=health,
                                paused=record.paused(root, inst.record_name) or "")
        return await asyncio.to_thread(read)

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
