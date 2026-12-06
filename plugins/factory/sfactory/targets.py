"""What a flow acts on: the targets, as one registry every face reads (docs/factory-sdlc.md, "Targets"). A flow's
trigger says its target with `"on"` (and narrows it with the target's filter); a catalog action says it with `on`;
the run log keeps a run's target and subject; the engine's actions (engine/actions.py) check and start a run on one.
A new kind of subject is one entry here, with its port, and every face takes it from here.

    project       the project itself              no subject
    task          a task in the project's tracker  its id (the run's data: task)         filter: kinds
    environment   an environment in its [deploy]   its name (the run's data: environment) filter: environments

Each target names the port an action's `needs` is checked against (the task tracker's capabilities, the deploy
record's), how a subject is found and what its filter value is (a task's kind, an environment's own name), and the
Desk page that lists its flows. An action on the project names a port by what it needs (`task.create` needs the
tracker's `create`), and a choice input names its port by the list it comes from (`kinds` is the tracker's).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .config import Config


class TargetError(ValueError):
    """A subject that isn't there, or a port that can't be opened: the message says why, in words."""


@dataclass(frozen=True)
class Opened:
    """A port as it is for one project: what it can do now, and where it is, in words."""
    can: frozenset[str]
    where: str


@dataclass(frozen=True)
class Port:
    """What an action's `needs` is checked against: a capability is one of `capabilities` (name → what it lets an
    action do, as a sentence's end), and `open` says what this project's port can do now."""
    key: str
    label: str  # "the task tracker"
    capabilities: Mapping[str, str]
    open: Callable[[Config, str], Opened]  # (the project, the subject or "") → what it can do; TargetError


@dataclass(frozen=True)
class Subject:
    """One subject of a target, found: its id, how a page names it, its filter value, and the fields an action's
    inputs start from (a task's own, for a change)."""
    id: str
    title: str
    value: str  # the filter value (a task's kind, an environment's name)
    fields: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Target:
    key: str  # what a trigger's or an action's `on` names
    label: str  # the target as a page says it: "a task"
    names: str  # what names a subject: "a task id"; "" when it has none
    data: str  # the run's data name of its subject ($FACTORY_DATA_<DATA>); "" when it has none
    filter: str  # a trigger's key narrowing which subjects it takes ("kinds"); "" when it takes no filter
    filter_names_subjects: bool  # its filter's values are subjects themselves (a schedule on it names one)
    page: str  # the Desk page that lists its flows: backlog, production; "" for none
    port: Port | None  # what an action on it is checked against; None: the port its `needs` names
    find: Callable[[Config, str], Subject] | None = None  # a subject by id; TargetError when there is none


# ---- the ports ------------------------------------------------------------------------------------------------------

def _tracker(cfg: Config, subject: str) -> Opened:
    from .tasks import port, settings

    try:
        found = settings.load(cfg)
    except settings.SettingsError as e:
        raise TargetError(str(e)) from None
    if found is None:
        raise TargetError(f"{cfg.project} keeps no tasks in a tracker yet ({cfg.sdlc.dir}/{settings.FILE})")
    try:
        tracker = port.open_tracker(found, cfg.root, cfg.project)
    except port.TrackerError as e:
        raise TargetError(str(e)) from None
    return Opened(can=frozenset(tracker.can), where=tracker.where())


def _environment(cfg: Config, name: str) -> Any:
    deploy = cfg.deploy
    if not deploy.declared:
        raise TargetError(f"{cfg.project} declares no [deploy] in .factory.toml, so it has no environments")
    env = next((e for e in deploy.environments if e.name == name), None)
    if env is None:
        raise TargetError(f"{cfg.project}'s [deploy] names no environment {name!r} (it has "
                          f"{', '.join(e.name for e in deploy.environments) or 'none'})")
    return env


RECORD_CAPABILITIES = {"request": "take a deploy request", "pause": "pause and resume an environment's deploys"}


def _record(cfg: Config, subject: str) -> Opened:
    from .deploy import records

    if subject:
        _environment(cfg, subject)
    elif not cfg.deploy.declared:
        raise TargetError(f"{cfg.project} declares no [deploy] in .factory.toml")
    record = records.RECORDS.get(cfg.deploy.record)
    can = frozenset(RECORD_CAPABILITIES) if record is not None and record.takes_requests else frozenset()
    return Opened(can=can, where=f"its deploy record ({cfg.deploy.record})")


def _tracker_capabilities() -> Mapping[str, str]:
    from .tasks import port

    return port.CAPABILITIES


TRACKER = Port("tracker", "the task tracker", _tracker_capabilities(), _tracker)
RECORD = Port("record", "the deploy record", RECORD_CAPABILITIES, _record)
PORTS: tuple[Port, ...] = (TRACKER, RECORD)


# ---- the targets ----------------------------------------------------------------------------------------------------

def _task(cfg: Config, key: str) -> Subject:
    from .tasks.store import TaskStore

    task = TaskStore().get(cfg.project, key)
    if task is None:
        raise TargetError(f"no task {key} in {cfg.project}'s board (`factory task sync` reads the tracker again)")
    return Subject(id=task.key, title=task.title, value=task.kind,
                   fields={k: str(v) for k, v in task.to_dict().items() if isinstance(v, str)})


def _env_subject(cfg: Config, name: str) -> Subject:
    env = _environment(cfg, name)
    return Subject(id=env.name, title=env.name, value=env.name)


PROJECT = Target("project", "the project", "", "", "", False, "", None)
TASK = Target("task", "a task", "a task id", "task", "kinds", False, "backlog", TRACKER, _task)
ENVIRONMENT = Target("environment", "an environment", "an environment name", "environment", "environments", True,
                     "production", RECORD, _env_subject)

TARGETS: tuple[Target, ...] = (PROJECT, TASK, ENVIRONMENT)
BY_KEY = {t.key: t for t in TARGETS}
KEYS = tuple(BY_KEY)
DATA_NAMES = frozenset(t.data for t in TARGETS if t.data)  # run data a subject takes: no action input may be named so


def port_of(target: Target, needs: str) -> Port | None:
    """The port an action's `needs` is checked against: its target's, else the one that offers it."""
    if target.port is not None:
        return target.port
    return next((p for p in PORTS if needs in p.capabilities), None)


# ---- the lists a choice input's options come from ------------------------------------------------------------------

def _tracker_list(of: str) -> Callable[[Config, str], tuple[tuple[str, str], ...]]:
    def options(cfg: Config, subject: str) -> tuple[tuple[str, str], ...]:
        from . import board
        from .tasks import model, settings
        from .tasks.store import TaskStore

        if of == "priorities":
            return tuple((p, p) for p in model.PRIORITIES)
        if of == "sizes":
            return tuple((s, s) for s in model.SIZES)
        try:
            found = settings.load(cfg)
        except settings.SettingsError as e:
            raise TargetError(str(e)) from None
        if found is None:
            raise TargetError(f"{cfg.project} keeps no tasks in a tracker yet ({cfg.sdlc.dir}/{settings.FILE})")
        if of == "kinds":
            return tuple((k.id, k.label) for k in found.kinds)
        store = TaskStore()
        return tuple((b, b) for b in board.bucket_order(found, store.buckets(cfg.project), store.tasks(cfg.project))
                     if b)
    return options


def _instances(cfg: Config, subject: str) -> tuple[tuple[str, str], ...]:
    return tuple((i.name, i.name) for i in _environment(cfg, subject).instances)


@dataclass(frozen=True)
class Choice:
    of: str  # what an input's `of` names
    port: Port  # where its options come from: an action that asks for one needs that port
    options: Callable[[Config, str], tuple[tuple[str, str], ...]]  # (value, label) for (the project, the subject)
    target: str = ""  # the only target an action asking for it may act on; "" for any


CHOICES: tuple[Choice, ...] = (
    Choice("kinds", TRACKER, _tracker_list("kinds")),
    Choice("buckets", TRACKER, _tracker_list("buckets")),
    Choice("priorities", TRACKER, _tracker_list("priorities")),
    Choice("sizes", TRACKER, _tracker_list("sizes")),
    Choice("instances", RECORD, _instances, target="environment"),  # the environment's instances, from [deploy]
)
CHOICE_BY_OF = {c.of: c for c in CHOICES}


# ---- what a flow takes ----------------------------------------------------------------------------------------------

def trigger_target(trigger: Mapping[str, Any]) -> Target:
    """The target a trigger names with `on` (the project when it names none)."""
    return BY_KEY.get(str(trigger.get("on", PROJECT.key)), PROJECT)


def opens_to(trigger: Mapping[str, Any], target: Target, value: str) -> bool:
    """Whether a trigger is on `target` and its filter lets a subject with this filter value in (no filter: every
    subject)."""
    if trigger_target(trigger).key != target.key:
        return False
    allowed = trigger.get(target.filter) if target.filter else None
    return not allowed or value in allowed


def scheduled_on(trigger: Mapping[str, Any]) -> tuple[str, str]:
    """(target, subject) a `schedule:` trigger's runs act on: the one subject its filter names (sdlc checks it names
    one), or the project."""
    target = trigger_target(trigger)
    names = trigger.get(target.filter) if target.filter_names_subjects else None
    return (target.key, str(names[0])) if isinstance(names, list) and names else (PROJECT.key, "")


def takes(process: Mapping[str, Any], target: str, value: str = "") -> bool:
    """Whether a flow can be run by hand on a subject of `target` whose filter value is `value` (a task's kind, an
    environment's name): one of its manual triggers is on that target and lets the value in."""
    tgt = BY_KEY.get(target)
    return tgt is not None and any(
        isinstance(t, dict) and t.get("manual") is True and opens_to(t, tgt, value)
        for t in process.get("triggers", []))
