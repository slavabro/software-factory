"""The person's own settings in ~/.config/solo/factory.toml: `[cost]`, `[org]`, `[[budgets]]` and this machine's own
`[machine]`, shown and changed from every face (CLAUDE.md rule 12). Standard library only.

The file belongs to the person on this machine, not to a repository, so a change is written to it directly (as the
engine's own settings are), never through a PR: under a lock, so two writers never lose each other's change; with
the rest of the file kept as written (tomledit); checked by the readers every run uses (costconfig, org,
machine/settings.py) before it is written; and written whole or not at all. A table (`[cost.prices]`, `[org.skills]`,
`[[budgets]]`, `[machine.tools]`, …) is changed as its TOML, with its own header; any other setting as one value.
"""

from __future__ import annotations

import tomllib
import typing
from pathlib import Path
from typing import Any

from . import costconfig, locks, org, tomledit
from .engine import write_atomic
from .machine import settings as machine_settings
from .machine.core import MachineError

# A cost setting whose reader takes a table, and one whose reader takes a number, from CostSettings' own types
_COST_TYPES = typing.get_type_hints(costconfig.CostSettings)
# Every name and its kind from the readers' own declarations, so a key a reader adds has its face with no code here
TABLES = frozenset({*(f"cost.{k}" for k in costconfig.COST_KEYS if typing.get_origin(_COST_TYPES[k]) is dict),
                    *costconfig.TABLE_SECTIONS, *(f"org.{k}" for k in org.TABLE_KEYS),
                    *(f"machine.{k}" for k in machine_settings.SHARED)})
NUMBERS = frozenset(f"cost.{k}" for k in costconfig.COST_KEYS if float in (typing.get_args(_COST_TYPES[k]) or (_COST_TYPES[k],)))
NAMES = (*sorted(f"cost.{k}" for k in costconfig.COST_KEYS), *costconfig.TABLE_SECTIONS,
         *sorted(f"org.{k}" for k in org.ORG_KEYS), *sorted(f"machine.{k}" for k in machine_settings.LOCAL_KEYS))


class UserSettingsError(ValueError):
    """A change that can't be made: no such setting, a value of the wrong kind, or what a reader refuses."""


def _path(path: Path | None) -> Path:
    return path or costconfig.USER_CONFIG


def _written(raw: dict[str, Any], name: str) -> Any:
    node: Any = raw
    for part in name.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def shown(path: Path | None = None) -> dict[str, Any]:
    """Every setting the file takes, each with what the file says (None: the factory's default holds), whether it is
    a table, and a table's TOML as a form shows it and `edit` takes it back."""
    path = _path(path)
    text = path.read_text() if path.is_file() else ""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise UserSettingsError(f"{path}: {e}") from None
    rows = []
    for name in NAMES:
        written = _written(raw, name)
        row: dict[str, Any] = {"name": name, "written": written, "table": name in TABLES}
        if name in TABLES:
            row["toml"] = tomledit.table_text(tuple(name.split(".")), written) if written not in (None, {}, []) else ""
        rows.append(row)
    return {"file": str(path), "settings": rows}


def check(text: str, path: Path) -> None:
    """The file as every run's readers take it: its spend and budgets, its org, this machine's [machine]."""
    try:
        raw = tomllib.loads(text)
        read = costconfig.user_from(raw, path)
        org.load(read.org or None, str(path))
        machine_settings.local_from(raw.get("machine", {}), path)
    except (tomllib.TOMLDecodeError, costconfig.CostConfigError, org.OrgError, MachineError) as e:
        raise UserSettingsError(str(e)) from None


def _typed(name: str, text: str) -> str | float | None:
    text = text.strip()
    if not text:
        return None
    if name in NUMBERS:
        try:
            number = float(text)
        except ValueError:
            raise UserSettingsError(f"{name}: a number") from None
        return int(number) if number.is_integer() else number
    return text


def apply(text: str, fields: dict[str, str], path: Path) -> tuple[str, list[tuple[str, str, str]]]:
    """The file's text with `fields` written (each `<section>.<key>`, a table as its TOML, "" back to the default),
    checked by the readers, and (setting, before, after) for each that changes."""
    if not fields:
        raise UserSettingsError("give at least one setting, as <section>.<key>")
    if bad := sorted(n for n in fields if n not in NAMES):
        raise UserSettingsError(f"{bad[0]}: no such setting (known: {', '.join(NAMES)})")
    new, rows = text, []
    for name, given in fields.items():
        before = _written(tomllib.loads(new), name) if new.strip() else None
        try:
            if name in TABLES:
                after = tomledit.set_table(new, tuple(name.split(".")), given)
            else:
                table, _, key = name.rpartition(".")
                value = _typed(name, given)
                if value == before:
                    continue
                after = tomledit.set_key(new, (table,), key, value, create=True)
        except tomledit.TomlEditError as e:
            raise UserSettingsError(str(e)) from None
        now = _written(tomllib.loads(after), name) if after.strip() else None
        if now != before:
            rows.append((name, "default" if before is None else tomledit.inline(before),
                         "default" if now is None else tomledit.inline(now)))
        new = after
    check(new, path)
    return new, rows


def preview(fields: dict[str, str], path: Path | None = None) -> list[tuple[str, str, str]]:
    """What `edit` would change, checked as it would be; nothing is written."""
    path = _path(path)
    return apply(path.read_text() if path.is_file() else "", fields, path)[1]


def edit(fields: dict[str, str], path: Path | None = None) -> list[tuple[str, str, str]]:
    """Write `fields` to the file under its lock, whole or not at all: (setting, before, after) for each change."""
    path = _path(path)
    with locks.held(path.with_name(path.name + ".lock")):
        text = path.read_text() if path.is_file() else ""
        new, rows = apply(text, fields, path)
        if rows:
            write_atomic(path, new)
    return rows
