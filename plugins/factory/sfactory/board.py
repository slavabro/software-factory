"""A project's backlog as a board: the read model every face shows (the Desk, `factory task board`, the API), composed
from the tasks' projection, the run log and the project's flows; it changes nothing (docs/designs/backlog.md,
sections 1 and 2).

Columns: Open; Approved · To do (always shown, empty or not: it is where a card is dragged); In progress
(only while it holds a task no stage can place); the stages of each flow a task can be started in (the kinds' bound
`task.start` flows, and any flow a run on a task is in now);
Done and Dropped (by default the open work's: closed in a bucket still open, or with no bucket since the oldest open
task began; a person picks the last `days` days or every one; always with the whole count); Unmapped (what the project's settings can't place).

Where a card sits, one rule: a run on the task in flight puts it in the stage of the step it is on (waiting for you
at a human step); otherwise its status does. Filters, swimlanes and the view are `Filters`, whose names are the
query parameters of the Desk and the API and the flags of the CLI.
"""

from __future__ import annotations

import datetime as dt
import glob
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from .tasks.model import PRIORITIES, SIZES, STATUS_WORDS, Task, natural_key
from .tasks.port import Bucket
from . import bindings as bindings_mod, targets
from .bindings import Bindings
from .tasks.settings import TaskSettings
from .tasks.store import Feed
from .ui.listview import ALL

VIEWS = ("board", "list", "plan")
LANES = ("bucket", "department", "kind", "priority", "none")
CURRENT = "open"  # Done and Dropped: the open work's (`current`), what a view shows until the person picks a window
FAILED = ("failed", "budget", "interrupted", "rejected", "timeout")
SORTS = ("key", "title", "column", "bucket", "kind", "department", "priority", "size", "updated")
NO_BUCKET = "No bucket"
APPROVED = "approved"  # the column of the tasks approved and waiting to be taken


@dataclass(frozen=True)
class Filters:
    view: str = "board"
    q: str = ""
    kind: str = ""
    department: str = ""
    bucket: str = ""
    priority: str = ""
    size: str = ""
    column: str = ""
    blocked: bool = False
    in_flow: bool = False
    has_pr: bool = False
    days: int | str | None = CURRENT  # Done and Dropped: the open work's (CURRENT), the last N days, or None: every one
    lanes: str = "bucket"
    sort: str = "key"
    fold: tuple[str, ...] = ()  # lanes folded to their header

    @classmethod
    def parse(cls, query: Mapping[str, str]) -> "Filters":
        """From query parameters (or CLI flags by the same names); unknown values fall back to the default."""
        def flag(name: str) -> bool:
            return str(query.get(name, "")).lower() in ("1", "true", "yes", "on")
        days = str(query.get("days", ""))
        return cls(
            view=query.get("view", "") if query.get("view") in VIEWS else "board",
            q=str(query.get("q", "")).strip()[:200], kind=str(query.get("kind", "")),
            department=str(query.get("department", "")), bucket=str(query.get("bucket", "")),
            priority=str(query.get("priority", "")), size=str(query.get("size", "")),
            column=str(query.get("column", "")), blocked=flag("blocked"), in_flow=flag("in_flow"),
            has_pr=flag("has_pr"),
            days=None if days == ALL else int(days) if days.isdigit() and int(days) > 0 else CURRENT,
            lanes=query.get("lanes", "") if query.get("lanes") in LANES else "bucket",
            sort=query.get("sort", "") if query.get("sort", "").lstrip("-") in SORTS else "key",
            fold=tuple(f for f in str(query.get("fold", "")).split(",") if f))

    def query(self, **changes: Any) -> dict[str, str]:
        """The parameters that differ from the defaults (what a link to this view carries), with `changes` made."""
        now = replace(self, **changes)
        out: dict[str, str] = {}
        for f in fields(self):
            value, default = getattr(now, f.name), f.default
            if value == default:
                continue
            out[f.name] = ("1" if value else "") if isinstance(value, bool) else ",".join(value) if isinstance(
                value, tuple) else ALL if value is None else str(value)
        return {k: v for k, v in out.items() if v}

    @property
    def active(self) -> list[tuple[str, str]]:
        """The filters that narrow the tasks, as (name, value) for a page to show and clear one by one."""
        out = [(n, getattr(self, n)) for n in ("q", "kind", "department", "bucket", "priority", "size", "column")
               if getattr(self, n)]
        out += [(n, "yes") for n in ("blocked", "in_flow", "has_pr") if getattr(self, n)]
        return out


