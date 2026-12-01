# SDLC reference: blocks, processes, gates

How a project's SDLC is written down (design: [designs/sdlc.md](designs/sdlc.md)). Everything is data and every
layer is configurable; none of it names a project. `factory sdlc check` validates a project against all of it, and
the factory's tests validate the factory's own layers.

| Layer | Where | Referenced as | Changed by |
|-------|-------|---------------|-----------|
| Catalog | `plugins/factory/sdlc/catalog.toml` | — | a PR to the factory |
| Factory blocks | `plugins/factory/sdlc/blocks/<id>.toml` | `factory:<id>` | a PR to the factory |
| Templates | `plugins/factory/sdlc/processes/<id>.json` | `factory sdlc new P --from <id>` | a PR to the factory |
| Project settings | `.factory.toml` `[sdlc]` | — | a PR to the repo |
| Project skills | `<skills dir>/<name>/SKILL.md` | `skill:<name>` | a PR to the repo (the skill is the block) |
| Project blocks | `<dir>/blocks/<id>.toml` | `repo:<id>` | a PR to the repo; only for defaults of its own on top of a skill |
| Project processes | `<dir>/processes/<id>.json` | the file name | the Desk's publish (a PR) or `factory sdlc new` |
| Project gates | `<dir>/gates.json` | — | the Desk's publish (a PR) |

`<dir>` is `[sdlc] dir`, `.factory` by default. The engine and CI read these files from the default branch, so a
PR can't loosen the rules that judge it (D-14).

## Commands

```sh
factory sdlc check                       # validate the project's blocks, processes and gates; exit 1 on a problem
factory sdlc blocks [--json]             # every block the project can use, with its status
factory sdlc block REF [--json]          # one block's card: what it does, inputs, outputs, events, needs, where used
factory sdlc show PROCESS [--json]       # a process with each step's settings resolved, and where each came from
factory sdlc templates                   # the factory's template processes
factory sdlc new PROCESS --from TEMPLATE # copy a template into <dir>/processes/ (validated; never overwrites)
factory sdlc init --steps a,b:opus,approve,verify [--process ID] [--name N] [--pr]   # a flow from the repo's own skills
factory sdlc diff BASE [HEAD] [--json] [--require settings]   # settings only, or what runs (exit 1 past --require)
factory sdlc plan PROCESS [--json]       # the steps in the order they run, and how each runs (conversation, subagent, exec, ask)
factory sdlc show PROCESS --spend [--since 30d] [--json]   # tokens and cost per step (plan vs billed), runs and sessions
factory sdlc set PROCESS STEP KEY=VALUE [--pr]             # one setting, through the one writer; --pr: as a PR off the default branch
factory sdlc run start PROCESS [--task ID] [--billing plan|billed]   # a run in this session, of the process as merged
factory sdlc run next|status|stop RUN                     # what comes next; the run as recorded; end it
factory sdlc run begin|end RUN STEP …                     # an agent step: its before / after actions run here
factory sdlc run exec RUN STEP                            # a check or command step: its commands run here
factory sdlc run answer RUN STEP OUTCOME                  # a human step's answer, which picks its exit
```

`init` writes `.factory.toml` when missing and the process, through the one writer (each skill is a step as it
is, `skill:<name>`: no block file restates it); with `--pr` it does that on a branch off the default branch and opens a PR. Steps are the
repo's skills in order; `skill:model` gives a step its own context on that model; `approve` is a person's decision
(changes go back to the first step) and `verify` the repo's `[verify]` commands (a failure goes back to the agent
step before it). The Desk's **Add a flow…** page is the same, with a preview before the PR.

