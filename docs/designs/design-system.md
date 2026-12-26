# The factory's design system

Every page the factory renders (the Solo Desk, the costs page) and every figure it writes (the terminal included)
comes from one place, `plugins/factory/sfactory/ui/`. The rules it puts into code are the data-presentation skill's
(`plugins/factory/skills/data-presentation/`); this document says where each lives. The look is Temporal's Web UI's
(2.60.1). The arrangement is the factory's own, from what a person comes to do. The design is copied, not the stack:
server-rendered Python, no JavaScript framework.

## What the Desk is for

In order of use. A page, a column or a control that serves none of these is left out.

| # | The person comes to | Where | So |
|---|---|---|---|
| 1 | **Decide** what waits for them, often on a phone | Inbox | The count is on every page; reading and answering happen beside the queue |
| 2 | **Check** that nothing is broken or stuck | Overview | The finding first; only exceptions are loud |
| 3 | **Follow** where an idea, a task or a run is | Backlog, Runs | State first in every row; one click to the run |
| 4 | **Look at one project** | the project's tabs | A project is a place in the sidebar, not a filter remembered |
| 5 | **Start** work | Backlog, Flows, Overview | One primary button on the page that owns the thing |
| 6 | **Set up** how work is done, rarely | Flows, project Setup, System, Costs | Last in the sidebar |

## What is taken from Temporal, and what is not

| Temporal does | Here | Why |
|---|---|---|
| Left sidebar, icon and word, the one in use filled, a line between two groups | Taken, with section headings and the projects listed | Eleven unlike destinations read better in groups |
| Namespace picker that scopes every page | **Not taken**: each project is a sidebar item with its own tabs | A namespace is a world of its own; projects share one inbox and one budget, and a remembered scope would hide a waiting decision |
| Page head: count as title, Refresh, status counts, one button | Taken for lists | |
| Saved views in a bar above the table | Taken as quick views, fixed by the page; none stored | One person; an address is a saved view |
| Filter chips, "Add filter" | Taken; no query language | Tens to hundreds of rows, not millions |
| Framed dense table, footer with page size and columns | Taken | |
| No group-by in a list | **Partly taken**: one list unless the bands answer the question | Runs by day, tasks by milestone or project, production by product. Flows follow Temporal: one list |
| No card view | Mostly taken: a table unless the shape is the information | Below |
| Details open as a full page or an expanded row; drawers only for settings | A page or an expanded row, **and** a reading panel for a queue worked through | Deciding in a queue must not lose the place |
| Bottom bar on a phone | Taken: the top bar moves to the bottom | Menu and the waiting count sit under the thumb |
| Collapsible icon sidebar | Not taken | It needs stored state and a script; 208px leaves tables room |
| Timezone picker, codec, batch jobs, raw query | Not taken | Nothing here needs them |

## Navigation

| Sidebar section | Items | Holds |
|---|---|---|
| (none) | Overview, Inbox (count) | what to look at first |
| Work | Backlog, Runs | work across every project |
| Projects | each project (its waiting count), All projects | one project |
| Shipping | CI, Production | what leaves the factory |
| Factory | Flows, Costs, System (Engine, Machines as tabs) | the factory itself |

| Rule | |
|---|---|
| One place lit | A page about one project (a run, a flow, a task form, a pipeline) lights that project, whichever list you came from; any other lights its own item. A confirm step lights what it goes back to; "Not found" and `/design` light nothing |
| One way back | A page below another has one back link above its title; no breadcrumbs |
| A project's place | Its name, then tabs: Backlog, Runs, Flows, CI, Production, Review, Settings, Setup. Each tab is that page with `?project=`, so the address holds the place. A project whose setup can't be read stays listed: it opens its Setup, which says why, and Backlog, CI and Production lead there |
| Cross-project lists stay whole | Inbox, Runs, Backlog, Flows from the sidebar show every project; Project is a filter or a group there |
| Under 900px | The sidebar is behind a Menu button (a popover: no script); the top bar sits at the bottom |

## Opening something

| What is opened | Opens as | Test |
|---|---|---|
| A thing worked through in a list: a decision, a task, a flow's step | The panel beside the list, with its own address; full width on a phone | You will go back to the list and take the next one |
| A few facts about one row: a run's step | The row expands under itself | Fits in a few lines |
| A thing with parts of its own: a run, a flow, a project, a CI pipeline | A full page with a back link and tabs | It has tabs |

There is one panel (`ui.panel`, `--panel-width`), and no second page shows the same thing. Two things still differ:

| Today | Becomes |
|---|---|
| `/decide` shows a decision as a page: only it has an approval's tick boxes (`form.checks`) | The Inbox's panel takes them and `/decide` goes, with its own design (a behaviour change). Until then the panel links to it |
| Backlog's panel has Expand (1080px) | Stays, as the reader's choice for a long task |
| A decision with a report page opens a wider panel (960px), so the page can be read | Stays; these two are the only other widths |

