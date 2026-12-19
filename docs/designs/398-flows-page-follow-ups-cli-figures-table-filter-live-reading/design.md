# #398: Flows page follow-ups, and a compact list page as design-system components

**Design:** reviewed

## Description

The Flows page's controls fill the first screen before any data: a paragraph in large serif, five rows of equally loud
links and pills, and a table that repeats its header per group. The review of its last change also left thirteen
findings unfixed. This change builds one compact list page in the design system (a one-line finding, one toolbar line,
one dense table with folding groups), driven by a registry of filters, groupings and sorts, puts the Flows page on it
and fixes the findings.
The Group menu also offers "One list": no groups, every flow sorted together.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/ui/listview.py` | Create | The list's model: `Facet`, `Grouping`, `Sort`, `Spec` (the registry), `State` (query, URLs, counts, arranged groups). No HTML |
| 2 | `plugins/factory/sfactory/ui/html.py` | Modify | `summary`, `toolbar`, `ListCol`, `list_table`, `list_cards`; segmented `choice`; heading arrows and hints; compact `flow_cards`; `TOOLBAR_CSS`; search and menu script |
| 3 | `plugins/factory/sfactory/ui/tokens.py` | Modify | Sizes `input` (16px) and `--control` (32px) |
| 4 | `plugins/factory/sfactory/ui/fmt.py` | Modify | `tokens` stops cutting zeros from whole numbers (310,000 reads "31K" today) |
| 5 | `engine/engine/factory.py` | Modify | Export `sfactory.ui.listview` as `ui_list` |
| 6 | `engine/engine/desk/flows_pages.py` | Modify | The Flows registry ("No project" is a filter value) and columns; no list markup of its own; live regions; one start-kind rule; failed-read words |
| 7 | `engine/engine/desk/pages.py` | Modify | `read_note`; `SCRIPT`'s live refresh keeps folded groups and closed disclosures, follows the new interval, announces `factory:updated`; `.sr` moves to `ui.CSS` |
| 8 | `engine/engine/ops.py` | Modify | `flows_figures`: one project's failure marks that project `unread` |
| 9 | `plugins/factory/sfactory/flow.py` | Modify | `usage_of(skills=)` takes the stage skills a caller worked out already |
| 10 | `engine/engine/readings.py` | Modify | `Kept.ask` does not wait for a first read, also after a failed one; `every` asks sooner during a first read |
| 11 | `engine/engine/cli.py` | Modify | `get`/`do` use `Readings(background=False)`: the CLI waits for what it shows |
| 12 | `engine/engine/api.py` | Modify | `READS["flows"]` description names the figures fields; `_flows` docstring |
| 13 | `tests/test_listview.py` | Create | Contract tests of the model and the list components |
| 14 | `tests/test_page_scripts.py` | Create | The search, menu and live-refresh scripts, run by node over the components' own HTML |
| 15 | `tests/isolation.py` | Modify | `need_node`, moved here so both script tests share it |
| 16 | `tests/test_reports.py` | Modify | Takes `need_node` from `tests/isolation.py` |
| 17 | `tests/test_design_system.py` | Modify | No page writes its own list controls or list table; `STYLESHEET` covers every `*_CSS`; `TOOLBAR_CSS` rules; arrow; token figures |
| 18 | `tests/test_flow.py` | Modify | `usage_of` uses the skills it is given |
| 19 | `engine/tests/test_flows_desk.py` | Modify | Updated to the new page; tests for the findings and the new cells |
| 20 | `engine/tests/test_readings.py` | Modify | `ask` after a failed read; `every` during a first read; `read_note`'s states |
| 21 | `engine/tests/test_desk_links.py` | Modify | The crawl reads every filter combination and every presentation |
| 22 | `docs/designs/design-system.md` | Modify | The list-page pattern, its registry, the research, the follow-ups |
| 23 | `docs/designs/desk.md` | Modify | The Flows page's paragraph |
| 24 | `docs/designs/platform.md` | Modify | §5: `ui.read_note`; what a live region keeps; the first-read interval; `factory:updated` |

## Technical Design

### What was asked, and where it is answered

| Seen on the page | Answer |
|---|---|
| Lede of 60 words in large serif, then a freshness line | `ui.summary`: "16 flows · 4 attached to no project" and, quieter, "Spend at list rates over 30 days, read 1 min ago" on one line; the method behind "ⓘ How this is counted" |
| Five control rows | `ui.toolbar`: search, Filter, Group, Cards/Table, Sort on one line |
| Pills about 70 px tall, departments wrapping | One Filter menu; 32px controls under a mouse (`--control`), 44px under a finger; a filter with more than 7 values folds and has a find box |
| Everything equally loud | Controls in body ink with hairline borders at note size; only links that leave the list are blue; what is in use is marked by weight and fill |
| Tall rows, blue underlined names | One line a row at note size; the name in body ink, underlined on hover |
| "by hand" on every row | A value every row of a group shares is said once in the group's line ("all by hand"); a column that says one thing in every group is left out |
| "None" beside "—" | "—" means no figure, everywhere; a zero is "0", and 0 tokens of a flow with no agent is "no agent", explained on hover and in the method |
| A header row per department | One table, one header row; each group a band that folds |
| The person, at approval: see all in one list without the grouping, sort all and see all together | Group → "One list" (`group=none`): no bands, the sort runs over every flow, and a Department column says what the bands said |
| Sort offered twice | The table sorts by its headings; the Sort menu shows for cards, and for a phone's table (which has no headings) |

### What was learned, and what is taken

Read on 2026-12-19. Airtable and Jira were read as search summaries of their help pages, the others as pages.

| Source | What it does | Taken | Left |
|---|---|---|---|
| [Linear display options](https://linear.app/docs/display-options), [filters](https://linear.app/docs/filters) | Filtering (which rows) is apart from display (grouping, order, properties); filters are in the address; group headers carry a count | Filter apart from Group and Sort; count in each band; the address is the view | Per-field show/hide, AND/OR builders, several values per filter |
| [GitHub issues](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/filtering-and-searching-issues-and-pull-requests) | Sort is one dropdown; the address follows filter and sort; one control clears them | Sort as one menu; "Clear all" | A typed query language |
| [Datadog facets](https://docs.datadoghq.com/logs/explorer/facets/) | Each facet opens to its values with counts; facets are searchable | Quiet counts beside values; a find box for long facets | A standing facet sidebar (takes width from the table) |
| [Stripe filter controls](https://docs.stripe.com/stripe-apps/patterns/filter-controls.md), [empty states](https://docs.stripe.com/stripe-apps/patterns/empty-state.md) | Active filters are chips with a remove mark; "Clear filters" only when one is active; filtered-empty differs from error | Removable tags, shown only when filtering; "No flow matches" apart from "could not be read" | Suggested (not yet chosen) chips: a chip row again |
| [Airtable grouping](https://support.airtable.com/docs/grouping-records-in-airtable), [row height](https://support.airtable.com/docs/row-height) | Filter, Group, Sort sit side by side above the grid; groups collapse; short rows by default | The control order; folding bands in one grid; short rows | A row-height switch: one density |
| [Jira list view](https://support.atlassian.com/jira-software-cloud/docs/organize-the-list-view) | A Group button and a Filter beside a text search over one list | Search first, then Filter and Group | Editing in the list |
| [Notion views](https://www.notion.com/help/views-filters-and-sorts) | A view keeps its own filters, sorts and groups and can be saved | The address keeps them (bookmarkable) | Stored views: they need a flow and a store |
| [Grafana lists of objects](https://grafana.com/developers/saga/templates/lists-of-objects/) | Search and filter sit next to the list; an empty or failed list says why in its place | Toolbar directly on the table; reasons in words where the list would be | A pager (no list here needs one yet) |
| [Vercel Geist table](https://vercel.com/geist/table), [filter params](https://vercel.com/geist/filter-params) | Sortable headings; "—" for unknown or inapplicable; tabular numbers; filters in the address for sharing | All four | Readonly and boolean filters |

### Architecture

```
Flows page ── flows_list(view, fig) ──► ui_list.Spec  (registry: facets, groupings, sorts, views)
query args ───────────────────────────► ui_list.State.read ──► shown, counts, arranged bands, URLs
                                              │
          ui.summary · ui.toolbar · ui.list_table / ui.list_cards ──► HTML (links, <details>, a checkbox per band)
          ui.JS (enhancement): text search, "matches …", Esc, click outside
