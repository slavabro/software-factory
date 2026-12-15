---
name: implement-feature
description: Builds an approved design by its implementation checklist, testing as it goes and ticking each item in the design as it is done. Use when a design is approved and its task is to be built.
argument-hint: <task key>
metadata:
  department: engineering
  needs: shell file-edit
---

# Implement a feature

The design is the plan: follow it exactly. The task key is `$ARGUMENTS` (the `#` is optional).

The project's guidance, if given below or in `<sdlc dir>/guidance/implement-feature.md`, adds the project's own rules
for building (its test layout, its conventions). Follow it as you follow the repo's CLAUDE.md files.

## 1. Find the design and the task

- No key: stop. Interactive runs ask for one; list the open tasks with `factory task board`.
- `factory task show KEY --json` gives the task (fields, parent, the ask). `factory task design-path KEY` prints where
  its design lives: use what it prints, never build the path yourself. A design split into parts (a backend file, a
  frontend file) sits beside the main file: read them all.
- No design: say the task has none yet and stop. It needs the design stage first.

## 2. Read the design in full

Extract: the description, the technical design (architecture, data, interfaces, code examples), the files to create or
change, the **implementation checklist** (flat, ordered by dependency), the acceptance criteria, the testing approach
and the open questions. Then read the repo's CLAUDE.md files for every directory you will touch, and the files you
will change.

## 3. Check the approval

- **In a factory flow** the step's inputs include `design_decision` (listed in the prompt; `$FACTORY_IN_DESIGN_DECISION`
  for a script). It is the owner's decision at the design gate, from the run's own record, and the flow starts the build
  only when it is `approved`. Trust it: do not look for a checkbox, do not ask. If the input is missing, report an error.
- **By hand** (no flow): look for the design's review file. If it has an approval box that is not ticked, say so and
  ask whether to go on or approve first.
- Unresolved open questions in a design still `drafting`: list them and ask, or see below.

Leave the task's status alone: a flow moves it, and the pull request that finishes it closes it. Never edit the
task's labels, milestone or state, and add no status line to the design.

## 4. Build by the checklist

One item of your task list per checklist item, in order, none skipped ahead. For each:

1. Read the design's code examples for the file you touch: they are the specification, not a suggestion.
2. Read the existing file before you change it.
3. Implement it as the design says, in the repo's existing patterns.
4. Tick the item in the design (`- [ ]` to `- [x]`) as soon as it is done, so a stopped run shows where it stood.

You must not: create files the design does not list, add interfaces it does not define, change stored data beyond what
it specifies, build anything differently from the design, or add improvements it does not ask for. If something is
missing from the design or seems wrong, stop and ask. Add what you learn to the design's notes and any blocker to its
open questions.

## 5. Test as you go

- Write the tests the design's testing approach lists, in the repo's own test layout and naming (its CLAUDE.md says
  how). If the design has no test plan but the change needs tests, ask before adding test files.
- Run the repo's gate: the commands in `[verify]` of `factory config`. Run them after each logical group of items, not
  only at the end, and fix what they report. They all pass before you report the build complete. Do not run a wider
  set than `[verify]` lists, and do not skip a command it lists.
- Run only what is safe in this worktree: if a command needs a shared resource that parallel worktrees would fight over,
  the repo's CLAUDE.md says so; follow it.

## Capability specs (when the repo has them)

Applies only when the project has a specs folder: `factory config` shows `[specs] dir` and that folder exists. When it
does not, do nothing about specs and do not mention them in your output.

- Edit the spec files under the specs folder in the same change as the code and the tests, as the design's
  `## Capability changes` says: add, change or remove the requirement in place.
- There is no archive step and no delta file: the spec file is the only copy.
- Run `factory spec check` with the repo's gate, and fix what it reports before you report the build complete.

## 6. Check the acceptance criteria

Go through each one and verify it by a test or by reading the code. Note any you cannot verify, and why.

## 7. Quality pass

When every item is done and `[verify]` passes, and a person is present: commit the work on the branch and run
`/review-code` (interactive mode, the fresh-context lenses that apply to this diff). Present its blocking findings and ask
whether to fix now, fix later or go on. In an unattended run skip this: the flow's review gate does it after the
commit.

## 8. Checkpoints (interactive only)

After a logical group of items (all the data items, all the interface items), say what was done, any deviation from the
design (there should be none), any question that arose and what comes next, and ask whether to continue. In an
unattended run do not stop: write the same lines to the design's notes and go on.

## When nobody can answer

In an unattended run (`FACTORY_RUN` is set) there is no one to ask. At each place above where you would ask or wait:

- Something missing from the design, or a design that seems wrong: record the question under "Open Questions" in the
  design with your recommended answer, then continue with that answer if it does not leave the design (a missing detail
  filled in the repo's own pattern). If no such answer exists, build every item that does not depend on it, mark the
  rest unticked, and say so in your result.
- Open questions in a `drafting` design: the flow's approval already covers them; build with the recommended answers.
- A test plan missing: add the tests the change needs and note it in the design.
- A checkpoint: write it, do not wait.
- A `[verify]` command that still fails after your honest fixes: stop, report the failing command and its output. Do
  not tick the items it covers.

Interactive runs may ask at each of these.

## Result

Say: task key and name, the design's path, files created and changed, checklist items done out of total, the status of
each acceptance criterion, the `[verify]` result, and what comes next (docs, then completion).

Boundaries: never edit the project's rules (its skills folders, `.factory.toml`, the SDLC folder `.factory/`); a build
that seems to need one stops and asks, or records it as an open question.
