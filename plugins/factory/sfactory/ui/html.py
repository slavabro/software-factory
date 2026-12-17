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
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .. import status
from . import fmt, tokens


def e(value: object) -> str:
    """Escape for HTML text and quoted attributes."""
    return _html.escape(str(value), quote=True)


def mark(key: str, word: str | None = None) -> str:
    """A state as its icon and word (sfactory/status.py owns the shapes)."""
    return str(status.mark(key, word))


def lede(sentence: str) -> str:
    """The finding: what the page shows, first, in the serif. `sentence` is HTML (escape what goes in it); a block,
    so an explanation folded beside it (a disclosure) stays on its line."""
    return f'<div class="lede">{sentence}</div>'


def strip(items: Iterable[tuple[str, str, str] | tuple[str, str, str, str]]) -> str:
    """Headline figures in one strip, label above, figure in the serif, a short note under (never a card each). An
    item's fourth part, when given, is where its label leads: the page that owns the figure."""
    cells = []
    for label, figure, note, *where in items:
        head = f'<a href="{e(where[0])}">{e(label)}</a>' if where and where[0] else e(label)
        cells.append(f'<div class="stat"><div class="label">{head}</div><div class="value">{figure}</div>'
                     f'<div class="note">{note}</div></div>')
    return f'<div class="stats">{"".join(cells)}</div>'


def tile(title: str, href: str, body: str, fact: str = "", cls: str = "") -> str:
    """A window onto one part of the system: its title opens the page that owns the detail, its key fact in the
    serif, then a few lines (HTML). Windows sit in `tiles`, separated by hairlines, never boxed."""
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
                out.append(f'<pre class="text">{e(chr(10).join(fence))}</pre>')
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
        out.append(f'<pre class="text">{e(chr(10).join(fence))}</pre>')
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
                  f'<span class="q-lead">{e(r.lead)}</span><span class="q-meta">{under}</span></a>'
                  + (f'<div class="q-acts">{r.actions}</div>' if r.actions else "") + "</li>")
    box = (f'<input type="search" class="filter" data-filter=".queue li" placeholder="{e(search)}" '
           f'aria-label="{e(search)}" hidden>' if search and len(rows) >= search_from else "")
    return f'{box}<ul class="queue">{items}</ul>'


def chips(label: str, links: Sequence[tuple[str, str, int, bool]]) -> str:
    """Narrow a list: links, each (name, where, how many, is the one in use)."""
    here = ' aria-current="true"'
    return (f'<nav class="filters" aria-label="{e(label)}"><span class="note">{e(label)}</span>' + "".join(
        f'<a href="{e(href)}"{here if on else ""}>{e(name)} <span class="note">{n}</span></a>'
        for name, href, n, on in links) + "</nav>")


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
class Stage:
    """One stage of a rail (`rail`): its name, the page that owns it, what sits in it now (HTML, in the serif), a
    line under (HTML), and its flag (a mark: the longest wait, stuck), if any."""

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


class Wide(str):
    """A row that spans the table under the row before it (what that row left, its detail): HTML."""


def table(cols: Sequence[Col], rows: Iterable[Sequence[str] | Wide], cls: str = "", empty_text: str = "",
          foot: Sequence[str] | None = None) -> str:
    """Rows to compare. Cells are HTML; a `Wide` row spans the table. On a phone each row stacks into labelled lines,
    so the page never scrolls sideways; on a desk a wide table scrolls inside its own frame."""
    body = []
    for row in rows:
        if isinstance(row, Wide):
            body.append(f'<tr class="wide"><td colspan="{len(cols)}">{row}</td></tr>')
            continue
        cells = []
        for col, cell in zip(cols, row):
            kind = ' class="num"' if col.num else ""
            label = f' data-label="{e(col.label)}"' if col.label and col.phone else ""
            cells.append(f"<td{kind}{label}>{cell}</td>")
        body.append(f'<tr>{"".join(cells)}</tr>')
    if not body:
        return empty(empty_text) if empty_text else ""
    head = "".join(f'<th{" class=num" if c.num else ""}>{e(c.label)}</th>' for c in cols)
    total = ""
    if foot is not None:  # the totals row: figures right-aligned like their columns
        cells = []
        for col, cell in zip(cols, foot):  # labelled like the body's cells, so they stack the same on a phone
            label = f' data-label="{e(col.label)}"' if col.label and col.phone else ""
            cells.append(f'<td{" class=num" if col.num else ""}{label}>{cell}</td>')
        total = f'<tfoot><tr>{"".join(cells)}</tr></tfoot>'
    return (f'<div class="scroll"><table class="t{" " + e(cls) if cls else ""}"><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody>{total}</table></div>')


