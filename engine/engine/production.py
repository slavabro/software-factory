"""Production as the faces show it: every product's environments and instances, each with its rollouts from its
record and its health from its probe, as readings (their source and age) (docs/designs/deployments.md §5).

The factory engine's own builds are a record too (`factory-engine`): the factory's release is the build the engine
runs (D-4), so software-factory shows on the same page the same way.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from collections.abc import Callable
from typing import Any

from engine import ops, schedules
from engine.factory import (config as config_mod, deploy_health, deploy_policy, deploy_model, deploy_records, deploy_releases,
                            deploy_settings, deploy_write, flow as factory_flow, identity, install)
from engine.readings import Reading, Readings
from engine.settings import EngineSettings


@dataclass(frozen=True)
class EngineBuilds:
    """The factory engine's builds as rollouts, newest first: the current one deployed; one made before it, replaced
    since (still draining, or kept); one made after it that is not current, rolled back. A build keeps its commit and
    when it was made, not how long its deploy took."""

    name: str = "factory-engine"
    takes_requests: bool = False  # the factory deploys itself from the Engine page (`factory engine upgrade`)

    def request(self, root: Path, record_name: str, version: str, rollback: bool, by: str) -> dict[str, str]:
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
            out.append(deploy_model.Rollout(version=commit, started=when, ended=when, outcome=outcome,
                                            says=f"engine build {build}", id=build))
        return out[:limit]


deploy_records.RECORDS["factory-engine"] = EngineBuilds()  # the factory's own record, beside the products' ones
RECORDS: dict[str, Any] = deploy_records.RECORDS  # every record by name: what an environment's port is read from


@dataclass(frozen=True)
class InstanceView:
    instance: Any  # deploy_settings.Instance
    rollouts: Reading[Any]  # list[Rollout], newest first
    health: Reading[Any] | None  # Health; None when its [deploy] names no probe
    paused: Reading[Any] | None = None  # the reason it is paused ("" when it isn't); None: its record takes no requests

    @property
    def previous(self) -> Any:
        """The release it ran before the current one came: what a rollback goes back to. Found before the current
        release's first rollout, so a second rollback goes further back, never forward to what was rolled back."""
        rollouts, current = self.rollouts.value or [], self.running
        if current is None:
            return None
        first = max(i for i, r in enumerate(rollouts) if r.version == current.version)
        return next((r for r in rollouts[first + 1:] if r.outcome in ("deployed", "superseded")
                     and r.version != current.version), None)

    @property
    def running(self) -> Any:
        return deploy_model.running(self.rollouts.value or [])


@dataclass(frozen=True)
class EnvironmentFlow:
    """A flow a person may run on an environment (a catalog action or a process with `on = "environment"`), as the
    Production page offers it: what it is, what it does, how its last run ended and when, whether it runs agents, and
    how to start it, or why it can't start now."""

    name: str
    does: str
    last_outcome: str = ""  # its last run's status key (sfactory/status.py: done, failed, running…); "" never ran
    last_ended: str = ""  # ISO time its last run ended ("" still running, or never ran)
    last_run_url: str = ""  # its run page
    runs_agents: bool = False
    start_url: str = ""  # its confirm page; "" when it can't start
    refused: str = ""  # why it can't start now


def environment_flows(settings: EngineSettings, readings: Readings, root: Path, project: str,
                      environment: str) -> tuple[EnvironmentFlow, ...]:
    """The flows that run on an environment, read with the rest of its production. None yet: flows that target an
    environment are being added, and fill this from the project's catalog and processes (read through `readings`);
    the page shows the section only when there is one."""
    return ()


@dataclass(frozen=True)
class ProductView:
    project: str
    label: str
    deploy: Any  # deploy_settings.DeploySettings
    instances: tuple[InstanceView, ...] = ()
    problem: str = ""  # why its [deploy] can't be read
    rollouts: dict[str, Reading[Any]] = field(default_factory=dict)  # environment → its rollout run (models.RolloutProgress), or None
    releases: Reading[Any] | None = None  # what can ship, newest first (deploy/releases.py); None: its record takes no requests
    ci_gate: str = ""  # the CI job a release must pass ([ci] gate; "" = every check)
    next: tuple[Any, ...] = ()  # each environment's next release (delivery.Next), in order
    flows: dict[str, tuple[EnvironmentFlow, ...]] = field(default_factory=dict)  # environment → the flows run on it

    def environment(self, name: str) -> list[InstanceView]:
        return [i for i in self.instances if i.instance.environment == name]


