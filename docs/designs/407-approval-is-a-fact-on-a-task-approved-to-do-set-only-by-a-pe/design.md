# #407: Approval is a fact on a task: Approved · To do, set only by a person

**Design:** reviewed

Parent design: [approve-and-walk-away.md](../approve-and-walk-away.md) (D-56, phase 1).

## Description

Nothing on a task says "the principal wants this built", so nothing can take work by itself. A task gets one more
thing the tracker keeps, **approved** (yes or no); the board shows an approved open task in a new stage,
**Approved · To do**; a person approves or un-approves it from the Desk (button or drag), the CLI or the API, each as
a flow run. This is the queue the later dispatch flow reads; this task builds no queue reader, rank or dispatcher.

The task's notes ask for this to stay small: no who/when field on the task, because the flow run that approves it
already records who started it and when; the task's list of runs says which of the two it was, and who.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/tasks/model.py` | Modify | `Task.approved`, `approval_problems`, `state_words` |
| 2 | `plugins/factory/sfactory/tasks/port.py` | Modify | Capability `approve`; `Tracker.approve` |
| 3 | `plugins/factory/sfactory/tasks/providers/memory.py` | Modify | `approve` |
| 4 | `plugins/factory/sfactory/tasks/providers/github.py` | Modify | Label `status:approved`, map key `approved`, `approve`, setup |
| 5 | `plugins/factory/sfactory/tasks/providers/commands.py` | Modify | Operation `approve` |
| 6 | `plugins/factory/sfactory/tasks/providers/jira.py` | Modify | `approve` refuses (no capability) |
| 7 | `plugins/factory/sfactory/tasks/store.py` | Modify | `Moved` announces `task.approved` |
| 8 | `plugins/factory/sfactory/tasks/steps.py` | Modify | `apply` runs `task.approve` / `task.unapprove`, person only |
| 9 | `plugins/factory/sdlc/flows/task-approval.json` | Create | The flow both actions run |
| 10 | `plugins/factory/sdlc/catalog.toml` | Modify | Event `task.approved`; the two actions, `person = true` |
| 11 | `plugins/factory/sfactory/sdlc.py` | Modify | Action key `person`; a session run started inside a step is not a person's |
| 12 | `plugins/factory/sfactory/guard.py` | Modify | An unattended run may not change an issue's labels, nor create one already approved |
| 13 | `plugins/factory/sfactory/board.py` | Modify | Column `approved`; `record_flows`: the flows of the record actions are no work on a task; a run mark says its action and who |
| 14 | `plugins/factory/sfactory/tasks/cli.py` | Modify | `factory task approve|unapprove`; `show` says approved, and who ran each run; `--view plan` fits the column names |
| 15 | `engine/engine/actions.py` | Modify | `plan(..., person=)` refuses a person's action; `Plan.person_refused` |
| 16 | `engine/engine/api.py` | Modify | The caller reaches `plan`; 403 `person-only` for a script's token or a flow step |
| 17 | `engine/engine/desk/backlog_pages.py` | Modify | Drag to and from the column, drawer link, drawer field, who on each run, lane summary |
| 18 | `tests/test_tracker_port.py` | Modify | Contract cases; `approve` command for the commands provider |
| 19 | `tests/tracker_standins.py` | Modify | `approve` operation in `COMMANDS_SCRIPT` |
| 20 | `tests/test_backlog.py` | Modify | Model, events, steps, board, catalog |
| 21 | `tests/test_flow.py` | Modify | A session run started inside a step is not a person's |
| 22 | `tests/test_sfactory.py` | Modify | Guard cases |
| 23 | `engine/tests/test_backlog_engine.py` | Modify | End to end: each face, refusals, events; what the Desk shows |
| 24 | `docs/designs/backlog.md` | Modify | Model, card placement, GitHub mapping, `[tracker.map]` example, events, actions |
| 25 | `docs/factory-sdlc.md` | Modify | Action key `person`; "Who counts as a person"; the default flows list |
| 26 | `docs/designs/approve-and-walk-away.md` | Modify | Phase 1 approval built; D-56 as built |
| 27 | `docs/BACKLOG.md` | Modify | D-56 row as built |
| 28 | `plugins/factory/sfactory/runlog.py` | Modify | `Run.by_person`: a person started this run by hand |
| 29 | `plugins/factory/sfactory/flow.py` | Modify | `production_refusal` uses `Run.by_person` |
| 30 | `engine/engine/backlog.py` | Modify | `runnable` passes the board's `record_flows` |

## Technical Design

### Data flow

