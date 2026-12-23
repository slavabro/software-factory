---
name: complete-feature
description: Checks every acceptance criterion of a built task against the code and tests, then commits the work, and stops there. Use when a task is built and documented and ready to be committed for review.
argument-hint: <task key>
metadata:
  department: engineering
  needs: shell file-edit
---

# Complete a feature

Check that the task is done, then commit it. The task key is the first word of `$ARGUMENTS` (the `#` is optional); the rest of the prompt is context.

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
tests on this branch, and tick it in the design. Read the proof that exists (the Build step's `build.md`, the gate's result in the
run); do not run the project's suites yourself: the gate step ran them outside the box, and a suite that needs more than your
box allows cannot finish here. Run one named test only when a criterion names it and no result shows it. If one is not met, say which and stop: the step reports blocked and the run waits for a person.
A criterion you cannot verify is not met: say why (one exception, for looks, is below).

A criterion citing `look:ID` is not yours to judge: the flow's look step runs after the review, on the head the
principal approves, and how the page looks is evidence they judge at the merge approval. Leave it unticked, name it in
your report as "seen at the merge approval", and still commit and write `complete.md`. Never start a browser. Check
whatever else the criterion says as usual: a part that can be checked and does not hold makes the criterion unmet.

Nothing here marks the task done: the merge of the pull request does.

## 3. Commit

Run `git status`. Stage every file that belongs to this task: the implementation, the tests, the config, the updated
docs and design files. Stage everything only when everything in the tree belongs to it. Never commit only the docs when
code changed. Leave out files that look like secrets or local settings and say so.

Follow the repo's commit conventions: read its CLAUDE.md files and `git log` for the subject format, scope and
language, then write:

- a subject in that format that names the task key and what changed;
- a body of one to three lines on what the person who owns the task, or the product, can do now, ending with the line
  your prompt names when it says how a commit you make names the run's subject (`Part of #12`).

Add no AI attribution line unless the repo's own rules ask for one. Do not skip hooks. If a hook fails, fix the cause
and commit again; never amend a commit you did not make in this step.

## When nobody can answer

In an unattended run (`FACTORY_RUN` is set) there is no one to ask. A criterion that is not met is a stop: make no
commit, and return the step's result as blocked, with the unmet criterion and its evidence as your question. A criterion citing `look:ID`
(section 2) is not a stop. If you are unsure whether a changed file
belongs to the task, record the question under "Open Questions" in the design with your recommendation, leave the file
out of the commit when the recommendation is "no", and list it in your result. Interactive runs may ask.

## The completion report

Your prompt names a folder for kept files ("Save any file worth keeping ... in <folder>"). Write `complete.md` there
(each acceptance criterion and the evidence; for one citing `look:ID`, "seen at the merge approval") ONLY when every
criterion is verified or left to the looks (section 2) and the work is committed. The
flow needs that file: a step that ends without it fails and the run waits for a person. Otherwise write nothing and
say which criterion is unmet.

## Result

- Task key, name and the design's path.
- Each acceptance criterion with how you verified it.
- The commit's short hash and subject.

Boundaries: never edit the project's rules (its skills folders, `.factory.toml`, the SDLC folder `.factory/`).
