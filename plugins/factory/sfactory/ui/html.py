"""The factory's page parts (its design system's components): what every page is built from, so every page reads the
same way and follows the data-presentation rules by construction (plugins/factory/skills/data-presentation).

A page is three layers, in this order:

1. **The finding** (`lede`): one sentence that says what the reader can decide, in their words.
2. **The meaning**: what happened and whether it is normal: `strip` (headline figures), `table` (rows to compare,
   numbers right-aligned, each row stacking into labelled lines on a phone), `facts` (a few named values), each figure
   with what it is compared to (sfactory/ui/fmt.py `against`, `share`).
3. **The mechanics** (`details`): IDs, hosts, paths, attempts, runners: folded away, one click to open.

`section` groups by space and a hairline, never a box. `actions` takes one primary action; the rest are quiet. No
colour, size or font is written here or in a page: they are the tokens (sfactory/ui/tokens.py), through `CSS`.

Pure functions returning HTML strings; every value that isn't the page's own goes through `e`.
"""

from __future__ import annotations

import html as _html
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Generic, TypeVar
from urllib.parse import parse_qsl, urlencode

from .. import display, status
from . import flowgraph, fmt, listview, tokens

T = TypeVar("T")


def e(value: object) -> str:
    """Escape for HTML text and quoted attributes."""
    return _html.escape(str(value), quote=True)


def clamp(text: str) -> str:
    """Words that may run long, whole: the screen clamps them to a couple of lines, and a hover (its title) or a tap
    (it takes focus) shows all of it. Never cut at a count of characters."""
    return f'<span class="clamp" title="{e(text)}" tabindex="0">{e(text)}</span>'


def mark(key: str, word: str | None = None) -> str:
    """A state as its icon and word (sfactory/status.py owns the shapes)."""
    return str(status.mark(key, word))


def pill(key: str, word: str | None = None) -> str:
    """A state as a round pill: its shape and word on its tone's fill."""
    return str(status.mark(key, word, "pill"))


def lede(sentence: str) -> str:
    """The finding: what the page shows, first. `sentence` is HTML (escape what goes in it); a block,
    so an explanation folded beside it (a disclosure) stays on its line."""
    return f'<div class="lede">{sentence}</div>'


def strip(items: Iterable[tuple[str, str, str] | tuple[str, str, str, str]]) -> str:
    """Headline figures in one strip, label above, then the figure, a short note under (never a card each). An
    item's fourth part, when given, is where its label leads: the page that owns the figure."""
    cells = []
    for label, figure, note, *where in items:
        head = f'<a href="{e(where[0])}">{e(label)}</a>' if where and where[0] else e(label)
        cells.append(f'<div class="stat"><div class="label">{head}</div><div class="value">{figure}</div>'
                     f'<div class="note">{note}</div></div>')
    return f'<div class="stats">{"".join(cells)}</div>'


def tile(title: str, href: str, body: str, fact: str = "", cls: str = "") -> str:
    """A window onto one part of the system: its title opens the page that owns the detail, its key fact, then a
    few lines (HTML). Windows sit in `tiles`, separated by hairlines, never boxed."""
    head = f'<a href="{e(href)}">{e(title)} <span aria-hidden="true">›</span></a>' if href else e(title)
    key = f'<div class="fact">{fact}</div>' if fact else ""
    return f'<div class="tile{" " + e(cls) if cls else ""}"><h2>{head}</h2>{key}{body}</div>'


def tiles(*windows: str, two: bool = False) -> str:
    """Windows side by side on a desk, one under another on a phone, in the order given. `two`: two across on a desk
    (small multiples a reader compares, each wide enough for its chart)."""
    return f'<div class="tiles{" two" if two else ""}">{"".join(w for w in windows if w)}</div>'


def planned(title: str, fills: str, owner_html: str) -> str:
    """A window for what is not built yet: says so in a word and a shape, what will fill it and the backlog item that
    owns it (HTML). Never a figure: a placeholder that showed one would read as real."""
    return tile(title, "", f'<p class="note">{e(fills)}</p><p class="note">Owner: {owner_html}</p>',
                fact=mark("planned"), cls="planned")


def bars(values: Sequence[float], label: str, last: str = "", hollow: Sequence[float] = (), wide: bool = False,
         now: bool = True, dashed: Sequence[float] = ()) -> str:
    """A small run of bars on one scale, oldest first, the last one in the heaviest ink (today, the newest; `now`
    False: none is, and every solid bar takes the ink): a figure's recent history beside it. `hollow`, when given, is a second part of each bar drawn
    outlined on top of the solid one (didn't finish on top of finished; the wait for a runner on top of the run): the
    two read apart by shape, never by colour; `dashed`, a third part outlined in dashes on top of both (runs that
    didn't start). `label` says what they are to a screen reader; `last` labels the chart directly (today's value,
    the peak) under it (`legend` says what solid, hollow and dashed are). `wide`: the bars fill their window (a trend), else they sit beside a
    figure."""
    if not values:
        return ""
    def at(part: Sequence[float], i: int) -> float:
        return part[i] if i < len(part) else 0.0

    tops = [v + at(hollow, i) + at(dashed, i) for i, v in enumerate(values)]
    top = max(tops) or 1.0
    w, h = (300, 64) if wide else (140, 28)
    gap = 2
    bar = (w - gap * (len(values) - 1)) / len(values)

    def height(v: float) -> float:
        return max(v / top * h, 1 if v else 0)

    rects = []
    for i, v in enumerate(values):
        x, solid = i * (bar + gap), height(v)
        cls = ' class="now"' if now and i == len(values) - 1 else ""
        rects.append(f'<rect x="{x:.1f}" y="{h - solid:.1f}" width="{bar:.1f}" height="{solid:.1f}"{cls}/>')
        y = h - solid
        for cls_, part in (("hollow", hollow), ("dashed", dashed)):
            if extra := at(part, i):
                out = max(extra / top * h, 2)
                y -= out
                rects.append(f'<rect class="{cls_}" x="{x + .5:.1f}" y="{y + .5:.1f}" width="{bar - 1:.1f}" '
                             f'height="{out - 1:.1f}"/>')
    kind = ("bars" + (" wide" if wide else "") + ("" if now else " ink"))
    return (f'<svg class="{kind}" viewBox="0 0 {w} {h}" preserveAspectRatio="none" role="img" '
            f'aria-label="{e(label)}">{"".join(rects)}</svg>' + (f'<span class="note">{e(last)}</span>' if last else ""))


def legend(*parts: tuple[str, str]) -> str:
    """What a chart's shapes mean, in words beside each shape: ("solid", "finished"), ("hollow", "didn't finish")."""
    keys = "".join(f'<span class="key"><span class="swatch {e(k)}" aria-hidden="true"></span>{e(w)}</span>'
                   for k, w in parts)
    return f'<span class="legend note">{keys}</span>'


def shares(rows: Sequence[tuple[str, float, str]], label: str) -> str:
    """Parts of a whole as a sorted bar each (never a pie): (name HTML, value, note HTML), largest first, each bar's
    length its share of the largest, its note saying the share in words."""
    if not rows:
        return ""
    top = max(v for _, v, _ in rows) or 1.0
    items = "".join(f'<li><span class="share-name">{name}</span><svg class="share" viewBox="0 0 100 8" '
                    f'preserveAspectRatio="none" aria-hidden="true"><rect width="{max(v / top * 100, 1 if v else 0):.1f}" '
                    f'height="8"/></svg><span class="note">{note}</span></li>'
                    for name, v, note in sorted(rows, key=lambda r: -r[1]))
    return f'<ul class="shares" aria-label="{e(label)}">{items}</ul>'


def goal(title: str, words: str, baseline: str, now: str, target: str, fraction: float | None) -> str:
    """A figure a task sets out to move: its title (HTML), where it stands in words, and baseline, now and target as
    figures, with one bar of how far it has gone. The words say it; the bar only shows it (no colour pair)."""
    pct = 0.0 if fraction is None else max(0.0, min(fraction, 1.0)) * 100
    bar = (f'<svg class="goal-bar" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">'
           f'<rect class="track" width="100" height="8"/><rect width="{pct:.1f}" height="8"/></svg>')
    return (f'<div class="goal"><p class="goal-title">{title}</p><p class="goal-words">{e(words)}</p>{bar}'
            f'{facts([("Baseline", e(baseline)), ("Now", e(now)), ("Target", e(target))], grid=True)}</div>')


_HEADING = re.compile(r"#{1,6}\s+(.*)")
_ITEM = re.compile(r"\s*(?:[-*+]|(\d+)[.)])\s+(.*)")


def _inline(text: str) -> str:
    """Bold and code in an already escaped line; nothing that links or loads."""
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", e(text))
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)


def prose(text: str) -> str:
    """An agent's Markdown as readable text: headings, paragraphs, lists, bold, code and fenced blocks. Everything is
    escaped first and no link, image or tag of the writer's ever reaches the page."""
    out: list[str] = []
    para: list[str] = []
    items: list[str] = []
    fence: list[str] | None = None
    ordered = False

    rows: list[list[str]] = []

    def flush() -> None:
        if rows:
            head, *rest = rows
            out.append(table([Col(c) for c in head], [[_inline(c) for c in r] for r in rest]))
            rows.clear()
        if para:
            out.append(f"<p>{_inline(' '.join(para))}</p>")
            para.clear()
        if items:
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{_inline(i)}</li>" for i in items) + f"</{tag}>")
            items.clear()

    for line in text.strip().splitlines():
        if fence is not None:
            if line.lstrip().startswith("```"):
                out.append(f'<pre class="code">{e(chr(10).join(fence))}</pre>')
                fence = None
            else:
                fence.append(line)
        elif line.lstrip().startswith("```"):
            flush()
            fence = []
        elif not line.strip():
            flush()
        elif line.strip().startswith("|") and line.strip().endswith("|"):
            if not rows:
                flush()
            cells = [c.strip() for c in line.strip()[1:-1].split("|")]
            if not all(re.fullmatch(r":?-+:?", c) for c in cells):  # the rule under the head
                rows.append(cells)
        elif found := _HEADING.match(line):
            flush()
            out.append(f"<h4>{_inline(found[1])}</h4>")
        elif found := _ITEM.match(line):
            if para or (items and ordered != bool(found[1])):
                flush()
            ordered = bool(found[1])
            items.append(found[2])
        elif items and line.startswith(" "):
            items[-1] += " " + line.strip()
        else:
            if items or rows:
                flush()
            para.append(line.strip())
    flush()
    if fence is not None:
        out.append(f'<pre class="code">{e(chr(10).join(fence))}</pre>')
    return f'<div class="prose">{"".join(out)}</div>' if out else ""


def panel(anchor_id: str, kicker: str, title: str, body: str, close: str = "#", opened: bool = False,
          tools: str = "", cls: str = "") -> str:
    """One item's details, slid in from the right over its list (which stays in view on a desk; full width on a
    phone). Its address opens it again: `#anchor_id` (CSS :target), or a query the server reads (`opened`). `close`
    is where ×, the backdrop and Esc lead; `tools` are a head's own controls in place of × (they keep `data-close`);
    `kicker` and `body` are HTML."""
    css = "drawer" + (" is-open" if opened else "") + (f" {cls}" if cls else "")
    shut = tools or f'<a class="close" href="{e(close)}" aria-label="Close" data-close>×</a>'
    return (f'<aside class="{css}" id="{e(anchor_id)}" aria-label="{e(title)}"><a class="scrim" href="{e(close)}" '
            f'tabindex="-1" aria-hidden="true"></a><div class="drawer-panel panel" role="dialog" '
            f'aria-labelledby="{e(anchor_id)}-title"><header class="drawer-head"><span class="kicker">{kicker}</span>'
            f'{shut}<h2 id="{e(anchor_id)}-title">{e(title)}</h2></header>{body}</div></aside>')


@dataclass(frozen=True)
class QueueRow:
    """One thing that waits: what it is, how long, the one sentence that says what is asked, and where it is from."""

    title: str
    href: str
    age: str = ""
    lead: str = ""
    meta: Sequence[str] = ()
    current: bool = False
    actions: str = ""  # its quick answers (HTML: quiet forms, `reveal` for one that needs a second step)


