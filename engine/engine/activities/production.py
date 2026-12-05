"""What the rollout workflow asks of the world (workflows/rollout.py): its plan from the project's merged [deploy], a
request to an instance's record, and how an instance is doing (its rollout of the release, its health, read fresh)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from temporalio import activity
from temporalio.exceptions import ApplicationError

from engine import ops, production, schedules
from engine import settings as settings_mod
from engine.factory import deploy_health
from engine.models import RolloutCheck, RolloutPlan, RolloutWave
from engine.settings import EngineSettings


def project_setup(settings: EngineSettings, project: str) -> tuple[Path, Any]:
    """(checkout, its merged [deploy]); a refusal that won't change on a retry is non-retryable."""
    root = next((r for r, p in ops.ci_projects(settings) if p == project), None)
    if root is None:
        raise ApplicationError(f"{project} is not one of the engine's projects", non_retryable=True)
    repo = schedules.read_committed(root)
    if repo.problem is not None or not repo.cfg.deploy.declared:
        raise ApplicationError(f"{project} declares no readable [deploy]", non_retryable=True)
    return root, repo.cfg.deploy


def instance(deploy: Any, key: str) -> Any:
    found = next((i for i in deploy.instances() if i.key == key), None)
    if found is None:
        raise ApplicationError(f"no instance {key} in [deploy]", non_retryable=True)
    return found


class ProductionActivities:
    def __init__(self, load: Callable[[], EngineSettings] = settings_mod.load) -> None:
        self.load = load

    @activity.defn(name="production_plan")
    async def plan(self, project: str, environment: str) -> RolloutPlan:
        def read() -> RolloutPlan:
            _, deploy = project_setup(self.load(), project)
            env = next((e for e in deploy.environments if e.name == environment), None)
            if env is None:
                raise ApplicationError(f"{project} has no environment {environment}", non_retryable=True)
            by_name = {i.name: i for i in env.instances}
            return RolloutPlan(waves=[RolloutWave(instances=[by_name[n].key for n in wave],
                                                  record_names=[by_name[n].record_name for n in wave])
                                      for wave in env.waves], soak_minutes=env.soak_minutes)
        return await asyncio.to_thread(read)

    @activity.defn(name="production_request")
    async def request(self, project: str, key: str, version: str, by: str) -> str:
        def ask() -> str:
            root, deploy = project_setup(self.load(), project)
            record = production.RECORDS[deploy.record]
            if not record.takes_requests or deploy.deployer != "requests":
                raise ApplicationError(f"{project}'s deployer doesn't act on requests", non_retryable=True)
            inst = instance(deploy, key)
            return str(record.request(root, inst.record_name, version, False, by))
        return await asyncio.to_thread(ask)

    @activity.defn(name="production_check")
    async def check(self, project: str, key: str, version: str) -> RolloutCheck:
        def read() -> RolloutCheck:
            root, deploy = project_setup(self.load(), project)
            inst = instance(deploy, key)
            rollouts = production.RECORDS[deploy.record].rollouts(root, inst.record_name, 8)
            mine = next((r for r in rollouts if version.startswith(r.version) or r.version.startswith(version)), None)
            health = deploy_health.probe(inst.health).state if inst.health else "unchecked"
            return RolloutCheck(outcome=mine.outcome if mine else "none", health=health)
        return await asyncio.to_thread(read)
