# Design: tasks in a tracker, each project's backlog a board its flows move (F-75 to F-81)

Every project keeps its tasks in a **tracker**: GitHub Issues by default, any other through an adapter chosen in a
setting. The principal opens a project on the Desk and sees its whole backlog as a kanban board: every task where it
sits, what blocks it, and what works on it now. A card opens a read-only detail drawer, and from a card the principal
runs any flow the project offers for that task. Every change (a new task, a start, a move) is a **flow run in
Temporal**, and the board's middle columns are the stages of those flows.

## 0. The ground rules

The factory is built on flows running in Temporal. This design is the first part built entirely on these rules, and
they hold for every part that comes after it (CLAUDE.md rule 9).

1. **Every change is a flow run.** A face (the Desk, the CLI, the API, an agent) never changes state itself: it asks
   the service, which checks and previews the change, then starts the flow bound to that action in Temporal. The
   flow's steps do the work through providers. Reads come from projections that flows keep current.
2. **The business logic is in the flows, not in code.** What happens when a task is created, started or dropped is a
   flow a department writes: agents, scripts, human decisions, and the formats each step leaves (templates). The
   factory's code supplies the parts (step kinds, blocks, providers, the service, the faces) and never decides the
   process.
3. **Every action has a flow from day one.** The catalog names each action and the factory's default flow for it.
   Work on something (start a task) defaults to one human step, **Review**; a plain record change (create a task, set
   a field) defaults to one step that applies it. A project replaces either by binding its own flow, per kind of task
   and so per department.
4. **The base first.** A capability starts as its generic base: the interface and its contract tests, then one first
   implementation (the tracker port, then GitHub); each layer keeps its duty (section 3; CLAUDE.md rule 1).
5. **Tracking state lives in the tracker, content in the repo.** Status, plan, priority and links change often, from
   many people and agents, so they are single updates through an API, never a commit. A design lands with its code.

## The picture

The company's work happens in its departments, each with its own way of doing a job: a written procedure with the
staff, machines and sign-offs it needs. Nothing gets done because someone scribbled on a board; a job moves because a
department ran its procedure on it, and the procedure is what moves the card. The office's board (the Desk) is
painted from the general contractor's shared job board (the tracker) and from where each procedure has got to. A new
department or a changed procedure repaints the board; the board itself never decides anything.

## 1. What the principal sees

**On the Desk:** Projects → solo → Backlog (sample numbers).

```
solo backlog · 61 open · 2 in a flow · 5 in progress by hand · 4 blocked     GitHub Issues · read 20 s ago
[ Board ] [ List ] [ Plan ]    Search…   Kind ▾  Department ▾  Bucket ▾  Priority ▾  ☐ blocked  ☐ in a flow  ☐ has PR
Swimlanes: Bucket ▾                                              [ + New task ]        Done, Dropped: open work's
───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 OPEN · 61         IN PROGRESS,    ── Review ──────   DONE · 3 of 38    DROPPED · 0
                   NO FLOW · 5     REVIEW · 2
 ▾ Now · 7         ▾ Now           ▾ Now              ▾ Now
 ┌──────────────┐  ┌────────────┐  ┌──────────────┐   ┌───────────────┐
 │#12 Feeds     │  │#9 Readings │  │#10 GitHub    │   │#3 The slice   │
 │feature · Eng │  │ by hand    │  │◆ waits for   │   │✓ done         │
 │⊘ blocked: #9 │  └────────────┘  │  you         │   └───────────────┘
 │[Run ▸]       │                  └──────────────┘
 └──────────────┘
 ▸ M1 · 14 …
```

**The board (kanban), the default view:**

- **Columns:** Open; Approved · To do (always shown: drag a card there to approve it, back to Open to un-approve); In
  progress (only when it holds a task no stage can place; a task whose run stopped stays in that run's stage, marked); one column per stage name of
  the flows the project's kinds start (the main flow's order; a flow with a new stage adds it after its neighbour, and
  a flow run by hand adds its own while it runs); Done; Dropped. Each column is headed with its count. Done and Dropped show the open work's by default (closed in a bucket still open, or with no bucket since the oldest open task began: by state, no count of days) and "3 of 38"; the window is a filter (the last N days, or ever).
