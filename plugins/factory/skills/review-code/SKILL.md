---
name: review-code
description: Reviews a branch's diff through the fresh-context lenses that apply to it, launching the factory's planned lens prompts as parallel subagents; the factory consolidates their answers, and in gate mode the review reports as data and changes nothing. Use before opening a pull request, when asked to review code, or as the flow's review gate (--gate).
argument-hint: "[--gate] [file path or scope]"
metadata:
  department: quality
  needs: fresh-context-review shell file-edit
---

# Review code

Review a change the way the project's reviewers would at the pull request. Each reviewer is a **lens**: a skill run
as a fresh-context subagent that sees the diff, the CLAUDE.md files and its own skill, never this conversation or the
author's reasoning. Everything that can be decided is the factory's code: which lenses run, what each is told, which
run again on a re-review and which are carried forward, how many run at once, and the report built from their answers.
This skill only launches the lenses and waits for them. Arguments: `$ARGUMENTS`.

## 1. Mode and scope

- **Gate mode** is ON when the environment variable `FACTORY_RUN` is set (an unattended run) or when the first word of
  the arguments is `--gate`: it never asks, and it changes nothing. Otherwise the mode is **interactive**: it may ask
  and presents the findings (section 4).
- The review covers the branch against the default branch. In interactive mode a narrower scope (a path, a
  description) is told to each lens as one sentence after its prompt: "Look only at <the scope>."
- Gate mode: if `git status --porcelain` is not empty, stop with: "Commit or discard your changes first: the gate
  reviews what will be pushed." Do not stash.
- **The bar** (which severities must change before the merge) is not this skill's: in a flow the step after it holds
  the report to it (`factory:review-bar`, its input `fix`). Every finding is reported at its severity.

## 2. The plan

In a flow the step's `before` action has already run `factory lenses --plan "$FACTORY_OUT"`: the plan,
`lens-plan.json`, is in the folder your prompt names for kept files. Outside a flow run `factory lenses --plan` and
use the folder it prints. The plan holds:

- `lenses`: every lens the branch calls for, each with `rerun` and why. A lens with `rerun` false is carried forward
  from the last review as the factory decided; do not launch it.
- `batches`: the lenses to launch, in groups. How many run at once is the project's `[review] lenses_at_once`. A lens
  that already answered the same prompt at this head, in an earlier attempt, keeps its answer and is in no batch.
- for each lens that runs, `prompt`: the file that holds its whole prompt, and `answer`: the file it writes.

The plan is full when no earlier review ended ok, when the person's words asked for a "full review", or when what
moved cannot be told; otherwise it is incremental, and a re-run lens's prompt already holds its earlier findings and
where the author answered them. Never re-decide any of it.

When the step runs again, your prompt has the paragraph "This step runs again". The person's reasons in it are a
lesson for the bar: record each as the `principles` practice's habit says (`factory practices show principles`, "The
habit"), so a reason given twice is filed or raised as a `The bar:` task.

## 3. Launch the lenses

For each batch, in order: launch every lens of the batch in one message with the subagent tool, each a general-purpose
subagent whose prompt is the whole text of its `prompt` file, as is. **Never a fork** (a fork inherits this
conversation), and pass no model: a lens runs on this session's model. Run them in the foreground and wait until every
lens of the batch has finished before the next batch. Never end your turn while a lens runs. Do not read the diff, judge
a finding, or touch an answer file: the lens writes its own.

Then run `factory lenses --check-lens <the plan's folder>`. It names each lens the plan runs that has no valid answer,
launched or not. Launch each lens it names again, the same way, and check again. In a flow the step's check runs it
too, and sends you back while any lens is missing.

## 4. The report

`factory lenses --report <the plan's folder>` builds `review.json` from the answers: each lens's findings merged by
place and problem at the highest severity any lens gave, the carried lenses as the earlier report has them, and a
major finding for a requirement in the specs folder whose cited test the change edits while the requirement stays as
it was. In a flow the step's `after` action runs it. Nobody drops, merges away or downgrades a finding they disagree
with: the author answers it, and the lens that raised it judges the answer at the next review.

- **Interactive mode:** run it, then present the findings by severity, each as `[lens] place: finding. Fix: ...`, and
  the lenses that ran, were carried and were skipped, with their reasons. Ask whether to fix now, fix later or go on
  as is. Apply the requested fixes, then run the tests that cover each fix, by name. The full suite is CI's, never
  yours, here or in a subagent.
- **Gate mode: report, and change nothing.** The gate is a judgment of the head it read: no edit, no commit, no test
  run, and never `factory task new`: what is at the bar goes back to the build through the flow, and what is below it
  is filed by the flow.

The `## Review gate` block the pull request carries is rendered from the report by the factory (`factory lenses
--render review.json`; in a flow, the bar step), never written by hand. Outside a flow, print it with that command and
put it in the pull request's body.

## When nobody can answer

In an unattended run (`FACTORY_RUN` is set) and always in gate mode, never ask. Whether a finding at the bar may stand
is the person's, at the merge question.

## Result

Gate mode: the path of `review.json` and one line per lens with its verdict, as `factory lenses --report` prints
them. Interactive: the presented findings, and how to put the block in the pull request body.

Boundaries: never edit the project's rules (its skills folders, `.factory.toml`, the SDLC folder `.factory/`). Lenses
never edit anything but their answer, and neither does gate mode; only interactive mode, on request, fixes code.