```
 Desk button / drag ─┐
 factory task approve ├─▶ actions.plan (refuses a non-person) ─▶ task-approval flow run (run log: who, person, when)
 POST …/act ─────────┘                                          │ factory:task-apply
                                                                ▼
                              step guard: a manual run, started by a person, FOR this action
                                                                ▼
                                   tracker.approve(key, yes|no)  (GitHub: the label)
                                                                ▼
                                   projection ─▶ event task.approved ─▶ following flows
 label set in the tracker itself ─▶ feed read ─▶ projection ─▶ event task.approved
```

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| What is stored | `Task.approved: bool`, kept by the tracker | The task's notes: no who/when field; the approval run records both, and the task's drawer and `factory task show` list it as "Approve" or "Un-approve", with who |
| Status or not | Not a status; statuses stay four | D-56. An approved task is still open |
| How it is set | A port method `approve(key, approved)`, not a `Change` field | `approved` stays out of `CHANGEABLE`, so no edit path (`task.update`, move job) can set it |
| What may be approved | Only an `open` task; un-approve any task; both idempotent | Approval means "to do" |
| When it ends | Never by itself; the stage shows only while the task is open | A started or closed task leaves the stage by the placement rule; nothing to keep in step |
| The flow | A new `task-approval` flow reusing block `factory:task-apply` | The task's run list and the Flows page name it; a project can bind its own |
| Person only | Refused in `actions.plan`, so a preview and the act say the same on every face; and again in the step, which reads the action from the run record | `engine flow run` and events skip the action layer; an agent inside another person-started run has a different `run.data.action` |
| Run ▸ and the Stopped mark | Both leave out the flows of the other task actions (`board.record_flows`, from the catalog and the bindings) | `task-approval` takes a task by hand, so Run ▸ would offer it as a `task.start` that always fails; and an approval after a failed delivery would clear the card's Stopped mark |
| Providers | memory, GitHub, commands get the capability; Jira does not | Commands is the route for any other tracker |
| Event | `Moved.event` returns `task.approved` when an open task becomes approved | One owner for events: a step and the feed announce it the same way, once |

**An event is a hint.** `factory engine emit` can send any event, so a later consumer (dispatch) reads the queue
and never trusts the event's data for approval.

**No migration.** The projection keeps tasks as JSON; a stored task without the key reads as not approved, so the
first read after a deploy announces nothing. Existing GitHub repos get the label from `factory task setup` (GitHub
also creates a missing label when it is put on an issue).

### Code

```python
# plugins/factory/sfactory/tasks/model.py
# in class Task, after `status: str = "open"`:
    approved: bool = False  # a person wants it done: while open it is Approved · To do (set by Tracker.approve only)

# Task.from_dict, the whole method:
    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Task":
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in known}
        values["approved"] = values.get("approved") is True
        values["blocked_by"] = tuple(str(b) for b in values.get("blocked_by") or ())
        values["extra"] = MappingProxyType(dict(values.get("extra") or {}))
        values["prs"] = tuple(MappingProxyType(dict(p)) for p in values.get("prs") or ())
        return cls(**values)

# new module functions, after `change_problems`:
def approval_problems(task: Task, approved: bool) -> list[str]:
    """Why the task can't be (un)approved (empty when it can): only an open task is approved."""
    if approved and task.status != "open":
        return [f"{task.key} is {STATUS_WORDS[task.status].lower()}: only an open task is approved"]
    return []


def state_words(task: Task) -> str:
    """Where the task stands, in words: its status, or Approved · To do."""
    if task.approved and task.status == "open":
        return "Approved · To do"
    return STATUS_WORDS[task.status].lower()
```

```python
# plugins/factory/sfactory/tasks/port.py
# add to CAPABILITIES, after "update":
    "approve": "approve a task",

# add to class Tracker, after `update`:
    def approve(self, key: str, approved: bool) -> Task:
        """Say whether a person wants the task done (`approval_problems`); idempotent. The adapter only stores it:
        that a person asked is the caller's to hold (tasks/steps.py)."""
        ...
```

```python
# plugins/factory/sfactory/tasks/providers/memory.py
# import: from ..model import Change, Draft, Task, approval_problems, applied, change_problems, draft_problems
#   (keep the other names the module already imports); add "approve" to MemoryTracker.can
    def approve(self, key: str, approved: bool) -> Task:
        with self.board.lock:
            if key not in self.board.tasks:
                raise NotFound(f"no task {key}")
            was = self.board.tasks[key]
            self._check(approval_problems(was, approved))
            if was.approved == approved:
                return was
            task = replace(was, approved=approved, updated=_now())
            self.board.tasks[key] = task
            self.board.log.append(key)
            return task
```

```python
# plugins/factory/sfactory/tasks/providers/github.py
# import: from ..model import Change, Draft, Task, approval_problems, change_problems, draft_problems
# The module docstring's mapping gains `approved   an open issue with the label the map names
# (`approved = "label:status:approved"`)`; the registered Adapter's last text becomes
# "in_progress, approved: label:<name>; kind, priority, size: label:<prefix>; bucket: milestone".
MAP_KEYS = {"in_progress": ("label:",), "approved": ("label:",), "kind": ("label:",), "priority": ("label:",),
            "size": ("label:",), "bucket": ("milestone",)}
DEFAULT_MAP = {"in_progress": "label:status:in-progress", "approved": "label:status:approved", "kind": "label:kind:",
               "priority": "label:priority:", "size": "label:size:", "bucket": "milestone"}
LABEL_COLOURS = {"kind": "1d76db", "priority": "b60205", "size": "c5def5", "in_progress": "fbca04",
                 "approved": "5319e7"}
# GitHubTracker.can
    can = frozenset({"create", "update", "approve", "parent", "blocked_by", "changes", "closes_on_merge", "setup"})

# in `_task`, after the `in_progress` lines:
        approved = self._label("approved") in labels
        if approved:
            used.add(self._label("approved"))
# and pass `approved=approved,` to Task(...), after `status=status`.

