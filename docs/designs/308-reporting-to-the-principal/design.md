# #308: reporting to the principal, one visual page per piece of work, a template is one file

**Design:** draft v2 (simplified after the principal's steer), for review. Nothing is built. Mockup: [mockup.html](mockup.html),
also a private page.

## In one paragraph

Everything the factory tells the principal about a piece of work lives on **one page**, filled in as the work moves, opened by
one link from the Desk, the terminal or a chat. The page is mostly **diagrams**: the stage rail, the parts of the work as a
mechanism, the steps against time with their usual, proof as bars, the decision as option cards; text is the fallback. A
**template is one HTML or Markdown file** with a few placeholders; dropping a file in `.factory/reports/` (or adding it from the
Desk, the API or the CLI, each a reviewed pull request) is all it takes to add or change one. The factory ships one starter
template; which file a piece of work gets is decided by **file name**.

## The big picture

| # | Part | What it is | Built on |
|---|---|---|---|
| 1 | **The report** | One JSON per subject: facts the engine fills, text an assistant writes, decisions with options | the brief (`brief.py`) |
| 2 | **Template files** | `default.html`, `failed.md`, … with placeholders; a project's beats the factory's by name | the document-templates resolver, shared |
| 3 | **The renderer** | Turns placeholders into the Desk's own visuals: SVG diagrams, bars, state shapes, option cards | `sfactory/ui` (tokens, components) |
| 4 | **Filling** | The engine writes facts at each run event; an assistant writes the explanation at gates; a session writes with a command | flow events, the brief's agent pass |
| 5 | **Faces and changing** | Desk page, link, terminal, snapshot, API, CLI; every change of a template is a flow run that opens a PR | Desk pages, API tables, one generic settings-change flow |

## Zoom

### 1. The report (data)

One report per **subject** (`task-306`, `session-<id>`, later `pr-…`), kept at `<outputs>/reports/<kind>-<key>.json` and
projected into the read store under the same key, so the Desk, the API and the CLI ask for `(kind, key)` and get one document.
Runs are inputs that update it (`runs`, newest first). It holds blocks, each optional (a block with nothing to show is absent):

| Block | Content | Filled by |
|---|---|---|
| `finding` | the title sentence | an assistant, once per head commit |
| `figures` | up to four `{label, value, note}`: what the page is about, each with its comparison | the engine |
| `states` | a list of `{word, shape, text}`; every text **names its item** | the engine |
| `stages` | the stages, where the work is, whether it failed there | the engine |
| `parts` | `{claim, nodes[{name, note, state, col, row}], edges[{from, to, label}]}`: the mechanism | an assistant, from the design |
| `timeline` | `{claim, rows[{step, start, duration, usual, flag}]}` | the engine |
| `proof` | `bars[{label, ok, bad, total, note}]` and `unknown[]` | the engine (and the assistant for what is not known) |
| `decisions` | `asks[{id, question, status, options[{key, label, time, reversible, effect, recommended}], answer}]` | an assistant |
| `details` | key/value pairs for the folded "Technical details" | the engine |

- **State is data with its shape in it** (`{word, shape, text}`), the shape from a closed set the renderers know (`check`,
  `diamond`, `half`, `cross`, `dashed`); shipped words `done`, `running`, `needs-you`, `failed`, `not-proven`. A project may add a
  word with an existing shape. A chip is a shape and a word, never a colour alone.
- **A decision has a status**: `open`, `answered` (who, when, which option), `withdrawn`, `answered-elsewhere`. Several at once
  are one list, oldest first; the verdict names the first and links to it.
- **References carry their title**: any task, PR, decision or build named in text is `{title, tag}`; the number is a trailing tag.
  `report check` refuses a bare `#NNN` or hash in written text, and a count chip with no named list beside it.

### 2. A template is one file

`default.html` (the starter, abridged):

```html
<main class="report">
  <h1>{{ finding }}</h1>
  {{ figures }}
  <section><h2>Where it is</h2>         {{ stages }}</section>
  <section><h2>How it works</h2>        {{ parts }}</section>      <!-- draws nothing when there are no parts -->
  <section><h2>Where the time went</h2> {{ timeline }}</section>   <!-- draws nothing when no steps ran -->
  <section><h2>Proof</h2>               {{ proof }}</section>
  <section><h2>Your decision</h2>       {{ decisions }}</section>
  {{ details }}
</main>
```

- **Placeholders only insert.** `{{ name }}` draws a block; `{{ write "instructions" }}` marks a spot an assistant writes into, the
  quoted words being its instructions. No logic, no loops, no code: a template cannot run anything. A placeholder with nothing
  to show draws nothing, so one file serves every stage (the mockup shows one file drawing three stages).
- **Markdown or HTML.** Markdown pages take the Desk's look for text, shapes and buttons; HTML gives full control of the layout.
  HTML is sanitised on use and refused by the check if it holds a script, an event attribute, an external load or an inline
  style that sets a colour or font (those come from the design system), so a project's file cannot do more than lay out.
- **Which file:** by name, first match wins: the subject's state (`failed.html`), then its stage (`design.html`), then
  `default.html`; `.md` and `.html` both work (`.html` first on a tie). A project's file of the same name beats the factory's. Nothing is configured.
- **The check** (`factory report check`, and live in the editor) refuses an unknown placeholder and names the nearest ("`{{ timelin }}`
  is not a placeholder; did you mean `{{ timeline }}`?"), an HTML file with anything above refused, and a file that names none of the blocks.
- **Adding a placeholder** (a new block) is one entry in the renderer registry (`reports/blocks.py`) plus its contract test; no
  template changes.

### 3. The renderer: visuals from the design system

Each block is a component in `sfactory/ui` returning HTML or SVG as text (standard library only), drawn from the Desk's tokens:
the stage rail (shapes on a line, "you are here" or "failed here" as words), the parts diagram (boxes with a state shape and a
word, arrows with labels, laid out on a grid from `col`/`row`), the timeline (bars on a time axis, a tick for each step's usual,
a pattern and `▲ usually N` on a slow one), proof bars (known as solid, not known as dashed chips), option cards (time, reversibility,
effect as small icons with words), and the figures strip (label above, figure in the serif, a comparison under it).

- **Rules each component keeps** (a contract test over all of them): a shape and a word for every state; a figure always states
  its comparison; a diagram has a one-line claim, a `role="img"` label and a legible minimum size, and scrolls inside its own
  container on a phone instead of shrinking; no `<script>`, `<style>` or `<foreignObject>` inside an SVG; tap targets 44 px;
  both themes from the same tokens; no colour, font or number format written outside `sfactory/ui`.
- **A decision never acts on one tap:** nothing is selected for you; "recommended" is a word on an option; picking shows what it
  will do and cost, Confirm answers, and the page reads back "Answered: A, by you, 10:42". Options are a radio group.
- **The terminal** prints the same data as plain text: a shape glyph and its word at a fixed width, the title before the tag, no
  colour assumed, and no template (the data, in a fixed layout). The **snapshot** is the Desk page rendered to one shareable file.

### 4. Filling the page

| Block kind | Who | When |
|---|---|---|
| engine blocks (`figures`, `states`, `stages`, `timeline`, `proof`, `details`) | the engine, from the run record and the project's checks | every step end and state change; deterministic and free |
| assistant blocks (`finding`, `parts`, `decisions`, `write` spots) | the agent step that already writes the brief's summary, given the template's instructions | when a run starts waiting for a person, once per head commit (cached) |
| assistant blocks outside a run | a session with the `factory:report` skill: `factory report write SUBJECT --block parts --file f.json`, `factory report ask SUBJECT …` | any time |

**Layering.** The model, the block functions, the template resolver and check, the renderers and the writers are pure code in
`plugins/factory/sfactory/reports/` (standard library only). The engine adds one thin activity, run by the flow workflow at every step
end and state change (the step that already writes the brief): it calls those functions with the run record and writes the
subject's report and its projection. No report logic lives in `engine/`.

### 5. Faces, and changing a template

| Face | Read | Add or change a template |
|---|---|---|
| **Desk** | `/report?subject=…` (live); links in the Inbox and on each task; each page's footer: "Change this template" | **Reports** page: the files with their source ("Factory's version" / "Your project's version"), an editor with a live preview and the check, "Open the pull request", and, after it, "Change waiting for review" |
| **API** | `GET /projects/{p}/reports/{subject}`, `…/report-templates` | `PUT /projects/{p}/report-templates/{name}` through the generic action `settings.change` (checked, previewed, then a flow) |
| **CLI** | `factory report show|link SUBJECT` | `factory report template list|show|add FILE|edit NAME|override NAME|check [FILE]` |
| **Files** | the repo | drop a file in `.factory/reports/` and commit it: it is picked up by name |

Every change is a flow run (CLAUDE.md rule 9): the face checks and previews, then starts the flow, which opens the pull request
(a project's templates are repo content and land with the code, D-40). There is **one generic `settings.change` action and one flow**,
parameterised by file and kind (reports first; a kind brings its validator and preview). `tasks-settings` still calls
`publish_change` from the face; moving it onto the generic action is the named follow-up task "Move the Tasks settings page onto the
generic settings-change action". Form and editor code lives in `plugins/factory` and writes through `tomledit.py` where it writes TOML;
the faces only translate.

**States the pages handle**

| State | What the page shows |
|---|---|
| No report yet for a subject that exists | "Nothing has run yet", the next step, who starts it |
| Subject does not exist | "No task with that key", with a link to the Backlog |
| Engine blocks refreshing, or the projection is old | the age, and "not refreshed for N minutes: showing the last state" |
| An assistant block not written | "Not written yet, owed by the review step"; the engine blocks are still shown |
| The agent step that writes a block failed | "The assistant could not write this: <reason>", with Try again |
| A decision answered by someone else or a flow | the answer, who gave it and when; the buttons are gone |
| A very long step list or proof list | the count first, the rest folded |
| The template changed while the page was open | "This page's layout changed. Reload." |
| A template that fails the check is the one in use | the page falls back to the factory's `default.html` and says which file was skipped and why |

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/overlay.py` | Create | The shared resolver as a kind spec `{folder, suffixes, marker format, parse}`; document templates and report templates register on it; the contract suite runs once per kind; the marker's hash is over the raw file text |
| 2 | `plugins/factory/sfactory/templates.py` | Modify | Registers as a kind on `overlay` (no behaviour change; its tests run through the shared suite) |
| 3 | `plugins/factory/sfactory/reports/` (`model.py`, `blocks.py`, `layout.py`, `facts.py`, `check.py`, `write.py`, `text.py`) | Create | The report model and states; the block registry (placeholder → function); the template kind on `overlay` and file-name choice; the one fact registry; the check and sanitiser; layer writers; the terminal text |
| 4 | `plugins/factory/sfactory/ui/` (report components: stage rail, parts diagram, timeline, proof bars, option cards, figures strip, state shapes) | Modify | The visuals, from the design system's tokens; the five state shapes and their colours are added there once |
| 5 | `plugins/factory/reports/default.html` | Create | The starter template |
| 6 | `plugins/factory/sfactory/brief.py` | Modify | `FACTS` move to `reports/facts.py`; the brief imports them |
| 7 | `plugins/factory/sfactory/cli.py`, `home/bin/factory` | Modify | `factory report …` |
| 8 | `plugins/factory/skills/report/SKILL.md` | Create | How to write a block and a decision (plain words, named items, proof apart from not known, options with a recommendation); points at the template files and `report check`, restates neither |
| 9 | `plugins/factory/sdlc/catalog.toml`, `plugins/factory/sdlc/flows/settings-change.json`, `plugins/factory/sfactory/settings_kinds.py` | Create/Modify | The generic action and flow; the kind registry, reports first |
| 10 | `engine/engine/api.py`, `engine/engine/reports.py`, `engine/engine/activities/reports.py`, `engine/engine/workflows/flow.py` | Create/Modify | Read and action tables; the projection; the thin activity called at step end and state change |
| 11 | `engine/engine/desk/report_pages.py`, `engine/engine/desk/server.py` | Create/Modify | The report page and the Reports (templates) page; links |
| 12 | tests | Create/Modify | Below |
| 13 | `docs/factory-sdlc.md`, `docs/BACKLOG.md` | Modify | Reports documented; a decision row |

## Tests

Tiers: unit (`tests/`), engine (`engine/tests/`). No model call in CI.

| Criterion | Test | Asserts |
|---|---|---|
| One file is a template | unit | a project file of the same name wins; by-name choice: state, then stage, then default; `.html` before `.md`; an override carries the factory file's hash and says when it moved |
| Resolver is shared | unit | the document-templates tests pass unchanged through `overlay`; the shared contract suite runs once per kind |
| Placeholders only insert | unit | an unknown placeholder is refused with the nearest name; a block with nothing draws nothing; text between placeholders passes through; `{{ write "…" }}` becomes the assistant's text or "not written yet" |
| HTML is sanitised | unit | a script, an event attribute, an external load, an inline colour or font are refused by the check and removed on use |
| A bad template is skipped | engine | the page falls back to `default.html` and names the skipped file and why |
| Visuals keep their rules | unit | every state draws a shape and a word; every diagram has a claim, a label and a minimum readable size; no `<script>`, `<style>` or `<foreignObject>` in any SVG; no colour or font outside `sfactory/ui`; a figure with no comparison is refused |
| Named references | unit | a bare number or hash in written text fails the check; a title with its tag passes; the same words in a code block pass |
| Fact registry | unit | every entry returns its shape or `None`; the brief imports the registry and its tests pass unchanged |
| Filling | engine | run events update the engine blocks and re-choose the file by name; an unwritten assistant block renders "not written yet, owed by …" |
| Faces agree | engine | the Desk page, the API read and `factory report show` give the same blocks for the same subject |
| Decisions | engine | nothing is pre-selected; Confirm answers once and reads back; a second answer is refused with who answered |
| Change through a flow | engine | `settings.change` (kind `reports`) previews, then opens a PR changing `.factory/reports/<name>`; no face writes the file itself; a file that fails the check is refused before the PR |
| The real thing | deploy-time | open the page for a real run; add a Markdown file from the Desk and see the page change after the merge |

## Open Questions

- [ ] The agent in the Desk (a command box that starts flows, or a chat) is a separate decision (it touches D-38) and is not in this
  design; the report page is the same either way. Recommended: decide after reports exist.
- [ ] Should a project be able to add a block (a new placeholder with its own drawing)? Recommended: not as a template file; a new
  block is one entry in `reports/blocks.py`, reviewed like code.

## Implementation Checklist

- [ ] Lift the resolver into `overlay.py` as a kind spec; register document templates; run the shared contract suite once per kind
- [ ] Move the brief's `FACTS` into `reports/facts.py` with the shared-shape contract test
- [ ] Add the report model, the state shapes and the block registry with their contract tests
- [ ] Add the visual components to `sfactory/ui` with the rules test
- [ ] Add the template kind, file-name choice, the check and the sanitiser; add the starter `default.html`
- [ ] Fill the engine blocks at run events through the thin engine activity; keep the projection current
- [ ] Add the assistant blocks at gates and the `factory:report` skill
- [ ] Add the CLI, the API reads, and the generic `settings.change` action and flow with the reports kind
- [ ] Add the Desk report page and the Reports (templates) page with the live check, preview and the pending-review state
- [ ] Document it and run the project's gate (`factory verify`)

## Acceptance Criteria

1. Open the page for a real run from the Desk, the terminal and a link; the three show the same blocks, and the Desk's is mostly diagrams.
2. Drop `failed.md` in `.factory/reports/`, commit it, and a failed run uses it; a typo in a placeholder is refused with the nearest name.
3. Add and edit a template from the Desk, from the API and from the CLI; each opens a reviewed pull request and, once merged, the next page uses it.
4. A template with a script or an external load is refused; a template that fails the check never breaks a page (the starter is used).
5. A report that names an item without its title fails the check; every state shows a shape and a word; a decision needs a confirm.
6. The starter template draws all three mockup samples, in the Desk's own look, at 390 px without sideways page scroll.