def queue(rows: Sequence[QueueRow], search: str = "", search_from: int = 8) -> str:
    """Things that wait, two tight lines each, so dozens are scanned at a glance: the text opens the row's panel, its
    quick actions sit beside it. A long queue gets a box to search it (`search` names it)."""
    if not rows:
        return ""
    items = ""
    for r in rows:
        here = ' aria-current="true"' if r.current else ""
        under = " · ".join(e(m) for m in [*r.meta, r.age] if m)
        items += (f'<li{here}><a class="queue-row" href="{e(r.href)}"><span class="q-title">{e(r.title)}</span>'
                  f'<span class="q-lead" title="{e(r.lead)}">{e(r.lead)}</span><span class="q-meta">{under}</span></a>'
                  + (f'<div class="q-acts">{r.actions}</div>' if r.actions else "") + "</li>")
    box = (f'<input type="search" class="filter" data-filter=".queue li" placeholder="{e(search)}" '
           f'aria-label="{e(search)}" hidden>' if search and len(rows) >= search_from else "")
    return f'{box}<ul class="queue">{items}</ul>'


def pager(before: str, after: str, at: int, total: int) -> str:
    """Previous and next through a queue from inside a panel ("" where there is none), and where this one stands."""
    left = f'<a rel="prev" href="{e(before)}">‹ Previous</a>' if before else "<span></span>"
    right = f'<a rel="next" href="{e(after)}">Next ›</a>' if after else "<span></span>"
    return f'<nav class="move">{left}<span class="note">{at} of {total}</span>{right}</nav>'


@dataclass(frozen=True)
class Option:
    """One way a decision can go: what it is, what happens then, whether it can be taken back."""

    label: str
    effect: str = ""
    undo: str = ""
    recommended: bool = False


def options(choices: Sequence[Option]) -> str:
    """The ways a decision can go, the recommended one said in a word and a shape."""
    rows = ""
    for o in choices:
        best = ' <span class="pill">★ Recommended</span>' if o.recommended else ""
        undo = f'<span class="note">Undo: {e(o.undo)}</span>' if o.undo else ""
        rows += f'<li><strong>{e(o.label)}</strong>{best}<span>{e(o.effect)}</span>{undo}</li>'
    return f'<ul class="options">{rows}</ul>' if rows else ""


def reveal(summary: str, body: str) -> str:
    """An action that needs a second step (its words, or a yes): a button that opens its form (HTML), no script."""
    return f'<details class="answer"><summary>{e(summary)}</summary>{body}</details>'


@dataclass(frozen=True)
class Pick:
    """One member of a `picker`'s list: whether it has the thing, how, and what it still needs set."""
    key: str
    label: str
    on: bool = False
    locked: str = ""  # why it can't be ticked or unticked, in words; it keeps its state
    note: str = ""  # HTML, under the label: how it has the thing ("changed here", "schedule paused")
    links: str = ""  # HTML, at the row's end: its own links ("Open steps", "Drop changes…")
    unset: str = ""  # a few words when something must still be set ("Needs setup")
    setup: str = ""  # HTML: the fields of what it needs, under the row while its box is ticked


def picks_unset_word(n: int) -> str:
    return "needs setup" if n == 1 else "need setup"


def picker(title: str, picks: Sequence[Pick], action: str, fields: Mapping[str, str],
           submit: str = "Review changes…", search_from: int = 8) -> str:
    """Giving one thing to some of a list, the one way: every member in one list always in view, ticked when it has
    it, how it has it and what it still needs on its own row, the fields of what it needs under the row while it is
    ticked, and one button to review every change at once (a GET to `action` with `fields`, `pick.<key>`, `was.<key>`
    and the setup fields). `action` "" is the read-only list (no form token): the same rows with no box and no
    fields. No script: a row's fields show while its box is ticked (CSS `:has`)."""
    rows = ""
    for p in picks:
        checked = (" checked" if p.on else "") + (" disabled" if p.locked else "")
        box = (f'<input type="checkbox" name="pick.{e(p.key)}" value="yes"{checked}>' if action
               else f'<span class="pick-has">{"✓" if p.on else "–"}</span>')
        was = f'<input type="hidden" name="was.{e(p.key)}" value="yes">' if action and p.on and not p.locked else ""
        under = " · ".join(part for part in (e(p.locked), p.note) if part)
        small = f'<span class="note">{under}</span>' if under else ""
        state = mark("degraded", p.unset) if p.unset else ""
        side = f'<span class="pick-side">{state}{p.links}</span>' if state or p.links else ""
        setup = f'<div class="pick-setup">{p.setup}</div>' if p.setup and action else ""
        rows += (f'<li><div class="pick-row"><label>{box}<span class="pick-name">{e(p.label)}{small}</span></label>'
                 f'{was}{side}</div>{setup}</li>')
    search = (f'<input type="search" class="filter" data-filter="ul.picks>li" placeholder="Search" '
              f'aria-label="Search {e(title)}" hidden>' if len(picks) >= search_from else "")
    unset = sum(bool(p.unset) for p in picks)
    more = f" · {unset} {picks_unset_word(unset)}" if unset else ""
    count = f'<p class="pick-count">{e(title)}: {sum(p.on for p in picks)} of {len(picks)}{e(more)}</p>'
    if not action:
        return f'<div class="picker">{count}<ul class="picks">{rows}</ul></div>'
    hidden_ = "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in fields.items())
    button = (f'<button type="submit">{e(submit)}</button>' if any(not p.locked or p.setup for p in picks) else "")
    return (f'<form class="picker" method="get" action="{e(action)}">{hidden_}{count}{search}'
            f'<ul class="picks">{rows}</ul>{button}</form>')


@dataclass(frozen=True)
class ProjectLink:
    """One project a flow or step is connected to: its name, the flow's page there, and how it has it, in words."""
    name: str
    href: str
    note: str = ""  # plain text: "changed here"


def projects(links: Sequence[ProjectLink], key: str, what: str, total: int | None = None,
             search_from: int = 8) -> str:
    """The projects a flow or step is connected to, the one way: none said in words; a glance of them (display.glance)
    by name, in the line of text they sit in; more as a count that opens a list which scrolls, with a box to search it from `search_from`.
    `total`: how many projects there are, so the count says "3 of 9" or "All 9". `key` names this one on its page;
    `what` is what they are connected to, said to a screen reader after the count."""
    if not links:
        return '<span class="projects note">No project</span>'

    def one(x: ProjectLink) -> str:
        note = f' <span class="note">({e(x.note)})</span>' if x.note else ""
        return f'<a href="{e(x.href)}">{e(x.name)}</a>{note}'

    if len(links) <= display.glance():
        dot = ' <span aria-hidden="true">·</span> '
        return f'<span class="projects">{dot.join(f"<span>{one(x)}</span>" for x in links)}</span>'
    n = len(links)
    count = (f"All {n} projects" if n == total else f"{n} of {total} projects" if total
             else f"{n} projects")
    noted = sum(bool(x.note) for x in links)
    anchor = "projects-" + re.sub(r"[^A-Za-z0-9_-]", "-", key)
    search = (f'<input type="search" class="filter" data-filter="#{anchor} li" placeholder="Find a project" '
              f'aria-label="Find a project for {e(what)}" hidden>' if n >= search_from else "")
    return (f'<details class="projects"><summary>{count}{f" · {noted} changed" if noted else ""}'
            f'<span class="sr"> for {e(what)}</span></summary>{search}<ul id="{anchor}">'
            + "".join(f"<li>{one(x)}</li>" for x in links) + "</ul></details>")


@dataclass(frozen=True)
class Stage:
    """One stage of a rail (`rail`): its name, the page that owns it, what sits in it now (HTML), a line
    under (HTML), and its flag (a mark: the longest wait, stuck), if any."""

    name: str
    href: str
    figure: str
    note: str = ""
    flag: str = ""


def rail(stages: Sequence[Stage], label: str) -> str:
    """Work moving through stages, left to right on a desk and top to bottom on a phone, each stage's name opening
    the page that owns it: where work waits is seen at a glance. Hairlines between, never boxes."""
    items = "".join(f'<li class="rail-stage{" flagged" if s.flag else ""}"><a class="rail-name" href="{e(s.href)}">'
                    f'{e(s.name)}</a><div class="rail-figure">{s.figure}</div>'
                    + (f'<div class="note">{s.note}</div>' if s.note else "")
                    + (f'<div class="rail-flag">{s.flag}</div>' if s.flag else "") + "</li>" for s in stages)
    return f'<ol class="rail" aria-label="{e(label)}">{items}</ol>'


def split(main: str, side: str) -> str:
    """Two columns on a desk, the main one two thirds wide; the side one stacks under it on a phone."""
    return f'<div class="split"><div class="split-main">{main}</div><div class="split-side">{side}</div></div>'


def card(title: str, body: str, anchor: str = "", info_html: str = "") -> str:
    """The part of a page you act from, boxed so it stands apart from what you read: a page's actions, a confirm
    step. At most one on a page that is read; everything else is grouped by space and hairlines."""
    ident = f' id="{e(anchor)}"' if anchor else ""
    return f'<section class="card"{ident}><h2>{e(title)}{info_html}</h2>{body}</section>'


@dataclass(frozen=True)
class Col:
    label: str
    num: bool = False  # a figure: right-aligned, tabular
    phone: bool = True  # shown in the row's stacked form on a phone (False: the row's title already says it)
    href: str = ""  # the heading links here (the list sorted by this column)
    sort: str = ""  # "ascending" or "descending": the list is sorted by this column (aria-sort, and an arrow)
    hint: str = ""  # the heading's title: what the column is


class Wide(str):
    """A row that spans the table under the row before it (what that row left, its detail): HTML."""


def _head(col: Col) -> str:
    """A column's heading: its label, a link when it sorts the list, and the sort in use said in words and an arrow."""
    word = e(col.label) + (f" {ARROWS[col.sort]}" if col.sort else "")
    sort = f' aria-sort="{e(col.sort)}"' if col.sort else ""
    hint = f' title="{e(col.hint)}"' if col.hint else ""
    return f'<th{" class=num" if col.num else ""}{sort}{hint}>' + (f'<a href="{e(col.href)}">{word}</a>' if col.href
                                                                   else word) + "</th>"


@dataclass(frozen=True)
class Fold:
    """A row of `table` whose detail (HTML) opens on demand. `label` names it to a screen reader;
    `key` is the row's own, when another row may have the same label."""
    cells: Sequence[str]
    detail: str
    label: str
    open: bool = False
    key: str = ""


def table(cols: Sequence[Col], rows: Iterable[Sequence[str] | Wide | Fold], cls: str = "", empty_text: str = "",
          foot: Sequence[str] | None = None) -> str:
    """Rows to compare. Cells are HTML; a `Wide` row spans the table, a `Fold` row opens its detail under it. On a
    phone each row stacks into labelled lines, so the page never scrolls sideways; on a desk a wide table scrolls
    inside its own frame."""

    def cells_of(row: Sequence[str], lead: str = "") -> str:
        out = []
        for i, (col, cell) in enumerate(zip(cols, row)):
            kind = ' class="num"' if col.num else ""
            label = f' data-label="{e(col.label)}"' if col.label and col.phone else ""
            out.append(f"<td{kind}{label}>{lead if not i else ''}{cell}</td>")
        return "".join(out)

    bodies, plain = [], []
    for row in rows:
        if isinstance(row, Wide):
            plain.append(f'<tr class="wide"><td colspan="{len(cols)}">{row}</td></tr>')
        elif isinstance(row, Fold):
            if plain:
                bodies.append(f'<tbody>{"".join(plain)}</tbody>')
                plain = []
            checked = " checked" if row.open else ""
            toggle = (f'<label class="fold-toggle"><input type="checkbox" class="sr"{checked} '
                      f'data-keep="fold:{e(row.key or row.label)}" aria-label="Details of {e(row.label)}"></label>')
            bodies.append(f'<tbody class="fold"><tr>{cells_of(row.cells, toggle)}</tr>'
                          f'<tr class="wide"><td colspan="{len(cols)}">{row.detail}</td></tr></tbody>')
        else:
            plain.append(f"<tr>{cells_of(row)}</tr>")
    if plain:
        bodies.append(f'<tbody>{"".join(plain)}</tbody>')
    if not bodies:
        return empty(empty_text) if empty_text else ""
    head = "".join(_head(c) for c in cols)
    total = ""
    if foot is not None:  # the totals row: figures right-aligned like their columns, stacking the same on a phone
        total = f"<tfoot><tr>{cells_of(foot)}</tr></tfoot>"
    return (f'<div class="scroll"><table class="t{" " + e(cls) if cls else ""}"><thead><tr>{head}</tr></thead>'
            f'{"".join(bodies)}{total}</table></div>')


