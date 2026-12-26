---
name: implement-feature
description: Builds an approved design by its implementation checklist, testing as it goes and ticking each item in the design as it is done. Use when a design is approved and its task is to be built.
argument-hint: <task key>
metadata:
  department: engineering
  needs: shell file-edit
---

# Implement a feature

The design is the plan: follow it exactly. The task key is the first word of `$ARGUMENTS` (the `#` is optional); the rest of the prompt is context.

The project's guidance, if given below or in `<sdlc dir>/guidance/implement-feature.md`, adds the project's own rules
for building (its test layout, its conventions). Follow it as you follow the repo's CLAUDE.md files.

## 1. Find the design and the task

- No key: stop. Interactive runs ask for one; list the open tasks with `factory task board`.
- The task is the task file your step's context names (a flow run: code wrote it; by hand, `factory task show KEY --json` and `factory task design-path KEY`): its fields, parent, the ask and its comments, and where its design lives. Use that
  path, never build it yourself. A design split into parts (a backend file, a frontend file) sits beside the main file:
  read them all.
- No design: say the task has none yet and stop. It needs the design stage first.

## When this step runs again

If your prompt has the paragraph "This step runs again. What sent it back: ...", or the checklist is already fully
ticked, do not report done on paper. Read what failed or what the person asked for: the paragraph, the task's comments
(in the task file), the pull request's comments (`gh pr view --comments`) and the design's `## Open Questions`.
When the checks on the pull request failed, read what the paragraph quotes (the lines that name a failure first); when it
was cut, its note names the whole after `whole:` (the failed jobs' log is at its end). Run each failing test by name.
When the review's bar sent it back, the paragraph lists the findings at the bar: fix each, or, when you hold it stands, say so in `build.md` under `## Answers to the review`, one line per finding (its place, then why, with the file and line or the test that shows it). The next review reads your answers; the lens that raised a finding judges it.
Fix that, tick or add nothing the design does not list, and run the named tests again.

## 2. Read the design in full

Extract: the description, the technical design (architecture, data, interfaces, code examples), the files to create or
change, the **implementation checklist** (flat, ordered by dependency), the acceptance criteria, the testing approach
and the open questions. Then read the repo's CLAUDE.md files for every directory you will touch, and the files you
will change.

## 3. Check the approval

- **In a factory flow** the step's inputs include `design_decision` (listed in the prompt; `$FACTORY_IN_DESIGN_DECISION`
  for a script). It is the owner's decision at the design gate, from the run's own record, and the flow starts the build
  only when it is `approved`. Trust it: do not look for a checkbox, do not ask. If the input is missing, return the step's result as blocked
  and say so.
- **By hand** (no flow): look for the design's review file. If it has an approval box that is not ticked, say so and
  ask whether to go on or approve first.
- Unresolved open questions in a design still `drafting`: list them and ask, or see below.

Leave the task's status alone: a flow moves it, and the flow closes it once its change lands and its rollout is healthy. Never edit the
task's labels, milestone or state, and leave the design's status line as it is: in a flow the factory sets it to
`**Design:** approved` before you start.

## 4. Build by the checklist

One item of your task list per checklist item, in order, none skipped ahead. For each:

1. Read the design's code examples for the file you touch: they are the specification, not a suggestion.
2. Read the existing file before you change it.
3. Implement it as the design says, in the repo's existing patterns.
4. Tick the item in the design (`- [ ]` to `- [x]`) as soon as it is done, so a stopped run shows where it stood.

You must not: create files the design does not list, add interfaces it does not define, change stored data beyond what
it specifies, build anything differently from the design, or add improvements it does not ask for. If something is
missing from the design or seems wrong, stop and ask. Put any question or blocker under `## Open Questions` in the
design; write nothing else into the design except the ticks.

Before writing code, run `factory practices --applicable --changed --digest` once the first files are touched (and
`--design FILE --digest` for the whole design): the practices of the technologies you are changing, one rule per line.
Build to them; the reviewers will check the same rules by their ids.

## 5. Test as you go

- Write the tests the design's testing approach lists, in the repo's own test layout and naming (its CLAUDE.md says
  how). If the design has no test plan but the change needs tests, ask before adding test files.
- Run only the tests you name (the ones the design names for the item, and any you add or touch); the full suite is
  CI's, never yours, here or in a subagent. Run them after each logical group of items, not only at the end,
  and fix what they report. The named tests pass before you report the build complete.
