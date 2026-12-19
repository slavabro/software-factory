# #398: Flows page follow-ups, and a compact list toolbar as a design-system component

**Design:** reviewed

## Description

The Flows page spends a third of its first screen on rows of filter chips and toggles, and the review of its last change
left three major and ten minor defects unfixed (the CLI shows no figures, the table's search hides rows for no visible
reason, "Spend is being read" never updates). This change adds one list toolbar to the design system (search, Filter
menu, Group, Sort, view toggle, removable filter tags), driven by a registry of filter dimensions, puts the Flows page
on it with compact cards and rows, and fixes all thirteen findings.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/ui/listview.py` | Create | The list's model: `Choice`, `Facet`, `Spec` (the registry), `State` (parse the query, URLs, matching, counts). No HTML |
| 2 | `plugins/factory/sfactory/ui/html.py` | Modify | `toolbar`; `groups`; `choice` without its visible label; `TOOLBAR_CSS`; hidden table rows stay hidden on a phone; `JS` closes menus, narrows groups; compact `flow_cards`; `_head` arrow by direction |
| 3 | `plugins/factory/sfactory/ui/tokens.py` | Modify | `SIZES["input"]` = `16px`, a text box's size on a phone |
| 4 | `engine/engine/factory.py` | Modify | Export `sfactory.ui.listview` as `ui_list` |
| 5 | `engine/engine/desk/flows_pages.py` | Modify | The Flows registry (`flows_list`), the toolbar, the live region, shorter lede, one start-kind rule, table rows name their projects and calls, failed-read words |
| 6 | `engine/engine/desk/pages.py` | Modify | `SCRIPT`'s live refresh: keeps closed disclosures closed, follows the new refresh interval, announces `factory:updated` |
| 7 | `engine/engine/ops.py` | Modify | `flows_figures`: one project's failure marks that project `unread`, never fails the reading |
| 8 | `plugins/factory/sfactory/flow.py` | Modify | `usage_of(skills=)`: takes the stage skills a caller worked out already, so one project's failure is caught where it happens and nothing is planned twice |
| 9 | `engine/engine/readings.py` | Modify | `Kept.ask` does not wait for a first read, also after a failed one |
| 10 | `engine/engine/cli.py` | Modify | `get`/`do` use `Readings(background=False)`: the CLI waits for what it shows |
| 11 | `engine/engine/api.py` | Modify | `READS["flows"]` description names the figures fields; `_flows` docstring |
| 12 | `tests/test_listview.py` | Create | Contract tests of the model and the toolbar |
| 13 | `tests/test_flow.py` | Modify | `usage_of` uses the skills it is given |
| 14 | `tests/test_page_scripts.py` | Create | The toolbar's and the live refresh's scripts, run by node over a stub page |
| 15 | `tests/isolation.py` | Modify | `need_node`, moved here so both script tests share it |
| 16 | `tests/test_reports.py` | Modify | Takes `need_node` from `tests/isolation.py` |
| 17 | `tests/test_design_system.py` | Modify | No page writes its own toolbar or group markup, or takes up the old chips; `TOOLBAR_CSS` parses; phone rules; arrow |
| 18 | `engine/tests/test_flows_desk.py` | Modify | Updated to the toolbar; tests for findings 1-6, 8, 11-13 |
| 19 | `engine/tests/test_readings.py` | Modify | `ask` after a failed read does not wait |
| 20 | `engine/tests/test_desk_links.py` | Modify | The crawl reads every filter combination and every presentation |
| 21 | `docs/designs/design-system.md` | Modify | The toolbar pattern, its registry, the research behind it |
| 22 | `docs/designs/desk.md` | Modify | The Flows page's paragraph says toolbar, not chips |

## Technical Design

### What was learned, and what is taken

| Source | What it does | Taken | Left |
|---|---|---|---|
| [Linear display options](https://linear.app/docs/display-options) | Filtering (which rows) is separate from display (grouping, ordering, list or board), each behind one button; the view's state is kept | Filter menu apart from Group and Sort; a segmented view toggle | Per-field show/hide, keyboard shortcuts |
| [GitHub issues](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/filtering-and-searching-issues-and-pull-requests), [saved views](https://github.blog/changelog/2025-05-15-saved-views-on-the-issues-dashboard/) | One bar: search plus dropdown filters and sort above the list; a view is a saved query | One toolbar row; the address is the saved view (bookmarkable) | Named saved views (needs stored state) |
| [eBay filtering patterns](https://playbook.ebay.com/design-system/patterns/filtering-patterns) | Each choice applies at once; each active filter is removable alone; "Clear all" | Removable tags, Clear all, apply on click | An Apply button |
| [Volvo chips guidance](https://designsystem.volvocars.com/web/components/chips/usage/) | A wall of chips does not scale; long value sets need a list with search | Chips replaced by a menu; a find box above 8 values; long dimensions folded | |
| [SAP Fiori](https://www.sap.com/design-system/fiori-design-android/v26-4/components/filter-feedback-bar/usage) | A feedback bar shows what is filtered | The tag row with "7 of 16 flows" | |
| [Grafana lists of objects](https://grafana.com/developers/saga/templates/lists-of-objects/) | Controls above a list stay short | The toolbar is one row at desk width; at 390 px two with the default choices, three with the longest names | A density switch: the one density is the compact one |

### Architecture

```
Flows page ── flows_list(view) ──► ui_list.Spec (registry: facets, views, groups, sorts)
query args ──────────────────────► ui_list.State.read ──► shown items, counts, URLs
                                         │
                                  ui.toolbar(state, items) ──► HTML (details + links; no script needed)
                                  ui.JS (enhancement): text search, Esc, click outside, hide empty groups
