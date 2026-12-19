# Review: #398 — A compact list page, and the Flows page follow-ups

**Design:** [design.md](design.md) · [mockup.html](mockup.html)

## What This Does

Rebuilds the Flows page's top and table as compact design-system parts, and fixes the thirteen findings left from the
last Flows page change.

- One summary line, one toolbar line (search, Filter, Group, Cards/Table, Sort), then the data. The five rows of links and pills are gone.
- The summary reads "16 flows · 4 attached to no project", and more quietly "Spend at list rates over 30 days, read 1 min ago". How it is counted is behind "ⓘ How this is counted".
- One table with one header row, one line a flow. Each group is a band you can fold, the same in cards and table.
- New, as you asked: Group → "One list" drops the grouping. Every flow is in one table, a heading sorts all of them together, and a Department column says where each belongs (as it now does when grouping by what starts a flow or who has it). Cards offer it too; the page still opens grouped by department.
- "—" always means there is no figure; a zero is "0"; a flow with no agent says "no agent".
- "by hand" is said once for a group, not on every row.
- In the table the headings are the only sort control. A phone has no headings, so it gets a Sort menu.
- A new filter or grouping is one entry in a list, with no new page markup. A filter with more than 7 values folds and gets a find box, so 9 departments or 90 look the same.
- "No project" is now a filter, so the flows the summary counts can be listed.
- The command line shows the page's figures, the page updates by itself while spend is being read, and searching a project finds every flow it has, also in a folded group. Searching a department's name works in every grouping.
- Also fixes a figure bug: 310,000 tokens reads "31K" today.

## New Files

- `plugins/factory/sfactory/ui/listview.py`
  The registry and state of a list page, which no existing component holds.
- `tests/test_listview.py`
  Its contract tests.
- `tests/test_page_scripts.py`
  Runs the search, menu and live-refresh scripts.

## Modified Files

- `plugins/factory/sfactory/ui/html.py`, `plugins/factory/sfactory/ui/tokens.py`, `plugins/factory/sfactory/ui/fmt.py`
  The new components, a compact control size, the token figure fix.
- `engine/engine/desk/flows_pages.py`, `engine/engine/desk/pages.py`, `engine/engine/factory.py`
  The page uses the components and keeps itself current.
- `engine/engine/ops.py`, `engine/engine/readings.py`, `plugins/factory/sfactory/flow.py`
  A failure stays with its project; a page never waits on a failed read, and asks again sooner during a first one.
- `engine/engine/cli.py`, `engine/engine/api.py`
  Figures on the command line.
- `tests/isolation.py`, `tests/test_reports.py`, `tests/test_design_system.py`, `tests/test_flow.py`
  Tests of the shared parts.
- `engine/tests/test_flows_desk.py`, `engine/tests/test_readings.py`, `engine/tests/test_desk_links.py`
  Tests of the page, the readings and every link.
- `docs/designs/design-system.md`, `docs/designs/desk.md`, `docs/designs/platform.md`
  The list-page pattern and its research, the Flows page, how pages stay current.

Totals: 3 new, 21 modified

## Key Decisions

- Why a quiet line instead of the large serif finding? On a list the finding is a count; the serif stays for pages that ask for a decision.
- Why 32px controls? 44px controls are what reads as big. Under a finger and on a phone they stay 44px.
- Why menus and folding without a script widget? The Desk works without script, and keeps doing so.

## Open Questions

- The factory cannot screenshot its own Desk (no `[look] serve`), so nobody has seen this mockup rendered by a step: your look at it is the check. Recommended: add that ability in its own task.
- In one list, should Department, Projects, Starts and Billed sort too? Recommended: not now; Flow, Runs, Tokens, Cost, Tokens/run and Cost/run already sort every flow together, and grouping or filtering by department covers most of the rest.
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
