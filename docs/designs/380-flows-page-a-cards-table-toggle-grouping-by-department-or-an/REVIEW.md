# Review: #380 — Flows page: cards/table toggle, grouping, and runs, tokens and cost per flow

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

The Flows page shows how much each flow is used and what it costs, in cards or in a table, grouped and sorted the way you choose.

- A toggle switches between cards and a table; the choice is in the address, and both show the same flows under the same filters.
- Flows can be grouped by department (as today), by what starts them (an event, a schedule, a person, or only another flow), or by who has them; both views sort by name, runs, tokens, cost or average cost.
- Each flow shows its runs, tokens, cost and the averages per run over the last 30 days. A card shows runs, cost and average cost; the table shows all five. Any part charged per call is named beside the cost ("$9 billed"), as the flow page does.
- Cost is at API list rates: plan usage, not a bill. The page says so once, at the top.
- A flow that did not run says "No runs in 30 days", never "$0". A flow whose project could not be read says "Not counted", never "No runs". Before the first read, the page lists every flow and says the spend is being read.
- Each flow's numbers match its own flow page. They are not shares of one bill: a turn two flows have in common counts in both, so the page shows no total across flows and says why.
- The usage store is read once for the whole page, in the background, and the API's flows read uses the same reading.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  Adds a flow's figures and one read of the usage store for every project (today it is read per project); its note on plan and billed cost now says how a page may show them together.
- `engine/engine/ops.py`
  Adds the catalogue's figures, summed over the projects that have each flow, naming any project that could not be counted.
- `engine/engine/api.py`
  The flows read carries the same figures from the same kept reading, so every face has them without a second slow read.
- `engine/engine/desk/server.py`
  Keeps the figures as a background reading that refreshes when old, so the page opens at once.
- `plugins/factory/sfactory/ui/html.py`
  A small control for choosing one of a few views, finger-sized on a phone.
- `engine/engine/desk/flows_pages.py`
  The toggle, the groupings, the sort, the table, the figures on cards and the words for every state.
- `docs/designs/desk.md`
  Describes the new page.
- Tests: `tests/test_flow.py`, `engine/tests/test_flows_desk.py`, `engine/tests/test_api.py`

Totals: 0 new, 8 modified (plus this design's folder)

## Key Decisions

- Why no total across flows? Flows that share a step both count its work, so a total would count some work twice; splitting each turn to one flow is a separate decision (an open question).
- Why not group by how often a flow runs? The bands (busy, quiet, never) need thresholds that move with the window; sorting by runs answers the same question.
- Cost is plan plus billed at list rates, with the billed part named, the way the flow page already shows it.

## Open Questions

- Add a `[look] serve` to this project so the phone-width and theme criteria can be looked at. Recommended: yes, in a later change.
- Confirm the GitHub issue body is the current ask (the task store could not be read in this run).
- Split spend so each turn belongs to exactly one flow, allowing a total across flows? Recommended: not in this task; file it separately if wanted.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
