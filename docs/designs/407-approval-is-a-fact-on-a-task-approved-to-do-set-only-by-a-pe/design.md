# #407: Approval is a stage of a task: Approved · To do

**Design:** awaiting review

Parent design: [approve-and-walk-away.md](../approve-and-walk-away.md) (D-56, phase 1).

## Description

Nothing on a task says "the principal wants this built", so nothing can take work by itself. Approval becomes an
ordinary ticket stage: a fifth task status, `approved`, between `open` and `in_progress`, kept by the tracker like any
other stage and shown on the board as **Approved · To do**. A task is moved there like any other move (drag, button,
`factory task approve`, the API, or in the tracker itself), by a person or an agent; the later dispatch flow takes
what is in that stage.

This follows the principal's notes on the first design: "why it's not just a ticket stage, in all trackers it's also
out of the box to move between stages, and here anything in this stage would be pulled", and "agent can only work via
the flows or apis / clis in the system, so if we'll have a flow for that it could execute it". The yes/no field, the
port capability, the separate flow, the person-only rule and the guard rules of that design are gone.

This task builds no queue reader, rank or dispatcher.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/tasks/model.py` | Modify | Status `approved`, its word, `MOVES`, `move_problems` |
| 2 | `plugins/factory/sfactory/tasks/providers/github.py` | Modify | The stage is the label `status:approved`; map key, setup |
| 3 | `plugins/factory/sfactory/tasks/providers/jira.py` | Modify | The stage is a Jira status, `[tracker.map] approved = "status:Approved"` |
| 4 | `plugins/factory/sfactory/tasks/providers/memory.py` | Modify | `approved` in `MAP_KEYS` |
| 5 | `plugins/factory/sfactory/tasks/providers/commands.py` | Modify | Docstring: `status` may be `approved` |
| 6 | `plugins/factory/sfactory/tasks/store.py` | Modify | `Moved` announces `task.approved` |
| 7 | `plugins/factory/sfactory/tasks/steps.py` | Modify | `apply` runs `task.approve` and `task.unapprove` |
| 8 | `plugins/factory/sfactory/targets.py` | Modify | A target may refuse an action for its subject's state |
| 9 | `engine/engine/actions.py` | Modify | `plan` asks the target, so a preview says the refusal |
| 10 | `plugins/factory/sdlc/catalog.toml` | Modify | Event `task.approved`; actions `task.approve`, `task.unapprove` |
| 11 | `plugins/factory/sdlc/flows/task-apply.json` | Modify | Description names approve among the changes |
| 12 | `plugins/factory/sfactory/board.py` | Modify | Column `approved`; an approved task keeps its Stopped mark |
| 13 | `plugins/factory/sfactory/tasks/cli.py` | Modify | `factory task approve|unapprove`; the plan view prints column names whole |
| 14 | `engine/engine/desk/backlog_pages.py` | Modify | Drag to and from the stage, drawer link, status mark, lane summary |
| 15 | `tests/tracker_standins.py` | Modify | `FakeJira` has the status `Approved` |
| 16 | `tests/test_tracker_port.py` | Modify | Contract cases for the stage |
| 17 | `tests/test_backlog.py` | Modify | Moves, events, step, board, catalog |
| 18 | `engine/tests/test_backlog_engine.py` | Modify | Each face end to end, events, what the Desk shows |
| 19 | `docs/designs/backlog.md` | Modify | Five statuses, placement, mappings, events, actions |
| 20 | `docs/designs/approve-and-walk-away.md` | Modify | D-56 and §1 as built |
| 21 | `docs/BACKLOG.md` | Modify | D-56 row as built |

## Technical Design

### Data flow

```
 Desk button / drag ─┐
 factory task approve ├─▶ actions.plan ─▶ task-apply flow run (run log: who, when) ─▶ tracker.update(status=approved)
 POST …/act ─────────┘   (refuses a move                                                  │
                          from the wrong stage)                                           ▼
 moved in the tracker itself (label, Jira status) ─▶ feed read ─▶ projection ─▶ event task.approved
                                                                  │
                                                                  ▼
                                                   board column Approved · To do  ◀── later: dispatch reads this
 Start: the flow's first step moves approved → in_progress (today's `start` step, unchanged)