@dataclass(frozen=True)
class FlowInfo:
    """A flow as the board needs it."""
    id: str
    name: str
    department: str
    stages: tuple[tuple[str, tuple[str, ...]], ...]  # (stage name, step ids)
    kinds: dict[str, str]  # step id -> agent, script or human
    process: Mapping[str, Any] = field(default_factory=dict)
    factory: bool = False  # the factory's default, not the project's own

    def stage_of(self, step: str) -> int:
        return next((i for i, (_, ids) in enumerate(self.stages) if step in ids), 0)


@dataclass(frozen=True)
class RunMark:
    """A flow run on a task, as a card shows it."""
    run: str
    flow: str
    flow_name: str
    step: str
    stage: str
    waits: bool  # at a human step: waits for you
    result: str  # "" while it runs
    started: str
    ended: str


@dataclass(frozen=True)
class Column:
    id: str
    name: str
    stage: bool = False  # a stage of the flows: a card gets there by a run only
    count: int = 0  # cards shown
    total: int = 0  # cards before the done window (Done and Dropped)


@dataclass(frozen=True)
class Card:
    task: Task
    column: str
    department: str
    kind_name: str
    blocked: tuple[tuple[str, str, str], ...]  # (key, title, where it sits) of each open dependency
    run: RunMark | None  # in flight
    stopped: RunMark | None  # the run that left it here ended badly, and none has run since
    runs: tuple[RunMark, ...]  # every run on it, newest first
    unmapped: tuple[str, ...]  # what the settings can't place
    design: str
    lane: str
    current: bool = True  # open, or closed as the open work's (closed_shown CURRENT): what the default view shows

    @property
    def waits(self) -> bool:
        return bool(self.run and self.run.waits)

    @property
    def open_prs(self) -> list[Mapping[str, Any]]:
        return [p for p in self.task.prs if p.get("state") == "open"]


@dataclass(frozen=True)
class Lane:
    id: str
    name: str
    note: str  # its due date, or that it is parked
    cards: dict[str, list[Card]]  # column id -> cards
    count: int
    folded: bool


@dataclass(frozen=True)
class Board:
    project: str
    source: str
    link: str
    feed: Feed | None
    columns: list[Column]
    lanes: list[Lane]
    cards: list[Card]  # every card the filters keep, in key order
    total: int  # tasks in the projection
    counts: dict[str, int]  # open, approved, in_flow, by_hand, blocked, waits
    filters: Filters
    options: dict[str, list[tuple[str, str]]]  # filter name -> (value, label)
    flows: dict[str, FlowInfo]
    bucket_order: list[str]
    problems: list[str] = field(default_factory=list)

    def card(self, key: str) -> Card | None:
        return next((c for c in self.cards if c.task.key == key), None)

    def column(self, column_id: str) -> Column | None:
        return next((c for c in self.columns if c.id == column_id), None)


def flow_info(pid: str, process: Mapping[str, Any], project: Any, known: frozenset[str],
              factory: bool = False) -> FlowInfo:
    """The flow that runs (its calls expanded), each step with its block's kind, and its one department."""
    from . import flowlib
    from .sdlc import process_steps, stages

    steps = [s for s in process_steps(project, pid, dict(process))["steps"] if isinstance(s, dict)]
    kinds: dict[str, str] = {}
    for s in steps:
        for inner in s.get("steps", [s]):
            block = project.blocks.get(inner.get("block", ""))
            kinds[str(inner.get("id"))] = getattr(block, "kind", "script")  # the block's kind: the board waits on "human"
        if "steps" in s:
            kinds[str(s.get("id"))] = "parallel"
    named = [(name or str(process.get("name", pid)), tuple(ids)) for name, ids in stages(steps)]
    return FlowInfo(id=pid, name=str(process.get("name", pid)), department=flowlib.department(pid, process, known),
                    stages=tuple(named), kinds=kinds, process=process, factory=factory)


