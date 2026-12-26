# SDLC reference: blocks and processes

How a project's SDLC is written down (design: [designs/sdlc.md](designs/sdlc.md)). Everything is data and every
layer is configurable; none of it names a project. `factory sdlc check` validates a project against all of it, and
the factory's tests validate the factory's own layers.

| Layer | Where | Referenced as | Changed by |
|-------|-------|---------------|-----------|
| Catalog | `plugins/factory/sdlc/catalog.toml` | — | a PR to the factory |
| Factory blocks | `plugins/factory/sdlc/blocks/<id>.toml` | `factory:<id>` | a PR to the factory |
| Starters | `plugins/factory/sdlc/processes/<id>.json` | `factory sdlc new P --from <id>` | a PR to the factory |
| Document templates | `plugins/factory/templates/<name>.md`; a project's `<dir>/templates/<name>.md` wins by name | `factory sdlc templates` | a PR to the factory, or the project's own |
| Report templates | `plugins/factory/reports/<name>.html`; a project's `<dir>/reports/<name>.html` wins by name | `factory report template list` | a PR to the factory, or the project's own |
| Project settings | `.factory.toml` `[sdlc]` | — | a PR to the repo |
| Project skills | `<skills dir>/<name>/SKILL.md` | `skill:<name>` | a PR to the repo (the skill is the block) |
| Project blocks | `<dir>/blocks/<id>.toml` | `repo:<id>` | a PR to the repo; only for defaults of its own on top of a skill |
| Project processes | `<dir>/processes/<id>.json` | the file name | the Desk (a PR) or `factory sdlc new` |

`<dir>` is `[sdlc] dir`, `.factory` by default. The engine and CI read these files from the default branch, so a
PR can't loosen the rules that judge it (D-14).

## Commands

```sh
factory sdlc check                       # validate the project's blocks and processes; exit 1 on a problem
factory sdlc blocks [--json]             # every block the project can use
factory sdlc block REF [--json]          # one block's card: what it does, where it runs, what it needs, where used
factory sdlc show PROCESS [--json]       # a process with each step's settings resolved and where each came from, its guidance and the block replacing it
factory sdlc starters                    # the factory's ready-made flows
factory engine get /flows                # every flow of every project and the library, by department
factory sdlc new PROCESS --from STARTER  # copy a starter into <dir>/processes/ (validated; never overwrites; records copied_from)
factory sdlc new PROCESS --extends factory:ID   # a flow that patches a shipped one and keeps following it
factory sdlc detach PROCESS              # turn a patch flow into a copy of what it is today
factory lenses --changed|--design FILE [--base B] [--json]   # which reviewers a diff or a design calls for, and why
factory practices [show NAME | --applicable [--design FILE | --changed] [--digest]]   # best practice per technology and which apply here
factory task design-path KEY             # where the task's design lives (tasks.toml `designs`): the file, or the one to write
factory pr queue N [--first]             # put it in the lane onto the default branch (`land` says the same); --first jumps the line
factory pr landed N                      # landed and its rollout final? read once; not yet, a step waits for the lane's word
factory pr lane | queued [--json]        # land what is queued, one pass (the landing flow's step: it waits for CI on a candidate); the lane, each with its reason (`idle` in a flow step when it has nothing to do)
factory skillcheck . --strict            # lint the repo's skills, commands, subagents and CLAUDE.md files
factory sdlc templates                   # document templates: the factory's, overridden here, or the project's
factory sdlc template show|override NAME [--pr]   # print one, or copy the factory's into <dir>/templates/
factory sdlc sources                     # the sources a step can be given as an input
factory sdlc init --steps a,b:opus,approve,factory:skillcheck,verify [--process ID] [--name N] [--pr]   # a flow from the repo's own skills and scripts, ending in open-pr (ID: default the flow task.start runs)
factory step open-pr | publish-release | add-to-file | production-facts | settings-change   # the delivery Scripts, as a step runs them (below)
factory sdlc diff BASE [HEAD] [--json] [--require settings]   # settings only, or what runs (exit 1 past --require)
factory sdlc plan PROCESS [--json]       # the steps in the order they run, and how each runs (conversation, subagent, exec, ask)
factory sdlc show PROCESS --spend [--since 30d|all] [--json]   # tokens and cost per step (plan vs billed), runs and sessions
factory sdlc ruler [--process P] [--since 7d|all] [--until DATE] [--json]   # per flow: each task's time (machine, waiting for a person, in a queue), failed runs by class, rework, failed rollouts, each step's time and failures, and the settings changes that landed; the engine's /projects/{project}/ruler, from the run log
factory sdlc set PROCESS STEP KEY=VALUE [--pr]             # one setting, through the one writer; --pr: as a PR off the default branch
factory sdlc run start PROCESS [--task ID] [--data NAME=VALUE …] [--billing plan|billed]   # a run in this session, of the process as merged; --data: what it is given, as an action's inputs
factory sdlc run next|status|stop RUN                     # what comes next; the run as recorded; end it
factory sdlc run begin|end RUN STEP …                     # an agent step: its before / after actions run here
factory sdlc run exec RUN STEP                            # a script step: its commands run here
factory sdlc run outputs RUN                              # what each step left: result, commit, files by kind, kept files
factory sdlc run answer RUN STEP OUTCOME                  # a human step's answer, which picks its exit
```

`init` writes `.factory.toml` when missing and the process, through the one writer (each skill is a step as it
is, `skill:<name>`: no block file restates it); with `--pr` it does that on a branch off the default branch and opens a PR. Steps are the
repo's skills in order; `skill:model` gives a step its own context on that model; `approve` is a person's decision
(changes go back to the first step) and `verify` the repo's `[verify]` commands (a failure goes back to the agent
step before it); a script block is named by its ref (`factory:skillcheck`, `repo:<id>`), since what code can do is a
script step, never an agent's (engineering rules §7). The Desk's **New flow…** is the same, with a preview before the PR.

`diff` says what a change does to the SDLC (F-62). **settings**: only a step's `model`,
`description` or `stage`, a flow's `name` or `description`, a block's `name` or `does`; the flow runs the same commands
in the same order behind the same people. **runs**: anything else in the SDLC folder (commands, scripts,
`before`/`after`, steps or their order, triggers, `asks`, limits, a block's commands), reviewed as
code. **outside**: a file outside the folder. A product's CI runs `factory sdlc check` and gates a light path on
`factory sdlc diff origin/<default> --require settings`.

**Where a run executes.** A flow is defined once and two executors carry it: the engine (unattended, below) and a
session (`factory sdlc run`, which `/factory:run` drives in a conversation). Where a flow may run is said at two
levels: its own `runs_in`, else the project's `[sdlc] runs_in` in `.factory.toml` (default `["engine"]`; the Desk saves
it through the `settings.change` kind `executors`). When both may, the starter names which, and nothing guesses:
`factory sdlc run start` is a session; the Desk, `factory task run`, a schedule, an event and `factory engine flow run`
are the engine. Every starter asks one check (`sfactory/starts.py`: `allowed`, `check`, `begin`), so a start in an
executor the flow lacks is refused, and the refusal names the command that starts it where it may run; `factory sdlc
check` reports a flow no executor can run and an unknown name in `[sdlc] runs_in`. The check is made at the start only:
a run already open finishes where it began, whatever the setting says later. **A wait is one record.** When a run
reaches a human step that asks, its executor opens that step at once and keeps its brief (`flow.wait_for_person`: the
engine's `flow_wait`; a session's `run start`, `next` and `answer`, without the written views, which `factory brief
RUN` writes on request). The open human step is the wait: `factory inbox`, the Desk's Inbox and Waiting for you and
`factory engine status` all read it through one reader (`brief.waiting`), so a session run that waits is listed after
its conversation has ended, and is answered with its printed command (`factory sdlc run answer RUN STEP OUTCOME --repo
ROOT`) from any shell. A wait has no deadline in either executor; the inbox shows how long it has waited.
**Every run works on a branch of its own.** A run of a flow that needs the code (below) gets a fresh worktree of the
default branch (or of its `starts_at` branch) on the branch `factory/flow-<process>/<run>`, made, set up and checked
by one piece of code in either executor (`runner.run_place`, `runner.prepare_run`): the engine before the first step
that needs it, a session at `run start` (`flow.open_place`), which prints it as `root` and `branch` and records it as
the run's root. Its steps work and commit there; the checkout it was started from is never moved or committed to. A
place that cannot be made ends the run failed, with why.

