# Review: #432 — Design system after Temporal's UI: tokens, frame, components

**Design:** [design.md](design.md) · **Look at this first:** [mockup.html](mockup.html) (Runs, one run, Overview; switches for dark and phone) · [design-system.md](design-system.md) (the proposed rules)

## What This Does

Defines the Desk's new look after Temporal's Web UI and puts it in the shared parts.

- After this lands, every page has the new colours, type, left sidebar, project picker, full width and framed tables
- Page heads with counts, quick views, row menus, table footers and tabs are built and shown on a new `/design` page
- Real pages take those new parts in #434 (moving every Desk page onto the design system): the mockup's Runs, run and Overview arrangements are that end state, not this one
- Rules that change: no more serif, no 1100px column, no top navigation, tables are framed, "Done" turns teal

## New Files

- `plugins/factory/sfactory/ui/frame.py`
  The sidebar, top bar and page head; nothing owned them before.
- `engine/engine/desk/design_page.py`
  Every component with sample data.
- `engine/engine/desk/preview.py`
  Serves that page alone, so screenshots can be taken without the engine.
- `engine/engine/desk/assets.py`
  The one stylesheet and script, so the preview looks exactly like the Desk.
- `engine/tests/test_desk_design.py`
  Tests for these.

## Modified Files

- `plugins/factory/sfactory/ui/tokens.py`
  Temporal's palette and sizes.
- `plugins/factory/sfactory/ui/html.py`
  New components, framed tables, buttons and form controls moved in from the Desk.
- `plugins/factory/sfactory/ui/listview.py`
  Quick views, whole-list search, paging, hidden columns, all kept in the address.
- `plugins/factory/sfactory/status.py`, `reports/layout.py`
  A teal "done" tone and pills; one order of urgency, which reports read too.
- `engine/engine/desk/pages.py`, `server.py`, `flows_pages.py`, `backlog_pages.py`, `engine/engine/factory.py`
  Draw through the new frame; a live refresh keeps what you opened or ticked.
- `engine/engine/readings.py`, `engine/engine/ops.py`
  Read the list of projects once and keep it, so no page waits for it.
- `plugins/factory/sfactory/costpage.py`, `reports/page.py`
  Drop removed tokens and table rules.
- `.factory.toml`
  Says how to serve the design page for screenshots.
- `docs/designs/design-system.md`, `docs/designs/desk.md`, the data-presentation skill
  The new rules. This folder's proposed copy moves into the first of them.
- Ten existing test files
  Follow the new frame, tokens and list behaviour.

Totals: 5 new, 28 modified, 1 removed

## Key Decisions

- Why does the project picker not scope every page? Only Flows and Backlog can filter by project today; elsewhere it opens that project on Projects. It starts scoping a list as #434 gives it the filter.
- Why does search gain an Enter step? With paging, typing alone would silently miss rows on other pages.
- Why a preview server? It is the only way a step can take the screenshots each PR asks for.

## Open Questions

- Is the mockup the look you want? The task asks for your approval before anything is built. Recommended: yes.
- Add the serving command to `.factory.toml`? The factory would run it outside the agent's sandbox. Recommended: yes; it shows sample data on this machine only.
- "Before and after" screenshots: this PR can only show "after", of the design page. Recommended: file a task to serve the whole Desk with sample data before #434.
- One PR for part 1, not one per step, since a run delivers one. Recommended: accept.
- Mockup pages arrive in two parts (#432 the style, #434 the layouts). Recommended: accept.
- The project picker does not scope pages that have no project filter yet. Recommended: accept.
- Reword the two "serif" lines in the data-presentation skill, which other products also use. Recommended: yes.
- Keep it one task, not split, although 34 files change. Recommended: yes.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
