# #363: Loops re-run only what a change invalidates: per-step inputs, context and re-run policy in the flow model

**Design:** awaiting review

## Description

When a person answers "changes" at an approval, the run goes back to a named step and every step after it runs again in
full: the design review (every lens, Opus), the report, and so on. Only the step the run returns to is told what sent it
back (`flow.reentry`); the steps after it get nothing about what changed, so they cannot do less, and the flow cannot
tell which of them the change touched. Cost and wait grow with every round.

This design adds the generic base for smart flow graphs: each step **declares what it reads and what it makes**; the
engine **fingerprints** a step's reads when it is entered and keeps a **ledger** of what each attempt read and made; a
per-step **re-run policy** decides, from the ledger, to run, keep or run only part of a step; a per-step **context**
setting says what a re-entered step is told; an optional **triage** step turns the person's words into a **re-run plan**
that can only add work, or narrow a step whose author opted in; every decision is a line in the run log; the person can
force a full re-run. The default stays "run again": nothing is skipped unless the flow's author said so. The design
approval loop is the first consumer, the merge approval loop the second.

## Prior art

What each system does about the same question (when is work stale, how is a loop re-entered, how is feedback carried),
and what this design takes. Sources are the pages read for this design (2026-12-17).

| System | What it does | Source |
|---|---|---|
| Temporal | **Reset** ends an execution and starts a new one with the same ID: history is copied up to the reset point, everything after is discarded, signals can be re-applied. Reset points are workflow-task boundaries only. **Continue-As-New** starts a fresh history with the same ID to bound size; signal/update handlers must drain first. | [Events and Event History](https://docs.temporal.io/workflow-execution/event), [Continue-As-New](https://docs.temporal.io/design-patterns/continue-as-new), [CLI `workflow reset`](https://docs.temporal.io/cli/workflow) |
| Airflow | **Clear** a task with Upstream / Downstream / Recursive / Only-failed to choose the re-run set; the author does not declare staleness, the operator picks the scope at clear time. Clearing also clears setup/teardown. | [Rerun DAGs and tasks](https://www.astronomer.io/docs/learn/2.x/rerunning-dags), [Setup and teardown](https://airflow.apache.org/docs/apache-airflow/stable/howto/setup-and-teardown.html) |
| Dagster | An asset is **unsynced** when its `code_version` differs from the one at its last materialization, or a parent has a new **data version**. Data version defaults to a hash of code version + input data versions; user code may supply its own, so an unchanged output stops propagation. No code version = assumed changed. Staleness is not transitive. | [Asset versioning and caching](https://docs.dagster.io/guides/dagster/asset-versioning-and-caching), [Assets API](https://docs.dagster.io/api/dagster/assets) |
| Prefect | A **cache key** from a `cache_policy`: `INPUTS` (hash of runtime inputs), `TASK_SOURCE` (the task's own code), combined with `+`, subtract named inputs with `-`; default adds `RUN_ID`. | [Task caching](https://docs.prefect.io/v3/concepts/caching) |
| Argo Workflows | **Memoization**: a template's outputs cached under a key in a ConfigMap; a hit skips the step. | [Memoization](https://argo-workflows.readthedocs.io/en/latest/memoization/) |
| AWS Step Functions | **Redrive** restarts a failed execution from the failed state with the same input; successful states are not re-run; refused if the definition changed. | [Redrive executions](https://docs.aws.amazon.com/step-functions/latest/dg/redrive-executions.html) |
| Bazel | An **action** declares inputs, outputs, command line and environment; the action cache maps the action hash to its result, a content-addressable store holds outputs; only whitelisted environment is part of the key; a changed input mid-build can poison the cache. Supports early cutoff. | [Remote caching](https://bazel.build/remote/caching), [Build Systems à la Carte](https://www.microsoft.com/en-us/research/publication/build-systems-a-la-carte/) |
| Nix | Input-addressed derivations rebuild on any input change; **content-addressed derivations** add early cutoff (stop when the output is identical). Still experimental. | [CA derivations](https://wiki.nixos.org/wiki/Ca-derivations), [Tweag](https://tweag.io/blog/2021-12-02-nix-cas-4) |
| Salsa (and Skip) | **Red-green**: one revision counter; a query is re-verified by checking whether its recorded dependencies changed, walking only as far as a dependency actually changed (**early cutoff**); an unchanged result is **backdated** so dependents do not re-run. | [How Salsa works](https://rustc-dev-guide.rust-lang.org/salsa.html), [Durable incrementality](https://rust-analyzer.github.io/blog/2023/07/24/durable-incrementality.html), [Incremental computation: the essence](https://arxiv.org/html/2312.07946v2) |
| LangGraph | A **checkpoint** per super-step in a thread; **time travel** = replay from a checkpoint or **fork** it with modified state; `interrupt()` re-runs the whole node on resume, the resume value is its return; **reducers** merge updates into state. | [Persistence](https://docs.langchain.com/oss/python/persistence), [Time travel](https://docs.langchain.com/oss/python/langgraph/time-travel), [Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) |
| Gerrit | New patch set: approvals are **copied** when the change kind says the code did not change (`copyCondition`: `changekind:NO_CODE_CHANGE`, `TRIVIAL_REBASE`, ...), else the vote is stale and review is asked again. | [Gerrit commit: copy approvals on trivial rebase](https://opendev.org/opendev/gerrit/commit/f5c08415e0b9e71d260de3b32a2031ae85fd8136), [copyCondition](https://gerrit.googlesource.com/gerrit/+/c429ff33d944272b1f4da9f84f904f6403919ea3%5E%21) |
| GitHub | Branch protection **dismisses stale approvals** when the diff or merge base changes (all-or-nothing; a request for "keep it if the file changes are identical" is open). Files are marked **viewed** and show "changed since last view"; review extensions offer "changes since last review". | [About protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches), [Community #12876](https://github.com/orgs/community/discussions/12876), [Mark files as viewed](https://github.blog/news-insights/product-news/mark-files-as-viewed/) |
| Agent context | Anthropic: the smallest set of high-signal tokens; **compaction**, **structured notes kept outside the window**, **sub-agents** that return a condensed summary. | [Effective context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) |

What was not found, and so is a stated gap: no source describes a person's free-text feedback being turned into a
re-run set by a model with a safe default; Gerrit and GitHub decide by change kind or diff, not by what the reviewer
asked. That part (triage) is this design's own, and is bounded accordingly (section "Triage").

### Which choice follows or departs from which

| Design choice | Follows | Departs from |
|---|---|---|
| Declared reads become a **fingerprint of content digests**, checked when the step is entered | Bazel (action key from declared inputs), Prefect (`INPUTS` key), Dagster (data version = hash of inputs + code) | Airflow (the operator, not the author, picks scope) |
| Fingerprint also holds a **code version** (skill text, guidance, instructions, model) | Dagster `code_version`, Prefect `TASK_SOURCE`, Bazel (command line is part of the key) | Dagster's "no version = changed" is kept, not relaxed: unreadable = run |
| **Verifying trace, checked in flow order** when a step is entered; no graph walk | Salsa red-green and the verifying-trace rebuilder of Build Systems à la Carte; a flow is an ordered list, so order is the topological order | Bazel's restarting scheduler (no restarts needed) |
| **Early cutoff**: downstream compares the digest of what an upstream *made*, not whether it ran | Salsa backdating, Nix CA derivations, Bazel | Dagster, where only a user-supplied data version cuts off |
| **Event-like inputs** (a person's words, a decision) digest their sequence number as well as content | Salsa's revision counter (a changed input is a new revision even if equal) | Prefect/Bazel pure content keys: the same words said twice must still re-run |
| Default policy `always`; `if-changed` is opt-in per step | Dagster (unknown = changed); Step Functions refuses redrive if the definition changed | Prefect/Argo, where caching is the thing you switch on but keyed by inputs only |
| **`scoped` re-run by part** (a lens, a file) | Dagster partitions; Airflow mapped tasks; Gerrit's change kind picks which votes survive | Dagster's gap (a new code version cannot backfill only some partitions): here the plan names the parts |
| **Triage plan may only add work**, except on a `scoped` step whose author opted in; unsure or invalid = full | Gerrit/GitHub (stale = safe; keep only when proven), Step Functions (refuse when unsure) | Nothing found does this from free text; bounded by `full_after` and the principal's force flag |
| **`full_after`**: after N partial passes of a step, the next is full | Video key-frames; Airflow's "recursive" full clear as the escape; not in any cited system | n/a, our own bound on drift |
| **Kept steps are recorded rows** (result `kept`, why, which attempt stands) | Argo/Prefect cache-hit markers; LangGraph checkpoints as the history of what ran | Temporal reset, which discards history after the point; the run log keeps everything |
| **Decisions made in the `flow_next` activity**, workflow loop unchanged | Temporal practice: logic in activities, recorded in history | Temporal Reset/Continue-As-New, which rewrite history and are not needed: the engine's workflow already ends at each human wait and a new one starts on the same run, and re-run decisions are rows in the run log, not history surgery |
| **Context items** (words, reason, previous, delta, kept, scope, menu) by name, per step | LangGraph state with reducers (feedback merged into state), Anthropic notes + condensed summaries (the step gets files and a delta, not the history) | LangGraph `interrupt()` re-running the node blind: here a re-entered step is told what changed |
| **Force-full flag on the answer** | Airflow "Recursive/Downstream" operator choice; Temporal reset as the operator's override | n/a |
| Ledger beside, not instead of, the run log's `outputs` | Dagster materialization events; Bazel action cache | n/a |

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `plugins/factory/sfactory/rerun.py` | Create | The generic base: types, `fingerprint`, `decide`, plan parsing, the `Ledger` port and its in-memory implementation, the `Probe` port. Pure; no I/O. |
| 2 | `plugins/factory/sfactory/areas.py` | Create | Registry of named repo areas an input can read (`design`, `repo`, `docs`); each returns path globs for a run. |
| 3 | `plugins/factory/sfactory/contexts.py` | Create | Registry of context items (`reason`, `words`, `previous`, `delta`, `kept`, `scope`, `menu`), each `make(...) -> str`, bounded. |
| 4 | `plugins/factory/sfactory/digests.py` | Create | The real `Probe` (run log, git tree, kept files) and the table of digest functions keyed by input form. |
| 5 | `plugins/factory/sfactory/runlog.py` | Modify | The `ledger` table and its functions (the one store; `rerun.Ledger` implementation); result word `kept`. |
| 6 | `plugins/factory/sfactory/sdlc.py` | Modify | New step settings `rerun`, `context`, `writes`; new input forms `area`, `words`; validation; `PARTS`-free (parts come from the block). |
| 7 | `plugins/factory/sfactory/flow.py` | Modify | `_advance` consults `rerun.decide` on entry and records `kept`/`skipped`; `begin` writes the ledger entry; `_close_outputs` stores made digests and a plan; `context()` uses the registry; `answer(..., rerun=)`. |
| 8 | `plugins/factory/sfactory/outputs.py` | Modify | `tree_digest(root, tree_id, globs)` and `delta_patch(...)` beside `snapshot`/`changes` (one owner of git tree reads). |
| 9 | `plugins/factory/sdlc/blocks/triage.toml` | Create | The triage block: an agent step on the cheap tier. |
| 10 | `plugins/factory/skills/triage/SKILL.md` | Create | How to read a change request and the menu and write `rerun-plan.json`; unsure means full. |
| 11 | `plugins/factory/skills/review-design/SKILL.md` | Modify | Honour the scope the engine gives (`scope` context: run these lenses, the others' verdicts stand). |
| 12 | `plugins/factory/skills/review-code/SKILL.md` | Modify | Same, for the review gate (second consumer). |
| 13 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | Declare reads, makes, policy and context on the steps of both loops; add the two triage steps; point both `changes` exits at them. |
| 14 | `plugins/factory/sdlc/catalog.toml` | Modify | `rerun_policies`, `context_items`, `full_after` default, `human_outcomes` unchanged. |
| 15 | `engine/engine/models.py` | Modify | `FlowInput.answer_rerun: str = ""`. |
| 16 | `engine/engine/workflows/flow.py` | Modify | Pass `answer_rerun` to `flow_answer` (one line; workflow is pinned). |
| 17 | `engine/engine/activities/flows.py` | Modify | `flow_answer` passes it to `flow.answer`; `flow_next` returns the kept steps it recorded (log only, no behaviour). |
| 18 | `engine/engine/ops.py` | Modify | `answer_flow(..., rerun="")`. |
| 19 | `engine/engine/api.py` | Modify | Answer endpoint gets a `rerun` field (`""` or `all`). |
| 20 | `engine/engine/cli.py` | Modify | `factory engine flow answer --full`. |
| 21 | `engine/engine/desk/inbox_pages.py` | Modify | A "Run every step again" box on the answer form; the run page lists ran / kept / why. |
| 22 | `tests/test_rerun_contract.py` | Create | Contract suites for the decision, the ledger, digests, context items. |
| 23 | `tests/test_rerun_flow.py` | Create | The loop scenarios through the real `advance`, `begin`, `end`, `answer` on a temp run log. |
| 24 | `tests/test_sdlc_rerun.py` | Create | Validation of the new settings and input forms; the shipped flow's declarations. |
| 25 | `engine/tests/test_flow_rerun.py` | Create | The workflow on the test environment: a kept step never reaches the workflow; replay of a recorded history. |
| 26 | `docs/factory-sdlc.md` | Modify | Settings table, input forms, the loop section, the run log words. |
| 27 | `docs/designs/delivery-flow.md` | Modify | The two loops and the triage step in the flow's description. |
| 28 | `plugins/factory/sfactory/tasks/board.py` | Modify | `design_folder(cfg, key)`; `tasks/cli.py` `design_path` calls the same code (one owner of where a design lives). |

Files 1-8, 22-24 are the base; 9-13 the design loop; the merge loop is steps in file 13 plus file 12. See Open Questions
for the proposed split into three tasks.

## Technical Design

### The idea in one paragraph

A step is a function of what it reads. If everything it reads is byte-for-byte what it read last time, and the step's
own definition has not changed, running it again would only repeat itself (agents are not deterministic, so "repeat" means
"spend money to get a different phrasing of the same answer"). So the engine remembers, per step attempt, a digest of each
declared read and of each made output (the **ledger**), and when the run enters a step again it compares. The comparison
is in flow order, so an upstream step that re-ran but made identical output cuts off everything downstream (early cutoff).
The author chooses per step how much to trust that (`always`, `once`, `if-changed`, `scoped`, `again`). The person's words
and a cheap triage step can add work and, only where the author allowed it, narrow it.

### Who owns what

| Layer | Owns | Does not |
|---|---|---|
| `rerun.py` (model + ports) | The types, `fingerprint`, `decide`, plan parsing, `Ledger` and `Probe` ports, in-memory ledger. No I/O, no clock. | Reading git, the run log or files |
| `digests.py`, `outputs.py` (providers) | Reading the world: file bytes, git trees, the person's words, data. One digest function per input form (a table keyed by `sdlc.INPUT_FORMS`, held by `closed.covering`). | Deciding anything |
| `runlog.py` (store) | The `ledger` table: the only SQL for it. | Meaning of a row |
| `sdlc.py` (settings) | What a step may declare and its validation; the catalog's vocabularies. | Running |
| `flow.py` (service of the session runner, shared with the engine) | When to ask `decide`, recording `kept`/`skipped`, writing the ledger at `begin`/`end`, building the prompt's context, taking the answer's `rerun` flag. | Workflow-level control flow |
| `contexts.py`, `areas.py` (registries) | What a context item or area is; one row per name. | Whether a step uses it |
| `engine/workflows/flow.py` (Temporal) | Unchanged loop: `flow_next` → run → `flow_end`. One new field forwarded on an answer. | Any decision about re-running |
| `engine/activities/flows.py` | `flow_next` calls `advance`, which records the kept steps as run-log rows before returning the next step to run. | Policy |
| Blocks + skills | `triage` and the scope behaviour of the two review skills. | Policy |

### Determinism, replay and idempotence (Temporal)

- **The workflow stays a pure loop.** Every re-run decision is made inside the `flow_next` activity (through
  `flow.advance`), so its result is recorded in the history and replay never recomputes it (practices
  `workflows.deterministic`, `workflows.effects-in-activities`). A kept step is never returned to the workflow: `advance`
  writes its `begin`/`end` rows (as it already does for a `when`-skipped step) and goes on to the next entry.
- **Retried activity changes nothing** (`workflows.idempotent-activities`). `advance` holds `_one(run.id)`, re-reads the
  run, and the last row it sees is the kept row, so a second try continues from there. The ledger row is written in the
  same call as the kept row, keyed by `(run, seq)` with `INSERT OR IGNORE`; a crash between the two is healed by
  `rerun.heal` (below) on the next `advance`, which writes the missing ledger row from the kept step row.
- **One input object** (`workflows.one-input`): the only workflow-visible change is `FlowInput.answer_rerun: str = ""`,
  default empty, so open executions and recorded histories still load. The workflow is `VersioningBehavior.PINNED`, so an
  open execution finishes on the build it started on; a replay test with a recorded history proves the new build also
  replays the old one (`workflows.versioning`, `workflows.tests`).
- **Config at start** (`workflows.config-at-start`): policy, parts and context come from the flow as pinned at the run's
  start (`pin_run`, #359), read in the activity, never in workflow code.
- **No clock, no randomness** in `rerun.py`; a timestamp, when needed, is the run log's own.

### Declarations: what a step reads and makes

The flow model already has the vocabulary; the design completes it and makes it the one source of truth.

| Declaration | Setting | Status |
|---|---|---|
| Reads: a file an earlier step kept, a template, a source, a repo path, run data, a person's decision, literal text | `inputs` (existing forms `from`, `template`, `source`, `path`, `data`, `decision`, `text`) | exists; each form gains a **digest** |
| Reads: a named **area** of the repo (the task's design folder, the whole tree, the docs) | `inputs` new form `{"area": "design"}` | new |
| Reads: **the person's words** at a human step | `inputs` new form `{"words": "approve"}` | new |
| Makes: files kept in the step's output folder | `makes` | exists; each made file gets a digest |
| Makes: repo areas the step may change | `writes: ["design"]` (area names) | new; optional; digested at the end for early cutoff and shown in the graph |
| Policy | `rerun` | new |
| Context | `context` | new |

An **area** is a name, not a path, because the flow is generic and a project's folders are its own (the design folder's
pattern is `tasks.toml` `designs`, one owner). `areas.py`:

```python
# plugins/factory/sfactory/areas.py
"""Areas: a named part of the run's repo that a step reads or writes, as path globs. The flow names an area; the project's
settings say where it is, so no flow, check or skill here names a project's folder.

    AREAS: {name: Area}        what each area is, for `factory sdlc check` and the block card
    globs(name, project, run) -> list[str]   the area's path globs for the run's subject; [] when it has none
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import sdlc
from . import runlog
from .tasks import board as board_mod


@dataclass(frozen=True)
class Area:
    does: str
    globs: Callable[[sdlc.Project, runlog.Run], list[str]]


def _design(project: sdlc.Project, run: runlog.Run) -> list[str]:
    folder = board_mod.design_folder(project.cfg, run.on("task"))  # the folder `factory task design-path` prints a file of
    return [f"{folder.as_posix().rstrip('/')}/**"] if folder else []


def _everything(project: sdlc.Project, run: runlog.Run) -> list[str]:
    return ["**"]


def _docs(project: sdlc.Project, run: runlog.Run) -> list[str]:
    return list(project.cfg.docs_globs) or ["docs/**", "**/*.md"]


AREAS: dict[str, Area] = {
    "design": Area("the task's design folder: the design, its review page and its mockup", _design),
    "repo": Area("every file in the run's checkout", _everything),
    "docs": Area("the project's documents", _docs),
}


def globs(name: str, project: sdlc.Project, run: runlog.Run) -> list[str]:
    if name not in AREAS:
        raise KeyError(f"no area `{name}` (known: {', '.join(sorted(AREAS))})")
    return AREAS[name].globs(project, run)
```

(`board_mod.design_folder(cfg, key)` is a new small function in `plugins/factory/sfactory/tasks/board.py`: the parent of what `find_design` returns, or of the pattern's path when no file exists yet. `design_path` in `tasks/cli.py` is changed to call the same code, so where a task's design lives stays one owner's.)

### The fingerprint

```
fingerprint(step) = sha256( canonical-json {
    "v": 1, "step": id, "block": block id,
    "code":   digest of [skill text, the project's guidance file for it, `instructions`, `model`],
    "inputs": { name: digest of the input's value, for every tracked input } } )
```

- A **digest of an input** is of its **content**: a `from` file by its bytes; a template or source by the file written;
  `text` and `data` by the string; an `area` by the sorted list of `(path, blob id)` of the files in the working tree
  (`outputs.snapshot` gives the tree id, committed or not) that match its globs; a `path` by the same for that path.
- A **`decision`** or **`words`** input digests `(seq of the answer row, outcome or text)`. The sequence number is part of
  it on purpose: the same sentence said at two rounds is two requests (the same reason Salsa advances a revision on every
  set, equal or not).
- **Unavailable is not unchanged.** A digest that cannot be made (file missing, git error, skill unreadable) is
  `None`; a fingerprint with any `None` is `None`, and `decide` runs the step (`inputs-unavailable`). Same rule as
  Dagster's "no code version: assume changed".
- **Not every input counts.** `rerun.ignore: ["body"]` leaves named inputs out (Prefect `INPUTS - 'x'`), for an input
  given for information.
- **Model is part of the code version**: a stronger model on the step is a changed step. Everything else about the run
  (time, attempt number, the run id) is deliberately not.

### The ledger

One table, `ledger`, in `runlog.py` (the one owner of the run log's SQL), one row per decision about a step entry:

```
ledger(run TEXT, seq INTEGER, step TEXT, attempt INTEGER, kind TEXT,        -- ran | kept | skipped | plan | force
       fingerprint TEXT, inputs TEXT, made TEXT, parts TEXT, streak INTEGER,
       why TEXT, words TEXT, stands INTEGER, plan TEXT,
       PRIMARY KEY(run, seq))
```

- `ran`: written at `begin` with the fingerprint and the digest of each input; `made` is filled at `end` (digest of each
  `makes` file and `writes` area). `parts` are the parts the step was asked to run (empty: all); `streak` the number of
  consecutive partial runs of this step including this one.
- `kept`: `stands` is the `seq` of the attempt whose result still stands; `why` a closed code (below); `words` the
  sentence the run log shows.
- `skipped`: a `when` that is not set, or an `again` step on the first pass.
- `plan`: the validated re-run plan, with the `seq` of the human answer it answers (JSON).
- `force`: the person asked for every step again; its `seq` is that of the answer row.

`runlog.py` already adds columns with `DEFAULT` in its schema string; the table is `CREATE TABLE IF NOT EXISTS`, so an
existing run log gains it on first connect and old runs simply have no ledger rows (every step then has "no previous
record": run). No data migration is needed; that is stated here because the repo's rules ask for one wherever stored data
changes.

### Re-run policy

`rerun` is a common step setting (all kinds; a human step may only be `always`: a decision is asked, never kept).

```json
"rerun": {"policy": "scoped", "parts": "lenses", "full_after": 2, "ignore": []}
```

| Policy | Meaning on **re-entry** (the step ran in this run before and ended `ok`) | Default? |
|---|---|---|
| `always` | Run again. | yes (today's behaviour) |
| `once` | Keep. The step does the same thing every time (put the task in progress). | |
| `if-changed` | Run when the fingerprint differs from its last run's, or the plan names the step. Else keep. | |
| `scoped` | As `if-changed`, but run only the **parts** affected: the plan's parts for the step, else the parts whose watched paths intersect the change. The unaffected parts' verdicts stand. After `full_after` consecutive partial runs the next is full. | |
| `again` | Run only when the run has come back to it (some later step has ended); skipped the first pass. For a step that exists for a loop, such as triage. | |

First entry is always a run. A previous attempt that did not end `ok` is always a run. A step whose `requires` is unmet is
not kept: it runs and fails there with its reason (`flow.unmet`), so a kept step never hides a withdrawn decision.

**Parts.** A block or step that offers parts names a *part provider*, `rerun.parts: "lenses"`, a row in a registry in
`contexts.py` like sources: `PARTS: {name: Parts}` where `Parts.watches(project, run) -> dict[part, list[glob]]`. The
shipped provider `lenses` maps every applicable reviewer lens (`lenses.effective`) to the globs it reviews. A step with
`scoped` and no provider is refused by `sdlc check`.

**Decision table** (`rerun.decide`, in this order, first match wins; "plan" is the plan in force, below):

1. `again` and the run has not come back: **skip** (`first-pass`).
2. The answer was forced (`force` row for the latest human answer), or the plan is `full`: **run** (`forced`, `plan-full`).
3. `always`: **run** (`policy-always`).
4. No previous `ran` entry: **run** (`first-entry`). Previous did not end ok: **run** (`previous-not-ok`).
5. `once`: **keep** (`policy-once`). `again` (came back): **run** (`loop-step`).
6. Fingerprint unavailable: **run** (`inputs-unavailable`).
7. `if-changed`: changed inputs (by name) or the step is in `plan.rerun`: **run** (`inputs-changed: design, words`, or
   `plan-names-step`). Else **keep** (`inputs-same`, `stands` = the previous attempt's seq).
8. `scoped`: nothing changed and not in `plan.rerun`: **keep** (`inputs-same`). Otherwise the parts are the plan's parts
   for this step if the plan has an entry (an empty list means "nothing needed": **keep**, `plan-no-part`), else the parts
   whose watched globs intersect the paths changed since the step's last run, else all parts. If the previous entry's
   `streak >= full_after`: all parts (`full-after`). All parts is a plain **run**; fewer is **run** with `parts`.

The plan can add (rule 7, `plan.rerun`) and can narrow only in rule 8. It never turns a changed `if-changed` step into a
kept one, and never touches an `always` step: a flow author who wrote `always` is never overridden by a model.

### Triage and the re-run plan

Triage is an ordinary **agent step** of the flow, not a new kind: the block `factory:triage` (cheap tier), placed before
the step a loop returns to, with `rerun: {"policy": "again"}` so it costs nothing on the first pass. The human step's
`changes` exit points at it, so no graph feature is needed: the run goes to triage, then on to the step after it.

It reads the person's words (`{"words": "approve"}`), what changed since the loop's steps last ran (`delta` context) and
the **menu** (a context item listing every later step of the loop with its policy, reads, parts), and keeps one file,
`rerun-plan.json` (the reserved name `rerun.PLAN_FILE`, like `result.json`):

```json
{"mode": "partial", "rerun": ["report"], "parts": {"review": ["designer"]}, "reason": "the person asked to reword the screen copy and add a mockup note"}
```

- `mode` is `full` or `partial`. **Anything else is full:** a missing file, invalid JSON, an unknown step id, a part the
  provider does not offer, a step that is not `if-changed`/`scoped` named under `parts`. `_close_outputs` validates it
  with `rerun.parse_plan` and stores the validated plan, or a `full` plan with `reason: "invalid: ..."`. A triage step that
  fails, times out or runs over budget ends the run `failed` like any step; it never produces a silent partial.
- The plan binds to the human answer it answered (`answer_seq`: the latest ended human step's row before triage's). The
  plan in force is the latest plan whose `answer_seq` equals the latest human row's `seq`. A plan from an earlier round is
  never in force.
- Triage is told: when unsure, `full`. The engine's own rules keep that safe: `partial` can only name steps to *add*, or
  parts to *narrow* on a `scoped` step, and `full_after` and the force flag bound the drift.

### Context: what a step is told

`context` is an agent-step setting listing context items by name. The default is the whole list; a step trims it to spend
fewer tokens. Items are rows of `contexts.CONTEXT` (a table keyed by the closed list `catalog.context_items`, held by
`closed.covering`, so a new item is a row or nothing starts).

| Item | What the step is told (empty when there is nothing to say) |
|---|---|
| `reason` | Why it runs again: a failed or rejected step and its note (today's `flow.reentry` text, moved here). |
| `words` | The person's words since this step last ran (a file, with its path), from the human answers' kept notes. |
| `previous` | Its own last attempt: the output folder, the kept files, the summary. |
| `delta` | What changed in the step's reads since it last ran: the changed paths and a patch file (cut at `MAX_BYTES`), restricted to the step's areas. |
| `kept` | Which steps were kept this pass and why, and the attempts whose results stand (their kept files). |
| `scope` | For a `scoped` step: the parts to run, and for each part not run, its last verdict's file. |
| `menu` | For a step that makes `rerun-plan.json`: the later steps of the loop with policy, reads, parts. |

First entry gets none of them (they are all empty). On re-entry every item that has content is written into the step's
inputs folder and named in the prompt's context block, so the step reads files it needs and the prompt stays short
(Anthropic's "smallest set of high-signal tokens", structured notes outside the window). Every item is bounded
(`contexts.MAX_ITEM_BYTES`, with a line saying it was cut).

### The run log: what was kept, what re-ran, why

Every entry of a step is a row, kept or run. `kept` is a new result word: `_after` treats it like `ok` (go to the
following step); `NOT_A_MISS` and the spend tables count it as zero. Its ledger row says why in a closed code from
`rerun.WHY` (`inputs-same`, `policy-once`, `plan-no-part`, ...) and words:
`kept: its reads are the same as at attempt 1 (design, review); the result of seq 7 stands`. The run page, `factory run
show` and the Desk list ran / kept / skipped with the reason; `flow.context` tells the step what was kept, so an agent is
never led to believe a stale verdict was fresh. The per-step spend already splits by recorded run, so a kept step is a
visible zero.

### The principal can force a full re-run

`answer(..., rerun="all")` writes a `force` row for the answer. The Desk answer form has a box "Run every step again";
the API and `factory engine flow answer --full` carry the same field. A forced round runs every step the run enters,
including `once` steps, with no triage plan used. The person's decision is the record, as for `binds`.

### How the design approval loop uses it (first consumer)

```
start → triage (again, haiku) → design (always) → review (scoped: lenses) → report (if-changed) → approve ── approved → build
                 ▲                                                                                  │
                 └────────────────────────────── changes ───────────────────────────────────────────┘
```

| Step | Reads | Makes / writes | Policy | Context |
|---|---|---|---|---|
| `triage` | `words` of `approve`; area `design` | `rerun-plan.json` | `again` | words, delta, menu, previous |
| `design` | `words` of `approve`; its own previous | writes area `design` | `always` | reason, words, previous, delta |
| `review` | area `design` | review findings; writes area `design` | `scoped` over `lenses` | scope, delta, kept, previous |
| `report` | area `design`; the review's findings file | the report | `if-changed` | delta, kept |
| `approve` | n/a | decision | `always` (human) | n/a |

What a typical "changes" round does, by cases (the safety rule applies to all: unsure or invalid is full):

- *Wording of the design only:* design runs; triage says partial, no lens parts needed except the one whose area was
  edited; review runs that lens; report refreshes (its read, the design area, changed).
- *The person's words change nothing in the files* (they asked a question the design answers): design runs, makes an
  identical area digest (early cutoff): review and report are kept; the person sees the design again with the answer.
- *A new section about an unreviewed area:* triage names that part; every other lens's verdict stands.
- *Vague words ("this isn't right"):* triage writes `full`; everything runs as today.
- *Every `full_after` + 1 partial round:* a full review.

Expected saving: the review (Opus, one subagent per lens, then a coherence pass) is the dominant cost of a round, and a
partial round runs one lens of several. The report and design always run when the design changes. This is an expectation,
not a measurement: the build adds no instrumentation of its own because the run log's per-step spend, with `kept` rows
at zero, is the measure (acceptance criterion 13 reads two real runs with it).

### The merge approval loop (second consumer)

`approve-merge` `changes` returns to `build` through a second triage step placed before `build`. Declarations:

| Step | Reads | Policy |
|---|---|---|
| `triage-build` | `words` of `approve-merge`; area `repo` | `again` |
| `build` | `decision` of `approve`; `words` of `approve-merge`; the design | `always` |
| `docs` | area `repo` | `if-changed` |
| `verify` | area `repo` | `if-changed` (the gate is a function of the tree; an identical tree keeps the green result) |
| `complete` | area `repo` | `if-changed` |
| `gate` (review gate) | area `repo` | `scoped` over `lenses` (a lens whose globs the diff since the last gate does not touch keeps its verdict) |
| `open-pr`, `name-in-pr` | the branch head | `if-changed` |
| `report-merge` | area `repo`; gate findings | `if-changed` |

`approve-merge` binds to the head, so a changed head asks again whatever was kept; a kept `verify` never lets a merge
through on a different tree because its fingerprint includes the tree.

### Code examples

```python
# plugins/factory/sfactory/rerun.py
"""Re-running only what a change invalidates: the generic base (docs/designs/363-*). Pure: no I/O, no clock.

    fingerprint(step, code, inputs) -> str|None   a step's reads as one digest (None when any read is unavailable)
    decide(facts, previous, plan)   -> Decision   run, keep or skip, and why, from the policy, the ledger and the plan
    parse_plan(text, steps)         -> Plan       a triage's file as a validated plan; any fault is a full plan
    Ledger, Probe                   the ports: where decisions are kept, and how the world is read
    MemoryLedger                    the in-memory Ledger the contract tests run first
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

POLICIES = ("always", "once", "if-changed", "scoped", "again")
DEFAULT_POLICY = "always"
PLAN_FILE = "rerun-plan.json"
KINDS = ("ran", "kept", "skipped", "plan", "force")
# why a step was run, kept or skipped: a closed list, so a page can word each one and a test can cover each
WHY = ("first-pass", "forced", "plan-full", "policy-always", "first-entry", "previous-not-ok", "policy-once", "loop-step",
       "inputs-unavailable", "inputs-changed", "definition-changed", "requires-unmet", "when-not-set", "plan-names-step", "inputs-same", "plan-no-part", "plan-parts",
       "changed-parts", "full-after", "all-parts")


@dataclass(frozen=True)
class Entry:
    """What the ledger holds for one entry of a step."""
    seq: int
    step: str
    attempt: int
    kind: str
    fingerprint: str | None = None
    inputs: Mapping[str, str | None] = field(default_factory=dict)
    made: Mapping[str, str | None] = field(default_factory=dict)
    parts: tuple[str, ...] = ()
    streak: int = 0
    result: str = ""  # of a `ran` entry once it ended
    why: str = ""
    stands: int = 0


@dataclass(frozen=True)
class Plan:
    mode: Literal["full", "partial"]
    rerun: tuple[str, ...] = ()
    parts: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    reason: str = ""
    answer_seq: int = 0


@dataclass(frozen=True)
class Facts:
    """What `decide` needs about the step being entered, gathered by the caller."""
    step: str
    policy: str
    fingerprint: str | None
    inputs: Mapping[str, str | None]
    came_back: bool  # some step later in the flow has ended in this run
    forced: bool  # the person asked for every step again
    parts: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # part -> watched globs (scoped steps)
    changed_paths: tuple[str, ...] | None = None  # since the step's last run; None: unknown
    full_after: int = 2


@dataclass(frozen=True)
class Decision:
    action: Literal["run", "keep", "skip"]
    why: str
    parts: tuple[str, ...] = ()  # to run (empty with run: all of them)
    changed: tuple[str, ...] = ()  # names of the reads that differ from the previous run
    stands: int = 0  # keep: the seq of the attempt whose result stands

    @property
    def partial(self) -> bool:
        return self.action == "run" and bool(self.parts)


def digest(value: bytes | str) -> str:
    data = value.encode() if isinstance(value, str) else value
    return hashlib.sha256(data).hexdigest()


def fingerprint(step: str, code: str | None, inputs: Mapping[str, str | None]) -> str | None:
    """One digest of the step's definition and every tracked read; None when any of them is unavailable."""
    if code is None or any(v is None for v in inputs.values()):
        return None
    return digest(json.dumps({"v": 1, "step": step, "code": code, "inputs": dict(sorted(inputs.items()))}, sort_keys=True))


def changed(now: Mapping[str, str | None], before: Mapping[str, str | None]) -> tuple[str, ...]:
    """The names of the reads whose digest differs (or that one side lacks)."""
    return tuple(sorted(n for n in set(now) | set(before) if now.get(n) != before.get(n)))


Matches = Callable[[str, str], bool]  # (path, glob): the repo's one glob matcher, `outputs.matches`


def _touched(globs: Sequence[str], paths: Sequence[str], matches: Matches) -> bool:
    return any(matches(p, g) for p in paths for g in globs)


def decide(facts: Facts, previous: Entry | None, plan: Plan | None, matches: Matches) -> Decision:
    """Run, keep or skip a step being entered. `plan`: the plan in force, None when there is none.
    First match wins; the order is the contract (docs/designs/363-*, decision table)."""
    if facts.policy == "again" and not facts.came_back:
        return Decision("skip", "first-pass")
    if facts.forced:
        return Decision("run", "forced")
    if plan is not None and plan.mode == "full":
        return Decision("run", "plan-full")
    if facts.policy == "always":
        return Decision("run", "policy-always")
    if previous is None or previous.kind != "ran":
        return Decision("run", "first-entry")
    if previous.result != "ok":
        return Decision("run", "previous-not-ok")
    if facts.policy == "once":
        return Decision("keep", "policy-once", stands=previous.seq)
    if facts.policy == "again":
        return Decision("run", "loop-step")
    if facts.fingerprint is None:
        return Decision("run", "inputs-unavailable")
    diff = changed(facts.inputs, previous.inputs)
    named = plan is not None and facts.step in plan.rerun
    if facts.policy == "if-changed":
        if diff or named or facts.fingerprint != previous.fingerprint:
            return Decision("run", "inputs-changed" if diff else "plan-names-step" if named else "definition-changed", changed=diff)
        return Decision("keep", "inputs-same", stands=previous.seq)
    # scoped
    if not diff and not named and facts.fingerprint == previous.fingerprint:
        return Decision("keep", "inputs-same", stands=previous.seq)
    every = tuple(sorted(facts.parts))
    if not every or previous.streak >= facts.full_after:
        return Decision("run", "full-after" if every else "all-parts", changed=diff)
    if plan is not None and facts.step in plan.parts:
        chosen, why = tuple(p for p in plan.parts[facts.step] if p in facts.parts), "plan-parts"
    elif facts.changed_paths is not None:
        chosen = tuple(p for p in every if _touched(facts.parts[p], facts.changed_paths, matches))
        why = "changed-parts"
    else:
        return Decision("run", "all-parts", changed=diff)
    if not chosen:
        return Decision("keep", "plan-no-part", stands=previous.seq)
    return Decision("run", why if chosen != every else "all-parts", parts=() if chosen == every else chosen, changed=diff)


def parse_plan(text: str, steps: Mapping[str, tuple[str, Mapping[str, object]]], answer_seq: int) -> Plan:
    """A triage's file as a plan. `steps`: step id -> (its policy, its parts). Any fault gives a full plan saying why:
    the plan can only be as narrow as it is valid."""
    def full(why: str) -> Plan:
        return Plan(mode="full", reason=f"invalid: {why}", answer_seq=answer_seq)

    try:
        raw = json.loads(text)
    except ValueError as e:
        return full(f"not JSON ({e})")
    if not isinstance(raw, dict) or raw.get("mode") not in ("full", "partial"):
        return full("`mode` is `full` or `partial`")
    reason = str(raw.get("reason") or "")[:500]
    if raw["mode"] == "full":
        return Plan(mode="full", reason=reason, answer_seq=answer_seq)
    rerun, parts = raw.get("rerun", []), raw.get("parts", {})
    if not isinstance(rerun, list) or not isinstance(parts, dict):
        return full("`rerun` is a list and `parts` an object")
    for step in rerun:
        if step not in steps or steps[step][0] not in ("if-changed", "scoped"):
            return full(f"`{step}` is not a step that may be named (if-changed or scoped)")
    for step, chosen in parts.items():
        if step not in steps or steps[step][0] != "scoped" or not isinstance(chosen, list):
            return full(f"`{step}` has no parts to choose")
        if any(p not in steps[step][1] for p in chosen):
            return full(f"`{step}`: a part it does not offer")
    return Plan(mode="partial", rerun=tuple(rerun), parts={s: tuple(p) for s, p in parts.items()}, reason=reason,
                answer_seq=answer_seq)


class Ledger(Protocol):
    """Where decisions are kept (the run log's `ledger` table in production). The contract suite in
    tests/test_rerun_contract.py runs against every implementation."""

    def put(self, run: str, entry: Entry) -> None: ...  # same (run, seq) twice: the first stands
    def finish(self, run: str, seq: int, result: str, made: Mapping[str, str | None]) -> None: ...
    def latest(self, run: str, step: str) -> Entry | None: ...  # the latest `ran` entry of the step
    def entries(self, run: str) -> list[Entry]: ...
    def put_plan(self, run: str, plan: Plan, seq: int) -> None: ...
    def plan_for(self, run: str, answer_seq: int) -> Plan | None: ...
    def put_force(self, run: str, seq: int) -> None: ...
    def forced(self, run: str, answer_seq: int) -> bool: ...


class Probe(Protocol):
    """How the world is read, each answer None when it cannot be (never an exception)."""

    def file(self, ref: str) -> bytes | None: ...  # a kept file, a template, a source
    def tree(self, globs: Sequence[str]) -> Mapping[str, str] | None: ...  # path -> blob id in the working tree
    def answer(self, step: str) -> tuple[int, str, str] | None: ...  # latest human row: seq, outcome, the person's words
    def data(self, name: str) -> str | None: ...
    def code(self, step: str) -> str | None: ...  # digest of the step's skill, guidance, instructions, model


class MemoryLedger:
    """The Ledger in memory: the reference every other implementation is held to."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[int, Entry]] = {}
        self.plans: dict[str, dict[int, Plan]] = {}
        self.forces: dict[str, set[int]] = {}

    def put(self, run: str, entry: Entry) -> None:
        self.rows.setdefault(run, {}).setdefault(entry.seq, entry)

    def finish(self, run: str, seq: int, result: str, made: Mapping[str, str | None]) -> None:
        old = self.rows.get(run, {}).get(seq)
        if old is not None and not old.result:
            self.rows[run][seq] = Entry(**{**old.__dict__, "result": result, "made": dict(made)})

    def latest(self, run: str, step: str) -> Entry | None:
        ran = [e for e in self.rows.get(run, {}).values() if e.step == step and e.kind == "ran"]
        return max(ran, key=lambda e: e.seq, default=None)

    def entries(self, run: str) -> list[Entry]:
        return sorted(self.rows.get(run, {}).values(), key=lambda e: e.seq)

    def put_plan(self, run: str, plan: Plan, seq: int) -> None:
        self.plans.setdefault(run, {}).setdefault(plan.answer_seq, plan)

    def plan_for(self, run: str, answer_seq: int) -> Plan | None:
        return self.plans.get(run, {}).get(answer_seq)

    def put_force(self, run: str, seq: int) -> None:
        self.forces.setdefault(run, set()).add(seq)

    def forced(self, run: str, answer_seq: int) -> bool:
        return answer_seq in self.forces.get(run, set())
```


```python
# plugins/factory/sfactory/flow.py  (in _advance, replacing the lines from `entry = by[target]` to the human-step check)
        entry = by[target]
        if entry.get("when") and not run.data.get(entry["when"]):  # not asked for in this run: passed over
            _record(run, entry, "skipped", rerun.Decision("skip", "when-not-set"))
            run = _reload(run.id)
            continue
        verdict = entering(project, run, entry, order) if entry["kind"] != "human" else None
        if verdict is not None and verdict.action != "run":  # kept, or skipped on a first pass
            _record(run, entry, "kept" if verdict.action == "keep" else "skipped", verdict)
            run = _reload(run.id)
            continue
        if entry["kind"] == "human" and passes(entry):
            ...  # unchanged
        return _view(entry, run.attempts(target) + 1, False)


def entering(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any], order: list[str]) -> rerun.Decision:
    """What entering a step means, from its policy, the ledger and the plan in force: run (and which parts), keep or skip.
    A pure function of the run log and the run's working tree, which only this run writes, so `advance` (to keep or skip),
    the prompt's context and `begin` (to record a run) all get the same answer. The one place that calls `rerun.decide`."""
    policy = (entry.get("rerun") or {}).get("policy", rerun.DEFAULT_POLICY)
    if policy == "always":
        return rerun.Decision("run", "policy-always")
    ledger, probe = runlog.ledger(), digests.RunProbe(project, run)
    answer = probe.answer_seq()  # the latest human row of the run: what a plan or a force is bound to
    previous = ledger.latest(run.id, entry["id"])
    facts = digests.facts(project, run, entry, probe, previous, came_back=_came_back(run, order, entry["id"]),
                          forced=ledger.forced(run.id, answer))
    verdict = rerun.decide(facts, previous, ledger.plan_for(run.id, answer), outputs.matches)
    if verdict.action == "keep" and unmet(project, run, entry):  # a withdrawn decision is never hidden by a kept step
        return rerun.Decision("run", "requires-unmet")
    return verdict


def _record(run: runlog.Run, entry: dict[str, Any], result: str, verdict: rerun.Decision) -> None:
    """A step passed over: its row (`kept` or `skipped`) and the ledger row that says why and which attempt stands."""
    row = runlog.begin(run.id, entry["id"])
    runlog.end(run.id, result)
    runlog.ledger().put(run.id, rerun.Entry(seq=row.seq, step=entry["id"], attempt=row.attempt, kind=result,
                                            why=verdict.why, stands=verdict.stands))


def _came_back(run: runlog.Run, order: list[str], step: str) -> bool:
    """Some step after `step` in the flow has ended in this run: the run came back round a loop."""
    later = set(order[order.index(step) + 1:])
    return any(s.ended and s.step in later for s in run.steps)
```

`begin` (the executor's start of a step that runs) calls `entering` again and writes the step's `ran` ledger entry with
the fingerprint, each input's digest, the parts it was asked to run and the new `streak` (the previous streak plus one
when the decision is partial, else zero); `end` fills `made` and the result (`ledger.finish`); a `ran` entry that never
finished is not a previous run (`decide` rule 4). `requires-unmet` is one more code in `rerun.WHY`.

```python
# plugins/factory/sfactory/runlog.py  (new, after the outputs functions)
LEDGER_COLUMNS = ("seq", "step", "attempt", "kind", "fingerprint", "inputs", "made", "parts", "streak", "result", "why",
                  "stands", "plan")
_LEDGER_JSON = {"inputs", "made", "parts", "plan"}


class SqlLedger:
    """`rerun.Ledger` on the run log's database: the only SQL for the ledger table."""

    def put(self, run: str, entry: rerun.Entry) -> None:
        con = connect()
        try:
            con.execute("INSERT OR IGNORE INTO ledger(run, seq, step, attempt, kind, fingerprint, inputs, made, parts, "
                        "streak, result, why, stands, plan) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (run, entry.seq, entry.step, entry.attempt, entry.kind, entry.fingerprint,
                         json.dumps(dict(entry.inputs)), json.dumps(dict(entry.made)), json.dumps(list(entry.parts)),
                         entry.streak, entry.result, entry.why, entry.stands, ""))
            con.commit()
        finally:
            con.close()

    def finish(self, run: str, seq: int, result: str, made: Mapping[str, str | None]) -> None:
        con = connect()
        try:
            con.execute("UPDATE ledger SET result=?, made=? WHERE run=? AND seq=? AND kind='ran' AND result=''",
                        (result, json.dumps(dict(made)), run, seq))
            con.commit()
        finally:
            con.close()

    def latest(self, run: str, step: str) -> rerun.Entry | None:
        rows = [e for e in self.entries(run) if e.step == step and e.kind == "ran"]
        return rows[-1] if rows else None

    def entries(self, run: str) -> list[rerun.Entry]:
        con = connect()
        try:
            found = con.execute(f"SELECT {', '.join(LEDGER_COLUMNS[:-1])} FROM ledger WHERE run=? AND kind NOT IN "
                                "('plan','force') ORDER BY seq", (run,)).fetchall()
        finally:
            con.close()
        return [rerun.Entry(seq=r[0], step=r[1], attempt=r[2], kind=r[3], fingerprint=r[4] or None,
                            inputs=json.loads(r[5]), made=json.loads(r[6]), parts=tuple(json.loads(r[7])), streak=r[8],
                            result=r[9], why=r[10], stands=r[11]) for r in found]

    def put_plan(self, run: str, plan: rerun.Plan, seq: int) -> None:
        body = json.dumps({"mode": plan.mode, "rerun": list(plan.rerun), "parts": {k: list(v) for k, v in plan.parts.items()},
                           "reason": plan.reason, "answer_seq": plan.answer_seq})
        con = connect()
        try:
            con.execute("INSERT OR IGNORE INTO ledger(run, seq, step, attempt, kind, plan) VALUES(?,?,?,?,?,?)",
                        (run, seq, "", 0, "plan", body))
            con.commit()
        finally:
            con.close()

    def plan_for(self, run: str, answer_seq: int) -> rerun.Plan | None:
        con = connect()
        try:
            rows = con.execute("SELECT plan FROM ledger WHERE run=? AND kind='plan' ORDER BY seq", (run,)).fetchall()
        finally:
            con.close()
        plans = [json.loads(r[0]) for r in rows]
        found = [p for p in plans if p["answer_seq"] == answer_seq]
        if not found:
            return None
        p = found[-1]
        return rerun.Plan(mode=p["mode"], rerun=tuple(p["rerun"]), parts={k: tuple(v) for k, v in p["parts"].items()},
                          reason=p["reason"], answer_seq=p["answer_seq"])

    def put_force(self, run: str, seq: int) -> None:
        con = connect()
        try:
            con.execute("INSERT OR IGNORE INTO ledger(run, seq, step, attempt, kind) VALUES(?,?,?,?,?)", (run, seq, "", 0, "force"))
            con.commit()
        finally:
            con.close()

    def forced(self, run: str, answer_seq: int) -> bool:
        con = connect()
        try:
            return con.execute("SELECT 1 FROM ledger WHERE run=? AND kind='force' AND seq=?", (run, answer_seq)).fetchone() is not None
        finally:
            con.close()


def ledger() -> SqlLedger:
    return SqlLedger()
```

(The `ledger` table's `seq` for a `plan` or `force` row is the seq of the step row that wrote it; a `ran`/`kept` row's is its
own step row's. The primary key `(run, seq)` therefore holds one ledger row per run-log row, which is what makes the
write idempotent. `plan`/`force` rows share the numbering of `steps` because they are written under a step row: the
triage step's, and the human step's answer row.)

```python
# plugins/factory/sfactory/contexts.py
"""Context items: what a step that runs again is told besides its inputs, each a function of the run (docs/designs/363-*).

    CONTEXT: {name: Item}            keyed by `sdlc` catalog's `context_items` (`closed.covering`)
    build(project, run, entry, attempt, wanted) -> list[str]    the lines for the prompt, files written beside the step's inputs
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import closed, outputs, runlog, sdlc

MAX_ITEM_BYTES = 40_000  # an item's file is cut here, with a line saying so


@dataclass(frozen=True)
class Item:
    does: str
    make: Callable[[sdlc.Project, runlog.Run, dict[str, Any], int, Path], str]  # the text, "" when there is nothing to say


def _cut(text: str) -> str:
    if len(text.encode()) <= MAX_ITEM_BYTES:
        return text
    return text.encode()[:MAX_ITEM_BYTES].decode(errors="ignore") + "\n[cut: the rest is in the run's output folders]\n"


def _since(run: runlog.Run, step: str) -> int:
    """The seq of the step's last ended attempt: what 'since it last ran' means."""
    return max((s.seq for s in run.steps if s.step == step and s.ended), default=0)


def _words(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any], attempt: int, folder: Path) -> str:
    since = _since(run, entry["id"])
    notes = {o["seq"]: str(o.get("note") or "").strip() for o in runlog.outputs(run.id)}
    said = [f"- {notes[s.seq]}" for s in run.steps if s.seq > since and s.ended and s.result == "changes" and notes.get(s.seq)]
    return "\n".join(said)


def _previous(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any], attempt: int, folder: Path) -> str:
    last = next((o for o in reversed(runlog.outputs(run.id)) if o["step"] == entry["id"]), None)
    if last is None:
        return ""
    kept = ", ".join(k["name"] for k in last["kept"]) or "none"
    return (f"Your last attempt ({last['attempt']}): output folder {outputs.folder(run.id, entry['id'], last['attempt'])}; "
            f"kept files: {kept}; it said: {last['summary'] or 'nothing'}")


def _delta(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any], attempt: int, folder: Path) -> str:
    last = next((o for o in reversed(runlog.outputs(run.id)) if o["step"] == entry["id"] and o["after"]), None)
    if last is None:
        return ""
    patch = outputs.delta_patch(Path(run.root), last["after"], outputs.snapshot(Path(run.root)), entry.get("globs", []))
    if not patch.strip():
        return "Nothing in what you read has changed since your last attempt."
    target = folder / "delta.patch"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_cut(patch))
    return f"What changed in what you read since your last attempt: {target}"


CONTEXT_MAKERS: dict[str, Item] = {
    "reason": Item("why the step runs again (a failure, a rejection)", lambda p, r, e, a, f: reentry_reason(p, r, e)),
    "words": Item("the person's words since the step last ran", _words),
    "previous": Item("the step's own last attempt", _previous),
    "delta": Item("what changed in what the step reads since it last ran", _delta),
    "kept": Item("which steps were kept this pass, and why", lambda p, r, e, a, f: kept_lines(r)),
    "scope": Item("the parts to run, and the verdicts of the parts not run", lambda p, r, e, a, f: scope_lines(r, e)),
    "menu": Item("the later steps of the loop, for the step that plans the re-run", lambda p, r, e, a, f: menu_lines(p, r, e)),
}
CONTEXT = closed.covering("contexts.CONTEXT", sdlc.CONTEXT_ITEMS, CONTEXT_MAKERS)
```

(`reentry_reason` is `flow.reentry` moved here without its words branch; `kept_lines`, `scope_lines` and `menu_lines` read
the ledger and the plan. They are each a dozen lines the build writes in this file, next to `_words`; the contract suite
fixes their output: empty or bounded, never raising.)

```json
// plugins/factory/sdlc/flows/feature-delivery.json  (the changed steps; the rest of the file stays)
{"id": "triage", "block": "factory:triage", "description": "Decide what the changes need again",
 "inputs": {"words": {"words": "approve"}, "design": {"area": "design"}},
 "rerun": {"policy": "again"}, "context": ["words", "delta", "menu", "previous"], "makes": ["rerun-plan.json"]},
{"id": "design", "block": "factory:design-task", "description": "Design", "model": "sonnet", "budget_minutes": 45,
 "inputs": {"words": {"words": "approve"}}, "writes": ["design"],
 "rerun": {"policy": "always"}, "context": ["reason", "words", "previous", "delta"]},
{"id": "review", "block": "factory:review-design", "description": "Design review", "model": "opus", "budget_minutes": 60,
 "inputs": {"design": {"area": "design"}}, "writes": ["design"], "makes": ["review-findings.md"],
 "rerun": {"policy": "scoped", "parts": "lenses", "full_after": 2}, "context": ["scope", "delta", "kept", "previous"]},
{"id": "report", "block": "factory:report", "description": "Write the report", "model": "sonnet", "budget_minutes": 15,
 "inputs": {"design": {"area": "design"}, "findings": {"from": "review", "file": "review-findings.md"}},
 "rerun": {"policy": "if-changed"}, "context": ["delta", "kept"]},
{"id": "approve", "block": "factory:approve", "exits": {"changes": "triage", "rejected": "end"}}
```

(Only the settings this task adds or changes are shown on each step; its `before`, `after`, `exits` and other settings stay as they are in the file. JSON has no comments, so the snippet above is the keys to merge, not a file to paste.)

```markdown
<!-- plugins/factory/skills/triage/SKILL.md -->
---
name: triage
description: Reads a person's change request, what changed and the menu of later steps, and writes the plan of what must run again. Use when a flow's triage step runs after a person asked for changes.
metadata:
  department: engineering
  needs: file-edit
---

# Triage

You decide what a loop must do again after a person asked for changes. You change nothing but your plan.

## Contract

- Read your context: the person's words, what changed (`delta`), the menu of the later steps (policy, what each reads,
  its parts) and your last plan, if any.
- Write `rerun-plan.json` in `$FACTORY_OUT`: `{"mode": "full"}`, or `{"mode": "partial", "rerun": [step ids],
  "parts": {step id: [part names]}, "reason": "one sentence"}`.
- `rerun` may name only steps the menu marks `if-changed` or `scoped`, to run them although their reads look the same.
  `parts` may narrow only a `scoped` step, to the parts the request and the delta touch.
- **When unsure, write `{"mode": "full"}`.** Unsure means: the words are vague, the request reaches beyond the delta,
  it names something you cannot place in a part, or you would be guessing. A plan you cannot defend in `reason` is full.
- Never name a step the menu does not list. Never write anything but the plan.
```

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where staleness is decided | In the ledger, by content digests, at entry, in flow order | Prior art converges (Salsa, Bazel, Dagster); a flow is ordered, so no graph walk |
| Default | `always`; keep only by declaration | The task's safety rule; Dagster's "unknown = changed" |
| Who may narrow work | The flow's author (policy), then a plan only on `scoped` | A model that reads free text must not cut a step the author did not open to it |
| Triage as a step | An ordinary agent step with policy `again`, no new graph feature | One owner for control flow (`exits`); visible, budgeted, retried like any step |
| Parts | A registry of part providers named by the step | Generic; lenses are the first, files or tests the next, no lens name in the engine |
| Event-like reads | Digest includes the answer's seq | The same sentence twice is two requests |
| Early cutoff | Compare digests of made outputs, not "did it run" | Salsa backdating; saves downstream when a re-run changed nothing |
| Drift bound | `full_after`, the force flag, a full plan | Partial passes cannot compound unchecked |
| Temporal | No workflow change except one forwarded field | All decisions in an activity; replay-safe; pinned |
| Stored data | One new table, created on connect | Old runs have no rows: every step runs; no migration of data |

## Constraints & Verification

- Names: modules `rerun.py`, `areas.py`, `contexts.py`, `digests.py`; setting keys `rerun`, `context`, `writes`; input
  forms `area`, `words`; the reserved kept file `rerun-plan.json` (`rerun.PLAN_FILE`); result word `kept`; the block
  `factory:triage`, the skill `triage`. Nothing in them names a project, a folder of a project's, a task kind or a
  reviewer (a lens appears only as data from `lenses.effective`); `tests/test_no_consumer_names.py` must stay green.
- Import direction: `rerun.py` imports only the standard library; `digests.py`, `areas.py`, `contexts.py` import `rerun`,
  `outputs`, `runlog`, `sdlc`; `flow.py` imports them; `runlog.py` imports `rerun` for its types only (a Protocol
  implementation); `sdlc.py` imports none of them (it holds the closed lists `RERUN_POLICIES`, `CONTEXT_ITEMS`,
  `INPUT_KINDS` that they cover with `closed.covering`).
- Every table keyed by `sdlc.INPUT_FORMS` gains rows for `area` and `words`: `flow._VALUE`, `flow._PREPARE`, `flow._ABOUT`
  and the new `digests.DIGEST`. A missing row stops the program on import (`closed.covering`).
- Errors and what happens: a digest that cannot be made means the step runs (`inputs-unavailable`); an unreadable or
  invalid plan is a full plan with the reason; a plan from another round is not in force; a `requires` that is unmet
  means the step runs and fails there; a step that makes `rerun-plan.json` and ends `failed` fails the run; an unknown
  policy, context item, area or part provider is refused by `factory sdlc check` and, at run time, stops that step with the
  name; a ledger write that fails is logged on the step and the step runs (never kept on a record it could not write).
- A human step is never kept or skipped by policy (`sdlc check`: `rerun` on a human step is `always` or absent);
  `asks: always` stays asked. A kept step never changes the run's head, so `binds: head` decisions stay valid exactly when
  the work is the same.
- A step with `if-changed` or `scoped` and no tracked input is refused (it could never run again); `once` needs none.
  `scoped` with no `parts` provider is refused; `parts` on a non-scoped policy is refused.
- Hooks stay silent when healthy and under 1 s: the digest reads are git tree reads and file hashes; a run's entry cost is
  one `git ls-tree` per area, and the fingerprint is not computed for an `always` step on its first entry.
- Not to do: no step-specific code in `flow.py` (no `if step == "design"`), no new field read by the workflow to choose a
  branch, no "kept" for anything the run log cannot show with its reason, no text the agent writes counted as a decision
  other than the validated plan, no change to human-step semantics, no rename of shipped step ids (a public contract).
- Gate: `factory verify` (`factory verify --list` shows what it runs); also `claude plugin validate --strict` for the new
  skill and block, `factory sdlc check` for the shipped flow, and the engine's own checks for `engine/`.

## Testing Approach

The base is built and tested before its consumers (engineering rule 2): the contract suites first, run against the
in-memory implementations, then against the real ones. Tiers: unit tests are plain `unittest` with no run log;
integration tests use a temp run log and a temp git repo (`tests/isolation.py`, `engine/tests/repo_fixture.py`);
no paid call anywhere (`testing.no-live-calls`): the agent steps use the existing step fakes of `tests/test_flow.py`.

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | Decision contract: every row of the decision table, in order | `tests/test_rerun_contract.py` | unit | `decide` for each `(policy, previous, plan, forced)` cell: expected action and `why`; first-match order; a policy `always` is never overridden by a plan |
| 2 | Safety properties | `tests/test_rerun_contract.py` | unit | Property-style over generated facts: unavailable fingerprint never keeps; a plan never turns a changed `if-changed` step into keep; `forced` always runs; the default policy always runs; `keep` implies a previous ok entry with the same fingerprint (or `once`) |
| 3 | `fingerprint` | `tests/test_rerun_contract.py` | unit | Same inputs same digest; order-independent; any change changes it; `None` input gives `None`; `code` change changes it |
| 4 | Ledger contract suite | `tests/test_rerun_contract.py` | integration | One mixin, run on `MemoryLedger` and `runlog.SqlLedger`: idempotent `put`, `finish` once, `latest`, `plan_for` by answer seq, `forced`, entries ordered |
| 5 | Digest contract per input form | `tests/test_rerun_contract.py` | integration | For each form in `sdlc.INPUT_FORMS`: content-based, stable, changes with content, `None` when unavailable, never raises; `words` and `decision` change with the answer's seq even when the text is equal |
| 6 | Early cutoff | `tests/test_rerun_contract.py` | integration | A step re-runs and makes identical output: the next step's fingerprint is unchanged and it is kept |
| 7 | Plan parsing | `tests/test_rerun_contract.py` | unit | Valid partial, valid full, and each fault (not JSON, unknown step, step not `if-changed`/`scoped`, unknown part, wrong types) gives a full plan with the reason |
| 8 | Context items contract | `tests/test_rerun_contract.py` | integration | Each item in `CONTEXT`: empty with nothing to say, bounded by `MAX_ITEM_BYTES`, never raises, first entry gets no item |
| 9 | Closed tables | `tests/test_sdlc_rerun.py` | unit | `closed.covering` over `INPUT_FORMS`, `CONTEXT_ITEMS`, `RERUN_POLICIES` (a missing row fails import) |
| 10 | Validation | `tests/test_sdlc_rerun.py` | unit | Each refusal in "Constraints" has a test: unknown policy, human step with non-always, `if-changed` with no input, `scoped` with no provider, unknown context item or area |
| 11 | The shipped flow | `tests/test_sdlc_rerun.py` | unit | `feature-delivery` loads clean; triage precedes the step each `changes` exit leads to; every `if-changed`/`scoped` step has a tracked input; no human step has a policy but `always` |
| 12 | Design loop scenario | `tests/test_rerun_flow.py` | integration | Real `advance`/`begin`/`end`/`answer` on a temp run log: first pass runs everything and triage is skipped; after `changes`: triage runs, design runs, review runs only the planned part, report runs because its read changed |
| 13 | Nothing changed | `tests/test_rerun_flow.py` | integration | `changes` with a design that comes back identical: review and report are `kept`, with their reasons and `stands` |
| 14 | Same words twice | `tests/test_rerun_flow.py` | integration | The same sentence at two rounds runs the steps that read the words both times |
| 15 | Safe fallbacks | `tests/test_rerun_flow.py` | integration | Invalid plan, no plan file, missing input, ledger write failure: the step runs; `full_after` forces a full pass on the third partial round |
| 16 | Force flag | `tests/test_rerun_flow.py` | integration | `answer(rerun="all")` runs every step including `once`, ignoring the plan; the next round is not forced |
| 17 | Human steps and `requires` | `tests/test_rerun_flow.py` | integration | A human step is asked every time; a kept step whose `requires` is unmet runs and fails with the reason; `binds: head` rejects an approval after a changed head and accepts it after a kept pass |
| 18 | Merge loop scenario | `tests/test_rerun_flow.py` | integration | Build changes nothing: `docs`, `verify`, `complete`, `gate` kept; build changes one area: only the affected lens re-runs at the gate |
| 19 | Run log visibility | `tests/test_rerun_flow.py` | integration | Every entry has a row (`kept`/`skipped`/ran) with a `why` from `rerun.WHY`; `factory run show` lists them |
| 20 | Workflow loop unchanged | `engine/tests/test_flow_rerun.py` | integration | On the time-skipping test environment with the real workflow and mocked activities under their real names: a `flow_next` that records kept steps and returns the next never makes the workflow schedule an activity for the kept one |
| 21 | Replay | `engine/tests/test_flow_rerun.py` | integration | A recorded history of the previous build replays on the new workflow code (`answer_rerun` defaulted) |
| 22 | Answer path | `engine/tests/test_flow_engine.py` | integration | `answer_flow(..., rerun="all")` reaches `flow.answer`; API and CLI carry it |
| 23 | Desk | `engine/tests/test_flow_desk.py` | unit | The answer form has the box; the run page shows kept and ran with reasons, and says nothing for a run with no ledger rows |
| 24 | No consumer names | `tests/test_no_consumer_names.py` (existing) | unit | Stays green |

Fixtures to reuse: the temp run log and step fakes of `tests/test_flow.py` and `tests/test_flow_retries.py`; `tests/isolation.py`;
`engine/tests/repo_fixture.py`; the existing recorded-history helper in `engine/tests/test_retried.py`.

## Implementation Checklist

1. Add `RERUN_POLICIES`, `CONTEXT_ITEMS` and the new `INPUT_KINDS` entries `area` and `words` to `plugins/factory/sfactory/sdlc.py`, plus the settings `rerun`, `context`, `writes` in `KIND_SETTINGS`/`COMMON_KEYS` and their `_setting_problems`; add `rerun_policies`, `context_items`, `full_after` to `plugins/factory/sdlc/catalog.toml`.
2. Create `plugins/factory/sfactory/rerun.py` as written above (types, `fingerprint`, `decide`, `parse_plan`, `Ledger`, `Probe`, `MemoryLedger`).
3. Write `tests/test_rerun_contract.py` items 1, 2, 3, 4 (memory ledger), 7 first; see them fail, then pass against `rerun.py`.
4. Add `tree_digest` and `delta_patch` to `plugins/factory/sfactory/outputs.py` next to `snapshot` and `changes`, and `design_folder` to `plugins/factory/sfactory/tasks/board.py` (with `design_path` using it).
5. Create `plugins/factory/sfactory/areas.py` and `plugins/factory/sfactory/digests.py` (the real `Probe`, the `DIGEST` table keyed by `sdlc.INPUT_FORMS` with `closed.covering`, `facts()`).
6. Add the `ledger` table, `SqlLedger`, `ledger()` and the `kept` result word to `plugins/factory/sfactory/runlog.py`; run the ledger contract suite (test 4) on both implementations.
7. Create `plugins/factory/sfactory/contexts.py` (registry, items, `build`), moving `reentry`'s reason text out of `flow.py`; add test 8.
8. Add rows for `area` and `words` to `flow._VALUE`, `flow._PREPARE`, `flow._ABOUT`; digest tests (test 5, 6).
9. Wire `plugins/factory/sfactory/flow.py`: `_entering`, `_record`, `_came_back`, the ledger write at `begin` and `end`, the plan intake in `_close_outputs`, `context()` through `contexts.build`, `answer(..., rerun=)` writing the `force` row, `heal` for a kept row with no ledger row; delete `reentry` and its callers.
10. Add the validation rules of "Constraints" to `sdlc.py` `step_problems`, and the part-provider registry `PARTS` with the `lenses` provider in `contexts.py`; tests 9, 10.
11. Create `plugins/factory/sdlc/blocks/triage.toml` (kind agent, skill `triage`, defaults `model = "haiku"`, `budget_minutes = 10`) and `plugins/factory/skills/triage/SKILL.md`.
12. Update `plugins/factory/skills/review-design/SKILL.md` to read the `scope` context and run only those lenses, saying which lenses it kept; the same in `plugins/factory/skills/review-code/SKILL.md`.
13. Change `plugins/factory/sdlc/flows/feature-delivery.json`: declare reads, makes, policy and context on both loops' steps, add `triage` and `triage-build`, point both `changes` exits at them; tests 11, 12, 13, 14, 15, 16, 17, 18, 19.
14. Add `answer_rerun` to `engine/engine/models.py` and forward it in `engine/engine/workflows/flow.py`, `engine/engine/activities/flows.py`, `engine/engine/ops.py`, `engine/engine/api.py`, `engine/engine/cli.py`; tests 20, 21, 22.
15. Add the "Run every step again" box and the ran/kept list to `engine/engine/desk/inbox_pages.py`; test 23.
16. Update `docs/factory-sdlc.md` (settings table, input forms, a "Loops" section, the run log's words) and `docs/designs/delivery-flow.md`.
17. Run the project's gate (`factory verify`) and fix what it reports; run `factory sdlc check` and the engine's checks.

## Acceptance Criteria

- [ ] `plugins/factory/sfactory/rerun.py` exists with `decide`, `fingerprint`, `parse_plan`, `Ledger`, `Probe`, `MemoryLedger` and imports only the standard library; its contract suite passes on `MemoryLedger` and `runlog.SqlLedger`.
- [ ] A step with no `rerun` setting runs on every entry, on every kind of step, exactly as before (test 1, and the existing flow tests unchanged and green).
- [ ] `decide` never returns `keep` for a step whose fingerprint is unavailable, whose previous attempt did not end `ok`, or when the answer was forced; and never overrides `always` (test 2).
- [ ] The digest of every input form in `sdlc.INPUT_FORMS` is defined in `digests.DIGEST`; a form without one fails import (test 9).
- [ ] `words` and `decision` reads change digest on a new answer with identical text (test 14).
- [ ] A run log has a row for every entry of a step: ran, `kept` or `skipped`, each with a `why` from `rerun.WHY`; `factory run show` and the Desk show it (tests 19, 23).
- [ ] `engine/engine/workflows/flow.py` differs from before only by forwarding `answer_rerun`; a recorded history of the previous build replays (test 21).
- [ ] `feature-delivery.json`: both `changes` exits lead to a `triage` step with policy `again`; `review` is `scoped` with the `lenses` provider; `report`, `docs`, `verify`, `complete` are `if-changed`; `design` and `build` are `always`; every human step is `always` (test 11).
- [ ] On a design loop where the design comes back unchanged, `review` and `report` are `kept` (test 13); with an invalid or missing plan every step runs (test 15); with `rerun="all"` every step runs (test 16).
- [ ] After `full_after` partial rounds of a scoped step the next is full (test 15).
- [ ] A `binds: head` approval is rejected after a changed head and still valid after a pass that kept every step (test 17).
- [ ] No file under `plugins/factory/` or `engine/` names a project, its folders, or a reviewer's name (test 24).
- [ ] `docs/factory-sdlc.md` documents `rerun`, `context`, `writes`, the input forms `area` and `words`, `rerun-plan.json` and the `kept` result.
- [ ] The saving is read, not claimed: after the first consumer lands, the per-step spend of two real design loops (one before, one after) is quoted in the pull request's description.

## Open Questions

- [ ] Split the work? About 28 files, three independent slices that each work alone. Recommended: three tasks: (1) the base: files 1-8, 14-15 as far as the answer path, and tests 1-10, 22; (2) the design loop: files 9-13 and tests 11-17, 19-21; (3) the merge loop and `review-code` scope: file 12, the merge-loop declarations in 13, tests 18. Because this run is unattended, the whole task is designed here and nothing was split; confirm and the designs of the sub-tasks are cut from this file.
- [ ] `full_after` default: 2 partial passes then a full one. Recommended 2, because the review is the safety net for the principal's approval and a third partial pass is where drift starts to matter; it is a per-step setting and a catalog default, so it can be tuned from the first measurements.
- [ ] Should triage be a script (rules over the words) as well as an agent? Recommended: the agent only, on the cheap tier; the plan file is the contract, so a rule-based triage can be added later as a second block with no change to the engine.
- [ ] Does an agent honour a `scope` it is given? The engine records what it asked, not what the agent did. Recommended: the review skills write `parts_run` into `$FACTORY_RESULT`, the engine copies it into the ledger and the run page, and a mismatch is a visible warning, not a failure. Not built in this design; decide whether to require it before the design loop ships.
- [ ] Kept steps and cost caps: a kept step counts zero toward the run's budget. Recommended: yes.
- [ ] Should `if-changed` consider the step's *outputs on disk* (someone edited the design by hand between rounds)? Recommended: yes, and it already does, because the `design` area digest is read from the working tree at entry, not from what a step last wrote.
- [ ] The Dagster-style audit: a periodic full run compared against what was kept, to find a flow whose declared reads are incomplete (the Bazel undeclared-dependency problem). Recommended: not now; `full_after` and the force flag are the bound, and the audit is a task once there is data on how often a kept step was later contradicted.