live region "flows-list" (figures, groups) ◄── desk.js re-reads ──► fires factory:updated ──► search re-applied
```

The toolbar sits outside the live region (an open menu or typed search is never replaced); only the figures' part of the
page is live.

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Approach | A pure registry model plus one renderer (over restyling the chips, or a client-side widget) | Scales by data; works without script; other lists reuse it |
| Menus | `<details name="toolbar">` with links | No script; one open at a time; no anchor positioning needed; the CSP allows nothing inline |
| Filter semantics | One value per dimension, as the URLs have today | Keeps every existing link; multi-select is an open question |
| Counts | Each value counted under the other dimensions' choices | A count then says what a click gives |
| Grouped list | `ui.groups` writes the group sections and the no-match line | The search script and the markup it needs have one owner; the next page copies nothing |
| Long dimensions | A dimension with more than 8 values is folded and has a find box | 80 departments and 20 projects stay reachable |
| Values with no item | Hidden unless chosen | No dead ends |
| Phone text boxes | 16px at ≤640 px, by a new token `--size-input` | iPhone Safari zooms the page on a smaller box |
| Phone menus | The panel spans the toolbar (`details` not positioned at ≤640 px) | No sideways scroll, no collision script |
| Lede | "16 flows: 5 attached to no project." ("No flows yet." when there are none, and no list controls) The library breakdown and the method go in a note | The lede is the one finding; finding 6 |
| Table search (finding 2) | Each row shows its projects and calls under the name; "All 3 projects" also carries each project's name (`data-search`), in rows and cards | Searching a project finds every flow it has |
| Counts while searching | The toolbar says "2 match the search" beside the box | The tag row's "7 of 16 flows" and the group facts count the filters, not the typed text |
| "Only started by another flow" (finding 8) | Removed; a flow with no trigger is "by hand" through one helper | Validation forbids such a flow |
| `ask` after a failure | Never waits for a first read or after a failed one (fixed in `Kept`, for every reader); a key expired by a change is still read again first, so a person sees what they just did | A failed figures read would otherwise block the page and each live refresh |

### The thirteen findings

| Finding | Fix | Proof (test number) |
|---|---|---|
| 1 CLI no figures | `Readings(background=False)` in `cmd_table` | 9 |
| 2 table search | `about` line in the first cell; `data-search` names every project | 12, 21 |
| 3 never updates | live region `flows-list`, every 5 s while being read | 13, 22 |
| 4 one project fails all | per-project `try` in `flows_figures` | 14 |
| 5 failed says "being read" | `figures_words(..., failed=True)` | 15 |
| 6 method in lede | `<p class="note">` after the lede | 16 |
| 7 arrow | `↑` or `↓` from `Col.sort` | 6 |
| 8 "called" group | removed, `start_triggers` | 17 |
| 9 description | updated text | 9 |
| 10 unused `total` | parameter removed | mypy |
| 11 warm-up untested | new test | 18 |
| 12 sort unknowns | uncounted and unread flows in the sort test | 19 |
| 13 clock, crawl | `now=` in tests; new crawl keys | 14, 20 |

### Code Examples

```python
# plugins/factory/sfactory/ui/listview.py  (new file, in full)
"""A list's narrowing and presentation as data (docs/designs/design-system.md, "Narrowing, grouping and sorting a
list"): a page declares its `Spec` once (the registry of filter dimensions, views, groupings and sorts); `State` reads
the query, says which items show, how many each choice would give, and every choice's address. No HTML: `ui.toolbar`
draws it. A new filter dimension is one more `Facet`.

Each dimension takes one value at a time. A choice equal to its default (the first of its list) stays out of the
address."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Generic, TypeVar
from urllib.parse import urlencode

T = TypeVar("T")
RESERVED = ("view", "group", "sort")


@dataclass(frozen=True)
class Choice:
    key: str
    label: str
    direction: str = ""  # a sort's: "ascending" or "descending"


@dataclass(frozen=True)
class Facet(Generic[T]):
    """One filter dimension: its query key, its name, every value it can take (in menu order) and an item's values."""
    key: str
    label: str
    values: Sequence[Choice]
    of: Callable[[T], Collection[str]]

    def word(self, value: str) -> str:
        return next((v.label for v in self.values if v.key == value), value)


@dataclass(frozen=True)
class Spec(Generic[T]):
    path: str
    facets: Sequence[Facet[T]] = ()
    views: Sequence[Choice] = ()  # each list's first choice is its default
    groups: Sequence[Choice] = ()
    sorts: Sequence[Choice] = ()

    def __post_init__(self) -> None:
        keys = [f.key for f in self.facets]
        if len(set(keys)) != len(keys) or set(keys) & set(RESERVED):
            raise ValueError(f"a list's filter keys are each their own and none of {', '.join(RESERVED)}: {keys}")

    def defaults(self) -> dict[str, str]:
        return {name: choices[0].key for name, choices in zip(RESERVED, (self.views, self.groups, self.sorts))
                if choices}


def _pick(choices: Sequence[Choice], value: str) -> str:
    if any(c.key == value for c in choices):
        return value
    return choices[0].key if choices else ""


@dataclass(frozen=True)
class State(Generic[T]):
    spec: Spec[T]
    view: str
    group: str
    sort: str
    chosen: Mapping[str, str]  # facet key → the value in use; a value no item has matches nothing

    @classmethod
    def read(cls, spec: Spec[T], args: Mapping[str, str]) -> State[T]:
        return cls(spec, _pick(spec.views, args.get("view", "")), _pick(spec.groups, args.get("group", "")),
                   _pick(spec.sorts, args.get("sort", "")),
                   {f.key: args[f.key] for f in spec.facets if args.get(f.key)})

    def url(self, **change: str) -> str:
        """The list's address with `change` applied ("" removes a filter)."""
        keys = [*RESERVED, *(f.key for f in self.spec.facets)]
        if unknown := set(change) - set(keys):
            raise KeyError(f"not a choice of this list: {', '.join(sorted(unknown))}")
        now = {"view": self.view, "group": self.group, "sort": self.sort, **self.chosen, **change}
        default = self.spec.defaults()
        kept = [(k, now[k]) for k in keys if now.get(k) and now[k] != default.get(k)]
        return self.spec.path + (f"?{urlencode(kept)}" if kept else "")

    def cleared_url(self) -> str:
        return self.url(**{f.key: "" for f in self.spec.facets})

    def shown(self, items: Sequence[T], skip: str = "") -> list[T]:
        """The items every chosen filter keeps (`skip`: leave that dimension's out)."""
        wanted = [(f, self.chosen[f.key]) for f in self.spec.facets if f.key != skip and self.chosen.get(f.key)]
        return [x for x in items if all(value in f.of(x) for f, value in wanted)]

    def counts(self, facet: Facet[T], items: Sequence[T]) -> Counter[str]:
        """How many items each of `facet`'s values would show, under the other dimensions' choices."""
        return Counter(v for x in self.shown(items, skip=facet.key) for v in set(facet.of(x)))

    def active(self) -> list[tuple[Facet[T], str]]:
        return [(f, self.chosen[f.key]) for f in self.spec.facets if self.chosen.get(f.key)]
```

```python
# plugins/factory/sfactory/ui/html.py  (the import line becomes this)
from . import flowgraph, fmt, listview, tokens
```

```python
# plugins/factory/sfactory/ui/html.py  (replaces `choice`, and adds the toolbar after it)
def choice(label: str, options: Sequence[tuple[str, str, bool]]) -> str:
    """One of a few ways to see the same list: links, each (name, where, is the one in use). CSS: `nav.choice a` is
    `min-height: var(--tap)`; the one in use is marked by weight and an underline border, not by fill colour alone.
    The names say it all: `label` is for a screen reader."""
    return (f'<nav class="choice" aria-label="{e(label)}">' + "".join(
        f'<a href="{e(href)}"{" aria-current=" + chr(34) + "true" + chr(34) if on else ""}>{e(name)}</a>'
        for name, href, on in options) + "</nav>")


ARROWS = {"ascending": "↑", "descending": "↓"}
FACET_FOLD = 8  # a dimension with more values than this is folded, and gets a box to find one


def _option(name: str, href: str, on: bool, count: int | None = None) -> str:
    here = ' aria-current="true"' if on else ""
    n = "" if count is None else f'<span class="note">{count:,}</span>'
    return (f'<li><a href="{e(href)}"{here}><span class="tick" aria-hidden="true">{"✓" if on else ""}</span>'
            f"{e(name)}{n}</a></li>")


def _menu(summary: str, body: str) -> str:
    return (f'<details class="menu" name="toolbar"><summary>{summary}</summary>'
            f'<div class="menu-panel">{body}</div></details>')


