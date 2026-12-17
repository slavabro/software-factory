# Test suites in CI: sharded by measured time, for any project

**Status:** designed 2026-12-17 (the principal: "is it a generic solution? so future tests or things added would follow? let's design a future proof and scalable solution"; "no technical debt, always the full right solution"). Extends the CI model ([factory-ci.md](../factory-ci.md), D-33); finishes the part of #147 that is *generated workflows* for suites.

## 1. The problem, measured

From a merge to the engine running it took about 6 minutes (#327), and CI was most of it. Its critical path was one job, the
engine's tests: **214 s in one process** (the run's other jobs: 106 s and 69 s). What the measurements said, and what they ruled out:

| Guess | Measured |
|---|---|
| A slow test | The slowest 25 of 395 tests are 85 s of 191 s; the slowest module is 31 s. The time is **flat**: nothing to fix, many things to run side by side. |
| Starting a Temporal test server per test | 0.12 s each, 47 tests use one: 6 s of 200. |
| The deploy | A new build takes 18 s end to end; building its environment is 5 s. |

So the lever is **parallelism**, and the cost of getting it wrong is real: a shard count typed into a workflow is a number
someone must keep right as the suite grows, and splitting by count or by hash balances only on average (a local run of a
hash split took 70 s, 43 s and 87 s).

## 2. Principles

1. **A test is never listed anywhere.** Discovery finds it; a new test runs in some shard by itself.
2. **The shard count is derived, not typed:** from a time budget (what one shard may take) and the suite's measured time.
3. **Balance by measured time,** which CI itself measures on every run. Count and hash are only the cold start.
4. **Nothing silently dropped.** Every run proves the shards together ran every unit exactly once, or fails.
5. **Generic:** any project, any runner (unittest, pytest, a command), any CI system. The factory knows *suites*; a
   provider's workflow is generated glue around them (as the router is).
6. **One owner per fact:** the suite is declared once, in `[ci]`; the check name, the budget, the shard count, the
   workflow, the CI page and the finding all read it.
7. **A suite runs in a process of its own, never in the factory's.** A project's tests may do their setup when they are
   imported (the engine's point their state folders at a temp dir, which protects the real settings only if nothing of the
   factory was imported first). The first version of the runner discovered and ran the suite inside the factory's process;
   its first real run deleted the engine's real `engine.toml` (restored by hand; the engine's own isolation test had
   reported it). So the `unittest` adapter starts a clean interpreter in the suite's folder (`unitrunner.py`, started with
   `-P`, importing nothing of the factory), and a test holds it (`test_a_suite_runs_in_a_clean_process_…`).

## 3. Declared in `[ci]` (only what cannot be derived)

```toml
[ci.suites.engine]
check = "Engine (Temporal workflows)"     # the job (check) it is; shards are its variants: "… (shard 2)"
kind = "unittest"                         # how units are found and a subset run: sfactory/ci/suites.py ADAPTERS
workdir = "engine"                        # where it runs
start = "tests"                           # unittest: discover -s <start> -t <top>
top = "."
setup = ["python3 -m pip install -r engine/requirements.lock -e runtime -e engine mypy==2.4.1"]
budget_seconds = 90                       # what one shard may take; the count follows (ceil(measured total / budget))
max_shards = 6                            # the cost ceiling (a shard also pays its setup)
```

