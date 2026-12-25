---
name: quick-change
description: Plans, builds, tests and documents a small, local task in one pass, and stops when the task is not small. Use when the quick flow's build step runs.
argument-hint: <task key>
metadata:
  department: engineering
  needs: shell file-edit
---

# Plan, build and document a small change

The task key is the first word of `$ARGUMENTS` (the `#` is optional). This flow has no design step and nobody reviews a plan: the plan is yours, a few lines in `build.md`.

The project's guidance, if given below or in `<sdlc dir>/guidance/quick-change.md`, adds its own rules for building.
Follow it and the repo's CLAUDE.md files for every folder you touch.

1. The task is the task file your step's context names (by hand, `factory task show KEY --json`): the ask and its
   comments are what to build and its acceptance criteria. No key: stop.
2. **Is it small?** Before you change anything: if the task needs more than a local change (a second area, stored
   data, an API, a security behaviour, a decision that is the principal's), touch no file and return the step's
   result as blocked, asking "needs the full flow: <why>". The principal starts the full flow. If it turns out big only once you are
   in it, stop the same way, and say which files you had already changed.
3. Write the plan at the top of `build.md`: what changes and where, and how each acceptance criterion will be proved.
4. Build by the plan, with its tests, in the repo's existing patterns. Run only the tests you name (the ones
   the plan names, and any you add or touch); the full suite is CI's, never yours, here or in a subagent.
5. Fix the docs and CLAUDE.md lines the change made false, with minimal edits, and nothing else.
6. List in `build.md` the acceptance criteria you proved and any you could not. The factory commits what you leave.

Leave the task's status, labels and milestone alone: a flow moves a task, and closes it once its change
lands and its rollout is healthy. Never edit the project's rules (its skills folders, `.factory.toml`, the SDLC folder).

## When this step runs again

If your prompt has the paragraph "This step runs again. What sent it back: ...", read what failed or what the person
asked for: the paragraph, the task's comments (`factory task show KEY`) and the pull request's comments
(`gh pr view --comments`). When the checks on the pull request failed, read what the paragraph quotes (the lines that name a failure
first); when it was cut, its note names the whole after `whole:`. Fix only that, and run the tests it names again, by name; the full suite is CI's, never yours, here or in a
subagent. When the review's bar sent it back, the paragraph lists the findings at the bar: fix each, or, when you hold it stands, say so in `build.md` under `## Answers to the review`, one line per finding (its place, then why, with the file and line or the test that shows it). The next review reads your answers; the lens that raised a finding judges it. When the paragraph says a merge is open and your step asks only to resolve it, resolve the conflicts `git status` shows and change nothing else.
