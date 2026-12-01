# Design: documents, templates and reviews (F-73)

Every flow produces documents (a design, a review brief, a mockup, release notes) and some steps ask a person to
decide on them. Today the factory knows neither: a skill writes files only it knows about, its shape lives inside the
skill (FamilyOffice's `review-template.md`), nothing checks it, and a "You decide" step shows one line of text
(`shows`). This design makes both generic and the principal's to shape: **steps declare what they write, templates
give documents their shape, and a review is a template laid out for a decision.** The same layer is what the docs
department (D-18) writes its docs and release notes with.

Mockup of every screen: [documents-mockup.html](documents-mockup.html) (open it in a browser).

## The picture

| In the picture | What it is |
|---|---|
| The office's printed forms | **templates**: the shape a kind of document has (its sections, what each holds) |
| A filled-in form in a folder | a **document** a step writes, following its template |
| What the office knows without asking anyone | **facts**: cost so far, what changed, CI, the task, earlier decisions |
| The cover sheet on the principal's desk | a **review**: a template whose sections are pulled from documents and facts, with the principal's answers |
| The forms cabinet | the **library**: the factory's templates, and each project's own |

## 1. Templates

A template is one Markdown file: a heading per section, a line saying what the section is, and guidance for whoever
writes it. Written by hand, on the Desk, or converted from an uploaded document; readable on GitHub as it is.

```markdown
+++
name = "Design review"
about = "What the principal needs to approve a design: a two-minute read"
+++

## What this does
> required · list · at most 4 items
One sentence, then what changes for the user, in plain words. No code.

## Mockup
> from mockup · if it applies

## Stored data
> if it applies · list
Every table or column added, changed or dropped, with why.

## Key decisions
> optional · list · at most 3 items
Only choices someone would question, as question — answer.

## Risks and open questions
> required · list

## Cost so far
> from run.cost

## Before you approve
> by you · checklist
- I looked at the mockup at phone width
- Nothing here is hard to undo
```

**The section line** (`> …`) is a few words from one small vocabulary, in any order, separated by `·` or commas.
Anything not in it is an error that names the words it knows.

| Option | Words | Means | Default |
|---|---|---|---|
| Presence | `required` · `optional` · `if it applies` | must be there · may be left out · must be there, but may say "Not applicable: why" | `required` |
| Shape | `text` · `list` · `table` · `checklist` · `code` · `diagram` · `image` · `link` · `page` | how it is written and shown: prose · bullets · a Markdown table · `- [ ]` items · a fenced block · a Mermaid block · an image · a link · an HTML page, shown in a frame (a mockup) | `text` |
| Size | `at most N lines` · `items` · `rows` · `words` | a limit the check enforces | none |
| Source | `from <document>` · `from <document>#<section>` · `from <fact>` · `by you` | pulled when shown, never written · the reviewer fills it in while deciding | written by the document's writer |
| Severity | `warn` | the check reports it but doesn't send the document back | blocks |

**The front matter** (TOML, between `+++` lines): `name`; `about` (one line, shown in the library); optionally
`check = "warn"` for the whole template.

The guidance under the line is what the writer is told; under a `by you` checklist, it is the items the reviewer
ticks. That's all a template is: no conditions language, no scripting. A section either applies or says why not.

**Where templates live**, looked up like blocks:

| Reference | Where | Who changes it |
|---|---|---|
| `factory:<name>` | `plugins/factory/templates/<name>.md`: the library every repo has | the factory, by PR |
| `<name>` | `.factory/templates/<name>.md` on the repo's default branch | the project, by PR (from the Desk's draft) |

A project customises a factory template by copying it into its own folder (**Customize** on the Desk) and editing
the copy. The factory's own never changes under it.

## 2. Documents: what steps write

A step declares the documents it writes. A block can declare defaults, and a flow's step can add to them or
override them.

```json
{"id": "design", "block": "skill:design-task",
 "writes": [
   {"id": "design", "path": "docs/tasks/active/{task}*/design.md", "template": "design-doc"},
   {"id": "review", "path": "docs/tasks/active/{task}*/REVIEW.md", "template": "factory:design-review"},
   {"id": "mockup", "path": "docs/tasks/active/{task}*/mockup.html", "optional": true}
 ]}
```

- **`path`:** a glob in the run's checkout, with the run's inputs in braces (`{task}`). The first match is the
  document.