# new method, after `update`:
    def approve(self, key: str, approved: bool) -> Task:
        was = self.get(key)
        self._refuse(approval_problems(was, approved))
        if was.approved == approved:
            return was
        label = self._label("approved")
        current = self.rest("GET", f"repos/{self.repo}/issues/{key}", None)
        labels = [n["name"] for n in current.get("labels", []) if n["name"] != label]
        self.rest("PATCH", f"repos/{self.repo}/issues/{key}", {"labels": labels + ([label] if approved else [])})
        return self.get(key)

# in `setup`, after the line that starts `wanted = [(self._label("in_progress")`:
        wanted += [(self._label("approved"), "approved", "approved: to do")]
```

```python
# plugins/factory/sfactory/tasks/providers/commands.py
# import: from ..model import Change, Draft, Task, approval_problems, change_problems, draft_problems
OPERATIONS = ("tasks", "get", "create", "update", "approve", "changes", "buckets", "setup")
# in __init__:
        self.can = frozenset({op for op in ("create", "update", "approve", "changes", "setup") if op in self.commands}
                             | links)

# new method, after `update`; the command reads {"key", "approved"} and prints the task with its `approved` bool,
# which `tasks`, `get` and `changes` print too:
    def approve(self, key: str, approved: bool) -> Task:
        was = self.get(key)
        if problems := approval_problems(was, approved):
            raise Refused("; ".join(problems))
        if was.approved == approved:
            return was
        return self._task(self._run("approve", {"key": key, "approved": approved}))
```

`_run` already refuses an operation with no command, so a provider without `approve` refuses.

```python
# plugins/factory/sfactory/tasks/providers/jira.py
# new method, after `update` (Refused and Task are already imported there):
    def approve(self, key: str, approved: bool) -> Task:
        raise Refused(f"{self.where()} can't approve a task")
```

```python
# plugins/factory/sfactory/tasks/store.py
@dataclass(frozen=True)
class Moved:
    """A task the read found new or changed: its status and approval before ("" when new) and now."""
    task: Task
    before: str
    was_approved: bool = False

    @property
    def event(self) -> str:
        """The event a flow can follow: task.created, task.approved, task.started, task.done, task.dropped,
        task.reopened, or task.changed (the same status, other fields)."""
        now_ = self.task.status
        if not self.before:
            return "task.created"
        if self.task.approved and not self.was_approved and now_ == "open":
            return "task.approved"
        if self.before == now_:
            return "task.changed"
        return {"in_progress": "task.started", "done": "task.done", "dropped": "task.dropped"}.get(
            now_, "task.reopened")

# in TaskStore.apply, replace the `moved.append(...)` line:
                was_approved = bool(old and json.loads(old[1]).get("approved"))
                moved.append(Moved(task=task, before=old[0] if old else "", was_approved=was_approved))
```

```python
# plugins/factory/sfactory/tasks/steps.py
# import: from .model import CHANGEABLE, Change, Draft, Task, state_words
# module constant, after `class StepError`:
APPROVALS = {"task.approve": True, "task.unapprove": False}


def record(run: runlog.Run, tracker: Tracker, task: Task, env: Mapping[str, str],
           was: Task | None = None) -> list[str]:
    """The task as the tracker returned it, into the projection now; its event left for the runner to deliver.
    `was`: the task as read before the change, written first, so one the projection had not seen yet still announces
    what this step did to it."""
    store = TaskStore()
    moved = store.apply(run.project, tracker.where(), [was]) if was else []
    moved += store.apply(run.project, tracker.where(), [task])
    events = [{"event": m.event, "data": {"task": m.task.key}} for m in moved if m.event]
    result = env.get("FACTORY_RESULT")
    if result:
        Path(result).write_text(json.dumps({"summary": f"{task.key} {task.title}: {state_words(task)}",
                                            "links": [{"label": f"Task {task.key}", "url": task.url}]
                                            if task.url.startswith(("https://", "http://")) else [],
                                            "events": events}))
    return [e["event"] for e in events]


def _approval(run: runlog.Run, tracker: Tracker, action: str) -> tuple[Task, Task]:
    """The task before and after. Only a person approves: the run must be one a person started by hand for this very
    action, read from the run record (a step's environment is the step's to change)."""
    if not (run.by_person and run.data.get("action") == action):
        raise StepError(f"only a person approves or un-approves a task: this run is not a person's `{action}`")
    key = run.on("task")
    if not key:
        raise StepError(f"{action} needs the run's task")
    was = tracker.get(key)
    return was, tracker.approve(key, APPROVALS[action])


def apply(env: Mapping[str, str], cwd: Path) -> str:
    run, _, settings, tracker = context(env, cwd)
    given = data(env)
    action = given.get("action", "")
    was = None
    if action == "task.create":
        task = tracker.create(draft_from(given))
        runlog.set_subject(run.id, "task", task.key)
    elif action in APPROVALS:
        was, task = _approval(run, tracker, action)
    elif action in ("task.update", "task.drop"):
        key = run.on("task") or given.get("task", "")
        if not key:
            raise StepError(f"{action} needs the run's task")
        change = Change({"status": "dropped"}) if action == "task.drop" else change_from(given)
        if not change:
            return f"{key}: nothing to change"
        task = tracker.update(key, change)
    else:
        raise StepError("apply runs task.create, task.update, task.drop, task.approve or task.unapprove, not "
                        f"`{action or 'nothing'}` (FACTORY_DATA_ACTION)")
    record(run, tracker, task, env, was)
    return f"{task.key} {task.title}: {state_words(task)}"