def facts(rows: Iterable[tuple[str, str]], grid: bool = False) -> str:
    """A few named values (values are HTML). `grid`: side by side, as many across as fit."""
    return (f'<dl class="facts{" grid" if grid else ""}">' + "".join(f"<dt>{e(k)}</dt><dd>{v}</dd>" for k, v in rows)
            + "</dl>")


def section(title: str, body: str, info_html: str = "", anchor: str = "") -> str:
    """A group on the page: its title, then its body; separated by space and a hairline, never a box."""
    ident = f' id="{e(anchor)}"' if anchor else ""
    return f'<section class="part"{ident}><h2>{e(title)}{info_html}</h2>{body}</section>'


def details(summary: str, body: str, fact: str = "", open_: bool = False) -> str:
    """Folded away until asked for: the mechanics of what the page shows. `fact` is its one key fact, shown closed."""
    return (f'<details class="sub"{" open" if open_ else ""}><summary><span class="sub-title">{e(summary)}</span>'
            f'<span class="sub-fact">{fact}</span></summary><div class="sub-body">{body}</div></details>')


def mechanics(rows: Iterable[tuple[str, str]], summary: str = "Technical details", fact: str = "") -> str:
    """The IDs, hosts, paths and attempts behind a page, as facts, folded away."""
    rows = list(rows)
    return details(summary, facts(rows), fact) if rows else ""


def actions(primary: str = "", *rest: str) -> str:
    """One primary action, then the quiet ones (forms or links, HTML)."""
    parts = [p for p in (primary, *rest) if p]
    return f'<div class="actions">{"".join(parts)}</div>' if parts else ""


def empty(text: str, how: str = "") -> str:
    """Nothing here yet, and how to get something (HTML)."""
    return f'<p class="empty">{text}{" " + how if how else ""}</p>'


def reading(value_html: str, age: float | None, error: str = "", stale: bool = False, source: str = "",
            quiet: bool = False) -> str:
    """A live value with how current it is, the one way (engine/readings.py): "read 2 min ago" in the note's ink;
    "! Stale" with the age when its reader says it is too old; "Not current" with the reason when the last try failed
    (the last good value still shown). Never read and failing: the reason alone; never read yet: "Reading…". `quiet`: a value in a table, whose
    section says once when it was read (as_of): only stale or failed values say anything."""
    src = f" from {e(source)}" if source else ""
    if age is None and not error:  # its first read is under way: the page shows it once it is in
        return f'{mark("reading", "Reading…")} <span class="note">the first read{src} is under way</span>'
    if age is None:
        return f'{mark("unknown", "Couldn’t read")} <span class="note">{e(error)}</span>'
    when = fmt.ago(age)
    if quiet and (error or stale):  # in a table: the shape and its word; the section's as_of says why, once
        return f'{value_html} <span class="reading">{mark("unknown", "Not current") if error else mark("degraded", "Stale")}</span>'
    if error:
        return (f'{value_html} <span class="reading">{mark("unknown", "Not current")} '
                f'<span class="note">read {e(when)}{src}; the last try failed: {e(error)}</span></span>')
    if stale:
        return f'{value_html} <span class="reading">{mark("degraded", "Stale")} <span class="note">read {e(when)}{src}</span></span>'
    return value_html if quiet else f'{value_html} <span class="reading note">read {e(when)}{src}</span>'


def as_of(age: float | None, source: str, error: str = "", stale: bool = False) -> str:
    """When a section's live values were read, once, under its heading (the oldest of them): "Read from GitHub 2 min
    ago." A failed or stale read says so in words and a shape."""
    if age is None and not error:
        return f'<p class="as-of">{mark("reading", "Reading…")} <span class="note">from {e(source)}</span></p>'
    if age is None:
        return f'<p class="as-of">{mark("unknown", "Couldn’t read")} <span class="note">{e(source)}: {e(error)}</span></p>'
    when = fmt.ago(age)
    if error:
        return (f'<p class="as-of">{mark("unknown", "Not current")} <span class="note">read from {e(source)} {e(when)}; '
                f'the last try failed: {e(error)}</span></p>')
    if stale:
        return f'<p class="as-of">{mark("degraded", "Stale")} <span class="note">read from {e(source)} {e(when)}</span></p>'
    return f'<p class="as-of note">Read {"from " + e(source) + " " if source else ""}{e(when)}.</p>'


def read_note(what: str, age: float | None, source: str, error: str = "", stale: bool = False) -> str:
    """`as_of` in a few words, for a `summary` line: `what` was read ("Spend over 30 days, read 1 min ago"), its
    source on hover. Anything but current is said in a shape and words too."""
    when = fmt.ago(age)
    if age is None:
        said = mark("unknown", f"{what} could not be read") + f": {e(error)}" if error else \
            mark("reading", f"{what} is being read")
    elif error:
        said = mark("unknown", f"{what} is not current") + f": read {e(when)}; the last try failed: {e(error)}"
    elif stale:
        said = mark("degraded", f"{what} is stale") + f": read {e(when)}"
    else:
        said = f"{e(what)}, read {e(when)}"
    return f'<span class="note read-note"{f" title={chr(34)}From {e(source)}{chr(34)}" if source else ""}>{said}</span>'


def progress(steps: Sequence[tuple[str, str, bool]]) -> str:
    """Anything that runs in steps, the one way (a CI run, a rollout, a flow run): each step by its name with its
    state's shape, `Build ✓ → Replay check ▶ running → Smoke test ◆`. `steps`: (name, status key, is it the gate).
    A step that passed shows its shape; any other says its state in a word too; the gate stands last, its diamond
    after its name so the state's shape stands alone."""
    if not steps:
        return '<span class="note">no steps reported</span>'
    out = []
    for name, key, gate in steps:
        said = name + (" ◆" if gate else "")
        if key not in ("passed", "done"):
            said += f" {status.status(key).word.lower()}"
        out.append(f'<span class="step{" gate" if gate else ""}" data-state="{e(key)}">{mark(key, said)}</span>')
    return '<span class="progress">' + '<span class="arrow" aria-hidden="true">→</span>'.join(out) + "</span>"


def live(region: str, every: float, body: str) -> str:
    """A part of a page kept current while it is open: desk.js reads the page again every `every` seconds (while the
    tab is visible) and puts this region's new HTML in place. Read-only parts only: never a form being filled. View-only
    state (disclosures, folded groups) is kept as the reader left it; ticks and folded rows by their key (`data-keep`)."""
    return f'<div class="live" id="live-{e(region)}" data-live data-every="{int(every)}">{body}</div>'


# ---- a flow drawn ----------------------------------------------------------------------------------------------

NODE_WORDS = {"agent": "Agent", "script": "Script", "human": "You decide", "production": "Touches production",
              "flow": "Runs a flow"}
# the token that tints a kind's box and shape: a new kind takes a row here (and its pair in tokens.COLOURS)
NODE_TINTS = {"agent": "tint-agent", "script": "tint-script", "human": "tint-human", "production": "tint-production",
              "flow": "tint-flow"}
# the key's and the card's small shapes, the same outlines as the flow page's boxes: pill, square, hexagon, octagon,
# two stacked
NODE_SHAPES = {
    "agent": '<rect x="1" y="4" width="14" height="8" rx="4"/>',
    "script": '<rect x="2.5" y="3.5" width="11" height="9"/>',
    "human": '<path d="M4.5 3h7L15 8l-3.5 5h-7L1 8Z"/>',
    "production": '<path d="M5 2h6l3 3v6l-3 3H5l-3-3V5Z"/>',
    "flow": '<path d="M5 2.5h9.5v8"/><rect x="1.5" y="5.5" width="9.5" height="8" rx="2"/>',
}
# how many of a kind, in words (flowline's text): (one, many)
NODE_COUNTS = {"agent": ("agent step", "agent steps"), "script": ("script step", "script steps"),
               "human": ("decision", "decisions"), "production": ("step touching production", "steps touching production"),
               "flow": ("called flow", "called flows")}


def node_shape(kind: str) -> str:
    return (f'<svg class="shape kind-{e(kind)}" viewBox="0 0 16 16" aria-hidden="true">'
            f'{NODE_SHAPES.get(kind, NODE_SHAPES["script"])}</svg>')


def flow_key() -> str:
    """The shapes' key, once per page above the first flowline or flowchart: each shape with its word, so a sighted
    reader decodes a card without a tooltip."""
    items = "".join(f'<li>{node_shape(k)} {e(w)}</li>' for k, w in NODE_WORDS.items())
    return f'<ul class="flow-key" aria-label="Kinds of step">{items}</ul>'


@dataclass(frozen=True)
class NodeFace:
    """What a page says on a step; the shape, the kind's word, the loops back and the connectors are the
    component's. A step's box holds its name and one short line: everything else is in the step's panel."""
    href: str = ""  # "" for a step that opens nothing
    sub: str = ""  # HTML: a few words after the kind (the model)
    notes: Sequence[str] = ()  # HTML: only what changes what a person does now ("change open")
    state: str = ""  # a status key on a run page
    word: str = ""  # the state's word
    open: bool = False  # a call: show its steps (the run page opens a call holding live state)


def flowchart(level: Sequence[flowgraph.Node], face_of: Callable[[flowgraph.Node], NodeFace],
              words: Mapping[str, str], label: str = "Steps",
              stage_of: Callable[[flowgraph.Node], str] | None = None) -> str:
    """A flow drawn left to right from start to done, wrapping onto the next line like text at any width; each stage
    starts a new line under its name, each step a small box whose outline says its kind. The target of a loop back is
    in the visible words ("back to 2"), its name in the tooltip only as extra. A side path (flowgraph's `branch`) hangs
    off the step that routes to it, its steps unnumbered: it is not on the way from start to done."""
    known = flowgraph.numbers(level)

    def exits(node: flowgraph.Node, at: int) -> str:
        """`at`: the number the step's loops are said from (a side step's: the step its path hangs off)."""
        out = ""
        for outcome, target in node.exits:
            said = e(words.get(outcome, outcome))
            if target == "end":
                out += f'<span class="fc-exit">✕ {said}: ends</span>'
            elif node.branch and target == node.branch[0].id:
                path = "".join(f'<li>{step(n, node.number)}</li>' for n in node.branch)
                out += f'<span class="fc-exit">↳ {said}:</span><ol class="fc-side" aria-label="Side path">{path}</ol>'
            elif target in known and known[target][0] <= at:
                out += (f'<span class="fc-exit" title="{e(known[target][1])}">↩ {said}: back to '
                        f'{known[target][0]}</span>')
            elif target in known:
                out += (f'<span class="fc-exit" title="{e(known[target][1])}">↷ {said}: on to '
                        f'{known[target][0]}</span>')
        return out

    def step(node: flowgraph.Node, at: int = 0) -> str:
        face = face_of(node)
        sub = f" · {face.sub}" if face.sub else ""
        number = f'<span class="fc-n">{node.number}</span> ' if node.number else ""
        state = f'<span class="fc-state">{mark(face.state, face.word or None)}</span>' if face.state else ""
        notes = "".join(f'<span class="fc-exit">{n}</span>' for n in face.notes)
        inside = (f'<span class="fc-face"><span class="fc-title">{number}{e(node.title)}</span>'
                  f'<span class="fc-kind">{e(NODE_WORDS.get(node.kind, node.kind))}{sub}</span></span>')
        attrs = f'class="fc-node kind-{e(node.kind)}" data-state="{e(face.state)}"'
        said = f' title="{e(node.title)}"'  # the box's width clamps the name (.fc-title); all of it is here
        box = (f'<a {attrs} href="{e(face.href)}"{said}>{inside}</a>' if face.href
               else f'<div {attrs}{said}>{inside}</div>')
        return box + state + exits(node, at or node.number) + notes

    def item(node: flowgraph.Node) -> str:
        """One place on the line."""
        if node.kind == "parallel":
            branches = "".join(f'<li>{step(n)}</li>' for n in node.inside)
            return f'<li class="fc-step"><ul class="fc-par" aria-label="{e(node.title)}">{branches}</ul></li>'
        if node.kind != "flow":
            return f'<li class="fc-step">{step(node)}</li>'
        count = len(node.inside)
        is_open = " open" if face_of(node).open else ""
        return (f'<li class="fc-step fc-calls">{step(node)}<details class="fc-call"{is_open}>'
                f'<summary>{count} step{"" if count == 1 else "s"}</summary>{row(node.inside, node.title)}</details></li>')

    def head(node: flowgraph.Node) -> str:
        """A stage's name on a line of its own, before its first step: every stage starts a new line, so a line that
        wraps inside a long stage is still under its name. No arrow leads into it."""
        said = (stage_of(node) if stage_of else "") or f'<h3 class="fc-stage">{e(node.title)}</h3>'
        return f'<li class="fc-head">{said}</li>'

    def row(items: Sequence[flowgraph.Node], name: str, ends: bool = False) -> str:
        start = '<li class="fc-end">Start</li>' if ends else ""
        body = ""
        for n, node in enumerate(items):  # Start sits on the first line, after the first stage's name
            lead = start if n == 0 else ""
            body += (head(node) + lead + "".join(item(x) for x in node.inside) if node.kind == "stage"
                     else lead + item(node))
        done = '<li class="fc-end">Done</li>' if ends else ""
        return f'<ol class="fc" aria-label="{e(name)}">{body}{done}</ol>'

    return f'<div class="flowchart">{row(level, label, ends=True)}</div>'


