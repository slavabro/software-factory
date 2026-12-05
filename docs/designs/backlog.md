# Design: tasks in a tracker, each project's backlog a board its flows move (F-75 to F-80)

Every project keeps its tasks in a **tracker**: GitHub Issues by default, any other through an adapter chosen in a
setting. The principal opens a project on the Desk and sees its whole backlog as a kanban board: every task where it
sits, what blocks it, and what works on it now. The board has no stages of its own: before work a task is **Open**;
while a flow works on it, it sits in the **stage of that flow** its run has reached (FamilyOffice's Feature
delivery: Design, Build, Land); after, it is **Done** or **Dropped**. The same board, and every change to a task,
works the same from the Desk, the CLI, an agent and a JSON API.

Three rules carry the design:

1. **Tracking state lives in the tracker, content lives in the repo.** Status, plan, priority, links: many people and
   agents change them at once, so they are single field updates through an API, never a commit or a PR. A design
   lands with the code it designs, in the PR that builds it.
2. **The factory talks to trackers through one port.** The factory has one task model; an adapter maps it onto a
   tracker as the project configures. A new tracker is a new adapter that passes the port's conformance suite;
   nothing else in the factory changes.
3. **The flows own the stages.** The board's middle columns are the stages of the project's default flow, and a card
   sits where its run is. Change the flow and the board follows; nothing is configured twice.

