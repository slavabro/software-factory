"""A project's task settings (docs/designs/backlog.md, section 5), in its SDLC folder (`[sdlc] dir`, `.factory/`):

    tasks.toml     where tasks live (`[tracker]`, its `[tracker.map]`), the plan's buckets, the kinds of task and the
                   department each belongs to, where designs go

Which flow each action runs, per kind, is `actions.toml` beside it (sfactory/bindings.py). A project without
tasks.toml has no tracker yet. `problems` is `factory task check`: the file's shape, the adapter's check of its
mapping, every department in the org, and the action bindings.
"""

from __future__ import annotations

import subprocess
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..config import Config

if TYPE_CHECKING:
    from ..sdlc import Project

FILE = "tasks.toml"
DEFAULT_DESIGNS = "docs/designs/{key}-{slug}/design.md"  # a folder per task: its REVIEW.md and mockup sit beside the design
TOP_KEYS = frozenset({"designs", "tracker", "buckets", "kinds"})


class SettingsError(ValueError):
    """The settings file is malformed; the message names it and what to fix."""


@dataclass(frozen=True)
class Kind:
    id: str
    department: str
    name: str = ""

    @property
    def label(self) -> str:
        return self.name or self.id.replace("-", " ").capitalize()


@dataclass(frozen=True)
class TaskSettings:
    path: str  # the file, as shown in a problem ("" when given in code)
    tracker_kind: str
    tracker: Mapping[str, Any] = field(default_factory=dict)  # the adapter's own options ([tracker] less kind, map)
    map: Mapping[str, str] = field(default_factory=dict)  # where each model field lives in this tracker
    designs: str = DEFAULT_DESIGNS
    parked: tuple[str, ...] = ()  # buckets that are not the plan (the icebox)
    order: tuple[str, ...] = ()  # the plan's buckets first, in this order
    kinds: tuple[Kind, ...] = ()

    def kind(self, kind_id: str) -> Kind | None:
        return next((k for k in self.kinds if k.id == kind_id), None)

    @property
    def kind_ids(self) -> list[str]:
        return [k.id for k in self.kinds]


def folder(cfg: Config) -> Path:
    return cfg.root / cfg.sdlc.dir


def _strings(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value)


def parse(text: str, where: str) -> TaskSettings:
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise SettingsError(f"{where}: not valid TOML ({e})") from None
    problems = [f"unknown key `{k}` (known: {', '.join(sorted(TOP_KEYS))})" for k in sorted(set(raw) - TOP_KEYS)]
    tracker = raw.get("tracker")
    if not isinstance(tracker, dict) or not isinstance(tracker.get("kind"), str) or not tracker["kind"].strip():
        problems.append('[tracker] names its `kind` (an adapter: github, jira, commands, memory)')
        tracker = {"kind": ""}
    mapping = tracker.get("map", {})
    if not isinstance(mapping, dict) or not all(isinstance(v, str) for v in mapping.values()):
        problems.append("[tracker.map] maps each field to where it lives (text)")
        mapping = {}
    designs = raw.get("designs", DEFAULT_DESIGNS)
    if not isinstance(designs, str) or "{key}" not in designs or designs.startswith("/") or ".." in designs:
        problems.append('`designs` is a path inside the repo with {key} in it, e.g. "docs/designs/{key}-{slug}.md"')
        designs = DEFAULT_DESIGNS
    buckets = raw.get("buckets", {})
    if not isinstance(buckets, dict) or set(buckets) - {"parked", "order"}:
        problems.append("[buckets] has `parked` and `order`, each a list of bucket names")
        buckets = {}
    for key in ("parked", "order"):
        if key in buckets and not _strings(buckets[key]):
            problems.append(f"[buckets] {key}: a list of bucket names")
    kinds: list[Kind] = []
    for n, item in enumerate(raw.get("kinds", []) if isinstance(raw.get("kinds", []), list) else [None], 1):
        if not (isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip()
                and isinstance(item.get("department"), str) and item["department"].strip()
                and set(item) <= {"id", "department", "name"}):
            problems.append(f"[[kinds]] {n}: an `id` and its `department` (and a `name`, if the id doesn't read well)")
            continue
        if any(k.id == item["id"] for k in kinds):
            problems.append(f"[[kinds]] {n}: kind `{item['id']}` is named twice")
            continue
        kinds.append(Kind(id=item["id"], department=item["department"], name=str(item.get("name", ""))))
    if problems:
        raise SettingsError(f"{where}: " + "; ".join(problems))
    return TaskSettings(
        path=where, tracker_kind=tracker["kind"],
        tracker={k: v for k, v in tracker.items() if k not in ("kind", "map")}, map=dict(mapping),
        designs=designs, parked=tuple(buckets.get("parked", ())), order=tuple(buckets.get("order", ())),
        kinds=tuple(kinds))


def _committed(root: Path, ref: str, rel: str) -> str | None:
    got = subprocess.run(["git", "show", f"{ref}:{rel}"], cwd=root, capture_output=True, text=True)
    return got.stdout if got.returncode == 0 else None


def load(cfg: Config, ref: str = "") -> TaskSettings | None:
    """The project's task settings (None when it has none), from the checkout or as committed at `ref`."""
    rel = f"{cfg.sdlc.dir}/{FILE}"
    text = _committed(cfg.root, ref, rel) if ref else ((cfg.root / rel).read_text() if (cfg.root / rel).is_file()
                                                       else None)
    return None if text is None else parse(text, rel)


def problems(cfg: Config, project: "Project") -> list[str]:
    """Everything `factory task check` finds; empty when the settings hold. A project without them has none, unless
    it binds flows to task actions."""
    from .. import bindings as bindings_mod
    from .. import org as org_mod
    from . import port

    try:
        settings = load(cfg)
    except SettingsError as e:
        return [str(e)]
    bound = bindings_mod.problems(cfg, project)
    if settings is None:
        return bound
    found = []
    try:
        found += [f"{settings.path}: {p}" for p in port.open_tracker(settings, cfg.root, cfg.project).check()]
    except port.TrackerError as e:
        found.append(f"{settings.path}: {e}")
    org = org_mod.load()
    found += [f"{settings.path}: kind `{k.id}`: department `{k.department}` is not in the org "
              f"({', '.join(d.id for d in org.departments)})" for k in settings.kinds if org.department(k.department) is None]
    return found + bound
