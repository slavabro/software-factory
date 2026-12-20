# The factory's design system

Every page the factory renders (the Factory Desk, the costs page) and every figure it writes (the terminal included)
comes from one place, `plugins/factory/sfactory/ui/`. The rules it puts into code are the data-presentation skill's
(`plugins/factory/skills/data-presentation/`); this document says where each lives. Decided 2026-12-04 after an audit of
every Desk page.

## What the audit found

The same faults ran across pages, so they are fixed in the base, not page by page:

| Fault | Where | Fixed by |
|---|---|---|
| Mechanics as the main label: build IDs in every header, hosts, namespaces and paths as the Engine page's content, runner IDs and attempts on CI | header, Engine, CI | the three layers (below); `mechanics()` |
| No finding: the title only names the page | Overview, Projects, Runs, Engine | `lede()` on every page, written from the data |
| No "compared to what": durations and costs alone | CI, flow runs, costs | `fmt.usual`, `fmt.against`, `fmt.share` |
| Boxes inside boxes: a card per section, equal-height project cards | Overview, Projects, Engine, costs | `section()`: space and a hairline |
| Two primary buttons side by side; a primary button repeated per row | Needs you, Templates | `actions(primary, *quiet)` |
| Tables hand-built in four styles, only one stacking on a phone | everywhere | `table()`, with `Col` and `Wide` |
| Tokens defined twice (the Desk and the costs page); money, durations and "ago" formatted two or three ways | status.py, costpage.py, pages.py, ci | `tokens.py`, `fmt.py` |
| Grammar from code: "1 steps", "1 sessions"; a finding saying "from Upgrade to Upgrade" | Flow, Costs | `fmt.plural`, findings that read the shape |
| A disclosure (ⓘ) inside a paragraph, pushed onto its own line | Templates | `lede()` is a block |
| Boxes for reading, none for acting: the Overview's actions a row among the figures (2026-12-06: "the quick actions could be a card") | Overview, costs | `card()`: the one box, for the part you act from; the costs page's unused card rules removed |

## The parts

| Module | Owns |
|---|---|
| `ui/tokens.py` | every colour (light and dark), font stack, type size, space, radius (`--radius`, and `--radius-s` for what sits in a line of text), tap size (`--tap`, a finger; `--control`, a toolbar control under a mouse), the page width (`--page-width`); `css_vars()` |
| `ui/fmt.py` | how a figure reads: `usd`, `usd_exact`, `tokens`, `duration`, `age` (how long something has waited: `12 min`, `5 h`, `2 days`), `ago`, `plural`, `share`, `commit`, `usual`, `against` |
| `ui/listview.py` | a list page's model, no HTML: `Facet`, `Grouping` (`ONE_LIST`), `Sort`, `Spec` (the registry) and `State` (the query read, what shows, counts, groups, every choice's address) |
| `ui/html.py` | the components and their stylesheet `CSS`: `lede`, `strip` (a label may open its page), `table` (`Col`, `Wide`, totals; a `Col` with `href` and `sort` is a heading that sorts the list), `choice` (one of a few ways to see the same list, as a segmented control), `summary`, `toolbar`, `list_table` with `ListCol`, and `list_cards` (a list page, below), `facts`, `section`, `details`, `mechanics`, `actions`, `empty`, `mark`, `reading` (a live value and how current it is: read, stale, not current, being read), `as_of` and `read_note` (the same for a section, and in a list's finding line), `tiles` and `tile` (windows onto other pages, hairlines, never boxes), `planned` (a window not built yet: a word, a shape and its owner, never a figure), `bars` (a small series, today darkest; `hollow`, a second part outlined on top, read apart by shape; `wide`, a trend filling its window) and `legend` (what solid and hollow mean, in words), `shares` (parts of a whole as sorted bars, never a pie), `rail` and `Stage` (work moving through stages: each stage's count, its oldest item, a flag; left to right on a desk, stacked with ↓ on a phone), `split` (a main column and a side column, one under the other below 900 px), `card` (the part a page is acted from, its actions, and a confirm step: the one box), `picker` and `Pick` (giving a thing to some of a list, below), `flowchart`, `NodeFace`, `flowline`, `flow_cards` and `flow_key` (drawing a flow, below; the layout as data in `ui/flowgraph.py`), the page frame (`.wrap`: one width, the same place on every page) |
| `status.py` | the states' words and shapes (`mark`, `MARK_CSS`), which `ui.CSS` includes; ▽ **Longest wait** marks where work has waited longest (a rail's bottleneck) |

