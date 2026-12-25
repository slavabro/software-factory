"""A part's steps, in the factory's order (docs/designs/machines.md §3): the generic ones (tools, the checkout and
its secrets, production's pause on the record, this machine's record) and each piece's, from its kind."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import config as config_mod
from .. import engine, gh
from ..deploy import health as deploy_health
from ..deploy import inventory as deploy_inventory
from ..deploy import model as deploy_model
from ..deploy import records
from ..deploy import releases as deploy_releases
from ..merge import settings as merge_settings
from ..deploy import settings as deploy_settings
from ..deploy.settings import Place
from . import record
from . import secrets as secrets_mod
from . import settings as machine_settings
from . import tools as tools_mod
from .core import FACTORY, SETUP, TEARDOWN, Host, MachineError, Part, Piece, Step, StepFailed, must, ordered
from .kinds import KINDS
from .kinds.factory import CONTROL_PLANE, MEMBER, installed_role
from .settings import RoleSettings


@dataclass
class Options:
    role: str = ""  # the factory part: control-plane | member
    join: str = ""
    machine_as: str = ""
    code: str = ""
    checkout: str = ""  # one project part's checkout, overriding its config and this machine's record
    resume: bool = True  # setup: lift production's pause at the end
    instance: str = ""  # production: the instance to join or leave (default: the machine's id)
    labels: tuple[str, ...] = ()  # production: the instance's labels (its groups' policy, wave selectors)
    url: str = ""  # production: its address, when the environment's template doesn't fit this machine
    take: bool = False  # setup: take the instance from a holder that is gone
    retire_only: bool = False  # teardown: only retire the instance on the record (its machine is gone)


def backups_root(machine: str) -> Path:
    return engine.backups_dir() / f"machine-{machine}-{time.strftime('%Y%m%d-%H%M%S')}"


def build(direction: str, part_id: str, host: Host, opts: Options, backups: Path) -> tuple[Part, list[Step]]:
    machine = opts.machine_as or engine.machine_id()  # joining as another id: the parts after it are set up as that
    if part_id == FACTORY:
        return _factory(direction, host, opts, machine, backups)
    return _project(direction, part_id, host, opts, machine, backups)


def _factory(direction: str, host: Host, opts: Options, machine: str, backups: Path) -> tuple[Part, list[Step]]:
    hosted = record.find(FACTORY)
    role = opts.role or (hosted.role if hosted else "") or installed_role()
    if not role and direction == SETUP:
        role = MEMBER if opts.join else CONTROL_PLANE  # joining names a control plane; else this machine is one
    if not role:
        raise MachineError("the factory is not installed on this machine")
    raw = {"role": role, "url": opts.join, "as": opts.machine_as, "code": opts.code}
    piece = Piece(FACTORY, FACTORY, KINDS[FACTORY].parse(raw, "the factory part", {}))
    part = Part(FACTORY, None, backups / FACTORY, opts.machine_as or machine, [piece], options={"role": role})
    steps = KINDS[FACTORY].steps(piece, direction, part, host)
    if direction == SETUP:
        steps.append(tools_mod.step(["git", "gh"] + (["docker"] if role == CONTROL_PLANE else []),
                                    machine_settings.catalog()))
        steps.append(Step("record", f"this machine hosts the factory ({role})",
                          lambda h: record.add(record.Hosted(FACTORY, role=role))))
    else:
        steps.append(Step("forget", "this machine no longer hosts the factory", lambda h: record.remove(FACTORY)))
    return part, ordered(steps, direction)


def _project(direction: str, part_id: str, host: Host, opts: Options, machine: str,
             backups: Path) -> tuple[Part, list[Step]]:
    project, role = part_id.rsplit(":", 1)
    hosted = record.find(part_id)
    written = opts.checkout or (hosted.checkout if hosted else "")
    if direction == TEARDOWN and not written:
        written = _usual_checkout(project, role)
    cfg = _config(project, Path(written).expanduser() if written else None, direction)
    settings: RoleSettings | None = cfg.machine.roles.get(role)
    if settings is None:
        raise MachineError(f"{project} has no [machine.{role}] in its .factory.toml")
    checkout = Path(written or settings.checkout).expanduser()
    part = Part(part_id, checkout, backups / part_id.replace("/", "~").replace(":", "-"), machine,
                list(settings.pieces), settings.skip)
    joins = role == "production" and cfg.deploy.declared and "join" in _record(cfg).can
    steps: list[Step] = []
    pieces = part.pieces if direction == SETUP else list(reversed(part.pieces))
    here = machine_settings.local()
    catalog, store = machine_settings.catalog(cfg.machine, here), machine_settings.store(cfg.machine, here)
    store_tools = store.tools() if store and settings.secrets else []
    if direction == SETUP:
        steps.append(tools_mod.step(["git", "gh", *settings.requires, *store_tools], catalog))
        steps.append(Step("check", "gh is logged in", _gh_login))
        steps.append(Step("checkout", f"{project} is checked out at {engine.home_form(checkout)}",
                          _clone(project, checkout)))
        if settings.secrets:
            steps.append(secrets_mod.fetch(part, settings.secrets, store))
        if joins:
            steps += _join_steps(cfg, project, checkout, machine, opts)
    held = _held(cfg, project, checkout, machine, opts) if joins and direction == TEARDOWN else None
    if held is not None and "pause" not in part.skip:
        steps.append(Step("pause", f"pause deploys of {held.key} on the record", _pause(cfg, project, checkout, held,
                                                                                       f"leaving {machine}")))
    if direction == TEARDOWN and store and settings.secrets and not opts.retire_only:
        steps.append(secrets_mod.keep(part, settings.secrets, store,
                                      lambda h: tools_mod.ensure(store_tools, catalog, h)))
    if not opts.retire_only:
        for piece in pieces:
            steps += KINDS[piece.kind].steps(piece, direction, part, host)
    if direction == SETUP:
        if joins and opts.resume and "resume" not in part.skip:
            steps.append(Step("resume", f"resume deploys of {cfg.deploy.environments[0].name}/"
                              f"{opts.instance or machine} on the record",
                              _pause(cfg, project, checkout, None, None, opts.instance or machine)))
        steps.append(Step("record", f"this machine hosts {part_id} at {engine.home_form(checkout)}",
                          lambda h: record.add(record.Hosted(part_id, engine.home_form(checkout)))))
        if role == "dev":
            steps.append(Step("record", "the engine, when it runs here, runs the project's flows from this checkout",
                              _engine_repo("add", checkout)))
    else:
        if held is not None:
            steps.append(Step("retire", f"retire {held.key} on the record (its history stays; nothing ships to it)",
                              _retire(cfg, project, checkout, held, machine, opts.retire_only)))
        if role == "dev" and not opts.retire_only:
            steps.append(Step("forget", "the engine, when it runs here, no longer runs flows from this checkout",
                              _engine_repo("remove", checkout)))
        if not opts.retire_only:
            steps.append(Step("forget", f"this machine no longer hosts {part_id}", lambda h: record.remove(part_id)))
    return part, [s for s in ordered(steps, direction) if s.stage not in part.skip]


def _record(cfg: config_mod.Config) -> Any:
    return records.RECORDS[cfg.deploy.record]


@contextlib.contextmanager
def _repo(project: str):
    """gh fills `{owner}/{repo}` from GH_REPO: the record is reached before a checkout exists, or from anywhere."""
    before = os.environ.get("GH_REPO")
    os.environ["GH_REPO"] = project
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("GH_REPO", None)
        else:
            os.environ["GH_REPO"] = before


def _env(cfg: config_mod.Config) -> Any:
    """The environment a machine joins: the first in `order` (the one releases land on first); a project whose
    machines join a later one names it in [machine.production] (not yet: one environment per role today)."""
    return cfg.deploy.environments[0]


def _join_steps(cfg: config_mod.Config, project: str, checkout: Path, machine: str, opts: Options) -> list[Step]:
    """Read now, so a refusal comes before anything is cloned or started: the place, the floor and the hold."""
    env, rec = _env(cfg), _record(cfg)
    name = opts.instance or machine
    place = Place("machine", {"machine": machine})
    if not env.admits(place):
        rules = ", ".join(p.kind + "".join(f" {k}={v}" for k, v in p.where.items()) for p in env.places)
        raise MachineError(f"{project}'s {env.name} admits instances from {rules}, not machine {machine}")
    with _repo(project):
        try:
            current = rec.entry(Path.home(), deploy_settings.record_name(env.name, name))
        except gh.GhError as e:
            raise MachineError(f"can't read {project}'s instances from its record: {e}") from None
    held = current is not None and not current.retired
    if held and current.holder != machine and not opts.take:
        raise MachineError(f"{current.key} is held by {current.holder} since {current.since}: tear it down there "
                           f"first, or --take it when that machine is gone (or join another: --instance NAME)")
    says = (f"keep holding {env.name}/{name}" if held and current.holder == machine else
            f"take {env.name}/{name} from {current.holder} (only if it doesn't answer healthy)" if held else
            f"join {env.name} as instance {name}" + (" again" if current else ""))
    labels = tuple(opts.labels) if opts.labels else None
    return [Step("checkout", f"start on the release {env.name}'s other instances run (else the newest that passed "
                             "CI)", _start_release(cfg, project, checkout, env, name)),
            Step("join", says + (f", labels {', '.join(labels)}" if labels else "") + "; joins paused",
                 _join(cfg, project, checkout, env, name, place, machine, labels, opts))]


def _start_release(cfg: config_mod.Config, project: str, checkout: Path, env: Any, name: str):
    def run(host: Host) -> None:
        rec = _record(cfg)
        version = ""
        try:
            others = [i for i in deploy_inventory.instances(cfg.deploy, checkout, rec, env.name) if i.name != name]
            running = [r.version for i in others if (r := deploy_model.running(rec.rollouts(checkout, i.record_name, deploy_model.through_running)))]
            if running:
                version = max(set(running), key=running.count)
            elif cfg.deploy.environments and env.name == cfg.deploy.environments[0].name:
                newest = [r for r in deploy_releases.SOURCES[cfg.deploy.release](checkout, cfg.default_branch,
                                                                                   merge_settings.policy(cfg)) if r.ci == "passed"]
                version = newest[0].version if newest else ""
        except gh.GhError as e:
            raise StepFailed(f"can't read which release {env.name} runs: {e}") from None
        if not version:
            print(f"    no release found: it starts on {cfg.default_branch} as cloned, and delivery brings it forward")
            return
        must(host.run(["git", "fetch", "--quiet", "origin"], cwd=checkout), "git fetch")
        must(host.run(["git", "checkout", "--quiet", "--detach", version], cwd=checkout), f"git checkout {version[:12]}")
        print(f"    on {version[:12]}")
    return run


def _join(cfg: config_mod.Config, project: str, checkout: Path, env: Any, name: str, place: Place, machine: str,
          labels: tuple[str, ...] | None, opts: Options):
    def run(host: Host) -> None:
        rec = _record(cfg)

        def alive(inst: Any) -> bool:
            return inst.health is not None and deploy_health.probe(inst.health).state == "healthy"
        try:
            entry = deploy_inventory.join(cfg.deploy, checkout, rec, env.name, name, place, machine, labels, opts.url,
                                          opts.take, alive)
            rec.set_paused(checkout, entry.record_name, f"joining from {machine}: setup resumes it when it is up")
        except deploy_inventory.InventoryError as e:
            raise StepFailed(str(e)) from None
        except gh.GhError as e:
            raise StepFailed(f"the record refused: {e}") from None
        inst = deploy_inventory.resolve(env, entry)
        (checkout / deploy_inventory.INSTANCE_FILE).write_text(
            json.dumps(deploy_inventory.contract(inst, machine), indent=2) + "\n")
        exclude = checkout / ".git" / "info" / "exclude"
        if exclude.parent.is_dir():
            lines = exclude.read_text().splitlines() if exclude.exists() else []
            if deploy_inventory.INSTANCE_FILE not in lines:
                exclude.write_text("\n".join(lines + [deploy_inventory.INSTANCE_FILE]) + "\n")
        print(f"    {entry.key}: generation {entry.generation}" + (f", address {inst.url}" if inst.url else ""))
    return run


def _held(cfg: config_mod.Config, project: str, checkout: Path, machine: str, opts: Options) -> Any:
    """The instance this teardown leaves: the one named (--instance), else the one the checkout's contract file says,
    else none (a part set up before instances joined, which the record doesn't know)."""
    env = _env(cfg)
    name = opts.instance
    if not name:
        try:
            name = str(json.loads((checkout / deploy_inventory.INSTANCE_FILE).read_text()).get("instance", ""))
        except (OSError, ValueError):
            return None
    with _repo(project):
        try:
            entry = _record(cfg).entry(Path.home(), deploy_settings.record_name(env.name, name))
        except gh.GhError as e:
            raise MachineError(f"can't read {project}'s instances from its record: {e}") from None
    if entry is None or entry.retired:
        return None
    if entry.holder != machine and not opts.retire_only:
        raise MachineError(f"{entry.key} is held by {entry.holder}, not this machine ({machine}): tear it down there, "
                           "or --retire-only it from here once that machine is gone")
    return entry


def _pause(cfg: config_mod.Config, project: str, checkout: Path, held: Any, reason: str | None, name: str = ""):
    rec = _record(cfg)

    def run(host: Host) -> None:
        rn = held.record_name if held is not None else deploy_settings.record_name(_env(cfg).name, name)
        with _repo(project):
            try:
                rec.set_paused(Path.home(), rn, reason)
            except gh.GhError as e:
                raise StepFailed(f"the record refused: {e}") from None
    return run


def _retire(cfg: config_mod.Config, project: str, checkout: Path, held: Any, machine: str, anyway: bool):
    def run(host: Host) -> None:
        with _repo(project):
            try:
                deploy_inventory.retire(Path.home(), _record(cfg), held.environment, held.instance, machine, anyway)
            except (deploy_inventory.InventoryError, gh.GhError) as e:
                raise StepFailed(str(e)) from None
        contract = checkout / deploy_inventory.INSTANCE_FILE
        if contract.exists() and not anyway:
            contract.unlink()
    return run


def _config(project: str, checkout: Path | None, direction: str) -> config_mod.Config:
    """Setup reads what is merged on the default branch (a checkout here may lag, as a deploy clone does); teardown
    reads the checkout this machine runs."""
    if direction == TEARDOWN and checkout is not None and checkout.is_dir():
        return config_mod.load(checkout, project)
    if direction == TEARDOWN:
        raise MachineError(f"no checkout of {project} at {checkout} (--checkout PATH names where it is)"
                           if checkout else f"this machine does not host {project} (factory machine show)")
    return config_mod.parse(Path(checkout or "."), remote_config(project), Path(f"{project}:{config_mod.CONFIG_NAME}"),
                            project)


def _usual_checkout(project: str, role: str) -> str:
    """A part this machine has no record of (set up by hand) is left from where its config puts it, when it is there."""
    cfg = config_mod.parse(Path("."), remote_config(project), Path(f"{project}:{config_mod.CONFIG_NAME}"), project)
    settings = cfg.machine.roles.get(role)
    if settings is None:
        raise MachineError(f"{project} has no [machine.{role}] in its .factory.toml")
    if not Path(settings.checkout).expanduser().is_dir():
        raise MachineError(f"this machine does not host {project}:{role}: nothing at {settings.checkout} "
                           f"(--checkout PATH names where it is)")
    return settings.checkout


def remote_config(project: str) -> str:
    """The project's .factory.toml on its default branch: what is merged, before any checkout is here."""
    got = gh.call(None, "api", f"repos/{project}/contents/{config_mod.CONFIG_NAME}",
                  "-H", "Accept: application/vnd.github.raw", timeout=60)
    if got.returncode:
        raise MachineError(f"can't read {project}'s {config_mod.CONFIG_NAME} from GitHub: {got.stderr.strip()[-300:]}")
    return got.stdout


def _gh_login(host: Host) -> None:
    if host.run(["gh", "auth", "status"]).code:
        raise StepFailed("gh is not logged in: gh auth login")


def _clone(project: str, checkout: Path):
    def run(host: Host) -> None:
        if host.exists(checkout / ".git"):
            return
        if host.exists(checkout):
            raise StepFailed(f"{checkout} exists and is not a git checkout")
        must(host.run(["gh", "repo", "clone", project, str(checkout)]), f"cloning {project}")
    return run


def _engine_repo(action: str, checkout: Path):
    """Decided when it runs, not when planned: the factory part earlier in the same setup may install the engine."""
    def run(host: Host) -> None:
        if not engine.current_build():
            return
        listed = any(engine.same_repo(r, str(checkout)) for r in engine.settings().get("repos", []))
        if action == "remove" and not listed:
            return  # `add` always runs: a listed repo is reconciled again, so flows merged since get their schedules
        must(host.run([str(engine.FACTORY / "home" / "bin" / "factory"), "engine", "repo", action, str(checkout)]),
             f"factory engine repo {action}")
    return run


def save_secrets(part_id: str, checkout: str, host: Host) -> list[str]:
    """`factory machine secrets save PART`: this machine's secret files into the project's store, replacing what it
    keeps; the items kept."""
    project, role = part_id.rsplit(":", 1)
    hosted = record.find(part_id)
    written = checkout or (hosted.checkout if hosted else "") or _usual_checkout(project, role)
    cfg = _config(project, Path(written).expanduser(), TEARDOWN)
    settings = cfg.machine.roles.get(role)
    store = machine_settings.store(cfg.machine)
    if settings is None or not settings.secrets:
        raise MachineError(f"{part_id} names no secrets ([machine.{role}] secrets)")
    if store is None:
        raise MachineError(f"{project} has no secret store: [machine.secret_store] in its .factory.toml, or in "
                           "this machine's ~/.config/solo/factory.toml")
    part = Part(part_id, Path(written).expanduser())
    tools_mod.ensure(store.tools(), machine_settings.catalog(cfg.machine), host)
    return secrets_mod.save(part, settings.secrets, store, host)