def _facet(state: listview.State[T], facet: listview.Facet[T], items: Sequence[T]) -> str:
    counts = state.counts(facet, items)
    chosen = state.chosen.get(facet.key, "")
    found = [v for v in facet.values if counts.get(v.key) or v.key == chosen]
    if not found:
        return ""
    options_ = _option("All", state.url(**{facet.key: ""}), not chosen, len(state.shown(items, skip=facet.key)))
    options_ += "".join(_option(v.label, state.url(**{facet.key: v.key}), v.key == chosen, counts.get(v.key, 0))
                        for v in found)
    long = len(found) > FACET_FOLD
    find = (f'<input type="search" class="filter" data-filter="[data-facet={e(facet.key)}] li" placeholder="Find" '
            f'aria-label="Find in {e(facet.label)}" hidden>' if long else "")
    return (f'<details class="menu-facet" data-facet="{e(facet.key)}"{"" if long else " open"}><summary>'
            f'{e(facet.label)}: <span class="note">{e(facet.word(chosen)) if chosen else "All"}</span></summary>{find}<ul>{options_}</ul></details>')


def toolbar(state: listview.State[T], items: Sequence[T], noun: str, rows: str = "", search: str = "") -> str:
    """The one row above a list: Filter, Group, Sort, a text search and the view toggle, then each active filter as a
    tag that removes it. Every choice is a link and the menus are disclosures, so it works without script; `JS` adds
    the text search over `rows` (a selector; `search` says what it reads), Esc and click-outside. A control with
    nothing to choose is left out. `noun`: what is listed ("flow")."""
    spec = state.spec
    parts = ""
    if facets := "".join(_facet(state, f, items) for f in spec.facets):
        n = len(state.active())
        parts += _menu("Filter" + (f' <strong>{n}</strong>' if n else ""), facets)
    for word, key, choices, current in (("Group", "group", spec.groups, state.group),
                                        ("Sort", "sort", spec.sorts, state.sort)):
        if len(choices) < 2:
            continue
        used = next(c for c in choices if c.key == current)
        arrow = f" {ARROWS[used.direction]}" if used.direction else ""
        parts += _menu(f"{word}: <strong>{e(used.label)}{arrow}</strong>",
                       "<ul>" + "".join(_option(c.label, state.url(**{key: c.key}), c.key == current)
                                        for c in choices) + "</ul>")
    if rows:
        parts += (f'<input type="search" class="filter" data-filter="{e(rows)}" data-groups placeholder="{e(search)}" '
                  f'aria-label="{e(search)}" hidden>'
                  '<span class="note" data-found role="status"></span>')
    if len(spec.views) > 1:
        parts += choice("View", [(v.label, state.url(view=v.key), v.key == state.view) for v in spec.views])
    out = f'<div class="toolbar">{parts}</div>'
    active = state.active()
    if not active:
        return out
    tags = "".join(
        f'<li><a href="{e(state.url(**{f.key: ""}))}" aria-label="Remove filter {e(f.label)}: {e(f.word(v))}">'
        f'{e(f.label)}: {e(f.word(v))} <span aria-hidden="true">✕</span></a></li>' for f, v in active)
    if len(active) > 1:
        tags += f'<li><a href="{e(state.cleared_url())}">Clear all</a></li>'
    tags += f'<li class="note">{len(state.shown(items)):,} of {e(fmt.plural(len(items), noun))}</li>'
    return out + f'<ul class="active-filters" aria-label="Active filters">{tags}</ul>'


@dataclass(frozen=True)
class Group:
    """One section of a grouped list. `body` and `fact` are HTML; `title` is escaped here."""
    anchor: str
    title: str
    fact: str
    body: str


def groups(found: Sequence[Group], nomatch: str) -> str:
    """The list under a `toolbar`: each group a section, open; the toolbar's text search hides a group with nothing
    left in it, and says `nomatch` when nothing is left at all."""
    return "".join(f'<div id="{e(g.anchor)}" data-group>{details(g.title, g.body, g.fact, open_=True)}</div>'
                   for g in found) + f'<p class="empty" data-nomatch hidden>{e(nomatch)}</p>'
```

`T` is declared near `e`: `T = TypeVar("T")`, with `from typing import TypeVar` among the imports.

```python
# plugins/factory/sfactory/ui/html.py  (replaces `_head`)
def _head(col: Col) -> str:
    """A column's heading: its label, a link when it sorts the list, and the sort in use said in words and an arrow."""
    word = e(col.label) + (f" {ARROWS[col.sort]}" if col.sort else "")
    sort = f' aria-sort="{e(col.sort)}"' if col.sort else ""
    return f'<th{" class=num" if col.num else ""}{sort}>' + (f'<a href="{e(col.href)}">{word}</a>' if col.href
                                                              else word) + "</th>"
```

```python
# plugins/factory/sfactory/ui/html.py  (replaces `flow_cards`; `FlowCard` is unchanged)
def flow_cards(cards: Sequence[FlowCard]) -> str:
    items = "".join(
        f'<li class="flow-card"><span class="flow-card-head"><a class="flow-card-title" href="{e(c.href)}">'
        f'{e(c.title)}</a> <span class="note">{e(c.ident)}</span></span>{flowline(c.kinds)}'
        + "".join(f'<span class="flow-card-line">{line}</span>' for line in c.lines) + "</li>" for c in cards)
    return f'<ul class="flow-cards">{items}</ul>'
