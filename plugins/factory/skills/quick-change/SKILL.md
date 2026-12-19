---
name: quick-change
description: Builds a small, local task from its short design and its tests, and stops when the task is not small. Use when the quick flow's build step runs.
argument-hint: <task key>
metadata:
  department: engineering
  needs: shell file-edit
---

# Build a small change from its short design

The task key is the first word of `$ARGUMENTS` (the `#` is optional). The flow's design step wrote a short design; nobody reviewed it, so it is the plan and not an approval.

The project's guidance, if given below or in `<sdlc dir>/guidance/quick-change.md`, adds its own rules for building.
Follow it and the repo's CLAUDE.md files for every folder you touch.

1. `factory task show KEY --json`: the body is the ask and its acceptance criteria. No key: stop.
2. `factory task design-path KEY` prints where the design is; read it and its checklist. No design: say so and stop.
3. **Is it small?** Before you change anything: if the task needs more than a local change (a second area, stored
   data, an API, a security behaviour, a decision that is the principal's), touch no file, write "needs the full flow:
   <why>" in `build.md` and fail the step. The principal starts the full flow. If it turns out big only once you are
   in it, stop the same way, and say which files you had already changed.
4. Build by the checklist, ticking each item as it is done, with its tests, in the repo's existing patterns. Run
   `factory verify` on what you touched.
5. List in `build.md` the acceptance criteria you proved and any you could not.

Leave the task's status, labels and milestone alone: a flow moves a task, and the pull request that finishes it
closes it. Never edit the project's rules (its skills folders, `.factory.toml`, the SDLC folder).

## When this step runs again

If your prompt has the paragraph "This step runs again. What sent it back: ...", read what failed or what the person
asked for: the paragraph, the task's comments (`factory task show KEY`) and the pull request's comments
(`gh pr view --comments`). Fix only that, and run `factory verify` again. When the paragraph says a merge is open
and your step asks only to resolve it, resolve the conflicts `git status` shows and change nothing else.