def flowline(kinds: Sequence[str]) -> str:
    """A flow's shape in one line: its steps' shapes joined, with the count of each in words for a reader of text."""
    said = ", ".join(f"{n} {NODE_COUNTS[k][n != 1]}" for k in NODE_COUNTS if (n := list(kinds).count(k)))
    shapes = "".join(f'<span class="fl-node">{node_shape(k)}</span>' for k in kinds)
    return f'<span class="flowline" role="img" aria-label="{e(said or "no steps")}" title="{e(said)}">{shapes}</span>'


@dataclass(frozen=True)
class FlowCard:
    href: str
    title: str
    ident: str
    kinds: Sequence[str]
    lines: Sequence[str]  # HTML: projects, starts, what it calls
    search: Sequence[str] = ()  # words it is found by that it does not show


def flow_cards(cards: Sequence[FlowCard]) -> str:
    items = ""
    for c in cards:
        more = "\n".join(c.search)
        search = f' data-search="{e(more)}"' if more else ""
        items += (f'<li class="flow-card" data-row{search}><span class="flow-card-head"><a class="flow-card-title" '
                  f'href="{e(c.href)}">{e(c.title)}</a> <span class="note">{e(c.ident)} <span data-why></span></span>'
                  f"</span>{flowline(c.kinds)}" + "".join(f'<div class="flow-card-line">{line}</div>'
                                                         for line in c.lines) + "</li>")
    return f'<ul class="flow-cards">{items}</ul>'


JS = r"""// panels and queues (sfactory/ui/html.py): every page works without this; it adds keys, focus and search.
// Esc closes the open panel; j and k move through a queue, or through the panel's Previous and Next.
document.addEventListener("keydown", (ev) => {
  const menu = ev.key === "Escape" && document.querySelector("details.menu[open]");
  if (menu) { ev.preventDefault(); menu.open = false; menu.querySelector("summary").focus(); return; }
  const panel = document.querySelector(".drawer.is-open") ||
    (location.hash.length > 1 && document.querySelector(location.hash + ".drawer"));
  if (ev.key === "Escape") {
    if (!panel) return;
    ev.preventDefault();
    const id = panel.id;
    panel.querySelector("[data-close]")?.click();
    document.querySelector(`a[href="#${id}"]`)?.focus();
    return;
  }
  if (ev.metaKey || ev.ctrlKey || ev.altKey || (ev.key !== "j" && ev.key !== "k")) return;
  if (ev.target instanceof Element && ev.target.closest("input, textarea, select")) return;
  const down = ev.key === "j";
  if (panel) { panel.querySelector(`a[rel=${down ? "next" : "prev"}]`)?.click(); return; }
  const rows = [...document.querySelectorAll("a.queue-row")].filter((a) => !a.closest("[hidden]"));
  const at = rows.indexOf(document.activeElement);
  rows[Math.max(0, Math.min(rows.length - 1, at + (down ? 1 : -1)))]?.focus();
});
document.querySelector(".drawer.is-open [data-close]")?.focus({preventScroll: true});
window.addEventListener("hashchange", () => {
  const open = location.hash.length > 1 && document.querySelector(location.hash + ".drawer");
  if (open) open.querySelector(".close")?.focus({preventScroll: true});
});
document.addEventListener("click", (ev) => {
  document.querySelectorAll("details.menu[open]").forEach((m) => { if (!m.contains(ev.target)) m.open = false; });
});
// a table cell cut to its column (CSS: table.t td) says all of its text as a title and takes focus, so a hover, the
// keyboard and a tap read it whole; a cell that fits has neither. Checked again when the page changes size or is updated.
const fits = () => document.querySelectorAll("table.t td:not(.num):not(.title)").forEach((td) => {
  if (td.querySelector("details, form, button, input, select, textarea, .menu")) return;
  const cut = td.scrollWidth > td.clientWidth;
  const mine = td.hasAttribute("data-cut");
  if (cut && !mine) {
    td.setAttribute("data-cut", "");
    td.title = td.textContent.trim().replace(/\s+/g, " ");
    if (!td.querySelector("a, summary")) td.tabIndex = 0;
  } else if (!cut && mine) {
    td.removeAttribute("data-cut"); td.removeAttribute("title"); td.removeAttribute("tabindex");
  }
});
fits();
window.addEventListener("resize", fits);
document.addEventListener("factory:updated", fits);
// text search: hides what doesn't match (data-search: words, one a line, an item is found by but doesn't show; the
// item's [data-why] says which of them found it). A list's search (data-list-search) also opens folded groups, hides
// a group with nothing left and says how many match.
const narrow = (box) => {
  const words = box.value.toLowerCase().split(/\s+/).filter(Boolean);
  const found = [...document.querySelectorAll(box.dataset.filter)];
  found.forEach((el) => {
    const why = el.querySelector("[data-why]");
    if (why) why.textContent = "";
    let shown = el.textContent;  // a closed list of projects shows none of its names, nor a row's menu its actions
    el.querySelectorAll("details.projects:not([open]) ul, .row-panel").forEach((u) => { shown = shown.replace(u.textContent, ""); });
    const seen = (shown + " " + (el.title || "")).toLowerCase();
    const unseen = (el.dataset.search || "").split("\n").filter(Boolean);
    const all = (seen + " " + unseen.join(" ")).toLowerCase();
    el.hidden = !words.every((w) => all.includes(w)) && !el.querySelector("input:checked");
    if (!why || el.hidden) return;
    const missing = words.filter((w) => !seen.includes(w));
    const because = unseen.filter((t) => missing.some((w) => t.toLowerCase().includes(w)));
    if (because.length) why.textContent = "matches " + because.join(", ");
  });
  if (!box.hasAttribute("data-list-search")) return;
  document.querySelectorAll("[data-list]").forEach((l) => l.toggleAttribute("data-searching", words.length > 0));
  document.querySelectorAll("[data-group]").forEach((g) => {
    g.hidden = [...g.querySelectorAll(box.dataset.filter)].every((el) => el.hidden);
  });
  document.querySelectorAll("[data-nomatch]").forEach((p) => { p.hidden = !found.length || found.some((el) => !el.hidden); });
  const left = found.filter((el) => !el.hidden).length;
  const said = box.closest(".toolbar").querySelector("[data-found]");
  const paged = box.form && box.form.dataset.pages ? " on this page. Enter searches all" : "";
  // a list drawn without rows (a board) is searched on Enter only: typing says nothing
  said.textContent = words.length && found.length ? `${left} match${left === 1 ? "es" : ""} the search${paged}` : "";
};
const searches = () => document.querySelectorAll("input.filter[data-filter]");
searches().forEach((box) => { box.hidden = false; if (box.value) narrow(box); });
document.addEventListener("input", (ev) => {
  if (ev.target instanceof HTMLInputElement && ev.target.matches("input.filter[data-filter]")) narrow(ev.target);
});
document.addEventListener("factory:updated", () => searches().forEach((box) => {
  box.hidden = false;
  if (box.value) narrow(box);
}));
"""


# ---- the stylesheet ----------------------------------------------------------------------------------------------

# The document's ground: what any page the factory draws starts from, the Desk's and a report's frame alike
# (sfactory/reports/page.py injects it beside the tokens).
BASE_CSS = """
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:var(--size-body)/1.5 var(--sans)}
a{color:var(--ink)}
code{font:var(--size-note) var(--mono);overflow-wrap:anywhere}
"""