```

`steps.main` already turns `TrackerError` (so `Refused`) into the step's failure; keep that.

```python
# plugins/factory/sfactory/runlog.py, in class Run, after `about`:
    @property
    def by_person(self) -> bool:
        """A person started it by hand: not a script's token, a flow step, an event or a schedule."""
        return self.trigger == "manual" and self.person

# plugins/factory/sfactory/flow.py, production_refusal: the first test becomes
    if run.by_person:
        return ""
```

```json
// plugins/factory/sdlc/flows/task-approval.json  (write without this comment line)
{
  "name": "Task approval",
  "description": "The factory's default for a person's approval of a task: one step that says so in the tracker. The run is the record of who approved and when.",
  "department": "cos",
  "runs_in": ["engine", "session"],
  "triggers": [{"manual": true, "on": "task"}],
  "steps": [
    {"id": "apply", "block": "factory:task-apply", "stage": "Approval", "description": "Say in the tracker whether the task is approved"}
  ]
}
```

```toml
# plugins/factory/sdlc/catalog.toml
# in [events], after "task.created":
"task.approved" = "a project's tracker: an open task approved by a person"

# new actions, after [actions."task.drop"]:
[actions."task.approve"]
name = "Approve"
does = "approves the task: it joins Approved · To do"
on = "task"
flow = "task-approval"
needs = "approve"
person = true  # refused for a script's token and a flow step

[actions."task.unapprove"]
name = "Un-approve"
does = "takes the approval back: the task is no longer to do"
on = "task"
flow = "task-approval"
needs = "approve"
person = true
```

```python
# plugins/factory/sfactory/sdlc.py
ACTION_KEYS = frozenset({"name", "does", "on", "flow", "needs", "inputs", "by_department", "person"})

# in action_problems, after the `unknown key` line:
    if not isinstance(action.get("person", False), bool):
        found.append("`person` is true or false")

# in the `run start` branch, the starts.begin call: `person=True` becomes
                    run = starts.begin(merged, args.process, "session", target=target, subject=subject,
                                       root=str(cfg.root), who="cli", person=not flow.inside_step(),
                                       session=args.session, billing=args.billing, data=run_data(args.data))
```

```python
# plugins/factory/sfactory/guard.py
# in the list `rules` returns, after the `pr merge` rule:
        (re.compile(GH + r"issue\s+edit\b[^|;&]*\s--(add|remove)-label\b"),
         "a task's labels are changed by the task flows, never by a run"),
        (re.compile(GH + r"issue\s+(create|new)\b[^|;&]*\s(--label|-l)(=|\s*)"
                    r"(\"[^\"]*approved|'[^']*approved|[^\s'\"|;&]*approved)", re.I),
         "approving a task is a person's, never a run's"),
# and add "changing an issue's labels, creating one already approved" to the module docstring's "Blocked:" list.
```

```python
# plugins/factory/sfactory/board.py
# new, before `runnable`:
def record_flows(bindings: Bindings, actions: Mapping[str, Mapping[str, Any]]) -> frozenset[str]:
    """The flows that only change a task's record (the flows of every task action but `task.start`: change, drop,
    approve). They are no work on the task: Run ▸ offers none, and a card's place and Stopped mark read none."""
    def of(action: str, spec: Mapping[str, Any]) -> set[str]:
        return {str(f) for f in (spec.get("flow"), *spec.get("by_department", {}).values(),
                                 *bindings.by_action.get(action, {}).values()) if f}
    on_task = {a: s for a, s in actions.items() if s.get("on") == targets.TASK.key}
    records = {f for a, s in on_task.items() if a != "task.start" for f in of(a, s)}
    return frozenset(records - of("task.start", on_task.get("task.start", {})))

# runnable: a new last parameter `records: frozenset[str] = frozenset()`; `others` also needs `f.id not in records`.
# Board: a new last field `record_flows: frozenset[str] = frozenset()`.
# RunMark: a new last field `who: str = ""` (who started it); `run_json` gains "who".
# build: new last parameters `approves: bool = False` (the tracker can approve) and `actions: Mapping[str,
# Mapping[str, Any]] | None = None` (the catalog's); first `records = record_flows(bindings, actions or {})`, which the
# returned Board carries as `record_flows`.
# build, `mark`: a record flow's run is named by what it did ("Approve", "Un-approve", "Change"), and every mark gets
# `who=run.who`:
        name = info.name if info else run.process
        if run.process in records:
            name = str((actions or {}).get(run.data.get("action", ""), {}).get("name", name))
# build, where a live run adds its flow to `started_in`: also needs `run.process not in records`, so a short record
# change adds no stage to the board and its card stays where its status puts it.
        latest_ended = next((m for m in marks if m.ended and m.flow not in records), None)

    columns = [Column("open", "Open"), Column("approved", "Approved · To do"),
               Column("progress", "In progress, no flow")]

    def column_of(task: Task, run: RunMark | None, unmapped: tuple[str, ...]) -> str:
        if unmapped:
            return "unmapped"
        if run is not None and run.flow in started_in:
            info = flows[run.flow]
            return stage_column(info.stages[info.stage_of(run.step)][0])
        if task.approved and task.status == "open":
            return "approved"
        return {"open": "open", "in_progress": "progress", "done": "done", "dropped": "dropped"}[task.status]

