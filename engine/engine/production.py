"""Production as the faces show it: every product's environments and instances, each with its rollouts from its
record and its health from its probe, as readings (their source and age) (docs/designs/deployments.md §5).

The factory engine's own builds are a record too (`factory-engine`): the factory's release is the build the engine
runs (D-4), so solo shows on the same page the same way.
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
from engine.factory import (config as config_mod, deploy_health, deploy_inventory, deploy_policy, deploy_model,
                            deploy_records, deploy_releases, deploy_settings, deploy_write, identity,
                            install, merge_settings)
from engine.readings import Reading, Readings
from engine.recorded import recorded
from engine.settings import EngineSettings


RECORDS: dict[str, Any] = deploy_records.RECORDS  # every record by name (sfactory/deploy/records.py)


@dataclass(frozen=True)
class InstanceView:
    instance: Any  # deploy_settings.Instance
    rollouts: Reading[Any]  # list[Rollout], newest first
    health: Reading[Any] | None  # Health; None when its [deploy] names no probe
    paused: Reading[Any] | None = None  # the reason it is paused ("" when it isn't); None: its record has no pause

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
    """A flow a person may run on an environment (a catalog action on an environment, or a flow of the project's
    with a manual trigger `on = "environment"` that takes it), as the Production page offers it: what it is, what
    it does, how its last run here ended and when, whether it runs agents and touches production, and how to start
    it (its action, through the act confirm page) or why it can't start now."""

    name: str
    does: str
    action: str  # the catalog action that starts it
    flow: str  # the flow it runs
    last_run: str = ""  # its last run on this environment (the run log's id); "" never ran
    last_result: str = ""  # how that run ended (the run log's result: ok, failed…); "" while it runs
    last_at: str = ""  # ISO time it ended, or started while it runs
    last_says: str = ""  # why it didn't start, when it was refused at its start (result skipped)
    runs_agents: bool = False
    touches_production: bool = False
    refused: str = ""  # why it can't start now, in words; "" when it can
    waits_for_spend: bool = False  # it runs agents and the spend switch is off: it starts, and its agents wait
    running_run: str = ""  # the open run that keeps it back (its id: a page links it), with its flow and name
    running_flow: str = ""
    running_name: str = ""
    running_since: str = ""


RUN_ACTION = "environment.run"  # the catalog action that starts any flow on an environment (its Start…)


def environment_flows(settings: EngineSettings, readings: Readings, root: Path, project: str,
                      environment: str) -> Reading[tuple[EnvironmentFlow, ...]]:
    """The flows a person may run on an environment, kept as a reading: read behind the page (it never waits for
    them), and a read that fails is said, never a page that fails."""
    return readings.ask("environment.flows", (project, environment),
                        partial(flows_on, settings, root, project, environment))


def flows_on(settings: EngineSettings, root: Path, project: str, environment: str) -> tuple[EnvironmentFlow, ...]:
    """Every catalog action on an environment whose flow takes this one, then every flow of the project's that a
    person may run on it (a manual trigger on an environment whose filter lets it in) and no action names, each
    checked as its start would be (actions.plan): generic, so a new flow on an environment shows with no change
    here."""
    from engine import actions
    from engine.activities import flows as flow_acts
    from engine.factory import runlog as factory_runlog
    from engine.factory import targets as factory_targets
    from engine.models import FlowRef

    env = factory_targets.ENVIRONMENT.key
    with flow_acts.merged(FlowRef(repo=str(root), project_id=project, process="")) as merged:
        on_env = [a for a, spec in merged.catalog.actions.items() if spec.get("on") == env and a != RUN_ACTION]
        processes = dict(merged.processes)

    def takes(flow: str) -> bool:
        return flow in processes and factory_targets.takes(processes[flow], env, environment)

    def row(plan: Any, name: str, does: str) -> EnvironmentFlow:
        ran = [r for r in factory_runlog.runs(project, plan.flow) if r.target == env and r.subject == environment]
        last = ran[-1] if ran else None
        return EnvironmentFlow(
            name=name, does=does, action=plan.action, flow=plan.flow, last_run=last.id if last else "",
            last_result=(last.result or "") if last else "",
            last_at=((last.ended or last.started) if last else ""), last_says=last.says if last else "",
            runs_agents=plan.spends, touches_production=bool(plan.production), refused=plan.refused,
            waits_for_spend=plan.held_for_spend, running_run=plan.running.id if plan.running else "",
            running_flow=plan.running.process if plan.running else "", running_name=plan.running_name,
            running_since=plan.running.started if plan.running else "")

    rows, named = [], set()
    for action in on_env:
        plan = actions.plan(settings, project, action, environment)
        if takes(plan.flow):
            rows.append(row(plan, plan.action_name, plan.does[:1].upper() + plan.does[1:]))
            named.add(plan.flow)
    for flow, process in sorted(processes.items()):
        if flow in named or not takes(flow):
            continue
        plan = actions.plan(settings, project, RUN_ACTION, environment, flow)
        does = str(process.get("description", "")).split(". ")[0].rstrip(".")
        rows.append(row(plan, str(process.get("name", flow)), does))
    return tuple(rows)


