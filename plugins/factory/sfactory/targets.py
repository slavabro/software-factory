"""What a flow acts on: the targets, as one registry every face reads (docs/factory-sdlc.md, "Targets"). A flow's
trigger says its target with `"on"` (and narrows it with the target's filter); a catalog action says it with `on`;
the run log keeps a run's target and subject; the engine's actions (engine/actions.py) check and start a run on one.
A new kind of subject is one entry here, with its port, and every face takes it from here.

    project       the project itself              no subject
    task          a task in the project's tracker  its id (the run's data: task)         filter: kinds
    environment   an environment in its [deploy]   its name (the run's data: environment) filter: environments

Each target names the port an action's `needs` is checked against (the task tracker's capabilities, the deploy
record's), how a subject is found and what its filter value is (a task's kind, an environment's own name), the values
its filter may name in a project, whether a subject takes one run at a time (`exclusive`), how a page names a subject,
and the Desk page that lists its flows. An action on the project names a port by what it needs (`task.create` needs
the tracker's `create`), and a choice input names its port by the list it comes from (`kinds` is the tracker's).

`check` is the one test every start of a run passes (by hand, through an action, on a schedule, on an event, in a
session): the subject exists and the flow takes it.
"""

from __future__ import annotations

import contextlib
import sqlite3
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
    exclusive: bool  # one open run on a subject at a time, whatever its flow (else one per flow and subject)
    page: str  # the Desk page that lists its flows (its nav path): /backlog, /production
    page_url: str  # that page for a project: "/backlog?project={project}"
    port: Port | None  # what an action on it is checked against; None: the port its `needs` names
    find: Callable[[Config, str], Subject] | None = None  # a subject by id; TargetError when there is none
    values: Callable[[Config], list[str] | None] = lambda cfg: []  # what its filter may name; None: can't be read
    show: Callable[[str], str] = lambda subject: subject  # a subject as a page names it
    refuses: Callable[[Config, str, Subject], str] | None = None  # why an action can't act on the subject as it is
    mention: Callable[[Config, str], str] | None = None  # how a commit or a PR names a subject without closing it
    # (the tracker's "Part of #12"); TargetError when it cannot be told

    def display(self, subject: str) -> str:
        """A subject as a page names it: "#12" for a numbered task, an environment by its name."""
        return self.show(subject) if subject else ""

    def url(self, project: str) -> str:
        from urllib.parse import quote

        return self.page_url.format(project=quote(project, safe=""))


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


def _record(cfg: Config, subject: str) -> Opened:
    from .deploy import records

    if subject:
        _environment(cfg, subject)
    elif not cfg.deploy.declared:
        raise TargetError(f"{cfg.project} declares no [deploy] in .factory.toml")
    record = records.RECORDS.get(cfg.deploy.record)
    return Opened(can=frozenset(record.can) if record is not None else frozenset(),
                  where=f"its deploy record ({cfg.deploy.record})")


def _tracker_capabilities() -> Mapping[str, str]:
    from .tasks import port

    return port.CAPABILITIES


def _record_capabilities() -> Mapping[str, str]:
    from .deploy import records

    return records.CAPABILITIES


TRACKER = Port("tracker", "the task tracker", _tracker_capabilities(), _tracker)
RECORD = Port("record", "the deploy record", _record_capabilities(), _record)
PORTS: tuple[Port, ...] = (TRACKER, RECORD)


# ---- the targets ----------------------------------------------------------------------------------------------------

def _task(cfg: Config, key: str) -> Subject:
    from .tasks.store import TaskStore

    task = TaskStore().get(cfg.project, key)
    if task is None:
        raise TargetError(f"no task {key} in {cfg.project}'s board (`factory task sync` reads the tracker again)")
    return Subject(id=task.key, title=task.title, value=task.kind,
                   fields={k: str(v) for k, v in task.to_dict().items() if isinstance(v, str)})


