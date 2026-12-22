# #434: Move every Desk page onto the Temporal-style design system

**Design:** reviewed

## Description

The design system (#432) defines the look, the frame and the components, but a third of the Desk still draws itself
with its own stylesheet: `pages.STYLE` in `engine/engine/desk/pages.py` holds about 330 lines of rules (forms, notices,
the flow designer, info popovers, timelines, meters) that the run, flow, Overview, CI, Engine, Production, Fleet and
costs pages write by hand, and the report page's starter template carries its own colours and sizes. Two owners of
the look means the pages drift from the system and from each other. This task moves each of those pages onto the
shared components, adds to `sfactory/ui/` what they still lack (for every page, not for one), deletes `pages.STYLE`,
and makes `tests/test_design_system.py` fail the build if a page ever carries a stylesheet or an old rule again.
Each moved page gets a sample-data look in light, dark and phone width.

## Scope

In: the run page, flow page (and add-step, skill, setup, templates), Overview, Flows (base flow and entry pages), CI
(three pages), Engine (and Deploy), Production (both pages), Fleet, the Desk's costs page and the standalone costs
export, the confirm pages (in `pages.py`, `ci_pages.py`, `act_pages.py` and `backlog_pages.py`), the message and error
pages, the task forms (`act_page`, `new_task_page`, `settings_page`), the decide page (its route stays) and the report
page with its starter template (`plugins/factory/reports/default.html`).

Also in (the principal's decision of 22 December, replacing the earlier split): the list pages that #400 to #404 own
(see their text in the comments on #434). This task builds them: the toolbar, grouping and table of Inbox, Backlog,
Runs, Costs and Projects move onto a `listview.Spec`, drawn with `ui.toolbar`, `ui.quick_views` and `ui.list_table`
("A list page" in `docs/designs/design-system.md`), and the old pieces they leave unused are deleted: `ui.chips`,
`nav.filters`, `form.bfilters`, the backlog board's own rules where the new list replaces them, and the pages'
exceptions in `tests/test_design_system.py`. #400 to #404 close when this task's pull request merges.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/ui/form.py` | Create | `field`, `form_grid`, `choice_grid`, `checks`, `inline_form`, `add_link`, `danger_zone`, `pending_changes`, `sticky_actions`, `FORM_CSS` (with a submit's busy state): the one owner of how an input, a setting and a form look |
| 2 | `plugins/factory/sfactory/ui/detail.py` | Create | `callout`, `info`, `codeblock`, `tags`, `plain_list`, `meter`, `timeline`, `kept_page`, `artifact`, `DETAIL_CSS`: what a detail page shows beside facts and tables |
| 3 | `plugins/factory/sfactory/ui/frame.py` | Modify | `page_head` takes `meta` (the line under a detail page's title) and `FRAME_CSS` gains its `.head-meta` rule, so no page writes `div.meta` |
| 4 | `plugins/factory/sfactory/ui/html.py` | Modify | Fold `details.more` into `details`; `ui.progress` keeps the run's path; delete CSS the moved rules duplicate |
| 5 | `plugins/factory/sfactory/status.py` | Modify | Add a `draft` status (shape and word "Not published", neutral tone) for a changed step in the flow designer. `pages.METER_KEYS` goes: the budget states `within`, `approaching`, `near`, `over` are status keys already, so the meters and the Overview use them directly |
| 6 | `plugins/factory/sfactory/costpage.py` | Modify | Standalone export: use `ui.CSS + detail.DETAIL_CSS`; its meters, strip and chart come from `detail`/`ui`; its own `CSS` holds only the page's grid (`GRID_CSS`), which the guard checks |
| 7 | `plugins/factory/sfactory/reports/page.py` | Modify | `HOST_CSS` shrinks to the host's frame; the frame document gets `tokens.css_vars()` and the shared report rules |
| 8 | `plugins/factory/reports/default.html` | Modify | Draw from the tokens (`var(--…)`), drop its own `:root` colours; states through the system's pill rules |
| 9 | `engine/engine/desk/pages.py` | Modify | Delete `STYLE`; every page function builds from `ui`, `ui.form`, `ui.detail`; run, flow, add-step, skill, setup, templates, engine, deploy, production, fleet, costs, confirm, message and error pages move |
| 10 | `engine/engine/desk/overview.py` | Modify | Overview parts from components; its notice, meter and strip rules gone |
| 11 | `engine/engine/desk/flows_pages.py` | Modify | Flows entry and base-flow pages on the new head and `detail` parts |
| 12 | `engine/engine/desk/ci_pages.py` | Modify | Pipeline timeline and graph from `detail.timeline` and `ui.flowchart`: the `.trow` rules move into `DETAIL_CSS`, and `ci_pages.py` writes no timeline class of its own; `confirm_ci_use`, `confirm_ci_settings` on the confirm `ui.card` |
| 13 | `engine/engine/desk/act_pages.py` | Modify | Task forms and `confirm_act` on `ui.form` and the confirm `ui.card` |
| 14 | `engine/engine/desk/backlog_pages.py` | Modify | Only the task drawer's detail, the `new_task_page` and `settings_page` forms and the confirm pages (`confirm_settings`, `confirm_dispatch_on`) move to `ui.form`, `detail.codeblock` and the confirm `ui.card`; board, lists and `STYLE` untouched |
| 15 | `engine/engine/desk/inbox_pages.py` | Modify | Decide page's tick boxes and notices on `ui.form` / `detail.callout` (list parts untouched) |
| 16 | `engine/engine/desk/assets.py` | Modify | `STYLE` = `ui.CSS` + frame + form + detail + the backlog's |
| 16b | `engine/engine/factory.py` | Modify | Export `ui_form` and `ui_detail` (and add them to `__all__`), the one door the engine's pages take to `sfactory.ui` |
| 17 | `engine/engine/desk/samples.py` | Create | Sample views for every moved page, built from the real `ops` types, so a look and a test open the real page function |
| 18 | `engine/engine/desk/preview.py` | Modify | Serve `/sample/<page>` from `samples.PAGES` besides `/design` |
| 19 | `engine/engine/desk/design_page.py` | Modify | A sample of each new component |
| 20 | `tests/test_design_system.py` | Modify | The guard: no desk stylesheet outside the backlog's, no old selector, no class a page writes that no served sheet defines |
| 21 | `tests/test_ui_form_detail.py` | Create | Contract tests for `form` and `detail` components |
| 22 | `engine/tests/test_desk_samples.py` | Create | Every sample page renders in the frame, passes the guard, and says nothing of the old classes |
| 23 | `tests/test_reports.py` | Modify | The report page's frame document carries the tokens; the starter template has no colour of its own |
| 24 | `docs/designs/design-system.md` | Modify | Components table gains the new parts; remove the "Until then…" lines this task ends. The `/decide` line stays: this task moves the decide page's boxes onto `form.checks` but keeps the page and its route (see Open Questions), so the line drops "(#434)" and names the task that will retire `/decide` once one is filed |
| 25 | `plugins/factory/skills/data-presentation/SKILL.md` | Modify | Only if a rule it states moved into a component (point at it, do not restate) |

## Technical Design

### Today and after

```
before   pages.py ── STYLE (330 lines: forms, notices, designer, info, timeline …) ─┐
         ci_pages / overview / flows_pages ── class="alert|notice|row|links|trow …" ├─► desk.css
         costpage.CSS, reports/default.html ── their own colours and sizes          │
after    ui/html.py  ui/frame.py  ui/form.py  ui/detail.py ──────────────────────────┴─► one stylesheet
         pages: markup from components only; no <style>, no STYLE, no colour, no size
```

`assets.STYLE = ui.CSS + frame.FRAME_CSS + form.FORM_CSS + detail.DETAIL_CSS + backlog_pages.STYLE`. The preview and
the Desk serve it from `assets.py`, as now, so a look shows what the Desk draws.

### What each old rule becomes

| Old rule family (in `pages.STYLE`) | Becomes | Pages using it |
|---|---|---|
| `.alert`, `.notice` | `detail.callout(state, html, word)`; an action's result ("Started", "Sent", "PR open") with `live=True`, so it keeps `role="status"` | all |
| `.draft-strip`, `.strip-line`, `.strip-act` | each line a `detail.callout(state, text, word, live=True)` ("Not added" failed, "Added to the draft" active); its Review button in `form.sticky_actions` | flow |
| `.draft-mark` | `ui.pill("draft", view.marks[node.id])`: the new `draft` status, keeping the word the draft gives ("new", "changed") | flow |
| `section.draft-bar`, `.draft-head`, `ul.draft-list` | `form.pending_changes(head, items, actions)` | flow |
| `form.act`, `form.add-step`, `form.decide`, `form.inline-form`, `.field`, `.field.wide`, `.setting`, `.setting.submit`, `.setting>.label`, `fieldset.setting`, `div.settings`, `form.settings`, `.with-unit`, `.unit`, `.help`, `.hint`, `.src`, `.sticky-submit`, `.actions` | `form.field`, `form.form_grid`, `form.sticky_actions` | flow, step panel, setup, act, settings, confirm, decide |
| `fieldset.boxes`, `label.check` | `form.checks` (TAP-high rows, 20 px boxes) | act, settings, decide |
| `button[aria-busy="true"]` and its `spin` | `FORM_CSS` (the busy state every submit shows; `desk.js` sets the attribute) | every form |
| `form.inline`, `form.move-to`, `.place-row`, `.panel .change` | `form.inline_form` (its controls TAP high: the old 36 px select grows) | step panel |
| `a.add-tile`, `a.add-stage` | `form.add_link` | flow |
| `.danger-zone` | `form.danger_zone` | step panel |
| `ul.actions-list` | `ui.table` (phase, action, its button) | step panel |
| `.full-page`, `iframe.kept-page`, `.drawer.has-page`, `.panel-foot`, `.decide` | `detail.kept_page`; the drawer's width and the queue's action row belong to `ui.panel`/`ui.queue` in `html.py` | decide, Inbox drawer |
| `label.choice`, `.choice-grid`, `.choice-name`, `.choice-does`, `label.choice[hidden]` | `form.choice_grid(find=…)` (keeps the filter box and its hidden rule) | add-step |
| `section`, `section.view`, `p.finding`, `.grid`, `.panel`, `button`, `.face-agent`, `.stage-tools-body`, `details.flow-settings` | Deleted where `ui.CSS` already owns the element (the "never restates a rule" test names them); what is left moves to `ui.CSS` with the component that writes it | all |
| `details.more`, `details.add`, `details.add>summary`, `details.stage-tools`, `ul.tool-groups` | `ui.details` (one disclosure) | flow, step panel |
| `details.info`, `.info-body` | `detail.info(text)` (the ⓘ popover, no script) | flow, run, Overview |
| `pre.text`, `pre.text.small`, `pre.text.brief`, `.summary` | `detail.codeblock(text, small=…, tall=…)` | engine, deploy, skill, run, confirm-settings |
| `ul.chips` (in the step panel and setup) | `detail.tags(items)`; the Inbox's filter chips are `ui.chips` and stay with #400, built before this task | step panel, setup |
| `.share`, `svg.bar`, `.pct`, `ul.meters`, `figure.days` | `ui.shares`, `ui.bars` (exist) and `detail.meter`, which takes the budget's state (a status key) and draws its mark | flow, costs, Overview |
| `.trow`, `.timeline`, `.tname` | `detail.timeline(rows)` | CI pipeline |
| `.artifact`, `.output` | `detail.artifact(label, href)` and `ui.details` | run |
| `div.meta`, `div.schedule` | `page_head(meta=…)` | flow, run, fleet |
| `.face`, `.n`, `.progress`, `.arrow` | `ui.pill` for a step's face; `ui.progress` | run, flow |
| `.pgraph`, `.pstage`, `.pjob`, `.pconn`, `.pname`, `table.flowt`, `.stage-name`, `.out-row`, `.plain-table`, `.nowrap`, `.face-event`, `.face-gate`, `.face-production`, `.face-script` | **Deleted**: no page writes them today (grep shows no use) | none |
| `ul.plain`, `ul.draft-list` items | `detail.plain_list(items)`, its rule in `DETAIL_CSS` | Overview, engine, deploy, flow, run, decide (today written by hand in `pages.py`, `overview.py`, `ci_pages.py` and `inbox_pages.py`) |
| `ul.needs`, `ul.runs`, `.row`, `.links` | **Deleted** once the lists of #400 to #404 have moved (no moved page writes them; the dead-rule grep confirms it at build) | none |

Every selector of `pages.STYLE` is in one row above. A moved rule keeps its meaning: sizes and colours stay tokens;
only the owner changes. Two rules grow to the tap size on purpose: `form.inline select` (36 px today) and the add
links already at 44 px now read `var(--tap)`.

### Each page

| Page | Head | Body from |
|---|---|---|
| Run | back link, state pill, subject; `More actions`: Resume, Stop, log | `ui.facts(grid)`, `callout` for "why it ended", `ui.flowchart`, `ui.table` with `Fold` per step, `detail.artifact` |
| Flow, Add step, Skill, Setup, Templates | back, name, schedule state as `meta` | `ui.tabs` (Steps, Runs, Settings), `form.form_grid`, `form.choice_grid(find=…)`, `ui.flowchart` with `ui.pill("draft", …)` on a changed step, `form.pending_changes`, step panel via `ui.panel` with `form.inline_form`, `form.add_link`, `form.danger_zone` |
| Overview | title and read time | `ui.strip`, `ui.tiles`, `ui.rail`, `ui.queue`, `detail.plain_list`; notices are `callout`; the budget's mark from its status key |
| Flows (base flow, entry) | as Flow | as Flow |
| CI project, pipeline | project head and tabs; pipeline: back, state pill | `detail.timeline`, `ui.flowchart` for the stage graph, `ui.table` |
| Engine, Deploy, Fleet | System tabs | `ui.table`, `ui.facts`, `detail.codeblock`, `ui.menu` for row actions |
| Production (both) | project tab / `Production` list head | `ui.table` per product, `ui.facts`, `ui.section` |
| Costs (Desk) and `costpage.render` | head with period | `ui.strip`, `detail.meter`, `ui.bars`, `ui.table` (grouping is #403) |
| Confirm, message, error | back link, title | `ui.card` (the one dialog) with `form.sticky_actions` |
| Task forms, Decide | back, title | `form.form_grid`, `form.field`, `form.checks`, `callout`; Decide adds `detail.kept_page` |
| Report page | host frame only | the frame document gets the tokens; template reads `var(--…)` |

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where new rules live | Two new modules, `ui/form.py` and `ui/detail.py`, each with its CSS, beside `html.py` and `frame.py` | `html.py` is 1588 lines; a form and a detail part are separate duties; the pattern (`FRAME_CSS` served after `CSS`) exists |
| What counts as "old styles" | Every rule of `pages.STYLE` is either moved into a component or deleted; none stays in a page | Foundation first (rule 1): one owner of the look |
| Dead rules | Deleted, not moved | Grep over the desk and the costs page finds no user of `.pgraph`, `table.flowt`, `.stage-name` and the rest listed above |
| How a page is looked at | Sample pages from the real page functions at `/sample/<page>` | `[look]` serves a preview with no engine; looking at `/design` alone would prove components, not pages |
| Guard | A class a page writes must be defined by a served sheet or read by `desk.js`; a page file may hold no stylesheet | Catches the class of drift (a page styling itself), not each instance |
| Report template | Gets tokens injected into the frame document; its own `:root` goes | A template inside a sandboxed frame cannot link a stylesheet; injection keeps one owner. A project template that keeps its own `:root` still works (it comes later in the cascade) |
| Backlog board `STYLE` | Left to #401/#404 | They rebuild the board's lists on `listview`; styling it twice would be waste |

### Code examples

```python
# plugins/factory/sfactory/ui/detail.py
"""Parts a detail page shows beside facts and tables: a callout, an info popover, a code block, tags, a meter, a
timeline. Tokens only (sfactory/ui/tokens.py); a tone always comes with its mark's shape and word (sfactory/status.py)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .. import status
from . import html as ui


def callout(state: str, body: str, title: str, *, live: bool = False) -> str:
    """A sentence the page needs read before anything else: why a run ended, what a change will do. `state` is a status
    key (sfactory/status.py owns its shape, word and tone, so this module keeps no tone list of its own); `title` is
    the word beside the mark, so the tone is never colour alone. `live` for the result of what the person just did
    ("Started", "Sent", "PR open"): a screen reader announces it (role=status), as the notices do today."""
    if state not in status.STATUSES:
        raise ValueError(f"callout state {state!r}: not a status key (sfactory/status.py)")
    tone, role = status.STATUSES[state].tone, "status" if live else "note"
    return f'<div class="callout tone-{tone}" role="{role}"><strong>{ui.mark(state, title)}</strong> {body}</div>'


def info(text_html: str, label: str = "More about this") -> str:
    """The ⓘ beside a title: a popover of explanation (details/summary, no script). Text is HTML the caller escaped."""
    return (f'<details class="info"><summary aria-label="{ui.e(label)}">ⓘ</summary>'
            f'<div class="info-body">{text_html}</div></details>')


def codeblock(text: str, small: bool = False, tall: bool = False) -> str:
    """Preformatted text that wraps: a log, a brief, a diff. `tall` limits the height and scrolls."""
    cls = "code" + (" small" if small else "") + (" tall" if tall else "")
    return f'<pre class="{cls}">{ui.e(text)}</pre>'


def tags(items: Iterable[str]) -> str:
    """A short run of names (tools, labels), each in mono."""
    return '<ul class="tags">' + "".join(f"<li><code>{ui.e(x)}</code></li>" for x in items) + "</ul>"


def kept_page(href: str, title: str) -> str:
    """A page a step kept (a report), framed at 70% of the screen's height with a link to open it whole."""
    return (f'<p class="full-page"><a href="{ui.e(href)}">Open {ui.e(title)} on its own page</a></p>'
            f'<iframe class="kept-page" src="{ui.e(href)}" title="{ui.e(title)}" sandbox></iframe>')


def artifact(label: str, href: str) -> str:
    """A file a step kept, as a link with a border."""
    return f'<a class="artifact" href="{ui.e(href)}">{ui.e(label)}</a>'


BUDGET_STATES = ("within", "approaching", "near", "over")  # status keys, rising


def plain_list(items: Iterable[str]) -> str:
    """A list with no bullets, one item a line, a rule between them (items are HTML the caller escaped)."""
    return '<ul class="plain">' + "".join(f"<li>{x}</li>" for x in items) + "</ul>"


def meter(part: float, whole: float, label: str, state: str = "", word: str = "") -> str:
    """How much of a whole: a bar with its figure in words (never a colour alone). `state` is a budget's state
    (`within`, `approaching`, `near`, `over`): these are status keys already (sfactory/status.py owns their shape,
    word and tone), so no page keeps a map of its own. An unknown whole draws no bar."""
    if state and state not in BUDGET_STATES:
        raise ValueError(f"meter state {state!r}: one of {', '.join(BUDGET_STATES)}")
    sign = f"{ui.mark(state, word or None)} " if state else ""
    if whole <= 0:
        return f'{sign}<span class="note">{ui.e(label)}</span>'
    share = max(0.0, min(1.0, part / whole))
    return (f'{sign}<span class="meter" role="meter" aria-valuemin="0" aria-valuemax="100" '
            f'aria-valuenow="{share * 100:.0f}" aria-label="{ui.e(label)}">'
            f'<span class="fill" data-pct="{round(share * 20) * 5}"></span></span><span class="note">{ui.e(label)}</span>')


@dataclass(frozen=True)
class Bar:
    name: str
    queued: float  # 0..1 of the whole span: when the job was created
    started: float  # when it began to run (equal to `queued` when it did not wait)
    ended: float
    took: str  # "4 min", read at the precision a decision needs
    waited: str = ""  # "3 min" when it waited before it ran: drawn dashed, and said in words


def _place(start: float, end: float) -> str:
    """A segment's place as classes in steps of five; at least one step wide and never past the right edge."""
    left = min(95, round(start * 20) * 5)
    return f"at-{left} span-{min(max(5, round((end - start) * 20) * 5), 100 - left)}"


def timeline(rows: Sequence[Bar]) -> str:
    """When each job waited and ran within its pipeline: a name, a dashed segment for the wait and a solid one for the
    run on the same track, and the figure in words ("waited 3 min, took 4 min"), which is also the track's name for a
    screen reader. A place is a class (`at-N`, `span-N`), not an inline style: the Desk's CSP allows none."""
    out = []
    for r in rows:
        said = f"waited {r.waited}, took {r.took}" if r.waited else f"took {r.took}"
        wait = f'<span class="seg wait {_place(r.queued, r.started)}"></span>' if r.waited else ""
        out.append(f'<div class="trow"><span class="tname">{ui.e(r.name)}</span>'
                   f'<span class="track" role="img" aria-label="{ui.e(said)}">{wait}'
                   f'<span class="seg run {_place(r.started, r.ended)}"></span></span>'
                   f'<span class="num">{ui.e(said)}</span></div>')
    return '<div class="timeline">' + "".join(out) + "</div>"


def _positions() -> str:
    return "".join(f".at-{n}{{left:{n}%}}.span-{n}{{width:{n}%}}\n" for n in range(0, 105, 5))


DETAIL_CSS = """
.callout{border:1px solid var(--border);border-left:4px solid var(--line);border-radius:var(--radius);
padding:var(--space-s) var(--space-m);background:var(--card);margin:var(--space-s) 0}
.callout.tone-attention{border-left-color:var(--warn)}.callout.tone-negative{border-left-color:var(--danger)}
ul.plain{list-style:none;padding:0;margin:var(--space-xs) 0}
ul.plain li{padding:var(--space-xs) 0;border-bottom:1px solid var(--border)}ul.plain li:last-child{border-bottom:0}
details.info{display:inline-block;position:relative}
details.info>summary{list-style:none;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;
min-width:var(--control);min-height:var(--control);border-radius:var(--radius);color:var(--ink)}
details.info>summary::-webkit-details-marker{display:none}
details.info[open]>.info-body{position:absolute;z-index:5;left:0;top:var(--control);width:min(520px,80vw);
background:var(--card);border:1px solid var(--border);border-radius:var(--radius);padding:var(--space-s) var(--space-m);
font-size:var(--size-note);color:var(--fg);box-shadow:0 6px 24px var(--shadow)}
pre.code{white-space:pre-wrap;overflow-wrap:anywhere;font:var(--size-note)/1.45 var(--mono);background:var(--card);
border:1px solid var(--border);border-radius:var(--radius);padding:var(--space-s) var(--space-m);margin:var(--space-s) 0}
pre.code.small{padding:var(--space-xs) var(--space-s)}
pre.code.tall{max-height:60vh;overflow:auto}
ul.tags{list-style:none;padding:0;margin:var(--space-xs) 0;display:flex;flex-wrap:wrap;gap:var(--space-xs)}
ul.tags li code{border:1px solid var(--border);border-radius:var(--radius);padding:2px 6px;display:inline-block}
.full-page{margin:0}.full-page a{display:inline-flex;align-items:center;min-height:var(--tap)}
iframe.kept-page{display:block;width:100%;height:70vh;resize:vertical;border:1px solid var(--border);
border-radius:var(--radius)}
a.artifact{display:inline-flex;align-items:center;min-height:var(--control);border:1px solid var(--border);
border-radius:var(--radius);padding:0 var(--space-s);margin:0 var(--space-xs) var(--space-xs) 0;text-decoration:none}
.meter{display:inline-block;width:90px;height:8px;background:var(--track);vertical-align:middle;margin-right:var(--space-s)}
.meter .fill{display:block;height:100%;background:var(--ink)}
.timeline{display:grid;gap:var(--space-xs)}
.trow{display:grid;grid-template-columns:minmax(90px,220px) 1fr auto;gap:var(--space-s);align-items:center;
font-size:var(--size-note)}
.trow .tname{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.trow .track{position:relative;display:block;height:14px;background:var(--track)}
.trow .seg{position:absolute;top:0;height:100%}
.trow .seg.run{background:var(--ink)}
.trow .seg.wait{background:transparent;border-top:3px dashed var(--muted);height:0;top:6px}
.trow .num{text-align:right;font-variant-numeric:tabular-nums}
@media (max-width:640px){.trow{grid-template-columns:1fr auto}.trow .track{grid-column:1/-1;grid-row:2}}
""" + "".join(f".fill[data-pct='{n}']{{width:{n}%}}\n" for n in range(0, 105, 5)) + _positions()
```

```python
# plugins/factory/sfactory/ui/form.py
"""Inputs, settings and forms: one grid, one field, tick boxes, one sticky action row, the busy state of a submit. Tokens only (sfactory/ui/tokens.py); a
text box is TAP high and SIZES["input"] on a phone (ui.CSS), so no page sizes an input."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from . import html as ui


def field(label: str, control: str, *, help: str = "", wide: bool = False, for_id: str = "") -> str:
    """One labelled setting: its label above, its control (HTML the caller built, carrying `id=for_id`), its help below.
    With `for_id` the label is tied to the control, so tapping it focuses the control and a screen reader names it;
    without, the label is a heading for a group (tick boxes). `wide` takes the row."""
    tag = "label" if for_id else "div"
    target = f' for="{ui.e(for_id)}"' if for_id else ""
    note = f'<span class="help">{ui.e(help)}</span>' if help else ""
    return f'<div class="setting{" wide" if wide else ""}"><{tag}{target}>{ui.e(label)}</{tag}>{control}{note}</div>'


def form_grid(fields: Iterable[str], action: str = "", token_field: str = "", submit: str = "") -> str:
    """Fields in as many columns as fit, one column on a phone, then the submit row. With `action`, a POST form."""
    inner = f'<div class="settings">{"".join(fields)}</div>{submit}'
    if not action:
        return inner
    return f'<form class="settings-form" method="post" action="{ui.e(action)}">{token_field}{inner}</form>'


@dataclass(frozen=True)
class Choice:
    value: str
    name: str
    does: str


def choice_grid(group: str, legend: str, choices: Sequence[Choice], picked: str = "", find: str = "") -> str:
    """Pick one of a few by name and one line of what it does (the add-step page). Radio inputs, so no script to pick.
    `find` (a label, e.g. "Find a step") adds the search box desk.js already serves (`data-filter`): it hides the
    choices that do not match with the `hidden` attribute, which FORM_CSS keeps honoured on a grid cell."""
    cells = "".join(
        f'<label class="choice"><input type="radio" name="{ui.e(group)}" value="{ui.e(c.value)}"'
        f'{" checked" if c.value == picked else ""}><span class="choice-name">{ui.e(c.name)}</span>'
        f'<span class="choice-does">{ui.e(c.does)}</span></label>' for c in choices)
    box = (f'<input type="search" class="filter" aria-label="{ui.e(find)}" placeholder="{ui.e(find)}" data-filter="label.choice">'
           if find else "")
    return (f'<fieldset class="choices"><legend>{ui.e(legend)}</legend>{box}'
            f'<div class="choice-grid">{cells}</div></fieldset>')


def checks(group: str, legend: str, items: Sequence[tuple[str, str, bool]]) -> str:
    """Tick boxes (value, word, ticked): one TAP-high row each, the box 20 px, the whole row the target."""
    rows = "".join(f'<label class="check"><input type="checkbox" name="{ui.e(group)}" value="{ui.e(v)}"'
                   f'{" checked" if on else ""}>{ui.e(w)}</label>' for v, w, on in items)
    return f'<fieldset class="checks"><legend>{ui.e(legend)}</legend>{rows}</fieldset>'


def inline_form(action: str, token_field: str, controls: str) -> str:
    """A one-line POST form beside other content (move a step, pick a place): its controls TAP high."""
    return f'<form class="inline" method="post" action="{ui.e(action)}">{token_field}{controls}</form>'


def add_link(href: str, label: str) -> str:
    """"+ Add …": a quiet link that adds a thing where it shows, TAP high."""
    return f'<a class="add" href="{ui.e(href)}">+ {ui.e(label)}</a>'


def danger_zone(body: str) -> str:
    """The destructive action of a panel or form (remove, delete), set apart below a rule."""
    return f'<div class="danger-zone">{body}</div>'


def pending_changes(head: str, items: Iterable[str], actions: str) -> str:
    """Changes made but not yet published (the flow designer's draft): a sticky bar with how many, the list folded,
    and its actions (Review, Publish, Discard). `head` and `items` are HTML the caller escaped."""
    return (f'<section class="pending" aria-label="Changes not published"><div class="pending-head">{head}{actions}'
            f'</div><details><summary>Show the changes</summary><ul class="plain">{"".join(items)}</ul></details>'
            f'</section>')


def sticky_actions(*buttons: str) -> str:
    """The submit row of a long form: stays in view, above the phone's bottom bar."""
    return f'<div class="sticky-actions">{"".join(buttons)}</div>'


FORM_CSS = """
.settings{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:var(--space-m) var(--space-l);
margin:var(--space-xs) 0}
.setting{display:flex;flex-direction:column;gap:var(--space-xs);min-width:0}
.setting.wide{grid-column:1/-1}
.setting>label,.setting>div:first-child{font-size:var(--size-note);color:var(--muted)}
.setting select,.setting input[type=text],.setting textarea{width:100%}
.setting .help{font-size:var(--size-label);color:var(--muted);max-width:60ch}
fieldset.choices{border:0;padding:0;margin:0 0 var(--space-m)}
fieldset.choices legend{font-size:var(--size-label);font-weight:600;color:var(--muted);margin-bottom:var(--space-s)}
.choice-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:var(--space-s)}
label.choice{display:grid;grid-template-columns:auto 1fr;gap:2px var(--space-s);align-items:start;
padding:var(--space-s) var(--space-m);border:1px solid var(--border);border-radius:var(--radius);cursor:pointer;
background:var(--card);min-height:var(--tap)}
label.choice:has(input:checked){border-color:var(--ink)}
label.choice input{grid-row:1/3}
label.choice[hidden]{display:none}
.choice-name{font-weight:600}
.choice-does{font-size:var(--size-note);color:var(--muted);grid-column:2}
.sticky-actions{position:sticky;bottom:0;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-m);
padding:var(--space-m) 0;background:var(--bg);border-top:1px solid var(--border)}
fieldset.checks{border:0;padding:0;margin:0}
fieldset.checks legend{font-size:var(--size-note);color:var(--muted)}
label.check{display:flex;gap:var(--space-s);align-items:center;min-height:var(--tap)}
label.check input{width:20px;height:20px}
form.inline{display:inline-flex;flex-wrap:wrap;align-items:center;gap:var(--space-xs);margin:0}
form.inline select,form.inline button{min-height:var(--tap)}
a.add{display:inline-flex;align-items:center;min-height:var(--tap);font-size:var(--size-note)}
.danger-zone{margin-top:var(--space-m);padding-top:var(--space-s);border-top:1px solid var(--border)}
section.pending{position:sticky;top:0;z-index:20;background:var(--card);border:1px solid var(--ink);
border-radius:var(--radius);padding:var(--space-s) var(--space-m);margin-bottom:var(--space-m)}
.pending-head{display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s) var(--space-m)}
button[aria-busy="true"]::before{content:"";display:inline-block;width:.8em;height:.8em;margin-right:.45em;
vertical-align:-.1em;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;
animation:spin .8s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
@media (prefers-reduced-motion:reduce){button[aria-busy="true"]::before{animation:none;border-right-color:currentColor}}
@media (max-width:900px){.sticky-actions{bottom:var(--top-height)}}
@media (max-width:640px){.settings{grid-template-columns:1fr}}
"""
```

```python
# engine/engine/desk/pages.py: run_page's head and body after the move (the other pages follow this shape).
def run_page(settings: EngineSettings, view: ops.FlowView, run: dict[str, Any], actions_done: list[dict[str, Any]],
             plan: ops.EntryPlan | None = None) -> str:
    by_id = {x["id"]: x for x in view.plan}
    acts: dict[int, list[dict[str, Any]]] = {}
    for a in actions_done:
        acts.setdefault(int(a["seq"]), []).append(a)
    rows: list[Any] = []
    for s in run["steps"]:
        entry = by_id.get(s["step"], {"id": s["step"], "name": s["step"], "kind": "agent"})
        did = "".join(f'<li>{e(a["phase"])}: {e(a["name"])} · exit {e(a["code"])} · {took(a["seconds"])}</li>'
                      for a in acts.get(int(s["seq"]), []))
        attempt = "" if s["attempt"] == 1 else f' <span class="note">(attempt {s["attempt"]})</span>'
        rows.append([str(s["seq"]), f'<strong>{e(entry["name"])}</strong>{attempt}' + (f"<ul>{did}</ul>" if did else ""),
                     face(entry), when(datetime.fromisoformat(s["begun"]), settings), took(s["seconds"]),
                     e(model_word(s["model"])) if s["model"] else "—", count(s["tokens"]), usd(s["cost"]),
                     result_mark(s["result"], bool(s.get("auto")))])
        if s.get("outputs"):
            rows.append(ui.Wide(output_html(run["id"], s)))
    length = (took((datetime.fromisoformat(run["ended"]) - datetime.fromisoformat(run["started"])).total_seconds())
              if run["ended"] else "still running")
    on = f'{run["target"]} {run["subject"]}' if run["subject"] else "the project"
    state = (mark("paused", runlog_holds(run["held"])) if run.get("held") and not run["ended"]
             else result_mark(run["result"]))
    facts_ = [("Flow", e(view.name)), ("On", f"<strong>{e(on)}</strong>"), ("Started by", e(run.get("who") or "—")),
              ("Took", e(length)), ("Cost", f'{usd(run["cost"])} <span class="note">({e(run["billing"])})</span>'),
              ("Tokens", count(run["tokens"]))]
    why = ui_detail.callout("failed", e(run["why"]), "Why it ended") if run.get("why") else ""
    because = f'<p class="note">Why it started: {e(run["started_because"])}</p>' if run.get("started_because") else ""
    steps = table([Col("#", num=True, phone=False), Col("Step", phone=False), Col("Kind"), Col("Started"),
                   Col("Took", num=True), Col("Model"), Col("Tokens", num=True), Col("Cost", num=True),
                   Col("Result")], rows)
    body = (ui.facts(facts_, grid=True) + because + why
            + part("Steps", (run_picture(plan, run["steps"]) if plan else "") + steps,
                   ui_detail.info(RUN_EXPLAINED.format(id=e(run["id"])))))
    menu_items = []
    if run.get("executor") == "engine":  # its agent sessions' output stays where it ran, in the run's log
        menu_items.append(link("/log?" + urlencode({"run": run["id"]}), "The run’s log"))
    if run.get("resumable"):
        menu_items.append(confirm_button("flow-resume", {"run": run["id"]}, "Resume…", quiet=True))
    if not run["ended"]:  # ending a run is never the page's main thing
        menu_items.append(confirm_button("flow-stop", {"run": run["id"]}, "Stop…", quiet=True))
    head = partial(ui_frame.page_head, status=state, more=menu_items)
    return layout(f"Run · {run['subject'] or run['id']}", "/runs", settings, None, body, head=head,
                  project=view.project_id, back=tab_back(view.project_id, "runs"))


RUN_EXPLAINED = ("Run <code>{id}</code>. A step's tokens and cost are its session's turns while the step was open. "
                 "An action's output stays with whoever ran the step; the run keeps its exit code and time. Under each "
                 "step, what it left: its commit (one per step, its files sorted by kind) and the files it kept.")
```

```python
# plugins/factory/sfactory/ui/frame.py: page_head gains `meta`, the line under a detail page's title.
def page_head(title: str, *, count: int | None = None, back: tuple[str, str] = ("", ""), status: str = "",
              read: str = "", refresh: str = "", pills: str = "", primary: str = "",
              more: Sequence[str] = (), meta: str = "") -> str:
    """A page's title line. A list: `count` leads the title ("6 Schedules"), with `refresh` (the page's own address),
    `read` (how current, HTML), `pills` (`status_counts`) and one `primary` button (HTML) at the right. A detail page:
    `back` (label, address), `status` (a pill) before the name, `primary`, `more` behind "More actions", and `meta`
    (HTML: trigger, department, last run) as one muted line under the title."""
    link = f'<a class="back" href="{e(back[1])}">‹ {e(back[0])}</a>' if back[1] else ""
    name = f"{count:,} {e(title)}" if count is not None else e(title)
    again = f'<a href="{e(refresh)}">Refresh</a>' if refresh else ""
    acts = primary
    if more:
        acts += menu("More actions", "<ul>" + "".join(f"<li>{m}</li>" for m in more) + "</ul>", "end", "frame")
    current = f'<span class="head-read">{again}{read}</span>' if again or read else ""
    line = f'<p class="head-meta">{meta}</p>' if meta else ""
    return (f'{link}<div class="page-head">{status}<h1>{name}</h1>{current}{pills}'
            f'<div class="head-actions">{acts}</div>{line}</div>')
```

```python
# engine/engine/desk/samples.py
"""Sample data for every page that moved onto the design system, so a look (`[look]`, desk/preview.py) and a test
open the real page function with no engine. No figure is real. A sample is built from the real `ops` types: a page that
reads a field a type no longer has fails here, not on a screen."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

from engine import ops
from engine.desk import pages
from engine.settings import EngineSettings

PageFn = Callable[[EngineSettings], str]


NOW = datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)  # every sample's "now" and the base of its timestamps


def settings() -> pages.DeskSettings:
    """A fixed zone, so a look taken on any host at any time draws the same page."""
    return pages.framed(EngineSettings(time_zone="UTC"),
                        ops.FrameState(("acme/shop", "acme/site"), (("acme/shop", 1),)))


def run() -> str:
    """The run page for one finished run: three steps, one with kept outputs, one that failed with a reason."""
    return pages.run_page(settings(), flow_view(), run_record(), [], None)


def run_going() -> str:
    """A run still going and resumable: the page shows Stop, Resume and the log behind "More actions"."""
    return pages.run_page(settings(), flow_view(), run_record(ended=False, resumable=True, executor="engine"), [], None)


# one entry per moved page; the build adds each as its page moves. A page that reads the clock takes NOW.
PAGES: dict[str, Callable[[], str]] = {"run": run, "run-going": run_going}

# flow_view() and run_record(**over) are written by the build from the real constructors (ops.FlowView, runlog's run
# shape): a feature-delivery flow of design, build and approve in `acme/shop`. Their field values are not set here
# because the types are large; the test that renders every sample fails if one is incomplete.
```

```python
# engine/engine/desk/preview.py: answer() serves /sample/<page> besides /design.
def answer(target: str) -> tuple[str, str] | None:
    """(body, content type) of an address, or None."""
    url = urlsplit(target)
    if url.path == "/desk.css":
        return assets.STYLE, "text/css"
    if url.path == "/desk.js":
        return assets.SCRIPT, "text/javascript"
    if url.path.startswith("/sample/") and (page := samples.PAGES.get(url.path.removeprefix("/sample/"))):
        return page(), "text/html"
    if url.path not in ("/", "/design"):
        return None
    args = dict(parse_qsl(url.query))
    main = design_page.head("Sample runs") + design_page.body(args)
    return pages.document("Sample runs", "", main, pages.sections(SAMPLES), STATUS), "text/html"
```

```python
# tests/test_design_system.py: the guard. Add after PAGES and before the tests; replace the "until each moves" comments
# that this task ends (OLD_FILTERS stays: #400 and #401 own it).
DESK = ROOT / "engine" / "engine" / "desk"
OLD_SELECTORS = ("table.flowt", ".pgraph", ".pstage", ".pjob", ".pconn", ".pname", "td.nowrap", ".plain-table",
                 "tr.out-row", ".stage-name", ".face-event", ".face-gate", ".face-production", ".face-script",
                 "div.meta", "div.schedule", ".draft-strip", "details.more", "pre.text", "ul.chips")
# A ratchet on the component sheets: green at checklist item 1 (it reads no `pages.py`) and kept green. What keeps rules
# out of `pages.py` is test 1, red at item 1. `form.act` is not listed: the board's own `.bsource form.act` stays (#401).
OWN_SHEET = {"backlog_pages.py"}  # the board's lists: #401 and #404 move them, and this entry goes with them
COSTPAGE = ROOT / "plugins" / "factory" / "sfactory" / "costpage.py"  # its own sheet holds the export's grid and no more
CLASS = re.compile(r'class="([^"{}]+)"')
SCRIPT_TEXT = re.compile(r'^(?:SCRIPT|JS)(?:: str)? = [^\n]*"""(.*?)"""', re.S | re.M)  # tests/ never imports the engine


def served_selectors() -> str:
    return " ".join(sel for path in [UI, FRAME_PY, UI.with_name("form.py"), UI.with_name("detail.py"),
                                     UI.parent.parent / "status.py", DESK / "backlog_pages.py"]
                    for css in stylesheets(path) for _, sel in rules(css))


def script_text() -> str:
    """The text of the Desk's scripts only (pages.SCRIPT, backlog_pages.SCRIPT, ui.JS), not the files around them."""
    return "".join(m for path in (DESK / "pages.py", DESK / "backlog_pages.py", UI)
                   for m in SCRIPT_TEXT.findall(path.read_text()))


def names(text: str, name: str) -> bool:
    """`name` appears in `text` as a whole class name, not inside a longer one (`row` is not `rows`)."""
    return re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text) is not None


class TestEveryPageIsTheSystems(unittest.TestCase):
    def test_a_page_carries_no_stylesheet_of_its_own(self):
        for path in PAGES:
            if path.parent == DESK and path.name not in OWN_SHEET:
                self.assertEqual(stylesheets(path), [], f"{path.name}: a page's rules belong in sfactory/ui")

    def test_the_costs_export_styles_its_grid_only(self):
        self.assertTrue(stylesheets(COSTPAGE), "costpage.py: its grid sheet is not found (renamed?)")
        for css in stylesheets(COSTPAGE):
            for _, sel in rules(css):
                self.assertTrue(sel.lstrip().startswith(".cost-grid"), f"costpage.py: {sel!r} belongs in sfactory/ui")

    def test_no_old_rule_comes_back(self):
        served = served_selectors()
        for old in OLD_SELECTORS:
            self.assertNotIn(old, served, f"{old}: its meaning is a component in sfactory/ui")

    def test_every_class_a_page_writes_is_styled_or_read_by_the_script(self):
        # A class built at run time (`tone-{tone}`) is skipped here; the component tests (7, 8) check those.
        served, script = served_selectors(), script_text()
        for path in PAGES:
            for classes in CLASS.findall(path.read_text()):
                for name in classes.split():
                    if names(script, name):  # a class only the script reads
                        continue
                    self.assertRegex(served, rf"\.{re.escape(name)}(?![\w-])",
                                     f"{path.name}: class {name!r} is defined in no served stylesheet")
```

## Constraints & Verification

- **Names.** New modules `ui/form.py` and `ui/detail.py`; functions as in the examples. A page function keeps its name
  and signature (callers in `server.py` do not change). Sample page keys: `run`, `run-going`, `flow`,
  `add-step`, `skill`, `setup`, `templates`, `overview`, `flows`, `ci`, `ci-pipeline`, `engine`, `deploy`, `production`,
  `fleet`, `costs`, `confirm`, `confirm-settings`, `message`, `error`, `act`, `new-task`, `settings`, `decide`, `report`.
  Each has a look.
- **Imports.** Pages import components as `from engine.factory import ui, ui_frame` and add `ui_form`, `ui_detail`
  to `engine/engine/factory.py` (and its `__all__`); never `sfactory.ui` directly.
- **No inline style, no colour, no size in a page** (CSP; rule 6 and the existing guards). A bar's width or a timeline
  position is a class from the component's own steps of five.
- **Dead rules are deleted, not moved.** Before deleting a selector, grep the desk and the costs page for its class; a
  hit means a page still uses it and it moves into a component first.
- **Behaviour is unchanged.** Every action still posts to the same address with the same fields; the form's hidden
  token field stays (`pages.hidden`). No route, no query name and no stored value changes, so no migration.
- **Errors.** `callout` raises `ValueError` on a state `status.py` lacks and `meter` on a budget state outside
  `BUDGET_STATES` (build-time mistakes, caught by the contract tests), never at render for a user. `meter` with a whole
  of 0 or less draws no bar and says the label.
- **The report template** is an overridable file (`overlay`): a project's copy that keeps its own `:root` must still
  render; the factory's starter has no `:root`. `layout.lint` must pass the new starter.
- **Do not** edit the backlog board's rules, `ui.chips`, `form.bfilters` (#400, #401), add a library, add a script, or
  restate a rule the design-system doc already states.
- **Gate:** `factory verify` (it runs the unit tests, skillcheck, `os check`, and the runtime and engine suites with
  mypy). Run `python3 -m skillcheck . --strict` after touching the data-presentation skill.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | A page carries no stylesheet | `tests/test_design_system.py` | unit | Every desk page file but the board's holds no stylesheet; the costs export's own sheet styles its grid only |
| 2 | No old rule comes back | `tests/test_design_system.py` | unit | None of `OLD_SELECTORS` in any served sheet |
| 3 | Every class is styled | `tests/test_design_system.py` | unit | A class written in a page is defined in a served sheet or read by a script's own text (whole names, not substrings); a page writing an unstyled class fails it |
| 4 | New sheets parse and own no duplicate | `tests/test_design_system.py` | unit | `form.py` and `detail.py` join `test_every_stylesheet_parses` and the "never restates a rule" test |
| 5 | Callout | `tests/test_ui_form_detail.py` | unit | A callout for `failed`, `waiting` and `unknown` shows that status's shape and the given word; a key `status.py` lacks raises; the body is HTML as given; `live=True` gives `role="status"`, else `role="note"` |
| 6 | Meter, timeline, plain list | `tests/test_ui_form_detail.py` | unit | A whole of 0 draws no bar; 1 of 4 reads 25 in `aria-valuenow` and `data-pct` 25; 1 of 3 reads 33 and `data-pct` 35 (0.333 × 20 = 6.67, rounds to 7 steps of five); 5 of 4 (over budget) clamps to 100 and shows the `over` mark and "Over limit"; each budget state shows its status mark and word, an unknown state raises; a position is a class, never `style=`; a job that waited and ran draws a dashed and a solid segment and reads "waited 3 min, took 4 min" in its figure and the track's `aria-label`; a job starting at the very end still draws a visible segment (left at most 95); `plain_list` keeps its items' HTML; every class `detail` writes is defined in `DETAIL_CSS`, `ui.CSS` or `MARK_CSS` |
| 7 | Field and form grid | `tests/test_ui_form_detail.py` | unit | With `for_id` the label's `for` equals the control's `id`; escaped text; a POST form carries its token field |
| 8 | Choice grid, checks, form states | `tests/test_ui_form_detail.py` | unit | Radios share one name; only the picked is checked; `find` adds the `data-filter` box and `FORM_CSS` keeps `label.choice[hidden]{display:none}`; `checks` rows and `form.inline` controls are `var(--tap)` high; `FORM_CSS` holds the `button[aria-busy="true"]` rule; `label.choice`, `a.add`, `.full-page a` reach `var(--tap)` and `details.info>summary` `var(--control)`; every class `form` writes is defined in `FORM_CSS`, `DETAIL_CSS` or `ui.CSS`; `ui.pill("draft", "changed")` shows the `draft` shape and "changed", never "Unknown" |
| 9 | Page head `meta` | `tests/test_design_system.py` | unit | `meta` renders under the title; absent when empty |
| 10 | Every sample page renders in the frame | `engine/tests/test_desk_samples.py` | unit | Every key under Constraints is in `samples.PAGES` and every `/sample/` look names a key that exists; each page has one `<main class="wrap">`, one `<h1>`, no `style=`, no `<style>`, no hex colour; the run sample's failing step has its word; `run-going` has the back link to its project's runs, a pill before the `<h1>`, the facts as a grid, and Stop, Resume and "The run’s log" inside "More actions"; the flow sample's changed step carries the `draft` mark with its word |
| 10b | Action notices stay announced | `engine/tests/test_desk_samples.py` | unit | The flow page after "Started" and the flows page after "Sent" carry `role="status"` |
| 11 | Pages still act | `engine/tests/test_desk.py`, `test_flow_desk.py`, `test_ci_desk.py`, `test_production.py`, `test_fleet.py`, `test_overview.py` | integration | Existing tests keep passing: the same forms, addresses and words |
| 12 | Report frame carries tokens | `tests/test_reports.py` | unit | The frame document holds `--bg`; the starter template has no `#` colour; `layout.lint` passes |
| 13 | Costs export | `tests/test_cost.py` (existing) | unit | Renders with `ui.CSS + DETAIL_CSS` and its grid only; on a fixed sample of $30 spent of a $40 budget the meter reads `aria-valuenow="75"` and `data-pct` 75 (30 / 40), and its label text is the same before and after the move |

Reuse: `engine/tests/repo_fixture.py` for the repo views, `tests/isolation.py` first in every test module. Per
`testing.proof-plan` each acceptance criterion below is proven by the test or look named in it; per `testing.red-first`
write tests 1 to 3 before moving any page: test 1 fails on `pages.STYLE` and test 3 on each class only `pages.STYLE`
styles; test 2 is a ratchet on the component sheets and passes from the start. Tests 10 and 10b are unit tier: pure page
functions on in-memory samples, with a fixed zone and a fixed `NOW` so the before and after looks differ only by the move.

## Looks

```toml
[[look]]
id = "run"
page = "/sample/run"
wait = "main.wrap h1"

[[look]]
id = "run-going"
page = "/sample/run-going"
wait = "main.wrap h1"

[[look]]
id = "flow"
page = "/sample/flow"
wait = "main.wrap h1"

[[look]]
id = "add-step"
page = "/sample/add-step"

[[look]]
id = "overview"
page = "/sample/overview"

[[look]]
id = "flows"
page = "/sample/flows"

[[look]]
id = "ci"
page = "/sample/ci"

[[look]]
id = "ci-pipeline"
page = "/sample/ci-pipeline"

[[look]]
id = "engine"
page = "/sample/engine"

[[look]]
id = "production"
page = "/sample/production"

[[look]]
id = "fleet"
page = "/sample/fleet"

[[look]]
id = "costs"
page = "/sample/costs"

[[look]]
id = "report"
page = "/sample/report"

[[look]]
id = "skill"
page = "/sample/skill"

[[look]]
id = "setup"
page = "/sample/setup"

[[look]]
id = "templates"
page = "/sample/templates"

[[look]]
id = "deploy"
page = "/sample/deploy"

[[look]]
id = "confirm"
page = "/sample/confirm"

[[look]]
id = "confirm-settings"
page = "/sample/confirm-settings"

[[look]]
id = "message"
page = "/sample/message"

[[look]]
id = "error"
page = "/sample/error"

[[look]]
id = "act"
page = "/sample/act"

[[look]]
id = "new-task"
page = "/sample/new-task"

[[look]]
id = "settings"
page = "/sample/settings"

[[look]]
id = "decide"
page = "/sample/decide"

[[look]]
id = "components"
page = "/design"
```

Before screenshots: the build takes them on its branch once the samples module and the preview route exist (checklist
items 2 and 3) and before it changes any page; `main` has no `/sample/` route. Both sets go in the pull request.

## Implementation Checklist

1. [x] Modify `tests/test_design_system.py`: add the guard tests (1 to 4, 9) and see them fail for the right reason.
2. [x] Create `engine/desk/samples.py` with the sample for the run page and the `PAGES` map; fill `flow_view` and `run_record` from the real types.
3. [x] Modify `engine/desk/preview.py` to serve `/sample/<page>`; take the "before" looks of the pages already sampled.
4. [x] Modify `plugins/factory/sfactory/status.py`: add the `draft` status; delete `pages.METER_KEYS` and have `pages.py` and `overview.py` pass the budget states as status keys.
5. [x] Create `plugins/factory/sfactory/ui/detail.py` with its components and `DETAIL_CSS`.
6. [x] Create `plugins/factory/sfactory/ui/form.py` with its components and `FORM_CSS`.
7. [x] Modify `plugins/factory/sfactory/ui/frame.py`: `page_head(meta=…)` and the `.head-meta` rule.
8. [x] Modify `plugins/factory/sfactory/ui/html.py`: fold `details.more` into `details`; remove CSS the new modules own.
9. [x] Modify `engine/engine/factory.py` and `engine/desk/assets.py`: export and serve the new modules' sheets.
10. [x] Create `tests/test_ui_form_detail.py` (tests 5 to 8).
11. [x] Modify `engine/desk/design_page.py`: a sample of each new component.
12. [x] Modify `engine/desk/pages.py`: move the run page, then the flow, add-step, skill, setup and template pages; add each to `samples.PAGES` with its "before" look.
13. [x] Modify `engine/desk/pages.py`: move Engine, Deploy, Fleet, Production, Costs, the confirm, message and error pages.
14. [x] Modify `engine/desk/overview.py`, `flows_pages.py`, `ci_pages.py`: move their pages; replace the timeline and graph.
15. [x] Modify `engine/desk/act_pages.py`, `backlog_pages.py` (forms, the task detail and the confirm pages `confirm_settings` and `confirm_dispatch_on` only) and `inbox_pages.py` (the decide page's boxes): use `ui_form`, `detail.codeblock`, `callout` and the confirm `ui.card`.
16. [x] Modify `plugins/factory/sfactory/costpage.py`: keep only its grid in its own sheet; use `detail.meter` and the shared strip.
17. [x] Modify `plugins/factory/sfactory/reports/page.py` and `plugins/factory/reports/default.html`; extend `tests/test_reports.py`.
18. [x] Modify `engine/desk/pages.py`: delete `STYLE`; run the guard and fix each class it names.
19. [x] Create `engine/tests/test_desk_samples.py` and fill `samples.PAGES` for every key listed under Constraints.
20. [x] Modify `docs/designs/design-system.md` (and the data-presentation skill if a rule moved): components table, the lines this task ends.
21. Take the "after" looks (`factory look`) and put both sets in the pull request.
22. Run the project's gate (`factory verify`) and fix what it reports.
23. [x] Inbox (#400): narrow through the list toolbar (`ui.toolbar` with a `listview.Spec`), then delete `ui.chips`, the `nav.filters` rules and the Inbox's exception in `tests/test_design_system.py`.
24. [x] Backlog (#401): replace the selects of `form.bfilters` with a `listview.Spec` (the date window becomes a filter); delete the backlog's exception in `tests/test_design_system.py`.
25. [x] Runs (#402): put the Runs page on a `listview.Spec` with filters for flow, project and state, drawn with `ui.list_table`.
26. [x] Costs (#403): give the costs page's tables grouping and sort through a `listview.Spec`, drawn with `ui.list_table`.
27. [x] Projects (#404): give the Projects page search and grouping through a `listview.Spec`.

## Acceptance Criteria

- [ ] `pages.STYLE` no longer exists and no file of `engine/engine/desk/` except `backlog_pages.py` holds a stylesheet (tests 1)
- [ ] No selector of `OLD_SELECTORS` appears in any served stylesheet (test 2)
- [ ] Every class written by a page is defined by a served stylesheet or read by the script (test 3)
- [ ] `ui/form.py` and `ui/detail.py` exist, each with `*_CSS` that parses and restates no rule (tests 4 to 8)
- [ ] `page_head` renders `meta` under the title and nothing when it is empty (test 9)
- [ ] The run page has the back link, a state pill beside the title, its facts as a grid, and Stop, Resume and the log behind "More actions" (test 10, look:run, look:run-going)
- [ ] The flow page, its add-step page and the flows list read in both themes and have no sideways scroll at phone width (look:flow, look:add-step, look:flows)
- [ ] Overview, CI, the pipeline page, Engine, Production, Fleet and Costs read in both themes and at phone width (look:overview, look:ci, look:ci-pipeline, look:engine, look:production, look:fleet, look:costs)
- [ ] The skill, setup, templates, deploy, confirm, confirm-settings, message, error, task form, new task, settings and decide pages read in both themes and at phone width, every control at least the tap size (test 8; look:skill, look:setup, look:templates, look:deploy, look:confirm, look:confirm-settings, look:message, look:error, look:act, look:new-task, look:settings, look:decide)
- [ ] A submit shows its busy state, tick-box rows keep the tap size, and the add-step filter still hides what does not match (test 8, look:add-step)
- [ ] The result of an action ("Started", "Sent", "PR open") is still announced to a screen reader (tests 5, 10b)
- [ ] A changed step in the flow designer shows a "draft" mark with the draft's word, not "Unknown" (tests 8, 10, look:flow)
- [ ] The report page and its starter template take every colour and size from the tokens and read in both themes (test 12, look:report)
- [ ] The new components show on the design page in both themes (look:components)
- [ ] No state in any moved page is told by colour alone: each has its word and shape (tests 5, 6, 10)
- [ ] No route, form field or stored value changed: the existing desk tests pass unchanged (test 11)
- [ ] The pull request holds before and after looks of every moved page in light, dark and phone width
- [ ] Inbox, Backlog, Runs, Costs and Projects narrow and group through a `listview.Spec` and `ui.list_table`; `ui.chips`, `nav.filters` and `form.bfilters` no longer exist, and the guard has no exception for any list page (items 23 to 27)
- [ ] `factory verify` passes

## Open Questions

- [x] Order against #400 to #404. Decided by the principal on 22 December: build them in this task, not after it; items 23 to 27 do it, and item 18 (delete `pages.STYLE`) comes after them.
- [ ] Is the backlog board's `STYLE` (`.pgrid`, `.pcard`, lanes) in scope? Recommended: no, #401 and #404 rebuild those lists; leave it as the one sheet `OWN_SHEET` names, and delete that entry with the last of them.
- [ ] What is "the task detail page"? Recommended: the task drawer's content and the task forms (`new_task_page`, `settings_page`, `act_page`), which share `ui.form`; the board and list are #401.
- [ ] Split? This touches about 25 files across independent pages. Recommended: keep it one task, because the stylesheet cannot be deleted until the last page moves and nothing is usable before; if the principal wants slices, cut after checklist item 11 (components and guard), then pages (items 12 to 15), then costs and the report (items 16 and 17).
- [ ] Should the standalone costs export (`costpage.render`) keep its own document, or become the Desk's costs page? Recommended: keep it a self-contained file (it is mailed and kept) built from `ui.CSS + DETAIL_CSS`; do not merge it with `pages.costs_page`.
- [ ] Does `/decide` go in this task? `docs/designs/design-system.md` says "The Inbox's panel takes [the tick boxes] and `/decide` goes (#434)". Recommended: not here. This task keeps every route (Constraints, "Behaviour is unchanged"), and moving an approval into the Inbox panel changes how a decision is made, which is a behaviour change with its own design. This task moves the decide page onto `form.checks` and `detail.kept_page`; file a follow-up task "Approve from the Inbox panel and retire `/decide`" and point the doc line at it.
- [ ] The sample builders (`flow_view`, `run_record`) must be filled from the real constructors; the design leaves their field values to the build because the types are large. Recommended: build them from `engine/tests/repo_fixture.py` helpers where one exists.
- [x] The build stopped at item 11 on 22 December because it kept the earlier order; it resumes with items 12 to 27.
  Recommended: build items 1 to 11 now (the components, the guard and the samples: the cut point named under "Split?"),
  which touch no list those tasks own, and leave items 12 to 22 for a run after they land: the page moves edit
  `pages.py`, `inbox_pages.py` and `backlog_pages.py`, which they are rewriting, and `pages.STYLE` (item 18) cannot go
  while the Inbox, Backlog, Runs, Costs and Projects lists still use its rules. Until then the guard tests 1 and 3 stay
  red by design (red-first), and so does test 4: `backlog_pages.STYLE` still restates `fieldset.choices` and
  `label.choice` for the settings page's tracker choice, which item 15 moves onto `form.choice_grid`.
- [ ] `form.form_grid` writes `class="settings-form"`, which no sheet in the design defines, so test 8 ("every class
  `form` writes is defined") could not pass. Recommended: `FORM_CSS` gives it its spacing after the form
  (`form.settings-form{margin:0 0 var(--space-m)}`); built so.
- [ ] Until item 18, `assets.STYLE` serves what is left of `pages.STYLE` after the four component sheets (the rules the
  components now own were moved out of it). Recommended: item 18 drops `pages.STYLE` from that sum; no other change.
- [ ] Existing desk tests that pinned the old markup (`class="notice"`, `class="act"`, `draft-mark`, `class="src"`,
  the flow page's PINNED digests, the old timeline's `class="wait"`) could not "pass unchanged" once that markup became
  components. Recommended: each assertion now checks the new markup with the same words, addresses and fields; the
  digests are re-pinned with "#434"; built so.
- [ ] The Inbox's list (#400) has no quick views and no grouping: Waiting and Answered are separate data and the queue
  has no bands. Recommended: filters (project, decision) through `ui.toolbar` only; built so.
- [ ] The Backlog's "Needs you" quick view has no filter behind it in `board.Filters`. Recommended: All, In a flow,
  Blocked now, and "Needs you" with the filter in a follow-up; the design-system doc lists the three. The filters keep
  their query names (the CLI and API read them) and the done window is the `days` filter, default 14.
- [ ] Runs (#402) still reads the latest `RECENT_RUNS` (20), so its filters narrow those. Recommended: a follow-up to
  page through the run log, which changes what the page reads.
- [ ] The follow-up "Approve from the Inbox panel and retire `/decide`" is not filed by this unattended run (filing is
  the owner's step). Recommended: file it at merge; the design-system doc's line no longer names #434.
- [ ] look:decide failed with "the page answered 404" although `/sample/decide` answers 200: the Chrome look driver
  took the status of the last Document response, which on this page is the report's iframe (`/kept?…`, not served by
  the preview). Not in this design's file list; fixed at the root in `sfactory/look/providers/chrome.py` (the status is
  the response on the navigation's own loader) with a test in `tests/test_look_port.py`, because any page with an
  iframe would fail a look the same way. Recommended: keep the fix in this change; serving `/kept` from the preview is
  not needed for the look to pass (the frame shows the preview's "not found").
- [ ] That driver fix cannot pass this run's look: the look step runs the engine's own build of the factory (main's
  driver), not the branch's, so look:decide failed again. The preview (item 18's file) now also answers `/kept` with
  the sample report (task T-7's, the one the decide sample approves), so the frame answers 200 and the look shows the
  report as the Desk would; `test_every_page_a_sample_frames_is_served_too` in `engine/tests/test_desk_samples.py`
  holds every sample's frames to it. Recommended: keep both; the driver fix still guards every other project's pages.