```

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| How the stage is kept | A fifth status, `approved`, in the model and in each tracker | The principal: a ticket stage, moved like any other. No field, no capability, no port method |
| How it is moved | Two named actions on the existing `task-apply` flow, like `task.drop` | Every change is a flow run; the run log already records who and when |
| Who may move it | Anyone who can run a task action, agents included | The principal: agents work only through flows, APIs and CLIs, and may run this one |
| Which moves the actions make | `task.approve`: open → approved. `task.unapprove`: approved → open. Repeating either does nothing | Approving a done or started task would silently reopen or restart it; rerunning a step must be harmless |
| Where that rule lives | `model.MOVES`; asked by `plan` (the preview) and by the step (against the tracker) | One owner; the projection `plan` reads may be behind the tracker |
| Leaving the stage | Start moves it to `in_progress`; closing closes it; nothing else clears it | No extra state to keep in step |
| GitHub | Open issue with `status:approved`; `status:in-progress` wins if both are there | The same way `in_progress` is kept today |
| Jira | The status named by `[tracker.map] approved` (default `Approved`) | Jira's own workflow stage; a project without it maps another name |
| Commands | No code: `status` passes through | The project's `update` command already moves status |
| Event | `task.approved` when a task enters the stage; approved → open is `task.changed` | `task.reopened` would be false for an un-approval |

**No migration.** No stored task has the status yet. An existing GitHub repo gets the label from `factory task setup`
(GitHub also creates a missing label when it is put on an issue). A Jira project needs the status in its workflow
before approval works there; until then the run fails saying so.

### Code

```python
# plugins/factory/sfactory/tasks/model.py
# module docstring unchanged. Replace the STATUSES and STATUS_WORDS lines:
STATUSES = ("open", "approved", "in_progress", "done", "dropped")  # approved: wanted, waiting to be taken
STATUS_WORDS = {"open": "Open", "approved": "Approved", "in_progress": "In progress", "done": "Done",
                "dropped": "Dropped"}
# after CLOSED:
# The named moves between two stages: the action → (the status it takes a task from, the status it moves it to)
MOVES = {"task.approve": ("open", "approved"), "task.unapprove": ("approved", "open")}


# new module function, after `change_problems`:
def move_problems(key: str, status: str, action: str) -> list[str]:
    """Why the named move can't be made from `status` (empty when it can, already made, or `action` is no move)."""
    if action not in MOVES or status in MOVES[action]:
        return []
    return [f"{key} is {STATUS_WORDS.get(status, status).lower()}, not {STATUS_WORDS[MOVES[action][0]].lower()}"]
```

```python
# plugins/factory/sfactory/tasks/providers/github.py
# The module docstring's mapping gains, after the in_progress line:
#     approved                   an open issue with the label the map names (`approved = "label:status:approved"`)
MAP_KEYS = {"in_progress": ("label:",), "approved": ("label:",), "kind": ("label:",), "priority": ("label:",),
            "size": ("label:",), "bucket": ("milestone",)}
DEFAULT_MAP = {"in_progress": "label:status:in-progress", "approved": "label:status:approved", "kind": "label:kind:",
               "priority": "label:priority:", "size": "label:size:", "bucket": "milestone"}
LABEL_COLOURS = {"kind": "1d76db", "priority": "b60205", "size": "c5def5", "in_progress": "fbca04",
                 "approved": "5319e7"}
STAGE_LABELS = ("in_progress", "approved")  # the statuses a label keeps, the one that wins first

