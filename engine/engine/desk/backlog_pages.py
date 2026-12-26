"""The Desk's backlog (docs/designs/backlog.md, section 1): one project's tasks as a board its flows move, with List
and Plan views of the same tasks and filters, a read-only detail drawer, Run ▸ on every task, a new task, and the
project's Tasks settings (its tracker and how it maps).

Built from the design system's parts like every page: the finding first; the board's meaning in its columns, lanes and
cards; the mechanics folded away. Every state is a word and a shape (sfactory/status.py). The view, the filters, the
lanes and the open drawer live in the URL (sfactory/board.py `Filters`), so a filtered board is a link; the same
names are the CLI's flags and the API's parameters. Every action opens a confirm page that says which flow it runs
(engine/backlog.py `plan`): nothing changes from a click alone.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from engine import schedules
from engine.actions import Plan
from engine.backlog import BoardView, SettingsView, runnable
from engine.desk.act_pages import input_html
from engine.desk.pages import flow_url, has_report, report_url, run_url_of as run_url
from engine.desk.pages import (Col, actions, ago, alert, change_started, confirm_button, confirm_page, details, e, empty, facts, hidden, info, layout, lede,
                               link, mark, mechanics, notice, part, plural, post_form, project_label,
                               project_url, tab_back, table)
from engine.factory import bindings as factory_bindings, ui, ui_detail, ui_form, ui_list
from engine.factory import board as factory_board
from engine.factory import identity, tasks_model, tasks_port, tasks_settings
from engine.factory import targets as factory_targets
from engine.settings import EngineSettings

Board = Any  # sfactory.board.Board (standard library, outside this package's type check)
Card = Any
MODEL_ORDER = ("status", "kind", "department", "bucket", "priority", "size", "parent", "blocked_by", "design", "url",
               "created", "updated", "closed")
FIELD_WORDS = {"blocked_by": "Blocked by", "url": "In the tracker", "kind": "Kind", "department": "Department",
               "bucket": "Bucket", "priority": "Priority", "size": "Size", "parent": "Part of", "design": "Design",
               "created": "Created", "updated": "Updated", "closed": "Closed", "status": "Status"}
STATUS_MARK = {"open": ("active", "Open"), "approved": ("queued", "Approved"),
               "in_progress": ("running", "In progress"), "done": ("done", "Done"),
               "dropped": ("skipped", "Dropped")}
URL = re.compile(r"https?://[^\s<>\"']+")
ISO = re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")


# ---- links ------------------------------------------------------------------------------------------------------

def backlog_url(project_id: str, query: Mapping[str, str] | None = None, anchor: str = "") -> str:
    more = f"&{urlencode(query)}" if query else ""
    return project_url(project_id) + more + (f"#{anchor}" if anchor else "")


def settings_url(project_id: str) -> str:
    return "/backlog/settings?" + urlencode({"project": project_id})


def new_url(project_id: str) -> str:
    return "/backlog/new?" + urlencode({"project": project_id})


def act_url(project_id: str, action: str, task: str = "", flow: str = "", given: Mapping[str, str] | None = None) -> str:
    """The confirm page of an action on the project or a task: what it runs, then the button."""
    fields = {"action": "act", "project": project_id, "act": action, **({"task": task} if task else {}),
              **({"flow": flow} if flow else {}), **{f"in.{k}": v for k, v in (given or {}).items() if v}}
    return "/confirm?" + urlencode(fields)


def repo_file_url(project_id: str, path: str) -> str:
    """A file of the project on its forge, on its default branch."""
    return str(identity.web(project_id, file=path))


# ---- values, generically by their type ---------------------------------------------------------------------------

def _when(value: str) -> str:
    try:
        moment = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return e(value)
    if moment.tzinfo is None:
        return e(value[:10])
    seconds = (dt.datetime.now(dt.timezone.utc) - moment).total_seconds()
    return f'<time datetime="{e(value)}" title="{e(value)}">{e(moment.strftime("%-d %b %Y"))}</time> ' \
           f'<span class="note">{e(ago(seconds))}</span>'


def value_html(value: Any) -> str:
    """Any value a tracker returned, by its type: a link, a date, a list, a table, a number, text."""
    if value is None or value == "" or value == [] or value == {}:
        return '<span class="note">—</span>'
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return f'<span class="num">{e(value)}</span>'
    if isinstance(value, str):
        if URL.fullmatch(value):
            return link(value, value.split("://", 1)[1][:80], external=True)
        if ISO.match(value):
            return _when(value)
        return e(value)
    if isinstance(value, (list, tuple)):
        if all(isinstance(v, str) and not URL.fullmatch(v) and not ISO.match(v) for v in value):
            return str(ui_detail.tags(value))  # names (labels, tools): a short run of tags
        return "<br>".join(value_html(v) for v in value)
    if isinstance(value, Mapping):
        if "url" in value and ("title" in value or "number" in value):
            label = f"#{value.get('number')} {value.get('title', '')}".strip() if value.get("number") else value["title"]
            state = f' <span class="note">{e(value["state"])}</span>' if value.get("state") else ""
            return link(str(value["url"]), str(label), external=True) + state
        return facts((str(k), value_html(v)) for k, v in value.items())
    return e(json.dumps(value, default=str))


INLINE = re.compile(r"`(?P<code>[^`\n]+)`|\*\*(?P<strong>[^*\n]+)\*\*"
                    r"|\[(?P<label>[^\]\n]+)\]\((?P<href>https?://[^)\s]+)\)|(?P<url>https?://[^\s<>\"'()]+)")
LIST_ITEM = re.compile(r"^\s*(?:[-*]|\d+\.)\s+")
HEADING = re.compile(r"^#{1,6}\s+")


def inline_html(text: str) -> str:
    """A line of a tracker's text with the markup trackers share made plain: `code`, **strong**, [links](https://…)
    and bare links. Everything else is shown as written, escaped."""
    out, last = [], 0
    for m in INLINE.finditer(text):
        out.append(e(text[last:m.start()]))
        if m.group("code") is not None:
            out.append(f"<code>{e(m.group('code'))}</code>")
        elif m.group("strong") is not None:
            out.append(f"<strong>{e(m.group('strong'))}</strong>")
        elif m.group("href") is not None:
            out.append(link(m.group("href"), m.group("label"), external=True))
        else:
            out.append(link(m.group("url"), m.group("url"), external=True))
        last = m.end()
    out.append(e(text[last:]))
    return "".join(out)


def text_html(text: str) -> str:
    """A task's body: paragraphs, headings and lists, with inline markup and links live (inline_html)."""
    if not text.strip():
        return empty("No description in the tracker.")

    def block(chunk: str) -> str:
        lines = chunk.splitlines()
        if all(LIST_ITEM.match(line) for line in lines):
            return "<ul>" + "".join(f"<li>{inline_html(LIST_ITEM.sub('', line, count=1))}</li>" for line in lines) + "</ul>"
        if len(lines) == 1 and HEADING.match(lines[0]):
            return f"<h4>{inline_html(HEADING.sub('', lines[0], count=1))}</h4>"
        return "<p>" + "<br>".join(inline_html(line) for line in lines) + "</p>"
    return '<div class="body-text">' + "".join(block(c) for c in re.split(r"\n\s*\n", text.strip())) + "</div>"


# ---- the board's parts -------------------------------------------------------------------------------------------

def key_text(key: str) -> str:
    return str(factory_targets.TASK.display(key))


def card_marks(c: Card, b: Board) -> str:
    items = []
    if c.waits:
        items.append(mark("waiting", f"Waits for you at {c.run.step}"))
    elif c.run:
        items.append(mark("running", f"{c.run.flow_name}: {c.run.step}"))
    if c.stopped:
        items.append(mark("stopped", f"Stopped at {c.stopped.stage or c.stopped.step}"))
    for key, title, where in c.blocked[:2]:
        items.append(f'<span title="{e(title)}: {e(where)}">{mark("blocked", f"Blocked by {key_text(key)}")}</span>')
    if len(c.blocked) > 2:
        items.append(f'<span class="note">and {len(c.blocked) - 2} more</span>')
    for pr in c.open_prs[:1]:
        items.append(f'<span class="pr">PR #{e(pr.get("number"))}</span>')
    if c.unmapped:
        items.append(mark("unknown", "; ".join(c.unmapped)))
    return '<ul class="tmarks">' + "".join(f"<li>{i}</li>" for i in items) + "</ul>" if items else ""


def run_menu(view: BoardView, c: Card, project_id: str, label: str = "Run ▸") -> str:
    """Run ▸: the flows this task can run, its kind's first, each opening its confirm page."""
    if "update" not in view.can:
        return ""
    flows = runnable(view, c)
    if not flows or c.run is not None:
        return ""
    items = "".join(
        f'<li><a href="{e(act_url(project_id, "task.start", c.task.key, f.id))}">{e(f.name)}'
        f'{" <span class=note>its kind&rsquo;s flow</span>" if bound else ""}'
        f'{f" <span class=note>{e(f.department)}</span>" if f.department and not bound else ""}</a></li>'
        for f, bound in flows)
    return (f'<details class="runmenu"><summary aria-label="Run a flow on {e(key_text(c.task.key))}">{e(label)}'
            f'</summary><ul>{items}</ul></details>')


def card_html(view: BoardView, c: Card, b: Board, project_id: str) -> str:
    t = c.task
    states = " ".join(s for s, on in (("waits", c.waits), ("blocked", bool(c.blocked)), ("stopped", bool(c.stopped)),
                                      ("inflow", bool(c.run))) if on)
    departments = dict(b.options.get("department", []))
    meta = " · ".join(e(x) for x in (c.kind_name, departments.get(c.department, c.department), t.size) if x)
    prio = f'<span class="prio prio-{e(t.priority.lower())}">{e(t.priority)}</span>' if t.priority else ""
    attrs: dict[str, str] = {}
    if "update" in view.can and c.run is None and not t.is_closed:
        bound = runnable(view, c)
        attrs = {"draggable": "true", "data-key": t.key, "data-col": c.column,
                 "data-drop": act_url(project_id, "task.drop", t.key)}
        if t.status == "open" and not c.unmapped:  # an unmapped card would not move
            attrs["data-approve"] = act_url(project_id, "task.approve", t.key)
        elif t.status == "approved" and not c.unmapped:
            attrs["data-unapprove"] = act_url(project_id, "task.unapprove", t.key)
        if bound and bound[0][1]:  # only the flow bound to its kind: a drag never picks another
            f0 = bound[0][0]
            attrs |= {"data-start": act_url(project_id, "task.start", t.key, f0.id), "data-flow": f0.name,
                      "data-start-column": factory_board.stage_column(f0.stages[0][0] if f0.stages else f0.name)}
    drag = "".join(f' {k}="{e(v)}"' for k, v in attrs.items())
    here = backlog_url(project_id, {**b.filters.query(), "task": t.key})
    meta_html = f'<div class="tmeta">{meta}</div>' if meta else ""
    return (f'<article class="tcard {states}"{drag}>'
            f'<a class="tlink" href="{e(here)}"><span class="ttop"><span class="tkey">{e(key_text(t.key))}</span>'
            f'{prio}</span><span class="ttitle">{e(t.title)}</span></a>'
            f'{meta_html}{card_marks(c, b)}{run_menu(view, c, project_id)}</article>')


