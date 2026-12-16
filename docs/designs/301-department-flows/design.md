# #301: every kind of task starts a flow that does its work

**Design:** reviewed

## Description

Start runs the flow bound to the task's kind's department (`sfactory/bindings.py`, `sdlc/catalog.toml`
`[actions."task.start"]`). Only `engineering` has one. Every other kind falls to the placeholder `review`, where one
approval settles the task as done (`tasks/steps.py:33`) and the tracker closes it. #300 (quality) was closed that way
with no work done.

This adds small flows built from existing blocks, makes an action that has no flow for a subject say so (one rule,
one owner), validates the department table so a future department or flow cannot silently fall through, and shows the
flow before Start runs.

## The flows

| Flow (id) | Name | Department / kinds | Steps |
|---|---|---|---|
| `feature-delivery` | Feature delivery | engineering / feature | exists, unchanged |
| `quality-fix` | Quality fix | quality / quality | start, plan, approve plan, build, docs, verify, complete, gate, open PR (held), name task in PR, approve merge, release, merge gate, merge |
| `design-to-main` | Design to main | design / design | start, design, review, compact, approve design, complete, open PR (held), name task in PR, approve merge, release, merge gate, merge |
| `decide` | Decide | cos / decision | start, you decide, settle |

`quality-fix` is `feature-delivery` without design review, compact and the deploy watch: a quality task is a defect
with a known place, so one plan and one approval suffice, and merging the PR closes the task. `design-to-main` is
`feature-delivery` without the build: the design lands in the repo through a PR (D-40). `decide` is today's `review`
renamed; its work is a person's decision, so approval closing the task is right there and only there.

Step ids, blocks and exits are copied from `feature-delivery.json` (same ids, so the Desk and `flow.steps` read them
alike):

| Step id | Block | Exits / notes |
|---|---|---|
| start | factory:task-start | |
| design (quality-fix: `plan`) | factory:design-task | `plan` carries input `instructions`: a short plan, not a full design |
| review | factory:review-design | design-to-main only |
| compact | factory:compact-design | design-to-main only |
| approve | factory:approve (`asks always`, review set `design`) | changes: back to design/plan; rejected: end |
| build | factory:implement-feature | quality-fix only; `requires approve: approved` |
| docs | factory:sync-docs | quality-fix only |
| verify | factory:verify | quality-fix only; on_fail back to build, 2 retries |
| complete | factory:complete-feature | commits; both |
| gate | factory:review-code | quality-fix; design-to-main uses the same gate on the design diff |
| open-pr, name-in-pr | factory:open-pr (hold), factory:task-name-in-pr | |
| approve-merge | factory:approve (binds head) | changes: back to build (design-to-main: to design); rejected: end |
| release, merge-gate, merge | factory:release-pr, factory:merge-gate, factory:merge | merge-gate on_fail back to build (design-to-main: to design), 1 retry |

`decide`: start (factory:task-start), `decide` (factory:approve, exits approved/changes/rejected/timeout each to
`settle`), settle (factory:task-settle).

## One owner for "which flow runs"

- **The table** is `by_department` in the catalog's `task.start`, the single owner of department to flow. A flow's own
  `department` field is checked against it, never used to derive it (a flow may serve several triggers).
- **The rule** is one function, `bindings.resolve(action, value, spec) -> (flow, why_not)`: it applies the project's
  binding, then the department default, then the action's `flow` default if the catalog has one. `why_not` is the
  refusal message, defined there only. `engine/actions.py` `plan()` (preview, Start, `factory task act`),
  `board.py` (`runnable`, `build`) and `bindings.problems` all call it; none re-invents a default.
- **`Bindings.flow` is unchanged** (its third argument is the default). Only an action with no `flow` can resolve to
  empty, and only `task.start` has none: `task.create`, `task.update`, `task.drop`, `task.move`, `environment.*`,
  `project.doctor` keep their catalog default.
- **The catalog contract:** `flow` is optional in `sdlc.action_problems` only when the action has `by_department`.
  `catalog check` also requires: every `by_department` key is an org department (`org.toml`); every value is a factory
  flow that runs in the engine, takes the action's target, and whose own `department` equals the key.
