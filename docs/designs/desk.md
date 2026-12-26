# F-25 design: the Solo Desk (management dashboard)

One page on the home machine: the factory's admin panel. The principal sees the factory's health and what it can do,
registers projects, designs each project's SDLC ([sdlc.md](sdlc.md)), and turns things on and off without a
terminal. The day-to-day work (tasks in flight, PRs waiting, agents' questions) is not here: each developer handles
it in their own tool (D-13). Mockup (interactive, sample data marked): https://claude.ai/artifact/DEoZ3SSHqqgNo5y21Ur5Vc

Not real time: pages read fresh on load and the principal reloads; nothing polls or streams. *(Superseded by
[platform.md](platform.md) §5: readings with their age, and live regions; and by [fleet.md](fleet.md) §4 for where
the Desk listens and which Host it accepts.)*

## What it shows and does

| Area | Shows | Actions |
|------|-------|---------|
| Overview | the command center: the finding, the vitals, Waiting for you, Needs you, Projects and a window into each part, with placeholders for what is not built ("The Overview" below) | run a flow now…, a new task…, the spend switch, deploy…, one-click answers |
| Frame (every page) | the sidebar, each project in it, and the top bar: how many wait for you, "Runs off", the engine's health in words ([design-system.md](design-system.md), "Navigation" and "The frame") | — |
| Spend | the spend switch (`engine.toml` `unattended`) and, once F-33 lands, budgets near or over their limit | turn the switch on / off |
| Inbox (`/inbox`, in the nav) | the decisions flow runs wait for (human steps), oldest first, two lines each: what is decided in a sentence and how long it has waited, answered from the row (Approve; Ask for changes and Reject open in place). The text opens its panel (`?open=`): the report step's finding, question, options and what is not known (else the first sentence of the brief's summary), the documents to read, then the brief's views and the files the steps kept, folded; the answers stay at the foot and answering opens the next one. Filters by project and by decision, a search on a long queue, j/k/Esc. No bulk approve. What was answered (the action log), every answer until the person picks a window, folded. The Overview shows the oldest rows, answered the same way, and every "waits for you" link opens the Inbox (D-19, amended 2026-12-05 and 2026-12-17). Below the queue, open support cases and what support may do ([factory-sdlc.md](../factory-sdlc.md#support)) | approve; ask for changes (says what); reject (asks again); trust it…; close a support case (with a reason) |
| Needs you | a repo the engine can't read (its settings or flows refused, its checkout gone, not opted in), in the reader's words and with what to do; flows whose schedule is paused waiting for their first run, or after three failed runs in a row (with the note); main's CI failing; a product down; budgets near or over their limit | run once now…, resume |
| Projects | each repo in `engine.toml`: why it can't be read, first, when it can't; its flows in one line, the count and each department's, each opening the Flows page narrowed to it ("none yet" when it has none, "not read" while it can't be read); main's CI; open factory PRs; its flows' schedules (the paused ones, the next run, the rest folded; kept and shown while it can't be read) | open the Flows page; a new flow; add a repo; remove a repo |
| Flows (`/flows`, in the nav) | every flow of every project and of the library, on the design system's list page ([design-system.md](design-system.md), "A list page"): one line that counts them and how many are attached to no project, how current the spend is, and the method of counting folded; one toolbar (search, filter by department and project, group by department, by what starts it, by who has it, or one list, cards or table, sort). A card has the flow's shape, size, how it starts, what it calls and what calls it; a table row its department (unless the groups say it), projects, how it starts, runs, tokens, cost at list rates, the same per run, and billed when anything is, then how long a run takes start to finish (the median), the share of runs that finish and the share of a person's answers that send the work back (`sfactory/flowstats.py`, each sortable; a card has them on one line, a figure with no value left off). Each timing figure links to the runs behind it, and says how few back it ("2 runs", "2 answers") below 3. Figures cover the last 30 days, summed over the projects that have the flow from `flow.spend` (a flow page's own figure; a turn two flows share counts in each, so no sum over flows; on a project's Flows tab, that project's flows and its own figures, read once for the page as the kept reading `flows.figures`; the list and its age are live regions, so they fill in while the page is open. "—" is no figure, a script-only flow says "no agent", and a project that could not be counted is named, on the page and on each of its flows, while the rest are counted; `factory engine get /flows` waits for the same figures. Open attach and detach PRs show as open; a repo whose flows can't be listed is named. One flow (`/flows/one`): its picture, read only, and every readable project in one picker (`ui.picker`): ticked where it has the flow, how it has it, what it still needs set in place under its row | tick and untick projects and set what each needs, then one confirm page: one `flow.attach`, `flow.detach` or `flow.configure` run per project, each a PR (D-54) |
| Flow (per process) | the process drawn left to right (`ui.flowchart`: each step's shape and word, a stage a line, a called flow's steps folded under it) and its department; a step opens on one sentence (what runs, on what, for how long), then parts that each show one fact closed: settings (open), the skill (its whole SKILL.md on its own page), what it's asked, the checks around it, spend, recent runs; in a project's scope also "Time and rework" just above its settings: the step's median and slowest time, its failed and retried share, a person's answers and typical wait (as they apply to its kind), each linked to the runs behind it, the words kept with its latest failures and send-backs ("no reason recorded" when none were), and the settings that move those figures. Above the steps, after the cost finding, "Time and rework": one sentence on which step holds most of the time in steps (or how few runs finished to say), the flow's timing figures, and the tasks whose `[figure]` block tracks this flow ([tasks.md](../tasks.md#a-task-that-moves-a-figure)) with baseline, now and target. Flow settings closed to one line: schedules, cost cap, time budget, where it runs, what its agents may use | any setting a person controls (`ops.step_fields`, `ops.flow_fields`): model, context, time budget, instructions, name; a check's failure handling; how a human step asks; add or remove a check; the flow's schedule, cost cap, time budget and where it runs. Every change goes into the flow's draft: settings, checks, and its structure (**Add a step** from a grouped, filterable picker; move a step earlier, later or to another stage; remove it; rename, start or join stages). The page shows the draft applied, with each change marked and undoable; **Review and open the PR…** shows before → after and opens one PR (`ops.add_to_draft`, `publish_draft`; drafts are lists of `sfactory/flow.py` ops in `<state>/drafts/`, replayed on what is merged). Stop trusting and pause / resume act at once |
| Runs | every project's flow runs from the run log, or one project's on its Runs tab (`?project=`): task, flow, result as a word and a shape, where it ran and what started it; each run's steps, spend and log; a step row of a run's page is an anchor (`#step-N`) and a failed or sent-back step shows its words under it. `/runs?process&figure[&step]` with `project` (a flow page's figure) or `home` (a Flows list row's: every project the row sums) lists the runs that figure counts (`ops.runs_behind`), says what they are, and links each to its step on its own project's run page; an unknown figure or a missing or extra step or scope is a 404 with why | — |
| Engine (System in the sidebar, Machines its other tab) | server, workers per build (current, draining), time zone, the running build's commit next to the deploy source's newest commit; a link to Temporal's UI; upkeep: leftover test servers the engine has stopped, or that its latest sweep could not stop (shape and word) | deploy the newest commit |
| Costs | — (F-33 owns it) | link to `factory cost page` |

Semantics the page states where the button is:

- **Spend switch off** stops runs that have not started; a session already running finishes. **Run once now** while the
  switch is off asks first, because the run would only stop at once.
- **Needs you** comes from current state (a repo's read, a schedule's pause and its note), not from history, so it
  empties when things are fixed.
- **Remove a repo** deletes its schedules (reconcile) and lists the runs still open; they finish, nothing new starts.
  **Add a repo** requires a `.factory.toml` on its default branch, then reconciles (new schedules start paused).

Out of scope: a cost view of its own (F-33's page); anything a product's own dashboards show; the day-to-day work
(D-13: F-26 removes the open factory PRs from Projects, and Needs you keeps only admin items). Designing each
project's processes from building blocks, their triggers and events, and its gates (team schedules included, which
leave `.factory.toml`) is [sdlc.md](sdlc.md)'s (D-6, D-10).

## The Overview: the command center (#119, 2026-12-05)

The principal (2026-12-05): "The overview page is not really an overview. I imagine a real command and control
center, representing what we have today, with placeholders for the main data that should come." The Overview is the
first screen of #119 (the command center experience): it answers six questions in a few seconds, and every part of it
opens the page that owns its detail.

The principal (2026-12-06), on the first version: "I want to see things like: if CI is stuck or not (or the queue
there), in general to identify bottlenecks of current steps and maybe futures to come; to understand how many
productions are healthy and how many projects are in the system, and how many of something for each. The quick
actions could be a card. Graphs or charts for real info I might need now or a bit later." The second pass adds the
flow of work (where work waits), the CI queue, a count of everything per project with totals, the trends as small
charts, and the quick actions as a card.