def column_head(col: Any) -> str:
    counted = f"{col.count}" if col.id not in ("done", "dropped") or col.count == col.total else \
        f"{col.count} of {col.total}"
    where = " inflow" if col.stage else ""
    return (f'<div class="colhead{where}" data-col="{e(col.id)}"><span class="cname">{e(col.name)}</span>'
            f'<span class="ccount">{e(counted)}</span></div>')


def lane_summary(lane: Any, b: Board) -> str:
    parts = [f"{len(cards)} {next(c.name for c in b.columns if c.id == cid).lower()}"
             for cid, cards in lane.cards.items() if cards]
    return ", ".join(parts)  # a column's name may hold " · "


def board_html(view: BoardView, b: Board, project_id: str) -> str:
    if not b.lanes:
        return empty("No task matches these filters.", link(backlog_url(project_id, {"view": b.filters.view}),
                                                            "Clear the filters"))
    heads = [column_head(col) for col in b.columns]
    lanes = []
    for lane in b.lanes:
        cells = []
        for col in b.columns:
            cards = lane.cards.get(col.id, [])
            drop = {"open": "unapprove", "approved": "approve", "dropped": "drop"}.get(col.id, "")
            if col.stage:
                drop = "start"  # for a card whose flow starts in this stage
            body = "".join(card_html(view, c, b, project_id) for c in cards) or '<span class="cempty" aria-hidden="true"></span>'
            cells.append(f'<div class="col" data-col="{e(col.id)}" data-accept="{e(drop)}" data-label="{e(col.name)}">'
                         f'{body}</div>')
        fold = list(b.filters.fold)
        toggled = [f for f in fold if f != lane.id] if lane.folded else fold + [lane.id]
        toggle_url = backlog_url(project_id, b.filters.query(fold=tuple(toggled)))
        lanes.append(
            f'<details class="lane" id="{e(lane_anchor(lane.id))}"{"" if lane.folded else " open"} data-lane="{e(lane.id)}" '
            f'data-toggle="{e(toggle_url)}"><summary><span class="lname">{e(lane.name)}</span>'
            f'<span class="lcount">{e(lane.count)}</span>'
            f'{f"<span class=lnote>{e(lane.note)}</span>" if lane.note else ""}'
            f'<span class="ldist">{e(lane_summary(lane, b))}</span></summary>'
            f'<div class="lane-cols">{"".join(cells)}</div></details>')
    return (f'<div class="kanban" role="region" aria-label="Board" tabindex="0">'
            f'<div class="colheads">{"".join(heads)}</div>{"".join(lanes)}</div>'
            '<p class="note drag-note" hidden data-drag-note>Drag a card to Approved · To do to approve it (back to '
            'Open to un-approve), to its flow&rsquo;s first stage to start it, or to Dropped to drop it. Only a run moves a card '
            'between stages.</p>')


SORT_WORDS = {"key": "Key", "title": "Title", "column": "Where", "bucket": "Bucket", "kind": "Kind",
              "department": "Department", "priority": "Priority", "size": "Size", "updated": "Updated"}


def list_html(view: BoardView, b: Board, project_id: str) -> str:
    names = {c.id: c.name for c in b.columns}
    sort = b.filters.sort.lstrip("-")
    descending = b.filters.sort.startswith("-")
    order = {"priority": lambda c: c.task.priority or "P9", "column": lambda c: [x.id for x in b.columns].index(
        c.column) if c.column in names else 99, "updated": lambda c: c.task.updated, "title": lambda c: c.task.title.lower(),
             "bucket": lambda c: (b.bucket_order.index(c.task.bucket) if c.task.bucket in b.bucket_order else 999),
             "kind": lambda c: c.kind_name, "department": lambda c: c.department, "size": lambda c: (
                 "S M L XL".split().index(c.task.size) if c.task.size in ("S", "M", "L", "XL") else 9)}
    cards = sorted(b.cards, key=order.get(sort, lambda c: factory_board.natural_key(c.task.key)), reverse=descending)
    sorts = " · ".join(
        f'<a href="{e(backlog_url(project_id, b.filters.query(sort=("-" if s == sort and not descending else "") + s)))}"'
        f'{" aria-current=true" if s == sort else ""}>{e(w)}{(" ↓" if descending else " ↑") if s == sort else ""}</a>'
        for s, w in SORT_WORDS.items())
    rows = []
    for c in cards:
        t = c.task
        here = backlog_url(project_id, {**b.filters.query(), "task": t.key})
        state = (mark("waiting", "Waits for you") if c.waits else mark("running", c.run.step) if c.run else
                 mark("stopped", "Stopped") if c.stopped else "")
        blocked = ", ".join(key_text(k) for k, _, _ in c.blocked)
        rows.append([f'<a href="{e(here)}"><code>{e(key_text(t.key))}</code></a>', f'<a href="{e(here)}">{e(t.title)}</a>',
                     e(names.get(c.column, c.column)) + (f" {state}" if state else ""), e(t.bucket or "—"),
                     e(c.kind_name or "—"), e(t.priority or "—"), e(t.size or "—"),
                     mark("blocked", blocked) if blocked else "",
                     ", ".join(f'<a href="{e(p["url"])}" rel="noreferrer">#{e(p["number"])}</a>' for p in c.open_prs),
                     _when(t.updated) if t.updated else ""])
    cols = [Col("Key", phone=False), Col("Title", phone=False), Col("Where"), Col("Bucket"), Col("Kind"),
            Col("Priority"), Col("Size"), Col("Blocked by"), Col("PR"), Col("Updated")]
    return (f'<p class="sorts note">Sort by {sorts}</p>'
            + table(cols, rows, cls="tasks", empty_text="No task matches these filters."))


def plan_html(b: Board, project_id: str) -> str:
    """The roadmap: each bucket in plan order by where its tasks sit, with done against the rest."""
    rows = []
    by_bucket: dict[str, list[Card]] = {}
    for c in b.cards:
        by_bucket.setdefault(c.task.bucket, []).append(c)
    for bucket in b.bucket_order:
        cards = by_bucket.get(bucket, [])
        if not cards:
            continue
        cells = []
        for col in b.columns:
            n = sum(1 for c in cards if c.column == col.id)
            url = backlog_url(project_id, b.filters.query(view="board", bucket=bucket or "-", column=col.id))
            cells.append(f'<a href="{e(url)}">{n}</a>' if n else '<span class="note">·</span>')
        done = sum(1 for c in cards if c.task.status == "done")
        whole = sum(1 for c in cards if c.task.status != "dropped")
        bar = ui_detail.meter(done, whole, f"{done} of {whole}")
        name = bucket or factory_board.NO_BUCKET
        url = backlog_url(project_id, b.filters.query(view="board", bucket=bucket or "-"))
        rows.append([f'<a href="{e(url)}">{e(name)}</a>', *cells, bar])
    cols = [Col("Bucket", phone=False), *(Col(c.name, num=True) for c in b.columns), Col("Done")]
    return table(cols, rows, cls="plan", empty_text="No task matches these filters.")


FLAGS = (("blocked", "Blocked"), ("in_flow", "In a flow"), ("has_pr", "Has a PR"))  # board.Filters' yes-or-no filters
SCOPE = ("view", "sort", "fold")  # what the address keeps that is not a filter: the list's path carries it


def board_query(args: Mapping[str, str]) -> dict[str, str]:
    """The address as `board.Filters` reads it: the toolbar's Group is the board's lanes (`group` is the list's name
    for it, `lanes` the CLI's and the API's)."""
    return {**args, "lanes": args["group"]} if args.get("group") else dict(args)


def whole_filters(f: Any) -> Any:
    """The board's arrangement with nothing narrowing it and every task done, whenever: what the
    toolbar counts its choices over, and where a task opened from a link outside the filters is found."""
    return factory_board.Filters(view=f.view, lanes=f.lanes, sort=f.sort, fold=f.fold, days=None)


def _windows(c: Card, now: dt.datetime) -> tuple[str, ...]:
    """The done windows a task shows in (board.Filters `days`): every one while it is open, else those it closed in,
    and the open work's when it is (Card.current); `all` holds every task."""
    every = (factory_board.CURRENT, *(str(d) for d in ui_list.WINDOWS), ui_list.ALL)
    if c.column not in ("done", "dropped"):
        return every
    mine = (factory_board.CURRENT,) if c.current else ()
    try:
        closed = dt.datetime.fromisoformat((c.task.closed or c.task.updated).replace("Z", "+00:00"))
    except ValueError:
        return every
    if closed.tzinfo is None:
        closed = closed.replace(tzinfo=dt.timezone.utc)
    return (*mine, *(str(d) for d in ui_list.WINDOWS if closed >= now - dt.timedelta(days=d)), ui_list.ALL)


