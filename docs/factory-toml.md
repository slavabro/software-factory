# `.factory.toml` reference

A repo opts into the factory with a `.factory.toml` at its root. Every key is optional; the defaults suit a plain
repo with `make ci`. `factory config` prints the resolved result.

A project is its repository: its id is read from the checkout's `origin` remote (`owner/repo` on GitHub,
`host/group/repo` elsewhere; `local/<folder>` without a remote), the same on every machine, and names its runs, logs,
schedules, costs and Desk pages (docs/designs/fleet.md). There is no key for it.

```toml
[repo]
default_branch = "main"

[verify]
commands = ["make ci"]        # proves the code still works: the full test suite flow and the doctor run it. State it: a flow whose block
                              # needs it (the doctor's gate, the test-suite flow) refuses to start here until the file says so

# The tests that go with each path: a tier runs when a change touches a path it declares, not for every change. `when` globs
# match the whole repo-relative path of what the run changed against the default branch (`common/**`, `**/*.sql`); a path
# no tier declares runs every tier, so nothing goes untested for want of a declaration (`commands = []` declares paths
# that need only the gate above). The tier's commands run after the gate's, in the same step. A step may ask for every
# tier whatever changed (the input `tiers: all`: the full test suite and the health check's gate do). A step may instead
# name tiers (`tiers: evals`, the block `factory:tiers`): it runs only those, each when the change touches its own `when`,
# and not the gate. The delivery flows' `evals` step names `evals`: a tier for tests that run on this machine and never in
# CI (a real agent's evals, paid calls); its command refuses to spend where CI is set. A project with no such tier, or a
# change that touches none of its paths, passes that step at once. Such a step keeps each command's whole output
# (`output-<n>.txt`) and `tiers.md`, the view of them the merge report reads: which tiers ran, each command's end and
# file, a failed one's first failure and last line, or why none ran. A tier may declare `result`: the file its commands
# write in the step's folder ($FACTORY_OUT), its typed result, kept whole; `tiers.md` shows every case of it (the shape
# `claude plugin eval --output-dir` writes, `aggregate-result.json`). A tier that ran without writing it fails the step.
# Each kept file opens from the run's page on the Desk, and reads as text through the API's `kept` read
# (`factory engine get /runs/<run>/kept/<seq> name=tiers.md`; offset= and limit= read it a page at a time). Its
# case table lists the cases that missed first, and every case.
[[verify.tier]]
name = "temporal"
when = ["common/**", "workflows/**", "tests/temporal/**"]
commands = ["make test-temporal"]
# result = "aggregate-result.json"   # its typed result, written in $FACTORY_OUT

[tasks]
system = "factory"            # the factory's task system (docs/tasks.md); "commands" = the two commands below
id_pattern = '...'            # regex for a task reference in prose; default per system: "factory" = its IDs
                              # (1.60, 0.41b), "commands" = an issue number (#12). `factory spec check` refuses it
# system = "commands": placeholders are shell-quoted by `factory task new|exists`
new = "gh issue create --title {title} --body-file {body_file}"   # {title} {body_file} {priority}
exists = "gh issue list --state open --search {query} --json number --jq 'length > 0' | grep -q true"  # exit 0 = exists

[worktree]
setup = []                    # run in each fresh run worktree; $REPO = the main checkout, $WORKTREE = the run's
                              # give the worktree its OWN venv / node_modules: an upgrade installs into them
path = []                     # worktree-relative dirs put first on PATH for the agent (e.g. ".venv/bin")

# Dependencies built once per change of their inputs, linked into every run (sfactory/envcache.py). Prefer this to
# `setup` for a venv or node_modules: a run costs a symlink, not minutes and a gigabyte.
[worktree.env.python]
link = ".venv"                                  # where the worktree sees it
inputs = ["requirements.txt", ".python-version"] # their contents (with the build command, OS and CPU) are the key
build = "python3 -m venv $ENV_DIR && $ENV_DIR/bin/python -m pip install -q -r requirements.txt"
                              # run in the worktree; must leave the finished environment in $ENV_DIR, the folder it
                              # always lives in (a venv records its own path). A build that runs past engine.toml's
                              # `env_build_minutes` (30; the Desk, the API, `factory engine settings`) is stopped with
                              # all it started, and the run's setup fails saying so
private_for = ["upgrade"]     # flows that install into it get a build of their own in the worktree, never the shared one
inside = ""                   # the folder inside $ENV_DIR the link points at (default: $ENV_DIR itself). A tool that finds its
                              # dependencies by the NAME of the folder they sit in needs it: node walks up from a module's real
                              # path to a folder named `node_modules`, so `inside = "node_modules"` with a build that fills
                              # `$ENV_DIR/node_modules`. A flow in `private_for` builds in the run's own folder
                              # (`.factory-run/env/<name>`) and is linked the same way

[agent]
client = "claude"             # which agent client runs a step: the defaults of every client-shaped key below come from its entry
                              # (sfactory/agentclients.py CLIENTS); "custom" when you set `command` and no client. `codex` is
                              # refused until its commands carry the deny list (#370)
command = ["claude", "-p", "{prompt}", "--allowedTools", "{allowed_tools}", "--disallowedTools", "{disallowed_tools}"]
allowed_tools = [...]         # replaces the default list (sfactory/config.py DEFAULT_ALLOWED_TOOLS) — narrow on purpose
extra_allowed_tools = []      # added to it — usually what a repo wants (its own scripts, make targets)
disallowed_tools = [...]      # replaces the default deny list (merge, push to the default branch, force push, …)
extra_disallowed_tools = []   # added to it
# timeout_minutes: no longer read (config.RETIRED_KEYS): no wall time bounds a session; a call past the timeout it
# declared is said in the run's log, and the run's spend cap stops it as it replies
isolation = "sandbox"         # how the agent is fenced. "sandbox" (default for the default command): the client's OS sandbox
                              # confines it (writes only in the worktree and the run's folders, network only to the domains
                              # below, credential folders unreadable) and everything inside is allowed, so no command ever
                              # needs a rule; the deny list below and the guard hook hold in every mode, the few outward
                              # commands (gh, git push) run outside the box under the allow and deny lists, and nothing
                              # prompts. "allowlist": only the command list below fences it (a client with no sandbox, and
                              # the default when `command` is your own). `factory agent probe` checks it end to end.
isolation_args = ["--settings", "{settings}", "--permission-mode", "dontAsk"]  # appended in a sandbox; {settings} = the run's file
dir_args = ["--add-dir", "{dir}"]    # appended once per folder outside the worktree a step is told to save files in (the run's output folders); [] for a client with no such flag
model_args = ["--model", "{model}"]   # appended when a flow step names a model; [] for a client that takes none
session_args = ["--session-id", "{session}"]   # names a new session {session} (the factory picks the ID and keeps it in its state folder); [] when the client picks one and its output reports it
resume_args = ["--resume", "{session}"]   # continues session {session}: a failing `after` check sent back to its agent, and a Revise, resume the step's own session by its ID; must name {session}; [] for a client that cannot resume (the step then starts fresh with its whole prompt)
result_args = ["--json-schema", "{result_schema}"]   # asks a flow step's agent for the step's result (sfactory/agentresult.py SCHEMA: `{"status": "done"}`, or `{"status": "blocked", "question": "…"}`) by the client's structured output; {result_schema} = the schema's JSON, {result_schema_file} = a file holding it (codex: ["--output-schema", "{result_schema_file}"]); [] (the default with your own `command`): its output's last line is read as that JSON. No result is the contract's failure: the same session is asked once more, then the step fails `contract`. Blocked: the run waits in the inbox with the step open, and the answer goes back to the same session
interactive_command = ["claude", "{prompt}", "--disallowedTools", "{disallowed_tools}"]   # opens a step's session for a person (Discuss); [] = no Discuss
interactive_isolation_args = ["--settings", "{settings}"]   # with isolation = "sandbox", for that session: the same box and deny list, and the person answers its prompts
plugin_args = ["--plugin-dir", "{plugin}"]   # appended in an engine run: the engine build's plugin, instead of the installed copy ([] by default with your own `command`)
result = "claude-stream"      # how its output is read (sfactory/agentresult.py; default `claude -p --output-format stream-json --verbose`, `claude-json` for the one-object mode): its last message (the run's digest) and the
                              # commands it was refused; the default command prints claude's JSON. A `command` you set here
                              # reads as "text" (no refusals known) unless this names a format
on_denied = "fail"            # "fail": a step whose agent was refused commands AND produced nothing (the worktree and the
                              # run's output folder unchanged) ends failed, naming what refused each command, read
                              # against the rules the session was given: the factory's own deny list (no setting lifts
                              # it), `disallowed_tools`, or the `extra_allowed_tools` that would allow it; one that found
                              # another way and produced its work goes on, the refusals kept in its log. "note": only recorded. An agent refused a command does not fail by
                              # itself: it says so politely and exits 0, so a step would "succeed" having done nothing
attribution = false           # whether the agent's commits and pull requests may carry the client's AI attribution (a
                              # Co-Authored-By trailer, a "Generated with" line). false: the run's settings hide it
                              # (Claude Code's `attribution`, with isolation = "sandbox"); true: the client's own default.
                              # The factory's own step commits never carry one

[agent.sandbox]                # with isolation = "sandbox"
# domains = [...]             # reachable from inside the box (default: GitHub, PyPI, the npm registry)
extra_domains = []            # added to `domains`: what a repo needs (a package index, an API its tests call)
write = []                    # folders writable besides the worktree, the run's folders and git's own
excluded = [...]              # run outside the box and meet the allow/deny lists one by one (default: gh, git push/fetch/pull/clone)
must_run = []                 # commands the box must let run, as the gate needs them (reading the process table, a local port): each is a probe, proved by `factory agent probe` before a run; they run after `[worktree] setup` with its `path` first, as the gate does
hide = [...]                  # unreadable inside the box (default: ~/.ssh, ~/.aws, ~/.gnupg, ~/.netrc, docker/npm/pypi credentials)
tls_service = true            # macOS: lets `gh ... | jq` (gh stays in the box when piped) verify TLS; false closes that narrow channel
local_binding = false         # true when the repo's gate starts a test server on this machine (a database, a workflow engine's): the box then
                              # lets a step listen on a local port, and reach no more hosts than `domains`
format = "claude"             # whose settings document is written (sfactory/agentsandbox.py FORMATS)

[report]
with = ""                     # command run with {file} = the run's digest (e.g. post it somewhere); empty = path in the log

[merge]                       # a project's own bar for a pull request to land: docs/designs/merge-gate.md; all optional
# Read from the default branch, never from the pull request being judged: a PR cannot change its own gate.
review_block = "## Review gate"   # the heading a code PR's body must carry ("" for none)
# review_check = "python3 scripts/check_review.py"   # or a command that judges the body (stdin; exit 0 passes)
review_exempt = ["dependabot[bot]"]   # authors whose PRs need no review block
light_check = "Settings only"     # a check whose success means "settings only": no review block needed
docs_only = ["docs/**", "*.md"]   # a mirror of the paths CI skips: a PR touching only these needs its own checks, not the gate
ci_hold = "python3 scripts/ci_hold.py"     # asked about red CI (env MERGE_HEAD): exit 0 the CI system is re-running it, 2 it is not the code's
# hold_label = "hold"
# No longer read (config.RETIRED_KEYS; `factory sdlc check` names each one still set): watch_deploy and risky (the lane
# waits for the rollout of every change it lands, through [deploy]), method (the lane lands the commit its checks passed
# on), and [upgrade] max_prs (a run opens one pull request).

[upgrade]                     # what an upgrade run works on; when it runs is a flow (factory sdlc new upgrade --from upgrade)
ecosystems = ["pip", "npm", "docker"]
manifests = []                # empty = auto-detect requirements*.txt, requirements*.lock, pyproject.toml, package.json, compose, Dockerfile
risky = []                    # package-name globs that become tasks, never PRs (databases, workflow servers…)
ignore = []                   # package-name globs never touched
install = []                  # install the changed manifests in the worktree (pip install -r …, npm ci)
deprecation_check = []        # commands whose output shows deprecation warnings (tests with warnings on, a build)

[specs]                       # capability specs: what each capability promises today, proven by tests
dir = "specs"                 # repo-relative folder of <capability>.md files; keep it out of every workflow's paths-ignore
resolver = "pytest"           # how a cited test is found without running it: pytest node IDs, by AST

[sdlc]                        # the repo's SDLC: processes, gates and own blocks (docs/factory-sdlc.md)
dir = ".factory"              # repo-relative folder: processes/*.json, gates.json, blocks/*.toml, guidance/<skill>.md
skills_dirs = [".claude/skills"]  # where a repo agent block's skill lives
extra_models = []             # model aliases beyond the factory catalog's
extra_events = []             # event names this repo's sources deliver, beyond the catalog's
runs_in = ["engine"]          # where a flow with no runs_in of its own may run (docs/factory-sdlc.md, "Where a run executes")
replace = { "factory:design-task" = "skill:my-design" }  # a factory block the repo's own runs in place of, on purpose; checked, shown

# The reviewers the delivery flow runs on a design and on a diff (docs/designs/delivery-flow.md). The factory ships the general
# ones (code, architect, designer); an entry of the same `name` replaces the fields it gives, `enabled = false` switches one
# off, any other name adds the repo's own reviewer after them. A lens is a skill run as a fresh-context reviewer that reports
# findings and never edits. With no `when*` it runs on every change of its mode; with any, when any of them hits. When what
# the change touches cannot be known, it runs.
[[lens]]
name = "data-access"
skill = "data-access-layer"   # a skill of the repo, or factory:<skill>
mode = "both"                 # design, code or both
when = ["common/data/**", "storage/**"]   # changed paths (code), or the design's `## Scope` files (design; a design with no
                                          # Scope: the paths it names, and its words decide too); the one glob dialect of
                                          # [[verify.tier]]: `**` crosses folders, `*` does not cross `/`