- **Swimlanes** group cards across all columns: by bucket (the default, in plan order), department, kind, priority,
  or none.
  A lane folds to its header and counts.
- **A card:** key, title, kind and department, size, priority, and what is true of it now: **blocked** (⊘, naming the
  dependency and where it sits); **in a flow** (▶, the step it is on); **waits for you** (◆, a human step, answered in
  the inbox, D-19); **stopped** (■, the stage its last run stopped at, with the run's link); **in a PR** (the open PR
  that names it). Every mark is a word and a shape, never colour alone (CLAUDE.md rule 6).
- **Run ▸** on a card lists the flows this task can run (section 9), its kind's own first.
- **Unmapped:** a task the mapping can't place (a tracker state or label nobody mapped) gets its own column with a
  count and what to fix; it is never dropped.
- **Freshness:** the header names the tracker and how old the board's copy is, through `ui.reading` (section 6).

**A card opens its detail drawer** (D-38: read-only, no editing workspace). It is generic: it shows every field the
tracker returned, in the model's order first and then the tracker's own fields as they came, each value rendered by
its type (text, a link, a date, a list, a person), with nothing assumed about which fields exist. Then the task's
body (rendered as the tracker renders it), its links (the tracker, its design in the repo, its PRs, its parent and
what blocks it), its runs (each flow run on it: flow, stage reached, result, a link to the run) and **Run ▸**. The
drawer has an expanded mode that fills the page, and its URL is a link (`…/backlog?task=12`).

**Filters**, on every view: free text (key and title), kind, department, bucket, priority, size, column, blocked, in
a flow, has a PR, the done window. The view, filters, swimlanes, folded lanes and the open drawer live in the URL, so
a filtered board is a link; the same names are the CLI's flags and the API's query parameters. `/` jumps to search;
`b` `l` `p` switch views; `Esc` closes the drawer.

**The other views** of the same tasks and filters:

| View | Shows | For |
|---|---|---|
| **List** | one row per task: key, title, column, bucket, kind, department, priority, size, blocked by, run, PR, updated; sortable by any column | finding and comparing; a long backlog at a glance |
| **Plan** | the roadmap: buckets in plan order (rows) by columns, with counts and done against the rest; a cell opens the board filtered to it | how far each milestone is, and what is left in it |

A new view (a timeline once buckets carry dates, a dependency graph) reads the same model: no new data. On a phone
the board shows one column at a time with the columns as tabs; List and Plan keep the columns that fit.

**The project's tracker is configured on the Desk:** Backlog → project → Tasks settings puts each setting beside
what the tasks hold now. It shows whether the settings hold and how current the feed is, with Read now. The source
is one choice per adapter, with its options. Each field shows where it is read from and what the tasks hold (how many
have it, the commonest values): a field no task has is read from the wrong place. The kinds are one row each, with
their department from the org, how many tasks each has and the flow Start runs. Kinds found in the tasks but not
named are offered. The milestones are one row each, from the tracker: their place in the plan, after it or parked,
with due dates and open tasks. A change is reviewed as before → after, thing by thing, and opened as one PR to
`.factory/tasks.toml`, like every setting of a project (D-14), by the `settings.change` action's flow (kind `tasks`:
sfactory/settingskinds.py), never by the page itself. The Desk, the CLI and the API send the same fields
(`tracker_kind`, `tracker.<option>`, `map.<field>`, `kind.<n>.id|name|department|remove`,
`bucket.<n>.name|place|pos`, `designs`). A field left out keeps its value, and a mapping equal to the source's
default isn't written.

**From a chat, a terminal or an agent**, the same:

```sh
factory task board --view list --kind feature --blocked
factory task show 12
factory task new --title "…" --kind feature --bucket M1 --body-file ask.md   # runs the task.create flow
factory task run 12 --flow review                                           # runs a flow on the task
factory task approve 12                                                     # to Approved · To do; unapprove: back
```