def backlog_list(b: Board, project_id: str, now: dt.datetime | None = None) -> ui_list.Spec[Card]:
    """The backlog's registry, over the same address `board.Filters` reads (so a link, the CLI and the API agree): a
    filter per field, the yes-or-no ones, the done window (a filter with a default); the board's lanes are its
    groupings. The view, the sort and the folded lanes are the list's scope, in its path."""
    f, now = b.filters, now or dt.datetime.now(dt.timezone.utc)
    scope = {k: v for k, v in f.query().items() if k in SCOPE or (k == "lanes" and f.view != "board")}

    def choices(name: str) -> list[ui_list.Choice]:
        return [ui_list.Choice(v, str(t)) for v, t in b.options.get(name, [])]

    def none(value: str) -> tuple[str, ...]:
        return (value or "-",)

    facets = [ui_list.Facet("kind", "Kind", choices("kind"), lambda c: none(c.task.kind)),
              ui_list.Facet("department", "Department", choices("department"), lambda c: none(c.department)),
              ui_list.Facet("bucket", "Bucket", choices("bucket"), lambda c: none(c.task.bucket)),
              ui_list.Facet("priority", "Priority", choices("priority"), lambda c: none(c.task.priority)),
              ui_list.Facet("size", "Size", choices("size"), lambda c: none(c.task.size))]
    if f.view != "board" or f.column:  # on the board, where a task is is its column (unless a plan's link chose one)
        facets.append(ui_list.Facet("column", "Where", choices("column"), lambda c: (c.column,)))
    test = {"blocked": lambda c: bool(c.blocked), "in_flow": lambda c: c.run is not None,
            "has_pr": lambda c: bool(c.open_prs)}
    facets += [ui_list.Facet(key, label, [ui_list.Choice("1", "Yes")],
                             lambda c, key=key: ("1",) if test[key](c) else ()) for key, label in FLAGS]
    facets.append(ui_list.Facet("days", "Done, dropped", [ui_list.Choice(factory_board.CURRENT, "of the open work"),
                                                          *(ui_list.Choice(str(d), f"in the last {d} days")
                                                            for d in ui_list.WINDOWS), ui_list.Choice(ui_list.ALL, "ever")],
                                lambda c: _windows(c, now), default=factory_board.CURRENT))
    lanes = [ui_list.Grouping(v, str(t), None if v == "none" else lambda c: ui_list.Band(0, c.lane, c.lane))
             for v, t in b.options["lanes"] if f.view == "board" or v == f.lanes]
    return ui_list.Spec(backlog_url(project_id, scope), name=lambda c: f"{c.task.key} {c.task.title}",
                        words=lambda c: (f"#{c.task.key}",), facets=facets, groupings=lanes,
                        sorts=(ui_list.Sort("key", "Key"),),
                        quick=(ui_list.Quick("all", "All"), ui_list.Quick("in_flow", "In a flow", {"in_flow": "1"}),
                               ui_list.Quick("blocked", "Blocked", {"blocked": "1"})))


def filters_html(b: Board, project_id: str, whole: Board | None = None) -> str:
    """Narrowing the tasks: the list's quick views and toolbar (search, Add filter, the lanes as Group), counted over
    every task (`whole`, else what the board shows)."""
    args = {**b.filters.query(), "group": b.filters.lanes}
    state = ui_list.State.read(backlog_list(b, project_id), args)
    return str(ui.toolbar(state, (whole or b).cards, "task", "Search key or title"))


def views_html(b: Board, project_id: str) -> str:
    words = {"board": "Board", "list": "List", "plan": "Plan"}
    keys = {"board": "b", "list": "l", "plan": "p"}
    return '<nav class="views" aria-label="Views">' + "".join(
        f'<a href="{e(backlog_url(project_id, b.filters.query(view=v)))}" data-key="{keys[v]}"'
        f'{" aria-current=page" if v == b.filters.view else ""}>{w}</a>' for v, w in words.items()) + "</nav>"


def lane_anchor(lane_id: str) -> str:
    """A lane's place on the board, so a link can open the whole board there."""
    return "lane-" + re.sub(r"[^A-Za-z0-9_-]", "-", lane_id)


def finding(b: Board, project_id: str) -> str:
    n = b.counts
    if not b.total:
        if b.feed is None or not b.feed.read_at:
            return lede(f"{e(project_label(project_id))}&rsquo;s tracker hasn&rsquo;t been read yet. "
                        "The engine&rsquo;s feed reads it within a minute of starting; <em>Read now</em> asks at once.")
        return lede(f"No tasks in {e(b.source)} yet. Add the first one.")
    parts = [f"{n['open']} open"]
    if n["approved"]:
        parts.append(f"{n['approved']} approved")
    if n["waits"]:
        parts.append(f'<a href="/inbox">{n["waits"]} {"waits" if n["waits"] == 1 else "wait"} for you</a>')
    if n["in_flow"] - n["waits"] > 0:
        parts.append(f"{n['in_flow'] - n['waits']} in a flow")
    if n["by_hand"]:
        parts.append(f"{n['by_hand']} in progress by hand")
    if n["blocked"]:
        parts.append(f"{n['blocked']} blocked")
    text = parts[0] + (": " + ", ".join(parts[1:]) if len(parts) > 1 else "") + "."
    if b.filters.active:  # the figures are the whole backlog's; say the board below is a slice of it, and the way out
        text += (f' This view shows {n["shown"]} of {b.total} tasks. '
                 f'<a href="{e(backlog_url(project_id, {"view": b.filters.view}))}">Show all {b.total}</a>')
    return lede(text)


def freshness(b: Board, project_id: str, form: str, view: BoardView) -> str:
    feed = b.feed
    if feed is None or not feed.read_at:
        age = "not read yet"
    else:
        try:
            read = dt.datetime.fromisoformat(feed.read_at.replace("Z", "+00:00"))
            age = f"read {ago((dt.datetime.now(dt.timezone.utc) - read).total_seconds())}"
        except ValueError:
            age = f"read {feed.read_at}"
    where = link(b.link, b.source, external=True) if b.link else e(b.source)
    warn = f' {mark("failed", "Last read failed")} <span class="note">{e(feed.error)}</span>' if feed and feed.error else ""
    sync = post_form("task-sync", {"project": project_id}, "Read now", form, css="quiet", busy="Reading…") if form else ""
    return (f'<div class="bsource"><span>{where} · <span class="note">{e(age)}</span>{warn}</span>{sync}'
            f'{link(settings_url(project_id), "Tasks settings")}</div>')


def drawer_html(view: BoardView, b: Board, c: Card, project_id: str, expanded: bool, form: str) -> str:
    """A task's details, read-only: every field the tracker returned, its links, its runs, Run ▸."""
    t = c.task
    close = backlog_url(project_id, b.filters.query())
    widen = backlog_url(project_id, {**b.filters.query(), "task": t.key, **({} if expanded else {"expand": "1"})})
    key, word = STATUS_MARK.get(t.status, ("unknown", t.status))
    parent = b.card(t.parent) if t.parent else None
    col = b.column(c.column)
    where = col.name if col else c.column
    fields_shown = {"status": mark(key, word), "kind": e(c.kind_name) if t.kind else "", "department": e(
        dict(b.options.get("department", [])).get(c.department, c.department)), "bucket": e(t.bucket),
        "priority": e(t.priority), "size": e(t.size),
        "parent": (f'<a href="{e(backlog_url(project_id, {**b.filters.query(), "task": t.parent}))}">'
                   f'{e(key_text(t.parent))}</a> {e(parent.task.title) if parent else ""}' if t.parent else ""),
        "blocked_by": "<br>".join(
            f'<a href="{e(backlog_url(project_id, {**b.filters.query(), "task": k}))}">{e(key_text(k))}</a> '
            f'{e(title)} <span class="note">{e(w)}</span>' for k, title, w in c.blocked) or (
            ", ".join(e(key_text(k)) for k in t.blocked_by) + ' <span class="note">all done</span>' if t.blocked_by else ""),
        "design": link(repo_file_url(project_id, c.design), c.design, external=True) if c.design else "",
        "url": link(t.url, t.url.split("://", 1)[-1], external=True) if t.url else "",
        "created": _when(t.created) if t.created else "", "updated": _when(t.updated) if t.updated else "",
        "closed": _when(t.closed) if t.closed else ""}
    rows = [(FIELD_WORDS[k], v) for k in MODEL_ORDER if (v := fields_shown.get(k))]
    rows += [(str(k)[:1].upper() + str(k)[1:], value_html(v)) for k, v in t.extra.items()]
    blocks = [x for x in b.cards if t.key in x.task.blocked_by]
    children = [x for x in b.cards if x.task.parent == t.key]
    links = []
    if t.prs:
        links.append(("Pull requests", "<br>".join(value_html(dict(p)) for p in t.prs)))
    if children:
        links.append(("Its parts", "<br>".join(
            f'<a href="{e(backlog_url(project_id, {**b.filters.query(), "task": x.task.key}))}">{e(key_text(x.task.key))}'
            f'</a> {e(x.task.title)}' for x in children)))
    if blocks:
        links.append(("It blocks", "<br>".join(
            f'<a href="{e(backlog_url(project_id, {**b.filters.query(), "task": x.task.key}))}">{e(key_text(x.task.key))}'
            f'</a> {e(x.task.title)}' for x in blocks)))
    runs_rows = []
    for m in c.runs:
        state = (mark("waiting", "Waits for you") if m.waits else mark("running", "Running") if not m.ended
                 else mark({"ok": "done"}.get(m.result, m.result if m.result in ("failed", "interrupted") else "done"),
                           {"ok": "Done", "approved": "Approved"}.get(m.result, m.result.capitalize() or "Ended")))
        runs_rows.append([link(flow_url(project_id, m.flow), m.flow_name), e(m.stage or "—"), state,
                          _when(m.started), link(run_url(project_id, m.flow, m.run), "Open")])
    runs = table([Col("Flow", phone=False), Col("Stage"), Col("Result"), Col("Started"), Col("")], runs_rows,
                 empty_text="No flow has run on this task yet.")
    start = ""
    flows = runnable(view, c) if "update" in view.can else []
    if flows and flows[0][1] and c.run is None and not t.is_closed:
        f0 = flows[0][0]
        start = f'<a class="button" href="{e(act_url(project_id, "task.start", t.key, f0.id))}">Start · {e(f0.name)}</a>'
    quiet = []
    if "update" in view.can and not t.is_closed and c.run is None:
        if t.status == "open":
            quiet.append(link(act_url(project_id, "task.approve", t.key), "Approve…"))
        elif t.status == "approved":
            quiet.append(link(act_url(project_id, "task.unapprove", t.key), "Un-approve…"))
        quiet += [link(act_url(project_id, "task.update", t.key), "Change…"),
                  link(act_url(project_id, "task.drop", t.key), "Drop…")]
    others = run_menu(view, c, project_id, "Other flows ▸") if len(flows) > 1 or (flows and not flows[0][1]) else ""
    if "update" in view.can and c.run is None and not t.is_closed and not start:
        why = factory_bindings.resolve(view.bindings, "task.start", t.kind, view.actions.get("task.start", {}))[1]
        start = f'<span class="note">{e(why or "Its kind’s flow is not one of the project’s.")}</span>'
    run_note = ""
    if c.run:
        run_note = (f'<p class="runnow">{mark("waiting" if c.waits else "running", "Waits for you" if c.waits else "Running")} '
                    f'{e(c.run.flow_name)} is at <strong>{e(c.run.step)}</strong>. '
                    + (link("/inbox", "Answer it in the inbox") if c.waits else link(
                        run_url(project_id, c.run.flow, c.run.run), "Follow the run")) + "</p>")
    report_note = (f'<p class="note">{link(report_url(project_id, "task", t.key), "Open its report")}: the stage, the step times against their usual '
                   f'and the proof counts.</p>' if has_report(project_id, "task", t.key)
                   else '<p class="note">Its report starts with the first run the engine makes on it.</p>')
    head = (f'<p class="where">On the board: <strong>{e(where)}</strong></p>{run_note}{report_note}'
            f'{actions(start, others, *quiet)}')
    said = "".join(f'<p class="note">{e(c["author"] or "Someone")} · {_when(c["at"])}</p>{text_html(c["body"])}'
                   for c in t.comments)  # part of the ask, as the steps read it
    main = (f'<h3>What it asks</h3>{text_html(t.body)}' + (f'<h3>Comments</h3>{said}' if said else "")
            + f'<h3>Fields</h3>{facts(rows)}')
    side = ((f"<h3>Links</h3>{facts(links)}" if links else "") + f"<h3>Runs</h3>{runs}"
            + mechanics([("Key", f"<code>{e(t.key)}</code>"), ("Board column", f"<code>{e(c.column)}</code>"),
                         *([("Moved from", f"<code>{e(t.marker)}</code>")] if t.marker else []),
                         ("Read", e(b.feed.read_at if b.feed else "never"))]))
    body = head + (f'<div class="drawer-body-grid"><div>{main}</div><div>{side}</div></div>' if expanded
                   else main + side)
    kicker = (f'{e(key_text(t.key))} · {mark(key, word)}'
              + (f' · {link(t.url, "Open in the tracker", external=True)}' if t.url else ""))
    width = "Narrow" if expanded else "Expand"
    tools = (f'<span class="drawer-tools"><a class="widen" href="{e(widen)}" aria-label="{width} the details">'
             f'{"⇥" if expanded else "⇤"}<span class="sr"> {width}</span></a>'
             f'<a class="close" href="{e(close)}" aria-label="Close" data-close>×</a></span>')
    return str(ui.panel("task", kicker, t.title, body, close=close, opened=True, tools=tools,
                        cls="wide" if expanded else ""))


