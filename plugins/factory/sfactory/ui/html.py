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


def strip(items: Iterable[tuple[str, str, str]]) -> str:
    """Headline figures in one strip, label above, figure in the serif, a short note under (never a card each)."""
    cells = "".join(f'<div class="stat"><div class="label">{e(label)}</div><div class="value">{figure}</div>'
                    f'<div class="note">{note}</div></div>' for label, figure, note in items)
    return f'<div class="stats">{cells}</div>'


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
        total = "<tfoot><tr>" + "".join(f'<td{" class=num" if c.num else ""}>{cell}</td>'
                                         for c, cell in zip(cols, foot)) + "</tr></tfoot>"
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
    (the last good value still shown). Never read and failing: the reason alone. `quiet`: a value in a table, whose
    section says once when it was read (as_of): only stale or failed values say anything."""
    src = f" from {e(source)}" if source else ""
    if age is None:
        return f'{mark("unknown", "Couldn’t read")} <span class="note">{e(error or "not read yet")}</span>'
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
    if age is None:
        return f'<p class="as-of">{mark("unknown", "Couldn’t read")} <span class="note">{e(source)}: {e(error or "not read yet")}</span></p>'
    when = fmt.ago(age)
    if error:
        return (f'<p class="as-of">{mark("unknown", "Not current")} <span class="note">read from {e(source)} {e(when)}; '
                f'the last try failed: {e(error)}</span></p>')
    if stale:
        return f'<p class="as-of">{mark("degraded", "Stale")} <span class="note">read from {e(source)} {e(when)}</span></p>'
    return f'<p class="as-of note">Read from {e(source)} {e(when)}.</p>'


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


# ---- the stylesheet ----------------------------------------------------------------------------------------------

CSS: str = tokens.css_vars() + """
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:var(--size-body)/1.5 var(--sans)}
a{color:var(--ink)}
code{font:var(--size-note) var(--mono);overflow-wrap:anywhere}
h1{font-family:var(--serif);font-size:var(--size-title);font-weight:600;margin:20px 0 8px;text-wrap:balance}
h2{font-size:17px;margin:0 0 8px;display:flex;flex-wrap:wrap;align-items:center;gap:8px}
h3{font-size:14px;margin:14px 0 4px}
.note{color:var(--muted);font-size:var(--size-note)}
.reading{white-space:normal}
.as-of{margin:-6px 0 12px}
.lede{font-family:var(--serif);font-size:var(--size-finding);line-height:1.45;max-width:62ch;margin:4px 0 18px;
text-wrap:pretty}
section.part{margin:var(--space-l) 0;padding-top:var(--space-m);border-top:1px solid var(--border)}
section.part:first-of-type{border-top:0;padding-top:0}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));border-top:1px solid var(--border);
border-bottom:1px solid var(--border);margin:0 0 var(--space-l)}
.stat{padding:12px 16px 12px 0}
.stat+.stat{padding-left:16px;border-left:1px solid var(--border)}
.stat .label{font-size:var(--size-label);color:var(--muted)}
.stat .value{font-family:var(--serif);font-size:var(--size-figure);font-variant-numeric:tabular-nums;line-height:1.2}
dl.facts{display:grid;grid-template-columns:max-content 1fr;gap:6px 16px;margin:0}
dl.facts dt{color:var(--muted);font-size:var(--size-note);padding-top:2px}
dl.facts dd{margin:0;min-width:0;overflow-wrap:anywhere}
.scroll{overflow-x:auto;margin-top:12px}
table{width:100%;border-collapse:collapse;font-size:14px}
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
details.sub>summary .sub-title{font-weight:600;font-size:14px}
details.sub>summary .sub-title::before{content:"▸";display:inline-block;width:1.1em;color:var(--muted)}
details.sub[open]>summary .sub-title::before{content:"▾"}
details.sub>summary .sub-fact{font-size:var(--size-note);color:var(--muted);text-align:right;overflow-wrap:anywhere}
details.sub>.sub-body{padding:0 0 14px 1.1em;font-size:14px}
.actions{display:flex;flex-wrap:wrap;align-items:flex-end;gap:10px 14px;margin-top:12px}
.empty{color:var(--muted);font-size:14px}
""" + status.MARK_CSS + """
@media (max-width:640px){
.stats{grid-template-columns:1fr 1fr}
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
