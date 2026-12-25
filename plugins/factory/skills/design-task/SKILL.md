---
name: design-task
description: Designs a task by key: researches the repo, settles the questions, writes the design file, a plain-language REVIEW.md and, for UI work, a mockup. Use when asked to design or plan a task, or when a flow's design step runs.
argument-hint: <task key>
metadata:
  department: design
  needs: shell file-edit fresh-context-review
---

# Design a task

Turn one task into a design a build agent can follow without asking anything. The task key is the first word of `$ARGUMENTS`; the rest of the prompt is context.

**Design only.** Research, write the design, the summary and the mockup. Write no implementation code, create no
source file and change no existing one. The only files you write are in the task's design folder: none in the folder
your prompt names for kept files, where a copy of the design would differ from the one the factory commits.

Follow the repo's rules: its root `CLAUDE.md`, the `CLAUDE.md` of every folder the task touches and of their
ancestors, and the project's guidance for this stage if it is given below or in `<sdlc dir>/guidance/design-task.md`
(the engine appends that file to your prompt). The project's rules win over the habits here.

## Boundaries

Never edit the project's rules: not its skills folders, `.factory.toml` or the SDLC folder (`.factory/`). Never
change the task's status, labels or milestone: a flow moves a task, and the flow closes it once its change lands and its rollout is healthy.

## 1. Find the task and its design

1. With no key, run `factory task board`, show it and stop.
2. The task is the task file your step's context names (a flow run: code wrote it; by hand, `factory task show KEY --json` and `factory task design-path KEY`): the ask and its comments (description, technical detail, acceptance criteria; a
   comment adds to or corrects the ask, the later one wins), its fields, and its design file. Use that path, never build
   it yourself. The other files (`REVIEW.md`, `mockup.html`, sibling designs) go in the same folder. An unknown key:
   say so and stop.