def done_notice(args: Mapping[str, str], project_id: str) -> str:
    if said := DISPATCH_DONE.get(args.get("done", "")):
        return notice(*said)
    if args.get("done") == "act":
        flow, what = args.get("flow_name", ""), args.get("what", "")
        if args.get("asks"):
            return notice("running", "Started", f"{what}: {flow} runs now. It asks you in the Inbox when it needs you.")
        return notice("running", "Started", f"{what}: {flow} runs now. The board shows it as it moves.")
    if args.get("done") == "task-sync":
        if args.get("read"):
            return notice("done", "Read", "the tracker was read just now.")
        return notice("running", "Reading", "the tracker is still being read.")
    if args.get("done") == "tasks-settings":
        return change_started(workflow=args.get("workflow", ""))
    return ""


DISPATCH_DONE = {"resume": ("active", "On", "Dispatch is on: it is looking at the approved tasks now, "
                            "and again whenever you approve one or a place frees."),
                 "pause": ("paused", "Off", "Dispatch is off: nothing new starts; runs already started go on.")}


def dispatch_strip(queue: Any, over: Mapping[str, str], schedule: Any, readable: bool, unattended: bool,
                   form: str) -> str:
    """Dispatch on or off, how full it is, and what starts next. `over`: why the last triage left a ready task
    (dispatch.passed_over). `schedule`: the dispatch flow's ScheduleView, None
    when the engine has none; `readable`: whether the engine's schedules could be read at all."""
    button = ""
    if not readable:
        on, note = "Unknown", "the engine can\u2019t be read now"
    elif schedule is None:
        on, note = "Not set up", "the engine has not made its schedule yet"
    elif schedule.paused:
        new = schedule.note == schedules.NEW_FLOW_NOTE
        on, note = "Off", "never turned on" if new or not schedule.note else e(schedule.note)
        button = confirm_button("resume", {"schedule": schedule.schedule_id, "to": "backlog"}, "Turn dispatch on\u2026",
                                quiet=True)
    else:
        on, note = (("On", "starts when you approve or a place frees") if unattended
                    else ("On, held", f'{link("/#actions", "unattended runs are off")}: nothing starts'))
        button = post_form("pause", {"schedule": schedule.schedule_id, "to": "backlog"}, "Turn dispatch off", form,
                           css="quiet")
    following = next((c for c in queue.ready if c.key not in over), None)
    if following:
        figure, under = e(key_text(following.key)), e(following.title)
    elif queue.ready:
        first = queue.ready[0].key
        figure, under = "None", e(f"{key_text(first)} {over[first]}")
    elif queue.held:
        first = queue.held[0]
        figure, under = "None", e(f"{len(queue.held)} held. First: {key_text(first.key)}, {first.why}")
    else:
        figure, under = "None", "nothing is approved"
    full = not queue.free and queue.running < queue.max_parallel
    return str(ui.strip([("Dispatch", on, note),
                     ("Running", f"{queue.running} of {queue.max_parallel}",
                      "waiting: this machine is at its limit" if full else "runs at once"),
                     ("Next up", figure, under)])) + (actions(button) if button and form else "")


def confirm_dispatch_on(settings: EngineSettings, queue: Any, project_id: str, schedule_id: str, form: str) -> str:
    """What turning dispatch on allows, before it is on."""
    auto, kinds = queue.auto_approve, ", ".join(queue.ask_kinds)
    reviewed = "skips your design approval when the design review agrees"
    levels = [("Simple", (f"may take {' or '.join(queue.extra_flows)}; otherwise " if queue.extra_flows and auto else "")
               + (reviewed if auto else "its flow asks you, if it has a design approval")),
              ("Standard", reviewed if auto == "standard" else "its flow asks you, if it has a design approval"),
              ("Complex", "always asks you about its design")]
    skips = ui_detail.plain_list(f"<strong>{w}</strong>: {e(t)}." for w, t in levels) + (
        f"<p>Always asks, whatever the level: {e(kinds)}.</p>" if kinds and auto else "")
    first = (f"First: {e(key_text(queue.ready[0].key))} {e(queue.ready[0].title)}." if queue.ready
             else "Nothing can start now.")
    body = (f"<p>The factory then starts approved tasks by itself, up to {plural(queue.max_parallel, 'run')} at once: "
            f"this spends money. An agent judges each one first.</p>{skips}<p>A kind whose own flow has no design approval is asked "
            "about its design only when it is complex. Every merge still asks you.</p>"
            f"<p>{first}</p>")
    return confirm_page(settings, "Turn dispatch on?", body, "resume", {"schedule": schedule_id, "to": "backlog"},
                        "Turn on", form, backlog_url(project_id))


def backlog_page(settings: EngineSettings, view: BoardView, project_id: str, args: Mapping[str, str], form: str,
                 dispatch: str = "", whole: Board | None = None) -> str:
    """One project's backlog: the finding, dispatch, the toolbar, the view and a task's details. `whole`: the board
    with nothing narrowing it (`whole_filters`), which the toolbar counts over and a task outside the filters is
    found on."""
    b = view.board
    can_create = "create" in view.can
    new = f'<a class="button" href="{e(new_url(project_id))}">+ New task</a>' if can_create else ""
    head = (f'<div class="bhead">{views_html(b, project_id)}<div class="btools">{new}</div></div>'
            f'{freshness(b, project_id, form, view)}{filters_html(b, project_id, whole)}')
    problems = "".join(alert("failed", "Can’t read", e(p)) for p in b.problems)
    body = {"board": lambda: board_html(view, b, project_id), "list": lambda: list_html(view, b, project_id),
            "plan": lambda: plan_html(b, project_id)}[b.filters.view]()
    drawer = ""
    if key := args.get("task", ""):
        card = b.card(key)
        if card is None and whole is not None:  # outside the filters: find it on the whole board
            card = whole.card(key)
        if card is not None:
            drawer = drawer_html(view, b, card, project_id, args.get("expand") == "1", form)
    return layout(f"{project_label(project_id)} backlog", "/backlog", settings, None,
                  done_notice(args, project_id) + finding(b, project_id) + dispatch + problems + head
                  + f'<div class="bview view-{e(b.filters.view)}">{body}</div>' + drawer, project=project_id, tab="backlog")


@dataclass(frozen=True)
class ProjectBacklog:
    """A project as the Backlog page shows it: its board, or why there is none."""
    project: str
    view: BoardView | None  # None: no tracker, or it can't be read
    problem: str = ""


def read_age(b: Board) -> str:
    feed = b.feed
    if feed is None or not feed.read_at:
        return "not read yet"
    try:
        read = dt.datetime.fromisoformat(feed.read_at.replace("Z", "+00:00"))
    except ValueError:
        return f"read {feed.read_at}"
    return f"read {ago((dt.datetime.now(dt.timezone.utc) - read).total_seconds())}"


def next_lane(b: Board) -> tuple[Any, int] | None:
    """The first lane (milestone, by default) in the board's order that has open tasks, and how many; parked ones
    don't count."""
    for lane in b.lanes:
        if lane.note == "parked":
            continue
        n = sum(1 for cards in lane.cards.values() for c in cards if not c.task.is_closed)
        if n:
            return lane, n
    return None


def figure(label: str, n: int, href: str) -> str:
    value = f'<a href="{e(href)}">{n}</a>' if n and href else str(n)
    return f'<div class="pfig{" zero" if not n else ""}"><span class="pnum">{value}</span><span class="plabel">{e(label)}</span></div>'