live regions "flows-as-of" (how current) and "flows-list" (the list) ◄── desk.js ──► "factory:updated"
```

The toolbar sits outside the live regions, so an open menu or typed search is never replaced.

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Approach | A pure registry model plus design-system renderers (over restyling the chips, or a client-side table widget) | Scales by data; works without script; other lists reuse it |
| Menus | `<details name="toolbar">` with links; at ≤900px a panel is placed from the toolbar, not from its button | No script, one open at a time, nothing inline for the CSP; no panel runs off a tablet |
| What the search reads | `[data-row]`, which the components put on each row and card | A page passes no selector that could stop matching |
| How current | `ui.read_note` in the finding line; how often to ask again is `readings.every`'s | One owner for ages and intervals (platform.md §5), so the next five list pages repeat nothing |
| Folding groups | A visually hidden checkbox in each group's band, its rows or cards hidden by `:has` | One mechanism for both views; one table and one header row; keyboard (space) and no script |
| Folded groups and search | A search opens folded groups while it runs | A match is never hidden |
| Why a row matched | Words a row is found by but does not show (its department when only the band says it, every project's name, called flows) are in `data-search`; the row then says "matches …" | Finding 2 without a second line per row |
| One list | A grouping without a band function (`listview.ONE_LIST`), a choice of the Group menu (over a separate on/off switch); any list adds it as one registry entry | Same address, menu and state as every grouping |
| What the department bands said | A Department column (table) or words on each card whenever the list is not grouped by department (`ListCol.band`); in one list no value is folded out of a row | A flow's department is never lost, under "What starts it" and "Who has it" too; a next list states it once, on the column |
| One list: cards | Offered there too; the default stays grouped by department | One Group choice means the same in both views |
| Columns | Department (unless the bands say it), Projects, Starts, Runs, Tokens, Cost, Tokens/run, Cost/run, and Billed only when anything is billed | One line holds what compares flows; "Calls" stays on the flow's page |
| Filter semantics | One value per filter, as the addresses have today | Keeps every link |
| Counts | Each value counted under the other filters; a value with none is hidden unless chosen | A count says what a click gives |
| Finding | One sans line (`ui.summary`), not the serif `lede` | A list's finding is a count; the serif stays for pages that ask for a decision |
| Sizes | Type: body (finding), note (controls, cells), label (headings, tags). Space: the token scale only | The design system's scale |
| "Only started by another flow" (finding 8) | Removed; a flow with no trigger is "by hand" through one helper | Validation forbids such a flow |
| `ask` after a failure | Never waits for a first read or after a failed one; a key expired by a change is still read first | A failed figures read would block the page and each refresh |

### The thirteen findings

| Finding | Fix | Proof (test number) |
|---|---|---|
| 1 CLI no figures | `Readings(background=False)` in `cmd_table` | 11 |
| 2 table search | Projects column, `data-search`, "matches …" | 7, 15, 24 |
| 3 never updates | live regions, every 5 s while being read | 13a, 16, 24b |
| 4 one project fails all | per-project `try` in `flows_figures` | 17 |
| 5 failed says "being read" | `ui.read_note` in the finding line and `figures_words(failed=True)` | 18 |
| 6 method in lede | behind "How this is counted" | 19 |
| 7 arrow | `↑` or `↓` from the sort's direction | 6 |
| 8 "called" group | removed, `start_triggers` | 20 |
| 9 description | updated text | 11 |
| 10 unused `total` | `group_of` is gone; bands are three functions | mypy |
| 11 warm-up untested | new test | 21 |
| 12 sort unknowns | unknown sorts last, by name | 5, 22 |
| 13 clock, crawl | `now=` in tests; new crawl keys | 17, 25 |

### Code Examples

[mockup.html](mockup.html) is drawn by these blocks: the interface, page and reading ones ran in memory over today's
modules, the existing design-system tests (with the wider `STYLESHEET`) and mypy passed over them, and the list
page's script passed `node --check`. The other blocks (`ops`, `flow`, `cli`, `api`, the crawl) were not run. The
scripts' behaviour has not been run, and nobody has looked at the mockup in a browser yet (the review's sandbox cannot
start one): widths are worked out from the stylesheet.

```python
# plugins/factory/sfactory/ui/listview.py  (new file, in full)
"""A list's narrowing and presentation as data (docs/designs/design-system.md, "A list page"): a page declares its
`Spec` once, the registry of filter dimensions, groupings, sorts and views; `State` reads the query, says which items
show, in what groups and order, how many each choice would give, and every choice's address. No HTML: `ui.toolbar`,
`ui.list_table` and `ui.list_cards` draw it. A new dimension is one more `Facet` or `Grouping`.

Each filter takes one value at a time. A choice equal to its default (the first of its list) stays out of the
address."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Generic, NamedTuple, TypeVar
from urllib.parse import urlencode

T = TypeVar("T")
RESERVED = ("view", "group", "sort")


@dataclass(frozen=True)
class Choice:
    key: str
    label: str


@dataclass(frozen=True)
class Facet(Generic[T]):
    """One filter dimension: its query key, its name, every value it can take (in menu order) and an item's values."""
    key: str
    label: str
    values: Sequence[Choice]
    of: Callable[[T], Collection[str]]

    def word(self, value: str) -> str:
        return next((v.label for v in self.values if v.key == value), value)


class Band(NamedTuple):
    """The group an item sits in: bands show by `order`, then title."""
    order: int
    key: str
    title: str


@dataclass(frozen=True)
class Grouping(Generic[T]):
    """One way to group the list. Without `of`, not grouped: every item in one list (`ONE_LIST`)."""
    key: str
    label: str
    of: Callable[[T], Band] | None = None


ONE_LIST: Grouping[Any] = Grouping("none", "One list")  # a list offers it by naming it among its groupings


@dataclass(frozen=True)
class Sort(Generic[T]):
    """One order inside each group. With `value`, the largest comes first and an item with none comes last; without,
    by name. Ties are by name."""
    key: str
    label: str
    value: Callable[[T], float | None] | None = None

    @property
    def direction(self) -> str:
        return "ascending" if self.value is None else "descending"


@dataclass(frozen=True)
class Spec(Generic[T]):
    path: str
    name: Callable[[T], str]
    facets: Sequence[Facet[T]] = ()
    groupings: Sequence[Grouping[T]] = ()  # each list's first is its default
    sorts: Sequence[Sort[T]] = ()
    views: Sequence[Choice] = ()

    def __post_init__(self) -> None:
        keys = [f.key for f in self.facets]
        if len(set(keys)) != len(keys) or set(keys) & set(RESERVED):
            raise ValueError(f"a list's filter keys are each their own and none of {', '.join(RESERVED)}: {keys}")
        if not self.groupings or not self.sorts:
            raise ValueError("a list has at least one grouping and one sort")

    def defaults(self) -> dict[str, str]:
        return {"view": self.views[0].key if self.views else "", "group": self.groupings[0].key,
                "sort": self.sorts[0].key}


@dataclass(frozen=True)
class State(Generic[T]):
    spec: Spec[T]
    view: str
    group: str
    sort: str
    chosen: Mapping[str, str]  # facet key → the value in use; a value no item has matches nothing

    @classmethod
    def read(cls, spec: Spec[T], args: Mapping[str, str]) -> State[T]:
        allowed = {"view": [c.key for c in spec.views], "group": [g.key for g in spec.groupings],
                   "sort": [s.key for s in spec.sorts]}
        default = spec.defaults()
        use = {k: args.get(k, "") if args.get(k, "") in allowed[k] else default[k] for k in RESERVED}
        return cls(spec, use["view"], use["group"], use["sort"],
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

    def arranged(self, items: Sequence[T]) -> list[tuple[Band | None, list[T]]]:
        """The shown items in their groups, each group in the sort in use. Not grouped: one list, its band None (and
        nothing at all when no item shows)."""
        value = next(s.value for s in self.spec.sorts if s.key == self.sort)
        grouping = next(g for g in self.spec.groupings if g.key == self.group)

        def order(x: T) -> tuple[bool, float, str]:
            v = value(x) if value else 0.0
            return v is None, -(v or 0.0), self.spec.name(x).lower()

        shown = sorted(self.shown(items), key=order)
        if grouping.of is None:
            return [(None, shown)] if shown else []
        bands: dict[Band, list[T]] = {}
        for x in shown:
            bands.setdefault(grouping.of(x), []).append(x)
        return sorted(bands.items(), key=lambda kv: (kv[0].order, kv[0].title.lower()))
```

```python
# plugins/factory/sfactory/ui/html.py  (imports: the two lines that change, and T)
from typing import Generic, TypeVar

from . import flowgraph, fmt, listview, tokens

T = TypeVar("T")
```

`choice` moves into the list-page block below, so delete it where it is (`chips` stays for the inbox). `Col` gains the
field `hint`:

```python
# plugins/factory/sfactory/ui/html.py  (`Col`, `_head`)
@dataclass(frozen=True)
class Col:
    label: str
    num: bool = False  # a figure: right-aligned, tabular
    phone: bool = True  # shown in the row's stacked form on a phone (False: the row's title already says it)
    href: str = ""  # the heading links here (the list sorted by this column)
    sort: str = ""  # "ascending" or "descending": the list is sorted by this column (aria-sort, and an arrow)
    hint: str = ""  # the heading's title: what the column is


def _head(col: Col) -> str:
    """A column's heading: its label, a link when it sorts the list, and the sort in use said in words and an arrow."""
    word = e(col.label) + (f" {ARROWS[col.sort]}" if col.sort else "")
    sort = f' aria-sort="{e(col.sort)}"' if col.sort else ""
    hint = f' title="{e(col.hint)}"' if col.hint else ""
    return f'<th{" class=num" if col.num else ""}{sort}{hint}>' + (f'<a href="{e(col.href)}">{word}</a>' if col.href
                                                                   else word) + "</th>"
```

```python
# plugins/factory/sfactory/ui/html.py  (`FlowCard` gains `search`; `flow_cards` is replaced)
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
                  f"</span>{flowline(c.kinds)}" + "".join(f'<span class="flow-card-line">{line}</span>'
                                                         for line in c.lines) + "</li>")
    return f'<ul class="flow-cards">{items}</ul>'