`kind = "command"` takes `list` (prints one unit per line) and `run` (`{units}` is the shard's, space separated), so a pytest or
any other suite needs no factory change (`kind = "pytest"` can be an adapter of its own later). The *unit* is what the
adapter says: for unittest a test class (its fixtures are shared by its tests); for pytest a file.

## 4. The planner (`sfactory/ci/shards.py`, standard library, pure)

- `count_for(total_seconds, budget, max_shards)`: `ceil(total / budget)`, at least 1, at most `max_shards`. No timings yet: `max_shards`.
- `estimate(units, timings)`: a unit with no timing (a new test) is estimated at the median of those that have one.
- `assign(seconds, count)`: longest unit first onto the least-loaded shard (LPT), ties by name: **deterministic**, so every
  shard computes the same plan from the same inputs and no coordination is needed. Guarantee (list scheduling): makespan <=
  total/count + largest unit, and a partition: each unit in exactly one shard.

Shards compute their own share. So the job that decides the count needs no project dependencies and no discovery, which
would serialise a dependency install in front of every shard.

## 5. Timings, and the proof of coverage

Each shard writes `timings-<suite>-<k>.json`: `{suite, shard, of, all: [every unit it discovered], assigned: [its share], seconds: {unit: s}}`
(kept as the CI system's artifact). Three jobs per suite, in a reusable workflow:

1. **plan**: the latest successful default-branch run's timings (merged) -> the count -> the matrix. None yet: the cold start.
2. **shards**: `factory ci shard run <suite> K N`: discovers, plans, runs its share, writes its file.
3. **verify** (always runs): every shard discovered the same `all`; the `assigned` lists are disjoint and their union is `all`;
   the shards that ran are all N. Else the check fails, naming the unit. It writes the merged timings for the next run.

A discovery that differs between shards, a shard that did not run, a unit assigned twice: all fail loudly (Principle 4).

## 6. Provider glue and what is seen

- The factory's `[ci] provider` is the only place that knows how artifacts move. For GitHub Actions: `factory-ci-suite.yml`, a
  reusable workflow written by `factory ci init` from `[ci.suites.*]` like the router, so a project's `ci.yml` says
  `uses: ./.github/workflows/factory-ci-suite.yml` with the suite's name. `factory ci check` fails when a declared suite and
  the workflow disagree.
- The CI pages show a suite as one check with its shard variants, the slowest shard against its budget, and a finding when
  the slowest shard exceeded the budget in the last runs with the count already at `max_shards`: "raise it, or speed a unit".

## 6a. What it costs, measured

The first warm run on this repo (engine suite, 89 units, 3 shards, balanced to within 8%: 1m48 / 1m45 / 1m53) took **251 s end to
end, no faster than the 246 s inline job it replaced**, because the two jobs around the shards added two minutes of fixed cost:
`plan` 31 s and `verify` 88 s, of which the factory's own work was 5 s; the rest was fetching the repository and, above all,
downloading Python 3.15 (19 to 56 s per job: it is not on GitHub's hosted images). So the workflow checks out only the factory's
files in those two jobs, and restores the interpreter from a cache keyed on `.python-version`. Two consequences for how it is used:

- Sharding pays when a suite's time is well over the budget (the fixed cost is paid once, the saving grows with the suite). A suite
  under its budget gains nothing and loses the fixed cost: leave it as an ordinary job and declare it when it grows.
- The cost is per run, not per test: ten times the tests is about the same overhead and the same wall-clock (more shards, the
  ceiling permitting), which is the point of deriving the count.

## 7. Files

| File | What |
|---|---|
| `plugins/factory/sfactory/ci/shards.py` | the planner: `count_for`, `estimate`, `assign`, `plan` |
| `plugins/factory/sfactory/ci/suites.py` | `Suite`, the adapter contract and `ADAPTERS` (`unittest`, `command`), the timings file and `verify` |
| `plugins/factory/sfactory/ci/settings.py` | parses `[ci.suites.<name>]` |
| `plugins/factory/sfactory/ci/cli.py` | `factory ci shard count | run | verify` |
| `plugins/factory/sfactory/ci/write.py` | writes the reusable suite workflow |
| `tests/test_ci_shards.py`, `tests/test_ci_suites.py` | the planner's properties; the adapter contract; verify; settings |
| `docs/factory-ci.md`, `docs/factory-toml.md` | reference |
| `.github/workflows/ci.yml`, `factory-ci-suite.yml` | this repo's three suites (tests, runtime, engine) use it |

## 8. Proofs (what each acceptance claim is tested by)

- Every unit is in exactly one shard, for any units, timings and count (generated cases); deterministic; the same plan from the same inputs.
- Makespan <= total/count + largest unit (generated cases); the count follows the budget and the ceiling; a new unit is estimated, not dropped.
- Each adapter keeps one contract (`SuiteContract`): units are stable and sorted; a subset runs exactly its units; a failing unit fails the run; timings cover what ran. A new adapter is one more subclass of that test.
- `verify` fails for: a missing shard, two shards that discovered different units, a unit assigned twice, a unit assigned to none.
- The repo's own `[ci.suites]` parse, and `factory ci check` fails when the workflow lacks a declared suite.

## 9. Build order

1. The planner, the adapters, the settings and the CLI, with their contract tests. No CI change.
2. The reusable workflow and this repo's three suites on it (the hash split of #337 is the cold start, in the planner).
3. The CI pages: a suite's shards, the slowest against the budget, the finding.

## Checklist

- [x] planner and contract tests
- [x] adapters (`unittest`, `command`), timings file, verify
- [x] `[ci.suites]` settings and reference
- [x] `factory ci shard count | run | verify`
- [x] reusable workflow written by `factory ci init`; `factory ci check` covers suites
- [x] the engine suite on it, #337 closed
- [ ] the root and runtime suites on it
- [x] CI pages and the finding (`view.SuiteRun`: a pipeline shows each suite's shards, its slowest against the budget and the proof; `factory ci pipeline`, the API summary and the Desk's pipeline page)
