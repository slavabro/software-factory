"""How the factory's pages show a list: the one display setting a person changes, engine.toml `glance`.

A list shows everything that needs the person (waiting on them, failing, held, overdue), however many, then `glance`
of the rest; the others fold behind "N more" that opens them (`listview.fold`). One owner for every list, never a
count per list. Its default is a fact about people, cited (`tokens.GLANCE`). The Desk (System), the API
(`/engine/display`) and the command line (`factory engine display`) show and change it through `ops.set_display`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import engine as install
from .ui import tokens

KEY = "glance"
LABEL = "Items a list shows besides what needs you"


@dataclass(frozen=True)
class Shown:
    value: int  # in effect
    set: bool  # the person set it in engine.toml
    default: int
    source: str  # what the default is derived from


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 1 else None


def glance(raw: dict[str, Any] | None = None) -> int:
    """How many of the items that don't need the person a list shows (`raw`: engine.toml, read when not given)."""
    raw = install.settings() if raw is None else raw
    return _count(raw.get(KEY)) or tokens.GLANCE


def shown(raw: dict[str, Any] | None = None) -> Shown:
    raw = install.settings() if raw is None else raw
    return Shown(glance(raw), _count(raw.get(KEY)) is not None, tokens.GLANCE, tokens.GLANCE_SOURCE)


def changed(raw: dict[str, Any], value: str) -> dict[str, Any]:
    """engine.toml with `glance` set to `value` (a whole number of at least 1), or removed for its default when empty.
    ValueError for anything else."""
    out = {k: v for k, v in raw.items() if k != KEY}
    if not value.strip():
        return out
    if not value.strip().isdigit() or int(value) < 1:
        raise ValueError(f"{KEY}: a whole number of at least 1, or nothing for its default ({tokens.GLANCE})")
    return out | {KEY: int(value)}
