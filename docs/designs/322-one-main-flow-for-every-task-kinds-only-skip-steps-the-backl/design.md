# #322: One main flow for every task

**Design:** reviewed

## Description

An upkeep task (#246) and an operations task (#101) were closed with nothing built: Start offered the `decide` flow,
where one approval marks the task done. The board also shows one set of stage columns per flow. After this change every
task runs one main flow, a variant only skips or changes its steps, only a merge closes a task, and the board shows one
set of columns derived from the flows.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/sdlc.py` | Modify | Built-in flows resolve with the project's; `shipped()` is the one reader of a factory flow; a stage may be stated on every step of it; `unbound_departments` goes |
| 2 | `plugins/factory/sdlc/flows/quality-fix.json`, `feature-delivery.json` | Modify | The variant becomes a patch; the main flow states a stage on every step |
| 3 | `plugins/factory/sdlc/flows/design-to-main.json` | Modify | A patch of `feature-delivery` |
| 4 | `plugins/factory/sdlc/flows/decide.json`, `sdlc/blocks/task-settle.toml` | Delete | |
| 5 | `plugins/factory/sdlc/catalog.toml` | Modify | `task.start` gets `flow = "feature-delivery"`; the table holds only variants |
| 6 | `plugins/factory/sfactory/tasks/steps.py` | Modify | Delete `settle`, its `STEPS` row and `OUTCOME_STATUS`: no step closes a task |
| 7 | `plugins/factory/sfactory/bindings.py` | Modify | The table check: a variant extends the default flow; no unbound list, no department match, no `RENAMED` |
| 8 | `plugins/factory/sfactory/board.py` | Modify | One column per stage name, merged across flows; `runnable` uses `resolve` |
| 9 | `engine/engine/backlog.py` | Modify | No `"review"` fallback |
| 10 | `engine/engine/desk/backlog_pages.py` | Modify | Start only for a bound flow; columns by stage; drag to the card's first stage; settings text |
| 11 | `plugins/factory/sfactory/tasks/cli.py` | Modify | Column names without a flow group; `run` with no flow takes only the bound one |
| 12 | `.factory/actions.toml` | Create | This repo: `decision` runs `design-to-main` |
| 13 | `tests/test_bindings.py`, `tests/test_backlog.py`, `tests/test_sdlc.py` | Modify | Below |
| 14 | `engine/tests/test_backlog_engine.py` | Modify | Below |
| 15 | `docs/factory-sdlc.md`, `docs/designs/backlog.md`, `docs/BACKLOG.md` | Modify | The rule, the board, decision D-49 (replaces D-45) |

## Technical Design

```
                 Design                      Build      Land
main flow        design review compact ▸you  build      docs verify complete gate PR ▸you merge watch
quality-fix      plan ▸you                   build      docs verify complete gate PR ▸you merge
design-to-main   design review compact ▸you  (skipped)  complete PR ▸you merge
```

| Decision | Choice | Rationale |
|----------|--------|-----------|
| The main flow | `feature-delivery`, named by the catalog's `task.start` `flow` | One place names it; code never does |
| A variant | A patch whose `extends` is `feature-delivery` (the project's flow of that id), not `factory:feature-delivery` | A project's change to the main flow reaches every variant |
| A project removed a step a variant skips | Nothing to do, no error; a `set` or `insert` that names a missing step is an error naming the variant | Skipping what is gone already holds |
| `factory:<id>` | The factory's flow whole, patches applied over the factory's own files (`shipped()`) | `sdlc new`, `extends: factory:x` and the catalog check mean the same thing |
| A copy's `copied_from` hash | Of the resolved flow when the file is a patch, of the file otherwise | A change to the main flow still says "the factory has moved on"; old hashes still match |
| A kind with no line | Runs the main flow | The main flow ends in a merge, so the fallback cannot close work unbuilt (D-45's risk) |
| Variants by department | `quality`, `upkeep` → `quality-fix`; `design` → `design-to-main` | A project binds any kind in `.factory/actions.toml` |
| A flow's `department` | Says who the flow belongs to; no longer must equal the table's key | One variant serves several departments |
| Closing on an approval | Removed: `decide` and `task-settle` are deleted | A task is done when its PR merges; Drop is the explicit way out |
| Board columns | Open, one per stage name across the task flows, Done, Dropped | A new flow or stage adds itself; nothing is listed in code |
| Order of merged stages | The default flow's order; another flow's new stage goes after the stage before it; on a conflict the first flow wins | Deterministic, needs no setting |
| Stages under a patch | The main flow states `stage` on every top-level step; consecutive equal names are one stage; a step without one joins the stage before it | Skipping or replacing steps needs no rule, and the Flow editor's saved patches are unchanged |
| Run ▸ | The bound flow is Start; other flows stay under "Other flows", named | Running another flow is a person's explicit choice, and none closes without a merge |

### Code Examples

```python
# plugins/factory/sfactory/sdlc.py
def stages(steps: list[Any]) -> list[tuple[str, list[str]]]:
    """(stage name, its top-level step ids) in order: a step's `stage` names the stage it and the steps after it are
    in, so the same name on consecutive steps is one stage; steps before the first named one are in a stage named ""."""
    out: list[tuple[str, list[str]]] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        name = str(step["stage"]) if isinstance(step.get("stage"), str) else None
        if not out or (name is not None and name != out[-1][0]):
            out.append((name or "", []))
        out[-1][1].append(str(step.get("id")))
    return out
```

`load()` puts the factory's action flows into `processes` before `resolve_patch_flows`, so a shipped variant resolves
against the project's main flow by the mechanism project patches already use. `shipped()` is called by `base_of` and
`base_flow` (a `factory:` ref), `catalog_table_problems`, `sdlc new --from` and the `copied_from` check.

The variants' patches: `quality-fix` skips `review`, `compact`, `watch`, and sets `design` (description "Plan the fix",
budget, instructions), `approve` (description, shows, `exits.changes = design`); the step id `plan` becomes `design`.
`design-to-main` skips `build`, `docs`, `verify`, `gate`, `watch`, and sets `complete.instructions`, `open-pr.inputs`
(no review-gate body), `approve-merge.exits` and `merge-gate.on_fail` (both back to `design`).

```python
# plugins/factory/sfactory/sdlc.py
def shipped(flow_id: str, stack: tuple[str, ...] = ()) -> dict[str, Any] | None:
    """A factory flow whole: its file, or, when it `extends` another factory flow, that one with its patch applied.
    None when there is no such flow. SdlcError when the factory's own files are broken."""
    path = starters().get(flow_id)
    if path is None:
        return None
    data, problems = _json(path)
    if not problems and "extends" in data:
        ref = str(data["extends"]).removeprefix("factory:")
        base = None if flow_id in stack else shipped(ref, (*stack, flow_id))
        if base is None:
            problems = [f"{path}: extends `{data['extends']}`, which is not a factory flow"]
        else:
            data, problems = apply_patch(base, data, str(path))
    if problems:
        raise SdlcError("; ".join(problems))
    return data
```

```python
# plugins/factory/sfactory/board.py
def merged_stages(sequences: Iterable[Iterable[str]]) -> list[str]:
    """Every stage name once, in an order that keeps the first sequence's: a later sequence's new stage goes after the
    stage that precedes it there."""
    out: list[str] = []
    for names in sequences:
        at = 0
        for name in names:
            if name in out:
                at = out.index(name) + 1
            else:
                out.insert(at, name)
                at += 1
    return out
```

The columns are those of the flows Start runs for the project's kinds (the catalog default first), then any flow with a
live run; a flow offered only under "Other flows" adds its columns when it runs.

A stage column is `Column("stage:<name>", "<name>", stage=True)`. A card with a run sits in the stage of its step. A
flow with no named stage keeps one column of its own name, as today. A card's `data-start-column` names the first stage
of its bound flow; only that column accepts the drop.

## Constraints & Verification

- No flow id, stage name or kind is written in `board.py`, `backlog_pages.py` or `bindings.py`.
- A kind, department or flow added later needs no code: a `by_department` row, or a line in a project's
  `actions.toml`, and a flow file.
- A run waiting in `decide` when the engine takes this change finds no `settle` step and fails; its task is not closed.
- A project that binds `decide` is told by `factory task check` that it is not one of its flows.
- Gate: `factory verify`.

## Testing Approach

Red on today's code first: tests 3, 7 and 8 (an unbound kind is offered `decide`; an approval closes a task).

| # | Test | File | Tier | Description |
|---|------|------|------|-------------|
| 1 | Stages under a patch | `tests/test_sdlc.py` | unit | Repeated names are one stage; skipping the first step keeps it; a name that returns later is refused; a saved patch round-trips |
| 2 | A project changes the main flow | `tests/test_sdlc.py` | unit | An added step is in every variant; a skipped step the project removed is no error; a `set` of a missing step names the variant; a patch of `factory:quality-fix` has its steps; a self-extending or missing base is refused; a copy of a variant holds resolved steps and its hash moves with the main flow; a plain flow's hash is its file's |
| 3 | Only a merge closes | `tests/test_bindings.py` | unit | No task step but `apply` can write `done` or `dropped`; every flow Start can run has a `merge` that requires an approval bound to the head |
| 4 | Variants and kinds | `tests/test_bindings.py` | unit | Each table flow extends the default and uses only its stages; every org department resolves; this repo's `task check` is clean and `decision` runs `design-to-main`; a project binding `decide` is told it is not a flow |
| 5 | Stage merge | `tests/test_backlog.py` | unit | Order kept, new stage placed, conflicts, empty input |
| 6 | One set of columns | `tests/test_backlog.py` | unit | Runs of two flows in one stage count 2 in one column; a new stage adds one column; a flow with no stage keeps its own; a flow under Other flows adds columns only when it runs; a `quality-fix` run at `start` sits in Design |
| 7 | Start offers only the bound flow | `tests/test_backlog.py` | unit | A kind bound to a missing flow has no bound flow and no other takes its place |
| 8 | Button and drag, every kind | `engine/tests/test_backlog_engine.py` | engine | The Start link, `data-start`, `data-flow` and `data-start-column` name the flow `resolve` gives and its first stage; all absent when none is bound |
| 9 | A variant in the engine | `engine/tests/test_backlog_engine.py` | engine | A run waits at its approval in `stage:Design` with the task not done; after approving, still not done |
| 10 | CLI run | `engine/tests/test_backlog_engine.py` | engine | `task run KEY` with no flow takes the bound one; with none bound it refuses and starts nothing |

## Acceptance Criteria

- [ ] Every department's task runs `feature-delivery` or a patch of it.
- [ ] No factory block or flow moves a task to done or dropped from an approval.
- [ ] The Start button, drag and `factory task run` use only the bound flow.
- [ ] The board has one column per stage name, and a flow with a new stage adds a column with no code change.
- [ ] `factory sdlc check` and `factory task check` are clean on this repo.

## Open Questions

- [x] Should "approve" close a task? No: it moves to the next step (the principal, 2026-12-16).
- [x] One flow or many? One main flow; variants skip or combine its steps (the principal, 2026-12-16).
- [x] A decision task? Its options are written up, you choose, the document is merged.
- [ ] Product and release tasks run the main flow until #302 and #303 give them their own variants. Recommended: keep,
  because nothing closes without a merge you approve.