- **A new department or flow** is one row in `by_department` and one JSON file. A department with no flow goes in the
  catalog's `unbound_departments = { product = "<task key>", release = "<task key>", upkeep = "<task key>" }`, each
  with the follow-up task that will give it one. A department in neither fails the contract test below.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sdlc/flows/quality-fix.json` | Create | Per the table above |
| 2 | `plugins/factory/sdlc/flows/design-to-main.json` | Create | Per the table above |
| 3 | `plugins/factory/sdlc/flows/decide.json` | Create | The old `review.json`, renamed, department `cos` |
| 4 | `plugins/factory/sdlc/flows/review.json` | Delete | |
| 5 | `plugins/factory/sdlc/catalog.toml` | Modify | `task.start`: no `flow`; `by_department`; `unbound_departments`; the comment above the actions that says "Work on something defaults to a human Review" |
| 6 | `plugins/factory/sfactory/bindings.py` | Modify | Add `resolve`; `problems` calls it and reports a kind of a project that resolves to no flow; docs example `"*" = "review"` renamed |
| 7 | `plugins/factory/sfactory/sdlc.py` | Modify | `action_problems`: `flow` optional with `by_department`; the new key checks |
| 8 | `engine/engine/actions.py` | Modify | `plan()` takes the flow and the refusal from `resolve` (reads `spec["flow"]` no longer) |
| 9 | `plugins/factory/sfactory/board.py`, `plugins/factory/sfactory/tasks/cli.py` | Modify | `.get("flow", "review")` becomes `resolve`; an empty flow is "not runnable" with the reason |
| 10 | `engine/engine/desk/backlog_pages.py` | Modify | Start shows `plan.flow_name` before it runs, or `plan.refused` |
| 11 | `engine/tests/test_backlog_engine.py` and the other tests that pin `review` | Modify | Renamed to `decide` where the flow is the cos one |
| 12 | `docs/factory-sdlc.md`, `docs/BACKLOG.md` | Modify | The department table; the three follow-up tasks |
| 13 | `tests/test_sdlc.py`, `tests/test_bindings.py`, `tests/test_flow.py`, `engine/tests/test_flow_desk.py` | Modify | Below |

## Technical Design

| Decision | Choice |
|----------|--------|
| Fallback | None for `task.start`. A project may bind any kind in `.factory/actions.toml` |
| Refusal text | `#NNN is kind quality (department quality): no flow is bound. Bind one under [task.start] in .factory/actions.toml, or pick another kind.` |
| Rename of `review` | `decide` replaces it. A project binding `review` fails `bindings.problems` with "no flow `review`; the factory's is now `decide`", not a silent map. Past runs keep the process name they recorded, and the board reads a past run's name from the run, not the live flow list |
| `decide` and operations | `cos` owns decision and operations; the table is by department, so both get `decide`. Known limit: an operations task is work, so `decide` would close it on one approval. Recommended: file an operations flow task and, until then, bind `operations` in `unbound_departments`-style per kind. See Open Questions |
| Project binds `"*"` | Kept: `with_departments` skips every kind when `*` is bound, so such a project never sees the refusal |

```python
# plugins/factory/sfactory/bindings.py
def resolve(bindings: Bindings, action: str, value: str, spec: Mapping[str, Any]) -> tuple[str, str]:
    """(flow, why_not): the flow this action runs for this value, or "" and why none does."""
    flow = bindings.flow(action, value, spec.get("flow", ""))
    if flow:
        return flow, ""
    return "", f"no flow is bound for {value or 'this'} under [{action}]: bind one in .factory/actions.toml"
```

```toml
# plugins/factory/sdlc/catalog.toml
[actions."task.start"]
name = "Start"
does = "starts work on the task: its kind's flow, else its department's; none bound: says so"
on = "task"
needs = "update"
by_department = { engineering = "feature-delivery", quality = "quality-fix", design = "design-to-main", cos = "decide" }
unbound_departments = { product = "TBD", release = "TBD", upkeep = "TBD" }  # each becomes its follow-up task's key
```

## Tests

