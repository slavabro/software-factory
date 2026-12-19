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
| `ui/tokens.py` | every colour (light and dark), font stack, type size, space, radius (`--radius`, and `--radius-s` for what sits in a line of text), tap size, the page width (`--page-width`); `css_vars()` |
| `ui/fmt.py` | how a figure reads: `usd`, `usd_exact`, `tokens`, `duration`, `age` (how long something has waited: `12 min`, `5 h`, `2 days`), `ago`, `plural`, `share`, `commit`, `usual`, `against` |
| `ui/html.py` | the components and their stylesheet `CSS`: `lede`, `strip` (a label may open its page), `table` (`Col`, `Wide`, totals; a `Col` with `href` and `sort` is a heading that sorts the list), `choice` (one of a few ways to see the same list), `facts`, `section`, `details`, `mechanics`, `actions`, `empty`, `mark`, `reading` (a live value and how current it is: read, stale, not current, being read), `tiles` and `tile` (windows onto other pages, hairlines, never boxes), `planned` (a window not built yet: a word, a shape and its owner, never a figure), `bars` (a small series, today darkest; `hollow`, a second part outlined on top, read apart by shape; `wide`, a trend filling its window) and `legend` (what solid and hollow mean, in words), `shares` (parts of a whole as sorted bars, never a pie), `rail` and `Stage` (work moving through stages: each stage's count, its oldest item, a flag; left to right on a desk, stacked with ↓ on a phone), `split` (a main column and a side column, one under the other below 900 px), `card` (the part a page is acted from, its actions, and a confirm step: the one box), `picker` and `Pick` (giving a thing to some of a list, below), `flowchart`, `NodeFace`, `flowline`, `flow_cards` and `flow_key` (drawing a flow, below; the layout as data in `ui/flowgraph.py`), the page frame (`.wrap`: one width, the same place on every page) |
| `status.py` | the states' words and shapes (`mark`, `MARK_CSS`), which `ui.CSS` includes; ▽ **Longest wait** marks where work has waited longest (a rail's bottleneck) |

A page is three layers, in order:

1. **The decision** (`lede`): one sentence a person acts on, written from the data ("Nothing waits for you. 1
   schedule is paused. CI passes on both projects.").
2. **The meaning**: what happened and whether it is normal (`strip`, `table`, `facts`), each figure with what it is
   compared to.
3. **The mechanics** (`mechanics`): IDs, hosts, paths, attempts, runners, folded behind "Technical details".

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
octagon, called flow stacked), always with the word; colour is only a run's state. `tests/test_design_system.py` holds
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
into labelled rows on a phone, that a rail and a split stack on one, that a bar's second part reads by its shape (an outline in the same ink), and that parts of a whole are sorted bars. A page that needs something the system lacks adds it to `sfactory/ui` for every page. The Overview's tests
(`engine/tests/test_overview.py`) hold that a placeholder shows no figure, that every window and stage opens its page, that
the stage where work waited longest is the one marked, and that a run past twice its step's usual is called slow.
