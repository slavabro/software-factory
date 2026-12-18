# #308: reporting to the principal, one page per piece of work, a template is one HTML file

**Amended by #368 (2026-12-18):** only the engine writes the report. The assistant's blocks (`finding`, `words`, `context`, `parts`, `unknown`, `decisions`, `extra`), the principal's answers and questions, the bare-reference and unknown checks, `factory report write` and the frame's door for answers were removed; what the principal reads before a decision is now `brief.md`, a document a step makes (skill `report`). The sections below that describe them are kept as the record of the first design; the contract that stands is `plugins/factory/sfactory/reports/model.py` and `docs/factory-sdlc.md`.

**Design:** v5, simplified at the principal's steer (a template is just an HTML file; flexible, nice, structured). Built so far in two
pull requests: **part 1** (the foundation and the commands) and **part 2a** (the engine keeps reports current, the Desk page, the links).
Mockup: [mockup.html](mockup.html); the starter template is `plugins/factory/reports/default.html`.

## In one paragraph

Everything the factory tells the principal about a piece of work lives on **one page**, filled in as the work moves. The page is
drawn by a **template: one self-contained HTML file** with its own style and script, which reads the report as `window.REPORT`.
The factory owns three things only: the **data** (a JSON report per piece of work, with a checked contract and rules for who may
write which part), the **choice of file** (by name: state, then stage, then `default`), and the **box** the template runs in (a
locked frame). A different design, or a different stage, is a different file; nothing else is extended.

## The big picture

| Part | Owner | Where |
|---|---|---|
| **The report** (the engine's facts: data contract, checks, the one writer) | the factory | `sfactory/reports/model.py` |
| **The template** (every pixel, every diagram, its own script) | a file | `plugins/factory/reports/*.html`; a project's `<sdlc dir>/reports/*.html` wins by name |
| **Which file** (state, then stage, then `default`; the lint) | the factory | `reports/layout.py`, on the shared resolver `overlay.py` |
| **The box** (host document, locked frame, the one door out) | the factory | `reports/page.py` |
| **The faces** (terminal text; page file; later Desk, API) | the factory | `reports/text.py`, `reports/cli.py`; PR 2 |

## Zoom

### The data contract

One JSON per subject (`<outputs>/reports/<project>/<kind>-<key>.json`), the source, written **only by the engine** (`fill.refresh`, after every
change to a run). Blocks, each optional: `states`, `stages`, `timeline` (each step against its usual), `proof`, `details`, `runs`.

- **One writer:** `set_blocks` replaces blocks atomically under a per-report lock; a change that breaks the contract writes nothing.
- **A projection:** a report is rebuilt from the run record, so a file of another schema is not read and the next refresh replaces it.
- **State words are the factory's one vocabulary** (`sfactory/status.py`): every state arrives at a template with its shape and word.
- **Checks that keep the page honest:** a state is a word the factory has a shape for; a missing usual is `null`, never 0; sizes are limited.
- **What was here first** (agent-written blocks with an owner table, a context block, answered decisions, "ask for more") was removed by
  #368: it cost the principal minutes before each approval for a page that repeated the design, its review and the mockup.

### A template is one file

A complete HTML page that draws itself from `window.REPORT` and cannot talk to the page around it. The starter is short on purpose: the
title and states, and one line each until opened (stage rail, timeline with each step's usual, proof bars, technical details). A template may draw
anything and use any style. Copy it, change it, name it `failed.html` or `design.html`: it is used for that state or stage.

- **Which file:** the report's most urgent state, then its stage, then `default`; a project's file of the same name beats the
  factory's; a name that matches no state or stage is flagged with the nearest one (`faild` → `failed`).
- **The lint** is for the author, not the wall: it names what the box would refuse anyway (a form, a frame, an address to load from,
  a network call, storage, a way out), and a file that fails is **never used**: the starter draws the page and the page says which
  file it skipped.

### The box

A host document the factory owns, with the template in `<iframe sandbox="allow-scripts" srcdoc>`: no network (`default-src 'none'`),
no storage, no forms, no navigation, no `allow-same-origin`, so it cannot reach the host page, its cookies or the Desk. The only
thing it sends the host is its height; the host listens to its own frame only. The host draws, outside the frame: a skipped file and the
footer naming the file that drew the page. Nothing on the page acts (the first version had a door for answers and questions; #368 removed it).
So the most a template can do is draw its own page badly, or reach out, which the frame refuses.

### Faces

| Face | PR 1 | PR 2 |
|---|---|---|
| terminal | `factory report show SUBJECT` (shape and word at a fixed width, the title before the tag) | |
| a page file | `factory report render SUBJECT -o page.html` (a copy: it can show, not act) | the Desk page (live), the snapshot |
| checking | `factory report check [SUBJECT]` (templates, names, one report's data) | `factory verify` runs it |
| templates | `template list|show|add|override` (local files to commit) | add and edit from the Desk and the API as a reviewed pull request (`settings.change`), `report.answer` and `report.ask` as flows |

## Files (PR 1)

`sfactory/overlay.py` (the shared resolver; document templates moved onto it), `sfactory/reports/{model,layout,page,text,cli}.py`,
`plugins/factory/reports/default.html`, `plugins/factory/skills/report/SKILL.md`, `sfactory/cli.py` (the command), tests
(`tests/test_overlay.py`, `tests/test_reports.py`, `tests/fixtures/reports/`), docs.

## Part 2

**2a (built, with this design's last change):** the engine writes the engine blocks of the run that just changed (`reports/fill.py`, called
from `activities/flows.py`), one report per subject of a project; the Desk serves the same page at `/report` with its own policy, linked from
the Backlog's task panel and the Inbox; the API reads it. Nothing is looked up or worked out when a page opens, and a step's usual is
recorded as steps finish. The starter uses three colours (ink, grey, one blue); a state is a shape, a word and a border weight.

**Not built, in the backlog:** changing a template from the Desk and the API as a reviewed pull request, on the generic settings-change flow
(*Change a report template from the Desk or the API*; the flow exists, `sfactory/settingskinds.py` lists its kinds); reports for work that is not a task; one registry of facts shared with the brief.
Answering a decision and asking for more from the report page were dropped by #368: the decision is the approval's own answer.

## Open questions

- [ ] The agent in the Desk (a command box that starts flows, or a chat) is a separate decision (it touches D-38).
- [ ] Markdown templates: dropped for now (HTML only). A Markdown file is a layout for an author who does not want to write a
  page; it would need the factory to draw the blocks, which is the component library this design removed. Add only if it is missed.