Tiers: **unit** = `tests/` (stdlib, no engine); **engine** = `engine/tests/` (its own CI job; the real catalog,
bindings and flows, only the Temporal client and the tracker faked; time by the engine's time-skipping environment,
never a sleep). Every row is red before the change.

| Criterion | Test (file, tier) | Asserts |
|---|---|---|
| 1 | `engine/tests/test_flow_desk.py`, engine | Start on a quality task: the run's flow id is `quality-fix`; after the approve-plan step completes the task is still open and its labels are unchanged (only the merged PR closes it) |
| 2 | `engine/tests/test_flow_desk.py`, engine | Start on a product, release and upkeep task: refused with the exact message, no run started, no label changed |
| 3 | `engine/tests/test_flow_desk.py`, engine | Start on a decision task runs `decide`; approved settles done, changes open, rejected dropped, and the timeout exit settles open (time skipped) |
| 4 | `tests/test_sdlc.py`, unit | The contract check over the real `org.toml` passes; over a synthetic org with one extra department it fails and names that department; over a catalog row whose key is not a department, whose flow is not the factory's, does not run in the engine, does not take a task, or has a different `department`, each fails naming it |
| 5 | `tests/test_bindings.py`, unit | A project binding `"*"` resolves every kind, including an unbound department's, to its flow, with no refusal |
| 6 | `tests/test_skillcheck.py`/CI | `factory task check` and `factory sdlc check` pass on this repo |

Beside the criteria:

- **The three faces agree** (`engine/tests/test_flow_desk.py`, engine): for the same bound kind and the same unbound
  kind, the Desk preview (`plan()`), `factory task act` and the board's `runnable` give the same flow or the same
  refusal, from the real catalog and bindings.
- **Resolver** (`tests/test_bindings.py`, unit): `task.create`, `task.drop` and `environment.run` resolve to their catalog
  flow after the change; `task.start` with an unbound kind, an empty value, a kind absent from `tasks.toml`, and one
  unbound kind among several bound ones each give "" and the message; `Bindings.flow` is unchanged.
- **The rename** (`tests/test_bindings.py`, unit; `engine/tests/test_backlog_engine.py`, engine): a project binding
  `review` gets "no flow `review`; the factory's is now `decide`" from `bindings.problems`; a past run recorded as
  `review` still shows that name on the board, read from the run.
- **Project check** (`tests/test_bindings.py`, unit, on a synthetic project): `bindings.problems` flags a kind that
  resolves to no flow. This repo's own state is checked by `factory task check`, not by a test here.
- **Flows** (`tests/test_flow.py`, unit): each new flow passes `factory sdlc check`; `quality-fix` has no step that
  settles a task.

## Open Questions

- [ ] Operations tasks under `decide` close on one approval. Recommended: bind `cos` to `decide` for `decision` only and
  put operations in its own follow-up task, because an operations task is work, not a decision; this needs the table to
  accept a kind as well as a department (a catalog key `by_kind`, resolved before `by_department`).

## Implementation Checklist

- [ ] Add `bindings.resolve` and its tests; keep `Bindings.flow` unchanged
- [ ] Make `flow` optional in `action_problems` when `by_department` exists; add the department/flow key checks
- [ ] Create `decide`, `quality-fix` and `design-to-main`; remove `review.json`
- [ ] Update the catalog: `by_department`, `unbound_departments`, the comment
- [ ] Move `engine/actions.py`, `board.py` and `tasks/cli.py` onto `resolve`
- [ ] Show the flow or the refusal on the Desk's Start
- [ ] Rename `review` in tests and docs; write the department table in `docs/factory-sdlc.md`
- [ ] File the product, release, upkeep (and operations) tasks and put their keys in `unbound_departments`
- [ ] Run the project's gate (`factory verify`)

## Acceptance Criteria

1. Start on #300 runs `quality-fix`; approving the plan does not close it.
2. Start on a product, release or upkeep task is refused with the message and changes nothing.
3. Start on a decision task ends in done on approval.
4. A new department in `org.toml` with neither a flow nor an `unbound_departments` entry fails CI.
5. A project that binds `"*"` in `.factory/actions.toml` still starts every kind.
6. `factory task check` and `factory sdlc check` are clean.
