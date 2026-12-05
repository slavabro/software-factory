# Design: each project's backlog, seen where every task sits (F-74 to F-79)

The principal opens a project on the Desk and sees its whole backlog at once: every task, in the status it sits in,
in the plan bucket it belongs to (a release, a milestone, the inbox, the icebox), with what blocks it and what is
working on it now. The statuses are not in the factory's code: they come from one file in the project's repo, made
from a factory template, so a project that works another way changes a file, not the factory. The same backlog
reads the same from the Desk, the CLI and a JSON API. One board per project; nothing is combined across projects.
Later, the same board starts a flow on a task (F-78), and the backlog can live in Jira or another tracker with the
factory reading and writing it both ways (F-79). The factory's own backlog and roadmap are the first project on it
(F-04 step 1); FamilyOffice, already on the task system, is the second.

D-32 says what the board is for (the big picture; working on one ticket stays in the developer's tools), D-33 where
the statuses live, D-34 how a tracker joins.

## The picture

Each house keeps its job list on a board in the office: one column per state a job can be in, one row per phase of
the plan. The columns and rows are painted from the house's own rulebook page, so a house that works another way
repaints its board by changing that page. A card says what the job is, what it waits for, and which crew is on it
now. The client looks at the board; nobody does the job at the board.

## 1. What the principal sees and does

**On the Desk:** Projects → FamilyOffice → Backlog (sample numbers). A kanban board first, with filters and two
other views of the same tasks.

```
FamilyOffice backlog · 11 in progress · 130 open · 116 done · 3 blocked · 2 in a run now           main @ 4f2a9c1
[ Board ] [ List ] [ Plan ]     Search…   Kind ▾  Bucket ▾  Priority ▾  Size ▾  ☐ blocked  ☐ in a run  ☐ has PR
Swimlanes: Bucket ▾                                                                     Done, Closed: last 14 days
──────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 OPEN · 130                        IN PROGRESS · 11                  DONE · 6 of 116     CLOSED · 1 of 9
 ▾ v0.2 · 12                       ▾ v0.2 · 4                        ▾ v0.2
 ┌─────────────────────────────┐  ┌─────────────────────────────┐  ┌─────────────────────┐
 │ 2.61 Basis            M  P1 │  │ 2.58 Tax lots         L  P0 │  │ 2.40 FX feed  ✓ done│
 │ ⊘ blocked: 2.58 in progress │  │ ▶ Feature delivery · Build  │  └─────────────────────┘
 └─────────────────────────────┘  │ PR #212 open                │
                                  └─────────────────────────────┘
 ▸ v0.3 · 18                       ▸ v0.3 · 2
 ▸ Inbox · 21 …
```

**The board (kanban), the default view:**

- **Columns** are the statuses, in the workflow file's order, each headed with its count (and its limit, when the
  file sets one: a column over it says so in words and with a shape). Done and dropped columns show the last 14 days
  and "6 of 116"; the window is a filter.
- **Swimlanes** group the cards across all columns: by bucket (the default, in plan order), kind, priority, or none.
  A lane folds to its header and counts; folded lanes are remembered in the URL.
- **A card:** ID, title, kind, size, priority; **blocked** (a word and the ⊘ shape) when a dependency is not in a
  `done` status, naming it and where it sits; **in a run** (▶, the flow and its current step, from the run log);
  **in a PR** (the open PR that changes or names it); a status on an open PR's branch that differs from the default
  branch ("moving to In progress in PR #212"). Status is a word and a shape, never colour alone (CLAUDE.md rule 6).
  Clicking a card opens its spec on GitHub (or its page in the tracker): no zoom into a ticket on the Desk (D-32).
- **Statuses no file maps** (a tracker's status nobody mapped, a front-matter value the workflow file doesn't know)
  get their own column, **Unmapped**, with a count and what to do; they are never dropped.

**Filters**, on every view: free text (ID and title), kind, bucket, priority, size, status, blocked, in a run, has a
PR, and the done window. Every filter, the view, the swimlanes and folded lanes live in the URL, so a filtered board
is a link; the same names are the CLI's flags and the API's query parameters. `/` jumps to search, `b` `l` `p`
switch views.

**The other views** of the same tasks and filters:

| View | Shows | For |
|---|---|---|
| **List** | one row per task: ID, title, status, bucket, kind, priority, size, deps, run, PR, updated; sortable by any column | finding and comparing, a long backlog at a glance |
| **Plan** | the roadmap: buckets in plan order (rows) by statuses (columns), with counts and a bar of done against the rest per bucket; a cell opens the board filtered to it | how far each release or milestone is, and what is left in it |

