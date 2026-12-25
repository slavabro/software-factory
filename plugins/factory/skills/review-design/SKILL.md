---
name: review-design
description: Reviews a design file through the lenses the factory plans for it, run as parallel subagents, applies the report's findings to the design, then makes it coherent and syncs REVIEW.md and the mockup. Use after design-task when a design needs review, or when a flow's design review step runs.
argument-hint: <task key or design file path>
metadata:
  department: design
  needs: fresh-context-review shell file-edit
---

# Review a design

Run the design's reviewers and apply what they find. Each reviewer is a **lens**: a skill run as a fresh-context
subagent that reads the design and **answers with findings; it never edits**. Everything that can be decided is the
factory's code, as in the review gate: which lenses run, what each is told, which run again on a re-review and which
are carried forward, how many run at once, and the report built from their answers. You launch the lenses, apply the
report's findings to the design, and make the whole coherent. The task key is the first word of `$ARGUMENTS`; the rest
of the prompt is context.

**Review only.** Write no implementation code and create no source file. You write the design file, `REVIEW.md` and
`mockup.html` in the design folder and, in a flow, the marks in `review.json` and `flags.json` in the folder your
prompt names for kept files, with `tasks.json` there for a `The bar:` task, nothing else.

Follow the repo's rules (root `CLAUDE.md` and those of the folders the design touches) and the project's guidance for
this stage if it is given below or in `<sdlc dir>/guidance/review-design.md`.

## Boundaries

Never edit the project's rules: not its skills folders, `.factory.toml` or the SDLC folder (`.factory/`). Edit only
the design files named above.

## 1. Find the design

- A path (contains `/` or ends `.md`): use it.
- A task key (`212` or `#212`): the design file is in the task file your step's context names (a flow run: code wrote it; by hand, `factory task show KEY --json` and `factory task design-path KEY`). Never build the path yourself. `REVIEW.md`
  and `mockup.html` live in the same folder.

If there is no such file, say so and stop. A parent overview (a sub-task table and no checklist of its own) gets the
architect lens only; say which sub-task designs remain to be reviewed.

## 2. The plan