It stands on [platform.md](platform.md) (D-37): the tracker is a provider, the board's copy of it a watched reading,
and every read and action a route with its API, CLI and Desk faces. D-38 says what the board is for (the big picture;
working on one ticket stays in the developer's tools), D-39 where its columns come from, D-40 where tasks live, D-41
what happens to the old task files and IDs.

## The picture

Each house keeps its job list on the general contractor's job board, a shared board everyone writes on at once
(the tracker), not in the house's binder of drawings (the repo). The drawings for a job go into the binder with the
work. The office shows the board for each house: jobs not started on the left, finished on the right, and in between
the house's own way of building, copied from its rulebook; a card moves along those columns by itself as the crew
works. If the contractor changes board makers tomorrow, the office swaps the connector, not the office.

## 1. What the principal sees

**On the Desk:** Projects → FamilyOffice → Backlog (sample numbers). A kanban board first, with filters and two
other views of the same tasks.

```
FamilyOffice backlog · 130 open · 4 in a flow · 7 in progress by hand · 3 blocked       GitHub Issues · as of 20 s ago
[ Board ] [ List ] [ Plan ]    Search…   Kind ▾  Bucket ▾  Priority ▾  Size ▾  ☐ blocked  ☐ in a flow  ☐ has PR
Swimlanes: Bucket ▾                                              [ + New task ]        Done, Dropped: last 14 days
───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 OPEN · 130        IN PROGRESS,    ── Feature delivery ──────────────────────────   DONE · 6 of 116   DROPPED · 1
                   NO FLOW · 7     DESIGN · 1     BUILD · 2          LAND · 1
 ▾ v0.2 · 12       ▾ v0.2          ▾ v0.2         ▾ v0.2             ▾ v0.2         ▾ v0.2
 ┌──────────────┐  ┌────────────┐  ┌──────────┐   ┌──────────────┐   ┌──────────┐   ┌───────────────┐
 │#214 Basis  M │  │#188 Import │  │#220 Rules│   │#205 Tax lots │   │#199 Fees │   │#176 FX feed   │
 │⊘ blocked:    │  │ by hand    │  │◆ waits   │   │▶ Build ·     │   │PR #231   │   │✓ done         │
 │  #205 Build  │  └────────────┘  │  for you │   │  implement   │   │          │   └───────────────┘
 │[Start ▸]     │                  └──────────┘   │PR #229 open  │   └──────────┘
 └──────────────┘                                 └──────────────┘
 ▸ v0.3 · 18 …
```

**The board (kanban), the default view:**

- **Columns:** Open; In progress, no flow (only when a task is in progress by hand); the default flow's stages in
  order; Done; Dropped. Each is headed with its count. Done and Dropped show the last 14 days and "6 of 116"; the
  window is a filter.
- **Swimlanes** group cards across all columns: by bucket (the default, in plan order), kind, priority, or none.
  When a project's kinds run through different flows, the lanes are the flows, each with its own stage columns. A
  lane folds to its header and counts.
- **A card:** key, title, kind, size, priority, and what is true of it now: **blocked** (⊘, naming the dependency and
  where it sits); **in a flow** (▶, the step it is on); **waits for you** (◆, a human step, answered in the inbox,
  D-19); **stopped** (■, the stage its last run stopped at and why, with the run's link); **in a PR** (the open PR
  that names it). Every mark is a word and a shape, never colour alone (CLAUDE.md rule 6). Clicking a card opens it
  in the tracker; its design, when it has one, is linked from there. No zoom into a ticket on the Desk (D-38).
- **Unmapped:** a task the mapping can't place (a tracker status or label nobody mapped) gets its own column with a
  count and what to fix; it is never dropped.
- **Freshness:** the header names the tracker and how old the board's copy is (section 5); a stale or unreachable
  tracker says so in words.

**Filters**, on every view: free text (key and title), kind, bucket, priority, size, column, blocked, in a flow, has
a PR, the done window. The view, filters, swimlanes and folded lanes live in the URL, so a filtered board is a link;
the same names are the CLI's flags and the API's query parameters. `/` jumps to search; `b` `l` `p` switch views.

**The other views** of the same tasks and filters:

| View | Shows | For |
|---|---|---|
| **List** | one row per task: key, title, column, bucket, kind, priority, size, blocked by, run, PR, updated; sortable by any column | finding and comparing; a long backlog at a glance |
| **Plan** | the roadmap: buckets in plan order (rows) by columns, with counts and done against the rest; a cell opens the board filtered to it | how far each release or milestone is, and what is left in it |

A new view (a timeline once buckets carry dates, a dependency graph) reads the same model: no new data. On a phone
the board shows one column at a time with the columns as tabs; List and Plan keep the columns that fit.

**From a chat, a terminal or an agent**, the same:

```sh
factory task board --view list --kind bug --blocked     # the same views and filters, by the same names
factory task new --title "…" --kind feature --bucket v0.3 --body-file ask.md
factory task show 214 | move 214 dropped --reason "…" | set 214 priority=P1 bucket=v0.2
```

**Through the API:** `GET /api/v1/projects/slavabro/FamilyOffice/backlog?bucket=v0.2&blocked=1` returns what
`factory task board --json` prints; every action is a `POST` beside it, with preview and an idempotency key (F-74,
platform.md §3).

## 2. The task model and where a card sits

The factory has one task model, the same for every tracker:

| Field | Meaning |
|---|---|
| `key` | the tracker's own key (`214` on GitHub, `FO-214` on Jira); the only ID, shown and referenced as the tracker shows it |
| `title`, `body` | the ask: the problem, the outcome, how we know it's done; short (the design is in the repo) |
| `status` | one of four, fixed in code: `open`, `in_progress`, `done`, `dropped` |
| `kind` | one of the project's kinds (feature, bug, decision, …), each with its flow |
| `bucket` | the plan group it belongs to (a release, a milestone, the icebox), or none (the inbox) |
| `rank`, `priority`, `size` | order inside its bucket (where the tracker keeps one), P0 to P3, S M L XL |
| `parent`, `blocked_by` | the task it is part of; the tasks that must be done first |
| `design` | the repo path of its design, once one exists |
| `url`, `created`, `updated`, `closed` | from the tracker |

**Where a card sits, one rule, in order:**

1. **A run of a flow on this task is in flight** → the stage of the step the run is on (the flow file says which
   stage each step is in; the run log says which step the run is on). At a human step it also waits for you.
2. **Otherwise its status:** `open` → Open (marked stopped, with the stage, when its latest run ended badly);
   `in_progress` → In progress, no flow; `done` → Done; `dropped` → Dropped.

A card moves across the stages by itself as the run works; the tracker changes only at the start and the end.

## 3. The pieces, each with one owner

| Piece | Owner | What it does |
|---|---|---|
| The task model and the tracker port | `sfactory/tasks/` (model, no I/O) and `sfactory/tasks/port.py` | the record, the operations, the capabilities, the conformance suite every adapter passes |
| An adapter | `sfactory/tasks/providers/<kind>.py` (`github` first) | maps the model onto one tracker, as the project's mapping says |
| The project's settings | `.factory/tasks.toml` (in `[sdlc] dir`, D-14) | which tracker and how fields map, the kinds and their flows, buckets parked, where designs go |
| The stages | the project's flows, `.factory/processes/<id>.json` (a step's `stage`, D-29) | the board's middle columns |
| Which flows take tasks | each flow's trigger (`{"manual": true, "tasks": {…}}`, F-79) | the card's **Start ▸** menu |
| Where a run is | the run log (`runs.db`) | the stage a card sits in now |
| The tasks reading | a watched reader, `tracker.tasks:<project>`, in the readings store (platform.md §5) | a read-only copy kept current from the tracker's `changes`, with its source and age; feeds the board and task events |
| The board | `sfactory/board.py`, one read model | the Desk page, `factory task board` and the API all show it |
| The front door | `ops.*` and its routes: `factory task …`, `/api/v1/projects/<owner>/<repo>/tasks…`, the Desk | every read and change of a task by a person, an agent, a flow or the Desk; nothing calls a tracker directly |
| The designs | the repo (`designs` path in the settings) | written by a flow's design step, landed in its PR |

