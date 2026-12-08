"""`[machine]` in .factory.toml: what a project is on a machine, per role (docs/designs/machines.md §5).

    [machine.production]
    checkout = "~/MyApp-prod"        # where its clone lives on a machine
    secrets = [".env.prod"]          # files required in the checkout before anything starts
    secrets_command = "op inject -i .env.prod.tpl -o .env.prod"   # run in the checkout when one is missing
    pieces = ["stack", "own"]        # setup order; teardown runs the reverse
    skip = []                        # stages turned off for this part (e.g. "pause")

    [machine.production.stack]       # one table per piece; `kind` picks the factory's code for it
    kind = "compose"
    file = "infra/docker-compose.prod.yml"
    project = "myapp-prod"
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .core import ROLES, STAGES, MachineError, Piece, strings, text
from .kinds import KINDS, PROJECT_KINDS

ROLE_KEYS = {"checkout", "secrets", "secrets_command", "pieces", "skip"}
SKIPPABLE = sorted(set(STAGES["setup"]) | set(STAGES["teardown"]))


@dataclass(frozen=True)
class RoleSettings:
    role: str
    checkout: str  # as written: `~/…` or absolute
    secrets: tuple[str, ...] = ()
    pieces: tuple[Piece, ...] = ()
    skip: tuple[str, ...] = ()
    secrets_command: str = ""  # fetches the secrets from a store (a password manager, sops) when one is missing


@dataclass(frozen=True)
class MachineSettings:
    roles: dict[str, RoleSettings] = field(default_factory=dict)


def parse(raw: object, path: Path | str) -> MachineSettings:
    if raw is None:
        return MachineSettings()
    if not isinstance(raw, dict):
        raise MachineError(f"{path}: [machine] must be a table")
    unknown = sorted(set(raw) - set(ROLES))
    if unknown:
        raise MachineError(f"{path}: machine.{unknown[0]}: not a role (roles: {', '.join(ROLES)})")
    return MachineSettings({role: _role(role, body, path) for role, body in raw.items()})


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
    fetch = text(plain, "secrets_command", where) if "secrets_command" in plain else ""
    if fetch and not secrets:
        raise MachineError(f"{where}.secrets_command: fetches the secrets: name them in secrets")
    return RoleSettings(role, checkout, tuple(secrets), tuple(pieces.values()), tuple(skip), fetch)
