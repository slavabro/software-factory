# #308: reporting to the principal, one layered page per piece of work, templates as configuration

**Design:** reviewed (architect and designer lenses applied). Nothing is built. Mockup: [mockup.html](mockup.html) (also published as a private page).

## In one paragraph

Everything the factory tells the principal about a piece of work lives on **one page**, filled in as the work moves, opened by
one link from the Desk, the terminal or a chat. The page has five fixed **layers** (verdict, big picture, zoom, proof,
decisions); which **template** a page uses depends on the stage (a design to approve, something failed, a question, delivered,
where it stands). Templates, the rules that pick one, and the vocabulary are **configuration**: shipped defaults, a project's
own by name, changed from the Desk, the API and the CLI, each change a reviewed pull request, like every other setting.

## The big picture (five parts, each on something that exists)

| # | Part | What it is | Built on | State |
|---|---|---|---|---|
| 1 | **The report** | One JSON per subject: its layers, their state words, decisions with options, who filled what and when | the brief (`brief.py`: JSON, terminal text, Desk) | extend |
| 2 | **Templates** | Which layers a page has, who fills each (engine or agent), guidance for the agent, the decision form | document templates (`templates.py`: factory default, project override by name, hash marker), through one shared resolver | a second kind on a parameterised resolver |
| 3 | **Rules** | Which template a subject gets: an ordered first-match list on its stage and state, ending in a mandatory default | the same TOML loading pattern as `actions.toml` (it is a different thing: that maps an action to a flow) | new |
| 4 | **Filling** | The engine writes facts at each run event; an agent writes zoom and decisions at gates; a session writes with a command | flow events, the brief's agent pass, a `factory:report` skill | new |
| 5 | **Faces and configuration** | Desk page, link, snapshot, API, CLI; every change of a template or rule is a flow run that opens a PR | Desk pages, `engine/api.py` tables, one generic settings-change flow | extend |

## Zoom

### 1. The report (data)

```json
{"subject": {"kind": "task", "key": "306", "title": "The agent sandbox fix"},
 "template": "status", "stage": "build",
 "states": [{"word": "done", "text": "Done"},
            {"word": "needs-you", "text": "Needs you: restart “Backlog page alignment”", "decision": "restart-300"}],
 "layers": [{"id": "verdict", "by": "engine", "text": "…"},
            {"id": "picture", "by": "engine", "parts": [{"name": "Process info without ps", "state": "done", "note": "…"}]},
            {"id": "zoom", "by": "agent", "sections": [{"title": "…", "rows": [["Problem", "…"], ["Change", "…"], ["Proof", "…"]]}]},
            {"id": "proof", "by": "engine", "proven": ["…"], "unproven": ["…"]},
            {"id": "decisions", "by": "agent", "asks": [{"id": "restart-300", "question": "…", "status": "open",
               "options": [{"key": "A", "label": "…", "cost": "…", "recommended": true}],
               "answer": null}]}],
 "updated": {"by": "engine", "at": "…", "after": "step Deploy"}}
```

- **Keyed by subject, not by run.** One report per subject, `<outputs>/reports/<kind>-<key>.json` (`task-306`, `session-<id>`,
  later `pr-…`). A task has several runs over its life, and a question asked in a session has none, so runs are *inputs* that
  update the subject's report, and a session is just another subject kind. The projection in the read store has the same key,
  so the Desk, the API and the CLI all ask for `(kind, key)` and get the same document. "Which run is current" is a field of the
  report (`runs`, newest first), and the engine layers describe the newest.
- **A layer is facts plus, optionally, one sentence.** The engine fills the *facts* (states, parts and their states, the step
  timeline, proof lists): deterministic and always current. A *sentence* beside them (the verdict line, the big-picture intro)
  is written by an assistant, once per head commit, and is a separate field with its own owner; until it is written the page shows
  the facts and "sentence not written yet, owed by …". So the two never share one label, and the cache works per field.
