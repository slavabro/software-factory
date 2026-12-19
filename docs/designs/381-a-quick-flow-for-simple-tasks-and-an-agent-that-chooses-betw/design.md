# #381: A quick flow for simple tasks, and an agent that chooses between it and the full flow

**Design:** approved

## Description

A small task (a colour, a touch-up, a copy fix) paid for a design, a design review and a design approval. This ships
`quick-change`, a flow of its own in the library with one short design step and then the build, that a person picks per task (Desk Run ▸, or `factory task run KEY --flow
quick-change`). The agent that chooses between the quick and the full flow is a later layer: it needs a step to hand a run
over to another flow, which nothing offers yet, and the principal decided (2026-12-19) to have the quick flow running first
and iterate. That layer's draft is kept in the follow-up task, not built here.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sdlc/flows/quick-change.json` | Create | The flow, written out whole (no `extends`): the main flow's steps with one short design step, and without design review, report, design approval and the looks |
| 2 | `plugins/factory/sdlc/blocks/quick-change.toml` | Create | The agent block for its build step |
| 3 | `plugins/factory/skills/quick-change/SKILL.md` | Create | Builds a small task from its short design and tests; fails with "needs the full flow" when not small |
| 4 | `tests/test_delivery_flow.py` | Modify | `QuickChange`: whole library flow, passes `check`, steps and gates, build block, the steps shared with the main flow, startable by hand and bound to no department |
| 5 | `tests/test_sdlc.py` | Modify | The `factory:verify` card lists `quick-change`; the assertion is by membership |
| 6 | `tests/test_reentry.py` | Modify | The re-entry phrase the quick skill quotes is the prompt's |
| 7 | `docs/factory-sdlc.md` | Modify | The shipped flows list and a paragraph on picking it |

## Technical Design

| Decision | Choice | Rationale |
|---|---|---|
| Shape | a whole flow, not a patch of `feature-delivery` | The principal's call: a flow of its own, as made in the UI. The cost is a copy of the merge path, kept in step by a contract test (`QuickChange`), not by construction |
| Stops kept | `verify`, `gate`, `approve-merge` (asks always, binds head), `merge-gate`, `merge`, `watch` | Only a merge the principal approves closes a task (D-45) |
| Design | one `design` step (`factory:design-task`, sonnet, 20 min, told to keep it short) | The principal wants a design before the build, and nothing else around it |
| Stops dropped | review, report, approve (of the design), look, look-again | The principal's call; the looks are a later step, so the merge report and approval no longer cite them |
| How it starts | a manual trigger on a task, bound to no department | Run ▸ and `--flow` list every flow that takes the task; `by_department` is unchanged |
| Build | block `factory:quick-change`, sonnet, 45 min, no `requires` and no design input | It follows the short design; there is no approval of it to require |

The flow's steps, in order: start, design, build, docs, verify, complete, gate, open-pr, name-in-pr, sync, recheck (the main flow's merge-conflict path), report-merge, approve-merge,
release, merge-gate, merge, watch.

## Constraints & Verification

- Step ids shared with `feature-delivery` keep their names, so the Desk reads them alike.
- Not to do: no change to `feature-delivery`, `by_department` or any code.
- Gate: `factory verify`, and the checks in CLAUDE.md's "Check before you push".

## Testing Approach

| # | Test | File | Tier | Description |
|---|------|------|------|-------------|
| 1 | whole library flow, passes check | `tests/test_delivery_flow.py` | unit | in `factory_flows`, no `extends`, `sdlc check` clean |
| 2 | steps and gates | `tests/test_delivery_flow.py` | unit | exact step list; the design steps are gone; `approve-merge` asks always and binds head like the main flow's |
| 3 | design and build | `tests/test_delivery_flow.py` | unit | one `design` step on `factory:design-task`; build is `factory:quick-change`, no `requires`, no `inputs` |
| 4 | by hand only | `tests/test_delivery_flow.py` | unit | takes a task for any kind; in no department's `by_department` |
| 5 | shared steps | `tests/test_delivery_flow.py` | unit | each step it shares with the main flow is the main flow's own, apart from what names a looks file |
| 6 | conflict path | `tests/test_delivery_flow.py` | unit | `merge-gate` and `recheck` route like the main flow's |

## Implementation Checklist

1. [x] Create `plugins/factory/sdlc/flows/quick-change.json`.
2. [x] Create `plugins/factory/sdlc/blocks/quick-change.toml`.
3. [x] Create `plugins/factory/skills/quick-change/SKILL.md`.
4. [x] Add `QuickChange` to `tests/test_delivery_flow.py`.
5. [x] Update `docs/factory-sdlc.md`.
6. [x] Add the shared-step and conflict-path tests, and the re-entry phrase.
7. [ ] Run the project's gate and fix what it reports.

## Acceptance Criteria

- [x] `quick-change.json` passes `factory sdlc check` and has no design, review, report, design approval or look step.
- [x] `approve-merge`, `verify`, `gate`, `merge-gate` and `merge` are in it.
- [x] It runs from Run ▸ and `factory task run KEY --flow quick-change` on any task.
- [ ] The checks in CLAUDE.md pass.

## Open Questions

- [ ] The agent that chooses between quick and full (needs a step that hands a run over to another flow): a follow-up task. Recommended: after a few real quick runs.
- [ ] Looks: a UI change is not screenshotted in the quick flow. Recommended: let the quick build write a small `## Looks` block, so the same `look` steps can run.
