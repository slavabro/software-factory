# Design: each project's backlog as a board, moved by its flows (F-74 to F-79)

The principal opens a project on the Desk and sees its whole backlog as a kanban board: every task where it sits,
what blocks it, and what works on it now. The board has no stages of its own. Before work starts a task is **Open**;
while a flow works on it, it sits in the **stage of that flow** its run has reached (FamilyOffice's Feature delivery:
Design, Build, Land); after, it is **Done** or **Dropped**. So the board's middle columns are the project's flow:
add a stage to the flow and the board grows a column; nothing else is configured twice. Each project names its
default flow (per kind of task where it needs more than one), and that flow is what moves a task across the board.

The same board reads the same from the Desk, the CLI and a JSON API. One board per project; nothing is combined
across projects. The factory's own backlog and roadmap are the first project on it (F-04 step 1); FamilyOffice,
already on the task system, is the second. Later the board acts: a new task, a flow started on a task (F-78), and a
tracker such as Jira as the place tasks live (F-79).

D-32 says what the board is for (the big picture; working on one ticket stays in the developer's tools), D-33 where
its columns come from, D-34 how a tracker joins.

## The picture

Each house keeps its job list on a board in the office. Jobs not started wait on the left; finished ones go to the
right. In between, the columns are the house's own way of building, copied from its rulebook: when a crew takes a
job, the card moves along those columns as the crew works, by itself. Change the rulebook and the middle of the
board changes with it. The client looks at the board; nobody does the job at the board.

## 1. What the principal sees

**On the Desk:** Projects → FamilyOffice → Backlog (sample numbers). A kanban board first, with filters and two
other views of the same tasks.

```
FamilyOffice backlog · 130 open · 4 in a flow · 7 in progress by hand · 116 done · 3 blocked      main @ 4f2a9c1
[ Board ] [ List ] [ Plan ]    Search…   Kind ▾  Bucket ▾  Priority ▾  Size ▾  ☐ blocked  ☐ in a flow  ☐ has PR
Swimlanes: Bucket ▾                                              [ + New task ]        Done, Dropped: last 14 days
───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 OPEN · 130        IN PROGRESS,    ── Feature delivery ──────────────────────────   DONE · 6 of 116   DROPPED · 1
                   NO FLOW · 7     DESIGN · 1     BUILD · 2          LAND · 1
 ▾ v0.2 · 12       ▾ v0.2          ▾ v0.2         ▾ v0.2             ▾ v0.2         ▾ v0.2
 ┌──────────────┐  ┌────────────┐  ┌──────────┐   ┌──────────────┐   ┌──────────┐   ┌───────────────┐
 │2.61 Basis  M │  │2.30 Import │  │2.64 Rules│   │2.58 Tax lots │   │2.55 Fees │   │2.40 FX feed   │
 │⊘ blocked:    │  │ by hand    │  │◆ waits   │   │▶ Build ·     │   │PR #209   │   │✓ done         │
 │  2.58 Build  │  └────────────┘  │  for you │   │  implement   │   │          │   └───────────────┘
 │[Start ▸]     │                  └──────────┘   │PR #212 open  │   └──────────┘
 └──────────────┘                                 └──────────────┘
 ▸ v0.3 · 18 …
```

**The board (kanban), the default view:**

- **Columns:** Open; In progress, no flow (only when a task is in progress by hand); the default flow's stages in its
  order; Done; Dropped. Each column is headed with its count. Done and Dropped show the last 14 days and "6 of 116";
  the window is a filter.
- **Swimlanes** group the cards across all columns: by bucket (the default, in plan order), kind, priority, or none.
  When a project's kinds run through different flows, the lanes are the flows, each with its own stage columns.
  A lane folds to its header and counts.
- **A card:** ID, title, kind, size, priority, and what is true of it now: **blocked** (⊘, naming the dependency and
  where it sits); **in a flow** (▶, the step it is on); **waits for you** (◆, a human step, answered in the inbox,
  D-19); **stopped** (■, the stage its last run stopped at and why, with a link to the run); **in a PR** (the open PR
  that carries it). Every mark is a word and a shape, never colour alone (CLAUDE.md rule 6). Clicking a card opens its
  spec on GitHub (or its page in a tracker): there is no zoom into a ticket on the Desk (D-32).
- **Unmapped:** a task whose status nobody can place (a tracker status the settings don't map) gets its own column
  with a count and what to do; it is never dropped.

**Filters**, on every view: free text (ID and title), kind, bucket, priority, size, column, blocked, in a flow, has a
PR, and the done window. The view, filters, swimlanes and folded lanes live in the URL, so a filtered board is a link;
the same names are the CLI's flags and the API's query parameters. `/` jumps to search, `b` `l` `p` switch views.

**The other views** of the same tasks and filters:

| View | Shows | For |
|---|---|---|
| **List** | one row per task: ID, title, column, bucket, kind, priority, size, deps, run, PR, updated; sortable by any column | finding and comparing, a long backlog at a glance |
| **Plan** | the roadmap: buckets in plan order (rows) by columns, with counts and done against the rest per bucket; a cell opens the board filtered to it | how far each release or milestone is, and what is left in it |

A new view (a timeline once buckets carry dates, a dependency graph) reads the same model: no new data.
On a phone the board shows one column at a time with the columns as tabs; List and Plan keep the columns that fit.

**From a chat or a terminal**, the same:

```sh
factory task board                                   # the headline, then the board as text, lane by lane
factory task board --view list --kind bug --blocked  # the same views and filters, by the same names
factory task board --bucket v0.2 --json              # the read model as JSON
```

**Through the API:** `GET /api/projects/FamilyOffice/backlog?bucket=v0.2&blocked=1` returns the JSON
`factory task board --json` prints (F-77).

## 2. Where a card sits: one rule

A task's file (or tracker issue) records only a coarse **status**, one of four the factory fixes: `open`,
`in_progress`, `done`, `closed`. Where its card sits comes from that and from the run log, in this order:

1. **A run of a flow on this task is in flight** → the stage of the step the run is on (the flow file says which
   stage each step belongs to; the run log says which step the run is on). At a human step it also waits for you.
2. **Otherwise, the status on the default branch:** `open` → Open (marked stopped, with the stage, when its latest
   run ended badly); `in_progress` → In progress, no flow; `done` → Done; `closed` → Dropped.
3. **A status changing in an open PR** (the flow's PR completing it) is marked on the card until it merges.

So a card moves across the stages by itself as the run works, without a commit per stage; the status file changes
only when the work lands. A run lives in `runs.db` and the flow in the repo, both already there (F-61).

## 3. The pieces, each with one owner

| Piece | Owner | What it does |
|---|---|---|
| The stages | the project's flows, `.factory/processes/<id>.json` (a step's `stage` starts one, D-29) | the board's middle columns, in order |
| Which flow moves which task | the task settings, `.factory/tasks.toml` (`default_flow`, per kind `flow`) | the board's columns and the card's main **Start** |
| Which flows a task may be started in | each flow's trigger (`{"manual": true, "tasks": {…}}`, F-78) | the card's **Start ▸** menu |
| Where a run is | the run log (`runs.db`, `sfactory/runlog.py`) | the stage a card sits in now |
| The tasks and their status | the task source (`sfactory/tasksource.py`): files (F-03) first | every read and change of a task |
| The four statuses | the factory's code (`sfactory/tasks.py`) | the only task words code relies on |
| The board | `sfactory/board.py`: one read model from the owners above and open PRs | the Desk page, `factory task board` and the API all show it; nothing keeps its own copy |
| The Desk's page and API | `engine/engine/ops.py` (`ops.backlog(repo)`) and the Desk server | read from the default branch, like flows; the page and `/api/…` serialise the same dataclass |

## 4. The task settings: `.factory/tasks.toml`

One file per project in its rulebook folder (`[sdlc] dir`, D-14), made by `factory task init` and changed by PR. It
holds what the flows don't: which flow is the default, the kinds, the plan, the IDs and where tasks live. It names no
stages and no statuses.

```toml
default_flow = "feature-delivery"    # the flow a task runs through unless its kind names another

[ids]
format = "{priority}.{n}"            # or "F-{n}"; a subtask adds a letter (1.60a); the prose pattern is derived
legacy_duplicates = ["0.9", "0.13", "1.42"]

[source]
kind = "files"                       # files (docs/tasks/), commands (the repo's own commands), jira (F-79)
dir = "docs/tasks"

[[kinds]]
id = "task"
[[kinds]]
id = "bug"
flow = "bug-fix"                     # optional: this kind runs through another flow
first_in_bucket = true               # a new bug goes to the top of its bucket (today's --bug)
[[kinds]]
id = "decision"
flow = ""                            # no flow: open → done (decided) or closed by hand

[[buckets]]                          # the plan, in order: swimlanes, the Plan view's rows, BACKLOG.md's blocks
id = "inbox"
role = "inbox"                       # inbox (new, unsorted) | plan (a release, a milestone) | parked
[[buckets]]
id = "v0.2"
role = "plan"
[[buckets]]
id = "icebox"
role = "parked"
```

- **Checked in CI:** `factory task check` refuses a `default_flow` or kind `flow` that isn't a flow on the branch (and,
  with F-78, one whose trigger doesn't take tasks of that kind), and buckets that don't match BACKLOG.md's blocks; and it
  checks every task against the file. `factory sdlc check` refuses removing a flow the task settings name.
- **The four statuses** stay fixed in code (today's), with today's folders (`backlog/`, `active/`, `completed/`,
  `closed/`) and today's `started`, `completed` and `reason` fields. Projects differ in their flows, not in these.
- `[tasks]` leaves `.factory.toml` for this file, and the front-matter key `version` becomes `bucket` (it holds a
  milestone or the icebox as often as a version); both repos move in the same change, no compatibility reader
  (greenfield).

## 5. The task source: one port to wherever tasks live

Every read and write of tasks goes through one port, so the board, the commands, flows and a tracker never reach
past it:

```python
class TaskSource(Protocol):
    can: frozenset[str]                        # "read", "create", "move", "set", "changes"
    def tasks(self) -> list[TaskRecord]: ...   # every task, its status one of the four
    def create(self, draft: TaskDraft) -> str: ...
    def move(self, key: str, status: str, fields: dict[str, str]) -> None: ...
    def set(self, key: str, fields: dict[str, str]) -> None: ...
    def changes(self, since: str) -> tuple[list[TaskChange], str]: ...   # for task events; the cursor is opaque
```

`TaskRecord` is the one shape: key, title, kind, status, bucket, order, priority, size, parent, deps, url, updated,
the source's own status word (kept for Unmapped) and its other fields as strings.

| Source | Reads | Writes | Changes |
|---|---|---|---|
| `files` (F-03, first) | the specs on the default branch (a checkout of `origin/<default>`, as flows are read) | the spec's front matter and folder, on a branch, landing by PR | the default branch's git log since a commit |
| `commands` (the repo's own, e.g. GitHub issues) | a `list` command printing records as JSON lines | `new`, `move`, `set` commands; a missing one means that capability is absent | none until the tracker sends events |
| `jira` and others (F-79) | the tracker's API | the tracker's API | its webhooks or polling |

A capability a source lacks is a refusal with a reason, never a silent no-op, and the board hides the action that
needs it. **The default branch is the record** for files: a spec changed on a branch is not where the task sits until
it merges, and the board marks the open PR instead of guessing.

## 6. The same through the Desk, the CLI and the API

One operation, three ways in. `board.read(project) -> Board` builds the read model; `ops.backlog(repo)` runs it on
the repo's default branch; the Desk renders it, `factory task board` prints it (`--json` the dataclass) and
`GET /api/projects/<name>/backlog` returns it. F-77 makes this the rule for the whole Desk: every page's read and
every action is also a JSON endpoint on the same `ops` function, guarded like the forms (localhost Host check, the
token as `Authorization: Bearer`, an Origin check for a browser), so anything the Desk does a script or agent can do
too, and nothing has two implementations.

## 7. The factory's own backlog on it (F-04 step 1)

The factory's backlog is the first project, because its roadmap is what the principal steers. Its rows move into
specs under `docs/tasks/`, with `.factory/tasks.toml` (`ids.format = "F-{n}"`, kinds `task` and `decision`):

| Today in BACKLOG.md | Becomes |
|---|---|
| an F row and its Status column | a task `F-nn`: not built → open, partial → in progress, built → done; the rest of the Status text goes into the spec's body |
| a D row | a `decision` `D-nn`: decided → done, open → open with its recommendation in the body |
| the "Now" section, milestone M1 and the roadmap's layers | buckets, in their order (`now`, `M1`, `layer-1` … `layer-10`, `inbox`, `parked`) |
| phases | dropped as grouping: the buckets carry the plan |
| prose (direction, the picture, the scenarios, where each task sits) | stays in BACKLOG.md around the generated blocks |

Until the factory has its own flows (F-04's later steps), its tasks are open, in progress by hand, done or dropped,
and its board has no stage columns yet: it gains them the day its default flow lands.

## 8. Acting from the board (F-78)

The board starts read only (F-76). F-78 adds three actions, each one `ops` function behind the Desk, the CLI and the
API.

**A new task.** **+ New task** asks for a title, kind, bucket, priority and size (a body is optional) and creates it
through the task source: `ops.create_task` = `factory task new` = `POST /api/projects/<name>/tasks`. With files it is
a PR holding only the new spec, which lands light: a change only to task specs passes `factory task check` and needs
no code review (the verdict F-62 gives settings-only flow changes, extended to tasks). Until it merges the card shows
in Open marked "being added in PR #n". An idea in plain words that still needs shaping goes to intake (F-10) instead,
which ends in tasks made the same way.

**Start a flow on a task.** The card's **Start** runs the task's default flow; **Start ▸** lists every flow whose
trigger takes this task, read when the page loads, so a new or changed flow shows without code:

```json
"triggers": [{"manual": true, "tasks": {"kinds": ["task", "bug"]}}]
```

It is `ops.run_flow(repo, process, task)`, which exists (the Desk's button gains the task), the CLI's
`factory engine flow run REPO PROCESS --task ID` and `POST /api/projects/<name>/flows/<id>/runs`. A task already in a
flow can't start a second run of it.

**How the card then moves up the stages.** Nothing moves it by hand: the run does. As the engine runs the flow, the
run log records each step, and the card sits in the stage of the step being run (section 2). At a human step (approve
the design) the card shows "waits for you" and the question is in the inbox; the answer resumes the run and the card
moves on. When the flow lands its PR, the PR carries the task's completion and the card goes to Done on merge. If the
run fails, the card goes back to Open marked "stopped at Build" with the run's link; starting it again starts a new
run.

The flow moves the task's status with two factory blocks it places itself, so the move is a visible step of the flow:
**Start the task** (first, `factory task start $TASK`) and **Complete the task** (before the step that opens the PR,
`factory task complete $TASK`). With files they commit on the run's branch and land in its PR; with a tracker they
move the issue at once. `sdlc check` warns when a flow that takes tasks has no Complete step.

**Drag and drop**, for the moves that are actions: Open → the first stage starts the default flow (with the same
confirm as Start); any card → Dropped asks for a reason and closes it. Dragging between stages is refused with why:
stages are where a run is, and only the run moves them.

**Task events:** the source's `changes` become `task.created`, `task.done` and `task.closed`, and intake's
`task.ready`, in the engine's event poll beside GitHub's, so a flow can also start on its own when a task is ready
(`{"event": "task.ready"}`), with no click.

## 9. Later: Jira and other trackers (F-79)

The tracker is the project's record: `[source] kind = "jira"` with its site, project key and the name of the secret
that holds the token (never the token). The task settings map each tracker status to one of the four statuses or to
a stage of the kind's default flow, so a card someone moves in Jira by hand still lands in the right column; `check`
refuses a tracker status mapped twice. The board reads through the source; new tasks, moves and fields go back
through it; the tracker's changes become task events. Designs and capability specs stay in the repo
(`docs/tasks/active/<KEY>-<slug>/design.md`), linked by the tracker's key, because they land with the code. Two
records kept in step by merging are not offered (D-34).

## 10. Future cases and where they land

| Case | How the design takes it |
|---|---|
| A project adds a QA stage | a step with `stage: "QA"` in its flow, by PR; the board grows the column; nothing else changes |
| Bugs go through a shorter flow | `flow = "bug-fix"` on the kind; its lane shows that flow's stages |
| A brand-new flow should be startable on tasks | its trigger says it takes tasks; it appears in Start ▸ on the next load |
| A new kind (incident, spike, epic) | `[[kinds]]`, with its flow or none; the filter lists it |
| Sprints, releases with dates | a bucket with `role = "plan"` and optional `starts`, `ends`; a Timeline view reads them |
| GitHub issues, Linear, Jira | a source behind the same port (F-79); the board and flows don't change |
| A second person (D-26) | an `assignee` field the source carries; a filter, not a new view |
| Changing the default flow | one line in the task settings, by PR; the board's columns follow |

## 11. Build order

| Step | What | Task | Stands on |
|---|---|---|---|
| 1 | The task settings file and `check`; `default_flow` and kinds' flows; buckets and IDs from it; the four statuses in one place; `version` becomes `bucket` in both repos | F-74 | F-03 |
| 2 | The task source port with the files source; every `factory task` command and the renderer go through it | F-75 | 1 |
| 3 | The factory's backlog and roadmap as tasks | F-04 step 1 | 1, 2 |
| 4 | The Desk's JSON API on every `ops` read and action | F-77 | — (parallel with 1 to 3) |
| 5 | The board, read only: the rule of section 2, Board, List and Plan, filters; Desk page, CLI and API; on both repos | F-76 | 2, 4 |
| 6 | Acting from the board: new task (landing light), Start and Start ▸, the Start and Complete blocks, drag, task events | F-78 | 5, F-26 |
| 7 | Jira and other trackers | F-79 | 2, 6 |

Steps 1 to 5 are the visibility the principal asked for first; 6 and 7 act on it.

## Out of scope

Working on one ticket on the Desk (D-32): its design, comments, review and agent sessions stay in GitHub, the editor
and Orca. One board across projects: each project has its own. Moving a card between stages by hand: only a run
moves it.