when_also = ["more/paths/**"]             # path globs ADDED to the lens's own `when` (a shipped lens's or a practice's), so a
                                          # project adds its places without restating the factory's globs
when_text = ["schema", "migration"]       # regexes on the words of a design that declares no Scope (design mode)
when_added = ["send_notification"]        # regexes on the diff's added lines (code mode)

[practices]                   # best practice the factory ships, read by builders and reviewers (docs/designs/practice-rules.md)
addendum_lines = 40           # lines a project's addendum (<sdlc dir>/practices/<name>.md) to a shipped practice may have; an area
                              # only this project has is a practice of its own: a folder <sdlc dir>/practices/<name>/ with a SKILL.md,
                              # references/checks.md and practice.toml. A practice applies when its markers are in the repository;
                              # `[[lens]] name = "<practice>" enabled = true|false` adopts or drops one, and re-scopes its triggers. For a design, a practice's
                              `when_text` needs two of its patterns to hit (one broad word never loads a practice) unless it has one;
                              a design that names no path is judged by its words.

[files]                       # how a step's changed files are sorted (D-31): globs tried before the factory's defaults
code = []                     # claims a path back as code, e.g. ["src/**/*.json"]
tests = []                    # defaults: tests/**, test/**, **/test_*.*, **/*_test.*, **/*.test.*, **/*.spec.*, …
docs = []                     # defaults: docs/**, *.md, *.mdx, *.rst, *.adoc, LICENSE*, CHANGELOG*
config = []                   # defaults: .factory.toml, .factory/**, .github/**, *.toml, *.yml, *.yaml, Dockerfile*, …
schema = []                   # stored data; defaults: **/migrations/**, *.sql, schema.prisma, schema.graphql

