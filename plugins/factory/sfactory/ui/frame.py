"""The app's frame and a page's head (docs/designs/design-system.md, "The frame" and "Navigation"): the sidebar in its
sections, the top bar (at the bottom on a narrow screen), the content at full width, and the title line with what acts
on the page. The app says what is in them. No colour or size of its own: tokens through `FRAME_CSS`, which an app serves
after `html.CSS`."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .html import e, menu

# 24×24, stroke-drawn, as sfactory/status.py's: decorative beside the item's word
ICONS = {
    "overview": '<path d="M3 3h8v8H3ZM13 3h8v5h-8ZM13 12h8v9h-8ZM3 15h8v6H3Z"/>',
    "inbox": '<path d="M3 13h5l2 3h4l2-3h5"/><path d="M5 5h14l2 8v6H3v-6Z"/>',
    "backlog": '<path d="M8 6h13M8 12h13M8 18h13M3 6h1M3 12h1M3 18h1"/>',
    "runs": '<circle cx="12" cy="12" r="9"/><path d="m10 8 6 4-6 4Z"/>',
    "project": '<path d="M3 6h6l2 2h10v11H3Z"/>',
    "projects": '<path d="M3 8h5l2 2h8v9H3ZM7 5h5l2 2h7v8"/>',
    "ci": '<path d="m4 12 5 5L20 6"/>',
    "production": '<path d="M4 4h16v6H4ZM4 14h16v6H4ZM7 7h1M7 17h1"/>',
    "flows": '<path d="M4 4h6v5H4ZM14 15h6v5h-6Z"/><path d="M7 9v8h7"/>',
    "costs": '<path d="M12 3v18M17 7H9.5a2.5 2.5 0 0 0 0 5h5a2.5 2.5 0 0 1 0 5H6"/>',
    "system": ('<circle cx="12" cy="12" r="3"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4M5 5l3 3M16 16l3 3M19 5l-3 3'
               'M8 16l-3 3"/>'),
    "menu": '<path d="M4 6h16M4 12h16M4 18h16"/>',
}


def icon(name: str) -> str:
    return f'<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">{ICONS[name]}</svg>'


@dataclass(frozen=True)
class NavItem:
    href: str
    label: str
    icon: str  # a key of ICONS
    count: int = 0  # how many wait for the reader there; 0 shows nothing


@dataclass(frozen=True)
class NavSection:
    items: Sequence[NavItem]
    label: str = ""  # its heading; "" for none


def _item(x: NavItem, here: str) -> str:
    current = ' aria-current="page"' if x.href == here else ""
    count = f' <span class="count">{x.count:,}<span class="sr"> waiting</span></span>' if x.count else ""
    return f'<a href="{e(x.href)}"{current}>{icon(x.icon)}<span>{e(x.label)}</span>{count}</a>'


def frame(brand: str, sections: Sequence[NavSection], here: str, main: str, status: str = "") -> str:
    """The app's body: the sidebar (behind a Menu button on a narrow screen, a popover: no script), the top bar with
    `status` (HTML: only what is true on every page) and the page. `here`: the address of the item in use."""
    nav = ""
    for section in sections:
        head = f'<p class="side-head">{e(section.label)}</p>' if section.label else ""
        nav += head + "".join(_item(x, here) for x in section.items)
    return (f'<div class="app"><nav class="side" id="side" popover aria-label="Main">'
            f'<a class="brand" href="/">{e(brand)}</a>{nav}</nav>'
            f'<header class="top"><button type="button" class="navbtn quiet" popovertarget="side">'
            f'{icon("menu")} Menu</button><div class="top-right">{status}</div></header>'
            f'<main class="wrap">{main}</main></div>')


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


FRAME_CSS = """
.app{display:grid;grid-template-columns:var(--side-width) minmax(0,1fr);grid-template-rows:var(--top-height) 1fr;
min-height:100vh}
nav.side[popover]{display:flex;flex-direction:column;gap:1px;grid-column:1;grid-row:1/3;position:sticky;
inset:auto;top:0;align-self:start;width:auto;height:100vh;margin:0;overflow-y:auto;padding:var(--space-s);border:0;
border-right:1px solid var(--border);background:var(--card);color:var(--fg)}
nav.side a{display:flex;flex:none;align-items:center;gap:var(--space-s);min-height:var(--control);
padding:0 var(--space-s);border-radius:var(--radius);color:var(--fg);text-decoration:none}
nav.side a:hover{background:var(--track)}
nav.side a[aria-current=page]{background:var(--pill-info);color:var(--ink);font-weight:600}
nav.side a.brand{font-weight:600;margin-bottom:var(--space-s)}
nav.side a .count{margin-left:auto}
p.side-head{margin:var(--space-m) var(--space-s) var(--space-xs);font-size:var(--size-label);font-weight:600;
color:var(--muted)}
svg.icon{width:16px;height:16px;flex:none;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;
stroke-linejoin:round}
header.top{grid-column:2;grid-row:1;display:flex;align-items:center;gap:var(--space-s);padding:0 var(--space-l);
border-bottom:1px solid var(--border);background:var(--card);min-width:0}
.top-right{flex-wrap:wrap}
main.wrap{grid-column:2;grid-row:2;min-width:0}
.top-right{margin-left:auto;display:flex;align-items:center;gap:var(--space-m)}
.top-right a{display:inline-flex;align-items:center;min-height:var(--control);text-decoration:none}
.navbtn{display:none}
.back{display:inline-flex;align-items:center;min-height:var(--control);font-size:var(--size-label)}
.page-head{position:relative;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s) var(--space-m);
margin:0 0 var(--space-m)}
.page-head h1{margin:0}
.page-head>a,.head-read a{display:inline-flex;align-items:center;min-height:var(--control)}
.head-read{display:inline-flex;align-items:center;gap:var(--space-s);font-size:var(--size-note);color:var(--muted)}
.head-actions{margin-left:auto;display:flex;flex-wrap:wrap;gap:var(--space-s)}
.head-meta{flex:1 1 100%;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-xs) var(--space-s);margin:0;
color:var(--muted);font-size:var(--size-note)}
@media (max-width:900px){
.app{grid-template-columns:minmax(0,1fr);grid-template-rows:1fr minmax(var(--top-height),auto)}
nav.side[popover]:not(:popover-open){display:none}
nav.side[popover]:popover-open{position:fixed;inset:0 auto 0 0;width:min(280px,85vw);height:100%;
box-shadow:0 8px 24px var(--shadow)}
nav.side a{min-height:var(--tap)}
.navbtn{display:inline-flex}
header.top{grid-column:1;grid-row:2;position:sticky;bottom:0;z-index:20;padding:0 var(--space-s);border-bottom:0;
border-top:1px solid var(--border)}
main.wrap{grid-column:1;grid-row:1}
}
@media (max-width:640px){.wrap{padding:var(--space-s) var(--space-m)}
.top-right{gap:0 var(--space-s)}
.top-right .fine{display:none}}
"""