@dataclass(frozen=True)
class ProductView:
    project: str
    label: str
    deploy: Any  # deploy_settings.DeploySettings
    instances: tuple[InstanceView, ...] = ()
    problem: str = ""  # why its [deploy] can't be read
    rollouts: dict[str, Reading[Any]] = field(default_factory=dict)  # environment → its rollout run (models.RolloutProgress), or None
    releases: Reading[Any] | None = None  # what can ship, newest first (deploy/releases.py); None: its record has no pause
    ci_gate: str = ""  # the CI job a release must pass ([ci] gate; "" = every check)
    next: tuple[Any, ...] = ()  # each environment's next release (delivery.Next), in order
    flows: dict[str, Reading[Any]] = field(default_factory=dict)  # environment → the flows run on it (EnvironmentFlow)
    inventory: Reading[Any] | None = None  # the instances that joined, from the record (deploy/inventory.py)
    silent: tuple[Any, ...] = ()  # instances not seen within their environment's silent_after_minutes: none ships there

    @property
    def short(self) -> list[str]:
        """Environments with fewer instances than their floor, in words (a finding)."""
        found: list[str] = deploy_inventory.short(self.deploy, [v.instance for v in self.instances])
        return found

    def environment(self, name: str) -> list[InstanceView]:
        return [i for i in self.instances if i.instance.environment == name]


@dataclass(frozen=True)
class Production:
    products: tuple[ProductView, ...] = ()
    undeclared: tuple[str, ...] = field(default_factory=tuple)  # projects with no [deploy]: nothing to show yet


