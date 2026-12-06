"""The service for a project's tasks (docs/designs/backlog.md): the one owner of every read and action on them,
shared by the Desk, `factory engine task …` (and so `factory task …`) and the API. Functions return dataclasses and
print nothing; a refusal is an `ops.OpError` with the reason in words.

Every change is a flow run (CLAUDE.md rule 9): `plan` checks an action against the catalog, the project's settings
and the tracker's capabilities and says what would run; `act` starts the flow bound to it. Reads come from the
projection feeds keep current (sfactory/board.py composes them); a page never waits on a tracker.

Feeds (backlog.md §6): one FeedWorkflow per project with a tracker, kept running like the schedules (`ensure_feeds`),
poked when a change should show at once (`poke`).
"""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.service import RPCError, RPCStatusCode

from engine import ops
from engine.activities import flows as flow_acts
from engine.factory import board as factory_board
from engine.factory import org as factory_org
from engine.factory import config as factory_config
from engine.factory import flow as factory_flow
from engine.factory import runlog as factory_runlog
from engine.factory import tasks_model, tasks_port, tasks_settings, tasks_store
from engine.models import FeedRef, FeedState, FlowInput, FlowRef
from engine.settings import TASK_QUEUE, EngineSettings

Who = ops.Who
TASK_ACTIONS_LOG = "task-act"


def _project(settings: EngineSettings, project_id: str) -> tuple[Path, FlowRef]:
    root, _ = ops._sdlc_repo(settings, project_id)
    return root, FlowRef(repo=str(root), project_id=project_id, process="")


@dataclass(frozen=True)
class Input:
    name: str
    label: str
    type: str  # text, long, choice
    required: bool
    help: str
    options: tuple[tuple[str, str], ...] = ()  # (value, label) for a choice
    value: str = ""  # what it holds now (the task's, for a change)


@dataclass(frozen=True)
class Plan:
    """What an action would do, before anything runs: shown as its preview, and refused with why when it can't."""
    project: str
    action: str
    action_name: str
    does: str
    on: str  # project or task
    task: tasks_model.Task | None
    flow: str
    flow_name: str
    flow_department: str
    flow_factory: bool  # the factory's default flow, not the project's own
    steps: tuple[str, ...]  # the flow's steps, in words
    light: bool  # no step needs the code: it starts at once
    spends: bool  # it runs agents
    inputs: tuple[Input, ...]
    given: dict[str, str] = field(default_factory=dict)
    refused: str = ""

    @property
    def ok(self) -> bool:
        return not self.refused


@dataclass(frozen=True)
class Acted:
    plan: Plan
    workflow_id: str


def _choices(of: str, settings: tasks_settings.TaskSettings, buckets: list[str]) -> tuple[tuple[str, str], ...]:
    if of == "kinds":
        return tuple((k.id, k.label) for k in settings.kinds)
    if of == "buckets":
        return tuple((b, b) for b in buckets if b)
    if of == "priorities":
        return tuple((p, p) for p in tasks_model.PRIORITIES)
    return tuple((s, s) for s in tasks_model.SIZES)