In a flow the step's `before` action has already run `factory lenses --plan "$FACTORY_OUT" --design <the design>`:
the plan, `lens-plan.json`, is in the folder your prompt names for kept files. Outside a flow run
`factory lenses --plan --design FILE` and use the folder it prints. The plan holds the lenses the design's Files
table calls for, each with `rerun` and why, the `batches` to launch (how many at once is the project's `[review]
lenses_at_once`), and for each lens that runs its whole `prompt` file and the `answer` file it writes. A re-review is planned by the same code
as the gate's: full when no earlier review ended ok, when the person's words ask for a "full review", or when what
moved cannot be told; otherwise incremental, and a re-run lens's prompt already holds its earlier findings and what
moved. Never re-decide any of it, and do not choose lenses yourself.

When the step runs again, your prompt has the paragraph "This step runs again". The person's reasons in it are a
lesson for the bar: record each as the `principles` practice's habit says (`factory practices show principles`, "The
habit"), so a reason given twice is filed or raised as a `The bar:` task.

## 3. Launch the lenses

Launch them exactly as the review gate does: [review-code's "Launch the lenses"](../review-code/SKILL.md), batch by
batch, each lens's prompt file as is, never a fork, no model passed, and `factory lenses --check-lens <the plan's
folder>` until every lens has answered. Do not read the design for a lens or touch an answer file.

## 4. Apply the report

Run `factory lenses --report <the plan's folder>`. It writes `review.json`: every lens's findings merged by place and
problem, the carried lenses' findings as the earlier report has them, each finding with its `id`. Then:

1. Apply each finding to the design, in the report's order, in the lens's own domain. The lens read what it cites, so
   act on its place and evidence: **do not research it again**, and open a file only when the finding contradicts
   what the design says of it. Keep the title and `**Design:**` line untouched; keep every row of the Files table and
   every checklist item unless a finding says to remove it, and then say why. Where two findings touch the same part,
   reconcile them as you apply them.
2. Mark each finding in `review.json`, by its `id`: `applied` true, or false with `why` (you disagree, or only the
   task's owner can decide). Change nothing else in the file: the step's check builds the report again from the
   answers, keeping only these marks by id, and sends you back when yours differs.
3. A question only the task's owner can answer goes in the design under `## Open Questions` as `- [ ]`.
4. Keep `flags.json` beside it: the red flags of the `factory:triage-tasks` table the design has as it now reads,
   each with why, `{"flags": [{"flag": "interface", "why": "<how the design has it>"}]}` (`[]` when none). The step
   after you decides from the report and the flags, by a rule, whether the person sees the design: you only report.

The step's check (`factory task step review-kept`) refuses a finding left unmarked or flags out of shape and sends
you back.

## When nobody can answer

When the environment variable `FACTORY_RUN` is set the run is unattended: no one answers questions or approves. At
every point where this skill would ask someone, add the question under `## Open Questions` in the design as
`- [ ] question. Recommended: answer, because reason.` and go on with the recommended answer applied. This includes a
parent overview whose sub-task designs are left to review, and a finding that needs a decision. Interactive runs
(`FACTORY_RUN` unset) may ask.

## Capability specs (when the repo has them)

Applies only when the project has a specs folder: `factory config` shows `[specs] dir` and that folder exists. When it
does not, do nothing about specs and do not mention them in your output.

- Every `ADDED` and `MODIFIED` requirement in `## Capability changes` has a proving test in the design's Testing
  Approach, and the sentence is one SHALL/MUST promise.
- A `REMOVED` requirement says why, and no test it alone proved is left behind.
- No spec sentence restates a rule that a `CLAUDE.md` file owns: the spec states behaviour, the rule stays in its
  owner. The architect lens checks the same in design mode.
- The `REVIEW.md` "Promises that change" section matches the design's section.

## 5. Coherence pass (you, in this context)

Re-read the whole design and make it consistent end to end:

- Every file in the code examples, the checklist and the testing table is in the Files table, and the reverse.
- The checklist is flat, starts each item with a verb, follows dependency order, and ends with running the tests named
  in Testing Approach. No item and no constraint asks the build for a full run: that is the flow's own test step.
- Names, signatures and keys agree across sections.
- No two lenses left conflicting instructions; each acceptance criterion is verifiable.
- The `## Principles` section answers every rule of the `principles` practice, and the answers still hold for the
  design as the lenses left it.
- What the plan needs that only a rules file grants (a tool an agent tier runs, a setting, a permission) has that
  file in `## Scope`: the build may write no rules file the approval did not see.
- It meets the factory's engineering rules (`factory rules engineering`): the generic base and its contract tests
  before the first implementation, each layer to its duty, every change of state a workflow run.
- The design's own check still holds, the one the design step answered: `factory task step scope` (it is there,
  only an acceptance criterion cites a `look:ID` and each cited look is declared, its Scope holds; `factory look
  --check DESIGN` gives the looks part alone). It runs after this step too, and a failure comes back to you.

## 6. Sync REVIEW.md and the mockup

- Regenerate `REVIEW.md` in the design folder, following the template of the `design-task` skill
  ([references/review-template.md](../design-task/references/review-template.md)), so it reflects what the lenses
  changed. Its file lists are drawn from the Files table after this step: write none.
- If a lens that judges what a person sees ran (the designer lens, or a project lens for UI) or the design has UI,
  regenerate `mockup.html` following [references/mockup-spec.md](../design-task/references/mockup-spec.md).
  Otherwise leave it.

## 7. Finish

Leave the status line as it is: the approval writes it. Run `factory task design-check DESIGN` and fix what it
reports. Report:

1. Full or incremental, and why; the lenses run and carried forward.
2. The folder reviewed.
3. Lenses run and skipped, with the reasons.
4. The three to five main improvements.
5. Findings not applied, with reasons, and the open questions for the task's owner.
6. Files synced: design, `REVIEW.md`, mockup (regenerated or skipped).
