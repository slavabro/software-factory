# #308: reporting to the principal, one visual page per piece of work, a template is one file

**Design:** v4, reviewed twice (architect and designer lenses, on v1 and on v2), then simplified at the principal's request; for approval. The v4 changes (short starter, free language, fold, ask for more) are not re-reviewed yet. Nothing is built.
Mockup: [mockup.html](mockup.html), also a private page.

## In one paragraph

Everything the factory tells the principal about a piece of work lives on **one page**, filled in as the work moves, opened by
one link from the Desk, the terminal or a chat. The page is **short on purpose**: a finding, a few plain sentences, and the decision, then everything else behind one line each
that opens when needed (the stage rail, the mechanism, the steps against time with their usual, proof as bars), and a box to ask for
more, in your own words. A **template is one HTML or
Markdown file** with a few placeholders; dropping a file in the project's reports folder (or adding it from the Desk, the API or
the CLI, each a reviewed pull request) is all it takes to add or change one. The factory ships one starter template; which file a
piece of work gets is decided by **file name**. A template lays out; it never decides what the principal sees: the open decision,
the stale notice and the verdict line are drawn by the page, whatever the file says.

## The big picture

| # | Part | What it is | Built on |
|---|---|---|---|
| 1 | **The report** | One JSON per subject: facts the engine fills, text an assistant writes, decisions with options | the brief (`brief.py`) |
| 2 | **Template files** | `default.html`, `failed.md`, … with placeholders; a project's beats the factory's by name | the document-templates resolver, shared |
| 3 | **Blocks and renderers** | Each placeholder is a block: it checks its data, draws itself (HTML/CSS; one SVG diagram), draws its terminal text | `sfactory/ui` (tokens, components) |
| 4 | **Filling** | The engine writes facts at each run event; an assistant writes the explanation at gates; a session writes with a command | flow events, the brief's agent pass |
| 5 | **Faces and changing** | Desk page, link, terminal, snapshot, API, CLI; every change of a template is a flow run that opens a PR | Desk pages, API tables, one generic settings-change flow |

## Zoom

### 1. The report (data)

One report per **subject** (`task-306`, `session-<id>`, later `pr-…`). **The file is the source:** `<outputs>/reports/<kind>-<key>.json`.
The read store holds a projection of it under the same key, which the engine activity rewrites after every change to the file (a CLI
`write` updates the file, then the projection follows), so the Desk, the API and the CLI ask for `(kind, key)` and get one document.
Runs are inputs that update it (`runs`, newest first). Every block is optional (a block with nothing to show is absent):

| Block | Content | Filled by |
|---|---|---|
| `finding` | the title sentence | an assistant, once per head commit |
| `figures` | up to four `{label, value, note, compare?}`; a **numeric figure must carry `compare {kind: before\|usual\|target\|share, value}`**, the check refuses it without | the engine |
| `states` | a list of `{word, shape, text}`; every text **names its item** | the engine |
| `stages` | the stages, where the work is, whether it failed there and at which step | the engine |
| `parts` | `{claim, nodes[{name, note, state, role: change\|outcome, col, row}], edges[{from, to, label}]}`: the mechanism | an assistant, from the design |
| `timeline` | `{claim, rows[{step, start, duration, usual \| null, flag}]}`; `usual` is the median of earlier runs and the block says how many; null reads "no usual yet" | the engine |
| `proof` | `bars[{label, ok, bad, total, note}]`, `facts[]`, `unknown[]` | the engine; an assistant for `unknown` |
| `decisions` | `asks[{id, question, status, options[{key, label, time, reversible, effect, careful?, later?, recommended}], answer}]`; every ask also offers **"Something else"**, answered in the principal's own words (`answer.words`), which an assistant reads and acts on or asks back | an assistant |
| `details` | key/value pairs for the folded "Technical details" | the engine |
| `words` | **free language**: a few plain sentences, no format (plain text with paragraphs and `-` lists) | an assistant; asked to reword at any time |
| `extra:<key>` | a block added **because the principal asked** (see "Ask for more"), any registered block kind, shown under "More you asked for" | an assistant |
| `write:<key>` | text an assistant writes into a `{{ write key "…" }}` spot, **keyed by a stable key**, so rewording the instructions never orphans it | an assistant |