- Run only what is safe in this worktree: if a command needs a shared resource that parallel worktrees would fight over,
  the repo's CLAUDE.md says so; follow it.

## Capability specs (when the repo has them)

Applies only when the project has a specs folder: `factory config` shows `[specs] dir` and that folder exists. When it
does not, do nothing about specs and do not mention them in your output.

- Edit the spec files under the specs folder in the same change as the code and the tests, as the design's
  `## Capability changes` says: add, change or remove the requirement in place.
- There is no archive step and no delta file: the spec file is the only copy.
- Run `factory spec check` with the named tests, and fix what it reports before you report the build complete.

## 6. Check the acceptance criteria

Go through each one and verify it by a test or by reading the code. Note any you cannot verify, and why.

A criterion citing `look:ID` is shown to the principal by the flow's look step, which runs after the review. Build the
page so it draws (the design's `## Looks` block names the pages, widths and schemes), and leave the criterion unticked; do not record it as
"blocked by the box".

## 7. When it is done

When every item is done and the named tests pass, leave the work in the worktree: the factory commits what the step
leaves, and the flow's review gate reviews it. Never commit, merge, rebase or reset yourself: a step during which HEAD
moved fails.

## 8. Checkpoints (interactive only)

After a logical group of items (all the data items, all the interface items), say what was done, any deviation from the
design (there should be none), any question that arose and what comes next, and ask whether to continue. In an
unattended run do not stop: put the same lines in your answer and go on.

## When nobody can answer

In an unattended run (`FACTORY_RUN` is set) there is no one to ask. At each place above where you would ask or wait:

- Something missing from the design, or a design that seems wrong: record the question under "Open Questions" in the
  design with your recommended answer, then continue with that answer if it does not leave the design (a missing detail
  filled in the repo's own pattern). If no such answer exists, build every item that does not depend on it, mark the
  rest unticked, and say so in your result.
- Open questions in a `drafting` design: the flow's approval already covers them; build with the recommended answers.
- A test plan missing: add the tests the change needs and say so in your answer.
- A checkpoint: write it, do not wait.
- A named test that still fails after your honest fixes: stop, report the failing command and its output. Do
  not tick the items it covers, and write no `build.md`, unless every failure is the box's (next section).

Interactive runs may ask at each of these.

## The build report

Your prompt names a folder for kept files ("Save any file worth keeping ... in <folder>"). Write `build.md` there, a
short report of what was built, which tests you ran by name and what they printed, ONLY when the design's checklist is
done AND the named tests pass, or every failure of them is the box's doing (below). The flow needs that file: a step that ends without it fails and
the run waits for a person. When you cannot proceed (no design, a blocker, a failing test), write nothing and say why in
your answer.

**Failures that are the box's, not the change's.** Your box refuses things a project's own tests may need (a port, a folder
outside the worktree, a cache). The flow's own test step runs after yours, outside the box, and is the authority: it sends the
run back here if the change is wrong. A failure is the box's when its output says the OS refused it (`Operation not permitted`,
a denied exec), or sqlite's `unable to open database file` when the database the test opens lies outside the folders the box
may write (the worktree, `$TMPDIR`, the run's outputs); inside them that text is a folder never made, yours to fix. The run's digest names
such commands once as a note, and the project lists the ones its gate needs under
`[agent.sandbox] must_run`. Put each in `build.md` as "blocked by the box": the command and the one line it printed. Do not
re-run a suite to prove it, and do not run on the base what the box refused. Any other failure is yours: fix it. A test that
fails for another reason in the box, and that you cannot tell is the box's, you run again on the base commit in the same box
(a clean copy: `git worktree add --detach .factory-run/base origin/<default branch>`, removed again with
`git worktree remove --force .factory-run/base`); it failing the same way there is shown, and goes in `build.md` with the base
commit.

## Result

Say: task key and name, the design's path, files created and changed, checklist items done out of total, the status of
each acceptance criterion, the named tests' result, and what comes next (docs, then completion).

Boundaries: never edit the project's rules (its skills folders, `.factory.toml`, the SDLC folder `.factory/`) beyond
the rules files the approved design's Files table lists; the guard holds every other. A build that needs one more adds
it to the design's Files table (a row, Action Modify), says in its Open Questions what the file must grant and why, does the rest of
the work, and returns done without touching that file: the step after it takes the run back to the person, who
approves the wider scope, and this same session goes on to write it and what depends on it.