CSS: str = tokens.css_vars() + BASE_CSS + """
html{scrollbar-gutter:stable}
.clamp{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;line-clamp:2;overflow:hidden}
table.t td:not(.num):not(.title):not(:has(details,form,button,input,select,textarea,.menu)){max-width:var(--cell-measure);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
table.t td:not(.num):not(.title):not(:has(details,form,button,input,select,textarea,.menu))[data-cut]:focus,table.t td:not(.num):not(.title):not(:has(details,form,button,input,select,textarea,.menu))[data-cut]:focus-within{white-space:normal;overflow-wrap:anywhere}
.clamp:focus{display:inline;-webkit-line-clamp:unset;line-clamp:none;overflow:visible}
.wrap{padding:var(--space-m) var(--space-l)}
h1{font-size:var(--size-title);font-weight:600;margin:12px 0 8px;text-wrap:balance}
h2{font-size:var(--size-body);margin:0 0 8px;display:flex;flex-wrap:wrap;align-items:center;gap:8px}
h3{font-size:var(--size-body);margin:14px 0 4px}
.note{color:var(--muted);font-size:var(--size-note)}
p,.note{max-width:62ch}
.reading{white-space:normal}
.as-of{margin:-6px 0 12px}
.scroll+.as-of{margin-top:8px}
.lede{font-size:var(--size-finding);line-height:1.45;max-width:62ch;margin:4px 0 18px;
text-wrap:pretty}
section.part{margin:var(--space-l) 0;padding-top:var(--space-m);border-top:1px solid var(--border)}
section.part:first-of-type{border-top:0;padding-top:0}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));border-top:1px solid var(--border);
border-bottom:1px solid var(--border);margin:0 0 var(--space-l)}
.stat{padding:12px 16px 12px 0;min-width:0}
.stat+.stat{padding-left:16px;border-left:1px solid var(--border)}
.stat .label{font-size:var(--size-label);color:var(--muted)}
.stat .value{font-size:var(--size-figure);font-variant-numeric:tabular-nums;line-height:1.2}
.stat .value .mark{white-space:normal}
.stat .value .words{font-size:var(--size-finding);line-height:1.3;display:block}
dl.facts{display:grid;align-items:baseline;grid-template-columns:max-content 1fr;gap:6px 16px;margin:0}
dl.facts dt{color:var(--muted);font-size:var(--size-note);padding-top:2px}
dl.facts dd{margin:0;min-width:0;overflow-wrap:anywhere}
.scroll{overflow-x:auto;margin-top:12px;border:1px solid var(--border);border-radius:var(--radius)}
table{width:100%;border-collapse:collapse;font-size:var(--size-body)}
th{text-align:left;font-size:var(--size-label);font-weight:600;color:var(--muted);background:var(--head);
border-bottom:1px solid var(--border);padding:var(--space-xs) var(--space-s)}
td{border-bottom:1px solid var(--border);padding:var(--space-xs) var(--space-s);vertical-align:top}
tbody tr:nth-child(even){background:var(--stripe)}
tbody.fold>tr{background:none}
tbody.fold:nth-of-type(even)>tr{background:var(--stripe)}
table>tbody:last-child>tr:last-child td{border-bottom:0}
th.num,td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
tr.wide td{border-top:0;padding-top:0}
tfoot td{font-weight:600;border-bottom:0}
details.sub{border-top:1px solid var(--border)}
details.sub>summary{list-style:none;cursor:pointer;display:flex;align-items:baseline;justify-content:space-between;
gap:12px;padding:10px 0;min-height:var(--tap)}
details.sub>summary::-webkit-details-marker{display:none}
details.sub>summary .sub-title{font-weight:600;font-size:var(--size-body)}
details.sub>summary .sub-title::before{content:"▸";display:inline-block;width:1.1em;color:var(--muted)}
details.sub[open]>summary .sub-title::before{content:"▾"}
details.sub>summary .sub-fact{font-size:var(--size-note);color:var(--muted);text-align:right;overflow-wrap:anywhere}
details.sub>.sub-body{padding:0 0 14px 1.1em;font-size:var(--size-body)}
.actions{position:relative;display:flex;flex-wrap:wrap;align-items:flex-end;gap:10px 14px;margin-top:12px}
span.progress{display:inline-flex;flex-wrap:wrap;align-items:center;gap:2px var(--space-xs)}
span.progress .arrow{color:var(--muted);font-size:var(--size-label)}
span.progress .step.gate .mark{color:var(--ink)}
.empty{color:var(--muted);font-size:var(--size-body)}
.stat .label a{color:inherit}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:0 var(--space-l);
margin:var(--space-l) 0}
.tile{border-top:1px solid var(--border);padding:var(--space-m) 0 var(--space-l);min-width:0}
.tile h2{font-size:var(--size-body);margin:0 0 var(--space-xs)}
.tile h2 a{color:var(--fg);text-decoration:none}
.tile h2 a:hover,.tile h2 a:focus-visible{text-decoration:underline}
.tile .fact{font-size:var(--size-figure);line-height:1.2;
font-variant-numeric:tabular-nums;margin:0 0 var(--space-xs)}
.tile .fact .mark{font-size:var(--size-body)}
.tile p{margin:var(--space-xs) 0}
.tile.planned{border-top-style:dashed}
svg.bars{width:140px;height:28px;display:block;margin:var(--space-xs) 0}
svg.bars.wide{width:100%;height:64px}
svg.bars rect{fill:var(--track)}
svg.bars rect.now{fill:var(--ink)}
svg.bars.ink rect{fill:var(--ink)}
svg.bars rect.hollow{fill:none;stroke:var(--ink);stroke-width:1;vector-effect:non-scaling-stroke}
svg.bars rect.dashed{fill:none;stroke:var(--ink);stroke-width:1;stroke-dasharray:3 2;vector-effect:non-scaling-stroke}
.legend{display:flex;flex-wrap:wrap;gap:var(--space-xs) var(--space-m)}
.legend .key{display:inline-flex;align-items:center;gap:var(--space-xs)}
.swatch{display:inline-block;width:10px;height:10px;background:var(--track)}
.swatch.now{background:var(--ink)}
.swatch.hollow{background:none;border:1px solid var(--ink)}
.swatch.dashed{background:none;border:1px dashed var(--ink)}
ul.shares{list-style:none;padding:0;margin:var(--space-xs) 0;display:grid;
grid-template-columns:minmax(8em,max-content) minmax(60px,1fr) max-content;gap:var(--space-xs) var(--space-s);align-items:center}
ul.shares li{display:contents}
.share-name{overflow-wrap:anywhere}
svg.share{width:100%;height:8px;display:block}
svg.share rect{fill:var(--ink)}
ol.rail{list-style:none;padding:0;margin:var(--space-s) 0 var(--space-l);display:grid;grid-auto-flow:column;
grid-auto-columns:minmax(0,1fr);border-top:1px solid var(--border);border-bottom:1px solid var(--border)}
.rail-stage{position:relative;padding:var(--space-s) var(--space-m) var(--space-m) 0;min-width:0}
.rail-stage+.rail-stage{padding-left:var(--space-m);border-left:1px solid var(--border)}
.rail-stage+.rail-stage::before{content:"›";position:absolute;left:-0.35em;top:var(--space-s);background:var(--bg);color:var(--muted);
padding:0 2px}
.rail-name{font-size:var(--size-label);color:var(--muted);font-weight:600}
.rail-figure{font-size:var(--size-figure);line-height:1.2;font-variant-numeric:tabular-nums}
.rail-figure .mark{font-size:var(--size-body)}
.rail-flag{margin-top:var(--space-xs)}
.rail-stage.flagged .rail-figure{font-weight:600}
.split{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,1fr);gap:0 var(--space-l);align-items:start}
.card{background:var(--card);border:1px solid var(--border);border-radius:var(--radius);padding:14px 16px}
section.card{margin:var(--space-l) 0}
section.card h2{font-size:var(--size-body)}
.card dl.facts{grid-template-columns:minmax(0,1fr);gap:0}
.card dl.facts dt{padding-top:var(--space-s)}
.card select{max-width:100%;min-width:0}
.tiles.two{grid-template-columns:repeat(2,minmax(0,1fr))}
.drawer{position:fixed;inset:0;z-index:50;visibility:hidden;pointer-events:none}
.drawer:target,.drawer.is-open{visibility:visible;pointer-events:auto}
.drawer .scrim{position:absolute;inset:0;background:var(--scrim);opacity:0;transition:opacity .18s}
.drawer:target .scrim,.drawer.is-open .scrim{opacity:1}
.drawer-panel{position:absolute;top:0;right:0;bottom:0;width:min(var(--panel-width),100vw);box-sizing:border-box;overflow:auto;
background:var(--bg);border-left:1px solid var(--border);box-shadow:-12px 0 32px var(--shadow);
padding:0 22px 28px;transform:translateX(100%);transition:transform .2s ease-out}
.drawer:target .drawer-panel,.drawer.is-open .drawer-panel{transform:none}
.drawer-head{position:sticky;top:0;z-index:1;background:var(--bg);padding:16px 0 10px;border-bottom:1px solid var(--border);
display:grid;grid-template-columns:1fr auto;align-items:center;gap:2px 12px}
.drawer-head h2{grid-column:1;margin:0;font-size:var(--size-finding)}
.drawer-head .kicker{font-size:var(--size-note);color:var(--muted);display:flex;gap:6px;align-items:center}
.drawer-head .close{grid-column:2;grid-row:1/3;display:inline-flex;align-items:center;justify-content:center;
min-width:44px;min-height:44px;font-size:var(--size-title);color:var(--fg);text-decoration:none;border-radius:50%}
.drawer-head .close:hover{background:var(--track)}
h2 .count{font-size:var(--size-note);font-weight:600;border:1px solid var(--border);border-radius:var(--radius);padding:0 8px}
ul.queue{list-style:none;padding:0;margin:0;border-top:1px solid var(--border)}
ul.queue li{display:flex;flex-wrap:wrap;align-items:center;gap:0 var(--space-m);border-bottom:1px solid var(--border);
padding:0 var(--space-s)}
ul.queue li[hidden]{display:none}
ul.queue li:hover{background:var(--track)}
ul.queue li[aria-current]{box-shadow:inset 3px 0 0 var(--ink);background:var(--track)}
a.queue-row{flex:1 1 0;min-width:0;display:block;padding:var(--space-s) 0;color:var(--fg);text-decoration:none}
.q-title,.q-lead,.q-meta{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:78ch}
.q-title{font-weight:600}
.q-lead,.q-meta{font-size:var(--size-note);color:var(--muted)}
.q-lead{color:var(--fg)}
.q-lead:empty{display:none}
.q-acts{display:flex;flex-wrap:wrap;justify-content:flex-end;align-items:center;gap:var(--space-s)}
.q-acts form{margin:0}
.q-acts:has(details[open]){flex:1 1 100%;justify-content:flex-start;padding-bottom:var(--space-s)}
.q-acts button,.q-acts details.answer>summary{min-height:36px;padding:0 12px}
nav.move{display:flex;justify-content:space-between;align-items:center;gap:var(--space-s);margin-top:var(--space-s)}
nav.move a{display:inline-flex;align-items:center;min-height:var(--tap)}
.case .finding{font-size:var(--size-finding);line-height:1.45;margin:var(--space-s) 0 var(--space-m)}
.case h3{font-size:var(--size-label);font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:.05em;
margin:var(--space-l) 0 var(--space-xs)}
.panel details.sub{margin:0}
ul.options{list-style:none;padding:0;margin:0}
ul.options li{display:grid;gap:2px;padding:var(--space-s) 0;border-bottom:1px solid var(--border)}
ul.options .pill{justify-self:start;font-weight:600}
ul.reading-list li{padding:0}
ul.reading-list a{display:inline-flex;align-items:center;min-height:var(--tap)}
.panel-foot{position:sticky;bottom:-28px;margin:var(--space-l) -22px -28px;padding:var(--space-m) 22px;
background:var(--card);border-top:1px solid var(--border)}
.answers{display:flex;flex-wrap:wrap;align-items:flex-start;gap:var(--space-s) var(--space-m)}
.answers form{margin:0}
details.answer>summary{list-style:none;cursor:pointer;display:inline-flex;align-items:center;min-height:var(--tap);
padding:0 14px;border:1px solid var(--border);border-radius:var(--radius);color:var(--ink);font-weight:600}
details.answer>summary::-webkit-details-marker{display:none}
details.answer[open]{flex:1 1 100%;order:1}
details.answer form{display:grid;gap:var(--space-s);justify-items:start;margin-top:var(--space-s)}
details.answer textarea,form.decide textarea{width:100%;box-sizing:border-box;font:inherit;font-size:var(--size-input);
color:var(--fg);background:var(--bg);border:1px solid var(--border);border-radius:var(--radius);padding:8px 10px}
form.decide label.help{display:block;margin:var(--space-s) 0 var(--space-xs)}
form.decide .effect{margin:var(--space-xs) 0 0}
form.revise:has(input[name=on]:not(:checked)) .revise-choice{display:none}
form.revise:has(input[name=on]:checked) .revise-off{display:none}
code.cmd{display:block;user-select:all;overflow-wrap:anywhere;white-space:pre-wrap;margin-top:6px;padding:8px 10px;
border:1px solid var(--border);border-radius:var(--radius)}
.prose{overflow-wrap:anywhere}
.prose p,.prose ul,.prose ol{margin:0 0 var(--space-s)}
.prose ul,.prose ol{padding-left:1.3em}
.prose h4{font-size:var(--size-body);margin:var(--space-m) 0 var(--space-xs)}
input.filter{font:inherit;width:100%;max-width:520px;min-height:44px;padding:0 12px;margin:0 0 12px;box-sizing:border-box;
border:1px solid var(--border);border-radius:var(--radius);background:var(--bg);color:var(--fg)}
.picker{max-width:720px;margin:0 0 var(--space-m)}
.pick-count{font-weight:600;margin:0 0 var(--space-xs)}
ul.picks{list-style:none;margin:0 0 var(--space-s);padding:0;border:1px solid var(--border);border-radius:var(--radius);
background:var(--card)}
ul.picks>li+li{border-top:1px solid var(--border)}
ul.picks>li[hidden]{display:none}
.pick-row{display:flex;flex-wrap:wrap;align-items:center;gap:0 var(--space-s);padding:0 var(--space-s)}
.pick-row label{flex:1 1 240px;min-width:0;display:flex;align-items:center;gap:var(--space-s);min-height:var(--tap);
overflow-wrap:anywhere}
.pick-name .note{display:block}
.pick-has{width:16px;text-align:center;color:var(--muted)}
.pick-side{display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s);font-size:var(--size-note);
min-height:var(--tap)}
.pick-setup{padding:0 var(--space-s) var(--space-s) calc(var(--space-s) + 24px)}
ul.picks>li:has(.pick-row input[type=checkbox]:not(:checked))>.pick-setup{display:none}
.pick-setup .setting+.setting{margin-top:var(--space-s);padding-top:var(--space-s);border-top:1px solid var(--border)}
.pick-setup h3{margin:0 0 var(--space-xs);font-size:var(--size-note)}
.projects a{display:inline-flex;align-items:center;min-height:var(--tap);overflow-wrap:anywhere}
td .projects a,td details.projects>summary{min-height:var(--control)}
details.projects{display:inline-block;vertical-align:baseline;max-width:100%}
details.projects[open]{display:block}
details.projects>summary{display:inline-flex;align-items:center;gap:var(--space-xs);min-height:var(--tap);
cursor:pointer;color:var(--ink);list-style:none}
details.projects>summary::-webkit-details-marker{display:none}
details.projects>summary::after{content:"▸";color:var(--muted)}
details.projects[open]>summary::after{content:"▾"}
details.projects ul{list-style:none;margin:0;padding:0 var(--space-s);max-height:16rem;overflow-y:auto;
min-width:12rem;border:1px solid var(--border);border-radius:var(--radius);background:var(--card)}
details.projects li+li{border-top:1px solid var(--border)}
details.projects li[hidden]{display:none}
details.projects input.filter{margin:0 0 var(--space-xs)}
@media (prefers-reduced-motion:reduce){.drawer .scrim,.drawer-panel{transition:none}}
.pill{display:inline-block;padding:0 var(--space-s);border-radius:999px;background:var(--pill-neutral);
font-size:var(--size-label)}
ul.status-counts{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:var(--space-s)}
ul.status-counts a{display:inline-flex;align-items:center;min-height:var(--control);text-decoration:none}
ul.status-counts a[aria-current] .pill{outline:2px solid currentColor}
button,a.button{display:inline-flex;align-items:center;justify-content:center;gap:var(--space-xs);font:inherit;
font-weight:600;color:var(--on-accent);background:var(--accent);border:1px solid var(--accent);
border-radius:var(--radius);min-height:var(--control);padding:0 var(--space-m);cursor:pointer;text-decoration:none}
button.secondary,a.button.secondary{background:transparent;color:var(--ink);border-color:var(--ink)}
button.quiet,a.button.quiet{background:transparent;color:var(--ink);border-color:var(--border);font-weight:500}
button.danger,a.button.danger{background:transparent;color:var(--danger);border-color:var(--danger)}
button.secondary:disabled{color:var(--muted);border-color:var(--border);cursor:default}
button[aria-busy="true"]{cursor:progress;opacity:.75}
input[type=text],select{font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--border);
border-radius:var(--radius);min-height:var(--control);padding:0 var(--space-s)}
input[type=text]{min-width:min(320px,100%)}
nav.tabs{display:flex;flex-wrap:wrap;gap:0 var(--space-m);border-bottom:1px solid var(--border);
margin:0 0 var(--space-m)}
nav.tabs a{display:inline-flex;align-items:center;gap:var(--space-xs);min-height:var(--control);color:var(--muted);
text-decoration:none;border-bottom:2px solid transparent}
nav.tabs a[aria-current]{color:var(--fg);font-weight:600;border-bottom-color:var(--accent)}
.count{font-size:var(--size-label);background:var(--pill-neutral);border-radius:999px;padding:0 var(--space-s)}
tbody.fold:not(:has(.fold-toggle input:checked))>tr.wide{display:none}
.fold-toggle{display:inline-flex;align-items:center;justify-content:center;min-width:var(--control);
min-height:var(--control);cursor:pointer}
.fold-toggle::before{content:"▸";color:var(--muted)}
.fold-toggle:has(input:checked)::before{content:"▾"}
.fold-toggle:has(input:focus-visible){outline:2px solid var(--ink)}
dl.facts.grid{grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:var(--space-s) var(--space-m)}
@media (max-width:640px){input:not([type=checkbox],[type=radio]),select,textarea{font-size:var(--size-input)!important}}
""" + status.MARK_CSS + """
@media (max-width:900px){
.split{grid-template-columns:minmax(0,1fr)}
ol.rail{grid-auto-flow:row;grid-template-columns:repeat(4,minmax(0,1fr))}
.rail-stage:nth-child(4n+1){padding-left:0;border-left:0}
.rail-stage:nth-child(4n+1)::before{content:none}
.rail-stage:nth-child(n+5){border-top:1px solid var(--border)}
}
@media (max-width:640px){
a.queue-row{flex-basis:100%}
.q-title,.q-lead{white-space:normal;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.q-meta{white-space:normal}
.q-acts{flex:1 1 100%;justify-content:flex-start;padding-bottom:var(--space-s)}
.q-acts button,.q-acts details.answer>summary{min-height:var(--tap)}
.tiles.two{grid-template-columns:minmax(0,1fr)}
ul.shares{grid-template-columns:minmax(0,max-content) minmax(60px,1fr);row-gap:0}
ul.shares li>.note{grid-column:2;margin-bottom:var(--space-xs)}
.stats{grid-template-columns:1fr 1fr}
td .projects a,td details.projects>summary{min-height:var(--tap)}
ol.rail{grid-template-columns:1fr}
.rail-stage,.rail-stage+.rail-stage{padding:var(--space-s) 0;border-left:0}
.rail-stage+.rail-stage{border-top:1px solid var(--border)}
.rail-stage+.rail-stage::before,.rail-stage+.rail-stage:nth-child(4n+1)::before{content:"↓";left:auto;right:0}
.stat,.stat+.stat{padding:10px 8px 10px 0;border-left:0}
dl.facts{grid-template-columns:1fr;gap:0}
dl.facts dd{margin-bottom:8px}
table.t{min-width:0}
table.t thead{display:none}
table.t tr{display:block;padding:10px var(--space-s);border-bottom:1px solid var(--border)}
table.t td{display:block;border:0;padding:2px 0;text-align:left}
table.t td:not(.num):not(.title):not(:has(details,form,button,input,select,textarea,.menu)){max-width:none;overflow:visible;white-space:normal;overflow-wrap:anywhere}
table.t td[data-label]::before{content:attr(data-label) ": ";color:var(--muted);font-size:var(--size-label)}
table.t tr.wide{padding-top:0}
}
"""

