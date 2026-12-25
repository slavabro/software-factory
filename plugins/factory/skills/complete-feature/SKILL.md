---
name: complete-feature
description: Checks every acceptance criterion of a built task against the code and tests, ticks each in the design, and stops there. Use when a task is built and documented and ready for review.
argument-hint: <task key>
metadata:
  department: engineering
  needs: shell file-edit
---

# Complete a feature

Check that the task is done. The task key is the first word of `$ARGUMENTS` (the `#` is optional); the rest of the prompt is context.

You stop once it is checked. The factory commits what the step leaves, and the flow's next steps run the review gate,
open the pull request and land it: do not commit, push, open a pull request, review or merge here.

The project's guidance, if given below or in `<sdlc dir>/guidance/complete-feature.md`, adds its own rules for what
counts as done.

## 1. Find the task and the design

No key: stop; an interactive run asks. The task is the task file your step's context names (a flow run: code wrote it; by hand, `factory task show KEY --json` and `factory task design-path KEY`): its fields, the ask and its design file (never
build the path). If neither the task nor the design exists, say so and stop.

## 2. Check it is done

Read the design's acceptance criteria (the task body when it has no design). Check each one against the code and the
tests on this branch, and tick it in the design. Read the proof that exists (the Build step's `build.md`, the gate's result in the
run); do not run the project's suites yourself: the gate step ran them outside the box, and a suite that needs more than your
box allows cannot finish here. Run one named test only when a criterion names it and no result shows it. If one is not met, say which and stop: the step reports blocked and the run waits for a person.
A criterion you cannot verify is not met: say why (one exception, for looks, is below).

A criterion citing `look:ID` is not yours to judge: the flow's look step runs after the review, on the head the
principal approves, and how the page looks is evidence they judge at the merge approval. Leave it unticked, name it in
your report as "seen at the merge approval", and still write `complete.md`. Never start a browser. Check
whatever else the criterion says as usual: a part that can be checked and does not hold makes the criterion unmet.

Nothing here marks the task done: the merge of the pull request does.

## 3. What the change holds

Run `git status`. The factory commits every change the step leaves in the worktree, named after the run's subject and
the step: leave in it only what belongs to the task (the implementation, the tests, the config, the updated docs and
design files). A file that looks like a secret or a local setting does not belong: delete it when this run made it,
else stop and say which file and why. Never commit, merge, rebase or reset yourself: a step during which HEAD moved
fails.

## When nobody can answer

In an unattended run (`FACTORY_RUN` is set) there is no one to ask. A criterion that is not met is a stop: return the
step's result as blocked, with the unmet criterion and its evidence as your question. A criterion citing `look:ID`
(section 2) is not a stop. If you are unsure whether a changed file
belongs to the task, record the question under "Open Questions" in the design with your recommendation, remove the
file from the worktree when the recommendation is "no" and this run made it, and list it in your result. Interactive runs may ask.

## The completion report

Your prompt names a folder for kept files ("Save any file worth keeping ... in <folder>"). Write `complete.md` there
(each acceptance criterion and the evidence; for one citing `look:ID`, "seen at the merge approval") ONLY when every
criterion is verified or left to the looks (section 2). The
flow needs that file: a step that ends without it fails and the run waits for a person. Otherwise write nothing and
say which criterion is unmet.

## Result

- Task key, name and the design's path.
- Each acceptance criterion with how you verified it.

Boundaries: never edit the project's rules (its skills folders, `.factory.toml`, the SDLC folder `.factory/`).
