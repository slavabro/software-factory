# Design: what workflows produce, where it goes, and how a person decides on it (F-73)

Workflows make different things. Feature delivery makes a PR; release notes make a document that lands in a PR;
an architecture refresh makes a document and opens nothing; an upgrade may run a script. A decision needs some of
those things shown to a person, wherever that person is working.

The factory is the operating system here: it never learns what release notes or a design review are. It offers five
primitives, and every workflow is built from them. Everything specific to a kind of work, such as how release notes
are written or what an architecture doc holds, lives in skills and templates. The factory ships defaults for both,
and a project overrides them by name.

Mockup: [outputs-mockup.html](outputs-mockup.html) (open it in a browser).

## The picture

| In the picture | What it is |
|---|---|
| What a workshop hands over at the end of a job | **artifacts**: the files a step produces, kept with the run |
| The courier who takes them somewhere | **delivery**: ordinary steps that put artifacts in a PR, a release, or a script's hands |
| The work order's details | **inputs**: what a step is told (`with`): which template, which audience |
| The office's printed forms, and a project's own versions of them | **templates**: the factory's defaults, overridden by a project file of the same name |
| The cover sheet put in front of the principal | the **brief**: what a decision shows, the same file wherever it is read |

## 1. Artifacts

Any agent, command or check step may declare what it produces:

```json
{ "id": "write", "block": "factory:write-from-template",
  "with": { "template": "release-notes", "from": "prs" },
  "produces": [{ "name": "notes", "path": "out/release-notes.md" }] }
```

- **Collected after the step.** The factory copies each declared file into the run's own folder, records it in the
  run log (name, step, type, size, commit), and fails the step if a declared artifact is missing. An artifact marked
  `"optional": true` may be missing.
- **Addressed** as `step.name` (`write.notes`). Later steps use it by that address: in their `with`, in a delivery
  step, or in what a decision shows.
