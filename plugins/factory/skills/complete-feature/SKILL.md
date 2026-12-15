---
name: complete-feature
description: Checks every acceptance criterion of a built task against the code and tests, then commits the work, and stops there. Use when a task is built and documented and ready to be committed for review.
argument-hint: <task key>
metadata:
  department: engineering
  needs: [shell, file-edit]
---

# Complete a feature

Check that the task is done, then commit it. The task key is `$ARGUMENTS` (the `#` is optional).

You stop after the commit. The flow's next steps run the review gate, open the pull request and land it: do not
push, open a pull request, review or merge here.

The project's guidance, if given below or in `<sdlc dir>/guidance/complete-feature.md`, adds its own rules for what
counts as done and how it commits.

## 1. Find the task and the design

No key: stop; an interactive run asks. `factory task show KEY --json` gives the task's fields, body and parent;
`factory task design-path KEY` prints its design file (never build the path). If neither the task nor the design
exists, say so and stop.

## 2. Check it is done

Read the design's acceptance criteria (the task body when it has no design). Check each one against the code and the
tests on this branch, and tick it in the design. If one is not met, say which and stop: it goes back to the build.
A criterion you cannot verify is not met: say why.

Nothing here marks the task done: the merge of the pull request does. Work out the task line the pull request will
carry and put it in your result, so the flow's later steps can use it: "finishes the task", "is one part of the task",
or "finishes the last open part of the parent" (check the parent's other open sub-tasks with `factory task show` on the
parent).

## 3. Commit

Run `git status`. Stage every file that belongs to this task: the implementation, the tests, the config, the updated
docs and design files. Stage everything only when everything in the tree belongs to it. Never commit only the docs when
code changed. Leave out files that look like secrets or local settings and say so.

Follow the repo's commit conventions: read its CLAUDE.md files and `git log` for the subject format, scope and
language, then write:

- a subject in that format that names the task key and what changed;
- a body of one to three lines on what the person who owns the task, or the product, can do now.

Add no AI attribution line unless the repo's own rules ask for one. Do not skip hooks. If a hook fails, fix the cause
and commit again; never amend a commit you did not make in this step.

## When nobody can answer

In an unattended run (`FACTORY_RUN` is set) there is no one to ask. A criterion that is not met is a stop, not a
question: end with the unmet criterion and the evidence, and make no commit. If you are unsure whether a changed file
belongs to the task, record the question under "Open Questions" in the design with your recommendation, leave the file
out of the commit when the recommendation is "no", and list it in your result. Interactive runs may ask.

## Result

- Task key, name and the design's path.
- Each acceptance criterion with how you verified it.
- The commit's short hash and subject.
- The task line for the pull request.

Boundaries: never edit the project's rules (its skills folders, `.factory.toml`, the SDLC folder `.factory/`).
