---
name: review-design
description: Reviews a design file through every applicable reviewer lens, fresh-context subagents run at once, applies each lens's findings to the design, then makes it coherent and syncs REVIEW.md and the mockup. Use after design-task when a design needs review, or when a flow's design review step runs.
argument-hint: <task key or design file path>
metadata:
  department: design
  needs: fresh-context-review shell file-edit
---

# Review a design

Run every applicable reviewer on a design file, all at once. Each reviewer is a **lens**: a fresh-context
subagent that reads the design and **reports findings; it never edits**. You orchestrate: you apply each lens's
findings to the design yourself, then make the whole coherent. The task key is the first word of `$ARGUMENTS`; the rest of the prompt is context.

**Review only.** Write no implementation code and create no source file. You write the design file, `REVIEW.md` and
`mockup.html` in the design folder and, in a flow, `review-findings.md` in the folder your prompt names for kept
files, with `tasks.json` there for a `The bar:` task, nothing else.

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

## 2. Choose the lenses

Run `factory lenses --design FILE --json`. It lists the lenses that apply to this design, in order, and why each
applies or is skipped. That order is the order you apply their findings in. Do not choose by your own judgement.

- If the output says the answer is incomplete (it could not tell which apply, for example because the design names no
  paths), run **every lens of the design mode** the command lists, as it says.
- Before the first lens, say which will run and which are skipped, with the reasons the command printed.

## 2b. When this step runs again: review what changed

Your prompt has the paragraph "This step runs again" and names the folder that holds `feedback.md` (that paragraph),
`previous.md` and `changes.md`: read all three first. When `changes.md` names fewer paths than its count line says,
list them all with the `git diff --stat` command it gives.
Review in full (sections 3 to 5 as written) when any of these holds, and say which:

- `previous.md` lists no `review-findings.md` among its kept files, or says the last attempt did not end ok: there is
  nothing whole to carry forward;
- the person's words in `feedback.md` contain "full review" (in any case) or, when they gave no words, what they wrote
  where the paragraph points (the task's and the pull request's comments) does: they asked for a full pass;
- `changes.md` says the change could not be told;
- `changes.md` shows the design file with more changed lines (added plus removed) than half of its lines now.

Otherwise review incrementally, as a reviewer of a new push does (below).

In a full review and an incremental one alike, the person's reasons are a lesson for the bar: record each as the
`principles` practice's habit says (`factory practices show principles`, "The habit"). A reason one of its rules covers
runs the `principles` lens again; one none covers is filed, or raised when given twice, as a `The bar:` task.

The incremental review:

1. Read the earlier `review-findings.md` (in the folder `previous.md` names) and the design's patch: the `git diff`
   command `changes.md` gives, for the design folder. That command compares with the work as it is now, so once you
   apply findings it includes your own edits so far.