- **Typed by file only:** Markdown, HTML, image, diff, JSON, or a link (a PR's URL). The factory shows each type
  properly and never interprets the content.
- **Kept** with the run as long as the run log keeps the run. They appear on the run's page and through
  `factory sdlc run artifacts RUN`.

Steps that produce something today, such as a design skill writing `design.md` and `mockup.html`, declare it, and
the factory then knows about it. Nothing else about the step changes.

## 2. Delivery: ordinary steps

Getting an artifact somewhere is a step like any other, made from a small set of factory blocks. "A PR", "a document",
"a document in a PR" and "run a script" are different lists of steps, not features.

| Block | Does |
|---|---|
| `factory:pr` | puts artifacts at paths in the run's branch (`files = { "CHANGELOG.md" = "write.notes" }`, `place = "new"`, `"prepend"` or `"replace"`), with the worktree's own changes, then opens or updates the PR |
| `factory:release` | writes an artifact as the GitHub release's notes |
| a command step or a repo script | anything else; each artifact it names reaches it as a path (`$ARTIFACT_NOTES`) |

**How the Desk shows it:** a document flow is a flow like any other, on the same Flow page: stages of
building blocks, and each block opens its side panel. Two things are added for every flow:
- **On a block,** one line says what document it makes, reads or sends ("makes 📄 Release notes", "sends 📄 →
  CHANGELOG.md").
- **In its panel,** new parts appear beside Settings, The skill, Spend and Recent runs:
  - an agent step gets **Makes** (its artifacts), **Template** (the factory's default, or this project's override,
    with Override and Use another) and **Written from**;
  - a check gets **Reads**;
  - a delivery block gets **Sends** (which artifact, where);
  - a "You decide" block gets **What you see** (section 5).

Feature delivery's PR becomes `factory:pr` delivering the worktree's changes: the same block, no special case.
Destinations outside the repo (a page, a drive, a chat) are more blocks of this kind, added later. Each one always
asks a person first (a floor).

## 3. Inputs

A step's `with` is passed to its skill as named inputs; the factory checks only that each value is a string, a list
or a known reference:
- an artifact (`design.mockup`);
- a template (`release-notes`);
- a `from` source the writing skill understands: `prs`, `tasks`, `specs`, `diff`, `files:<glob>`, `since:<ref>`.

What the inputs mean is the skill's business. A project that wants different release notes changes the template it
passes, or uses its own skill (`repo:my-notes`), and the factory is unchanged.

## 4. Templates: factory defaults, overridden by name

A template is a Markdown file:
- the paragraph before the first heading says what it is for;
- each heading is a section to answer, and the text under it tells the writer what goes there;
- a heading ending in `(optional)` may be answered "Not applicable: why";
- a checklist (`- [ ]`) is left for the person who decides.

```markdown
What users can now do, in their words. No internals.

## New
One line per capability, with where to find it.

## Changed (optional)

## Fixed (optional)
```

**Where they come from.**
- **The factory ships defaults** in `plugins/factory/templates/`:
  - `release-notes`, `changelog`, `whats-new`;
  - `architecture`, `design-doc`, `decision-record`;
  - `design-review`, `pr-review`, `incident-report`.
- **A project overrides one by name:** a file with the same name in its templates folder (`.factory.toml`
  `[sdlc] templates`, default `docs/templates/`) is used instead of the factory's. A new name adds a template.
- **A reference resolves the project's first, then the factory's:** `release-notes`. `factory:release-notes` forces
  the factory's; a path (`docs/notes/style.md`) forces that file.

**Managing them.**
- `factory sdlc templates` lists every template with where it comes from ("factory", "overridden here", "this
  project only").
- `factory sdlc template override NAME` copies the factory's into the project to edit.
- On the Desk, the Templates page shows the same, and **Override** copies one through the draft.
- An overridden template whose factory original changed since it was copied shows "factory version changed", with the
  difference.
- A Word, HTML or PDF file is brought in once with `factory sdlc template import FILE NAME` (converted to Markdown).

**Checking a filled one** is a factory check block: `factory:template-check` with
`{ "artifact": "write.notes", "template": "release-notes" }` fails when a heading is unanswered. An agent step's
`on_fail` sends the gaps back once.

**Default flows that use them**, offered by **Add a flow…** like every flow template:
- **Release notes:** on `release.published`, `write-from-template` with `release-notes`, then a decision, then
  `factory:pr` to `CHANGELOG.md` and `factory:release`;
- **Architecture doc:** weekly or on `capability.shipped`, `architecture` into `docs/architecture.md` by PR;
- **Launch post:** on `capability.shipped`, opt-in, `whats-new`, and it always asks.

`factory:write-from-template` is the factory's general writing skill: it fills the named template from `with`'s
sources and nothing else. A project may use it, or its own skill, in any of these flows.

## 5. Decisions: the brief

When a run reaches a "You decide" step, the factory writes a **brief**, which is an artifact like any other
(`approve.brief`): one Markdown file plus its attachments. What goes in it is the step's `shows`, with a project
default in `.factory.toml` `[review]`:

```json
"shows": { "views": ["summary", "mockup", "blast-radius", "risks", "cost"], "detail": "concise",
           "artifacts": ["write.notes"], "fill": "design-review" }
```

| Setting | Values |
|---|---|
| `views` | checkboxes from the factory's closed set (below), each shown only where it applies |
| `detail` | `concise` (headlines, details folded) or `verbose` (everything) |
| `artifacts` | earlier steps' artifacts to show in full (the document being approved, a mockup) |
| `fill` | a template filled from the run; its checklist must be ticked before **Approve** |

**The views** are the factory's: a project picks, the factory adds. Each is a module with `applies(run)`,
`read(run)`, what the writing pass is asked for, and `render(data, detail)` to Markdown with attachments.

| View | Shows | Applies when |
|---|---|---|
| `summary` | what changes and why, and what is being asked | always |
| `mockup` | the screens, at desk and phone width | the UI changes, or a step produced one |
| `blast-radius` | what the change can affect, and the tests covering each | code changes |
| `diff` | files by area, each diff folded | code changes |
| `architecture` | the map views it touches, before → after | the map or a design changes |
| `data` | tables and migrations, and whether each can be undone | the schema changes |
| `checks` | CI and tests | a PR exists |
| `risks` | risks, open questions, how to undo | always |
| `decisions` | choices someone might question | always |
| `cost` | spend so far and the estimate to finish | always |

- **On the Desk** the views are grouped toggles (the change, the code, judgement and money), with starting sets
  (Quick look, Design review, Code review, Everything, the project default) and a preview of what the decision will
  look like. Plain names are shown; the keys above are for the files.
- A ticked view that doesn't apply is one line ("No UI changed, so no mockup").
- The written parts come from one agent pass on the cheap model, cached per commit.

**The answer** is one command: `factory sdlc run answer RUN STEP approved|changes|rejected --note "…"`. It is
recorded with who, when, where and the brief's commit.

## 6. Surfaces

A surface shows a brief and sends the answer through that command. Two exist now:

| Surface | Shows | Answers |
|---|---|---|
| **Desk** | the inbox and the decision page: the brief rendered, attachments inline (a mockup in a frame), checklist and buttons | its buttons |
| **Terminal** (the process run there, through `/factory:run` or `factory run`) | the concise brief printed in place, with the path to the full brief and its Desk link; `--open` opens it | the question in place; or `factory sdlc run answer` from any shell |

Plain-shell tools:
- `factory inbox` lists what waits for you;
- `factory brief RUN` prints a brief (`--verbose`, `--open`).

A decision from an engine run waits on the Desk and in `factory inbox`. Whichever answers first wins, and the other
shows who decided and where.

**Adding a surface later** (Orca, GitHub, a phone push) means one adapter with `present(decision)`, which uses the
same command to answer. Briefs and decisions don't change.

## 7. The split

| The factory owns | Projects and skills own |
|---|---|
| runs, steps, triggers, events, budgets | what each step does (skills, scripts) |
| artifacts: collected, addressed, kept, shown | what an artifact says |
| delivery blocks: `pr`, `release`, script | which artifact goes where |
| templates: format, lookup, override, check, default set | their own templates, or overrides |
| decisions: views, brief, answer, record | which views and template each decision uses |
| surfaces: Desk, terminal (later more) | nothing |

## 8. What this replaces

- **A human step's `shows` as free text:** it becomes `views`, `detail`, `artifacts` and `fill`.
- **Skills that write files only they know about,** such as a design skill's mockup: they declare `produces`.
- **FamilyOffice's `review-template.md`,** kept inside its skill: it becomes an override of `design-review` in
  its `docs/templates/`.
- **Feature delivery's PR as a special case:** it becomes `factory:pr`.
- **The earlier proposals on this branch:** one template language for everything, then `[documents]` with
  `factory doc`. Both are withdrawn.

## 9. Build order

1. **Artifacts:** `produces`, collection, the run log's record, `factory sdlc run artifacts`, the run page's list.
2. **Templates:** the format, lookup and override, `factory sdlc templates|template override|template import`, the
   factory's default set, `factory:template-check`, and the Desk's Templates page.
3. **Inputs and delivery:** `with`, `factory:write-from-template`, `factory:pr`, `factory:release`, and artifacts as
   paths for scripts. Feature delivery's PR moves onto `factory:pr`.
4. **Decisions:** `shows` and `[review]`, the read views, then the writing pass with `fill`, the brief, and the
   surfaces: the Desk page, the terminal in `/factory:run`, `factory inbox` and `factory brief`.
5. **Default flows:** Release notes and Architecture doc (Launch post with F-37). `mockup` lands with F-64 and
   `architecture` with F-07; until then they don't apply and say so.
6. **FamilyOffice moves onto it:** its design skill declares `produces`, and its review template becomes an
   override.

## Tests

- A step that declares an artifact and doesn't write it fails, unless the artifact is optional.
- `step.name` resolves in `with`, in `factory:pr` and in `shows`, and an unknown address fails `factory sdlc check`.
- A project template overrides the factory's by name; `factory:` forces the factory's; `factory sdlc templates`
  names each one's source; a changed factory original is flagged on the override.
- `factory:template-check` fails on an unanswered heading and passes on "Not applicable: why" under `(optional)`.
- A ticked view that doesn't apply makes nothing; concise and verbose show the same views.
- The same brief file is what the Desk renders and the terminal prints. An answer from either is recorded once, and
  the other surface then shows it as decided.
