# Review: #456 — Revise at a human step

**Design:** [design.md](design.md)

## What This Does

A small comment at a decision no longer repeats the whole loop: the agent that wrote the work changes just that, and you are asked again.

- Approve with a note: the work goes on, and later agents get your note (not at the merge approval)
- Revise: the writing agent resumes its session, changes only that, and you are asked again; at the merge, checks, looks and the review gate run again
- Discuss: one button opens that agent in a terminal; what you change together is recorded when you exit, and nothing changed means the decision still waits
- Each answer says what it does before you write, and an answer that cannot be taken is refused without touching the run
- Works in the shipped flows with nothing to set up; a project sets only on/off, who revises and where to continue

## Data Changes

- Session IDs and an open discussion's starting point, as small files in the factory's state folder, per run
  Agents cannot write there; they go when the run ends. No run log schema change.

## New Files

- `plugins/factory/sfactory/agentclients.py`
  What differs between Claude Code, Codex and a custom client, as data.
- `plugins/factory/sfactory/agentsession.py`
  Keeps session IDs and decides resume or fresh.
- `plugins/factory/sfactory/terminals.py`
  Where a discussion opens: system terminal (default) or Orca.
- `engine/engine/discuss.py`
  The discussion itself.
- `tests/test_agentsession.py`, `tests/test_terminals.py`, `engine/tests/test_discuss.py`, `tests/fixtures/agent-sessions/`
  Their tests, and samples of what each client prints.

## Modified Files

- `plugins/factory/sfactory/flow.py`, `sdlc.py`, `callflow.py`, `brief.py`, `runlog.py`
  The new answer and its rules, the side step that resumes another, the note, and revised files replacing the originals.
- `plugins/factory/sfactory/config.py`, `runner.py`, `agentresult.py`, `agentsandbox.py`, `hostos.py`
  Resume by ID, interactive sessions, opening a terminal.
- `engine/engine/` workflow, activities, models, service, CLI, settings and Desk pages, and `sfactory/ui/html.py`
  Run the revision, offer the buttons, configure Revise.
- `plugins/factory/sdlc/` catalog, six flows and two processes
  Add the revise steps.
- `docs/factory-sdlc.md`, `docs/factory-toml.md`, the run skill, fourteen existing test files

Totals: 8 new, 48 modified

## Key Decisions

- Why does an approval with a note end the trust streak? It is an ordinary approval everywhere else, but not one "as is", so it must not help the step stop asking you.
- Why does your own terminal session run outside the engine? No workflow has to hold a terminal open; the engine still records and commits the result, even if the run fails or is held in between.
- What changes for a project with its own agent settings? With its own command and no named client it starts fresh instead of continuing "the latest session". Two settings are now refused, with what to write: `resume_args` that does not name the session (the old documented `--continue`), and a sandbox whose settings are never passed to the agent.

## Open Questions

- Split into three tasks (note, Revise, Discuss)? Recommended: yes if you want something usable sooner; it is designed whole here.
- Codex is proven only by contract tests on its documented output, and cannot be selected until #370 (native agent commands) gives it its deny list. Recommended: accept.
- A Desk opened from another machine only shows the command. Recommended: accept; a terminal in the browser is its own task.
- Does resuming actually save time and tokens? Recommended: ship, compare after about ten revisions, turn off by config if not.
- Should the conflict-resolving step also resume the build? Recommended: no.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