# the column filter: "approved" stays when empty if the tracker can approve (it is a drag target)
    hidden_when_empty = ("progress", "unmapped") + (() if approves else ("approved",))
    columns = [replace(col, count=counted.get(col.id, 0), total=totals.get(col.id, 0)) for col in columns
               if not (col.id in hidden_when_empty and not totals.get(col.id))]

# load: replace the tracker try block, and pass `approves=approves,
# actions=project.catalog.actions` to build
    try:
        tracker = port.open_tracker(settings, cfg.root, cfg.project)
        source, link, approves = tracker.where(), tracker.link(), "approve" in tracker.can
    except port.TrackerError as e:
        source, link, approves = f"{settings.tracker_kind}: {e}", "", False
```

```python
# plugins/factory/sfactory/tasks/cli.py
# module docstring, after the `drop` line:
#     factory task approve KEY [--preview]         a person approves it: Approved · To do
#     factory task unapprove KEY [--preview]       take the approval back
# parser(), after the `drop` parser; and add `ap, un` to the `--preview`/`--json` loop:
    ap = sub.add_parser("approve", help="approve a task: Approved · To do (a person's; runs task.approve's flow)")
    ap.add_argument("key")
    un = sub.add_parser("unapprove", help="take a task's approval back (a person's)")
    un.add_argument("key")
    for q in (nw, rn, ch, dr, ap, un):
        q.add_argument("--preview", action="store_true", help="say what would run; start nothing")
        q.add_argument("--json", action="store_true")
# main(), after the `drop` branch:
    if a.cmd in ("approve", "unapprove"):
        return _act(cfg, f"task.{a.cmd}", a.key.lstrip("#"), {}, preview=a.preview, as_json=a.json)
# render_task, in `rows`, after ("kind", c.kind_name):
#     ("approved", "yes" if t.approved else ""),
# render_task, each run's line: ` · by {m.who}` after the result, when there is one.
# render_plan: a column is as wide as its name, never cut: `width = {c.id: max(len(c.name) + 2, 8) for c in cols}`, used
#     for the header and the cells in place of `c.name[:12]` and 13.
# main(), `show`: pass `built.record_flows` as the last argument of `board_mod.runnable`.
# engine/engine/backlog.py, `runnable`: pass `view.board.record_flows` the same way.
```

```python
# engine/engine/actions.py
# Plan, after `fillable`:
    person_refused: bool = False  # refused because only a person runs it: the API says 403, not 409

# plan(): a new last parameter `person: bool = True` (who asks is a person); the docstring says so. The refusal comes
# first in the chain that starts at `refused = ""`:
        person_refused = bool(spec.get("person")) and not person
        if person_refused:
            refused = f"only a person runs `{spec['name']}`: a script's token, or a flow step, can't"
        elif target.data and not subject:
            ...  # the chain as it is today
# and the returned Plan(...) gets `person_refused=person_refused`.

# act(): the caller reaches the check
    checked = await asyncio.to_thread(plan, settings, project_id, action, subject, flow, given, person)
```

```python
# engine/engine/api.py
def _act_plan(ctx: Ctx, f: dict[str, str]) -> actions.Plan:
    project, [act] = _project(ctx, f), _need(f, "act")
    return actions.plan(ctx.settings, project, act, subject_of(f), f.get("flow", ""), _given(f), ctx.person)


def _act(ctx: Ctx, f: dict[str, str]) -> Any:
    checked = _act_plan(ctx, f)
    if checked.person_refused:
        raise Refused(checked.refused, 403, "person-only")
    if checked.refused:
        raise Refused(checked.refused, 409, "refused")
    return ctx.on_engine(lambda c: actions.act(c, ctx.settings, checked.project, checked.action, checked.subject,
                                               f.get("flow", ""), _given(f), who=ctx.who, person=ctx.person))
```

```python
# engine/engine/desk/backlog_pages.py
# MODEL_ORDER gains "approved" after "status"; FIELD_WORDS gains "approved": "Approved".

def card_html(view: BoardView, c: Card, b: Board, project_id: str) -> str:
    t = c.task
    states = " ".join(s for s, on in (("waits", c.waits), ("blocked", bool(c.blocked)), ("stopped", bool(c.stopped)),
                                      ("inflow", bool(c.run))) if on)
    departments = dict(b.options.get("department", []))
    meta = " · ".join(e(x) for x in (c.kind_name, departments.get(c.department, c.department), t.size) if x)
    prio = f'<span class="prio prio-{e(t.priority.lower())}">{e(t.priority)}</span>' if t.priority else ""
    attrs: dict[str, str] = {}
    if {"update", "approve"} & view.can and c.run is None and not t.is_closed:
        attrs = {"draggable": "true", "data-key": t.key, "data-col": c.column}
        if "approve" in view.can and t.status == "open" and not c.unmapped:  # an unmapped card would not move
            if t.approved:
                attrs["data-unapprove"] = act_url(project_id, "task.unapprove", t.key)
            else:
                attrs["data-approve"] = act_url(project_id, "task.approve", t.key)
        if "update" in view.can:
            attrs["data-drop"] = act_url(project_id, "task.drop", t.key)
            bound = runnable(view, c)
            if bound and bound[0][1]:  # only the flow bound to its kind: a drag never picks another
                f0 = bound[0][0]
                attrs |= {"data-start": act_url(project_id, "task.start", t.key, f0.id), "data-flow": f0.name,
                          "data-start-column": factory_board.stage_column(f0.stages[0][0] if f0.stages else f0.name)}
    drag = "".join(f' {k}="{e(v)}"' for k, v in attrs.items())
    here = backlog_url(project_id, {**b.filters.query(), "task": t.key})
    meta_html = f'<div class="tmeta">{meta}</div>' if meta else ""
    return (f'<article class="tcard {states}"{drag}>'
            f'<a class="tlink" href="{e(here)}"><span class="ttop"><span class="tkey">{e(key_text(t.key))}</span>'
            f'{prio}</span><span class="ttitle">{e(t.title)}</span></a>'
            f'{meta_html}{card_marks(c, b)}{run_menu(view, c, project_id)}</article>')

