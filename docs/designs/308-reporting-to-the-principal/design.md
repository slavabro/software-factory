# #308: reporting to the principal, one page per piece of work, a template is one HTML file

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
| **The report** (data contract, checks, write rules, the principal's answers) | the factory | `sfactory/reports/model.py` |
| **The template** (every pixel, every diagram, its own script) | a file | `plugins/factory/reports/*.html`; a project's `<sdlc dir>/reports/*.html` wins by name |
| **Which file** (state, then stage, then `default`; the lint) | the factory | `reports/layout.py`, on the shared resolver `overlay.py` |
| **The box** (host document, locked frame, the one door out) | the factory | `reports/page.py` |
| **The faces** (terminal text; page file; later Desk, API) | the factory | `reports/text.py`, `reports/cli.py`; PR 2 |

## Zoom

### The data contract

One JSON per subject (`<outputs>/reports/<kind>-<key>.json`), the source. Blocks, each optional, **each with one owner**:

| Owner | Blocks |
|---|---|
| the engine (facts) | `states`, `stages`, `timeline`, `proof`, `figures`, `details` |
| an assistant (words) | `finding`, `words`, `context`, `parts`, `unknown`, `decisions` (the asks, each with its own `why`), `extra` |
| the principal | an answer to a decision, a question for more: only through `apply_answer` / `add_question` (PR 2 starts them as flows), never through a block writer |

- **A writer changes only its own blocks**, atomically under a per-report lock, so the engine's refresh and an assistant's write
  both land; a change that breaks the contract writes nothing.
- **Context is part of the contract, so nothing has to be remembered:** `context` carries what the work is (`about`), every term the page uses explained in plain words (`terms`), and how it is built (`built`: a summary and each piece with what it does and where it is), and each decision carries a `why`. The starter folds them ("What this is", "How it is built") with a one-line summary each. (Added after the principal asked to see the implementation and not to be assumed to know a term.)
- **State words are the factory's one vocabulary** (`sfactory/status.py`): every state arrives at a template with its shape and word.
- **Checks that keep the page honest:** a bare number or hash in text is refused (an item is named, its number is a tag; the folded
  `details` are exempt); `unknown` may never hold a measured failure; a figure with a number says compared to what; a missing usual is
  `null`, never 0; an assistant's `extra` block is `words`, `parts` or `list`, never an engine fact or a decision; size limits.
- **An answered decision is fixed**: an assistant may not reword its question or options, nor remove it (the answer belongs to *that*
  question); it may still change or withdraw an ask that is open. An option says in words how it can be undone (`reversible`) and, as
  a true or false, whether an answer by it may be taken back (`undo`, default false). The principal's own words are theirs: the
  bare-reference rule does not apply to them.
- **A decision** has a status (`open`, `answered`, `left-open`, `withdrawn`, `answered-elsewhere`); one answer only (a second is
  refused, naming who gave the first); "not now" leaves it open; an answer by option can be taken back for two minutes if the option
  is reversible; an answer in the principal's **own words** is kept apart (`answer.words`), capped, and cannot be taken back (an
  assistant may already be acting on it).
- **Ask for more:** the principal's question is its own record (`asks_for_more`); an assistant answers it with one `extra` block
  keyed by the question's id, so a retry replaces its block instead of adding another.

### A template is one file

A complete HTML page that draws itself from `window.REPORT` and talks to the host only through `window.reportHost`
(`answer(askId, option, words)`, `ask(text)`). The starter is short on purpose: the finding, a few plain words, the decision, and
everything else one line until opened (stage rail, mechanism diagram with a vertical layout for a phone, timeline with each step's
usual, proof bars with what is not known, technical details), then "ask for more" and "Something else". A template may draw
anything and use any style. Copy it, change it, name it `failed.html` or `design.html`: it is used for that state or stage.

- **Which file:** the report's most urgent state, then its stage, then `default`; a project's file of the same name beats the
  factory's; a name that matches no state or stage is flagged with the nearest one (`faild` → `failed`).
- **The lint** is for the author, not the wall: it names what the box would refuse anyway (a form, a frame, an address to load from,
  a network call, storage, a way out), and a file that fails is **never used**: the starter draws the page and the page says which
  file it skipped.

### The box

A host document the factory owns, with the template in `<iframe sandbox="allow-scripts" srcdoc>`: no network (`default-src 'none'`),
no storage, no forms, no navigation, no `allow-same-origin`, so it cannot reach the host page, its cookies or the Desk. It sends
the host messages; the host listens to its own frame only, puts text in with `textContent` only, and takes what a confirm says from
the **report's own option**, never from the message. The host draws, outside the frame: the stale notice, a skipped file, **the line
"N decisions wait for you: … go to it"**, the confirm for an answer or a question, and the footer naming the file that drew the page.
So the most a template can do is draw its own page badly: it cannot hide a decision, answer for the principal, or reach out.

### Faces

| Face | PR 1 | PR 2 |
|---|---|---|
| terminal | `factory report show SUBJECT` (shape and word at a fixed width, the title before the tag) | |
| a page file | `factory report render SUBJECT -o page.html` (a copy: it can show, not act) | the Desk page (live), the snapshot |
| writing | `factory report write SUBJECT BLOCK --file F` (assistant blocks only) | the engine writes engine blocks at each step |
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

**Not built, in the backlog:** answering a decision and asking for more as flows with a confirm (*Answer a decision and ask for more from
the report page, as flows*); changing a template from the Desk and the API as a reviewed pull request, on the generic settings-change flow
(*Change a report template from the Desk or the API*; the flow exists, `sfactory/settingskinds.py` lists its kinds); reports for work that is not a task; one registry of facts shared with the brief;
and the decision on an assistant inside the Desk.

## Open questions

- [ ] The agent in the Desk (a command box that starts flows, or a chat) is a separate decision (it touches D-38).
- [ ] Markdown templates: dropped for now (HTML only). A Markdown file is a layout for an author who does not want to write a
  page; it would need the factory to draw the blocks, which is the component library this design removed. Add only if it is missed.
