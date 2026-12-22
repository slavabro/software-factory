# #432: Design system after Temporal's UI: tokens, frame, components

**Design:** reviewed

## Description

The Desk's look and arrangement (serif findings, an 1100px column, eleven flat links in a two-row bar, three filter
systems, no way to see one project) are to follow Temporal's Web UI where it fits the factory, so it reads like one
tool. This is part 1 of #431: the system is defined and put in the shared parts (`ui/tokens.py`, `ui/html.py`,
`ui/listview.py`, a new `ui/frame.py`). Every page takes the new colour, type, frame, sidebar, project places and table
style at once; rearranging each page's own content is #434.

The approval artifacts are [mockup.html](mockup.html) (every main screen; see "The mockup" below) and the proposed [design-system.md](../design-system.md), which replaces
`docs/designs/design-system.md`. The second file holds the reasoning: what the Desk is for, what is taken from Temporal
and what is not, navigation, how a thing opens, table or cards, and each list's views and grouping.

### The mockup

The principal's comment at the merge decision (2026-12-21, also on issue #432):

> I want a mockup as close as possible to our real system, to see how it would look, not just one screen; today I can't
> even see the mockup, it is broken.

It was broken because it switched screens by script, and the Desk shows a page with no script. Now:

- **Drawn by the Desk itself.** The real server and page functions of this branch, over two sample repos (ours by name)
  with a sample run log, tasks, CI, production and spend; so it uses the shared UI parts and the Desk's own stylesheet.
  Times, results and costs are made up.
- **Every main screen:** Overview, Inbox (and one decision open), Backlog, Runs, a project (Backlog, Setup, CI and
  Production tabs), All projects, CI, Production, Flows, one run, Costs, System and Machines, a bad day (engine stopped,
  runs off), and the phone's menu open.
- **Nothing to switch.** Each screen is drawn at desk (1280px) and phone (390px) width, in light and dark, one under the
  other, with a list of links at the top. No script, form, frame or load: `factory page check` passes on it.
- **What ships now and what comes later is said on each screen.** Backlog, Runs and All projects are arranged as #434
  proposes; Flows is today's table view, which #434 makes the first one; the rest is what this change ships.

### What this rests on

- **Deciding is the main use.** Of the 87 changes the action log records from the Desk on this machine (2026-12-20), 58
  are answers to waiting decisions.
- **Temporal's UI**, read from its source at v2.60.1: a sidebar, a namespace picker that scopes everything, tables with
  quick views and "Add filter", no group-by, no card view, details on their own pages, a bottom bar on a phone.
- **What is wrong today**, from reading every page: `/run`, `/flow`, `/add-step`, `/skill` and `/setup` light the
  "Projects" link; one project's state is spread over five pages with three address forms; Flows, Backlog and Inbox each
  have their own filter controls; Runs stops at 20 with no filter; `?open=`, `?task=` and `:target` panels and a
  separate `/decide` page show details four ways.

### Built here and by #434

| Seen in the mockup | Built by |
|---|---|
| Colours, type, sidebar with its sections and projects, waiting count, project tabs, bottom bar on a phone, System tabs, the lit item, framed tables, wider panel | #432 (every page at once) |
| Quick views, paging, grouping by day, row menus, the Flows table (one list) as default, all Backlog as one list of tasks, All projects as a table | components in #432, shown on `/design`; put on those pages by #434 and #400 to #404 |
| Not drawn: Costs as tabs, the Inbox's Waiting and Answered tabs | #434 |

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/ui/tokens.py` | Modify | Temporal palette, pill and table fills, sans only, new sizes, 4px radius, frame sizes |
| 2 | `plugins/factory/sfactory/status.py` | Modify | A `done` tone (teal); `mark()` takes a class so a pill is a mark; `URGENCY`, the tones' one order |
| 3 | `plugins/factory/sfactory/ui/listview.py` | Modify | Quick views, server search `q`, paging, page size, hidden columns |
| 4 | `plugins/factory/sfactory/ui/html.py` | Modify | `pill`, `status_counts`, `button_link`, `menu`, `row_menu`, `tabs`, `Fold`, quick views, search form, footer, columns, bulk; framed table style; form controls |
| 5 | `plugins/factory/sfactory/ui/frame.py` | Create | The frame: sidebar in sections, top bar (bottom on a phone), page head, and their CSS |
| 6 | `engine/engine/desk/pages.py` | Modify | `NAV` in sections; `layout()` draws the frame, a project's head and tabs, and the top bar's status; each page lights its own item or its project, with one way back instead of breadcrumbs; Runs and Projects take one project; Engine and Fleet tabs; no production is an empty state; live refresh keeps state; styles the system owns are deleted; `design_page()` |
| 7 | `engine/engine/desk/design_page.py` | Create | The body of `/design`: every component with sample data |
| 8 | `engine/engine/desk/preview.py` | Create | Serves `/design` with no engine, for `[look]` |
| 9 | `engine/engine/desk/server.py` | Modify | `/design` route; the frame's reading; `?project=` on `/runs` and `/projects`; a project without `[deploy]` answers 200; the repo redirects say `about`; assets from `desk/assets.py` |
| 10 | `engine/engine/desk/flows_pages.py` | Modify | `flows_list` declares `words`; `list_table` no longer takes `find`; a project filter shows the project's place; the library flow's way back |
| 11 | `engine/engine/desk/backlog_pages.py` | Modify | `var(--serif)`, `var(--radius-s)` removed; each page passes its project and its tab or way back; `backlog_url` builds on `project_url` |
| 12 | `plugins/factory/sfactory/costpage.py` | Modify | `var(--serif)` removed; its own last-row and edge-padding table rules deleted (the framed table owns them) |
| 13 | `plugins/factory/sfactory/reports/page.py` | Modify | `var(--radius-s)` → `var(--radius)` |
| 14 | `.factory.toml` | Modify | `[look] serve` starts the preview |
| 15 | `docs/designs/design-system.md` | Modify | Replaced by this folder's `design-system.md` |
| 16 | `docs/designs/432-design-system-after-temporal-s-ui-tokens-frame-components/design-system.md` | Delete | Moved by row 15 |
| 17 | `plugins/factory/skills/data-presentation/SKILL.md` | Modify | "figure in the serif" / "serif for titles and figures" → display size; "breadcrumbs" → "the way back" |
| 18 | `tests/test_design_system.py` | Modify | Frame, tokens, contrast, new components |
| 19 | `tests/test_listview.py` | Modify | New list behaviour; `find` → `Spec.words`; "Add filter" |
| 20 | `tests/test_page_scripts.py` | Modify | `find` → `Spec.words`; the search's words across pages |
| 21 | `tests/test_status.py` | Modify | The `done` tone and the pill class |
| 22 | `engine/tests/test_desk_design.py` | Create | `/design`, the frame and the preview server |
| 23 | `engine/engine/factory.py` | Modify | Re-export `ui_frame` |
| 24 | `engine/tests/test_desk_links.py` | Modify | `NAV` items and their titles; every framed page the crawl reads lights at most one item, and one with a place exactly one; the crawl counts paging and column links one value at a time |
| 25 | `engine/engine/desk/assets.py` | Create | The one stylesheet and script the Desk and the preview serve |
| 26 | `engine/engine/readings.py` | Modify | The `frame` and `frame.health` readers |
| 27 | `engine/engine/ops.py` | Modify | `FrameState`, `frame_state()` |
| 28 | `plugins/factory/sfactory/reports/layout.py` | Modify | Urgency read from `status.URGENCY`; its own `TONES` deleted |
| 29 | `tests/test_reports.py` | Modify | `layout.TONES` → `status.URGENCY` covers every tone in use |
| 30 | `docs/designs/desk.md` | Modify | "the figure in the serif" → "the figure at display size" |
| 31 | `engine/tests/test_desk.py` | Modify | The current nav item is matched by address, `aria-current` and word; the flow page links its project's place, not `/projects#…` (its `class="back"` link, in `<main`); the spend-switch mark is looked for in `<main`; the repo redirects |
| 32 | `engine/tests/test_ci_desk.py` | Modify | The current nav item, the same way; what an action is called with stays asserted as it is (plain `EngineSettings`) |
| 33 | `engine/tests/test_production.py` | Modify | "No button on a read-only page" looks in `<main` (the frame has a menu button) |
| 34 | `engine/tests/test_flows_desk.py` | Modify | "Folded behind Change" looks in `<main` (the frame has a `<nav>` of its own) |
| 35 | `plugins/factory/sfactory/runlog.py` | Modify | `recent(limit, project)` |
| 36 | `tests/test_runlog.py` | Modify | One project's latest runs |
| 37 | `engine/engine/desk/ci_pages.py` | Modify | Each page passes its project and its tab or way back; `project_url` becomes `ci_url` |
| 38 | `engine/engine/desk/act_pages.py` | Modify | The confirm page's place comes from where it goes back to |
| 39 | `engine/engine/desk/inbox_pages.py` | Modify | `/decide`'s way back is the page head's |
| 40 | `engine/tests/test_flow_desk.py` | Modify | The way back above the title is the back link, not breadcrumbs; the `PINNED` digests are taken again, because "done" and "passed" change tone (`mark neutral` → `mark done`), after a diff shows only intended changes |
| 41 | `engine/tests/test_backlog_engine.py` | Modify | "1 waits for you" is looked for in `<main`: the top bar says it on every page |

## Technical Design

```
tokens.py ──> html.py (CSS, components) ──> frame.py (frame, page head)
                 ^                               ^
listview.py ─────┘                               │
                      desk/pages.layout ─────────┘ <── every Desk page
                      desk/design_page.body ──> /design (desk, and desk/preview)
```