# GitHubTracker._task: replace from `progress = self._label("in_progress")` to the end of the `if node["state"]` block
        staged = [s for s in STAGE_LABELS if self._label(s) in labels]
        used.update(self._label(s) for s in staged)
        if node["state"] == "OPEN":
            status = staged[0] if staged else "open"
        else:
            status = "dropped" if node.get("stateReason") in ("NOT_PLANNED", "DUPLICATE") else "done"

# GitHubTracker._labels, the whole method:
    def _labels(self, current: list[str], values: Mapping[str, Any]) -> list[str]:
        labels = list(current)
        for field in ("kind", "priority", "size"):
            if field in values:
                prefix = self._label(field)
                labels = [n for n in labels if not n.startswith(prefix)]
                if values[field]:
                    labels.append(prefix + values[field])
        if "status" in values:
            stages = {self._label(s) for s in STAGE_LABELS}
            labels = [n for n in labels if n not in stages]
            if values["status"] in STAGE_LABELS:
                labels.append(self._label(values["status"]))
        return labels

# GitHubTracker.setup: after the line that starts `wanted = [(self._label("in_progress")`:
        wanted += [(self._label("approved"), "approved", "approved: to do")]
# The registered Adapter's last text becomes:
#     "in_progress, approved, kind, priority, size: label:<prefix>; bucket: milestone"
```

```python
# plugins/factory/sfactory/tasks/providers/jira.py
# The module docstring: `[tracker.map]` gains
#     approved = "status:Approved"       # the workflow status that is Approved · To do
# and the status paragraph says: that status (not in the Done category) reads as approved.
DEFAULT_MAP = {"kind": "issuetype", "priority": "label:priority:", "size": "label:size:", "bucket": "fixVersion",
               "approved": "status:Approved", "dropped": "resolution:Won't Do"}
VOCABULARY = {"kind": ("issuetype", "label:"), "priority": ("priority", "label:"), "size": ("label:",),
              "bucket": ("fixVersion",), "approved": ("status:",), "dropped": ("resolution:",)}

# new JiraTracker method, after `_label`:
    def _approved(self) -> str:
        """The name of the workflow status that is approved, folded for comparing."""
        return self.map["approved"].removeprefix("status:").casefold()

# JiraTracker._task: after the `resolution`/`dropped` lines that settle `status`:
        if status in ("open", "in_progress") and (f.get("status") or {}).get("name", "").casefold() == self._approved():
            status = "approved"

# JiraTracker._move, the whole method:
    def _move(self, key: str, status: str) -> None:
        approved = self._approved()
        transitions = self._call("GET", f"/rest/api/3/issue/{key}/transitions").get("transitions", [])
        if status == "approved":
            chosen = next((t for t in transitions if t["to"]["name"].casefold() == approved), None)
        else:
            category = {"open": "new", "in_progress": "indeterminate", "done": "done", "dropped": "done"}[status]
            chosen = next((t for t in transitions if t["to"]["statusCategory"]["key"] == category
                           and t["to"]["name"].casefold() != approved), None)
        if chosen is None:
            hint = " (name your workflow's status in [tracker.map] approved)" if status == "approved" else ""
            raise Refused(f"{key}: no transition into {status} from where it is{hint}")
        body: dict[str, Any] = {"transition": {"id": chosen["id"]}}
        if status in ("done", "dropped"):
            resolution = "Done" if status == "done" else self.map["dropped"].removeprefix("resolution:")
            body["fields"] = {"resolution": {"name": resolution}}
        self._call("POST", f"/rest/api/3/issue/{key}/transitions", body)
```

```python
# plugins/factory/sfactory/tasks/providers/memory.py
MAP_KEYS = frozenset({"in_progress", "approved", "kind", "priority", "size", "bucket"})