@dataclass(frozen=True)
class Production:
    products: tuple[ProductView, ...] = ()
    undeclared: tuple[str, ...] = field(default_factory=tuple)  # projects with no [deploy]: nothing to show yet


def read(settings: EngineSettings, readings: Readings, runs: Callable[[str, str], Any] | None = None,
         only: Callable[[str, Any], bool] | None = None) -> Production:
    """Every project's production, as its default branch declares it; each read kept and refreshed (readings).
    `runs(project, environment)`: an environment's rollout run (rollout_run, on the engine), for a record that takes
    requests; with it, each environment's next release is decided (delivery.decide), which needs its runs. `only`:
    the projects to read, by their id and [deploy] (the others are read for nothing)."""
    from engine import delivery
    products, undeclared = [], []
    for root, project in ops.ci_projects(settings):
        repo = schedules.read_committed(root)
        if repo.problem is not None or repo.cfg is None:
            products.append(ProductView(project, identity.label(project), deploy_settings.DeploySettings(),
                                        problem=f"{repo.problem.what}: {repo.problem.detail}" if repo.problem
                                        else "can't be read"))
            continue
        deploy = repo.cfg.deploy
        if only is not None and not (deploy.declared and only(project, deploy)):
            continue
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
        runs_of = ({env.name: readings.get("rollout.run", (project, env.name), partial(runs, project, env.name))
                    for env in deploy.environments} if runs and record.takes_requests else {})
        releases = (readings.get("deploy.releases", project, partial(deploy_releases.SOURCES[deploy.release], root,
                                                                     repo.cfg.default_branch, repo.cfg.ci.gate))
                    if record.takes_requests else None)
        flows = {env.name: environment_flows(settings, readings, root, project, env.name) for env in deploy.environments}
        view = ProductView(project, identity.label(project), deploy, tuple(views), rollouts=runs_of,
                           releases=releases, ci_gate=repo.cfg.ci.gate, flows=flows)
        products.append(replace(view, next=tuple(delivery.decide(view))) if runs or not record.takes_requests
                        else view)
    return Production(tuple(products), tuple(undeclared))


def product(settings: EngineSettings, readings: Readings, project: str,
            runs: Callable[[str, str], Any] | None = None) -> ProductView | None:
    return next((p for p in read(settings, readings, runs).products if p.project == project), None)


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


def instance(deploy: Any, key: str) -> Any:
    found = next((i for i in deploy.instances() if i.key == key), None)
    if found is None:
        raise ProductionError(f"no instance {key!r} (environment/instance, as the Production page names it)")
    return found


def asks(record: Any, deploy: Any) -> None:
    """Refused (ProductionError) unless the record takes requests (the factory engine's own deploys from its Engine
    page)."""
    if not record.takes_requests:
        raise ProductionError(f"its record ({deploy.record}) takes no requests: it deploys another way")


def releasable(settings: EngineSettings, project: str, environment: str) -> Any:
    """The environment a release may go into: its deployer takes requests and no instance of it is paused, read
    fresh from the record (a kept reading may be a minute old). Else refused, saying why."""
    root, deploy, record = setup(settings, project)
    asks(record, deploy)
    env = next((e for e in deploy.environments if e.name == environment), None)
    if env is None:
        raise ProductionError(f"no environment {environment!r}")
    paused = {i.key: why for i in env.instances if (why := record.paused(root, i.record_name))}
    if paused:
        raise ProductionError("paused, so its deployer would act on nothing: "
                              + "; ".join(f"{k} ({why})" for k, why in paused.items()) + ". Resume it first.")
    return env


def deploy_preview(settings: EngineSettings, readings: Readings, project: str, environment: str,
                   version: str) -> dict[str, Any]:
    env = releasable(settings, project, environment)
    view = product(settings, readings, project)
    views = [v for v in (view.instances if view else ()) if v.instance.environment == environment]
    asking = [i.name for i in env.instances if not deploy_policy.alone(i.gate)]
    return {"environment": environment, "release": version,
            "now": {v.instance.key: (v.running.release if v.running else "nothing") for v in views},
            "waves": [list(w) for w in env.waves], "soak_minutes": env.soak_minutes,
            "asks_again": [n for n in asking if not any(n in w for w in env.waves[:1])]}