```

```css
/* plugins/factory/sfactory/ui/html.py, FLOW_CSS: these two rules replace .flow-card and .flow-card-title */
.flow-card{display:flex;flex-direction:column;gap:2px;padding:var(--space-s) var(--space-m);border:1px solid var(--border);
border-radius:var(--radius);background:var(--card);position:relative;min-width:0}
.flow-card-title{font-weight:600}
```

In `CSS`'s `@media (max-width:640px)` block, directly after the `table.t tr{display:block;...}` rule, add
`table.t tr[hidden]{display:none}` (without it the text search hides nothing in a phone's table).

```python
# plugins/factory/sfactory/ui/html.py  (after FLOW_CSS's `CSS += FLOW_CSS`)
TOOLBAR_CSS = """
.toolbar{position:relative;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s);margin:0 0 var(--space-s)}
details.menu{position:relative}
details.menu>summary{list-style:none;cursor:pointer;display:inline-flex;align-items:center;gap:var(--space-xs);
min-height:var(--tap);padding:0 var(--space-s);border:1px solid var(--border);border-radius:var(--radius);
font-size:var(--size-note);white-space:nowrap}
details.menu>summary::-webkit-details-marker{display:none}
details.menu>summary::after{content:"▾";color:var(--muted)}
details.menu[open]>summary{border-color:var(--ink)}
.menu-panel{position:absolute;top:100%;left:0;z-index:40;width:280px;max-height:min(60vh,420px);overflow-y:auto;
margin-top:var(--space-xs);padding:var(--space-xs);background:var(--card);border:1px solid var(--border);
border-radius:var(--radius);box-shadow:0 8px 24px var(--shadow)}
.menu-panel ul{list-style:none;margin:0;padding:0}
.menu-panel li[hidden]{display:none}
.menu-panel a{display:flex;align-items:center;gap:var(--space-xs);min-height:var(--tap);padding:0 var(--space-xs);
text-decoration:none;color:var(--fg);overflow-wrap:anywhere}
.menu-panel a:hover,.menu-panel a:focus-visible{background:var(--track)}
.menu-panel a[aria-current]{font-weight:600}
.menu-panel a .note{margin-left:auto}
.tick{display:inline-block;width:1.2em;flex:none}
details.menu-facet>summary{cursor:pointer;display:flex;align-items:center;gap:var(--space-xs);min-height:var(--tap);
padding:0 var(--space-xs);font-size:var(--size-note);font-weight:600}
details.menu-facet>summary::before{content:"▸";color:var(--muted)}
details.menu-facet[open]>summary::before{content:"▾"}
.toolbar input.filter{flex:1 1 160px;width:auto;max-width:360px;margin:0}
.toolbar>nav.choice{margin:0 0 0 auto}
.menu-panel input.filter{width:100%}
ul.active-filters{list-style:none;margin:0 0 var(--space-s);padding:0;display:flex;flex-wrap:wrap;align-items:center;
gap:var(--space-s);font-size:var(--size-note)}
ul.active-filters a{display:inline-flex;align-items:center;gap:var(--space-xs);min-height:var(--tap);
padding:0 var(--space-s);border:1px solid var(--border);border-radius:var(--radius);text-decoration:none}
.row-about{display:block}
@media (max-width:640px){details.menu{position:static}.menu-panel{right:0;width:auto}
input.filter{font-size:var(--size-input)}}
"""
CSS += TOOLBAR_CSS
```

```js
// plugins/factory/sfactory/ui/html.py, JS: this goes first inside the existing keydown listener
  const menu = ev.key === "Escape" && document.querySelector("details.menu[open]");
  if (menu) { ev.preventDefault(); menu.open = false; menu.querySelector("summary").focus(); return; }
```

```js
// plugins/factory/sfactory/ui/html.py, JS: replaces the `document.querySelectorAll("input.filter[data-filter]")` block
document.addEventListener("click", (ev) => {
  document.querySelectorAll("details.menu[open]").forEach((m) => { if (!m.contains(ev.target)) m.open = false; });
});
// text search: hides what doesn't match (data-search: words an item is also found by); with data-groups, a group with nothing left goes too,
// and the list says how many match
const narrow = (box) => {
  const words = box.value.toLowerCase().split(/\s+/).filter(Boolean);
  const found = [...document.querySelectorAll(box.dataset.filter)];
  found.forEach((el) => {
    const more = [...el.querySelectorAll("[data-search]")].map((s) => s.dataset.search);
    const text = [el.textContent, el.title || "", ...more].join(" ").toLowerCase();
    el.hidden = !words.every((w) => text.includes(w)) && !el.querySelector("input:checked");
  });
  if (!box.hasAttribute("data-groups")) return;
  document.querySelectorAll("[data-group]").forEach((g) => {
    g.hidden = [...g.querySelectorAll(box.dataset.filter)].every((el) => el.hidden);
  });
  document.querySelectorAll("[data-nomatch]").forEach((p) => { p.hidden = !found.length || found.some((el) => !el.hidden); });
  const left = found.filter((el) => !el.hidden).length;
  const said = box.parentElement.querySelector("[data-found]");
  said.textContent = words.length ? `${left} match${left === 1 ? "es" : ""} the search` : "";
};
const searches = () => document.querySelectorAll("input.filter[data-filter]");
searches().forEach((box) => { box.hidden = false; });
document.addEventListener("input", (ev) => {
  if (ev.target instanceof HTMLInputElement && ev.target.matches("input.filter[data-filter]")) narrow(ev.target);
});
document.addEventListener("factory:updated", () => searches().forEach((box) => {
  box.hidden = false;
  if (box.value) narrow(box);
}));
```

```js
// engine/engine/desk/pages.py, SCRIPT: replaces the whole live-regions block (the comment and the IIFE)
// live regions (ui.live): read-only parts of a page, read again while the page is visible; each region's new HTML is
// put in place. A region holding the focus is left alone (and the page is asked for again next time, not as
// unchanged); disclosures stay open or closed by their summary; each region's new interval applies, and
// "factory:updated" tells the other scripts. One refresh at a time; it backs off when the Desk doesn't answer.
(() => {
  const regions = () => [...document.querySelectorAll("[data-live]")];
  if (!regions().length) return;
  const interval = () => Math.max(5, Math.min(...regions().map((r) => +r.dataset.every || 60))) * 1000;
  let wait = interval(), tag = null, timer = 0, busy = false;
  const schedule = (ms) => { clearTimeout(timer); timer = setTimeout(tick, ms); };
  const tick = async () => {
    if (busy) return;
    if (document.hidden) { schedule(interval()); return; }
    busy = true;
    try {
      const res = await fetch(location.href, {credentials: "same-origin", headers: tag ? {"If-None-Match": tag} : {}});
      if (res.status === 200) {
        const fresh = new DOMParser().parseFromString(await res.text(), "text/html");
        let all = true;
        for (const region of regions()) {
          const next = fresh.getElementById(region.id);
          if (!next) continue;
          if (region.contains(document.activeElement)) { all = false; continue; }
          const was = new Map([...region.querySelectorAll("details > summary")].map((s) => [s.textContent, s.parentElement.open]));
          region.innerHTML = next.innerHTML;
          region.dataset.every = next.dataset.every;
          region.querySelectorAll("details > summary").forEach((s) => {
            if (was.has(s.textContent)) s.parentElement.open = was.get(s.textContent);
          });
        }
        tag = all ? res.headers.get("ETag") : null;
        document.dispatchEvent(new Event("factory:updated"));
      }
      wait = res.ok || res.status === 304 ? interval() : Math.min(wait * 2, 600000);
    } catch { wait = Math.min(wait * 2, 600000); }
    busy = false;
    schedule(wait);
  };
  schedule(wait);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) schedule(0); });
})();
```

```python
# engine/engine/factory.py  (beside the other ui import; add "ui_list" to __all__)
from sfactory.ui import listview as ui_list  # noqa: E402
```

```python
# engine/engine/desk/flows_pages.py  (imports; `Any` is from `typing`)
from typing import Any

from engine import ops, readings
from engine.factory import flow, flowlib, sdlc, ui, ui_fmt, ui_list
```

```python
# engine/engine/desk/flows_pages.py  (replaces VIEWS, GROUPS, SORTS, WINDOW, `flows_url` and `group_of`;
# HOW, NONE and STARTS stay as they are)
VIEWS = (ui_list.Choice("cards", "Cards"), ui_list.Choice("table", "Table"))
GROUPS = (ui_list.Choice("department", "Department"), ui_list.Choice("starts", "What starts it"),
          ui_list.Choice("from", "Who has it"))
SORTS = (ui_list.Choice("name", "Name", "ascending"), ui_list.Choice("runs", "Runs", "descending"),
         ui_list.Choice("tokens", "Tokens", "descending"), ui_list.Choice("cost", "Cost", "descending"),
         ui_list.Choice("avg", "Average cost", "descending"))