# board_html: the column's drop target, replacing `drop = {...}.get(col.id, "")`
            drop = {"open": "unapprove", "approved": "approve", "dropped": "drop"}.get(col.id, "")
# board_html: the drag note, replacing the final `'<p class="note drag-note" …>'` expression: only what this tracker can do
    ways = (["to Approved · To do to approve it (back to Open to un-approve)"] if "approve" in view.can else []) + (
        ["to its flow's first stage to start it", "to Dropped to drop it"] if "update" in view.can else [])
    said = ", ".join(ways[:-1]) + (", or " if len(ways) > 1 else "") + ways[-1] if ways else ""
    # … and in the returned string:
            + (f'<p class="note drag-note" hidden data-drag-note>Drag a card {e(said)}. Only a run moves a card between '
               "stages.</p>" if said else ""))

# lane_summary: join the parts with ", " (a column's name may hold " · ").

# drawer_html: in `fields_shown`
        "approved": "yes" if t.approved else "",
# drawer_html: after the `quiet` block that adds Change… and Drop…
    if "approve" in view.can and c.run is None:
        if t.approved:  # in any status: a closed task's approval would count again if it reopened
            quiet.insert(0, link(act_url(project_id, "task.unapprove", t.key), "Un-approve…"))
        elif t.status == "open" and c.unmapped:
            quiet.insert(0, '<span class="note">Fix what the board can&rsquo;t place, then approve it.</span>')
        elif t.status == "open":
            quiet.insert(0, link(act_url(project_id, "task.approve", t.key), "Approve…"))
# drawer_html, `runs_rows`: the Flow cell becomes the link, then who started it:
        by = f' <span class="note">by {e(m.who)}</span>' if m.who else ""
        # first cell: link(flow_url(project_id, m.flow), m.flow_name) + by