def project_card(pb: ProjectBacklog) -> str:
    """One project, compact enough for a dozen side by side: its figures, what comes next, the ways in. The name
    opens the board; every other way is quiet (it repeats on every card)."""
    name, p = project_label(pb.project), pb.project
    settings_link = link(settings_url(p), "Tasks settings")
    if pb.view is None:
        said = (f'{mark("failed", "Can’t read")} <span class="note" title="{e(pb.problem)}">{e(pb.problem)}</span>'
                if pb.problem else
                '<span class="note">No tracker yet</span>')
        way = settings_link if pb.problem else link(settings_url(p), "Choose a tracker")
        return (f'<article class="pcard"><h2>{e(name)}</h2><p class="pline pclamp">{said}</p>'
                f'<p class="pways">{way}</p></article>')
    b = pb.view.board
    n = b.counts
    source = e(b.source or "its tracker")
    problems = "".join(f'<p class="pline pclamp" title="{e(x)}">{mark("failed", "Can’t read")} '
                       f'<span class="note">{e(x)}</span></p>'
                       for x in b.problems)
    figures = (figure("open", n["open"], backlog_url(p)) + figure("need you", n["waits"], "/inbox")
               + figure("in a flow", n["in_flow"], backlog_url(p, {"in_flow": "1"}))
               + figure("blocked", n["blocked"], backlog_url(p, {"blocked": "1"})))
    nxt = next_lane(b) if b.filters.lanes == "bucket" else None
    upcoming = (f'<p class="pline"><span class="note">Next</span> '
                f'<a href="{e(backlog_url(p, anchor=lane_anchor(nxt[0].id)))}">{e(nxt[0].name)}</a>'
                f' <span class="note">{nxt[1]} open{e(" · " + nxt[0].note) if nxt[0].note else ""}</span></p>'
                if nxt else "")
    if not b.total:
        upcoming = f'<p class="pline"><span class="note">No tasks in {source} yet</span></p>'
    ways = (f'<p class="pways">{link(backlog_url(p, {"view": "plan"}), "Plan")}'
            f'{link(backlog_url(p, {"view": "list"}), "List")}{settings_link}</p>')
    return (f'<article class="pcard{" waits" if n["waits"] else ""}">'
            f'<div class="phead"><h2><a href="{e(backlog_url(p))}">{e(name)}</a></h2>'
            f'<span class="note">{e(read_age(b))}</span></div>'
            f'<p class="pline psource note" title="{e(b.source)}">'
            f'{link(b.link, b.source, external=True) if b.link else source}</p>'
            f'{problems}<div class="pfigs">{figures}</div>{upcoming}{ways}</article>')


def index_finding(projects: list[ProjectBacklog]) -> str:
    """What the page shows, in one sentence however many projects there are."""
    boards = [pb for pb in projects if pb.view is not None]
    bare = [pb for pb in projects if pb.view is None and not pb.problem]
    broken = [pb for pb in projects if pb.problem]
    said = []
    if len(boards) == 1:
        n = boards[0].view.board.counts  # type: ignore[union-attr]
        said.append(f"{e(project_label(boards[0].project))} has {plural(n['open'], 'open task')}")
    elif boards:
        total = sum(pb.view.board.counts["open"] for pb in boards)  # type: ignore[union-attr]
        said.append(f"{plural(total, 'open task')} across {len(boards)} projects")
    waiting = [pb for pb in boards if pb.view.board.counts["waits"]]  # type: ignore[union-attr]
    if waiting:
        k = sum(pb.view.board.counts["waits"] for pb in waiting)  # type: ignore[union-attr]
        where = "" if len(boards) == 1 else " (" + e(", ".join(project_label(pb.project) for pb in waiting[:3])) + (
            f" and {len(waiting) - 3} more" if len(waiting) > 3 else "") + ")"
        said.append(f'<a href="/inbox">{k} {"waits" if k == 1 else "wait"} for you</a>{where}')
    if bare:
        said.append(f"{e(project_label(bare[0].project))} keeps no tracker yet" if len(bare) == 1 else
                    f"{len(bare)} projects keep no tracker yet")
    if broken:
        said.append(f"{plural(len(broken), 'project')} can&rsquo;t be read")
    return lede("; ".join(said) + "." if said else "The engine serves no project yet.")


def backlog_index(settings: EngineSettings, projects: list[ProjectBacklog]) -> str:
    """Every project of the engine as a compact card, those with a board first (the ones waiting for you leading),
    then those that can't be read, then those with no tracker yet; by name within each."""
    def order(pb: ProjectBacklog) -> tuple[int, int, str]:
        waits = pb.view.board.counts["waits"] if pb.view is not None else 0
        return (0 if pb.view is not None else 1 if pb.problem else 2, -waits, project_label(pb.project).lower())
    ordered = sorted(projects, key=order)
    cards = "".join(project_card(pb) for pb in ordered)
    return layout("Backlog", "/backlog", settings, None,
                  index_finding(ordered) + (f'<div class="pgrid">{cards}</div>' if cards else ""))


def no_tracker_page(settings: EngineSettings, project_id: str) -> str:
    """A project that keeps no tasks in a tracker yet: what that means and where to choose one (never an error)."""
    name = project_label(project_id)
    body = lede(f"{e(name)} keeps no tasks in a tracker yet, so it has no backlog to show.") + empty(
        "Its Tasks settings choose a tracker; the choice opens as a PR.", link(settings_url(project_id),
                                                                               "Open its Tasks settings"))
    return layout(f"{name} backlog", "/backlog", settings, None, body, project=project_id, tab="backlog")


# ---- the new task form (an action's confirm page is act_pages.py's) ---------------------------------------------

def words_form(p: Plan, form: str, back: str) -> str:
    """A task from the person's own words (task.capture): one box, then an agent drafts it. What the flow does and
    spends is said beside the button, so submitting starts it; one that touches production confirms first."""
    if p.refused and not p.fillable:
        return f'<p class="note">Writing it in your own words isn&rsquo;t available: {e(p.refused)}</p>'
    if p.production:
        return f'<p>{link(act_url(p.project, p.action), "Write it in your own words…")}</p>'
    send = {"project": p.project, "act": p.action, "flow": p.flow, "back": back, "form": form, "confirmed": "yes",
            "open": "run"}  # the person waits on the draft: the Desk opens the run it started
    held = (' The spend switch is off: it waits until you turn it on.' if p.held_for_spend else "")
    said = (f'<p class="note">An agent drafts the task and looks for duplicates and conflicts (it spends money). '
            f'Nothing is created until you approve it in the {link("/inbox", "Inbox")}.{held}</p>')
    return str(ui_form.form_grid([input_html(i, p.given.get(i.name, "")) for i in p.inputs], "/act/act",
                                 hidden(send), said + ui_form.sticky_actions(
                                     '<button type="submit" data-busy="Starting…">Draft the task</button>',
                                     link(back, "Cancel"))))


def new_task_page(settings: EngineSettings, p: Plan, form: str, words: Plan | None = None) -> str:
    """A new task: the catalog action's inputs as a form (whatever the catalog asks for). A flow that spends nothing
    and touches no production runs on submit, with what it does said on the form; any other goes to its confirm
    page first."""
    inputs = [input_html(i, p.given.get(i.name, "")) for i in p.inputs]
    back = backlog_url(p.project)
    direct = p.light and not p.spends and not p.production
    send = {"project": p.project, "act": "task.create"}
    if direct:  # it runs on submit
        send |= {"flow": p.flow, "back": back, "form": form, "confirmed": "yes"}
        submit = ui_form.sticky_actions('<button type="submit" data-busy="Creating…">Create task</button>',
                                        link(back, "Cancel"))
        made = ui_form.form_grid(inputs, "/act/act", hidden(send), submit)
    else:  # its confirm page first: a GET, so the fields fill that page and nothing is sent yet
        submit = ui_form.sticky_actions('<button type="submit">Review and create</button>', link(back, "Cancel"))
        made = (f'<form class="settings-form" method="get" action="/confirm">{hidden({"action": "act", **send})}'
                f'{ui_form.form_grid(inputs, submit=submit)}</form>')
    fields = (lede(f"A new task in {e(project_label(p.project))}&rsquo;s tracker, made by the flow its department binds "
                   f"to <code>task.create</code> (now <strong>{e(p.flow_name)}</strong>).") + made)
    body = fields if words is None else (lede("Say what you want in your own words.") + words_form(words, form, back)
                                         + '<h2>Or fill the fields yourself</h2>' + fields)
    return layout("New task", "/backlog", settings, None, body, project=p.project, back=tab_back(p.project, "backlog"))


# ---- the Tasks settings page -----------------------------------------------------------------------------------

TASK_FIELDS = frozenset(f.name for f in dataclasses.fields(tasks_model.Task))
PLACES = (("plan", "In the plan"), ("", "After the plan"), ("parked", "Parked"))


def field_reading(key: str, tasks: tuple[Any, ...], label: Mapping[str, str]) -> str:
    """What the tasks hold for one mapped field, read from the tasks themselves (nothing assumed about the field):
    how many have a value, and the commonest values."""
    if not tasks:
        return '<span class="note">no tasks read yet</span>'
    if key in TASK_FIELDS:
        values = [str(getattr(t, key) or "") for t in tasks]
    elif any(t.status == key for t in tasks):  # a status the tracker keeps in this field (in progress, dropped)
        return f"{sum(1 for t in tasks if t.status == key)} {'task' if sum(1 for t in tasks if t.status == key) == 1 else 'tasks'} now"
    else:
        return '<span class="note">none now</span>'
    seen = Counter(v for v in values if v)
    has = sum(seen.values())
    if not has:
        return f'{mark("unknown", "None found")} <span class="note">in {len(tasks)} tasks</span>'
    top = ", ".join(f"{e(label.get(v, v))} {n}" for v, n in seen.most_common(4))
    more = f' <span class="note">+{len(seen) - 4} more</span>' if len(seen) > 4 else ""
    return (f'{has} of {len(tasks)} <span class="note">·</span> {top}{more}' if has < len(tasks) else
            f'all {has} <span class="note">·</span> {top}{more}')