WINDOW = ("Runs and spend over the last {days} days. Cost is at API list rates: plan usage, not a bill, except where "
          "billed is named. A turn two flows share counts in each. An average is the total ÷ runs.")
BEING_READ_SECONDS = 5  # how often the page asks again while the first read is under way


def flows_list(view: ops.FlowsView) -> ui_list.Spec[flowlib.Entry]:
    """The Flows list's registry: a new filter is one more `Facet` here."""
    known = dict(view.departments)
    departments = [ui_list.Choice(d, name) for d, name in view.departments] + [ui_list.Choice("none", NONE)]
    projects = [ui_list.Choice(p, project_label(p)) for p in view.projects]
    return ui_list.Spec("/flows", facets=(
        ui_list.Facet("department", "Department", departments,
                      lambda x: (x.department if x.department in known else "none",)),
        ui_list.Facet("project", "Project", projects, lambda x: tuple(u.project for u in x.uses)),
    ), views=VIEWS, groups=GROUPS, sorts=SORTS)


def start_triggers(entry: flowlib.Entry) -> tuple[dict[str, Any], ...]:
    """What starts a flow; one that names nothing is started by hand. The group and the words both read this."""
    return tuple(entry.triggers) or ({"manual": True},)


def group_of(entry: flowlib.Entry, how: str, names: dict[str, str]) -> tuple[int, str, str]:
    """(order, id, title) of the group a flow sits in under `how`."""
    if how == "starts":  # the kinds are sdlc.TRIGGER_KINDS'; only their headings are the page's
        kinds = {k for t in start_triggers(entry) for k in sdlc.TRIGGER_KINDS if k in t}
        first, kind = next((i, k) for i, k in enumerate(sdlc.TRIGGER_KINDS) if k in kinds)
        return first, kind, STARTS[kind]
    if how == "from":
        if entry.home:
            return 4, f"own-{entry.home}", f"{project_label(entry.home)}’s own"
        if entry.everywhere:
            return 0, "all", "Every project"
        return (1, "some", "Library: some projects") if entry.uses else (2, "none", "Library: no project")
    order = list(names)  # the org's departments in its order, "No department" last
    found = order.index(entry.department) if entry.department in names else len(order)
    return found, entry.department if entry.department in names else "none", names.get(entry.department, NONE)
```

`starts_words` keeps its body with two changes: it loops over `start_triggers(entry)`, and ends with
`return ", ".join(dict.fromkeys(words))`.

```python
# engine/engine/desk/flows_pages.py  (replaces `figures_words` and `figures_table`)
def figures_words(f: flow.Figures | None, window: int, failed: bool = False) -> str:
    """The card's line: what decides, in words; plain text, the caller escapes."""
    if f is None:
        return "Spend could not be read" if failed else "Spend is being read"
    if f.uncounted:
        return "Not counted"
    part_ = f" ({', '.join(map(project_label, f.missing))} not counted)" if f.missing else ""
    if not f.runs:
        return f"No runs in {window} days{part_}"
    billed = f" · {ui_fmt.usd(f.billed)} billed" if f.billed else ""  # as the flow page names it
    return f"{plural(f.runs, 'run')} · {ui_fmt.usd(f.cost)} · {ui_fmt.usd(f.avg_cost)} a run{billed}{part_}"


def figures_table(rows: list[tuple[flowlib.Entry, str, flow.Figures | None]], window: int, sort: str, billed: bool,
                  sort_url: Callable[[str], str],
                  about: Callable[[flowlib.Entry], str] = lambda x: "", failed: bool = False) -> str:
    """The flows of one group as rows to compare: the title (and `about` it, HTML, which the text search reads), then
    runs, tokens, cost, the two averages, billed (when any flow on the page has billed spend) and what starts it. Every
    figure column keeps its phone label; the title is the row's title on a phone. Headings link to their sort
    (`sort_url`); the sorted one says so, in its `SORTS` direction."""
    directions = {c.key: c.direction for c in SORTS}

    def col(label: str, key: str, num: bool = True, phone: bool = True) -> ui.Col:
        return ui.Col(label, num=num, phone=phone, href=sort_url(key),
                      sort=directions[key] if key == sort else "")

    head = [col("Flow", "name", num=False, phone=False), col(f"Runs, {window} days", "runs"), col("Tokens", "tokens"),
            col("Cost at list rates", "cost"), ui.Col("Avg tokens", num=True), col("Avg cost", "avg"),
            *([ui.Col("Billed", num=True)] if billed else []), ui.Col("Starts")]
    body = []
    for x, starts, f in rows:
        if f is None or f.uncounted:  # words, and empty figure cells: never "—", which means "no runs"
            word = "Not counted" if f is not None else "Could not be read" if failed else "Being read"
            cells = [word, "", "", "", ""]
        elif not f.runs:
            cells = ["None", "—", "—", "—", "—"]
        else:
            cells = [f"{f.runs:,}", ui_fmt.tokens(f.tokens), ui_fmt.usd(f.cost), ui_fmt.tokens(f.avg_tokens),
                     ui_fmt.usd(f.avg_cost)]
        if f is not None and f.missing and not f.uncounted:
            cells[0] += f" ({e(', '.join(map(project_label, f.missing)))} not counted)"
        extra = [ui_fmt.usd(f.billed) if f and f.billed else ""] if billed else []
        under = f'<span class="note row-about">{said}</span>' if (said := about(x)) else ""
        body.append([link(entry_url(x), x.name) + under, *cells, *extra, e(starts)])
    return str(ui.table(head, body, cls="flows-table"))
