# Review: #363 — Loops re-run only what a change invalidates

**Design:** [design.md](design.md)

## What This Does

A flow can now say what each step reads and makes, so when you send work back with "changes" the run repeats only the steps your change touched, and tells each step what changed.

- Each step declares what it reads (files, a part of the repo, your words, a decision) and what it makes. The engine remembers a fingerprint of those reads for every step.
- Each step has a re-run policy: always (today's behaviour and the default), once, only if its reads changed, only the affected parts (for example, only some reviewer lenses), or only when the run has come back round a loop.
- A small cheap "triage" step reads your words and writes a plan. The plan can add work, and can narrow only a step whose author allowed it. If it is unsure or its file is invalid, everything runs.
- Every step the run passes over is a line in the run log: ran, kept or skipped, with the reason and which earlier attempt's result still stands.
- You can tick "Run every step again" when you answer, and nothing is kept.
- First use: the design approval loop (design, review, report), then the merge approval loop (build, docs, gate, review gate, report).

## Data Changes

- `ledger` (run log table)
  One row per decision about a step: what it read (digests), what it made, why it ran or was kept. Created on first use; old runs have no rows, so every step runs for them.

## New Files

- `plugins/factory/sfactory/rerun.py`
  The generic base: the decision rules, fingerprints, plan checking, and the ports with an in-memory implementation.
- `plugins/factory/sfactory/areas.py`
  Named parts of the repo a step can read (the task's design folder, the whole tree, the docs), so no flow names a project's folder.
- `plugins/factory/sfactory/contexts.py`
  The list of things a re-entered step can be told (your words, why it runs, its last attempt, what changed, what was kept, its scope), each bounded.
- `plugins/factory/sfactory/digests.py`
  Reads the world to make the digests (files, git trees, your words).
- `plugins/factory/sdlc/blocks/triage.toml` and `plugins/factory/skills/triage/SKILL.md`
  The cheap step that turns your words into a re-run plan.
- Tests: `tests/test_rerun_contract.py`, `tests/test_rerun_flow.py`, `tests/test_sdlc_rerun.py`, `engine/tests/test_flow_rerun.py`.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  Asks the decision rules when a step is entered, records kept and skipped steps, builds the context from the list, takes the "run everything" flag.
- `plugins/factory/sfactory/runlog.py`, `sdlc.py`, `outputs.py`, `tasks/board.py`
  The ledger table; the new settings and input forms with their checks; tree digests and diffs; one place that says where a design folder is.
- `plugins/factory/sdlc/flows/feature-delivery.json`, `catalog.toml`
  Declarations for both loops, and the two triage steps.
- `plugins/factory/skills/review-design/SKILL.md`, `review-code/SKILL.md`
  Run only the lenses the engine asks for; say which verdicts stand.
- `engine/engine/` (`models.py`, `workflows/flow.py`, `activities/flows.py`, `ops.py`, `api.py`, `cli.py`, `desk/inbox_pages.py`)
  The "run every step again" flag from the Desk, API and CLI to the run; the Desk shows ran and kept with reasons.
- `docs/factory-sdlc.md`, `docs/designs/delivery-flow.md`

Totals: 11 new, 17 modified (about 28 files, with the tests)

## Key Decisions

- The default stays "run again". A step is kept only when its author wrote a policy that allows it and the fingerprint matches, because skipping work silently is worse than paying for it.
- A model's plan can only add work, except on a step whose author opted into parts, because a model reading free text must not cut a step the author did not open to it. Unsure or invalid means full, and every few partial rounds a full one runs.
- The Temporal workflow does not change except for one forwarded flag. All the keep or run decisions happen in the activity that picks the next step, so they are recorded and replay never recomputes them.
- Researched: Bazel, Salsa, Dagster, Prefect, Nix, Argo, Step Functions, Airflow, Temporal, LangGraph, Gerrit, GitHub. The design follows content fingerprints and early cutoff, and says where it departs. No source turns free-text feedback into a re-run set, so triage is this design's own and is bounded.

## Open Questions

- Split into three tasks (the base, the design loop, the merge loop)? Recommended: yes, the base first.
- How many partial rounds before a full one? Recommended: 2.
- Triage as an agent only, with a rule-based one possible later? Recommended: yes.
- Should the review skills report which lenses they actually ran, so a mismatch shows? Recommended: yes, as a warning, decided before the design loop ships.
- Is a periodic full audit of kept steps wanted? Recommended: later, once there is data.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