def runnable(settings: TaskSettings, bindings: Bindings, flows: Mapping[str, FlowInfo], kind: str,
             default: str) -> list[tuple[FlowInfo, bool]]:
    """The flows a task of this kind can run (Run ▸): its kind's `task.start` flow first (True), then every other
    flow that takes such a task, by department then name. With none bound, none is marked: Start offers no other in
    its place."""
    bound, _ = bindings_mod.resolve(bindings, "task.start", kind, {"flow": default})
    out = [(flows[bound], True)] if bound in flows else []
    others = sorted((f for f in flows.values() if f.id != bound and targets.takes(f.process, targets.TASK.key, kind)),
                    key=lambda f: (f.department or "~", f.name.lower()))
    return out + [(f, False) for f in others]


def merged_stages(sequences: Iterable[Iterable[str]]) -> list[str]:
    """Every stage name once, keeping the first sequence's order: a later one's new stage goes after the stage that
    precedes it there, else before the next one already placed, else at the end."""
    out: list[str] = []
    for names in sequences:
        order = list(names)
        for i, name in enumerate(order):
            if name in out:
                continue
            before = next((n for n in reversed(order[:i]) if n in out), None)
            after = next((n for n in order[i + 1:] if n in out), None)
            at = out.index(before) + 1 if before is not None else out.index(after) if after is not None else len(out)
            out.insert(at, name)
    return out


def stage_column(name: str) -> str:
    """The board's column of a stage, whichever flow the card is in."""
    return f"stage:{name}"


def _ts(value: str) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def bucket_order(settings: TaskSettings, buckets: Iterable[Bucket], tasks: Iterable[Task]) -> list[str]:
    """The plan's buckets in plan order: `order` first, then the other open ones by due date and name, then no
    bucket, then the parked and the closed ones. Which buckets exist is the tracker's (and its tasks'): a name in
    the settings that neither has is not listed."""
    known = {b.name: b for b in buckets}
    names = set(known) | {t.bucket for t in tasks if t.bucket}
    first = [n for n in settings.order if n in names]
    rest = [n for n in names if n not in first and n not in settings.parked]
    opened = sorted((n for n in rest if known.get(n, Bucket(n)).state == "open"),
                    key=lambda n: (known.get(n, Bucket(n)).due or "9999", n.lower()))
    closed = sorted((n for n in rest if n not in opened), key=lambda n: n.lower())
    return first + opened + [""] + [n for n in settings.parked if n in names] + closed


def find_design(root: Path | None, pattern: str, task: Task) -> str:
    """The repo path of the task's design: `pattern` (tasks.toml's `designs`) with its key, any slug. The slug may
    name a file (`docs/designs/{key}-{slug}.md`) or a folder (`docs/designs/{key}-{slug}/design.md`)."""
    if root is None:
        return ""
    path = pattern.replace("{key}", glob.escape(task.key)).replace("{slug}", "*")
    found = sorted(p for p in root.glob(path) if p.is_file())
    return found[0].relative_to(root).as_posix() if found else ""


def design_file(root: Path, pattern: str, task: Task) -> tuple[str, bool]:
    """Where the task's design is: (its repo path, whether it exists). The existing file, else the path to write from
    `pattern` (tasks.toml's `designs`) with the task's key and a slug of its title."""
    from . import taskfiles

    if found := find_design(root, pattern, task):
        return found, True
    return pattern.replace("{key}", task.key).replace("{slug}", taskfiles.slugify(task.title) or "task"), False