| Decision | Choice | Rationale |
|---|---|---|
| Approaches | (a) tokens only, (b) **tokens, frame, navigation and components in the shared parts**, (c) rebuild every page now. Took (b) | (a) leaves nothing for pages to move onto; (c) is #434 |
| Palette | Temporal's exact page, surface, text, muted and accent; state tones chosen to pass 4.5:1 | The task's default choice; checked by test |
| Project scope | **Projects are sidebar items with tabs**, not a top-bar picker | Temporal's picker scopes isolated namespaces. Here one inbox and one budget span projects, and a remembered scope would hide a decision. The task names a picker: see Open Questions |
| A project's place | The existing pages with `?project=`, under one head and tabs; clicking a project opens its Backlog | No new page or route; the address holds the place |
| What lights | A page about one project lights that project, whichever list you came from; its back link leads to the project's tab | One rule, held in `layout`; the browser's Back still returns to the list |
| Sidebar | Five sections; Engine and Machines are one item, System, with tabs | Eleven flat links had no order; the two are both the factory's own machinery |
| Phone | The top bar moves to the bottom by CSS | Temporal's bottom bar, with one component tree |
| Table or cards | Table, unless the shape is the information (board, flow cards) | design-system.md, "Table, queue, board or cards" |
| Panel | One panel, up to 720px, for things worked through in a list; a page for things with tabs | A decision is read with its documents; 640px is narrow for that |
| Frame module | New `ui/frame.py`, not more of `html.py` | `html.py` is 1400 lines; the frame has one duty |
| What the frame reads | Two kept `local` readings: the projects with what waits for a person (by the inbox's reader), and the engine's health, asked without waiting | `pages.py` does no I/O; a change expires local readings, so an answer shows at once |
| Search across pages | The box becomes a GET form: typing narrows the page, Enter searches the list on the server | A client-only search would silently miss rows on other pages |
| Page size | Default 100; 25, 50, 100 offered | No list today changes what it shows |
| State over a live refresh | Folds and ticks carry `data-keep`, a key of their own; a region with an open row menu is left until next time | What the reader opened or ticked is not lost, nor put on another row |
| A row's menu | A popover placed from its button | A disclosure inside the table's scrolling frame is cut off at the last rows |
| Pills | `pill()` = `mark()` with a fill, not a second state vocabulary | `status.py` stays the one owner of words and shapes |
| `/design` | A route outside the sidebar | It is for whoever builds pages, not for daily use |
| `[look] serve` | A preview server with `/design` only, no engine, no token, loopback | The task asks screenshots of each PR; only the look step can take them. Serving live pages needs fixtures for the whole Desk (#382 left that out) |

Data flow of a list request: `server` → `State.read(spec, args)` → `state.paged(items)` → `ui.toolbar` +
`ui.list_table(state, page.bands, cols, noun, page=page)`. No stored data changes; no workflow changes (every change
still goes through `/confirm` and its flow run).

### Code Examples

```python
# plugins/factory/sfactory/ui/tokens.py  (the module docstring's colour paragraph: "Colours are Temporal's Web UI's.
# Red-green safe (CLAUDE.md rule 6): every tone that carries meaning comes with a shape and a word
# (sfactory/status.py)."; everything below the docstring is replaced by this)
from __future__ import annotations

# name → (light, dark)
COLOURS: dict[str, tuple[str, str]] = {
    "bg": ("#ffffff", "#111111"),  # the page
    "card": ("#fbfbfa", "#191919"),  # a raised surface: sidebar, top bar, panels, menus
    "fg": ("#1e1d1b", "#fbfbfa"),  # text
    "muted": ("#544e4c", "#c3c2bb"),  # labels, notes, structure
    "border": ("#1e1d1b1f", "#fbfbfa24"),  # thin translucent borders
    "line": ("#8d8986", "#7b7975"),  # a step's outline and the connectors between steps
    "track": ("#efeeec", "#2a2a28"),  # the empty part of a bar; hover
    "head": ("#f1f0ee", "#222221"),  # a table's header row
    "stripe": ("#f7f7f5", "#161616"),  # every other table row
    "accent": ("#3e63dd", "#3e63dd"),  # the primary button's fill
    "on-accent": ("#ffffff", "#ffffff"),
    "ink": ("#3a5bc7", "#9eb1ff"),  # links, in use, running
    "done": ("#00705f", "#0bd8b6"),  # done (teal)
    "ok": ("#1e1d1b8c", "#fbfbfa8c"),  # fine: deliberately quiet (a meter within budget)
    "warn": ("#8f5300", "#ffca16"),  # attention (amber)
    "danger": ("#c01048", "#ff92ad"),  # failed (crimson)
    "pill-info": ("#e6edfe", "#182449"),
    "pill-done": ("#e0f5ef", "#0d2d2a"),
    "pill-attention": ("#fff1c2", "#302008"),
    "pill-negative": ("#ffe6ec", "#3a141e"),
    "pill-neutral": ("#efeeec", "#2a2a28"),
    "scrim": ("rgb(0 0 0 / .28)", "rgb(0 0 0 / .5)"),
    "shadow": ("rgb(0 0 0 / .12)", "rgb(0 0 0 / .4)"),
    "tint-agent": ("hsl(213 55% 86%)", "hsl(213 34% 19%)"),
    "tint-script": ("hsl(0 0% 95%)", "hsl(0 0% 19%)"),
    "tint-human": ("hsl(45 65% 94%)", "hsl(38 45% 13%)"),
    "tint-production": ("hsl(350 35% 89%)", "hsl(350 35% 13%)"),
    "tint-flow": ("hsl(280 45% 93%)", "hsl(265 25% 13%)"),
}
FONTS = {
    "sans": 'system-ui,-apple-system,"Segoe UI",Roboto,sans-serif',  # everything read
    "mono": "ui-monospace,SFMono-Regular,Menlo,monospace",  # commands, paths, IDs, payloads
}
SIZES = {"title": "24px", "finding": "14px", "figure": "24px", "body": "14px", "note": "12px", "label": "12px",
         "input": "16px"}  # a text box on a phone: iPhone Safari zooms the page on a smaller one
SPACE = {"xs": "4px", "s": "8px", "m": "14px", "l": "22px", "xl": "32px"}
RADIUS = "4px"
TAP = "44px"  # the smallest target a finger hits
CONTROL = "32px"  # a toolbar control under a mouse; TAP under a finger (ui.CSS)
SIDE_WIDTH = "208px"  # the sidebar
TOP_HEIGHT = "48px"  # the top bar
PANEL_WIDTH = "720px"  # the panel beside a list, at most


def css_vars() -> str:
    """The tokens as CSS custom properties, light by default and dark under the reader's preference."""
    light = ";".join(f"--{k}:{v[0]}" for k, v in COLOURS.items())
    dark = ";".join(f"--{k}:{v[1]}" for k, v in COLOURS.items())
    rest = ";".join([*(f"--{k}:{v}" for k, v in FONTS.items()), *(f"--size-{k}:{v}" for k, v in SIZES.items()),
                     *(f"--space-{k}:{v}" for k, v in SPACE.items()), f"--radius:{RADIUS}", f"--tap:{TAP}",
                     f"--control:{CONTROL}", f"--side-width:{SIDE_WIDTH}", f"--top-height:{TOP_HEIGHT}",
                     f"--panel-width:{PANEL_WIDTH}"])
    return (f":root{{{light};{rest};color-scheme:light dark}}\n"
            f"@media (prefers-color-scheme:dark){{:root{{{dark}}}}}\n")
```

```python
# plugins/factory/sfactory/status.py  (changes)
NEUTRAL, INFO, ATTENTION, NEGATIVE, DONE = "neutral", "info", "attention", "negative", "done"  # tones
URGENCY = (DONE, NEUTRAL, INFO, ATTENTION, NEGATIVE)  # every tone, rising: what decides a report's page (reports/layout)
# in STATUSES: the tone of "done" and of "passed" becomes DONE; every other row is unchanged


def mark(key: str, word: str | None = None, cls: str = "") -> str:
    """HTML: the icon and the word (escaped), toned. The icon is decorative to a screen reader, the word is not.
    `cls`: how it is drawn besides (a pill)."""
    s = status(key)
    extra = f" {html.escape(cls)}" if cls else ""
    return (f'<span class="mark {s.tone}{extra}" data-state="{html.escape(s.key)}"><svg viewBox="0 0 24 24" '
            f'aria-hidden="true">{s.icon}</svg><span>{html.escape(word or s.word)}</span></span>')


MARK_CSS = """
.mark{white-space:nowrap}
.mark svg{width:1em;height:1em;vertical-align:-0.15em;margin-right:.3em;fill:none;stroke:currentColor;stroke-width:2;
stroke-linecap:round;stroke-linejoin:round}
.mark.neutral{color:var(--muted)}.mark.info{color:var(--ink)}.mark.attention{color:var(--warn)}
.mark.done{color:var(--done)}.mark.negative{color:var(--danger);font-weight:600}
.mark.pill{display:inline-block;padding:0 var(--space-s);border-radius:999px;font-size:var(--size-label);
line-height:20px}
.mark.pill.neutral{background:var(--pill-neutral)}.mark.pill.info{background:var(--pill-info)}
.mark.pill.done{background:var(--pill-done)}.mark.pill.attention{background:var(--pill-attention)}
.mark.pill.negative{background:var(--pill-negative)}
"""
```

```python
# plugins/factory/sfactory/reports/layout.py  (`TONES` is deleted; `primary_state`'s last line)
    return max(words, key=lambda w: status.URGENCY.index(status.status(w).tone), default="") if words else ""
```

```python
# plugins/factory/sfactory/ui/listview.py  (replaces RESERVED, Spec and State; adds Quick and Page; Choice, Facet,
# Band, Grouping, ONE_LIST and Sort are unchanged; `dataclass, field` imported from dataclasses)
RESERVED = ("view", "group", "sort", "q", "per", "page", "hide")
PAGE_SIZES = (25, 50, 100)


@dataclass(frozen=True)
class Quick:
    """A named set of filter values (All, Failures, Running), shown above the list. `filters`: facet key → value."""
    key: str
    label: str
    filters: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Spec(Generic[T]):
    path: str
    name: Callable[[T], str]
    facets: Sequence[Facet[T]] = ()
    groupings: Sequence[Grouping[T]] = ()  # each list's first is its default
    sorts: Sequence[Sort[T]] = ()
    views: Sequence[Choice] = ()
    quick: Sequence[Quick] = ()
    words: Callable[[T], Sequence[str]] = lambda x: ()  # what an item is found by besides its name
    per: int = 100  # the page size when the address names none

    def __post_init__(self) -> None:
        keys = [f.key for f in self.facets]
        if len(set(keys)) != len(keys) or set(keys) & set(RESERVED):
            raise ValueError(f"a list's filter keys are each their own and none of {', '.join(RESERVED)}: {keys}")
        if not self.groupings or not self.sorts:
            raise ValueError("a list has at least one grouping and one sort")
        if unknown := {k for q in self.quick for k in q.filters} - set(keys):
            raise ValueError(f"a quick view filters by the list's own filters, not {sorted(unknown)}")
        if self.per not in PAGE_SIZES:
            raise ValueError(f"a page size is one of {PAGE_SIZES}, not {self.per}")

    def defaults(self) -> dict[str, str]:
        return {"view": self.views[0].key if self.views else "", "group": self.groupings[0].key,
                "sort": self.sorts[0].key, "q": "", "per": str(self.per), "page": "1", "hide": ""}


@dataclass(frozen=True)
class Page(Generic[T]):
    """One page of the arranged list: its bands with the items on it, how many each band has in all, and where it is."""
    bands: list[tuple[Band | None, list[T]]]
    totals: Mapping[Band, int]
    total: int
    number: int
    pages: int
    first: int  # 1-based position of the page's first item; 0 when there is none


@dataclass(frozen=True)
class State(Generic[T]):
    spec: Spec[T]
    view: str
    group: str
    sort: str
    chosen: Mapping[str, str]  # facet key → the value in use; a value no item has matches nothing
    q: str = ""
    per: int = 100
    page: int = 1
    hidden: frozenset[str] = frozenset()  # column keys not shown

    @classmethod
    def read(cls, spec: Spec[T], args: Mapping[str, str]) -> State[T]:
        allowed = {"view": [c.key for c in spec.views], "group": [g.key for g in spec.groupings],
                   "sort": [s.key for s in spec.sorts]}
        default = spec.defaults()
        use = {k: args.get(k, "") if args.get(k, "") in allowed[k] else default[k] for k in allowed}
        per = next((n for n in PAGE_SIZES if str(n) == args.get("per")), spec.per)
        number = args.get("page", "")
        page = int(number) if number.isascii() and number.isdigit() and len(number) < 7 and int(number) else 1
        return cls(spec, use["view"], use["group"], use["sort"],
                   {f.key: args[f.key] for f in spec.facets if args.get(f.key)}, args.get("q", "").strip(), per, page,
                   frozenset(k for k in args.get("hide", "").split(",") if k))

    def url(self, **change: str) -> str:
        """The list's address with `change` applied ("" removes a filter). Any change but the page itself or the
        columns goes back to the first page."""
        keys = [*RESERVED, *(f.key for f in self.spec.facets)]
        if unknown := set(change) - set(keys):
            raise KeyError(f"not a choice of this list: {', '.join(sorted(unknown))}")
        now = {"view": self.view, "group": self.group, "sort": self.sort, "q": self.q, "per": str(self.per),
               "page": str(self.page), "hide": ",".join(sorted(self.hidden)), **self.chosen}
        if set(change) - {"page", "hide"}:
            now["page"] = "1"
        now.update(change)
        default = self.spec.defaults()
        kept = [(k, now[k]) for k in keys if now.get(k) and now[k] != default.get(k)]
        return self.spec.path + (f"?{urlencode(kept)}" if kept else "")

    def cleared_url(self) -> str:
        return self.url(q="", **{f.key: "" for f in self.spec.facets})

    def found(self, item: T) -> bool:
        """Whether the search's words are all in the item's name or its `words`."""
        said = " ".join([self.spec.name(item), *self.spec.words(item)]).lower()
        return all(w in said for w in self.q.lower().split())

    def shown(self, items: Sequence[T], skip: str = "") -> list[T]:
        """The items the search and every chosen filter keep (`skip`: leave that dimension's out)."""
        wanted = [(f, self.chosen[f.key]) for f in self.spec.facets if f.key != skip and self.chosen.get(f.key)]
        return [x for x in items if all(value in f.of(x) for f, value in wanted) and self.found(x)]

    def count_of(self, quick: Quick, items: Sequence[T]) -> int:
        return len(replace(self, chosen=dict(quick.filters)).shown(items))

    def paged(self, items: Sequence[T]) -> Page[T]:
        """The arranged list's page in use; a page past the end is the last one."""
        bands = self.arranged(items)
        total = sum(len(found) for _, found in bands)
        pages = max(1, -(-total // self.per))
        number = min(self.page, pages)
        start, end = (number - 1) * self.per, number * self.per
        out: list[tuple[Band | None, list[T]]] = []
        at = 0
        for band, found in bands:
            part = found[max(0, start - at):max(0, end - at)]
            at += len(found)
            if part:
                out.append((band, part))
        totals = {band: len(found) for band, found in bands if band is not None}
        return Page(out, totals, total, number, pages, start + 1 if total else 0)

    # counts(), active() and arranged() are unchanged
```

(`replace` is `dataclasses.replace`.)

```python
# plugins/factory/sfactory/ui/html.py  (new components; `_menu` is renamed `menu` and takes `name`)
def pill(key: str, word: str | None = None) -> str:
    """A state as a round pill: its shape and word on its tone's fill."""
    return str(status.mark(key, word, "pill"))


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


@dataclass(frozen=True)
class Fold:
    """A row of `table` whose detail (HTML) opens on demand. `label` names it to a screen reader;
    `key` is the row's own, when another row may have the same label."""
    cells: Sequence[str]
    detail: str
    label: str
    open: bool = False
    key: str = ""


@dataclass(frozen=True)
class Bulk:
    """What can be done to the ticked rows of a list: a GET to `action` with `fields`, `pick.<key>=yes` for each, and
    `do=<value>` of the button pressed. Only where acting on many is safe."""
    action: str
    fields: Mapping[str, str]
    buttons: Sequence[tuple[str, str, str]]  # (label, value, kind: "secondary", or "danger" with its ✕)


def quick_views(state: listview.State[T], items: Sequence[T]) -> str:
    """The list's named views above its toolbar, each with how many it shows; "" when it names none."""
    keys = [f.key for f in state.spec.facets]
    return tabs("Quick views", [
        Tab(q.label, state.url(**{k: q.filters.get(k, "") for k in keys}), state.count_of(q, items),
            dict(state.chosen) == dict(q.filters)) for q in state.spec.quick])


def column_key(label: str) -> str:
    """A column's name in the address."""
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def table_footer(state: listview.State[T], page: listview.Page[T], noun: str,
                 columns: Sequence[tuple[str, str]]) -> str:
    """Under a list's table: what shows of how many, the page size, previous and next, and which columns show
    (`columns`: (key, label) of those that may be hidden)."""
    if not page.total:
        return ""
    last = page.first + sum(len(found) for _, found in page.bands) - 1
    said = f"{page.first:,}–{last:,} of {fmt.plural(page.total, noun)}"
    sizes = choice("Rows per page", [(str(n), state.url(per=str(n)), n == state.per) for n in listview.PAGE_SIZES])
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
```

`options()` keeps its `<span class="pill">`, now styled by `ui.CSS`.

```python
# plugins/factory/sfactory/ui/html.py  (`table`: the whole function; `rows` may hold `Fold`)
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
```

```python
# plugins/factory/sfactory/ui/html.py  (`toolbar`: the whole function)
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
        carry = "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in kept.items()
                        if v and v != default.get(k))
        more = ' data-pages="yes"' if len(state.shown(items)) > state.per or state.q else ""
        parts += (f'<form class="search" method="get" action="{e(spec.path)}"{more}>{carry}'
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
```

```python
# plugins/factory/sfactory/ui/html.py  (`list_table`: the whole function)
def list_table(state: listview.State[T], bands: Sequence[tuple[listview.Band | None, Sequence[T]]],
               cols: Sequence[ListCol[T]], noun: str, page: listview.Page[T] | None = None,
               actions: Callable[[T], Sequence[str]] | None = None,
               select: Callable[[T], str] | None = None, bulk: Bulk | None = None) -> str:
    """The list as one table: one header row, each group a band that folds (a checkbox: no script), one line a row.
    The first column names the row; `actions` (links or forms, HTML) sit behind an icon before it; `select` is a row's own key
    (two rows may share a name); with `bulk` too, a tick box per row and a bar that shows while one is ticked. `page` (`state.paged`): the bands are
    its, and the footer offers page size, paging and columns; a band still says its whole count. A row is also found
    by the spec's `words`; a search that finds it by one says which."""
    one = any(band is None for band, _ in bands)
    folded = {} if one else {i: [len({c.cell(x) for x in found}) == 1 for _, found in bands]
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
                    tick = (f'<input type="checkbox" name="pick.{e(key)}" value="yes" data-keep="pick:{e(key)}" '
                            f'aria-label="Select {e(state.spec.name(x))}"> ' if bulk and select else "")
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
        total = page.totals.get(band, len(found)) if page else len(found)
        said = [fmt.plural(total, noun)]
        said += [("all " if len(found) > 1 else "") + cols[i].cell(found[0])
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
```

A row's own forms (`actions`) must be links when `bulk` is used (a form cannot nest); the docstring of `Bulk` says so.

`_nomatch` gains `paged: bool = False`: then it says "No flow on this page matches. Press Enter to search all."; on one
page it says what it says today. `list_table` passes `page is not None and page.pages > 1`.

In `JS`, `narrow` leaves a row's own actions out of what it searches (the selector `details.projects:not([open]) ul` gains
`, .row-panel`), the line that shows the boxes also runs `narrow(box)` on a filled one (so a page opened by a search says
why a row is there), and the two lines that write the count become:

```js
// plugins/factory/sfactory/ui/html.py  (JS, in `narrow`)
  const said = box.closest(".toolbar").querySelector("[data-found]");
  const paged = box.form && box.form.dataset.pages ? " on this page. Enter searches all" : "";
  said.textContent = words.length ? `${left} match${left === 1 ? "es" : ""} the search${paged}` : "";
```

CSS in `ui/html.py`: change these rules of `CSS` and `TOOLBAR_CSS`, and add the block below. Every
`var(--serif)` and `font-family:var(--serif);` is deleted (h1, .lede, .stat .value, .tile .fact, .rail-figure,
.drawer-head h2, .case .finding, and the `font-family:var(--sans)` overrides on `.tile .fact .mark` and
`.rail-figure .mark` that only undid it); every `var(--radius-s)` becomes `var(--radius)`; `h1` gets
`font-size:var(--size-title)` with `margin:12px 0 8px`; `h2` gets `font-size:var(--size-body)`.

```css
/* plugins/factory/sfactory/ui/html.py  (CSS: these replace the rules with the same selector) */
.wrap{padding:var(--space-m) var(--space-l)}
.scroll{overflow-x:auto;margin-top:12px;border:1px solid var(--border);border-radius:var(--radius)}
table{width:100%;border-collapse:collapse;font-size:var(--size-body)}
th{text-align:left;font-size:var(--size-label);font-weight:600;color:var(--muted);background:var(--head);
border-bottom:1px solid var(--border);padding:var(--space-xs) var(--space-s)}
td{border-bottom:1px solid var(--border);padding:var(--space-xs) var(--space-s);vertical-align:top}
tbody tr:nth-child(even){background:var(--stripe)}
tbody.fold>tr{background:none}
tbody.fold:nth-of-type(even)>tr{background:var(--stripe)}
table>tbody:last-child>tr:last-child td{border-bottom:0}
p,.note{max-width:62ch}
.drawer-panel{width:min(var(--panel-width),100vw)}
.actions{position:relative;display:flex;flex-wrap:wrap;align-items:flex-end;gap:10px 14px;margin-top:12px}
```

```css
/* plugins/factory/sfactory/ui/html.py  (CSS: added before status.MARK_CSS; `.pick-*` etc. unchanged) */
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
```

```css
/* plugins/factory/sfactory/ui/html.py  (TOOLBAR_CSS: added before its first @media) */
.toolbar form.search{display:contents}
button.row-menu{min-width:var(--control);padding:0;margin-right:var(--space-xs);border-color:transparent;
color:var(--fg)}
.row-panel[popover]{position:fixed;inset:auto;margin:0;width:max-content;min-width:180px;max-width:280px;
color:var(--fg);position-area:bottom span-right;position-try-fallbacks:flip-block}
.table-foot{position:relative;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s) var(--space-m);margin-top:var(--space-s);
font-size:var(--size-note)}
.table-foot nav.move{margin:0;gap:var(--space-s)}
.table-foot .menu-panel{top:auto;bottom:100%}
.bulk{display:none;flex-wrap:wrap;gap:var(--space-s);margin:var(--space-s) 0 0}
form.bulk-form:has(input[name^="pick."]:checked) .bulk{display:flex}
```

Also in `TOOLBAR_CSS`: `table.list` takes `var(--size-body)`; `table.list td.title` takes
`min-width:28ch;white-space:normal` and its link drops `max-width:40ch`, `overflow` and `text-overflow`, so a long name
wraps in the room the full width gives and is never cut; the link also drops `color:var(--fg)` and
`text-decoration:none` (links are underlined), and the `:hover` underline rules for `td.title a` are deleted. `details.menu>summary`, `.button` and
`button` take `var(--tap)` under a finger through the existing `--control:var(--tap)` rule. In the phone blocks the side
padding of a stacked row becomes `var(--space-s)`, so it stands off the table's frame: `table.t tr` and `table.flowt tr`
`padding:10px var(--space-s)`, `table.list tr` `padding:var(--space-xs) var(--space-s)`, `table.list tr.band`
`padding:var(--space-s) var(--space-s) 0`; `table.flowt th,table.flowt td` on a desk take `padding:10px`.

The phone rule for text boxes is the one `!important` size: it must win over every place that sets `font:inherit` or a
smaller size on a box (an answer's words, a setting, Backlog's filters). `input.mono` in `backlog_pages.STYLE` drops its
own `!important`.

The `facts` function gains `grid: bool = False` and writes `<dl class="facts grid">` when set.

```python
# plugins/factory/sfactory/ui/frame.py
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
              more: Sequence[str] = ()) -> str:
    """A page's title line. A list: `count` leads the title ("6 Schedules"), with `refresh` (the page's own address),
    `read` (how current, HTML), `pills` (`status_counts`) and one `primary` button (HTML) at the right. A detail page:
    `back` (label, address), `status` (a pill) before the name, `primary`, and `more` behind "More actions"."""
    link = f'<a class="back" href="{e(back[1])}">‹ {e(back[0])}</a>' if back[1] else ""
    name = f"{count:,} {e(title)}" if count is not None else e(title)
    again = f'<a href="{e(refresh)}">Refresh</a>' if refresh else ""
    acts = primary
    if more:
        acts += menu("More actions", "<ul>" + "".join(f"<li>{m}</li>" for m in more) + "</ul>", "end", "frame")
    current = f'<span class="head-read">{again}{read}</span>' if again or read else ""
    return (f'{link}<div class="page-head">{status}<h1>{name}</h1>{current}{pills}'
            f'<div class="head-actions">{acts}</div></div>')


FRAME_CSS = """
.app{display:grid;grid-template-columns:var(--side-width) minmax(0,1fr);grid-template-rows:var(--top-height) 1fr;
min-height:100vh}
nav.side[popover]{display:flex;flex-direction:column;gap:1px;grid-column:1;grid-row:1/3;position:sticky;top:0;
inset:auto;align-self:start;width:auto;height:100vh;margin:0;overflow-y:auto;padding:var(--space-s);border:0;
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
.head-read{display:inline-flex;gap:var(--space-s);font-size:var(--size-note);color:var(--muted)}
.head-actions{margin-left:auto;display:flex;flex-wrap:wrap;gap:var(--space-s)}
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
```

```python
# engine/engine/ops.py  (beside `waiting_ids`; `Counter` joins the collections import)
@dataclass(frozen=True)
class FrameState:
    """What every page's frame shows: the engine's projects and how many decisions wait, by project."""
    projects: tuple[str, ...] = ()
    waiting: tuple[tuple[str, int], ...] = ()  # (project id, how many), only projects with one
    health: tuple[str, str] = ("", "")  # (status key, word); ("", "") outside the Desk's server: not drawn
    read: bool = True  # False: the projects and the waiting count could not be read


def frame_state(settings: EngineSettings) -> FrameState:
    waits = Counter(str(i["project"]) for i in factory_brief.waiting(resolve=_resolver(settings)))
    projects = tuple(sorted({name for _, name in flow_acts.repo_refs(settings)}))
    return FrameState(projects, tuple(sorted(waits.items())))
```

```python
# engine/engine/readings.py  (two rows of READERS)
    Reader("frame", "the repos and the run log", fresh=15, stale=120, retry=15, local=True),  # the sidebar and top bar
    Reader("frame.health", "the engine", fresh=30, stale=120, retry=15, local=True),  # its health, on every page
```

```python
# plugins/factory/sfactory/runlog.py  (`recent` in full)
def recent(limit: int = 20, project: str = "") -> list[Run]:
    """The latest runs of every process on this machine, newest first; of one project when named."""
    where, args = ("WHERE project = ? ", (project,)) if project else ("", ())
    con = connect()
    try:
        return [_load(con, row) for row in con.execute(
            f"SELECT {RUN_COLUMNS} FROM runs {where}ORDER BY started DESC LIMIT ?", (*args, limit)).fetchall()]
    finally:
        con.close()
```

```python
# engine/engine/desk/pages.py  (imports: add `ui_frame` to the engine.factory line, `fields` to dataclasses',
# `Callable`, `Mapping` and `Sequence` to collections.abc's, `partial` from functools, `parse_qsl` to urllib.parse's. NAV, what a page is drawn with, the document and `layout` in full)
NAV = (
    ui_frame.NavSection((ui_frame.NavItem("/", "Overview", "overview"), ui_frame.NavItem("/inbox", "Inbox", "inbox"))),
    ui_frame.NavSection((ui_frame.NavItem("/backlog", "Backlog", "backlog"),
                         ui_frame.NavItem("/runs", "Runs", "runs")), "Work"),
    ui_frame.NavSection((ui_frame.NavItem("/projects", "All projects", "projects"),), "Projects"),
    ui_frame.NavSection((ui_frame.NavItem("/ci", "CI", "ci"),
                         ui_frame.NavItem("/production", "Production", "production")), "Shipping"),
    ui_frame.NavSection((ui_frame.NavItem("/flows", "Flows", "flows"), ui_frame.NavItem("/costs", "Costs", "costs"),
                         ui_frame.NavItem("/engine", "System", "system")), "Factory"))
PROJECT_TABS = (("backlog", "Backlog", "/backlog"), ("runs", "Runs", "/runs"), ("flows", "Flows", "/flows"),
                ("ci", "CI", "/ci/project"), ("production", "Production", "/production/project"),
                ("setup", "Setup", "/projects"))  # the first is where the sidebar's project leads
SYSTEM_TABS = (("Engine", "/engine"), ("Machines", "/fleet"))


@dataclass(frozen=True)
class DeskSettings(EngineSettings):
    """The engine's settings with what every page's frame shows, as the server read it (a page reads nothing)."""
    shell: ops.FrameState = ops.FrameState()


def framed(settings: EngineSettings, shell: ops.FrameState) -> DeskSettings:
    return DeskSettings(**{f.name: getattr(settings, f.name) for f in fields(EngineSettings)}, shell=shell)


def project_url(project: str, tab: str = "backlog") -> str:
    """A project's place. The one builder of these addresses: `backlog_url`, `production_url` and `ci_pages.ci_url`
    start from it."""
    path = next(path for key, _, path in PROJECT_TABS if key == tab)
    return f"{path}?{urlencode({'project': project})}"


def sections(shell: ops.FrameState) -> list[ui_frame.NavSection]:
    """`NAV` with the projects listed and the waiting counts on their items."""
    waiting = dict(shell.waiting)
    names = identity.labels(set(shell.projects))
    out = []
    for section in NAV:
        items = [replace(x, count=sum(waiting.values())) if x.href == INBOX else x for x in section.items]
        if section.label == "Projects":
            items = [ui_frame.NavItem(project_url(p), names[p], "project", waiting.get(p, 0))
                     for p in shell.projects] + items
        out.append(ui_frame.NavSection(items, section.label))
    return out


def system_tabs(here: str) -> str:
    return str(ui.tabs("System", [ui.Tab(label, href, current=href == here) for label, href in SYSTEM_TABS]))


def document(title: str, here: str, main: str, nav: Sequence[ui_frame.NavSection], status: str = "") -> str:
    """The one HTML document every page is, the preview's included (desk/preview.py)."""
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(title)} · Factory Desk</title><link rel="stylesheet" href="/desk.css">'
            '<script src="/desk.js" defer></script></head><body>'
            f'{ui_frame.frame("Factory Desk", nav, here, main, status)}</body></html>')


def layout(title: str, here: str, settings: EngineSettings, live: Live | None, body: str, *,
           head: Callable[..., str] = ui_frame.page_head, project: str = "", tab: str = "",
           back: tuple[str, str] = ("", "")) -> str:
    """A page of the Desk. `here`: the sidebar item it belongs to when it is no project's. `project`: whose page it is;
    one of the engine's lights its own item, anything else (a filter's "none", an unknown id) is not a place. With
    `tab` the page is that tab, under the project's name; with `back` (label, address) it is a page below one, with its
    own title and the way back above it. `head`: `frame.page_head` with what the page adds (`partial(page_head,
    primary=…, read=…)`); a tab's goes beside the project's name, without `count` (that is the project's line)."""
    shell = settings.shell if isinstance(settings, DeskSettings) else ops.FrameState()
    status = ""
    if total := sum(n for _, n in shell.waiting):
        status += f'<a href="{INBOX}">{mark("waiting", f"{total} wait{_s(total)} for you")}</a>'
    if not shell.read:
        status += f'<a href="{INBOX}">{mark("unknown", "What waits is not read")}</a>'
    if not settings.unattended:
        status += f'<a href="/">{mark("paused", "Runs off")}</a>'
    key, word, why = health(live) if live is not None else (*shell.health, "")
    if key:
        status += f'<a href="/engine"{FINE if key == "running" else ""}>{mark(key, word)}</a>'
    if lost := install.settings_problem(config_path()):
        body = f'<p class="alert">{mark("failed", "Settings missing")} {e(lost)}</p>' + body
    if why:
        body = f'<p class="alert">{mark(key, word)} {e(why)}</p>' + body
    top = ""
    if project in shell.projects:
        here = project_url(project)
        if tab:
            places = [ui.Tab(label, project_url(project, key), current=key == tab) for key, label, _ in PROJECT_TABS]
            n = dict(shell.waiting).get(project, 0)
            waits = (f'<a href="{INBOX}?{urlencode({"project": project})}">'
                     f'{mark("waiting", f"{n} wait{_s(n)} for you")}</a>') if n else ""
            top = str(head(project_label(project), pills=waits)) + str(ui.tabs("Project", places))
    return document(title, here, (top or str(head(title, back=back))) + body, sections(shell), status)


def tab_back(project: str, tab: str) -> tuple[str, str]:
    """The way back from a page below a project's tab: "shop · Runs" and its address."""
    return f"{project_label(project)} · {next(x for key, x, _ in PROJECT_TABS if key == tab)}", project_url(project, tab)


BELOW = {"/run": "/runs", "/flow": "/flows", "/add-step": "/flows", "/skill": "/flows", "/setup": "/flows",
         "/templates": "/projects", "/template": "/projects", "/fleet": "/engine", "/deploy": "/engine"}


def place_of(address: str) -> tuple[str, str]:
    """(`here`, `project`) for a page that has no place of its own (a confirm step, an error, a file), from the
    address it goes back to."""
    url = urlsplit(address)
    top = "/" + url.path.strip("/").split("/")[0]
    return BELOW.get(top, top), dict(parse_qsl(url.query)).get("project", "")


def design_page(settings: EngineSettings, args: Mapping[str, str]) -> str:
    """Every component with sample data (desk/design_page.py)."""
    from engine.desk import design_page as design
    return layout("Sample runs", "", settings, None, design.body(args), head=design.head)
```

`FINE` is `' class="fine"'`: on a phone the bar leaves out an engine that runs well. `_s(n)` is `"s" if n == 1 else ""` ("1 waits for you", "2 wait for you"), added beside `layout`. `replace` is
`dataclasses.replace`.

Every caller of `layout`, by the rule "a page about one project lights that project, whichever list you came from":

| Page (function or route) | `here` | `project=` | `tab=` or `back=` |
|---|---|---|---|
| Overview, Inbox, all Backlog, all Runs, all Flows, All projects, all CI, all Production, Costs | its own | | |
| `runs_page(settings, flow_runs, project="")`, titled "shop runs" when named | `/runs` | the project | tab `runs` |
| `projects(…, only="")`: only that repo's section, no add form | `/projects` | `only` | tab `setup` |
| `flows_page` | `/flows` | `state.chosen.get("project", "")` | tab `flows` |
| backlog board, `no_tracker_page` | `/backlog` | `project_id` | tab `backlog` |
| `ci_project_page` (both returns) | `/ci` | `name` | tab `ci` |
| `product_production_page` (both returns), `no_production_page(settings, project)` | `/production` | the project | tab `production` |
| `run_page` | `/runs` | `view.project_id` | `tab_back(…, "runs")` |
| the flow page, `setup_page` | `/flows` | its project | `tab_back(…, "flows")` |
| `add_step_page`, `skill_page` | `/flows` | `view.project_id` | (`view.name`, the flow's address) |
| `templates_page` | `/projects` | `project_id` | `tab_back(…, "setup")` |
| `template_page` | `/projects` | `project_id` | ("Templates", `templates_url`) |
| new task, Tasks settings, "Nothing to change" (`backlog_pages.py`) | `/backlog` | the project | `tab_back(…, "backlog")` |
| `ci_pipeline_page` | `/ci` | `name` | `tab_back(…, "ci")` |
| `flow_entry_page` (a flow of the library, no project's) | `/flows` | | ("Flows", `/flows`) |
| `/decide` (`inbox_pages.py`) | `/inbox` | | ("Inbox", `/inbox`) |
| `engine_page`, `fleet_page` (body led by `system_tabs(path)`), `deploy_page` | `/engine` | | deploy: ("Engine", `/engine`) |
| `confirm_page`, `text_page`, `error_page`, `act_pages.confirm_act`, `confirm_remove_repo`'s early return | `place_of(back)`'s first | its second | |
| `message_page` ("Not found"), `/design` | `""`: nowhere in the sidebar | | |

A page the sidebar opens has its item's word as title: `/projects` becomes "All projects", `/engine` and `/fleet`
"System" (the tab in use says which).

`layout`'s `crumbs` argument, every `crumbs = …`, the `.crumbs` rule in `pages.STYLE` and `act_page`'s first value go
(`act_page` returns the address alone):
the sidebar, the tabs and the one back link say where a page is. `flow_runs_html` takes the project too, and says "No flow
has run on shop yet." for a project with none. `ci_pages.project_url` becomes `ci_url` (its callers in `ci_pages.py` and
`server.py` with it); `backlog_url`, `ci_url` and `production_url` build on `project_url`.

`/projects?project=` now means a place, so the redirects after adding and removing a repo name their subject `about`
instead (`repo_notice` reads it) and land on All projects; the one after setting up a flow (`sdlc-init`) keeps `project`
and lands on that project's Setup, where its notice is.

`no_production_page` is `layout(…, str(ui.empty("This project declares no [deploy], so nothing of it runs in
production.")), project=project, tab="production")`; the server returns it with 200 for one of the engine's repos, and
keeps the 404 for anything else.

In `pages.SCRIPT`'s live refresh, ticks and folded rows are kept by their key beside the disclosures, and a region with
an open row menu waits for the next time:

```js
// engine/engine/desk/pages.py  (SCRIPT: added before `region.innerHTML = …`, and after it)
          if (region.querySelector(":popover-open")) { all = false; continue; }  // a row's menu is being used
          const ticked = new Map([...region.querySelectorAll("input[data-keep]")].map((b) => [b.dataset.keep, b.checked]));
          // … the lines that replace the HTML and restore disclosures and bands are unchanged …
          region.querySelectorAll("input[data-keep]").forEach((b) => {
            if (ticked.has(b.dataset.keep)) b.checked = ticked.get(b.dataset.keep);
          });
```

```python
# engine/engine/desk/assets.py
"""The one stylesheet and the one script the Desk serves, and its preview too (desk/preview.py): what a look shows is
what the Desk draws."""

from __future__ import annotations

from engine.desk import backlog_pages, pages
from engine.factory import ui

STYLE: str = pages.STYLE + backlog_pages.STYLE
SCRIPT: str = str(ui.JS) + pages.SCRIPT + backlog_pages.SCRIPT
```

`engine/tests/test_desk_links.py` reads `NAV` as pairs: it becomes
`for item in (x for section in pages.NAV for x in section.items)` with `item.href` and `item.label`.

```python
# engine/engine/factory.py  (beside the other `sfactory.ui` imports; add "ui_frame" to `__all__`)
from sfactory.ui import frame as ui_frame  # noqa: E402
```

In `pages.STYLE`, delete: the `header.top…`, `.brand`, `.health` rules (and `.health{margin-left:0}` in the phone
block); `input[type=text]{…}`, `button{…}`, `button.secondary{…}`, `button.secondary:disabled{…}`,
`button.danger{…}`, `button.quiet{…}`, `select{…}`, `button[aria-busy="true"]{…}` (its `::before`, `@keyframes spin`
and reduced-motion rule stay); `.pill{…}`. In `p.finding` delete `font-family:var(--serif);`. `STYLE` becomes
`ui.CSS + ui_frame.FRAME_CSS + """…"""`. `p.finding` stops at 62ch like other prose. Add
`@media (max-width:900px){.sticky-submit{bottom:var(--top-height)}}`, so a form's button stands above the bottom bar. Replace each `var(--radius-s)` with `var(--radius)`.

```python
# engine/engine/desk/design_page.py
"""`/design`: every component of the design system with sample data, so a page is built from what is seen here and the
look step has something to open with no engine (desk/preview.py). No figure here is real."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from engine.factory import flowgraph, ui, ui_fmt, ui_frame, ui_list as listview

PLAN = [{"id": "build", "kind": "agent", "face": "agent", "name": "Build", "calls": (), "group": ""},
        {"id": "verify", "kind": "script", "face": "script", "name": "Verify", "calls": (), "group": "",
         "on_fail": {"back_to": "build"}},
        {"id": "approve", "kind": "human", "face": "gate", "name": "Approve", "calls": (), "group": ""}]
Row = tuple[str, str, str, str, "float | None"]
ROWS: tuple[Row, ...] = (
    ("Add a health check", "running", "Running", "feature-delivery", 312.0),
    ("Fix the flaky login test", "failed", "Failed", "quick-change", 95.0),
    ("Upgrade every dependency of the shop, the site and the shared library they both use", "done", "Done", "upgrade",
     1240.0),
    ("Approve the merge", "waiting", "Waits for you", "feature-delivery", None),
    ("Nightly cleanup", "paused", "Paused", "doctor", None),
    *((f"Health check {n}", "done", "Done", "doctor", 40.0 + n) for n in range(1, 26)))  # enough for a second page
STATES = {k: w for _, k, w, _, _ in ROWS}


def spec() -> listview.Spec[Row]:
    states = [listview.Choice(k, w) for k, w in STATES.items()]
    return listview.Spec(
        "/design", name=lambda x: x[0], words=lambda x: (x[3],),
        facets=(listview.Facet("state", "State", states, lambda x: (x[1],)),),
        groupings=(listview.ONE_LIST,), sorts=(listview.Sort("name", "Name"),), per=25,
        quick=(listview.Quick("all", "All"), listview.Quick("failed", "Failures", {"state": "failed"}),
               listview.Quick("running", "Running", {"state": "running"})))


def head(title: str, **more: Any) -> str:
    return str(ui_frame.page_head(
        title, count=len(ROWS), refresh="/design", read='<span>read 2 s ago</span>', **more,
        primary=ui.button_link("Start a run", "/design"), more=(ui.button_link("Export", "/design", "quiet"),)))


def body(args: Mapping[str, str]) -> str:
    state = listview.State.read(spec(), args)
    page = state.paged(ROWS)
    cols = [ui.ListCol("Run", lambda x: f'<a href="/design">{ui.e(x[0])}</a>', sort="name"),
            ui.ListCol("State", lambda x: ui.pill(x[1], x[2])),
            ui.ListCol("Flow", lambda x: ui.e(x[3])),
            ui.ListCol("Took", lambda x: ui.e(str(ui_fmt.duration(x[4]))), num=True)]
    listed = ui.toolbar(state, ROWS, "run", "Search runs or flows") + ui.list_table(
        state, page.bands, cols, "run", page, actions=lambda x: ['<a href="/design">Open</a>'],
        select=lambda x: x[0], bulk=ui.Bulk("/design", {}, (("✕ Stop", "stop", "danger"),)))
    detail = (ui.tabs("Run", [ui.Tab("Steps", "/design", 3, True), ui.Tab("Outputs", "/design", 2)])
              + ui.facts([("Flow", "feature-delivery"), ("Started", "18:02"), ("Model", "<code>sonnet</code>")],
                         grid=True)
              + ui.table([ui.Col("Step", phone=False), ui.Col("Result"), ui.Col("Took", num=True)],
                         [ui.Fold(["Design", ui.pill("done"), "4 min"], "<p>One commit.</p>", "Design", True),
                          ui.Fold(["Build", ui.pill("running"), "—"], "<p>Still running.</p>", "Build")]))
    controls = ui.actions(
        '<button type="button">Primary</button>', '<button type="button" class="secondary">Secondary</button>',
        '<button type="button" class="quiet">Quiet</button>', '<button type="button" class="danger">✕ Danger</button>',
        ui.menu("More actions", '<ul><li><a href="/design">Export</a></li></ul>', name="sample"),
        '<label>Choose <select><option>One</option></select></label>')
    counts = ui.status_counts([(k, w.lower(), sum(x[1] == k for x in ROWS), f"/design?state={k}", args.get("state") == k)
                               for k, w in STATES.items()])  # what a list with no quick views has in its head
    states = " ".join(ui.pill(k) for k in ("running", "done", "failed", "paused", "waiting", "unknown"))
    return (ui.lede(f"{ui.mark('failed', '1 sample run failed')} and 1 waits for you.") + listed + ui.section("Pills", f"<p>{states}</p>{counts}")
            + ui.section("Buttons", controls) + ui.section("A detail page", detail)
            + ui.card("The part you act from", "<p>One box on a page.</p>") + kept())


def kept() -> str:
    """The components that keep their duty, in the new tokens."""
    drawn = ui.flowchart(flowgraph.nodes(PLAN, [("", [p["id"] for p in PLAN])], str), lambda n: ui.NodeFace(),
                         {"failure": "If it fails"})
    picks = [ui.Pick("acme/shop", "shop", on=True), ui.Pick("acme/site", "site", unset="Needs setup")]
    waits = [ui.QueueRow("Approve the merge", "#sample", "2 h ago", "Ship it?", ("feature-delivery",))]
    side = ui.bars([3, 5, 2, 6], "Runs a day", "6 today")
    shares = ui.shares([("feature-delivery", 8.0, "80%"), ("upgrade", 2.0, "20%")], "Spend by flow")
    return (ui.section("Nothing, old and failed", ui.empty("No runs yet.") + ui.as_of(40, "GitHub")
                       + ui.as_of(7200, "GitHub", stale=True) + ui.as_of(7200, "GitHub", error="timed out"))
            + ui.section("Figures", ui.strip([("Runs", "16", "this week"), ("Spend", "$42", "of $100")]))
            + ui.section("Windows", ui.tiles(ui.tile("Runs", "/design", side, "6"), ui.tile("Spend", "/design", shares)))
            + ui.section("Work moving", ui.rail([ui.Stage("Backlog", "/design", "9"), ui.Stage("Runs", "/design", "2")],
                                                "Work by stage"))
            + ui.section("A flow", ui.flow_key() + drawn)
            + ui.split(ui.section("What waits", ui.queue(waits)),
                       ui.section("Giving it to projects", ui.picker("Projects", picks, "", {})))
            + ui.panel("sample", "Waits for you", "Approve the merge", "<p>Opened beside the list.</p>")
            + ui.mechanics([("Build", "<code>6a21797</code>")]))
```

```python
# engine/engine/desk/preview.py
"""`python -m engine.desk.preview --port N`: `/design` alone, on loopback, with no engine, settings or token, for
`[look] serve`. It shows sample data only and takes no changes."""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

from engine import ops
from engine.desk import assets, design_page, pages
from engine.desk.pages import mark

SAMPLES = ops.FrameState(("acme/shop", "acme/site"), (("acme/shop", 1),))  # so the frame is seen whole
STATUS = "".join(f'<a href="/design">{mark(k, w)}</a>' for k, w in (
    ("waiting", "1 waits for you"), ("paused", "Runs off"), ("degraded", "Degraded")))  # the fullest top bar


def answer(target: str) -> tuple[str, str] | None:
    """(body, content type) of an address, or None."""
    url = urlsplit(target)
    if url.path == "/desk.css":
        return assets.STYLE, "text/css"
    if url.path == "/desk.js":
        return assets.SCRIPT, "text/javascript"
    if url.path not in ("/", "/design"):
        return None
    args = dict(parse_qsl(url.query))
    main = design_page.head("Sample runs") + design_page.body(args)
    return pages.document("Sample runs", "", main, pages.sections(SAMPLES), STATUS), "text/html"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        found = answer(self.path)
        body = found[0].encode() if found else b"not found\n"
        self.send_response(200 if found else 404)
        self.send_header("Content-Type", f"{found[1] if found else 'text/plain'}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", "default-src 'self'")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


def server(port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, required=True)
    server(ap.parse_args().port).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

```python
# engine/engine/desk/server.py  (`Desk.page`: the two assets, then the new route)
        if path == "/desk.js":
            return Response(200, assets.SCRIPT, "text/javascript; charset=utf-8")
        if path == "/desk.css":
            return Response(200, assets.STYLE, "text/css; charset=utf-8")
        if path == "/design":
            return Response(200, pages.design_page(settings, args))


# (`Desk.page`: `settings` is now a `pages.DeskSettings`; these three routes pass the project)
        if path == "/runs":
            project = args.get("project", "")
            return Response(200, pages.runs_page(settings, runlog.recent(pages.RECENT_RUNS, project), project))
        # in `/projects`:  pages.projects(settings, live, *self.repo_reads(live), form, notice,
        #                                 only=args.get("project", ""))
        # in `/production/project`, where `chosen is None`:
                if args.get("project", "") in settings.shell.projects:
                    return Response(200, pages.no_production_page(settings, args["project"]))


# (`Desk.handle`, its last line; `post` keeps the plain settings for what it does)
        return self.page(parts.path, args, self.framed(settings), form_token(token))

# (`Desk.post` and its helpers: first line; every page they draw takes `shown`, every `ops.` call takes `settings`)
        shown = self.framed(settings)


# (`Desk`: a new method; the key is the repos, so a changed engine.toml is read at once)
    def framed(self, settings: EngineSettings) -> pages.DeskSettings:
        """The settings with what every page's sidebar and top bar show. A change expires the reading (it is local), so
        an answered decision leaves the count at once; a read that fails shows no projects and says so."""
        read = self.readings.get("frame", settings.repos, partial(ops.frame_state, settings))
        # never waits: a page that reads the engine itself passes `live`, the others show what was last read
        health = self.readings.ask("frame.health", "engine", lambda: pages.health(self.live(settings))[:2])
        shell = read.value or ops.FrameState(read=False)
        return pages.framed(settings, replace(shell, health=health.value or ("unknown", "Engine not read yet")))
```

```python
# engine/engine/desk/flows_pages.py  (`flows_list` in full)
def flows_list(view: ops.FlowsView, fig: Callable[[flowlib.Entry], flow.Figures | None]) -> ui_list.Spec[flowlib.Entry]:
    """The Flows list's registry: a new filter is one more `Facet`, a new grouping one more `Grouping`."""
    names = dict(view.departments)
    departments = [ui_list.Choice(d, name) for d, name in view.departments] + [ui_list.Choice("none", NONE)]
    projects = [ui_list.Choice(p, project_label(p)) for p in view.projects] + [ui_list.Choice("none", "No project")]
    by_key = {(x.home, x.id): x.name for x in view.entries}

    def words(x: flowlib.Entry) -> list[str]:
        """What a flow is found by besides its name: its department, projects, and the flows it calls or is called by."""
        return [department_words(x, names), *(project_label(u.project) for u in x.uses),
                *(by_key.get(c, c[1]) for c in x.calls), *x.called_by]

    return ui_list.Spec(
        "/flows", name=lambda x: x.name, views=VIEWS, words=words,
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

In `flows_page`: delete `by_key` and `hidden`; `bands = state.arranged(view.entries)` stays for the cards;
for the table, `page = state.paged(view.entries)` and
`ui.list_table(state, page.bands, figures_columns(…), "flow", page)`; the last line becomes
`return layout("Flows", "/flows", settings, None, body, project=state.chosen.get("project", ""), tab="flows")`
(`layout` knows that "none" is no project).
`card()`'s `FlowCard` search words are unchanged. Cards stay the first view here: the table becomes the default with
the page's move (#434).

```toml
# .factory.toml  (added)
[look]                     # the Desk's design page, with sample data and no engine (engine/desk/preview.py)
serve = "cd engine && ../.venv/bin/python -m engine.desk.preview --port $PORT"
```

In `costpage.py`, `.headline` and `.value` use `var(--sans)`, and the rules `th:first-child,td:first-child{…}`,
`th:last-child,td:last-child{…}` and `tbody tr:last-child td{…}` are deleted. The docstrings in `ui/html.py` that say
"in the serif" (`lede`, `strip`, `tile`, `Stage`) drop it; `live`'s adds that ticks and folded rows are kept by key. In `reports/page.py`, `HOST_CSS` `.notice` uses
`var(--radius)`. In the data-presentation `SKILL.md`: "figure in the serif" → "figure at display size", "the serif for
titles and figures" → "one display size for titles and figures";
"breadcrumbs above the title" and "breadcrumbs at the top" → "a back link (or breadcrumbs) above the title" and "the way
back at the top".

### Changed after the code review

Where these differ from the code examples above, these hold.

| Finding | Now |
|---|---|
| Every change made the next page wait for the engine | `frame.health` is not `local`: a page shows the health last read, and the read goes on behind it |
| The sidebar did not stick | `inset:auto` comes before `top:0` |
| A band split across pages said "all …" from one page's rows | `listview.Page.whole` holds each band's items (it replaces `totals`); `list_table` reads what they share from it |
| A project whose setup can't be read left the sidebar | `frame_state` lists every configured repo; `FrameState.broken` names the unreadable ones. The project's item opens its Setup, the top bar says "1 project can’t be read", and its Backlog, CI and Production tabs link to Setup (`unreadable_page`) |
| A project's Flows tab showed the whole factory's figures | It counts this project's flows and spend (`FlowsFigures.by_project`), says so, and New flow has the project selected |
| The daily spend chart grew with the window | At most 1000px wide, so its labels stay at their size |
| Phone targets under 44px | Links in the page head, and a label around each bulk tick box, are `--control` high |
| A failed frame read after a good one showed the old count | The projects stay, the counts go, and the top bar says "What waits is not read" |
| Enter found less than typing on Flows | The list's `words` are all that a card or a row says |

## Constraints & Verification

- No colour, font, type size or radius outside `ui/tokens.py`; `frame.py` and `design_page.py` are held by the same
  tests as pages (`design_page.py` joins `PAGES`; `frame.py` joins the stylesheet and size scans; `<main class="wrap">` is looked for in
  `frame.py` and `costpage.py`).
- No shim: `--serif`, `--radius-s`, `--page-width`, `RADIUS_SMALL`, `PAGE_WIDTH`, `_menu` and `list_table`'s `find`
  are removed, not aliased.
- No script is needed for anything new (menus, popover, folds, bulk bar, search, paging). No inline `style=` (CSP).
- No project scope is stored (no cookie, no setting): a page's place is its address. The Inbox and its count are never
  narrowed by a project place.
- Do not move any page's layout onto the new components (that is #434); do not remove `strip`, `tiles`, `rail`,
  `lede` or the old Inbox and Backlog filters.
- A page module does no I/O: the projects and waiting counts come from the server's kept reading.
- What is a project's place is decided once, in `layout`, against the frame's projects. A value that is none of them shows
  the cross-project page with its filter (Flows' "No project"), an empty list (Runs, Projects) or the page's existing 404
  (Backlog, CI, Production); it never gets a project's head, tabs or sidebar item.
- Errors: a frame reading that fails leaves the projects and their tabs out, the top bar says "What waits is not read" instead of a count, and the page draws under its
  cross-project item, with `[deploy]`-less projects on the old 404; a `page` past the end shows the last page; a
  non-numeric or huge `page`, an unknown `per` or an unknown hidden column key falls back to the default or is ignored;
  a `Spec` with a quick view on an unknown filter or a page size not offered raises `ValueError` at construction.
- Red-green: every pill and status keeps its shape and word; the current nav item is marked by weight and fill.
- Python 3.15 standard library only in `plugins/factory`; `preview.py` binds `127.0.0.1` only.
- Gate: `factory verify`.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|------|-------------|
| 1 | Tokens read | `tests/test_design_system.py` | unit | The `contrast` and `seen` helpers parse `#rrggbb` and `hsl()`; `fg`, `muted`, `ink`, `done`, `warn`, `danger` are ≥ 4.5:1 on `bg`, `card`, `stripe`, `head` in both themes; each tone on its pill ≥ 4.5; `on-accent` on `accent` ≥ 4.5; no `serif` in `FONTS`; every `var(--x)` without a fallback in the shared, frame, page and report stylesheets names a token of `css_vars()` or a property those stylesheets set (`--tint`, `--fill`), so a removed token can't be left behind |
| 2 | Frame | `tests/test_design_system.py` | unit | `.wrap` has no `max-width`; `frame.frame` draws one `<nav popover>` with its section headings and every item's icon and word, `aria-current` on `here` only, a count only when above 0 (with "waiting" for a screen reader) and a `popovertarget` button; `FRAME_CSS` parses, folds at 900px and puts the top bar in the last row there; every holder of a `menu` (`.page-head`, `.table-foot`, `.actions`, `.toolbar`) is `position:relative`; `p` and `.note` stop at 62ch; the panel's width is the token; under 900px `.sticky-submit` stands above the bar; the bar wraps, and `.fine` is hidden at 640px; no rule but the phone one sets an `!important` size on a text box, and that rule names input, select and textarea |
| 3 | Page head | `tests/test_design_system.py` | unit | `page_head("Schedules", count=6)` says "6 Schedules"; `more` sits behind "More actions"; values are escaped |
| 4 | Pills, tabs, folds, menus | `tests/test_design_system.py` | unit | `pill` keeps shape and word; a stacked row and a framed cell keep side padding; folds alternate; a `Fold` is its own `tbody` with a labelled checkbox, open only when asked; `row_menu` with no items is ""; `status_counts` with 1,234 failed reads "1,234 failed", links to its filter, and only the one in use is `aria-current`; a `Tab` with count 0 says "0", with None nothing |
| 5 | Quick views | `tests/test_listview.py` | unit | Counts per quick view by hand over `BOOKS`; the matching one is current; its address holds only its filters; an unknown filter key raises, and so does `per=30` |
| 6 | Server search | `tests/test_listview.py` | unit | `q` narrows by name and `words`; shows as a removable tag; `cleared_url` drops it |
| 7 | Paging | `tests/test_listview.py` | unit | 130 items, `per=25`, page 3 → 51–75 of 130; band totals are whole; page 99 → the last; a filter change returns to page 1; junk `page`/`per` → defaults; no items → total 0, first 0, one page, no footer |
| 8 | Footer, columns, bulk, row actions | `tests/test_listview.py` | unit | `hide=pages` drops the column and the menu offers it back; first column never hides; `hide=nonsense` hides nothing; bulk form and tick boxes only with `bulk`; actions precede the name; with two pages the empty line says how to search all; a bulk button has its kind |
| 9 | Search script | `tests/test_page_scripts.py` | integration | Existing test with `Spec.words`; with `data-pages` the status adds "on this page. Enter searches all"; a box filled by the server narrows on load and says why a row matches; a row's action labels are not searched |
| 10 | Tone | `tests/test_status.py` | unit | `done` and `passed` are toned `done`; `.mark.done` and `.mark.pill` in `MARK_CSS` |
| 11 | `/design` and frame on the Desk | `engine/tests/test_desk_design.py` | integration | Through the Desk test server: `/design` 200 with a pill, tabs, quick views, footer, bulk form, its total and state counts equal to those counted from `ROWS`; `?page=2` shows the second page; a temp git repo is listed in the sidebar; with two runs waiting in one project, one in a second and none in a third, the project items say 2, 1 and nothing, the Inbox item and the top bar 3 ("3 wait for you"), and one less after an answer; `unattended = false` says so in the top bar, true says nothing; `layout` given a plain `EngineSettings` draws no projects; every page says the engine's health. On a Desk with `background=True` whose `live` is held by an event, a page answers with "Engine not read yet"; once released and read, it says the health |
| 21 | The frame's reading fails | `engine/tests/test_desk_design.py` | integration | `ops.frame_state` raises on the first read: pages answer 200 without projects or tabs, light the cross-project item and say "What waits is not read"; a project without `[deploy]` gets the 404; a later good read brings all of it back |
| 13 | Every component has a sample | `engine/tests/test_desk_design.py` | unit | Each `ui` or `ui_frame` function named in the components section of `docs/designs/design-system.md` is called in `design_page.py` (`row_menu`: by `list_table`), and `pill`, `status_counts`, `button_link`, `menu`, `row_menu`, `tabs`, `Fold` and `page_head` are named there |
| 14 | Refresh keeps state | `tests/test_page_scripts.py` | integration | Over a live region: an opened `Fold` and a ticked row are as the reader left them after a refresh; a row that is gone takes its tick with it; a region with an open row menu is not replaced |
| 15 | Urgency | `tests/test_reports.py` | unit | `status.URGENCY` holds every tone in `STATUSES`, once; existing order cases pass |
| 22 | One place lit, by the crawl | `engine/tests/test_desk_links.py` | integration | Every page the crawl reads that the frame draws has at most one `aria-current="page"` in its sidebar, and none only for `/design` and "Not found" |
| 16 | The crawl's skip rule | `engine/tests/test_desk_links.py` | unit | Over made-up links of two pages, two sizes and two hidden columns: each value is opened once, a link of values already read is skipped |
| 17 | Pages in the new frame | `engine/tests/test_desk.py`, `test_ci_desk.py`, `test_production.py`, `test_flows_desk.py` | integration | What they proved before, read from the nav item's parts or from `<main` |
| 18 | Places | `engine/tests/test_desk_design.py` | integration | The six tab pages light the project and show its tabs with one current, the project's head keeps what the page adds (a primary button) and says how many wait there, linked to the Inbox for that project, and Runs and Projects show only its rows; a run, flow, add-step, skill, setup, template, new-task, Tasks-settings and pipeline page light the project and show one back link to the tab or page above; a confirm and an error page light what they go back to. `/flows?project=none`, `/runs?project=x/unknown` and `/projects?project=x/unknown` have no project head and light the cross-project item. A project without `[deploy]` answers 200 with its reason, an unknown one 404; a project with no runs says so by name; `/engine` and `/fleet` light System and show both tabs |
| 20 | Repo redirects | `engine/tests/test_desk.py` | integration | Adding and removing a repo land on All projects with their notice (the add form is there); setting up a flow lands on that project's Setup with its notice |
| 19 | One project's runs | `tests/test_runlog.py` | unit | `recent(2, project)` returns that project's two latest among others' newer runs; without a project, unchanged |
| 12 | Preview | `engine/tests/test_desk_design.py` | integration | `preview.server(0)`, the one `main` starts, listens on `127.0.0.1`: `/`, `/desk.css`, `/desk.js` 200, else 404; both assets equal the Desk's |

The link crawler would otherwise read every subset of hidden columns, past its limit of 400 pages:

```python
# engine/tests/test_desk_links.py  (`keys_of` in full; SHOWN is unchanged)
def keys_of(target: str) -> tuple[str, ...]:
    """For a list whose address holds its presentation and its filters: a key for each. A link is read unless all
    were already read, so every filter combination, presentation, page, page size and hidden column is opened, not their
    product."""
    url = urlsplit(target)
    if url.path not in SHOWN:
        return ()
    pairs = sorted(parse_qsl(url.query))
    shown = [p for p in pairs if p[0] in SHOWN[url.path]]
    filters = [p for p in pairs if p[0] not in (*SHOWN[url.path], "per", "page", "hide")]
    paging = [f"{url.path} {k} {value}" for k, v in pairs if k in ("per", "page", "hide") for value in v.split(",")]
    return (f"{url.path} shown {urlencode(shown)}", f"{url.path} filters {urlencode(filters)}", *paging)
```

Reuse `tests/test_listview.py`'s `BOOKS`/`SPEC`/`state`, `tests/isolation.py`, and the server fixture of
`engine/tests/test_desk.py`.

Added after the code review: a page after a change while the engine is blocked; a frame read that fails after a good one;
an unreadable project's item, tabs and top bar (`test_desk_design.py`); `?q=` finds a flow by every word its card or row
shows, and a project's tab has its own figures (`test_flows_desk.py`); a band split across two pages (`test_listview.py`);
the order of the sidebar's `inset` and `top`, and the target sizes (`test_design_system.py`).

## Looks

```toml
[[look]]
id = "design"
page = "/"
```

## Implementation Checklist

1. Change the palette, fonts and sizes in `plugins/factory/sfactory/ui/tokens.py`.
2. Add the `done` tone, `URGENCY` and `mark`'s class in `plugins/factory/sfactory/status.py`, and read it in `plugins/factory/sfactory/reports/layout.py`.
3. Add the `project` argument to `recent` in `plugins/factory/sfactory/runlog.py`.
4. Add quick views, search, paging and hidden columns to `plugins/factory/sfactory/ui/listview.py`.
5. Add the components and restyle tables, buttons, controls and the panel in `plugins/factory/sfactory/ui/html.py`.
6. Create `plugins/factory/sfactory/ui/frame.py` and re-export it in `engine/engine/factory.py`.
7. Add `FrameState` and `frame_state` in `engine/engine/ops.py` and the `frame` and `frame.health` readers in `engine/engine/readings.py`.
8. In `engine/engine/desk/pages.py`, draw `layout` through the frame with `NAV`'s sections, project places, each page's item and way back (the caller table), without breadcrumbs; keep state by `data-keep` and delete the styles the system owns.
9. Declare `words` and pass the project place in `engine/engine/desk/flows_pages.py`.
10. Remove `--serif` and `--radius-s`, and pass each page's place, in `engine/engine/desk/backlog_pages.py`.
11. Pass each page's place in `engine/engine/desk/ci_pages.py` (with `ci_url`), `engine/engine/desk/act_pages.py` and `engine/engine/desk/inbox_pages.py`.
12. Remove `--serif` and the table rules the system now owns in `plugins/factory/sfactory/costpage.py`.
13. Replace `--radius-s` in `plugins/factory/sfactory/reports/page.py`.
14. Create `engine/engine/desk/design_page.py`.
15. Create `engine/engine/desk/assets.py`; serve it, add `/design`, the frame reading, the project routes and the `about` redirects in `engine/engine/desk/server.py`.
16. Create `engine/engine/desk/preview.py`.
17. Add `[look] serve` to `.factory.toml`.
18. Replace `docs/designs/design-system.md` with the text of `docs/designs/432-design-system-after-temporal-s-ui-tokens-frame-components/design-system.md`.
19. Delete `docs/designs/432-design-system-after-temporal-s-ui-tokens-frame-components/design-system.md`, and point the links to it in this folder's `design.md` and `REVIEW.md` at `docs/designs/design-system.md`.
20. Reword the serif and breadcrumb lines in `plugins/factory/skills/data-presentation/SKILL.md` and the one in `docs/designs/desk.md`.
21. Update `tests/test_design_system.py`.
22. Update `tests/test_listview.py`.
23. Update `tests/test_page_scripts.py`.
24. Update `tests/test_status.py`, `tests/test_reports.py` and `tests/test_runlog.py`.
25. Create `engine/tests/test_desk_design.py`.
26. Update `engine/tests/test_desk_links.py`, `engine/tests/test_desk.py`, `engine/tests/test_ci_desk.py`, `engine/tests/test_production.py`, `engine/tests/test_flows_desk.py`, `engine/tests/test_flow_desk.py` (with its digests) and `engine/tests/test_backlog_engine.py`.
27. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [x] `ui/tokens.py` holds the task's page, surface, text, muted and accent values; no `serif`, `--radius-s` or `--page-width` remains in `plugins/` or `engine/` (test 1).
- [x] Every Desk page is drawn by `ui/frame.frame`: sidebar in five sections with icons and the projects, a top bar with what waits, the spend switch while off and the engine's health, content with no maximum width (test 2, 11).
- [x] Every page with a place lights exactly one sidebar item, and a page about one project lights that project; its tab pages share one head and six tabs, the pages below have one back link; no project scope is stored (tests 18, 22).
- [x] `ui/frame.page_head`, `ui.pill`, `status_counts`, `menu`, `row_menu`, `tabs`, `Fold`, the table footer and `Bulk` exist and each appears on `/design` (tests 3, 4, 8, 11, 13).
- [x] `listview.State` keeps quick view, filters, search, page, page size and hidden columns in the address (tests 5 to 8).
- [x] The Desk and the preview serve the same stylesheet and script, and a live refresh keeps what the reader opened or ticked (tests 12, 14).
- [x] `docs/designs/design-system.md` states tokens, each component with when to use it, and the filter and action rules (test 13 for the components).
- [ ] `/design` reads in both themes and has no sideways scroll at phone width, with the sidebar folded (look:design).
- [x] `factory verify` passes.

## Rules that change (task item 3)

| Was | Becomes |
|---|---|
| Serif titles, findings and figures | Sans everywhere; the finding stays under the title |
| One 1100px column | Full width; prose capped at 62ch |
| Eleven flat links, two rows when narrow | A sidebar in sections with the projects; a menu and a bottom bar under 900px |
| A project is a section of one page | A project is a place with tabs |
| Breadcrumbs, most of them through "Projects" | One back link to the page above |
| Panels 640px | Up to 720px |
| No framed tables; hairlines only | Framed tables, tinted header, alternating rows. Sections still are not boxes |
| "Filter" menu; controls hand-listed | Quick views, "Add filter", tags; paging, columns, row and bulk actions |
| "Done" is quiet grey | Teal, with its shape and word |

## Open Questions

- [ ] The mockup: is this the look and arrangement you want? The task says you approve it before anything is built. Recommended: yes.
- [ ] Projects in the sidebar instead of the top-bar project picker the task names? Recommended: yes. Temporal's picker separates isolated worlds; here a remembered scope would hide waiting decisions, and only two pages could be narrowed by one today.
- [ ] "Side panel": read as both the left sidebar and the panel that slides in from the right. Recommended: as above, five sections on the left, one wider panel on the right, pages for things with tabs.
- [ ] The sidebar's Backlog becomes one list of tasks across projects (Needs you, In a flow, Blocked; by project), instead of a card a project? Recommended: yes; All projects already says how each project stands, and nothing answers "where is this task" today. Comes with #434.
- [ ] Flows not grouped by default, with Department as a column (grouped one click away)? Recommended: yes; 17 flows fit one screen, and one list sorts by cost across departments. Comes with #434.
- [ ] `/decide` goes once the Inbox's panel holds its tick boxes and files? Recommended: yes, in #434; until then both show a decision.
- [ ] Table as the Flows page's default, cards one click away (you asked for the toggle in #380, where cards stayed first)? Recommended: yes, the page is read to compare spend and use; changes with #434.
- [ ] Runs grouped by day by default? Recommended: yes, it is read as a timeline; changes with #402.
- [ ] One "System" item for Engine and Machines? Recommended: yes, both are rarely opened and both are the factory's machinery.
- [ ] Opening a run from "all Runs" shows it as part of its project (project lit, back link to the project's Runs; the browser's Back returns to the full list)? Recommended: yes, a thing then always has the same place.
- [ ] Clicking a project opens its Backlog, not its setup? Recommended: yes, the common question is where its work is.
- [x] Temporal's exact palette, not only its layout? Recommended and taken: yes (the task's default).
- [x] Does the finding sentence stay? Taken: yes, under each title, in sans.
- [x] Light and dark: follow the system setting.
- [x] Bulk approve in the Inbox? No; `Bulk` has no user yet and is only shown on `/design`.
- [ ] The split between this task and #434: navigation, colour, type and table style land here; each page's content is rearranged by #434 and #400 to #404. Recommended: yes.
- [ ] Add `[look] serve` to this repo's `.factory.toml` (the factory then runs that command from a checkout, outside the agent's sandbox)? Recommended: yes, it serves sample data on loopback only; without it no step can take the screenshots each PR asks for.
- [ ] "Before and after screenshots": `/design` is new, so this PR has only "after"; live pages can't be served for a look without fixtures for the whole Desk. Recommended: file a task for that before #434, which needs it for every page.
- [ ] One PR or one per migration step (the task's "one PR each")? A run delivers one PR. Recommended: one PR for part 1, committed in the checklist's order.
- [ ] The data-presentation skill (used by every product) names the serif. Recommended: reword it as listed, so the factory's rule and its design system agree.
- [ ] No split into sub-tasks although 41 files change: tokens, frame and navigation only work as one. Recommended: keep as one.
- [x] `[look] serve` in `.factory.toml` (item 17): a person added it in commit 2d28f14.
- [ ] Should a design step refuse a mockup the Desk can't draw? Today only a report's page is checked. Recommended: yes, as its own task: the design step runs `factory page check` on a new `mockup.html`, so a mockup that needs a script never reaches you again.
- [ ] Thirteen of the code review's 15 minor findings are still open (you asked for the nine major ones; the stale note about item 17 and the literal count of tabs in a test are corrected). Recommended: one follow-up task.
- [ ] Two addresses the caller table leaves out: a confirm or error page that goes back to `/decide` lights Inbox, and "Nothing to change" after an unchanged CI or project form lights the page it came from (the table has it light nothing, test 22 allows that only for "Not found"). Recommended: yes, built so.