# plugins/factory/sfactory/tasks/providers/commands.py, module docstring, after the operations table:
# A task's `status` is one of open, approved, in_progress, done, dropped; `update` moves it.
```

```python
# plugins/factory/sfactory/tasks/store.py, Moved.event, the whole property:
    @property
    def event(self) -> str:
        """The event a flow can follow: task.created, task.approved, task.started, task.done, task.dropped,
        task.reopened, or task.changed (the same status or an approval taken back, other fields)."""
        now_ = self.task.status
        if not self.before:
            return "task.created"
        if self.before == now_ or (self.before, now_) == ("approved", "open"):
            return "task.changed"
        return {"approved": "task.approved", "in_progress": "task.started", "done": "task.done",
                "dropped": "task.dropped"}.get(now_, "task.reopened")
```

```python
# plugins/factory/sfactory/tasks/steps.py
# module docstring: the `apply` line lists task.create, task.update, task.drop, task.approve and task.unapprove
# import: from .model import CHANGEABLE, MOVES, Change, Draft, Task, move_problems
def apply(env: Mapping[str, str], cwd: Path) -> str:
    run, _, settings, tracker = context(env, cwd)
    given = data(env)
    action = given.get("action", "")
    if action == "task.create":
        task = tracker.create(draft_from(given))
        runlog.set_subject(run.id, "task", task.key)
    elif action in MOVES:
        key = run.on("task")
        if not key:
            raise StepError(f"{action} needs the run's task")
        task = tracker.get(key)
        if problems := move_problems(task.key, task.status, action):
            raise StepError("; ".join(problems))
        if task.status != MOVES[action][1]:  # a rerun of this step finds the move made
            task = tracker.update(key, Change({"status": MOVES[action][1]}))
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
    record(run, tracker, task, env)
    return f"{task.key} {task.title}: {task.status.replace('_', ' ')}"
```

```python
# plugins/factory/sfactory/targets.py
# class Target gains a last field, after the existing ones:
    refuses: Callable[[str, Subject], str] | None = None  # why an action can't act on the subject as it is, or ""

# new function, after `_task`:
def _task_refuses(action: str, found: Subject) -> str:
    from .tasks.model import move_problems

    return "; ".join(move_problems(found.id, found.fields["status"], action))

# TASK gains the argument `refuses=_task_refuses`.
```

```python
# engine/engine/actions.py, in plan(), replace the `elif subject and target.find is not None:` branch:
        elif subject and target.find is not None:
            try:
                found = target.find(cfg, subject)
            except factory_targets.TargetError as e:
                refused = str(e)
            else:
                refused = target.refuses(action, found) if target.refuses else ""
```

```toml
# plugins/factory/sdlc/catalog.toml
# in [events], after "task.created":
"task.approved" = "a project's tracker: a task approved, waiting to be taken"

# new actions, after [actions."task.drop"]:
[actions."task.approve"]
name = "Approve"
does = "moves the task to Approved · To do"
on = "task"
flow = "task-apply"
needs = "update"

[actions."task.unapprove"]
name = "Un-approve"
does = "moves the task from Approved · To do back to Open"
on = "task"
flow = "task-apply"
needs = "update"
```

```json
// plugins/factory/sdlc/flows/task-apply.json: the "description" line becomes (no other line changes)
  "description": "The factory's default for a plain change to a task (create, change, drop, approve): one step that applies it to the tracker. A department that wants triage or a review first binds a flow of its own.",
```

```python
# plugins/factory/sfactory/board.py, in build()
    columns = [Column("open", "Open"), Column("approved", "Approved · To do"),
               Column("progress", "In progress, no flow")]
# column_of, the last line:
        return {"open": "open", "approved": "approved", "in_progress": "progress", "done": "done",
                "dropped": "dropped"}[task.status]