```

```js
// engine/engine/desk/backlog_pages.py, inside SCRIPT: `target`, whole
const target = (col) => {
  if (!dragged || !col) return "";
  if (col.dataset.accept === "start" && dragged.dataset.start && col.dataset.col === dragged.dataset.startColumn) return dragged.dataset.start;
  if (col.dataset.accept === "approve" && dragged.dataset.approve) return dragged.dataset.approve;
  if (col.dataset.accept === "unapprove" && dragged.dataset.unapprove) return dragged.dataset.unapprove;
  if (col.dataset.accept === "drop" && dragged.dataset.drop) return dragged.dataset.drop;
  return "";
};
```

A drop opens the action's confirm page, as every drag does today: nothing changes from a drop alone. Update the
comment above the drag code to say so for approval.

## Constraints & Verification

- Names are fixed: field `approved`, capability `approve`, method `approve(key, approved)`, actions `task.approve`
  and `task.unapprove`, event `task.approved`, flow `task-approval`, column id `approved`, label `status:approved`.
- Errors: a closed or in-progress task → `Refused` "… only an open task is approved" (the run fails with it). A
  script token → 403 `person-only`. A flow step → the CLI prints the same refusal, exit 1. A run not a person's
  reaching the step → `StepError`. A tracker without the capability → the plan refuses "… can't approve a task" and
  the Desk shows no control. A run already open on the task → the plan refuses as for every task action.
- Do not add who/when fields, a queue reader, rank, a dispatcher or an `unapproved` event.
- Do not add `approved` to `CHANGEABLE` or `Draft`.
- Standard library only under `plugins/factory`; no SCHEMA_VERSION bump.
- Meaning never rests on colour: the column and the word say "Approved".
- Gate: `factory verify` passes.

## Testing Approach

Reuse `Contract` and its provider classes, `FakeGitHub`, `COMMANDS_SCRIPT`, `Steps.env`, `Board.make`, and
`BacklogEngineTest` (its `OPS` tuple gains `"approve"`).

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | approve and un-approve | `tests/test_tracker_port.py` | contract | New task not approved; approve reads back; twice is a no-op; `changes(cursor)` lists it; title edit and `in_progress` keep it; un-approve works in any status; approving `in_progress` or `done` is `Refused`; `Change({"approved": True})` is `Refused`; `approve("424242", True)` raises `NotFound` where the capability exists. A provider without the capability must raise `Refused` (no skip) |
| 2 | reference providers can approve | same | contract | `"approve" in can` for memory, GitHub, commands |
| 3 | GitHub label | same | unit | The label is added and removed, other labels kept; a label added by hand reads as approved and is not in `extra["labels"]`; `setup` makes it |
| 4 | events | `tests/test_backlog.py` | unit | `Moved.event`: approved and open → `task.approved`; un-approved → `task.changed`; new → `task.created`; a stored task without the key announces nothing |
| 5 | step runs a person's approval | same | integration | Run with `trigger="manual"`, `person=True`, `data={"action": ...}`: tracker and projection approved, result holds `task.approved` (also when the projection had not seen the task: `task.created` then `task.approved`); un-approve reverses |
| 6 | step refuses | same | integration | Each with `data.action="task.approve"`: `trigger="manual", person=False`; `trigger="event", person=True`; `trigger="schedule", person=True`. And a person's manual run whose `data.action` is `task.start`. Each: `StepError`, tracker unchanged |
| 7 | board | same | unit | Approved open task → `approved`; approved in progress → `progress`; a live delivery run wins; a live `task-approval` run adds no stage and leaves the card in place; column shown empty with `approves=True`, hidden otherwise; an approval that ended ok after a failed delivery keeps the Stopped mark, and a failed approval adds none; `runnable` offers neither `task-approval` nor `task-apply`; the runs of approve and un-approve are named "Approve" and "Un-approve" with who started them; the CLI's plan view prints "Approved · To do" whole |
| 8 | catalog | same | unit | Both actions are in the catalog with `person` true and flow `task-approval` (the exact list of every action becomes an `assertLessEqual` of the ones named); `task-approval` is light and spends nothing; a non-bool `person` is a problem |
| 9 | session run inside a step | `tests/test_flow.py` | integration | `run start` records `person` False with `FACTORY_FLOW_RUN` set, and True without it |
| 10 | guard | `tests/test_sfactory.py` | unit | `gh issue edit 5` with `--add-label` or `--remove-label`, any label, blocked; `gh issue create` with `-l status:approved`, `--label="a b,status:approved"` or a comma list blocked; `gh issue create --label bug --title "approved by"`, `gh issue edit 5 --title x` and `gh issue list --label status:approved` pass |
| 11 | a person approves from each face | `engine/tests/test_backlog_engine.py` | end-to-end | `factory task approve` then `unapprove`, `POST …/act` with each action, and the Desk's confirm post for each: every one ends in an `ok` `task-approval` run, with `who` and `person` on it and the tracker's `approved` changed; the card moves to `approved` and back |
| 12 | nobody else does | same | end-to-end | `actions.act(person=False)` raises; a script's API token gets 403 `person-only`, and its preview says the same refusal; the CLI with `FACTORY_FLOW_RUN` is refused; `engine flow run` with a script caller fails at the step. Tracker unchanged each time |
| 13 | a flow follows approval | same | end-to-end | A project flow triggered by `task.approved` gets exactly one run after an approval by action; and, extending `test_the_feed_reads_a_change_made_in_the_tracker_itself`, exactly one after `approved` is set in the stand-in tracker and the feed is poked (polled with a deadline) |
| 14 | a tracker that can't approve | same | integration | With `update` and no `approve` command: `actions.plan` refuses "… can't approve a task" |
| 15 | what the Desk shows | same, a plain `TestCase` on a built board | unit | Separate named tests of `card_html`, `board_html`, `lane_summary` and `drawer_html`: an open card has `data-approve`, an approved one `data-unapprove`, the column `data-accept="approve"`; the drawer says `Approve…`, then `Un-approve…` (also when in progress), and its Runs say "Approve" and by whom; an unmapped card offers no approval and says why; without `approve` there is no control and the drag note does not mention it; with `approve` and no `update` the note names approval only; a folded lane reads "1 open, 1 approved · to do" |
| 16 | the model's limits | `tests/test_backlog.py` | unit | `STATUSES` is the four declared values; `approved` is not in `CHANGEABLE` |

## Looks

```toml
[[look]]
id = "backlog-approved"
page = "/backlog?project=slavabro/software-factory"

[[look]]
id = "backlog-approved-list"
page = "/backlog?project=slavabro/software-factory&view=list"

[[look]]
id = "backlog-approved-plan"
page = "/backlog?project=slavabro/software-factory&view=plan"