New views (a timeline once buckets carry dates, a dependency graph) are views of the same read model: no new data.

**On a phone:** the board shows one column at a time with the statuses as tabs; List and Plan keep their columns
that fit.

**From a chat or a terminal**, the same:

```sh
factory task board                       # the headline, then the board as text, lane by lane
factory task board --view list --kind bug --blocked   # the same views and filters, by the same names
factory task board --bucket v0.2 --json  # the same read model as JSON
factory task workflow                    # the statuses, kinds, buckets and IDs this repo's workflow file defines
```

**Through the API:** `GET /api/projects/FamilyOffice/backlog?bucket=v0.2&blocked=1` returns the JSON
`factory task board --json` prints (F-77).

## 2. The pieces, each with one owner

| Piece | Owner | What it does |
|---|---|---|
| The workflow | the project's `.factory/tasks.toml` (in `[sdlc] dir`) | statuses and their categories, kinds, plan buckets, the ID format, where the tasks live (its source) |
| Templates | the factory's `plugins/factory/tasks/templates/<id>.toml` | the files `factory task init --template` copies; a project's board never changes because a template did |
| The fixed vocabulary | the factory's code (`sfactory/taskflow.py`) | the four categories and the field types; the only task words code may rely on |
| Reading and writing tasks | the task source (`sfactory/tasksource.py`): a port, with the files source (F-03) first | every read and change of a task goes through it; the board, `factory task`, flows and the tracker sync all use it |
| The board | `sfactory/board.py`: one read model built from the workflow, the source, the run log and open PRs | the Desk page, `factory task board` and the API all show it; nothing keeps its own copy |
| The Desk's page and API | `engine/engine/ops.py` (`ops.backlog(repo)`) and the Desk server | read from the default branch, like flows; the page and `/api/…` serialise the same dataclass |

## 3. The workflow file

One TOML file per project, `.factory/tasks.toml`, copied from a factory template and then the project's own. It is
the only place a project's statuses, kinds and buckets are named.

```toml
# FamilyOffice's, from the template `standard` (today's behaviour of the task system)
[ids]
format = "{priority}.{n}"            # or "F-{n}"; a subtask adds a letter (1.60a). The prose pattern is derived
legacy_duplicates = ["0.9", "0.13", "1.42"]

[source]
kind = "files"                       # files (docs/tasks/), commands (the repo's own commands), jira (F-79)
dir = "docs/tasks"

[[statuses]]                         # in board order
id = "open"
name = "Open"
category = "todo"
folders = ["backlog", "active"]      # files source: where a task in this status may live; the first is where it moves
[[statuses]]
id = "in_progress"
name = "In progress"
category = "doing"
folders = ["active"]
stamps = "started"                   # entering this status writes today's date into this field
[[statuses]]
id = "done"
name = "Done"
category = "done"
folders = ["completed"]
stamps = "completed"
[[statuses]]
id = "closed"
name = "Closed"
category = "dropped"
folders = ["closed"]
needs = ["reason"]                   # fields a task must have to enter this status

[[kinds]]
id = "task"
[[kinds]]
id = "bug"
first_in_bucket = true               # today's --bug: a new bug goes to the top of its bucket

[[buckets]]                          # the plan, in order: the board's rows and BACKLOG.md's blocks
id = "inbox"
role = "inbox"                       # inbox (new and unsorted) | plan (a release, a milestone) | parked
[[buckets]]
id = "v0.2"
role = "plan"
# …
[[buckets]]
id = "icebox"
role = "parked"
```

