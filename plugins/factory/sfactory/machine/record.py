"""This machine's record of what it hosts: `~/.config/software-factory/machine.toml` (docs/designs/machines.md §6).
Setup adds a part, teardown removes it, `factory machine adopt` records one set up by hand. A local binding, like
engine.toml's `repos`: which product instance runs here is still decided by the product's `[deploy]` places."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .. import engine

HEADER = "# What this machine hosts: written by factory machine setup | teardown | adopt (docs/designs/machines.md).\n"


@dataclass(frozen=True)
class Hosted:
    id: str
    checkout: str = ""  # a project part's checkout, `~/…` or absolute
    role: str = ""  # the factory part's role


def path() -> Path:
    return engine.CONFIG_DIR / "machine.toml"


def read() -> list[Hosted]:
    try:
        raw = tomllib.loads(path().read_text())
    except FileNotFoundError:
        return []
    return [Hosted(str(p["id"]), str(p.get("checkout", "")), str(p.get("role", ""))) for p in raw.get("parts", [])]


def find(part_id: str) -> Hosted | None:
    return next((h for h in read() if h.id == part_id), None)


def _write(parts: list[Hosted]) -> None:
    if not parts:
        path().unlink(missing_ok=True)
        return
    lines = [HEADER]
    for h in parts:
        lines.append("\n[[parts]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in
                                               (("id", h.id), ("checkout", h.checkout), ("role", h.role)) if v))
    path().parent.mkdir(parents=True, exist_ok=True)
    engine.write_atomic(path(), "".join(lines))


def add(hosted: Hosted) -> None:
    _write([h for h in read() if h.id != hosted.id] + [hosted])


def remove(part_id: str) -> None:
    """Forget a part. No file is created to say nothing (the factory's teardown removed its folder)."""
    if path().is_file():
        _write([h for h in read() if h.id != part_id])