**Through the API:** `GET /api/v1/projects/slavabro/solo/backlog?bucket=M1&blocked=1` returns what
`factory task board --json` prints (`…/tasks/<key>` one task); `POST …/act` with `act`, `task`, `flow` and
`in.<input>` fields runs one, and `…/act/preview` returns its plan, the confirm page's content; `…/tasks/sync` pokes the
feed and `…/settings/tasks` reads or changes the settings. They are entries in the one table (`engine/api.py`,
platform.md §3) over `engine/actions.py` (every target's actions) and `engine/backlog.py` (the board, the settings,
the feed): the Desk's forms and `factory engine task` (`factory engine do act …`)
go through the same entries, and the table's coverage test names any service change without one.

## 2. The task model and where a card sits

The factory has one task model, the same for every tracker:

| Field | Meaning |
|---|---|
| `key` | the tracker's own key (`12` on GitHub, `FO-12` on Jira); the only ID, shown as the tracker shows it |
| `title`, `body` | the ask: the problem, the outcome, how we know it's done; short (the design is in the repo) |
| `status` | one of five, fixed in code: `open`, `approved` (wanted, waiting to be taken), `in_progress`, `done`, `dropped` |
| `kind` | one of the project's kinds (feature, bug, decision, …); a kind belongs to a department and starts in a flow |
| `bucket` | the plan group (a milestone, a release, the icebox), or none (the inbox) |
| `rank`, `priority`, `size` | order inside its bucket (where the tracker keeps one), P0 to P3, S M L XL |
| `parent`, `blocked_by` | the task it is part of; the tasks that must be done first |
| `design` | the repo path of its design, once one exists |
| `url`, `created`, `updated`, `closed` | from the tracker |
| `comments` | what people added to the ask, oldest first: author, time and text; every adapter reads them all |
| `extra` | every other field the tracker returned, by its own name and type: shown by the drawer, never interpreted |

**Where a card sits, one rule, in order:**

1. **A flow run on this task is in flight** → the stage of the step it is on (the flow says which stage each step
   is in; the run log says which step the run is on). At a human step it also waits for you.
2. **Otherwise its status:** `open` → Open; `approved` → Approved · To do (either marked stopped, with the stage, when
   its latest run ended badly); `in_progress` → the stage its last flow run reached, else In progress; `done` → Done; `dropped` → Dropped.

## 3. Layers and duties

```
 faces       Desk · factory task … · /api/v1/…/tasks          translate: parse, call the service, render its view type
 service     engine/ops (tasks)                               checks the model's rules and the caller's scope, previews,
                                                              starts the action's flow, returns the run; never writes a task
 flows       Temporal: FlowWorkflow, FeedWorkflow             the only writers: a flow's steps change tasks through a
                                                              provider; a feed keeps the projection current
 read models sfactory/board.py                                compose the board and the drawer from the projection and the
                                                              run log; read only
 model       sfactory/tasks/model.py                          Task, the five statuses, the rules; no I/O
 ports       sfactory/tasks/port.py                           the tracker port; the projection's and run log's interfaces
 providers   sfactory/tasks/providers/<kind>.py               the only code that talks to a tracker
 store       sfactory/tasks/store.py (tasks.db) · runs.v<n>.db the only code with SQL
```

- **A change:** face → service (the rules, a preview) → Temporal starts the action's flow → its steps call the port →
  a provider → the tracker; the feed sees the change and updates the projection, and the step's own write refreshes
  it at once. Every change is a run in the run log, with who asked.
- **A read:** face → service → read model → the store and the run log. A page never waits on a tracker.
- **What the database holds:** the projection of each project's tasks (the last state read, with the feed's cursor
  and when it was read), the run log, the action log. The record of a task is the tracker; the projection is rebuilt
  by reading again, so it has no migrations to keep. The schema belongs to the store; no rule lives in SQL.
- **Why SQLite for the projection:** it is a read model, not a cache of blobs. It must apply a batch of changes and
  move the cursor in one transaction, answer the board's filters by index, and let the Desk read while the feed
  writes (WAL), on the standard library (CLAUDE.md rule 2). Temporal's workflow state is not a database (history
  limits, point queries, no filtering); Redis is a server to run with nothing to gain at this size; JSON files can't
  change many rows atomically. The run log already lives in SQLite the same way.
- **Tests by layer:** the model by unit tests; every provider by the port's conformance suite (the in-memory adapter
  always, others against a stand-in server); the store on a temporary database; flows' activities with the in-memory
  adapter; the faces by the route table's coverage test (platform.md §2).

