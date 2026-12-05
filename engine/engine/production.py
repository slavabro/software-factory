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
    takes_requests: bool = False  # the factory deploys itself from the Engine page (`factory engine upgrade`)

    def request(self, root: Path, record_name: str, version: str, rollback: bool, by: str) -> str:
        raise NotImplementedError("the engine deploys from its Engine page")

    def paused(self, root: Path, record_name: str) -> str | None:
        return None

    def set_paused(self, root: Path, record_name: str, reason: str | None) -> None:
        raise NotImplementedError("the engine deploys from its Engine page")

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
    paused: Reading[Any] | None = None  # the reason it is paused ("" when it isn't); None: its record takes no requests

    @property
    def previous(self) -> Any:
        """The release it ran before the current one: what a rollback goes back to."""
        done = [r for r in (self.rollouts.value or []) if r.outcome in ("deployed", "superseded")]
        current = self.running
        return next((r for r in done if current is None or r.version != current.version), None)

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
            paused = (readings.get("deploy.paused", (project, inst.record_name),
                                   partial(lambda r, n: record.paused(r, n) or "", root, inst.record_name))
                      if record.takes_requests else None)
            views.append(InstanceView(inst, rollouts, health, paused))
        products.append(ProductView(project, identity.label(project), deploy, tuple(views)))
    return Production(tuple(products), tuple(undeclared))


def product(settings: EngineSettings, readings: Readings, project: str) -> ProductView | None:
    return next((p for p in read(settings, readings).products if p.project == project), None)


# ---- asking: deploy, roll back, pause, resume (the factory asks; the product's deployer acts and reports) ----------

class ProductionError(ValueError):
    pass


def setup(settings: EngineSettings, project: str) -> tuple[Path, Any, Any]:
    """(checkout, merged [deploy], its record) of a project that declares production."""
    root = next((r for r, p in ops.ci_projects(settings) if p == project), None)
    repo = schedules.read_committed(root) if root else None
    if root is None or repo is None or repo.problem is not None or not repo.cfg.deploy.declared:
        raise ProductionError(f"{project} declares no readable [deploy]")
    return root, repo.cfg.deploy, RECORDS[repo.cfg.deploy.record]


def _instance(deploy: Any, key: str) -> Any:
    found = next((i for i in deploy.instances() if i.key == key), None)
    if found is None:
        raise ProductionError(f"no instance {key!r} (environment/instance, as the Production page names it)")
    return found


def _asks(record: Any, deploy: Any, what: str) -> None:
    if not record.takes_requests:
        raise ProductionError(f"its record ({deploy.record}) takes no requests: it deploys another way")
    if what != "pause" and deploy.deployer != "requests":
        raise ProductionError("its deployer ships what passes CI by itself and acts on no request "
                              '(deployer = "polls"): deploys and rollbacks need deployer = "requests"')


def deploy_preview(settings: EngineSettings, readings: Readings, project: str, environment: str,
                   version: str) -> dict[str, Any]:
    _, deploy, record = setup(settings, project)
    _asks(record, deploy, "deploy")
    env = next((e for e in deploy.environments if e.name == environment), None)
    if env is None:
        raise ProductionError(f"no environment {environment!r}")
    view = product(settings, readings, project)
    now = {v.instance.key: (v.running.release if v.running else "nothing") for v in (view.instances if view else ())
           if v.instance.environment == environment}
    return {"environment": environment, "release": version, "now": now, "gate": env.gate,
            "waves": [list(w) for w in env.waves], "soak_minutes": env.soak_minutes}


async def deploy(client: Any, settings: EngineSettings, project: str, environment: str, version: str,
                 who: str) -> dict[str, Any]:
    """Start the release's rollout through the environment, wave by wave (workflows/rollout.py); logged."""
    from engine.models import RolloutInput
    from engine.settings import TASK_QUEUE
    _, deploy_set, record = setup(settings, project)
    _asks(record, deploy_set, "deploy")
    wid = f"rollout/{project}/{environment}/{version}"
    await client.start_workflow("RolloutWorkflow", RolloutInput(project=project, environment=environment,
                                                                 version=version, by=who),
                                id=wid, task_queue=TASK_QUEUE)
    ops.log_action(settings, who, "production-deploy", f"{project}/{environment}", None, version)
    return {"rollout": wid}


def rollback_preview(settings: EngineSettings, readings: Readings, project: str, key: str) -> dict[str, Any]:
    _, deploy, record = setup(settings, project)
    _asks(record, deploy, "rollback")
    view = product(settings, readings, project)
    v = next((x for x in (view.instances if view else ()) if x.instance.key == key), None)
    if v is None or v.running is None or v.previous is None:
        raise ProductionError(f"{key} has no earlier release to go back to")
    return {"instance": key, "now": v.running.release, "back_to": v.previous.release, "version": v.previous.version}


def rollback(settings: EngineSettings, readings: Readings, project: str, key: str, who: str) -> dict[str, Any]:
    plan = rollback_preview(settings, readings, project, key)
    root, deploy, record = setup(settings, project)
    url = record.request(root, _instance(deploy, key).record_name, plan["version"], True, who)
    ops.log_action(settings, who, "production-rollback", f"{project}/{key}", plan["now"], plan["back_to"])
    return {"requested": url, **plan}


def pause(settings: EngineSettings, project: str, key: str, reason: str | None, who: str) -> dict[str, Any]:
    """Pause (a reason) or resume (None) an instance: its record keeps the state, which its deployer reads before
    every rollout; logged."""
    root, deploy, record = setup(settings, project)
    _asks(record, deploy, "pause")
    inst = _instance(deploy, key)
    before = record.paused(root, inst.record_name)
    record.set_paused(root, inst.record_name, reason)
    ops.log_action(settings, who, "production-pause" if reason else "production-resume", f"{project}/{key}",
                   before, reason)
    return {"instance": key, "paused": reason or ""}