**Categories** are the fixed set the code knows: `todo`, `doing`, `done`, `dropped`. Every status has exactly one.
They answer the questions code must answer without knowing a project's words: is a dependency finished (`done`),
is a task being worked on (`doing`), may a flow start on it, which count goes in the headline. Trackers have the same
idea (Jira's status categories), which is what makes F-79's mapping total.

**What a project can say, and what it changes:**

| In the file | Changes |
|---|---|
| statuses, their order and names | the board's columns; `factory task move` accepts them; `check` validates every task against them |
| `to = [...]` on a status | which statuses it may move to (absent: any); a move outside it is refused with the allowed ones |
| `stamps`, `needs` | what a move writes and requires (today's `started`, `completed`, `reason` are the standard template's) |
| `announces = "task.ready"` on a status | entering it emits that event (F-78), so flows can start on it; the event becomes known to `sdlc check` |
| `kinds`, with `statuses = [...]` | a kind may use a subset (a `decision` goes open → decided); the board filters by kind |
| `buckets` | the board's rows and their order; BACKLOG.md must hold one generated block per bucket, and `check` says which is missing or extra |
| `ids.format` | what `factory task new` hands out and what counts as a task reference in prose (`factory spec check`) |
| `[source]` | where tasks are read and written (section 4) |

**Commands follow the file.** `factory task move ID STATUS [--reason …]` is the one change of status. `start`,
`complete` and `close` stay as names for "move to the first status of category doing / done / dropped", so skills
that call them keep working in every project. The front-matter key `version` becomes `bucket` (it holds a
milestone or the icebox as often as a version); both repos' specs move in the same change, no compatibility reader
(greenfield).

**Templates** (`factory task templates`, `factory task init --template ID`): `standard` (the four above, a repo's
first), `design-build` (open → designing → ready to build → building → in review → done / dropped, with
`announces = "task.ready"` on ready to build) and `decisions` (open → decided / dropped). A template is a starting
point, copied whole: there is no inheritance to resolve and nothing changes under a project without its own PR.

**Checked in CI.** `factory task check` validates the file (unique ids, one category each, at least one status per
category a command needs, `to` naming real statuses, folders under the source's dir, buckets matching BACKLOG.md's
blocks) and every task against it. `factory sdlc check` refuses a flow that names a status or event the file
doesn't have (F-78).

## 4. The task source: one port, many places

Every read and write of tasks goes through one port, so the board, the commands, flows and a tracker never reach
past it:

```python
class TaskSource(Protocol):
    can: frozenset[str]                        # "read", "create", "move", "set", "changes"
    def tasks(self) -> list[TaskRecord]: ...   # every task, statuses already mapped to the workflow file's
    def create(self, draft: TaskDraft) -> str: ...
    def move(self, key: str, status: str, fields: dict[str, str]) -> None: ...
    def set(self, key: str, fields: dict[str, str]) -> None: ...
    def changes(self, since: str) -> tuple[list[TaskChange], str]: ...   # for task events; the cursor is opaque
```

`TaskRecord` is the one shape: key, title, kind, status, bucket, order, priority, size, parent, deps, url, updated,
the source's own status word (kept for **Unmapped**) and the rest of its fields as strings.

| Source | Reads | Writes | Changes |
|---|---|---|---|
| `files` (F-03, first) | the specs on the default branch (a checkout of `origin/<default>`, as flows are read) | the spec's front matter and its folder, in the working tree, landing by PR | the default branch's git log since a commit |
| `commands` (the repo's own commands, e.g. GitHub issues) | a `list` command that prints records as JSON lines | `new`, `move`, `set` commands; a missing one means that capability is absent | none until the tracker sends events |
| `jira` and others (F-79) | the tracker's API | the tracker's API | the tracker's webhooks or polling |

A capability a source lacks is a refusal with a reason, never a silent no-op: the board then hides the action it
would need. The Desk never writes a spec file itself; when a move arrives from the Desk or a flow (F-78), the files source
opens a PR through the same writer `factory sdlc` uses, and the card shows "moving to … in PR #n" until it merges.

**The default branch is the record.** A spec changed on a branch is not where the task sits until it merges; the
board overlays an open PR's change on the card instead of guessing.

## 5. The same through the Desk, the CLI and the API

One operation, three ways in. `board.read(project) -> Board` builds the read model; `ops.backlog(repo)` runs it on
the repo's default branch; the Desk renders it, `factory task board` prints it (`--json` the dataclass) and
`GET /api/projects/<name>/backlog` returns it. F-77 makes this the rule for the whole Desk: every page's read and
every action is also a JSON endpoint on the same `ops` function, guarded like the forms (localhost Host check, the
token as `Authorization: Bearer`, an Origin check for a browser), so anything the Desk does a script or agent can
do too, and nothing has two implementations.

## 6. The factory's own backlog on it (F-04 step 1)

The factory's backlog is the first project, because its roadmap is what the principal steers. Its rows move into
specs: `docs/tasks/` with `.factory/tasks.toml` from the `standard` template, plus the kind `decision` with its own
statuses (open → decided / dropped, `decided` in category `done`):

| Today in BACKLOG.md | Becomes |
|---|---|
| an F row, its Status column | a task spec `F-nn` (`ids.format = "F-{n}"`): not built → open, partial → in progress, built → done; the rest of the Status text goes into the spec's body |
| a D row | a `decision` spec `D-nn`; Decided → decided, Open → open with its recommendation in the body |
| milestone M1 and the roadmap's layers | buckets, in their order (`M1`, `layer-1` … `layer-10`, `inbox`, `parked`) |
| phases | dropped as grouping: the buckets carry the plan |
| prose (direction, the picture, the scenarios, the maps of where each task sits) | stays in BACKLOG.md around the generated blocks |

After it, this backlog is generated like FamilyOffice's and a branch never edits a table line by hand.

## 7. Later: start a flow from a task (F-78)

A flow says which tasks it works on, in its trigger, and the board offers it on exactly those cards:

```json
"triggers": [{"manual": true, "tasks": {"statuses": ["ready_to_build"], "kinds": ["task", "bug"]}},
             {"event": "task.ready"}],
"task": {"start": "building", "done": "in_review"}
```

- **Offered dynamically:** the card's **Start…** menu lists every flow on the default branch whose trigger matches
  the task, read when the page loads. A new flow file or a changed status list changes the menu without code.
- **Moves the task:** the run moves the task to `start` when it begins and to `done` when it ends well, through the
  task source; a failed run leaves it where it is and says so on the card.
- **One operation:** `ops.run_flow(repo, process, task)` (it exists; the Desk's button gains the task), the CLI's
  `factory engine flow run REPO PROCESS --task ID`, and `POST /api/projects/<name>/flows/<id>/runs`.
- **Task events:** the files source's `changes` turns merged moves into `task.moved` and the status's `announces`
  event, delivered by the engine's event poll beside GitHub's. `sdlc check` knows a project's task events from its
  workflow file, so `task.ready` is no longer a name in the design only.

## 8. Later: Jira and other trackers, both ways (F-79)

The tracker is the project's record: `[source] kind = "jira"` with its site, project key and the name of the secret
that holds the token (never the token). Each status in the workflow file lists the tracker statuses it covers
(`jira = ["To Do", "Selected for Development"]`), and `check` refuses a tracker status two statuses claim. The board
reads through the source; moves, new tasks and fields go back through it; the tracker's changes become task events
for flows. Designs and capability specs stay in the repo (`docs/tasks/active/<KEY>-<slug>/design.md`), linked by the
tracker's key, because they land with the code. Two records kept in step by merging are not offered (D-34).

## 9. Future cases and where they land

| Case | How the design takes it |
|---|---|
| A project adds a "QA" status | a line in its workflow file, by PR; the board, `move` and `check` follow; nothing in the factory changes |
| A new kind (incident, spike, epic) | `[[kinds]]`, optionally with its own statuses; the board's filter lists it |
| Sprints, releases with dates | a bucket with `role = "plan"` and optional `starts`, `ends`; the Plan view's rows are already buckets, and a Timeline view reads the dates |
| A new flow should be startable on tasks | its trigger names the statuses it takes (F-78); the card's menu shows it on the next load |
| GitHub issues, Linear, Jira | a source behind the same port (F-79); the board and flows don't change |
| A second person (D-26) | an `assignee` field the source carries; the board's filter, not a new view |
| Editing the workflow on the Desk | the file is data with one writer, like flows (D-14); a later Desk editor writes it by PR |
| WIP limits per status | `limit = n` on a status; the board marks a column over it (word and shape) |

## 10. Build order

| Step | What | Task | Stands on |
|---|---|---|---|
| 1 | The workflow file, its templates and `check`; `factory task` reads statuses, kinds, buckets and IDs from it; `move`; `bucket` replaces `version` in both repos | F-74 | F-03 |
| 2 | The task source port with the files source; every `factory task` command and the renderer go through it | F-75 | 1 |
| 3 | The factory's backlog and roadmap as tasks | F-04 step 1 | 1, 2 |
| 4 | The Desk's JSON API on every `ops` read and action | F-77 | — (parallel with 1 to 3) |
| 5 | The board: `board.read`, `factory task board`, the Desk's Backlog page, `/api/…/backlog`; on both repos | F-76 | 2, 4 |
| 6 | Start a flow from a task; flows move tasks; task events | F-78 | 5, F-26 |
| 7 | Jira and other trackers, both ways | F-79 | 2, 6 |

Steps 1 to 5 are the visibility the principal asked for first; 6 and 7 add acting on it.

## Out of scope

Working on one ticket on the Desk (D-32): its design, comments, review and agent sessions stay in GitHub, the editor
and Orca. One board across projects: each project has its own. Drag and drop: until F-78, the board only reads;
a move is `factory task move` or a flow. With F-78 a drag to another column is a move through the task source (a PR
for files), allowed only where the workflow file's `to` allows it.