```

In `FLOW_CSS`, `.flow-card` takes `gap:2px;padding:var(--space-s) var(--space-m)` and `.flow-card-title` becomes
`.flow-card-title{font-weight:600;min-height:var(--control);display:flex;align-items:center}`. In `CSS`, delete the
three `nav.choice` rules. Directly after `CSS += FLOW_CSS`:

```python
# plugins/factory/sfactory/ui/html.py  (after `as_of`)
def read_note(what: str, age: float | None, source: str, error: str = "", stale: bool = False) -> str:
    """`as_of` in a few words, for a `summary` line: `what` was read ("Spend over 30 days, read 1 min ago"), its
    source on hover. Anything but current is said in a shape and words too."""
    when = fmt.ago(age)
    if age is None:
        said = mark("unknown", f"{what} could not be read") + f": {e(error)}" if error else \
            mark("queued", f"{what} is being read")
    elif error:
        said = mark("unknown", f"{what} is not current") + f": read {e(when)}; the last try failed: {e(error)}"
    elif stale:
        said = mark("degraded", f"{what} is stale") + f": read {e(when)}"
    else:
        said = f"{e(what)}, read {e(when)}"
    return f'<span class="note read-note"{f" title={chr(34)}From {e(source)}{chr(34)}" if source else ""}>{said}</span>'
```

```python
# plugins/factory/sfactory/ui/html.py  (after `CSS += FLOW_CSS`, under a "a list page" heading comment)
FACET_FOLD = 7  # a dimension with more values than this ("more than a handful") is folded and gets a box to find one
ARROWS = {"ascending": "↑", "descending": "↓"}


def choice(label: str, options: Sequence[tuple[str, str, bool]]) -> str:
    """One of a few ways to see the same list, as a segmented control: links, each (name, where, is the one in use).
    The one in use is marked by weight and a filled ground. `label` is for a screen reader."""
    here = ' aria-current="true"'
    return (f'<nav class="choice" aria-label="{e(label)}">' + "".join(
        f'<a href="{e(href)}"{here if on else ""}>{e(name)}</a>' for name, href, on in options) + "</nav>")


def _menu(head: str, body: str, cls: str = "") -> str:
    """A button that opens a panel, no script (`name`: one open at a time). `head` and `body` are HTML."""
    return (f'<details class="menu{" " + cls if cls else ""}" name="toolbar"><summary>{head}</summary>'
            f'<div class="menu-panel">{body}</div></details>')


def summary(sentence: str, about: str = "", beside: str = "", about_word: str = "How this is counted") -> str:
    """A list page's finding in one quiet line, how current it is beside it, and the method behind a button.
    All three are HTML."""
    how = _menu(f'<span aria-hidden="true">ⓘ</span> {e(about_word)}', about, "about") if about else ""
    return f'<div class="list-summary"><p>{sentence}</p>{beside}{how}</div>'


def _option(name: str, href: str, on: bool, count: int | None = None) -> str:
    here = ' aria-current="true"' if on else ""
    n = "" if count is None else f'<span class="note">{count:,}</span>'
    return (f'<li><a href="{e(href)}"{here}><span class="menu-tick" aria-hidden="true">{"✓" if on else ""}</span>'
            f"{e(name)}{n}</a></li>")


def _facet(state: listview.State[T], facet: listview.Facet[T], items: Sequence[T], only: bool) -> str:
    counts = state.counts(facet, items)
    chosen = state.chosen.get(facet.key, "")
    found = [v for v in facet.values if counts.get(v.key) or v.key == chosen]
    if not found:
        return ""
    rows = _option("All", state.url(**{facet.key: ""}), not chosen, len(state.shown(items, skip=facet.key)))
    rows += "".join(_option(v.label, state.url(**{facet.key: v.key}), v.key == chosen, counts.get(v.key, 0))
                    for v in found)
    long = len(found) > FACET_FOLD
    find = (f'<input type="search" class="filter" data-filter="[data-facet={e(facet.key)}] li" placeholder="Find" '
            f'aria-label="Find in {e(facet.label)}" hidden>' if long else "")
    said = e(facet.word(chosen)) if chosen else "All"
    return (f'<details class="menu-facet" data-facet="{e(facet.key)}"{" open" if only and not long else ""}>'
            f'<summary>{e(facet.label)}<span class="note">{said}</span></summary>{find}<ul>{rows}</ul></details>')


def toolbar(state: listview.State[T], items: Sequence[T], noun: str, search: str = "",
            headings_sort: bool = False) -> str:
    """The one line above a list: text search, Filter, Group, view toggle, Sort; under it, only when something is
    filtered, a tag for each filter. Every choice is a link and the menus are disclosures, so it works without
    script; `JS` adds the text search (`search` says what it reads; "": none) over every `[data-row]`, which
    `list_table` and `flow_cards` mark, and Esc and click-outside.
    A control with nothing to choose is left out. `headings_sort`: the list's column headings sort it, so the Sort
    menu shows only on a phone, where there are no headings. `noun`: what is listed ("flow")."""
    spec = state.spec
    parts = ""
    if search:
        parts += ('<input type="search" class="filter" data-filter="[data-row]" data-list-search '
                  f'placeholder="{e(search)}" aria-label="{e(search)}" hidden>')
    filled = [f for f in spec.facets if any(state.counts(f, items))]
    if facets := "".join(_facet(state, f, items, len(filled) == 1) for f in spec.facets):
        n = len(state.active())
        parts += _menu("Filter" + (f" <strong>{n}</strong>" if n else ""), facets)
    menus = {}
    for word, key, choices, current in (("Group", "group", spec.groupings, state.group),
                                        ("Sort", "sort", spec.sorts, state.sort)):
        if len(choices) < 2:
            menus[key] = ""
            continue
        used = next(c for c in choices if c.key == current)
        menus[key] = _menu(f'{word}<span class="menu-value">: <strong>{e(used.label)}</strong></span>',
                           "<ul>" + "".join(_option(c.label, state.url(**{key: c.key}), c.key == current)
                                            for c in choices) + "</ul>",
                           "" if key == "group" else "end narrow" if headings_sort else "end")
    parts += menus["group"]
    if len(spec.views) > 1:
        parts += choice("View", [(v.label, state.url(view=v.key), v.key == state.view) for v in spec.views])
    parts += menus["sort"]
    parts += '<span class="note" data-found role="status"></span>' if search else ""
    out = f'<div class="toolbar">{parts}</div>'
    active = state.active()
    if not active:
        return out
    tags = "".join(
        f'<li><a href="{e(state.url(**{f.key: ""}))}" aria-label="Remove filter {e(f.label)}: {e(f.word(v))}">'
        f'{e(f.label)}: {e(f.word(v))} <span aria-hidden="true">✕</span></a></li>' for f, v in active)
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


def _nomatch(noun: str) -> str:
    return f'<p class="empty" data-nomatch hidden>No {e(noun)} matches the search.</p>'


