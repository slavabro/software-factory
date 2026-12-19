# Review: #380 — Flows page: cards/table toggle, grouping, and runs, tokens and cost per flow

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

The Flows page shows how much each flow is used and what it costs, in cards or in a table, grouped the way you choose.

- A toggle switches between cards and a table; the choice is in the address, and both show the same flows under the same filters.
- Flows can be grouped by department (as today), by what starts them, or by who has them; the page also sorts by runs, tokens or cost.
- Each flow shows runs, tokens, cost and the average per run over the last 30 days. A card shows only runs, cost and average cost; the table shows all five.
- A flow that did not run says "No runs in 30 days" instead of "$0".
- The numbers come from the same records as the costs page and the flow page, so they agree. The usage store is read once for the whole page.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  Adds the figures for a flow and one read of the usage store for every project, because today it is read per project.
- `engine/engine/ops.py`
  Adds the catalogue's figures, summed over the projects that have each flow.
- `engine/engine/api.py`
  The flows read carries the same figures, so every face has them.
- `engine/engine/desk/server.py`
  Keeps the figures as a background reading, so the page opens at once.
- `plugins/factory/sfactory/ui/html.py`
  A small control for choosing one of a few views.
- `engine/engine/desk/flows_pages.py`
  The toggle, the groupings, the table and the figures on cards.
- `docs/designs/desk.md`
  Describes the new page.
- Tests: `tests/test_flow.py`, `engine/tests/test_flows_desk.py`, `engine/tests/test_api.py`

Totals: 0 new source files, 8 modified (plus this design's folder)

## Key Decisions

- Why not group by how often a flow runs? Because the bands (busy, quiet, never) need thresholds that move with the window; sorting by runs answers the same question.
- Why does the page open before the figures are ready? Reading every transcript is slow, so it is read in the background; until then the page says so rather than showing zeros.
- Cost is plan plus billed at list rates, as the costs page counts it, so the totals agree.

## Open Questions

- Add a `[look] serve` to this project so the phone-width and theme criteria can be looked at. Recommended: yes, in a later change.
- Confirm the GitHub issue body is the current ask (the task store could not be read in this run).

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
