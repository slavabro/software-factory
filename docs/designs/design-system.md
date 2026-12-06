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

## The parts

| Module | Owns |
|---|---|
| `ui/tokens.py` | every colour (light and dark), font stack, type size, space, radius (`--radius`, and `--radius-s` for what sits in a line of text), tap size; `css_vars()` |
| `ui/fmt.py` | how a figure reads: `usd`, `usd_exact`, `tokens`, `duration`, `ago`, `plural`, `share`, `commit`, `usual`, `against` |
| `ui/html.py` | the components and their stylesheet `CSS`: `lede`, `strip` (a label may open its page), `table` (`Col`, `Wide`, totals), `facts`, `section`, `details`, `mechanics`, `actions`, `empty`, `mark`, `reading` (a live value and how current it is: read, stale, not current, being read), `tiles` and `tile` (windows onto other pages, hairlines, never boxes), `planned` (a window not built yet: a word, a shape and its owner, never a figure), `bars` (a small series, today darkest) |
| `status.py` | the states' words and shapes (`mark`, `MARK_CSS`), which `ui.CSS` includes |

A page is three layers, in order:

1. **The decision** (`lede`): one sentence a person acts on, written from the data ("Nothing waits for you. 1
   schedule is paused. CI passes on both projects.").
2. **The meaning**: what happened and whether it is normal (`strip`, `table`, `facts`), each figure with what it is
   compared to.
3. **The mechanics** (`mechanics`): IDs, hosts, paths, attempts, runners, folded behind "Technical details".

## What is configuration, not code

Words that belong to a project live in its `.factory.toml`, never in the factory's code: a CI stage's name and the jobs
it holds (`[[ci.stages]]`), what a check proves (`[ci.checks]`), which workflows only run CI itself (`[ci] plumbing`)
— docs/factory-ci.md. The factory's own vocabulary (a target kind's words, a state's word) lives with the model that
owns it (`ci.model.Kind.words`, `status.STATUSES`).

## Held by tests

`tests/test_design_system.py` fails a page module that writes a colour, a font stack, a type size or a radius
(`999px`, fully round, is a shape and allowed), builds a `<table>` by hand or boxes a section as a card; it parses every
stylesheet (a brace left open or a fragment with no selector fails) and fails a page stylesheet that restates a rule
`ui.CSS` owns (change it there, for every page); it checks that every token reaches the stylesheet in both themes and that a table stacks
into labelled rows on a phone. A page that needs something the system lacks adds it to `sfactory/ui` for every page. The Overview's tests
(`engine/tests/test_overview.py`) hold that a placeholder shows no figure and that every window opens its page.