- **`unknown[]` can never hold a measured failure** (the check refuses a number there): not known means no one has looked; a known
  failure is the bad part of a bar, with its count in words.
- **State is data with its shape in it** (`{word, shape, text}`), one shape set drawn once in `sfactory/ui` and used by the rail, the
  diagram nodes and the chips: `check`, `diamond`, `half`, `cross`, `dashed`, plus `slow` (a triangle) for a slow step that did not
  fail. Shipped words: `done`, `running`, `needs-you`, `failed`, `not-proven`. A project may add a word with an existing shape. Never
  a colour alone (blue and purple are close for this reader: the shape and the word always carry it).
- **A decision has a status**: `open`, `answered` (which option by name, who, when), `left-open` ("not now"), `withdrawn`,
  `answered-elsewhere`. Several are one list, oldest first; the verdict line names the first.
- **References carry their title**: any task, PR, decision or build named in text is `{title, tag}`; the number is a trailing tag.
  `report check` refuses a bare `#NNN` or hash in written text, and a count chip with no named list beside it.
- **One name for one place:** the stage is "Build" and the step is "Complete"; the rail says "failed here: step Complete", the figure
  says "Stopped at Complete (a step of the Build stage)".

### 2. A template is one file

`default.html`, the starter, short on purpose (say it, decide, open what you need):

```html
<main class="report">
  <h1>{{ finding }}</h1>
  {{ words }}                              <!-- a few plain sentences, free language -->
  {{ decisions "Your decision" }}          <!-- option cards, and "Something else" in your own words -->

  {{ stages "Where it is" fold }}          <!-- fold: one line to read, opens for the rest -->
  {{ parts "How it works" fold }}          <!-- draws nothing, heading included, when there are no parts -->
  {{ timeline "Where the time went" fold }}
  {{ proof "Proof" fold }}
  {{ details }}
  {{ ask }}                                <!-- ask for more, in your own words -->
</main>
```

- **`fold`** after a block's heading shows one line (the block's own summary, computed from its data: "Build · failed here (step Complete)",
  "Complete took 40 minutes ▲ usually 6", "439 of 439 pass · 2 not known") and opens for the rest. A block spec therefore also carries a
  `summary`. The summaries carry the numbers and their comparison, so the starter needs no figures strip (the `figures` block still
  exists for a template that wants one). The decision sits right under the plain words, so on a phone it is on the first screen.
- **Free language, two ways:** `{{ words }}` is the factory's few sentences and any template can add `{{ write key "…" }}` spots; and
  the principal answers in their own words through **"Something else"** on every decision.