# appended to CSS (sizes and colours are the tokens')
FLOW_CSS = """
ul.flow-cards{list-style:none;padding:0;margin:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));
gap:var(--space-m)}
.flow-card{display:flex;flex-direction:column;gap:2px;padding:var(--space-s) var(--space-m);border:1px solid var(--border);
border-radius:var(--radius);background:var(--card);position:relative;min-width:0}
.flow-card[hidden]{display:none}
.flow-card:hover,.flow-card:focus-within{border-color:var(--muted)}
.flow-card-title{font-weight:600;min-height:var(--control);display:flex;align-items:center}
.flow-card-title::after{content:"";position:absolute;inset:0}
.flow-card-line{font-size:var(--size-note);color:var(--muted)}
.flow-card .projects a,.flow-card details.projects{position:relative;z-index:1}
.flowline{display:flex;flex-wrap:wrap;align-items:center;row-gap:var(--space-xs);margin:var(--space-xs) 0}
.fl-node{display:inline-flex;align-items:center}
.fl-node+.fl-node::before{content:"";width:var(--space-s);border-top:1px solid var(--line)}
svg.shape{width:16px;height:16px;flex:none;fill:var(--tint,none);stroke:var(--muted);stroke-width:1.3}
svg.shape.kind-flow path{fill:none}
ul.flow-key{list-style:none;padding:0;margin:0 0 var(--space-m);display:flex;flex-wrap:wrap;gap:var(--space-s) var(--space-m);
font-size:var(--size-note);color:var(--muted)}
ul.flow-key>li{display:inline-flex;align-items:center;gap:var(--space-xs)}
ol.fc{list-style:none;padding:0;margin:0;display:flex;flex-wrap:wrap;align-items:flex-start;row-gap:var(--space-m)}
ol.fc>li{--at:29px;position:relative;display:flex;flex-direction:column;align-items:flex-start;gap:2px;
padding-left:24px;min-width:0}
ol.fc>li:first-child,ol.fc>li.fc-head,ol.fc>li.fc-head+li.fc-end{padding-left:0}
ol.fc>li+li:not(.fc-head):not(.fc-head+.fc-end)::before{content:"";position:absolute;left:4px;top:var(--at);width:14px;
border-top:1px solid var(--line)}
ol.fc>li+li:not(.fc-head):not(.fc-head+.fc-end)::after{content:"";position:absolute;left:15px;top:calc(var(--at) - 3px);
border:3.5px solid transparent;border-right:0;border-left:6px solid var(--line)}
ol.fc>li.fc-head{flex-basis:100%;margin:0 0 calc(var(--space-s) - var(--space-m))}
ol.fc>li.fc-head:not(:first-child){margin-top:var(--space-s)}
.fc-stage{font-size:var(--size-label);font-weight:600;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);
margin:0;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s)}
ol.fc>li.fc-end{min-height:58px;justify-content:center;font-size:var(--size-label);color:var(--muted)}
.fc-node{display:flex;width:148px;min-height:58px;color:var(--fg);text-decoration:none;--edge:var(--line);
--fill:var(--tint,var(--card))}
.fc-face{flex:1;display:flex;flex-direction:column;justify-content:center;min-width:0;padding:6px 14px;
border:1px solid var(--edge);border-radius:var(--radius);background:var(--fill);overflow-wrap:anywhere}
.fc-title{font-size:var(--size-note);font-weight:600;line-height:1.3;display:-webkit-box;-webkit-box-orient:vertical;
-webkit-line-clamp:2;line-clamp:2;overflow:hidden}
.fc-n,.fc-kind,.fc-exit{color:var(--muted);font-weight:400}
.fc-kind,.fc-exit,.fc-state{font-size:var(--size-label);line-height:1.4}
.fc-exit,.fc-state{max-width:148px}
.fc-node.kind-agent .fc-face{border-radius:999px;padding:6px 18px}
.fc-node.kind-human .fc-face,.fc-node.kind-production .fc-face{position:relative;isolation:isolate;border:0;
background:var(--edge);clip-path:var(--cut)}
.fc-node.kind-human .fc-face::before,.fc-node.kind-production .fc-face::before{content:"";position:absolute;inset:1px;
background:var(--fill);clip-path:var(--cut);z-index:-1}
.fc-node.kind-human{--cut:polygon(13px 0,calc(100% - 13px) 0,100% 50%,calc(100% - 13px) 100%,13px 100%,0 50%)}
.fc-node.kind-production{--edge:var(--muted);
--cut:polygon(10px 0,calc(100% - 10px) 0,100% 10px,100% calc(100% - 10px),calc(100% - 10px) 100%,10px 100%,
0 calc(100% - 10px),0 10px)}
.fc-node.kind-flow{margin:0 0 4px}
.fc-node.kind-flow .fc-face{border-radius:var(--radius);box-shadow:4px 4px 0 -1px var(--card),4px 4px 0 0 var(--edge)}
a.fc-node:hover,a.fc-node:focus-visible{--edge:var(--fg)}
.fc-node[data-state="done"]{--fill:var(--track)}
.fc-node[data-state="running"]{--edge:var(--ink);--fill:color-mix(in srgb,var(--ink) 10%,var(--card))}
.fc-node[data-state="waiting"]{--edge:var(--warn);--fill:color-mix(in srgb,var(--warn) 12%,var(--card))}
.fc-node[data-state="failed"]{--edge:var(--danger);--fill:color-mix(in srgb,var(--danger) 10%,var(--card))}
ul.fc-par{list-style:none;padding:var(--space-xs);margin:calc(-1 * var(--space-xs));display:flex;flex-direction:column;
gap:var(--space-s);border-left:2px solid var(--line);border-right:2px solid var(--line)}
details.fc-call>summary{cursor:pointer;min-height:var(--tap);display:flex;align-items:center;gap:var(--space-xs);
font-size:var(--size-note);color:var(--ink)}
ol.fc>li:has(>details.fc-call[open]){flex-basis:100%}
details.fc-call[open]>ol.fc{border:1px dashed var(--line);border-radius:var(--radius);padding:var(--space-s) var(--space-m)}
ol.fc-side{list-style:none;margin:0;padding:var(--space-xs) 0 0 var(--space-s);display:flex;flex-direction:column;
gap:var(--space-xs);border-left:1px dashed var(--line)}
@media (max-width:600px){ol.fc>li.fc-step{flex:0 0 50%}ol.fc>li.fc-calls:has(>details[open]){flex-basis:100%}
ol.fc>li.fc-end{flex-basis:100%;min-height:0}.fc-node,ul.fc-par{width:100%}.fc-exit,.fc-state{max-width:100%}}
"""
CSS += FLOW_CSS
CSS += "".join(f".kind-{kind}{{--tint:var(--{token})}}\n" for kind, token in NODE_TINTS.items())


# ---- a list page (its model: listview.py) --------------------------------------------------------------------------

ARROWS = {"ascending": "↑", "descending": "↓"}


def choice(label: str, options: Sequence[tuple[str, str, bool]]) -> str:
    """One of a few ways to see the same list, as a segmented control: links, each (name, where, is the one in use).
    The one in use is marked by weight and a filled ground. `label` is for a screen reader."""
    here = ' aria-current="true"'
    return (f'<nav class="choice" aria-label="{e(label)}">' + "".join(
        f'<a href="{e(href)}"{here if on else ""}>{e(name)}</a>' for name, href, on in options) + "</nav>")


def windows(path: str, args: Mapping[str, str], days: int | None, key: str = "days") -> str:
    """The person's choice of a view's time window (listview.WINDOWS, or every record), as a segmented control that
    keeps the rest of the address."""
    rest = {k: v for k, v in args.items() if k != key and v}

    def href(d: int | None) -> str:
        query = urlencode({**rest, **({key: str(d)} if d else {})})
        return f"{path}?{query}" if query else path

    return choice("Time window", [*((f"{d} days", href(d), d == days) for d in listview.WINDOWS),
                                  ("All", href(None), days is None)])


def status_counts(counts: Sequence[tuple[str, str, int, str, bool]]) -> str:
    """How many are in each state, each a pill that opens that view: (status key, word, how many, where, in use)."""
    here = ' aria-current="true"'
    items = "".join(f'<li><a href="{e(href)}"{here if on else ""}>{pill(key, f"{n:,} {word}")}</a></li>'
                    for key, word, n, href, on in counts)
    return f'<ul class="status-counts" aria-label="By state">{items}</ul>' if items else ""


