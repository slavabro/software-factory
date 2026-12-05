"""A project's task settings (docs/designs/backlog.md, section 5), in its SDLC folder (`[sdlc] dir`, `.factory/`):

    tasks.toml     where tasks live (`[tracker]`, its `[tracker.map]`), the plan's buckets, the kinds of task and the
                   department each belongs to, where designs go
    actions.toml   which flow each action runs, per kind (`[task.start] feature = "feature-delivery"`); an action or a
                   kind not named runs the catalog's default flow

A project without tasks.toml has no tracker yet. `problems` is `factory task check`: the file's shape, the adapter's
check of its mapping, every department in the org, and every bound flow there, runnable in the engine and taking
tasks of its kind.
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
ACTIONS_FILE = "actions.toml"
DEFAULT_DESIGNS = "docs/designs/{key}-{slug}.md"
TOP_KEYS = frozenset({"designs", "tracker", "buckets", "kinds"})
ANY_KIND = "*"  # in actions.toml: every kind not named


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


@dataclass(frozen=True)
class Bindings:
    """action -> kind (or ANY_KIND) -> the flow it runs."""
    by_action: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    path: str = ""

    def flow(self, action: str, kind: str, default: str) -> str:
        bound = self.by_action.get(action, {})
        return bound.get(kind) or bound.get(ANY_KIND) or default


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


def parse_bindings(text: str, where: str) -> Bindings:
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise SettingsError(f"{where}: not valid TOML ({e})") from None
    out: dict[str, dict[str, str]] = {}
    problems = []
    # `[task.start]` is TOML for {"task": {"start": …}}: an action's id is its dotted path down to a table of strings
    def walk(prefix: str, table: dict[str, Any]) -> None:
        if table and all(isinstance(v, str) for v in table.values()):
            out[prefix] = dict(table)
            return
        for key, value in table.items():
            if isinstance(value, dict):
                walk(f"{prefix}.{key}" if prefix else key, value)
            else:
                problems.append(f"`{prefix}.{key}` must be a table of kind = flow")
    walk("", raw)
    if problems:
        raise SettingsError(f"{where}: " + "; ".join(problems))
    return Bindings(by_action=out, path=where)


def _committed(root: Path, ref: str, rel: str) -> str | None:
    got = subprocess.run(["git", "show", f"{ref}:{rel}"], cwd=root, capture_output=True, text=True)
    return got.stdout if got.returncode == 0 else None


def load(cfg: Config, ref: str = "") -> TaskSettings | None:
    """The project's task settings (None when it has none), from the checkout or as committed at `ref`."""
    rel = f"{cfg.sdlc.dir}/{FILE}"
    text = _committed(cfg.root, ref, rel) if ref else ((cfg.root / rel).read_text() if (cfg.root / rel).is_file()
                                                       else None)
    return None if text is None else parse(text, rel)


def load_bindings(cfg: Config, ref: str = "") -> Bindings:
    rel = f"{cfg.sdlc.dir}/{ACTIONS_FILE}"
    text = _committed(cfg.root, ref, rel) if ref else ((cfg.root / rel).read_text() if (cfg.root / rel).is_file()
                                                       else None)
    return Bindings(path=rel) if text is None else parse_bindings(text, rel)


def takes_task(process: Mapping[str, Any], kind: str) -> bool:
    """Whether a flow can be run on a task of this kind: a manual trigger with `tasks`, open to the kind."""
    for trigger in process.get("triggers", []):
        if isinstance(trigger, dict) and trigger.get("manual") is True and isinstance(trigger.get("tasks"), dict):
            kinds = trigger["tasks"].get("kinds")
            if not kinds or kind in kinds:
                return True
    return False


def problems(cfg: Config, project: "Project") -> list[str]:
    """Everything `factory task check` finds; empty when the settings hold. A project without them has none."""
    from .. import org as org_mod
    from . import port

    try:
        settings = load(cfg)
        bindings = load_bindings(cfg)
    except SettingsError as e:
        return [str(e)]
    if settings is None:
        return [f"{cfg.sdlc.dir}/{ACTIONS_FILE}: there is no {FILE} beside it"] if bindings.by_action else []
    found = []
    try:
        found += [f"{settings.path}: {p}" for p in port.open_tracker(settings, cfg.root, cfg.project).check()]
    except port.TrackerError as e:
        found.append(f"{settings.path}: {e}")
    org = org_mod.load()
    found += [f"{settings.path}: kind `{k.id}`: department `{k.department}` is not in the org "
              f"({', '.join(d.id for d in org.departments)})" for k in settings.kinds if org.department(k.department) is None]
    actions = project.catalog.actions
    for action, bound in bindings.by_action.items():
        where = f"{bindings.path}: [{action}]"
        if action not in actions:
            found.append(f"{where}: no action `{action}` (the catalog's: {', '.join(sorted(actions))})")
            continue
        for kind, flow in bound.items():
            if kind != ANY_KIND and settings.kind(kind) is None:
                found.append(f"{where}: `{kind}` is not one of the kinds ({', '.join(settings.kind_ids)})")
            process = project.processes.get(flow)
            if process is None:
                found.append(f"{where}: {kind} runs flow `{flow}`, which isn't one of the project's")
                continue
            if "engine" not in process.get("runs_in", []):
                found.append(f"{where}: flow `{flow}` doesn't run in the engine (runs_in)")
            if actions[action]["on"] == "task" and not takes_task(process, "" if kind == ANY_KIND else kind):
                found.append(f"{where}: flow `{flow}` doesn't take {kind if kind != ANY_KIND else 'every'} task "
                             '(a manual trigger with "tasks")')
    return found
