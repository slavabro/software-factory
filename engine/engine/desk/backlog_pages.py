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

import datetime as dt
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from engine.backlog import BoardView, Plan, SettingsView, runnable
from engine.desk.pages import flow_url, run_url_of as run_url
from engine.desk.pages import (Col, actions, ago, confirm_page, details, e, empty, facts, hidden, info, layout, lede,
                               link, mark, mechanics, notice, part, plural, post_form, project_label, table)
from engine.factory import board as factory_board
from engine.factory import tasks_port
from engine.settings import EngineSettings

Board = Any  # sfactory.board.Board (standard library, outside this package's type check)
Card = Any
DAYS_CHOICES = (14, 30, 90, 365)
MODEL_ORDER = ("status", "kind", "department", "bucket", "priority", "size", "parent", "blocked_by", "design", "url",
               "created", "updated", "closed")
FIELD_WORDS = {"blocked_by": "Blocked by", "url": "In the tracker", "kind": "Kind", "department": "Department",
               "bucket": "Bucket", "priority": "Priority", "size": "Size", "parent": "Part of", "design": "Design",
               "created": "Created", "updated": "Updated", "closed": "Closed", "status": "Status"}
STATUS_MARK = {"open": ("active", "Open"), "in_progress": ("running", "In progress"), "done": ("done", "Done"),
               "dropped": ("skipped", "Dropped")}
URL = re.compile(r"https?://[^\s<>\"']+")
ISO = re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")


# ---- links ------------------------------------------------------------------------------------------------------

def backlog_url(project_id: str, query: Mapping[str, str] | None = None, anchor: str = "") -> str:
    return "/backlog?" + urlencode({"project": project_id, **(query or {})}) + (f"#{anchor}" if anchor else "")


def settings_url(project_id: str) -> str:
    return "/backlog/settings?" + urlencode({"project": project_id})


def new_url(project_id: str) -> str:
    return "/backlog/new?" + urlencode({"project": project_id})


def act_url(project_id: str, action: str, task: str = "", flow: str = "", given: Mapping[str, str] | None = None) -> str:
    """The confirm page of an action: what it runs, then the button."""
    fields = {"action": "task-act", "project": project_id, "act": action, **({"task": task} if task else {}),
              **({"flow": flow} if flow else {}), **{f"in.{k}": v for k, v in (given or {}).items() if v}}
    return "/confirm?" + urlencode(fields)


def repo_file_url(project_id: str, path: str, branch: str = "main") -> str:
    return f"https://github.com/{project_id}/blob/{branch}/{path}" if "/" in project_id else ""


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
        if all(not isinstance(v, (dict, list, tuple)) for v in value):
            return '<ul class="chips">' + "".join(f"<li>{value_html(v)}</li>" for v in value) + "</ul>"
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
    return f"#{key}" if key.isdigit() else key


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
        if bound:
            attrs |= {"data-start": act_url(project_id, "task.start", t.key, bound[0][0].id),
                      "data-flow": bound[0][0].name}
    drag = "".join(f' {k}="{e(v)}"' for k, v in attrs.items())
    here = backlog_url(project_id, {**b.filters.query(), "task": t.key})
    meta_html = f'<div class="tmeta">{meta}</div>' if meta else ""
    return (f'<article class="tcard {states}"{drag}>'
            f'<a class="tlink" href="{e(here)}"><span class="ttop"><span class="tkey">{e(key_text(t.key))}</span>'
            f'{prio}</span><span class="ttitle">{e(t.title)}</span></a>'
            f'{meta_html}{card_marks(c, b)}{run_menu(view, c, project_id)}</article>')


def column_head(col: Any, b: Board, first_of_group: bool) -> str:
    counted = f"{col.count}" if col.id not in ("done", "dropped") or col.count == col.total else \
        f"{col.count} of {col.total}"
    group = f'<span class="cgroup">{e(col.group)} flow</span>' if col.group and first_of_group else \
        ('<span class="cgroup" aria-hidden="true">&nbsp;</span>' if col.group else "")
    where = " inflow" if col.flow else ""
    return (f'<div class="colhead{where}" data-col="{e(col.id)}">{group}<span class="cname">{e(col.name)}</span>'
            f'<span class="ccount">{e(counted)}</span></div>')


def lane_summary(lane: Any, b: Board) -> str:
    parts = [f"{len(cards)} {next(c.name for c in b.columns if c.id == cid).lower()}"
             for cid, cards in lane.cards.items() if cards]
    return " · ".join(parts)