async def deploy(client: Any, settings: EngineSettings, project: str, environment: str, version: str,
                 who: str, asked: bool = True) -> dict[str, Any]:
    """Start the release's rollout through the environment, wave by wave (workflows/rollout.py); logged. `asked`: a
    person said yes, which covers its first wave; delivery control starts a release no one asked for (gate auto),
    so a first wave whose own gate asks still waits."""
    from engine.models import RolloutInput
    from engine.settings import TASK_QUEUE
    from temporalio.exceptions import WorkflowAlreadyStartedError

    from engine.workflows.rollout import rollout_id
    await asyncio.to_thread(releasable, settings, project, environment)  # GitHub, off the engine's loop
    wid = rollout_id(project, environment)
    try:
        await client.start_workflow("RolloutWorkflow", RolloutInput(project=project, environment=environment,
                                                                     version=version, by=who, yes=1 if asked else 0),
                                    id=wid, task_queue=TASK_QUEUE)
    except WorkflowAlreadyStartedError:
        raise ProductionError(f"a rollout is already going through {environment}: one at a time "
                              "(the Production page shows where it is)") from None
    ops.log_action(settings, who, "production-deploy", f"{project}/{environment}", None, version)
    return {"rollout": wid}


def rollback_preview(settings: EngineSettings, readings: Readings, project: str, key: str) -> dict[str, Any]:
    _, deploy, record = setup(settings, project)
    asks(record, deploy)
    view = product(settings, readings, project)
    v = next((x for x in (view.instances if view else ()) if x.instance.key == key), None)
    if v is None or v.running is None or v.previous is None:
        raise ProductionError(f"{key} has no earlier release to go back to")
    return {"instance": key, "now": v.running.release, "back_to": v.previous.release, "commit": v.previous.version}


def rollback(settings: EngineSettings, readings: Readings, project: str, key: str, who: str) -> dict[str, Any]:
    plan = rollback_preview(settings, readings, project, key)
    root, deploy, record = setup(settings, project)
    url = record.request(root, instance(deploy, key).record_name, plan["commit"], True, who)["url"]
    ops.log_action(settings, who, "production-rollback", f"{project}/{key}", plan["now"], plan["back_to"])
    return {"requested": url, **plan}


def pause(settings: EngineSettings, project: str, key: str, reason: str | None, who: str) -> dict[str, Any]:
    """Pause (a reason) or resume (None) an instance: its record keeps the state, which its deployer reads before
    every rollout; logged."""
    root, deploy, record = setup(settings, project)
    asks(record, deploy)
    inst = instance(deploy, key)
    before = record.paused(root, inst.record_name)
    record.set_paused(root, inst.record_name, reason)
    ops.log_action(settings, who, "production-pause" if reason else "production-resume", f"{project}/{key}",
                   before, reason)
    return {"instance": key, "paused": reason or ""}


def paused_in(settings: EngineSettings, project: str, environment: str) -> dict[str, str]:
    """Each paused instance of the environment (its key → why), read fresh from the record."""
    root, deploy, record = setup(settings, project)
    asks(record, deploy)
    env = next((e for e in deploy.environments if e.name == environment), None)
    if env is None:
        raise ProductionError(f"no environment {environment!r}")
    return {i.key: why for i in env.instances if (why := record.paused(root, i.record_name))}


def resume_environment(settings: EngineSettings, project: str, environment: str, who: str) -> dict[str, Any]:
    """Resume every paused instance of the environment, each logged as its own resume."""
    paused = paused_in(settings, project, environment)
    if not paused:
        raise ProductionError(f"nothing in {environment} is paused")
    for key in paused:
        pause(settings, project, key, None, who)
    return {"environment": environment, "resumed": list(paused)}


async def rollout_run(client: Any, project: str, environment: str) -> Any:
    """The environment's rollout run as a page shows it (models.RolloutProgress): where a running one is, how the
    last one ended; None when it never had one."""
    from temporalio.client import WorkflowExecutionStatus
    from temporalio.service import RPCError, RPCStatusCode

    from engine.models import RolloutProgress
    from engine.workflows.rollout import rollout_id
    handle = client.get_workflow_handle(rollout_id(project, environment), result_type=RolloutProgress)
    quick = timedelta(seconds=5)  # a page waits on this read: never on an engine that is down or a worker that is away
    try:
        desc = await handle.describe(rpc_timeout=quick)
    except RPCError as e:
        if e.status == RPCStatusCode.NOT_FOUND:
            return None
        raise
    if desc.status == WorkflowExecutionStatus.RUNNING:
        return await handle.query("progress", result_type=RolloutProgress, rpc_timeout=quick)
    if desc.status == WorkflowExecutionStatus.COMPLETED:
        return await handle.result(rpc_timeout=quick)  # typed by its handle: result() takes no result_type
    said = {WorkflowExecutionStatus.TERMINATED: "it was stopped by hand on the engine",
            WorkflowExecutionStatus.CANCELED: "it was cancelled",
            WorkflowExecutionStatus.TIMED_OUT: "it ran out of time",
            WorkflowExecutionStatus.FAILED: "the engine failed running it"}.get(desc.status, "it ended")
    version = ""
    try:
        version = (await handle.query("progress", result_type=RolloutProgress, rpc_timeout=quick)).version
    except Exception:  # noqa: BLE001 — the release is extra; what happened is said either way
        pass
    return RolloutProgress(version=version, by="", outcome="stopped", doing="ended", says=said)