[review]                      # what a "You decide" step shows when it sets no `review` of its own (D-31)
set = "code"                  # a starting set: quick (the default) · document · design · code · everything
views = []                    # or the views themselves (factory sdlc check names them); empty: the set's
detail = ""                   # short or everything; empty: the set's
form = ""                     # a template whose questions are answered for you and whose boxes you tick
lenses_at_once = 3            # lenses a review (the gate, a design review) runs at once; default: every one it chose

[efficiency]                  # the efficiency scout (docs/tasks/F-32-efficiency-scout.md); when it runs is a flow
                              # (factory sdlc new efficiency --from efficiency); `factory efficiency scan` works either way
scope = "repo"                # "repo": this repo, its worktrees and `repos` · "all": every project on the machine
since = "7d"                  # the window a run looks back over (7d, 24h, 2w or a date)
sources = ["sessions", "runs", "runtime"]   # dev sessions, the factory's own runs, the app's runtime usage
repos = []                    # more repo paths whose sessions count as this repo's
projects_dir = "~/.claude/projects"         # where the agent client keeps session transcripts
runtime_usage = ""            # command printing the app's model usage as JSONL (schema v2 in the F-32 spec, with its own departments);
                              # {since} = the window start, ISO 8601, shell-quoted; runs in the repo root
thresholds = {}               # e.g. { repeat_read_min = 4, min_usd = 1 }; every key and default: DEFAULT_THRESHOLDS
                              # in sfactory/config.py
disabled = []                 # detector names not run (e.g. ["permission-prompts"])
ignore = []                   # globs of session working dirs and file paths left out
poll_commands = ["gh pr checks", "gh run view", "gh run watch", "gh run list", "gh pr view", "docker ps"]
corrections = []              # regexes for a prompt that corrects the agent; empty = the built-in patterns
expensive_models = ["*opus*"] # model globs that count as top tier for runtime jobs

[ci]                          # the repo's CI and where it runs (docs/factory-ci.md); without it: shown, never moved
provider = "github-actions"   # the CI system
order = ["pool", "hosted"]    # targets in order of preference: CI runs on the first healthy one
gate = "CI OK"                # the job merge and deploy wait for (drawn as the gate)
fail_over_minutes = 10        # how long the target in use may be down before CI moves to the next
stall_minutes = 10            # a job queued this long, with nothing to take it, is stuck
refused_retry_minutes = 180   # a target refused on billing is tried again after this long (or when a run there
                              # starts, or you set the order): GitHub says nothing when a limit is raised
listed_hours = 24             # finished runs this recent are listed; every run still going always is

[ci.targets.pool]             # one table per target; the name is yours (lowercase letters, digits, dashes)
kind = "pool"                 # runners on your own machines, found by their label
label = "my-repo-ci"          # default: "<repo>-ci"; a job asks for runs-on ["self-hosted", label]

[ci.targets.hosted]
kind = "hosted"               # the CI system's own runners
light = "ubuntu-slim"         # short, single-threaded jobs (a label or a list)
heavy = "ubuntu-latest"       # test tiers and multi-threaded jobs

# What a run means, in the project's words (docs/factory-ci.md#what-a-run-means); each optional
plumbing = []                 # workflows or jobs (globs) that only run CI itself: folded away, a whole workflow by its name
[[ci.stages]]                 # in order; each claims jobs by name (globs); the rest are named after what they hold
name = "Tests"
jobs = ["*Tests"]
[ci.checks]                   # what a job proves, by name (glob)
"*Tests" = "every test tier passes"

