# Review: #432 — Design system after Temporal's UI: tokens, frame, navigation, components

**Design:** [design.md](design.md) · **Look at this first:** [mockup.html](mockup.html) (Inbox, Overview, Runs, a project, Flows, one run, All projects; switches for dark and phone) · [design-system.md](design-system.md) (why it is arranged this way, and the rules)

## What changed since you asked for a rethink

The first version copied Temporal's look and kept our eleven flat pages. This one starts from what you come to the Desk
to do, in order: decide, check nothing is broken, follow your work, look at one project, start something, set up.

- **Sidebar:** five groups instead of a flat list, with your projects listed in it and waiting counts
- **A project is a place:** click it and get its Backlog, Runs, Flows, CI, Production and Setup as tabs
- **No project picker in the top bar**, although the task names one. In Temporal it separates unrelated worlds; here it could hide a decision that waits
- **Side panel:** one panel beside a list, wider, for what you work through (decisions, tasks, steps); a full page for what has tabs (run, flow, project)
- **Table or cards:** a table unless the shape is the information (the backlog board, the flow cards, which become the second view)
- **Grouping:** a rule, and a choice for every list; runs by day, flows by department, the backlog by milestone
- **Phone:** the bar with Menu and the waiting count moves to the bottom

## What Temporal really does, and what we take

Read from its source (v2.60.1). Taken: left sidebar, page head with count and one button, quick views above the table,
"Add filter" chips, framed tables with a page-size footer, bottom bar on a phone. Not taken: its namespace picker,
having no grouping at all, having no reading panel, its query language. The full table with reasons is in
[design-system.md](design-system.md).

## What this task builds, and what comes later

- **Now (#432):** colours and type, the sidebar, project places, the top bar, the phone layout, framed tables, the wider panel, and every new component on a `/design` sample page
- **Later (#434, #400–#404):** rearranging what is inside each page: the Flows table as default, runs by day, quick views, All projects as a table, the Inbox's two tabs

## New Files

- `plugins/factory/sfactory/ui/frame.py`
  The sidebar, top bar and page head.
- `engine/engine/desk/design_page.py`, `preview.py`, `assets.py`
  The sample page of components, a server showing only it (for screenshots), and the one stylesheet both use.
- `engine/tests/test_desk_design.py`
  Tests for these and for the project places.

## Modified Files

- `plugins/factory/sfactory/ui/tokens.py`, `html.py`, `listview.py`
  Temporal's palette, new components, quick views, search and paging.
- `plugins/factory/sfactory/status.py`, `reports/layout.py`
  A teal "done" tone and pills; one order of urgency.
- `plugins/factory/sfactory/runlog.py`
  The latest runs of one project.
- `engine/engine/desk/pages.py`, `server.py`, `flows_pages.py`, `backlog_pages.py`, `ci_pages.py`, `factory.py`
  Draw through the new frame, with each page under its sidebar item and project.
- `engine/engine/readings.py`, `ops.py`
  One kept reading of the projects and what waits, for the sidebar.
- `costpage.py`, `reports/page.py`, `.factory.toml`, `docs/designs/design-system.md`, `desk.md`, the data-presentation skill
  Removed styles, the screenshot command, the new rules.
- Eleven existing test files.

Totals: 5 new, 31 modified, 1 removed

## Open Questions

- Is the mockup the look and arrangement you want? Recommended: yes.
- Projects in the sidebar instead of the top-bar picker? Recommended: yes.
- I read "side panel" as both the sidebar and the panel on the right. Recommended: as designed for both.
- Flows opens as a table, cards one click away (you asked for the toggle in #380)? Recommended: yes.
- Runs grouped by day? Recommended: yes.
- Engine and Machines as one "System" item? Recommended: yes.
- Clicking a project opens its Backlog? Recommended: yes.
- Add the screenshot command to `.factory.toml`? The factory runs it outside the agent's sandbox. Recommended: yes; sample data, this machine only.
- Screenshots can only show "after", of the sample page. Recommended: file a task to serve the whole Desk with sample data before #434.
- One PR for part 1, one task, although 37 files change. Recommended: yes.
- Reword the two "serif" lines in the data-presentation skill, which other products also use. Recommended: yes.

**Not checked:** nobody has seen the new mockup rendered; the sandbox does not let me start a browser.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