async def waits_for_yes(client: Any, project: str, environment: str, wave: int) -> Any:
    """The rollout through the environment, when it waits for a yes to `wave`; else refused, saying so."""
    run = await rollout_run(client, project, environment)
    if run is None or run.outcome != "running" or run.doing != "waiting" or run.wave != wave:
        raise ProductionError(f"no rollout through {environment} waits for a yes to wave {wave}")
    return run


async def approve(client: Any, settings: EngineSettings, project: str, environment: str, wave: int,
                  who: str) -> dict[str, Any]:
    """A person's yes to the wave a rollout waits at; logged."""
    from engine.workflows.rollout import rollout_id
    run = await waits_for_yes(client, project, environment, wave)
    await client.get_workflow_handle(rollout_id(project, environment)).signal("approve", wave)
    ops.log_action(settings, who, "production-approve", f"{project}/{environment}", run.version, f"wave {wave}")
    return {"environment": environment, "wave": wave, "release": run.version}


# ---- the delivery policy: how releases reach each environment (deploy/policy.py), changed by PR ------------------

def policy_preview(settings: EngineSettings, project: str, fields: dict[str, str]) -> dict[str, Any]:
    """What a change to the project's delivery policy would change, against its default branch, before anything is
    written: each change's place, setting, before, after and what it will mean. `was.<field>` fields are what the
    person saw before: refused if the default branch has moved on since (review again)."""
    seen = {k[4:]: v for k, v in fields.items() if k.startswith("was.")}
    fields = {k: v for k, v in fields.items() if not k.startswith("was.")}
    root, _, _ = setup(settings, project)
    cfg = config_mod.load_committed(root)
    try:
        _, changes = deploy_write.apply(config_mod.text_at(root, f"origin/{cfg.default_branch}") or "", fields)
    except deploy_settings.DeploySettingsError as e:
        raise ProductionError(str(e)) from None
    if not changes:
        raise ProductionError("nothing to change: the form matches the project's [deploy]")
    moved = [c.field for c in changes if c.field in seen and seen[c.field] != str(c.before)]
    if moved:
        raise ProductionError(f"{', '.join(moved)} changed on the default branch since you reviewed it: review again")
    return {"changes": [c.words() for c in changes],
            "applies": "once its PR merges: delivery reads the default branch"}


def policy_save(settings: EngineSettings, project: str, fields: dict[str, str], who: str) -> dict[str, str]:
    """The change as one PR off the default branch (only `.factory.toml` changes); logged with each setting's before
    and after."""
    shown = policy_preview(settings, project, fields)
    root, _, _ = setup(settings, project)
    cfg = config_mod.load_committed(root)

    asked = {k: v for k, v in fields.items() if not k.startswith("was.")}

    def change(tree: Path) -> tuple[list[str], str, str]:
        path = tree / config_mod.CONFIG_NAME
        text, changes = deploy_write.apply(path.read_text(), asked)
        path.write_text(text)
        said = [c.words() for c in changes]
        lines = "\n".join(f"- **{w['where']} · {w['setting']}:** {w['before']} → {w['after']}"
                          + (f" ({w['means']})" if w["means"] else "") for w in said)
        title = (f"deploy({said[0]['where']}): {said[0]['setting'].lower()} → {said[0]['after'].lower()}"
                 if len(said) == 1 else f"deploy: {len(said)} changes to the delivery policy")
        body = (f"Changes how releases reach {identity.label(project)}'s environments, from the Factory Desk:\n\n"
                f"{lines}\n\nOnly `.factory.toml` changes. Delivery reads the default branch, so it applies once "
                "this merges.")
        return [config_mod.CONFIG_NAME], title, body

    try:
        made: dict[str, str] = dict(factory_flow.publish_change(cfg, "factory/deploy-policy", change))
    except (deploy_settings.DeploySettingsError, factory_flow.FlowError) as e:
        raise ProductionError(str(e)) from None
    ops.log_action(settings, who, "production-settings", project,
                   [[c["where"], c["setting"], c["before"], c["after"]] for c in shown["changes"]], {"pr": made["url"]})
    return made