2. Choose the lenses with `factory lenses --design FILE --json`, as in section 2. Run a lens again when it was not in
   the earlier findings, when it had a finding that was not applied, or when the patch or the person's words touch
   what it judges (its skill's description says what that is); when unsure, run it. Run it again too when the ground
   it judged against moved: `changes.md` lists a path outside the design folder that the design names, a `CLAUDE.md`,
   or a file of the project's rules or SDLC folder (a catch-up merge can bring these in). When the person gave no
   words, read what they asked where the paragraph points (the task's and the pull request's comments) and judge from
   that. Carry every other lens forward: its earlier findings stand as they are.
3. Before the first lens, say which lenses run and which are carried forward, each with why.
4. Run each chosen lens as in section 3, adding to its prompt:

   > This is a re-review. Since the last review the design changed as `<the git diff command>` shows, and the person
   > said: <their words, or "nothing">. Your earlier findings: <the lens's findings from review-findings.md>. For each
   > earlier finding say whether the design still resolves it. Then review what changed and what the person asked;
   > report a finding on an untouched part only when the change breaks it.

5. Do the coherence pass (section 4) in full. Sync `REVIEW.md` and the mockup (section 5) only when the design changed
   in this round, by the design step or by findings you applied.

When `changes.md` says nothing in the work changed and `feedback.md` holds neither the person's words nor a pointer to
their comments (the run simply came round to this step), no lens runs: every lens is carried forward, and a finding
that was not applied is carried forward as it is, not run again. Do the coherence pass and say so.

## Keep the findings

In a flow (your prompt names a folder for files worth keeping), save `review-findings.md` there on every run, full or
incremental, so the next round can carry it forward. Attempt N is the number your prompt's folder name ends with.
Write it last, after `REVIEW.md` is synced, so a review cut off midway leaves none and the next one is full. A lens
carried forward keeps its findings copied under its heading, so the latest file always holds every lens.

    # Review findings

    Attempt <N>: <full | incremental>, because <the reason>. Design at <short head>.

    ## <lens>: ran at attempt <N> | carried forward from attempt <M, where it last ran>

    - [<severity>] <place>: <finding>. Applied | Not applied: <why>.

    (or: No findings.)

Beside it keep the same findings as data, `review.json`, in the review gate's report shape, each finding saying
whether you applied it to the design; and `flags.json`, the red flags of the `factory:triage-tasks` table the
design has as it now reads, each with why (`[]` when none). The step after you decides from these two, by a rule,
whether the person sees the design: you only report.

    {"lenses": [{"name": "<lens>", "reported": true}],
     "findings": [{"lenses": ["<lens>"], "severity": "blocking|major|minor", "place": "<section>",
                   "finding": "<what>", "applied": true, "why": "<why not, when not applied>"}]}

    {"flags": [{"flag": "interface", "why": "<how the design has it>"}]}

The step's check (`factory task step review-kept`) refuses either out of shape and sends you back.

Outside a flow there is no next round: write no findings file.

## 3. Run the lenses, all at once

Launch every chosen lens in one message and wait for all of them: each judges the design as it stands, and none
needs another's findings applied first. Where two lenses' findings touch the same part, you reconcile them as you
apply them and in the coherence pass.

1. Launch one subagent per lens (a fresh general-purpose one; never a fork, which would inherit this conversation, and
   the lens must judge the file, not your reasoning). Its skill is the lens's: a factory lens is `factory:<name>` (for
   example `factory:lens-architect`); a project lens is the repo skill the command names. The prompt gives the
   mode and the input, and nothing else about why the design is as it is:

   > Run the skill `<lens skill>` in mode `design` on the design file `<path>`. You are a fresh reviewer: do not edit
   > any file. Read the repo's CLAUDE.md files for the folders the design touches<, and first the lens's guidance file
   > `<guidance path>`>. Return your findings in the skill's output format; give each its place (section and the
   > words it is about) so it can be applied without looking again.

   A lens entry with a `practice` is a practice lens: say "for the practice `<practice>`" after the skill's name.

   `factory lenses --design FILE --json` gives each lens a `guidance` path ('' when none). When it is not empty, put
   the bracketed part in the prompt: a project's own lens skill does not read guidance itself. The stage's own
   guidance (`review-design.md`) is yours to apply, not the lens's.

2. Read the findings, lens by lens in the listed order. Apply each to the design yourself, in the lens's own domain:
   the lens read the code it cites, so act on its place and evidence instead of researching it again; open a file
   only when the finding contradicts what the design says of it. Keep the title and `**Design:**`
   line untouched; keep every row of the Files table and every checklist item unless a finding says to remove it, and
   then say why. If you disagree with a finding, do not apply it: record the disagreement and the reason in your
   summary. Do not undo a decision an earlier lens's finding settled unless a finding of this lens shows it breaks a
   rule of this lens's domain; say when you do.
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

## 5. Sync REVIEW.md and the mockup

- Regenerate `REVIEW.md` in the design folder, following the template of the `design-task` skill
  ([references/review-template.md](../design-task/references/review-template.md)), so it reflects what the lenses
  changed. Its file lists are drawn from the Files table after this step: write none.
- If a lens that judges what a person sees ran (the designer lens, or a project lens for UI) or the design has UI,
  regenerate `mockup.html` following [references/mockup-spec.md](../design-task/references/mockup-spec.md).
  Otherwise leave it.

## 6. Finish

Leave the status line as it is: the approval writes it. Run `factory task design-check DESIGN` and fix what it
reports. Report:

1. Full or incremental, and why; the lenses run and carried forward.
2. The folder reviewed.
3. Lenses run and skipped, with the reasons.
4. The three to five main improvements.
5. Findings not applied, with reasons, and the open questions for the task's owner.
6. Files synced: design, `REVIEW.md`, mockup (regenerated or skipped).