- **`template`:** optional. A document without one is shown as it is, and unchecked.
- **`optional`:** the step may write no document; a review then says so ("No mockup: the agent says the change has
  no UI").

**What the factory does with it:**
1. **Asks for it.** The step's prompt gains one paragraph per document: write `<path>` following `<template>`,
   with each section's line and guidance. A skill no longer embeds its own template; it points at the step's.
2. **Checks it** after the step, before anything later runs (`factory doc check`, below). A document that fails
   goes back to the same step with what's missing, within the step's retries; a `warn` finding is noted on the run.
3. **Shows it.** The run page lists every document with its check, and the step's panel says what the step writes.

## 3. Facts

What the factory knows without anyone writing it, usable in any template as `from <fact>`:

| Fact | Shape | What it is |
|---|---|---|
| `task` | text | the task's id, title and description, from the run's inputs and the task file |
| `run.cost` | table | what this run has cost so far, per step, and the estimate for the rest |
| `run.steps` | table | each step so far: its result, retries and time |
| `run.decisions` | list | earlier decisions in this run: who, the answer, the notes per section |
| `change.summary` | text | files changed, lines added and removed, against the default branch |
| `change.files` | list | the changed files, grouped by folder |
| `change.diff` | code | the diff, folded by file |
| `change.pr` | link | the run's PR, with its CI state in words |
| `flow.next` | list | what runs if the reviewer approves, and where "Ask for changes" sends the run |

Facts are code in the factory (`sfactory/facts.py`), one function each, named in the catalog. A new fact is a
factory change with its test, not something a template defines.

## 4. Reviews

A "You decide" step names the template its review is laid out by:

```json
{"id": "approve", "block": "factory:approve", "name": "Approve the design",
 "review": "factory:design-review", "asks": "always",
 "exits": {"changes": "design", "rejected": "end"}}
```

Each section of the template gets its content from one of three places:
- **Written:** from the document that follows this template, written by an earlier step (here `review`, by Design).
- **Pulled:** from another document, one of its sections, or a fact.
- **By you:** filled in by the reviewer while deciding.

`factory sdlc check` proves every source exists before anything runs:
- a written section has an earlier step that writes a document with this template;
- each `from` names a document an earlier step writes, or a fact.

**The review page.** The inbox item opens a page laid out in the template's order:
- **Shapes:** each section is shown as its shape says. Lists are lists, a `page` is framed at desk and phone
  width, a diff is folded by file, a long section shows its first lines with the rest one click away.
- **Missing sections:** an optional section left out, or an `if it applies` that doesn't, is one muted line.
- **Facts:** sit in a strip under the title (cost so far, waiting since, the PR).
- **Changes since last time:** when the run comes back after **Ask for changes**, each section you commented on, or
  that changed since you last saw it, is marked CHANGED, with a link to what it said before. Only what moved needs
  reading.
- **Answers:** in a bar that stays in view. **Approve** waits until every `by you` checklist is ticked.
  **Ask for changes** opens a note on every section, plus one for the whole. **Reject** asks why.

**Notes go where they belong.**
- **Back to the writer:** a note on a written or pulled section goes to the step that wrote that document. Its next
  attempt is given the notes, section by section, together with the document it wrote.
- **On approval:** notes given with **Approve** go forward to the next agent step ("approved; mind the empty state").
- **Kept on the run:** every decision is kept with what was decided on (who, when, the answer, the notes, each
  document's commit). The run page lists them, and `run.decisions` brings them into later reviews.
- **On the PR:** if the run has a PR, the decision and its notes are also posted to it as one comment, so the
  change's history is in one place. `.factory.toml` `[reviews] post_to_pr = false` turns this off.

**In a session** (`/factory:run`) the same review is a message in the conversation, in the template's order, with
the answers as a question. Notes are typed as `section: note` lines. The Desk link shows it laid out.

**Trust** (D-7, D-8) stays per step: a review step that asks `until-trusted` counts approvals as it does now.

## 5. Checking documents

```sh
factory doc check <file> --template <ref>   # one document against one template
factory doc check                           # every document [documents] maps to a template (for CI)
factory doc template check <ref>            # a template's own words: every line parses, every source resolves
```

The check is deterministic, standard library only:
- each section is present as its presence says (matched by heading, in any order);
- its shape fits: list items, a table, `- [ ]` items, a fenced block, a Mermaid block, an image or link;
- its size is within its limit;
- for a `page`, the file exists.

Each finding names the section and what to do ("Risks and open questions: missing; write at least one item, or
'None: why'"). Severity per section (`warn`) and per template (`check = "warn"`), as every factory check allows
(rule 3).

**Documents written by people too.** Templates aren't only for flows. `.factory.toml` can map paths to templates,
and `factory doc check` runs in CI through the factory's action:

```toml
[documents]
"docs/designs/*.md" = "design-doc"
"docs/decisions/*.md" = "factory:decision-record"
"CHANGELOG.md" = "factory:changelog"
```

## 6. The library

Templates the factory ships, each written from practice that already works:

| Template | For | From |
|---|---|---|
| `factory:design-doc` | an implementable design: what, files, technical design, constraints, tests, checklist, acceptance | FamilyOffice's design.md format |
| `factory:design-review` | approving a design in two minutes | FamilyOffice's REVIEW.md |
| `factory:pr-review` | approving a change: summary, risk, the diff, CI, what was tested | the code-review lens |
| `factory:release-signoff` | approving a production deploy: what ships, migrations, rollback, health | F-19 |
| `factory:decision-record` | a decision: context, options, the choice, consequences | MADR |
| `factory:changelog` | Keep a Changelog entries | D-18 |
| `factory:whats-new` | release notes for users, only promised behaviour | D-18 |
| `factory:incident-report` | what happened, impact, cause, fix, follow-ups | F-24 |

## 7. On the Desk

- **Templates page** (Projects → project → Templates): the project's templates and the factory's, each with its
  `about` line, its sections as a count, and where it's used ("Approve the design · Feature delivery"). Opening one
  opens its panel from the right (the UI guideline).
- **The template panel:**
  - **Sections:** each in order, with its options as words (`required · list · ≤ 4 items`). Clicking one edits it
    in place: its name, presence, shape, size, source and guidance, each a plain control with a one-line hint. Move
    up or down; remove; **+ Add a section**.
  - **Preview:** the review page as it would look, filled with the last run's documents where there are some, or
    with the guidance as placeholder text.
  - **As Markdown:** the file itself, editable as text.
  - **Used by:** the steps that write to it or review with it.
- **New template:** blank, a copy of a factory template, or **from a document**:
  - **Converted at once:** an upload of Markdown, `.docx` or HTML becomes sections, its headings and the text under
    each becoming the guidance, then opens in the panel to finish.
  - **Drafted by an agent:** for any other file (a PDF, a slide deck), at its cost, said before it starts.
- **Every edit goes into a draft,** as flow edits do: marked, undoable, reviewed once, and published as one PR.
- **On a step's panel:**
  - **Writes:** an agent step's documents, each with its path, template and last check. Add one, or pick its
    template.
  - **Review:** on a "You decide" step, its template, with a preview link.
- **On the run page:** Documents (each with its check result and a link) and Decisions (each answer with its notes).

## 8. What this replaces and what it is not

**It replaces:**
- a human step's free-text `shows`, which goes;
- templates embedded in skills: FamilyOffice moves its design, review and mockup rules into templates its steps
  name, and its skills point at them;
- `outputs`, removed in D-28 because nothing ran it, which comes back as `writes`, now that something does.

**It is not:**
- **A document editor.** Documents are files in the repo, written by agents or people.
- **A conditions language.** A section applies or says why not.
- **Trust per template.**
- **A place to keep documents.** They live where the project keeps them, and the factory only reads them from the
  run's checkout or the default branch.

## 9. Build order

1. **Templates and the check:** the format and its parser, `factory doc check` and `factory doc template check`,
   and the library's first three (design-doc, design-review, pr-review), each with its tests.
2. **Documents:** `writes` on blocks and steps, resolved paths, the prompt paragraph, the check after the step with
   its retries, and the run page's Documents.
3. **Facts and reviews:**
   - **Engine side:** `sfactory/facts.py`, `review` on human steps, and the sources proved by `factory sdlc check`.
   - **On the Desk:** the review page with notes per section, notes routed to writers, decisions kept, and the PR
     comment.
   - **Elsewhere:** the session's form of the review.
4. **The Desk's Templates page:** the panel editor, preview, upload and conversion, all through the draft.
5. **FamilyOffice moves onto it:** its design step writes to templates, and Approve the design reviews with
   `factory:design-review` (or its own copy).
6. **Documents written by people:** `[documents]` in CI. Then the docs department's blocks (F-36) write their docs
   and release notes to the same templates.
