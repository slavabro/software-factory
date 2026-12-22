# #434: Move every Desk page onto the Temporal-style design system

**Design:** awaiting review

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
export, the confirm and message pages, the task forms (`act_page`, `new_task_page`, `settings_page`) and the report
page with its starter template (`plugins/factory/reports/default.html`).

Out (owned by #400 to #404, which block this task): the toolbar, grouping and table of Inbox, Backlog, Runs, Costs
and Projects, `ui.chips`, `form.bfilters`, and the backlog board's own `STYLE` (`.pgrid`, `.pcard`, lanes). This
design neither edits those parts nor leaves an exception for them in the guard: it is built after they land (see
Open Questions).

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/ui/form.py` | Create | `field`, `form_grid`, `choice_grid`, `sticky_actions`, `inline_form`, `FORM_CSS`: the one owner of how an input, a setting and a form look |
| 2 | `plugins/factory/sfactory/ui/detail.py` | Create | `callout`, `info`, `codeblock`, `tags`, `meter`, `timeline`, `artifact`, `meta_line`, `DETAIL_CSS`: what a detail page shows beside facts and tables |
| 3 | `plugins/factory/sfactory/ui/frame.py` | Modify | `page_head` takes `meta` (the line under a detail page's title) so no page writes `div.meta` |
| 4 | `plugins/factory/sfactory/ui/html.py` | Modify | Fold `details.more` into `details`; `ui.progress` keeps the run's path; delete CSS the moved rules duplicate |
| 5 | `plugins/factory/sfactory/ui/tokens.py` | Modify | Add `SIZES["code"]` only if the codeblock needs a size the scale lacks (otherwise unchanged) |
| 6 | `plugins/factory/sfactory/costpage.py` | Modify | Standalone export: use `ui.CSS + detail.DETAIL_CSS`; its meters, strip and chart come from `detail`/`ui`; no own stylesheet beyond the page's grid |
| 7 | `plugins/factory/sfactory/reports/page.py` | Modify | `HOST_CSS` shrinks to the host's frame; the frame document gets `tokens.css_vars()` and the shared report rules |
| 8 | `plugins/factory/reports/default.html` | Modify | Draw from the tokens (`var(--…)`), drop its own `:root` colours; states through the system's pill rules |
| 9 | `engine/engine/desk/pages.py` | Modify | Delete `STYLE`; every page function builds from `ui`, `ui.form`, `ui.detail`; run, flow, engine, deploy, production, fleet, costs, confirm and message pages move |
| 10 | `engine/engine/desk/overview.py` | Modify | Overview parts from components; its notice, meter and strip rules gone |
| 11 | `engine/engine/desk/flows_pages.py` | Modify | Flows entry and base-flow pages on the new head and `detail` parts |
| 12 | `engine/engine/desk/ci_pages.py` | Modify | Pipeline timeline and graph from `detail.timeline` and `ui.flowchart`; no `.trow`, `.pgraph` |
| 13 | `engine/engine/desk/act_pages.py` | Modify | Task forms on `ui.form` |
| 14 | `engine/engine/desk/backlog_pages.py` | Modify | Only the task drawer's detail, `new_task_page` and `settings_page` forms move to `ui.form`; board, lists and `STYLE` untouched |
| 15 | `engine/engine/desk/inbox_pages.py` | Modify | Decide page's tick boxes and notices on `ui.form` / `detail.callout` (list parts untouched) |
| 16 | `engine/engine/desk/assets.py` | Modify | `STYLE` = `ui.CSS` + frame + form + detail + the backlog's |
| 17 | `engine/engine/desk/samples.py` | Create | Sample views for every moved page, built from the real `ops` types, so a look and a test open the real page function |
| 18 | `engine/engine/desk/preview.py` | Modify | Serve `/sample/<page>` from `samples.PAGES` besides `/design` |
| 19 | `engine/engine/desk/design_page.py` | Modify | A sample of each new component |
| 20 | `tests/test_design_system.py` | Modify | The guard: no desk stylesheet outside the backlog's, no old selector, no class a page writes that no served sheet defines |
| 21 | `tests/test_ui_form_detail.py` | Create | Contract tests for `form` and `detail` components |
| 22 | `engine/tests/test_desk_samples.py` | Create | Every sample page renders in the frame, passes the guard, and says nothing of the old classes |
| 23 | `tests/test_reports.py` | Modify | The report page's frame document carries the tokens; the starter template has no colour of its own |
| 24 | `docs/designs/design-system.md` | Modify | Components table gains the new parts; remove "Until then…" lines that this task ends (`/decide`, "a page keeps its present grouping" stays until #400-#404 land) |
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
| `.alert`, `.notice`, `.draft-strip`, `.draft-mark` | `detail.callout(tone, html)`; a draft mark is `ui.pill("draft")` | all |
| `form.act`, `.field`, `.setting`, `form.settings`, `.with-unit`, `.help`, `.src`, `fieldset.boxes`, `label.check`, `.sticky-submit` | `form.field`, `form.form_grid`, `form.sticky_actions` | flow, step panel, setup, act, settings, confirm, decide |
| `label.choice`, `.choice-grid`, `.choice-name`, `.choice-does` | `form.choice_grid` | add-step |
| `details.more`, `details.add`, `details.stage-tools`, `ul.tool-groups` | `ui.details` (one disclosure) | flow, step panel |
| `details.info`, `.info-body` | `detail.info(text)` (the ⓘ popover, no script) | flow, run, Overview |
| `pre.text`, `pre.text.small`, `.summary` | `detail.codeblock(text, small=False)` | engine, deploy, skill, run |
| `ul.chips` | `detail.tags(items)` | step panel, setup |
| `.share`, `svg.bar`, `.pct`, `ul.meters`, `figure.days` | `ui.shares`, `ui.bars` (exist) and `detail.meter` | flow, costs, Overview |
| `.trow`, `.timeline`, `.tname` | `detail.timeline(rows)` | CI pipeline |
| `.artifact`, `.output` | `detail.artifact(label, href)` and `ui.details` | run |
| `div.meta`, `div.schedule` | `page_head(meta=…)` | flow, run, fleet |
| `.face`, `.n`, `.progress`, `.arrow` | `ui.pill` for a step's face; `ui.progress` | run, flow |
| `.pgraph`, `.pstage`, `.pjob`, `.pconn`, `.pname`, `table.flowt`, `.stage-name`, `.out-row`, `.plain-table`, `.nowrap`, `.face-event|gate|production|script` | **Deleted**: no page writes them today (grep shows no use) | none |
| `ul.plain`, `ul.needs`, `ul.runs`, `.row`, `.links` | `ui.table`/`ui.facts`, or a `<ul class="plain">` owned by `ui.CSS` | several |

A moved rule keeps its meaning: sizes and colours stay tokens; only the owner changes.

### Each page

| Page | Head | Body from |
|---|---|---|
| Run | back link, state pill, subject; `More actions`: Resume, Stop, log | `ui.facts(grid)`, `callout` for "why it ended", `ui.flowchart`, `ui.table` with `Fold` per step, `detail.artifact` |
| Flow, Add step, Skill | back, name, schedule state as `meta` | `ui.tabs` (Steps, Runs, Settings), `form.form_grid`, `form.choice_grid`, `ui.flowchart`, step panel via `ui.panel` |
| Overview | title and read time | `ui.strip`, `ui.tiles`, `ui.rail`, `ui.queue`; notices are `callout` |
| Flows (base flow, entry) | as Flow | as Flow |
| CI project, pipeline | project head and tabs; pipeline: back, state pill | `detail.timeline`, `ui.flowchart` for the stage graph, `ui.table` |
| Engine, Deploy, Fleet | System tabs | `ui.table`, `ui.facts`, `detail.codeblock`, `ui.menu` for row actions |
| Production (both) | project tab / `Production` list head | `ui.table` per product, `ui.facts`, `ui.section` |
| Costs (Desk) and `costpage.render` | head with period | `ui.strip`, `detail.meter`, `ui.bars`, `ui.table` (grouping is #403) |
| Confirm, message, error | back link, title | `ui.card` (the one dialog) with `form.sticky_actions` |
| Task forms, Decide | back, title | `form.form_grid`, `form.field`, `callout` |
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

from . import html as ui

TONES = ("note", "attention", "failed")


def callout(tone: str, body: str, title: str = "") -> str:
    """A sentence the page needs read before anything else: why a run ended, what a change will do. `tone` is one of
    TONES; the title (if any) is the state's mark, so the tone is never colour alone."""
    if tone not in TONES:
        raise ValueError(f"callout tone {tone!r}: one of {', '.join(TONES)}")
    head = f"<strong>{ui.mark(tone if tone != 'note' else 'unknown', title)}</strong> " if title else ""
    return f'<div class="callout {tone}" role="note">{head}{body}</div>'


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


def artifact(label: str, href: str) -> str:
    """A file a step kept, as a link with a border."""
    return f'<a class="artifact" href="{ui.e(href)}">{ui.e(label)}</a>'


def meter(part: float, whole: float, label: str) -> str:
    """How much of a whole: a bar with its figure in words (never a colour alone). An unknown whole draws no bar."""
    if whole <= 0:
        return f'<span class="note">{ui.e(label)}</span>'
    share = max(0.0, min(1.0, part / whole))
    return (f'<span class="meter" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="{share * 100:.0f}" '
            f'aria-label="{ui.e(label)}"><span class="fill" data-pct="{round(share * 20) * 5}"></span></span>'
            f'<span class="note">{ui.e(label)}</span>')


@dataclass(frozen=True)
class Bar:
    name: str
    start: float  # 0..1 of the whole span
    end: float
    figure: str  # "4 min", read at the precision a decision needs
    waited: bool = False  # a wait on a person: drawn dashed, and said in the figure


def timeline(rows: Sequence[Bar]) -> str:
    """When each job ran within its pipeline: a name, a bar placed by its start and end, its figure. A wait is a
    dashed bar. The bar's place is a class (`at-N`, `span-N`, in fives), not an inline style: the Desk's CSP allows none."""
    out = []
    for r in rows:
        left, width = round(r.start * 20) * 5, max(5, round((r.end - r.start) * 20) * 5)
        kind = " wait" if r.waited else ""
        out.append(f'<div class="trow"><span class="tname">{ui.e(r.name)}</span>'
                   f'<span class="track"><span class="run{kind} at-{left} span-{min(width, 100 - left)}"></span></span>'
                   f'<span class="num">{ui.e(r.figure)}</span></div>')
    return '<div class="timeline">' + "".join(out) + "</div>"


def _positions() -> str:
    return "".join(f".at-{n}{{margin-left:{n}%}}.span-{n}{{width:{n}%}}\n" for n in range(0, 105, 5))


DETAIL_CSS = """
.callout{border:1px solid var(--border);border-left:4px solid var(--line);border-radius:var(--radius);
padding:var(--space-s) var(--space-m);background:var(--card);margin:var(--space-s) 0}
.callout.attention{border-left-color:var(--warn)}.callout.failed{border-left-color:var(--danger)}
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
a.artifact{display:inline-flex;align-items:center;min-height:var(--control);border:1px solid var(--border);
border-radius:var(--radius);padding:0 var(--space-s);margin:0 var(--space-xs) var(--space-xs) 0;text-decoration:none}
.meter{display:inline-block;width:90px;height:8px;background:var(--track);vertical-align:middle;margin-right:var(--space-s)}
.meter .fill{display:block;height:100%;background:var(--ink)}
.timeline{display:grid;gap:var(--space-xs)}
.trow{display:grid;grid-template-columns:minmax(90px,220px) 1fr 76px;gap:var(--space-s);align-items:center;
font-size:var(--size-note)}
.trow .tname{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.trow .track{display:block;height:14px;background:var(--track)}
.trow .run{display:block;height:100%;background:var(--ink)}
.trow .run.wait{background:transparent;border-top:3px dashed var(--warn);height:0;margin-top:6px}
.trow .num{text-align:right;font-variant-numeric:tabular-nums}
@media (max-width:640px){.trow{grid-template-columns:1fr 76px}.trow .track{grid-column:1/-1;grid-row:2}}
""" + "".join(f".fill[data-pct='{n}']{{width:{n}%}}\n" for n in range(0, 105, 5)) + _positions()
```

```python
# plugins/factory/sfactory/ui/form.py
"""Inputs, settings and forms: one grid, one field, one sticky action row. Tokens only (sfactory/ui/tokens.py); a
text box is TAP high and SIZES["input"] on a phone (ui.CSS), so no page sizes an input."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from . import html as ui


def field(label: str, control: str, *, help: str = "", wide: bool = False, name: str = "") -> str:
    """One labelled setting: its label above, its control (HTML the caller built), its help below. `wide` takes the row."""
    tag = "label" if name else "div"
    target = f' for="{ui.e(name)}"' if name else ""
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


def choice_grid(group: str, legend: str, choices: Sequence[Choice], picked: str = "") -> str:
    """Pick one of a few by name and one line of what it does (the add-step page). Radio inputs, so no script."""
    cells = "".join(
        f'<label class="choice"><input type="radio" name="{ui.e(group)}" value="{ui.e(c.value)}"'
        f'{" checked" if c.value == picked else ""}><span class="choice-name">{ui.e(c.name)}</span>'
        f'<span class="choice-does">{ui.e(c.does)}</span></label>' for c in choices)
    return f'<fieldset class="choices"><legend>{ui.e(legend)}</legend><div class="choice-grid">{cells}</div></fieldset>'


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
.choice-name{font-weight:600}
.choice-does{font-size:var(--size-note);color:var(--muted);grid-column:2}
.sticky-actions{position:sticky;bottom:0;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-m);
padding:var(--space-m) 0;background:var(--bg);border-top:1px solid var(--border)}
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
    why = detail.callout("failed", e(run["why"]), "Why it ended") if run.get("why") else ""
    because = f'<p class="note">Why it started: {e(run["started_because"])}</p>' if run.get("started_because") else ""
    steps = table([Col("#", num=True, phone=False), Col("Step", phone=False), Col("Kind"), Col("Started"),
                   Col("Took", num=True), Col("Model"), Col("Tokens", num=True), Col("Cost", num=True),
                   Col("Result")], rows)
    body = (ui.facts(facts_, grid=True) + because + why
            + part("Steps", (run_picture(plan, run["steps"]) if plan else "") + steps,
                   detail.info(RUN_EXPLAINED.format(id=e(run["id"])))))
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

from engine import ops
from engine.desk import pages
from engine.settings import EngineSettings

PageFn = Callable[[EngineSettings], str]


def settings() -> pages.DeskSettings:
    return pages.framed(EngineSettings(), ops.FrameState(("acme/shop", "acme/site"), (("acme/shop", 1),)))


def run() -> str:
    """The run page for one finished run: three steps, one with kept outputs, one that failed with a reason."""
    return pages.run_page(settings(), flow_view(), run_record(), [], None)


# one entry per moved page; the build adds each as its page moves
PAGES: dict[str, Callable[[], str]] = {"run": run}

# flow_view() and run_record() are written by the build from the real constructors (ops.FlowView, runlog's run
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
                 "form.act", "div.meta", "div.schedule", ".draft-strip", "details.more", "pre.text", "ul.chips")
OWN_SHEET = {"backlog_pages.py"}  # the board's lists: #401 and #404 move them, and this entry goes with them
CLASS = re.compile(r'class="([^"{}]+)"')


def served_selectors() -> str:
    return " ".join(sel for path in [UI, FRAME_PY, UI.with_name("form.py"), UI.with_name("detail.py"),
                                     DESK / "backlog_pages.py"] for css in stylesheets(path) for _, sel in rules(css))


class TestEveryPageIsTheSystems(unittest.TestCase):
    def test_a_page_carries_no_stylesheet_of_its_own(self):
        for path in PAGES:
            if path.parent == DESK and path.name not in OWN_SHEET:
                self.assertEqual(stylesheets(path), [], f"{path.name}: a page's rules belong in sfactory/ui")

    def test_no_old_rule_comes_back(self):
        served = served_selectors()
        for old in OLD_SELECTORS:
            self.assertNotIn(old, served, f"{old}: its meaning is a component in sfactory/ui")

    def test_every_class_a_page_writes_is_styled_or_read_by_the_script(self):
        served = served_selectors()
        script = "".join((DESK / n).read_text() for n in ("pages.py", "backlog_pages.py"))  # their SCRIPT text (tests/ never imports the engine)
        for path in PAGES:
            for classes in CLASS.findall(path.read_text()):
                for name in classes.split():
                    if "{" in name or name in script:  # a class only the script reads
                        continue
                    self.assertIn(f".{name}", served, f"{path.name}: class {name!r} is defined in no served stylesheet")
```

## Constraints & Verification

- **Names.** New modules `ui/form.py` and `ui/detail.py`; functions as in the examples. A page function keeps its name
  and signature (callers in `server.py` do not change). Sample page keys: `run`, `flow`, `add-step`, `overview`,
  `flows`, `ci`, `ci-pipeline`, `engine`, `deploy`, `production`, `fleet`, `costs`, `confirm`, `report`.
- **Imports.** Pages import components as `from engine.factory import ui, ui_frame` and add `ui_form`, `ui_detail`
  to `engine/engine/factory.py` (and its `__all__`); never `sfactory.ui` directly.
- **No inline style, no colour, no size in a page** (CSP; rule 6 and the existing guards). A bar's width or a timeline
  position is a class from the component's own steps of five.
- **Dead rules are deleted, not moved.** Before deleting a selector, grep the desk and the costs page for its class; a
  hit means a page still uses it and it moves into a component first.
- **Behaviour is unchanged.** Every action still posts to the same address with the same fields; the form's hidden
  token field stays (`pages.hidden`). No route, no query name and no stored value changes, so no migration.
- **Errors.** `callout` raises `ValueError` on an unknown tone (a build-time mistake, caught by the contract test), never
  at render for a user. `meter` with a whole of 0 or less draws no bar and says the label.
- **The report template** is an overridable file (`overlay`): a project's copy that keeps its own `:root` must still
  render; the factory's starter has no `:root`. `layout.lint` must pass the new starter.
- **Do not** edit the backlog board's rules, `ui.chips`, `form.bfilters` (#400, #401), add a library, add a script, or
  restate a rule the design-system doc already states.
- **Gate:** `factory verify` (it runs the unit tests, skillcheck, `os check`, and the runtime and engine suites with
  mypy). Run `python3 -m skillcheck . --strict` after touching the data-presentation skill.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | A page carries no stylesheet | `tests/test_design_system.py` | unit | Every desk page file but the board's holds no stylesheet |
| 2 | No old rule comes back | `tests/test_design_system.py` | unit | None of `OLD_SELECTORS` in any served sheet |
| 3 | Every class is styled | `tests/test_design_system.py` | unit | A class written in a page is defined in a served sheet or read by the script |
| 4 | New sheets parse and own no duplicate | `tests/test_design_system.py` | unit | `form.py` and `detail.py` join `test_every_stylesheet_parses` and the "never restates a rule" test |
| 5 | Callout | `tests/test_ui_form_detail.py` | unit | Each tone has its mark (shape and word); an unknown tone raises; the body is HTML as given |
| 6 | Meter and timeline | `tests/test_ui_form_detail.py` | unit | A whole of 0 draws no bar; 1 of 4 reads 25 in `aria-valuenow`; a position is a class, never `style=`; a wait is dashed and says so in its figure |
| 7 | Field and form grid | `tests/test_ui_form_detail.py` | unit | A label is tied to its input when named; escaped text; a POST form carries its token field |
| 8 | Choice grid | `tests/test_ui_form_detail.py` | unit | Radios share one name; only the picked is checked |
| 9 | Page head `meta` | `tests/test_design_system.py` | unit | `meta` renders under the title; absent when empty |
| 10 | Every sample page renders in the frame | `engine/tests/test_desk_samples.py` | integration | Each `samples.PAGES` page has one `<main class="wrap">`, one `<h1>`, no `style=`, no `<style>`, no hex colour; a run sample's failing step has its word |
| 11 | Pages still act | `engine/tests/test_desk.py`, `test_flow_desk.py`, `test_ci_desk.py`, `test_production.py`, `test_fleet.py`, `test_overview.py` | integration | Existing tests keep passing: the same forms, addresses and words |
| 12 | Report frame carries tokens | `tests/test_reports.py` | unit | The frame document holds `--bg`; the starter template has no `#` colour; `layout.lint` passes |
| 13 | Costs export | `tests/test_costpage.py` (existing) | unit | Renders with `ui.CSS + DETAIL_CSS` only; figures unchanged |

Reuse: `engine/tests/repo_fixture.py` for the repo views, `tests/isolation.py` first in every test module. Per
`testing.proof-plan` each acceptance criterion below is proven by the test or look named in it; per `testing.red-first`
write tests 1 to 3 before moving any page and see them fail on `pages.STYLE`.

## Looks

```toml
[[look]]
id = "run"
page = "/sample/run"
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
id = "components"
page = "/design"
```

Before screenshots: the build takes them from `main` with the same sample pages before it changes a page (the samples
module and preview route land first, as checklist items 1 to 3), and keeps both sets in the pull request.

## Implementation Checklist

1. Modify `tests/test_design_system.py`: add the guard tests (1 to 4, 9) and see them fail for the right reason.
2. Create `engine/desk/samples.py` with the sample for the run page and the `PAGES` map; fill `flow_view` and `run_record` from the real types.
3. Modify `engine/desk/preview.py` to serve `/sample/<page>`; take the "before" looks of the pages already sampled.
4. Create `plugins/factory/sfactory/ui/detail.py` with its components and `DETAIL_CSS`.
5. Create `plugins/factory/sfactory/ui/form.py` with its components and `FORM_CSS`.
6. Modify `plugins/factory/sfactory/ui/frame.py`: `page_head(meta=…)` and the `.head-meta` rule.
7. Modify `plugins/factory/sfactory/ui/html.py`: fold `details.more` into `details`; remove CSS the new modules own.
8. Modify `engine/engine/factory.py` and `engine/desk/assets.py`: export and serve the new modules' sheets.
9. Create `tests/test_ui_form_detail.py` (tests 5 to 8).
10. Modify `engine/desk/design_page.py`: a sample of each new component.
11. Modify `engine/desk/pages.py`: move the run page, then the flow, add-step, skill, setup and template pages; add each to `samples.PAGES` with its "before" look.
12. Modify `engine/desk/pages.py`: move Engine, Deploy, Fleet, Production, Costs, the confirm, message and error pages.
13. Modify `engine/desk/overview.py`, `flows_pages.py`, `ci_pages.py`: move their pages; replace the timeline and graph.
14. Modify `engine/desk/act_pages.py`, `backlog_pages.py` (forms and the task detail only) and `inbox_pages.py` (the decide page's boxes): use `ui_form` and `callout`.
15. Modify `plugins/factory/sfactory/costpage.py`: drop its own rules; use `detail.meter` and the shared strip.
16. Modify `plugins/factory/sfactory/reports/page.py` and `plugins/factory/reports/default.html`; extend `tests/test_reports.py`.
17. Modify `engine/desk/pages.py`: delete `STYLE`; run the guard and fix each class it names.
18. Create `engine/tests/test_desk_samples.py` and fill `samples.PAGES` for every key listed under Constraints.
19. Modify `docs/designs/design-system.md` (and the data-presentation skill if a rule moved): components table, the lines this task ends.
20. Take the "after" looks (`factory look`) and put both sets in the pull request.
21. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `pages.STYLE` no longer exists and no file of `engine/engine/desk/` except `backlog_pages.py` holds a stylesheet (tests 1)
- [ ] No selector of `OLD_SELECTORS` appears in any served stylesheet (test 2)
- [ ] Every class written by a page is defined by a served stylesheet or read by the script (test 3)
- [ ] `ui/form.py` and `ui/detail.py` exist, each with `*_CSS` that parses and restates no rule (tests 4 to 8)
- [ ] `page_head` renders `meta` under the title and nothing when it is empty (test 9)
- [ ] The run page has the back link, a state pill beside the title, its facts as a grid, and Stop, Resume and the log behind "More actions" (test 10, look:run)
- [ ] The flow page, its add-step page and the flows list read in both themes and have no sideways scroll at phone width (look:flow, look:add-step, look:flows)
- [ ] Overview, CI, the pipeline page, Engine, Production, Fleet and Costs read in both themes and at phone width (look:overview, look:ci, look:ci-pipeline, look:engine, look:production, look:fleet, look:costs)
- [ ] The report page and its starter template take every colour and size from the tokens and read in both themes (test 12, look:report)
- [ ] The new components show on the design page in both themes (look:components)
- [ ] No state in any moved page is told by colour alone: each has its word and shape (tests 5, 6, 10)
- [ ] No route, form field or stored value changed: the existing desk tests pass unchanged (test 11)
- [ ] The pull request holds before and after looks of every moved page in light, dark and phone width
- [ ] `factory verify` passes

## Open Questions

- [ ] Order against #400 to #404, which block this task. Recommended: build after they land, because the Inbox, Backlog and Runs lists use `.chips`, `bfilters` and `ul.runs` rules of `pages.STYLE` that cannot be deleted before those lists move; the guard then has no exemption but the board's own sheet.
- [ ] Is the backlog board's `STYLE` (`.pgrid`, `.pcard`, lanes) in scope? Recommended: no, #401 and #404 rebuild those lists; leave it as the one sheet `OWN_SHEET` names, and delete that entry with the last of them.
- [ ] What is "the task detail page"? Recommended: the task drawer's content and the task forms (`new_task_page`, `settings_page`, `act_page`), which share `ui.form`; the board and list are #401.
- [ ] Split? This touches about 25 files across independent pages. Recommended: keep it one task, because the stylesheet cannot be deleted until the last page moves and nothing is usable before; if the principal wants slices, cut after checklist item 10 (components and guard), then pages (items 11 to 14), then costs and the report (items 15 and 16).
- [ ] Should the standalone costs export (`costpage.render`) keep its own document, or become the Desk's costs page? Recommended: keep it a self-contained file (it is mailed and kept) built from `ui.CSS + DETAIL_CSS`; do not merge it with `pages.costs_page`.
- [ ] The sample builders (`flow_view`, `run_record`) must be filled from the real constructors; the design leaves their field values to the build because the types are large. Recommended: build them from `engine/tests/repo_fixture.py` helpers where one exists.
