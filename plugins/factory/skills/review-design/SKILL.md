---
name: review-design
description: Reviews a design file through every applicable reviewer lens, one fresh-context subagent at a time, applies each lens's findings to the design, then makes it coherent and syncs REVIEW.md and the mockup. Use after design-task when a design needs review, or when a flow's design review step runs.
argument-hint: <task key or design file path>
metadata:
  department: design
  needs: fresh-context-review shell file-edit
---

# Review a design

Run every applicable reviewer on a design file, one after another. Each reviewer is a **lens**: a fresh-context
subagent that reads the design and **reports findings; it never edits**. You orchestrate: you apply each lens's
findings to the design yourself, then make the whole coherent. The task key is the first word of `$ARGUMENTS`; the rest of the prompt is context.

**Review only.** Write no implementation code and create no source file. You write the design file, `REVIEW.md` and
`mockup.html` in the design folder, nothing else.

Follow the repo's rules (root `CLAUDE.md` and those of the folders the design touches) and the project's guidance for
this stage if it is given below or in `<sdlc dir>/guidance/review-design.md`.

## Boundaries

Never edit the project's rules: not its skills folders, `.factory.toml` or the SDLC folder (`.factory/`). Edit only
the design files named above.

## 1. Find the design

- A path (contains `/` or ends `.md`): use it.
- A task key (`212` or `#212`): `factory task design-path KEY` prints the file. Print it, never build the path
  yourself. `REVIEW.md` and `mockup.html` live in the same folder.

If there is no such file, say so and stop. A parent overview (a sub-task table and no checklist of its own) gets the
architect lens only; say which sub-task designs remain to be reviewed.

## 2. Choose the lenses

Run `factory lenses --design FILE --json`. It lists the lenses that apply to this design, in order, and why each
applies or is skipped. That order is the order you run them in. Do not choose by your own judgement.

- If the output says the answer is incomplete (it could not tell which apply, for example because the design names no
  paths), run **every lens of the design mode** the command lists, as it says.
- Before the first lens, say which will run and which are skipped, with the reasons the command printed.

## 3. Run each lens, in order

One lens at a time: wait for it to finish before the next, because each builds on the design as the earlier ones left
it.

1. Launch one subagent (a fresh general-purpose one; never a fork, which would inherit this conversation, and the
   lens must judge the file, not your reasoning). Its skill is the lens's: a factory lens is `factory:<name>` (for
   example `factory:lens-architect`); a project lens is the repo skill the command names. The prompt gives the
   mode and the input, and nothing else about why the design is as it is:

   > Run the skill `<lens skill>` in mode `design` on the design file `<path>`. You are a fresh reviewer: do not edit
   > any file. Read the repo's CLAUDE.md files for the folders the design touches<, and first the lens's guidance file
   > `<guidance path>`>. Earlier lenses (`<names>`) already
   > changed the file: judge what is there now. Return your findings in the skill's output format.

   A lens entry with a `practice` is a practice lens: say "for the practice `<practice>`" after the skill's name.

   `factory lenses --design FILE --json` gives each lens a `guidance` path ('' when none). When it is not empty, put
   the bracketed part in the prompt: a project's own lens skill does not read guidance itself. The stage's own
   guidance (`review-design.md`) is yours to apply, not the lens's.

2. Read the findings. Apply each to the design yourself, in the lens's own domain. Keep the title and `**Design:**`
   line untouched; keep every row of the Files table and every checklist item unless a finding says to remove it, and
   then say why. If you disagree with a finding, do not apply it: record the disagreement and the reason in your
   summary. Do not undo a decision an earlier lens settled unless a finding of this lens shows it breaks a rule of
   this lens's domain; say when you do.
3. A question only the task's owner can answer goes in the design under `## Open Questions` as `- [ ]`.
4. Announce: "Lens N, name: k findings applied, j not applied", then one line each for the changes.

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

## 4. Coherence pass (you, in this context)

Re-read the whole design and make it consistent end to end:

- Every file in the code examples, the checklist and the testing table is in the Files table, and the reverse.
- The checklist is flat, starts each item with a verb, follows dependency order, and ends with running the project's
  gate (`factory verify --list` shows what it runs; name no tool of your own).
- Names, signatures and keys agree across sections.
- No two lenses left conflicting instructions; each acceptance criterion is verifiable.
- It meets the factory's engineering rules (`factory rules engineering`): the generic base and its contract tests
  before the first implementation, each layer to its duty, every change of state a workflow run.

## 5. Sync REVIEW.md and the mockup

- Regenerate `REVIEW.md` in the design folder, following the template of the `design-task` skill
  ([references/review-template.md](../design-task/references/review-template.md)), so it reflects what the lenses
  changed.
- If a lens that judges what a person sees ran (the designer lens, or a project lens for UI) or the design has UI,
  regenerate `mockup.html` following [references/mockup-spec.md](../design-task/references/mockup-spec.md).
  Otherwise leave it.

## 6. Finish

Change the design line to `**Design:** reviewed`. Report:

1. The folder reviewed.
2. Lenses run and skipped, with the reasons.
3. The three to five main improvements.
4. Findings not applied, with reasons, and the open questions for the task's owner.
5. Files synced: design, `REVIEW.md`, mockup (regenerated or skipped).
