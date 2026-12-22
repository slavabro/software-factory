# Review: #434 — Move every Desk page onto the Temporal-style design system

**Design:** [design.md](design.md)

## What This Does

Every Desk page that still styles itself moves onto the shared design system, and a test keeps any page from carrying its own styles again.

- The run, flow, add-step, Overview, Flows, CI, Engine, Deploy, Production, Fleet and costs pages, every confirm page, the message and error pages, the task forms, the decide page and the report page are built from shared parts.
- The 330-line stylesheet in `pages.py` goes. Each of its rules either becomes a shared part or is deleted because nothing uses it. The design accounts for every rule.
- Things a person relies on today stay:
  - the spinner on a button while a form sends;
  - tap-sized tick boxes;
  - the add-step filter;
  - a screen reader announcing "Started" or "Sent".
- Small improvements:
  - A changed step in the flow designer gets a proper "draft" mark that keeps the draft's word.
  - A budget meter shows its state as a shape and a word.
  - A CI job that waited and then ran shows both parts, in words too.
- Every moved page gets a sample-data screenshot in light, dark and phone width, before and after, kept in the pull request.
- Nothing a person does changes: same buttons, same addresses, same forms, nothing stored.

## New Files

- `plugins/factory/sfactory/ui/form.py`
  Fields, the settings grid, choice cards with their filter, tick boxes, one-line forms, "+ Add" links, the danger zone, the bar for changes not yet published, the sticky submit row and its busy spinner.
- `plugins/factory/sfactory/ui/detail.py`
  Notices (callouts), the ⓘ popover, code blocks, tags, plain lists, budget meters, the CI job timeline, a kept report in a frame, and file links.
- `engine/engine/desk/samples.py`
  Sample data, with a fixed clock and time zone, so every page can be opened and screenshotted without a running engine.
- `tests/test_ui_form_detail.py`, `engine/tests/test_desk_samples.py`
  Tests for the new parts and for every sample page.

## Modified Files

- `engine/engine/desk/pages.py`
  Loses its stylesheet. Its pages are rebuilt from shared parts: run, flow and the flow designer, Engine, Deploy, Fleet, Production, costs, confirm, message and error.
- `overview.py`, `flows_pages.py`, `ci_pages.py`, `act_pages.py`, `inbox_pages.py`, `backlog_pages.py` (forms, task detail and confirm pages only)
  The same move, page by page.
- `plugins/factory/sfactory/status.py`
  Gains a "draft" state. Budget meters use the budget states this file already has, so the extra mapping in `pages.py` goes.
- `plugins/factory/sfactory/ui/frame.py`, `ui/html.py`
  The page head can show one muted line under the title. Duplicate rules go.
- `plugins/factory/sfactory/costpage.py`, `reports/page.py`, `plugins/factory/reports/default.html`
  The standalone costs file and the report page take their colours and sizes from the shared tokens.
- `engine/engine/factory.py`, `assets.py`, `preview.py`, `design_page.py`
  Export and serve the new parts and sample pages, and show each new part on the design page.
- `tests/test_design_system.py`
  The guard: no page carries a stylesheet, no old rule comes back, and every class a page writes is styled.
- `docs/designs/design-system.md`
  Lists the new parts. The line about retiring `/decide` stays and waits for its own task.

Totals: 5 new, about 22 modified

## Key Decisions

- Why two new modules instead of growing `ui/html.py`? It is already 1,588 lines, and forms and detail parts are separate jobs.
- Why sample pages, not just the `/design` page? A look at components proves the parts, not the pages built from them.
- Why does `/decide` stay? Approving from the Inbox panel changes how a decision is made. That needs its own design, while this task keeps every route.

## Open Questions

- Order against #400 to #404, which block this task: recommended to build after them, since the Inbox, Backlog and Runs lists still use rules of the old stylesheet.
- The backlog board's own stylesheet: recommended out of scope, left to #401 and #404.
- What "task detail page" means: recommended the task drawer's content and the task forms.
- Split into slices? Recommended no (the stylesheet can only go when the last page moves); a cut is described in the design if wanted.
- The standalone costs file: recommended to stay a self-contained file, not merged into the Desk page.
- Retire `/decide` here? Recommended no; file a follow-up task to approve from the Inbox panel.
- The sample data: recommended to build it from the existing test fixtures.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
