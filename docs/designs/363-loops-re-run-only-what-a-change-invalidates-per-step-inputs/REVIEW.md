# Review: #363 — Loops re-run only what a change invalidates

**Design:** [design.md](design.md)

## What This Does

When you send work back with "changes", the run repeats only the steps your change affected. Each step that runs again is told what changed.

- Each step declares what it reads (files, a part of the repo, your words, a decision) and what it makes. The engine keeps a fingerprint of those reads for each run of a step. A step's own edits to what it reads (the design review editing the design) do not count as a change next time.
- Each step has a re-run policy. The default is "always", which is today's behaviour. The others are: once; only if its reads changed; only the affected parts (for example, only some reviewer lenses); and only when the run has come back round a loop.
- A small, cheap "triage" step reads your words and writes a plan. The plan can add work. It can narrow a step only if that step's author allowed it. If triage is unsure, or its plan is invalid, everything runs.
- Every step the run passes over gets a row on the run page: ran, kept or skipped. A plain reason sits under the step name, for example "What it reads is the same as at attempt 2; that verdict stands", and the attempt is a link. A kept step has its own mark and word ("Kept") and shows "—" where nothing was measured.
- When you ask for changes, you can tick "Run every step again", and nothing is kept. The box appears only with "Ask for changes", on both answer forms.
- First use: the design approval loop (design, review, report). Second: the merge approval loop (build, docs, verify, review gate, report).

## Data Changes

- `ledger` (run log table)
  One row per decision about a step: what it read (digests), what it made, and why it ran, was kept or was skipped. A triage plan and a "run everything" answer are rows too. The table is created on first use. Old runs have no rows, so every step runs for them.

## New Files

- `plugins/factory/sfactory/rerun.py`
  The generic base: the decision rules, fingerprints, plan checking, and the two ports (where decisions are kept, how the world is read), each with an in-memory version that the contract tests run first.
- `plugins/factory/sfactory/areas.py`
  Named parts of the repo a step can read (the task's design folder, the whole tree), so no flow names a project's folder.
- `plugins/factory/sfactory/contexts.py`
  What a re-entered step can be told (your words, why it runs, its last attempt, what changed, what was kept, its scope); the reviewer-lens parts; and the one wording of every reason.
- `plugins/factory/sfactory/digests.py`
  Reads the world to make the digests (files, git trees, your words).
- `plugins/factory/sdlc/blocks/triage.toml` and `plugins/factory/skills/triage/SKILL.md`
  The cheap step that turns your words into a re-run plan.
- `engine/tests/histories/`
  Recorded histories of today's workflow, so the test proves the new code still replays them.
- Tests: `tests/test_rerun_contract.py`, `tests/test_rerun_flow.py`, `tests/test_sdlc_rerun.py`, `engine/tests/test_flow_rerun.py`.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  Decides, once and before the prompt is built, whether a step runs, is kept or is skipped. Records passed-over steps in one write. Records each step that runs, for agent and script steps alike. Builds the context from the list. Takes the "run everything" flag. The catch-up merge of a sent-back step moves to just before the decision.
- `plugins/factory/sfactory/runlog.py`
  The ledger table, and one list of every step result word (now including "kept").
- `plugins/factory/sfactory/sdlc.py`, `outputs.py`, `board.py`, `tasks/cli.py`, `status.py`
  The new settings and input forms with their checks, and the run status's reason lines. Tree digests and diffs. One place that says where a design folder is. The "Kept" mark.
- `plugins/factory/sdlc/flows/feature-delivery.json`, `catalog.toml`
  Declarations for both loops and the two triage steps. The default number of partial rounds allowed before a full one.
- `plugins/factory/skills/review-design/SKILL.md`, `review-code/SKILL.md`
  Run only the lenses the engine asks for, and say which verdicts stand.
- `engine/engine/` (`models.py`, `workflows/flow.py`, `activities/flows.py`, `ops.py`, `api.py`, `cli.py`)
  Carry the "run every step again" flag from the Desk, API and CLI to the run, and refuse it with anything but "changes" before a run starts.
- `engine/engine/desk/inbox_pages.py`, `pages.py`, `overview.py`
  The box on both answer forms. The run page's reason lines and "Kept" mark.
- `engine/tests/test_flow_engine.py`, `engine/tests/test_flow_desk.py`, `docs/factory-sdlc.md`, `docs/designs/delivery-flow.md`

Totals: 11 new, 24 modified

## Key Decisions

- The default stays "run again". A step is kept only when its author wrote a policy that allows it and its reads match. Skipping work silently is worse than paying for it.
- A model's plan can only add work, except on a step whose author opted into parts. A model reading free text must not cut a step the author did not open to it. When triage is unsure, or its plan is invalid, everything runs, and every few partial rounds a full one runs.
- The Temporal workflow does not change except for one forwarded flag. Every keep-or-run decision happens in the activity that picks the next step, before the agent's prompt is built. That way the decision is recorded once, replay never recomputes it, and the agent is told the same decision the run log shows.
- Researched: Bazel, Salsa, Dagster, Prefect, Nix, Argo, Step Functions, Airflow, Temporal, LangGraph, Gerrit, GitHub. The design follows content fingerprints and early cutoff, and says where it departs. No source turns free-text feedback into a re-run set, so triage is this design's own and is bounded.

## Open Questions

- Split into three tasks (the base, the design loop, the merge loop)? Recommended: yes, the base first.
- How many partial rounds before a full one? Recommended: 2.
- Triage as an agent only, with a rule-based one possible later? Recommended: yes.
- Should the review skills report which lenses they actually ran, so a mismatch shows? Recommended: yes, as a warning, decided before the design loop ships.
- Does a kept step count zero toward the run's cost cap? Recommended: yes.
- Is a periodic full audit of kept steps wanted? Recommended: later, once there is data.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