## 4. The tracker port and its adapters

```python
class Tracker(Protocol):
    can: frozenset[str]           # "create", "move", "set", "rank", "parent", "blocked_by", "changes", "closes_on_merge"
    def check(self, mapping: Mapping) -> list[str]: ...           # the adapter validates the project's mapping
    def setup(self, settings: TaskSettings) -> list[str]: ...     # make what the mapping needs (labels, milestones); idempotent
    def tasks(self, query: Query) -> list[Task]: ...
    def get(self, key: str) -> Task: ...
    def create(self, draft: TaskDraft) -> Task: ...
    def update(self, key: str, change: Change) -> Task: ...       # status, fields, links: one atomic change
    def changes(self, since: str) -> tuple[list[TaskChange], str]: ...   # what changed since an opaque cursor
    def reference(self, key: str, closing: bool) -> str: ...      # how a commit or PR names it ("Closes #214")
```

- **Capabilities, not assumptions.** An adapter declares what its tracker can do. What it can't is refused with a
  reason, never a silent no-op, and the board hides the action that needs it (no rank: cards order by priority,
  then age).
- **The mapping is data.** Each field of the model is stored where the project's settings say, in a vocabulary the
  adapter defines and validates in `check`. GitHub's: `native`, `label:<prefix>`, `milestone`, `project:<number>.<field>`.
- **Conformance.** One suite in `tests/` runs every adapter's contract: an in-memory fake always, and GitHub against
  a scratch repository when asked (`FACTORY_TRACKER_LIVE=1`). An adapter that passes it plugs in.
- **Adding a tracker tomorrow:** write `sfactory/tasks/providers/<kind>.py`, pass the suite, document its mapping
  vocabulary. A project switches with `[tracker] kind` and its `[tracker.map]`, then moves its tasks with the same
  job that moves them today (section 7).
- **Standard library only** (CLAUDE.md rule 2): adapters speak HTTP or `gh`; tokens come from the tracker's own login
  (`gh auth`) or a secret by name, never from the repo.