def button_link(label: str, href: str, kind: str = "primary") -> str:
    """A link drawn as a button (`kind`: primary, secondary, quiet, danger): it opens, it never changes anything."""
    return f'<a class="button {e(kind)}" href="{e(href)}">{e(label)}</a>'


def menu(head: str, body: str, cls: str = "", name: str = "toolbar", label: str = "") -> str:
    """A button that opens a panel, no script (`name`: one open at a time). `head` and `body` are HTML; `label` names
    a button whose head is only an icon. Where it sits has `position:relative`: its panel is placed from there on a
    narrow screen."""
    said = f' aria-label="{e(label)}"' if label else ""
    group = f' name="{e(name)}"' if name else ""
    return (f'<details class="menu{" " + e(cls) if cls else ""}"{group}><summary{said}>{head}</summary>'
            f'<div class="menu-panel">{body}</div></details>')


def row_menu(of: str, items: Sequence[str], key: str = "") -> str:
    """A row's actions behind one icon at its start (`items`: links or forms, HTML); "" when it has none. A popover, so
    the table's own scrolling never cuts it off. `key`: the row's own, when another row may have the same name."""
    if not items:
        return ""
    ident = "row-" + re.sub(r"[^A-Za-z0-9_-]", "-", key or of)
    body = "".join(f"<li>{i}</li>" for i in items)
    return (f'<button type="button" class="row-menu quiet" popovertarget="{ident}" aria-label="Actions for {e(of)}">'
            f'<span aria-hidden="true">⋯</span></button><div class="menu-panel row-panel" id="{ident}" popover>'
            f"<ul>{body}</ul></div>")


@dataclass(frozen=True)
class Tab:
    label: str
    href: str
    count: int | None = None
    current: bool = False


def tabs(label: str, items: Sequence[Tab]) -> str:
    """The views of one thing as links (the address holds which), each with its count."""
    out = ""
    for t in items:
        here = ' aria-current="page"' if t.current else ""
        n = "" if t.count is None else f' <span class="count">{t.count:,}</span>'
        out += f'<a href="{e(t.href)}"{here}>{e(t.label)}{n}</a>'
    return f'<nav class="tabs" aria-label="{e(label)}">{out}</nav>' if items else ""

def summary(sentence: str, about: str = "", beside: str = "", about_word: str = "How this is counted") -> str:
    """A list page's finding in one quiet line, how current it is beside it, and the method behind a button.
    All three are HTML."""
    how = menu(f'<span aria-hidden="true">ⓘ</span> {e(about_word)}', about, "about") if about else ""
    return f'<div class="list-summary"><p>{sentence}</p>{beside}{how}</div>'


def _option(name: str, href: str, on: bool, count: int | None = None) -> str:
    here = ' aria-current="true"' if on else ""
    n = "" if count is None else f'<span class="note">{count:,}</span>'
    return (f'<li><a href="{e(href)}"{here}><span class="menu-tick" aria-hidden="true">{"✓" if on else ""}</span>'
            f"{e(name)}{n}</a></li>")


def _facet(state: listview.State[T], facet: listview.Facet[T], items: Sequence[T], only: bool) -> str:
    counts = state.counts(facet, items)
    chosen = state.chosen.get(facet.key, "") or facet.default  # a filter with a default has no "All": it is never off
    found = [v for v in facet.values if counts.get(v.key) or v.key == chosen]
    if not found:
        return ""
    rows = "" if facet.default else _option("All", state.url(**{facet.key: ""}), not chosen,
                                            len(state.shown(items, skip=facet.key)))
    rows += "".join(_option(v.label, state.url(**{facet.key: v.key}), v.key == chosen, counts.get(v.key, 0))
                    for v in found)
    long = len(found) > display.glance()  # more than a glance: folded, with a box to find one
    find = (f'<input type="search" class="filter" data-filter="[data-facet={e(facet.key)}] li" placeholder="Find" '
            f'aria-label="Find in {e(facet.label)}" hidden>' if long else "")
    said = e(facet.word(chosen)) if chosen else "All"
    return (f'<details class="menu-facet" data-facet="{e(facet.key)}"{" open" if only and not long else ""}>'
            f'<summary>{e(facet.label)}<span class="note">{said}</span></summary>{find}<ul>{rows}</ul></details>')


def quick_views(state: listview.State[T], items: Sequence[T]) -> str:
    """The list's named views above its toolbar, each with how many it shows; "" when it names none."""
    keys = [f.key for f in state.spec.facets]
    return tabs("Quick views", [
        Tab(q.label, state.url(**{k: q.filters.get(k, "") for k in keys}), state.count_of(q, items),
            dict(state.chosen) == dict(q.filters)) for q in state.spec.quick])


def column_key(label: str) -> str:
    """A column's name in the address."""
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def toolbar(state: listview.State[T], items: Sequence[T], noun: str, search: str = "",
            headings_sort: bool = False) -> str:
    """The list's quick views, then one line: search, Add filter, Group, view toggle, Sort; under it, only while
    something narrows the list, a tag for each filter. Every choice is a link, the menus are disclosures and the search
    is a form (Enter searches the whole list), so all of it works without script; `JS` narrows the page as one types.
    A control with nothing to choose is left out. `headings_sort`: the column headings sort, so the Sort menu shows only
    on a phone. `noun`: what is listed ("flow")."""
    spec = state.spec
    parts = ""
    if search:
        default = spec.defaults()
        kept = {"view": state.view, "group": state.group, "sort": state.sort, "per": str(state.per),
                "hide": ",".join(sorted(state.hidden)), **state.chosen}
        path, _, scope = spec.path.partition("?")  # a GET form drops its action's query: the scope rides as fields
        carry = "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in
                        [*parse_qsl(scope), *((k, v) for k, v in kept.items() if v and v != default.get(k))])
        more = ' data-pages="yes"' if len(state.shown(items)) > state.per or state.q else ""
        parts += (f'<form class="search" method="get" action="{e(path)}"{more}>{carry}'
                  f'<input type="search" class="filter" name="q" value="{e(state.q)}" data-filter="[data-row]" '
                  f'data-list-search placeholder="{e(search)}" aria-label="{e(search)}"></form>')
    filled = [f for f in spec.facets if any(state.counts(f, items))]
    if facets := "".join(_facet(state, f, items, len(filled) == 1) for f in spec.facets):
        parts += menu("Add filter", facets)
    menus = {}
    for word, key, choices, current in (("Group", "group", spec.groupings, state.group),
                                        ("Sort", "sort", spec.sorts, state.sort)):
        if len(choices) < 2:
            menus[key] = ""
            continue
        used = next(c for c in choices if c.key == current)
        menus[key] = menu(f'{word}<span class="menu-value">: <strong>{e(used.label)}</strong></span>',
                          "<ul>" + "".join(_option(c.label, state.url(**{key: c.key}), c.key == current)
                                           for c in choices) + "</ul>",
                          "" if key == "group" else "end narrow" if headings_sort else "end")
    parts += menus["group"]
    if len(spec.views) > 1:
        parts += choice("View", [(v.label, state.url(view=v.key), v.key == state.view) for v in spec.views])
    parts += menus["sort"]
    parts += '<span class="note" data-found role="status"></span>' if search else ""
    out = f'{quick_views(state, items)}<div class="toolbar">{parts}</div>'
    active = [(f.key, f.label, f.word(v)) for f, v in state.active()]
    if state.q:
        active.append(("q", "Search", state.q))
    if not active:
        return out
    tags = "".join(
        f'<li><a href="{e(state.url(**{key: ""}))}" aria-label="Remove filter {e(label)}: {e(word)}">'
        f'{e(label)}: {e(word)} <span aria-hidden="true">✕</span></a></li>' for key, label, word in active)
    if len(active) > 1:
        tags += f'<li><a class="clear" href="{e(state.cleared_url())}">Clear all</a></li>'
    tags += f'<li class="note">{len(state.shown(items)):,} of {e(fmt.plural(len(items), noun))}</li>'
    return out + f'<ul class="active-filters" aria-label="Active filters">{tags}</ul>'


@dataclass(frozen=True)
class ListCol(Generic[T]):
    """A column of a `list_table`. `cell`: the item's value as HTML ("—" when there is none). `sort`: the
    `listview.Sort` its heading chooses. `fold`: a value every row of a group shares is said once in the group's
    line instead ("all by hand"), and a column that says one thing in every group is left out. `band`: the key of the
    grouping whose bands say this column's value; under it the column is left out, under any other it shows."""
    label: str
    cell: Callable[[T], str]
    num: bool = False
    sort: str = ""
    hint: str = ""  # the heading's title: what the figure is
    fold: bool = False
    band: str = ""


def _anchor(state: listview.State[T], band: listview.Band) -> str:
    return f"{state.group}-{band.key}"


def _band(anchor: str, title: str, facts: Sequence[str]) -> str:
    """A group's line: its name, its quiet facts, and the checkbox that folds it (no script). `facts` are HTML."""
    return (f'<label><input type="checkbox" class="sr" data-band="{anchor}" aria-label="Show {e(title)}" checked>'
            f'<span class="band-title">{e(title)}</span> <span class="note">{" · ".join(facts)}</span></label>')


def _nomatch(noun: str, paged: bool = False) -> str:
    """What a search with nothing left says (`paged`: the list has more pages than the one it looked through)."""
    said = "on this page matches. Press Enter to search all" if paged else "matches the search"
    return f'<p class="empty" data-nomatch hidden>No {e(noun)} {said}.</p>'


@dataclass(frozen=True)
class Bulk:
    """What can be done to the ticked rows of a list: a GET to `action` with `fields`, `pick.<key>=yes` for each, and
    `do=<value>` of the button pressed. Only where acting on many is safe. The rows' own `actions` are then links: a form
    cannot sit inside this one."""
    action: str
    fields: Mapping[str, str]
    buttons: Sequence[tuple[str, str, str]]  # (label, value, kind: "secondary", or "danger" with its ✕)


def table_footer(state: listview.State[T], page: listview.Page[T], noun: str,
                 columns: Sequence[tuple[str, str]]) -> str:
    """Under a list's table: what shows of how many, the page size, previous and next, and which columns show
    (`columns`: (key, label) of those that may be hidden)."""
    if not page.total:
        return ""
    last = page.first + sum(len(found) for _, found in page.bands) - 1
    said = f"{page.first:,}–{last:,} of {fmt.plural(page.total, noun)}"
    own = state.spec.per  # the list's own page, all of it, and a size the person asked for in the address
    asked = [(str(state.per), state.url(per=str(state.per)), True)] if state.per not in (own, 0) else []
    sizes = choice("Rows per page", [(str(own), state.url(per=str(own)), state.per == own), *asked,
                                     ("All", state.url(per=listview.ALL), state.per == 0)])
    move = ""
    if page.pages > 1:
        before = (f'<a rel="prev" href="{e(state.url(page=str(page.number - 1)))}">‹ Previous</a>'
                  if page.number > 1 else "")
        after = (f'<a rel="next" href="{e(state.url(page=str(page.number + 1)))}">Next ›</a>'
                 if page.number < page.pages else "")
        move = f'<nav class="move">{before}<span class="note">{page.number} of {page.pages}</span>{after}</nav>'
    cols = ""
    if columns:
        rows = "".join(_option(label, state.url(hide=",".join(sorted(state.hidden ^ {key}))), key not in state.hidden)
                       for key, label in columns)
        cols = menu("Columns", f"<ul>{rows}</ul>", "end", "footer")
    return (f'<div class="table-foot"><span class="note">{said}</span><span class="note">Rows</span>{sizes}'
            f"{move}{cols}</div>")


