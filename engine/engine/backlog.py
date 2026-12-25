"""The service for a project's tasks (docs/designs/backlog.md): its board, its tracker settings and its feed, shared
by the Desk, `factory engine task …` (and so `factory task …`) and the API. Functions return dataclasses and print
nothing; a refusal is an `ops.OpError` with the reason in words.

Every change is a flow run (CLAUDE.md rule 9): an action on a task, or a new one, is a catalog action, checked and
started by engine/actions.py like an action on any target. Reads come from the projection feeds keep current
(sfactory/board.py composes them); a page never waits on a tracker.

Feeds (backlog.md §6): one FeedWorkflow per project with a tracker (engine/feeds.py, kind `tasks`, engine/feedkinds.py),
poked when a change should show at once (`poke`).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from temporalio.client import Client

from engine import feeds, ops, settings_change
from engine.activities import flows as flow_acts
from engine.factory import bindings as factory_bindings
from engine.factory import board as factory_board
from engine.factory import dispatch as factory_dispatch
from engine.factory import org as factory_org
from engine.factory import runlog as factory_runlog
from engine.factory import tasks_form, tasks_port, tasks_settings, tasks_store
from engine.models import FlowRef
from engine.recorded import recorded
from engine.settings import EngineSettings

Who = ops.Who


def _project(settings: EngineSettings, project_id: str) -> tuple[Path, FlowRef]:
    root, _ = ops._sdlc_repo(settings, project_id)
    return root, FlowRef(repo=str(root), project_id=project_id, process="")


# ---- reads ------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class BoardView:
    board: Any  # sfactory.board.Board
    settings: tasks_settings.TaskSettings
    bindings: factory_bindings.Bindings
    actions: dict[str, dict[str, Any]]  # the catalog's
    default_flow: str
    can: frozenset[str]  # what the tracker can do: the faces hide what it can't


def board(settings: EngineSettings, project_id: str, filters: Any) -> BoardView:
    """The project's board as its default branch defines it, from the projection and the run log."""
    _, ref = _project(settings, project_id)
    with flow_acts.merged(ref) as project:
        return _board_of(project, project_id, filters)


def board_if_any(settings: EngineSettings, project_id: str, filters: Any) -> BoardView | None:
    """The board, or None when the project keeps no tasks in a tracker: one read of its default branch (the Backlog
    page reads every project this way)."""
    _, ref = _project(settings, project_id)
    with flow_acts.merged(ref) as project:
        try:
            if tasks_settings.load(project.cfg) is None:
                return None
        except tasks_settings.SettingsError as e:
            raise ops.OpError(str(e)) from None
        return _board_of(project, project_id, filters)


def _board_of(project: Any, project_id: str, filters: Any) -> BoardView:
    try:
        built, task_settings, bindings = factory_board.load(project, filters)
    except factory_board.BoardError as e:
        raise ops.OpError(str(e)) from None
    try:
        can = tasks_port.open_tracker(task_settings, project.cfg.root, project_id).can
    except tasks_port.TrackerError:
        can = frozenset()
    return BoardView(board=built, settings=task_settings, bindings=bindings,
                     actions=dict(project.catalog.actions),
                     default_flow=str(project.catalog.actions.get("task.start", {}).get("flow", "")), can=can)


def dispatch_queue(settings: EngineSettings, project_id: str) -> Any:
    """What the dispatch flow would see now, whatever the page's filters hide."""
    _, ref = _project(settings, project_id)
    with flow_acts.merged(ref) as project:
        try:
            return factory_dispatch.of_project(project, factory_runlog.open_runs(), ops.waiting_ids(settings),
                                               settings.max_parallel)
        except factory_board.BoardError as e:
            raise ops.OpError(str(e)) from None


def dispatch_flow(settings: EngineSettings, project_id: str) -> str:
    """The project's dispatch flow, as merged (dispatch.flow_id: found by its starting step); "" when it has none."""
    _, ref = _project(settings, project_id)
    with flow_acts.merged(ref) as project:
        return str(factory_dispatch.flow_id(project))


def dispatch_passed_over(project_id: str, flow_id: str) -> dict[str, str]:
    """Task -> why the last triage left it, for the strip."""
    return dict(factory_dispatch.passed_over(project_id, flow_id, datetime.now(timezone.utc)))