def build(project: str, settings: TaskSettings, tasks: list[Task], buckets: list[Bucket], feed: Feed | None,
          runs: list[Any], flows: Mapping[str, FlowInfo], bindings: Bindings, default_flow: str,
          filters: Filters, departments: Mapping[str, str], source: str = "", link: str = "",
          root: Path | None = None, now: dt.datetime | None = None) -> Board:
    """The board for these tasks and runs (`runs`: the run log's runs of the project)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    by_key = {t.key: t for t in tasks}
    kinds = {k.id: k for k in settings.kinds}

    # the flows a task can be started in, each with its stages, in the kinds' order; then any a run is in
    started_in: list[str] = [default_flow] if default_flow in flows else []
    for kind in [*settings.kind_ids, ""]:
        flow = bindings.flow("task.start", kind, default_flow)
        if flow in flows and flow not in started_in:
            started_in.append(flow)
    task_runs: dict[str, list[Any]] = {}
    for run in runs:
        if run.on("task") in by_key:
            task_runs.setdefault(run.subject, []).append(run)
    for key, its in task_runs.items():
        for run in its:
            if not run.ended and run.process in flows and run.process not in started_in:
                started_in.append(run.process)

    def mark(run: Any) -> RunMark:
        info = flows.get(run.process)
        step = run.steps[-1].step if run.steps else ""
        stage_i = info.stage_of(step) if info else 0
        open_step = run.steps[-1] if run.steps and run.steps[-1].ended is None else None
        waits = bool(info and open_step and info.kinds.get(open_step.step) == "human")
        return RunMark(run=run.id, flow=run.process, flow_name=info.name if info else run.process, step=step,
                       stage=info.stages[stage_i][0] if info and info.stages else "", waits=waits,
                       result=run.result or "", started=run.started, ended=run.ended or "")

    columns = [Column("open", "Open"), Column(APPROVED, "Approved · To do"),
               Column("progress", "In progress")]
    columns += [Column(stage_column(name), name, stage=True)
                for name in merged_stages([name for name, _ in flows[pid].stages] for pid in started_in)]
    columns += [Column("done", "Done"), Column("dropped", "Dropped"), Column("unmapped", "Unmapped")]
    where = {c.id: c for c in columns}

    def column_of(task: Task, run: RunMark | None, unmapped: tuple[str, ...]) -> str:
        if unmapped:
            return "unmapped"
        if run is not None and run.flow in started_in:
            info = flows[run.flow]
            return stage_column(info.stages[info.stage_of(run.step)][0])
        return {"open": "open", "approved": APPROVED, "in_progress": "progress", "done": "done",
                "dropped": "dropped"}[task.status]

    order = bucket_order(settings, buckets, tasks)
    due = {b.name: b.due for b in buckets}
    all_cards = []
    for task in tasks:
        its = sorted(task_runs.get(task.key, []), key=lambda r: r.started, reverse=True)
        marks = tuple(mark(r) for r in its)
        live = next((m for m, r in zip(marks, its) if not r.ended), None)
        latest_ended = next((m for m in marks if m.ended), None)
        # a task left in progress keeps the place its last flow run reached (a change to its record is no flow run)
        left = next((m for m in marks if m.ended and m.flow in started_in), None) \
            if live is None and task.status == "in_progress" else None
        ended = left if task.status == "in_progress" else latest_ended if task.status in ("open", "approved") else None
        stopped = ended if live is None and ended and ended.result in FAILED else None
        unmapped = []
        if task.kind and settings.kinds and task.kind not in kinds:
            unmapped.append(f"kind `{task.kind}` is not one of the project's kinds")
        if task.priority and task.priority not in PRIORITIES:
            unmapped.append(f"priority `{task.priority}` is not one of {', '.join(PRIORITIES)}")
        if task.size and task.size not in SIZES:
            unmapped.append(f"size `{task.size}` is not one of {', '.join(SIZES)}")
        kind = kinds.get(task.kind)
        department = kind.department if kind else ""
        blocked = []
        for dep in task.blocked_by:
            other = by_key.get(dep)
            if other is None:
                blocked.append((dep, "not in the tracker", ""))
            elif not other.is_closed:
                blocked.append((dep, other.title, STATUS_WORDS[other.status]))
        lane = {"bucket": task.bucket, "department": department, "kind": task.kind, "priority": task.priority,
                "none": "all"}[filters.lanes]
        all_cards.append(Card(task=task, column="", department=department,
                              kind_name=kind.label if kind else task.kind.replace("-", " ").capitalize(),
                              blocked=tuple(blocked), run=live, stopped=stopped, runs=marks, unmapped=tuple(unmapped),
                              design=find_design(root, settings.designs, task), lane=lane))
    def reached(c: Card) -> RunMark | None:
        if c.run or c.task.status != "in_progress":
            return c.run
        return next((m for m in c.runs if m.ended and m.flow in started_in), None)

    all_cards = [replace(c, column=column_of(c.task, reached(c), c.unmapped)) for c in all_cards]
    placed = {c.task.key: where[c.column].name for c in all_cards}  # a blocked card names where its dependency sits
    all_cards = [replace(c, blocked=tuple((k, t, placed.get(k, w)) for k, t, w in c.blocked)) if c.blocked else c
                 for c in all_cards]

    shows = closed_shown(filters.days, tasks, buckets, now)
    open_work = closed_shown(CURRENT, tasks, buckets, now)
    all_cards = [replace(c, current=not c.task.is_closed or open_work(c.task)) for c in all_cards]

    def keep(c: Card) -> bool:
        t, f = c.task, filters
        if c.column in ("done", "dropped") and not shows(t):
            return False
        if f.q and not all(w in f"{t.key} #{t.key} {t.title}".lower() for w in f.q.lower().split()):
            return False
        for name, value in (("kind", t.kind), ("department", c.department), ("priority", t.priority),
                            ("size", t.size), ("column", c.column)):
            wanted = getattr(f, name)
            if wanted and value != ("" if wanted == "-" else wanted):
                return False
        if f.bucket and t.bucket != ("" if f.bucket == "-" else f.bucket):
            return False
        return not (f.blocked and not c.blocked or f.in_flow and c.run is None or f.has_pr and not c.open_prs)

    shown = sorted((c for c in all_cards if keep(c)), key=lambda c: natural_key(c.task.key))
    totals: dict[str, int] = {}
    for c in all_cards:
        totals[c.column] = totals.get(c.column, 0) + 1
    counted: dict[str, int] = {}
    for c in shown:
        counted[c.column] = counted.get(c.column, 0) + 1
    columns = [replace(col, count=counted.get(col.id, 0), total=totals.get(col.id, 0)) for col in columns
               if not (col.id in ("progress", "unmapped") and not totals.get(col.id))]

    lane_ids = {"bucket": order, "priority": [*PRIORITIES, ""],
                "department": [*dict.fromkeys(k.department for k in settings.kinds), ""],
                "kind": [*settings.kind_ids, ""], "none": ["all"]}[filters.lanes]
    lane_ids = lane_ids + sorted({c.lane for c in shown} - set(lane_ids))

    def lane_name(lane_id: str) -> str:
        if filters.lanes == "none":
            return "All tasks"
        if not lane_id:
            return {"bucket": NO_BUCKET, "department": "No department", "kind": "No kind",
                    "priority": "No priority"}[filters.lanes]
        if filters.lanes == "department":
            return departments.get(lane_id, lane_id)
        if filters.lanes == "kind":
            return kinds[lane_id].label if lane_id in kinds else lane_id
        return lane_id

    lanes = []
    for lane_id in lane_ids:
        cards = [c for c in shown if c.lane == lane_id]
        if not cards and not (filters.lanes == "bucket" and lane_id in settings.order and not filters.active):
            continue
        by_column: dict[str, list[Card]] = {col.id: [] for col in columns}
        for c in sorted(cards, key=lambda c: (c.task.rank if c.task.rank is not None else 1e18,
                                              PRIORITIES.index(c.task.priority) if c.task.priority in PRIORITIES else 9,
                                              natural_key(c.task.key))):
            by_column.setdefault(c.column, []).append(c)
        note = ""
        if filters.lanes == "bucket":
            note = "parked" if lane_id in settings.parked else (f"due {due[lane_id]}" if due.get(lane_id) else "")
        lanes.append(Lane(id=lane_id or "-", name=lane_name(lane_id), note=note, cards=by_column, count=len(cards),
                          folded=(lane_id or "-") in filters.fold))

    open_cards = [c for c in all_cards if not c.task.is_closed]
    counts = {"open": len(open_cards), "approved": sum(1 for c in all_cards if c.column == APPROVED),
              "in_flow": sum(1 for c in all_cards if c.run),
              "by_hand": sum(1 for c in all_cards if c.column == "progress"),
              "blocked": sum(1 for c in open_cards if c.blocked), "waits": sum(1 for c in all_cards if c.waits),
              "shown": len(shown)}
    options = {
        "kind": [(k.id, k.label) for k in settings.kinds] + [(k, k) for k in sorted({t.kind for t in tasks} - set(kinds)) if k],
        "department": [(d, departments.get(d, d)) for d in dict.fromkeys(k.department for k in settings.kinds)],
        "bucket": [(b or "-", b or NO_BUCKET) for b in order],
        "priority": [(p, p) for p in PRIORITIES],
        "size": [(s, s) for s in SIZES],
        "column": [(c.id, c.name) for c in columns],
        "lanes": [(lane, lane.capitalize() if lane != "none" else "None") for lane in LANES],
    }
    problems = []
    if feed and feed.error:
        problems.append(f"the last read failed: {feed.error}")
    return Board(project=project, source=source or (feed.source if feed else ""), link=link, feed=feed,
                 columns=columns, lanes=lanes, cards=shown, total=len(tasks), counts=counts, filters=filters,
                 options=options, flows=dict(flows), bucket_order=order, problems=problems)


class BoardError(Exception):
    """The board can't be shown (no task settings, settings that don't hold); the message says why."""


def flows_of(project: Any, known: frozenset[str]) -> dict[str, FlowInfo]:
    """Every flow of the project that a task can be started in or run on, as the board needs it; `known` is the
    org's department ids, loaded once by the caller (board.load already loads the org; reports/fill.py loads it)."""
    out = {}
    for pid, process in project.processes.items():
        if isinstance(process, dict):
            out[pid] = flow_info(pid, process, project, known, factory=pid in project.factory_flows)
    return out