def list_table(state: listview.State[T], bands: Sequence[tuple[listview.Band | None, Sequence[T]]],
               cols: Sequence[ListCol[T]], noun: str, page: listview.Page[T] | None = None,
               actions: Callable[[T], Sequence[str]] | None = None,
               select: Callable[[T], str] | None = None, bulk: Bulk | None = None) -> str:
    """The list as one table: one header row, each group a band that folds (a checkbox: no script), one line a row.
    The first column names the row; `actions` (links or forms, HTML) sit behind an icon before it; `select` is a row's own key
    (two rows may share a name); with `bulk` too, a tick box per row and a bar that shows while one is ticked. `page` (`state.paged`): the bands are
    its, and the footer offers page size, paging and columns; a band still says its whole count and what all its rows, on
    any page, have in common. A row is also found
    by the spec's `words`; a search that finds it by one says which."""
    one = any(band is None for band, _ in bands)
    whole = [page.whole.get(band, found) if page and band else found for band, found in bands]
    folded = {} if one else {i: [len({c.cell(x) for x in every}) == 1 for every in whole]
                             for i, c in enumerate(cols) if c.fold and i and c.band != state.group}
    offered = [i for i, c in enumerate(cols) if c.band != state.group and not (i in folded and all(folded[i]))]
    kept = [i for i in offered if not i or column_key(cols[i].label) not in state.hidden]
    head = "".join(
        _head(Col(cols[i].label, num=cols[i].num, hint=cols[i].hint,
                  href=state.url(sort=cols[i].sort) if cols[i].sort else "",
                  sort=next(s.direction for s in state.spec.sorts if s.key == state.sort)
                  if cols[i].sort and cols[i].sort == state.sort else ""))
        for i in kept)
    out = ""
    for at, (band, found) in enumerate(bands):
        rows = ""
        for x in found:
            cells = ""
            for i in kept:
                col, value = cols[i], cols[i].cell(x)
                label = f' data-label="{e(col.label)}"' if i else ""
                if i == 0:
                    key = select(x) if select else state.spec.name(x)
                    tick = (f'<label class="tick"><input type="checkbox" name="pick.{e(key)}" value="yes" '
                            f'data-keep="pick:{e(key)}" aria-label="Select {e(state.spec.name(x))}"></label>'
                            if bulk and select else "")
                    acts = row_menu(state.spec.name(x), actions(x), key) if actions else ""
                    cells += f'<td class="title">{tick}{acts}{value} <span class="note" data-why></span></td>'
                elif i in folded and folded[i][at]:
                    cells += f'<td class="said"><span class="sr">{value}</span></td>'
                else:
                    cells += f'<td{" class=num" if col.num else ""}{label}>{value}</td>'
            more = "\n".join(state.spec.words(x))
            search = f' data-search="{e(more)}"' if more else ""
            rows += f"<tr data-row{search}>{cells}</tr>"
        if band is None:
            out += f"<tbody>{rows}</tbody>"
            continue
        total = len(whole[at])
        said = [fmt.plural(total, noun)]
        said += [("all " if total > 1 else "") + cols[i].cell(found[0])
                 for i, same in folded.items() if same[at]]
        anchor = e(_anchor(state, band))
        out += (f'<tbody id="{anchor}" data-group><tr class="band"><th colspan="{len(kept)}" scope="rowgroup">'
                f"{_band(anchor, band.title, said)}</th></tr>{rows}</tbody>")
    made = f'<div class="scroll" data-list><table class="t list"><thead><tr>{head}</tr></thead>{out}</table></div>'
    if page:
        made += table_footer(state, page, noun, [(column_key(cols[i].label), cols[i].label) for i in offered if i])
    if bulk:
        hidden_ = "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in bulk.fields.items())
        buttons = "".join(f'<button type="submit" class="{e(kind)}" name="do" value="{e(v)}">{e(label)}</button>'
                          for label, v, kind in bulk.buttons)
        made = (f'<form class="bulk-form" method="get" action="{e(bulk.action)}">{hidden_}'
                f'<div class="bulk">{buttons}</div>{made}</form>')
    return made + _nomatch(noun, page is not None and page.pages > 1)


def list_cards(state: listview.State[T], bands: Sequence[tuple[listview.Band | None, Sequence[T]]],
               cards: Callable[[Sequence[T]], str], noun: str) -> str:
    """The list as cards (`cards` draws one group's, each item marked `data-row`), under the same folding bands as the
    table's; a list that is not grouped is the cards alone."""
    out = ""
    for band, found in bands:
        if band is None:
            out += cards(found)
            continue
        anchor = e(_anchor(state, band))
        out += (f'<div id="{anchor}" class="band-cards" data-group><div class="band">'
                f"{_band(anchor, band.title, [fmt.plural(len(found), noun)])}</div>{cards(found)}</div>")
    return f"<div data-list>{out}</div>" + _nomatch(noun)


def list_blocks(blocks: Sequence[tuple[str, Sequence[str]]]) -> str:
    """A group's items for `list_cards` when each is a whole part of the page (a project's section): (its HTML, the
    words it is found by that it does not show), each one row the toolbar's search narrows."""
    out = ""
    for body, words in blocks:
        more = "\n".join(words)
        search = f' data-search="{e(more)}"' if more else ""
        out += f"<div data-row{search}>{body}</div>"
    return out


TOOLBAR_CSS = """
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.list-summary{position:relative;display:flex;flex-wrap:wrap;align-items:center;gap:0 var(--space-m);
margin:0 0 var(--space-s);font-size:var(--size-note)}
.list-summary p{margin:0;font-size:var(--size-body)}
.list-summary .live{display:contents}
.toolbar{position:relative;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s);margin:0 0 var(--space-s);
font-size:var(--size-note)}
.toolbar input.filter{flex:1 1 200px;max-width:320px;width:auto;min-height:var(--control);margin:0;
padding:0 var(--space-s);font-size:var(--size-note);border-radius:var(--radius)}
details.menu>summary{list-style:none;cursor:pointer;display:inline-flex;align-items:center;gap:var(--space-xs);
min-height:var(--control);padding:0 var(--space-s);border:1px solid var(--border);border-radius:var(--radius);
white-space:nowrap}
details.menu>summary::-webkit-details-marker{display:none}
details.menu>summary::after{content:"▾";color:var(--muted)}
details.menu[open]>summary{border-color:var(--ink)}
details.menu.narrow{display:none}
details.about>summary{border-color:transparent;color:var(--muted)}
details.about>summary::after{content:none}
details.menu.about{position:static}
details.about .menu-panel{width:min(480px,100%)}
details.about .menu-panel p{margin:var(--space-xs) var(--space-s)}
details.menu{position:relative}
.menu-panel{position:absolute;top:100%;left:0;z-index:40;width:280px;max-height:min(60vh,420px);overflow-y:auto;
margin-top:var(--space-xs);padding:var(--space-xs);background:var(--card);border:1px solid var(--border);
border-radius:var(--radius);box-shadow:0 8px 24px var(--shadow);font-size:var(--size-note);white-space:normal}
details.end .menu-panel{left:auto;right:0}
.menu-panel ul{list-style:none;margin:0;padding:0}
.menu-panel li[hidden]{display:none}
.menu-panel a{display:flex;align-items:center;gap:var(--space-xs);min-height:var(--control);padding:0 var(--space-xs);
text-decoration:none;color:var(--fg);overflow-wrap:anywhere;border-radius:var(--radius)}
.menu-panel a:hover,.menu-panel a:focus-visible{background:var(--track)}
.menu-panel a[aria-current]{font-weight:600}
.menu-panel a .note{margin-left:auto}
.menu-panel input.filter{width:100%;max-width:none}
.menu-tick{display:inline-block;width:1.2em;flex:none}
details.menu-facet>summary{cursor:pointer;list-style:none;display:flex;align-items:center;gap:var(--space-xs);
min-height:var(--control);padding:0 var(--space-xs);font-weight:600}
details.menu-facet>summary::-webkit-details-marker{display:none}
details.menu-facet>summary::before{content:"▸";color:var(--muted);width:1.2em}
details.menu-facet[open]>summary::before{content:"▾"}
details.menu-facet>summary .note{margin-left:auto;font-weight:400}
nav.choice{display:inline-flex;border:1px solid var(--border);border-radius:var(--radius)}
nav.choice a{display:inline-flex;align-items:center;min-height:var(--control);padding:0 var(--space-s);
text-decoration:none;color:var(--fg)}
nav.choice a+a{border-left:1px solid var(--border)}
nav.choice a[aria-current]{font-weight:600;background:var(--track)}
ul.active-filters{list-style:none;margin:0 0 var(--space-s);padding:0;display:flex;flex-wrap:wrap;align-items:center;
gap:var(--space-s);font-size:var(--size-label)}
ul.active-filters a{position:relative;display:inline-flex;align-items:center;gap:var(--space-xs);min-height:var(--space-l);
padding:0 var(--space-s);border:1px solid var(--border);border-radius:var(--radius);text-decoration:none;
color:var(--fg)}
ul.active-filters a::after{content:"";position:absolute;inset:calc((var(--space-l) - var(--control))/2) 0}
ul.active-filters a.clear{border-color:transparent;color:var(--ink)}
table.list{font-size:var(--size-body)}
table.list th,table.list td{padding:var(--space-xs) var(--space-s);vertical-align:middle;white-space:nowrap}
table.list td.title{min-width:28ch;white-space:normal;overflow-wrap:anywhere}
table.list td.title a{display:inline-block;vertical-align:middle;font-weight:600}
table.list td.title .note{white-space:normal}
table.list th a{display:inline-flex;align-items:center;min-height:var(--control);color:var(--fg);text-decoration:none}
table.list th a:hover,table.list th a:focus-visible{text-decoration:underline}
table.list td.said{position:relative}
table.list tr.band th{padding-top:var(--space-m);color:var(--fg);font-size:var(--size-note)}
.band label{position:relative;display:flex;align-items:center;gap:var(--space-s);min-height:var(--control);
cursor:pointer;font-size:var(--size-note);font-weight:600}
.band label::before{content:"▾";color:var(--muted)}
.band label:has(input:not(:checked))::before{content:"▸"}
.band label:has(input:focus-visible){outline:2px solid var(--ink)}
.band .note{font-weight:400}
.band-cards+.band-cards{margin-top:var(--space-m)}
[data-list]:not([data-searching]) tbody:has(>.band input:not(:checked))>tr:not(.band),
[data-list]:not([data-searching]) .band-cards:has(>.band input:not(:checked))>:not(.band){display:none}
.tag{display:inline-block;padding:0 var(--space-xs);border:1px dashed var(--line);border-radius:var(--radius);
font-size:var(--size-label);color:var(--muted)}
.toolbar form.search{display:contents}
button.row-menu{min-width:var(--control);padding:0;margin-right:var(--space-xs);border-color:transparent;
color:var(--fg)}
.row-panel[popover]{position:fixed;inset:auto;margin:0;width:max-content;min-width:180px;max-width:280px;
color:var(--fg);position-area:bottom span-right;position-try-fallbacks:flip-block}
label.tick{display:inline-flex;align-items:center;justify-content:center;vertical-align:middle;
min-width:var(--control);min-height:var(--control);cursor:pointer}
.table-foot{position:relative;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s) var(--space-m);margin-top:var(--space-s);
font-size:var(--size-note)}
.table-foot nav.move{margin:0;gap:var(--space-s)}
.table-foot .menu-panel{top:auto;bottom:100%}
.bulk{display:none;flex-wrap:wrap;gap:var(--space-s);margin:var(--space-s) 0 0}
form.bulk-form:has(input[name^="pick."]:checked) .bulk{display:flex}
@media (pointer:coarse),(max-width:640px){:root{--control:var(--tap)}
ul.active-filters a{min-height:var(--tap)}
ul.active-filters a::after{content:none}
table.list td.title a{line-height:var(--tap)}}
@media (max-width:900px){details.menu{position:static}
details.end .menu-panel{left:0;right:auto}}
@media (max-width:640px){
.toolbar input.filter{flex-basis:100%;max-width:none;font-size:var(--size-input)}
.menu-panel input.filter{font-size:var(--size-input)}
.toolbar .menu:not(.end) .menu-value{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
.menu-panel,details.end .menu-panel,details.about .menu-panel{left:0;right:0;width:auto}
details.menu.narrow{display:block}
table.list tr{display:flex;flex-wrap:wrap;align-items:baseline;gap:0 var(--space-s);padding:var(--space-xs) var(--space-s)}
table.list tr[hidden]{display:none}
table.list th,table.list td{padding:0}
table.list td.title{flex:1 1 100%;max-width:100%;white-space:normal}
table.list td.title a{max-width:100%}
table.list td.said{display:none}
table.list tr.band{border:0;padding:var(--space-s) var(--space-s) 0}
table.list tr.band th{flex:1 1 100%;padding:0}
}
"""
CSS += TOOLBAR_CSS


GOAL_CSS = (".goal{display:grid;gap:var(--space-xs);padding:var(--space-s) 0;border-top:1px solid var(--border)}"
            ".goal p{margin:0}.goal-words{font-weight:600}"
            ".goal-bar{width:100%;height:8px}.goal-bar rect{fill:var(--fg)}.goal-bar .track{fill:var(--track)}\n")
CSS += GOAL_CSS
