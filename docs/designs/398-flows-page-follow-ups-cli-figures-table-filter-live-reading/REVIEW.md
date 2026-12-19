# Review: #398 — Compact list toolbar, and the Flows page follow-ups

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

Replaces the Flows page's rows of chips with one compact toolbar that the design system owns, and fixes the thirteen
findings left from the last Flows page change.

- One row: Filter menu, Group, Sort, search, Cards/Table. Two rows on a phone.
- Active filters show as small tags you can remove, with "7 of 16 flows".
- A new filter is one entry in a list; no new page markup. Long lists of values fold and get a find box.
- Cards and rows are smaller; the headline is one short sentence, and how the figures are counted moves to a note.
- The command line shows the same figures as the page; "Spend is being read" updates by itself; the table search finds
  a project; one project's failure no longer blanks every figure.

## New Files

- `plugins/factory/sfactory/ui/listview.py`
  The registry and state of a filterable list, which no existing component holds.
- `tests/test_listview.py`
  Its contract tests.

## Modified Files

- `plugins/factory/sfactory/ui/html.py`
  The toolbar, its style and script, smaller flow cards, sort arrows.
- `engine/engine/desk/flows_pages.py`
  The page uses the toolbar and keeps its figures live.
- `engine/engine/desk/pages.py`, `engine/engine/readings.py`
  Live refresh keeps what you had open; a page never waits on a read that failed.
- `engine/engine/ops.py`, `engine/engine/cli.py`, `engine/engine/api.py`, `engine/engine/factory.py`
  Figures on the command line; failures contained to one project.
- Tests in `tests/` and `engine/tests/`; `docs/designs/design-system.md`, `docs/designs/desk.md`.

Totals: 2 new, 15 modified

## Key Decisions

- Why menus built from links and disclosures, not a script widget? The Desk works without script, and keeps doing so.
- Why one value per filter? It keeps every existing link; several values can be added later inside the component.
- Why not saved views or a density switch? The address already is the view, and compact is the only density.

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