**Who owns each fact:**

| Fact | Owner |
|---|---|
| a task and its status, plan, priority, links | the tracker, through the port |
| how the model maps onto that tracker; kinds and their departments | `.factory/tasks.toml` (in `[sdlc] dir`, D-14) |
| which flow each action runs, per kind | `.factory/actions.toml` (sfactory/bindings.py), with the catalog's defaults |
| what an action is and which inputs it takes | the SDLC catalog (`[actions.*]`) |
| what happens in a flow, its stages, its department | the flow, `.factory/processes/<id>.json` (`stage` per step, D-29; `department`) |
| which flows can run on a task | each flow's trigger (`{"manual": true, "on": "task", "kinds": […]}`, sfactory/targets.py) |
| where a run is | the run log |
| how often a source is read, and whether it pushes | the feed's settings on the control plane (section 6) |
| a task's design | the repo (`designs` path), landed in the PR that builds it |

## 4. The tracker port and its adapters

```python
class Tracker(Protocol):
    kind: str                     # its adapter: github, jira, commands, memory
    can: frozenset[str]           # "create", "update", "rank", "parent", "blocked_by", "changes", "closes_on_merge"
    def where(self) -> str: ...                                   # the tracker in words, e.g. "GitHub Issues: owner/repo"
    def link(self) -> str: ...                                    # its own page of tasks
    def check(self) -> list[str]: ...                             # the adapter validates the project's mapping
    def setup(self) -> list[str]: ...                             # make what the mapping needs (labels, milestones); idempotent
    def tasks(self) -> list[Task]: ...                            # every task (a reconcile)
    def buckets(self) -> list[Bucket]: ...                        # milestones, versions: name, due date, state
    def get(self, key: str) -> Task: ...
    def create(self, draft: Draft) -> Task: ...
    def update(self, key: str, change: Change) -> Task: ...       # status, fields, links: one change
    def changes(self, since: str) -> tuple[list[Task], str]: ...  # tasks changed since an opaque cursor, and the next one
    def reference(self, key: str, closing: bool) -> str: ...      # how a PR names it ("Closes #12")
```

- **Capabilities, not assumptions.** What a tracker can't do is refused with a reason, never a silent no-op, and the
  faces hide the action that needs it.
- **The mapping is data,** in a vocabulary each adapter defines and validates in `check`. GitHub's: `native`,
  `label:<prefix>`, `milestone`.
- **Conformance.** One suite in `tests/` runs the port's contract against every adapter: the in-memory one, GitHub
  through a stand-in `gh`, Jira through a stand-in HTTP server. An adapter that passes it plugs in.
- **Adding a tracker:** `sfactory/tasks/providers/<kind>.py`, registered with its description (`port.Adapter`: its
  name, its options, its default mapping and the mapping's vocabulary in words, which the Tasks settings page builds
  its form from), passing the suite. Built: `memory`, `github`, `jira` (REST v3, credentials from environment
  variables the settings name) and `commands`, which plugs in any tracker with none: each operation is a command of
  the project's that reads JSON on stdin and prints JSON.