```

```python
# engine/engine/desk/flows_pages.py  (replaces `flows_page`)
def flows_page(settings: EngineSettings, view: ops.FlowsView, github: dict[str, RepoGitHub],
               args: dict[str, str], form: str, figures: Reading[ops.FlowsFigures] | None = None) -> str:
    state = ui_list.State.read(flows_list(view), args)
    window = ops.FIGURES_DAYS
    names = dict(view.departments)
    read = figures.value if figures is not None else None
    failed = read is None and figures is not None and bool(figures.error)
    by_flow = read.by_flow if read is not None else {}
    cards = state.view == "cards"
    shown = state.shown(view.entries)
    everywhere = sum(x.everywhere for x in view.entries)
    own = sum(bool(x.home) for x in view.entries)
    unused = sum(not x.uses for x in view.entries)
    total = plural(len(view.entries), "flow")
    finding = ("No flows yet." if not view.entries else f"{total}: {unused} attached to no project." if unused
               else f"{total}, each attached to a project.")
    method = (f"By where they come from: {everywhere} in every project, {len(view.entries) - everywhere - own} more "
              f"in the library, {own} a project’s own. " + WINDOW.format(days=window))
    body = notices(args, open_changes(view, github)) + lede(e(finding))
    if view.entries:
        body += f'<p class="note">{e(method)}</p>'
    if view.unreadable:
        body += f'<p class="note">{mark("unknown")} Not listed: {e("; ".join(view.unreadable))}</p>'
    if view.entries:
        body += str(ui.toolbar(state, view.entries, "flow", ".flow-card" if cards else ".flows-table tbody tr",
                               "Search name, project or called flow"))
    by_key = {(x.home, x.id): x.name for x in view.entries}

    def fig(x: flowlib.Entry) -> flow.Figures | None:
        return by_flow.get((x.home, x.id))

    def projects_(x: flowlib.Entry) -> str:  # "All 3 projects" is found by each project's name too
        names_ = " ".join(project_label(u.project) for u in x.uses)
        return f'<span data-search="{e(names_)}">{projects_words(x, len(view.projects))}</span>'

    def composed(x: flowlib.Entry) -> list[str]:
        return [f'{word} {e(", ".join(names_))}' for word, names_ in
                (("Calls", [by_key.get(c, c[1]) for c in x.calls]), ("Called by", x.called_by)) if names_]

    def card(x: flowlib.Entry) -> ui.FlowCard:
        return ui.FlowCard(entry_url(x), x.name, x.id, x.shape,
                           [f"{from_words(x)} · {projects_(x)}",
                            f"Starts {e(starts_words(x))} · {steps_words(x)}", *composed(x),
                            e(figures_words(fig(x), window, failed))])

    def about(x: flowlib.Entry) -> str:
        return " · ".join([projects_(x), *composed(x)])

    def ordered(x: flowlib.Entry) -> tuple[bool, float, str, str]:
        value = sort_value(fig(x), state.sort)
        return value is None if state.sort != "name" else False, -(value or 0), x.name.lower(), x.home

    live = ""  # the list and its figures; an empty catalogue has none
    if figures is not None and figures.read_at is not None:
        live += as_of(figures)
    if failed and figures is not None:
        live += f'<p class="note" role="status">{mark("unknown")} Spend could not be read: {e(figures.error)}</p>'
    elif read is None:
        live += '<p class="note" role="status">Spend is being read.</p>'
    if read is not None and read.unread:
        live += f'<p class="note">{mark("unknown")} Spend not counted for {e("; ".join(read.unread))}</p>'
    if cards:
        live += ui.flow_key()
    billed = any((f := fig(x)) is not None and f.billed for x in shown)
    groups: dict[tuple[int, str, str], list[flowlib.Entry]] = {}
    for x in sorted(shown, key=ordered):
        groups.setdefault(group_of(x, state.group, names), []).append(x)
    sections = []
    for (_, gid, title), found in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][2].lower())):
        inner = (ui.flow_cards([card(x) for x in found]) if cards else
                 figures_table([(x, starts_words(x), fig(x)) for x in found], window, state.sort, billed,
                               lambda k: state.url(sort=k), about, failed))
        anchor = f"dept-{gid}" if state.group == "department" else f"group-{gid}"
        sections.append(ui.Group(anchor, title, plural(len(found), "flow"), str(inner)))
    live += (str(ui.groups(sections, "No flow matches the search.")) if shown
             else empty("No flow matches.", link(state.cleared_url(), "Show all")))
    every = (BEING_READ_SECONDS if figures is not None and read is None and not failed
             else readings.every(figures) if figures is not None else readings.every())
    if view.entries:
        body += live_region("flows-list", every, live)
    if form and view.projects:
        options = "".join(f'<option value="{e(p)}">{e(project_label(p))}</option>' for p in view.projects)
        body += part("New flow", '<p class="note">Built from one project’s own skills.</p>'
                     f'<form method="get" action="/setup" class="act"><label>Project <select name="project">{options}'
                     '</select></label><button type="submit" class="secondary">New flow…</button></form>')
    return layout("Flows", "/flows", settings, None, body)
```

`live_region` is added to the `from engine.desk.pages import (...)` list.

```python
# engine/engine/ops.py  (replaces the body of `flows_figures` between `unread` and `def one`)
    loaded: dict[str, Any] = {}
    skills: dict[str, set[str]] = {}
    unread: list[str] = []
    per_project: dict[str, dict[str, factory_flow.Figures]] = {}

    def failed(project: str, why: Exception) -> None:  # the factory's own words, shown on the page
        unread.append(f"{factory_identity.label(project)}: {str(why)[:200]}")

    with contextlib.ExitStack() as stack:
        for project, root in sorted(view.roots.items()):
            try:
                cfg = _sdlc_repo(settings, project)[1]
                opened = stack.enter_context(factory_flow.at_ref(root, f"origin/{cfg.default_branch}"))
                skills[project] = factory_flow.stage_skills(opened)  # here, so that one project fails alone
                loaded[project] = opened
            except Exception as err:  # noqa: BLE001
                failed(project, err)
        reads = factory_flow.usage_of(loaded, since, skills=skills)
        for project, opened in loaded.items():
            try:
                per_project[project] = factory_flow.flow_figures(opened, reads[project])
            except Exception as err:  # noqa: BLE001
                failed(project, err)
```

```python
# plugins/factory/sfactory/flow.py  (in `usage_of`: the signature, one docstring sentence and the records line)
def usage_of(projects: Mapping[str, sdlc.Project], since: dt.datetime, current: Path | None = None,
             skills: Mapping[str, set[str]] | None = None) -> dict[str, Usage]:
    # docstring, added: `skills`: each project's `stage_skills`, when the caller worked them out already (so that one
    # project's failure is its own).
    staged = {n: stage_skills(p) for n, p in projects.items()} if skills is None else dict(skills)
    records = cost.session_records(settings, since, stage_skills=staged)
```

```python
# engine/engine/readings.py  (replaces `Kept.ask`)
    def ask(self, key: Hashable, fetch: Callable[[], T]) -> Reading[T]:
        """What is kept for `key`, at once: an old value starts a refresh (as `get`; one expired by a change is read
        again first, so a person sees what they just did), and a key with no value starts its read behind the
        page, which shows it as being read, or why the last try failed (a page of many slow reads, like the Overview,
        never waits for the slowest)."""
        with self._lock:
            have = self._reads.get(key, Reading(reader=self.reader))
        if have.read_at is not None:
            return self.get(key, fetch)
        if not have.error or time.time() - have.tried_at >= (self.retry or self.fresh):
            self.refresh(key, fetch)
        return self.peek(key)
```

```python
# engine/engine/cli.py  (in `cmd_table`, replaces the `ctx =` line; add `from engine.readings import Readings`)
    ctx = api.Ctx(settings, "cli", on_engine, person=not factory_flow.inside_step(),
                  readings=Readings(background=False))  # this process ends with its answer: it waits for each read
```

```python
# engine/engine/api.py  (the flows read and its function's docstring)
    Read("flows", "/flows", "every flow, by department, with the projects that have it; each entry's figures (runs, "
         "tokens, plan and billed cost over 30 days; null until read), and figures_as_of, figures_since, "
         "figures_error and figures_unread", _flows),
```

```python
# engine/engine/api.py  (`_flows` docstring)
    """The catalogue, each flow with its runs and spend over the window from the kept reading (the Desk's own, never
    waited for; the CLI's waits, readings.background False): None while it has never been read, never zeros."""
```

```python
# engine/tests/test_desk_links.py  (replaces `presentation`; SHOWN stays)
def keys_of(target: str) -> tuple[str, ...]:
    """For a list whose address holds its presentation and its filters: a key for each. A link is read unless both
    were already read, so every filter combination and every presentation is opened, not their product."""
    url = urlsplit(target)
    if url.path not in SHOWN:
        return ()
    pairs = sorted(parse_qsl(url.query))
    shown = [p for p in pairs if p[0] in SHOWN[url.path]]
    filters = [p for p in pairs if p[0] not in SHOWN[url.path]]
    return (f"{url.path} shown {urlencode(shown)}", f"{url.path} filters {urlencode(filters)}")