def runnable(view: BoardView, card: Any) -> list[tuple[Any, bool]]:
    """Run ▸ for a card: (flow, bound) in order, the bound one first."""
    out: list[tuple[Any, bool]] = factory_board.runnable(view.settings, view.bindings, view.board.flows,
                                                          card.task.kind, view.default_flow)
    return out


def has_tracker(settings: EngineSettings, project_id: str) -> bool:
    """Whether the project keeps its tasks in a tracker (its default branch has the settings)."""
    try:
        _, ref = _project(settings, project_id)
        with flow_acts.merged(ref) as project:
            return tasks_settings.load(project.cfg) is not None
    except Exception:  # noqa: BLE001 — a project that can't be read has no board to offer
        return False


# ---- the project's tracker settings (the Tasks settings page) ---------------------------------------------------

@dataclass(frozen=True)
class SettingsView:
    project: str
    path: str  # the file, repo-relative
    exists: bool
    kinds_known: tuple[str, ...]  # every adapter's kind
    settings: tasks_settings.TaskSettings | None
    where: str  # the tracker in words
    link: str
    can: frozenset[str]
    problems: tuple[str, ...]  # `factory task check`
    feed: Any  # tasks_store.Feed | None
    pull_seconds: int
    reconcile_seconds: int
    tasks: tuple[Any, ...] = ()  # the projection's tasks: what the settings are read against
    buckets: tuple[Any, ...] = ()  # the tracker's buckets (milestones), as the feed last read them
    departments: tuple[tuple[str, str], ...] = ()  # (id, name), the org's
    bindings: factory_bindings.Bindings | None = None
    start_flow: str = ""  # the flow task.start runs when no kind binds one


def settings_view(settings: EngineSettings, project_id: str) -> SettingsView:
    _, ref = _project(settings, project_id)
    store = tasks_store.TaskStore()
    data = dict(tasks=tuple(store.tasks(project_id)), buckets=tuple(store.buckets(project_id)),
                departments=tuple((d.id, d.name or d.id) for d in factory_org.load().departments))
    with flow_acts.merged(ref) as project:
        cfg = project.cfg
        path = f"{cfg.sdlc.dir}/{tasks_settings.FILE}"
        start = str(project.catalog.actions.get("task.start", {}).get("flow", ""))
        try:
            ts = tasks_settings.load(cfg)
            bindings = factory_bindings.load(cfg)
        except (tasks_settings.SettingsError, factory_bindings.BindingsError) as e:
            return SettingsView(project_id, path, True, tuple(tasks_port.kinds()), None, "", "", frozenset(), (str(e),),
                                None, 0, 0, start_flow=start, **data)
        problems = tuple(tasks_settings.problems(cfg, project))
        where, link, can = "", "", frozenset[str]()
        if ts is not None:
            try:
                tracker = tasks_port.open_tracker(ts, cfg.root, project_id)
                where, link, can = tracker.where(), tracker.link(), tracker.can
            except tasks_port.TrackerError as e:
                problems += (str(e),)
    pull, reconcile = feeds.intervals(settings, feeds.kinds()["tasks"], project_id)
    return SettingsView(project_id, path, ts is not None, tuple(k for k in tasks_port.kinds() if k != "memory"), ts,
                        where, link, can, problems, store.feed(project_id), pull, reconcile, bindings=bindings,
                        start_flow=start, **data)


def _asked(view: SettingsView, form: dict[str, str]) -> tasks_settings.TaskSettings:
    """The settings a change asks for (sfactory/tasks/form.py: the fields, by the same names on every face)."""
    try:
        return tasks_form.settings_from_form(view.settings, view.path, form)
    except tasks_settings.SettingsError as e:
        raise ops.OpError(str(e)) from None