def board_html(view: BoardView, b: Board, project_id: str) -> str:
    if not b.lanes:
        return empty("No task matches these filters.", link(backlog_url(project_id, {"view": b.filters.view}),
                                                            "Clear the filters"))
    n = len(b.columns)
    groups_seen: set[str] = set()
    heads = []
    for col in b.columns:
        first = bool(col.flow) and col.flow not in groups_seen
        groups_seen.add(col.flow)
        heads.append(column_head(col, b, first))
    lanes = []
    for lane in b.lanes:
        cells = []
        for col in b.columns:
            cards = lane.cards.get(col.id, [])
            drop = {"done": "", "dropped": "drop"}.get(col.id, "")
            if col.flow and col.id.endswith(":0"):
                drop = "start"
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
            f'<div class="lane-cols cols-{n}">{"".join(cells)}</div></details>')
    return (f'<div class="kanban" role="region" aria-label="Board" tabindex="0">'
            f'<div class="colheads cols-{n}">{"".join(heads)}</div>{"".join(lanes)}</div>'
            '<p class="note drag-note" hidden data-drag-note>Drag a card to the first stage to start it, or to Dropped '
            "to drop it. Only a run moves a card between stages.</p>")


SORT_WORDS = {"key": "Key", "title": "Title", "column": "Where", "bucket": "Bucket", "kind": "Kind",
              "department": "Department", "priority": "Priority", "size": "Size", "updated": "Updated"}


def list_html(view: BoardView, b: Board, project_id: str) -> str:
    names = {c.id: (f"{c.group} · {c.name}" if c.group else c.name) for c in b.columns}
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
        bar = (f'<span class="share"><svg class="bar" viewBox="0 0 90 8" aria-hidden="true"><rect class="track" '
               f'width="90" height="8" rx="4"/><rect width="{round(90 * done / whole) if whole else 0}" height="8" '
               f'rx="4"/></svg><span class="pct">{done} of {whole}</span></span>')
        name = bucket or factory_board.NO_BUCKET
        url = backlog_url(project_id, b.filters.query(view="board", bucket=bucket or "-"))
        rows.append([f'<a href="{e(url)}">{e(name)}</a>', *cells, bar])
    cols = [Col("Bucket", phone=False), *(Col(c.name, num=True) for c in b.columns), Col("Done")]
    return table(cols, rows, cls="plan", empty_text="No task matches these filters.")