def _task_refuses(cfg: Config, action: str, found: Subject) -> str:
    """Why the task can't make the action's move: it is in another stage, or the project hasn't named where its
    tracker keeps the stage (the adapter's map holds "" for it). "" when it can."""
    from .tasks import port, settings
    from .tasks.model import MOVES, STATUS_WORDS, move_problems

    if problems := move_problems(_task_key(found.id), found.fields["status"], action):
        return "; ".join(problems)
    if action not in MOVES:
        return ""
    try:
        ts = settings.load(cfg)
        adapter = port.describe(ts.tracker_kind) if ts else None
    except (settings.SettingsError, port.TrackerError):
        return ""  # opening the tracker, next in the plan, says why
    to = MOVES[action][1]
    if ts and adapter and {**adapter.map, **ts.map}.get(to) == "":
        return f"this project hasn't named its {adapter.name} status for {STATUS_WORDS[to]}: set it in Tasks settings"
    return ""


def _task_mention(cfg: Config, key: str) -> str:
    """The tracker's reference to a task that a change only takes part in: merging it never closes the task."""
    from .tasks import port, settings

    try:
        found = settings.load(cfg)
        if found is None:
            raise TargetError(f"{cfg.project} keeps no tasks in a tracker ({cfg.sdlc.dir}/{settings.FILE})")
        return port.open_tracker(found, cfg.root, cfg.project).reference(key, closing=False)
    except (settings.SettingsError, port.TrackerError) as e:
        raise TargetError(str(e)) from None


def _env_subject(cfg: Config, name: str) -> Subject:
    env = _environment(cfg, name)
    return Subject(id=env.name, title=env.name, value=env.name)


def _kinds(cfg: Config) -> list[str] | None:
    from .tasks import settings

    try:
        found = settings.load(cfg)
    except settings.SettingsError:
        return None  # its own check says why
    return found.kind_ids if found else []


def _environments(cfg: Config) -> list[str] | None:
    return [e.name for e in cfg.deploy.environments]


def _task_key(key: str) -> str:
    return f"#{key}" if key.isdigit() else key


PROJECT = Target("project", "the project", "", "", "", False, exclusive=False, page="/projects",
                 page_url="/projects", port=None)
TASK = Target("task", "a task", "a task id", "task", "kinds", False, exclusive=True, page="/backlog",
              page_url="/backlog?project={project}", port=TRACKER, find=_task, values=_kinds, show=_task_key,
              refuses=_task_refuses, mention=_task_mention)
ENVIRONMENT = Target("environment", "an environment", "an environment name", "environment", "environments", True,
                     exclusive=False, page="/production", page_url="/production/project?project={project}",
                     port=RECORD, find=_env_subject, values=_environments)

TARGETS: tuple[Target, ...] = (PROJECT, TASK, ENVIRONMENT)
BY_KEY = {t.key: t for t in TARGETS}
KEYS = tuple(BY_KEY)
DATA_NAMES = frozenset(t.data for t in TARGETS if t.data)  # run data a subject takes: no action input may be named so


UNREAD = (TargetError, OSError, ValueError, sqlite3.Error)  # what reading a subject for a commit or a PR may raise


def naming(cfg: Config, target: str, subject: str) -> tuple[str, str]:
    """How a run's commits and its PR name its subject: as shown ("#12") and its reference as a PR names it ("Part of
    #12", `mention`), each "" when it cannot be read: a commit or a body is never refused for it."""
    found = BY_KEY.get(target)
    if found is None or not subject:
        return "", ""
    mention = ""
    with contextlib.suppress(*UNREAD):
        mention = found.mention(cfg, subject) if found.mention else ""
    return found.display(subject), mention


def found(cfg: Config, target: str, subject: str) -> Subject | None:
    """The run's subject as its target finds it (a task's title and kind), None when it has none or it cannot be read."""
    of = BY_KEY.get(target)
    if of is None or of.find is None or not subject:
        return None
    with contextlib.suppress(*UNREAD):
        return of.find(cfg, subject)
    return None


def title(cfg: Config, target: str, subject: str) -> str:
    """The subject's own title ("Export to CSV"), "" when it has none or it cannot be read."""
    got = found(cfg, target, subject)
    return got.title if got else ""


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
    """The environment's live instances, from its record (docs/designs/instances.md)."""
    from . import gh
    from .deploy import inventory, records

    env = _environment(cfg, subject)
    try:
        live = inventory.instances(cfg.deploy, cfg.root, records.RECORDS[cfg.deploy.record], env.name)
    except (gh.GhError, OSError) as e:
        raise TargetError(f"{env.name}'s instances can't be read from its record: {str(e)[:200]}") from None
    return tuple((i.name, i.name) for i in live)


