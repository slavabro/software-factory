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
    """One connection holding the registry's write lock from its first read (BEGIN IMMEDIATE): a read that decides
    a write (registering itself, moving a role) never acts on what another thread changed meanwhile."""
    settings.state.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(settings.state / "registry.db", timeout=settings.heartbeat_timeout_seconds,
                          isolation_level=None)  # a writer holding the lock past the liveness bound is gone
    try:
        con.executescript(SCHEMA)
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()


def _all(con: sqlite3.Connection) -> list[Machine]:
    return [_row(r) for r in con.execute("SELECT id, label, roles, joined_at, reported_at, report FROM machines")]


def _row(r: tuple[Any, ...]) -> Machine:
    return Machine(r[0], r[1], tuple(json.loads(r[2])), r[3], r[4], json.loads(r[5] or "{}"))


def _ordered(roles: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    unknown = sorted(set(roles) - set(ROLES))
    if unknown:
        raise RegistryError(f"unknown role {', '.join(unknown)} (known: {', '.join(ROLES)})")
    return tuple(r for r in ROLES if r in roles)


def machines(settings: EngineSettings) -> list[Machine]:
    """Every machine, the control plane first, then by label. The registry lives in the state of the machine serving
    it, so that machine is the control plane: registered the first time it is read, and re-keyed when its own id
    changes (engine.toml `machine` set, or its default id moved), keeping its label and history."""
    with _db(settings) as con:
        rows = _all(con)
        held = next((m for m in rows if m.control_plane), None)
        if held is None:
            con.execute("INSERT INTO machines (id, label, roles, joined_at) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(id) DO UPDATE SET roles = ?",
                        (settings.machine, settings.machine, json.dumps([CONTROL_PLANE, "agents"]), _now(),
                         json.dumps([CONTROL_PLANE, "agents"])))
        elif held.id != settings.machine and not any(m.id == settings.machine for m in rows):
            con.execute("UPDATE machines SET id = ? WHERE id = ?", (settings.machine, held.id))
        rows = _all(con)
    return sorted(rows, key=lambda m: (not m.control_plane, m.label.lower()))


def get(settings: EngineSettings, machine_id: str) -> Machine | None:
    return next((m for m in machines(settings) if m.id == machine_id), None)


def here(settings: EngineSettings) -> Machine:
    """This machine, as the registry has it; its id alone when the registry can't be read (a page never fails over
    it: the name is all a page needs from here)."""
    try:
        found = get(settings, settings.machine)
    except (sqlite3.Error, OSError):
        found = None
    return found or Machine(settings.machine, settings.machine, (), "")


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
    if CONTROL_PLANE in new_roles and not before.control_plane:
        raise RegistryError("the control plane is the machine that holds the registry: it moves with the registry "
                            "itself (export on this machine, install and import on the new one), not by a role")
    if before.control_plane and CONTROL_PLANE not in new_roles:
        raise RegistryError(f"{machine_id} is the control plane: it keeps the role while it holds the registry")
    with _db(settings) as con:
        con.execute("UPDATE machines SET label = ?, roles = ? WHERE id = ?",
                    (new_label, json.dumps(list(new_roles)), machine_id))
    after = get(settings, machine_id)
    assert after is not None
    return before, after




def join(settings: EngineSettings, machine_id: str, label: str) -> Machine:
    """A machine joins the fleet (its join code already checked): no role until one is chosen for it."""
    if not MACHINE_ID.fullmatch(machine_id):
        raise RegistryError(f"{machine_id!r} is not a fleet id: lowercase letters, digits and hyphens")
    label = "".join(c for c in (label or "") if c.isprintable()).strip()[:60] or machine_id
    with _db(settings) as con:
        if con.execute("SELECT 1 FROM machines WHERE id = ?", (machine_id,)).fetchone():
            raise RegistryError(f"{machine_id} is in the fleet already: remove it first to join it again")
        con.execute("INSERT INTO machines (id, label, roles, joined_at) VALUES (?, ?, '[]', ?)",
                    (machine_id, label, _now()))
    found = get(settings, machine_id)
    assert found is not None
    return found


REPORT: dict[str, tuple[type | tuple[type, ...], float, float]] = {  # what a machine says about itself: type, bounds
    "system": (str, 0, 100),  # text: its length
    "cores": (int, 1, 4096),
    "memory_bytes": (int, 0, 2**60),
    "load": ((int, float), 0, 1e6),  # the last minute's average of runnable work
    "factory": (str, 0, 40),
}


def check_report(sent: dict[str, Any]) -> dict[str, Any]:
    """A machine's report as the registry keeps it: only what REPORT names, each of its type and within bounds;
    RegistryError says what is wrong (a page never meets a value it can't show)."""
    out: dict[str, Any] = {}
    for key, value in sent.items():
        if key not in REPORT:
            raise RegistryError(f"{key}: not part of a report (it has {', '.join(REPORT)})")
        kind, low, high = REPORT[key]
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, kind):
            raise RegistryError(f"{key}: not a {'text' if kind is str else 'number'}")
        size = float(len(value)) if isinstance(value, str) else float(value) if isinstance(value, (int, float)) else -1.0
        if not low <= size <= high:
            raise RegistryError(f"{key}: out of bounds")
        out[key] = value.strip() if isinstance(value, str) else value
    return out


def report(settings: EngineSettings, machine_id: str, observed: dict[str, Any]) -> None:
    """What a machine observes about itself, as it last said it, with when (its silence is read from that)."""
    kept = check_report(observed)
    with _db(settings) as con:
        if con.execute("UPDATE machines SET reported_at = ?, report = ? WHERE id = ?",
                       (_now(), json.dumps(kept), machine_id)).rowcount == 0:
            raise RegistryError(f"no machine {machine_id!r} in the fleet")


def remove(settings: EngineSettings, machine_id: str) -> Machine:
    """A machine leaves the fleet; the control plane can't (it holds the registry)."""
    before = get(settings, machine_id)
    if before is None:
        raise RegistryError(f"no machine {machine_id!r} in the fleet")
    if before.control_plane:
        raise RegistryError(f"{machine_id} is the control plane: it holds the registry and can't leave it")
    with _db(settings) as con:
        con.execute("DELETE FROM machines WHERE id = ?", (machine_id,))
    return before