def filters_html(b: Board, project_id: str) -> str:
    f = b.filters

    def select(name: str, label: str, options: list[tuple[str, str]], current: str) -> str:
        opts = "".join(f'<option value="{e(v)}"{" selected" if v == current else ""}>{e(t)}</option>' for v, t in options)
        return (f'<label class="fsel"><span class="sr">{e(label)}</span><select name="{e(name)}" aria-label="{e(label)}">'
                f'<option value="">{e(label)}: all</option>{opts}</select></label>')

    def check(name: str, label: str, on: bool) -> str:
        return (f'<label class="fchk"><input type="checkbox" name="{e(name)}" value="1"{" checked" if on else ""}>'
                f' {e(label)}</label>')

    keep = {"view": f.view, **({"sort": f.sort} if f.sort != "key" else {}), **({"fold": ",".join(f.fold)} if f.fold else {})}
    days = "".join(f'<option value="{d}"{" selected" if d == f.days else ""}>Done, dropped: {d} days</option>'
                   for d in DAYS_CHOICES)
    lanes = "".join(f'<option value="{e(v)}"{" selected" if v == f.lanes else ""}>Lanes: {e(t)}</option>'
                    for v, t in b.options["lanes"])
    body = (hidden({"project": project_id, **keep})
            + f'<input class="fsearch" type="search" name="q" value="{e(f.q)}" placeholder="Search key or title" '
              'aria-label="Search key or title" data-search-key="/">'
            + select("kind", "Kind", b.options["kind"], f.kind)
            + select("department", "Department", b.options["department"], f.department)
            + select("bucket", "Bucket", b.options["bucket"], f.bucket)
            + select("priority", "Priority", b.options["priority"], f.priority)
            + select("size", "Size", b.options["size"], f.size)
            + (select("column", "Where", b.options["column"], f.column) if f.view != "board" else "")
            + check("blocked", "Blocked", f.blocked) + check("in_flow", "In a flow", f.in_flow)
            + check("has_pr", "Has a PR", f.has_pr)
            + (f'<label class="fsel"><span class="sr">Lanes</span><select name="lanes" aria-label="Lanes">{lanes}'
               '</select></label>' if f.view == "board" else "")
            + f'<label class="fsel"><span class="sr">Done window</span><select name="days" aria-label="Done window">'
              f'{days}</select></label>'
            + '<button type="submit" class="secondary" data-apply>Apply</button>')
    def said(name: str, value: str) -> str:  # a filter's value as its own control names it (a column's name, not its id)
        return str(dict(b.options.get(name, [])).get(value, value))
    chips = "".join(
        f'<li><a href="{e(backlog_url(project_id, f.query(**{name: False if isinstance(getattr(f, name), bool) else ""})))}"'
        f' aria-label="Remove the filter {e(FIELD_WORDS.get(name, name))} {e(said(name, value))}">'
        f'{e(FIELD_WORDS.get(name, name.replace("_", " ").capitalize()))}: {e(said(name, value))} '
        f'<span aria-hidden="true">×</span></a></li>' for name, value in f.active)
    clear = (f'<li><a class="clear" href="{e(backlog_url(project_id, {"view": f.view}))}">Clear all</a></li>'
             if len(f.active) > 1 else "")
    return (f'<form class="bfilters" method="get" action="/backlog" data-autosubmit role="search">{body}</form>'
            + (f'<ul class="fchips" aria-label="Filters on">{chips}{clear}</ul>' if chips else ""))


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
    where = (f"{col.group} flow · {col.name}" if col and col.group else col.name if col else c.column)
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
    if flows and c.run is None and not t.is_closed:
        f0 = flows[0][0]
        start = f'<a class="button" href="{e(act_url(project_id, "task.start", t.key, f0.id))}">Start · {e(f0.name)}</a>'
    quiet = []
    if "update" in view.can and not t.is_closed and c.run is None:
        quiet += [link(act_url(project_id, "task.update", t.key), "Change…"),
                  link(act_url(project_id, "task.drop", t.key), "Drop…")]
    others = run_menu(view, c, project_id, "Other flows ▸") if len(flows) > 1 else ""
    run_note = ""
    if c.run:
        run_note = (f'<p class="runnow">{mark("waiting" if c.waits else "running", "Waits for you" if c.waits else "Running")} '
                    f'{e(c.run.flow_name)} is at <strong>{e(c.run.step)}</strong>. '
                    + (link("/inbox", "Answer it in the inbox") if c.waits else link(
                        run_url(project_id, c.run.flow, c.run.run), "Follow the run")) + "</p>")
    head = (f'<p class="where">On the board: <strong>{e(where)}</strong></p>{run_note}'
            f'{actions(start, others, *quiet)}')
    main = f'<h3>What it asks</h3>{text_html(t.body)}<h3>Fields</h3>{facts(rows)}'
    side = ((f"<h3>Links</h3>{facts(links)}" if links else "") + f"<h3>Runs</h3>{runs}"
            + mechanics([("Key", f"<code>{e(t.key)}</code>"), ("Board column", f"<code>{e(c.column)}</code>"),
                         *([("Moved from", f"<code>{e(t.marker)}</code>")] if t.marker else []),
                         ("Read", e(b.feed.read_at if b.feed else "never"))]))
    body = head + (f'<div class="drawer-body-grid"><div>{main}</div><div>{side}</div></div>' if expanded
                   else main + side)
    kicker = (f'{e(key_text(t.key))} · {mark(key, word)}'
              + (f' · {link(t.url, "Open in the tracker", external=True)}' if t.url else ""))
    width = "Narrow" if expanded else "Expand"
    return (f'<aside class="drawer is-open{" wide" if expanded else ""}" id="task" aria-label="{e(t.title)}">'
            f'<a class="scrim" href="{e(close)}" tabindex="-1" aria-hidden="true"></a>'
            f'<div class="drawer-panel panel" role="dialog" aria-labelledby="task-title">'
            f'<header class="drawer-head"><span class="kicker">{kicker}</span>'
            f'<span class="drawer-tools"><a class="widen" href="{e(widen)}" aria-label="{width} the details">'
            f'{"⇥" if expanded else "⇤"}<span class="sr"> {width}</span></a>'
            f'<a class="close" href="{e(close)}" aria-label="Close" data-close>×</a></span>'
            f'<h2 id="task-title">{e(t.title)}</h2></header>{body}</div></aside>')


def done_notice(args: Mapping[str, str], project_id: str) -> str:
    if args.get("done") == "task-act":
        flow, what = args.get("flow_name", ""), args.get("what", "")
        return notice("running", "Started", f"{what}: {flow} runs now. The board shows it as it moves.")
    if args.get("done") == "task-sync":
        return notice("running", "Reading", "the tracker is being read now; reload in a moment.")
    if args.get("done") == "tasks-settings":
        return notice("active", "PR opened", "the settings change once it merges: " + args.get("pr", ""))
    return ""


