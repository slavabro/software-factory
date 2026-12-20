# The factory's design system

Every page the factory renders (the Factory Desk, the costs page) and every figure it writes (the terminal included)
comes from one place, `plugins/factory/sfactory/ui/`. The rules it puts into code are the data-presentation skill's
(`plugins/factory/skills/data-presentation/`); this document says where each lives. The model is Temporal's Web UI
(2.60.1, the engine's own): its frame, colour, type, tables, table actions and filtering. The design is copied, not
the stack: server-rendered Python, no JavaScript framework.

## Tokens (`ui/tokens.py`)

| Kind | Values (light / dark) |
|---|---|
| Page, surface | `#ffffff` / `#111111`, `#fbfbfa` / `#191919` |
| Text, muted | `#1e1d1b` / `#fbfbfa`, `#544e4c` / `#c3c2bb` |
| Accent | indigo `#3e63dd` as a fill (white text on it); as link text `#3a5bc7` / `#9eb1ff` |
| States | running blue (the link indigo), done teal `#00705f` / `#0bd8b6`, attention amber `#8f5300` / `#ffca16`, failed crimson `#c01048` / `#ff92ad`; each with its pill fill |
| Tables | tinted header row, alternating rows |
| Type | system sans everywhere, mono for IDs and payloads; 24px titles and figures, 14px body, 12px labels and notes; 16px in a phone's text box |
| Shape | 4px corners, round pills, thin translucent borders |
| Sizes | 32px controls under a mouse, 44px under a finger; sidebar 208px, top bar 48px; content at full width |

Light and dark follow the system setting. No state is told by colour alone: every one has its word and its shape
(`sfactory/status.py`).

## The frame (`ui/frame.py`)

| Part | Rule |
|---|---|
| Sidebar | Every page of the app, an icon and its word; the one in use filled. Under 900px it folds into a menu button (a popover: no script) |
| Top bar | The project picker at the left, the engine's health at the right. A page that filters by project opens filtered; else the choice opens that project on Projects |
| Page head (`page_head`) | A list: the count is the title ("6 Schedules"), Refresh and read time, status count pills, one primary button at the right. A detail page: back link, status and name, one button and "More actions" |
| Content | Full width; running prose and notes stay under 62ch |

## Components (`ui/html.py`), and when to use each

| Component | Use it for | Not for |
|---|---|---|
| `lede` | The one-sentence finding under a title: what to act on | A second sentence of explanation |
| `pill` | A state in a table cell, a page head or a count | A state inside a sentence: `mark` |
| `status_counts` | How many are in each state, each opening that filter | Totals that are not states |
| `button`, `button.secondary`, `.quiet`, `.danger`, `button_link` | Actions; one primary in a section | A link to read something |
| `menu`, `row_menu` | "More actions"; a row's actions, an icon at the row's start (a popover, so the table never cuts it off). What holds a `menu` is `position:relative` | A single action: a button |
| `table`, `list_table` | Rows to compare; framed, compact, underlined links | Named values of one thing: `facts` |
| `Fold` (a row of `table`) | A row whose detail is read on demand | Detail everyone needs: a column |
| table footer (`list_table`) | Page size, paging, shown columns | A table that is not a list |
| `tabs` | The parts of one detail page, each with its count; the address holds the tab | Narrowing a list: quick views |
| `facts` | A detail page's facts, as a grid | A comparison |
| `toolbar` (quick views, search, Add filter, Group, view, Sort) | Narrowing and arranging a list | Anything a page draws by hand |
| `picker` | Giving a thing to some of a list | Bulk actions on a list |
| `panel`, `queue` | Things that wait, opened beside the list | |
| `card` | The one box: the part a page is acted from, a confirm step | Grouping: `section` |

`strip`, `tiles`, `rail`, `split`, `bars`, `shares`, `flowchart` and the panel keep their duties, in the new tokens.
`/design` on the Desk shows each of these with sample data. A part inside a live region keeps what the reader opened
or ticked by its own key (`data-keep`).

A page is three layers, in order: **the decision** (`lede` or the page head), **the meaning** (tables, facts, strips,
each figure with what it is compared to), **the mechanics** (`mechanics`, folded).

## Lists: filtering

A page declares a `listview.Spec` (path, `Facet`s, `Grouping`s, `Sort`s, views, `Quick` views, the words a row is
found by). No page writes a control, a band or a list table of its own.

| Rule | What it means |
|---|---|
| Quick views first | A named set of filters above the toolbar (All, Failures, Running, Today), each with its count |
| Add filter, then chips | Each filter in use is a tag to remove; "Clear all" from two |
| The address is the view | Quick view, filters, search, group, sort, view, page, page size and hidden columns are all in it, so it can be bookmarked and sent. An unknown value of a choice is the default; an unknown filter value matches nothing |
| A choice starts at page one | Changing a filter, search, group, sort or page size goes back to the first page |
| Search | Typing narrows what is on the page; Enter searches the whole list, on the server, and works without script. A list of several pages says so when nothing on this page matches |
| Counts say what a click gives | Counted under the other filters; a value with none is hidden unless in use |
| A long filter folds | More than 7 values: folded, with a box to find one |
| "—" and zero | "—" is no figure; a zero is "0"; unknown sorts last |

## Lists: actions

| Rule | What it means |
|---|---|
| A row's actions | One icon button at the start of the row (`row_menu`), never a row of buttons |
| Bulk actions | Tick boxes only where acting on many is safe, and the bar appears only while a row is ticked; its buttons are secondary, or danger with ✕. No bulk approve in the Inbox |
| A change is shown first | Every action opens its confirm step, as before |

## Phone

The sidebar folds into a menu, rows stack into labelled lines, a panel spans the toolbar, tap targets are 44px, no
page scrolls sideways.

## Drawing a flow

`ui.flowchart` (one line: `ui.flowline`): left to right, wrapping. A step's box holds its number, a short name and one
line. The outline says the kind (agent pill, script square, decision hexagon, production octagon, called flow
stacked), always with the word; the tint is never the only signal; on a run page the state's colour replaces the tint.

## What is configuration, not code

Words that belong to a project live in its `.factory.toml`: a CI stage's name and jobs, what a check proves
(docs/factory-ci.md). The factory's own vocabulary lives with the model that owns it (`ci.model.Kind.words`,
`status.STATUSES`).

## Held by tests

`tests/test_design_system.py` fails a page module that writes a colour, a font stack, a type size or a radius, builds a
table by hand, boxes a section, draws a list control, or restates a rule or the frame the system owns; it parses every
stylesheet; it checks that every token reaches both themes, that text and pills read (4.5:1), that step tints stay apart
without red and green, that a table and a list stack on a phone, that the sidebar folds, that no stylesheet uses a token that is gone, and
(`engine/tests/test_desk_design.py`) that every component named here has its sample on `/design`.