def plan(settings: EngineSettings, project_id: str, action: str, task: str = "", flow: str = "",
         given: dict[str, str] | None = None) -> Plan:
    """Check an action and say what it would run (nothing is started). `flow`: run this flow instead of the one the
    action is bound to (Run ▸), when it takes the task."""
    given = {k: v for k, v in (given or {}).items() if v is not None}
    root, ref = _project(settings, project_id)
    store = tasks_store.TaskStore()
    with flow_acts.merged(ref) as project:
        catalog = project.catalog.actions
        if action not in catalog:
            raise ops.OpError(f"no action `{action}` (the catalog's: {', '.join(sorted(catalog))})")
        spec = catalog[action]
        try:
            task_settings = tasks_settings.load(project.cfg)
            bindings = tasks_settings.load_bindings(project.cfg)
        except tasks_settings.SettingsError as e:
            raise ops.OpError(str(e)) from None
        if task_settings is None:
            raise ops.OpError(f"{project_id} keeps no tasks in a tracker yet ({project.cfg.sdlc.dir}/tasks.toml)")
        the_task = store.get(project_id, task) if task else None
        buckets = factory_board.bucket_order(task_settings, store.buckets(project_id), store.tasks(project_id))
        inputs = tuple(Input(name=i["name"], label=i["label"], type=i["type"], required=bool(i.get("required")),
                             help=str(i.get("help", "")),
                             options=_choices(i.get("of", ""), task_settings, buckets) if i["type"] == "choice" else (),
                             value=str(getattr(the_task, i["name"], "") or "") if the_task else "")
                       for i in spec.get("inputs", []))
        kind = the_task.kind if the_task else given.get("kind", "")
        chosen = flow or bindings.flow(action, kind, spec["flow"])
        process = project.processes.get(chosen)
        refused = ""
        if spec["on"] == "task" and not task:
            refused = f"{spec['name']} acts on a task: name it"
        elif spec["on"] == "task" and the_task is None:
            refused = f"no task {task} in {project_id}'s board (`factory task sync` reads the tracker again)"
        elif process is None:
            refused = f"{project_id} has no flow `{chosen}`"
        elif flow and spec["on"] == "task" and not tasks_settings.takes_task(process, kind):
            refused = f"flow `{chosen}` doesn't take a {kind or 'task without a'} kind task"
        elif "engine" not in process.get("runs_in", []):
            refused = f"flow `{chosen}` doesn't run in the engine (runs_in)"
        unknown = sorted(set(given) - {i.name for i in inputs})
        if not refused and unknown:
            refused = f"{spec['name']} doesn't take {', '.join(unknown)}"
        for i in inputs:
            value = given.get(i.name, "")
            if refused:
                break
            if i.required and not value.strip():
                refused = f"{i.label} is required"
            elif value and i.type == "choice" and value not in {v for v, _ in i.options}:
                refused = f"{i.label}: one of {', '.join(v for v, _ in i.options) or 'nothing yet'}"
        if not refused and spec.get("needs"):
            try:
                tracker = tasks_port.open_tracker(task_settings, project.cfg.root, project_id)
                if spec["needs"] not in tracker.can:
                    refused = f"{tracker.where()} can't {tasks_port.CAPABILITIES.get(spec['needs'], spec['needs'])}"
            except tasks_port.TrackerError as e:
                refused = str(e)
        light = spends = False
        steps: tuple[str, ...] = ()
        if process is not None:
            light = not factory_flow.needs_checkout(project, chosen)
            spends = factory_flow.has_agents(project, chosen)
            steps = tuple(str(e["name"]) for e in factory_flow.plan(project, chosen))
        if not refused and spends and not settings.unattended:
            refused = "the spend switch is off, and this flow runs agents (turn it on, on the Engine page)"
        if not refused and the_task is not None:
            busy = [r for r in factory_runlog.open_runs() if r.project == project_id and r.task == task]
            if busy:
                refused = f"{busy[0].process} is running on {task} ({busy[0].id}): one run on a task at a time"
        return Plan(project=project_id, action=action, action_name=spec["name"], does=spec["does"], on=spec["on"],
                    task=the_task, flow=chosen, flow_name=str((process or {}).get("name", chosen)),
                    flow_department=str((process or {}).get("department", "")),
                    flow_factory=chosen in project.factory_flows, steps=steps, light=light, spends=spends,
                    inputs=inputs, given=given, refused=refused)