**GitHub Issues, the first adapter** (both projects; checked: sub-issues, blocked-by, closed as completed or not
planned, milestones; issue types need an organization, so a personal account's kinds are labels):

| Model | GitHub |
|---|---|
| key, title, body, url | the issue's number, title, body, URL |
| `open` / `done` / `dropped` | open / closed as completed / closed as not planned |
| `in_progress` | an open issue with the label `status:in-progress` |
| `approved` | an open issue with the label `status:approved`; with both labels it is in progress |
| kind, priority, size | labels `kind:feature`, `priority:P1`, `size:M` |
| bucket | the milestone; none = the inbox |
| parent, blocked_by | sub-issues; blocked-by links |
| comments | the issue's comments, every page |
| changes | issues updated since the cursor: one GraphQL query ordered by update, with parent, blocked-by and the PRs that close it (reads); writes are REST through `gh` |
| closes on merge | yes: "Closes #12" in the PR body |

**Jira's `approved`** is the workflow status the project names (`[tracker.map] approved = "status:<name>"`). There is no
default: a team's own "Approved" may mean something else, and its issues would become approved work on the next read.
Until it is named, approving is refused before anything runs, pointing to Tasks settings.

## 5. The project's settings

`.factory/tasks.toml`: where tasks live and how they map; kinds and their departments.

```toml
designs = "docs/designs/{key}-{slug}/design.md"   # the default: a folder per task, its REVIEW.md and mockup beside the design

[tracker]
kind = "github"                       # an adapter's name: github, jira, commands
repo = ""                             # default: this repo's origin

[tracker.map]                         # where each field lives in this tracker; the adapter checks it
in_progress = "label:status:in-progress"
approved = "label:status:approved"    # on Jira "status:<name>", the workflow status that means approved
kind = "label:kind:"
priority = "label:priority:"
size = "label:size:"
bucket = "milestone"

[buckets]
parked = ["icebox"]                   # not the plan; the rest are ordered by `order`, then due date, then name
                                        # (order only: a bucket the tracker no longer has is not shown)
order = ["Now", "M1"]

[[kinds]]
id = "feature"
department = "engineering"
[[kinds]]
id = "decision"
department = "cos"
```

`.factory/actions.toml`: which flow each action runs, per kind. Anything unbound runs the catalog's default.

```toml
[task.start]
feature = "feature-delivery"          # a kind's own flow; a kind not named runs the catalog's default (`review`)
```

`factory task check` (in CI) checks both: the adapter checks the mapping, every flow named exists, takes tasks of
that kind and runs in the engine, and every department is in the org. `factory task setup` makes what the mapping
needs in the tracker (labels, milestones) and changes nothing else. `[tasks]` leaves `.factory.toml`.

## 6. How the factory hears of changes: feeds, in Temporal

A feed keeps a projection current from an outside source (platform.md §5, "Feeds"): **push** (a signed webhook into
the API, when the control plane has a public URL), **pull** (`changes(since)` on an interval) and **reconcile** (a
full read on a slower one), each change applied once.

A feed runs as a **FeedWorkflow** in Temporal, one per project and source (an entity workflow, id
`feed/<project>/<source>`): it waits for the earlier of a push (a signal from the webhook route) or its pull timer,
runs the `feed_read` activity (read the changes, or everything when a reconcile is due; write the projection and the
cursor in one transaction; announce `task.created`, `task.approved`, `task.started`, `task.done`, `task.dropped`,
`task.reopened` or `task.changed` for flows to follow, at most 50 a read and none on a project's first read; a task
first read already approved is `task.created`, not `task.approved`, so what takes approved work reads the stage, never
the event alone), and continues as new every
few hundred turns so its history stays small. A read that fails is said on its status and tried again next turn,
so a feed never ends on its own; a deploy moves it to the new build by continuing it as new (engine.md §6). A task step that writes the tracker refreshes the projection itself and
leaves the same event in its result, so a change is announced once, by whichever sees it first. The engine keeps one running per
project that declares a tracker, as it keeps flows' schedules (`backlog.ensure_feeds`, on every deploy). Intervals
come from `engine.toml` (`[feeds."owner/repo"] pull_seconds, reconcile_seconds`; 60 s and an hour by default) and reach
a running feed as a signal; `factory task sync` and the Desk's Read now are a poke. The Desk's Tasks settings page
shows its mode, last read, last change and last failure. **Push** waits for the API (F-74): its webhook route signals
the same poke once the control plane has a public address.

## 7. Many people, many agents, many PRs

| Risk | What the design does |
|---|---|
| Two writers change one task | each change is one update through the tracker's API, which keeps the history; no file, no merge |
| A stale board | the feed pulls every minute, pushes when it can, and a step's own write refreshes the projection at once; the header shows the age |
| Two agents start the same task | a run's workflow id derives from the project, the flow and the task key, so a second start is refused while one is open |
| Done forgotten, or done twice | the flow's PR names its task with the closing reference; GitHub closes it on merge; closing twice is a no-op |
| An agent writes the tracker by hand | the projection reads whatever is there; what the mapping can't place shows under Unmapped |
| The tracker is down | the board shows the projection with its age and why the read failed; a step that writes fails visibly and retries |

## 8. Leaving the old task files: the move job (F-77)

One factory flow, **Move tasks** (`move-tasks`, started by the project action `task.move` with its file): it checks
what it would make, waits for your review with the list kept on the run, then moves; a rerun skips what is already
there. Its input is a JSON file of tasks (`{"tasks": [{marker, title, body, kind, bucket, priority, size, status,
parent, blocked_by}]}`): turning a project's old record into it is judgment (which row is finished, which department,
which milestone), so an agent writes it and the review shows it; `factory task migrate --from FILE [--dry-run]` is
the same step by hand. Moving between two trackers later reads the first tracker into the same file.

