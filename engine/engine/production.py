"""Production as the faces show it: every product's environments and instances, each with its rollouts from its
record and its health from its probe, as readings (their source and age) (docs/designs/deployments.md §5).

The factory engine's own builds are a record too (`factory-engine`): the factory's release is the build the engine
runs (D-4), so software-factory shows on the same page the same way.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any

from engine import ops, schedules
from engine.factory import deploy_health, deploy_model, deploy_records, deploy_settings, identity, install
from engine.readings import Reading, Readings
from engine.settings import EngineSettings


@dataclass(frozen=True)
class EngineBuilds:
    """The factory engine's builds as rollouts, newest first: the current one deployed; one made before it, replaced
    since (still draining, or kept); one made after it that is not current, rolled back. A build keeps its commit and
    when it was made, not how long its deploy took."""

    name: str = "factory-engine"

    def rollouts(self, root: Path, record_name: str, limit: int = 8) -> list[Any]:
        current = install.current_build()
        made = {b: (install.BUILDS / b).stat().st_mtime for b in install.installed_builds()}
        out = []
        for build, at in sorted(made.items(), key=lambda x: x[1], reverse=True):
            commit_file = install.BUILDS / build / install.COMMIT
            commit = commit_file.read_text().strip() if commit_file.is_file() else build
            when = datetime.fromtimestamp(at, timezone.utc).isoformat()
            outcome = ("deployed" if build == current else
                       "rolled-back" if current in made and at > made[current] else "superseded")
            out.append(deploy_model.Rollout(version=commit[:12], started=when, ended=when, outcome=outcome,
                                            says=f"engine build {build}"))
        return out[:limit]


RECORDS: dict[str, Any] = {**deploy_records.RECORDS, "factory-engine": EngineBuilds()}


@dataclass(frozen=True)
class InstanceView:
    instance: Any  # deploy_settings.Instance
    rollouts: Reading[Any]  # list[Rollout], newest first
    health: Reading[Any] | None  # Health; None when its [deploy] names no probe

    @property
    def running(self) -> Any:
        return deploy_model.running(self.rollouts.value or [])


@dataclass(frozen=True)
class ProductView:
    project: str
    label: str
    deploy: Any  # deploy_settings.DeploySettings
    instances: tuple[InstanceView, ...] = ()
    problem: str = ""  # why its [deploy] can't be read

    def environment(self, name: str) -> list[InstanceView]:
        return [i for i in self.instances if i.instance.environment == name]


@dataclass(frozen=True)
class Production:
    products: tuple[ProductView, ...] = ()
    undeclared: tuple[str, ...] = field(default_factory=tuple)  # projects with no [deploy]: nothing to show yet


def read(settings: EngineSettings, readings: Readings) -> Production:
    """Every project's production, as its default branch declares it; each read kept and refreshed (readings)."""
    products, undeclared = [], []
    for root, project in ops.ci_projects(settings):
        repo = schedules.read_committed(root)
        if repo.problem is not None or repo.cfg is None:
            products.append(ProductView(project, identity.label(project), deploy_settings.DeploySettings(),
                                        problem=f"{repo.problem.what}: {repo.problem.detail}" if repo.problem
                                        else "can't be read"))
            continue
        deploy = repo.cfg.deploy
        if not deploy.declared:
            undeclared.append(project)
            continue
        record = RECORDS[deploy.record]
        views = []
        for inst in deploy.instances():
            rollouts = readings.get("deploy.record", (project, inst.record_name), partial(record.rollouts, root, inst.record_name, 8))
            health = (readings.get("instance.health", (project, inst.key), partial(deploy_health.probe, inst.health))
                      if inst.health else None)
            views.append(InstanceView(inst, rollouts, health))
        products.append(ProductView(project, identity.label(project), deploy, tuple(views)))
    return Production(tuple(products), tuple(undeclared))


def product(settings: EngineSettings, readings: Readings, project: str) -> ProductView | None:
    return next((p for p in read(settings, readings).products if p.project == project), None)
