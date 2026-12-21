# Review: #456 — Revise at a human step

**Design:** [design.md](design.md)

## What This Does

A small comment at a decision no longer repeats the whole loop: the agent that wrote the work changes just that, and you are asked again.

- Approve with a note: the work goes on, and later agents get your note (not at the merge approval)
- Revise: the writing agent resumes its session, changes only that, and you are asked again; at the merge, checks, looks and the review gate run again
- Discuss: one button opens that agent in a terminal; what you change together is recorded when you exit, and nothing changed means you are asked again
- Works in the shipped flows with nothing to set up; a project sets only on/off, who revises and where to continue

## Data Changes

- Session IDs as small files in the factory's state folder, per run and step
  Agents cannot write there. No run log schema change.

## New Files

- `plugins/factory/sfactory/agentclients.py`
  What differs between Claude Code, Codex and a custom client, as data.
- `plugins/factory/sfactory/agentsession.py`
  Keeps session IDs and decides resume or fresh.
- `plugins/factory/sfactory/terminals.py`
  Where a discussion opens: system terminal (default) or Orca.
- `engine/engine/discuss.py`
  The discussion itself.
- `tests/test_agentsession.py`, `engine/tests/test_discuss.py`
  Their tests.

## Modified Files

- `plugins/factory/sfactory/flow.py`, `sdlc.py`, `callflow.py`, `brief.py`
  The new answer, the side step that resumes another, the note, and revised files replacing the originals.
- `plugins/factory/sfactory/config.py`, `runner.py`, `agentresult.py`, `agentsandbox.py`, `hostos.py`
  Resume by ID, interactive sessions, opening a terminal.
- `engine/engine/` workflow, activities, models, service, CLI, settings and Desk pages
  Run the revision, offer the buttons, configure Revise.
- `plugins/factory/sdlc/` catalog and eight shipped flows
  Add the revise steps.
- `docs/factory-sdlc.md`, `docs/factory-toml.md`, the run skill, existing tests

Totals: 6 new, 40 modified

## Key Decisions

- Why is "approve with a note" an ordinary approval? So trust streaks, requirements and the production rule keep working unchanged.
- Why does your own terminal session run outside the engine? No workflow has to hold a terminal open; the engine still records and commits the result.
- What changes for a project with its own agent command? It no longer continues "the latest session": without a named client it starts fresh with the full prompt.

## Open Questions

- Split into three tasks (note, Revise, Discuss)? Recommended: yes if you want something usable sooner; it is designed whole here.
- Codex is checked only by contract tests (not installed here; full flows need #370). Recommended: accept, verify with #370.
- A Desk opened from another machine only shows the command. Recommended: accept; a terminal in the browser is its own task.
- Does resuming actually save time and tokens? Recommended: ship, compare after about ten revisions, turn off by config if not.
- Should the conflict-resolving step also resume the build? Recommended: no.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
