# Design: what a decision shows (F-73)

A "You decide" step today shows one line of text (`shows`). The principal wants to choose what they see before they
decide: a mockup when there is UI, the blast radius, the diff, the architecture, short or in full. This design makes
it a **small, closed set of views, each a checkbox**, plus one optional **document to fill** for anything the set
doesn't cover. Writing documents (release notes, docs, marketing) is a separate concept with its own design:
[docs.md, section 7](docs.md#7-writing-a-document). The two share a writer under the hood and nothing else.

Mockup: [reviews-mockup.html](reviews-mockup.html) (open it in a browser).

## The picture

| In the picture | What it is |
|---|---|
| The cover sheet on the principal's desk | the **review**: what a "You decide" step shows |
| The tick boxes on the cover sheet's order form | the **views**: a fixed menu the factory offers (mockup, blast radius, diff…) |
| "One page" or "the full file" | the **detail**: concise or verbose |
| A form the principal clipped to it | the **document to fill**: any template, filled from the run |

## 1. Configuration: three settings

On a human step, `shows` stops being a line of text and becomes three settings. A project sets its default once in
`.factory.toml`; a step changes only what differs.

```toml
# .factory.toml: what every decision in this project shows, unless a step says otherwise
[review]
views = ["summary", "mockup", "blast-radius", "diff", "risks", "cost"]
detail = "concise"        # concise | verbose
post_to_pr = true         # the decision, with its note, is posted on the PR
```

```json
{ "id": "approve-design", "block": "factory:approve",
  "shows": { "views": ["summary", "mockup", "architecture", "data", "risks"],
             "fill": "docs/templates/design-review.md" } }
```

| Setting | Values | Default |
|---|---|---|
| `views` | any of the views in section 2, in the order shown | `summary`, `diff`, `checks`, `risks`, `cost` |
| `detail` | `concise`: one screen, each view's headline with its detail folded · `verbose`: every view in full | `concise` |
| `fill` | a template (section 3): a repo path, an `https://` URL, or a factory template (`factory:design-review`) | none |

On the Desk all three are in the step's panel: a checkbox per view, a two-way switch for detail, a field for the
document. Changes go through the draft and one PR, like every other setting.

## 2. The views

The set is the factory's, and it is closed: a project picks from it and can't add to it. A need it doesn't cover goes
in a document to fill. A new view is added by the factory for every project, so every view works in every project.

| View | Shows | Applies when | Made by |
|---|---|---|---|
| `summary` | what changes and why, in plain words, and what is being asked; always first | always | written |
| `mockup` | the screens: a clickable HTML mockup before code exists, screenshots of the preview after (phone and desk width) | the change touches the project's UI (`[app] ui` paths) or the step's input has a mockup | written or read |
| `blast-radius` | what the change can affect: modules, their callers, APIs, stored data, jobs, other projects; and the tests that cover each | there is a code change | read (imports, git, the map) and a one-paragraph reading |
| `diff` | files changed, grouped by area, with the diff folded per file | there is a code change | read |
| `architecture` | the map views the change touches, before → after, and the design doc | the change touches the map or the step's input has a design | written |
| `data` | tables, columns and migrations added, changed or dropped, and whether each can be undone | the change touches the schema or migrations | read and written |
| `checks` | CI and tests: what passed, what failed, what is new | a PR exists | read |
| `risks` | risks, open questions and how to undo it | always | written |
| `decisions` | the choices made on the way that someone might question, as question → answer | always | written |
| `cost` | spend so far on this run and the estimate to finish | always | read |

- **Applies when.** A ticked view that doesn't apply is left out with one line ("No UI changed, so no mockup"). It is
  never an empty box, and nothing is generated for it.
- **Read** views come from what the factory already has (git, CI, the run log, the map) and cost nothing.
  **Written** views are produced by one agent pass before the person is asked, on the cheap model, for every
  written view together. It is cached per commit, and its cost is part of the run's cost.
- **Detail** changes how much each view says, never which views appear.

**Adding a view** (a factory change): one entry in `catalog.toml` `[views]` (name, what it shows, applies when) and
one module in `sfactory/views/` with `applies(run)`, `read(run)`, what the writing pass is asked for, and
`render(data, detail)`. The same render serves the Desk, the PR comment and a session. A test proves it in a project
where it applies and one where it doesn't.

## 3. A document to fill

For anything outside the views, such as a company's design-review form, a compliance checklist or "questions I
always ask", a step names one template.

- **A template is any Markdown file.** Each heading is a section to answer, and the text under it tells the writer
  what goes there. A heading ending in `(optional)` may be answered "Not applicable: why". A checklist (`- [ ]`) is
  left for the person: they tick it on the page, and **Approve** waits until every box is ticked.
- **Where it lives** is the same choice as for any document template ([docs.md, section 7](docs.md#7-writing-a-document)):
  a repo path (recommended: versioned and reviewed), a URL, or a factory template. A Word, HTML or PDF file on a
  laptop is brought in once with `factory doc import`.
- **Filled** by the same writing pass as the written views, from the run (the task, its documents, the views'
  data). It is checked before it is shown: every heading is answered, and a gap is sent back once with what is
  missing.
- **Shown** after the views, in the same detail.

```markdown
## Does it change what users can do?
Yes or no, then what they will notice.

## Could it lose data? (optional)

## Before you approve
- [ ] I looked at the mockup at phone width
- [ ] Nothing here is hard to undo
```

## 4. Deciding

- The answers stay as they are: **Approve** (with an optional note), **Ask for changes** (a note, which goes back to
  the step before), **Reject** (why).
- **On record:** each decision keeps who, when, the answer, the note and the commit reviewed, and is posted on the PR
  when `post_to_pr` is on.
- **The same review everywhere:**
  - on the Desk (the inbox and the run page);
  - in a session, as text;
  - on a phone, where each view is a folded row.

## 5. What this replaces

- `shows` as free text, and FamilyOffice's `review-template.md` inside its skill. FamilyOffice ticks its views and
  points `fill` at its own template.
- The previous proposal for this design: one template language for reviews and documents, facts, section rules and
  notes per section. It was too much to configure, and mixed two concepts.

## 6. Build order

1. `[views]` in the catalog, the `shows` settings and their check (`factory sdlc check`), and the read views:
   `diff`, `checks`, `cost`, `blast-radius` (read part).
2. The writing pass and the written views, cached per commit. `fill`, with the document writer from docs.md
   section 7, built once for both.
3. The review on the Desk, in a session and on the PR. The step panel's checkboxes.
4. `mockup` with the preview (F-64) and `architecture` with the map (F-07). Until those exist, the views don't apply
   and say so.
5. FamilyOffice moves onto it.

## Tests

- A ticked view that doesn't apply shows its one line and makes nothing.
- `concise` and `verbose` show the same views.
- An unknown view in `views` fails `factory sdlc check` with the list of known ones.
- A `fill` heading left empty is sent back once, and a checklist holds **Approve** until it is ticked.
- The written views come from one call per commit: asking twice doesn't spend twice.