**In the engine** (`runs_in` has `engine`, or the project's default does), a flow runs unattended as `FlowWorkflow` (engine/workflows/flow.py): the same
plan, state machine, actions and run log, in a fresh worktree of the default branch (made before the first step that
needs the code: an agent's, or a script's unless its block says `checkout = false`, so a run that ends earlier makes none; one that
can't be made ends the run failed), each agent step its own session on its model (`[agent] model_args`). It starts by hand (`factory engine flow run --repo R --process P`, with
`--task T` or `--environment E` for a run on one, `--data NAME=VALUE` for what it is given), through a catalog action (below), on a
`schedule:` trigger (a Temporal Schedule, created paused until the flow has run once by hand) or on an `event:`
trigger (`factory engine emit EVENT`, a script step that announces it, or the event reader). A human step makes the run wait in the
inbox (`factory engine inbox`, the Desk's Waiting for you) and ends the workflow; the answer (`factory engine flow
answer RUN STEP OUTCOME`, or one click on the Desk) continues it in a workflow of its own. A run moves in one workflow at
a time, the one its log names: the answer records its workflow as the run's, under the run's lock, so a question a step
recorded as it ended (it failed the same way again), answered before the workflow that ran the step came to its wait,
leaves that workflow nothing to move: its wait and its next read find the run gone on, and it ends. A resume takes
the run over the same way, so a workflow still cleaning up after the run's end (its report, worktree removal and close)
leaves the resumed run be. An answer may carry
a note (`--note`, the Desk's “What to change”): the step that runs again is told those words. Every agent step that runs again also gets the re-entry
files (`flow.REENTRY_FILES`, named in its prompt: that paragraph, its last attempt, and what changed in the work since;
`flow.reentry_files` owns them). The design review (`factory:review-design`) and the review gate (`factory:review-code`)
re-check only what changed and carry the other lenses forward, as their plan decides from the run's record (below);
the words “full review” in the note ask for a full pass. The gate only reports, and changes nothing in the work: the bar step after it (`factory:review-bar`)
holds its report to the bar, the step input `fix` (the block's default `blocking major`). Findings at the bar go back
to the build through the bar's `on_fail`, and the build fixes each or says in `build.md` why it stands; the next
review reads that answer. The same findings at the bar after a build (a cause the bar already failed with) are not
sent back again: the run goes on to the merge question with them shown first, open, and you decide. What is below the bar is filed as one task by the naming step. Every design is
also read against the `principles` practice, the principal's standing principles, which the design answers. A process with `"parallel": true` may start while another
run of it is open (several drafts waiting for you); a task still takes one run at a time. `limits.budget_usd` caps what a run may spend
(a failing `after` check goes back to the agent once for each cause, below); the
hard budgets stop a run before it starts. The **spend switch**: while it is off, a run a person started starts and
waits at its next agent step ("waits for the spend switch", on the Runs page and in the run log's `held`); turned
on, it goes on at once (or at the engine's next upkeep pass, once per liveness bound, if the signal was missed). A run a schedule or an event asks for, with
agent steps, doesn't start: the run log records it `skipped`, saying the switch was off. A decision's brief is built
without its agent pass while the switch is off, and says so. **Every start** passes one check
(`starts.check`, above): the flow may run in the engine, the subject exists in the project and the flow takes it, and
the project has what its blocks need; **Run once now…** runs a flow as its
schedule would, on what that schedule names. One open run per subject (`runlog.busy`, checked as the run is
recorded): any flow's on a task, the same flow's on an environment or the project; an event's runs are never kept
back. An open run stops where it is with `factory engine flow stop RUN` (the run page's Stop…). The run log keeps
who started a run, what (`trigger`: manual, schedule, event) and whether a person did (a person's API token is
made `--kind person`). An agent session that times out, or a script step that fails, while the machine
slept has no verdict (it neither fails nor counts): the step runs again, after every such sleep, and no person is
asked: each is a new sleep, one the machine's own record shows inside the attempt. A run an earlier version ended
`interrupted` is resumed by a person (`factory engine flow resume`: that step runs again). A `failed` run resumes the same way once its cause is fixed: the step that failed runs again and the steps done before it do not (never a step that changes production). A resumed run follows the flow as merged now: if an edit removed the step it stopped at, it goes on after the last step done that the flow still has. A step that is sent back (a person asked for changes, a check failed) works on the branch as the default branch is now: the factory merges it in first and leaves only real conflicts for the agent, which may not rewrite the rule files a merge brings. A run that had an agent step
delivers its report once at the end (`[report] with`). Once an engine run of a flow fails the way an earlier failed
run in a row did (its class and its words, as a step's causes are compared: once for each cause), its schedules pause
with a note; a person looks, then resumes them (the Desk's Needs you, or `factory engine resume
--repo R --flow P`; `pause` likewise). A schedule starts paused until the flow has run once by hand (**Run once
now…** on the Desk). The factory's templates `upgrade`, `skills-review` and `efficiency` add to their agent the steps code does (a plan, an inventory, the patterns) and those that prove and open their change
(`factory sdlc new P --from upgrade`): standing teams became such flows (D-10).

**Events from GitHub.** While some flow listens for `pr.opened`, `pr.merged`, `pr.closed`, `ci.failed`,
`ci.passed`, `issue.opened` or `issue.labeled`, the engine reads them every `poll_seconds` (engine.toml) with `gh` (the schedule
`events/poll`; `sfactory/events.py`), and a pull request a step waits on as it changes (its own event stream,
[merge-gate.md](designs/merge-gate.md) "Heard, not polled"): each event once (`pr.merged:#12`), the first read of a repo only taking stock, and only names,
numbers, branches, titles and links read. Each starts every flow listening for it in that repo, with its data
(`pr`, `branch`, `title`, `url`; `workflow`, `commit` for CI; `issue`, `label`). `ci.branch_failed`,
`ci.branch_passed`, `pr.conflicted`, `pr.behind` and `pr.clean` are about `factory/…` branches only, and are read the
same way, for a flow that listens or for [support](#support). `pr.conflicted` fires only once git, asked in the
checkout, conflicts merging the head into the base too: the forge's flag can lag after a push, so one git merges clean
is `pr.behind`, and one git cannot be asked about yet fires nothing.

**Events from production.** While some flow listens for `production.down`, `production.degraded`, `rollout.failed`
or `release.paused`, the engine's delivery control (every minute, `engine/watch.py`) reads that project's
production as the Production page does and sends each change: an instance's health getting worse into down or
degraded (not while it stays there, and not when it gets better), a rollout its deploy record says failed and that
wasn't seen failed before (by the record's id, else its release and start), an instance's releases becoming paused
(by a person, a flow or its deployer). It also sends `production.recovered` (healthy again) and `rollout.succeeded`
(each rollout that went out healthy, once), and reads a project whose [support](#support) is on. The rule that keeps a change one event, never a storm, and never a clock:
- each kind of reading (health, pause, rollouts) takes stock on its first good read for an instance, and is compared
  only after: a record unreadable at first sends none of its history once it can be read; a read that failed
  changes nothing;
- a worse health counts once two reads in a row (two minutes) agree on it, so a flapping check sends nothing;
- no new event of a kind on an environment while a run an earlier one of that kind started there is open.

A change the open-run hold kept quiet is never sent later: the design accepts that, as the
Production page still shows it and the run already open is about it.

What was seen, and each event not yet sent, is kept in the engine's state (`production-events.v<N>/<project>.json`,
its format's version in its name), written whole and atomically before anything is sent. Delivery is at least once,
deduplicated: an event that couldn't be sent is sent again next turn under the same id, and Temporal starts each
listening flow at most once per id. A state file that can't be read is set aside, said once in the action log and
as a finding on the product's Production page, and the next turn takes stock again. Each event names its
`environment` and `instance` (with `health`, `was`, `says`; `release`, `version`, `says`, `url`; or `reason`), so a
trigger `{"event": "rollout.failed", "on": "environment"}` runs on that environment; each is in the action log.

**ASK or AUTO (D-7).** A human step with `asks: until-trusted` asks until the principal trusts it: the inbox shows how
many times in a row it was approved as is, and always offers **Trust it** (the person decides from that record), a PR adding
`trusted_since: YYYY-MM-DD` to the step (reviewed as code: it changes who is asked). A trusted step approves itself;
the run log marks that, so a self-approval never counts toward the streak.

**A miss takes trust away (D-8).** A run that ends failed, or with a person's change or rejection later on, after a
trusted step approved itself, takes that step's trust away at once: it asks again from its next run, and the inbox
and its block on the Desk say why. **Stop trusting** on the block (or `factory engine flow untrust --repo R --process
P STEP`) does the same by hand. A run stopped by hand or by its cost cap is not a miss. The streak starts again after
the loss; trust comes back through a new `trusted_since` later than it.

`/factory:run PROCESS --task ID` drives a run with these commands (the session executor). Each `run` command prints
JSON with the step it did and `next`, and exits 1 when a step or a blocking action failed or the request was refused
(a step that isn't the run's next). Runs are recorded in `runs.v<N>.db` (its schema version in its name) in the factory's state folder (`sfactory/runlog.py`:
steps with their attempts, models and results; each action's exit code and time, never its output), which
`show --spend` joins with the usage store: a turn inside a recorded run belongs to the step open at its time, billed
as the run says; any other turn belongs to the step whose skill is its stage; turns in the same sessions that match
no step are shown as "outside any step".

## `.factory.toml` [sdlc]

```toml
[sdlc]
dir = ".factory"                 # the project's folder: processes/, blocks/
skills_dirs = [".claude/skills"] # where a repo agent's `skill` lives (<dir>/<skill>/SKILL.md)
extra_models = []                # model aliases beyond the catalog's
extra_events = []                # event names this repo's sources deliver, beyond the catalog's
runs_in = ["engine"]             # where a flow with no `runs_in` of its own may run (Where a run executes, above)
```

### A project makes a shipped flow its own (docs/designs/delivery-flow.md)

The factory ships flows to every project (`plugins/factory/sdlc/flows/`: the doctor, the delivery flow, ...). A project changes
one in four ways, from the smallest, and none of them is a fork that stops following the factory:

| To | Write | Where |
|---|---|---|
| add its own rules to a stage | a guidance file: `<dir>/guidance/<skill>.md` is appended to the stage's prompt, **read from the default branch** | the repo |
| change one step, add one, or drop one | a patch flow: `{"extends": "factory:feature-delivery", "patch": {"set": {"build": {"model": "sonnet"}}, "skip": ["docs"], "insert": [{"after": "docs", "step": {…}}]}}`, made by `factory sdlc new ID --extends factory:ID` and kept by `factory sdlc set` (a change to a shipped flow is always written as a patch). A `null` in `set` removes a setting. A step inserted anywhere runs on the normal pass; `sync` is a side step (below), so a patch that skips the step its path goes back to (`push`), or the gate that routes to it, leaves it out. A patch that names a step the base lacks fails `check`: step and block ids of shipped flows are a contract, and a rename keeps its old id as an alias for a release | `<dir>/processes/ID.json` |
| run its own block where the factory's runs | `[sdlc] replace = { "factory:design-task" = "skill:my-design" }`: explicit, same kind, checked, listed on the block's card and by `check`; it keeps the factory block's `changes_code`. A skill that only has the same name as a factory skill replaces nothing | `.factory.toml` |
| a flow of another shape | `factory sdlc new ID --from STARTER`: a copy that records `copied_from: <id>@<hash>`; `check` warns when the factory's has moved on. `factory sdlc detach ID` turns a patch into such a copy | `<dir>/processes/ID.json` |

**A run cannot change what judges it.** The agent's own config (its fence, the lenses, the replacements) is read from the
default branch, never the branch it works on; and the project's rules (its skills folders, `.factory.toml`, the SDLC folder)
are not writable by an agent step, in the Edit tool and in the shell, except by a block that declares `edits_rules = true`
(`sync-docs`, `skills-review`: keeping skills true to the code is their job), and except the rules files a design names
in its Files table once a person has approved it: the run's steps may change exactly those, as the design stood
when it was approved, and the brief before that approval lists them. A build that finds it needs one more lists it in
the design's Files table and returns done; the `scope` step after it (`factory:scope`, `factory task step widened`) reports
`widened`, naming the file, and feature delivery's `exits` take the run back to the design approval. There the brief
names what is new since the earlier yes, and the approval is always asked, even where the design passed by itself.
Once it is approved, the build's own session goes on from where it was (`flow.goes_on`), so the second round does
only what is left. The agent check (`factory agent check`)
proves the settings say so; a change to those paths is never docs-only to the merge gate.

**A run refuses to start for a need the project has not stated**: a block's `needs` (`verify`, `ci.gate`, ...) are checked at
start, named by step, so a project without `[verify] commands` is told so before the first agent runs and not by a failed
step an hour in. A fallback the code has is not the project's word: `verify` counts only when the file states it. `check`
does not fail a project for a flow it never started.

**Which flow a task starts**: the project's `actions.toml` binding for its kind, its `*`, then the **department's**
variant from the catalog (`[actions."task.start"] by_department`), else the action's `flow`: the **main flow**,
`feature-delivery`. The kinds are the project's words (`tasks.toml [[kinds]] department`), the departments the
factory's.

| Department | Flow | What it changes in the main flow |
|---|---|---|
| any other | `feature-delivery` | the main flow: design, review, you approve, build, gate, PR, merge, deploy watch |
| quality, upkeep | `quality-fix` | a short plan for the design; no design review or deploy watch |
| design | `design-to-main` | nothing is built: the design, or a written decision, is what the PR lands |

`quick-change` is listed under Engineering on the Desk but is no kind's default: it is a flow of its own for a small, local task (a colour, a touch-up, a copy
fix) that a person picks for that task, on the Desk's Run ▸ or `factory task run KEY --flow quick-change`. It has no
design step and no report: its one agent build is the `quick-change` skill (a plan of a few lines, the change and its tests, the
docs the change made false; it reports blocked, "needs the full flow", when the task is not small). Then a review gate on `sonnet` and its bar
(findings at it go back to the build once for each cause), the PR held for you and CI on that head (red checks go back
to the build with the log, once for each cause), your approval of the merge (shown the review first, then the change and its checks),
and the main flow's tail: the lane lands it and the run waits for its rollout (with the main flow's conflict path). A
project binds a kind to it in `.factory/actions.toml`. It runs no looks step.

One flow, and only a change you approved that landed closes a task, once the rollout that carries it is healthy (the
landing wait's `factory task step close`; the PR only names the task, it never closes it on merge): an approval moves it
to the next step, and Drop is the explicit way out. A task left for later takes one path, by a task step: a step keeps what it
leaves, typed, as `tasks.json` (`{"tasks": [{"title", "body", "priority"}]}`), and a filing step after it, before any
person is asked (`factory:task-file`; `name-in-pr` in the delivery flows, `file-tasks` elsewhere), outside the agent's box that cannot
write the task store, files every task the run's steps kept: the bar's (what is below the bar, or at it and still open,
as one task kept current across rounds), the upgrade's and the efficiency review's, and a review's `The bar:` task. Each
is filed once in the run; one an open task already has the title of is not filed again, and the open one takes the
higher priority. The PR names them from the run's record. Filing that fails fails that step, so the run stops there,
saying where the tasks are kept. A variant is a patch (`extends` + `patch`) of the project's main flow, so a step or stage a project adds there
is in every variant; a step a variant skips may be gone already, and a variant that no longer fits (the project's main
flow lacks a step it changes, or a step refers to one it leaves out) runs the main flow, with a warning from
`factory sdlc check`. Skipping the step that starts a stage keeps the stage, and a stage a patch adds takes the rest of
the one it splits. A new variant is one patch file and a row in `by_department` (or a
project's binding); `factory sdlc check` holds that a row is a variant of the main flow.

## The catalog

The vocabularies every other layer uses. Only what an executor runs is here: a key nothing reads is unknown.

| Key | Holds |
|-----|-------|
| `models` | model tier aliases an agent may name (F-41 maps them to real models) |
| `asks` | how a human step asks: `always`, `until-trusted`, `never` |
| `executors` | where a process may run: `session`, `engine` |
| `human_outcomes` | a human step's exits |
| `chain_depth` | how deep flows starting each other through events may chain: a guard against an event storm |
| `unattended` | one standing note the engine adds to every agent step it runs: nobody is there to answer, so a question goes under *Open Questions* with a recommended answer |
| `[resources]`, `[events]` | what a step may touch (shown with it: "Touches production": `production` only the factory's production blocks may touch), the events the factory delivers |
| `[defaults.<kind>]` | settings a step takes when neither it nor its block sets them |
| `[actions.<id>]` | what every face offers, each run as a flow: `name`, `does`, `on` (a target), `flow` (its default), `needs` (a capability of the port: the tracker's, the deploy record's), `inputs` |

An input of `type = "choice"` names its options with `of` (`sfactory/targets.py` `CHOICES`). Most lists come from a
port (the tracker's kinds, the deploy record's environments) and are read once the port opens; a list with no
port is read from the project itself: `attachable_flows`, `detachable_flows`, `configurable_flows` and
`flow_settings` (the flow actions, "The library" below).

## Blocks

A block is one thing a step can do, of one of three kinds (D-31): **agent** (an AI runs a skill), **script** (code
runs) or **human** (a person decides, shown as "You decide"). The one other kind is the factory's own `factory:flow`
(`kind = "flow"`), whose step runs another flow's steps ("A step that runs a flow", below). Its file name is its id. A project's skill is a block as it is
(`skill:<name>`); a project's own block file (`repo:<id>`) is for defaults of its own on top of a skill.
An agent block is for judgment only (designing, writing code, review findings, prose that needs understanding);
whatever code can decide or do from state and typed outputs is a script block or a step's before or after action
(engineering rules §7), in every flow the factory ships and every flow made for a project. `check` warns when an agent
step's instructions or skill tell it to run (an order: "Run `X`") a command its own before or after action already runs.

```toml
kind = "agent"                   # agent | script | human (`flow` is factory:flow's alone)
name = "Upgrade agent"
does = "One paragraph in plain words."
skill = "upgrade"                # agent: the skill it runs
run = ["skillcheck . --strict"]  # script: its commands …
run_from = "verify"              # … or the .factory.toml setting that holds them
runs_in = ["engine", "session"]
needs = ["verify", "ci.gate"]    # project settings (.factory.toml, by name) that must be set: `check` says where to set one
reads = ["merge.docs_only"]      # project settings it uses when they are set: shown, never required
touches = "deploy"               # what its steps touch (its steps name their env)
takes = ["template"]             # inputs every step of it must give
changes_code = true              # agent: the gate judges its work, so a step run again is told to run the tests it names
production = "pause"             # only the factory's production blocks (below): what it does through the deploy record
read_only = true                 # agent: its session gets reading tools only (`runner.READ_ONLY_TOOLS`), whatever the project allows
merges_main = true               # agent: the default branch is merged in before it starts, its conflicts left open for it
outcomes = ["conflict"]          # script: the words its command may report, passed or failed (below)
hands_over = ["task.start"]      # script: the catalog's actions its step may start (below)
needs_after = ["factory:open-pr"]  # the blocks that take up its work: a flow with no later step of each does not start
step_inputs = ["step"]           # inputs that name an earlier step of the flow: `check` refuses any other
role = "review"                  # its step's part in a flow, one of the catalog's [roles] (below)
[defaults]                       # the kind's settings (below)
model = "sonnet"
```

A block's `role` is what code finds its step by, never the block's name: the review and the CI a merge question is
asked after (`review`, `ci`), the step that opens the run's PR (`opens_pr`), holds the review to the bar (`bar`),
writes the page read before a decision (`report`), runs the project's tests (`verify`), says the health check's verdict
(`health_report`) or starts what the dispatch chose (`dispatch_start`: its flow is the project's dispatch flow, whatever
it is called). The catalog's `[roles]` lists them; `check` refuses another. A project's own block that does the same work
says the same role; one that replaces a factory block (`[sdlc] replace`) takes its role, and may not say another.
`factory sdlc block <ref>` shows it.

## Processes

```json
{
  "name": "Feature delivery",
  "description": "…",
  "runs_in": ["engine", "session"],
  "triggers": [{"schedule": "0 6 * * 1"}, {"event": "pr.merged"}, {"manual": true}],
  "limits": {"budget_usd": 20},
  "steps": [
    {"id": "design", "block": "skill:design-task", "stage": "Design"},
    {"id": "review", "block": "skill:review-design", "model": "opus", "description": "Design review"},
    {"id": "approve", "block": "factory:approve", "exits": {"changes": "design"}},
    {"id": "build", "block": "skill:implement-feature", "stage": "Build", "model": "opus"},
    {"id": "verify", "block": "factory:verify", "on_fail": {"back_to": "build"}}
  ]
}
```

- **Triggers:** exactly one of `event` (a catalog event, an `[sdlc] extra_events` name, or one a process emits),
  `schedule` (five numeric cron fields, in the engine's time zone) or `manual: true` (by hand); each may say what
  it acts on with `on` (a target, below) and narrow it with that target's filter.
- **`starts_at`** names the run data that holds a branch (`"starts_at": "branch"`): the run's worktree starts at that
  branch on origin, not at the default branch, and a run given none is refused at start. `support-sync`
  uses it, and its own steps refuse a branch that is not `factory/…` or that an open run owns.
- **Targets** (`sfactory/targets.py`, one registry): what a run acts on. A run keeps its target and its subject (the
  run log's `target` and `subject`), and its steps see the subject as `$FACTORY_SUBJECT` and under the target's data
  name. A target may refuse an action for the state its subject is in (`Target.refuses`), so the preview says why
  before anything runs.

| Target | Its subject | Run data | Filter | Its port (what `needs` checks) | Its flows on the Desk |
|--------|-------------|----------|--------|--------------------------------|-----------------------|
| `project` (no `on`) | none | | | the one its `needs` names | |
| `task` | a task's id | `$FACTORY_DATA_TASK` | `kinds` | the task tracker: `create`, `update`, … | Backlog |
| `environment` | an environment in `[deploy]` | `$FACTORY_DATA_ENVIRONMENT` | `environments` | the deploy record: `request`, `pause` | Production |

  `{"manual": true, "on": "task", "kinds": ["bug"]}` runs by hand on a bug; `{"manual": true, "on": "environment",
  "environments": ["production"]}` on production; `{"event": "rollout.failed", "on": "environment"}` on the
  environment the event's data names (an event that names none starts nothing there, and a filter lets in only the
  subjects it names); `{"schedule": "0 6 * * 1", "on": "environment", "environments": ["staging"]}` on the one
  environment it names (a schedule starts one run, so it names one subject; a task can't be named by its kinds).
  Without `on`, a trigger acts on the project. One open engine run per subject at a time (by hand or on a
  schedule); an event's runs are its own. A schedule says why only a person can choose it with `chosen` (`{"schedule":
  "0 6 * * 1", "chosen": "no event asks for it"}`): a net under events that leave a gap, or a cadence no event asks
  for. The Desk shows it beside the cron, every shipped schedule has one (tests/test_values_guard.py), and a project
  changes the cron as the flow's setting `schedule.<n>`.
- **Actions** (the catalog's `[actions.*]`, below): what the Desk, `factory engine act` and the API's
  `POST /projects/{project}/act` offer. Each says what it acts on (`on`), its default flow, what it `needs` of its
  port, and the inputs it asks for (`text`, `long`, a `flag` to tick, which the run's data holds as `yes`, `images` sent with the action (the run's data holds
  where each file is, never the bytes; the files go when the run closes, however it ends, and the upkeep pass removes any a closed run left, `engine/attachments.py`), or a
  `choice` of `kinds`, `buckets`, `priorities` or `sizes` from the tracker, or of `instances`, the environment's, for
  an action on an environment). `.factory/actions.toml` binds a flow of the
  project's to an action per filter value (`[task.start] feature = "feature-delivery"`; an environment's name; `*`
  for the rest, and the only key for an action on the project): it must take that subject (a manual trigger on the
  target whose filter lets it in). The run's data holds `action`, `target`, the subject and the inputs. `factory sdlc
  check` and `factory task check` check the bindings.
- **Steps:** each has `id`, `block` and, optionally, `stage` and `description` (its name). Its kind is its block's.
  A step's `stage` starts a stage that lasts until the next step that names one; a stage starts once. A step with
  `steps` (two or more) is a parallel group, run one after another today (at once is layer 1, F-26). A step's `when`
  names the run's data that must be set for it to run (`"when": "hold_releases"`: an action's input ticked); when it
  isn't, every executor records the step `skipped` and the run goes on to the next.
- **Side steps:** `"side": true` (a step of any kind, or a call; never a parallel group) puts a step on a side
  path: the run enters it only by a route (`exits`, `on_fail.back_to`), never by going on from a step of the normal
  pass, which goes on past it to the next step that is not a side step, and a run never starts on one. Side steps in a
  row are one path (a pass goes on to the next one). A step inserted anywhere runs on the normal pass unless it says
  `side`. What runs (`sfactory/callflow.py`, through `sdlc.side_pruned`) leaves a whole path out when a step on it
  needs a project setting that is unset, routes to a step the flow does not have or into another side path, when its
  last step's pass has no `exits.ok` or `exits.approved` that says where the path goes (it would run onto the normal
  pass, with a merge never pushed: a patch that drops `sync`'s `exits.ok`; or off the end
  of the flow, where a failure routed to it would end the run ok), or when nothing on the normal pass routes to it (a
  patch that skips the step that routed to it). A route to a path left out is dropped (a word routed there is a plain
  failure again, which `on_fail` takes), and so is a route that a replacing block (`[sdlc] replace`) cannot take
  because it does not report the word. A patch that skips a side step drops the routes to it the same way.
  `factory sdlc check` warns once of each path left out that a step routes to, with why, naming every flow it is true
  of; a side step left out is still checked for what it says (its block, its keys). A route from the normal pass to a
  step the flow does not have stays an error. `factory sdlc plan` numbers the normal pass and marks a side step `↳`
  with how the run reaches it; the Desk's flow picture draws a side path off the step that routes to it, unnumbered
  (its step panel's "n of N" counts the normal pass, and a side step says it runs only when another step sends work
  there). A step's files may come only from `sdlc.preceding` steps: a normal step takes none of a side step's (it may
  not have run; `check` refuses it), a side step takes those of its own side path; the Desk's pickers use the same.
- **Event runs** keep the event, its data (names, numbers, branches, links) and their depth in a chain of flows
  starting each other; an agent step's prompt says what started the run, and a script that announces an event
  starts the next flows one level deeper, up to the catalog's `chain_depth`.
- **Settings per kind:**

| Kind | Settings |
|------|----------|
| agent | `model`, `instructions`, `before`, `after`, `makes`, `inputs` |
| script | `on_fail`: `stop` (the default), `continue`, or `{"back_to": an earlier step}` (once for each cause: below); `transient_exits` (a failure the world caused runs the step again: below); `announce`: an event every listening flow starts on once the step is ok (required for a script with no commands, e.g. `factory:emit`; only the engine delivers events); `env` (required when its block touches `deploy`); `makes`; `inputs`; `exits`: `ok` and the words its block's `outcomes` declares, each to a step id, `next` or `end` (the step's own: never a block's or the catalog's default; below) |
| human | `preapproved` (below), `asks`, `shows`, `exits` (outcome to a step id, `next` or `end`), `binds` (`none` or `head`: below), `trusted_since` (with `until-trusted`), `review` (what it shows: below) |
| flow | `flow`: the id of the flow it runs |

**`before` and `after`** are deterministic actions an agent step runs around its agent, in the repo's root, in
order: each `{"run": "a command"}` or `{"script": "path/in/repo", "args": […]}`, with an optional `name`,
`blocking` (default true: a failure fails the step; `after` runs only when the agent succeeded) and
`timeout_seconds` (none by default: an action runs until it ends, and stopped at its limit or with its step it
takes every process it started). In the engine a failing `after` check goes back to the agent: its name, exit code and
output become the next prompt of the same session, resumed by its ID (`[agent] resume_args`; a client that cannot resume starts fresh with the step's whole prompt and the check's output), once for each cause: a check that fails
the same way again asks you (below), never past the run's `limits.budget_usd`; the last
check's result is the step's. The session's own record is a check too: a failing call it makes again, failing the
same way (the same tool, input and error), with no call between that could have changed the work (only the client's
read-only tools, `agentresult.READ_ONLY_TOOLS`), stops the session, which goes on in its own session told so; the same
again in the step asks you. A client whose record format declares no read-only tools is not read this way. The same record says what the session is doing, and the step's heartbeat carries it to Temporal, where every face reads any running step's last word (a setup's or a script's too: its log's last write): the run page, the API's run (`heard`) and `factory engine status` show what it was last heard doing and how long ago, and the ruler counts sessions a person stopped. The factory sets no bound of its own on a session's silence: the client bounds its own requests. Only a state that declares its own bound is ever overdue: a tool call with its `timeout` input, or the client's cited default for it (`agentresult.DECLARED_TIMEOUTS`, Bash: `BASH_DEFAULT_TIMEOUT_MS`). Past it with nothing heard, you are asked once for that call, stop the run or keep waiting; the session works on meanwhile and the run keeps its place, and the session heard again takes the question away. A model response streaming, a retry the client announced, or a call that declares nothing is never overdue. A step that still fails keeps the check's name, exit code and output (its last 25 lines) as its note, in the
run's engine log and in the workflow's result. They see `$FACTORY_RUN`, `$FACTORY_PROCESS`, `$FACTORY_STEP`, `$FACTORY_PHASE`,
`$FACTORY_TARGET`, `$FACTORY_SUBJECT` (the run's task id, environment name, or empty) and `$FACTORY_ATTEMPT`. A
script must exist in the repo and be executable. An agent step's `instructions` may name the same facts (`$FACTORY_SUBJECT`, `${FACTORY_DATA_<NAME>}`, and the rest but `$FACTORY_PHASE`): the agent reads them filled in, the same in a session and the engine (`flow.instructions`); any other `$` is left as written. `factory sdlc check` also fails a script or command that reads a variable the factory used to give and no longer does (`sdlc.RETIRED_ENV`, e.g. `$FACTORY_TASK`, now `$FACTORY_SUBJECT`), so a rename shows in a project's CI, not on its first run.

**A model means its own context.** In a session, an agent step whose step or block names a model runs as a fresh
subagent on it; one without runs in the conversation on its model. The engine runs every step as its own session, on
its model or the catalog's default.

A step's value wins over its block's default, which wins over the catalog's `[defaults.<kind>]`. `factory sdlc show`
says which one each value came from.

Processes that start each other through events in a loop are reported as a warning; the engine stops such a chain
at the catalog's `chain_depth`.

## What a step leaves

Every agent and script step leaves three things (D-31, [designs/outputs.md](designs/outputs.md)); a human step
leaves its decision.

- **A result:** ok or failed, and an optional summary and links. To give them, the step writes `$FACTORY_RESULT`:
  `{"summary": "…", "links": [{"label": "PR #12", "url": "https://…"}]}`.
- **Repo changes:** the factory snapshots the working tree when the step starts and when it ends. It records each
  changed path with its kind (code, tests, docs, config or stored data: `.factory.toml` `[files]` globs first, then
  the factory's defaults) and its added and removed lines. It then commits what the step left as one
  commit. Its subject names the run's subject and the step (`#12 Build: Export to CSV`), its body the files it
  changed, the run and step it came from, and last the subject's reference as the PR gives it (`Part of #12`, where
  a trailer is read): the lane fast-forwards main, so this is what main keeps. Only the paths the step touched go in, so a developer's own edits stay out. This
  is every commit of a run: an agent never commits. The git commands that move HEAD are denied to it, and an agent
  step during which HEAD moved anyway fails with the cause `contract`.
- **Kept files:** whatever the step saved in its output folder, `$FACTORY_OUT`
  (`<state>/outputs/<run>/<step>-<attempt>/`, beside the run log, never in the repo). An agent is told the folder
  in its prompt; `begin` prints it as `context`. A step's `makes` names files it must keep, and ending ok without
  one fails it; a file with no bytes is not made. A made file that one of the step's `path` inputs names by its file
  name (`makes: ["architecture.md"]` with `write_to: {"path": "docs/architecture.md"}`) is the factory's to keep: the
  step writes the repo file, and after its commit the factory copies it in as the head holds it
  (`sdlc.made_from_repo`), so the kept copy is always the committed one. An agent never copies a repo file there.

Scripts and actions see `$FACTORY_OUT` and `$FACTORY_RESULT` besides `$FACTORY_RUN`, `$FACTORY_STEP` and the rest.
`factory sdlc run outputs RUN` prints it all. The Desk shows it on the run page, in a block's Output part, and as
the block's "makes" line.

## What a step is given

An agent or script step's `inputs` names what it is given, `{name: input}` (a name is lowercase letters, digits and
`_`). Each input is one of:

| Input | What the step gets | Checked by `factory sdlc check` |
|---|---|---|
| `"plain text"` | the text | — |
| `{"from": "write", "file": "notes.md"}` | the file the latest attempt of an earlier step kept | the step is earlier and `makes` that file |
| `{"template": "release-notes"}` | the template, written into the step's inputs folder | it resolves (below) |
| `{"source": "merged-prs-since-release"}` | a source made into a file when the step starts | the factory knows it (`factory sdlc sources`) |
| `{"path": "docs/architecture.md"}` | the repo file's path in the run's checkout | it stays inside the repo |
| `{"data": "report_to", "default": "docs/incidents"}` | the run's data of that name (an action's input, an event's data), else the default | its shape |
| `{"decision": "approve"}` | the outcome a person gave at that human step (`approved`, `changes`, …), "" when none yet | the step is earlier |

A script sees each as `$FACTORY_IN_<NAME>` (a file's absolute path, or the text). An agent gets the same list in
its prompt, in a session and in the engine alike. Templates and sources go in `<step>-<attempt>.in/`, beside the
output folder, never in it. An input that can't be made (a kept file missing, `gh` absent) fails the step at its
start with the reason. A block's `takes` lists inputs every step of it must give. Every agent step of a run on a task
is also given the source `task` as `task.md` there, written by code when it starts and named first in its prompt: the
task's fields, its design file (`board.design_file`, the owner `factory task design-path` prints) and the ask with its
comments, so no skill looks them up (engineering rules §7). A tracker that cannot be read is said in that file.

**Where a block's configuration comes from, in one place each.** A block's own settings (a script's `inputs` and
`on_fail`, an agent's model and skill, a human step's `asks`) are on the block and the step, step first, then the
block's `defaults`, then the catalog's. What the *project* says (its test command, the name of its gate check, its docs
paths) is in `.factory.toml`, and a block names the ones it uses: `needs` must be set (`factory sdlc check` refuses a
flow whose project lacks one, saying which table to write it in), `reads` are used when set. Both take any setting by its
name (`verify`, `ci.gate`, `merge.docs_only`), for a block of any kind, and a name that is no setting is an error.
`factory sdlc show <process>` lists, per step, its settings and where each came from, and each project setting it uses
with its value and where it is written (`reads ci.gate = CI OK  ([ci] gate)`; `not set, the default applies`),
and what the project changed about the step: the block its `[sdlc] replace` put in the factory's place
(`replaced by skill:mine`) and the guidance file its agent is also given (`guidance .factory/guidance/design-task.md`;
`--json`: `replaced_by` and `guidance`, `""` when none).

**The health check is a flow too (`doctor`).** Does a project run its flows here? The factory ships a `doctor` flow, part
of every project like any default flow (and a Desk action, "Check health"): `gate` (`factory:verify`: the project's own
gate and the tiers a change touches), `commands`, `flows`, `boundary` (the agent's safety box is what the config says, no model),
`sandbox` (the client enforces it: one short agent session, run only when something changed, when the run is given `sandbox`), `look` (a project with a UI says how to serve it, `[look] serve`) and `report`. Each
check goes on after a failure and the last step ends failed when any did, so the run's own result is the project's health.
A project adds a check or removes one in a flow of its own (`factory sdlc new doctor --from doctor`, then edit the steps:
a script block for "the database answers", or one of the factory's checks no shipped flow runs: `factory:skillcheck`
(`factory skillcheck . --strict`), `factory:specs` (`factory spec check`) and `factory:tasks` (`factory task check`)), and runs it on a schedule by a trigger of its own. `factory doctor` runs the
flow the project's `project.doctor` action runs (its binding in `actions.toml`, else the catalog's `doctor`) in a scratch worktree prepared as a run is (`--ref` checks a branch before it merges,
`--no-agent` leaves the sandbox probe out): the same steps the engine runs, one at a time, with a table in words at the end.

**A person's decision is the run's record.** When a human step is answered, the engine writes the outcome, who gave it
and when into the run log, where nothing in the worktree (a file, a checkbox, an agent) can change it. A later agent
or script step may `require` it: `"requires": {"approve": "approved"}` (an outcome, or a list of them; an earlier human
step) is checked when the step starts, and a step that has none, or another, fails there saying so; the latest answer
at that step counts, so a design sent back and approved again passes. A step is also given the outcome as an input
(`{"decision": "approve"}`, above). No project script reads a file to learn what a person decided, and a file that
shows the decision to people (a ticked box in a design) is a view of the record, never the record.
A requirement may name alternatives, any one of which meets it: `"requires": {"any": [{"approve-merge": "approved"},
{"checks": "merged"}]}`. An alternative may name a script step's word (one of its block's `outcomes`, as the step
reported it), and `factory sdlc check` checks each alternative's step and outcome. A step that touches a gated
resource needs every way to it to hold a person's decision, or a person's own act at the forge (the catalog's
`person_acts`: `merged`, a pull request they merged by hand, which stands for their yes).

**A decision is of a version of the work (`binds`).** A human step with `binds: "head"` records, with the outcome, the head
commit the run's work was at when it was given (the run log's outputs: what each step left). A step that `requires` it
checks that against the work now, and refuses to run on other work: `the decision at approve was given for the work at
2b1bf34b, and the work is now at b76edff6: it must be asked again`. So a flow that goes back (a failure, a retry) and
changes what a person approved cannot reach a merge or a deploy on that approval; it asks again. `binds: "none"` (the
catalog's default) leaves the decision standing whatever changed: a design's approval is for the design, which the
build is meant to change the code of. The catalog's `binds` lists what a decision can bind to; a new kind is one more.

**A person answers a decision in one of four ways** (the step's `outcomes`, each only where it applies):
- **Approve**, or **Approve with a note**: the run goes on, and every later agent step is told the note. An approval
  that carries one is not an approval as is, so it ends the trust streak. A step with `binds: "head"` takes no note:
  nothing changes the work after it.
- **Revise** (`revise`): the agent that wrote the work changes only what the person wrote, then the run goes on from
  where the step says and the person is asked again. It is offered only by a step whose `exits.revise` names a side
  step that `resume`s an earlier agent step; it needs a person and their words.
- **Ask for changes** (`changes`): the work goes back to an earlier step and through every step after it.
- **Reject** (`rejected`).

The service checks an answer by the same rule `flow.answer` records it by, before it starts any flow: an answer it
refuses leaves the run waiting.

**Every agent step returns its result** (`sfactory/agentresult.py`), in the engine, for every flow and project, through
the client's structured output (`[agent] result_args`): `done`, or `blocked` with the one question only a person can
answer. `done` goes on to the step's `after` checks. `blocked` is a wait like a human step's, with no step of its own: the
agent step stays open, the question is in the inbox (the one answer is `answered`, with the person's words as its note:
`factory engine flow answer RUN STEP answered --note "…"`), and the answer goes back to the same session, resumed by its
ID (a client that cannot resume starts fresh with the step's whole prompt and the answer). The step's note keeps what it
asked and was told. No result, or one that is not the schema's, is the contract's failure: the same session is asked
once more, then the step fails with the cause `contract` (`causes.CONTRACT`), which no block may report as an outcome.
A review gate is code around its lenses. The block's `before` action, `factory lenses --plan`, writes the run of the
review: the inputs, the lenses `factory lenses --changed` chooses, which of them run again and which are carried from
the last review (`lenses.plan_review`, from the run's record), in batches of `[review] lenses_at_once`, and each lens's
whole prompt. The agent only launches them, on its own model. Its `after` check, `factory lenses --check-lens`, fails
while a lens the plan runs has no valid answer file, launched or not, or while the work is not as the plan read it (HEAD
moved, or the worktree holds a change); like any failing check it goes back to the same session, once for each cause.
Then `factory lenses --report` builds `review.json` from the answers, each finding with a stable `id` (a digest of its
lenses, place and problem). The design review is the same code in design mode, by its block for every flow that has
it: `factory lenses --plan "$FACTORY_OUT" --design <the task's design>` plans the lenses the design's Files table calls
for, with the design file as their input; the agent launches them, runs `--report`, applies each finding to the design
with no research of its own, and marks it in `review.json` by its id (`applied`, and `why` when not). The report runs
once, the agent's: the after check (`factory task step review-kept`) builds it again in memory, keeping only those
marks, and fails when the kept one differs. `--check-lens` does not hold a design
review to an unmoved worktree, since it edits the design. In both modes what moved since the last review is counted
from the commit its last ok attempt left (the run's record), so a design review's own applied findings are not a move.
The merge question's Tests and CI view says, from the report, how
many of the gate's lenses reported and its findings by severity; the bar step renders the PR's block
(`review-gate.md`, `factory lenses --render`) from the report, for people, and no step parses it. A step's session runs its subagents in the foreground, so its turn, and with it the step,
cannot end while a lens still runs.
No wall time bounds an agent step: the client bounds its own requests, a call past the timeout it declared asks you
whether to stop the run or keep waiting (above), and you can stop a run. A question about a time budget that an earlier
build asked is still answered "continue or stop" (`factory engine flow answer RUN STEP continue`): continue goes on in
the same session; stop fails the step with the class `budget`. In a session (`/factory:run`) a step that is
blocked ends with `factory sdlc run end RUN STEP --result blocked --question "…"`; the answer
(`factory sdlc run answer RUN STEP answered --note "…"`) goes back to the same conversation or subagent. The time a
step waited for an answer is the person's, not the machine's: it is kept in the run log (a `waited` action of the
step) and the ruler counts it so; a question still waiting is counted to the window's end, and one never answered
before its step ended (a stop) is kept up to that end.

**Time lost, by class.** The ruler splits each task's machine time into value and time lost
(`flowstats.lost`), decided by code from the run log, the outputs record and the cause record, never by an agent.
Each attempt is given the first class that holds, so the classes add up: **failed** (it ended failed, interrupted or
stopped, by its class); **route** (a wrong route: an attempt failed or was sent back, the run went to another step,
and that step left the tree as it found it, or the sender then failed with the same cause; the round up to the
sender's next try); **noop** (the step said `idle`, or an agent attempt left the tree as it was and kept nothing new);
**repeated** (a step the task ran before, named by the sender of the round it ran in, with its cause). A person's time
is never lost. `Elapsed.repeated`, which the `repeated_percent` limit reads, still counts every repeated attempt.
Left out, since the record can't decide them without guessing: a wait whose event was already true when it began
(a wait's start and its event's time are not kept), a factory defect that a check reported as the change's, and an
agent's report rewritten in other words with nothing new. `factory sdlc ruler` prints the finding per flow and per
task ("6 min of 41 min lost: 3 min 53 s to a round sent back by bar (cause: …), 30 s no-op at docs"); its `--json`,
the engine's `/projects/{project}/ruler` and `/projects/{project}/limits` carry `lost`, `lost_parts` and `value`.
On the Desk a run's page opens with its finding and marks each lost attempt beside its step, and a flow's "Time and
rework" says where its runs lost time over the window; `/runs/{id}` and the flow read carry the same accounts.

**A revise step `resume`s the step that wrote the work.** `"resume": "design"` on an agent step (`side: true`, with an
`exits.ok` saying where the run goes on) makes it that step again: it takes the resumed step's `model`,
`inputs`, `makes`, `before` and `after` unless it sets its own, its instructions come after the
resumed step's, its earlier attempts are the resumed step's (so it is told the person's words, that step's
`previous.md` and what changed since), and the files it keeps count as that step's work (a later step and the decision
read the revised file). Its agent session is the one that wrote the work, resumed by its ID where the client can
(`[agent] session_args`, `resume_args`; the IDs are kept in the factory's state folder, never in the run log, the worktree
or `outputs/`), else a fresh one; the step's note says which. `factory sdlc check` refuses an `exits` key other than
`ok` on an agent step, a `resume` that is not an earlier agent step with the same block, a `resume` step that is not a
side step or has no `exits.ok`, and an `exits.revise` that names no `resume` step. A project's flow that skips the
resumed step keeps checking clean, without Revise there. The shipped flows' revise steps:

| Flow | Decision → revise step | resumes | goes on from |
|---|---|---|---|
| feature-delivery | approve → `revise-design` | design | report |
| feature-delivery, quick-change | approve-merge → `revise-merge` | build | gate (the review, the checks and the looks run again, and the approval binds the new head) |
| design-to-main | approve-merge → `revise-merge` | design | complete |
| quality-fix | approve → `revise-design` | design | report |
| incident, architecture-doc, release-notes | approve → `revise-write` | write | check |
| task-intake | approve → `revise-draft` | draft | check |

A human step's panel on the Flow page has a **Revise** section to turn it on or off and pick who revises and where the
run goes on, through the draft (`set-revise`), so nobody edits `exits` by hand.

**Discuss** is Revise done by the person with that agent, in a terminal: the Desk's Discuss (or `factory engine flow
discuss RUN`, run by the person, never by a flow step) opens the resumed session in the run's worktree, in a window of
this machine (`engine.toml` `discuss_in`; from another machine the Desk shows the command). The session has the same box
and deny list as an unattended step, the person answers its prompts, and it cannot answer the decision. When it ends,
the engine records what it changed as the answer `revise`, and the revise step commits it, with no agent session of its
own, and asks again; a session that changed nothing leaves the decision waiting. While a discussion is open, or has left
changes not yet recorded, the decision shows that in place of its answers, and the run is not answered or stopped under
it.

**A gate nothing requires is refused.** In a flow with a human step, a step that touches one of the catalog's
`gated_resources` (a `deploy`) after it must `require` one: `factory sdlc check` says so. Without it, the flow's order is
the only thing between a retry and the step.

**A failure has a class, set where it happens, and the class picks the remedy** (`sfactory/causes.py`; the class is never
read from a failure's words). `world`: the sandbox, a network, an agent that crashed, a test server: not the change.
`budget`: a person said stop to a step past a time budget an earlier build set. `contract`: the agent returned no result, or it was refused commands it needed (`[agent] on_denied = "fail"`, naming them: running it again changes nothing, so a person is asked at once). `change`: the change itself (a
check, a test, a file it had to make). A world failure is tried again after a pause and never goes back to earlier
work. The engine (Temporal) tries each activity once: an agent session that crashed, was stopped by a signal, hung or
lost its worker fails the step `world`, which waits the world's pause and runs again, going on in its own session; when
the machine slept through the lost session (the machine's own record of its sleep shows a sleep during the attempt, before the server gave the session up), the step ends interrupted instead, with no class, and runs again at once in its own session, going on from where it stopped (a client that cannot resume starts afresh with the step's whole prompt); a script step the world failed (or whose activity lost its heartbeat awake) waits the same pause and runs again, and one the machine slept through ends interrupted the same way. Either runs again once for each cause (below). The pause is the failure's own
`retry_after` (an ISO time a step's result file may give, a service's Retry-After) when that is later, else engine.toml
`world_pause_seconds` (60): how soon something outside the factory comes back can't be seen from here. It is the only
wait before a rerun; a person's or an event's wait is their own. A step has no time of its own; the engine knows a lost worker by its silence alone, past engine.toml `heartbeat_timeout_seconds` (180), the one bound on any step, while the run page shows a running step's last word and how long it has been quiet. The ruler counts failed runs by class (`factory sdlc ruler`); a run
that failed outside any step is the world's, and a step a person resumed keeps its class beside the mark
(`resumed:change`). The line's limits on the ruler's numbers, and the stop rule, are `[limits]` (docs/factory-toml.md). A script step that fails ends with an exit code. The codes in
its `transient_exits` (by default `[75]`, sysexits' "temporary failure": `causes.TEMPFAIL`, which the catalog's reader
gives `[defaults.script]`) mean the world failed, not the work
(a cancelled runner, a network, a busy service): the run records the class `world` and runs the *same step* again,
once for each cause, and never goes back to earlier work. A command a signal from outside stopped (hang-up, interrupt, kill or terminate: a shutdown, a
restart, a stop) is the world's too, whatever the step lists (`causes.stopped`: a negative code, or 128 plus the signal
from a shell); a command that crashed on a signal of its own (a segfault) is the work's. Any other code is the work's failure, and `on_fail` decides as before (`stop`, `continue`, or back
to an earlier step). `transient_exits` is a setting of the step, its block or the catalog's `[defaults.script]`, so a
project with a flaky dependency lists its code. A script says which it is by how it exits (`exit 75`), in any
language; the factory reads no output for it.

**Work runs again once for each cause.** No setting counts tries. A failure that runs work again (the world's, which
runs the same step; one `on_fail` sends back; a word `exits` routes to a step, failed or passed; a failing `after`
check, which goes back to the agent) is kept with its cause: its class and its words (the command's result file's
`cause` when it gives one, else the failed command, its exit code and the whole of what it printed, never a window
of its last lines, else the reason it failed), with what differs between two tries of one failure masked by one
function (a clock time, a temporary path, a random id, a memory address, a number on its own or with its unit:
`flow.normal`) and kept as a digest of fixed size, and the facts the step knows about it as they are, never masked (the result file's `facts`:
`{"against": "<commit>"}`). The state a step failed against is a fact, not words: `factory:landed` names the base the
lane put the change out against, and `factory:ci-checks` the head CI was red on, so a conflict with a main that moved
is another cause whatever its commit's characters. A cause the step did not
have before in the run runs the work again. A cause it already had asks you on the step itself (the Inbox, the Desk,
`factory sdlc run answer RUN STEP continue|stop`), naming both tries, their attempts and why: continue forgives that
cause and the run goes on as the failure routes; stop stops the run there. A step the machine slept through never
asks: each sleep is a new one. A run whose every try fails some new way goes on while the way round changes the work
(the ruler shows the machine time spent on repeated steps); when it comes back to an agent step that would read
exactly what that step's last attempt read (the same tree, by the outputs record, and each of its `inputs` the same:
an earlier step's kept file such as the author's answer the review gate judges, a source, a template) and nobody has
answered since, it asks you, once per such return: continue runs the step, stop stops the run. A failure whose
route (`on_fail`, `exits`) aims at the step is an input it has not read until its first return there, so that return
runs, as any changed input does; once read, the step has it: a new failure each round on unchanged work is still no
progress. Beyond that, the run's cost cap
(`limits.budget_usd`) and your Stop bound it.
A way back with no agent or human step on the way round (scripts alone; the world failing a script,
which runs it again) asks you each time round after the first, whatever the failure, and `factory sdlc check` warns of
one. With [support](#support) on for the project, that question is support's case (`run.again`), not a second item
in the Inbox: you are asked once, by the case. The retired counts (`on_fail.retries`, `transient_retries`,
`limits.check_retries`) and the retired time budgets (`budget_minutes`, `limits.budget_minutes`) still load;
`factory sdlc check` says each is no longer read.

**A script step may wait for an event.** A script block names the events its step may wait on (`waits =
["lane.landed", "lane.out"]`, the catalog's). Its command reads the state once; not yet, it writes what it waits for in
its result file (`{"summary": …, "waits": {"pr": "12"}}`: the data the event must hold) and exits 0, and the commands
after it wait too. The step stays open in the same attempt, and the run is held `event` (the run log's `await_event`): it
gives its run place back, its turn ends (the machine is not held), and its page and `factory engine status` say "waits
for lane.landed or lane.out on pr 12, since …"; a person can stop it. No time ends the wait. The engine reads the state
once more as soon as the wait is recorded, so an event that came before it is not missed, then waits for the `event`
signal: every event sent (`emit`: GitHub's, through the event reader; the factory's own, from a step's result) wakes each
run whose wait it matches, and the step runs again, reading anew; a signal twice only reads once more. Each wake's signal carries the event, its own time and the waiting step, so the run's workflow history keeps them; the run's page and the API's run read show them from there (`ops.run_woke`: a `woke` row of its actions, when the event happened by its source and how long after it the engine heard it, the wait's dead part). Whoever sends an
event owes it to the runs that wait: the lane's word on a change is owed by every landing pass until the run waiting on
it reads it (`lane.owed`), so one lost on its way is sent again. In a session, `exec` says what the step waits for, and
the session runs it again once it happened.

**A script step reports a named outcome, and its `exits` route it.** A script block declares the words its command may report (`outcomes = ["conflict"]`: plain lowercase words, never `ok`, `failed` or a cause of the run log's own). The command writes the word beside its summary in its result file (`$FACTORY_RESULT`: `{"summary": …, "outcome": "conflict"}`) and exits non-zero. When its commands failed, the block declares the word and the step's `exits` route it, the row stays `failed` with the word as its cause, and the run goes to `exits[word]`, once for each cause (above). Any other failure (no word, a word not declared or not routed here, a step that failed after its commands passed) is the work's, and `on_fail` takes it as before. A command that passes may report a word too: the row stays `ok` with the word as its cause, and the run goes to `exits[word]` (`"exits": {"idle": "end"}` ends a run that found nothing to do, ok), under the same rule. A flow whose first step needs no checkout and routes `idle` to the end decides at its trigger (`sdlc.trigger_read`; `factory sdlc check` names each such flow): when an event or a schedule asks for it, the engine runs that step's own commands first, and `idle` starts no run at all; work, another word or a read that failed records the run as any start, and the step runs in it. A person's start is always recorded. Every read at the trigger is kept in Temporal: each is one workflow execution, with how it ended in its search attribute `FactoryRead` (started, idle or refused) and what it said in its memo (engine/attributes.py). The flow's page, its API read (`trigger_read`, `trigger_reads`) and `factory engine get /projects/<p>/flows/<id>` show how often it looked over the page's window (none: every read Temporal still keeps, its `retention_days`), how many reads started a run and how many found nothing, with the last, counted in Temporal's visibility. An undeclared word, or one its step does not route, is ignored. `exits.ok` sends any other pass somewhere other than the next step. `factory sdlc check` refuses a word the block does not declare and a lap of steps that goes round when each passes, through a side step or a script's `exits.ok`, with no human step that always asks in it: a failure's way back ends at a cause seen before or a budget, and a person's answer is theirs, a pass is neither (a lap of a person's own routes is checked as before: not at all). `factory:landed` reports `conflict` when the lane put the change out because git could not merge it with the default branch (never on the forge's flag alone), `checks` when its candidate's checks stayed red, `rules` when it no longer passes the merge gate's rules, and `rollout` when the rollout that carries it failed. `feature-delivery` routes `conflict` to a short path (above): `sync` (Build's skill, on `sonnet`, after the factory's own catch-up merge, told why) resolves the open merge and nothing else, then the PR is pushed and named again, CI runs on it, and you are asked again, since the merge changed the head your yes was for, unless `factory:unasked` finds the resolution stayed within the conflicting lines (`[landing] ask_after_repair`, the default `beyond`): then your yes stands, recorded as automatic. The catch-up merge runs before the round's first agent step only, so no step after the round's push merges again, and a later agent step of a round sent back (a person's changes, a failure) does not see commits main gained after the round began. A round starts at a row that sends the run back: a failure the world caused (`world`), one the engine caused (`engine`), a step a person resumed (`resumed`), or one `on_fail: continue` goes past starts none, and an agent step skipped for its `when` has not begun one. `design-to-main` builds nothing, so it leaves the path out and a conflict goes back to Design. A project whose patch drops the PR steps or the landing wait, or replaces it with a block that does not report `conflict`, runs without the path, as before; `checks` goes back to the build, `rollout` ends the run (the lane holds and asks you: revert, or fix forward), anything else goes back to the build once.

**A human step may pass on an approval given before (`preapproved`).** `"preapproved": {"data": "design_preapproved",
"if_kept": {"from": "design-unasked", "file": "auto-ok.md"}}`: the step passes `approved` by itself, recorded as automatic, when the
run's data holds that name **and** the latest attempt of that earlier step kept the file with something in it. Both are needed: who
started the run said it may, and a rule agreed. The rule is code (`factory:design-unasked`): the design review keeps its typed
findings (`review.json`) and names the red flags of the triage's list the design has (`flags.json`); the rule keeps `auto-ok.md`
only when no blocking finding is left unapplied and no flag applies. It asks in every other case, and always once a person sent the work
back in that run. The Desk shows "Approved automatically". A patch turns it off with `"preapproved": null`.

**A step hands work over (`hands_over`).** A script block names the catalog's actions its step may start; the step writes them beside
its summary: `{"summary": "…", "starts": [{"action": "task.start", "subject": "12", "flow": "quick-change", "given": {}, "data": {},
"note": "why"}]}` (`subject` for an action on a target, `given` its inputs, `data` more run data, `note` what the new run's page
shows as why it started). Only the engine starts them, once the step is ok, through the same action service as a person's Start
(`engine/engine/handover.py`), as `factory` and never as a person, one level deeper in the chain. A start on a task that needs the
code takes a **run place**, as every start does: with the project's `[dispatch] max_parallel` or the machine's `max_parallel` used up
it waits its turn (a run that waits for a person, or for an event such as its landing, holds none; a step that merely needs no code keeps the place, so no run takes it halfway). One refused start leaves the others started and the step ok; its note says what happened to each.
A step run twice starts nothing twice. Nothing is handed over once the flow's schedule is paused, unless a person started the run.

**Fit for a simple task (`"simple": true`).** A flow that makes a small, plain change says so in its file, and dispatch may
offer it to a simple task besides the task kind's own flow, unless the project names the flows itself (`[dispatch] flows`).
The factory's `quick-change` says it; no flow is chosen by its name.

**One run at a time (`"coalesce": true`).** A flow that reads the state and acts on it, whatever started it, has one open run in a
project: any number of starts while it is open (events, its schedule, a person's) make it run once more when it ends. It needs a
`schedule:` trigger, which is its switch: while every schedule of it is paused, as a new one is, no event starts it, and turning it on
runs it at once. It acts on the project (no `on`), has no human step, and a failed run of it is started again, not resumed. Its runs
start at depth 0, so **`chain_depth` does not bound a loop through it: it must bound itself by what it reads**, as `dispatch` does by its
queue and by leaving a task alone once a run of it fails the way an earlier one in a row did.

**A run on a task that gives its place back says so.** The engine sends `run.waiting` when such a run begins to wait for a person and
`run.ended` when it ends, with `run`, `task`, `flow` and `result`; a run on the project or an environment sends neither.
News about a run is never lost: news the engine can't send now is owed, kept in its state, and sent first by the
next news it tells or the next event poll, under its own id, so a send that lands twice starts nothing twice.

**Sources:** `task` (what the run acts on and the event that started it; for a task, its fields, design file, ask and
comments), `diff` (what the run changed so far),
`commits-since-release`, `merged-prs-since-release` (needs `gh`), `repo-map` (folders, file counts by kind).

**Report templates** draw the page of the engine's facts about one piece of work (design: `docs/designs/308-reporting-to-the-principal`,
amended by `docs/designs/368-…`). A report is a JSON file per subject (`task-300`) that **only the engine writes**
(`sfactory/reports/model.py`: the contract and its one writer): the state, the stage, each step against what it usually takes, the
proof counts, the technical details and the runs on the subject. A template is **one self-contained HTML file** that draws itself
from `window.REPORT` with its own style and script. Which file draws a report is its **name**: the report's most urgent state
(`failed`), then its stage (`design`), then `default`; a project's file of the same name wins, and a file that fails the lint is
never used (the starter draws the page and says which file it skipped). The template runs in a locked frame
(`sfactory/reports/page.py`): no network, no storage, no forms, no way to reach the page around it, and the only thing it sends
the page is its height; nothing on the page acts. A template that reads `reportHost` (the door the first version had for answers)
or calls `postMessage` fails the lint and is skipped with a notice, so a project's copy of the old starter is replaced by the new
one until it is updated. `factory report show|render|check|template ...` look at a report and handle template files;
`template add|override` put a checked file in the project's reports folder for you to commit. There is no command that writes a
report: `factory report write` and `check --written` are gone.

**The engine keeps the report current, and the Desk only reads it.** After every change to a run (`activities/flows.py` `report_current`),
the engine writes the facts of that run into its subject's report (`reports/fill.py`): the state, the stage, the steps against their
usual (recorded as steps finish, per step: the median of the last twelve once there are three), the proof counts. There is one report
per subject *of a project* (`<outputs>/reports/<project>/<kind>-<key>.json`), so two projects with a task 300 never share one. A
report is a projection of the run record, so a file of another schema is not read and the next refresh replaces it (the list of runs
starts again at the run that refreshes it). Nothing is searched for or worked out when a page is opened: the Desk's
`/report?project=…&subject=task-300` and the API's `GET /projects/{project}/reports/{subject}` read that one file, and say so when
there is none yet (the engine's first run on the work makes it; a run in a developer's own session never passes through the engine,
so it has none). The Backlog's task panel and the Inbox link to a report only where the file is readable.

**The report before an approval** is a page, not a block of that file: `brief.html`, and `finding.txt`, what is asked in
one sentence. Feature delivery's design approval gets it from code, *Show the design* (block `factory:design-brief`,
`factory step design-brief`): the design's REVIEW.md as its author wrote it, what the person decides on first (what it
does, open questions, key decisions, promises that change), then the looks it will get; the sentence is "Approve the
design of task KEY" and REVIEW.md's "What This Does" sentence. A flow's own page that needs judgement to compose is the
step *Write the report* (block `factory:report`, skill `report`; the block carries what it makes and the check), a
visual page the agent designs from short guidelines and no template. The approval that follows lists the page in
`review.files`: the Inbox draws it in place under the ask, folds everything else and shows small answer buttons; the terminal brief prints the finding and the page's
path. The page is shown sandboxed (no script, nothing loaded from elsewhere; pictures kept beside it are inlined), and
`factory page check`, run after the step, sends back what would not draw (`sfactory/keptpage.py`). Any flow that wants to
present something to a person adds the same step. A step that leaves either file missing or empty fails. The merge
question's page is code's too: *Show the merge* (block `factory:merge-brief`, `factory step merge-brief`)
makes both files from what the run recorded (the checks on the commit asked about, the looks and their pictures, the
evals, the review gate's block), each in its own step's words, and says a record that is missing. No agent step may
come between the review and CI and a step that asks about the head (`binds: head`): the factory commits what an agent
step leaves, so the head asked about would be one nothing judged; `factory sdlc check` refuses such a flow
(`sdlc.unchecked_heads`, engineering rules §7). A project's
own copy of feature delivery that still asks for `brief.md` keeps working and shows as text; one with the old `after` hook
(`factory report check --written`) must delete it: the copy's `copied_from` drift mark says it is behind.

**Document templates** say what a document must contain, never where it lives. A template is Markdown:
- a paragraph before the first section says who it is for;
- each `##` heading is a section to answer, with guidance under it, and `(optional)` marks one that may say
  "Not applicable: why";
- `- [ ]` lines are boxes for the person who decides.

The factory ships ten (`plugins/factory/templates/`): release-notes, changelog, whats-new, architecture, readme,
design-doc, decision-record, design-review, pr-review and incident-report. A project's
`<dir>/templates/<name>.md` wins by name, or adds its own. `factory sdlc template override NAME` copies the
factory's with a marker naming the version it copied, so the Desk's Templates page can say when the factory's has
changed since. With `--pr` (and on the Desk) the copy is a PR opened by the engine's `settings.change` run.

**A settings change is a flow run.** The Desk's Tasks settings, CI settings, delivery policy and template override
check and preview the change, then start the catalog's `settings.change` action (inputs `kind`, `name`, `values`: the
fields as a JSON object). Its flow, `settings-change`, has one step, `factory:settings-change` (`factory step
settings-change`), that opens the change as one PR off the default branch on `<prefix>-<run id>`, so a retried step
opens no second PR. The kinds (`settings`, `tasks`, `ci`, `deploy-policy`, `verify`, `template`, `executors`,
`dispatch`, `support`, `limits`, `landing`, `practice`) live in `sfactory/settingskinds.py`: each takes fields, never a path, and
touches only its own files. A setting the Flows page writes (`flow.configure`, or `flow.attach` with a setting) is
written by its kind too (`config.WRITABLE_FACTS` names it).

**Reviewers, practices and rules, in every face.** A project's Review tab on the Desk, the API's `lenses`,
`practices` and `rules` reads, and `factory engine get lenses|practices|rules` show each reviewer that applies (its
triggers and where it comes from: the factory, a practice, the project's `[[lens]]`), each practice (whether it applies
here and why, its rules with the factory's fixed ones and the project's waivers marked, the project's addendum) and the
factory's rules. The `practice-set` action (`factory engine do practice-set name=<practice> addendum=...`, the form
under each practice) changes the project's addendum, waivers and all, as one PR through the `practice` kind, checked
as every run's reader checks it. The factory's rules are shown only: every project follows them, so they change by a
PR to the factory.

**Every project setting, in every face.** A project's Settings tab on the Desk, the API's `settings` read and
`settings-set` action, and `factory engine get settings` / `factory engine do settings-set` all show every setting of
`.factory.toml` as its default branch has it (its value in force, what the file says, its default) and change any
one-value setting by `<section>.<key>` through the `settings` kind: a list one item per line, an empty value back to
the default, a value that holds already left out. A table or an array of tables (`[[lens]]`, `[worktree.env]`,
`[ci.suites]`, …) is changed as its TOML, with its own header: it replaces the table wherever the file had it, an
empty field takes it out, and the reader every run uses checks it before the PR opens. CI's settings (its provider
too) and the delivery policy keep their own forms, which also change what follows from them.

**The line, in every face.** A project's Line tab on the Desk draws the API's `limits`, `landing`, `places` and `ruler`
reads (also `factory engine get`): whether the line is over a limit and so dispatch starts only a fix to it, the lane
onto the default branch and why it holds, who holds the run places and who waits in their turn, and the ruler over a
window with the settings changes that landed in it. The `causes` read gives the classes a failed step records and
what each means.

**Ready-made steps:**
- `factory:fill-template` (agent, the `fill-template` skill, takes `template`): writes the document from its sources,
  into its kept file (its `makes`), or at the repo path its `write_to` input gives (kept by the factory as committed,
  when its `makes` names that file).
- `factory:check-doc` (script, `factory doc check`, takes `document` and `template`): fails on each unanswered
  section and names it.

On the Desk, a block's panel has an Inputs part: each input picked from lists (files earlier steps make, templates,
sources), saved through the draft. A project's Templates page lists every template with whose file is used, a
preview, and Override as a PR.

**Every key of a step and a flow has a face.** Besides the fields with words of their own, a step's panel and the
flow's settings have *Every other setting*: each other key its kind takes (`exits`, `when`, `requires`, `side`, `env`,
`transient_exits`, `shows`, `binds`, `preapproved`, `resume`, …) and each other key of the flow (`name`,
`description`, `triggers`, `starts_at`, `coalesce`, `simple`), as the flow file writes it: JSON or plain text,
empty for its default. They go into the draft like any change, through the same `draft-add` action the API and the
CLI use, and are checked as `factory sdlc check` checks them. A key no change sets says why (`flow.STEP_FIXED`,
`flow.FLOW_FIXED`: a step's id and block, the flow's steps and department), and a test keeps every key in one of those places. The
`blocks` read (`factory engine get blocks`) gives every block a step can be made of.

**Looking at a page is a step** (design: `docs/designs/374-…`). An agent's box cannot start a browser, so a criterion
such as "no sideways scroll at phone width, reads in both themes" is met by the script block `factory:look` (`factory look
DESIGN`), which runs outside the box. A design asks for it in a `## Looks` section holding one fenced `toml` block of
`[[look]]` tables (`id`, `page`, optional `widths`, `schemes`, `wait`, `settle_ms`) and cites `look:ID` in the
criterion; the project's `.factory.toml [look]` says how its app starts ([factory-toml.md](factory-toml.md#look)). The
step serves this checkout's app on a spare port (`$PORT`, with `FACTORY_LOOK=1`), drives a headless Chrome-family
browser over the DevTools Protocol (`sfactory/look/`: a `Driver` port, its conformance suite, the Chrome adapter) at
each page, width and scheme, and keeps in its folder:
- `looks/<id>-<width>-<scheme>.png`: the image, at most 8000 px tall, the most a model is sent in one image (a taller page is cut, and its line says where);
- `looks.json`: the commit the pages were served from and, per shot, its status, whether the browser applied the scheme,
  sideways overflow, console errors (their count, and what the first five said, each cut short), the page's height
  and the cut;
- `looks.md` (the step's `makes`): the verdict line and the commit, then one `look:ID` line per shot linking its image;
- `serve.log`: the app's output.

Exit 0 when every look is taken or the design declares none ("No looks declared"); 1 only when a page did not draw (it did
not load, answered no response or 400 and above, its `wait` selector never appeared, or it could not be measured), and
`on_fail` sends the run back to Build; 75 when it could not look at all (the app never answered, no
browser, the browser failed), the catalog's transient code, with no `looks.md`. Declared looks with an empty `[look]
serve` are exit 0: `looks.md` opens with "Not taken: no [look] serve" and lists each look with the criteria left
unverified; no image is taken, and only `looks.json` names the commit. How a page looks is evidence for the person, not
a failure: sideways overflow, console errors and whether the browser applied the colour scheme are facts on each line,
and whether the page reads is judged from its image. Feature delivery (and the flows that extend it) looks once, as
`look` after the review gate and the checks, so it sees the head the merge approval binds: the merge report states its `looks.md` and
shows the pictures, and the approval shows the file (after a conflict the lane found, the sync path reviews, checks and
looks again, so that approval shows the looks of the merged head). Complete reads no look:
it leaves a criterion citing `look:ID` unticked for the principal to judge at the merge approval. Every step that writes the design (the
design, its revision and its review: the `design-task` and `review-design` blocks' default `after`) runs `factory task
step scope`: the task's design is there, its looks block and citations hold (the rule `factory look --check` applies,
nothing about the project or the machine), and its `## Scope` holds. It judges from the run: a run on no task, or in
a project whose tasks live in no tracker, has no task's design and nothing to check, so a flow never turns it off. Then `factory task step
review-files` draws REVIEW.md's file lists from the design's Files table, so the person approving reads the files
the build will change and no agent's copy of them (`factory task review-files DESIGN` prints them). A citation is a
`look:ID` in an acceptance criterion; written anywhere else it cites nothing. After the design review `look-plan`
(`factory look --plan`) takes nothing and writes a `looks.md` saying which looks are planned, or that none can be taken
and what stays unverified; the design report states it and the design approval shows it. `factory machine setup` installs a browser (the
`chrome` tool; `factory look --browser` prints the one this machine drives).

## Delivery

Delivery is ready-made Scripts: mechanisms every project shares. Policy stays the project's: how its PRs merge, where
it deploys (its own Script block, `touches = "deploy"`) and what its documents say. Each reads its inputs and writes
its result, so its link shows on the run page.

| Block | What it does | Inputs |
|---|---|---|
| `factory:open-pr` (Open the PR) | pushes the run's branch and opens its PR on the default branch, or updates the open one. The body is rendered whole from what the run recorded (`delivery.pr_body`, its one writer): each step's result, its commits and files by kind, the `body` input, the run's subject as a PR names it ("Part of #12") and the tasks its steps filed; once the PR is open it is rendered again as each later step ends, to the run's end, the `body` input read as it stands then, so no step patches text in it. It refuses to push the default branch (every run has a branch of its own: Where a run executes) | `title`, `body` (text or a kept file, added below the record; a later round's file replaces the earlier), `branch`, `draft` |
| `factory:ci-checks` (Wait for the checks) | reads CI on the pull request's exact head (`factory pr checks`): passes when every check passed; fails when one is red, printing the failed jobs' log last so the step it goes back to reads what broke; re-runs a job the world ended once, and exits 75 when it ends again. Not known yet, it waits, holding nothing, for the next CI run to finish on the branch (`waits`: `ci.branch_passed`, `ci.branch_failed`); no time ends it. A head CI can never judge ends at once: docs-only passes, a closed pull request fails, no CI workflow on passes unless `[ci] gate` names a check that then never passes. Red checks run again `[landing] reruns` times (one by default) before they count, so one flaky test does not send the work back. Passed, it keeps `checks.md` naming the commit they passed on, for a report to cite. Holds, reviews and conflicts are the lane's | — |
| `factory:unasked` (Land without asking?) | whether the change lands without asking you again, by the project's `[landing]` rules (`factory pr unasked`): your yes stands when the branch gained only merges of the default branch resolved within the conflicting lines (`ask_after_repair`), or the flow is one of `unasked` (a clean review, green checks, no protected file). Keeps `yes.md`, which the merge approval's `preapproved` reads, and reports `unasked` so the report is skipped; else keeps nothing and you are asked | |
| `factory:queue` (Put it in the lane) | puts the pull request in the lane at its head (`factory pr queue`) and takes the hold label off: the yes it `requires` is its place in line | |
| `factory:landed` (Wait for the landing) | reads the lane's record of the pull request (`factory pr landed`); landed and its rollout final, it closes the run's task (`factory task step close`; a tracker that fails to close it exits 75, the world's, so the step runs again and never goes back to the build); put out, it reports `conflict`, `checks` (the failed jobs' log last) or `rules`, and `rollout` when its rollout failed; not yet, it waits for the lane's word on it (`waits`: `lane.landed`, `lane.out`), holding nothing; touches `deploy` | — |
| `factory:lane-look` (Look at the lane) | the landing flow's first step (`factory pr queued`): reports `idle` when the lane has nothing to do (no change waits, no landed change's rollout ended without the lane recording it, it holds nothing, no pull request is labelled for it by hand: a rollout not begun or still going waits for its own event), so the landing decides at its trigger: an event or a tick that finds the lane idle starts no run | |
| `factory:lane` (Land what is queued) | the landing flow's step that lands (`factory pr lane`), one pass: while a candidate's checks are not known it waits, holding nothing, for CI to finish on that commit (docs/designs/merge-gate.md) | — |
| `factory:check-commands` (Check the flows' commands) | every command every flow of the project runs directly can be found in this step's environment, naming the step that runs each one it cannot (`factory sdlc commands`) | |
| `factory:check-flows` (Check the flows) | every flow, block and hook is valid (`factory sdlc check`) | |
| `factory:check-sandbox` (Check the agent's safety box) | evaluates the sandbox probes from the config, no model: the settings the client would get are what the config asks, and the deny and allow rules refuse and permit what they must (`factory agent check`) | |
| `factory:probe-sandbox` (Probe the agent's safety box) | the agent session that proves the client enforces it, run only when the client, its version, the settings or the rules differ from what a session last proved (`factory agent probe --if-changed`) | `$FACTORY_DATA_MODEL` (default: the catalog's `cheap_model`) |
| `factory:check-look` (Check the app can be looked at) | a project with a UI (the `frontend` practice applies) has `[look] serve`, so a design's looks can be taken; one without a UI passes. Reads settings only (`factory look --ready`) | |
| `factory:health-report` (The health verdict) | says each earlier check of the run in words and ends failed when any did | |
| `factory:publish-release` (Publish the release) | waits for the run's PR to merge (`wait_minutes`, 45 by default), then creates the release on the default branch, or replaces the notes of the one that exists | `notes` (required), `tag` (else the run's data `tag`: `--data tag=v1.4.0` when it starts), `wait_minutes` |
| `factory:add-to-file` (Add to a file) | puts a kept file into a repo file, at the top (below its title and first paragraph) or the bottom; committed with the step; or into a folder (`into`, with or without its `/`), as `<date>-<the run's subject>.md` in it | `file` (required), `to` or `into`, `at` |
| `factory:machine` (Set up or leave this machine) | `factory machine setup` or `teardown` on the machine the run is on ([designs/machines.md](designs/machines.md)); runs in a session only, since it can remove the engine; `touches = "deploy"` | `direction` (required: setup or teardown), `parts` (space-separated; teardown: all it hosts when empty) |

`factory sdlc init` ends every flow it builds with Open the PR. The repo's own gate merges the PR: its CI, its
review, the tower or the principal. An agent may run `factory step open-pr` (with `--branch` and
`--body-file`), but never `publish-release`.

## Production blocks

Flows are how the systems are operated, production included. A flow changes production only through the factory's
production blocks, each acting on the run's environment through its deploy record with the same functions the
Production page's buttons use (`engine/production.py`), logged the same way, as the flow's run:

| Block | What it does | Inputs |
|---|---|---|
| `factory:production-pause` (Pause releases) | pauses releases into every instance, or the `instance` named: its deployer starts no rollout there until resumed; the app keeps serving | `reason`, `instance` |
| `factory:production-resume` (Resume releases) | resumes them; nothing paused is no failure | `instance` |
| `factory:production-request` (Release a version) | asks for a release (a commit or tag) wave by wave through the environment, as Release does: refused while it is paused or a rollout goes through it; its deployer still ships only merged code whose CI passed | `release` (required; `{"data": "release"}` for what the run was given) |
| `factory:production-facts` (Gather production facts) | only reads: keeps the environment's releases, health, pause and recent rollouts as `facts.md` | — |

Each of the first three declares `production` (what it does) and `touches = "production"`, runs no commands (the
engine runs it itself) and runs only in the engine; the spend switch doesn't hold it, as it is no agent step. **No
script changes production:** a project's block may neither declare `production` nor touch it, so the step that
changes production is always one of these, marked "Touches production" wherever it shows.

**The safety rule.** A production step runs only in a run a person started by hand (trigger `manual` from the Desk,
the CLI or a person's API token), or once a person approved a human step of the run. Each answer is recorded on its
step with who gave it and whether a person did: a self-approval (`asks: never`, a trusted step) and a script's
token are no person's yes, and an approval through a script's token is refused outright. The engine checks it when
the step runs (`flow.production_refusal`) and otherwise fails the step, saying why in its result; nothing is asked of
production. A production step acts at most once per attempt: it records that it is acting before it acts, and an
attempt run again after the engine stopped mid-step ends without acting again, saying to look at the Production
page first.

**Who counts as a person.** The trusted path for a person's approval is the Desk (signed in) or a person's API
token; the API's production actions (deploy, approve, roll back, pause, resume) and an approval refuse a script's
token. The CLI on the engine's machine, outside any flow, counts as a person too, so an agent session someone runs
by hand on that machine has that person's reach.

Inside a flow, two guards keep a step from answering a decision or changing production **by accident or by a prompt
injection**:
- `$FACTORY_FLOW_RUN` is set in every flow step: its commands, its `before`/`after` actions, its agent and its
  setup in the engine, and a decision's brief writer. While it is there at all (even empty), the CLIs refuse to
  answer a decision and to change production, and a run or an event the CLI starts is no person's.
- Every agent the factory runs is denied `factory engine flow answer`, `factory sdlc run answer`,
  `factory engine do answer`, `factory engine do production-*`, `factory engine do flow-*`, `env`, `printenv`,
  a bare `export` and its options (`export -n` un-exports; setting a variable, `export NAME=value`, runs), `unset`, any `factory engine` command naming support (`support`, `do support-close`, `act --action
  support.close`) and anything naming `FACTORY_FLOW_RUN`
  (`runner.FLOW_DENIED`, which also guards held pull requests and git plumbing), whatever a project's `[agent]`
  allows: a deny wins over an allow such as `Bash(factory *)`. The brief writer gets no Bash at all: it only reads
  and replies.

They are **not a security boundary**: steps run as the user on the engine's machine and aren't sandboxed, so code a
step writes and runs (a Makefile, a script) can get around them. `factory sdlc run answer` answers only a session's
run; an engine run's decision is answered on the Desk or with `factory engine flow answer`. `factory sdlc check` checks what
the files show: every trigger of a flow with a production step is on an environment, and when a schedule or an event
can start it, a human step that always asks comes before the production step.

**The incident flow** (`incident`, the factory's, on `on = "environment"`, offered by the action **Write up an
incident** on the Production page): Gather the production facts → Write the report (Fill a template
`incident-report`, from the facts and what started the run) → Check the report (every section of the template
answered; back to the writer once) → Approve the report → Hold releases
(`factory:production-pause`, only when the action's **Hold releases** is ticked: `"when": "hold_releases"`) → Add
the report to the repo (into the action's **Report folder**, `docs/incidents/` when blank) → Open the PR. It is bound
to no event. A project that wants it on production's events puts its own `incident` (same id: it replaces the
factory's) in `<dir>/processes/`, the factory's steps with more triggers; its approve step comes before the hold, so
`check` passes it:

```json
"triggers": [{"manual": true, "on": "environment"},
             {"event": "production.down", "on": "environment", "environments": ["production"]},
             {"event": "rollout.failed", "on": "environment"}]
```

The spend switch still decides whether such an event's run starts (it runs an agent); a person's run starts and
waits for it.

## What you see when you decide

A "You decide" step's `review` picks what the person sees before answering. Its keys:
- `set`: a starting set;
- `views`: views by id;
- `files`: kept files shown in full, `[{"from": step, "file": name}]`;
- `detail`: `short` or `everything`;
- `form`: a template's name.

Without `review`, `.factory.toml` `[review]` applies, then Quick look. `factory sdlc check` checks every name: a
file must be one an earlier step `makes`, and a form must resolve.

| Group | Views (made from) |
|---|---|
| The change | Summary (written), Mockup (kept pages and pictures), Scope (the files of the design's Files table: the project's rules among them, and those an open run or pull request also changes), Architecture (written), Stored data (schema files and their diff) |
| The code | Blast radius (files by kind and folder), Code diff (stat when short, the patch when everything), Tests and CI (tests changed, every check the run ran) |
| Judgement and money | Risks (written), Choices made (written), Cost (the run's tokens and cost per step) |

**Starting sets:**
- Quick look: Summary;
- Document review: Summary, everything;
- Design review: Summary, Documents, Mockup, Scope, Architecture, Choices, Risks;
- Code review: Summary, Blast radius, Code diff, Tests and CI, Stored data, Risks, Cost;
- Everything: every view.

The catalog owns both lists (`[views]`, `[review_sets]`); a project picks from them.

**The brief** is what a decision shows, built by `sfactory/brief.py`:
- fact views from the run's record;
- written views and the form's answers from one agent pass on the catalog's `cheap_model`, kept per head commit, so
  asking again costs nothing. It is given the change's patch and the run's kept files whole when they fit the model's
  window (the catalog's `[windows]`, one owner of each model's context and output), so it spends no turn reading them;
  what does not fit is given as its path and size, with the change's stat always inline;
- a view that doesn't apply says so.

Either executor keeps the brief when a run starts waiting, while its worktree is there (Where a run executes, above). Where it shows:
- `factory brief RUN` prints it;
- `factory inbox` lists every decision that waits, from sessions and the engine, each with its answer command;
- the Desk's decision page (`/decide`, linked from the overview) shows the same brief; a page under review is drawn at the top and
  the rest is folded;
- the run skill shows it before it asks.

A form's boxes are ticked before Approve:
- the Desk checks them on the server;
- the terminal takes `--ticked`;
- an unticked approval is refused, and the refusal names the boxes.

On the Flow page, a decision's panel has a "What you see" part to change it, through the draft.

## Starters

Ready-made flows a project copies with `factory sdlc new ID --from STARTER` (`factory sdlc starters` lists them),
then changes like any flow of its own:

| Starter | Steps |
|---|---|
| `release-notes` | Write the notes (Fill a template `release-notes`, from merged PRs and commits since the last tag) → Check the notes (back once) → Approve the notes (Document review, notes.md in full) → Add to the changelog (`CHANGELOG.md`, at the top) → Open the PR → Publish the release (once merged; the tag is the run's data `tag`) |
| `architecture-doc` | Write the architecture doc (Fill a template `architecture`, from the repo map, into `docs/architecture.md` and kept) → Check the doc (back once) → Approve the doc → Open the PR |
| `upgrade` | Plan the upgrade (code, `factory upgrade plan`: less what an open PR moves, each package's class from its advisories, bump and the `[upgrade] risky` glob, and this run's one PR; nothing left: the run ends without an agent) → Upgrade agent (reads the notes of the planned moves; one change on the run's branch, `pr.md`) → Is there an upgrade to land? (no: the run ends) → No deprecations in our code (back once) → Open the upgrade PR → Wait for the checks (red: back to the upgrade with the log, twice) |
| `skills-review` | Take the inventory (code: what loads, its tokens, what names each skill, skillcheck's findings) → Review the skills (the report; no file changed) → Approve the fixes (your notes leave groups out) → Apply the approved fixes → Is there a fix to land? (no: the run ends) → Open the PR → Wait for the checks (red: back to the fixes with the log) |
| `efficiency` | Find the patterns (code, `factory step efficiency-patterns`: the scan's findings grouped by owning department and detector, ranked by machine time at stake (its class of time lost beside it) then recurrence, $ shown but not ranked by, every one with time lost measured, each with its typical fix and its worst session's timeline; none: the run ends without an agent) → Efficiency agent (confirms each cause, states the exact fix, files PRs and `tasks.json`) → File the tasks the review kept |

Flows the factory ships to every project (no copy needed; patch them as above): `doctor`, `test-suite` and `deprecation-check` (Quality's, called by the others, below), `feature-delivery` (start → design →
design review → **you approve the design** → build → docs → complete → review gate → its bar (findings at it: back to build, once for each cause; the same findings again go on, open, to your merge approval) → PR opened held → wait for the checks (red: back to build with the log, once for each cause; the same cause again asks you) → the looks → the project's `evals` tier when the change touches its paths (tests that never run in CI; red: back to build with the log, once)
→ name the task → **you approve the merge** → put it in the lane → wait for the landing (the `landing` flow lands it, tested on the default branch as it is, then its rollout); put out of the lane, a conflict takes sync → reviewed, pushed, its checks waited for and named again → **you approve the merge again** (unless the `[landing]` rules say your yes stands: the repair stayed within the conflicting lines), and Build, docs and complete do not run again; red checks on its candidate go back to the build with the log; its stage skills, reviewers and
hold are the factory's, a project adds guidance and `[[lens]]`), `quality-fix`, `design-to-main`, `quick-change`, `incident`, `task-apply`, `move-tasks`, `settings-change`, and
`dispatch` (off until turned on from the Backlog: read the approved queue, which ends the run when nothing can start or nothing
changed → an agent judges the top tasks (level, red flags, and a simple task's quick flow), `factory:triage-tasks` →
check that, route the rest by their level (`dispatch.route`) and start; woken by an
approval, a task done and a run that ended or waits, with a check every 30 minutes behind them; settings:
[`[dispatch]`](factory-toml.md#dispatch)).

Each passes `factory sdlc check` in a fresh repo; a test runs each through every step with a stand-in agent. The
week's scenarios run the quick change end to end in the engine, from its start to its landing through the `landing`
flow, with a stand-in agent, forge and tracker (`engine/tests/test_scenarios.py`): a clean task; a blocked agent
answered; the world's failures tried again without a try; red checks back to the build
with the log; a flaky check passed on its re-run; a conflict in the lane resolved by the sync; two tasks landing one
after the other; and the run limit holding a third start.

## Support

A project that sets `[support] enabled` ([factory-toml.md](factory-toml.md#support-support)) has a support case for each
cause of trouble: a run that failed or is stuck, a paused schedule, a red CI, a pull request that conflicts or is behind,
production that went down, or a signal of the project's own. The rules are a runtime module
(`runtime/factory_runtime/support`, [designs/modules.md](designs/modules.md)); the engine composes it
(`engine/engine/support`). Which kinds and operations the factory has, the events that raise and clear each kind and
when each operation fits, is data, `plugins/factory/sfactory/support.toml`: the engine's `catalog.py` is built from it,
and `factory sdlc check` and a settings change check a project's `[support]` against it.

- **In:** every event passes `emit`; one that raises or clears a case starts a `SupportSignal` workflow, which writes it
  into the case log once per event. A failure on a branch an open run owns is recorded and left to that run.
- **What starts:** the project's `support` feed sweeps the cases and emits `support.due` for the next one, within
  `max_handling` and only with the spend switch on. A start that is refused (a spend cap, a slot, a start check) stops
  the case with that reason, so it is not woken again without end.

| Flow | Runs | Does |
|------|------|------|
| `support` | no model, no checkout | does the known operation, or asks you |
| `support-diagnose` | two read-only agents | triages, then does the operation chosen, or finds the cause and files a task that waits for you |
| `support-sync` | a checkout, an agent on a conflict | merges the default branch into a `factory/…` branch, runs the gate, pushes (tried again once origin has it, it stands) |
| `support-close` | no model | closes one case with your reason (the action `support.close`) |

- **A run that fails the same way again** waits on whether it goes on (above) and raises `run.again`, the case a
  failed run raises: "resume the run" answers its step `continue`, and your "leave it" (or the case closing any other
  way) answers `stop`. While support takes the run, the Inbox lists the case's question, not the step's; with support
  off, or for support's own flows, the step's question is yours. Support's own flows are the ones it names: its case
  flows (`support.toml` `[flows]`, a project's `[support.flows]`), every flow an operation starts (an operation's `flow`)
  and every `support.*` action's flow in the catalog; it takes no signal or question of any of them.
- **How far it goes** (D-61): the known operation once a round (the case is the cause: its coming back is the next
  rung), one diagnosis, then you. A clear signal closes a case; an
  operation that ran never does by itself. The same cause within `reopen_hours` is the same case, with what was tried.
- **Where you see it:** the Inbox's "Open support cases" and "What support may do", `GET
  /api/v1/projects/{project}/support`, and `factory engine support list | show CASE | operations | close CASE --reason R
  | report --key K --title T`.
- **Your own:** `[support.flows]` gives a kind another flow; `[[support.signal]]` and `[[support.operation]]` add a
  trouble and what may be done about it. No factory code changes.

## The library

The factory's flows (`plugins/factory/sdlc/{flows,processes}`) are one library, read the same on every laptop and in
CI. The action flows are in every project already; a starter is in a project once it is attached. Attaching writes
the one-line reference `.factory/processes/<id>.json` = `{"extends": "factory:<id>"}` (it follows the library); the
editor's patch makes it "changed"; a whole file under a library id is the project's own copy. Any other id is that
project's own flow, and only that project can have it. A flow's `department` (an org id; none, or one the org lacks,
reads "No department") is the library's for a library id, changed by a PR to the factory: a patch or copy that sets
another is ignored and `sdlc check` warns (`flowlib.department`, the one owner).

Attaching, detaching and setting what a flow needs are catalog actions (`flow.attach`, `flow.detach`,
`flow.configure`), each a light run of `flow-apply`: one step, `factory flows step`, opens one PR on the branch
`factory/flows/<verb>/<id>/<run id>` (a second try answers that PR). A project with an open attach or detach PR of
the flow is refused until it merges or closes. What a form may write is `config.WRITABLE_FACTS` (`verify`,
`ci.gate`); anything else is shown read only. The Desk's Flows page lists every flow by department and applies a
picker's ticks as one run per project; `GET /api/v1/flows` reads the same catalogue (`sfactory/flowlib.py`).

One flow's page on the Flows page (`/flows/one?id=…`, a project's own flow with `&home=…`) is the flow page in the
**base scope**: the same body, step panels and sections as a project's flow page (`pages.flow_body`, `pages._panel`),
given a `FlowView` attributed to no project (`ops.base_flow_view`). A library flow is read from the library alone
(`flow.at_library`: the factory's catalog, blocks and shipped flows, no project's guidance, tools, review defaults,
patches or run log); a project's own flow at its home's merged commit. What only a project has (spend, runs, access,
the last output, trust) is one section, "Depends on the project", that links the step in each project that has the
flow. `GET /api/v1/flows/{id}` (`?home=` for a project's own) answers the same view.

**Write access later.** The base scope is read only today, which is its first state, not another page. The service
decides whether a scope may be changed and says so on the view (`FlowView.editable`, false for the base);
`pages.can_edit` is the face's one reader of it, and `flow_body` passes the form token on only when it is true, so
every section's form appears with no page, panel or assembler change. The forms already post the project and the
flow to `/confirm`, whose action runs a flow and previews with `ops.change_preview`; they will add the scope: in the
base scope the action opens a pull request to the library (the factory repo's shipped flow) and lands through the
factory's gate; in a project's scope it is, as now, that project's patch (`changed`), or its own copy (`copy`) when
the person wants to diverge. The action re-checks the right; the face never does. A base-scope draft needs a key of
its own beside the per-project draft (`draft_ops`): that and the library pull request are the follow-up's to design.

### A step that runs a flow

`{"id": "land", "block": "factory:flow", "flow": "land-change"}`: the called flow's steps run inside the caller's
run (same worktree, branch, budget and run log). The project's flow of that id runs, else the library's.
`sfactory/callflow.py` is the one place a call becomes steps; everything that reads a flow's steps reads its result.

- A called step's id is `<call step>.<its id>`; an authored id never holds a dot. Its references (`on_fail.back_to`,
  `exits`, `requires`, `inputs.from`/`decision`, `review.files.from`) get the same prefix; naming the call step means
  its first step.
- `end` inside a called flow ends the run; going on past its last step is the caller's next step.
- On the call step: `stage`, `description`, `when` (skips every called step; refused if one has its own),
  `requires` (added to every called step) and `side` (every called step is on the side path; refused when the
  called flow has a parallel group). No call inside a
  parallel group.
- Also on the call step: `on_fail`, where a failure of the called flow goes (`{"back_to": a step of the caller}`): it is given to each script step of the called flow that states none itself; and `exits`, only
  `{"ok": STEP}`, where the run goes once the called flow passes (it must end in a script step with no `exits`).
- A call of a flow with one step names that step by the call's `description`.
- The called flow must take what the caller acts on, or act on the project (then any flow may call it), its blocks must run where the caller runs, a call may not lead
  back to itself (so the flows that exist bound how deep calls nest). Its `triggers`, `limits`, `department` and
  `parallel` are ignored in a call.
- A decision's trust belongs to the flow that defines the step; a called step is changed in the called flow.

### The full test suite is a flow

`test-suite` (Quality) is one step, the project's `[verify]` gate with every tier, and `deprecation-check` is one
step, `[upgrade] deprecation_check`. They are flows of their own, run by hand or called by a flow: a call shows as a
step with its time and result, a project changes them once for every caller, and a call is added or removed like any
step (on the Desk, or with `patch.skip`).

- **CI is the one full test run.** No delivery flow runs the suite on the machine: `feature-delivery`, `quick-change`
  and `upgrade` open their pull request held once the work is built and reviewed, and wait for the checks on its head
  (`factory:ci-checks`, `factory pr checks`). Red checks go back to the build with the failed jobs' log at the end of
  the step's output, once for each cause (`on_fail`); the same red again asks you on the step. A
  job the world ended is re-run once, then the step exits 75 and runs again, never the work before it; red checks run
  again once first, and count when they fail on their own re-run. Each kind has its own once, read from the CI
  system's own record (a run on attempt 2 or more, and how the attempt it ran again had ended), so by hand and in a flow
  alike. Until CI has a verdict the step waits for the next
  CI run on the branch to finish (`ci.branch_*`, heard on the pull request's own event stream within seconds, the event
  reader's poll the net), or for the pull request to close, holding no run place and no machine. In the build's flows
  every step that writes the work comes before the review and the checks, and a resolved conflict goes through both
  again, so you are asked to merge only a head that passed review and CI as it is; `checks.md` names that commit for the report. The lane later tests the change on the default branch as it is, on
  the exact commit it lands.
- `factory:changed-since` asks whether the run's branch differs from the default branch, which is how an upgrade with
  nothing to land ends; with the input `step`, whether that step changed files since the flow's tests last passed (for
  a flow of a project's own that calls the suite again after a review).
- A failed command's full output is kept as `log.txt` in the step's output folder, and the step it sends back is told
  where.
- An agent step may not run the full suite, unattended or in a chat that has the step open: the plugin's guard hook
  refuses it (`sfactory/suite.py` says what counts) and the agent runs the tests it names. An ordinary chat runs what it
  likes. A chat left with a step open is freed by `factory sdlc run stop RUN`.
- An unattended agent step cannot change what lands: the guard refuses the lane's whole CLI (`factory pr`, every
  subcommand, a new one included) and the forge's writes to a pull request (`gh pr merge`, `ready`, `edit`, `close`,
  `reopen`, `create`, `revert`, `update-branch`; `guard.PR_WRITES`). The flow's script steps land (`queue`, `landed`,
  `lane`); an agent opens its run's pull request with `factory step open-pr`, which opens it held.
- A block with `needs_after` (one block or a list) leaves work other blocks take up: `factory:upgrade` needs a later
  `factory:task-file` and `factory:open-pr`, `factory:efficiency` a later `factory:task-file`. A flow without one gets
  a warning from `factory sdlc check` and does not start, so no change is prepared and no kept task is left unfiled.

## Who checks what

`factory sdlc check` owns the factory's meaning: blocks, settings and triggers, and is what a product's CI runs. The engine reads only what `check` accepts, from the default branch.