- **`states` is a list**, not one word: a subject can be done and still need you. Every chip **names its item** ("Needs you:
  restart “Backlog page alignment”", never "Needs you: 1"); `report check` refuses a count chip with no named list under it.
  When a state is `needs-you`, the verdict names the decision in one phrase and has a one-tap jump to it (the five-layer order
  stays fixed: its sameness is what makes the page scannable).
- **A decision has a status**: `open`, `answered` (by whom, when, which option), `withdrawn` ("no longer needed", when the subject
  moved on), `answered-elsewhere` (a flow or another person). Several at once are one list in a fixed order (oldest first); the
  verdict names the first.
- **State is data with its shape in it:** `{word, shape, text}`, the shape from a closed set the renderers all know (`check`,
  `diamond`, `half`, `cross`, `dashed`, plus a few spare). Shipped: `done`, `running`, `needs-you`, `failed`, `not-proven`. A
  project may add a state, choosing one of the known shapes, so a state can never be added without a shape; a contract test
  requires every state, shipped or added, to name a known shape and every renderer to draw each shape with its word. Never a colour alone.
- **A reference carries its title:** every task, PR, decision, build or run named in a layer is `{title, tag}`; the renderer
  prints the title first and the number as a tag. A written layer with a bare `#NNN` or hash fails `report check`.

### 2. Templates (configuration)

```toml
# plugins/factory/reports/failure.toml  (shipped); .factory/reports/failure.toml (a project's, wins by name)
name = "failure"
title = "Something failed"
purpose = "A step failed or was stopped: what happened, what was kept, what to do next."
[[layer]]
id = "verdict"   ; by = "engine"    ; fact = "run.state"
[[layer]]
id = "picture"   ; by = "engine"    ; fact = "run.steps"            # the timeline
[[layer]]
id = "zoom"      ; by = "agent"     ; guidance = "Say what happened, the likely cause (marked as inferred), and what was kept."
[[layer]]
id = "proof"     ; by = "engine"    ; fact = "run.proof"            # known apart from inferred
[[layer]]
id = "decisions" ; by = "agent"     ; guidance = "Options, one recommended, what each costs and what happens if nothing is done."
```

- A layer is `{id, title, by, fact | guidance, optional}`. `by = "engine"` names a **fact source** from the one registry,
  `reports/facts.py`. The brief's `FACTS` (`brief.py`) **move there in the first step** and `brief.py` becomes its first
  consumer (it imports from `reports`, never the reverse); the brief's `[review]` config (`.factory.toml`, the set of views a
  decision shows) maps to a list of fact ids and is read by the same code. Each entry returns the common shape or `None` ("not
  applicable here"), and a contract test says so before any new fact source is added (`run.state`, `run.steps`, `run.proof`,
  `tests.ci`, `code.diff`, `cost`, `design.review`, …). `by = "agent"` carries the guidance an agent step or a session is given.