### What good control centres do, and what one principal needs of it

| Where it comes from | What it does well | What the Overview takes | What it leaves out |
|---|---|---|---|
| SRE overview pages (golden signals, SLOs) | symptoms before causes; traffic, errors, latency, saturation; how much room is left before a promise breaks | runs in 24 h (traffic), how many failed (errors), spend against its usual and its budget (the room left) | per-service latency percentiles, error budgets per team |
| CI/CD and deploy dashboards (GitHub Actions, Argo CD), the DORA measures | the default branch's state first; each environment's version and health; what failed, by name | main's CI per project, each product's health and last rollout; DORA as a placeholder (#210) | pipeline graphs (the CI page has them) |
| Internal developer portals (Backstage) | one row per component with its CI, deploys and owner; a home page of what you watch; links into each tool | one row per project, each cell a link to the page that owns it | ownership, teams, scorecards, a plugin catalogue: team machinery |
| Temporal's UI | runs counted by status; schedules with paused and next run | runs by result; what runs next, and what is paused | workflow internals (one link away, on the Engine page) |
| Agent-ops consoles (LangSmith, Langfuse) | cost per day, tokens, failures per run, budgets with alerts | spend today against its usual, the last 14 days, budgets near or over | traces (each run's page has its steps and log) |
| Value stream maps, flow metrics (Lean, Kanban) | work in progress per stage, the age of the oldest item, where it waits rather than where it works | one rail from backlog to production: each stage's count and its oldest item; the stage where work waited longest marked | cycle-time scatter plots, cumulative flow diagrams (the Backlog and Delivery pages, #210) |
| CI queue views (GitHub Actions, Buildkite, Jenkins) | jobs waiting for a runner and for how long; runners online and busy; a job that will never start, named | CI's queue: jobs waiting and the longest wait, stuck jobs, runners free; minutes per run with the wait drawn apart | per-job logs, the runner fleet (the CI page has them) |
| Control rooms | management by exception: calm when all is well, the exception loud | a finding that says what is wrong first; empty states that say "nothing" in words | wall displays, sirens, colour as the only signal |

What fits one principal running a factory ("ideas in, decisions out"): decisions and exceptions first, then the
vitals, then where each project stands, then the windows into each part. Nothing on it needs a team: no owners, no
rotations, no filters by person.

### The six questions, and where the screen answers each

| Question | Answered by | Owner of the detail |
|---|---|---|
| Is anything broken or waiting on me? | the finding (first sentence); **Waiting for you** (the oldest decisions, quick answers); **Needs you** (a repo that can't be read, a paused schedule, main's CI failing, a product down, a budget near or over) | Inbox, Projects, CI, Production, Costs |
| Is the engine healthy? | the vitals' **Engine** (running, degraded or stopped, in a word and a shape); the **Engine** window: build, workers, newer code to deploy | Engine |
| What ran in the last 24 h and how did it go? | the vitals' **Runs, last 24 h** against the 24 h before; **Runs per day** (the record's days, `retention_days`, what didn't finish hollow), then the latest | Runs |
| What did it cost? | the vitals' **Spend today** against a usual day (the median of the days before today); **Spend per day**: the record's days as bars, budgets | Costs |
| Where does each project stand? | **Projects**: one row each: main's CI, open factory PRs, production, schedules, backlog | CI, Production, Projects, Backlog |
| Where does work wait? | **Flow of work**: backlog → running in flows → waiting for you → factory PRs → CI → release → production; each stage's count and its oldest item's age, the stage where work waited longest marked ◆; **Time per step**: where flow time went in the record's days | Backlog, Runs, Inbox, Projects, CI, Production |
| How many of each are there? | **Projects**: a count line (projects, products and how many are healthy, flows, tasks, PRs), one row per project with its counts, and a totals row | Projects |
| What's next? | **Coming up**: the next scheduled runs and what is paused; each project's open and waiting tasks (in Projects) | Projects, Backlog |

### The screen

```
Overview                                                        ◷ Engine running
1 decision waits for you. Nothing is broken. CI: 2 jobs wait for a runner, 4 min at most. 5 runs in the last
24 h. $177 spent today; a usual day is $128. Unattended runs are off.
┌ vitals (one strip, each a link) ───────────────────────────────────────────────────────────────┐
│ Waiting for you │ Needs you │ Runs, last 24 h │ Spend today │ Engine │ Unattended runs │
└────────────────────────────────────────────────────────────────────────────────────────────────┘
Flow of work › (one rail; each stage opens its page)
 Backlog     › Running   › Waiting   › Factory   › CI        › Release    › Production
 57 open       1 run       for you 1   PRs 3       2 queued    1 ships      2 of 3 healthy
 13 blocked    at review   ◆ 2 d        oldest 5 h  wait 4 min  1 waits      1 not checked
                8 min                                0 stuck
 ◆ Longest wait marks the stage whose oldest item has waited longest; ! Stuck marks one that won't move by itself
┌ main (two thirds) ─────────────────────────────┐ ┌ side (a third) ─────────────────┐
│ Waiting for you: the oldest 3, one click each  │ │ ▣ Quick actions (a card)        │
│ Needs you: what is broken, what to do          │ │   Run a flow [▾] [Run…]         │
│                                                │ │   New task   [▾] [New…]         │
│                                                │ │   Unattended runs: Off [On…]    │
│                                                │ │   Engine code: [Deploy…]        │
│                                                │ │ Coming up: the next 5 runs      │
└────────────────────────────────────────────────┘ └─────────────────────────────────┘
Trends, the days the record keeps (small multiples, each with its finding):
  Runs per day ›        │ Spend per day ›      │ CI minutes per run › │ Time per step ›
  ▁▃▂▅▁ ■ finished      │ ▂▃▂▆█ today darkest  │ ▃▂▇▃ □ waited ■ ran  │ review ████ 62%
        □ didn't finish │                      │                      │ apply  █ 9%
Projects ›  3 projects · 2 in production, 2 healthy · 14 flows, 3 on a schedule · 57 open tasks · 3 factory PRs
  Project │ Main CI │ CI now │ Factory PRs │ Release │ Production │ Flows │ Tasks
  …one row each…
  All     │ 1 fails │ 2 queued │ 3          │ 1 ships │ 2 of 3     │ 14    │ 57 open
Windows: Engine › │ Machines › │ Not built yet: Incidents (#135) │ Ideas in flight (#107) │ Delivery (#210)
```

- **Flow of work** is the bottleneck view. Each stage counts what sits in it now and says how long its oldest item
  has been there; where a stage has no age to tell (the backlog, a release) it says what it holds. One stage is
  marked ◆ **Longest wait**: of the stages where work waits for someone (Waiting for you, CI's queue, PRs ready for
  review; never Running or a draft PR, which are being worked on), the one whose oldest item has waited longest, so
  the eye goes to where work piles up.
  A stage with something that won't move by itself is marked ! **Stuck** (a CI job nothing can take, a product down,
  a release held). The sources: the boards' counts (Backlog), each project's open runs named by their flow and step
  (`ops.open_flow_runs`, the production console's reader: Running), the Inbox and the runs held by the spend switch
  (Waiting for you: a run at a decision or held is counted there, not in Running), the factory's open PRs (`gh`), each project's CI snapshot (sfactory/ci: queued jobs,
  how long each has waited, stuck jobs, runners free), delivery's decision for each environment (engine/delivery.py:
  ships, waits, rolling, held), each product's health (Production). On a phone the rail stacks, ↓ between stages.
- **A step is slow** when the run has been in it longer than its finished attempts stray (sfactory/ui/fmt.py `spread`:
  past the upper quartile by 1.5 times the spread between the quartiles, Tukey's fence), over the days the record
  keeps (`retention_days`), from four or more; its usual is their median. The Running stage names the slowest open
  step and its usual. The same definition says what is slow on a report's timeline and on a CI run, and which wait
  for a runner is long.
- **Runs are counted one way** on every page (`pages.run_outcome`, beside the result marks): finished (ok, approved),
  didn't finish (failed, stopped, rejected, interrupted, no answer, its cost cap), didn't start (refused at its start)
  and still open.
- **Trends** are small multiples, two by two, each a tile with its finding as its fact and its page as its title, a
  day chart labelled with today's value and the peak, its days the engine's (`time_zone`): runs per day (finished
  or open solid, didn't finish hollow, didn't start dashed: shapes, not colours), spend per day (today darkest), CI
  minutes per run across projects (the newest 20: the wait for a runner hollow, the run solid), and time per step
  (a sorted bar per step: the share of flow time in the record's days, with how many runs it rests on). A chart
  draws whatever ran and says how many; with no usual yet, its fact says so.
- **Quick actions** are a card in the side column: the one boxed part of the page, because it is the one part you
  act from rather than read.
- **Projects** opens with a count line and ends with a totals row, so "how many" is answered for the whole system and
  for each project in one table.
- **The finding** leads, written from the data: what waits, what is broken, the runs, the spend, the switch.
- **Vitals** are the design system's strip: label above, the figure at display size, a note under that says what it is
  compared to; each label opens its page.
- **Windows** (`ui.tiles`): a title that opens the page owning the detail ("Engine ›"), the key fact, then at most a
  few lines. On a phone everything stacks in the order above: the finding, the vitals, the flow of work, Waiting for
  you, Needs you, Quick actions, Coming up, the trends, Projects, the windows.
- **Placeholders** (`ui.planned`): a window that says "◌ Not built yet" in a word and a shape, what will fill it, and
  the backlog item that owns it, linked. A placeholder never shows a number. Today: Incidents (#135, Support),
  Ideas in flight (#107, the decision queue), Delivery: lead time, deploy frequency, change failure rate, time to
  restore (#210), and inside Machines, build boxes and Run sidecars (#209, the topology proposal). When one is
  built, its window takes the real data and its placeholder goes.
- **Quick actions** are only those with an owner in `engine/api.py`, under the same confirm rules as the rest of the
  Desk: run a flow now (its confirm page), a new task (its form), the spend switch (on asks first), deploy the
  engine's newer code (its confirm page), and the decisions' one-click answers. Nothing on the Overview changes
  state without the page that owns that change.
- **Reads**: every slow read is a reading (platform.md §5) kept behind the page and made as the Desk starts (`warm`):
  CI and PRs, each project's CI snapshot (its queue, stuck jobs, runners), production with each environment's next
  release decided (its rollout runs read from the engine, behind the page), the costs, each project's backlog counts (with its tasks' titles, which name a run on a task), each project's flows' step names (`flow.steps`: Time per step names steps, never ids; "—" with why while they can't be read). The Overview never waits for one it has not got
  yet (`Kept.ask`): that window says "Reading…" and fills in when its live region is read again; each project's open
  runs are a reading too. The run log's 14 days and the action log are local files. A read that fails says "Couldn't
  read" with its reason where its figure would be, never a zero; a part read from only some projects says "N of M
  read". A run log that can't be read is said in the finding, the vitals, Running and the run trends; the rest of
  the page stands. The engine's state (`engine.state`), its running feeds (`engine.feeds`), every flow at its merge (`flows.catalogue`), the inbox with every project's support (`inbox`) and the Production page's view (`production`) are readings too: a page takes the last answer at once and a read that failed is not kept, so the next look asks again.
- **Live**: the finding, the vitals and the windows' read-only parts are live regions; forms never move under a
  click.

### Topology to come

The windows are where the topology proposal's parts arrive (#209): Control is today's Engine window; build boxes
and Run sidecars join the Machines window (each with its state and what it holds); incidents from a Run sidecar fill
the Incidents window. The Overview's shape doesn't change when they come: a placeholder becomes a window.

## How it is built

### Foundations first (build order step 0)

The review of this design found that the actions have no callable owner yet. They are built first and the CLI moves
onto them, so the desk and the CLI share one owner per action:

- **`engine/engine/ops.py`**: the engine's operations as functions that return dataclasses and print nothing:
  `snapshot() -> EngineSnapshot` (schedules, each repo's flow schedules, builds, settings), `pause(schedule_id,
  note)`, `resume(schedule_id, note)`, `run_flow(repo, process)`, `set_unattended(on)`, `add_repo(path)`,
  `remove_repo(path)`; runs come from the run log. `engine.cli` keeps only argument parsing and formatting. Schedules come from their IDs and
  each repo's already-fetched `origin/<default>` ref; a read never runs `git fetch` (only an action does).
- **One settings writer** in `sfactory/engine.py`. It sits on the stdlib side so install can use it too. It can add or
  remove a repo and set a key, and writes atomically (temp file, then rename). It does not keep comments: the file is
  machine-written, and the reference lives in `engine/engine/settings.py`. `write_settings` goes, and install, the CLI
  and the desk all call this writer. Keys only a person sets (`listen`, `public_url`, `network_encrypts`, `machine`; fleet.md §4): every
  build refuses keys it doesn't know, so nothing the factory writes by itself adds a key while older builds still run.
  Machine state that isn't a setting (`current`, `source`) lives in the share dir, next to the builds.
- **One action log**: `state/actions.jsonl`, one line per change (time, who: `cli` or `desk`, action, target,
  before → after). Written by `ops`, so the CLI's changes are logged too.
- **One owner for status words and shapes**: the done / interrupted / failed / skipped / paused / over-limit words, their
  shapes and the stylesheet live in one sfactory module, shared with F-33's cost page rather than a second copy.

### The desk itself

- **`engine/engine/desk/`**: a standard-library `ThreadingHTTPServer` that renders HTML on the server, with one
  asyncio loop in a background thread holding the Temporal client (requests use `run_coroutine_threadsafe`). There is
  no JSON API and no JS framework. Changes are HTML forms posted to `/act/<action>` and then redirected
  (post-redirect-get) to a page that reads the result back from the engine. Spend on, run now, deploy and remove a
  repo confirm once, on a server-rendered page (`/confirm`, a GET that changes nothing), so CSP needs no script. No new dependency: the engine's lockfile is part of the Build ID, so a web stack
  would sit in every worker and redeploy them on each bump.
- **Its own service**, `com.solo.engine.desk` (launchd / systemd user unit), one label that always runs the
  `current` build. `deploy()` restarts it on the new build right after set-current and before `retire()`, so a build
  is never deleted from under it. `start`, `stop` and `status` include it; the worker loops (`installed_builds`,
  `stop_worker`) skip it. It gets the worker's PATH so `gh` is found, restarts when it crashes, and logs to
  `desk.log` in the state dir. It is restarted only when its service file would change (a new build, a new PATH).
  Its systemd unit uses `KillMode=mixed`, as the worker's. The upgrade the desk starts must outlive the desk's
  restart, so it is never in the desk's reach: on systemd it runs as a transient unit of its own (`systemd-run
  --user --unit factory-deploy-<id> --collect`, outside the desk's control group); under launchd, in a session of
  its own, outside the desk's process group, which is what launchd stops. launchd's `bootout` returns before the
  job is gone, so a restart waits for the label to go (bounded) and retries `bootstrap`; a desk that still does not
  start is said in words and the deploy goes on to retire and reconcile.
  Under systemd without a desktop session, `gh`'s keyring may be locked: the desk then shows CI as unknown with the
  reason.
- **Reads**: Temporal live (cheap and local); `engine.toml`, notebooks, logs and the run log from disk. A page never
  waits for a slow read it has made before (`desk/kept.py`): `gh` (CI, PRs; 10 minutes), each flow's usage (every
  transcript, the slow part of its spend; 2 minutes) and the costs view are kept, and a stale one is read again behind
  the page; the desk makes them all as it starts. Spend is worked out from a flow's usage for any shape of it, so a
  change to a draft never reads transcripts; a committed flow is extracted once per commit (`flow.at_ref`). When a
  read fails, the page keeps the last value with its age, or shows "unknown" plus the reason, and never fails.
- **Buttons say they are working**: a change, once sent, shows "Working…" (or what it does, "Opening the PR…") and
  can't be sent twice.

- **Panels** (the data-presentation skill's "Layout and interaction"): a block links to `#step-<id>`, and its panel is
  an `<aside class="drawer">` that slides in while the address points at it (CSS `:target`): no script needed, and a
  confirm page's way back (`…#step-<id>`) reopens it. `/desk.js`, served by the desk (so the CSP allows it), only adds
  Esc to close and focus into the panel; every page works without it.

### Deploy from the desk

`factory engine upgrade` snapshots the checkout it runs from. A frozen build is not a checkout, so the desk can't call
`deploy()` itself. Instead:

- `deploy()` records **`source`** next to `current` in the share dir (`~/.local/share/solo/engine/source`)
  once the new build is current: the main worktree of the checkout it ran from (never a linked worktree such as an
  agent's). Every build also records the commit it was made from (a `COMMIT` file written by `snapshot()`).
- The Engine panel shows "running build X from commit A; deploy source `<clone>` at B (branch b)". By default the
  source is the engine's own deploy-only clone of origin, fetched by the engine's upkeep (engine.md §6, "The deploy
  source"), so it shows the newest merged code without anyone pulling. When they differ, it offers **Deploy**. The
  desk never pulls or switches branches in a checkout of the principal's: with `from = "checkout"` that checkout is
  deployed exactly as the CLI would. The release itself (which merge, when) is the Production page's, like any product's.
- Deploy runs `<tree at the commit>/home/bin/factory engine upgrade` (the clone, put at the commit) as a detached process (its own session, stdin closed) with
  its output in `state/deploys/<time>.log`, then redirects to a page that shows that log by its ID (the UTC start
  time), never a path. Because the upgrade restarts the desk itself, the upgrade must not be the desk's child. It
  runs under `sh`, which appends the upgrade's exit status to the log, so a desk started after the restart still
  says whether it worked; `<time>.json` keeps what it was started with and when. Whether it still runs is decided
  by the deploy lock, never by a stored pid (a reboot can hand it to another process): the newest deploy without
  an exit status runs while the lock is held, or in its first minute, before the upgrade has taken the lock.
  Whether the lock is held is asked with a non-blocking shared `flock` that is let go at once (no `flock(1)`,
  which macOS lacks); the deploy lock waits two seconds for such a probe before it refuses. A second deploy while one is running is refused, with a lock file
  shared with the CLI (`install`, `upgrade`, `start` and `stop` all take it). The desk reads who holds it without
  taking it, so asking never fails a real deploy.

### Safety

The desk can spend money and deploy, so:

- It binds to 127.0.0.1 and answers only `Host: localhost:<port>` or `127.0.0.1:<port>`, which defeats DNS
  rebinding.
- **Token.** A random token lives in a 0600 file under `~/.config/solo` (a looser mode is set back to
  0600). Only the desk's startup and `factory engine desk` make it; a request never does. `factory engine desk`
  prints the sign-in link with the token (`--open` opens it); `factory engine status` prints only the desk's address
  and whether the desk answers there (it recognises the desk by its `X-Factory-Desk` header, so another program on
  the port is reported as such). The first visit trades the token for an HttpOnly, SameSite=Strict cookie and
  redirects to a URL without it. The cookie holds HMAC(token, "desk-cookie"), never the token. Every request, reads
  included, needs the cookie, because pages show repo paths, summaries and logs. The Cookie header is parsed by
  hand, so another localhost app's malformed cookie can't hide the desk's.
- **Every POST** must also carry a form token and an `Origin` that equals the desk's own exactly: scheme, host and
  port (`http://localhost:<port>` or `http://127.0.0.1:<port>`), because SameSite treats every port on localhost as
  the same site. The desk sends no CORS headers and serves CSP `default-src 'self'`. Its `Referrer-Policy` is
  `same-origin`, not `no-referrer`: under `no-referrer` browsers send `Origin: null` even on a same-origin form
  POST, so every change would be refused; `same-origin` still keeps the Referer (and a `?token=`) from other sites.
- **Untrusted text.** Agent-written text (summaries, failure notes, logs) comes from agents that read untrusted PR
  text, so all of it is escaped. A run's log is served by its run in the run log, never by a client-given path.
- **What it can't promise.** Temporal's own frontend (7243) and UI (8243) take connections from any local process
  without auth. The desk does not make the machine safe from other local users, and the doc says so. Cookies are
  not scoped by port, so every other app served on localhost receives the desk's cookie (the derived value, not
  the token), and SameSite=Strict does not separate one localhost port from another. The sign-in link with
  `?token=` stays in the browser's history.
- **Other devices (F-06)** need real authentication and TLS. That will get its own design; it is not a setting.

## Build order

0. **Foundations:** `ops` (with the CLI moved onto it), the settings writer, the action log, `COMMIT` per build,
   and the shared status words and stylesheet (taken from F-33's page if #26 has landed, else made here and
   reused by it).
1. **Read-only views:** overview, projects, flows, runs and engine, all from the real sources.
2. **Actions:** the spend switch, pause / resume, run now, add / remove repo and deploy, with confirmation and the
   action log.
3. **Service:** `factory engine install` / `upgrade` / `start` / `stop` manage the desk's service; `status` says whether
   it is up.

## Tests

- **The ops layer** runs against the local test server that `test_server.py` already starts. Each action's effect is
  checked through `snapshot()`, the read the CLI uses too.
- **Rendering:** each state shows a word and a shape. A summary containing `<script>` renders escaped. There are no
  whole-page snapshots, which would break on every wording change.
- **Security:** a wrong Host is refused, as are a request without the cookie, a cross-origin POST and a POST without
  the form token.
- **Links** (`engine/tests/test_desk_links.py`): a crawl from the Overview, on a real local engine with a run waiting
  for a decision, follows every link, GET form and redirect, and fails on a page that doesn't answer 200, a
  `#fragment` its page doesn't have, a link that lands on the Overview without being meant to, and a nav item that
  doesn't open its own page. A refused change offers the way back to the page it was sent from (its same-origin
  Referer), never the Overview by default.
- **Deploy:** the desk service is restarted onto the new build before `retire()`. A second deploy is refused while
  one runs.