async def act(client: Client, settings: EngineSettings, project_id: str, action: str, task: str = "", flow: str = "",
              given: dict[str, str] | None = None, who: Who = "cli") -> Acted:
    """Start the flow bound to the action (or `flow`), with what it was given as the run's data; logged."""
    checked = await asyncio.to_thread(plan, settings, project_id, action, task, flow, given)
    if not checked.ok:
        raise ops.OpError(checked.refused)
    root, ref = _project(settings, project_id)
    data = {"action": action, **({"task": task} if task else {}), **{k: v for k, v in checked.given.items() if v}}
    key = f"task-{task}" if task else f"{action.split('.')[-1]}-{uuid.uuid4().hex[:8]}"
    try:
        workflow_id = await flow_acts.start_flow(
            client, FlowInput(ref=ref.model_copy(update={"process": checked.flow}), task=task, trigger="manual",
                              data=data), key)
    except RPCError as e:
        if e.status == RPCStatusCode.ALREADY_EXISTS:
            raise ops.OpError(f"a run of {checked.flow} on {task} is already starting") from None
        raise
    ops.log_action(settings, who, TASK_ACTIONS_LOG, f"{project_id}/{action}" + (f"/{task}" if task else ""), None,
                   {"flow": checked.flow, "workflow": workflow_id, "given": checked.given})
    return Acted(plan=checked, workflow_id=workflow_id)


# ---- reads ------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class BoardView:
    board: Any  # sfactory.board.Board
    settings: tasks_settings.TaskSettings
    bindings: tasks_settings.Bindings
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
                     default_flow=str(project.catalog.actions.get("task.start", {}).get("flow", "review")), can=can)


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
    bindings: tasks_settings.Bindings | None = None
    start_flow: str = ""  # the flow task.start runs when no kind binds one


def settings_view(settings: EngineSettings, project_id: str) -> SettingsView:
    _, ref = _project(settings, project_id)
    store = tasks_store.TaskStore()
    data = dict(tasks=tuple(store.tasks(project_id)), buckets=tuple(store.buckets(project_id)),
                departments=tuple((d.id, d.name or d.id) for d in factory_org.load().departments))
    with flow_acts.merged(ref) as project:
        cfg = project.cfg
        path = f"{cfg.sdlc.dir}/{tasks_settings.FILE}"
        start = str(project.catalog.actions.get("task.start", {}).get("flow", "review"))
        try:
            ts = tasks_settings.load(cfg)
            bindings = tasks_settings.load_bindings(cfg)
        except tasks_settings.SettingsError as e:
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
    pull, reconcile = feed_intervals(settings, project_id)
    return SettingsView(project_id, path, ts is not None, tuple(k for k in tasks_port.kinds() if k != "memory"), ts,
                        where, link, can, problems, store.feed(project_id), pull, reconcile, bindings=bindings,
                        start_flow=start, **data)


