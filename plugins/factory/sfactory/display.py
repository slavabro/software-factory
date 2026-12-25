"""How the factory's pages show a list: the one display setting a person changes, engine.toml `glance`.

A list shows everything that needs the person (waiting on them, failing, held, overdue), however many, then `glance`
of the rest; the others fold behind "N more" that opens them (`listview.fold`). One owner for every list, never a
count per list. Its default is a fact about people, cited (`tokens.GLANCE`). It is an engine setting like the others:
the Desk (System), the API (`engine-set`) and the command line show and change it with them.
"""

from __future__ import annotations

from typing import Any

from . import engine as install
from .ui import tokens

KEY = "glance"


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 1 else None


def glance(raw: dict[str, Any] | None = None) -> int:
    """How many of the items that don't need the person a list shows (`raw`: engine.toml, read when not given)."""
    raw = install.settings() if raw is None else raw
    return _count(raw.get(KEY)) or tokens.GLANCE