1. **Import.** Every task becomes a task in the tracker: title, its spec as the body, kind, priority, size, bucket,
   then parents and blocked-by once all exist. Each carries a hidden marker with its old ID, so a rerun skips it; the
   old ID is kept nowhere else (D-41). Open and in-progress work always; finished work only where the project's
   picture needs it (this repo's rows are its roadmap, so its built and decided rows come in closed).
2. **Keep live designs,** moved to the `designs` path under their new key and linked from the task.
3. **Clean up old references.** A script lists every old ID in the repo's living files; an agent step rewrites each
   that points at open work and removes those that only record history; the PR shows every change.
4. **Retire the old system:** `docs/tasks/`, the generated tables, the task CI jobs, `scripts/tasks.py`, `[tasks]` in
   `.factory.toml`; skills that called the old commands call `factory task` by key.
5. **Triage what was already there:** issues that existed before the move are listed for the principal.

This repo's backlog moves first (F-04 step 1): F rows become features, D rows decisions, the "Now" section, milestone
M1 and the roadmap's layers become milestones, each row tagged with its department; BACKLOG.md keeps only its prose
and points at the board. FamilyOffice follows, with its skills moved to `factory task` in the same PR.

## 9. Actions, flows and departments (F-79)

**The catalog names every action** (`[actions.<id>]` in the SDLC catalog): what it acts on, the inputs it asks for,
and its default flow. The first ones:

| Action | Acts on | Asks for | Default flow |
|---|---|---|---|
| `task.create` | a project | title, kind, bucket, priority, size, body | `task-apply`: one step that creates it |
| `task.capture` | a project | your words | `task-intake` (below) |
| `task.update` | a task | the fields to change | `task-apply` |
| `task.start` | a task | — | `review`: Start the task → **Review** (a human step: approved → done, changes → back to open, rejected → dropped) |
| `task.drop` | a task | a reason | `task-apply` |
| `task.approve` | an open task | — | `task-apply`: moves it to Approved · To do |
| `task.unapprove` | an approved task | — | `task-apply`: moves it back to Open |
| `task.move` | a project | the file to move from | `move-tasks`: check → **Review** → move (§8) |

**A project binds actions to its flows per kind** in `.factory/actions.toml`; a kind belongs to a department, so each
department's tasks run that department's flows: its agents, its scripts, its human decisions, its templates. **Run ▸**
on a card lists the bound flow first, then every other flow whose trigger takes this task
(`{"manual": true, "on": "task", "kinds": ["feature"]}`), grouped by department and read when the page loads, so a
new flow shows without code.

**Every action is the same call, on any target:** `actions.act(project, action, subject, flow, inputs)`
(`engine/actions.py`, after `actions.plan`) checks the subject, the inputs against the catalog and the port its
`needs` names, previews, and starts the bound flow with the action, the target, the subject and the inputs as the
run's data (`FACTORY_DATA_<NAME>` in its steps' commands); it returns the run. A task is one target, an environment
another (docs/factory-sdlc.md, "Targets"). The Desk, `factory task …`, `factory engine act` and
`POST /api/v1/projects/<owner>/<repo>/act` are its faces. A run on a subject runs under the id
`flow/<project>/<process>/<target>-<subject>`, and one run per subject is open at a time.

**The Desk's new-task form** says what its flow does, so when that flow spends nothing and touches no production, one
press starts it; otherwise the confirm page comes first. The Desk returns once the run is recorded and never waits on
it: the board says it runs, and shows the new task as the run makes it (a failed run says why on its page and in Runs).