## Table, queue, board or cards

| Form | When | Used by |
|---|---|---|
| **Table** (the default) | Many of one kind compared by the same fields | Runs, Flows, All projects, CI, Production, Costs, Machines, Backlog's List |
| **Queue** (two lines a row) | Each item is read as a sentence and answered | Inbox |
| **Board** | Where an item sits is the information | Backlog |
| **Cards** | A card shows something a row cannot: a picture | Flows' second view (the flow's shape) |

Never a grid of cards for facts: facts of many things are a table, of one thing `facts`.

## Every list

| List | Quick views | Grouped by, default first | Sorted | Form |
|---|---|---|---|---|
| Inbox | Waiting, Answered | none, Project | oldest first | queue |
| Backlog (one project) | All, In a flow, Blocked | lanes: milestone, department, kind, priority, none | plan order | Board, List, Plan |
| Backlog (every project) | All, In a flow, Blocked | Project, none | plan order | table, a row a task |
| Runs | All, Running, Waiting for you, Didn't finish, Today | Day, Flow, Project, none | newest | table |
| Flows | All, On a schedule, Attached to none | none, Department, What starts it, Who has it | name | Table (Department is a column), Cards |
| All projects | — | none | waiting first | table |
| CI runs | All, Failed, Running | none, Project | newest | table |
| Production | — | Product | environment order | table |
| Costs | By department, project, model, task (tabs over one table) | none | cost | table |
| Machines | — | none | name | table |

**When to group:** by default only when the band changes what you do or how you scan, there are about ten bands or
fewer, and most hold more than one row. Never by what the page is already scoped to. A value the whole band shares
leaves the columns. A list that fits one screen is not grouped: 17 flows in 7 departments are two rows a band, so Flows is
one list.

Every list draws from its `listview.Spec` through `toolbar` and `list_table` (or `list_cards`); the Backlog's board
keeps its lanes.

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
| Sizes | 32px controls under a mouse, 44px under a finger; sidebar 208px, top bar 48px, panel up to 720px; content at full width |

Light and dark follow the system setting. No state is told by colour alone: every one has its word and its shape
(`sfactory/status.py`).

## The frame (`ui/frame.py`)

| Part | Rule |
|---|---|
| Sidebar | Sections as above; an app declares them, the frame draws them |
| Top bar | The same on every page: how many wait for you (a link to the Inbox), "Runs off" while unattended runs are off, the engine's health. "What waits is not read" and "1 project can’t be read" when so. A phone leaves out an engine that runs well |
| Page head (`page_head`) | A list: the count is the title ("128 Runs"), Refresh and read time, one primary button at the right, and status count pills only when the list has no quick views. A project's tab: the project's name, what waits there, and the tab's own button and read time. A detail page: back link, status and name, one button and "More actions" |
| Content | Full width; running prose and notes stay under 62ch |

## Components (`ui/html.py`), and when to use each

| Component | Use it for | Not for |
|---|---|---|
| `lede` | The one-sentence finding under a title: what to act on | A second sentence of explanation |
| `pill` | A state in a table cell, a page head or a count | A state inside a sentence: `mark` |
| `status_counts` | How many are in each state, each opening that filter, for a list with no quick views | A list with quick views: they count already |
| `button`, `button.secondary`, `.quiet`, `.danger`, `button_link` | Actions; one primary in a section | A link to read something |
| `menu`, `row_menu` | "More actions"; a row's actions, an icon at the row's start (a popover, so the table never cuts it off). What holds a `menu` is `position:relative` | A single action: a button |
| `table`, `list_table` | Rows to compare; framed, compact, underlined links | Named values of one thing: `facts` |
| `Fold` (a row of `table`) | A row whose detail is read on demand | Detail everyone needs: a column |
| table footer (`list_table`) | Page size, paging, shown columns | A table that is not a list |
| `tabs` | A project's places, the parts of one detail page, quick views, each with its count; the address holds the tab | |
| `facts` | A detail page's facts, as a grid | A comparison |
| `toolbar` (quick views, search, Add filter, Group, view, Sort) | Narrowing and arranging a list | Anything a page draws by hand |
| `picker` | Giving a thing to some of a list | Bulk actions on a list |
| `panel`, `queue` | See "Opening something" and "Table, queue, board or cards" | |
| `card` | The one box: the part a page is acted from, a confirm step | Grouping: `section` |

Forms (`ui/form.py`) and the parts of a detail page (`ui/detail.py`), each with its own sheet beside `ui.CSS`:

| Component | Use it for | Not for |
|---|---|---|
| `form.field`, `form_grid` | A labelled setting (label tied to its control) in a grid of as many columns as fit | A one-line control beside other content: `inline_form` |
| `form.choice_grid` | Picking one of a few by name and what it does, with a box to find one | A long list: `toolbar` |
| `form.checks` | Tick boxes, a tap-high row each | One switch: a button |
| `form.inline_form`, `add_link`, `danger_zone` | A one-line action; "+ Add" where the thing shows; a removal set apart | The page's main action |
| `form.pending_changes`, `sticky_actions` | Changes not yet published, with their actions; the submit row of a long form | |
| `detail.callout` | What the page needs read first (why a run ended, a problem), or the result of an action (`live`, announced) | A state in a cell: `pill` |
| `detail.info` | The ⓘ beside a title | Text everyone needs |
| `detail.codeblock`, `tags`, `plain_list`, `artifact`, `kept_page` | A log or brief; a run of names; a list with no bullets; a kept file; a kept page framed | |
| `detail.meter`, `timeline` | How much of a whole (a budget, by its state); when each job waited and ran | Parts of a whole: `shares` |

No page carries a stylesheet: a page that needs a look the system lacks adds it to one of these, for every page
(`tests/test_design_system.py`).

`strip`, `tiles`, `rail`, `split`, `bars`, `shares`, `flowchart` keep their duties, in the new tokens.
`/design` on the Desk shows each of these with sample data. A part inside a live region keeps what the reader opened
or ticked by its own key (`data-keep`).

A page is three layers, in order: **the decision** (`lede` or the page head), **the meaning** (tables, facts, strips,
each figure with what it is compared to), **the mechanics** (`mechanics`, folded).

## What a short list shows

A list in a tile, a panel or a line of text folds by state first: everything that needs the person (waiting on them,
failing, held, overdue) is always shown, however many there are. Of the rest it shows `glance` items, and the others
fold behind "N more", which opens them (`listview.fold`). `glance` is one display setting for every list, never a
count per list: engine.toml `glance`. Its default is 4, which is how many items a person takes in at once (Cowan 2001,
`ui.tokens.GLANCE`). It is shown and changed on System ("How lists show"), with `factory engine display` and through the
API (`/engine/display`, the `glance-set` action), all through `ops.set_display`. A long list is paged, never cut: the Runs page
reads every run, and the API's `/runs` and `/actions` take `per` and `page`.

What the layout fixes, the layout decides:
- Words that may run long (a step's name in its box, the reason a step went badly) are whole in the page. The
  screen clamps them to two lines (`ui.clamp`, `.fc-title`); a hover (the title) or a tap shows all of it. Nothing
  is cut at a count of characters.
- A table cell never widens its column past `--cell-measure` (`ui.tokens.CELL_MEASURE`, half the prose measure): text
  too long is cut with an ellipsis, and all of it shows as a tooltip on hover, on keyboard focus and on a tap. It is
  the shared `table` and `list_table` styles and script, nothing per table; on a phone cells stack and show whole.
  `/design` has a sample ("A long cell").
- The board places one column per cell (`grid-auto-flow: column`), so no count of columns is written down.
- The exported costs page folds each cut, the department × project grid and its sessions past a glance, in plain
  `<details>`. Nothing is merged into an "Other" row.

## A list page

A page declares a `listview.Spec` (path, `Facet`s, `Grouping`s, `Sort`s, views, `Quick` views, the words a row is
found by). No page writes a control, a band or a list table of its own.

| Rule | What it means |
|---|---|
| Quick views first | A named set of filters above the toolbar, each with its count |
| Add filter, then chips | Each filter in use is a tag to remove; "Clear all" from two |
| The address is the view | Quick view, filters, search, group, sort, view, page, page size and hidden columns are all in it. An unknown value of a choice is the default; an unknown filter value matches nothing |
| A choice starts at page one | Changing a filter, search, group, sort or page size goes back to the first page |
| Search | Typing narrows what is on the page; Enter searches the whole list, on the server, and works without script. A list of several pages says so when nothing on this page matches |
| Counts say what a click gives | Counted under the other filters; a value with none is hidden unless in use |
| A long filter folds | More than 7 values: folded, with a box to find one |
| "—" and zero | "—" is no figure; a zero is "0"; unknown sorts last |

## Lists: actions

| Rule | What it means |
|---|---|
| A row's actions | One icon button at the start of the row (`row_menu`), never a row of buttons. The queue keeps its two quiet answers in the row |
| Bulk actions | Tick boxes only where acting on many is safe, and the bar appears only while a row is ticked; its buttons are secondary, or danger with ✕. No bulk approve |
| A change is shown first | Every action opens its confirm step |

## Phone

The sidebar folds behind Menu, the top bar sits at the bottom, rows stack into labelled lines, the panel is full
width, tap targets are 44px, no page scrolls sideways.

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
without red and green, that a table and a list stack on a phone, that the sidebar folds, that no stylesheet uses a token
that is gone, and (`engine/tests/test_desk_design.py`) that every component named here has its sample on `/design` and
that no page lights more than one sidebar item, and each but `/design` and "Not found" lights one
(`engine/tests/test_desk_links.py`).