def backlog_page(settings: EngineSettings, view: BoardView, project_id: str, args: Mapping[str, str], form: str) -> str:
    b = view.board
    can_create = "create" in view.can
    new = f'<a class="button" href="{e(new_url(project_id))}">+ New task</a>' if can_create else ""
    head = (f'<div class="bhead">{views_html(b, project_id)}<div class="btools">{new}</div></div>'
            f'{freshness(b, project_id, form, view)}{filters_html(b, project_id)}')
    problems = "".join(f'<p class="alert">{mark("failed", "Can’t read")} {e(p)}</p>' for p in b.problems)
    body = {"board": lambda: board_html(view, b, project_id), "list": lambda: list_html(view, b, project_id),
            "plan": lambda: plan_html(b, project_id)}[b.filters.view]()
    drawer = ""
    if key := args.get("task", ""):
        card = b.card(key)
        if card is None:  # outside the filters: find it on the whole board
            wide = factory_board.Filters(days=3650, lanes=b.filters.lanes)
            from engine import backlog as backlog_ops
            whole = backlog_ops.board(settings, project_id, wide).board
            card = whole.card(key)
        if card is not None:
            drawer = drawer_html(view, b, card, project_id, args.get("expand") == "1", form)
    crumbs = (f'<p class="crumbs">{link("/projects", "Projects")} › {e(project_label(project_id))}</p>')
    return layout(f"{project_label(project_id)} backlog", "/backlog", settings, None,
                  done_notice(args, project_id) + finding(b, project_id) + problems + head
                  + f'<div class="bview view-{e(b.filters.view)}">{body}</div>' + drawer, crumbs)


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
        return (f'<article class="pcard bare"><h2>{e(name)}</h2><p class="pline pclamp">{said}</p>'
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
    crumbs = f'<p class="crumbs">{link("/backlog", "Backlog")} › {e(name)}</p>'
    body = lede(f"{e(name)} keeps no tasks in a tracker yet, so it has no backlog to show.") + empty(
        "Its Tasks settings choose a tracker; the choice opens as a PR.", link(settings_url(project_id),
                                                                               "Open its Tasks settings"))
    return layout(f"{name} backlog", "/backlog", settings, None, body, crumbs)


# ---- actions: the confirm page and the new task form -----------------------------------------------------------

def input_html(i: Any, value: str) -> str:
    req = " required" if i.required else ""
    label = f'<label for="in-{e(i.name)}">{e(i.label)}{"" if i.required else " <span class=note>(optional)</span>"}</label>'
    help_ = f'<span class="help">{e(i.help)}</span>' if i.help else ""
    if i.type == "choice":
        opts = '<option value="">—</option>' + "".join(
            f'<option value="{e(v)}"{" selected" if v == value else ""}>{e(t)}</option>' for v, t in i.options)
        field = f'<select id="in-{e(i.name)}" name="in.{e(i.name)}"{req}>{opts}</select>'
    elif i.type == "long":
        field = f'<textarea id="in-{e(i.name)}" name="in.{e(i.name)}" rows="6"{req}>{e(value)}</textarea>'
    else:
        field = f'<input type="text" id="in-{e(i.name)}" name="in.{e(i.name)}" value="{e(value)}"{req}>'
    return f'<div class="setting{" wide" if i.type != "choice" else ""}">{label}{field}{help_}</div>'


def plan_words(p: Plan) -> str:
    steps = " → ".join(e(s) for s in p.steps)
    who = (f"<strong>{e(p.flow_name)}</strong>, the factory&rsquo;s default" if p.flow_factory
           else f"<strong>{e(p.flow_name)}</strong>" + (f", {e(p.flow_department)}&rsquo;s flow" if p.flow_department else ""))
    how = "It starts at once (no step needs the code) and spends nothing." if p.light and not p.spends else (
        "It runs in a fresh worktree" + (" and its agents spend money." if p.spends else "."))
    return (f"<p>{e(p.does[:1].upper() + p.does[1:])}. It runs {who}: {steps}. {how}</p>"
            + f'<p class="note">{link(flow_url(p.project, p.flow), "See the flow")} · its stages are the board&rsquo;s '
              "columns while it runs.</p>")


def confirm_act(settings: EngineSettings, p: Plan, form: str, back: str) -> str:
    """What the action would run, with its inputs to fill, then the button; or why it can't run."""
    target = f"{key_text(p.task.key)} {p.task.title}" if p.task else project_label(p.project)
    title = f"{p.action_name}: {target}?"
    lead = plan_words(p)
    if p.refused:
        return layout(title, "/backlog", settings, None,
                      f'<section class="card confirm">{lead}<p class="alert">{mark("failed", "Can’t run")} '
                      f'{e(p.refused)}</p>{actions(link(back, "Back"))}</section>')
    fields = {"project": p.project, "act": p.action, **({"task": p.task.key} if p.task else {}), "flow": p.flow,
              "back": back, "form": form, "confirmed": "yes"}
    inputs = "".join(input_html(i, p.given.get(i.name, i.value if p.action != "task.update" else "")) for i in p.inputs)
    label = p.action_name + (f" · {p.flow_name}" if p.action == "task.start" else "")
    go = (f'<form method="post" action="/act/task-act" class="act-form">{hidden(fields)}'
          + (f'<div class="settings act-inputs">{inputs}</div>' if inputs else "")
          + f'<div class="actions"><button type="submit" data-busy="Starting…">{e(label)}</button>'
            f'{link(back, "Cancel")}</div></form>')
    return layout(title, "/backlog", settings, None, f'<section class="card confirm">{lead}{go}</section>')


def new_task_page(settings: EngineSettings, p: Plan, form: str) -> str:
    """A new task: the catalog action's inputs as a form (whatever the catalog asks for), then its confirm page."""
    inputs = "".join(input_html(i, p.given.get(i.name, "")) for i in p.inputs)
    back = backlog_url(p.project)
    body = (lede(f"A new task in {e(project_label(p.project))}&rsquo;s tracker, made by the flow its department binds "
                 f"to <code>task.create</code> (now <strong>{e(p.flow_name)}</strong>).")
            + f'<form method="get" action="/confirm" class="settings new-task">'
              f'{hidden({"action": "task-act", "project": p.project, "act": "task.create"})}{inputs}'
              f'<div class="setting wide submit"><button type="submit">Review and create</button>{link(back, "Cancel")}'
              f'</div></form>')
    crumbs = (f'<p class="crumbs">{link("/projects", "Projects")} › {link(back, project_label(p.project) + " backlog")}'
              "</p>")
    return layout("New task", "/backlog", settings, None, body, crumbs)


# ---- the Tasks settings page -----------------------------------------------------------------------------------

def settings_page(settings: EngineSettings, v: SettingsView, view: BoardView | None, form: str,
                  args: Mapping[str, str]) -> str:
    ts = v.settings
    kind = args.get("kind", "") if args.get("kind", "") in v.kinds_known else ts.tracker_kind if ts else "github"
    feed = v.feed
    if ts is None:
        finding_text = (f"{e(project_label(v.project))} keeps no tasks in a tracker yet. Choose one below: the change "
                        f"opens a PR that adds <code>{e(v.path)}</code>.")
    else:
        read = f"read {e(feed.read_at[:16].replace('T', ' '))} UTC" if feed and feed.read_at else "not read yet"
        finding_text = (f"Tasks live in <strong>{e(v.where)}</strong>, {read}; the feed reads what changed every "
                        f"{e(v.pull_seconds)} s and everything every {e(round(v.reconcile_seconds / 60))} min.")
    adapters = [(k, tasks_port.describe(k)) for k in v.kinds_known]
    chosen = dict(adapters).get(kind) or tasks_port.describe("github")
    tracker_opts = "".join(f'<option value="{e(k)}"{" selected" if k == kind else ""}>{e(a.name)}</option>'
                           for k, a in adapters)
    same = ts is not None and ts.tracker_kind == kind
    now = dict(ts.tracker) if same and ts else {}
    mapping = {**chosen.map, **(dict(ts.map) if same and ts else {})}
    reload = e(settings_url(v.project))
    rows = [f'<div class="setting"><label for="s-kind">Source</label><select id="s-kind" name="tracker_kind" '
            f'data-reload="{reload}">{tracker_opts}</select><span class="help">the tracker adapter; changing it '
            "reads every task anew</span></div>"]
    rows += [f'<div class="setting"><label for="s-{e(o.key)}">{e(o.label)}</label><input type="text" '
             f'id="s-{e(o.key)}" name="tracker.{e(o.key)}" value="{e(now.get(o.key, ""))}"><span class="help">'
             f'{e(o.help)}</span></div>' for o in chosen.options]
    kept = [k for k, val in now.items() if not isinstance(val, str)]
    if kept:  # lists and tables the form doesn't edit: kept as they are, said so
        rows.append(f'<p class="help setting wide">Kept as in the file: {e(", ".join(f"[tracker] {k}" for k in kept))}.'
                    "</p>")
    rows += [f'<div class="setting"><label for="m-{e(k)}">{e(k.replace("_", " ").capitalize())} lives in</label>'
             f'<input type="text" id="m-{e(k)}" name="map.{e(k)}" value="{e(val)}"></div>' for k, val in mapping.items()]
    if chosen.map_help:
        rows.append(f'<p class="help setting wide">{e(chosen.map_help)}</p>')
    kinds_text = "\n".join(f"{k.id}: {k.department}" + (f": {k.name}" if k.name else "")
                           for k in (ts.kinds if ts else ()))
    order_text = "\n".join(ts.order) if ts else ""
    parked_text = "\n".join(ts.parked) if ts else ""

    def fit(text: str) -> int:  # every line shows, with one to add
        return max(4, text.count("\n") + 2)
    rows += [f'<div class="setting wide"><label for="s-kinds">Kinds of task, each with its department</label>'
             f'<textarea id="s-kinds" name="kinds" rows="{fit(kinds_text)}">{e(kinds_text)}</textarea><span class="help">one per '
             'line, <code>kind: department</code> or <code>kind: department: Name</code>; a kind&rsquo;s department '
             "runs its flows</span></div>",
             f'<div class="setting"><label for="s-order">The plan&rsquo;s buckets, in order</label><textarea '
             f'id="s-order" name="order" rows="{fit(order_text)}">{e(order_text)}</textarea><span class="help">one per line: '
             "milestones, releases</span></div>",
             f'<div class="setting"><label for="s-parked">Parked buckets</label><textarea id="s-parked" '
             f'name="parked" rows="{fit(order_text)}">{e(parked_text)}</textarea><span class="help">one per line: not the plan (an '
             "icebox)</span></div>",
             f'<div class="setting wide"><label for="s-designs">Where a task&rsquo;s design goes</label><input '
             f'type="text" id="s-designs" name="designs" value="{e(ts.designs if ts else "")}"><span class="help">'
             "a repo path with {key} and {slug}</span></div>"]
    source = (f'<form method="get" action="/confirm" class="settings" data-dirty>'
              f'{hidden({"action": "tasks-settings", "project": v.project})}{"".join(rows)}'
              f'<div class="setting wide submit"><button type="submit">Review the change</button>'
              f'<span class="help">opens one PR to <code>{e(v.path)}</code>; it applies once merged</span></div></form>')
    check = (f'<p>{mark("done", "The settings hold")}</p>' if not v.problems else
             "".join(f'<p>{mark("failed", "Problem")} {e(p)}</p>' for p in v.problems))
    feed_rows = [("Mode", "pull every " + e(v.pull_seconds) + " s, read everything every "
                  + e(round(v.reconcile_seconds / 60)) + " min; push: off until the engine has a public address"),
                 ("Last read", _when(feed.read_at) if feed and feed.read_at else "never"),
                 ("Last change seen", _when(feed.changed_at) if feed and feed.changed_at else "—"),
                 ("Last full read", _when(feed.reconciled_at) if feed and feed.reconciled_at else "—")]
    if feed and feed.error:
        feed_rows.append(("Last failure", f'{mark("failed", "Failed")} {e(feed.error)} <span class="note">'
                                          f'{_when(feed.error_at)}</span>'))
    feed_actions = actions(post_form("task-sync", {"project": v.project}, "Read what changed", form, css="secondary",
                                     busy="Reading…"),
                           post_form("task-sync", {"project": v.project, "full": "1"}, "Read everything", form,
                                     css="quiet", busy="Reading…")) if ts and form else ""
    acts = ""
    if view is not None:
        arows = []
        for aid, a in view.actions.items():
            bound = dict(view.bindings.by_action.get(aid, {}))
            per = ", ".join(f"{k}: {link(flow_url(v.project, f), f)}" for k, f in bound.items())
            arows.append([f"<strong>{e(a['name'])}</strong> <code>{e(aid)}</code>", e(a["does"]),
                          link(flow_url(v.project, a["flow"]), a["flow"]), per or '<span class="note">—</span>'])
        acts = part("Actions and their flows", table(
            [Col("Action", phone=False), Col("Does"), Col("Default flow"), Col("Per kind")], arows)
            + '<p class="note">A department binds its own flow per kind in <code>.factory/actions.toml</code>; '
              "a flow that takes tasks shows in every task&rsquo;s Run ▸.</p>")
    body = (done_notice(args, v.project) + lede(finding_text)
            + part("Source", source, info("The tracker is the record of every task: its status, plan, priority and "
                                          "links. The Desk shows a copy the feed keeps current; a change to a task "
                                          "is always a flow run, never an edit here."))
            + part("Check", check)
            + part("Feed", facts(feed_rows) + feed_actions)
            + acts)
    crumbs = (f'<p class="crumbs">{link("/projects", "Projects")} › '
              + (link(backlog_url(v.project), project_label(v.project) + " backlog") if ts else e(project_label(v.project)))
              + "</p>")
    return layout(f"{project_label(v.project)} · Tasks settings", "/backlog", settings, None, body, crumbs)


def confirm_settings(settings: EngineSettings, project_id: str, before: str, after: str, fields: dict[str, str],
                     form: str) -> str:
    if before == after:
        return layout("Nothing to change", "", settings, None,
                      f'<section class="card confirm"><p>The form matches the project&rsquo;s settings.</p>'
                      f'{actions(link(settings_url(project_id), "Back"))}</section>')
    body = ("<p>Open one PR that changes the project&rsquo;s task settings to this; they apply once it merges.</p>"
            + (details("Now", f'<pre class="text small">{e(before)}</pre>') if before else "")
            + f'<h3>After</h3><pre class="text small">{e(after)}</pre>')
    return confirm_page(settings, f"Change {project_label(project_id)}'s task settings?", body, "tasks-settings",
                        {"project": project_id, **fields}, "Open the PR", form, settings_url(project_id))


# ---- the board's own styles and script (served after the desk's: pages.STYLE, pages.SCRIPT) --------------------
# Tokens only (sfactory/ui/tokens.py); a state's tone only adds to its mark's shape and word. The column count is a
# class, not an inline style (the desk's CSP allows none).

MAX_COLUMNS = 24
STYLE = """
body:has(.bview) .wrap{max-width:min(1760px,calc(100vw - 48px))}
body:has(.pgrid) .wrap{max-width:min(1440px,calc(100vw - 48px))}
.pgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,300px),1fr));gap:12px;margin-top:8px;
align-items:start}
.pcard{display:grid;gap:8px;background:var(--bg);border:1px solid var(--border);border-radius:var(--radius);padding:12px 14px;
box-shadow:0 1px 2px var(--shadow)}
.pcard:hover{border-color:var(--ink)}
.pcard.waits{border-left:3px solid var(--warn)}
.pcard h2{margin:0;font-family:var(--serif);font-size:var(--size-finding);font-weight:600;line-height:1.25;overflow-wrap:anywhere}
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
.pnum{font-family:var(--serif);font-size:var(--size-finding);line-height:1.2;font-variant-numeric:tabular-nums}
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
.bsource form.act{display:inline}
.bsource button.quiet{min-height:30px;font-size:var(--size-note)}
form.bfilters{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:0 0 8px}
form.bfilters select,form.bfilters input[type=search]{font:inherit;font-size:var(--size-note);color:var(--fg);background:var(--bg);
border:1px solid var(--border);border-radius:var(--radius);min-height:34px;padding:0 8px;max-width:220px}
form.bfilters input[type=search]{min-width:200px;padding:0 10px}
form.bfilters select:focus-visible,form.bfilters input:focus-visible{outline:2px solid var(--ink);outline-offset:1px}
label.fchk{display:inline-flex;align-items:center;gap:5px;font-size:var(--size-note);color:var(--fg);min-height:34px;
padding:0 10px;border:1px solid var(--border);border-radius:var(--radius);cursor:pointer}
label.fchk:has(input:checked){border-color:var(--ink);color:var(--ink);font-weight:600}
form.bfilters button{min-height:34px;padding:0 14px;font-size:var(--size-note)}
.js form.bfilters [data-apply]{display:none}
ul.fchips{list-style:none;padding:0;margin:0 0 12px;display:flex;flex-wrap:wrap;gap:6px}
ul.fchips a{display:inline-flex;gap:6px;align-items:center;font-size:var(--size-label);color:var(--ink);text-decoration:none;
border:1px solid var(--ink);border-radius:999px;padding:3px 10px}
ul.fchips a:hover{background:var(--track)}
ul.fchips a.clear{border-color:var(--border);color:var(--muted)}
.kanban{--colw:236px;overflow:auto;max-height:calc(100vh - 150px);border:1px solid var(--border);border-radius:var(--radius);
background:var(--card);margin:0 0 8px;overscroll-behavior:contain}
.kanban:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
.colheads,.lane-cols{display:grid;gap:0;min-width:min-content}
.colheads{position:sticky;top:0;z-index:3;background:var(--card);border-bottom:1px solid var(--border)}
.colhead{display:grid;grid-template-columns:1fr auto;align-items:end;gap:0 8px;padding:8px 12px 8px;
border-right:1px solid var(--border);border-top:3px solid transparent}
.colhead.inflow{border-top-color:var(--ink)}
.colhead:last-child,.col:last-child{border-right:0}
.colhead .cgroup{grid-column:1/3;font-size:var(--size-label);font-weight:600;color:var(--ink);text-transform:uppercase;
letter-spacing:.05em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-height:14px}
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
.lname{font-family:var(--serif);font-size:var(--size-body);font-weight:600}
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
.prio{font-size:var(--size-label);font-weight:600;border:1px solid var(--border);border-radius:var(--radius-s);padding:0 5px;color:var(--muted)}
.prio-p0{border-color:var(--fg);color:var(--bg);background:var(--fg)}
.prio-p1{border-color:var(--fg);color:var(--fg)}
.tmeta{font-size:var(--size-label);color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
ul.tmarks{list-style:none;margin:0;padding:0;display:grid;gap:2px;font-size:var(--size-label)}
ul.tmarks .mark svg{width:14px;height:14px}
.pr{font-size:var(--size-label);border:1px solid var(--ink);color:var(--ink);border-radius:var(--radius-s);padding:0 5px}
details.runmenu{position:relative;z-index:1;justify-self:start}
details.runmenu>summary{list-style:none;cursor:pointer;font-size:var(--size-label);font-weight:600;color:var(--ink);
min-height:24px;display:inline-flex;align-items:center;padding:0 6px;margin-left:-6px;border-radius:var(--radius-s)}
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
.view-plan{max-width:1100px}
.drawer.is-open{visibility:visible;pointer-events:auto}
.drawer.is-open .scrim{opacity:1}
.drawer.is-open .drawer-panel{transform:none}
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
.body-text code{font-family:var(--mono);font-size:var(--size-note);background:var(--track);padding:0 3px;border-radius:var(--radius-s)}
.act-inputs{margin:14px 0 4px}
form.new-task{margin-top:10px}
@media (max-width:700px){
.kanban{--colw:78vw;max-height:none;scroll-snap-type:x mandatory}
.col,.colhead{scroll-snap-align:start}
.btools{margin-left:0}
form.bfilters input[type=search]{min-width:0;flex:1 1 100%;max-width:none}
}
@media (prefers-reduced-motion:reduce){.col,details.lane>summary::before{transition:none}}
""" + "".join(f".cols-{n}{{grid-template-columns:repeat({n},minmax(var(--colw),1fr))}}" for n in range(1, MAX_COLUMNS + 1))

SCRIPT = r"""(() => {
document.documentElement.classList.add("js");
// filters apply as they change; `/` searches; b, l, p switch the view; Esc closes a task's details
document.querySelectorAll("form[data-autosubmit]").forEach((f) => {
  f.addEventListener("change", (ev) => { if (ev.target.type !== "search") f.requestSubmit(); });
});
document.addEventListener("keydown", (ev) => {
  const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName || "");
  if (ev.key === "Escape") {
    const close = document.querySelector(".drawer.is-open [data-close]");
    if (close) { ev.preventDefault(); location.href = close.href; }
    return;
  }
  if (typing || ev.metaKey || ev.ctrlKey || ev.altKey) return;
  if (ev.key === "/") {
    const s = document.querySelector("[data-search-key]");
    if (s) { ev.preventDefault(); s.focus(); s.select(); }
    return;
  }
  const view = document.querySelector(`nav.views a[data-key="${ev.key}"]`);
  if (view) { ev.preventDefault(); location.href = view.href; }
});
document.querySelector(".drawer.is-open [data-close]")?.focus({preventScroll: true});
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
document.querySelectorAll("select[data-reload]").forEach((sel) => {
  sel.addEventListener("change", () => {
    const url = new URL(sel.dataset.reload, location.href);
    url.searchParams.set("kind", sel.value);
    location.href = url;
  });
});
// one run menu open at a time; a click elsewhere closes it
document.addEventListener("click", (ev) => {
  document.querySelectorAll("details.runmenu[open]").forEach((d) => { if (!d.contains(ev.target)) d.open = false; });
});
// drag a card to its flow's first stage to start it, or to Dropped to drop it: either opens the action's confirm
// page (nothing changes from a drop alone); only a run moves a card between stages
let dragged = null;
const cards = document.querySelectorAll(".tcard[draggable=true]");
if (cards.length) document.querySelector("[data-drag-note]")?.removeAttribute("hidden");
const target = (col) => {
  if (!dragged || !col) return "";
  if (col.dataset.accept === "start" && dragged.dataset.start && col.dataset.col.startsWith("flow:")) return dragged.dataset.start;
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
})();
"""