```

```python
# engine/tests/test_desk_links.py  (in `Crawl.run`, replaces the first four lines of the loop body)
            target, came_from, says = self.queue.popleft()
            keys = keys_of(target)
            if target in self.landed or (keys and self.shown.issuperset(keys)):
                continue
            self.shown.update(keys)
```

## Constraints & Verification

- No colour, font, type size or radius literal outside `ui/tokens.py`; `flows_pages.py` writes no `<details`,
  `<input type="search"` or `<nav` of its own for the list's controls.
- `sfactory/ui/listview.py` is standard library only, imports nothing of the engine and writes no HTML.
- Every existing `/flows?...` address keeps working (`view`, `group`, `sort`, `department`, `project`). An unknown view,
  group or sort falls back to the default; an unknown filter value matches nothing and shows as a removable tag.
- Errors: one project unreadable, its stage skills or run log failing → `unread`, its flows name it as not counted. The
  whole read failing → "Spend could not be read" on the note, each card and each row. A failed read is tried again
  behind the page, never waited for.
- State is never red against green: chosen values carry ✓ and weight; sort direction is an arrow; filters are words.
- `ui.chips` stays only for the inbox (its move is a follow-up, filed as a task); test 7 keeps every other page off it.
- Do not add saved views, multi-select, a density switch or stored preferences.
- Gate: `factory verify`.

### Follow-ups this design names (not built here)

1. Inbox onto `ui.toolbar`, then delete `ui.chips` and `nav.filters`.
2. Backlog: its `form.bfilters` selects onto a `Spec` (the toolbar then needs a date-window control).
3. Runs, Costs and Projects onto `ui.toolbar` as each gains a filter.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | `test_defaults_stay_out_of_the_address` | `tests/test_listview.py` | unit | Synthetic spec: `url()` is the path; each non-default appears, in the order view, group, sort, facets; `""` removes; an unknown key raises |
| 2 | `test_reading_the_query` | same | unit | Unknown view/group/sort → first; unknown facet value kept and `shown` empty; duplicate or reserved facet key raises |
| 3 | `test_counts_are_under_the_other_filters` | same | unit | Hand-worked items: counts of one facet ignore its own choice and respect the others |
| 4 | `test_the_toolbar_scales_and_takes_a_new_dimension` | same | unit | 80 values: folded, with a find box, its heading naming the value in use ("All" when none); 3 values: open, no find box; a third facet appears with no renderer change; 0-count values hidden unless chosen |
| 5 | `test_the_toolbar_needs_no_script_and_escapes` | same | unit | Every choice is an `<a href>`; chosen has ✓ and `aria-current`; tags remove their filter; "Clear all" only with two; "1 of 4 flows"; the search box has its `data-found` status beside it; a `<` label is escaped |
| 6 | `test_a_sorted_heading_says_its_direction` | `tests/test_design_system.py` | unit | ascending "↑", descending "↓" |
| 7 | `test_a_list_is_narrowed_only_through_the_toolbar` | same | unit | Every module in `PAGES`: no `class="(toolbar|menu|active-filters)`, `data-group`, `data-nomatch`, `ui.chips(` or `class="bfilters`, except `ui.chips(` in `inbox_pages.py` and `bfilters` in `backlog_pages.py` (a named table, each with its follow-up). `flows_pages.py` also has no `<details` and no `type="search"`. The scan is seen failing on a sample |
| 7a | `test_groups_carry_what_the_search_needs` | `tests/test_listview.py` | unit | `ui.groups`: each group in a `data-group` section with its anchor, title escaped, open; one hidden no-match line |
| 8 | `test_the_toolbar_fits_a_phone` | `tests/test_design_system.py` | unit | `rules(ui.TOOLBAR_CSS)` parses; the 640 px rule spans the panel; `table.t tr[hidden]{display:none}` in `ui.CSS`; `input.filter` is `var(--size-input)`, at least 16px; summaries and links have `min-height:var(--tap)` |
| 9 | `test_the_cli_waits_for_the_figures` | `engine/tests/test_flows_desk.py`, `FlowsFiguresServedTest` | integration | Seeded as #380's test 12: `upgrade` in web and api, one turn of 1M Opus input tokens each at $4 a million, one run in web. `cli.cmd_table(None, settings, parser().parse_args(["get", "/flows"]))` prints for `upgrade` 1 run, 2,000,000 tokens and $8.00, `figures_unread` empty and `figures_as_of` set; `get /` names `figures_as_of` in the flows read |
| 9a | `test_usage_of_takes_the_skills_it_is_given` | `tests/test_flow.py` | unit | With `skills=`, `stage_skills` is not called and the store read gets them; without, as today |
| 10 | `test_asking_after_a_failed_first_read_does_not_wait` | `engine/tests/test_readings.py` | unit | After a failing first fetch: within the retry window (`fresh=60`) `ask` returns the old error and does not call the fetch; past it (`fresh=0`, `retry=0`) `ask` returns the old error at once while the fetch, blocked on an Event, is seen to start, and once released `peek` holds the new value (polled with a deadline) |
| 11 | Updates to tests 5-9, 14 of #380 | `engine/tests/test_flows_desk.py` | unit | Toolbar in place of chips; new lede; `row_names` regex `<tr><td><a href="[^"]*">([^<]*)</a>`; `figures_table` calls pass `sort_url` |
| 12 | `test_the_table_row_holds_what_the_search_reads` | same | unit | Each row's first cell names its called flows and its projects; a flow every project has says "All N projects" and its `data-search`, in the row and in the card, holds each project's name |
| 13 | `test_the_figures_part_is_live` | same | unit | `id="live-flows-list" data-live data-every="5"` while being read, the reader's interval once read; the toolbar is outside it |
| 14 | `test_one_projects_failure_never_fails_the_reading` | same (`FlowsFiguresServedTest`) | integration | Seeded as test 9, `now=` fixed beside the seed. `flow_figures` raising for `local/api` only: `unread` names api once, `upgrade` is counted in web alone (1 run, $4.00, `missing` is api); the same for `stage_skills` |
| 15 | `test_a_failed_read_says_so_everywhere` | same | unit | `Reading(error=...)`: no "being read" anywhere in cards or table; the note gives the reason; "Spend could not be read" once a card, "Could not be read" once a row |
| 16 | `test_the_method_is_a_note_not_the_finding` | same | unit | A hand-built view of 6 flows (2 in every project, 3 more in the library, 1 a project's own; 2 attached to none): the lede is "6 flows: 2 attached to no project." and the note names 2, 3 and 1; with none unattached the lede is "6 flows, each attached to a project."; `WINDOW` is in a `p.note`; with no entries the lede is "No flows yet." and there is no toolbar, live region or "Show all" |
| 17 | `test_each_grouping_holds_every_flow_once` (changed) | same | unit | A flow with no trigger sits in "By hand"; no "Only started by another flow" |
| 18 | `test_the_desk_warms_the_figures` | same (`FlowsFiguresServedTest`) | integration | Seeded as test 9. `Desk(lambda: settings, background=False).warm()` (GitHub mocked by `no_github`): `readings.of("flows.figures").peek("all").value` holds `upgrade` with 1 run, 2,000,000 tokens and $8.00, and nothing `unread` |
| 19 | `test_the_sort_orders_each_group_in_both_views` (extended) | same | unit | An uncounted (`Figures(missing=(WEB,))`) and an unread flow (absent from `by_flow`) sort last, by name, under sort=cost |
| 20 | `DeskLinksTest` | `engine/tests/test_desk_links.py` | end-to-end | The addresses the crawl opened include one with both a department and a project, and every `view`, `group` and `sort` choice the page links to (read from its links); fails with the old `presentation` key |
| 21 | `test_typed_search_narrows_rows_groups_and_says_how_many` | `tests/test_page_scripts.py` | unit | `ui.JS` under node with a stub document: a word only in `data-search` keeps its row; a group with no row left hides; nothing left shows the no-match line; "1 matches the search", "2 match the search", "" when cleared; `factory:updated` narrows the new rows |
| 22 | `test_the_live_refresh_keeps_what_you_had_and_follows_its_interval` | same | unit | `SCRIPT`'s refresh block (cut from `desk/pages.py`) under node with stubbed `fetch` and `setTimeout`, no real waiting: a closed disclosure stays closed and an open one open; the next wait is the new region's `data-every`; a region holding the focus is left alone and the next request carries no `If-None-Match`; `factory:updated` fires; a failed answer doubles the wait |

Existing fixtures to reuse: `Fixture`, `figures_of`, `card_names`, `row_names`, `section`, `SEEN`, `no_github`,
`Served`, `tests/isolation.py`. Every `ops.flows_figures` call in tests passes `now=` except where the test seeds data
against the real clock. Each new test is seen failing once first.

The page scripts run under node (`need_node`: skipped where node is missing, a failure in CI), as `tests/test_reports.py`
already does. Click-outside and Esc are read by eye in the mockup: they only close a menu. The page works without script.

Tests 9, 14 and 18 read the real usage store's code, so they sit in `FlowsFiguresServedTest`, whose `setUp` gives them
transcripts, a usage database and a cost config of their own: never the machine's.

**How the visual criteria are verified** (no `[look] serve`, so no `## Looks`): served-page and stylesheet tests (4, 5,
8, 13), and the principal's review of [mockup.html](mockup.html) before the build.

## Implementation Checklist

1. Write `tests/test_listview.py` (tests 1-5, 7a) and see it fail.
2. Create `plugins/factory/sfactory/ui/listview.py`.
3. Add to `plugins/factory/sfactory/ui/html.py`: the import, `choice`, `ARROWS`, `toolbar` and its helpers, `Group` and `groups`, `_head`, `flow_cards`, the CSS and the JS; add the `input` size to `plugins/factory/sfactory/ui/tokens.py`.
4. Write tests 6-8 in `tests/test_design_system.py`.
5. Move `need_node` to `tests/isolation.py`, use it from `tests/test_reports.py`, and write test 21 in `tests/test_page_scripts.py`.
6. Export `ui_list` in `engine/engine/factory.py`.
7. Write test 10 in `engine/tests/test_readings.py`, see it fail, then change `Kept.ask` in `engine/engine/readings.py`.
8. Write test 9a in `tests/test_flow.py` and test 14 in `engine/tests/test_flows_desk.py`, see them fail, then add `skills=` to `usage_of` in `plugins/factory/sfactory/flow.py` and change `flows_figures` in `engine/engine/ops.py`.
9. Write test 9 in `engine/tests/test_flows_desk.py`, see it fail, then give `cmd_table` its waiting `Readings` in `engine/engine/cli.py` and update the flows read's description and docstring in `engine/engine/api.py`.
10. Write test 22 in `tests/test_page_scripts.py`, see it fail, then replace the live-refresh block in `engine/engine/desk/pages.py`.
11. Write or change tests 11-13 and 15-19 in `engine/tests/test_flows_desk.py` and see those of a finding fail for its reason (test 18 covers code that works today: see it fail with the warm-up call removed).
12. Rebuild the list in `engine/engine/desk/flows_pages.py`.
13. Add test 20's assertion to `engine/tests/test_desk_links.py`, see it fail, then change the crawl keys.
14. Add to `docs/designs/design-system.md` a section "Narrowing, grouping and sorting a list" (the registry, the toolbar, the 8-value fold, phone and no-script rules, the research table's "Taken" column with its links, the three follow-ups) and name `toolbar` and `ui/listview.py` in "The parts".
15. Update the Flows page paragraph in `docs/designs/desk.md`.
16. File the three follow-ups as tasks (`new_task` in `factory config`) and link them from the design-system section; when the run cannot reach the tracker, say so in its report with their titles.
17. Run `factory verify` and fix what it reports.

## Acceptance Criteria

- [ ] `sfactory/ui/listview.py` holds the registry and state; adding a `Facet` to `flows_list` adds a filter with no other markup change (test 4).
- [ ] `ui.toolbar` renders Filter, Group, Sort, search and view toggle in one `.toolbar`, and active filters as removable tags with "N of M flows" (test 5).
- [ ] `flows_pages.py` has no list-control or grouping markup of its own, and no page but the named two narrows a list another way (test 7).
- [ ] A dimension with more than 8 values is folded and searchable; 80 departments render without new markup (test 4).
- [ ] Every filter, group, sort and view choice is a link: the page works without script (test 5).
- [ ] At 390 px the toolbar wraps and its menu panel spans it; every target is at least `var(--tap)` (test 8, mockup).
- [ ] `factory engine get /flows` prints figures, not `null`, when they can be read (test 9).
- [ ] The table's search text holds each flow's projects and called flows, and the search finds them (tests 12, 21).
- [ ] The figures update on the open page without a reload, through the `flows-list` live region (tests 13, 22).
- [ ] The thirteen findings are each fixed as the findings table says (tests 6, 9, 10, 12-22).
- [ ] The lede is one short finding; the method is a note (test 16).
- [ ] `docs/designs/design-system.md` describes the toolbar pattern, its sources and the follow-up pages.

## Open Questions

- [ ] These criteria cannot be looked at: this project has no [look] serve. Recommended: add one (docs/factory-toml.md#look in software-factory, its own task as the issue says); a later design or review can then look at these pages.
- [ ] Should a filter take several values at once (two departments)? Recommended: not now, because no link or question today needs it, and `State.chosen` can become a set later without changing a page.
- [ ] Are named saved views wanted? Recommended: not now, because the address already is the view (bookmarkable) and saving one would be a stored setting with its own flow.
- [ ] Should typed search survive a click on a menu choice? Recommended: no, because it is a quick local narrowing; the filters that matter are in the address.
- [ ] Should this be split (toolbar; follow-ups)? Recommended: no: the toolbar decides how findings 2, 3, 5-8 are fixed, as the task says, and the whole is one page plus its component.
- [x] The Sort menu and the table's headings both sort: kept, because a phone's table has no headings.
- [x] The task store could not be opened in this run (sandbox); the ask was read from GitHub issue 398, which has no comments.
