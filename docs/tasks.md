# The task system (`factory task`)

**Being replaced** (D-40, D-41): a project whose `.factory/tasks.toml` names a tracker keeps its tasks there, and
`factory task` works on the tracker (`board`, `show`, `new`, `run`, `change`, `drop`, `approve`, `unapprove`,
`sync`, `check`, `setup`, `migrate`; each change a flow run): [designs/backlog.md](designs/backlog.md). What follows is the file system it
replaces, kept until both projects have moved (F-77).

Every task is one Markdown spec; its front matter is the record. `docs/BACKLOG.md` and `docs/COMPLETED.md` hold
tables generated from those records, so two branches never edit the same table line. Code:
`plugins/factory/sfactory/taskfiles.py`; front matter reader: `sfactory/frontmatter.py` (flat YAML, no library).

## Layout

```
docs/
├── BACKLOG.md            prose + generated blocks: <!-- tasks:begin SECTION --> … <!-- tasks:end -->
├── COMPLETED.md          the `completed` block
└── tasks/
    ├── backlog/          open specs: {id}-{slug}.md, or a folder with design.md
    ├── active/           {id}-{slug}/design.md (+ design-{sub}.md per sub-task, REVIEW.md, mockup.html)
    ├── completed/        done; a parent folder moves whole
    └── closed/           not implemented, with a reason
```

`factory task init` creates this in a repo that has none (it never overwrites a file).

## The record

```yaml
---
id: "1.60"          # {priority}.{n}, sub-tasks add a letter (1.60a); never reused
title: Basis
status: open        # open | in_progress | done | closed
version: v0.2       # the BACKLOG block it sits in (inbox, icebox, or any block you add)
order: 20           # its place in that table
priority: P1        # size, deps, started, completed, reason: as the status needs them
---
```

`factory task check` says what is missing. A block name in BACKLOG.md is a valid `version`; adding a section is
adding a block.

## Lifecycle

| Command | Does |
|---------|------|
| `new --priority N --title T [--bug] [--version V] [--body-file F]` | next free ID across every branch and worktree; a `--bug` outside the inbox goes to the top of its table |
| `start ID` | In Progress; a backlog spec moves to `active/{name}/design.md` |
| `subtask ID a --title T --name SLUG` | `active/{name}/design-{slug}.md` as `{ID}a` |
| `complete ID` | done today; a parent folder with its unfinished sub-tasks moves to `completed/` |
| `close ID --reason R` | closed; moves to `closed/` |
| `set ID key=value …` | triage: version, order, size, deps, priority, reason, title |
| `show [SECTION]`, `next-id --priority N`, `exists QUERY` | read only |

## CI

- **On a PR:** `factory task check` (every spec valid, IDs unique) and `factory task check-pr --base <base>` (the
  branch did not edit a generated block or lose a task).
- **After a merge to the default branch:** `factory task render`, committed by a bot in a docs-only commit.

A repo runs these with the pinned action (`uses: slavabro/software-factory@<sha>` with `run: setup`, which puts
`factory` on PATH), so CI and laptops use one version. FamilyOffice's `task-specs.yml` and `task-tables.yml` are
the worked example.

## Config (`.factory.toml`)

`[tasks] system = "factory"` (the default) uses this system; `system = "commands"` uses the repo's own `new` /
`exists` commands instead (e.g. GitHub issues). `id_pattern` is what a task reference looks like in prose;
capability specs, which must stay free of history, refuse it ([factory-toml.md](factory-toml.md)).

## A task that moves a figure

An optimisation task (make a flow faster, send fewer designs back) says which figure it sets out to move, where it
stood when the task was written and where it should get to, in one fenced `toml` block anywhere in its body. It works
the same in every tracker: the block is the task's own words, read by `sfactory/goals.py`.

```toml
[figure]
flow = "feature-delivery"
step = "review-design"   # leave out for a figure of the whole flow
metric = "took"          # a key of flowstats.METRICS
baseline = 5400          # the figure when the task was written
target = 2700
```

- `metric` is one of the figures the Desk shows for a flow: of the whole flow `wall` (median start to finish),
  `finish` (share of runs that finish), `sent-back` (share of a person's answers that ask for changes); of a step
  `took`, `slowest`, `failed`, `retried`, `wait`, `step-sent-back`. A step figure names its `step`; a flow figure
  names none.
- Values are in the figure's base unit: seconds, or a share from 0 to 1 (`0.37`, not `37%`). The baseline and the
  target differ; either may be the larger, so a figure can be meant to go up or down.
- The flow's page in the Desk lists the open and done tasks that track it under "Time and rework", each with its
  baseline, the figure now, its target and how far it has moved. A block that cannot be used (an unknown metric, a
  step missing) is named there with why, never dropped unseen.
