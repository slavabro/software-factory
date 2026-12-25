"""`[machine]` in .factory.toml: what a project is on a machine, per role (docs/designs/machines.md §5).

    [machine.production]
    checkout = "~/MyApp-prod"        # where its clone lives on a machine
    secrets = [".env.prod"]          # files required in the checkout; the secret store keeps them between machines
    requires = ["docker"]            # tools it needs (git and gh always): setup installs the missing ones
    pieces = ["stack", "own"]        # setup order; teardown runs the reverse
    skip = []                        # stages turned off for this part (e.g. "pause")

    [machine.secret_store]           # where its secrets live (secrets.py); a machine's own one wins
    kind = "bitwarden"

    [machine.tools.docker]           # how a tool is found and installed, over the factory's (tools.toml)
    default = "<the install command>"

    [machine.production.stack]       # one table per piece; `kind` picks the factory's code for it
    kind = "compose"
    file = "infra/docker-compose.prod.yml"
    project = "myapp-prod"
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import tomllib

from .. import costconfig
from . import secrets as secrets_mod
from . import tools as tools_mod
from .core import ROLES, STAGES, MachineError, Piece, strings, text
from .kinds import KINDS, PROJECT_KINDS

ROLE_KEYS = {"checkout", "secrets", "requires", "pieces", "skip"}
SHARED = ("tools", "secret_store")  # [machine] tables for every role, beside the roles
LOCAL_KEYS = {"package_manager", *SHARED}  # this machine's own [machine], in the user's factory.toml
SKIPPABLE = sorted(set(STAGES["setup"]) | set(STAGES["teardown"]))


@dataclass(frozen=True)
class RoleSettings:
    role: str
    checkout: str  # as written: `~/…` or absolute
    secrets: tuple[str, ...] = ()
    pieces: tuple[Piece, ...] = ()
    skip: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()  # tools it needs on the machine


@dataclass(frozen=True)
class MachineSettings:
    roles: dict[str, RoleSettings] = field(default_factory=dict)
    tools: dict[str, dict[str, str]] = field(default_factory=dict)  # [machine.tools.<name>]
    secret_store: secrets_mod.Store | None = None


@dataclass(frozen=True)
class LocalSettings:
    """This machine's own [machine] in ~/.config/solo/factory.toml: over every project's."""

    package_manager: str = ""
    tools: dict[str, dict[str, str]] = field(default_factory=dict)
    secret_store: secrets_mod.Store | None = None


def local(path: Path | None = None) -> LocalSettings:
    path = path or costconfig.USER_CONFIG
    if not path.is_file():
        return LocalSettings()
    try:
        raw = tomllib.loads(path.read_text()).get("machine", {})
    except tomllib.TOMLDecodeError as e:
        raise MachineError(f"{path}: {e}") from None
    return local_from(raw, path)


def local_from(raw: object, path: Path) -> LocalSettings:
    """This machine's [machine] from its parsed table: what `local` reads, and what a change is checked by."""
    where = f"{path}: machine"
    if not isinstance(raw, dict) or (bad := sorted(set(raw) - LOCAL_KEYS)):
        raise MachineError(f"{where}: unknown {', '.join(bad) if isinstance(raw, dict) else 'shape'} "
                           f"(known: {', '.join(sorted(LOCAL_KEYS))})")
    return LocalSettings(text(raw, "package_manager", where), tools_mod.parse(raw.get("tools"), f"{where}.tools"),
                         secrets_mod.parse(raw.get("secret_store"), f"{where}.secret_store"))


def catalog(project: MachineSettings | None = None, here: LocalSettings | None = None) -> tools_mod.Catalog:
    """How tools are found and installed: the factory's, then the project's changes, then this machine's."""
    here = here or local()
    return tools_mod.catalog(project.tools if project else {}, here.tools, manager=here.package_manager)


def store(project: MachineSettings, here: LocalSettings | None = None) -> secrets_mod.Store | None:
    """Where the project's secrets live: this machine's store, else the project's."""
    here = here or local()
    return here.secret_store or project.secret_store


def parse(raw: object, path: Path | str) -> MachineSettings:
    if raw is None:
        return MachineSettings()
    if not isinstance(raw, dict):
        raise MachineError(f"{path}: [machine] must be a table")
    unknown = sorted(set(raw) - set(ROLES) - set(SHARED))
    if unknown:
        raise MachineError(f"{path}: machine.{unknown[0]}: not a role (roles: {', '.join(ROLES)}) or "
                           f"{' or '.join(SHARED)}")
    return MachineSettings({role: _role(role, body, path) for role, body in raw.items() if role in ROLES},
                           tools_mod.parse(raw.get("tools"), f"{path}: machine.tools"),
                           secrets_mod.parse(raw.get("secret_store"), f"{path}: machine.secret_store"))


def _role(role: str, body: object, path: Path | str) -> RoleSettings:
    where = f"{path}: machine.{role}"
    if not isinstance(body, dict):
        raise MachineError(f"{where}: must be a table")
    tables = {k: v for k, v in body.items() if isinstance(v, dict)}
    plain = {k: v for k, v in body.items() if k not in tables}
    unknown = sorted(set(plain) - ROLE_KEYS)
    if unknown:
        raise MachineError(f"{where}: unknown {', '.join(unknown)} (known: {', '.join(sorted(ROLE_KEYS))}, "
                           "and one table per piece)")
    checkout = text(plain, "checkout", where, required=True)
    if not checkout.startswith(("~/", "/")):
        raise MachineError(f"{where}.checkout: a path starting with ~/ or /")
    secrets = strings(plain, "secrets", where)
    if any(s.startswith("/") or ".." in Path(s).parts for s in secrets):
        raise MachineError(f"{where}.secrets: paths inside the checkout")
    skip = strings(plain, "skip", where)
    if bad := sorted(set(skip) - set(SKIPPABLE)):
        raise MachineError(f"{where}.skip: {bad[0]!r} is not a stage ({', '.join(SKIPPABLE)})")
    order = strings(plain, "pieces", where) if "pieces" in plain else sorted(tables)
    if sorted(order) != sorted(tables) or len(set(order)) != len(order):
        raise MachineError(f"{where}.pieces: name each piece table once (tables: {', '.join(sorted(tables)) or 'none'})")
    pieces: dict[str, Piece] = {}
    for name in order:
        raw = tables[name]
        kind = raw.get("kind")
        if kind not in PROJECT_KINDS:
            raise MachineError(f"{where}.{name}.kind: one of {', '.join(PROJECT_KINDS)}")
        pieces[name] = Piece(name, str(kind), KINDS[str(kind)].parse(raw, f"{where}.{name}", dict(pieces)))
    return RoleSettings(role, checkout, tuple(secrets), tuple(pieces.values()), tuple(skip),
                        tuple(strings(plain, "requires", where)))