def list_table(state: listview.State[T], bands: Sequence[tuple[listview.Band | None, Sequence[T]]],
               cols: Sequence[ListCol[T]], noun: str, find: Callable[[T], Sequence[str]] = lambda x: ()) -> str:
    """The list as one table: one header row, each group a band that folds (a checkbox: no script), one line a row.
    A list that is not grouped (its band None) has no band line, and every column says its value on each row.
    The first column names the row. `find`: words a row is also found by that it does not show; a search that finds
    it by one says which."""
    one = any(band is None for band, _ in bands)
    folded = {} if one else {i: [len({c.cell(x) for x in found}) == 1 for _, found in bands]
                             for i, c in enumerate(cols) if c.fold and i and c.band != state.group}
    kept = [i for i, c in enumerate(cols) if c.band != state.group and not (i in folded and all(folded[i]))]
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
                    cells += f'<td class="title">{value} <span class="note" data-why></span></td>'
                elif i in folded and folded[i][at]:
                    cells += f'<td class="said"><span class="sr">{value}</span></td>'
                else:
                    cells += f'<td{" class=num" if col.num else ""}{label}>{value}</td>'
            more = "\n".join(find(x))
            search = f' data-search="{e(more)}"' if more else ""
            rows += f"<tr data-row{search}>{cells}</tr>"
        if band is None:
            out += f"<tbody>{rows}</tbody>"
            continue
        said = [fmt.plural(len(found), noun)]
        said += [("all " if len(found) > 1 else "") + cols[i].cell(found[0])
                 for i, same in folded.items() if same[at]]
        anchor = e(_anchor(state, band))
        out += (f'<tbody id="{anchor}" data-group><tr class="band"><th colspan="{len(kept)}" scope="rowgroup">'
                f"{_band(anchor, band.title, said)}</th></tr>{rows}</tbody>")
    return f'<div class="scroll" data-list><table class="t list"><thead><tr>{head}</tr></thead>{out}</table></div>' \
        + _nomatch(noun)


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


TOOLBAR_CSS = """
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.list-summary{position:relative;display:flex;flex-wrap:wrap;align-items:center;gap:0 var(--space-m);
margin:0 0 var(--space-s);font-size:var(--size-note)}
.list-summary p{margin:0;font-size:var(--size-body)}
.list-summary .live{display:contents}
.toolbar{position:relative;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s);margin:0 0 var(--space-s);
font-size:var(--size-note)}
.toolbar input.filter{flex:1 1 200px;max-width:320px;width:auto;min-height:var(--control);margin:0;
padding:0 var(--space-s);font-size:var(--size-note);border-radius:var(--radius-s)}
details.menu>summary{list-style:none;cursor:pointer;display:inline-flex;align-items:center;gap:var(--space-xs);
min-height:var(--control);padding:0 var(--space-s);border:1px solid var(--border);border-radius:var(--radius-s);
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
text-decoration:none;color:var(--fg);overflow-wrap:anywhere;border-radius:var(--radius-s)}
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
nav.choice{display:inline-flex;border:1px solid var(--border);border-radius:var(--radius-s)}
nav.choice a{display:inline-flex;align-items:center;min-height:var(--control);padding:0 var(--space-s);
text-decoration:none;color:var(--fg)}
nav.choice a+a{border-left:1px solid var(--border)}
nav.choice a[aria-current]{font-weight:600;background:var(--track)}
ul.active-filters{list-style:none;margin:0 0 var(--space-s);padding:0;display:flex;flex-wrap:wrap;align-items:center;
gap:var(--space-s);font-size:var(--size-label)}
ul.active-filters a{position:relative;display:inline-flex;align-items:center;gap:var(--space-xs);min-height:var(--space-l);
padding:0 var(--space-s);border:1px solid var(--border);border-radius:var(--radius-s);text-decoration:none;
color:var(--fg)}
ul.active-filters a::after{content:"";position:absolute;inset:calc((var(--space-l) - var(--control))/2) 0}
ul.active-filters a.clear{border-color:transparent;color:var(--ink)}
table.list{font-size:var(--size-note)}
table.list th,table.list td{padding:var(--space-xs) var(--space-s);vertical-align:middle;white-space:nowrap}
table.list td.title a{display:inline-block;max-width:40ch;overflow:hidden;text-overflow:ellipsis;vertical-align:middle;
color:var(--fg);font-weight:600;text-decoration:none}
table.list td.title .note{white-space:normal}
table.list th a{display:inline-flex;align-items:center;min-height:var(--control);color:var(--fg);text-decoration:none}
table.list th a:hover,table.list th a:focus-visible{text-decoration:underline}
table.list td.title a:hover,table.list td.title a:focus-visible{text-decoration:underline}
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
.tag{display:inline-block;padding:0 var(--space-xs);border:1px dashed var(--line);border-radius:var(--radius-s);
font-size:var(--size-label);color:var(--muted)}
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
table.list tr{display:flex;flex-wrap:wrap;align-items:baseline;gap:0 var(--space-s);padding:var(--space-xs) 0}
table.list tr[hidden]{display:none}
table.list th,table.list td{padding:0}
table.list td.title{flex:1 1 100%;max-width:100%;white-space:normal}
table.list td.title a{max-width:100%}
table.list td.said{display:none}
table.list tr.band{border:0;padding:var(--space-s) 0 0}
table.list tr.band th{flex:1 1 100%;padding:0}
}
"""
CSS += TOOLBAR_CSS
```

```js
// plugins/factory/sfactory/ui/html.py, JS: goes first inside the existing keydown listener
  const menu = ev.key === "Escape" && document.querySelector("details.menu[open]");
  if (menu) { ev.preventDefault(); menu.open = false; menu.querySelector("summary").focus(); return; }