def settings_page(settings: EngineSettings, v: SettingsView, view: BoardView | None, form: str,
                  args: Mapping[str, str]) -> str:
    """Where a project's tasks live and how they read, each setting beside what the tasks hold now; the whole form
    is reviewed once (before → after) and opens one PR."""
    ts = v.settings
    kind = args.get("kind", "") if args.get("kind", "") in v.kinds_known else ts.tracker_kind if ts else "github"
    same = ts is not None and ts.tracker_kind == kind
    adapters = [(k, tasks_port.describe(k)) for k in v.kinds_known]
    chosen = dict(adapters).get(kind) or tasks_port.describe("github")
    tasks, feed = v.tasks, v.feed
    name = project_label(v.project)

    # the finding, and how current it is
    if ts is None:
        finding_text = (f"{e(name)} keeps no tasks in a tracker yet. Choose where they live below: saving opens a PR "
                        f"that adds <code>{e(v.path)}</code>, and the board reads them once it merges.")
    else:
        unnamed = sorted({t.kind for t in tasks if t.kind} - set(ts.kind_ids))
        finding_text = (f"{len(tasks)} tasks come from <strong>{e(v.where or chosen.name)}</strong>."
                        + (f" {plural(len(unnamed), 'kind')} found in them {'isn’t' if len(unnamed) == 1 else 'aren’t'}"
                           f" named here: {e(', '.join(unnamed))}." if unnamed else ""))
    health = (mark("done", "Settings hold") if ts is not None and not v.problems else
              mark("failed", plural(len(v.problems), "problem")) if v.problems else mark("unknown", "Not set up"))
    read = (f"read {e(read_age_of(feed.read_at))}" if feed and feed.read_at else "not read yet")
    every = f"reads changes every {e(v.pull_seconds)} s, everything every {e(round(v.reconcile_seconds / 60))} min"
    sync = ""
    if ts is not None and form:
        sync = (post_form("task-sync", {"project": v.project}, "Read now", form, css="quiet", busy="Reading…")
                + post_form("task-sync", {"project": v.project, "full": "1"}, "Read everything", form, css="quiet",
                            busy="Reading…"))
    status = (f'<div class="bsource tstatus"><span>{health}</span><span>{read} · {every}</span>{sync}</div>'
              if ts is not None else f'<div class="bsource tstatus"><span>{health}</span></div>')
    problems = "".join(alert("failed", "Problem", e(x)) for x in v.problems)
    if feed and feed.error:
        problems += alert("failed", "Last read failed", f'{e(feed.error)} <span class="note">{_when(feed.error_at)}</span>')

    # 1 · the source: one choice per adapter, then the chosen one's options
    choices = ui_form.choice_grid("tracker_kind", "Source", [
        ui_form.Choice(k, a.name, ", ".join(o.label for o in a.options) or "nothing to fill in") for k, a in adapters],
        picked=kind)
    now_opts = dict(ts.tracker) if same and ts else {}
    opts = [ui_form.field(o.label, f'<input type="text" id="s-{e(o.key)}" name="tracker.{e(o.key)}" value="'
                                   f'{e(now_opts.get(o.key, "") if isinstance(now_opts.get(o.key, ""), str) else "")}">',
                          help=o.help, for_id=f"s-{o.key}") for o in chosen.options]
    kept = [k for k, val in now_opts.items() if not isinstance(val, str)]
    if kept:
        opts.append(f'<p class="help setting wide">Kept as the file has them: '
                    f'{e(", ".join(f"[tracker] {k}" for k in kept))}.</p>')
    if not same and ts is not None:
        opts.append('<p class="help setting wide">A new source reads every task anew; the board shows them once the '
                    'PR merges and the feed has read it.</p>')
    # another source shows its own options: the page reloads with it (backlog_pages.SCRIPT, `data-reload`)
    source = (f'<div data-reload="{e(settings_url(v.project))}">{choices}</div>'
              + (ui_form.form_grid(opts) if opts else ""))

    # 2 · the fields: where each lives, beside what the tasks hold
    mapping = {**chosen.map, **(dict(ts.map) if same and ts else {})}
    kind_names = {k.id: k.label for k in (ts.kinds if ts else ())}
    frows = [[f"<strong>{e(k.replace('_', ' ').capitalize())}</strong>",
              f'<input type="text" class="mono" name="map.{e(k)}" value="{e(val)}" aria-label="{e(k)} is read from">',
              field_reading(k, tasks, kind_names if k == "kind" else {})] for k, val in mapping.items()]
    fields_html = (table([Col("Field", phone=False), Col("Read from"), Col("In the tasks now")], frows, cls="sedit")
                   + (f'<p class="help">In {e(chosen.name)}: {e(chosen.map_help)}.</p>' if chosen.map_help else "")
                   if frows else empty(f"{chosen.name} keeps every field itself: nothing to map."))

    # 3 · the kinds: one row each, the department from the org, what the tasks hold and what Start runs
    dept_names = dict(v.departments)
    count = Counter(t.kind for t in tasks)
    open_count = Counter(t.kind for t in tasks if not t.is_closed)

    def dept_select(n: int, current: str) -> str:
        known = list(v.departments) + ([(current, f"{current} (not in the org)")] if current and current not in dept_names else [])
        opts_ = '<option value="">Choose…</option>' + "".join(
            f'<option value="{e(d)}"{" selected" if d == current else ""}>{e(dn)}</option>' for d, dn in known)
        return f'<select name="kind.{n}.department" aria-label="Department">{opts_}</select>'

    def runs(kid: str) -> str:
        flow = v.bindings.flow("task.start", kid, v.start_flow) if v.bindings else v.start_flow
        return link(flow_url(v.project, flow), flow) if flow else '<span class="note">—</span>'

    def tasks_cell(kid: str) -> str:
        return (f'{count[kid]} <span class="note">{open_count[kid]} open</span>' if count.get(kid) else
                '<span class="note">none yet</span>')
    krows: list[list[str]] = []
    n = 0
    for k in (ts.kinds if ts else ()):
        krows.append([f'<input type="text" class="mono" name="kind.{n}.id" value="{e(k.id)}" aria-label="Kind" required>',
                      f'<input type="text" name="kind.{n}.name" value="{e(k.name)}" placeholder="{e(k.label)}" aria-label="Name">',
                      dept_select(n, k.department), tasks_cell(k.id), runs(k.id),
                      f'<label class="rm"><input type="checkbox" name="kind.{n}.remove" value="1"> Remove</label>'])
        n += 1
    for kid in sorted({t.kind for t in tasks if t.kind} - set(ts.kind_ids if ts else ())):
        krows.append([f'<input type="hidden" name="kind.{n}.suggested" value="1"><input type="text" class="mono" '
                      f'name="kind.{n}.id" value="{e(kid)}" aria-label="Kind">',
                      f'<input type="text" name="kind.{n}.name" value="" aria-label="Name">', dept_select(n, ""),
                      tasks_cell(kid), '<span class="note">found in the tasks: choose its department to add it</span>', ""])
        n += 1
    krows.append([f'<input type="text" class="mono" name="kind.{n}.id" value="" placeholder="new kind" aria-label="New kind">',
                  f'<input type="text" name="kind.{n}.name" value="" placeholder="Name" aria-label="Name">',
                  dept_select(n, ""), "", '<span class="note">add a kind</span>', ""])
    kinds_html = (table([Col("Kind", phone=False), Col("Name"), Col("Department"), Col("Tasks"), Col("Start runs"),
                         Col("")], krows, cls="sedit")
                  + '<p class="help">A task&rsquo;s kind decides its department, and so the flow Start runs; a '
                    'department binds its own flow per kind in <code>.factory/actions.toml</code>.</p>')

    # 4 · the milestones (the tracker's buckets): the plan's order, after the plan, parked
    buckets = {b.name: b for b in v.buckets}
    seen = Counter(t.bucket for t in tasks if t.bucket)
    open_b = Counter(t.bucket for t in tasks if t.bucket and not t.is_closed)
    order = list(ts.order) if ts else []
    parked = list(ts.parked) if ts else []
    rest = sorted((b for b in dict.fromkeys([*buckets, *seen]) if b not in order and b not in parked),
                  key=lambda b: (buckets[b].state == "closed" if b in buckets else False,
                                 buckets[b].due if b in buckets and buckets[b].due else "9999", b))
    brows: list[list[str]] = []
    for i, (bname, place) in enumerate([*((b, "plan") for b in order), *((b, "") for b in rest),
                                        *((b, "parked") for b in parked)]):
        bk = buckets.get(bname)
        state = (" <span class=\"note\">closed</span>" if bk and bk.state == "closed" else
                 " <span class=\"note\">not in the tracker</span>" if not bk and bname not in seen else "")
        pos = str(order.index(bname) + 1) if place == "plan" else ""
        select = (f'<select name="bucket.{i}.place" aria-label="Where it shows">'
                  + "".join(f'<option value="{e(val)}"{" selected" if val == place else ""}>{e(w)}</option>'
                            for val, w in PLACES) + "</select>")
        brows.append([f'<input type="text" inputmode="numeric" class="pos" name="bucket.{i}.pos" value="{e(pos)}" '
                      f'aria-label="Order in the plan">',
                      f'<input type="hidden" name="bucket.{i}.name" value="{e(bname)}">'
                      + (link(backlog_url(v.project, anchor=lane_anchor(bname)), bname) if ts else e(bname)) + state,
                      e(bk.due) if bk and bk.due else '<span class="note">—</span>',
                      f'{open_b[bname]} <span class="note">of {seen[bname]}</span>' if seen.get(bname) else
                      '<span class="note">none</span>', select])
    plan_html = (table([Col("Order"), Col("Milestone", phone=False), Col("Due"), Col("Open tasks"),
                        Col("On the board")], brows, cls="sedit",
                       empty_text="The tracker has no milestones yet.")
                 + '<p class="help">The board&rsquo;s lanes follow this: the plan by its order (1 first), then the '
                   'others by due date, then the parked ones folded at the end.</p>')

    designs = ui_form.form_grid([ui_form.field(
        "Where a task’s design is written", f'<input type="text" class="mono" id="s-designs" name="designs" '
        f'value="{e(ts.designs if ts else tasks_settings.DEFAULT_DESIGNS)}">',
        help="a path in the repo; {key} is the task’s key, {slug} its title in short", wide=True, for_id="s-designs")])
    submit = ui_form.sticky_actions('<button type="submit">Review changes…</button>', '<span class="note">Nothing '
                                    f'changes until you open the PR on the next page; it changes <code>{e(v.path)}'
                                    '</code> and applies once merged.</span>')
    body_form = (f'<form method="get" action="/confirm" class="settings-form" data-dirty>'
                 f'{hidden({"action": "tasks-settings", "project": v.project})}'
                 + part("Where the tasks live", source, info(
                     "The tracker keeps every task: its status, plan, priority and links. The board shows a copy the "
                     "feed keeps current; a change to a task is a flow run, never an edit here."))
                 + part("How each field is read", fields_html, info(
                     "Where the tracker keeps each of a task’s fields, beside what the tasks hold now: a field no "
                     "task has is likely read from the wrong place."))
                 + part("Kinds of task", kinds_html)
                 + part("Milestones and the plan", plan_html)
                 + part("Designs", designs)
                 + submit + "</form>")
    acts = ""
    if view is not None:
        arows = []
        for aid, a in view.actions.items():
            bound = dict(view.bindings.by_action.get(aid, {}))
            per = ", ".join(f"{e(kind_names.get(k, k))}: {link(flow_url(v.project, f), f)}" for k, f in bound.items())
            arows.append([f"<strong>{e(a['name'])}</strong>", e(a["does"]), link(flow_url(v.project, a["flow"]), a["flow"]),
                          per or '<span class="note">—</span>'])
        acts = details("What each action runs", table(
            [Col("Action", phone=False), Col("Does"), Col("Runs"), Col("Per kind")], arows),
            fact=plural(len(arows), "action"))
    body = done_notice(args, v.project) + lede(finding_text) + status + problems + body_form + acts
    return layout(f"{name} · Tasks settings", "/backlog", settings, None, body, project=v.project,
                  back=tab_back(v.project, "backlog"))