def _toml_str(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_settings(ts: tasks_settings.TaskSettings) -> str:
    """tasks.toml from settings: the file the Tasks page writes (its own reader reads it back the same)."""
    lines = ["# Where this project's tasks live and how they map (docs/designs/backlog.md §5). Changed on the Desk",
             "# (Projects → project → Tasks) or by hand; `factory task check` checks it.", "",
             f"designs = {_toml_str(ts.designs)}", "", "[tracker]", f"kind = {_toml_str(ts.tracker_kind)}"]
    tables = []
    for key, value in ts.tracker.items():
        if isinstance(value, str):
            lines.append(f"{key} = {_toml_str(value)}")
        elif isinstance(value, (list, tuple)):
            lines.append(f"{key} = [" + ", ".join(_toml_str(str(v)) for v in value) + "]")
        elif isinstance(value, dict):  # a table of its own, e.g. the commands adapter's [tracker.commands]
            tables += ["", f"[tracker.{key}]"] + [f"{k} = {_toml_str(str(v))}" for k, v in value.items()]
    lines += tables
    if ts.map:
        lines += ["", "[tracker.map]"] + [f"{k} = {_toml_str(v)}" for k, v in ts.map.items()]
    lines += ["", "[buckets]", "parked = [" + ", ".join(_toml_str(b) for b in ts.parked) + "]",
              "order = [" + ", ".join(_toml_str(b) for b in ts.order) + "]"]
    for k in ts.kinds:
        lines += ["", "[[kinds]]", f"id = {_toml_str(k.id)}", f"department = {_toml_str(k.department)}"]
        if k.name:
            lines.append(f"name = {_toml_str(k.name)}")
    return "\n".join(lines) + "\n"


def _rows(form: dict[str, str], prefix: str) -> list[dict[str, str]]:
    """`<prefix>.<n>.<field>` fields as rows, in n's order (the form's kind.0.id, bucket.3.place, …)."""
    rows: dict[int, dict[str, str]] = {}
    for key, value in form.items():
        m = re.fullmatch(rf"{re.escape(prefix)}\.(\d+)\.(\w+)", key)
        if m:
            rows.setdefault(int(m.group(1)), {})[m.group(2)] = value.strip()
    return [rows[n] for n in sorted(rows)]


def settings_from_form(view: SettingsView, form: dict[str, str]) -> tasks_settings.TaskSettings:
    """The settings a change asks for (the Tasks page's form, the CLI's or the API's fields, by the same names):

    tracker_kind, tracker.<option>, map.<field>, designs
    kind.<n>.id, kind.<n>.name, kind.<n>.department, kind.<n>.remove   one row per kind of task, in order
    bucket.<n>.name, bucket.<n>.place (plan, parked or empty), bucket.<n>.pos   the plan's order by pos

    A field left out keeps what the settings say now (kinds and buckets as a whole: no kind.* field keeps the kinds)."""
    now = view.settings
    kind = form.get("tracker_kind", now.tracker_kind if now else "github").strip()
    options: dict[str, Any] = {}
    if now is not None and now.tracker_kind == kind:  # what the form can't show (lists, tables) is kept as it is
        options = {k: v for k, v in now.tracker.items() if not isinstance(v, str)}
        if not any(k.startswith("tracker.") for k in form):
            options = dict(now.tracker)
    options |= {k.removeprefix("tracker."): v.strip() for k, v in form.items() if k.startswith("tracker.") and v.strip()}
    default_map = tasks_port.describe(kind).map if kind in tasks_port.kinds() else {}
    if any(k.startswith("map.") for k in form) or now is None or now.tracker_kind != kind:
        # the file names only what differs from the source's own default (a page shows every field, filled in)
        mapping = {k.removeprefix("map."): v.strip() for k, v in form.items()
                   if k.startswith("map.") and v.strip() and v.strip() != default_map.get(k.removeprefix("map."))}
    else:
        mapping = dict(now.map)
    if any(k.startswith("kind.") for k in form):
        kinds = []
        for row in _rows(form, "kind"):
            if row.get("remove") or not row.get("id"):
                continue
            if not row.get("department"):
                if row.get("suggested"):  # a kind found in the tasks, offered: left without a department, not added
                    continue
                raise ops.OpError(f"the kind {row['id']} needs a department: the one that runs its flows")
            kinds.append(tasks_settings.Kind(id=row["id"], department=row["department"], name=row.get("name", "")))
        kinds_t = tuple(kinds)
    else:
        kinds_t = now.kinds if now else ()
    if any(k.startswith("bucket.") for k in form):
        rows = [r for r in _rows(form, "bucket") if r.get("name")]

        def pos(i_row: tuple[int, dict[str, str]]) -> tuple[float, int]:
            i, row = i_row
            try:
                return float(row.get("pos", "")), i
            except ValueError:
                return float("inf"), i
        ordered = [r for _, r in sorted(enumerate(rows), key=pos)]
        order = tuple(r["name"] for r in ordered if r.get("place") == "plan")
        parked = tuple(r["name"] for r in ordered if r.get("place") == "parked")
    else:
        order, parked = (now.order, now.parked) if now else ((), ())
    made = tasks_settings.TaskSettings(path=view.path, tracker_kind=kind, tracker=options, map=mapping,
                                       designs=form.get("designs", "").strip() or (now.designs if now else
                                                                                    tasks_settings.DEFAULT_DESIGNS),
                                       parked=parked, order=order, kinds=kinds_t)
    try:  # the file it would write must read back as the same settings
        tasks_settings.parse(render_settings(made), view.path)
    except tasks_settings.SettingsError as e:
        raise ops.OpError(str(e)) from None
    return made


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
    made = settings_from_form(view, form)
    return (render_settings(view.settings) if view.settings else "", render_settings(made),
            settings_changes(view.settings, made))


def settings_save(settings: EngineSettings, project_id: str, form: dict[str, str], who: Who = "cli") -> dict[str, str]:
    """The change to the project's tasks.toml as one PR (D-14: a setting changes by a reviewed PR); logged."""
    view = settings_view(settings, project_id)
    text = render_settings(settings_from_form(view, form))
    root, _ = _project(settings, project_id)
    cfg = factory_config.load(root)

    def change(tree: Path) -> tuple[list[str], str, str]:
        target = tree / view.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        return [view.path], f"tasks: {view.path} from the Desk", (
            f"The project's task settings, changed on the Desk's Tasks page.\n\n```toml\n{text}```\n")

    try:
        made: dict[str, str] = dict(factory_flow.publish_change(cfg, "factory/tasks-settings", change))
    except factory_flow.FlowError as e:
        raise ops.OpError(str(e)) from None
    ops.log_action(settings, who, "tasks-settings", project_id, None, {"pr": made.get("url", "")})
    return made


# ---- feeds ------------------------------------------------------------------------------------------------------

def feed_intervals(settings: EngineSettings, project_id: str) -> tuple[int, int]:
    """(pull, reconcile) seconds for the project's feed: engine.toml [feeds."<project>"], else the defaults."""
    own = settings.feeds.get(project_id, {})
    return int(own.get("pull_seconds", settings.feed_pull_seconds)), int(
        own.get("reconcile_seconds", settings.feed_reconcile_seconds))


def feed_ref(settings: EngineSettings, root: Path, project_id: str) -> FeedRef:
    pull, reconcile = feed_intervals(settings, project_id)
    return FeedRef(repo=str(root), project_id=project_id, pull_seconds=pull, reconcile_seconds=reconcile)


async def ensure_feeds(client: Client, settings: EngineSettings) -> list[str]:
    """A FeedWorkflow running for every project whose default branch has a tracker; one that runs is left running
    and told its intervals (a changed setting reaches it). Says what it started."""
    from engine.workflows.feed import FeedWorkflow

    said = []
    for root, project_id in flow_acts.repo_refs(settings):
        if not await asyncio.to_thread(has_tracker, settings, project_id):
            continue
        ref = feed_ref(settings, root, project_id)
        handle = client.get_workflow_handle(ref.workflow_id)
        try:
            described = await handle.describe()
            if described.status == WorkflowExecutionStatus.RUNNING:
                await handle.signal(FeedWorkflow.configure, ref)
                continue
        except RPCError as e:
            if e.status != RPCStatusCode.NOT_FOUND:
                raise
        await client.start_workflow(FeedWorkflow.run, FeedState(ref=ref), id=ref.workflow_id, task_queue=TASK_QUEUE,
                                    id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
                                    id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING)
        said.append(f"feed {project_id}: started")
    return said


async def poke(client: Client, settings: EngineSettings, project_id: str, full: bool = False, who: Who = "cli") -> str:
    """Ask the project's feed to read its tracker now (a full read with `full`)."""
    from engine.workflows.feed import FeedWorkflow

    root, _ = _project(settings, project_id)
    ref = feed_ref(settings, root, project_id)
    handle = client.get_workflow_handle(ref.workflow_id)
    try:
        await handle.signal(FeedWorkflow.reconcile if full else FeedWorkflow.poke)
    except RPCError as e:
        if e.status != RPCStatusCode.NOT_FOUND:
            raise
        started = await ensure_feeds(client, settings)
        if not started:
            raise ops.OpError(f"{project_id} has no feed: its default branch keeps no tasks in a tracker") from None
    ops.log_action(settings, who, "feed-read", project_id, None, "full" if full else "changes")
    return f"{project_id}: reading {'everything' if full else 'what changed'} now"