- **One parameterised resolver.** `overlay.py` is lifted out of `templates.py`. It takes a *kind spec*: `{folder, suffix,
  marker format, parse}` (document templates: `templates/`, `.md`, an HTML comment marker, the Markdown reader; report
  templates: `reports/`, `.toml`, a `#` comment marker, the TOML reader). Both kinds register on it; resolution is the same
  (the factory's file, a project's file of the same name wins, an override carries the hash of the *raw* factory file it was
  copied from so a page can say the factory's moved on). The shared contract suite runs once per registered kind, so a third
  kind costs one spec and one run of it. `plugins/factory` stays standard library only (`tomllib`).
- **Layer ids are a closed set of five** (a stated constraint, checked: an unknown id is refused). A template chooses which
  appear and how they are filled; a project cannot add a layer kind, so the contract holds across projects.
- The five shipped: `status` (where it stands), `design` (a design to approve), `failure`, `question`, `delivered`.

### 3. Rules (configuration)

```toml
# .factory/reports.toml  (absent: the factory's defaults); the first rule that matches wins; the last must be the default
[[when]]  state = "failed"                  ; use = "failure"
[[when]]  waiting = "approve"  ; stage = "design"   ; use = "design"
[[when]]  waiting = "any"                   ; use = "question"
[[when]]  stage = "live"                    ; use = "delivered"
[[when]]  default = true                    ; use = "status"
```

A rule matches on facts the engine already has (the run's state, the step it waits at, its stage). A subject's template is
re-chosen when its state changes, so a page becomes the failure page when it fails. `factory report check` requires exactly one
`default` rule, last, and nothing after it (so every state reaches a template), flags a rule naming a template that does not
exist, and flags a rule an earlier one always hides. This is its own small matcher in `reports/rules.py`; it shares only the
TOML-loading pattern with `actions.toml`, which maps an action to a flow and is a different thing.

### 4. Filling the page

| Layer kind | Who | When |
|---|---|---|
| `by = "engine"` | the engine, from the run record and the project's checks | every step end, every state change; deterministic and free |
| `by = "agent"` at a gate | the agent step that already writes the brief's summary, now given the template's guidance | when a run starts waiting for a person, once per head commit (cached, as the brief's agent pass is) |
| `by = "agent"` outside a run | a session (a person's agent) with the `factory:report` skill: `factory report write SUBJECT --layer zoom --file f.md` and `factory report ask SUBJECT --question …` | any time |

**Layering.** The report model, the fact functions, the template and rule readers, the renderers and the layer writers are pure
code in `plugins/factory/sfactory/reports/` (standard library only). The engine adds one thin piece: an activity, run by the
flow workflow at every step end and state change (the step that already writes the brief), which calls those functions with the
run record and writes the subject's report and its projection. No report logic lives in `engine/`; the "faces agree" and
"filling" tests depend on that split.

The skill is the one owner of how to write a layer (plain words, named items, proven apart from unproven, decisions with
options); it points at the template files and `factory report check` for the rules and restates neither (CLAUDE.md rule 4),
and skills elsewhere point at it. A page never shows a layer no one has filled: it says "not written yet" with who owes it.

### 5. Faces and changing the configuration

| Face | Read | Change a template or a binding |
|---|---|---|
| **Desk** | `/report?subject=…` (live), a report list in the Inbox and on each task; each report's footer has "Change this template" | **Reports settings** page (specified below) |
| **API** | `GET /projects/{p}/reports/{subject}`, `…/report-templates`, `…/report-rules` | the generic action `settings.change` with kind `reports` (checked, previewed, then run as a flow) |
| **CLI** | `factory report show|link SUBJECT` | `factory report template list|show|override|new NAME [--pr]`, `factory report rules show|set`, `factory report check` |
| **Snapshot** | `factory report snapshot SUBJECT` publishes a private shareable page of the current report | a snapshot is a copy; the Desk page stays the source |

**Why a settings page and not editing in place:** a template applies to many reports, so no single report is the right place;
each report's footer links to its template, so the page shows where it came from.

#### The Reports settings page (mockup tab "Change a template")

- **Layout.** At desk width, three columns: templates, the chosen template's layers and rules, and a live preview with sample data.
  At phone width one column in that order, the preview last, collapsed to a heading with the count of problems.
- **Templates list.** Each row: the name, and in words either "Factory's version" or "Your project's version", and, for an
  override whose factory file changed, "The factory's version has changed since you copied it" with a button "See what changed".
- **Layers.** The five ids are a closed set: "Add a layer" offers only the ones not yet used, `verdict` cannot be removed, and
  there are never two of one id. Each layer row has **Move up** and **Move down** buttons (44 px, a word each; no drag), a
  "Filled by" choice (automatic / written by an assistant), then either a **fact picker** from the registry or a **guidance** text
  area. Each row says in words what it will show.
- **Rules.** An ordered list with the same move buttons. The default rule is shown last, fixed, labelled "Used when nothing above
  matches"; the page cannot delete it or put anything below it. A check error appears on its row, by name, in words ("Rule 3 uses
  the template “Quick look”, which does not exist").
- **A draft, then one review.** Edits make a draft; each change is marked **new**, **moved** or **changed**, with **Undo** per
  change. A bar shows "3 changes" and one button, "Review and open a pull request", which shows every before → after and what
  will change for new pages. Nothing is written until then.
- **After Save.** The page shows "Change waiting for review" with the pull request's title as a link; the running configuration is
  still the old one and the page says so. When it merges, the page says "In use".
- **Same thing from the CLI and API:** the same draft, the same checks, the same PR.

#### States every report page and the settings page handle

| State | What the page shows |
|---|---|
| No report yet for a subject that exists | "Nothing has run yet", the next step, who starts it |
| Subject does not exist | "No task with that key", with a link to the Backlog |
| Engine layers refreshing, or the projection is old | the age ("updated 41 minutes ago"), and a notice when the engine has not refreshed it |
| An agent layer not written | "Not written yet, owed by the review step", the facts still shown |
| The agent step that writes a layer failed | "The assistant could not write this: <reason>", with Try again |
| A decision answered by someone else or a flow | the answer, who gave it and when; the buttons are gone |
| Several decisions | one list, oldest first; the verdict names the first |
| A very long zoom, step list or proof list | the count first (“14 steps”), the rest folded |
| The template changed while the page was open | a line "This page's layout changed. Reload." |

**What it looks like.** The renderers use `sfactory/ui` (tokens, formatters, components); the five state shapes and their colours are
added there, once, and a test (`tests/test_design_system.py` style) holds that nothing in `reports/` writes a colour, a font or
a number format of its own. The mockup is read as **layout only**. Durations state their usual ("40 minutes, usually 6") and call
out a notably slower one with a sign and a word. **The terminal** renders the same layers as text: every state is its shape
glyph and its word at a fixed width, the title comes before the tag, and no colour is assumed (mockup tab "In the terminal").
The **snapshot** page uses the same tokens in light and dark.

**A decision is confirmed before it acts.** Nothing is selected for you; "recommended" is a word on an option. Picking an option
shows what it will do and what it costs ("Start “Backlog page alignment” now? About an hour."), with Confirm and Cancel; after
Confirm the page reads back "Answered: A, by you, 10:42". Options are a radio group.

Every change is a flow run (CLAUDE.md rule 9): the face checks and previews, then starts the flow. There is **one generic
action, `settings.change`, and one flow that opens the PR**, parameterised by the file and its *kind* (a kind brings its own
validator and preview: reports first). Today `tasks-settings` calls `publish_change` from the face directly, which is rule 9 met
for neither setting the same way; moving it onto the generic action is a **named follow-up task**, not part of this change
(filed as the task "Move the Tasks settings page onto the generic settings-change action"), and from then on a new settings page costs one kind, not a new action and flow. The
form-to-TOML code lives in `plugins/factory` (it writes through `tomledit.py`, not a second writer), so the Desk and the CLI
share it and each face only translates. A project's templates are repo content and land with the code (D-40).

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/overlay.py` | Create | The shared resolver: factory dir, project dir, name, override marker with hash; `available`, `resolve`, `override_text` |
| 2 | `plugins/factory/sfactory/templates.py` | Modify | Registers as a kind on `overlay` (no behaviour change; its tests run through the shared suite) |
| 3 | `plugins/factory/sfactory/reports/` (`model.py`, `layout.py`, `rules.py`, `facts.py`, `render.py`, `write.py`, `check.py`) | Create | Report model and states; the template kind on `overlay` (`layout.py`, not `templates.py`, so no wrong import); rule matching; the one fact registry; text and HTML renderers; layer writers; the checks |
| 4 | `plugins/factory/reports/{status,design,failure,question,delivered}.toml`, `plugins/factory/reports.toml` | Create | The shipped templates and default rules |
| 5 | `plugins/factory/sfactory/brief.py` | Modify | `FACTS` move to `reports/facts.py`; the brief imports them; `[review]` maps to fact ids |
| 6 | `plugins/factory/sfactory/cli.py`, `home/bin/factory` | Modify | `factory report …` |
| 7 | `plugins/factory/skills/report/SKILL.md` | Create | How to write a layer and a decision; the one owner |
| 8 | `plugins/factory/sdlc/catalog.toml`, `plugins/factory/sdlc/flows/settings-change.json`, `plugins/factory/sfactory/settings_kinds.py` | Create/Modify | The generic action `settings.change` and its flow (check, preview, open the PR); the kind registry, reports first |
| 9 | `engine/engine/api.py`, `engine/engine/reports.py`, `engine/engine/activities/reports.py`, `engine/engine/workflows/flow.py` | Create/Modify | Read and action tables; the projection; the thin activity the flow workflow calls at step end and state change (it calls the pure code and writes the report and projection) |
| 10 | `engine/engine/desk/report_pages.py`, `engine/engine/desk/server.py` | Create/Modify | The report page, the settings page, links in Inbox and Backlog |
| 11 | `docs/designs/308-…/mockup.html` | Create | This design's mockup (done) |
| 12 | tests | Create/Modify | Below |
| 13 | `docs/factory-sdlc.md`, `docs/BACKLOG.md` | Modify | Reports documented; a decision row |

## Tests

Tiers: unit (`tests/`), engine (`engine/tests/`). No model call in CI.

| Criterion | Test | Asserts |
|---|---|---|
| Templates are data | unit | every shipped template parses; a project file of the same name wins; an override carries the hash and says when the factory's moved; a template with a duplicate layer id, an unknown `by` or an unknown fact source is refused by name |
| Resolver is shared | unit | the document-templates tests pass unchanged on `overlay`; the report kind passes the same contract |
| Rules | unit | first rule wins; exactly one default, last; every state in the vocabulary reaches a template with the shipped rules; a rule naming a missing template, and a rule an earlier one always hides, are reported by name |
| State has a shape | unit | every state in the vocabulary renders with a shape and a word in text and HTML; adding a state without a shape fails |
| Named references | unit | a layer with a bare number or hash fails `report check`; a reference with its title passes; the same words in a code block pass |
| Filling | engine | a run's events (a step ends, a step fails, a run waits) update the engine layers and re-choose the template; an agent layer left unwritten renders "not written yet, owed by …" |
| Faces agree | engine | the Desk page, the API read and `factory report show` give the same layers for the same subject |
| Configuration through a flow | engine | `settings.change` (kind `reports`) previews, then opens a PR changing `.factory/reports/<name>.toml`; no face writes the file itself; an invalid template is refused before the PR |
| The real thing | deploy-time | open the page for a real run on the Desk and change a template from the page |

## Open Questions

- [ ] The agent in the Desk (a command box that starts flows, or a chat) is a separate decision (it touches D-38) and is not in
  this design; the report page is the same either way. Recommended: decide it after the reports exist.

## Implementation Checklist

- [ ] Lift the resolver into `overlay.py` as a parameterised kind spec; register document templates on it; run the shared contract suite once per kind
- [ ] Add the report model, the closed state vocabulary and the renderers, with their contract tests
- [ ] Add the report template kind and the five shipped templates, with the template contract tests
- [ ] Move the brief's `FACTS` into `reports/facts.py` with the shared-shape contract test; the brief imports them
- [ ] Add bindings and `factory report check` (bare references, reachable rules)
- [ ] Fill the engine layers at run events and re-choose the template; keep the projection current
- [ ] Add the agent layers at gates, with the template's guidance, and the `factory:report` skill
- [ ] Add the CLI, the API reads, the generic `settings.change` action and flow with the reports kind, and file the follow-up to move `tasks-settings` onto it
- [ ] Add the Desk report page, the Reports settings page (draft, review, pending state) and the links; add the shapes to `sfactory/ui`
- [ ] Document it and run the project's gate (`factory verify`)

## Acceptance Criteria

1. Open the page for a real run from the Desk, the terminal and a link; the three show the same layers.
2. A failed run opens the failure template with a timeline, what was kept and options with a recommendation; a run waiting for a
   design opens the design template.
3. Change a template (add a layer, edit its guidance) and a rule from the Desk, from the API and from the CLI; each opens a
   reviewed PR and, once merged, the next page uses it.
4. A report that names an item without its title fails the check; every state shows a shape and a word.
5. The five shipped templates match the mockup's layout, in the Desk's own look.
6. The settings page works at phone width: reorder with the buttons, see each change marked, undo one, review before → after, open the pull request, and see "Change waiting for review".
7. A decision never acts on a single tap, and a stale or unwritten layer says so in words.