_EVER = dt.datetime.min.replace(tzinfo=dt.timezone.utc)


def closed_shown(days: int | str | None, tasks: list[Task], buckets: Iterable[Bucket],
                 now: dt.datetime) -> Any:
    """Which closed tasks a view shows (Filters.days): None every one; a number those closed in the last that many
    days; CURRENT the open work's, by the buckets' and the tasks' own state."""
    if days is None:
        return lambda t: True
    if isinstance(days, int):
        cutoff = now - dt.timedelta(days=days)
        return lambda t: (_ts(t.closed or t.updated) or now) >= cutoff
    shut = {b.name for b in buckets if b.state == "closed"}
    begun = [_ts(t.created) for t in tasks if not t.is_closed]
    # an open task whose start isn't known may be the oldest: every closed one shows, none is hidden on a guess
    since = None if not begun else min((s for s in begun if s), default=None) if all(begun) else _EVER

    def shows(t: Task) -> bool:
        if t.bucket:
            return t.bucket not in shut
        return since is not None and (_ts(t.closed or t.updated) or now) >= since
    return shows


def runs_of(project: str, days: int | str | None, also: Iterable[str] = (), *, tasks: Iterable[Task] | None = None,
            now: dt.datetime | None = None, buckets: Iterable[Bucket] | None = None) -> list[Any]:
    """The runs a board reads, through the run log's subject index: every run on a task still open, on one closed
    inside the done window (`days`, Filters.days: the open work's by default; None: every one), on one a run is still going on, and on the tasks
    in `also` (a card a link opens, whatever its window). A task closed before the window is placed by its open runs
    only and its card is not shown, so its history costs nothing: the read grows with the open work and the window,
    never with the log. `tasks`: the projection's, when the caller read them. A page that builds the board more than
    once reads them once and passes them to each build (`load`'s `runs`)."""
    from . import runlog
    from .tasks.store import TaskStore

    now = now or dt.datetime.now(dt.timezone.utc)
    every = list(TaskStore().tasks(project) if tasks is None else tasks)
    if buckets is None:
        buckets = TaskStore().buckets(project) if days == CURRENT else ()
    shows = closed_shown(days, every, buckets, now)
    going = runlog.find(project, target="task", open_only=True)
    keys = {t.key for t in every if not t.is_closed or shows(t)}
    keys |= {r.subject for r in going} | set(also)
    return runlog.find(project, target="task", subject=sorted(keys)) if keys else []


