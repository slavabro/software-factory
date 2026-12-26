# CI on every project: see it, and choose where it runs

The factory shows every project's CI the same way, whatever CI system runs it: where it runs and why, whether each
place can take jobs, what is queued or stuck, and each pipeline as stages left to right with the gate as its own
shape. A project that declares `[ci]` is also **steered**: you give an order of places to try, and CI control keeps
CI on the first healthy one, moves it when that goes down, and brings it back.

Settings: [`.factory.toml` `[ci]`](factory-toml.md). Design and what comes next: [designs/ci.md](designs/ci.md).
Code: `plugins/factory/sfactory/ci/` (standard library), `engine/engine/workflows/ci.py`, `engine/engine/desk/ci_pages.py`.

## Words

| Word | Means |
|------|-------|
| **CI system** (provider) | What runs the jobs: GitHub Actions today. Everything above it reads one model, so another system is one new provider class |
| **Target** | A place jobs can run. `hosted`: the CI system's own runners (they cost its minutes). `pool`: runners on your own machines, found by a label (free) |
| **Order** | The targets in order of preference. CI runs on the first healthy one |
| **Health** | Whether a target can take jobs now: a pool while at least one of its runners is online; GitHub's hosted runners while GitHub reports no Actions outage. Once refused by GitHub on billing, it stays down until a run there starts, a person sets the order, or `[ci] refused_retry_minutes` passes and it is tried once |
| **Pipeline** | One run of one workflow on one commit; its jobs, where each ran, how long it waited for a runner and how long it took |
| **Stage** | Jobs that became ready together: a job made ready after one of the stage before it finished may need it and starts the next stage; one made ready while that stage was still going shares it. Read from when each job became ready and ended, so it holds for any CI system without reading its workflow files |
| **Gate** | The job merge and deploy wait for (`[ci] gate`, e.g. FamilyOffice's `CI OK`): drawn as ◆ |
| **Stuck** | A job queued past `stall_minutes` that nothing will take, or a run the CI system refused |

## What a run means

A run is read the same way for every project, and the project's own words make it plainer (`.factory.toml`):

```toml
[ci]
plumbing = ["CI retry", "skills / runner"]   # workflows or jobs that only run CI itself: folded away, never a stage

[[ci.stages]]                                # in order; each claims jobs by name (globs)
name = "Checks"
jobs = ["SDLC", "Reuse PR proof", "skills / Skills"]

[[ci.stages]]
name = "Tests"
jobs = ["Python Lint*", "Temporal Tests", "Database Tests", "Frontend Tests"]

[ci.checks]                                  # what a job proves, by name (glob): shown beside it
"Python Lint*" = "lint, then every standalone test"
```

- The provider's own router (`Pick runner`) is always plumbing.
- A job none of the stages claims goes into a stage of the jobs that became ready with it, named after what it holds.
  The gate (`[ci] gate`) always stands last, as ◆.
- A job run across a matrix (`Engine (linux)`, `Engine (macos)`) is one check with its variants. A test suite split into
  shards (`[ci.suites]`, below) is one check with a variant for each shard.
- **Usual** is the median of the same check in the last 10 passing runs of the same workflow on the default branch
  (none from fewer than three); a check at 1.5 times its usual and a minute more is marked ▲ slower than usual.
- The run's first sentence is the decision: `CI OK passed: all 9 checks passed in 2 min 01 s (usual 3 min 42 s)`, or
  `Failed: Engine (macos); 5 other checks passed`.

## How CI control decides

Every minute (the engine's `ci/control` schedule, which exists while some project declares `[ci]`), for each
project that declares `[ci]`:

1. **Choose.** The first healthy target in the order. A target in use that goes down keeps CI for
   `fail_over_minutes` (a pool rebuilding its image, a blip at GitHub), then the next healthy one takes over; a target the CI
   system *refuses* to start jobs on (GitHub's billing: Actions minutes or the spending limit) loses CI at once, since waiting
   does not bring it back, and stays down for three hours after the last refusal, because the failed runs stop being evidence once
   CI has moved off the target (without that CI would flap back on its own and be refused again). When an
   earlier target is healthy again, CI moves back at once. When none is healthy, CI stays and jobs wait in the
   queue: they never run nowhere.
2. **Route.** When the choice changed, it is written where the CI system reads it before any runner exists, and the
   move is recorded with its reason (the project's Changes on the Desk; `factory ci status`).
3. **Rescue.** A job left queued on a target CI moved away from, or a run the CI system refused while CI was
   somewhere that couldn't take it, has its run re-run once: a re-run is placed again. Only the newest run of a
   workflow on a branch is re-run. Nothing is re-run in a project whose jobs don't follow the router.

The order in force is the live one (set on the Desk or with `factory ci use`), else `[ci] order`. `factory ci use
default` (or the Desk's "Back to .factory.toml's order") drops the live one.

Examples: `["pool", "hosted"]`: the free pool first, GitHub's runners while it is down (FamilyOffice).
`["hosted", "pool"]`: GitHub's runners, your own while GitHub is down or out of minutes. `["pool"]`: only your own;
jobs wait while it is down.

## GitHub Actions

Routing lives in repository variables, because GitHub reads a job's `runs-on` before any runner exists (with no
minutes left, no hosted job could run to make the decision):

| Variable | Holds | Written by |
|----------|-------|------------|
| `FACTORY_CI_TARGET` | the target new runs go to | CI control |
| `FACTORY_CI_LIGHT`, `FACTORY_CI_HEAVY` | that target's `runs-on`, as JSON, for short jobs and for test tiers | CI control |
| `FACTORY_CI_ORDER` | a live order (`pool,hosted`); absent: `.factory.toml` | the Desk, `factory ci use` |

**The router** (`.github/workflows/factory-ci-router.yml`, written by `factory ci init` from `[ci]`) is the first job
of every workflow. It reads the variables once per run, so every job of a run lands on the same target; before CI
control first sets them it uses the order's first target, and a fork's pull request always runs on the first hosted
target, never on a pool. Its job is named `Pick runner`. Every other job:

```yaml
jobs:
  runner:
    uses: ./.github/workflows/factory-ci-router.yml
  tests:
    needs: runner
    runs-on: ${{ fromJSON(needs.runner.outputs.heavy) }}   # or .light for short, single-threaded jobs
```

`factory ci check` (run it in the repo's CI) fails when the router differs from what `[ci]` gives, or when a job
names its runner itself, which would leave it behind when CI moves. A reusable workflow takes the router's output as
an input (`runs-on: ${{ fromJSON(inputs.runs-on) }}`).

It also fails when a workflow a pull request starts lacks the factory's concurrency at its top level (the check prints
it word for word):

```yaml
concurrency:
  group: ${{ github.workflow }}-${{ github.event_name == 'pull_request' && format('pr-{0}', github.event.pull_request.number) || github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}
```

A new push to a pull request cancels its older runs. A push (the default branch, the lane's candidates) is a group per
branch that never cancels: a run that started finishes, and of the pushes waiting behind it only the newest runs,
because GitHub replaces a waiting run with a newer one and the newest commit's run tests every commit before it.
Nothing needs a verdict on every commit of the default branch: a release ships the newest that passed, and the lane
reads the newest base commit CI has a verdict on. Each lane candidate has a branch of its own (`lane/<n>`), so each is
tested. A repo with an older block is told to replace it. The router and the suites set none: their
caller's group covers them. A cancelled run is never red for the head after it: CI is judged on the head's own commit,
where a run that goes or passed after the cancel stands for the check, and a cancelled run makes no CI event.

`gh` is the only credential: the user's login on the machine that runs the engine (variables and re-runs need write
access to the repo; reading runners needs admin, as GitHub requires).

## On the Desk

- **CI** (in the menu): every project the engine serves — where its CI runs and whether that is healthy, its order,
  what is stuck, its own runners online, a link to its Settings — then the newest runs across projects. Each run's
  **Progress** names its stages in order with their state, `Checks ✓ → Tests ▶ running → CI OK ◆`: a stage that passed
  shows its shape, any other says its state in a word too.
- **A project's CI**: the finding first, then where CI runs (its targets and their health, and the order as buttons
  that switch it at once, live), its **Settings**, what is stuck with what to do, its runs and its runners.
- **Settings** is one form for the project's `[ci]`: the order the file gives, fail-over and stuck times, the gate,
  each target's labels, its stages, what each check proves and its plumbing. **Review changes…** shows each change
  before → after; **Open the PR** saves them as one PR to `.factory.toml` (and the router workflow when its fallback
  changes), which applies once merged. A line you didn't change is kept exactly as written, comments included.
- **A run**: the decision first, then each stage as a table of its checks with what each proves, its variants and
  its time against its usual; the time line and the mechanics folded away.

A project without `[ci]` is shown, not steered: its page says what to add.

## Commands

| Command | Does |
|---------|------|
| `factory ci status [--json]` | where CI runs and why, each target's health, runners, recent pipelines with their stages, what is stuck, the last changes |
| `factory ci pipeline ID [--json]` | one pipeline's stages and jobs |
| `factory ci use pool,hosted` · `factory ci use default` | the live order; CI control routes by it at once |
| `factory ci tick` | one pass of CI control now (what the engine does every `poll_seconds`) |
| `factory ci init` | write the router workflow from `[ci]`, and the suite workflow when `[ci.suites]` declares a suite |
| `factory ci check` | `[ci]` is valid, every job follows the router and every pull request workflow cancels its superseded runs; exit 1 with each problem |

## Adding

- **A CI system:** a `Provider` subclass in `sfactory/ci/` (reads: pipelines, jobs, runners, health, the routing
  state; changes: route, set the order, re-run; the router files and their check) and its name in `PROVIDERS`. The
  model, policy, graph, CLI, engine and Desk need no change.
- **A kind of target:** a `Kind`, its keys in `settings.TARGET_KEYS`, and how each provider places jobs on it and
  tells its health.

## Test suites in shards

A check that is a test suite can be declared in `[ci.suites.<name>]` ([factory-toml.md](factory-toml.md#ci)), and then no
number of jobs and no list of tests is written anywhere: the suite's units are found on each run, the shard count is
`ceil(measured total / budget_seconds)` (never past `max_shards`; with no timings yet, the ceiling), and the units are
balanced by their measured seconds, longest first. Every shard computes its own share from the same inputs. The runs'
timings are kept by CI, and a final job proves the shards together ran every unit exactly once, failing otherwise.
`factory ci shard count | run | verify` are the three steps, and `factory ci init` writes the reusable workflow that runs them as
three jobs (`plan`, the `shard` matrix, `verify`), from `[ci.suites]`, for a job that `uses:` it; `factory ci check` fails
when it was edited or a declared suite has no caller. The caller must grant `actions: read` (the plan job reads the last
run's timings; a called workflow cannot hold more than its caller), and its runners need `gh`; design and proofs: [designs/test-sharding.md](designs/test-sharding.md).