`diff` says what a change does to the SDLC (F-62). **settings**: only a step's `model`, `budget_minutes`,
`timeout_hours` or `description`, a flow's `name` or `description`, a block's `name` or `does`; the flow runs the same
commands in the same order behind the same people. **runs**: anything else in the SDLC folder (commands, scripts,
`before`/`after`, steps or their order, triggers, `asks`, autonomy, tools, gates, a block's commands), reviewed as
code. **outside**: a file outside the folder. A product's CI runs `factory sdlc check` and gates a light path on
`factory sdlc diff origin/<default> --require settings`.

**In the engine** (`runs_in` has `engine`), a flow runs unattended as `FlowWorkflow` (engine/workflows/flow.py): the same
plan, state machine, actions and run log, in a fresh worktree of the default branch, each agent step its own session
on its model (`[agent] model_args`). It starts by hand (`factory engine flow run --repo R --process P --task T`), on a
`schedule:` trigger (a Temporal Schedule, created paused until the flow has run once by hand) or on an `event:`
trigger (`factory engine emit EVENT`, an event step, or the event reader). A human step makes the run wait in the
inbox (`factory engine inbox`, the Desk's Waiting for you) and ends the workflow; the answer (`factory engine flow
answer RUN STEP OUTCOME`, or one click on the Desk) continues it. `limits.budget_usd` caps what a run may spend; the
spend switch and the hard budgets stop a run before it starts. An agent session that times out while the machine
slept ends the run `interrupted` (no verdict on the step: it neither fails nor counts). A run that had an agent step
delivers its report once at the end (`[report] with`). After three failed engine runs of a flow in a row, its
schedules pause with a note; a person looks, then resumes them (the Desk's Needs you, or `factory engine resume
--repo R --flow P`; `pause` likewise). A schedule starts paused until the flow has run once by hand (**Run once
now…** on the Desk). The factory's templates `upgrade`, `efficiency` and `skills-review` are such one-step flows
(`factory sdlc new P --from upgrade`). These are what a standing team does, so a team is a
one-step flow on a schedule (D-10).

**Events from GitHub.** While some flow listens for `pr.opened`, `pr.merged`, `ci.failed`, `ci.passed`,
`issue.opened` or `issue.labeled`, the engine reads them every two minutes with `gh` (the schedule `events/poll`;
`sfactory/events.py`): each event once (`pr.merged:#12`), the first read of a repo only taking stock, and only names,
numbers, branches, titles and links read. Each starts every flow listening for it in that repo, with its data
(`pr`, `branch`, `title`, `url`; `workflow`, `commit` for CI; `issue`, `label`).

**ASK or AUTO (D-7).** A human step with `asks: until-trusted` asks until the principal trusts it: the inbox shows how
many times in a row it was approved as is, and from the catalog's `trust_after` (10) offers **Trust it**, a PR adding
`trusted_since: YYYY-MM-DD` to the step (reviewed as code: it changes who is asked). A trusted step approves itself;
the run log marks that, so a self-approval never counts toward the streak.

**A miss takes trust away (D-8).** A run that ends failed, or with a person's change or rejection later on, after a
trusted step approved itself, takes that step's trust away at once: it asks again from its next run, and the inbox
and its block on the Desk say why. **Stop trusting** on the block (or `factory engine flow untrust --repo R --process
P STEP`) does the same by hand. A run stopped by hand or by its cost cap is not a miss. The streak starts again after
the loss; trust comes back through a new `trusted_since` later than it.

`/factory:run PROCESS --task ID` drives a run with these commands (the session executor). Each `run` command prints
JSON with the step it did and `next`, and exits 1 when a step or a blocking action failed or the request was refused
(a step that isn't the run's next). Runs are recorded in `runs.db` in the factory's state folder (`sfactory/runlog.py`:
steps with their attempts, models and results; each action's exit code and time, never its output), which
`show --spend` joins with the usage store: a turn inside a recorded run belongs to the step open at its time, billed
as the run says; any other turn belongs to the step whose skill is its stage; turns in the same sessions that match
no step are shown as "outside any step".

## `.factory.toml` [sdlc]

```toml
[sdlc]
dir = ".factory"                 # the project's folder: processes/, gates.json, blocks/
skills_dirs = [".claude/skills"] # where a repo agent's `skill` lives (<dir>/<skill>/SKILL.md)
extra_models = []                # model aliases beyond the catalog's
extra_events = []                # event names this repo's sources deliver, beyond the catalog's
```

## The catalog

The vocabularies every other layer uses:

| Key | Holds |
|-----|-------|
| `models` | model tier aliases an agent may name (F-41 maps them to real models) |
| `autonomy` | the autonomy ladder, least to most (`read`, `edit`, `pr`); an agent never merges |
| `asks` | how a human step or gate asks: `always`, `until-trusted`, `when` (with `ask_when`), `never` |
| `executors` | where a process may run: `session`, `engine`, `ci` |
| `human_outcomes` | a human step's exits |
| `input_types` | what a click asks for |
| `trust_after`, `max_retries`, `chain_depth` | defaults and limits |
| `[outputs]` | each output an agent may return, and the least autonomy that may return it |
| `[tools]`, `[resources]`, `[events]` | the tools agents may use, what gates guard, the events the factory delivers |
| `[defaults.<kind>]` | settings a step takes when neither it nor its block sets them |
| `[[default_gates]]` | a project's gates until its `gates.json` says otherwise |
| `[[floors]]` | always-ask rules no project can change (D-11): `id`, `on`, `reason`, `paths` (globs, `{dir}` = the project's folder), `first` |

## Blocks

A block is one kind of thing a step can do. Its file name is its id.

```toml
kind = "agent"                   # agent | check | command | human | event
name = "Upgrade agent"
does = "One paragraph in plain words."
status = "available"             # or "planned", with task = "F-…"
skill = "upgrade"                # agent: the skill it runs
run = ["skillcheck . --strict"]  # check / command: its commands …
run_from = "verify"              # … or the .factory.toml setting that holds them
inputs = ["the repo's manifests"]
outputs = { pr = 3, task = 20 }  # what it may return, and the most per run
emits = ["upgrade.risky_found"]
runs_in = ["engine", "session"]
needs = ["verify"]               # .factory.toml settings that must be set
tools = ["github-read", "github-write"]
touches = "deploy"               # a resource; its steps pass that resource's gates
[defaults]                       # the kind's settings (below)
model = "sonnet"
autonomy = "pr"
```

## Processes

```json
{
  "name": "Upgrade",
  "description": "…",
  "template": "upgrade",
  "runs_in": ["engine", "session"],
  "triggers": [{"schedule": "0 6 * * 1"}, {"event": "pr.merged"}, {"manual": {"inputs": {"task": "task"}}}],
  "limits": {"concurrent": 1, "budget_minutes": 120},
  "stages": [{"name": "Upgrade", "steps": ["upgrade"]}],
  "steps": [{"id": "upgrade", "type": "agent", "block": "factory:upgrade", "model": "opus"}]
}
```

- **Triggers:** exactly one of `event` (a catalog event, an `[sdlc] extra_events` name, or one a process emits),
  `schedule` (five numeric cron fields, in the engine's time zone) or `manual` (with typed `inputs`).
- **Stages** list every top-level step once, in the order of `steps`.
- **Steps:** each has `id`, `type` (the block's kind, or `parallel`), `block` and, optionally, `description`. A
  `parallel` step groups two or more `steps`; both executors run them one after another today (running them at once
  is layer 1 of the roadmap, F-26). No `condition` key yet: `check` refuses one until an executor evaluates it.
- **Event runs** keep the event, its data (names, numbers, branches, links) and their depth in a chain of flows
  starting each other; an agent step's prompt says what started the run, and an event step starts the next flows one
  level deeper, up to the catalog's `chain_depth`.
- **Settings per kind:**

| Kind | Settings |
|------|----------|
| agent | `model`, `autonomy` (at most the project's cap; enough for each output), `budget_minutes`, `instructions`, `tools` (a subset of its block's), `outputs` (a subset of its block's, at most its caps), `fresh_context`, `before`, `after` |
| check | `blocking`, `on_fail` (`back_to` an earlier step, `retries` up to the catalog's `max_retries`) |
| command | `env` (required when its block touches `deploy`), `on_fail` |
| human | `asks`, `ask_when`, `shows`, `exits` (outcome to a step id, `next` or `end`), `timeout_hours` |
| event | `event` (required) |

**`before` and `after`** are deterministic actions an agent step runs around its agent, in the repo's root, in
order: each `{"run": "a command"}` or `{"script": "path/in/repo", "args": […]}`, with an optional `name`,
`blocking` (default true: a failure fails the step; `after` runs only when the agent succeeded) and
`timeout_seconds` (default 600). They see `$FACTORY_RUN`, `$FACTORY_PROCESS`, `$FACTORY_STEP`, `$FACTORY_PHASE`,
`$FACTORY_TASK` and `$FACTORY_ATTEMPT`. A script must exist in the repo and be executable.

**`model` takes effect.** In a session, an agent step with `fresh_context` runs as a subagent on its own model; one
without runs in the conversation on its model, so `check` refuses a `model` there when the process may run in a
session.

A step's value wins over its block's default, which wins over the catalog's `[defaults.<kind>]`. `factory sdlc show`
says which one each value came from.

Processes that start each other through events in a loop are reported as a warning; the engine stops such a chain
at the catalog's `chain_depth`.

## Gates

```json
{
  "autonomy_cap": "pr",
  "gates": [
    {"id": "merge", "name": "Merge", "on": "merge", "requires": ["factory / gate"], "asks": "until-trusted",
     "trust_after": 10, "trusted_since": "2026-12-01"},
    {"id": "production", "name": "Production deploy", "on": "deploy", "env": "production", "asks": "always"}
  ]
}
```

Without the file, the catalog's `default_gates` apply and the cap is the top of the ladder. `trusted_since` belongs
only to a gate that asks `until-trusted` (D-7). A gate can't take a floor's id.

## Who checks what

`factory sdlc check` owns the factory's meaning: blocks, settings, triggers, outputs, autonomy and gates, and is
what a product's CI runs. The engine reads only what `check` accepts, from the default branch.