A page is three layers, in order:

1. **The decision** (`lede`): one sentence a person acts on, written from the data ("Nothing waits for you. 1
   schedule is paused. CI passes on both projects."). A list page states its finding, a count, in one quiet line
   instead (`summary`).
2. **The meaning**: what happened and whether it is normal (`strip`, `table`, `facts`), each figure with what it is
   compared to.
3. **The mechanics** (`mechanics`): IDs, hosts, paths, attempts, runners, folded behind "Technical details".

## A list page

A page that lists many of one thing (#398; the Flows page is the first) is three parts, and the data starts on the
first screen:

1. **The finding line** (`ui.summary`): one sans sentence that counts ("16 flows · 4 attached to no project"), how
   current its figures are beside it (`ui.read_note`), and the method behind "ⓘ How this is counted".
2. **The toolbar** (`ui.toolbar`), one line: search, Filter, Group, the view toggle, Sort. Under it, only while
   something is filtered, a removable tag for each filter and how many items are left. A control with nothing to
   choose is left out.
3. **The list**: `ui.list_table` (one table, one header row, one line a row, each group a band that folds) or
   `ui.list_cards` (the page's cards under the same bands).

**The registry.** A page declares a `listview.Spec`: its path, its filters (`Facet`), groupings, sorts and views. The
first of each list is its default and stays out of the address. A new filter is one more `Facet`, a new grouping one more
`Grouping`, a new column one more `ListCol`; no page writes a control, a band or a list table of its own, and
`tests/test_design_system.py` holds it.

| Rule | What it means |
|---|---|
| The address is the view | Every choice is a link, so a view can be bookmarked and sent. An unknown view, group or sort is the default; an unknown filter value matches nothing and shows as a tag to remove |
| Counts say what a click gives | Each value is counted under the other filters; a value with none is hidden unless it is the one in use |
| A long filter folds | One with more than 7 values is folded and has a box to find one, so 80 departments take the room of one |
| One list | `ONE_LIST` among the groupings: no bands, the sort runs over every item. A column that names its `band` says what the bands said whenever the list is not grouped by it |
| Said once | With `fold`, a value every row of a group shares is in the group's line, and a column that says one thing in every group is left out. Never in one list, which has no line to say it |
| "—" and zero | "—" is no figure (no runs, not counted, not read). A zero is "0", with what it means on it; a figure that cannot apply says why ("no agent"). Unknown figures sort last, by name |
| Sort is offered once | The table sorts by its headings, with ↑ or ↓; the Sort menu is for cards and for a phone's table |
| Search | It reads every `[data-row]`, which the components mark, and the words in `data-search` the row does not show; a row found by one says "matches …". It opens folded groups while it runs |
| Control sizes | `--control` (32px) under a mouse, `--tap` (44px) under a finger and at phone width; a filter tag looks smaller than the area that takes the click |
| On a phone | Rows wrap into labelled values, a panel spans the toolbar, a text box is 16px so that iPhone Safari does not zoom the page |
| Without script | Filters, groups, sort, view and folding are links, disclosures and checkboxes; only the search needs script, and its box stays hidden without it |
| Quiet by default | Controls are body ink with hairlines; what is in use is marked by weight, fill and ✓, never by colour alone |

**What it is taken from** (read 2026-12-19):

| Source | Taken |
|---|---|
| Linear [display options](https://linear.app/docs/display-options), [filters](https://linear.app/docs/filters) | Which rows (Filter) apart from how they show (Group, Sort); a count in each band; the address is the view |
| [GitHub issues](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/filtering-and-searching-issues-and-pull-requests) | Sort as one menu; one control clears every filter |
| [Datadog facets](https://docs.datadoghq.com/logs/explorer/facets/) | Quiet counts beside values; a find box in a long filter |
| Stripe [filter controls](https://docs.stripe.com/stripe-apps/patterns/filter-controls.md), [empty states](https://docs.stripe.com/stripe-apps/patterns/empty-state.md) | Removable tags, only while filtering; "nothing matches" apart from "could not be read" |
| Airtable [grouping](https://support.airtable.com/docs/grouping-records-in-airtable), [row height](https://support.airtable.com/docs/row-height) | The controls' order; folding bands in one grid; short rows |
| [Jira list view](https://support.atlassian.com/jira-software-cloud/docs/organize-the-list-view) | Search first, then Filter and Group |
| [Notion views](https://www.notion.com/help/views-filters-and-sorts) | A view keeps its filters, sort and group (here in its address, not stored) |
| [Grafana lists of objects](https://grafana.com/developers/saga/templates/lists-of-objects/) | The toolbar directly on the list; an empty or failed list says why in its place |
| Vercel Geist [table](https://vercel.com/geist/table), [filter params](https://vercel.com/geist/filter-params) | Sortable headings, "—" for unknown, tabular figures, filters in the address |

**Still to move onto it**, each its own task:

- [Inbox: filter through the list toolbar](https://github.com/slavabro/software-factory/issues/400)
- [Backlog: filters and grouping on the list page](https://github.com/slavabro/software-factory/issues/401)
- [Runs: list page](https://github.com/slavabro/software-factory/issues/402)
- [Costs: tables on the list page](https://github.com/slavabro/software-factory/issues/403)
- [Projects: list page](https://github.com/slavabro/software-factory/issues/404)

## Giving a thing to some of a list

Attaching a thing to members of a list, or detaching it (a flow and the projects), is one control: `ui.picker`, one
list of every member, always in view, ticked when it has the thing, with one button to review every change. Each row
says how the member has it and "Needs setup" in words while something is unset; what it needs is filled in place,
under its row while it is ticked, and goes with the same review, so attaching and setting up are one step, not a
trip to a panel and back. No page has per-row Attach or Detach buttons, a second select for the same job, a gear, or
its own list. Changes pass the confirm step like any other change. `tests/test_design_system.py` holds it.

## Drawing a flow

A flow is `ui.flowchart` (one line, `ui.flowline`): left to right, wrapping at any width. A step's box holds its
number, a short name and one line. The outline says the kind (agent pill, script square, decision hexagon, production
octagon, called flow stacked), always with the word; the box and its shape are also softly tinted by kind (`NODE_TINTS`,
the `tint-*` tokens), never as the only signal; on a run page a step's state colour replaces the tint. `tests/test_design_system.py` holds
it.

## What is configuration, not code

Words that belong to a project live in its `.factory.toml`, never in the factory's code: a CI stage's name and the jobs
it holds (`[[ci.stages]]`), what a check proves (`[ci.checks]`), which workflows only run CI itself (`[ci] plumbing`)
— docs/factory-ci.md. The factory's own vocabulary (a target kind's words, a state's word) lives with the model that
owns it (`ci.model.Kind.words`, `status.STATUSES`).

## Held by tests

`tests/test_design_system.py` fails a page module that writes a colour, a font stack, a type size or a radius
(`999px`, fully round, is a shape and allowed), builds a `<table>` by hand or boxes a section as a card; it parses every
stylesheet (a brace left open or a fragment with no selector fails) and fails a page stylesheet that restates a rule
`ui.CSS` owns (change it there, for every page) or that sets the frame's width or margin (`.wrap`, `main`); it checks that every token reaches the stylesheet in both themes, that a table stacks
into labelled rows on a phone, that a list's controls, rows and bands come only from the list components (above), that a rail and a split stack on one, that a bar's second part reads by its shape (an outline in the same ink), and that parts of a whole are sorted bars. A page that needs something the system lacks adds it to `sfactory/ui` for every page. The Overview's tests
(`engine/tests/test_overview.py`) hold that a placeholder shows no figure, that every window and stage opens its page, that
the stage where work waited longest is the one marked, and that a run past twice its step's usual is called slow.