def load(project: Any, filters: Filters, *, store: Any = None, runs: list[Any] | None = None,
         designs_root: Path | None = None) -> tuple[Board, TaskSettings, Bindings]:
    """The board of an SDLC project (sdlc.load, or flow.at_ref for the default branch's): its settings and flows,
    its tasks from the projection, its runs from the run log."""
    from . import org as org_mod
    from .tasks import port, settings as settings_mod
    from .tasks.store import TaskStore

    cfg = project.cfg
    try:
        settings = settings_mod.load(cfg)
        bindings = bindings_mod.load(cfg)
    except (settings_mod.SettingsError, bindings_mod.BindingsError) as e:
        raise BoardError(str(e)) from None
    if settings is None:
        raise BoardError(f"{cfg.project} keeps no tasks in a tracker yet: add {cfg.sdlc.dir}/tasks.toml")
    store = store or TaskStore()
    try:
        tracker = port.open_tracker(settings, cfg.root, cfg.project)
        source, link = tracker.where(), tracker.link()
    except port.TrackerError as e:
        source, link = f"{settings.tracker_kind}: {e}", ""
    departments = {d.id: d.name for d in org_mod.load().departments}
    default = project.catalog.actions.get("task.start", {}).get("flow", "")
    tasks, buckets = store.tasks(cfg.project), store.buckets(cfg.project)
    built = build(cfg.project, settings, tasks, buckets, store.feed(cfg.project),
                  runs_of(cfg.project, filters.days, tasks=tasks, buckets=buckets) if runs is None else runs,
                  flows_of(project, frozenset(departments)),
                  bindings, default, filters, departments, source=source, link=link,
                  root=designs_root or cfg.root)
    return built, settings, bindings


