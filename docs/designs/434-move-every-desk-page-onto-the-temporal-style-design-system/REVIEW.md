# Review: #434 — Move every Desk page onto the Temporal-style design system

**Design:** [design.md](design.md)

## What This Does

Every remaining Desk page stops styling itself and uses the shared design system, and a test makes sure none ever does again.

- The run, flow, Overview, Flows, CI, Engine, Production, Fleet and costs pages, the confirm and task forms, and the report page use the shared parts.
- The 330-line stylesheet in `pages.py` goes: its rules either become shared components or are deleted because nothing uses them.
- Each moved page gets a sample-data screenshot in light, dark and phone width, before and after, kept in the pull request.
- Nothing a person does changes: same buttons, same addresses, same forms.

## New Files

- `plugins/factory/sfactory/ui/form.py`
  Inputs, settings grid, choice cards and the sticky submit row, in one place.
- `plugins/factory/sfactory/ui/detail.py`
  Notices, the ⓘ popover, code blocks, tags, meters and the job timeline.
- `engine/engine/desk/samples.py`
  Sample data so every page can be opened and photographed without a running engine.
- `tests/test_ui_form_detail.py`, `engine/tests/test_desk_samples.py`
  Tests for the new parts and for every sample page.

## Modified Files

- `engine/engine/desk/pages.py`
  Loses its stylesheet; the run, flow, Engine, Production, Fleet, costs and confirm pages are rebuilt from shared parts.
- `overview.py`, `flows_pages.py`, `ci_pages.py`, `act_pages.py`, `inbox_pages.py`, `backlog_pages.py` (forms only)
  Same move, page by page.
- `plugins/factory/sfactory/ui/frame.py`
  The page head can show one muted line under the title.
- `plugins/factory/sfactory/costpage.py`, `reports/page.py`, `plugins/factory/reports/default.html`
  The standalone costs file and the report page take their colours and sizes from the shared tokens.
- `engine/engine/desk/preview.py`, `assets.py`, `design_page.py`, `tests/test_design_system.py`, `docs/designs/design-system.md`
  Serve the sample pages, the guard test, and the doc.

Totals: 4 new, about 21 modified

## Key Decisions

- Why two new modules instead of growing `ui/html.py`? It is already 1,588 lines and forms and detail parts are separate jobs.
- Why sample pages, not just the `/design` page? A look at components proves the parts, not the pages built from them.
- Why delete the unused rules (flow-table, pipeline-graph and others) instead of moving them? Nothing in the code uses them.

## Open Questions

- Order against #400 to #404, which block this task: recommended to build after them, since the Inbox, Backlog and Runs lists still use rules of the old stylesheet.
- The backlog board's own stylesheet: recommended out of scope, left to #401 and #404.
- What "task detail page" means: recommended the task drawer's content and the task forms.
- Split into slices? Recommended no (the stylesheet can only go when the last page moves); a cut is described in the design if wanted.
- The standalone costs file: recommended to stay a self-contained file, not merged into the Desk page.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested
