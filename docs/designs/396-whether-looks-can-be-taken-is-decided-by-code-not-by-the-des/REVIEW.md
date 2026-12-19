# Review: #396 — Whether looks can be taken is decided by code

**Design:** [design.md](design.md)

## What This Does

A design that asks for screenshots in a project that cannot be served no longer fails the run; the factory says what was not looked at.

- The design check judges only whether the request for looks is written correctly.
- When pages cannot be served, the run goes on and you see each unverified criterion when you approve the design and the merge.
- The lint rule and the skill prose that tried to teach agents this are deleted.

## New Files

- `plugins/factory/sdlc/blocks/look-plan.toml`
  A short script step that states, before you approve a design, what will or cannot be looked at.

## Modified Files

- `plugins/factory/sfactory/look/`
  The check ignores the project and machine; the look step records "not taken".
- `plugins/factory/sdlc/flows/feature-delivery.json`
  Adds the step and shows its result at the design approval.
- `plugins/factory/skills/complete-feature/SKILL.md`
  An unlooked criterion stays unticked without failing the run.
- `plugins/factory/skills/design-task/SKILL.md` and `plugins/factory/skillcheck/`
  Delete the old workarounds.
- Docs and tests follow.

Totals: 1 new, 19 modified

## Key Decisions

- Why a new step? At design approval no look has run yet, and the fact should come from code, not from the report agent.
- Why does completion not fail? The criterion cannot be verified in this project, so failing would only move today's failure later.

## Open Questions

- Keep the quick-change flow's "this flow takes no looks" line, although the task says to delete it? Recommended: keep it; that flow has no look step.
- Add the new step, or report unlooked criteria only at the merge? Recommended: add it.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