def read(settings: EngineSettings, readings: Readings, runs: Callable[[str, str], Any] | None = None,
         only: Callable[[str, Any], bool] | None = None, flows: bool = True) -> Production:
    """Every project's production, as its default branch declares it; each read kept and refreshed (readings).
    `runs(project, environment)`: an environment's rollout run (rollout_run, on the engine), for a record that takes
    requests; with it, each environment's next release is decided (delivery.decide), which needs its runs. `only`:
    the projects to read, by their id and [deploy] (the others are read for nothing). `flows`: each environment's
    flows too (a page's; the engine's own turns need none)."""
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
        inv = readings.get("deploy.inventory", project,
                           partial(deploy_inventory.instances, deploy, root, record, with_silent=True))
        views = []
        for inst in [i for i in inv.value or [] if not i.silent]:
            rollouts = readings.get("deploy.record", (project, inst.record_name), partial(record.rollouts, root, inst.record_name, 8))
            health = (readings.get("instance.health", (project, inst.key), partial(deploy_health.probe, inst.health))
                      if inst.health else None)
            paused = (readings.get("deploy.paused", (project, inst.record_name),
                                   partial(lambda r, n: record.paused(r, n) or "", root, inst.record_name))
                      if "pause" in record.can else None)
            views.append(InstanceView(inst, rollouts, health, paused))
        runs_of = ({env.name: readings.get("rollout.run", (project, env.name), partial(runs, project, env.name))
                    for env in deploy.environments} if runs and "request" in record.can else {})
        releases = (readings.get("deploy.releases", project, partial(deploy_releases.SOURCES[deploy.release], root,
                                                                     repo.cfg.default_branch, merge_settings.policy(repo.cfg)))
                    if "request" in record.can else None)
        on = ({env.name: environment_flows(settings, readings, root, project, env.name) for env in deploy.environments}
              if flows else {})
        view = ProductView(project, identity.label(project), deploy, tuple(views), rollouts=runs_of,
                           releases=releases, ci_gate=repo.cfg.ci.gate, flows=on, inventory=inv,
                           silent=tuple(i for i in inv.value or [] if i.silent))
        products.append(replace(view, next=tuple(delivery.decide(view))) if runs or "request" not in record.can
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


def instance(root: Path, deploy: Any, record: Any, key: str) -> Any:
    """A live instance by its key (`<environment>/<instance>`), read fresh from the record."""
    env_name, _, name = key.partition("/")
    env = deploy.environment(env_name)
    entry = record.entry(root, deploy_settings.record_name(env_name, name)) if env and name else None
    if env is None or entry is None or entry.retired:
        raise ProductionError(f"no instance {key!r} (environment/instance, as the Production page names it)")
    return deploy_inventory.resolve(env, entry)


def live(root: Path, deploy: Any, record: Any, environment: str) -> list[Any]:
    """The environment's instances that answer, read fresh from the record: a silent one is skipped by rollouts,
    pauses and resumes (the Desk offers to retire it)."""
    found: list[Any] = deploy_inventory.instances(deploy, root, record, environment)
    return found


def rollout_plan(settings: EngineSettings, project: str, environment: str) -> Any:
    """The environment's waves (each instance's gate) and soak, from the merged [deploy] and the record's instances,
    read once with the request (`releasable`'s one read): the rollout keeps it for its life. ProductionError when the
    release may not go or the plan can't be read: no request is made (delivery's next turn, or the person, asks
    again)."""
    from engine.models import RolloutPlan, RolloutWave
    env, instances = _releasable(settings, project, environment)
    waves = deploy_settings.waves(env, instances)
    return RolloutPlan(waves=[RolloutWave(instances=[i.key for i in wave],
                                          asks=not all(deploy_policy.alone(i.gate) for i in wave)) for wave in waves],
                       soak_minutes=env.soak_minutes)


def asks(record: Any, deploy: Any, capability: str = "request") -> None:
    """Refused (ProductionError) unless the record can do it (`can`, sfactory/deploy/records.py): the factory
    engine's own record takes a request but has no pause."""
    if capability not in record.can:
        raise ProductionError(f"its record ({deploy.record}) can't {deploy_records.CAPABILITIES[capability]}: it "
                              "deploys another way")


def releasable(settings: EngineSettings, project: str, environment: str) -> Any:
    """The environment a release may go into: its deployer takes requests and no instance of it is paused, read
    fresh from the record (a kept reading may be a minute old). Else refused, saying why."""
    return _releasable(settings, project, environment)[0]


def _releasable(settings: EngineSettings, project: str, environment: str) -> tuple[Any, list[Any]]:
    """(the environment, its live instances), read fresh: refused (ProductionError) as `releasable` says."""
    root, deploy, record = setup(settings, project)
    asks(record, deploy)
    env = deploy.environment(environment)
    if env is None:
        raise ProductionError(f"no environment {environment!r}")
    try:
        instances = live(root, deploy, record, environment)
    except Exception as e:  # noqa: BLE001 — GitHub, the record, a network: said, and asked again next time
        raise ProductionError(f"{environment}'s plan can't be read: {e}") from None
    if not instances:
        raise ProductionError(f"{environment} has no instances: `factory machine setup` on a machine joins one")
    paused = {i.key: why for i in instances if (why := record.paused(root, i.record_name))}
    if paused:
        raise ProductionError("paused, so its deployer would act on nothing: "
                              + "; ".join(f"{k} ({why})" for k, why in paused.items()) + ". Resume it first.")
    return env, instances


def deploy_preview(settings: EngineSettings, readings: Readings, project: str, environment: str,
                   version: str) -> dict[str, Any]:
    env = releasable(settings, project, environment)
    root, deploy, record = setup(settings, project)
    view = product(settings, readings, project)
    views = [v for v in (view.instances if view else ()) if v.instance.environment == environment]
    waves = deploy_settings.waves(env, live(root, deploy, record, environment))
    asking = [i.name for w in waves[1:] for i in w if not deploy_policy.alone(i.gate)]
    return {"environment": environment, "release": version,
            "now": {v.instance.key: (v.running.release if v.running else "nothing") for v in views},
            "waves": [[i.name for i in w] for w in waves], "soak_minutes": env.soak_minutes,
            "asks_again": asking}


async def deploy(client: Any, settings: EngineSettings, project: str, environment: str, version: str,
                 who: str, asked: bool = True) -> dict[str, Any]:
    """Start the release's rollout through the environment, wave by wave (workflows/rollout.py); logged. `asked`: a
    person said yes, which covers its first wave; delivery control starts a release no one asked for (gate auto),
    so a first wave whose own gate asks still waits."""
    from engine.models import RolloutInput
    from engine.settings import TASK_QUEUE
    from temporalio.exceptions import WorkflowAlreadyStartedError

    from engine.workflows.rollout import rollout_id
    plan = await asyncio.to_thread(rollout_plan, settings, project, environment)  # GitHub, off the engine's loop
    wid = rollout_id(project, environment)
    try:
        await client.start_workflow("RolloutWorkflow", RolloutInput(project=project, environment=environment,
                                                                     version=version, by=who, plan=plan,
                                                                     yes=1 if asked else 0),
                                    id=wid, task_queue=TASK_QUEUE)
    except WorkflowAlreadyStartedError:
        raise ProductionError(f"a rollout is already going through {environment}: one at a time "
                              "(the Production page shows where it is)") from None
    ops.log_action(settings, who, "production-deploy", f"{project}/{environment}", None, version)
    await recorded(partial(_moved_on, client, project, environment, "planning", 0), client, wid)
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
    url = record.request(root, instance(root, deploy, record, key).record_name, plan["commit"], True, who)["url"]
    ops.log_action(settings, who, "production-rollback", f"{project}/{key}", plan["now"], plan["back_to"])
    return {"requested": url, **plan}


def retire(settings: EngineSettings, project: str, key: str, who: str) -> dict[str, Any]:
    """Retire an instance from the record, from here: its machine is gone (it is silent, or a person knows). It is
    paused first, so nothing ships there if its machine comes back; its history stays; a machine may join under its
    name again. Logged."""
    root, deploy, record = setup(settings, project)
    asks(record, deploy, "join")
    env_name, _, name = key.partition("/")
    try:
        record.set_paused(root, deploy_settings.record_name(env_name, name), f"retired by {who}")
        gone = deploy_inventory.retire(root, record, env_name, name, "", anyway=True)
    except deploy_inventory.InventoryError as e:
        raise ProductionError(str(e)) from None
    if gone is None:
        raise ProductionError(f"no instance {key!r} to retire")
    ops.log_action(settings, who, "production-retire", f"{project}/{key}", None, "retired")
    return {"instance": key, "retired": True}


def pause(settings: EngineSettings, project: str, key: str, reason: str | None, who: str) -> dict[str, Any]:
    """Pause (a reason) or resume (None) an instance: its record keeps the state, which its deployer reads before
    every rollout; logged."""
    root, deploy, record = setup(settings, project)
    asks(record, deploy, "pause")
    inst = instance(root, deploy, record, key)
    before = record.paused(root, inst.record_name)
    record.set_paused(root, inst.record_name, reason)
    ops.log_action(settings, who, "production-pause" if reason else "production-resume", f"{project}/{key}",
                   before, reason)
    return {"instance": key, "paused": reason or ""}


def paused_in(settings: EngineSettings, project: str, environment: str) -> dict[str, str]:
    """Each paused instance of the environment (its key → why), read fresh from the record."""
    root, deploy, record = setup(settings, project)
    asks(record, deploy, "pause")
    if deploy.environment(environment) is None:
        raise ProductionError(f"no environment {environment!r}")
    return {i.key: why for i in live(root, deploy, record, environment) if (why := record.paused(root, i.record_name))}


def resume_environment(settings: EngineSettings, project: str, environment: str, who: str) -> dict[str, Any]:
    """Resume every paused instance of the environment, each logged as its own resume."""
    paused = paused_in(settings, project, environment)
    if not paused:
        raise ProductionError(f"nothing in {environment} is paused")
    for key in paused:
        pause(settings, project, key, None, who)
    return {"environment": environment, "resumed": list(paused)}


def pause_environment(settings: EngineSettings, project: str, environment: str, reason: str,
                      who: str) -> dict[str, Any]:
    """Pause every instance of the environment not paused yet, each logged as its own pause."""
    root, deploy, record = setup(settings, project)
    asks(record, deploy, "pause")
    if deploy.environment(environment) is None:
        raise ProductionError(f"no environment {environment!r}")
    already = paused_in(settings, project, environment)
    instances = live(root, deploy, record, environment)
    for inst in instances:
        if inst.key not in already:
            pause(settings, project, inst.key, reason, who)
    return {"environment": environment, "paused": [i.key for i in instances if i.key not in already],
            "already": list(already)}


# ---- in a flow: the production blocks (factory:production-*), on the same functions as the page's buttons -----------

def step_act(settings: EngineSettings, project: str, environment: str, act: str, given: dict[str, str], who: str,
             roll_out: Callable[[str], dict[str, Any]]) -> tuple[bool, str]:
    """What a production block does in a flow run, on its environment: `pause`, `resume` (every instance, or the one
    its `instance` input names) or `request` (its `release`, rolled out wave by wave through `roll_out`, which runs
    `deploy` on the engine). The same functions as the Production page's Pause, Resume and Release, logged the same
    way with `who`. (ok, what it did or why not, in words.) The safety rule was checked before (flow.execute)."""
    one = given.get("instance", "").strip()
    key = (one if "/" in one else f"{environment}/{one}") if one else ""
    try:
        if act == "pause":
            reason = given.get("reason", "").strip() or f"paused by {who}"
            if key:
                pause(settings, project, key, reason, who)
                return True, f"Paused releases into {key}: {reason}"
            done = pause_environment(settings, project, environment, reason, who)
            return True, (f"Paused releases into {environment} ({', '.join(done['paused'])}): {reason}"
                          if done["paused"] else f"Releases into {environment} were already paused")
        if act == "resume":
            if key:
                pause(settings, project, key, None, who)
                return True, f"Resumed releases into {key}"
            try:
                done = resume_environment(settings, project, environment, who)
            except ProductionError as e:
                if paused_in(settings, project, environment):
                    raise
                return True, f"Nothing in {environment} was paused ({e})"
            return True, f"Resumed releases into {environment} ({', '.join(done['resumed'])})"
        if act == "request":
            release = given.get("release", "").strip()
            if not release:
                return False, "no release to ask for: give the step's `release` input (a commit or a tag)"
            made = roll_out(release)
            return True, f"Asked for {release} through {environment}, wave by wave (rollout {made['rollout']})"
        return False, f"`{act}` is not something a production block does"
    except ProductionError as e:
        return False, str(e)
    except Exception as e:  # noqa: BLE001 — the record (GitHub) failed: the step fails, saying how; never retried
        return False, f"the deploy record failed: {str(e)[:300] or type(e).__name__}"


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


async def _moved_on(client: Any, project: str, environment: str, doing: str, wave: int) -> bool:
    """The rollout went on from `doing` (at `wave`, when one is named): the worker took the start or the yes. A read
    that fails is not yet seen."""
    try:
        run = await rollout_run(client, project, environment)
    except Exception:  # noqa: BLE001 — the engine is slow to answer: the wait looks again, bounded
        return False
    return run is not None and (run.outcome != "running" or run.doing != doing or bool(wave) and run.wave != wave)


async def approve(client: Any, settings: EngineSettings, project: str, environment: str, wave: int,
                  who: str) -> dict[str, Any]:
    """A person's yes to the wave a rollout waits at; logged."""
    from engine.workflows.rollout import rollout_id
    run = await waits_for_yes(client, project, environment, wave)
    await client.get_workflow_handle(rollout_id(project, environment)).signal("approve", wave)
    ops.log_action(settings, who, "production-approve", f"{project}/{environment}", run.version, f"wave {wave}")
    await recorded(partial(_moved_on, client, project, environment, "waiting", wave), client,
                   rollout_id(project, environment))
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


async def policy_save(client: Any, settings: EngineSettings, project: str, fields: dict[str, str], who: str,
                      person: bool = True) -> dict[str, str]:
    """The change as one PR off the default branch (only `.factory.toml` changes), checked here as its preview was, then
    opened by the settings.change flow (engine/settings_change.py); logged with each setting's before and after."""
    from engine import settings_change  # it starts an action: engine/actions.py reads ops, which reads this module

    shown = await asyncio.to_thread(policy_preview, settings, project, fields)
    asked = {k: v for k, v in fields.items() if not k.startswith("was.")}
    try:
        made = await settings_change.change(client, settings, project, "deploy-policy", "", asked, who, person)
    except ops.OpError as e:
        raise ProductionError(str(e)) from None
    ops.log_action(settings, who, "production-settings", project,
                   [[c["where"], c["setting"], c["before"], c["after"]] for c in shown["changes"]],
                   {"pr": made["url"], "workflow": made["workflow"]})
    return made