[[look]]
id = "backlog-approved-drawer"
page = "/backlog?project=slavabro/software-factory&task=415"
```

## Implementation Checklist

1. [ ] Add `approved`, `approval_problems`, `state_words` in `plugins/factory/sfactory/tasks/model.py`.
2. [ ] Add the capability and method in `plugins/factory/sfactory/tasks/port.py`.
3. [ ] Write the contract cases in `tests/test_tracker_port.py` and the `approve` operation in `tests/tracker_standins.py`; see them fail.
4. [ ] Implement `approve` in `plugins/factory/sfactory/tasks/providers/memory.py`.
5. [ ] Implement the label and `approve` in `plugins/factory/sfactory/tasks/providers/github.py`.
6. [ ] Implement the operation in `plugins/factory/sfactory/tasks/providers/commands.py`.
7. [ ] Add the refusal in `plugins/factory/sfactory/tasks/providers/jira.py`.
8. [ ] Write tests 4 and 16 in `tests/test_backlog.py`, see test 4 fail, then announce `task.approved` in `plugins/factory/sfactory/tasks/store.py`.
9. [ ] Create `plugins/factory/sdlc/flows/task-approval.json`.
10. [ ] Write test 8 in `tests/test_backlog.py`, see it fail, then add the event and actions to `plugins/factory/sdlc/catalog.toml` and accept `person` in `plugins/factory/sfactory/sdlc.py`.
11. [ ] Write test 9 in `tests/test_flow.py`, see it fail, then fix the session start in `plugins/factory/sfactory/sdlc.py`.
12. [ ] Write tests 5 and 6 in `tests/test_backlog.py`, see them fail, then add `Run.by_person` in `plugins/factory/sfactory/runlog.py`, use it in `plugins/factory/sfactory/flow.py`, and add the approval branch in `plugins/factory/sfactory/tasks/steps.py`.
13. [ ] Write test 10 in `tests/test_sfactory.py`, see it fail, then add the two label rules in `plugins/factory/sfactory/guard.py`.
14. [ ] Write test 7 in `tests/test_backlog.py`, see it fail, then add the column, `record_flows`, and a run mark's action name and who in `plugins/factory/sfactory/board.py`.
15. [ ] Add `approve` and `unapprove` in `plugins/factory/sfactory/tasks/cli.py`; `show` passes `record_flows` and says who ran each run; the plan view prints column names whole.
16. [ ] Pass `record_flows` in `engine/engine/backlog.py`.
17. [ ] Write tests 11 to 14 in `engine/tests/test_backlog_engine.py` and see them fail.
18. [ ] Refuse a non-person in `plan` in `engine/engine/actions.py`.
19. [ ] Pass the caller to `plan` and refuse with 403 in `engine/engine/api.py`.
20. [ ] Write test 15 in `engine/tests/test_backlog_engine.py` and see it fail.
21. [ ] Add the drag targets and note, drawer link and field, who on each run, and the lane summary's commas in `engine/engine/desk/backlog_pages.py`.
22. [ ] Update `docs/designs/backlog.md`: `approved` in the model table, the placement rule (and that a record change's run moves no card), the GitHub mapping table, the `[tracker.map]` example, `task.approved` among the events, the two actions.
23. [ ] Update `docs/factory-sdlc.md`: what `person = true` does (Actions), "Who counts as a person" names approving a task, `task-approval` in the list of default flows.
24. [ ] Update `docs/designs/approve-and-walk-away.md` (status line, §1, D-56: a yes/no on the task, who and when on the run).
25. [ ] Update the D-56 row in `docs/BACKLOG.md` the same way.
26. [ ] Run `factory verify` and fix what it reports.

## Acceptance Criteria

- [ ] `factory task approve KEY` and `unapprove KEY`, `POST …/act` with `act=task.approve|task.unapprove`, and the Desk each start a `task-approval` run that changes the tracker (test 11).
- [ ] The run log holds who started each approval and when; the drawer and `factory task show` list the run as Approve or Un-approve with who (tests 7, 11, 15).
- [ ] A script token gets 403 `person-only`; a flow step, an event and a schedule cannot approve (tests 6, 9, 12).
- [ ] `task.approved` starts a flow that follows it, whether the approval came from an action or was set in the tracker itself (test 13).
- [ ] The contract tests pass on the memory, GitHub and commands providers (tests 1, 2).
- [ ] `STATUSES` still has four values and `approved` is not in `CHANGEABLE` (test 16).
- [ ] A tracker that can't approve is refused in words and shows no control (tests 1, 14, 15).
- [ ] An approved open task sits in Approved · To do on the board, the list and the plan, and can be dragged there and back (tests 7, 11, 15).
- [ ] At phone width the board, the list, the plan and the drawer add no sideways scroll of the page itself, and read in both themes (look:backlog-approved, look:backlog-approved-list, look:backlog-approved-plan, look:backlog-approved-drawer).
- [ ] `factory verify` passes.

## Open Questions

- [ ] The task's text asks for "a model field (who, when)", and its later note asks why. Recommended: store only yes/no on the task; who and when are the approval run's, because the note is the later word and GitHub's label cannot hold them. A label set by hand on GitHub then has no run behind it.
- [ ] Should a label added by hand in the tracker count as approval? Recommended: yes, the tracker is the record and you can approve from your phone. The cost: anyone who can label issues can approve; a later dispatcher could require a run as well.
- [ ] Does "an agent is refused" cover an agent in your own interactive terminal session (no flow)? Recommended: no, keep the rule human steps use (inside a flow step is refused); an interactive agent acts on your word.
- [ ] The guard stops an unattended agent changing any issue's labels, but when it creates an issue only a label whose name contains "approved" is blocked (a project's own new-task command may set others), so a label remapped to another word slips through there. Recommended: accept; it is a backstop.
- [ ] Should approval be cleared when a task is closed, so a reopened one needs a new yes? Recommended: no; the reopened task shows in Approved · To do where you can drag it back.
- [ ] Jira gets no `approve` capability here. Recommended: add it when a Jira project turns dispatch on.
- [ ] Later support runbooks may want to auto-approve some fix kinds (parent design §2). Recommended: decide in that task; it needs its own rule beside `person = true`.
- [ ] This repo's `.factory.toml` has no `[look] serve`, so the looks above are not taken and their criterion stays unticked. Recommended: accept it here, the mockup shows both widths; serving the Desk for looks is its own task.
- [ ] A comment on the task says "no model field" and leaves how the stage is kept to the design. Is `Task.approved` acceptable? Recommended: yes; it is the one yes/no that keeps the stage, with no who/when and no rank.
- [ ] The guard refuses `gh api` writes only when `-X` or `--method` is written; `gh api … -f` posts without either (read from `guard.py`, not run), so an unattended agent could add the approval label that way. Recommended: also refuse `gh api` calls that send fields to an issue's labels or create an issue, with a case in test 10.
