# #727: The project's upgrade flow is an old copy that cannot start

**Design:** approved

## Description

`.factory/processes/upgrade.json` is an old one-step copy of the shipped upgrade flow. Its one step leaves work for steps it lacks (file the tasks, open the PR), so `factory sdlc check` warns twice and the flow does not start. The project's flow becomes a reference to `factory:upgrade`, so it follows the library and cannot drift again.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `.factory/processes/upgrade.json` | Modify | Replace the copy with the one-line reference `{"extends": "factory:upgrade"}`. This is a project rules file (the SDLC folder); the task asks for exactly this change. |

## Technical Design

The file becomes exactly `{"extends": "factory:upgrade"}` and drops `name`, `description`, `runs_in`, `triggers`, `limits` and `steps`: the shipped flow supplies them (`docs/factory-sdlc.md`, the one-line reference, what `flow.attach` writes). With `extends` its only key, `flowlib.origin` reads the flow as the library's as-is, not a changed patch, and a later change to the shipped name or description reaches the project. The shipped flow's first trigger is the same weekly schedule (`0 6 * * 1`), so the schedule `flow-upgrade-0` (flow id plus trigger index) keeps its name and its cron. The dropped `limits.budget_usd` (10) falls back to the shipped flow's limits; the shipped flow sets none of its own here, so the engine's derived default applies (rule 10: no tuned value is copied). No agent step is added or changed.

| Decision | Choice | Rationale |
|---|---|---|
| Reference or patch | Bare `extends`, no `patch` | Nothing differs from the shipped flow; FamilyOffice#400 did the same. |

```json
// .factory/processes/upgrade.json
{"extends": "factory:upgrade"}
```

## Principles

- principles.reuse: reuses the shipped `factory:upgrade` flow by `extends`; no second copy.
- principles.a-flow: the change of state stays a flow run in Temporal; only the flow's definition becomes a reference.
- principles.generic: nothing project-specific is added; the project keeps no copy.
- principles.root-cause: the cause is a copy that drifts; a reference removes the class.
- principles.simple: one key in one file, no patch.
- principles.prior-art: the same change landed in FamilyOffice#400 and the docs' one-line reference.
- principles.scales: no per-run cost or size change.
- principles.a-setting: the old budget is not kept; the shipped flow's limits apply (see Open Questions).
- principles.one-owner: the shipped flow owns name, description, steps, triggers and limits.
- principles.one-pattern: the same `extends` form every project flow uses.
- principles.decision-first: REVIEW.md leads with the verdict and the one decision.
- principles.no-magic-values: no copied tuned number; the budget cap is dropped.
- principles.code-over-agent: no agent step added or changed; the shipped flow's steps are untouched.

## Constraints & Verification

- Change only `.factory/processes/upgrade.json`; no shim, no `patch`.
- `factory sdlc check` must show no warning for `upgrade.json`.
- `factory sdlc show upgrade` must list the steps plan, upgrade, file tasks, deprecations, open PR, wait for checks, and the trigger with schedule `0 6 * * 1`.
- The schedule `flow-upgrade-0` still names the flow (engine id derived from flow id and trigger index; read in `engine/engine/ops.py`).

## Testing Approach

| # | Test | File | Kind | Description |
|---|------|------|------|-------------|
| 1 | `factory sdlc check` | none (command) | self-check | Passes with no warning naming `upgrade.json`. |
| 2 | `factory sdlc show upgrade` | none (command) | self-check | Resolved flow equals the shipped steps and keeps schedule trigger index 0. |

No new test file: a one-line config reference; the existing `sdlc check` is the contract.

## Implementation Checklist

- [x] 1. Modify `.factory/processes/upgrade.json` to the reference shown above.
- [x] 2. Run `sdlc check` and `sdlc show upgrade` and fix what they report.

## Acceptance Criteria

- [x] `.factory/processes/upgrade.json` holds only `extends: factory:upgrade`, so the flow reads as the library's as-is.
- [x] `factory sdlc check` prints no warning for `upgrade.json`.
- [x] The resolved flow's first trigger is the weekly schedule, so `flow-upgrade-0` still names it.

## Open Questions

- [ ] Keep the old `budget_usd: 10` limit as a patch? Recommended: no, because a copied number is a tuned guess (rule 10) and the shipped flow owns its limits.