3. If the design file exists, read it. If it is a draft someone is working on, continue it; reset it only when asked.
4. **A design that is already reviewed and was sent back.** If its status is past drafting and the task was returned
   with "changes" (the prompt's "This step runs again" paragraph says "the person asked for changes" or that a step
   "failed" or was "rejected", or the run's note says the person asked for changes), do not reply "nothing to do". A
   paragraph that says only "Nothing sent it back" or that your last attempt was "interrupted" is no such return:
   carry on from the design as it is. Read the requests in the task's comments (in the task file), the pull request's
   comments (`gh pr view --comments`) and the design's `## Open Questions`. Revise the design for each request, answer
   the open questions you can, and set the status line back to `**Design:** drafting` (a person sent it back, so it
   is no longer approved) before you go on to Finish.

## 2. Design for the end state

Design the clean solution as if starting fresh, within the repo's rules:

- No compatibility shims, re-exports of old names or "removed" comments; delete what the new design makes obsolete.
  Where the repo keeps live data, a change to stored data ships with the migration its own rules require.
- Run `factory rules engineering` and design to each rule: the generic base and its contract tests before the first
  implementation, each layer to its duty, every change of state a workflow run. Do not restate them in the design.
- Run `factory practices --applicable --digest`: the best practice for each technology this repo uses (workflows, data layer,
  an LLM path, a UI, tests), one rule per line with its id, plus the project's own rules under "In this project". Design to
  them; read `factory practices show NAME` for the rule you are acting on. Do not restate them in the design; cite a rule
  by its id where the design depends on it. After a first draft, `factory practices --applicable --design FILE --digest`
  names those the design touches.
- Run `factory practices show principles`: the principal's standing principles, which every design answers in its
  `## Principles` section (section 6) and a fresh reviewer checks. Design to them from the start: they are the reasons
  designs are sent back.
- Read the reviewers that will judge the design, so you design to what they check: `factory lenses --design FILE`
  lists them (after you have a first draft; before then, assume the architect lens always applies).

## 3. Research

1. Read the root and nearby `CLAUDE.md` files and the docs they point to for the areas the task touches.
2. Explore in parallel: two or three subagents, each on one aspect (similar features and how they were built; the
   architecture and abstractions of the area; the current behaviour of what changes). Each returns five to ten key
   files. Read every file they name before you design.

## 4. Questions

Do not skip this. List every ambiguity the ask leaves: edge cases, errors, integration points, scope limits,
performance needs, compatibility. Put them to the person who owns the task as one organised list and wait for the
answers. If they say "whatever you think is best", state your recommendation and get explicit confirmation.

## When nobody can answer

When the environment variable `FACTORY_RUN` is set, the run is unattended: no one answers, approves or gives
feedback. At every point this skill would ask a question or wait, instead:

- the clarifying questions (section 4) and the choice between approaches (section 6): decide on your recommendation, state the reasoning in the design, and record each question under
  `## Open Questions` as `- [ ] question. Recommended: answer, because reason.`;
- the split into sub-tasks (section 5): never run `factory task new` in an unattended run. Design the whole task, and
  record the proposed split under `## Open Questions` with your recommendation;
- the feedback at the end (section 8): there is none; finish and report.

Then go on. Interactive runs (`FACTORY_RUN` unset) ask as written.

## 5. Split or single

Split only when the design would touch more than about 15 files, or spans independent capabilities, or would take
several sessions with nothing usable until all is done, and clear vertical slices exist. Do not split a cohesive task
or one of about ten files or fewer. Each sub-task is a vertical slice that works and tests on its own, and earlier
ones do not break when later ones are missing.

If splitting, state the sub-tasks, what each delivers and their order, and get the person's agreement. Only an
interactive run may split: an unattended run designs the whole task and records the split (see above). Then
create each sub-task, in dependency order, with `factory task new --parent KEY --title "..." --body-file FILE`
(run `factory task new --help` for the other fields; give it the parent's kind and priority and its own size).
Each prints its key; its design goes where `factory task design-path SUBKEY` says. A design links to its parent's or a
sibling's by a relative link. Write the parent design first: the description, a sub-task table (`Key | Design | What
it delivers | Depends on`), the context shared by all, and the build order, with no Files table, Scope or checklist of
its own. Each sub-task design is complete on its own: a build agent reads only that file.

## 6. Write the design

Choose the template: the factory's design document is `factory sdlc templates` (name `design-doc`); the build agent's
format below is stricter and is what you write. If the architecture is not obvious, first set out two or three
approaches in a line or two each (minimal, clean, pragmatic) with the trade-off of each and your recommendation, and
let the person choose (unattended: take the recommendation and record it).

Write everything into the design file; use no separate plan file. Start from the title line `# #KEY: Task name` and a
`**Design:** drafting` line, and keep both: the approval writes `approved` on it, and nothing else changes it. A design has no front matter and never repeats the task's fields (status,
priority, dates): the task is their record. Tasks that must be done first are links, never prose: their keys go in
the `## Scope` block's `blocked_by`, and the check after the design step adds them to the task's own. A long design
may split by layer into `design-backend.md` and `design-frontend.md` beside the overview.

Mandatory sections, in this order:

1. **Description.** Two or three sentences: the problem, why it matters, what changes.
2. **Files to Create/Modify.** A table: `#`, `File` (its path from the repo's root), `Action` (Create, Modify,
   Delete), `Description`. Every file the build touches is here, once, one row per file (no `{a,b}` or `*`), and each maps to at least one checklist item:
   it is the one list of what the build changes. The person approving sees which of the files hold the project's
   rules and which a change in flight also changes; the build may change exactly the rules files listed here, and no
   other. What the plan needs that only a rules file grants (a tool an agent tier runs, a setting, a permission, a
   lens) is that file's change: list the file and say what it grants. A file the design only reads is named in the
   prose, not here.
3. **Scope**, only when other tasks must be done first. One fenced `toml` block with `blocked_by`, their keys
   (`blocked_by = ["482"]`).
4. **Technical Design.** Architecture, data flow, components; a diagram for a complex flow; decisions as a table
   `Decision | Choice | Rationale`; for a refactor, before and after with exact import paths. A design that adds or
   changes a flow, a block or a skill an agent step runs names each agent step's judgment; what code can decide or do
   from state and typed outputs is a script step or a before or after action (engineering rules §7).
5. **Code Examples**, inside Technical Design. These are specifications the build agent uses as written: each block
   starts with its target file path in a comment; code is complete (no `...`, no pseudocode, no "similar to above"),
   with imports; a new file is shown in full; a change shows the whole function or class with enough around it to
   locate it.
6. **Principles.** One line per rule of the `principles` practice, `- <rule id>: <answer>`: how this design meets it,
   naming what a reviewer can check (the existing mechanism it reuses and those weighed, the setting, the systems
   read, the root cause). A rule the task does not touch gets a few words that say why ("no page"). Never
   "not applicable" alone.
7. **Constraints & Verification.** The rules that prevent drift: names for new files and functions, import
   patterns, each error case and what happens, and what not to do. Name no gate run: the flow's own test step
   proves the finished work, and the build runs only the tests the design names.
8. **Testing Approach.** A table: `#`, `Test`, `File`, `Kind or tier` (use the repo's own tiers if its rules name
   them), `Description`; and the existing fixtures to reuse.
9. **Implementation Checklist.** Flat and numbered, no phases. Each item starts with a verb, names a file of the
   Files table, and the order follows dependencies (stored data and its migration, then logic, then API, then UI,
   then tests). The last item is: run the tests named in Testing Approach and fix what they report.
10. **Acceptance Criteria.** Checkboxes; each names the artifact (file, class, endpoint, table), states the
   constraint and can be verified by a test, a command or reading the code.
11. **Open Questions.** `- [ ]` unresolved, `- [x]` resolved with the decision noted.

**A design that changes what a person sees** asks to be looked at, so its visual criteria are met by a step and not by
hand. Add a `## Looks` section after Testing Approach holding one fenced `toml` block of `[[look]]` tables (`id`, `page`
as a path on the served app, optional `widths`, `schemes`, `wait` (a selector), `settle_ms`; the defaults are the
project's `[look]`, docs/factory-toml.md#look), and cite the id in the criterion: `- [ ] The backlog page has no
sideways scroll at phone width and reads in both themes (look:backlog)`. Only a criterion cites a look: `look:ID` written
anywhere else cites nothing. Never write "checked by hand" or "a manual
step of the build": no step can do it.
The step's after action validates the block (`factory look --check`) and hands you its message, which is the contract. A look's page must be one the look server serves (docs/factory-toml.md#look); the plan step checks it before the build. A design
with no page to look at has no `## Looks` section. The design step's check refuses one whose `## Scope` files are page
code (the paths the project's designer lens covers, where `[look] serve` is set) and that declares no look.

## 7. REVIEW.md and the mockup

- Write `REVIEW.md` next to the design, following [references/review-template.md](references/review-template.md).
- If the design changes what a person sees, write `mockup.html` next to it, following
  [references/mockup-spec.md](references/mockup-spec.md). Otherwise skip it.

## Capability specs (when the repo has them)

Applies only when the project has a specs folder: `factory config` shows `[specs] dir` and that folder exists. When it
does not, do nothing about specs and do not mention them in your output.

- Read `<specs dir>/<capability>.md` for each capability the task touches, before you write the design.
- Add a `## Capability changes` section after Constraints & Verification. Per capability: `ADDED <slug>` and
  `MODIFIED <slug>` with the full new SHALL/MUST sentence and the tests that prove it (they appear in the Testing
  Approach too); `REMOVED <slug>` with why. A slug is the requirement's `##` heading in the spec.
- This section replaces the behavioural part of Acceptance Criteria: keep there only what is not a promise
  (a file exists, a migration ran).
- In `REVIEW.md` add the "Promises that change" section from the template: the same sentences in plain words, so the
  approver approves promises, not code.

## 8. Finish

1. Run `factory task design-check DESIGN`: it checks the sections and their order, the status line, the Principles
   answers and that every file the checklist and code examples change is in the Files table, and lists what the prose
   names but the table does not. Fix each problem; for each path it lists, add the file to the table if the build
   changes it. The check after this step runs the same.
2. Report: the design folder and the path of `REVIEW.md` (and the mockup), the key decisions, the checklist overview,
   the open questions, and for a split the sub-task table and order.
3. Recommend the next step: the design review (`/factory:review-design KEY`). Interactively, wait for feedback; apply
   it to the design and `REVIEW.md`, and ask for approval again.

Do not start implementing: building happens in a later step, after the design is approved.
