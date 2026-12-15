"""Which flow each catalog action runs in a project: `.factory/actions.toml` (in its SDLC folder, `[sdlc] dir`),
keyed by the action's target's filter value (sfactory/targets.py): a task's kind, an environment's name, or `*` for
every one not named. An action, or a value, not named runs the catalog's default flow.

    [task.start]
    feature = "feature-delivery"
    "*" = "review"

    [env.restart]                   # an action on an environment: by its name
    production = "careful-restart"

`problems` is part of `factory sdlc check` and `factory task check`: each binding names a catalog action, a value its
target has (a kind in tasks.toml, an environment in [deploy]; `*` for an action on the project), and a flow of the
project's that runs in the engine and takes that subject.
"""

from __future__ import annotations

import subprocess
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import targets
from .config import Config

if TYPE_CHECKING:
    from .sdlc import Project

FILE = "actions.toml"
ANY = "*"  # every value not named


class BindingsError(ValueError):
    """The file is malformed; the message names it and what to fix."""


@dataclass(frozen=True)
class Bindings:
    """action -> filter value (or ANY) -> the flow it runs."""
    by_action: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    path: str = ""

    def flow(self, action: str, value: str, default: str) -> str:
        bound = self.by_action.get(action, {})
        return bound.get(value) or bound.get(ANY) or default


def parse(text: str, where: str) -> Bindings:
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise BindingsError(f"{where}: not valid TOML ({e})") from None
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
                problems.append(f"`{prefix}.{key}` must be a table of value = flow")
    walk("", raw)
    if problems:
        raise BindingsError(f"{where}: " + "; ".join(problems))
    return Bindings(by_action=out, path=where)


def load(cfg: Config, ref: str = "") -> Bindings:
    """The project's bindings, from the checkout or as committed at `ref` (none when it has no file)."""
    rel = f"{cfg.sdlc.dir}/{FILE}"
    if ref:
        got = subprocess.run(["git", "show", f"{ref}:{rel}"], cwd=cfg.root, capture_output=True, text=True)
        text = got.stdout if got.returncode == 0 else None
    else:
        text = (cfg.root / rel).read_text() if (cfg.root / rel).is_file() else None
    return with_departments(cfg, Bindings(path=rel) if text is None else parse(text, rel), ref)


def with_departments(cfg: Config, bound: Bindings, ref: str = "") -> Bindings:
    """The project's bindings, then the factory's default per department for the kinds the project's tasks.toml gives that
    department (`[actions."task.start"] by_department` in the catalog): a kind the project binds, or every kind (`*`), keeps its
    own. So the kinds are the project's words and the departments the factory's, and no project writes a line to get its
    department's flow."""
    from . import sdlc
    from .tasks import settings as tasks_settings

    try:
        kinds = tasks_settings.load(cfg, ref)  # as committed at the same ref the bindings are
    except tasks_settings.SettingsError:
        return bound  # `factory task check` says what is wrong with tasks.toml; a binding is not the place to crash on it
    if kinds is None:
        return bound
    by_action = {action: dict(table) for action, table in bound.by_action.items()}
    for action, spec in sdlc.load_catalog().actions.items():
        defaults = spec.get("by_department") or {}
        table = by_action.setdefault(action, {})
        if ANY in table:
            continue
        for kind in kinds.kinds:
            if kind.id not in table and kind.department in defaults:
                table[kind.id] = defaults[kind.department]
    return Bindings(by_action=by_action, path=bound.path)


def problems(cfg: Config, project: "Project") -> list[str]:
    """Everything wrong with the project's bindings; empty when they hold (or it has none)."""
    try:
        bindings = load(cfg)
    except BindingsError as e:
        return [str(e)]
    actions = project.catalog.actions
    found = []
    for action, bound in bindings.by_action.items():
        where = f"{bindings.path}: [{action}]"
        if action not in actions:
            found.append(f"{where}: no action `{action}` (the catalog's: {', '.join(sorted(actions))})")
            continue
        target = targets.BY_KEY[actions[action]["on"]]
        values = target.values(cfg)  # None when they can't be read: their own check says why
        for value, flow in bound.items():
            if value != ANY and not target.filter:
                found.append(f"{where}: an action on {target.label} binds one flow, under `\"{ANY}\"`")
            elif value != ANY and values is not None and value not in values:
                found.append(f"{where}: `{value}` is not one of its {target.filter} ({', '.join(values) or 'none'})")
            process = project.processes.get(flow)
            if process is None:
                found.append(f"{where}: {value} runs flow `{flow}`, which isn't one of the project's")
                continue
            if "engine" not in process.get("runs_in", []):
                found.append(f"{where}: flow `{flow}` doesn't run in the engine (runs_in)")
            if not targets.takes(process, target.key, "" if value == ANY else value):
                on = f', "on": "{target.key}"' if target.key != targets.PROJECT.key else ""
                found.append(f"{where}: flow `{flow}` doesn't take "
                             f"{target.label if value == ANY else f'{value} ({target.label})'} "
                             f'(a manual trigger: {{"manual": true{on}}})')
    return found