def facts(rows: Iterable[tuple[str, str]]) -> str:
    """A few named values (values are HTML)."""
    return '<dl class="facts">' + "".join(f"<dt>{e(k)}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"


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
        return f'{mark("queued", "Reading…")} <span class="note">the first read{src} is under way</span>'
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
        return f'<p class="as-of">{mark("queued", "Reading…")} <span class="note">from {e(source)}</span></p>'
    if age is None:
        return f'<p class="as-of">{mark("unknown", "Couldn’t read")} <span class="note">{e(source)}: {e(error)}</span></p>'
    when = fmt.ago(age)
    if error:
        return (f'<p class="as-of">{mark("unknown", "Not current")} <span class="note">read from {e(source)} {e(when)}; '
                f'the last try failed: {e(error)}</span></p>')
    if stale:
        return f'<p class="as-of">{mark("degraded", "Stale")} <span class="note">read from {e(source)} {e(when)}</span></p>'
    return f'<p class="as-of note">Read {"from " + e(source) + " " if source else ""}{e(when)}.</p>'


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
    tab is visible) and puts this region's new HTML in place. Read-only parts only: never a form being filled."""
    return f'<div class="live" id="live-{e(region)}" data-live data-every="{int(every)}">{body}</div>'


JS = r"""// panels and queues (sfactory/ui/html.py): every page works without this; it adds keys, focus and search.
// Esc closes the open panel; j and k move through a queue, or through the panel's Previous and Next.
document.addEventListener("keydown", (ev) => {
  const panel = document.querySelector(".drawer.is-open") ||
    (location.hash.length > 1 && document.querySelector(location.hash + ".drawer"));
  if (ev.key === "Escape") {
    if (!panel) return;
    ev.preventDefault();
    const id = panel.id;
    panel.querySelector("[data-close]")?.click();
    document.querySelector(`a.block[href="#${id}"]`)?.focus();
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
document.querySelectorAll("input.filter[data-filter]").forEach((box) => {
  box.hidden = false;
  box.addEventListener("input", () => {
    const words = box.value.toLowerCase().split(/\s+/).filter(Boolean);
    document.querySelectorAll(box.dataset.filter).forEach((el) => {
      const text = el.textContent.toLowerCase() + " " + (el.title || "").toLowerCase();
      el.hidden = !words.every((w) => text.includes(w)) && !el.querySelector("input:checked");
    });
  });
});
"""


# ---- the stylesheet ----------------------------------------------------------------------------------------------