def _flow_settings(cfg: Config, subject: str) -> tuple[tuple[str, str], ...]:
    """The settings a form can write for a flow (config.WRITABLE_FACTS), by their words."""
    from . import flowlib

    return tuple((name, s.label) for name, s in flowlib.SETTINGS.items())


def _flow_list(of: str) -> Callable[[Config, str], tuple[tuple[str, str], ...]]:
    """The flows an action on the project offers: the library's it can take, its own it can let go, the ones that need
    a setting a form can write (sfactory/flowsteps.py)."""
    def options(cfg: Config, subject: str) -> tuple[tuple[str, str], ...]:
        from . import bindings, flowsteps, sdlc

        try:
            return {"attachable_flows": flowsteps.attachable, "detachable_flows": flowsteps.detachable,
                    "configurable_flows": flowsteps.configurable}[of](cfg)
        except (sdlc.SdlcError, bindings.BindingsError) as e:
            raise TargetError(str(e)) from None
    return options


@dataclass(frozen=True)
class Choice:
    of: str  # what an input's `of` names
    port: Port | None  # where its options come from (an action that asks for one needs that port); None: no outside
    #                    system is behind the list, it is read from the project itself
    options: Callable[[Config, str], tuple[tuple[str, str], ...]]  # (value, label) for (the project, the subject)
    target: str = ""  # the only target an action asking for it may act on; "" for any


CHOICES: tuple[Choice, ...] = (
    Choice("kinds", TRACKER, _tracker_list("kinds")),
    Choice("buckets", TRACKER, _tracker_list("buckets")),
    Choice("priorities", TRACKER, _tracker_list("priorities")),
    Choice("sizes", TRACKER, _tracker_list("sizes")),
    Choice("instances", RECORD, _instances, target="environment"),  # the environment's instances, from [deploy]
    Choice("attachable_flows", None, _flow_list("attachable_flows"), target="project"),
    Choice("detachable_flows", None, _flow_list("detachable_flows"), target="project"),
    Choice("configurable_flows", None, _flow_list("configurable_flows"), target="project"),
    Choice("flow_settings", None, _flow_settings, target="project"),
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


BY_HAND = ("manual", "schedule")  # a person may start a flow as its manual triggers or its schedules would


def takes(process: Mapping[str, Any], target: str, value: str = "", kinds: tuple[str, ...] = ("manual",)) -> bool:
    """Whether a flow can be run on a subject of `target` whose filter value is `value` (a task's kind, an
    environment's name): one of its triggers of these kinds (manual, schedule, event) is on that target and lets the
    value in."""
    tgt = BY_KEY.get(target)
    return tgt is not None and any(
        isinstance(t, dict) and any(t.get(k) not in (None, False) for k in kinds) and opens_to(t, tgt, value)
        for t in process.get("triggers", []))


def check(cfg: Config, process: Mapping[str, Any], name: str, target: str, subject: str,
          kinds: tuple[str, ...] = BY_HAND) -> Subject | None:
    """The one check before a run starts, on every path: the target is known, a subject is named exactly when the
    target has subjects, the subject exists in the project, and the flow `name` takes it (a trigger of `kinds` on its
    target whose filter lets it in). Returns the subject found (None for the project); TargetError says why not."""
    tgt = BY_KEY.get(target)
    if tgt is None:
        raise TargetError(f"`{target}` is not a target ({', '.join(KEYS)})")
    if tgt.data and not subject:
        raise TargetError(f"a run on {tgt.label} names it ({tgt.names})")
    if subject and not tgt.data:
        raise TargetError(f"a run on {tgt.label} names no subject, not {subject}")
    found = tgt.find(cfg, subject) if subject and tgt.find else None
    value = found.value if found else ""
    if not takes(process, tgt.key, value, kinds):
        on = f', "on": "{tgt.key}"' if tgt.key != PROJECT.key else ""
        what = f"{tgt.label} ({tgt.display(subject)})" if subject else tgt.label
        narrow = f', "{tgt.filter}": [...]' if tgt.filter else ""
        raise TargetError(f"flow `{name}` doesn't take {what}: none of its triggers is on it and lets it in "
                          f'(e.g. {{"manual": true{on}{narrow}}})')
    return found
