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
4. **Every action runs a flow.** Starting work on a task is a flow the project chooses; until it chooses one, the
   factory's `review` flow runs: one human step, Review. Editing a record (create, set a field, drop) is a direct
   command that emits an event, and a flow can follow any event.
5. **Each layer keeps its duty, and the base comes first.** The model holds the rules, the store is the only code
   with SQL, a provider the only code that talks to a tracker, the service the only code that acts, and the faces only
   translate. The port and its contract tests are built before the first adapter (section 3).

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
  order (Review alone, while the project runs the factory's `review` flow); Done; Dropped. Each is headed with its count. Done and Dropped show the last 14 days and "6 of 116"; the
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
- **Freshness:** the header names the tracker and how old the board's copy is (section 6); a stale or unreachable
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

## 3. Layers and duties

The layers are platform.md's (§2), with the store named as its own layer, because only it may touch a database:

```
 faces       Desk page · factory task … · /api/v1/projects/<owner>/<repo>/tasks…   translate: parse, call the service, render its view type
 service     engine/ops/tasks.py                    the only code that acts: checks the model's rules, the caller's scope, previews,
                                                    writes through a port, logs who and before → after, refreshes the reading
 read models sfactory/board.py                      composes the board from the store and the run log; reads, never writes
 model       sfactory/tasks/model.py                Task, the four statuses, the rules (what may move where, what a kind needs); no I/O
 ports       sfactory/tasks/port.py · the store's and the run log's interfaces    what the service and the read models call
 providers   sfactory/tasks/providers/<kind>.py     the only code that talks to a tracker, mapping the model as configured
 store       engine/readings (readings.db) · runs.db · actions.jsonl              the only code with SQL or files of record
```

- **A write:** face → service → the model's rules → the port → a provider → the tracker; then the service refreshes
  the tasks reading and logs the action. Nothing else writes a cached task.
- **A read:** face → service → read model → the store and the run log. A page never waits on a tracker: the feed
  (section 6) keeps the store current.
- **What is in the database:** the last reading of each project's tasks with its source, age and feed cursor; the run
  log; the action log. The record of a task is the tracker, never the database, so the cache is rebuilt by reading
  again and has no migrations to keep (greenfield). The schema belongs to the store module; no business rule lives in
  SQL, and no SQL lives outside the store.
- **Tests by layer:** the model by unit tests; every provider by the port's conformance suite (the in-memory adapter
  always, GitHub against a scratch repository on request); the store on a temporary database; the service with the
  in-memory adapter and a temporary store; the faces by the route table's coverage test (platform.md §2).
- **The base first:** the model, the port and its conformance suite land before any provider, and the first provider
  (GitHub) is the base's first use. A second provider comes when a project needs it (F-80).

**Who owns each fact:**

| Fact | Owner |
|---|---|
| a task and its status, plan, priority, links | the tracker, through the port |
| how the model maps onto that tracker, which flows a project's actions run, its kinds | `.factory/tasks.toml` (in `[sdlc] dir`, D-14) |
| the stages | the project's flows, `.factory/processes/<id>.json` (a step's `stage`, D-29) |
| which flows can take a task | each flow's trigger (`{"manual": true, "tasks": {…}}`, F-79) |
| where a run is | the run log |
| how often a source is read, and whether it pushes | the feed's settings (section 6) |
| a task's design | the repo (`designs` path in the settings), landed in the PR that builds it |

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
  job that moves them today (section 8).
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
default_flow = "feature-delivery"     # what Start runs unless a kind names another; unset = the factory's `review`
designs = "docs/designs/{key}-{slug}.md"

[tracker]
kind = "github"                       # an adapter's name: github; later jira, linear, commands …
repo = ""                             # default: this repo's origin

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
flow = "review"                       # the factory's one-step flow: the principal decides
```

`factory task check` (in CI through the factory's action) refuses a flow the settings name that isn't on the branch
(and, with F-79, one whose trigger doesn't take that kind) and asks the adapter to check the mapping.
`factory task setup` makes what the mapping needs in the tracker (the labels, for instance) and changes nothing
else. `[tasks]` leaves `.factory.toml`; a reference in prose is the adapter's pattern (`#\d+` on GitHub).

## 6. How the factory hears of changes: feeds