def read_age_of(iso: str) -> str:
    try:
        read = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso
    return ago((dt.datetime.now(dt.timezone.utc) - read).total_seconds())


def confirm_settings(settings: EngineSettings, project_id: str, before: str, after: str,
                     changes: list[tuple[str, str, str]], fields: dict[str, str], form: str) -> str:
    """The change, thing by thing (now → after), the file it writes folded; one button opens the PR."""
    if not changes and before == after:
        return layout("Nothing to change", "/backlog", settings, None,
                      f'<section class="card confirm"><p>The form matches the project&rsquo;s settings.</p>'
                      f'{actions(link(settings_url(project_id), "Back to the settings"))}</section>',
                      project=project_id, back=tab_back(project_id, "backlog"))

    def lines(text: str) -> str:
        return "<br>".join(e(x) for x in text.splitlines()) or '<span class="note">—</span>'
    tbl = table([Col("", phone=False), Col("Now"), Col("After")],
                [[f"<strong>{e(what)}</strong>", lines(now), f"<strong>{lines(new)}</strong>"]
                 for what, now, new in changes])
    body = (f"<p><strong>{e(project_label(project_id))}</strong> · <code>{e('.factory/tasks.toml')}</code></p>{tbl}"
            + details("The file after", ui_detail.codeblock(after, small=True))
            + '<p class="note">This opens one PR; the settings apply once you merge it.</p>')
    title = "Open a PR for this change?" if len(changes) == 1 else f"Open a PR for these {len(changes)} changes?"
    return confirm_page(settings, title, body, "tasks-settings", {"project": project_id, **fields}, "Open the PR", form,
                        settings_url(project_id))


# ---- the board's own styles and script (served after the design system's sheets and pages.SCRIPT) ------------
# Tokens only (sfactory/ui/tokens.py); a state's tone only adds to its mark's shape and word. The grid places one
# column per cell (grid-auto-flow), so the board's own columns decide how many: no inline style (the desk's CSP allows
# none) and no count written down.

STYLE = """
.images-field{display:none}
html.js .images-field{display:block}
.images-bar{margin:4px 0;display:flex;gap:8px;align-items:center}
.images-bar .help{margin:0}
.images-add{min-width:var(--tap);min-height:var(--tap);padding:0 8px;line-height:1}
.images-add,.images-list button{flex:none}
.images-list button{min-width:var(--tap);min-height:var(--tap)}
.images-list{list-style:none;margin:4px 0 0;padding:0;display:flex;flex-wrap:wrap;gap:8px}
.images-list li{display:flex;align-items:center;gap:6px;border:1px solid var(--border);border-radius:var(--radius);
padding:4px 6px;max-width:100%}
.images-list img{width:32px;height:32px;object-fit:cover}
.images-list .iname{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:14em}
.dropping{outline:2px dashed var(--ink);outline-offset:2px}
.pgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,300px),1fr));gap:12px;margin-top:8px;
align-items:start}
.pcard{display:grid;gap:8px;background:var(--bg);border:1px solid var(--border);border-radius:var(--radius);padding:12px 14px;
box-shadow:0 1px 2px var(--shadow)}
.pcard:hover{border-color:var(--ink)}
.pcard.waits{border-left:3px solid var(--warn)}
.pcard h2{margin:0;font-size:var(--size-finding);font-weight:600;line-height:1.25;overflow-wrap:anywhere}
.pcard h2 a{color:var(--fg);text-decoration:none}
.pcard h2 a:hover,.pcard h2 a:focus-visible{text-decoration:underline}
.pcard p{margin:0}
.phead{display:flex;align-items:baseline;justify-content:space-between;gap:10px}
.phead .note{font-size:var(--size-label);white-space:nowrap}
.psource{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pclamp{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;line-clamp:2;overflow:hidden}
.pline{font-size:var(--size-note);overflow-wrap:anywhere}
.pline a{color:var(--fg)}
.pfigs{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));border-top:1px solid var(--border);
border-bottom:1px solid var(--border);padding:6px 0}
.pfig{display:grid;gap:0;padding-right:6px}
.pfig+.pfig{padding-left:8px;border-left:1px solid var(--border)}
.pnum{font-size:var(--size-finding);line-height:1.2;font-variant-numeric:tabular-nums}
.pnum a{color:inherit;text-decoration:none}
.pnum a:hover,.pnum a:focus-visible{text-decoration:underline}
.plabel{font-size:var(--size-label);color:var(--muted);line-height:1.25}
.pfig.zero .pnum{color:var(--muted)}
.pways{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:var(--size-note)}
.bhead{display:flex;flex-wrap:wrap;align-items:center;gap:10px 16px;margin:6px 0 8px}
.btools{margin-left:auto;display:flex;gap:10px;align-items:center}
a.button{display:inline-flex;align-items:center;min-height:40px;padding:0 16px;border-radius:var(--radius);background:var(--fg);
color:var(--bg);font-weight:600;text-decoration:none;white-space:nowrap}
a.button:hover,a.button:focus-visible{background:var(--ink)}
nav.views{display:inline-flex;border:1px solid var(--border);border-radius:var(--radius);padding:3px;gap:2px;background:var(--card)}
nav.views a{display:inline-flex;align-items:center;min-height:34px;padding:0 14px;border-radius:var(--radius);color:var(--fg);
text-decoration:none;font-size:var(--size-body)}
nav.views a:hover{background:var(--track)}
nav.views a[aria-current=page]{background:var(--fg);color:var(--bg);font-weight:600}
.bsource{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px;font-size:var(--size-note);color:var(--muted);margin:0 0 10px}
.bsource button.quiet{min-height:30px;font-size:var(--size-note)}
.kanban{--colw:236px;overflow:auto;max-height:calc(100vh - 150px);border:1px solid var(--border);border-radius:var(--radius);
background:var(--card);margin:0 0 8px;overscroll-behavior:contain}
.kanban:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
.colheads,.lane-cols{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(var(--colw),1fr);gap:0;min-width:min-content}
.colheads{position:sticky;top:0;z-index:3;background:var(--card);border-bottom:1px solid var(--border)}
.colhead{display:grid;grid-template-columns:1fr auto;align-items:end;gap:0 8px;padding:8px 12px 8px;
border-right:1px solid var(--border);border-top:3px solid transparent}
.colhead.inflow{border-top-color:var(--ink)}
.colhead:last-child,.col:last-child{border-right:0}
.colhead .cname{font-size:var(--size-body);font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.colhead .ccount{font-size:var(--size-label);color:var(--muted);font-variant-numeric:tabular-nums}
details.lane{scroll-margin-top:56px;border-bottom:1px solid var(--border)}
details.lane:last-child{border-bottom:0}
details.lane>summary{position:sticky;left:0;display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px;
padding:8px 12px;cursor:pointer;list-style:none;max-width:calc(100vw - 80px);box-sizing:border-box}
details.lane>summary::-webkit-details-marker{display:none}
details.lane>summary::before{content:"▸";color:var(--muted);width:1em;transition:transform .12s}
details.lane[open]>summary::before{transform:rotate(90deg)}
details.lane>summary:hover .lname{color:var(--ink)}
.lname{font-size:var(--size-body);font-weight:600}
.lcount{font-size:var(--size-label);color:var(--muted);font-variant-numeric:tabular-nums;border:1px solid var(--border);
border-radius:999px;padding:0 7px}
.lnote{font-size:var(--size-label);color:var(--muted)}
.ldist{font-size:var(--size-label);color:var(--muted)}
details.lane[open] .ldist{display:none}
.col{display:flex;flex-direction:column;gap:8px;padding:6px 8px 12px;border-right:1px solid var(--border);
min-height:44px;min-width:0;transition:background .12s}
.col.drop-ok{background:var(--track);outline:2px dashed var(--ink);outline-offset:-4px;border-radius:var(--radius)}
.col.drop-no{opacity:.45}
.tcard{position:relative;display:grid;gap:5px;background:var(--bg);border:1px solid var(--border);border-radius:var(--radius);
padding:8px 10px 9px;box-shadow:0 1px 2px var(--shadow)}
.tcard:hover{border-color:var(--ink)}
.tcard.waits{border-left:3px solid var(--warn)}
.tcard.stopped{border-left:3px solid var(--danger)}
.tcard.blocked{border-style:dashed}
.tcard[draggable=true]{cursor:grab}
.tcard.dragging{opacity:.45;cursor:grabbing}
a.tlink{display:grid;gap:3px;color:var(--fg);text-decoration:none}
a.tlink::after{content:"";position:absolute;inset:0;border-radius:var(--radius)}
a.tlink:focus-visible{outline:none}
.tcard:has(a.tlink:focus-visible){outline:2px solid var(--ink);outline-offset:2px}
.ttop{display:flex;justify-content:space-between;align-items:center;gap:6px}
.tkey{font-family:var(--mono);font-size:var(--size-label);color:var(--muted)}
.ttitle{font-size:var(--size-body);line-height:1.35;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;
overflow:hidden;overflow-wrap:anywhere}
.prio{font-size:var(--size-label);font-weight:600;border:1px solid var(--border);border-radius:var(--radius);padding:0 5px;color:var(--muted)}
.prio-p0{border-color:var(--fg);color:var(--bg);background:var(--fg)}
.prio-p1{border-color:var(--fg);color:var(--fg)}
.tmeta{font-size:var(--size-label);color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
ul.tmarks{list-style:none;margin:0;padding:0;display:grid;gap:2px;font-size:var(--size-label)}
ul.tmarks .mark svg{width:14px;height:14px}
.pr{font-size:var(--size-label);border:1px solid var(--ink);color:var(--ink);border-radius:var(--radius);padding:0 5px}
details.runmenu{position:relative;z-index:1;justify-self:start}
details.runmenu>summary{list-style:none;cursor:pointer;font-size:var(--size-label);font-weight:600;color:var(--ink);
min-height:24px;display:inline-flex;align-items:center;padding:0 6px;margin-left:-6px;border-radius:var(--radius)}
details.runmenu>summary::-webkit-details-marker{display:none}
details.runmenu>summary:hover,details.runmenu[open]>summary{background:var(--track)}
details.runmenu>ul{position:absolute;z-index:6;top:26px;left:-6px;min-width:220px;list-style:none;margin:0;padding:6px;
background:var(--card);border:1px solid var(--border);border-radius:var(--radius);box-shadow:0 8px 28px var(--shadow)}
details.runmenu>ul a{display:flex;flex-wrap:wrap;gap:2px 8px;align-items:baseline;padding:8px 10px;min-height:28px;
border-radius:var(--radius);color:var(--fg);text-decoration:none;font-size:var(--size-note)}
details.runmenu>ul a:hover,details.runmenu>ul a:focus-visible{background:var(--track)}
.cempty{display:block;min-height:24px}
.drag-note{margin:4px 0 0}
p.sorts a{color:var(--ink)}
p.sorts a[aria-current]{font-weight:600;color:var(--fg)}
table.plan td a{font-variant-numeric:tabular-nums}
.drawer.wide .drawer-panel{width:min(1080px,100vw)}
.drawer-tools{grid-column:2;grid-row:1/3;display:flex;align-items:flex-start;gap:2px}
.drawer-tools a{display:inline-flex;align-items:center;justify-content:center;min-width:44px;min-height:44px;
color:var(--fg);text-decoration:none;border-radius:50%}
.drawer-tools a.close{font-size:var(--size-title)}
.drawer-tools a.widen{font-size:var(--size-finding);color:var(--muted)}
.drawer-tools a:hover{background:var(--track)}
.drawer-tools a.close{grid-column:auto;grid-row:auto}
.drawer h3{font-size:var(--size-label);font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:.05em;
margin:22px 0 6px}
.drawer p.where{margin:12px 0 0;font-size:var(--size-body)}
.drawer p.runnow{margin:8px 0 0;font-size:var(--size-body)}
.drawer.wide .drawer-body-grid{display:grid;grid-template-columns:minmax(0,3fr) minmax(0,2fr);gap:0 32px}
.body-text{font-size:var(--size-body);line-height:1.55;max-width:72ch;overflow-wrap:anywhere}
.body-text p{margin:0 0 10px}
.body-text ul{margin:0 0 10px;padding-left:20px}.body-text li{margin:0 0 4px}
.body-text h4{font-size:var(--size-body);margin:14px 0 6px}
.body-text code{font-family:var(--mono);font-size:var(--size-note);background:var(--track);padding:0 3px;border-radius:var(--radius)}
.tstatus{gap:6px 16px;margin:0 0 14px}
table.sedit td{vertical-align:middle}
table.sedit input[type=text],table.sedit select{font:inherit;font-size:var(--size-note);color:var(--fg);background:var(--bg);
border:1px solid var(--border);border-radius:var(--radius);min-height:34px;padding:0 8px;width:100%;box-sizing:border-box;
min-width:120px}
table.sedit input.pos{width:4.5em;min-width:0;text-align:right;font-variant-numeric:tabular-nums}
table.sedit input.mono{min-width:230px}
table.sedit select[name$=".place"]{max-width:190px}
.settings-form .setting input.mono{max-width:560px}
input.mono{font-family:var(--mono);font-size:var(--size-note)}
label.rm{display:inline-flex;gap:5px;align-items:center;font-size:var(--size-note);color:var(--muted);white-space:nowrap}
@media (max-width:700px){
.kanban{--colw:78vw;max-height:none;scroll-snap-type:x mandatory}
.col,.colhead{scroll-snap-align:start}
.btools{margin-left:0}
}
@media (prefers-reduced-motion:reduce){.col,details.lane>summary::before{transition:none}}
"""