**GitHub Issues, the default adapter**, on both projects (checked: sub-issues, blocked-by, closed as completed or not
planned, milestones; issue types need an organization, so a personal account's kinds are labels):

| Model | GitHub |
|---|---|
| key, title, body, url | the issue's number, title, body, URL |
| `open` / `done` / `dropped` | open / closed as completed / closed as not planned |
| `in_progress` | an open issue with the label `status:in-progress` (or a Project's status field, by mapping) |
| kind, priority, size | labels `kind:feature`, `priority:P1`, `size:M` (or the issue type, on an organization) |
| bucket | the milestone; none = the inbox |
| rank | a Project's order, when the mapping names one; else none |
| parent, blocked_by | sub-issues; blocked-by links |
| design | a link in the body's last line, written by the factory |
| changes | issues updated since the cursor (one query a poll) |
| closes on merge | yes: "Closes #214" in the PR body |

## 5. The project's settings: `.factory/tasks.toml`

```toml
default_flow = "feature-delivery"     # the flow a task runs through unless its kind names another
designs = "docs/designs/{key}-{slug}.md"

[tracker]
kind = "github"                       # an adapter's name: github; later jira, linear, commands …
repo = ""                             # default: this repo's origin
poll_seconds = 60

[tracker.map]                         # where each field lives in this tracker; the adapter checks it
in_progress = "label:status:in-progress"
kind = "label:kind:"
priority = "label:priority:"
size = "label:size:"
bucket = "milestone"
# rank = "project:7.position"

[buckets]
parked = ["icebox"]                   # buckets that are not the plan; the rest are ordered by due date, then name
order = []                            # or name the order outright

[[kinds]]
id = "feature"
[[kinds]]
id = "bug"
flow = "bug-fix"                      # optional: this kind runs through another flow
[[kinds]]
id = "decision"
flow = ""                             # no flow: open → done (decided) or dropped, by hand
```

`factory task check` (in CI through the factory's action) refuses a flow the settings name that isn't on the branch
(and, with F-79, one whose trigger doesn't take that kind) and asks the adapter to check the mapping.
`factory task setup` makes what the mapping needs in the tracker (the labels, for instance) and changes nothing
else. `[tasks]` leaves `.factory.toml`; a reference in prose is the adapter's pattern (`#\d+` on GitHub).

## 6. Many people, many agents, many PRs

| Risk | What the design does |
|---|---|
| Two writers change one task | each change is one field update through the tracker's API, and the tracker keeps the history; no file, no merge |
| A stale board | the tasks reading is watched: the watcher reads `changes(since)` every `poll_seconds`, the factory's own writes refresh it at once, and the header shows its age through `ui.reading` |
| Two agents start the same task | a run's workflow ID is derived from the project and the task key, so the engine refuses a second run while one is in flight |
| Done forgotten, or done twice | the flow's PR names its task with the adapter's closing reference; GitHub closes it on merge; for a tracker that can't, the engine closes it on `pr.merged`. Closing twice is a no-op |
| Two PRs edit one design | a real conflict, because two changes designed the same thing; one run per task keeps it rare |
| An agent writes the tracker by hand | the mirror reads whatever is there; what the mapping can't place shows under Unmapped |
| The tracker is down | the board shows the last good reading with its age and why the read failed; writes fail with the tracker's error, and a flow step that needs one fails visibly |
| Many repos on one machine | one engine polls each project's tracker (D-16); one query a project a poll |

## 7. Leaving the old task files: the move job (F-77)

One job, written as a factory flow template ("Move tasks to the tracker") over `factory task migrate --from A --to B`,
so it is visible, resumable and reviewed like any change. `files` is a read-only adapter that exists only for it,
and the same job moves a project between any two trackers later.

1. **Import open work.** Every open and in-progress task becomes a task in the tracker: title, its spec as the body,
   kind, priority, size, bucket (milestones made from the old versions), then parents and blocked-by once all exist.
   Each carries a hidden marker with its old ID, so a second run skips what is there; the old ID is not shown and not
   kept anywhere else.
2. **Keep the designs that are still live.** Designs in `active/` move to the `designs` path under their new key and
   are linked from the task.
3. **Leave finished work to git history.** Done and closed specs are not imported; they are deleted, and git keeps
   them.
4. **Clean up old references.** A script lists every old ID in the repo's living files (docs, skills, code comments,
   templates). An agent step rewrites each that points at open work to its new key and removes those that only record
   history; the PR shows every change for review.
5. **Retire the old system.** `docs/tasks/`, the generated tables in BACKLOG.md and COMPLETED.md, the task CI jobs
   (`task-specs.yml`, `task-tables.yml`), `scripts/tasks.py`, `[tasks]` in `.factory.toml`; skills that called the old
   commands call `factory task` by key.
6. **Triage what was already there.** Issues that existed before the move are listed for the principal: keep (and
   map) or close.
7. **One PR** carries 2 to 5, after 1 and 6 ran in the tracker; the run's report lists every task made, every
   reference changed and every file removed.

When both repos have moved, the factory deletes the `files` store's code (F-03) and the `task check` block. The
factory's own backlog moves by the same job (F-04 step 1), with one more reader for this file's rows: F rows become
features, D rows decisions, the "Now" section, milestone M1 and the roadmap's layers become milestones, and
BACKLOG.md keeps only its prose, pointing at the board.

## 8. Acting from the board (F-79)

Each action is one `ops` function behind the Desk, the CLI and the API.

- **+ New task:** title, kind, bucket, priority, size and an optional body; created in the tracker at once. An idea in
  plain words that still needs shaping goes to intake (F-10), which ends in tasks made the same way.
- **Start** runs the task's default flow; **Start ▸** lists every flow whose trigger takes this task, read when the
  page loads, so a new or changed flow shows without code:

  ```json
  "triggers": [{"manual": true, "tasks": {"kinds": ["feature", "bug"]}}]
  ```

  It is `ops.run_flow(project, process, task)` (it exists; the Desk's button gains the task), as the route
  `POST /api/v1/projects/<owner>/<repo>/flows/<id>/runs` with its CLI command
  `factory engine flow run PROJECT PROCESS --task KEY`.
- **The card moves up the stages by itself.** The factory block **Start the task**, first in the flow, sets it
  in progress; as the run goes, the card sits in its stage; at a human step it waits for you and the question is in
  the inbox; the flow's PR names the task with its closing reference, and the merge makes it Done. A failed run puts
  the card back in Open marked "stopped at Build", with the run's link. `sdlc check` warns when a flow that takes
  tasks has no Start step or opens a PR without its task's reference.
- **Drag and drop**, only for moves that are actions: Open → the first stage starts the default flow (with Start's
  confirm); any card → Dropped asks for a reason. Dragging between stages is refused with why: only the run moves
  them.
- **Task events:** the tasks reading turns changes into `task.created`, `task.moved`, `task.done`, `task.dropped` and
  intake's `task.ready`, beside GitHub's events, so a flow can also start when a task is ready, with no click.

## 9. Future cases and where they land

| Case | How the design takes it |
|---|---|
| Jira, Linear, Azure Boards | an adapter that passes the suite; the project sets `[tracker] kind` and its map, and runs the move job |
| A tracker with no adapter yet | the `commands` adapter: each operation a command of the project's that prints JSON (F-80) |
| A project adds a QA stage | a step with `stage: "QA"` in its flow; the board grows the column |
| Bugs go through a shorter flow | `flow = "bug-fix"` on the kind; its lane shows that flow's stages |
| A brand-new flow should take tasks | its trigger says so; it appears in Start ▸ on the next load |
| A new kind (incident, spike, epic) | `[[kinds]]` and its label; the filter lists it |
| Sprints, releases with dates | buckets are the tracker's milestones or sprints, with their dates; a Timeline view reads them |
| A second person (D-26) | the tracker's assignee, mapped; a filter, not a new view |
| Instant updates | the tracker's webhooks into the API, beside polling; the reading and events don't change |

## 10. Build order

| Step | What | Task | Stands on |
|---|---|---|---|
| 1 | The task model, the tracker port, the in-memory adapter and conformance suite; `.factory/tasks.toml` and `check`; `factory task` over the port | F-75 | — |
| 2 | The GitHub Issues provider, `setup`, the live conformance run | F-76 | 1 |
| 3 | The move job; FamilyOffice moved; the factory's backlog moved (F-04 step 1); the files store deleted | F-77 | 2 |
| 4 | The board, read only: the tasks reading, Board, List, Plan, filters; its routes (Desk page, CLI, API); both projects | F-78 | 3, F-74 (readings, API) |
| 5 | Acting from the board: new task, Start and Start ▸, the Start block and closing references, one run per task, drag, task events | F-79 | 4, F-26 |
| 6 | More trackers: Jira, the `commands` adapter | F-80 | 1, 3 |

Steps 1 to 3 need nothing from F-74 and can run beside it; step 4 waits for its readings and API. Steps 1 to 4 are the
visibility the principal asked for first; 5 and 6 act on it and widen it.

## Out of scope

Working on one ticket on the Desk (D-38): its discussion, review and agent sessions stay in the tracker, GitHub, the
editor and Orca. One board across projects: each project has its own. Moving a card between stages by hand: only a run
moves it. Keeping old task IDs: new references only (D-41).
