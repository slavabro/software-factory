"""A part's steps, in the factory's order (docs/designs/machines.md §3): the generic ones (tools, the checkout and
its secrets, production's pause on the record, this machine's record) and each piece's, from its kind."""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .. import config as config_mod
from .. import engine
from ..deploy import records
from . import record
from .core import FACTORY, SETUP, TEARDOWN, Host, MachineError, Part, Piece, Step, StepFailed, must, ordered
from .kinds import KINDS
from .kinds.factory import CONTROL_PLANE, installed_role
from .settings import RoleSettings


@dataclass
class Options:
    role: str = ""  # the factory part: control-plane | member
    join: str = ""
    machine_as: str = ""
    code: str = ""
    checkout: str = ""  # one project part's checkout, overriding its config and this machine's record
    resume: bool = True  # setup: lift production's pause at the end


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
    if not role:
        raise MachineError("the factory's role here: --role control-plane, or --role member --join URL --as ID --code CODE"
                           if direction == SETUP else "the factory is not installed on this machine")
    raw = {"role": role, "url": opts.join, "as": opts.machine_as, "code": opts.code}
    piece = Piece(FACTORY, FACTORY, KINDS[FACTORY].parse(raw, "the factory part", {}))
    part = Part(FACTORY, None, backups / FACTORY, opts.machine_as or machine, [piece], options={"role": role})
    steps = KINDS[FACTORY].steps(piece, direction, part, host)
    if direction == SETUP:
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
    instances = _here(cfg, machine) if role == "production" else []
    if direction == SETUP and role == "production" and cfg.deploy.declared and not instances:
        places = sorted({p.machine for i in cfg.deploy.instances() for p in i.places if p.kind == "machine"})
        raise MachineError(f"{project}'s [deploy] places its production on {', '.join(places) or 'no machine'}, not "
                           f"{machine}: change the instance's places first (a PR, or the Desk's Production page)")
    steps: list[Step] = []
    pieces = part.pieces if direction == SETUP else list(reversed(part.pieces))
    if direction == SETUP:
        steps.append(Step("check", "git and gh are here, gh is logged in", _tools))
        steps.append(Step("checkout", f"{project} is checked out at {engine.home_form(checkout)}",
                          _clone(project, checkout)))
        if settings.secrets:
            steps.append(Step("checkout", f"its secrets are there: {', '.join(settings.secrets)}",
                              _secrets(checkout, settings.secrets)))
    elif instances and "pause" not in part.skip:
        names = sorted({i.record_name for i in instances})
        steps.append(Step("pause", f"pause deploys of {', '.join(names)} on the record (every machine holds)",
                          _pause(cfg, checkout, names, f"leaving {machine}")))
    for piece in pieces:
        steps += KINDS[piece.kind].steps(piece, direction, part, host)
    if direction == SETUP:
        if instances and opts.resume and "resume" not in part.skip:
            names = sorted({i.record_name for i in instances})
            steps.append(Step("resume", f"resume deploys of {', '.join(names)} on the record",
                              _pause(cfg, checkout, names, None)))
        steps.append(Step("record", f"this machine hosts {part_id} at {engine.home_form(checkout)}",
                          lambda h: record.add(record.Hosted(part_id, engine.home_form(checkout)))))
        if role == "dev":
            steps.append(Step("record", "the engine, when it runs here, runs the project's flows from this checkout",
                              _engine_repo("add", checkout)))
    else:
        if role == "dev":
            steps.append(Step("forget", "the engine, when it runs here, no longer runs flows from this checkout",
                              _engine_repo("remove", checkout)))
        steps.append(Step("forget", f"this machine no longer hosts {part_id}", lambda h: record.remove(part_id)))
    return part, [s for s in ordered(steps, direction) if s.stage not in part.skip]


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
    got = subprocess.run(["gh", "api", f"repos/{project}/contents/{config_mod.CONFIG_NAME}",
                          "-H", "Accept: application/vnd.github.raw"], capture_output=True, text=True)
    if got.returncode:
        raise MachineError(f"can't read {project}'s {config_mod.CONFIG_NAME} from GitHub: {got.stderr.strip()[-300:]}")
    return got.stdout


def _here(cfg: config_mod.Config, machine: str) -> list:
    return [i for i in cfg.deploy.instances() if any(p.kind == "machine" and p.machine == machine for p in i.places)]


def _tools(host: Host) -> None:
    missing = [t for t in ("git", "gh") if not host.which(t)]
    if missing:
        raise StepFailed(f"missing: {', '.join(missing)}")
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


def _secrets(checkout: Path, secrets: tuple[str, ...]):
    def run(host: Host) -> None:
        missing = [s for s in secrets if not host.exists(checkout / s)]
        if missing:
            raise StepFailed(f"missing in {checkout}: {', '.join(missing)}. Secrets travel with a person: copy them "
                             "from where you keep them (a password manager, the old machine), then run setup again")
    return run


def _pause(cfg: config_mod.Config, checkout: Path, names: list[str], reason: str | None):
    rec = records.RECORDS.get(cfg.deploy.record)
    if rec is None:
        raise MachineError(f"the record {cfg.deploy.record!r} is the engine's: pause it on the Desk's Production page, "
                           "and add skip = [\"pause\", \"resume\"] to this part")

    def run(host: Host) -> None:
        for name in names:
            rec.set_paused(checkout, name, reason)
    return run


def _engine_repo(action: str, checkout: Path):
    """Decided when it runs, not when planned: the factory part earlier in the same setup may install the engine."""
    def run(host: Host) -> None:
        if not engine.current_build():
            return
        listed = any(engine.same_repo(r, str(checkout)) for r in engine.settings().get("repos", []))
        if listed == (action == "add"):
            return
        must(host.run([str(engine.FACTORY / "home" / "bin" / "factory"), "engine", "repo", action, str(checkout)]),
             f"factory engine repo {action}")
    return run
