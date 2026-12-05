"""The fleet's registry: the machines the factory runs on and the role each has (docs/designs/fleet.md §3).

It lives on the control plane, beside the action log (`<state>/registry.db`, SQLite). A machine's facts it observes
about itself are reported; only its label and its roles are chosen, and every choice goes through ops with the
action log as its history. Nothing here is edited by hand, and nothing names a machine relative to the reader: a
page computes "the Desk runs here" from engine.toml's `machine`.

The control plane registers itself the first time the registry is read: a fleet of one is a fleet.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from engine.settings import MACHINE_ID, EngineSettings

CONTROL_PLANE = "control-plane"
ROLES = {  # role → what it means, in the reader's words
    CONTROL_PLANE: "runs the schedules, the Desk and the API",
    "agents": "runs agent sessions",
    "ci": "runs CI jobs",
    "dev": "a developer's machine",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS machines (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    roles TEXT NOT NULL,         -- JSON list, in ROLES order
    joined_at TEXT NOT NULL,
    reported_at TEXT,            -- its last report; NULL until it reports
    report TEXT NOT NULL DEFAULT '{}'  -- JSON: what it observes about itself
);
"""


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class Machine:
    id: str
    label: str
    roles: tuple[str, ...]
    joined_at: str
    reported_at: str | None = None
    report: dict[str, Any] = field(default_factory=dict)

    @property
    def control_plane(self) -> bool:
        return CONTROL_PLANE in self.roles

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "roles": list(self.roles), "joined_at": self.joined_at,
                "reported_at": self.reported_at, "report": self.report}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _db(settings: EngineSettings) -> Iterator[sqlite3.Connection]:
    settings.state.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(settings.state / "registry.db", timeout=10)
    try:
        con.executescript(SCHEMA)
        with con:
            yield con
    finally:
        con.close()


def _row(r: tuple[Any, ...]) -> Machine:
    return Machine(r[0], r[1], tuple(json.loads(r[2])), r[3], r[4], json.loads(r[5] or "{}"))


def _ordered(roles: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    unknown = sorted(set(roles) - set(ROLES))
    if unknown:
        raise RegistryError(f"unknown role {', '.join(unknown)} (known: {', '.join(ROLES)})")
    return tuple(r for r in ROLES if r in roles)


def machines(settings: EngineSettings) -> list[Machine]:
    """Every machine, the control plane first, then by label; registers the control plane itself if it isn't yet."""
    with _db(settings) as con:
        rows = [_row(r) for r in con.execute("SELECT id, label, roles, joined_at, reported_at, report FROM machines")]
        if not any(m.control_plane for m in rows):
            if not any(m.id == settings.machine for m in rows):
                con.execute("INSERT INTO machines (id, label, roles, joined_at) VALUES (?, ?, ?, ?)",
                            (settings.machine, settings.machine, json.dumps([CONTROL_PLANE, "agents"]), _now()))
            else:
                here = next(m for m in rows if m.id == settings.machine)
                con.execute("UPDATE machines SET roles = ? WHERE id = ?",
                            (json.dumps(list(_ordered([CONTROL_PLANE, *here.roles]))), here.id))
            rows = [_row(r) for r in con.execute("SELECT id, label, roles, joined_at, reported_at, report FROM machines")]
    return sorted(rows, key=lambda m: (not m.control_plane, m.label.lower()))


def get(settings: EngineSettings, machine_id: str) -> Machine | None:
    return next((m for m in machines(settings) if m.id == machine_id), None)


def here(settings: EngineSettings) -> Machine:
    """This machine, as the registry has it."""
    found = get(settings, settings.machine)
    if found is None:  # the registry knows another control plane: this machine reads it but isn't in it
        return Machine(settings.machine, settings.machine, (), "")
    return found


def set_machine(settings: EngineSettings, machine_id: str, label: str | None = None,
                roles: list[str] | None = None) -> tuple[Machine, Machine]:
    """Change a machine's label or roles; (before, after). Exactly one machine is the control plane."""
    before = get(settings, machine_id)
    if before is None:
        raise RegistryError(f"no machine {machine_id!r} in the fleet (factory engine fleet lists them)")
    new_label = before.label if label is None else label.strip()
    if not new_label or len(new_label) > 60:
        raise RegistryError("a label is 1 to 60 characters")
    new_roles = before.roles if roles is None else _ordered(roles)
    if before.control_plane and CONTROL_PLANE not in new_roles:
        raise RegistryError(f"{machine_id} is the control plane: move the role by giving it to another machine")
    with _db(settings) as con:
        if CONTROL_PLANE in new_roles and not before.control_plane:
            for other in machines(settings):
                if other.control_plane:
                    con.execute("UPDATE machines SET roles = ? WHERE id = ?",
                                (json.dumps([r for r in other.roles if r != CONTROL_PLANE]), other.id))
        con.execute("UPDATE machines SET label = ?, roles = ? WHERE id = ?",
                    (new_label, json.dumps(list(new_roles)), machine_id))
    after = get(settings, machine_id)
    assert after is not None
    return before, after


def check_id(machine_id: str) -> str:
    if not MACHINE_ID.fullmatch(machine_id):
        raise RegistryError(f"{machine_id!r} is not a fleet id: lowercase letters, digits and hyphens")
    return machine_id