The tasks reading is kept current by a **feed**, the general mechanism every outside source uses
([platform.md](platform.md) §5, "Feeds"): **push** (the tracker's webhook, when the control plane has a public URL),
**pull** (`changes(since)` on an interval) and **reconcile** (a full read on a slower one), every change applied once.
How often, and whether push is on, are the control plane's settings, with the provider's defaults (GitHub Issues:
pull every 60 s with conditional requests, reconcile hourly); a project's repo never holds them. The board's header
shows the feed's mode and age.

## 7. Many people, many agents, many PRs

| Risk | What the design does |
|---|---|
| Two writers change one task | each change is one field update through the tracker's API, and the tracker keeps the history; no file, no merge |
| A stale board | the tasks reading is fed by push where the control plane can take it and by pull always (section 6); the factory's own writes refresh it at once; the header shows its age through `ui.reading` |
| Two agents start the same task | a run's workflow ID is derived from the project and the task key, so the engine refuses a second run while one is in flight |
| Done forgotten, or done twice | the flow's PR names its task with the adapter's closing reference; GitHub closes it on merge; for a tracker that can't, the engine closes it on `pr.merged`. Closing twice is a no-op |
| Two PRs edit one design | a real conflict, because two changes designed the same thing; one run per task keeps it rare |
| An agent writes the tracker by hand | the mirror reads whatever is there; what the mapping can't place shows under Unmapped |
| The tracker is down | the board shows the last good reading with its age and why the read failed; writes fail with the tracker's error, and a flow step that needs one fails visibly |
| Many repos on one machine | one engine polls each project's tracker (D-16); one query a project a poll |

## 8. Leaving the old task files: the move job (F-77)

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

## 9. Every action is a flow; acting from the board (F-79)

**Actions and commands.** An **action** is work done on something: start a task, and later review a design, release
a version. Every action runs a flow. A **command** edits a record: create a task, set a field, move it to a bucket,
drop it with a reason. A command is one service call that emits an event (`task.created`, `task.moved`, …), and a
flow can follow any event, so even a command can have a flow behind it without a special case (a flow on
`task.created` that shapes or triages new tasks).

**Every action has a flow from day one.** The catalog names each action and what it acts on (`task.start` first).
A project binds it in its settings (`default_flow`, a kind's `flow`). Unbound, it runs the factory's `review` flow:
**Start the task**, then one human step, **Review**, in a stage of that name, whose answer is done, back to open, or
dropped. So a project with no flows of its own already has a working Start and a board with one stage (Open, Review,
Done, Dropped), and making its real flow is a change to one line, by PR.

Each action and command is one `ops` function behind the Desk, the CLI and the API, with preview, act and an
idempotency key (platform.md §3).

- **+ New task** (a command): title, kind, bucket, priority, size and an optional body; created in the tracker at
  once. An idea in plain words that still needs shaping goes to intake (F-10), which ends in tasks made the same way.
- **Start** (the action) runs the flow the task's kind is bound to; **Start ▸** lists that flow first, then every
  flow whose trigger takes this task, read when the page loads, so a new or changed flow shows without code:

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
- **Drag and drop**, for Start and Drop only: Open → the first stage is Start (with its confirm); any card →
  Dropped is Drop. Dragging between stages is refused with why: only the run moves
  them.
- **Drop** (a command) asks for a reason; it is refused while a run is in flight, which is stopped first.
- **Task events:** the tasks reading turns changes into `task.created`, `task.moved`, `task.done`, `task.dropped` and
  intake's `task.ready`, beside GitHub's events, so a flow can also start when a task is ready, with no click.

## 10. Future cases and where they land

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

## 11. Build order

| Step | What | Task | Stands on |
|---|---|---|---|
| 1 | The base: the task model and its rules, the tracker port, the in-memory adapter and the conformance suite; `.factory/tasks.toml` and `check`; the `task.start` action with the factory's `review` flow as its default; `factory task` over the port | F-75 | — |
| 2 | The first provider: GitHub Issues, `setup`, the live conformance run | F-76 | 1 |
| 3 | The move job; FamilyOffice moved; the factory's backlog moved (F-04 step 1); the files store deleted | F-77 | 2 |
| 4 | Feeds: pull, push and reconcile for any reading, their settings and Desk view; GitHub's tasks first, then its PR and CI events moved onto them | F-81 | F-74 (readings, API), 2 |
| 5 | The board, read only: the tasks reading, Board, List, Plan, filters; its routes (Desk page, CLI, API); both projects | F-78 | 3, 4 |
| 6 | Every action a flow, acting from the board: new task, Start and Start ▸, closing references, one run per task, drop, drag, task events | F-79 | 5, F-26 |
| 7 | More trackers: Jira, the `commands` adapter | F-80 | 1, 3 |

Each step builds the generic base before its first use: the port and its suite before GitHub (1, 2), the feed before
the tasks feed on it (4). Steps 1 to 3 need nothing from F-74 and can run beside it; 4 and 5 wait for its readings
and API. Steps 1 to 5 are the visibility the principal asked for first; 6 and 7 act on it and widen it.

## Out of scope

Working on one ticket on the Desk (D-38): its discussion, review and agent sessions stay in the tracker, GitHub, the
editor and Orca. One board across projects: each project has its own. Moving a card between stages by hand: only a run
moves it. Keeping old task IDs: new references only (D-41).