def settings_changes(before: tasks_settings.TaskSettings | None,
                     after: tasks_settings.TaskSettings) -> list[tuple[str, str, str]]:
    """(what, now, after) for each thing a change changes, in the page's words: the confirm page and the API's
    preview show these, the file follows."""
    out: list[tuple[str, str, str]] = []

    def name(kind: str) -> str:
        return tasks_port.describe(kind).name if kind in tasks_port.kinds() else kind
    b_kind = before.tracker_kind if before else ""
    if b_kind != after.tracker_kind:
        out.append(("Source", name(b_kind) if b_kind else "none", name(after.tracker_kind)))
    b_opts = dict(before.tracker) if before and b_kind == after.tracker_kind else {}
    for key in dict.fromkeys([*b_opts, *after.tracker]):
        old, new = b_opts.get(key, ""), after.tracker.get(key, "")
        if old != new and (isinstance(old, str) and isinstance(new, str)):
            out.append((f"Source: {key}", old or "—", new or "—"))
    def effective(ts: tasks_settings.TaskSettings | None) -> dict[str, str]:  # the source's default, then the file's
        if ts is None:
            return {}
        return {**(tasks_port.describe(ts.tracker_kind).map if ts.tracker_kind in tasks_port.kinds() else {}),
                **ts.map}
    b_map, a_map = effective(before), effective(after)
    for key in dict.fromkeys([*b_map, *a_map]):
        if b_map.get(key, "") != a_map.get(key, ""):
            out.append((f"{key.replace('_', ' ').capitalize()} is read from", b_map.get(key, "") or "—",
                        a_map.get(key, "") or "—"))
    b_kinds = {k.id: k for k in (before.kinds if before else ())}
    a_kinds = {k.id: k for k in after.kinds}

    def kind_words(k: tasks_settings.Kind) -> str:
        return f"{k.label} · {k.department}"
    for kid in dict.fromkeys([*b_kinds, *a_kinds]):
        old_k, new_k = b_kinds.get(kid), a_kinds.get(kid)
        if old_k != new_k:
            out.append((f"Kind {kid}", kind_words(old_k) if old_k else "—", kind_words(new_k) if new_k else "removed"))
    if [k.id for k in (before.kinds if before else ())] != [k.id for k in after.kinds] and \
            set(b_kinds) == set(a_kinds):
        out.append(("Kinds' order", ", ".join(b_kinds), ", ".join(a_kinds)))
    if (before.order if before else ()) != after.order:
        out.append(("The plan, in order", "\n".join(before.order) if before and before.order else "—",
                    "\n".join(after.order) or "—"))
    if (before.parked if before else ()) != after.parked:
        out.append(("Parked", ", ".join(before.parked) if before and before.parked else "—",
                    ", ".join(after.parked) or "—"))
    if (before.designs if before else tasks_settings.DEFAULT_DESIGNS) != after.designs:
        out.append(("Designs are written to", before.designs if before else "—", after.designs))
    return out


def settings_preview(settings: EngineSettings, project_id: str,
                     form: dict[str, str]) -> tuple[str, str, list[tuple[str, str, str]]]:
    """(the file now, the file after, what changes): what a change on the Tasks page would write, nothing written."""
    view = settings_view(settings, project_id)
    made = _asked(view, form)
    return (tasks_form.render_settings(view.settings) if view.settings else "", tasks_form.render_settings(made),
            settings_changes(view.settings, made))


async def settings_save(client: Client, settings: EngineSettings, project_id: str, form: dict[str, str],
                        who: Who = "cli", person: bool = True) -> dict[str, str]:
    """The change to the project's tasks.toml as one PR (D-14: a setting changes by a reviewed PR), checked here as
    its preview was, then opened by the settings.change flow (engine/settings_change.py); logged."""
    view = await asyncio.to_thread(settings_view, settings, project_id)
    _asked(view, form)
    made = await settings_change.change(client, settings, project_id, "tasks", "", form, who, person)
    ops.log_action(settings, who, "tasks-settings", project_id, None, {"workflow": made["workflow"]})
    return made


# ---- feeds ------------------------------------------------------------------------------------------------------

def _tried(project_id: str) -> tuple[str, str]:
    """When the project's tracker was last read, and last failed to be: either one moving is a read that ended."""
    feed = tasks_store.TaskStore().feed(project_id)
    return (feed.read_at, feed.error_at) if feed else ("", "")


async def poke(client: Client, settings: EngineSettings, project_id: str, full: bool = False, who: Who = "cli") -> str:
    """Ask the project's feed to read its tracker now (a full read with `full`)."""
    from engine import feeds

    _project(settings, project_id)  # a project the engine serves
    before = _tried(project_id)
    if not await feeds.poke(client, settings, "tasks", project_id, full):
        started = await feeds.ensure(client, settings)  # not running yet: started, and it reads at once
        if not any(line.startswith(f"feed {project_id}/tasks") for line in started):
            raise ops.OpError(f"{project_id} has no feed: its default branch keeps no tasks in a tracker") from None
    ops.log_action(settings, who, "feed-read", project_id, None, "full" if full else "changes")
    done = await recorded(lambda: _tried(project_id) != before)
    return f"{project_id}: {'read' if done else 'reading'} {'everything' if full else 'what changed'}"