CSS: str = tokens.css_vars() + """
*{box-sizing:border-box}
html{scrollbar-gutter:stable}
.wrap{max-width:var(--page-width);margin:0 auto;padding:12px 16px}
body{margin:0;background:var(--bg);color:var(--fg);font:var(--size-body)/1.5 var(--sans)}
a{color:var(--ink)}
code{font:var(--size-note) var(--mono);overflow-wrap:anywhere}
h1{font-family:var(--serif);font-size:var(--size-title);font-weight:600;margin:20px 0 8px;text-wrap:balance}
h2{font-size:var(--size-finding);margin:0 0 8px;display:flex;flex-wrap:wrap;align-items:center;gap:8px}
h3{font-size:var(--size-body);margin:14px 0 4px}
.note{color:var(--muted);font-size:var(--size-note)}
.reading{white-space:normal}
.as-of{margin:-6px 0 12px}
.scroll+.as-of{margin-top:8px}
.lede{font-family:var(--serif);font-size:var(--size-finding);line-height:1.45;max-width:62ch;margin:4px 0 18px;
text-wrap:pretty}
section.part{margin:var(--space-l) 0;padding-top:var(--space-m);border-top:1px solid var(--border)}
section.part:first-of-type{border-top:0;padding-top:0}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));border-top:1px solid var(--border);
border-bottom:1px solid var(--border);margin:0 0 var(--space-l)}
.stat{padding:12px 16px 12px 0;min-width:0}
.stat+.stat{padding-left:16px;border-left:1px solid var(--border)}
.stat .label{font-size:var(--size-label);color:var(--muted)}
.stat .value{font-family:var(--serif);font-size:var(--size-figure);font-variant-numeric:tabular-nums;line-height:1.2}
.stat .value .mark{white-space:normal}
.stat .value .words{font-size:var(--size-finding);line-height:1.3;display:block}
dl.facts{display:grid;grid-template-columns:max-content 1fr;gap:6px 16px;margin:0}
dl.facts dt{color:var(--muted);font-size:var(--size-note);padding-top:2px}
dl.facts dd{margin:0;min-width:0;overflow-wrap:anywhere}
.scroll{overflow-x:auto;margin-top:12px}
table{width:100%;border-collapse:collapse;font-size:var(--size-body)}
th{text-align:left;font-size:var(--size-label);font-weight:600;color:var(--muted);border-bottom:1px solid var(--border);
padding:6px 8px}
td{border-bottom:1px solid var(--border);padding:8px;vertical-align:top}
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
.actions{display:flex;flex-wrap:wrap;align-items:flex-end;gap:10px 14px;margin-top:12px}
.empty{color:var(--muted);font-size:var(--size-body)}
.stat .label a{color:inherit}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:0 var(--space-l);
margin:var(--space-l) 0}
.tile{border-top:1px solid var(--border);padding:var(--space-m) 0 var(--space-l);min-width:0}
.tile h2{font-size:var(--size-body);margin:0 0 var(--space-xs)}
.tile h2 a{color:var(--fg);text-decoration:none}
.tile h2 a:hover,.tile h2 a:focus-visible{text-decoration:underline}
.tile .fact{font-family:var(--serif);font-size:var(--size-figure);line-height:1.2;
font-variant-numeric:tabular-nums;margin:0 0 var(--space-xs)}
.tile .fact .mark{font-family:var(--sans);font-size:var(--size-body)}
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
.rail-figure{font-family:var(--serif);font-size:var(--size-figure);line-height:1.2;font-variant-numeric:tabular-nums}
.rail-figure .mark{font-family:var(--sans);font-size:var(--size-body)}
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
.drawer-panel{position:absolute;top:0;right:0;bottom:0;width:min(640px,100vw);box-sizing:border-box;overflow:auto;
background:var(--bg);border-left:1px solid var(--border);box-shadow:-12px 0 32px var(--shadow);
padding:0 22px 28px;transform:translateX(100%);transition:transform .2s ease-out}
.drawer:target .drawer-panel,.drawer.is-open .drawer-panel{transform:none}
.drawer-head{position:sticky;top:0;z-index:1;background:var(--bg);padding:16px 0 10px;border-bottom:1px solid var(--border);
display:grid;grid-template-columns:1fr auto;align-items:center;gap:2px 12px}
.drawer-head h2{grid-column:1;margin:0;font-family:var(--serif);font-size:var(--size-finding)}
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
nav.filters{display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s);margin:0 0 var(--space-s)}
nav.filters a{display:inline-flex;align-items:center;gap:var(--space-xs);min-height:36px;padding:0 10px;
border:1px solid var(--border);border-radius:var(--radius);text-decoration:none}
nav.filters a[aria-current]{border-color:var(--ink);font-weight:600}
nav.move{display:flex;justify-content:space-between;align-items:center;gap:var(--space-s);margin-top:var(--space-s)}
nav.move a{display:inline-flex;align-items:center;min-height:var(--tap)}
.case .finding{font-family:var(--serif);font-size:var(--size-finding);line-height:1.45;margin:var(--space-s) 0 var(--space-m)}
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
details.answer textarea{width:100%;box-sizing:border-box;font:inherit;color:var(--fg);background:var(--bg);
border:1px solid var(--border);border-radius:var(--radius);padding:8px 10px}
.prose{overflow-wrap:anywhere}
.prose p,.prose ul,.prose ol{margin:0 0 var(--space-s)}
.prose ul,.prose ol{padding-left:1.3em}
.prose h4{font-size:var(--size-body);margin:var(--space-m) 0 var(--space-xs)}
input.filter{font:inherit;width:100%;max-width:520px;min-height:44px;padding:0 12px;margin:0 0 12px;box-sizing:border-box;
border:1px solid var(--border);border-radius:var(--radius);background:var(--bg);color:var(--fg)}
@media (prefers-reduced-motion:reduce){.drawer .scrim,.drawer-panel{transition:none}}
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
ol.rail{grid-template-columns:1fr}
.rail-stage,.rail-stage+.rail-stage{padding:var(--space-s) 0;border-left:0}
.rail-stage+.rail-stage{border-top:1px solid var(--border)}
.rail-stage+.rail-stage::before,.rail-stage+.rail-stage:nth-child(4n+1)::before{content:"↓";left:auto;right:0}
.stat,.stat+.stat{padding:10px 8px 10px 0;border-left:0}
dl.facts{grid-template-columns:1fr;gap:0}
dl.facts dd{margin-bottom:8px}
table.t{min-width:0}
table.t thead{display:none}
table.t tr{display:block;padding:10px 0;border-bottom:1px solid var(--border)}
table.t td{display:block;border:0;padding:2px 0;text-align:left}
table.t td[data-label]::before{content:attr(data-label) ": ";color:var(--muted);font-size:var(--size-label)}
table.t tr.wide{padding-top:0}
}
"""