SCRIPT = r"""(() => {
document.documentElement.classList.add("js");
// `/` searches; b, l, p switch the view
document.addEventListener("keydown", (ev) => {
  const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName || "");
  if (typing || ev.metaKey || ev.ctrlKey || ev.altKey) return;
  if (ev.key === "/") {
    const s = document.querySelector("input[data-list-search]");
    if (s) { ev.preventDefault(); s.focus(); s.select(); }
    return;
  }
  const view = document.querySelector(`nav.views a[data-key="${ev.key}"]`);
  if (view) { ev.preventDefault(); location.href = view.href; }
});
// a folded lane stays folded in the link (the URL's `fold`)
document.querySelectorAll("details.lane").forEach((lane) => {
  lane.addEventListener("toggle", () => {
    const url = new URL(location.href);
    const folded = [...document.querySelectorAll("details.lane:not([open])")].map((d) => d.dataset.lane);
    if (folded.length) url.searchParams.set("fold", folded.join(",")); else url.searchParams.delete("fold");
    history.replaceState(null, "", url);
  });
});
// the Tasks settings page: another source shows its own options
document.querySelectorAll("[data-reload]").forEach((box) => {
  box.addEventListener("change", (ev) => {
    const url = new URL(box.dataset.reload, location.href);
    url.searchParams.set("kind", ev.target.value);
    location.href = url;
  });
});
// one run menu open at a time; a click elsewhere closes it
document.addEventListener("click", (ev) => {
  document.querySelectorAll("details.runmenu[open]").forEach((d) => { if (!d.contains(ev.target)) d.open = false; });
});
// drag a card to Approved to approve it (back to Open to un-approve), to its flow's first stage to start it, or to
// Dropped to drop it: each opens the action's confirm page (nothing changes from a drop alone); only a run moves a
// card between stages
let dragged = null;
const cards = document.querySelectorAll(".tcard[draggable=true]");
if (cards.length) document.querySelector("[data-drag-note]")?.removeAttribute("hidden");
const target = (col) => {
  if (!dragged || !col) return "";
  if (col.dataset.accept === "start" && dragged.dataset.start && col.dataset.col === dragged.dataset.startColumn) return dragged.dataset.start;
  if (col.dataset.accept === "approve" && dragged.dataset.approve) return dragged.dataset.approve;
  if (col.dataset.accept === "unapprove" && dragged.dataset.unapprove) return dragged.dataset.unapprove;
  if (col.dataset.accept === "drop" && dragged.dataset.drop) return dragged.dataset.drop;
  return "";
};
cards.forEach((card) => {
  card.addEventListener("dragstart", (ev) => {
    dragged = card;
    card.classList.add("dragging");
    ev.dataTransfer.effectAllowed = "move";
    ev.dataTransfer.setData("text/plain", card.dataset.key);
    document.querySelectorAll(".col").forEach((c) => c.classList.add(target(c) ? "drop-ok" : "drop-no"));
  });
  card.addEventListener("dragend", () => {
    card.classList.remove("dragging");
    dragged = null;
    document.querySelectorAll(".col").forEach((c) => c.classList.remove("drop-ok", "drop-no"));
  });
});
document.querySelectorAll(".col").forEach((col) => {
  col.addEventListener("dragover", (ev) => { if (target(col)) ev.preventDefault(); });
  col.addEventListener("drop", (ev) => {
    const go = target(col);
    if (go) { ev.preventDefault(); location.href = go; }
  });
});
// images added to a new task: "+" or a drop on the form's box; each shows its name and a Remove; the form's one hidden
// field holds them all (name, type, base64) and the form's size is kept under what a request may hold
document.querySelectorAll("[data-images]").forEach((box) => {
  const form = box.closest("form");
  const hold = box.querySelector('input[type="hidden"]');
  const pick = box.querySelector(".images-pick");
  const list = box.querySelector(".images-list");
  const say = box.querySelector("[data-images-say]");
  const types = box.dataset.types.split(",");
  const limit = Number(box.dataset.limit);
  const items = [];
  const size = () => new URLSearchParams(new FormData(form)).toString().length;
  const sync = () => {
    hold.value = items.length ? JSON.stringify(items.map(({ name, type, data }) => ({ name, type, data }))) : "";
    list.replaceChildren(...items.map((it, n) => {
      const li = document.createElement("li");
      const img = document.createElement("img");
      img.src = it.url; img.alt = "";
      const name = document.createElement("span");
      name.className = "iname"; name.textContent = it.name;
      const rm = document.createElement("button");
      rm.type = "button"; rm.textContent = "Remove"; rm.setAttribute("aria-label", `Remove ${it.name}`);
      rm.addEventListener("click", () => { URL.revokeObjectURL(it.url); items.splice(n, 1); sync(); say.textContent = `${it.name} removed.`; });
      li.append(img, name, rm);
      return li;
    }));
  };
  const add = async (files) => {
    for (const file of files) {
      if (!types.includes(file.type)) { say.textContent = `${file.name}: only PNG, JPEG, GIF and WebP images can be added.`; continue; }
      const data = await new Promise((done) => {
        const r = new FileReader();
        r.onload = () => done(String(r.result).split(",")[1] || "");
        r.readAsDataURL(file);
      });
      const item = { name: file.name, type: file.type, data, url: URL.createObjectURL(file) };
      items.push(item); sync();
      if (!data || size() > limit) {
        items.pop(); URL.revokeObjectURL(item.url); sync();
        say.textContent = `${file.name}: too large to send with this form.`;
        continue;
      }
      say.textContent = `${file.name} added.`;
    }
  };
  box.querySelector(".images-add").addEventListener("click", () => pick.click());
  pick.addEventListener("change", () => { add([...pick.files]); pick.value = ""; });
  const targets = [box, ...form.querySelectorAll("textarea")];
  targets.forEach((t) => {
    t.addEventListener("dragover", (ev) => {
      if (![...(ev.dataTransfer?.types || [])].includes("Files")) return;
      ev.preventDefault();
      targets.forEach((x) => x.classList.add("dropping"));
      say.textContent = "Drop the image here to add it.";
    });
    t.addEventListener("dragleave", () => { targets.forEach((x) => x.classList.remove("dropping")); say.textContent = ""; });
    t.addEventListener("drop", (ev) => {
      ev.preventDefault();
      targets.forEach((x) => x.classList.remove("dropping"));
      add([...ev.dataTransfer.files]);
    });
  });
});
})();
"""