# ---- as data: what `factory task board --json` prints and the API returns --------------------------------------

def run_json(m: RunMark | None) -> dict[str, Any] | None:
    return None if m is None else {"run": m.run, "flow": m.flow, "flow_name": m.flow_name, "step": m.step,
                                   "stage": m.stage, "waits_for_you": m.waits, "result": m.result,
                                   "started": m.started, "ended": m.ended}


def card_json(c: Card) -> dict[str, Any]:
    return {**c.task.to_dict(), "column": c.column, "department": c.department, "kind_name": c.kind_name,
            "blocked": [{"key": k, "title": t, "where": w} for k, t, w in c.blocked], "run": run_json(c.run),
            "stopped": run_json(c.stopped), "waits_for_you": c.waits, "unmapped": list(c.unmapped),
            "design": c.design or c.task.design, "runs": [run_json(m) for m in c.runs]}


def board_json(b: Board) -> dict[str, Any]:
    feed = b.feed
    return {
        "project": b.project, "source": b.source, "link": b.link, "total": b.total, "counts": b.counts,
        "read_at": feed.read_at if feed else "", "read_error": feed.error if feed else "",
        "filters": b.filters.query(), "problems": b.problems,
        "columns": [{"id": c.id, "name": c.name, "stage": c.stage, "count": c.count,
                     "total": c.total} for c in b.columns],
        "lanes": [{"id": lane.id, "name": lane.name, "note": lane.note, "count": lane.count,
                   "cards": {col: [c.task.key for c in cs] for col, cs in lane.cards.items() if cs}} for lane in b.lanes],
        "tasks": [card_json(c) for c in b.cards],
    }