**A task from your words** (`task.capture`, the new-task form's first box; `factory task new --ask "…"`). The
`task-intake` flow: **gather** (a script writes your words, what each field may hold, the tasks, the open PRs and the
other drafts waiting) → **draft** (an agent writes `draft.json`: the fields, possible duplicates, conflicts, open
questions; it changes nothing) → **check** (a script: the fields fit the project and every task named exists; it
writes the draft as you read it, and sends a bad one back once) → **you decide** in the Inbox → **create**. Approve
makes the task. Ask for changes, with a note, drafts again from your words and the note. Reject makes nothing. The
flow is `"parallel": true`, so several drafts may wait at once. A project replaces it by binding its own flow to
`task.capture`.

A change form is filled with what the task holds, and only the boxes you change are sent.

**Light flows.** A flow none of whose steps needs a checkout (no agent step, and only blocks marked
`checkout = false`, like the task blocks) starts at once: no worktree, no fetch of the repo's code beyond its
settings. A flow with no agent step spends nothing, so the spend switch never holds it (D-22 holds agent steps: a
run with one starts, and waits at it while the switch is off).

**The task blocks** (factory blocks, `checkout = false`): **Apply** (`task.create`, `task.update`, `task.drop`,
`task.approve`, `task.unapprove` from the run's data), **Start the task** (in progress),
**Name the task in the PR** (the closing reference). A flow places them where its department wants them, so even a
status change is a visible step of a flow.

**How a card climbs the stages:** Start runs the bound flow; **Start the task** puts it in progress; as the run goes,
the card sits in its stage; at a human step it waits for you and the question is in the inbox; the answer resumes the
run; the flow's PR names the task and the merge makes it Done: nothing else does. A failed run
puts the card back in Open marked stopped, with the run's link.

**Drag and drop** on the board is Approve (Open → Approved · To do) and Un-approve (back), Start (Open or Approved →
the first stage) and Drop (→ Dropped, asking for a reason), all the same actions as the buttons. Dragging between flow
stages is refused with why: only a run moves a card there.

## 10. Future cases and where they land

| Case | How the design takes it |
|---|---|
| Jira, Linear, Azure Boards | an adapter that passes the suite; the project sets `[tracker] kind` and its map, and runs the move job |
| A tracker with no adapter yet | the `commands` adapter: each operation a project command that prints JSON |
| A department wants triage on every new task | it binds `task.create` to a flow with an agent and a Review step |
| A project adds a QA stage | a step with `stage: "QA"` in its flow; the board grows the column |
| Bugs go through a shorter flow | a patch of the main flow, `bug = "bug-fix"` under `[task.start]`; its cards move through the same stage columns |
| A new action (release a version, run an incident) | a catalog entry with its default flow; every face offers it, because they read the catalog |
| Sprints, releases with dates | buckets are the tracker's milestones or sprints, with their dates; a Timeline view reads them |
| A second person (D-26) | the tracker's assignee in `extra`, then mapped; a filter, not a new view |

## 11. Build order

| Step | What | Task | Stands on |
|---|---|---|---|
| 1 | The base: the task model, the tracker port, the in-memory adapter, the conformance suite, the projection store; `.factory/tasks.toml` and `actions.toml` with `check`; the catalog's actions; `factory task` over the port | F-75 | — |
| 2 | The first provider: GitHub Issues, `setup`; then the `commands` adapter and Jira on the same suite | F-76, F-80 | 1 |
| 3 | Actions as flows in the engine: `actions.act`, light flows, the task blocks, the `review` and `task-apply` flows, `department` on flows | F-79 | 1 |
| 4 | Feeds: FeedWorkflow, pull and reconcile, the webhook route for push, settings and their view | F-81 | 2 |
| 5 | The move job; this repo's backlog moved and tagged; FamilyOffice moved | F-77 | 2, 3 |
| 6 | The board: Board, List, Plan, filters, the detail drawer, Run ▸, the Tasks settings page; Desk, CLI and API | F-78 | 3, 4, 5, F-74 (readings, API) |

## Out of scope

An editing workspace for one ticket on the Desk (D-38): its discussion, review and agent sessions stay in the
tracker, GitHub, the editor and Orca; the drawer only shows. One board across projects: each project has its own.
Moving a card between stages by hand: only a run moves it. Keeping old task IDs (D-41).