```

```js
// plugins/factory/sfactory/ui/html.py, JS: replaces the `document.querySelectorAll("input.filter[data-filter]")` block
document.addEventListener("click", (ev) => {
  document.querySelectorAll("details.menu[open]").forEach((m) => { if (!m.contains(ev.target)) m.open = false; });
});
// text search: hides what doesn't match (data-search: words, one a line, an item is found by but doesn't show; the
// item's [data-why] says which of them found it). A list's search (data-list-search) also opens folded groups, hides
// a group with nothing left and says how many match.
const narrow = (box) => {
  const words = box.value.toLowerCase().split(/\s+/).filter(Boolean);
  const found = [...document.querySelectorAll(box.dataset.filter)];
  found.forEach((el) => {
    const why = el.querySelector("[data-why]");
    if (why) why.textContent = "";
    const seen = (el.textContent + " " + (el.title || "")).toLowerCase();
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

```python
# plugins/factory/sfactory/ui/tokens.py  (the SIZES line, a constant after TAP, and `css_vars`' last part)
SIZES = {"title": "26px", "finding": "19px", "figure": "26px", "body": "15px", "note": "13px", "label": "12px",
         "input": "16px"}  # a text box on a phone: iPhone Safari zooms the page on a smaller one
CONTROL = "32px"  # a toolbar control under a mouse; TAP under a finger (ui.CSS)
# in css_vars():   f"--tap:{TAP}", f"--control:{CONTROL}", f"--page-width:{PAGE_WIDTH}"
```

```python
# plugins/factory/sfactory/ui/fmt.py  (replaces `tokens`)
def tokens(n: float | None) -> str:
    """A count in K, M or B to three figures, so columns of very different sizes stay readable."""
    if n is None:
        return DASH
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(n) >= size:
            v = n / size
            out = f"{v:.2f}" if abs(v) < 10 else f"{v:.1f}" if abs(v) < 100 else f"{v:.0f}"
            return (out.rstrip("0").rstrip(".") if "." in out else out) + suffix  # never "310" cut to "31"
    return f"{n:,.0f}"
```

```js
// engine/engine/desk/pages.py, SCRIPT: replaces the whole live-regions block (comment and IIFE)
// live regions (ui.live): read-only parts of a page, read again while the page is visible; each region's new HTML is
// put in place. A region holding the focus is left alone (and the page is asked for again next time, not as
// unchanged), unless the focus is on a group's fold, which gets it back;
// disclosures and folded groups stay; each region's new interval applies, and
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
          const at = region.contains(document.activeElement) ? document.activeElement : null;
          if (at && !at.dataset.band) { all = false; continue; }
          const was = new Map([...region.querySelectorAll("details > summary")].map((s) => [s.textContent, s.parentElement.open]));
          const folded = [...region.querySelectorAll("input[data-band]")].filter((b) => !b.checked).map((b) => b.dataset.band);
          region.innerHTML = next.innerHTML;
          region.dataset.every = next.dataset.every;
          region.querySelectorAll("details > summary").forEach((s) => {
            if (was.has(s.textContent)) s.parentElement.open = was.get(s.textContent);
          });
          region.querySelectorAll("input[data-band]").forEach((b) => { if (folded.includes(b.dataset.band)) b.checked = false; });
          if (at) [...region.querySelectorAll("input[data-band]")].find((b) => b.dataset.band === at.dataset.band)?.focus({preventScroll: true});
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

In `desk/pages.py`'s `STYLE`, delete the `.sr{...}` rule (`ui.CSS` owns it now).

```python
# engine/engine/desk/pages.py  (after `as_of`)
def read_note(read: Reading[Any] | None, what: str) -> str:
    """How current one reading is, in a list's finding line (ui.read_note); None: not asked for yet."""
    read = read if read is not None else Reading()
    return str(ui.read_note(what, read.age(), read.source, read.error, read.stale()))
```

```python
# engine/engine/factory.py  (beside the other ui import; add "ui_list" to __all__)
from sfactory.ui import listview as ui_list  # noqa: E402
```

```python
# engine/engine/desk/flows_pages.py  (imports that change)
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlencode

from engine import ops, readings
from engine.desk.pages import (base_flow_url, cron_words, e, empty, facts, flow_body, flow_url, layout, lede, link,
                               live_region, mark, part, plural, project_label, read_note)
from engine.factory import flow, flowlib, sdlc, ui, ui_fmt, ui_list
```

`HOW`, `NONE` and `STARTS` stay. `GROUPS`, `SORTS`, `WINDOW`, `flows_url` and `group_of` are deleted.

```python
# engine/engine/desk/flows_pages.py  (after STARTS; replaces VIEWS through `group_of`)
VIEWS = (ui_list.Choice("cards", "Cards"), ui_list.Choice("table", "Table"))
FIGURE_SORTS = (("runs", "Runs"), ("tokens", "Tokens"), ("cost", "Cost"),
                ("avg_tokens", "Tokens per run"), ("avg", "Cost per run"))
METHOD = ("Runs, tokens and cost cover the last {days} days, read from the session transcripts and the run log.",
          "Cost is at API list rates: plan usage, not a bill, except where billed is named.",
          "A turn two flows share counts in each. A “per run” figure is the total ÷ runs.",
          "“no agent”: the flow runs no agent step, so it spends no tokens. “—”: no figure, "
          "because the flow had no runs, was not counted, or its spend is not read yet.")


def start_triggers(entry: flowlib.Entry) -> tuple[Mapping[str, Any], ...]:
    """What starts a flow; one that names nothing is started by hand. The group and the words both read this."""
    return tuple(entry.triggers) or ({"manual": True},)


def department_band(names: dict[str, str]) -> Callable[[flowlib.Entry], ui_list.Band]:
    order = list(names)  # the org's departments in its order, "No department" last

    def band(x: flowlib.Entry) -> ui_list.Band:
        if x.department not in names:
            return ui_list.Band(len(order), "none", NONE)
        return ui_list.Band(order.index(x.department), x.department, names[x.department])
    return band


def starts_band(x: flowlib.Entry) -> ui_list.Band:
    """By the first of sdlc.TRIGGER_KINDS that starts it; only the headings are the page's."""
    kinds = {k for t in start_triggers(x) for k in sdlc.TRIGGER_KINDS if k in t}
    first, kind = next((i, k) for i, k in enumerate(sdlc.TRIGGER_KINDS) if k in kinds)
    return ui_list.Band(first, kind, STARTS[kind])


def from_band(x: flowlib.Entry) -> ui_list.Band:
    if x.home:
        return ui_list.Band(4, f"own-{x.home}", f"{project_label(x.home)}’s own")
    if x.everywhere:
        return ui_list.Band(0, "all", "Every project")
    return (ui_list.Band(1, "some", "Library: some projects") if x.uses
            else ui_list.Band(2, "none", "Library: no project"))


def sort_value(f: flow.Figures | None, sort: str) -> float | None:
    """What a figure sort orders by, largest first; None for a flow that sorts last (no runs, not counted, not read)."""
    if f is None or f.uncounted or not f.runs:
        return None
    return {"runs": f.runs, "tokens": f.tokens, "cost": f.cost, "avg_tokens": f.avg_tokens,
            "avg": f.avg_cost}.get(sort)


def flows_list(view: ops.FlowsView, fig: Callable[[flowlib.Entry], flow.Figures | None]) -> ui_list.Spec[flowlib.Entry]:
    """The Flows list's registry: a new filter is one more `Facet`, a new grouping one more `Grouping`."""
    names = dict(view.departments)
    departments = [ui_list.Choice(d, name) for d, name in view.departments] + [ui_list.Choice("none", NONE)]
    projects = [ui_list.Choice(p, project_label(p)) for p in view.projects] + [ui_list.Choice("none", "No project")]
    return ui_list.Spec(
        "/flows", name=lambda x: x.name, views=VIEWS,
        facets=(ui_list.Facet("department", "Department", departments,
                              lambda x: (x.department if x.department in names else "none",)),
                ui_list.Facet("project", "Project", projects, lambda x: tuple(u.project for u in x.uses) or ("none",))),
        groupings=(ui_list.Grouping("department", "Department", department_band(names)),
                   ui_list.Grouping("starts", "What starts it", starts_band),
                   ui_list.Grouping("from", "Who has it", from_band),
                   ui_list.ONE_LIST),
        sorts=(ui_list.Sort("name", "Name"),
               *(ui_list.Sort(key, label, lambda x, key=key: sort_value(fig(x), key)) for key, label in FIGURE_SORTS)))
```

```python
# engine/engine/desk/flows_pages.py  (replaces `figures_words` through `figures_table`; `SORTED_BY` is deleted)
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


def no_agent(entry: flowlib.Entry) -> bool:
    """None of its steps runs an agent (nor another flow, which may)."""
    return not {"agent", "flow"} & set(entry.shape)


def figure(entry: flowlib.Entry, f: flow.Figures | None, key: str, window: int) -> str:
    """One figure's cell. No data is always "—"; a zero is a number, with what it means on it."""
    if f is None or f.uncounted:
        return str(ui_fmt.DASH)
    if key == "runs":
        return f"{f.runs:,}" if f.runs else f'<span title="No run in the last {window} days">0</span>'
    if not f.runs:
        return str(ui_fmt.DASH)
    if key in ("tokens", "avg_tokens") and not f.tokens and no_agent(entry):
        return '<span title="This flow runs no agent, so it spends no tokens">no agent</span>'
    if key == "billed":
        return str(ui_fmt.usd(f.billed) if f.billed else ui_fmt.DASH)
    return str({"tokens": ui_fmt.tokens(f.tokens), "cost": ui_fmt.usd(f.cost),
                "avg_tokens": ui_fmt.tokens(f.avg_tokens), "avg": ui_fmt.usd(f.avg_cost)}[key])


def name_cell(entry: flowlib.Entry, f: flow.Figures | None) -> str:
    """The row's title, with a tag when some or all of its projects are not in its figures."""
    out = f'<a href="{e(entry_url(entry))}" title="{e(entry.name)}">{e(entry.name)}</a>'
    if f is not None and f.missing:
        names = ", ".join(map(project_label, f.missing))
        short = names if len(f.missing) <= 2 else plural(len(f.missing), "project")
        out += f' <span class="tag" title="{e(names)}">{e(short)} not counted</span>'
    return out


def projects_cell(entry: flowlib.Entry, total: int) -> str:
    """Who has the flow, short enough for one line; the full list is on the flow's page and in the search."""
    if not entry.uses:
        return str(ui_fmt.DASH)
    if len(entry.uses) == total and total > 1:
        out = f"All {total}"
    elif len(entry.uses) > 2:
        out = f"{len(entry.uses)} of {total}"
    else:
        out = e(", ".join(project_label(u.project) for u in entry.uses))
    changed = any(u.how in (flowlib.CHANGED, flowlib.COPY) for u in entry.uses)
    return out + (' <span class="note">· changed</span>' if changed else "")


def department_words(entry: flowlib.Entry, names: Mapping[str, str]) -> str:
    """A flow's department, where no band says it; plain text, the caller escapes."""
    return names.get(entry.department, NONE)


def figures_columns(fig: Callable[[flowlib.Entry], flow.Figures | None], window: int, total: int, billed: bool,
                    departments: Mapping[str, str]) -> list[ui.ListCol[flowlib.Entry]]:
    """The table's columns (billed only when any flow on the page has billed spend; `departments`: each one's name)."""
    def number(label: str, key: str, sort: str = "", hint: str = "") -> ui.ListCol[flowlib.Entry]:
        return ui.ListCol(label, lambda x: figure(x, fig(x), key, window), num=True, sort=sort, hint=hint)

    return [ui.ListCol("Flow", lambda x: name_cell(x, fig(x)), sort="name"),
            ui.ListCol("Department", lambda x: e(department_words(x, departments)), band="department"),
            ui.ListCol("Projects", lambda x: projects_cell(x, total)),
            ui.ListCol("Starts", lambda x: e(starts_words(x)), fold=True),
            number("Runs", "runs", "runs", f"Runs in the last {window} days"),
            number("Tokens", "tokens", "tokens"),
            number("Cost", "cost", "cost", "At API list rates"),
            number("Tokens/run", "avg_tokens", "avg_tokens"),
            number("Cost/run", "avg", "avg"),
            *([number("Billed", "billed")] if billed else [])]
```

`starts_words` loops over `start_triggers(entry)` and ends `return ", ".join(dict.fromkeys(words))`.

```python
# engine/engine/desk/flows_pages.py  (replaces `flows_page`)
def flows_page(settings: EngineSettings, view: ops.FlowsView, github: dict[str, RepoGitHub],
               args: dict[str, str], form: str, figures: Reading[ops.FlowsFigures] | None = None) -> str:
    window = ops.FIGURES_DAYS
    read = figures.value if figures is not None else None
    failed = read is None and figures is not None and bool(figures.error)
    by_flow = read.by_flow if read is not None else {}

    def fig(x: flowlib.Entry) -> flow.Figures | None:
        return by_flow.get((x.home, x.id))

    state = ui_list.State.read(flows_list(view, fig), args)
    cards = state.view == "cards"
    names = dict(view.departments)
    everywhere = sum(x.everywhere for x in view.entries)
    own = sum(bool(x.home) for x in view.entries)
    unused = sum(not x.uses for x in view.entries)
    total = plural(len(view.entries), "flow")
    finding = ("No flows yet." if not view.entries else f"{total} · {unused} attached to no project" if unused
               else f"{total}, each attached to a project")
    method = [line.format(days=window) for line in METHOD]
    method.append(f"By where they come from: {everywhere} in every project, {len(view.entries) - everywhere - own} "
                  f"more in the library, {own} a project’s own.")
    fresh = read_note(figures, f"Spend at list rates over {window} days")
    every = readings.every(*([figures] if figures is not None else []))
    body = notices(args, open_changes(view, github))
    body += str(ui.summary(e(finding), "".join(f"<p>{e(line)}</p>" for line in method) if view.entries else "",
                           live_region("flows-as-of", every, fresh) if view.entries else ""))
    if view.unreadable:
        body += f'<p class="note">{mark("unknown")} Not listed: {e("; ".join(view.unreadable))}</p>'
    if view.entries:
        body += str(ui.toolbar(state, view.entries, "flow", "Search flows or projects", headings_sort=not cards))
    by_key = {(x.home, x.id): x.name for x in view.entries}

    def banded(x: flowlib.Entry) -> list[str]:
        """The department, when only the band says it: a search finds the same flows however they are grouped."""
        return [department_words(x, names)] if state.group == "department" else []

    def hidden(x: flowlib.Entry) -> list[str]:
        """What a row is also found by: its department, every project's name, every flow it calls or is called by."""
        return [*banded(x), *(project_label(u.project) for u in x.uses), *(by_key.get(c, c[1]) for c in x.calls),
                *x.called_by]

    def card(x: flowlib.Entry) -> ui.FlowCard:
        composed = [f'{word} {e(", ".join(names_))}' for word, names_ in
                    (("Calls", [by_key.get(c, c[1]) for c in x.calls]), ("Called by", x.called_by)) if names_]
        return ui.FlowCard(entry_url(x), x.name, x.id, x.shape,
                           [" · ".join([*([] if state.group == "department" else [e(department_words(x, names))]),
                                        from_words(x), projects_words(x, len(view.projects))]),
                            f"Starts {e(starts_words(x))} · {steps_words(x)}", *composed,
                            e(figures_words(fig(x), window, failed))],
                           (*banded(x), *(project_label(u.project) for u in x.uses)))

    live = ""  # the list and its figures; an empty catalogue has none
    if read is not None and read.unread:
        live += f'<p class="note">{mark("unknown")} Spend not counted for {e("; ".join(read.unread))}</p>'
    bands = state.arranged(view.entries)
    if not bands:
        live += empty("No flow matches.", link(state.cleared_url(), "Show all"))
    elif cards:
        live += ui.flow_key()
        live += str(ui.list_cards(state, bands, lambda found: ui.flow_cards([card(x) for x in found]), "flow"))
    else:
        billed = any((f := fig(x)) is not None and f.billed for x in state.shown(view.entries))
        live += str(ui.list_table(state, bands, figures_columns(fig, window, len(view.projects), billed, names),
                                  "flow", hidden))
    if view.entries:
        body += live_region("flows-list", every, live)
    if form and view.projects:
        options = "".join(f'<option value="{e(p)}">{e(project_label(p))}</option>' for p in view.projects)
        body += part("New flow", '<p class="note">Built from one project’s own skills.</p>'
                     f'<form method="get" action="/setup" class="act"><label>Project <select name="project">{options}'
                     '</select></label><button type="submit" class="secondary">New flow…</button></form>')
    return layout("Flows", "/flows", settings, None, body)
```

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
# engine/engine/readings.py  (replaces `every`; the constant goes above it)
FIRST_READ_SECONDS = 5.0  # how often a page asks again while a first read is under way


def every(*reads: "Reading[Any]") -> float:
    """How often a page showing these readings asks again while it is open: as often as its freshest reader, sooner
    while one is being read for the first time (the engine's own state when it shows none)."""
    return min((FIRST_READ_SECONDS if r.read_at is None and not r.error else r.reader.fresh
                for r in reads if r.reader), default=READERS["engine.state"].fresh)
```

```python
# engine/engine/readings.py  (replaces `Kept.ask`)
    def ask(self, key: Hashable, fetch: Callable[[], T]) -> Reading[T]:
        """What is kept for `key`, at once: an old value starts a refresh (as `get`), and a key with no
        value starts its read behind the
        page, which shows it as being read, or why the last try failed (a page of many slow reads, like the Overview,
        never waits for the slowest). Only a key expired by a change, whether its last try failed or not, is read
        again first: a person sees what they just did."""
        with self._lock:
            have = self._reads.get(key, Reading(reader=self.reader))
            changed = key in self._expired  # only a key tried before is ever expired
        if have.read_at is not None or changed:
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

- No colour, font, type size or radius literal outside `ui/tokens.py`. `flows_pages.py` writes no `<table`,
  `<details`, `<input type="search"` or `<nav` for the list.
- `sfactory/ui/listview.py` is standard library only, imports nothing of the engine and writes no HTML.
- Every existing `/flows?...` address keeps working (`view`, `group`, `sort`, `department`, `project`). An unknown
  view, group or sort falls back to the default; an unknown filter value matches nothing and shows as a removable tag.
- Errors: one project unreadable → `unread`, its flows tagged "… not counted" and their missing figures "—". The whole
  read failing → "Spend at list rates over 30 days could not be read: reason" in the finding line, "—" in the table, words on each card. A failed
  read is tried again behind the page, never waited for.
- Without script: menus, filters, sort, view and folding all work; the search boxes stay hidden.
- State is never red against green: chosen values carry ✓ and weight, sort an arrow, tags are words.
- `ui.chips` stays only for the inbox (follow-up 1). No saved views, multi-select, density switch or stored
  preferences.
- Gate: `factory verify`.

### Follow-ups (not built here)

| Task title | What moves |
|---|---|
| Inbox: filter through the list toolbar | chips → `ui.toolbar`; then delete `ui.chips` and `nav.filters` |
| Backlog: filters and grouping on the list page | `form.bfilters` selects → a `Spec`; the date window becomes a filter |
| Runs: list page | a `Spec` for flow, project, state; `list_table` |
| Costs: tables on the list page | grouping and sort through a `Spec`; `list_table` |
| Projects: list page | search and grouping through a `Spec` |

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | `test_defaults_stay_out_of_the_address` | `tests/test_listview.py` | unit | Synthetic spec: `url()` is the path; non-defaults appear in order view, group, sort, facets; `""` removes; unknown key raises |
| 2 | `test_reading_the_query` | same | unit | Unknown view/group/sort → first; unknown filter value kept and `shown` empty; duplicate or reserved key, or no grouping or sort, raises |
| 3 | `test_counts_are_under_the_other_filters` | same | unit | Hand-worked items |
| 4 | `test_a_new_dimension_is_a_registry_entry_and_long_ones_fold` | same | unit | 7 values: no find box; 8 and 80: folded with a find box; a third `Facet` and a new `Grouping` appear in `toolbar` and `list_table` with no other change; zero-count values hidden unless chosen |
| 5 | `test_bands_and_order` | same | unit | `arranged`: bands by order then title; largest first; no value last, by name; no `value` sorts by name |
| 6 | `test_a_sorted_heading_says_its_direction` | `tests/test_design_system.py` | unit | "↑" ascending, "↓" descending, `title` from `hint` |
| 7 | `test_the_table_has_one_header_and_folding_bands` | `tests/test_listview.py` | unit | One `<thead>`; one `tbody[data-group]` and checkbox per group; a shared `fold` value said in the band and `sr` in cells; a column uniform in every group is absent; `find` words in `data-search`; a hidden no-match line; values escaped |
| 7a | `test_one_list_has_no_bands` | `tests/test_listview.py` | unit | A grouping without `of`: `arranged` is one `(None, items)` sorted across what would be groups, and empty when nothing shows; `list_table` has one `tbody`, no band, checkbox or `data-group`, and a `fold` column is there with each row's value even when all agree; a column with `band` is absent under that grouping only; `list_cards` has no band |
| 8 | `test_the_toolbar_is_one_line_and_needs_no_script` | same | unit | Order search, Filter, Group, view, Sort; every choice an `<a href>`; `headings_sort` marks Sort `narrow`; tags only when filtering, "Clear all" only with two, "1 of 4 flows"; `summary` puts the method in a closed `details` |
| 9 | `test_a_page_draws_no_list_of_its_own` | `tests/test_design_system.py` | unit | Every module in `PAGES`: no `class="(toolbar\|menu\|active-filters\|list-summary)`, no `<tbody`, `<div` or `<input` tag with `data-group`, `data-band` or `data-row`, no `ui.chips(` or `class="bfilters`, except `ui.chips(` in `inbox_pages.py` and `bfilters` in `backlog_pages.py`; `flows_pages.py` has no `<table`, `<details`, `type="search"`. Seen failing on a hand-written band; the live-refresh script in `pages.py`, which reads `input[data-band]`, passes |
| 10 | `test_the_list_is_compact_and_fits_a_phone` | same | unit | `STYLESHEET` matches every `*_CSS` constant (`(?:STYLE\|CSS\|[A-Z]+_CSS)`), so the two existing stylesheet tests parse and guard `TOOLBAR_CSS` and `FLOW_CSS` too; controls are `min-height:var(--control)`; under `(pointer:coarse),(max-width:640px)` `--control` is `var(--tap)`; search box is `var(--size-input)` at ≤640px; a heading link is `--control` tall; the tags' click area is too; no menu panel is placed from its button at ≤900px; a phone row wraps and hides `td.said`; `tr[hidden]` stays hidden. `tokens` of 310000, 100000, 200e6 read "310K", "100K", "200M" |
| 11 | `test_the_cli_waits_for_the_figures` | `engine/tests/test_flows_desk.py`, `FlowsFiguresServedTest` | integration | Seeded as #380's test 12: `upgrade` in web and api, one turn of 1M Opus input tokens each at $4 a million, one run in web. `cli.cmd_table(None, settings, parser().parse_args(["get", "/flows"]))` prints 1 run, 2,000,000 tokens, $8.00, empty `figures_unread`, a `figures_as_of`; `get /` names `figures_as_of` |
| 12 | `test_usage_of_takes_the_skills_it_is_given` | `tests/test_flow.py` | unit | With `skills=`, `stage_skills` is not called |
| 13 | `test_asking_after_a_failed_first_read_does_not_wait` | `engine/tests/test_readings.py` | unit | Inside the retry window `ask` returns the old error without fetching; past it (`fresh=0`, `retry=0`) returns at once while the fetch, blocked on an Event, has started; released, `peek` holds the value. After a failed first read and `expire()`, `ask` returns the new value |
| 13a | `test_a_first_read_is_asked_for_again_soon_and_said_in_a_line` | same | unit | `every` is 5 for a reading never read, the reader's `fresh` once read or failed, the smaller of two; `pages.read_note` for being read, failed with its reason, stale, not current and current ("Spend, read 2 min ago") |
| 14 | Updates to #380's page tests | `engine/tests/test_flows_desk.py` | unit | Anchors `department-<id>`; `row_names` is `<td class="title"><a href="[^"]*" title="[^"]*">([^<]*)</a>`; the search box reads `[data-row]`; `section` reads to the next `data-group`, as cards fold with the same band; tests of `figures_table` render `flows_page({"view":"table"})`; "—" where "Not counted", "Being read", "None" were; no "Runs, 30 days" heading |
| 15 | `test_a_row_holds_what_the_search_reads` | same | unit | A flow's row `data-search` names every project (also when the cell says "All 2") and each called flow; a department's name finds the same flows in every grouping, in cards and table: in `data-search` when grouped by department, in the shown text otherwise |
| 16 | `test_the_list_and_its_age_are_live` | same | unit | `live-flows-as-of` and `live-flows-list` with `data-every="5"` while being read, the reader's interval once read; the toolbar is in neither |
| 17 | `test_one_projects_failure_never_fails_the_reading` | same (`FlowsFiguresServedTest`) | integration | Seeded as test 11, `now=` fixed. `flow_figures` raising for `local/api`: `unread` names api once, `upgrade` counted in web alone (1 run, $4.00, `missing` api); the same for `stage_skills` |
| 18 | `test_a_failed_read_says_so_everywhere` | same | unit | `Reading(error=...)`: no "being read"; the finding line gives the reason; table figures "—"; each card "Spend could not be read" |
| 19 | `test_the_finding_is_one_line_and_the_method_folded` | same | unit | Hand-built view of 6 flows, 2 attached to none: "6 flows · 2 attached to no project", and `project=none` lists those 2; none: "6 flows, each attached to a project"; the method (with 2, 3, 1 by origin) inside `details.about`; no entries: "No flows yet.", no toolbar, live region or method |
| 20 | `test_each_grouping_holds_every_flow_once` (changed) | same | unit | A flow with no trigger sits in "By hand" |
| 21 | `test_the_desk_warms_the_figures` | same (`FlowsFiguresServedTest`) | integration | Seeded as test 11, `ops.ci_snapshot` patched too (the warm-up reads CI through the machine's `gh`). `Desk(lambda: settings, background=False).warm()` (`no_github`): `readings.of("flows.figures").peek("all").value` holds `upgrade` with 1 run, 2,000,000 tokens, $8.00 |
| 22 | `test_the_sort_orders_each_group_in_both_views` (extended) | same | unit | An uncounted and an unread flow sort last, by name, under `sort=cost`; `sort=avg_tokens` orders by tokens per run, on figures where no other sort gives that order (A: 4 runs, 4,000 tokens, $8; B: 1 run, 2,000 tokens, $1: B first, while runs, tokens, cost, cost per run and name put A first), and every figure heading but Billed is a link |
| 22a | `test_one_list_sorts_every_flow_together` | `engine/tests/test_flows_desk.py` | unit | `view=table&group=none&sort=cost`: every `view.entries` name once (`row_names`, and `card_names` in cards), in one cost order in which the departments interleave, flows with no figure last, by name; no `data-group`, a Department column ("No department" where none); the cards say the department; the column and the words are there under `group=starts` and `group=from` too; no `group` in the address still groups by department, without them |
| 23 | `test_zero_and_nothing_read_apart` | same | unit | 29 runs, 0 tokens, script-only flow: "29", "no agent" in both token columns, "$0"; with an agent step: "0"; no runs: "0" then "—"; no "None" anywhere; all flows "by hand": no Starts column and each band says it |
| 23a | `test_a_cell_names_its_projects_shortly` | `engine/tests/test_flows_desk.py` | unit | Hand-built entries over 5 projects: no use "—", one its name, two "a, b", three "3 of 5", five "All 5", one changed adds "· changed"; figures missing 2 projects tag "a, b not counted", missing 3 "3 projects not counted", the tag's `title` naming all |
| 24 | `test_the_search_finds_what_the_components_draw` | `tests/test_page_scripts.py` | unit | `ui.JS` under node over a small document built from the HTML of `ui.toolbar` with `list_table`, then with `list_cards` (Python's `html.parser` to JSON; the stub answers only the selectors the script uses and throws on any other). With `ONE_LIST` too: search and no-match line work with no group to hide. In both: `[data-row]` is one element per item and no band; a word only in `data-search` keeps the row and writes "matches …"; an empty group hides; no-match line; "1 matches the search"; `data-searching` set and cleared. The stylesheet hides folded rows and folded cards only without `data-searching` |
| 24a | `test_esc_and_a_click_outside_close_a_menu` | same | unit | Esc with a menu open closes it and focuses its button; with none open it still closes the panel; a click outside closes the menu, one inside does not |
| 24b | `test_the_live_refresh_keeps_what_the_reader_did` | same | unit | The live-regions block, cut from the text of `engine/engine/desk/pages.py` (no import: this CI job has no engine dependencies; a missing block fails), with stubbed `fetch` and `setTimeout`: closed disclosure and unchecked band stay so; next wait is the new `data-every`; a focused region is left alone and no `If-None-Match` follows, but one focused on a fold is replaced and the fold focused again; `factory:updated` fires; a failure doubles the wait |
| 25 | `DeskLinksTest` | `engine/tests/test_desk_links.py` | end-to-end | The addresses opened include one with a department and a project, and every `view`, `group` and `sort` choice linked |

Existing fixtures to reuse: `Fixture`, `figures_of`, `card_names`, `row_names`, `SEEN`, `no_github`, `Served`,
`tests/isolation.py`. `ops.flows_figures` calls pass `now=` except where data is seeded against the real clock. Each new
test is seen failing once first. The scripts run under node (`need_node`: skipped where missing, a failure in CI).

Served-page and stylesheet tests (7-10, 16, 22a, 23) check the structure; the looks below are what a person would
see. This project has no `[look] serve` yet, so the run records them as not taken and lists the criteria left
unverified, and the principal's review of [mockup.html](mockup.html) stands in.

## Looks

```toml
[[look]]
id = "flows-list"
page = "/flows"

[[look]]
id = "flows-grouped-table"
page = "/flows?view=table"

[[look]]
id = "flows-one-list"
page = "/flows?view=table&group=none&sort=cost"
```

## Implementation Checklist

1. [x] Write `tests/test_listview.py` (tests 1-5, 7, 7a, 8) and see it fail.
2. [x] Create `plugins/factory/sfactory/ui/listview.py`.
3. [x] In `tests/test_design_system.py` widen `STYLESHEET` to every `*_CSS` constant, write tests 6, 9, 10 and see them fail.
4. [x] Move `need_node` to `tests/isolation.py` and use it from `tests/test_reports.py`.
5. [x] Write tests 24 and 24a in `tests/test_page_scripts.py` and see them fail.
6. [x] Change `plugins/factory/sfactory/ui/tokens.py` and `plugins/factory/sfactory/ui/fmt.py`.
7. [x] Change `plugins/factory/sfactory/ui/html.py`: imports, `Col`, `_head`, `FlowCard`, `flow_cards`, the list components, CSS and JS.
8. [x] Export `ui_list` in `engine/engine/factory.py`.
9. [x] Write tests 13 and 13a in `engine/tests/test_readings.py`, see them fail, then change `every` and `Kept.ask` in `engine/engine/readings.py` and add `read_note` to `engine/engine/desk/pages.py`.
10. [x] Write test 12 in `tests/test_flow.py` and test 17 in `engine/tests/test_flows_desk.py`, see them fail, then change `plugins/factory/sfactory/flow.py` and `engine/engine/ops.py`.
11. [x] Write test 11 in `engine/tests/test_flows_desk.py`, see it fail, then change `engine/engine/cli.py` and `engine/engine/api.py`.
12. [x] Write test 24b in `tests/test_page_scripts.py`, see it fail, then replace the block in `engine/engine/desk/pages.py` and delete its `.sr` rule.
13. [x] Write or change tests 14-16 and 18-23a (with 22a) in `engine/tests/test_flows_desk.py` (see 21 fail with the warm-up call removed).
14. [x] Rebuild the list in `engine/engine/desk/flows_pages.py`.
15. [x] Add test 25's assertion to `engine/tests/test_desk_links.py`, see it fail, then change the crawl keys.
16. [x] Write in `docs/designs/design-system.md` a section "A list page" (finding line, toolbar, table, registry, the 7-value fold, "One list", control sizes, "—" and zero, phone and no-script rules, the research's "Taken" with links, the follow-ups), add the parts and `ui/listview.py` to "The parts", and say under "A page is three layers" that a list states its finding with `summary`.
17. [x] Update the Flows page paragraph in `docs/designs/desk.md`, and §5 of `docs/designs/platform.md`: an age is shown by `ui.reading`, `ui.as_of` or, in a finding line, `ui.read_note`; a live region may hold view-only state (disclosures, folded groups), which the script keeps, and focus on a fold does not hold a refresh back; it asks sooner during a first read; `factory:updated` follows each refresh. Say the same of view-only state in `ui.live`'s docstring.
18. [x] File the five follow-ups as tasks (`new_task` in `factory config`) and link them from that section; when the run cannot reach the tracker, give their titles in its report.
19. [x] Run `factory verify` and fix what it reports.

## Acceptance Criteria

- [ ] Above the table there is one finding line and one toolbar line (search, Filter, Group, Cards/Table, Sort), plus a tag line only while filtering (test 8, look:flows-list). Not verified: no `[look] serve`, so no look was taken.
- [x] The method of counting is in a closed disclosure, not on the page (test 19).
- [x] A new `Facet` or `Grouping` in `flows_list` needs no other markup (test 4); 80 departments render in the same menu.
- [ ] The table has one header row, one-line rows and folding group bands (test 7, look:flows-grouped-table). Not verified: no `[look] serve`, so no look was taken.
- [ ] Group → "One list" shows every flow in one table with no group lines, a heading sorts all of them together, and each row says its department, as it does under every grouping but Department (tests 7a, 22a, look:flows-one-list). Not verified: no `[look] serve`, so no look was taken.
- [x] No cell says "None"; no data is "—"; a script-only flow with runs says "no agent" (test 23).
- [x] A search shows its matches in a folded group, in the cards and in the table (test 24), and a department's name finds the same flows in every grouping (test 15).
- [x] A value shared by a whole group is said once (test 7, 23).
- [x] In the table view at desk width there is one sort control, the headings (tests 8, 10).
- [x] Controls and sort headings are `--control` tall under a mouse and `--tap` under a finger or at ≤640px; a filter tag looks smaller but its click area is as tall (test 10).
- [x] `flows_pages.py` has no list markup of its own, and no page but the named two narrows a list another way (test 9).
- [x] Every filter, group, sort and view choice is a link (test 8).
- [x] `factory engine get /flows` prints figures when they can be read (test 11).
- [x] 310,000 tokens read "310K" (test 10).
- [x] The thirteen findings are fixed as the findings table says (tests 5-7, 11-13, 15-25).
- [x] `docs/designs/design-system.md` describes the list page, its sources and the follow-ups.

## Open Questions

- [ ] Controls are 32px tall under a mouse, while the data-presentation skill says tap targets are at least 44px. Recommended: accept (44px stays under a finger and at phone width), because 44px controls are what reads as big; the skill's line can then say "under a finger" in its own change.
- [ ] Should the table become the default view? Recommended: not in this task, because the earlier Flows design chose cards; it is one line (`VIEWS` order) if wanted.
- [ ] Should a filter take several values at once? Recommended: not now; no link needs it, and `State.chosen` can become a set without changing a page.
- [ ] Are named saved views wanted? Recommended: not now; the address already is the view.
- [ ] Should typed search survive a click on a menu choice? Recommended: no; it is a quick local narrowing.
- [ ] Should this be split (list components; findings)? Recommended: no; the components decide how findings 2, 3 and 5-8 are fixed.
- [ ] In one list, should Department, Projects, Starts and Billed sort too? Recommended: not in this task; the ask is to sort all flows together, and Flow, Runs, Tokens, Cost, Tokens/run and Cost/run do that. Billed would be one `Sort` entry; the three in words need `Sort` to take a text key first. Group and Filter by department answer most of what sorting by it would.
- [x] One list without grouping (asked at approval, with the go-ahead): a choice of the Group menu, `group=none`.
- [x] Sort in the toolbar and in the headings: one per presentation (headings for the desk table, the menu for cards and phones).
- [x] The task store could not be opened in this run (sandbox); the ask was read from GitHub issue 398 (no comments) and the person's words in this run.
- [ ] (build) `engine/tests/test_flow_desk.py` is not in the file table, but its pinned HTML of a project's flow page held the token bug ("48K" for 480,000 tokens). Recommended, and done: re-pin its two page hashes, as the file's own comment asks; those two cells are the only difference.
- [ ] (build) Test 25's assertion also passes with the old crawl keys. Recommended, and done: keep it, and add a small unit test beside it (`CrawlTest`) that fails with the old keys (a filter linked only from the table was never opened).
