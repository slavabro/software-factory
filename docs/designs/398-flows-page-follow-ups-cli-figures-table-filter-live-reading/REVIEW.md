# Review: #398 — A compact list page, and the Flows page follow-ups

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

Rebuilds the Flows page's top and table as compact design-system parts, and fixes the thirteen findings left from the
last Flows page change.

- One summary line, one toolbar line (search, Filter, Group, Cards/Table, Sort), then the data. The five rows of links and pills are gone.
- How the figures are counted is behind "ⓘ How this is counted".
- One table with one header row; each group is a band you can fold; one line a flow.
- "—" always means nothing to show; a zero is "0"; a flow with no agent says "no agent".
- "by hand" is said once for a group, not on every row.
- In the table, the headings are the only sort control (on a phone, a Sort menu, as there are no headings).
- A new filter or grouping is one entry in a list, with no new page markup; long filters fold and get a find box.
- Also fixes a figure bug found while drawing the mockup: 310,000 tokens reads "31K" today.
- The command line shows the page's figures, "Spend is being read" updates by itself, and searching a project finds every flow it has.

## New Files

- `plugins/factory/sfactory/ui/listview.py`
  The registry and state of a list page, which no existing component holds.
- `tests/test_listview.py`
  Its contract tests.
- `tests/test_page_scripts.py`
  Runs the search, folding and live-refresh scripts.

## Modified Files

- `plugins/factory/sfactory/ui/html.py`, `plugins/factory/sfactory/ui/tokens.py`, `plugins/factory/sfactory/ui/fmt.py`
  The new components, a compact control size, the token figure fix.
- `engine/engine/desk/flows_pages.py`, `engine/engine/desk/pages.py`, `engine/engine/factory.py`
  The page uses the components and keeps itself current.
- `engine/engine/ops.py`, `engine/engine/readings.py`, `plugins/factory/sfactory/flow.py`
  A failure stays with its project; a page never waits on a failed read.
- `engine/engine/cli.py`, `engine/engine/api.py`
  Figures on the command line.
- Seven test files; `docs/designs/design-system.md`, `docs/designs/desk.md`.

Totals: 3 new, 20 modified

## Key Decisions

- Why a quiet line instead of the large serif finding? On a list the finding is a count; the serif stays for pages that ask for a decision.
- Why 32px controls? 44px controls are what reads as big. Under a finger and on a phone they stay 44px.
- Why menus and folding without a script widget? The Desk works without script, and keeps doing so.

## Open Questions

- The factory cannot screenshot its own Desk, so the look rests on tests and your review of the mockup. Recommended: add that in its own task.
- 32px under a mouse differs from the data-presentation skill's "at least 44px". Recommended: accept, and reword the skill separately.
- Make the table the default view? Recommended: not in this task.
- Several values per filter, or saved views? Recommended: not now.
- Should typed search survive choosing from a menu? Recommended: no.
- Split into two tasks? Recommended: no.

## Follow-ups, filed as tasks during the build

- Inbox, Backlog, Runs, Costs and Projects move onto the same list page, one task each.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