- **Ask for more:** `{{ ask }}` is a box with a few suggested questions ("Show me the code change", "Why did this happen?", "What
  would it cost?") and free text. It starts the action `report.ask` (a flow); an assistant answers by adding an `extra:<key>` block
  (any registered block kind, or plain words) that appears under "More you asked for", so the page grows only when the principal wants
  more data, and stays simple to decide from until then.
- **A placeholder carries its own heading** and draws it only when the block has something to show, so there are no empty headings and
  one file serves every stage. `{{ write what-happened "instructions" }}` marks a spot an assistant writes into; the key is
  required, unique in the file and stable.
- **Chrome the template cannot remove:** breadcrumbs, the updated and stale notice, the **verdict line** ("1 decision waits for you:
  <question> <link>"), any **open decision** (drawn above the template if the file omits `{{ decisions }}`), and the footer naming
  the file that drew the page. A file that omits a block is fine; it cannot hide what needs the principal.
- **What a template can do is exactly what an allowlist says.** The honest promise: *a template is an allowlisted layout, and the
  Desk's CSP is the second wall.* The parser (`html.parser`, standard library) accepts layout tags (headings, paragraphs, lists,
  `section`, `div`, `span`, `a`, `table`, `figure`, `code`, `details`), a published set of `class` names, no `id`, and `href` only to
  a relative or `https` target; anything not listed is **refused**, never "removed on use": `script`, `style`, `link`, `iframe`,
  `object`, `embed`, `svg`, `form`, `meta`, any `on…` or other unlisted attribute, `javascript:` and `data:` links. Markdown is
  rendered to HTML and then passes through the same allowlist, so raw HTML and `[x](javascript:…)` in a `.md` file are refused too:
  **one path, one check**.
- **Placeholders only insert, in one pass, into element content.** Substitution runs once over the template, so data containing
  `{{ details }}` is never expanded; the check refuses a placeholder inside a tag, an attribute, a comment, a `script` or a `style`.
  Every block **escapes** engine and assistant text; assistant text is plain text with paragraphs and `-` lists, nothing else. A
  contract test feeds `<script>`, `"><img onerror>` and `{{ details }}` into every field of every block.
- **One function is the check, the loader and the preview.** It runs at render time (cached by the file's hash), in the editor's live
  preview and in `factory verify`, because a file dropped in and committed never passes through the flow's pre-PR check. A file
  that fails is **never used**: the page falls back to the factory's starter and names the skipped file and why.
- **Which file:** by name, first match wins: the subject's state (`failed`), then its stage (`design`), then `default`. The stem decides:
  a project's file beats the factory's of the same stem, and within one layer `.html` comes before `.md`. A name found in both the
  state and the stage vocabulary is refused; a file named like neither is flagged with the nearest name ("no state or stage called
  `faild`; did you mean `failed`?"). The choice logic lives in `reports/layout.py`; `overlay.py` only resolves a name to a file.
- **Where the files live:** `<sdlc dir>/reports/` (the project's SDLC folder from `.factory.toml [sdlc] dir`, as templates do), a project's own or an override that starts with the
  factory file's hash marker as an HTML comment; the parser reads the marker before the doctype or `<main>` (tested).
- **Why both formats:** Markdown is the quick path (text in the Desk's look); HTML is the full-layout path. They share the one
  allowlist and the one check, so two formats cost one safety path.
- **Adding a placeholder** is **one registry entry** that is a *spec*: its data schema validator, who fills it, its HTML renderer, its
  terminal-text renderer, its empty rule and its sample data. `text.py` and the contract tests are generated from the registry, so a
  block missing a face fails at import. No template changes.

### 3. The page: diagrams as real text

Each block is a component in `sfactory/ui` returning HTML as text (standard library only), from the Desk's tokens. **Diagrams are HTML
and CSS, so their text is real text at real size**, and shrink to nothing on no screen:

- the stage rail: a row on a desk, a vertical list on a phone, each stage a shape plus a word ("done", "you are here", "failed here: step
  Complete", "next");
- the timeline: one row per step, a bar on a time axis, a tick for the step's usual, a pattern and `▲ slower than usual (6)` on a slow
  one, "no usual yet" when there is none, the label above the bar on a phone;
- proof: known as solid bars (and a table row where a bar would be 100% of nothing), not known as dashed chips;
- option cards and the figures strip (label above, figure in the serif, a typed comparison beneath).

**The parts diagram is the one SVG:** boxes with a shape and word state and a role (the outcome has its own shape), arrows with labels
that fit their gap (a contract test measures label width against the gap), one claim that **describes its arrows**. It has a second,
vertical layout for a phone with labelled down-arrows (not a shrunken desk layout), a `<title>` and `<desc>` listing every node and
arrow, its own `<defs>` with unique ids (so a snapshot or a single-block render keeps its arrowheads), and no `<script>`, `<style>` or
`<foreignObject>`. Anything that must scroll sideways is focusable and says so.

**Rules every component keeps** (one contract test): a shape and a word for every state; a figure states its comparison; text never
below 12 px; tap targets 44 px; both themes from the same tokens; no colour, font or number format outside `sfactory/ui`.

**A decision never acts on one tap.** Nothing is selected for you; "recommended" is a word on an option. Picking shows what it will do
and cost; **Confirm: Start it now** (the option named, not a letter) answers; the page reads back "Answered: Start it now, by you,
10:42" and offers **Undo** while the option is still reversible. **"Not now"** leaves the question open and says so. An option that
skips a safeguard carries a distinct shape and the word "careful: skips a review". Options are a radio group with arrow-key
movement; Confirm takes focus and the read-back is a live region.

**The terminal** prints the same data as plain text, no template: a shape glyph and its word at a fixed width, the title before the tag,
no colour assumed. The **snapshot** is the Desk page rendered to one file with an embedded CSP `<meta>` (it leaves the Desk and its
headers), built only from templates that passed the check, with the same tokens in light and dark.

### 4. Filling the page

| Block kind | Who | When |
|---|---|---|
| engine blocks (`figures`, `states`, `stages`, `timeline`, `proof` bars, `details`) | the engine, from the run record and the project's checks | every step end and state change; deterministic and free |
| assistant blocks (`finding`, `parts`, `decisions`, `unknown`, `write` spots) | the agent step that already writes the brief's summary, given the template's instructions | when a run starts waiting for a person, once per head commit (cached) |
| assistant blocks outside a run | a session with the `factory:report` skill: `factory report write SUBJECT --block parts --file f.json`, `factory report ask SUBJECT …` | any time |

**Rule 9 for writes and answers.** The report file is a *kept output*, like the brief, not factory state: a session writing a block is
writing its own output, not changing a project. **Answering a decision is a state change**, so it has an action: `report.answer`, which
for a subject with a waiting run signals that run through the existing run-answer path (`factory engine flow answer`), and for a
session's ask records the answer and starts the flow bound to it. The face checks and previews, then starts the flow.

**Layering.** The model, the blocks, the template resolver and check, the renderers and the writers are pure code in
`plugins/factory/sfactory/reports/` (standard library only). The engine adds one thin activity, run by the flow workflow at every step
end and state change (the step that already writes the brief): it calls those functions with the run record and writes the report and
its projection. No report logic lives in `engine/`.

### 5. Faces, and changing a template

| Face | Read | Add or change a template |
|---|---|---|
| **Desk** | `/report?subject=…` (live); links in the Inbox and on each task; each page's footer: "Change this template" | **Reports** page: the files with their source ("Factory's version" / "Your project's version"), an editor (16 px text) with the live check and a preview **drawn with the real blocks** on a chosen sample, "Open the pull request", then "Change waiting for review" |
| **API** | `GET /projects/{p}/reports/{subject}`, `…/report-templates` | `PUT /projects/{p}/report-templates/{name}` through the generic action `settings.change` (checked, previewed, then a flow) |
| **CLI** | `factory report show|link SUBJECT` | `factory report template list|show|add FILE|edit NAME|override NAME|check [FILE]` |
| **Files** | the repo | drop a file in `<sdlc dir>/reports/` and commit it: picked up by name, checked at render |

Every change is a flow run (CLAUDE.md rule 9): the face checks and previews, then starts the flow, which opens the pull request (a
project's templates are repo content and land with the code, D-14, D-40). There is **one generic `settings.change` action and one
flow**, parameterised by file and kind (reports first; a kind brings its validator and preview). `tasks-settings` still calls
`publish_change` from the face; moving it is the follow-up task "Move the Tasks settings page onto the generic settings-change
action". Per-change undo is **dropped on purpose**: a template is a file, and the pull request's diff is the before and after.

**States the pages handle** (every one is drawn in the mockup's "Every other state" sample)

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
| A template that fails the check is the one in use | the factory's starter is used; the skipped file and why are named |

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/overlay.py` | Create | The shared resolver as a kind spec `{folder, suffixes, marker format, parse}`: name to file, project before factory, marker; document templates and report templates register; the contract suite runs once per kind; the hash is over the raw file text |
| 2 | `plugins/factory/sfactory/templates.py` | Modify | Registers as a kind on `overlay` (no behaviour change; its tests run through the shared suite) |
| 3 | `plugins/factory/sfactory/reports/` (`model.py`, `blocks.py`, `layout.py`, `allow.py`, `facts.py`, `check.py`, `write.py`, `text.py`) | Create | Model and states; the block registry (a spec per block); file-name choice; the allowlist parser and sanitiser, one function with the check; the one fact registry; layer writers; terminal text generated from the registry |
| 4 | `plugins/factory/sfactory/ui/` (report components, state shapes) | Modify | Stage rail, timeline, proof bars, option cards, figures strip, the parts SVG with both layouts; the shapes and their colours, once |
| 5 | `plugins/factory/reports/default.html` | Create | The starter template |
| 6 | `plugins/factory/sfactory/brief.py` | Modify | `FACTS` move to `reports/facts.py` (one registry); the brief imports them; its `[review]` config names block ids from the registry |
| 7 | `plugins/factory/sfactory/cli.py`, `home/bin/factory` | Modify | `factory report …` |
| 8 | `plugins/factory/skills/report/SKILL.md` | Create | How to write a block and a decision; points at the template files and `report check`, restates neither |
| 9 | `plugins/factory/sdlc/catalog.toml`, `plugins/factory/sdlc/flows/settings-change.json`, `plugins/factory/sfactory/settings_kinds.py` | Create/Modify | The generic action and flow; the kind registry, reports first; the action `report.answer` |
| 10 | `engine/engine/api.py`, `engine/engine/reports.py`, `engine/engine/activities/reports.py`, `engine/engine/workflows/flow.py` | Create/Modify | Read and action tables; the projection; the thin activity |
| 11 | `engine/engine/desk/report_pages.py`, `engine/engine/desk/server.py` | Create/Modify | The report page, the Reports page, the snapshot with its CSP meta; links |
| 12 | tests | Create/Modify | Below |
| 13 | `docs/factory-sdlc.md`, `docs/BACKLOG.md` | Modify | Reports documented; a decision row |

## Tests

Tiers: unit (`tests/`), engine (`engine/tests/`). No model call in CI.

| Criterion | Test | Asserts |
|---|---|---|
| One file is a template | unit | project before factory by stem; `.html` before `.md`; the choice: state, then stage, then default; a state/stage name collision is refused; a stray name is flagged with the nearest; an override carries the factory file's hash and says when it moved; the marker is read before a doctype |
| Resolver is shared | unit | the document-templates tests pass unchanged through `overlay`; the shared suite runs once per kind |
| Placeholders only insert | unit | an unknown placeholder is refused with the nearest name; substitution is one pass (data holding `{{ details }}` stays text); a placeholder in an attribute, comment, `script` or `style` is refused; a block with nothing draws nothing, heading included; `write` keys are required, unique and stable |
| The allowlist | unit | every refused tag, attribute and link scheme listed above fails the check and the render; the same through Markdown (raw HTML, `javascript:` links); a file that fails is never used |
| Escaping | unit | `<script>`, `"><img onerror>` and `{{ details }}` fed into every field of every block come out as text |
| A bad template is skipped | engine | the page falls back to the starter and names the skipped file and why; an open decision is drawn even when the file omits `{{ decisions }}` |
| Visuals keep their rules | unit | every state draws a shape and a word; text at least 12 px; every diagram has a claim, a label and a description; the parts diagram's labels fit their gaps and it has both layouts and its own defs; no `<script>`, `<style>`, `<foreignObject>`; no colour or font outside `sfactory/ui`; a numeric figure without `compare` is refused; a number in `unknown[]` is refused |
| Named references | unit | a bare number or hash in written text fails the check; a title with its tag passes; the same words in a code block pass |
| Fact registry | unit | every entry returns its shape or `None`; the brief imports it and its tests pass unchanged; a block missing a face fails at import |
| Filling | engine | run events update the engine blocks and re-choose the file by name; the file is the source and the projection follows a CLI `write`; an unwritten assistant block renders "not written yet, owed by …" |
| Faces agree | engine | the Desk page, the API read and `factory report show` give the same blocks for the same subject |
| Fold, words, ask | unit, engine | `fold` renders one summary line from the block's data and the full block inside; a block's summary names its comparison; `words` is escaped plain text; `report.ask` starts a flow and an `extra:` block appears under "More you asked for"; "Something else" records `answer.words` and is read back in the principal's words |
| Decisions | engine | nothing is pre-selected; Confirm answers once, reads back the option by name; Undo within its window; "Not now" leaves it open; a second answer is refused with who answered; `report.answer` signals the waiting run |
| Change through a flow | engine | `settings.change` (kind `reports`) previews, then opens a PR changing `<sdlc dir>/reports/<name>`; no face writes the file itself; a file that fails the check is refused before the PR |
| The real thing | deploy-time | open the page for a real run; add a Markdown file from the Desk, open it on a phone, see the page change after the merge |

## Open Questions

- [ ] The agent in the Desk (a command box that starts flows, or a chat) is a separate decision (it touches D-38); the report page is
  the same either way. Recommended: decide after reports exist.
- [ ] Should a template choose differently by subject kind (a session versus a task)? Recommended: not now; a name prefix
  (`session-default`) can be added later without changing anything above.
- [ ] Should a project be able to add a block? Recommended: no as a template file; a block is one registry entry, reviewed like code.

## Implementation Checklist

- [ ] Lift the resolver into `overlay.py` as a kind spec; register document templates; run the shared suite once per kind
- [ ] Move the brief's `FACTS` into `reports/facts.py` with the shared-shape contract test
- [ ] Add the report model, the state shapes and the block registry (a spec per block) with their contract tests
- [ ] Add the allowlist parser and the check as one function, with the escaping and one-pass substitution tests
- [ ] Add the visual components to `sfactory/ui` with the rules test
- [ ] Add the template kind, file-name choice, the check; add the starter `default.html`
- [ ] Fill the engine blocks at run events through the thin engine activity; keep the projection current
- [ ] Add the assistant blocks at gates and the `factory:report` skill
- [ ] Add the CLI, the API reads, the generic `settings.change` action and flow with the reports kind, and `report.answer`
- [ ] Add the Desk report page and Reports page (live check, real-block preview, pending-review state) and the snapshot
- [ ] Document it and run the project's gate (`factory verify`)

## Acceptance Criteria

1. Open the page for a real run from the Desk, the terminal and a link; the three show the same blocks, and the Desk's is mostly diagrams.
2. Drop `failed.md` in the reports folder, commit it, and a failed run uses it; a typo in a placeholder or a file name is flagged with the nearest name.
3. Add and edit a template from the Desk, from the API and from the CLI; each opens a reviewed pull request and, once merged, the next page uses it.
4. A template with a script, a form, an outside load or a `javascript:` link is refused, in HTML and in Markdown; a template that fails the check never breaks a page.
5. A report that names an item without its title fails the check; every state shows a shape and a word; a decision needs a confirm; an open decision is always visible.
6. The starter's decision is on the first screen at 390 px, and every other block is one line until opened; it draws all mockup samples, in the Desk's own look, at 390 px with no sideways page scroll, diagram text at least 12 px.
7. The Reports page works at 390 px: edit, see the live check and the preview, open the pull request, see "Change waiting for review".