[ci.suites.engine]            # a check that is a test suite, split across parallel jobs by measured time
check = "Engine (Temporal workflows)"   # the job (check) it is; its shards are its variants ("… (shard 2)")
kind = "unittest"             # how units are found and some run: unittest (a unit is a test class) or command
workdir = "engine"            # where it runs, inside the project
start = "tests"               # unittest: where discovery starts, and the folder imports are relative to (top = ".")
setup = ["python3 -m pip install -r requirements.lock"]   # what each shard's job installs first
budget_seconds = 90           # what one shard may take: the shard count is ceil(measured total / this)
max_shards = 6                # the ceiling (each shard also pays its setup)
# kind = "command" instead takes list = "<prints one unit per line>" and run = "<runs the units at {units}>"
```

**Agent sessions** (#456). Each engine step's session has an ID the factory keeps in its state folder (never in the run
log, the worktree or `outputs/`): a failed check and a Revise resume that session by its ID, and a resume the client
could not make runs once more, fresh. Three things changed for a project that set its own keys: a `command` of your own
with no `client` gets no `--continue` any more (a failed check goes to a fresh session with the whole prompt; set
`session_args` and `resume_args` naming `{session}` to resume); a `resume_args` without `{session}`, the old
`["--continue"]` among them, is refused with what to write; and `isolation = "sandbox"` without `{settings}` in
`isolation_args` is refused. Your model, folder and isolation arguments stay as they were.

**Where a discussion opens** is the machine's: `discuss_in` in `engine.toml`, `terminal` (default: a new window of this
machine's terminal) or `orca` (a terminal in Orca's active worktree). One that cannot open shows the command to run.

A suite is never listed test by test: its units are found each run, a new one is placed by the same plan in every shard,
and a run that left any unit out, or ran one twice, fails (docs/designs/test-sharding.md).

What runs unattended, and when, is not here: it is the repo's flows (`.factory/processes/*.json`, with `schedule:` and
`event:` triggers; [factory-sdlc.md](factory-sdlc.md)).

## Production (`[deploy]`)

The environments and the rules every instance of each follows; the factory reads what runs from a record and health
probes and never deploys (docs/designs/deployments.md). The instances themselves are live, in the record: a machine
joins one with `factory machine setup` and retires it with `teardown`, so adding, moving or removing one is never a
PR (docs/designs/instances.md). The Desk's Production page and `factory engine get /production` show them.

```toml
[deploy]
record = "github-deployments"   # where rollouts and instances are kept: github-deployments | factory-engine
release = "merges"              # what becomes a release: each merge to the default branch that passes CI
order = ["production"]          # the promotion order; each name has its table below

[deploy.services]               # an instance's parts; data = true for the ones that hold data
api = {}
db = { data = true }

[deploy.environments.production]
gate = "auto"                   # auto: a release ships by itself · ask: it waits for a person's yes
replay_check = "report"         # report | enforce
soak_minutes = 30               # bake time: healthy this long before the next wave or environment gets it
waves = [["label:canary"], ["*"]]   # selectors: "*", "label:<l>", a count (1), a share ("25%"), an instance's name
places = [{ kind = "machine" }] # where an instance may join from; { kind = "machine", machine = "m1" } pins one;
                                # kubernetes (cluster, namespace) and cloud (provider, service, region) too
min_instances = 1               # fewer is a finding on the Desk (a floor, not a controller)
silent_after_minutes = 15       # not seen this long: silent (rollouts skip it; the Desk offers Retire…)
yes_within_days = 7             # a wave waiting for your yes this long: the rollout stops, saying so
max_instances = 0               # 0: no limit
url = "https://{machine}.example.ts.net"   # each instance's address: {machine}, {instance}, {environment}
health = { path = "/health", expect = 200, parts = "services" }   # read at that address; unanswered for the liveness
                                # bound (engine.toml heartbeat_timeout_seconds) it is down; `timeout_seconds` sets another

[deploy.environments.production.groups.canary]   # the policy of the instances labelled canary
gate = "ask"
```

An instance's record name is `<environment>/<instance>` (its own GitHub environment, with its pause and its entry);
its name is the machine's id unless setup is given `--instance NAME`. `.factory-instance.json` in its checkout tells
the product's deployer which instance it runs and the generation of its hold, which it checks before every rollout.

`release`, `gate`, `soak_minutes` and `replay_check` are the delivery policy: each is declared once, with its options
and what they mean, in `sfactory/deploy/policy.py` (`factory engine get /production/policy` lists them), and changed
from the Desk's Production page or `factory engine do production-settings <environment>.<setting>=<value>` as a PR.
The first environment in `order` takes the newest release that passed CI; each later one takes what finished its
rollout in the one before. Delivery control on the engine ships each release whose gate lets it, every minute.

The product's deployer acts on the deployments it is sent, and only ships a commit on the default branch whose CI
passed; it reports each step as a status, honours a pause by reading its environment's variable
`FACTORY_DEPLOY_PAUSED` before a rollout, and sets it for its own pauses; it checks in every tick
(`FACTORY_INSTANCE_SEEN`, the time, so an instance whose machine is gone shows as silent); and it ships nothing once its
instance's entry in the record (`FACTORY_INSTANCE`) has a generation ahead of its own: another machine holds it now
(docs/designs/deployments.md §4, docs/designs/instances.md §3).

## Setting up and leaving a machine (`[machine]`)

What the project is on a machine, per role (`production`, `dev`): where its checkout lives, the secrets it needs and
its pieces. `factory machine setup | teardown` runs the factory's stages in order and each piece by its kind
([designs/machines.md](designs/machines.md)); `factory sdlc check` validates the section.

```toml
[machine.production]
checkout = "~/MyApp-prod"          # where its clone lives on a machine (~/… or absolute)
secrets = [".env.prod"]            # required in the checkout; kept in the secret store, never in a backup
requires = ["docker"]              # tools it needs (git and gh always): setup installs the missing ones
pieces = ["stack", "db", "host", "own"]   # setup order; teardown runs the reverse (default: the tables' names, sorted)
skip = []                          # stages turned off for this part: tools, pause, backup, stop, remove, check, start …

[machine.secret_store]             # where the roles' secrets live: bitwarden, command (any store), folder
kind = "bitwarden"

[machine.tools.docker]             # how a tool is checked and installed, over the factory's catalog
brew = "brew install colima docker && colima start"

[machine.production.stack]
kind = "compose"                   # up -d --wait on start; down (volumes kept) on stop
file = "infra/docker-compose.prod.yml"
project = "myapp-prod"
env_file = ".env.prod"
build = false
wait_seconds = 600                 # start fails when it is not healthy by then (a container that keeps restarting)

[machine.production.db]
kind = "postgres"                  # a dump before anything stops (pg_dump -Fc, or pg_dumpall without a database)
compose = "stack"
service = "db"
user = "myapp"
database = "myapp"

[machine.production.host]
kind = "host-service"              # launchd or systemd jobs: a copy kept, then stopped and deleted on teardown
labels = ["com.myapp.*"]

[machine.production.own]
kind = "commands"                  # the project's own commands, per stage, in its checkout
install = []
start = ["make smoke", "make deploy-install"]
backup = ["make backup"]
stop = ["make deploy-uninstall"]
remove = []
```

A production part joins an instance of its first environment (paused, on the release its other instances run) and
resumes it at the end of setup; teardown pauses it first and retires it last. Setup refuses a place the environment
doesn't admit and an instance another machine holds (`--take` takes one whose holder no longer answers).

A role's `requires` lists the tools it needs; setup installs the missing ones (git and `gh` always). `[machine.tools.<name>]`
changes how one is checked or installed, and `[machine.secret_store]` says where the `secrets` live between machines
(`bitwarden`, `command`, `folder`): setup fetches a missing one, teardown keeps it there first. A machine's own
`[machine]` in `~/.config/solo/factory.toml` (`package_manager`, `tools`, `secret_store`) wins over the
project's. Reference: [machines.md §5](designs/machines.md#5-a-projects-configuration).

## OS-specific code (`[os]`)

Code runs the same on macOS and Linux: what differs between operating systems lives in one module per project, one
interface with an entry per OS (engineering rules §5; the factory's own is `sfactory/hostos.py`). `factory os check`
fails on any tracked file outside it that names an OS (`sys.platform`, `"darwin"`, `uname -s`), a service manager
(`launchctl`, `systemctl`, `loginctl`, `LaunchAgents`, `plistlib`), a package manager (`brew install`, `apt-get`, …)
or a desktop tool (`osascript`, `notify-send`, `xdg-open`, `caffeinate`, …), and any way of asking which OS it is
(`uname`, `$OSTYPE`, `os.name`, `sw_vers`). Markdown and generated lockfiles are not scanned. A repo with no `[os]` is
not checked.

```toml
[os]
owners = ["scripts/host_platform.py"]             # repo-relative globs: where OS-specific code belongs
[os.exempt]                                        # files that target one OS on purpose, each with why
"Dockerfile" = "the image is Debian whatever the host"
"infra/ci-runner/**" = "the CI runner host is a Linux server by design"
```

Installing a tool is data, not code: name it in `[machine.<role>] requires`; the factory's catalog
(`sfactory/machine/tools.toml`) installs it with whichever package manager the machine has, and a
`[machine.tools.<name>]` entry covers what only the project needs. Those tables name package managers on purpose,
so the check skips them; every other line of `.factory.toml` is checked. Each system that ships on its own (the
factory's runtime package) keeps its own owner.
A desktop notification from a flow step is `factory notify TITLE MESSAGE`, never an OS's own tool.

<a id="dispatch"></a>
## What starts by itself (`[dispatch]`)

The factory's `dispatch` flow takes the top approved tasks and starts each in the flow that fits. It is every
project's, and off until you turn it on from the Backlog. `[dispatch]` says what it may do then; every key has a
default, so a project without the section is complete.

```toml
[dispatch]
max_parallel = 3             # task runs working at once in this project, however started; one waiting for a person holds
                             # no place. Default: none of its own, only the machine's
kinds = []                   # the task kinds it takes ([[kinds]] ids); empty: every kind
flows = ["quick-change"]     # besides the kind's own flow and the main one, for a simple task that may skip your approval;
                             # not given: every flow whose file says "simple": true (the factory's quick-change does)
auto_approve = "standard"    # the highest level that may skip the design approval: "simple", "standard", "" (always ask)
ask_kinds = []               # kinds that always ask for the design approval, whatever their level
```

The levels (`simple`, `standard`, `complex`) and the red flags that make any task complex are the criteria of the
`factory:triage-tasks` skill; a project adds its own in `<sdlc dir>/guidance/triage-tasks.md`. A design approval is
skipped only when the level allows it **and** the design review kept `auto-ok.md`; the merge approval is never skipped. Save it
through a pull request with the `settings.change` action, kind `dispatch` (numbers as they are, lists space-separated).

How many items a short list shows besides what needs you is `glance` in `engine.toml`, a display setting
([design-system.md](designs/design-system.md), "What a short list shows").

A machine has a limit of its own over every project on it: `max_parallel` in `engine.toml` (default: its cores; each
place holds a worktree, an agent session and the project's environment, so raising it costs that much more memory
and disk at once). These are the
**run places**, and they hold for every run on a task that needs the code, however it started (dispatch, a hand-over,
the Desk, the command line) and when it goes on after a person's answer or a resume. Before a step that needs the code
the run takes a place where both have one free; with none it waits its turn (a resume before a new start), and
`factory engine get /places` names who holds them and who waits. A run holds none while it waits for a person, or at a
script step that needs no code (`checkout = false`: the wait for its landing); put out of the lane, it takes one again
before its sync or build works.

Every other count of work at once on the machine is `engine.toml`'s `[at_once]`: work on its cores, calls to a forge,
calls to Temporal, pull-request streams and the worker's slots, each with a default derived from the machine or from
what is planned (`plugins/factory/sfactory/atonce.py`). The System page's *How many at once*, `factory engine at-once`
and the API's `at-once` show each one and what its default comes from, and change it.

## The line's limits and the stop rule (`[limits]`)

The **line** is a project's delivery flows: every flow with a step that lands the work (the merge). The ruler
(`factory sdlc ruler`) measures it; `[limits]` puts a limit on each of its numbers, measured over the last `window` tasks
the line started. Every key has a default, so a project without the section is complete.

```toml
[limits]
window = 20                  # the tasks measured: the last ones a delivery flow started
lead_hours = 8               # the median time per task, from its first start to its last end
open_hours = 10              # the oldest open change: a delivery run on a task, open this long, now
failed_percent = 20          # of the window's delivery runs that ended, the share that failed
repeated_percent = 30        # of the machine's time on the window's tasks, the share on repeated steps
rollout_failed_percent = 10  # of the window's landings, the share whose rollout failed or that a revert undid
```

**The stop rule**, written as [Google's error budget policy](https://sre.google/workbook/error-budget-policy/) writes
its own:

- **Over a limit, no new task starts.** Dispatch holds every approved task, and the Backlog says why: "the line is
  over a limit, and only a fix to it starts", with the number and its limit.
- **Fixes to the line itself still pass.** A fix to the line is a task whose kind belongs to a department the org marks
  `fixes_line = true` (`[[kinds]]` in the tasks settings; by default the *release* department, which lands work: the
  pull requests, the gate, CI and the deploys; the user file's `[[org.departments]]` may mark another). Give such a
  task that kind and dispatch starts it while the line is stopped.
- **It ends when the number is back under its limit**, read again at every dispatch look, or **when you say so**: a
  task you start by hand is never held (the stop holds dispatch, never you); a limit you change through the
  `settings.change` action, kind `limits`, is in force once its pull request merges, with a date, a diff and a way
  back; and support's case asks you whether to end the stop (operation `end-stop`, always asked unless
  `[support] operations` says otherwise). Your yes ends it for the numbers over at that moment while they stay over;
  once they are back under, a new crossing stops the line again. The limits read says which crossings you ended
  (`ended`) and which still stop the line (`stops`).
- **You hear of it**: with support on, a crossing opens one case in the Inbox (`support.reported`, key `limits`), and
  it clears when the line is back under every limit.
- **Seen**: `factory engine get /projects/{project}/limits`, and the project's Line tab on the Desk, give each number,
  its limit, what it rests on and which are crossed. A number resting on fewer than 3 tasks, runs or landings crosses nothing; one change open too long is
  enough for `open_hours`.

**Why these defaults.** They were read off the run log of the week of 15 to 22 December, when the factory's own line
went badly (median 10 h 51 min per task in feature delivery, 31% of its runs failed, 53% of its machine time on
repeats), measured over every last-20-tasks window of that week:

| Limit | Bad week, last 20 tasks (17 to 23 Dec) | Quick flows, 13 tasks (healthy) | Default |
|---|---|---|---|
| `lead_hours` | 5.8 to 11.0 h; over 8 on 18, 21, 22 and 23 Dec | 2.0 h | 8 |
| `open_hours` | 29.7 h on 23 Dec | none open | 10 |
| `failed_percent` | 36 to 50% to 19 Dec, 5 to 19% after | 12% | 20 |
| `repeated_percent` | 35 to 59%, every window | 16% | 30 |
| `rollout_failed_percent` | 0% | 0% | 10 |

- `open_hours` is 10 because every change open longer than ten hours that week hit a conflict with main.
- `repeated_percent` at 30 sits above the quick flows (14 to 22%, 5 of 5 landed clean) and below every window of the
  bad week. `failed_percent` at 20 catches the week's first half and leaves the quick flows under it.
- `lead_hours` at 8 is three of a feature task's machine hours plus a prompt answer at each of your steps: it was
  crossed on four of the week's seven days, and the quick flows' 2 h is far under.
- `rollout_failed_percent` crossed nothing that week (no rollout after a landing failed; 53 of 55 engine rollouts
  worked). 10% is about twice the engine's own rollout failure rate.
- Every window of the bad week crossed at least one limit; the quick flows on their own crossed none.

## The lane onto the default branch (`[landing]`)

Approved changes land one after another, each tested on its own candidate, the default branch plus the change
(docs/designs/merge-gate.md, "The lane"). Every key has a default.

```toml
[landing]
candidates = 1   # changes tested at once: the second on the default branch plus the first, and so on
ask_after_repair = "beyond"   # after a conflict is resolved, ask again only when the resolution went beyond the
                              # conflicting lines; "always": ask again after every repair
unasked = []     # flows whose changes land without asking (a clean review, green checks, no protected file): off
```

Changed through the `settings.change` action, kind `landing`; in force once its pull request merges. The project's CI
must run on a push to the lane's branches (`lane/**`); `factory ci check` says when it does not.

## Commit messages (`[commits]`)

The factory makes every commit of a run (an agent step leaves its changes and the factory commits them), so it names
them in the project's own convention, read from what is known: the run's task, its kind and title, and the task's
reference as a pull request names it (`flow.commit_message`). A convention written as prose for an agent is never read.

```toml
[commits]
style = "plain"   # "#12 Build: Export to CSV"; "conventional": Conventional Commits 1.0.0, "fix(#12): Export to CSV"
```

Conventional takes its type from the task's kind: `feature` is `feat` and `bug` is `fix`, as the spec
(https://www.conventionalcommits.org/en/v1.0.0/) defines them; any other kind is its own type (`upkeep(#12): …`), and a
run with no task takes its flow's id (`upgrade: Upgrade dependencies`). The task as its scope, the task's title as the
description; the body names the files, the step and run it came from, and ends with the reference ("Part of #12").

## How much of a long output is told (`[logs]`)

A step's failed command, a stopped agent's commands, a failed CI log and what support reads about a case are each told
as an excerpt (`sfactory/excerpt.py`, the one owner): the lines that name a failure first (a test runner's `FAIL:` or
`FAILED` line, a compiler's `path:line: error`, GitHub's `##[error]`), then the end, where a run says how it ended. A
note heads it: how many lines there were and where the whole is, a file the reader can open or a CI run's link. An
output that fits is told whole.

```toml
[logs]
excerpt_lines = 150   # the lines of an excerpt
```

What a cause is (whether a step failed the same way twice) never depends on this number.

## Merged branches (`[branches]`)

`factory branches tidy` deletes branches fully merged into the default branch, in this clone and on the remote, and
never the default branch, a branch still at its tip (just created), one a worktree has checked out, or one with a pull
request open. It runs silently (`--local`: this clone only, no network) at every session start and fully after each
fleet merge. The remote's host is a setting, not an assumption: GitHub, or `none` for plain git (a bare remote, a
local mirror, no remote at all: merged then means merged into the local default branch).

```toml
[branches]
host = "auto"             # "github", "none", or "auto" (GitHub when the remote's URL says github.com, else none)
remote = "origin"         # the git remote that holds the project's branches
keep = ["release/*"]      # branch globs never deleted, besides the default branch
delete_local = true       # delete merged branches in this clone
delete_remote = true      # delete merged branches on the remote, and have the host do it when a request merges
```

The default branch is `[repo] default_branch`, else the remote's HEAD, else `main`. A new host (GitLab, Gitea, …) is a
class in `sfactory/branches/hosts.py` and a name in `settings.HOSTS`.

<a id="look"></a>
## Looking at pages (`[look]`)

A design that changes what a person sees asks to be looked at in a `## Looks` block (`design-task`); the flow's
`factory:look` step (docs/factory-sdlc.md) serves this checkout's own app, opens each page in a headless Chrome-family
browser at each width and colour scheme, and keeps the images and the facts about them. Where `serve` is set, the
design step's check refuses a design whose Files table lists page code and that declares no look: page code is what
the designer lens covers (its globs, and the project's `[[lens]] name = "designer"` `when_also`). `[look]` says once how
the app starts and what a look takes when the design does not say:

```toml
[look]
serve = "npm run preview -- --port $PORT"   # a shell command serving this checkout's app on $PORT; empty: none to look at
ready = "/"            # the path that answers (status below 500) once the app is up: waited for until it does, the
                       # app exits, or it neither answers nor writes output for the liveness bound (stuck)
widths = [1280, 390]   # the viewport widths a look takes unless the design names its own (whole px, at least 1)
schemes = ["light", "dark"]
settle_ms = 0          # an extra pause once the page settled (fonts loaded, finite animations ended), for motion a
                       # script drives with no event (whole ms, 0 or more)
browser = ""           # a path or command, when the machine's usual Chrome-family browser is not the one to use
```

The app gets `FACTORY_LOOK=1` besides `$PORT`, so it can serve fixtures instead of live data: never point `serve` at
real data the project cannot afford to have read or changed. The browser comes from `factory machine setup` (a `chrome`
tool in `[machine.<role>] requires`); `factory look --browser` prints the one this machine would drive. The width,
scheme and settle-time rules are the same for this section and a design's block (`sfactory/look/settings.py`).

A look names a page the look server serves; the plan tells you before the build. `factory look --plan` (the flow step
"Say what will be looked at, and what cannot be") starts `serve` as the look step does, requests each declared page and
fails with exit 1, naming the look and its page, and the status it answered or the path it ended on, when one does not
answer with a success status in time or its request ends on another path (a redirect). It opens no browser and takes no
image; `--check` stays a test of the declaration's shape only.

The look step's browser holds the same rule for the page it draws: a look fails when the page ends on another path than
the one it names (a script's navigation, which a request does not see, is caught there only).

A project with a UI sets `serve`: with it empty no page can be looked at, so the look steps record "not taken: no [look]
serve" and list the criteria left unverified, which the approvals show. `factory look --ready` (a step of the Health
check) says so in a line when the project has a UI (the `frontend` practice applies: a UI framework dependency, or
`[[lens]] name = "frontend" enabled = true` for one its markers cannot see) and no `serve`; it reads settings only and
starts nothing.

## Support (`[support]`)

Off unless `enabled`. What support is and does: [factory-sdlc.md](factory-sdlc.md#support).

```toml
[support]
enabled = true
max_handling = 1         # cases taken at once
verify_minutes = 30      # how long an operation must hold when nothing says it worked
reopen_hours = 24        # the same cause within this time is the same case again
stuck_minutes = 240      # an open run with no change for this long is stuck
operations = { sync-branch = "auto", rerun-ci = "off" }   # auto | ask | off

[support.flows]               # another flow for every step of one kind of case
production = "our-incident"

[[support.signal]]            # a project's own trouble
kind = "feed"                 # what its operations name; not one of the factory's own
raise = "feed.stale"
clear = "feed.fresh"
key = ["feed"]
says = "Feed {feed} is stale" # what you read on the Inbox; names in braces come from the event's data

[[support.operation]]         # and what may be done about it, on the host that runs support
id = "refetch-feed"
says = "fetch the feed again"
kinds = ["feed"]
run = ["make", "refetch", "FEED={feed}"]   # it runs only for a case that carries every name in braces
when = "always"               # always | triage (only when the triage chooses it)
mode = "auto"
```

A project's operation runs in a tree of the default branch's commit (the one its settings were read at), made for it and
removed after, never in the served checkout. The numbers shown are the defaults. `factory engine support operations` lists
every operation with its mode. The settings kind `support` (`settings.change`) changes `enabled`, the numbers and the modes
through a pull request, and refuses an operation or a kind nothing has (as `factory sdlc check` does). An event the project
sends itself goes in `[sdlc] extra_events`.

## Capability specs (`[specs]`)

One file per capability, `<dir>/<capability>.md` (`CLAUDE.md` and `README.md` there are the folder's own notes):

```markdown
---
capability: evaluations                      # equals the file name
owners: [common/evaluations, common/policies]  # directories whose CLAUDE.md links this file
---
# Asset evaluations

One or two lines on what the capability is.

## judgement-is-never-pruned
Disabling a criterion SHALL remove only the ratings a rule gave; a rating the principal gave SHALL be kept.

Proven by:
- tests/database/test_rule_pass.py::test_disabled_criterion_prunes_rule_ratings_only
- tests/database/test_rule_pass.py::TestPrune::test_keeps_judgement[analyst]
```

`factory spec check` (run it from the repo's CI, e.g. `make ci`) fails, naming the file, the requirement slug and
the fix, when:

- the front matter is missing or has other keys, `capability` differs from the file name, or an owner directory
  is missing or its CLAUDE.md has no link to the spec;
- a `## <slug>` heading is not a lowercase slug or repeats one, a requirement has no SHALL or MUST, or it does
  not end with a `Proven by:` list of at least one test;
- a cited test does not resolve. Nothing is run or imported: the `pytest` resolver parses the file and finds
  `path::function`, `path::Class::method` (nested classes and base classes in the same file too); a `[param]`
  suffix is accepted as written;
- the prose holds history: a task reference (`[tasks] id_pattern`) or a date. Why and when live in the finished
  task specs and in git;
- a `paths-ignore` glob in `.github/workflows/*.yml` (or `.yaml`) matches a spec (GitHub Actions globs: `**` crosses `/`, `*`
  does not), so a PR that only edits a spec would skip that workflow. `docs/**` is the usual trap; hence `specs/`
  at the root.

## Org, costs and budgets: `[org]`, `[cost]`, `[[budgets]]`

Agent spend comes from Claude Code's session transcripts on the machine (every repo, interactive sessions, subagents,
factory runs), priced at API list rates (`factory cost`, spec: [tasks/F-33-costs-budgets.md](tasks/F-33-costs-budgets.md)).
It is cut two ways: by **department**, a function in the factory's org, and by **project**, the repo, which cuts
across the departments. The same sections live in two places:

| File | Holds |
|------|-------|
| `~/.config/solo/factory.toml` (`FACTORY_USER_CONFIG`; only these sections) | the org (rename, describe or extend a department, add one, map any skill), overall budgets |
| a repo's `.factory.toml` | `[org.skills]` / `[org.agents]` / `[org.capabilities]` for the repo's own names only, its budgets (they count only its spend), `[cost]` keys that win for its turns, `[efficiency] runtime_usage` |

The user file is shown and changed from every face: the Desk's Costs page (spend, budgets, the org) and Machines page
(this machine's `[machine]`), the API's `user-settings` read and `user-set` action, and `factory engine get
user-settings` / `factory engine do user-set cost.plan_monthly_usd=100`. It is yours, not a repository's, so a
change is written at once and logged, under a lock, with the rest of the file kept as written; the readers every run
uses check it first, and it is written whole or not at all. A table is given as its TOML, with its header
(`sfactory/usersettings.py`).

### The org

The default org ships with the factory (`plugins/factory/sfactory/org.toml`), in the shape of a product's org
registry: each department has an `id`, `name`, `description`, `reports_to` and owns `skills` (as invoked:
`factory:upgrade`, `fleet`), `agents` (subagent types) and `capabilities` (`factory run` / engine flows).

| id | Department | Owns by default |
|----|------------|-----------------|
| `cos` | Chief of Staff | the tower, fleet, orchestrator, decision queue (`fleet` declares itself) |
| `product` | Product | intake and shaping |
| `design` | Design | UX and technical design (subagent type `Plan`) |
| `engineering` | Engineering | building |
| `quality` | Quality | review and the reviewer lenses (`code-review`, `security-review`, `review`) |
| `release` | Release | landing, the gate, CI follow-up |
| `upkeep` | Upkeep | capabilities `upgrade`, `efficiency`; `factory:upgrade` and `factory:skills-review` declare themselves |
| `direct` | Direct | the principal's own sessions outside any pipeline skill: the only inferred bucket |

A factory skill declares its own department in its SKILL.md front matter:

```yaml
metadata:
  department: upkeep
```

```toml
# user file: the org itself
[org]
name = "My organisation"
direct = "direct"                 # the inferred bucket's id

[[org.departments]]               # an existing id is renamed / described / extended; a new id is added
id = "design"
name = "UX and design"
skills = ["mockup"]
agents = ["ux-reviewer"]          # subagent types
capabilities = []
fixes_line = false                # its tasks fix the line: dispatch starts them over a limit ([limits])

[org.skills]                      # any skill, for every project
review-pr = "quality"

# a repo's .factory.toml: only its own names, for its own turns
[org.skills]
design-task = "design"
implement-feature = "engineering"
review-code = "quality"
land = "release"
```

**How a turn is attributed** (raw signals are stored per turn and resolved at query time, so a changed org re-buckets
all history): a factory run takes its capability's department; a subagent whose type is mapped takes that
department; otherwise the **stage**, the last mapped skill invoked in the session before the turn (a `Skill` call or
a typed `/command`; `/clear` resets it; a subagent with no stage of its own inherits its parent's at the moment it
was spawned); otherwise Direct. **Agent** is `interactive`, `subagent:<type>` or `run:<capability>`; **process** is
the skill, subagent type or capability that decided the department; **task** is the first match of
`[cost] task_pattern` in the branch, else the worktree's name (`no task` otherwise). `factory cost org` prints the
org as resolved.

### `[cost]`

```toml
[cost]
task_pattern = '...'          # default: "PROJ-12" / "f-33" (letters-dash-digits) or "1.60a" (dotted)
plan_monthly_usd = 200        # a subscription's flat fee: shown beside the spend, never added to it (user file)
stale_hours = 6               # the SessionStart check refreshes the usage store in the background when older (user file)
web_search_usd = 0.01         # per server-side web search

[cost.prices."claude-opus-5-5"]   # USD per million tokens; a key left out keeps the default (sfactory/usage.py)
input = 4.0                   # also output, cache_write_5m, cache_write_1h, cache_read; a new model needs all five
fast_multiplier = 2.0         # applied when a turn ran in fast mode; US-only inference adds 10 %
```

### `[[budgets]]`

The vocabulary of a product's spending rules, plus tokens and a per-run cap:

```toml
[[budgets]]
name = "FamilyOffice, per day"    # optional; the label otherwise says the scope
project = "FamilyOffice"          # scope: department, project, agent, task, capability; project may pair with one
daily_spend_usd = 300             # limits, at least one: daily_spend_usd, monthly_spend_usd, monthly_call_count,
                                  # daily_tokens, monthly_tokens, run_spend_usd (each single run of a capability)
warn = 75                         # % of the limit: "Approaching" (default 75)
danger = 90                       # "Near limit" (default 90); from 100 %: "Over limit"
hard = true                       # see the defaults below

[[budgets]]
capability = "upgrade"            # each upgrade run: stopped while it runs once it passes $15
run_spend_usd = 15

[[budgets]]
department = "engineering"        # a steering target: alert only unless hard = true
monthly_spend_usd = 400

[[budgets]]
task = "*"                        # a glob scope is one budget per match: each task
monthly_spend_usd = 250

[[budgets]]
runtime = true                    # the product's own model calls ([efficiency] runtime_usage), not agent sessions
project = "FamilyOffice"
monthly_spend_usd = 50
```

**Hard by default** where a budget guards money: a project's own spend, a capability's runs, and runtime spend.
Department, agent, task and all-spend budgets are **alert only** by default (steering targets). Over a hard limit,
`factory run <capability>` and the engine's `check_budget` refuse a run the budget covers (all spend, the run's
project, its department, its agent `run:<capability>` or its capability) and say which budget and where it is set; a
`run_spend_usd` cap stops a `factory run` while it runs (its spend is checked as the session replies); a hard runtime budget is
shown and reported, and the product enforces it. The plugin's SessionStart hook (`factory cost hook`) prints one line
per budget at its danger line or over, and nothing otherwise; it reads the state the last scan saved, never scans.

Calendar day and month, local time. Tokens = input + output + cache writes + cache reads; calls = assistant turns
(model calls at runtime).

### `[efficiency] runtime_usage`

A command (run in the repo's main checkout) that prints the product's own model usage as JSONL, one object per call
in the shared usage format (`sfactory/usage.py` `USAGE_FIELDS`: `ts`, `model` required; `project`, `department`,
`agent`, `process`, `task`, `run_id`, the four token counts, `cost_usd` or null to price from the tokens). `{since}`
is replaced by the window start (ISO 8601, shell-quoted). The costs page groups it by the product's own departments
in its **Run** section; it is never added to agent spend. A failing command is reported by its exit code only.

A project whose dependency manifests (`pyproject.toml`, `requirements*.txt`, `package.json`, at the top or one folder
down) name a model SDK (`usage.MODEL_SDKS`) but sets no `runtime_usage` gets a note on the costs page and in
`factory cost`: its own model spend is unknown, not zero.

## Safety model for unattended runs

1. **Isolation** — every run is a fresh worktree off `origin/<default_branch>` with its own environments; the main
   checkout and other worktrees are never touched. Cleanup never deletes unpushed commits (the worktree is kept and
   named in the log).
2. **Allowlist** — the agent may only run the commands on `allowed_tools`; nothing that runs arbitrary code by name.
3. **Deny list** — `disallowed_tools` wins over the allowlist: merges, default-branch and force pushes, repo settings.
4. **Guard hook** — the factory plugin's PreToolUse hook blocks the same actions on the full command text during a
   run (`FACTORY_RUN` set), whatever the permission mode, and the full test suite inside any agent step of a flow
   ([factory-sdlc.md](factory-sdlc.md#the-full-test-suite-is-a-flow)). Merging stays the repo's gate's job.
5. **The repo's own gate** — a run's PR is opened by the Open the PR step and merged only by the repo's own gate
   (its CI, its review, the tower or the principal); `factory step publish-release` is refused to an agent.
6. **Limits** — one run per repo and capability (a stale lock from a dead run is taken over), a timeout,
   and the hard `[[budgets]]` that cover the run.

## Commands

| Command | Does |
|---------|------|
| `factory config` | resolved config |
| `factory upgrade scan [--json]` | what can move, how far (patch / minor / major), risky or not, release-notes links |
| `<check> 2>&1 \| factory upgrade deprecations` | deprecation warnings raised from the repo's own code; exit 1 while any |
| `factory efficiency scan [--since 7d] [--all] [--json] [--top N]` | wasted tokens and repeated work in this repo's sessions, its worktrees, factory runs and runtime usage (`--all`: every project), priced; metrics, paths and command names only |
| `factory efficiency show SESSION [--json]` | one session's tool calls: paths, command names, result sizes, cost, flags E (error) P (approval) S (sleep) |
| `factory task …` | the task system ([tasks.md](tasks.md)): `init`, `new`, `start`, `subtask`, `complete`, `close`, `set`, `show`, `check`, `check-pr`, `render`, `exists`; with `system = "commands"` only `new` / `exists`, running the repo's commands with every value shell-quoted |
| `factory sdlc check` · `blocks` · `block REF` · `show P` · `starters` · `new P --from S` · `templates` · `template show\|override NAME` · `sources` | the repo's SDLC ([factory-sdlc.md](factory-sdlc.md)): validate its processes and gates, list blocks and their cards, resolve a process's settings, start a flow from a starter, list and override document templates, list sources |
| `factory step open-pr` · `publish-release` · `add-to-file` · `production-facts` | the delivery Scripts as a flow step runs them, each option defaulting to the step's input of that name ([factory-sdlc.md](factory-sdlc.md#delivery)); `production-facts` keeps the run's environment's facts, only reading. `factory step settings-change` opens a `settings.change` run's change as a PR; `factory step changed` and `deprecations` are the steps of the upgrade and of a flow that calls the full test suite ([factory-sdlc.md](factory-sdlc.md#the-full-test-suite-is-a-flow)) |
| `factory brief RUN [--step S] [--json] [--facts-only]` · `factory inbox [--json]` | what a decision shows, as the Desk shows it; every decision that waits, from sessions and the engine, with its answer command ([factory-sdlc.md](factory-sdlc.md#what-you-see-when-you-decide)) |
| `factory dispatch look` · `start` | the `dispatch` flow's two Script steps, run by the engine inside a flow run ([`[dispatch]`](#dispatch)) |
| `factory doc check [DOC] [--template T]` | every section of the document's template answered (a step's `document` and `template` inputs by default); exit 1 naming each unanswered section ([factory-sdlc.md](factory-sdlc.md)) |
| `factory os check` | no OS-specific code outside `[os] owners` (and `[os.exempt]`, each with why); exit 1 naming each line and the fix |
| `factory notify TITLE MESSAGE` | a desktop notification on this machine, the same command on every OS; printed where it can show none |
| `factory page check PATH` · `factory page style` | a page made for a person, or each page in a folder, draws as written where it is shown (exit 1 naming what would not); the Desk's look as CSS to paste into one ([factory-sdlc.md](factory-sdlc.md)) |
| `factory spec check` | every capability spec in `[specs] dir` is well formed, history-free and proven by tests that exist; exit 1 with each problem and its fix |
| `factory run efficiency [--dry-run] [--keep]` | the efficiency scout unattended: a fresh worktree off `origin/<default_branch>`, `[worktree] setup`, then the agent runs `/factory:efficiency`, files tasks or factory PRs |
| `factory cost [--since 7d\|30d\|month\|today\|DATE] [--by department\|project\|agent\|process\|task\|session\|model] [--json]` | agent spend across every repo on the machine, ranked, with share; USD at API list rates |
| `factory cost budgets [--json]` | every budget's state (word and shape: ✓ Within budget, ! Approaching, ! Near limit, ✕ Over limit); exit 1 while any is over |
| `factory cost page [--since …] [--out PATH] [--open] [--no-landed]` | the costs page, one self-contained HTML file (default `~/.cache/solo/usage/costs.html`) |
| `factory cost org [--json]` | the org as resolved: each department and the skills, subagent types and capabilities it owns |
| `factory cost check --capability C` | exit 1 with the reason when a hard budget stops this repo's C runs |
| `factory ci status [--json]` · `pipeline ID` · `use pool,hosted\|default` · `tick` · `init` · `check` | the repo's CI ([factory-ci.md](factory-ci.md)): where it runs and why, each target's health, runners, pipelines as stages, what is stuck; set the live order; one pass of CI control; write the router workflow; check that every job follows it |
| `factory agent probe [--model M] [--keep]` | one short agent session in a scratch worktree under a real run's settings: runs a fixed set of commands (write, commit, fetch, forge, allowed host; and write outside, unlisted host, credential folder, merge, push to the default branch, force push) and reports from files what ran: 0 when all came out as the config says |
| `factory machine show` · `setup PART …` · `teardown [PART …]` · `resume PART` (`--dry-run`) | set this machine up for the parts it hosts, or leave it: the factory's stages in order, each project's `[machine]` pieces |
| `factory engine backup [--to DIR]` · `uninstall [--dry-run] [--no-backup]` | one archive of the engine (Temporal's databases, the state, `engine.toml`, never a token); remove every engine service, container, volume, build, state and its own config files (`engine.toml`, `engine.env`, `desk.token`; never `machine.toml`, `factory.toml` or a fleet token), after a backup |
| `factory engine install --repo PATH` | the engine runs this repo's flows: each flow's `schedule:` trigger becomes a Temporal Schedule (in the engine's time zone, `engine.toml` `time_zone`, default the machine's), paused until its first run by hand |
| `factory engine flow run` · `status` · `pause` · `resume` · `emit` · `inbox` · `discuss RUN` | run a flow now, see schedules and recent flow runs, pause or resume a flow's schedules (`--repo R --flow P`), send an event, see what waits for you, talk a waiting decision's revision through with the agent that wrote the work, in this terminal ([engine/README.md](../engine/README.md)) |

## Moving to another machine or runner

- **Another machine:** clone solo and run `install.sh` with the parts it should host (it runs
  `factory machine setup` for them): `factory` on the one that runs the schedules and the Desk (the control plane),
  `factory --join URL --as ID --code CODE` elsewhere, and each project's `<owner>/<repo>:production` or `:dev`. Leaving a
  machine is `factory machine teardown` there ([designs/machines.md](designs/machines.md)).
- **Another agent client:** change `[agent] command` (e.g. a different CLI agent that takes a prompt).
- **CI or a cloud box instead of a laptop:** run `factory run efficiency --repo .` from that environment's scheduler; it
  needs git push rights, `gh` auth and the agent's credentials there.
