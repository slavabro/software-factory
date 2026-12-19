# Review: #398 — Compact list toolbar, and the Flows page follow-ups

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

Replaces the Flows page's rows of chips with one compact toolbar that the design system owns, and fixes the thirteen
findings left from the last Flows page change.

- One row: Filter menu, Group, Sort, search, Cards/Table. On a phone two rows, or three with the longest names.
- Active filters show as small tags you can remove, with "7 of 16 flows"; typed search says "2 match the search".
- A new filter is one entry in a list; no new page markup. Long lists of values fold and get a find box.
- Cards and rows are smaller; the headline is one short sentence, and how the figures are counted moves to a note.
- The command line shows the same figures as the page; "Spend is being read" updates by itself.
- Searching a project finds every flow it has, also those shown as "All 2 projects".
- One project's failure no longer blanks every figure, and a failed read says so instead of "being read".

## New Files

- `plugins/factory/sfactory/ui/listview.py`
  The registry and state of a filterable list, which no existing component holds.
- `tests/test_listview.py`
  Its contract tests.
- `tests/test_page_scripts.py`
  Runs the search script and the live-refresh script, which until now had no test.

## Modified Files

- `plugins/factory/sfactory/ui/html.py`, `plugins/factory/sfactory/ui/tokens.py`
  The toolbar, the grouped list under it, smaller flow cards, sort arrows; text boxes a phone does not zoom into.
- `engine/engine/desk/flows_pages.py`
  The page uses the toolbar and keeps its figures live.
- `engine/engine/desk/pages.py`, `engine/engine/readings.py`
  Live refresh keeps what you had open; a page never waits on a read that failed.
- `engine/engine/ops.py`, `plugins/factory/sfactory/flow.py`
  A failure stays with the one project it belongs to.
- `engine/engine/cli.py`, `engine/engine/api.py`, `engine/engine/factory.py`
  Figures on the command line, and their description.
- Seven test files in `tests/` and `engine/tests/`; `docs/designs/design-system.md`, `docs/designs/desk.md`.

Totals: 3 new, 19 modified

## Key Decisions

- Why menus built from links and disclosures, not a script widget? The Desk works without script, and keeps doing so.
- Why one value per filter? It keeps every existing link; several values can be added later inside the component.
- Why does the inbox keep its old chips? It moves in its own task; a test stops any other page from using them.

## Open Questions

- The factory cannot take screenshots of its own Desk, so the look rests on tests and your review of the mockup.
  Recommended: add that in its own task.
- Several values per filter? Recommended: not now.
- Named saved views? Recommended: not now.
- Should typed search survive choosing from a menu? Recommended: no.
- Split into two tasks? Recommended: no.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