# `stopped`: the status test becomes
#             and task.status in ("open", "approved") else None
# The `approved` column is always shown, empty or not: it is where a card is dragged.
```

```python
# plugins/factory/sfactory/tasks/cli.py
# module docstring, after the `drop` line:
#     factory task approve KEY [--preview]         move it to Approved · To do
#     factory task unapprove KEY [--preview]       move it back to Open
# parser(), after the `drop` parser; and the `--preview`/`--json` loop becomes `for q in (nw, rn, ch, dr, ap, un):`
    ap = sub.add_parser("approve", help="approve a task: Approved · To do (runs task.approve's flow)")
    ap.add_argument("key")
    un = sub.add_parser("unapprove", help="move an approved task back to Open")
    un.add_argument("key")

# main(), after the `drop` branch:
    if a.cmd in ("approve", "unapprove"):
        return _act(cfg, f"task.{a.cmd}", a.key.lstrip("#"), {}, preview=a.preview, as_json=a.json)

# render_plan, the whole function:
def render_plan(b: board_mod.Board) -> str:
    cols = [c for c in b.columns]
    width = {c.id: max(len(c.name) + 2, 8) for c in cols}
    out = [header(b), "", f"{'Bucket':<20}" + "".join(f"{c.name:>{width[c.id]}}" for c in cols)]
    lane_cards: dict[str, list[board_mod.Card]] = {}
    for c in b.cards:
        lane_cards.setdefault(c.task.bucket or "", []).append(c)
    for bucket in b.bucket_order:
        cards = lane_cards.get(bucket, [])
        if not cards:
            continue
        row = f"{(bucket or board_mod.NO_BUCKET)[:19]:<20}"
        row += "".join(f"{sum(1 for c in cards if c.column == col.id) or '·':>{width[col.id]}}" for col in cols)
        out.append(row)
    return "\n".join(out)
```

```python
# engine/engine/desk/backlog_pages.py
STATUS_MARK = {"open": ("active", "Open"), "approved": ("queued", "Approved"),
               "in_progress": ("running", "In progress"), "done": ("done", "Done"),
               "dropped": ("skipped", "Dropped")}

# card_html: inside `if "update" in view.can and c.run is None and not t.is_closed:`, after `attrs` is set:
        if t.status == "open" and not c.unmapped:  # an unmapped card would not move
            attrs["data-approve"] = act_url(project_id, "task.approve", t.key)
        elif t.status == "approved" and not c.unmapped:
            attrs["data-unapprove"] = act_url(project_id, "task.unapprove", t.key)

# lane_summary: the return line becomes (a column's name may hold " · "):
    return ", ".join(parts)

# board_html: the column's drop target, replacing `drop = {"done": "", "dropped": "drop"}.get(col.id, "")`:
            drop = {"open": "unapprove", "approved": "approve", "dropped": "drop"}.get(col.id, "")
# board_html: the drag note's two strings become:
            '<p class="note drag-note" hidden data-drag-note>Drag a card to Approved · To do to approve it (back to '
            'Open to un-approve), to the first stage to start it, or to Dropped to drop it. Only a run moves a card '
            'between stages.</p>'

# drawer_html: the `quiet` block that adds Change… and Drop… becomes:
    quiet = []
    if "update" in view.can and not t.is_closed and c.run is None:
        if t.status == "open" and not c.unmapped:
            quiet.append(link(act_url(project_id, "task.approve", t.key), "Approve…"))
        elif t.status == "approved":
            quiet.append(link(act_url(project_id, "task.unapprove", t.key), "Un-approve…"))
        quiet += [link(act_url(project_id, "task.update", t.key), "Change…"),
                  link(act_url(project_id, "task.drop", t.key), "Drop…")]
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

The comment above the drag code also names approval. A drop opens the action's confirm page, as every drag does.

## Constraints & Verification

- Names are fixed: status `approved`, actions `task.approve` and `task.unapprove`, event `task.approved`, column id
  `approved`, label `status:approved`, map key `approved`.
- Do not add a field, a port method, a capability, a flow, a guard rule or a person-only check. No queue reader, rank
  or dispatcher.
- Errors: a move from another stage → the preview and the act refuse "412 is in progress, not open" (API 409); if the
  tracker moved since the last read, the step fails with the same words. A run already open on the task → refused as
  for every task action. A Jira workflow without the status → the run fails naming `[tracker.map] approved`. A
  commands tracker whose command refuses the status → its own last line.
- Do not edit `.factory/`. Standard library only under `plugins/factory`.
- Meaning never rests on colour: the column and the word say "Approved".
- Gate: `factory verify` passes.

## Testing Approach

Reuse `Contract` and its provider classes, `FakeGitHub`, `FakeJira`, `Steps.env`, `Board.make`, `BacklogEngineTest`.

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | the stage moves like any other | `tests/test_tracker_port.py` | contract | On every provider: open → approved → open, approved → in_progress, approved → dropped; each reads back, `closed` stays empty while approved, `changes(cursor)` lists the move, a title edit keeps the stage (extend the all-statuses test) |
| 2 | GitHub label | same | unit | The label is added and removed and other labels kept; a label added by hand reads as approved and is not in `extra["labels"]`; with both stage labels it reads in progress; `setup` makes it |
| 3 | Jira status | same | unit | Approving takes the transition into `Approved`; `open` never lands on it (the stand-in lists `Approved` first); a mapped name the workflow lacks is `Refused` naming the map key; a bad `approved` mapping is named by `check()` |
| 4 | moves and events | `tests/test_backlog.py` | unit | `move_problems` for each action against each status; `Moved.event`: into approved → `task.approved`, approved → open → `task.changed`, new → `task.created` |
| 5 | the step | same | integration | `apply` with `task.approve` moves tracker and projection and its result holds `task.approved`; run twice it succeeds; on a task the tracker has as done it fails and changes nothing; un-approve reverses |
| 6 | board | same | unit | An approved task → `approved`; a live delivery run wins; the column shows when empty; an approved task with a failed run is marked Stopped; the plan view prints "Approved · To do" whole. Update the expected column lists |
| 7 | catalog | same | unit | Both actions are in the catalog with flow `task-apply` (turn the exact list of actions into a membership check) |
| 8 | each face | `engine/tests/test_backlog_engine.py` | end-to-end | `factory task approve` then `unapprove`, and `POST …/act` with each action (also with a script's token: it is allowed): each ends in an `ok` `task-apply` run and the card moves; approving an in-progress task is refused by the preview, nothing started |
| 9 | a flow follows approval | same | end-to-end | A project flow triggered by `task.approved` gets one run after an approval by action, and one after the status is set in the stand-in tracker and the feed is poked (polled with a deadline) |
| 10 | what the Desk shows | same, a plain `TestCase` on a built board | unit | An open card has `data-approve`, an approved one `data-unapprove`; the column has `data-accept="approve"`; the drawer says `Approve…` or `Un-approve…`; a folded lane reads "1 open, 1 approved · to do" |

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

1. [ ] Write test 4's `move_problems` cases in `tests/test_backlog.py`, see them fail, then add the status, `MOVES` and `move_problems` in `plugins/factory/sfactory/tasks/model.py`.
2. [ ] Add the `Approved` status to `FakeJira` in `tests/tracker_standins.py` (listed first in `CATEGORIES`, category `new`).
3. [ ] Write tests 1 to 3 in `tests/test_tracker_port.py` and see them fail.
4. [ ] Add the label stage in `plugins/factory/sfactory/tasks/providers/github.py`.
5. [ ] Add the status mapping in `plugins/factory/sfactory/tasks/providers/jira.py`.
6. [ ] Add the map key in `plugins/factory/sfactory/tasks/providers/memory.py` and the docstring line in `plugins/factory/sfactory/tasks/providers/commands.py`.
7. [ ] Write test 4's event cases in `tests/test_backlog.py`, see them fail, then announce `task.approved` in `plugins/factory/sfactory/tasks/store.py`.
8. [ ] Write test 7 in `tests/test_backlog.py`, see it fail, then add the event and actions in `plugins/factory/sdlc/catalog.toml` and the description in `plugins/factory/sdlc/flows/task-apply.json`.
9. [ ] Write test 5 in `tests/test_backlog.py`, see it fail, then add the moves in `plugins/factory/sfactory/tasks/steps.py`.
10. [ ] Write test 6 in `tests/test_backlog.py`, see it fail, then add the column and the Stopped rule in `plugins/factory/sfactory/board.py`.
11. [ ] Write tests 8 and 9 in `engine/tests/test_backlog_engine.py` and see them fail.
12. [ ] Add `refuses` in `plugins/factory/sfactory/targets.py` and ask it in `engine/engine/actions.py`.
13. [ ] Add `approve`, `unapprove` and the plan view's widths in `plugins/factory/sfactory/tasks/cli.py`.
14. [ ] Write test 10 in `engine/tests/test_backlog_engine.py`, see it fail, then change `engine/engine/desk/backlog_pages.py`.
15. [ ] Update `docs/designs/backlog.md`: five statuses (model table and layer list), the placement rule, the GitHub mapping table, the `[tracker.map]` example, `task.approved` among the events, the two actions.
16. [ ] Update `docs/designs/approve-and-walk-away.md` (§1: a fifth status, not "statuses stay four"; D-56; §5 task 1: agents may move a card there).
17. [ ] Update the D-56 row in `docs/BACKLOG.md` the same way.
18. [ ] Run `factory verify` and fix what it reports.

## Acceptance Criteria

- [ ] `approved` is in `STATUSES` of `tasks/model.py`; `Task` has no new field, `Tracker` no new method and `CAPABILITIES` no new entry.
- [ ] `factory task approve KEY` and `unapprove KEY`, `POST …/act` with `act=task.approve|task.unapprove`, and the Desk each move the task through a `task-apply` run, which records who and when (tests 8, 10).
- [ ] An agent or script token is not refused (test 8).
- [ ] A move from any other stage is refused in words, by the preview and by the step (tests 4, 5, 8).
- [ ] The contract tests pass on the memory, GitHub, Jira and commands providers (tests 1 to 3).
- [ ] `task.approved` starts a flow that follows it, whether the task was approved by action or in the tracker (test 9).
- [ ] An approved task sits in Approved · To do on the board, the list and the plan, and can be dragged there and back (tests 6, 10).
- [ ] At phone width the board, the list, the plan and the drawer add no sideways scroll of the page itself, and read in both themes (look:backlog-approved, look:backlog-approved-list, look:backlog-approved-plan, look:backlog-approved-drawer).
- [ ] `factory verify` passes.

## Open Questions

- [x] A field or a stage? A stage, the fifth status (the principal, on the first design). This replaces "statuses stay four" in the task's text and in the parent design.
- [x] Is an agent refused? No (the principal: it may run the flow). This replaces "set only by a person" in the task's title.
- [ ] With agents allowed, an agent can approve work it filed itself, and once the dispatch flow (#415) exists that work runs without your yes. Is that what you want? Recommended: yes for now, as your note says; the run records who, and #415 or the support flow (#417) can add a rule if you want one.
- [ ] "Who and when" shows on the run's own page; the task's list of runs names the flow, "Apply a task change", not "Approve". Is that enough? Recommended: yes; no change for it here.
- [ ] Should a task moved in the tracker itself (label, Jira status) count as approved? Recommended: yes, the tracker is the record and you can approve from your phone.
- [ ] A Jira workflow needs a status for this stage. Recommended: default name `Approved`, remapped per project in `[tracker.map]`.
- [ ] Found while designing, not part of this task: a run started with `factory sdlc run start` inside a flow step is recorded as a person's (`sfactory/sdlc.py`, `person=True`), which production steps trust. Recommended: file it as its own bug.
- [ ] This repo's `.factory.toml` has no `[look] serve`, so the looks above are not taken and their criterion stays unticked. Recommended: accept it here; the mockup shows both widths.
