# #346: Flows as a first-class part of the Desk

**Design:** reviewed

## Description

This adds a **Flows** page for dozens of flows, **draws every flow as a flow** (compact, left to right, wrapping at any width; live on a run), and makes **calling
a flow a step**. A flow is given to or taken from projects in **one list of all projects, always in view**: a tick per project,
and what a ticked project still needs set right under its row, so attaching and setting up are one review and one PR
per project. Each change is a flow run that opens a PR.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/flowlib.py` | Create | The model (opens no project file): the catalogue of flows across projects, the attach and detach rules, departments, what a picker's answer asks for, the settings a flow needs, the PR branch format (`branch`, `pending`) |
| 2 | `plugins/factory/sfactory/flowsteps.py` | Create | The I/O: a project's flows as read (`project_flows`), the four option lists, the three repo changes (attach, detach, set a setting) and the factory:flow-apply block's step |
| 3 | `plugins/factory/sfactory/engine.py` | Modify | `checkout_of(project, cwd)`: the one finder of a project's checkout for a light step |
| 4 | `plugins/factory/sfactory/tasks/steps.py` | Modify | Use `checkout_of`; delete `repo_root` |
| 5 | `plugins/factory/sfactory/flow.py` | Modify | `publish_once` (a PR opened once per branch); `plan` runs the expanded flow; `_entry`'s face is `sdlc.step_face`; trust belongs to the flow that defines the step |
| 6 | `plugins/factory/sfactory/targets.py` | Modify | `Choice.port` optional (`None`: a list with no outside system behind it); the four choice lists |
| 7 | `engine/engine/actions.py` | Modify | `plan` opens a choice's port only when it has one, and takes `Plan.flow_department` from `flowlib.department` (the department's name, the org loaded once); `plan_flow_projects` (refuses a project with a change still open, `flowlib.open_change`), `act_flow_projects` (one run per changed project) |
| 8 | `plugins/factory/sfactory/cli.py` | Modify | `factory flows step` |
| 9 | `plugins/factory/sdlc/catalog.toml` | Modify | Actions `flow.attach`, `flow.detach`, `flow.configure`; `call_depth = 3` |
| 10 | `plugins/factory/sdlc/flows/flow-apply.json` | Create | The default flow of both actions |
| 11 | `plugins/factory/sdlc/blocks/flow-apply.toml` | Create | Its one block |
| 12 | `plugins/factory/sdlc/flows/{doctor,incident,task-apply,task-intake,move-tasks}.json`, `plugins/factory/sdlc/processes/{architecture-doc,efficiency,release-notes,skills-review,upgrade}.json` | Modify | Each states its `department` |
| 13 | `engine/engine/factory.py` | Modify | Export `flowlib`, `flowsteps`, `callflow`, and `flowgraph` (from `sfactory.ui`) |
| 14 | `engine/engine/ops.py` | Modify | `flows_view` (reads each repo's catalogue at its merged commit, apart from reconcile); `RepoView.departments` and the snapshot's `department_names` (the org loaded once per read); `FlowView.department` (shown, not set); `FlowView.calls`, stages over expanded ids, "Flows" in the Add a step choices; `entry_plan` (a flow's steps for the read-only picture on its Flows page, attached or not); `run_plan` (a run's plan at the commit it pinned, for its page's picture) |
| 15 | `engine/engine/api.py` | Modify | Read `flows` (`GET /api/v1/flows`); action `flow-projects` with its preview |
| 16 | `engine/engine/desk/flows_pages.py` | Create | The Flows page and one flow's page across projects |
| 17 | `engine/engine/desk/pages.py` | Modify | Nav entry; a project card's flows and schedules; the flow page and run page draw the flow; a called step's panel is read only; `flow-projects` in `ACTIONS` and `CONFIRM`, its title and button |
| 18 | `engine/engine/desk/server.py` | Modify | Routes `/flows`, `/flows/one`; the confirm page and redirect of `flow-projects`; re-read GitHub after a flow action |
| 19 | `tests/test_flowlib.py` | Create | Catalogue, rules, branch format, departments (`flowlib`); reads, option lists and repo changes (`flowsteps`); publish-once; the board through a call; the writable settings |
| 20 | `engine/tests/test_flows_desk.py` | Create | Actions end to end, a call run by the engine, pages, API read, project card |
| 21 | `tests/test_design_system.py` | Modify | `flows_pages.py` joins `PAGES`; the picker rule |
| 22 | `docs/factory-sdlc.md`, `docs/designs/desk.md`, `docs/BACKLOG.md` | Modify | The library rule, the call step, the port-less choice lists, the page, decision D-54 |
| 23 | `plugins/factory/sfactory/callflow.py` | Create | Calling a flow: its rules, and the one expansion of a flow into the steps that run |
| 24 | `plugins/factory/sdlc/blocks/flow.toml` | Create | The `factory:flow` block: a step that runs another flow |
| 25 | `plugins/factory/sfactory/sdlc.py` | Modify | Kind `flow` (factory:flow's alone); `Catalog.call_depth`; `is_step_ref` (the one test of a step reference); `step_face` (the one owner of how a step is drawn); `needed_settings`; every step walker reads the expanded flow; `check` warns on a library flow's patch or copy that sets `department` |
| 26 | `plugins/factory/sfactory/ui/flowgraph.py` | Create | The picture as data, no HTML: steps by stage, nested calls, parallel branches, each step's number for a loop back |
| 27 | `plugins/factory/sfactory/ui/html.py` | Modify | Components `flowchart`, `flowline`, `flow_cards`, `flow_key`, `picker` (`Pick`: one list always in view, settings in place under a ticked row) and their styles; Esc returns focus to the step box that opened a panel |
| 28 | `tests/test_callflow.py`, `tests/test_flowgraph.py` | Create | Contract tests of the call step and of the layout |
| 29 | `plugins/factory/sfactory/tomledit.py` | Modify | `set_key` writes a list of text on one line, and makes a missing table when asked (`create`) |
| 30 | `docs/designs/design-system.md` | Modify | The rule: giving a thing to some of a list is `ui.picker`, what each member needs filled in place under its row; `picker`, `Pick`, `flowchart`, `flowline`, `flow_cards`, `flow_key` and `NodeFace` join the `ui/html.py` row of "The parts" |
| 31 | `plugins/factory/sfactory/board.py` | Modify | `flow_info` reads the expanded flow (`sdlc.process_steps`), each called step with its block's kind, and its department from `flowlib.department`; `flows_of(project, known)` takes the org's department ids |
| 32 | `plugins/factory/sfactory/config.py` | Modify | `WritableFact` and `WRITABLE_FACTS` beside `FACT_SOURCES`: the one list of the settings a form can write, and each one's writer |
| 33 | `plugins/factory/sfactory/reports/fill.py` | Modify | Pass the org's department ids to `board.flows_of` |
| 34 | `plugins/factory/sfactory/ui/tokens.py` | Modify | A calmer palette (amber, crimson and ink less saturated) and one new tone, `line`, for step outlines and connectors |
| 35 | `plugins/factory/sfactory/delivery.py` | Modify | `_open_pr_for` becomes public `pr_for` (the one lookup of a branch's PR, which `publish_once` uses); `open_heads` (a repo's open PRs' head branches) |

## Technical Design

### What a flow is across projects

```
factory library (plugins/factory/sdlc/{flows,processes})   one definition, on every laptop and in CI
   │  action flows: in every project already (feature-delivery, doctor, …)
   │  starters:     in a project only once attached (upgrade, release-notes, …)
   └─ attach = PR adding  <project>/.factory/processes/<id>.json = {"extends": "factory:<id>"}
                 ├─ as-is    the reference alone: follows the library
                 ├─ changed  the Desk's editor added a patch: follows the library except those steps
                 └─ copy     a whole file under a library id: its own definition
a project's own flow (any other id) belongs to that one project
```

| Decision | Choice |
|----------|--------|
| Where a shared flow lives | The factory's library; a project holds a one-line reference |
| What can be attached | Library flows only |
| Attach and detach | Catalog actions `flow.attach` / `flow.detach`, project target, one light flow `flow-apply`, no `needs` |
| The control | `ui.picker`: one list of all projects, always in view (no dropdown, no drawer), ticked = has it; each row says how the project has it, "needs setup" in words, and "Open steps" |
| Applying the ticks | One confirm page lists every change (before, after, what it means), then one button. Desk and API action `flow-projects` starts one run per changed project: `flow.attach` (with the setting typed for it, in the same PR), `flow.detach`, or `flow.configure` for a setting changed on a project that keeps the flow |
| Settings per project | In place, under the project's row, while it is ticked: a missing setting open with "Needs setup" in words, a set one folded behind "Change". No gear, no side panel: the person sees and fills what attaching needs before reviewing, and sends both at once |
| Saving a setting | With the ticks, through the same "Review changes…". A project being attached: its first typed setting rides in the attach PR (`flow.attach`'s optional `setting`, `value`); any other setting, or one for a project that keeps the flow, is a `flow.configure` run, a PR that edits `.factory.toml`. What can be set is what `config.WRITABLE_FACTS` lists, `verify` and `ci.gate` (all that shipped flows need); anything else is shown read only |
| Where the rule lives | `docs/designs/design-system.md`, held by `tests/test_design_system.py` |
| One project per run | Attaching to three projects is three runs, three PRs |
| Which flows an action offers | Choice lists `attachable_flows`, `detachable_flows` |
| Run twice | Branch `factory/flows/<verb>/<id>/<run id>`; an existing PR for it is returned |
| A change still open | `flowlib.open_change`: a project with an open attach or detach PR of the flow is refused by the service (`plan_flow_projects`), answered or refused by the step, and disabled on the page, whichever face asked |
| "Sent, not merged" | Open PRs whose branch `flowlib.pending` recognises, read from GitHub |
| Where the catalogue is read | `ops.flows_view`, per repo through `flow.at_ref` (cached per commit), not inside `schedules.read_committed` |
| Department | The flow's declared `department`; none, or an id the org doesn't have, reads "No department". One owner, `flowlib.department`: a library flow's is the library's, changed by PR to the factory, and a project's patch or copy can't move it (`sdlc check` warns on one that tries); a project's own flow states it in its file. No editor setting for it |
| What Detach is called | By what the project loses (`flowlib.detach_words`): an attached library flow "Detach…"; a changed or copied action flow "Drop changes…" (back to the library's); a project's own flow "Delete…" (gone from that project) |
| Turning a flow off | Not added; schedules pause as today, detach removes |
| Calling a flow | A step: `{"id": "land", "block": "factory:flow", "flow": "land-change"}`. Its steps run **inside the caller's run** (same worktree, branch, budget, run log), not as a second run |
| Which definition a call runs | The project's flow of that id, else the library's |
| The picture | One component (`ui.flowchart`) for the flow page, the run page (with each step's state) and the library; `ui.flowline` is its one-line form on a card. HTML and CSS only, no scripts, no inline style |
| Direction | Left to right, wrapping like text, at every width; each stage starts a new line under its name, so a long stage that wraps stays under it; a phone shows two steps a line. No sideways scroll, no zoom or pan |
| What a step's box says | Its number, a short name and one line (the kind, and the model for an agent). Model, commands, cost and outputs are in the step's panel |
| Kinds | By outline and word, not colour: agent a pill, script and code a square-cornered box, your decision a hexagon on a grey fill, production an octagon, a called flow a stacked box |
| Loops back | Words under the step, the target in them ("↩ Changes: back to 2"); no drawn return lines, which cannot follow a wrapping line |
| Colour | Neutral greys; colour only for a run's state (running, waiting, failed), always with a mark and a word |
| Dozens of flows | Cards in collapsible department sections, three across on a desk and one on a phone, each with its shape, size and what it calls; chips and the filter box narrow them |

### Data flow

```
/flows ── ops.flows_view ── schedules.read_committed (root, ref; problem) ── flow.at_ref ── flowsteps.project_flows ── flowlib.read ── flowlib.catalogue
          (flowsteps.library(): the factory's library, read once per /flows read and passed to both)
Attach ▸ /confirm (actions.plan) ▸ POST /act/act ▸ FlowWorkflow flow-apply ▸ `factory flows step` (flowsteps.apply_step)
        ▸ flow.publish_once ▸ PR ▸ you merge ▸ next fetch ▸ /flows shows it
```

### Attaching and detaching: one list, settings in place

```
 Flow page (/flows/one) · Projects: 2 of 3 · 1 needs setup
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ ☑ software-factory   follows the library                     Open steps │
 │ ☑ notes              changed here · schedule paused           Open steps │
 │ ☑ web-app            not yet                              ! Needs setup  │  ← ticked now
 │     Commands that prove the code works                                   │
 │     [ python3 -m unittest discover -s tests                            ] │
 │     Saved to .factory.toml, [verify] commands, in the same PR            │
 └──────────────────────────────────────────────────────────────────────────┘
 [ Review changes… ]
 Review changes… ▸ /confirm: "web-app: doesn't have it → has it, with the commands set; a PR you merge"
                 ▸ Open the PRs ▸ one flow run per changed project (attach + its setting = one PR)
```

- The list is a GET form, always in view: no dropdown to open, no gear to find, no drawer over the page. A row's
  setting fields show while its box is ticked (CSS `:has`, no script), so unticking hides them and ticking a project
  shows at once what attaching it needs. No reload, so ticks stay.
- The page lists the projects once: the old "Project / How" table below the control is gone; how a project has the
  flow, a paused schedule and "Open steps" are on its row.
- A row that can't change is disabled and says why: every project has the flow; it is one project's own; it is
  called, extended or bound in `actions.toml`; its PR is already open.
- Each ticked row also sends `was.<project>`, each setting field `set.<project>.<setting>`; `flowlib.wanted_changes`
  moves only what the person changed (a setting only when its text differs from what the project has).
- A needed setting is one a step's block names in `needs`, called flows included (`sdlc.needed_settings`). It is set
  while attaching, or later on the same row.
- `.factory.toml` holds commands that runs execute: a change reaches runs only through a merged PR, and the merge gate
  never treats it as docs-only.

### A flow calls a flow

```
feature-delivery                          land-change (a flow of its own)
  … → gate → [ flow: land-change ] ──▶     open-pr → approve-merge → merge
plan the engine and a session run:  … → gate → land.open-pr → land.approve-merge → land.merge
```

`callflow.expand` is the one place a call is turned into steps; everything that reads a flow's steps (validation, the
run plan, needs, events, production and gate rules, the picture) reads its result. Rules:

- A called step's id is `<call step>.<its id>`. An authored id cannot hold a dot, so it never collides.
- Its references (`on_fail.back_to`, `exits`, `requires`, `inputs.from`/`decision`, `review.files.from`) get the same
  prefix. The caller may name a called step (`land.merge`), or the call step itself, which means its first step.
- `end` inside a called flow ends the whole run (a rejection is a rejection). Going on past its last step is the
  caller's next step.
- On the call step: `stage`, `description`, `when` (skips every called step; refused if one has its own `when`) and
  `requires` (added to every called step, so a deploy inside stays behind the caller's decision). No call inside a
  parallel group; a called flow may hold one.
- The called flow must take what the caller acts on (every caller trigger's `on` is one of its triggers' `on`), every
  block must run where the caller runs, a call may not lead back to itself, and calls nest at most
  `catalog.call_depth` (3) deep. Its `triggers`, `limits`, `department` and `parallel` are ignored in a call.
- A decision's trust (D-7, D-8) belongs to the flow that defines the step (`home`), however it is reached; a called
  step's settings are changed in the called flow, never from the caller's page.
- No shipped flow is split to call another.

### The flow picture

```
 desk, 19 steps (feature delivery, as shipped)
 DESIGN
 Start → [1 Start] → (2 Design) → (3 Review) → (4 Compact) → (5 Report) → <6 Approve>
                                                                           ↩ Changes: back to 2
                                                                           ✕ Reject: ends
 BUILD
       → (7 Build)
 LAND
       → (8 Docs) → [9 Verify] → (10 Complete) → (11 Review gate) → [12 Open PR] → [13 Name in PR]
                    ↩ If it fails: back to 7
       → (14 Report) → <15 Approve merge> → [16 Release] → [17 Merge gate] → [18 Merge] → [19 Watch deploy] → Done
                       ↩ Changes: back to 7  ↩ If it fails: back to 7
                       ✕ Reject: ends

 desk, 2 steps (no stages)          phone, 390 px: the same, two steps a line
 Start → (1 Doctor) → [2 Report] → Done
```

```
 ( ) agent: pill    [ ] script and code: square corners    < > you decide: hexagon, grey fill
 /  \ production: octagon, darker edge    ▣ runs a flow: two stacked boxes
```

The picture is one `ol` in a wrapping row: every step is one item with its own arrow in front, so a line that wraps
starts with the arrow that continues it. A stage's name is an item of its own that takes a whole line (`li.fc-head`),
so every stage starts a new line, "a step down", and a long stage that wraps onto two lines is still under its name;
no stage is a box, which would wrap as a whole. A called flow opened in place takes its own line below, inside a
dashed frame. A 1 or 2 step flow is just those boxes on one line; nothing stretches. A box is 148 px by 58 px: at a
desk six fit a line, on a phone two.

Sizes, one tree, no second layout:

| Width | A line holds | Stage names | Loops and ends |
|-------|--------------|-------------|----------------|
| Desk (≥ 1100 px) | 6 steps | Own line, above | Under the step |
| Tablet (600–1100 px) | 3–5 steps | Own line, above | Under the step |
| Phone (< 600 px) | 2 steps, each half the width | Own line, above | Under the step, full box width |
| Card (`ui.flowline`) | Every step as a 16 px shape | none | none: the card says "N steps" |

### How other tools draw flows

Read on 2026-12-17. [read] is from the page cited; [not verified] is general knowledge the pages did not show.

| Tool | Flow | Step and its kind | A step's settings | Run state | Taken from it |
|------|------|-------------------|-------------------|-----------|---------------|
| n8n | Free canvas with zoom; a minimap appears for large workflows; arrows on connections show direction [read: community.n8n.io/t/help-us-test-the-new-n8n-canvas-beta/60070]. Left to right [not verified] | Small boxes, the app's icon; a trigger has a bolt in search [read: docs.n8n.io/workflows/components/nodes/]; an AI agent has its model and tools hung below it [read: docs.n8n.io/integrations/builtin/cluster-nodes/]; waiting for a person is a node type of its own (Wait, form, human review) [read: docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.wait/] | A node's own view; Settings tab [read: nodes page] | Running nodes animated [read: canvas beta] | Small boxes; a kind by shape and word; a waiting step marked as waiting, not as running; a sub-flow is a step that opens to its own steps ("Execute workflow", [read: docs.n8n.io/flow-logic/subworkflows/]) |
| monday.com | Blocks of triggers, conditions and actions built on a canvas [read: developer.monday.com/apps/docs/workflow-builder]; top to bottom [not verified] | Blocks, AI blocks among them [read: same] | A panel on the right [search summary only: their help pages refused to load] | not verified | Settings beside the flow, not over it |
| Zapier | Steps "like a flow diagram", zoom and fit to view, paths that fold [read: help.zapier.com/hc/en-us/articles/16722578092429]; a vertical numbered list [not verified] | One card shape; the app's icon [not verified] | Right sidebar with Setup, Configure, Test [read: same]; required fields with an asterisk [search summary only] | A runs panel, not on the steps [read: same] | Numbered steps; long flows fold; required said in words, not by colour |

What we keep from them: small boxes with a short name; the kind told by an outline and a word; colour only for a
run's state, always with a word; a called flow as one step that opens in place; a step's settings in a side panel (as
today on the flow page). What we don't: a free canvas, which needs pan and zoom and fails a phone; our flows are
mostly a straight line with loops back, which wrapping rows show at any width without them. A project's setup is not a
step's settings: it goes in place on the project's row (Attaching and detaching, above).

### Code Examples

```python
# plugins/factory/sfactory/callflow.py
"""Calling a flow (docs/factory-sdlc.md, "A step that runs a flow"): a `flow` step stands for the called flow's
steps, run inside the caller's run. `expand` is the one place that turns a flow into the steps that run; every reader of
a flow's steps reads its result. Pure: it reads a loaded project. Standard library only."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from . import targets

KIND = "flow"
BLOCK = "factory:flow"  # the one block of kind `flow` (sdlc.load_block refuses the kind on any other)
SEP = "."  # between a call step's id and a called step's: an authored id cannot hold one
CALL_KEYS = frozenset({"id", "block", "flow", "stage", "description", "when", "requires"})


@dataclass(frozen=True)
class Origin:
    flow: str  # the flow that defines the step
    step: str  # its id there
    calls: tuple[tuple[str, str], ...] = ()  # (call step's expanded id, called flow), outermost first


@dataclass
class Expanded:
    steps: list[dict[str, Any]] = field(default_factory=list)
    origins: dict[str, Origin] = field(default_factory=dict)  # expanded step id -> where it comes from
    problems: list[str] = field(default_factory=list)


def is_call(step: Any) -> bool:
    """A step is a call by its block, the one owner of a step's kind; `_call` refuses one without `flow`."""
    return isinstance(step, dict) and step.get("block") == BLOCK


def called(project: Any, flow_id: str) -> dict[str, Any] | None:
    """The definition a call of `flow_id` runs: the project's flow of that id, else the library's; None for none."""
    from . import sdlc

    return project.processes.get(flow_id) or sdlc.shipped(flow_id)


def calls(process: Mapping[str, Any]) -> tuple[str, ...]:
    """The flows a definition calls itself, once each, in order (not what those call)."""
    found = [str(s["flow"]) for s in process.get("steps", []) if is_call(s)]
    return tuple(dict.fromkeys(found))


def _takes(process: Mapping[str, Any]) -> set[str]:
    return {str(t.get("on", targets.PROJECT.key)) for t in process.get("triggers", []) if isinstance(t, dict)}


def _ids(steps: list[dict[str, Any]]) -> list[str]:
    out = []
    for step in steps:
        out.append(str(step.get("id")))
        out += [str(s.get("id")) for s in step.get("steps", []) if isinstance(s, dict)]
    return out


def _rewrite(step: dict[str, Any], rename: Mapping[str, str]) -> None:
    """Point every reference of `step` that `rename` knows at its new id (in place)."""
    to = lambda ref: rename.get(ref, ref)  # noqa: E731
    on_fail = step.get("on_fail")
    if isinstance(on_fail, dict) and isinstance(on_fail.get("back_to"), str):
        on_fail["back_to"] = to(on_fail["back_to"])
    if isinstance(step.get("exits"), dict):
        step["exits"] = {k: to(v) for k, v in step["exits"].items()}
    if isinstance(step.get("requires"), dict):
        step["requires"] = {to(k): v for k, v in step["requires"].items()}
    for item in (step.get("inputs") or {}).values() if isinstance(step.get("inputs"), dict) else ():
        for key in ("from", "decision"):
            if isinstance(item, dict) and isinstance(item.get(key), str):
                item[key] = to(item[key])
    review = step.get("review")
    for item in review.get("files", []) if isinstance(review, dict) and isinstance(review.get("files"), list) else []:
        if isinstance(item, dict) and isinstance(item.get("from"), str):
            item["from"] = to(item["from"])
    for sub in step.get("steps", []) if isinstance(step.get("steps"), list) else []:
        if isinstance(sub, dict):
            _rewrite(sub, rename)


def expand(project: Any, pid: str, process: Mapping[str, Any] | None = None) -> Expanded:
    """The flow `pid` (or the definition given for it, a draft's) with every call replaced by the called flow's
    steps. A call that breaks a rule adds its problem and contributes no steps."""
    process = process if process is not None else project.processes[pid]
    out = Expanded()
    out.steps = _expand(project, pid, process, (pid,), (), "", out)
    return out


def _expand(project: Any, pid: str, process: Mapping[str, Any], stack: tuple[str, ...],
            path: tuple[tuple[str, str], ...], prefix: str, out: Expanded) -> list[dict[str, Any]]:
    steps = [copy.deepcopy(s) for s in process.get("steps", []) if isinstance(s, dict)]
    rename = {i: prefix + i for i in _ids(steps)} if prefix else {}
    result: list[dict[str, Any]] = []
    for step in steps:
        if not is_call(step):
            for one in (step, *[s for s in step.get("steps", []) if isinstance(s, dict)]):
                if is_call(one) and one is not step:
                    out.problems.append(f"step `{prefix}{one.get('id')}`: a parallel step can't call a flow")
                    continue
                out.origins[prefix + str(one.get("id"))] = Origin(pid, str(one.get("id")), path)
                if prefix:
                    one["id"] = prefix + str(one.get("id"))
            _rewrite(step, rename)
            result.append(step)
            continue
        result += _call(project, step, process, stack, path, prefix, rename, out)
    firsts = {prefix + str(s.get("id")): out_first for s in steps if is_call(s)
              if (out_first := next((i for i in out.origins if i.startswith(prefix + str(s.get("id")) + SEP)), ""))}
    for step in result:  # a reference to a call step means the first step it runs
        _rewrite(step, firsts)
    return result


def _call(project: Any, step: dict[str, Any], caller: Mapping[str, Any], stack: tuple[str, ...],
          path: tuple[tuple[str, str], ...], prefix: str, rename: Mapping[str, str],
          out: Expanded) -> list[dict[str, Any]]:
    from . import sdlc

    here = prefix + str(step.get("id"))
    label, target = f"step `{here}`", str(step.get("flow"))

    def refuse(why: str) -> list[dict[str, Any]]:
        out.problems.append(f"{label}: {why}")
        return []

    if unknown := sorted(set(step) - CALL_KEYS):
        return refuse(f"unknown key `{unknown[0]}` (a call step has: {', '.join(sorted(CALL_KEYS))})")
    if not sdlc.ID.fullmatch(str(step.get("id", ""))):
        return refuse("needs an `id`: lowercase letters, digits and dashes")
    if not sdlc.ID.fullmatch(target):
        return refuse("needs `flow`: the id of the flow it runs")
    if target in stack:
        return refuse(f"calls `{target}`, which leads back to itself ({' → '.join((*stack, target))})")
    if len(stack) > project.catalog.call_depth:
        return refuse(f"calls nest at most {project.catalog.call_depth} deep")
    child = called(project, target)
    if child is None:
        return refuse(f"no flow `{target}` here or in the factory's library")
    if missing := sorted(_takes(caller) - _takes(child)):
        return refuse(f"`{target}` doesn't act on {', '.join(missing)}")
    inner = _expand(project, target, child, (*stack, target), (*path, (here, target)), here + SEP, out)
    every = [s for top in inner for s in (top, *top.get("steps", [])) if "steps" not in s]
    if step.get("when"):
        if any(s.get("when") for s in every):
            return refuse(f"`when` on the call and on a step of `{target}`: keep one")
        for s in every:
            s["when"] = step["when"]
    if isinstance(step.get("requires"), dict):
        needed = {rename.get(k, k): v for k, v in step["requires"].items()}
        for s in every:
            s["requires"] = {**s.get("requires", {}), **needed}
    for n, s in enumerate(inner):  # the caller's stage holds them; the called flow's stage names are dropped
        s.pop("stage", None)
        if n == 0 and step.get("stage"):
            s["stage"] = step["stage"]
    return inner
```

The other changes:

```python
# plugins/factory/sfactory/sdlc.py
KINDS = ("agent", "script", "human", "flow")  # … a flow step runs another flow's steps (callflow.py)

# KIND_SETTINGS gains:
    "flow": frozenset({"flow"}),

# Catalog gains the field `call_depth: int`; load_catalog adds "call_depth" to `ints` and passes
# call_depth=raw["call_depth"].

# _setting_problems gains, beside the other keys:
    if key == "flow":
        return [] if isinstance(value, str) and ID.fullmatch(value) else ["flow: a flow's id"]


def process_steps(project: "Project", pid: str, process: dict[str, Any]) -> dict[str, Any]:
    """`process` with its calls expanded: what a reader of a flow's steps reads."""
    from . import callflow

    return {**process, "steps": callflow.expand(project, pid, process).steps}


# load_block refuses the kind on any other block: `kind = "flow"` is factory:flow's alone
    if kind == "flow" and ref != "factory:flow":
        return None, [f"{path}: `kind = \"flow\"` belongs to factory:flow alone"]


def needed_settings(project: "Project", pid: str) -> tuple[str, ...]:
    """The project settings the blocks of a flow's steps need (its calls included), each once, in step order."""
    steps = _all_steps(process_steps(project, pid, project.processes.get(pid, {})))
    return tuple(dict.fromkeys(need for step in steps if (block := project.blocks.get(step.get("block", "")))
                               for need in block.needs))


def is_step_ref(value: Any) -> bool:
    """The one test of a step reference (a step's id, `back_to`, `exits`, `requires`, `inputs.decision`,
    `inputs.from`): an authored id, or an expanded one (ids joined by callflow.SEP). That an author never writes a
    dot is process_problems' raw-id check below, not this test's."""
    return isinstance(value, str) and all(ID.fullmatch(part) for part in value.split("."))


def step_face(block: Block, value: Mapping[str, Any]) -> str:
    """How a step is drawn and counted (flow._entry, flowlib.shape: one owner): `production` for a step that touches
    production, including a deploy aimed at it; `gate` for a person's decision; else the block's kind."""
    production = block.touches == PRODUCTION or (
        block.touches == "deploy" and (value.get("env") or "production") == "production")
    return "production" if production else {"human": "gate"}.get(block.kind, block.kind)


# process_problems takes the flow's id (`process_problems(process, project, events, pid="")`; its two callers,
# check and validate_process, pass it). First, so an author cannot write one, it refuses a raw id holding a dot:
    problems += [f"step id `{s.get('id')}`: letters, digits and dashes only" for s in _all_steps(process)
                 if "." in str(s.get("id", ""))]
# then, before `all_ids`, it expands once and validates the result:
    from . import callflow

    made = callflow.expand(project, pid, process)
    problems += made.problems
    problems += _stage_problems(steps)  # the caller's own stages
    process = {**process, "steps": made.steps}
    steps = made.steps
# and the later `problems += _stage_problems(steps)` line is deleted. Every check that tests a step reference with
# `ID.fullmatch` calls `is_step_ref` instead: _step_problems' id test (line ~1334), input_shape_problems' `decision`
# (line ~999) and `from`, and the `back_to`, `exits` and `requires` checks. Nothing else accepts a dot.

# check warns (not errors) when a patch or copy of a library flow sets `department`: the library's is the one shown
# (flowlib.department), so the line would be silently ignored otherwise.

# unmet_needs, check's hooks loop, step_rows and card's `used_by` walk
# `_all_steps(process_steps(project, pid, proc))`; check's event set adds
# `emitted(process_steps(project, pid, proc), project.blocks)`, and so does event_cycles.
```

```python
# plugins/factory/sfactory/flow.py
def plan(project: sdlc.Project, pid: str) -> list[dict[str, Any]]:
    """The steps in the order they run: calls expanded (callflow), a parallel step's steps one after another."""
    proc = project.processes.get(pid)
    if proc is None:
        raise FlowError(f"no process `{pid}` in {project.dir / 'processes'}")
    made = callflow.expand(project, pid, proc)
    if made.problems:
        raise FlowError("; ".join(made.problems))
    out = []
    for step in made.steps:
        if "steps" in step:
            out += [_entry(project, sub, step["id"]) for sub in step.get("steps", [])]
        else:
            out.append(_entry(project, step, ""))
    for entry in out:
        origin = made.origins[entry["id"]]
        entry["home"] = (origin.flow, origin.step)
        entry["calls"] = origin.calls  # () for the flow's own steps
        if entry["kind"] == "human" and entry.get("trusted_since"):
            lost = runlog.trust_lost(project.cfg.project, *entry["home"])  # D-8
            entry["trust_lost"] = lost if lost and lost["at"][:10] >= str(entry["trusted_since"]) else None
    return out
```

`_entry` builds a step's default name from `step["id"]`: change that expression to `step["id"].rsplit(".", 1)[-1]`,
and its `production` / `entry["face"]` lines become `entry["face"] = sdlc.step_face(block, value)`. In `miss`,
`runlog.lose_trust(run.project, *entry["home"], reason, run.id)`; the trust offer (the `"streak"` entry near line 1726)
is `0` for an entry with `calls`.

```toml
# plugins/factory/sdlc/blocks/flow.toml
kind = "flow"
name = "Run a flow"
does = "Runs another flow's steps here, in this run."
runs_in = ["session", "engine"]
```

```python
# plugins/factory/sfactory/ui/flowgraph.py
"""The picture of a flow, as data: which steps, grouped by stage and by the flow they are called from. No HTML
(ui.html draws it) and no I/O. Standard library only."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Node:
    id: str  # the expanded step id; a call's is its call step's, a parallel group's its group's
    kind: str  # agent, script, human, production, flow, parallel, stage
    title: str  # what the box says: short
    number: int = 0
    flow: str = ""  # for a call: the flow it runs
    inside: tuple["Node", ...] = ()  # a stage's, a call's or a group's nodes
    exits: tuple[tuple[str, str], ...] = ()  # (outcome, "end" or a step id) that does not just go on
    full: str = ""  # the step's whole name, when the box says less


TITLE = 28  # the longest name a step's box holds in two lines


def nodes(entries: Sequence[Mapping[str, Any]], stages: Sequence[tuple[str, Sequence[str]]],
          title_of: Callable[[str], str]) -> tuple[Node, ...]:
    """The flow's top level: one `stage` node holding each named stage's steps (a step before the first named stage
    stands alone), a call's steps nested under one `flow` node (recursively) and a parallel group's under one
    `parallel` node. `title_of` names a called flow."""
    starts = {ids[0]: name for name, ids in stages if ids and name}
    number = {e["id"]: n for n, e in enumerate(entries, 1)}

    def leaf(e: Mapping[str, Any]) -> Node:
        exits = tuple((o, t) for o, t in (e.get("exits") or {}).items() if t != "next")
        on_fail = e.get("on_fail")
        if isinstance(on_fail, dict):
            exits += (("failure", on_fail["back_to"]),)
        short = e["name"] if len(e["name"]) <= TITLE else e["id"].rsplit(".", 1)[-1].replace("-", " ").capitalize()
        return Node(e["id"], e.get("face", e["kind"]).replace("gate", "human"), short, number[e["id"]], exits=exits,
                    full="" if short == e["name"] else e["name"])

    def group(items: Sequence[Mapping[str, Any]], depth: int) -> list[Node]:
        out: list[Node] = []
        i = 0
        while i < len(items):
            e = items[i]
            j = i + 1
            if len(e["calls"]) > depth:
                call_id, flow_id = e["calls"][depth]
                while j < len(items) and len(items[j]["calls"]) > depth and items[j]["calls"][depth][0] == call_id:
                    j += 1
                out.append(Node(call_id, "flow", title_of(flow_id), flow=flow_id,
                                inside=tuple(group(items[i:j], depth + 1))))
            elif e.get("group"):
                while j < len(items) and items[j].get("group") == e["group"]:
                    j += 1
                out.append(Node(e["group"], "parallel", "At the same time", inside=tuple(leaf(x) for x in items[i:j])))
            else:
                out.append(leaf(e))
            i = j
        return out

    top: list[Node] = []
    name, first, held = "", "", []  # the stage being filled

    def close() -> None:
        if name:
            top.append(Node("stage-" + first, "stage", name, inside=tuple(held)))
        else:
            top.extend(held)

    for node in group(entries, 0):
        head = node.id
        while head not in starts and (inner := next((n for n in _nodes_of(node, head)), None)):
            head = inner
        if head in starts:
            close()
            name, first, held = starts.pop(head), head, []
        held.append(node)
    close()
    return tuple(top)


def _nodes_of(node: Node, head: str) -> list[str]:
    """The id of the first node inside `head`'s node, so a stage that opens with a call or a group is found."""
    if node.id == head:
        return [n.id for n in node.inside[:1]]
    return [i for n in node.inside[:1] for i in _nodes_of(n, head)]


def numbers(level: Sequence[Node]) -> dict[str, tuple[int, str]]:
    """Step id -> (its number, its title), so a loop back is said by number. A call or a group answers with its first
    step's."""
    out: dict[str, tuple[int, str]] = {}
    for node in level:
        out.update(numbers(node.inside))
        if node.number:
            out[node.id] = (node.number, node.title)
        elif node.inside and node.inside[0].id in out:
            out[node.id] = out[node.inside[0].id]
    return out


LIVE = ("waiting", "running", "failed")  # a call holding one of these is unfolded on a run page


def call_state(states: Sequence[str]) -> str:
    """A call node's state from its steps' (each "" when never run): the first live one by LIVE's order, "done"
    when every step is done or skipped, else "" (no mark). The run page opens the call when the answer is live."""
    if live := next((s for s in LIVE if s in states), ""):
        return live
    return "done" if states and all(s in ("done", "skipped") for s in states) else ""
```

```python
# plugins/factory/sfactory/ui/html.py  (new components; add `from . import flowgraph` to the imports: layout data in the design-system package, no flow rule)
NODE_WORDS = {"agent": "Agent", "script": "Script", "human": "You decide", "production": "Touches production",
              "flow": "Runs a flow"}
# the key's and the card's small shapes, the same outlines as the flow page's boxes: pill, square, hexagon, octagon,
# two stacked
NODE_SHAPES = {
    "agent": '<rect x="1" y="4" width="14" height="8" rx="4"/>',
    "script": '<rect x="2.5" y="3.5" width="11" height="9"/>',
    "human": '<path d="M4.5 3h7L15 8l-3.5 5h-7L1 8Z"/>',
    "production": '<path d="M5 2h6l3 3v6l-3 3H5l-3-3V5Z"/>',
    "flow": '<path d="M5 2.5h9.5v8"/><rect x="1.5" y="5.5" width="9.5" height="8" rx="2"/>',
}
# how many of a kind, in words (flowline's text): (one, many)
NODE_COUNTS = {"agent": ("agent step", "agent steps"), "script": ("script step", "script steps"),
               "human": ("decision", "decisions"), "production": ("step touching production", "steps touching production"),
               "flow": ("called flow", "called flows")}


def node_shape(kind: str) -> str:
    return (f'<svg class="shape" viewBox="0 0 16 16" aria-hidden="true">'
            f'{NODE_SHAPES.get(kind, NODE_SHAPES["script"])}</svg>')


def flow_key() -> str:
    """The shapes' key, once per page above the first flowline or flowchart: each shape with its word, so a sighted
    reader decodes a card without a tooltip."""
    items = "".join(f'<li>{node_shape(k)} {e(w)}</li>' for k, w in NODE_WORDS.items())
    return f'<ul class="flow-key" aria-label="Kinds of step">{items}</ul>'


@dataclass(frozen=True)
class NodeFace:
    """What a page says on a step; the shape, the kind's word, the loops back and the connectors are the
    component's. A step's box holds its name and one short line: everything else is in the step's panel."""
    href: str = ""  # "" for a step that opens nothing
    sub: str = ""  # HTML: a few words after the kind (the model)
    notes: Sequence[str] = ()  # HTML: only what changes what a person does now ("change open")
    state: str = ""  # a status key on a run page
    word: str = ""  # the state's word
    open: bool = False  # a call: show its steps (the run page opens a call holding live state)


def flowchart(level: Sequence[flowgraph.Node], face_of: Callable[[flowgraph.Node], NodeFace],
              words: Mapping[str, str], label: str = "Steps",
              stage_of: Callable[[flowgraph.Node], str] | None = None) -> str:
    """A flow drawn left to right from start to done, wrapping onto the next line like text at any width; each stage
    starts a new line under its name, each step a small box whose outline says its kind. The target of a loop back is
    in the visible words ("back to 2"), its name in the tooltip only as extra."""
    known = flowgraph.numbers(level)

    def exits(node: flowgraph.Node) -> str:
        out = ""
        for outcome, target in node.exits:
            said = e(words.get(outcome, outcome))
            if target == "end":
                out += f'<span class="fc-exit">✕ {said}: ends</span>'
            elif target in known and known[target][0] <= node.number:
                out += (f'<span class="fc-exit" title="{e(known[target][1])}">↩ {said}: back to '
                        f'{known[target][0]}</span>')
            elif target in known:
                out += (f'<span class="fc-exit" title="{e(known[target][1])}">↷ {said}: on to '
                        f'{known[target][0]}</span>')
        return out

    def step(node: flowgraph.Node) -> str:
        face = face_of(node)
        sub = f" · {face.sub}" if face.sub else ""
        number = f'<span class="fc-n">{node.number}</span> ' if node.number else ""
        state = f'<span class="fc-state">{mark(face.state, face.word or None)}</span>' if face.state else ""
        notes = "".join(f'<span class="fc-exit">{n}</span>' for n in face.notes)
        inside = (f'<span class="fc-face"><span class="fc-title">{number}{e(node.title)}</span>'
                  f'<span class="fc-kind">{e(NODE_WORDS.get(node.kind, node.kind))}{sub}</span></span>')
        attrs = f'class="fc-node kind-{e(node.kind)}" data-state="{e(face.state)}"'
        attrs += f' title="{e(node.full)}"' if node.full else ""
        box = f'<a {attrs} href="{e(face.href)}">{inside}</a>' if face.href else f'<div {attrs}>{inside}</div>'
        return box + state + exits(node) + notes

    def item(node: flowgraph.Node) -> str:
        """One place on the line."""
        if node.kind == "parallel":
            branches = "".join(f'<li>{step(n)}</li>' for n in node.inside)
            return f'<li class="fc-step"><ul class="fc-par" aria-label="{e(node.title)}">{branches}</ul></li>'
        if node.kind != "flow":
            return f'<li class="fc-step">{step(node)}</li>'
        count = len(node.inside)
        is_open = " open" if face_of(node).open else ""
        return (f'<li class="fc-step fc-calls">{step(node)}<details class="fc-call"{is_open}>'
                f'<summary>{count} step{"" if count == 1 else "s"}</summary>{row(node.inside, node.title)}</details></li>')

    def head(node: flowgraph.Node) -> str:
        """A stage's name on a line of its own, before its first step: every stage starts a new line, so a line that
        wraps inside a long stage is still under its name. No arrow leads into it."""
        said = (stage_of(node) if stage_of else "") or f'<h3 class="fc-stage">{e(node.title)}</h3>'
        return f'<li class="fc-head">{said}</li>'

    def row(items: Sequence[flowgraph.Node], name: str, ends: bool = False) -> str:
        start = '<li class="fc-end">Start</li>' if ends else ""
        body = ""
        for n, node in enumerate(items):  # Start sits on the first line, after the first stage's name
            lead = start if n == 0 else ""
            body += (head(node) + lead + "".join(item(x) for x in node.inside) if node.kind == "stage"
                     else lead + item(node))
        done = '<li class="fc-end">Done</li>' if ends else ""
        return f'<ol class="fc" aria-label="{e(name)}">{body}{done}</ol>'

    return f'<div class="flowchart">{row(level, label, ends=True)}</div>'


def flowline(kinds: Sequence[str]) -> str:
    """A flow's shape in one line: its steps' shapes joined, with the count of each in words for a reader of text."""
    said = ", ".join(f"{n} {NODE_COUNTS[k][n != 1]}" for k in NODE_COUNTS if (n := list(kinds).count(k)))
    shapes = "".join(f'<span class="fl-node">{node_shape(k)}</span>' for k in kinds)
    return f'<span class="flowline" role="img" aria-label="{e(said or "no steps")}" title="{e(said)}">{shapes}</span>'


@dataclass(frozen=True)
class FlowCard:
    href: str
    title: str
    ident: str
    kinds: Sequence[str]
    lines: Sequence[str]  # HTML: projects, starts, what it calls


def flow_cards(cards: Sequence[FlowCard]) -> str:
    items = "".join(
        f'<li class="flow-card"><a class="flow-card-title" href="{e(c.href)}">{e(c.title)}</a>'
        f'<span class="note">{e(c.ident)}</span>{flowline(c.kinds)}'
        + "".join(f'<span class="flow-card-line">{line}</span>' for line in c.lines) + "</li>" for c in cards)
    return f'<ul class="flow-cards">{items}</ul>'


# appended to CSS (sizes and colours are the tokens')
FLOW_CSS = """
ul.flow-cards{list-style:none;padding:0;margin:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));
gap:var(--space-m)}
.flow-card{display:flex;flex-direction:column;gap:var(--space-xs);padding:var(--space-m);border:1px solid var(--border);
border-radius:var(--radius);background:var(--card);position:relative;min-width:0}
.flow-card[hidden]{display:none}
.flow-card:hover,.flow-card:focus-within{border-color:var(--muted)}
.flow-card-title{font-family:var(--serif);font-size:var(--size-finding);min-height:var(--tap);display:flex;align-items:center}
.flow-card-title::after{content:"";position:absolute;inset:0}
.flow-card-line{font-size:var(--size-note);color:var(--muted)}
.flowline{display:flex;flex-wrap:wrap;align-items:center;row-gap:var(--space-xs);margin:var(--space-xs) 0}
.fl-node{display:inline-flex;align-items:center}
.fl-node+.fl-node::before{content:"";width:var(--space-s);border-top:1px solid var(--line)}
svg.shape{width:16px;height:16px;flex:none;fill:none;stroke:var(--muted);stroke-width:1.3}
ul.flow-key{list-style:none;padding:0;margin:0 0 var(--space-m);display:flex;flex-wrap:wrap;gap:var(--space-s) var(--space-m);
font-size:var(--size-note);color:var(--muted)}
ul.flow-key>li{display:inline-flex;align-items:center;gap:var(--space-xs)}
ol.fc{list-style:none;padding:0;margin:0;display:flex;flex-wrap:wrap;align-items:flex-start;row-gap:var(--space-m)}
ol.fc>li{--at:29px;position:relative;display:flex;flex-direction:column;align-items:flex-start;gap:2px;
padding-left:24px;min-width:0}
ol.fc>li:first-child,ol.fc>li.fc-head,ol.fc>li.fc-head+li.fc-end{padding-left:0}
ol.fc>li+li:not(.fc-head):not(.fc-head+.fc-end)::before{content:"";position:absolute;left:4px;top:var(--at);width:14px;
border-top:1px solid var(--line)}
ol.fc>li+li:not(.fc-head):not(.fc-head+.fc-end)::after{content:"";position:absolute;left:15px;top:calc(var(--at) - 3px);
border:3.5px solid transparent;border-right:0;border-left:6px solid var(--line)}
ol.fc>li.fc-head{flex-basis:100%;margin:0 0 calc(var(--space-s) - var(--space-m))}
ol.fc>li.fc-head:not(:first-child){margin-top:var(--space-s)}
.fc-stage{font-size:var(--size-label);font-weight:600;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);
margin:0;display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s)}
ol.fc>li.fc-end{min-height:58px;justify-content:center;font-size:var(--size-label);color:var(--muted)}
.fc-node{display:flex;width:148px;min-height:58px;color:var(--fg);text-decoration:none;--edge:var(--line);
--fill:var(--card)}
.fc-face{flex:1;display:flex;flex-direction:column;justify-content:center;min-width:0;padding:6px 14px;
border:1px solid var(--edge);border-radius:var(--radius-s);background:var(--fill);overflow-wrap:anywhere}
.fc-title{font-size:var(--size-note);font-weight:600;line-height:1.3}
.fc-n,.fc-kind,.fc-exit{color:var(--muted);font-weight:400}
.fc-kind,.fc-exit,.fc-state{font-size:var(--size-label);line-height:1.4}
.fc-exit,.fc-state{max-width:148px}
.fc-node.kind-agent .fc-face{border-radius:999px;padding:6px 18px}
.fc-node.kind-human{--fill:var(--track)}
.fc-node.kind-human .fc-face,.fc-node.kind-production .fc-face{position:relative;isolation:isolate;border:0;
background:var(--edge);clip-path:var(--cut)}
.fc-node.kind-human .fc-face::before,.fc-node.kind-production .fc-face::before{content:"";position:absolute;inset:1px;
background:var(--fill);clip-path:var(--cut);z-index:-1}
.fc-node.kind-human{--cut:polygon(13px 0,calc(100% - 13px) 0,100% 50%,calc(100% - 13px) 100%,13px 100%,0 50%)}
.fc-node.kind-production{--edge:var(--muted);
--cut:polygon(10px 0,calc(100% - 10px) 0,100% 10px,100% calc(100% - 10px),calc(100% - 10px) 100%,10px 100%,
0 calc(100% - 10px),0 10px)}
.fc-node.kind-flow{margin:0 0 4px}
.fc-node.kind-flow .fc-face{border-radius:var(--radius);box-shadow:4px 4px 0 -1px var(--card),4px 4px 0 0 var(--edge)}
a.fc-node:hover,a.fc-node:focus-visible{--edge:var(--fg)}
.fc-node[data-state="done"]{--fill:var(--track)}
.fc-node[data-state="running"]{--edge:var(--ink);--fill:color-mix(in srgb,var(--ink) 10%,var(--card))}
.fc-node[data-state="waiting"]{--edge:var(--warn);--fill:color-mix(in srgb,var(--warn) 12%,var(--card))}
.fc-node[data-state="failed"]{--edge:var(--danger);--fill:color-mix(in srgb,var(--danger) 10%,var(--card))}
ul.fc-par{list-style:none;padding:var(--space-xs);margin:calc(-1 * var(--space-xs));display:flex;flex-direction:column;
gap:var(--space-s);border-left:2px solid var(--line);border-right:2px solid var(--line)}
details.fc-call>summary{cursor:pointer;min-height:var(--tap);display:flex;align-items:center;gap:var(--space-xs);
font-size:var(--size-note);color:var(--ink)}
ol.fc>li:has(>details.fc-call[open]){flex-basis:100%}
details.fc-call[open]>ol.fc{border:1px dashed var(--line);border-radius:var(--radius);padding:var(--space-s) var(--space-m)}
@media (max-width:600px){ol.fc>li.fc-step{flex:0 0 50%}ol.fc>li.fc-calls:has(>details[open]){flex-basis:100%}
ol.fc>li.fc-end{flex-basis:100%;min-height:0}.fc-node,ul.fc-par{width:100%}.fc-exit,.fc-state{max-width:100%}}
"""
CSS += FLOW_CSS
```

```python
# plugins/factory/sfactory/ui/tokens.py  (in COLOURS: these four entries; "line" is new, before "track")
    "warn": ("hsl(34 58% 37%)", "hsl(38 55% 62%)"),  # attention (amber)
    "danger": ("hsl(350 40% 45%)", "hsl(350 48% 70%)"),  # negative (crimson)
    "ink": ("hsl(213 32% 40%)", "hsl(213 34% 70%)"),  # links, in use, the gate
    "line": ("hsl(0 0% 56%)", "hsl(0 0% 48%)"),  # a step's outline and the connectors between steps
```

On the pages:

- **Flow page** (`pages.flow_page`): `ui.flow_key()` above the picture; the `section.stage` / `.blocks` grid and the `.blocks` / `a.block` rules in
  `pages.py`'s stylesheet (all but `.add-tile`) are deleted; the body is `ui.flowchart(flowgraph.nodes(view.plan,
  view.stages, title_of), face, OUTCOME_WORDS)`, and `OUTCOME_WORDS` gains `"failure": "If it fails"`. What starts
  the flow is already in the line under the title. `face(node)` gives: `href="#step-<id>"` (the panel, as today; for a
  call `flow_url(project, node.flow)`); `sub` = the model or "your conversation" for an agent, nothing for other
  kinds; `notes` = only "change open" and the draft mark. Commands, who asks, what it makes, the cost and its share
  bar are not on the box: the step's panel shows them (move there any it lacks). `stage_of(node)` returns
  `<h3 class="fc-stage">` with the stage's name and its "+ Add a step" link when the form token is there, else `""`.
- A panel of a called step shows its sentence, access, spend, output and runs, and in place of Settings, Checks, Inputs
  and Place: `Part of <called flow>` with a link "Open it to change this step".
- **Run page**: above the Steps table, the same `flowchart` with each node's `state`/`word` from its latest attempt,
  one word per state: `ok` → `done` "Done", a decided human step → its answer, each with the key
  whose shape agrees with the word: `done` "Approved", `degraded` "Changes asked", `stopped` "Rejected", `failed` "Failed", `skipped` "Skipped", open → `running` "Running", open human step → `waiting`
  "Waiting for you", never run → no mark; the attempts when more than one. A call node shows the state of the steps
  inside it, `flowgraph.call_state` (the one rule): "Waiting for you" or "Running" when one inside is, "Failed" when
  one failed, "Done" when all ran, else no mark; its `open` is set when that state is in `flowgraph.LIVE`, so live
  state is never folded away. `href`
  is empty. The picture is the run's own plan, `ops.run_plan(settings, run)`: `flow.plan` of the project at the
  commit the run pinned (`flow_acts.merged(ref, run.id)`, as ops already reads a run's flow), so it never disagrees with the steps the run
  took, and needs no note when the flow has changed since.
- The run page has no key: every node carries its kind's word.
- **Add a step** (`ops.step_choices`): blocks of kind `flow` (factory:flow) are left out of the block groups, so a
  bare call step with no `flow` is never offered and `group` never meets a kind it has no group for; one more group,
  "Flows", one `Choice(f"flow:{id}", name, "flow", description)`
  per flow the project could call (its own and the library's) that `callflow.expand` accepts as a call here; the draft
  `insert` turns `flow:<id>` into `{"id": _new_id(view, ref), "block": "factory:flow", "flow": id}`. Every other walker
  over `project.blocks` that branches on `kind` is checked for the new kind in the same change.
- `FlowView` gains `calls: dict[str, str]` (called flow id → its name); `title_of` is
  `view.calls.get(id, id)`. `flow_view` takes `stages` from `sdlc.stages(sdlc.process_steps(project, process,
  project.processes[process])["steps"])`, and the editor's `_edit_ops` groups from the raw process (a call is one step).

```python
# plugins/factory/sfactory/ui/html.py  (new, after `reveal`; `Mapping` joins the collections.abc import)
@dataclass(frozen=True)
class Pick:
    """One member of a `picker`'s list: whether it has the thing, how, and what it still needs set."""
    key: str
    label: str
    on: bool = False
    locked: str = ""  # why it can't be ticked or unticked, in words; it keeps its state
    note: str = ""  # HTML, under the label: how it has the thing ("changed here", "schedule paused")
    links: str = ""  # HTML, at the row's end: its own links ("Open steps", "Drop changes…")
    unset: str = ""  # a few words when something must still be set ("Needs setup")
    setup: str = ""  # HTML: the fields of what it needs, under the row while its box is ticked


def picks_unset_word(n: int) -> str:
    return "needs setup" if n == 1 else "need setup"


def picker(title: str, picks: Sequence[Pick], action: str, fields: Mapping[str, str],
           submit: str = "Review changes…", search_from: int = 8) -> str:
    """Giving one thing to some of a list, the one way: every member in one list always in view, ticked when it has
    it, how it has it and what it still needs on its own row, the fields of what it needs under the row while it is
    ticked, and one button to review every change at once (a GET to `action` with `fields`, `pick.<key>`, `was.<key>`
    and the setup fields). `action` "" is the read-only list (no form token): the same rows with no box and no
    fields. No script: a row's fields show while its box is ticked (CSS `:has`)."""
    rows = ""
    for p in picks:
        checked = (" checked" if p.on else "") + (" disabled" if p.locked else "")
        box = (f'<input type="checkbox" name="pick.{e(p.key)}" value="yes"{checked}>' if action
               else f'<span class="pick-has">{"✓" if p.on else "–"}</span>')
        was = f'<input type="hidden" name="was.{e(p.key)}" value="yes">' if action and p.on and not p.locked else ""
        under = " · ".join(part for part in (e(p.locked), p.note) if part)
        small = f'<span class="note">{under}</span>' if under else ""
        state = mark("degraded", p.unset) if p.unset else ""
        side = f'<span class="pick-side">{state}{p.links}</span>' if state or p.links else ""
        setup = f'<div class="pick-setup">{p.setup}</div>' if p.setup and action else ""
        rows += (f'<li><div class="pick-row"><label>{box}<span class="pick-name">{e(p.label)}{small}</span></label>'
                 f'{was}{side}</div>{setup}</li>')
    search = (f'<input type="search" class="filter" data-filter="ul.picks>li" placeholder="Search" '
              f'aria-label="Search {e(title)}" hidden>' if len(picks) >= search_from else "")
    unset = sum(bool(p.unset) for p in picks)
    more = f" · {unset} {picks_unset_word(unset)}" if unset else ""
    count = f'<p class="pick-count">{e(title)}: {sum(p.on for p in picks)} of {len(picks)}{e(more)}</p>'
    if not action:
        return f'<div class="picker">{count}<ul class="picks">{rows}</ul></div>'
    hidden_ = "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in fields.items())
    button = (f'<button type="submit">{e(submit)}</button>' if any(not p.locked or p.setup for p in picks) else "")
    return (f'<form class="picker" method="get" action="{e(action)}">{hidden_}{count}{search}'
            f'<ul class="picks">{rows}</ul>{button}</form>')
```

```python
# plugins/factory/sfactory/ui/html.py  (in CSS, before the reduced-motion media rule)
.picker{max-width:720px;margin:0 0 var(--space-m)}
.pick-count{font-weight:600;margin:0 0 var(--space-xs)}
ul.picks{list-style:none;margin:0 0 var(--space-s);padding:0;border:1px solid var(--border);border-radius:var(--radius);
background:var(--card)}
ul.picks>li+li{border-top:1px solid var(--border)}
ul.picks>li[hidden]{display:none}
.pick-row{display:flex;flex-wrap:wrap;align-items:center;gap:0 var(--space-s);padding:0 var(--space-s)}
.pick-row label{flex:1 1 240px;min-width:0;display:flex;align-items:center;gap:var(--space-s);min-height:var(--tap);
overflow-wrap:anywhere}
.pick-name .note{display:block}
.pick-has{width:16px;text-align:center;color:var(--muted)}
.pick-side{display:flex;flex-wrap:wrap;align-items:center;gap:var(--space-s);font-size:var(--size-note);
min-height:var(--tap)}
.pick-setup{padding:0 var(--space-s) var(--space-s) calc(var(--space-s) + 24px)}
ul.picks>li:has(.pick-row input[type=checkbox]:not(:checked))>.pick-setup{display:none}
.pick-setup .setting+.setting{margin-top:var(--space-s);padding-top:var(--space-s);border-top:1px solid var(--border)}
.pick-setup h3{margin:0 0 var(--space-xs);font-size:var(--size-note)}
```

In `ui.JS`, the Esc handler's `document.querySelector(`a.block[href="#${id}"]`)` becomes
`document.querySelector(`a[href="#${id}"]`)`, so focus returns to the step box (`a.fc-node`) that opened its panel.

```python
# tests/test_design_system.py  (add to DesignSystemTest)
    def test_giving_a_thing_to_some_of_a_list_is_the_picker(self):
        def own_picker(text: str) -> list[str]:
            return re.findall(r'class="(?:picker|picks|pick-\w+)\b|\u2699', text)

        self.assertTrue(own_picker('<ul class="picks"><li>a</li></ul>'))  # the scan is seen failing
        self.assertTrue(own_picker('<a href="#x">\u2699</a>'))
        for path in PAGES:
            self.assertEqual(own_picker(path.read_text()), [], f"{path.name}: use ui.picker and ui.Pick")
        out = ui.picker("Projects", [ui.Pick("o/a", "A <1>", on=True, unset="Needs setup", setup="<p>fields</p>"),
                                     ui.Pick("o/b", "B", links='<a href="/x">Open steps</a>'),
                                     ui.Pick("o/c", "C", on=True, locked="every project has it")],
                        "/confirm", {"action": "flow-projects"})
        self.assertIn("Projects: 2 of 3 · 1 needs setup", out)
        self.assertNotIn("<details", out)  # always in view: nothing to unfold to find a project
        self.assertEqual(out.count('class="pick-setup"'), 1)  # fields only where there is something to set
        self.assertIn("Needs setup", out)  # said in words, not by an icon or a colour
        self.assertIn('name="was.o/a"', out)
        self.assertNotIn('name="was.o/c"', out)  # a locked row asks for nothing
        self.assertNotRegex(out, r'<label>(?:(?!</label>).)*Open steps')  # a link never ticks the row
        self.assertNotIn("\u2699", out)  # no gear
        self.assertNotIn("style=", out)
        shown = ui.picker("Projects", [ui.Pick("o/a", "A", on=True, setup="<p>fields</p>")], "", {})
        self.assertNotIn("<input", shown)  # read only without a form token
        self.assertNotIn("pick-setup", shown)
```

```markdown
<!-- docs/designs/design-system.md  (new section before "## What is configuration, not code"; `picker`, `Pick`,
     `flowchart`, `flowline`, `flow_cards`, `flow_key` and `NodeFace` join the `ui/html.py` row of "The parts") -->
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
```

```python
# plugins/factory/sfactory/board.py  (flow_info reads the flow that runs, and the one department)
def flow_info(pid: str, process: Mapping[str, Any], project: Any, known: frozenset[str],
              factory: bool = False) -> FlowInfo:
    from . import flowlib
    from .sdlc import process_steps, stages

    steps = [s for s in process_steps(project, pid, process)["steps"] if isinstance(s, dict)]
    kinds: dict[str, str] = {}
    for s in steps:
        for inner in s.get("steps", [s]):
            block = project.blocks.get(inner.get("block", ""))
            kinds[str(inner.get("id"))] = getattr(block, "kind", "script")  # the block's kind: the board waits on "human"
        if "steps" in s:
            kinds[str(s.get("id"))] = "parallel"
    named = [(name or str(process.get("name", pid)), tuple(ids)) for name, ids in stages(steps)]
    return FlowInfo(id=pid, name=str(process.get("name", pid)), department=flowlib.department(pid, process, known),
                    stages=tuple(named), kinds=kinds, process=process, factory=factory)


def flows_of(project: Any, known: frozenset[str]) -> dict[str, FlowInfo]:
    """Every flow of the project that a task can be started in or run on, as the board needs it; `known` is the
    org's department ids, loaded once by the caller (board.load already loads the org; reports/fill.py loads it)."""
```

A run waiting at a called step (`land.approve-merge`) is in its stage's column, marked as waiting for you, and the
Backlog's Run ▸ list groups a flow under the same department as `/flows`. The board keeps the block's own kind
(`"human"`), not `step_face`'s drawn face (`gate`).

```python
# plugins/factory/sfactory/config.py  (beside FACT_SOURCES: the one list of where a setting lives and which a form can write)
@dataclass(frozen=True)
class WritableFact:
    """A project setting a form can write: where it sits in .factory.toml, what a person calls it, and its writer."""
    table: tuple[str, ...]
    key: str
    label: str
    many: bool = False  # a list, one item per line
    writer: str = ""  # "": tomledit.set_key, checked by parse; "ci": ci/write.apply, the one writer of [ci]


WRITABLE_FACTS = {"verify": WritableFact(("verify",), "commands", "Commands that prove the code works", many=True),
                  "ci.gate": WritableFact(("ci",), "gate", "The CI job a merge waits for", writer="ci")}
```

`fact` gives `where` from `FACT_SOURCES` as today; a test holds that each `WRITABLE_FACTS` entry's table and key are
the place `fact` names for it.

```python
# plugins/factory/sfactory/flowlib.py
"""Flows across projects (docs/factory-sdlc.md, "The library"): the factory's library, how each project takes each
flow, and the rules for the two changes to that: attach a library flow (a one-line reference in the project) and
detach a flow. The model only: it takes a loaded project and what flowsteps read for it (bindings, raw files) and
opens no project file (the factory's own library it reads through sdlc's readers); the reads, the option lists and
the changes are flowsteps.py's. Standard library only."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from . import bindings as bindings_mod
from . import callflow, sdlc
from . import config as config_mod
from . import tomledit

AS_IS, CHANGED, COPY, OWN = "as-is", "changed", "copy", "own"
PREFIX = "factory/flows/"  # the one format of a change's branch: factory/flows/<verb>/<flow id>/<run id>
VERBS = {"flow.attach": "attach", "flow.detach": "detach", "flow.configure": "configure"}


SETTINGS = config_mod.WRITABLE_FACTS  # what a form can write is config's to say, beside FACT_SOURCES
Setting = config_mod.WritableFact


@dataclass(frozen=True)
class Need:
    """One setting a flow needs from a project, as the project has it now."""
    name: str  # as a block names it: "verify", "ci.gate"
    label: str
    where: str  # where it sits in .factory.toml
    value: str  # "" when unset; a list one item per line
    many: bool = False
    settable: bool = False  # flow.configure can write it in place


def writable(toml: str, setting: Setting, value: object) -> bool:
    """Whether the setting can be written in place: unset, or written on one line."""
    if not value:
        return True
    same = [str(v) for v in value] if isinstance(value, list) else str(value)
    try:
        tomledit.set_key(toml, setting.table, setting.key, same)
    except tomledit.TomlEditError:
        return False
    return True


def need_names(project: sdlc.Project, flow_id: str, data: Mapping[str, Any]) -> tuple[str, ...]:
    """The settings the flow needs in this project, whether or not the project has the flow yet."""
    probe = dataclasses.replace(project, processes={**project.processes, flow_id: dict(data)})
    return sdlc.needed_settings(probe, flow_id)


def needs(project: sdlc.Project, flow_id: str, data: Mapping[str, Any], toml: str) -> tuple[Need, ...]:
    out = []
    for name in need_names(project, flow_id, data):
        got = config_mod.fact(project.cfg, name)
        if got is None:
            continue  # a block naming no real setting: `sdlc check` says so
        value, where = got
        shown = "\n".join(str(v) for v in value) if isinstance(value, list) else str(value or "")
        setting = SETTINGS.get(name)
        out.append(Need(name, setting.label if setting else name, where, shown, bool(setting and setting.many),
                        bool(setting) and writable(toml, setting, value)))
    return tuple(out)


@dataclass(frozen=True)
class Change:
    """One run of a picker's answer: one project, one verb, one PR."""
    project: str
    verb: str  # attach, detach or configure
    setting: str = ""  # attach: the setting set in the same PR ("" none); configure: the one it sets
    value: str = ""


def wanted_changes(has: frozenset[str], picked: frozenset[str], was: frozenset[str],
                   said: Mapping[tuple[str, str], str], now: Mapping[tuple[str, str], str]) -> tuple[Change, ...]:
    """The runs a picker's answer asks for: detach what was ticked when the page was read, isn't now and is still
    there; attach what is ticked now, wasn't and isn't there, with the first setting typed for it in the same PR; and
    one configure per other setting whose text (`said`, by (project, setting)) differs from what the project has
    (`now`), for a project that has the flow after the change. A blank field and the fields of a project that ends
    without the flow move nothing, so a stale page undoes nothing."""
    detach = sorted((was - picked) & has)
    attach = sorted(picked - was - has)
    keeps = (has - set(detach)) | set(attach)
    typed: dict[str, list[tuple[str, str]]] = {}
    for (project, name), value in sorted(said.items()):
        if project in keeps and value.strip() and value.strip() != now.get((project, name), "").strip():
            typed.setdefault(project, []).append((name, value))
    out = [Change(p, "detach") for p in detach]
    for p in attach:
        first = typed.get(p, [("", "")])[0]
        out.append(Change(p, "attach", *first))
        typed[p] = typed.get(p, [])[1:]
    out += [Change(p, "configure", name, value) for p, found in sorted(typed.items()) for name, value in found]
    return tuple(out)


def branch(verb: str, flow_id: str, run_id: str) -> str:
    return f"{PREFIX}{verb}/{flow_id}/{run_id}"


def pending(name: str) -> tuple[str, str] | None:
    """(verb, flow id) of a change's branch, or None for any other branch."""
    if not name.startswith(PREFIX):
        return None
    parts = name.removeprefix(PREFIX).split("/")
    if len(parts) != 3 or parts[0] not in VERBS.values() or not sdlc.ID.fullmatch(parts[1]):
        return None
    return parts[0], parts[1]


def open_change(heads: Iterable[tuple[str, int]], flow_id: str) -> tuple[str, str, int] | None:
    """(verb, branch, PR number) of an attach or detach of the flow still open in the project, from its open PRs'
    (head branch, number); None when there is none. The one rule that a project with such a PR can't change again:
    `plan_flow_projects` refuses on it, `apply_step` answers with it, the page only reads `Use.kept`."""
    for head, number in sorted(heads):
        seen = pending(head)
        if seen is not None and seen[1] == flow_id and seen[0] != "configure":
            return seen[0], head, number
    return None


def open_words(found: tuple[str, str, int]) -> str:
    return f"PR #{found[2]} to {found[0]} it is still open"


@dataclass(frozen=True)
class ProjectFlows:
    """One project's flows as merged: what the catalogue needs, plain data that outlives the tree it was read from."""
    processes: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    origins: Mapping[str, str] = field(default_factory=dict)  # id -> AS_IS, CHANGED, COPY, OWN
    bases: Mapping[str, str] = field(default_factory=dict)  # a project's flow that extends another -> that one
    kept: Mapping[str, str] = field(default_factory=dict)  # id -> why it can't be detached ("" when it can)
    unmet: Mapping[str, str] = field(default_factory=dict)  # attachable library id -> the setting it still needs, plain
    shapes: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # id -> its own steps' kinds, in order
    needs: Mapping[str, tuple[Need, ...]] = field(default_factory=dict)  # library or own flow id -> what it needs here


@dataclass(frozen=True)
class Use:
    project: str
    how: str
    kept: str = ""  # why it can't be detached there
    remove: tuple[str, str] = ("", "")  # detach_words for this use: (the button, what the project loses)


@dataclass(frozen=True)
class Entry:
    id: str
    home: str  # "" for a library flow, else the one project whose own it is
    name: str
    description: str
    department: str
    triggers: tuple[Mapping[str, Any], ...]
    uses: tuple[Use, ...]
    everywhere: bool = False  # an action flow: every project has it without attaching
    based_on: str = ""  # a project's own flow that extends another
    unmet: tuple[tuple[str, str], ...] = ()  # (project without it, the setting it would still need) for a library flow
    shape: tuple[str, ...] = ()  # its own steps' kinds; a call is one "flow"
    calls: tuple[tuple[str, str], ...] = ()  # (home, id) of each flow it calls, resolved as callflow.called does
    called_by: tuple[str, ...] = ()  # the names of the flows that call this (home, id)
    needs: tuple[tuple[str, tuple[Need, ...]], ...] = ()  # (project, what it needs there), where it needs anything


@dataclass(frozen=True)
class Library:
    """The factory's library as one read gives it: loaded once per read by `flowsteps.library()` (ops.flows_view, a
    choice list, a step) and passed in, so the catalogue costs one parse of the library, not one per project and flow."""
    flows: Mapping[str, Mapping[str, Any]]  # every shipped flow, whole, by id
    everywhere: frozenset[str]  # the action flows
    catalog: sdlc.Catalog
    blocks: Mapping[str, sdlc.Block]


def shape(data: Mapping[str, Any], blocks: Mapping[str, sdlc.Block],
          catalog: sdlc.Catalog) -> tuple[str, ...]:
    """A definition's own steps by face (a parallel group's steps each; a call is one "flow"), for the card's line:
    the face is `sdlc.step_face`, the same the flow page draws, so a deploy to production has one shape on both."""
    out = []
    for step in data.get("steps", []):
        for one in step.get("steps", [step]) if isinstance(step, dict) else []:
            block = blocks.get(one.get("block", ""))
            if block is None:
                out.append("script")
                continue
            value = {k: v for k, (v, _) in sdlc.resolve(one, block, catalog).items()}
            out.append(sdlc.step_face(block, value).replace("gate", "human"))
    return tuple(out)


def origin(project: sdlc.Project, pid: str, raw: Mapping[str, Any] | None) -> str:
    """How the project holds the flow; `raw` is its file as written (None when unreadable: flowsteps reads it)."""
    if pid in project.factory_flows:
        return AS_IS
    if pid not in sdlc.starters():
        return OWN
    if raw is None or raw.get("extends") != f"factory:{pid}":
        return COPY
    return AS_IS if set(raw) == {"extends"} else CHANGED


def attach_problem(project: sdlc.Project, flow_id: str) -> str:
    """Why the library flow can't be attached to the project, or "": words a person reads beside a disabled row, so
    a flow is named by its name and nothing names a file or an id."""
    if flow_id not in sdlc.starters():
        return "not in the factory's library"
    name = _name(project, flow_id)
    if flow_id in sdlc.action_flows():
        return f"every project has {name} already"
    if flow_id in project.processes:
        return f"has its own flow called {name}"
    return ""


def _name(project: sdlc.Project, flow_id: str) -> str:
    data = project.processes.get(flow_id) or (sdlc.shipped(flow_id) if flow_id in sdlc.starters() else None) or {}
    return str(data.get("name", flow_id))


def detach_problem(project: sdlc.Project, bound: bindings_mod.Bindings, flow_id: str) -> str:
    """Why the flow can't be detached from the project, or "", in plain words a person reads (no markup). Detaching
    removes the project's file: a library flow stays in the library, an action flow goes back to the factory's, a
    project's own flow is gone (git keeps it)."""
    if flow_id not in project.processes:
        return f"{project.cfg.project} has no flow {flow_id}"
    if flow_id in project.factory_flows:
        return EVERYWHERE
    if flow_id in sdlc.action_flows():
        return ""
    dependents = sorted(pid for pid, base in project.patched.items()
                        if base == flow_id and pid not in project.factory_flows)
    if dependents:
        return f"{_name(project, dependents[0])} is built on it: detach that one first"
    callers = sorted(pid for pid, data in project.processes.items()
                     if pid != flow_id and flow_id in callflow.calls(data))
    if callers and flow_id not in sdlc.starters():  # nothing else by that id: the caller would break
        return f"{_name(project, callers[0])} runs it as a step: take that step out first"
    actions = project.catalog.actions
    for action, table in sorted(bound.by_action.items()):
        for kind, fid in sorted(table.items()):
            if fid == flow_id:
                what = str((actions.get(action) or {}).get("name", action))  # the catalog's name: "Start a task"
                return f"{what} ({kind}) starts it: choose another flow for that first"
    return ""


EVERYWHERE = "every project has this flow: it can't be detached"


def change_words(verb: str, how: str, everywhere: bool) -> str:
    """The pending change in a notice, a format with `{name}` and `{project}`, by what the project gains or loses
    ("Attach {name} to {project}", "Detach … from", "Delete … from", "Drop the changes to … in"): the same choice
    as detach_words, so the notice says what the button said."""
    if verb == "attach":
        return "Attach {name} to {project}"
    if verb == "configure":
        return "Change a setting of {name} in {project}"
    return {"Delete…": "Delete {name} from {project}", "Drop changes…": "Drop the changes to {name} in {project}"}.get(
        detach_words(how, everywhere)[0], "Detach {name} from {project}")


def detach_words(how: str, everywhere: bool) -> tuple[str, str]:
    """(the button, what the project loses) for detaching a flow it holds this way: one owner of the words the page,
    the choice list and the PR say."""
    if how == OWN:
        return "Delete…", "the flow is removed from the project"
    if everywhere:
        return "Drop changes…", "the project goes back to the library's version"
    return "Detach…", "the project no longer runs it; it stays in the library"


def department(flow_id: str, data: Mapping[str, Any], known: frozenset[str]) -> str:
    """A flow's department: the library's for a library id (a project's patch or copy can't move it; `sdlc check`
    warns on one that tries), else its own; "" (No department) for none and for an id not in `known` (the org's
    department ids, loaded once by the caller), so every face lists such a flow once, there. The one owner of the
    rule: no other code tests whether a flow may have its own department."""
    shipped = sdlc.shipped(flow_id) if flow_id in sdlc.starters() else None
    said = str((shipped if shipped is not None else data).get("department", ""))
    return said if said in known else ""


def unmet(project: sdlc.Project, flow_id: str, data: Mapping[str, Any]) -> str:
    """The first setting the project would still need to run the library flow, in plain words ("" when none)."""
    probe = dataclasses.replace(project, processes={**project.processes, flow_id: dict(data)})
    found = sdlc.unmet_needs(probe, flow_id)
    return found[0].replace("`", "") if found else ""


def read(project: sdlc.Project, bound: bindings_mod.Bindings | str,
         raws: Mapping[str, Mapping[str, Any] | None], toml: str, lib: Library) -> ProjectFlows:
    """A project's flows for the catalogue, from what flowsteps.project_flows read: the loaded project, its bindings
    (or why they can't be read), each flow file and .factory.toml as written, and the library read once. Pure."""
    unread = bound if isinstance(bound, str) else ""
    table = bound if not isinstance(bound, str) else bindings_mod.Bindings()
    return ProjectFlows(
        processes=dict(project.processes),
        origins={pid: origin(project, pid, raws.get(pid)) for pid in project.processes},
        bases={pid: base for pid, base in project.patched.items() if pid not in project.factory_flows},
        kept={pid: unread or detach_problem(project, table, pid) for pid in project.processes},
        unmet={fid: why for fid, data in lib.flows.items()
               if not attach_problem(project, fid) and (why := unmet(project, fid, data))},
        shapes={pid: shape(data, project.blocks, project.catalog) for pid, data in project.processes.items()},
        needs={fid: found for fid, data in {**lib.flows, **project.processes}.items()
               if (found := needs(project, fid, data, toml))})


def _resolve(project: str, flow_id: str, own: Mapping[str, ProjectFlows]) -> tuple[str, str]:
    """(home, id) of the flow a call of `flow_id` from `project` runs, as callflow.called resolves it: the project's
    own flow of that id, else the library's (a changed or copied library flow is still the library's entry)."""
    found = own.get(project)
    return (project, flow_id) if found and found.origins.get(flow_id) == OWN else ("", flow_id)


def _entry(flow_id: str, home: str, data: Mapping[str, Any], uses: list[Use], known: frozenset[str],
           calls: tuple[tuple[str, str], ...], **more: Any) -> Entry:
    return Entry(id=flow_id, home=home, name=str(data.get("name", flow_id)),
                 description=str(data.get("description", "")), department=department(flow_id, data, known),
                 triggers=tuple(t for t in data.get("triggers", []) if isinstance(t, dict)),
                 uses=tuple(uses), calls=calls, **more)


def catalogue(projects: Mapping[str, ProjectFlows], known: frozenset[str], lib: Library) -> tuple[Entry, ...]:
    """Every flow once: each library flow with the projects that have it (attached or not), then each project's own.
    A flow is `(home, id)`: two projects' own flows may share an id and are two entries with their own callers."""
    shipped, everywhere, catalog, blocks = lib.flows, lib.everywhere, lib.catalog, lib.blocks
    out = [_entry(fid, "", data,
                  [Use(p, f.origins[fid], f.kept.get(fid, ""), detach_words(f.origins[fid], fid in everywhere))
                   for p, f in sorted(projects.items()) if fid in f.origins],
                  known, tuple(("", c) for c in callflow.calls(data)),
                  everywhere=fid in everywhere,
                  unmet=tuple((p, f.unmet[fid]) for p, f in sorted(projects.items()) if fid in f.unmet),
                  shape=shape(data, blocks, catalog),
                  needs=tuple((p, f.needs[fid]) for p, f in sorted(projects.items()) if fid in f.needs))
           for fid, data in shipped.items()]
    for project, found in sorted(projects.items()):
        for fid, data in sorted(found.processes.items()):
            if fid not in shipped:
                out.append(_entry(fid, project, data,
                                  [Use(project, OWN, found.kept.get(fid, ""), detach_words(OWN, False))],
                                  known, tuple(_resolve(project, c, projects) for c in callflow.calls(data)),
                                  based_on=found.bases.get(fid, "").removeprefix("factory:"),
                                  shape=found.shapes.get(fid, ()),
                                  needs=((project, found.needs[fid]),) if fid in found.needs else ()))
    callers: dict[tuple[str, str], set[str]] = {}
    for entry in out:
        for target in entry.calls:
            callers.setdefault(target, set()).add(entry.name)
    return tuple(dataclasses.replace(x, called_by=tuple(sorted(callers.get((x.home, x.id), ())))) for x in out)
```

```python
# plugins/factory/sfactory/flowsteps.py
"""The factory:flow-apply block (`factory flows step`): the run's attach, detach or new setting as one PR. The rules are
flowlib's; this writes only inside the temporary tree flow.publish_once gives it, and the run's result file."""

from __future__ import annotations

import json
import os
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path

from . import bindings as bindings_mod
from . import config as config_mod
from . import delivery, engine, flow, flowlib, identity, runlog, sdlc, tomledit
from .ci import write as ci_write
from .ci.settings import CiSettingsError
from .flowlib import attach_problem, detach_problem

RepoChange = Callable[[Path], tuple[list[str], str, str]]  # a repo change: (paths it may touch, title, body)


def library() -> flowlib.Library:
    """The factory's library, read once (through sdlc's readers) for one read of the catalogue, a list or a step."""
    catalog = sdlc.load_catalog()
    flows = {fid: data for fid in sorted(sdlc.starters()) if (data := sdlc.shipped(fid)) is not None}
    return flowlib.Library(flows, frozenset(sdlc.action_flows()), catalog, sdlc.factory_blocks(catalog))


def project_flows(project: sdlc.Project, lib: flowlib.Library | None = None) -> flowlib.ProjectFlows:
    """The reads flowlib.read needs (bindings, each flow file as written), then its pure answer; `lib` is the library
    the caller already read (read here when not given)."""
    try:
        bound: bindings_mod.Bindings | str = bindings_mod.load(project.cfg)
    except bindings_mod.BindingsError as e:
        bound = str(e)
    raws = {}
    for pid, path in project.paths.items():
        try:
            raws[pid] = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            raws[pid] = None
    path = project.cfg.root / config_mod.CONFIG_NAME
    return flowlib.read(project, bound, raws, path.read_text() if path.is_file() else "", lib or library())


def configurable(cfg: config_mod.Config) -> tuple[tuple[str, str], ...]:
    """(id, name) of every flow that needs a setting a form can write (targets' `configurable_flows`)."""
    project = sdlc.load(cfg)
    flows = {**library().flows, **project.processes}
    return tuple((fid, str(data.get("name", fid))) for fid, data in sorted(flows.items())
                 if set(flowlib.need_names(project, fid, data)) & set(flowlib.SETTINGS))


def configure_change(name: str, said: str) -> Callable[[Path], tuple[list[str], str, str]]:
    """Set one setting in .factory.toml; `said` is what the person typed, a list's items one per line."""
    def change(tree: Path) -> tuple[list[str], str, str]:
        setting = flowlib.SETTINGS.get(name)
        if setting is None:
            raise flow.FlowError(f"{name} can't be set here: change {config_mod.CONFIG_NAME} by hand")
        lines = [line.strip() for line in said.splitlines() if line.strip()]
        if not lines or (len(lines) > 1 and not setting.many):
            raise flow.FlowError(f"{setting.label}: {'give at least one line' if setting.many else 'give one line'}")
        path = tree / config_mod.CONFIG_NAME
        text = path.read_text() if path.is_file() else ""
        try:
            if setting.writer == "ci":  # [ci] has one writer and one check, the Desk's CI form's: ci/write.apply
                new = ci_write.apply(text, identity.of(tree), {setting.key: lines[0]})[0]  # the name ci/control passes
            else:
                new = tomledit.set_key(text, setting.table, setting.key, lines if setting.many else lines[0],
                                       create=True)
            config_mod.parse(tree, new, path)
        except (tomledit.TomlEditError, tomllib.TOMLDecodeError, config_mod.ConfigError, CiSettingsError) as e:
            raise flow.FlowError(str(e)) from None
        if new == text:
            raise flow.FlowError(f"{setting.label} already says that")
        path.write_text(new)
        shown = "\n".join(lines)
        return ([config_mod.CONFIG_NAME], f"config: set {name}",
                f"Sets `{name}` in `{config_mod.CONFIG_NAME}`:\n\n```\n{shown}\n```\n\nRuns read the default "
                "branch, so it applies once this merges.")
    return change


def attachable(cfg: config_mod.Config) -> tuple[tuple[str, str], ...]:
    """(id, label) of every library flow the project can take (targets' `attachable_flows`). A label stays short (it
    is a <select> option on a phone): one that would still need a setting says so; the flow's page names it."""
    project = sdlc.load(cfg)
    out = []
    for fid, data in library().flows.items():
        if attach_problem(project, fid):
            continue
        name = str(data.get("name", fid))
        out.append((fid, f"{name} (needs a setting first)" if flowlib.unmet(project, fid, data) else name))
    return tuple(out)


def detachable(cfg: config_mod.Config) -> tuple[tuple[str, str], ...]:
    """(id, label) of every flow the project can detach (`detachable_flows`); the label says what it loses."""
    project = sdlc.load(cfg)
    found = project_flows(project)
    everywhere = sdlc.action_flows()
    return tuple((fid, f"{data.get('name', fid)}: {flowlib.detach_words(found.origins[fid], fid in everywhere)[1]}")
                 for fid, data in sorted(project.processes.items()) if not found.kept.get(fid))


def attach_change(flow_id: str) -> Callable[[Path], tuple[list[str], str, str]]:
    def change(tree: Path) -> tuple[list[str], str, str]:
        cfg = config_mod.load(tree)
        before = sdlc.load(cfg)
        if why := attach_problem(before, flow_id):
            raise flow.FlowError(why)
        folder = before.dir / "processes"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{flow_id}.json"
        path.write_text(json.dumps({"extends": f"factory:{flow_id}"}, indent=2) + "\n")
        after = sdlc.load(cfg)
        problems = [p for p in after.report.errors if p not in before.report.errors]
        if flow_id in after.processes:
            problems += [p for p in sdlc.validate_process(after, flow_id, after.processes[flow_id])
                         if sdlc.NEEDS_UNSET not in p]
        if problems:
            raise flow.FlowError("; ".join(problems))
        rel = str(path.relative_to(tree))
        return ([rel], f"sdlc({flow_id}): attach the library flow",
                f"Attaches the factory's `{flow_id}` flow: `{rel}` refers to it, so it follows the library.\n\n"
                "Its schedules, if it has any, start paused. Runs read the default branch, so it applies once this merges.")
    return change


def detach_change(flow_id: str) -> Callable[[Path], tuple[list[str], str, str]]:
    def change(tree: Path) -> tuple[list[str], str, str]:
        cfg = config_mod.load(tree)
        project = sdlc.load(cfg)
        if why := detach_problem(project, bindings_mod.load(cfg), flow_id):
            raise flow.FlowError(why)
        path = project.paths[flow_id]
        rel = str(path.relative_to(tree))
        how = project_flows(project).origins[flow_id]
        lost = flowlib.detach_words(how, flow_id in sdlc.action_flows())[1]
        path.unlink()
        return ([rel], f"sdlc({flow_id}): detach the flow",
                f"Removes `{rel}`: {lost}; its schedules, if any, go with it. It applies once this merges; git keeps "
                "the file's history.")
    return change


def both(first: RepoChange, then: RepoChange) -> RepoChange:
    """Two changes in one tree, one PR: the paths either may touch, the first's title, both bodies."""
    def change(tree: Path) -> tuple[list[str], str, str]:
        paths, title, body = first(tree)
        more, said, after = then(tree)
        return [*paths, *more], f"{title}; {said.split(': ', 1)[-1]}", f"{body}\n\n{after}"
    return change


def apply_step(env: Mapping[str, str], cwd: Path, gh: str = "gh") -> str:
    """The factory:flow-apply block: the run's action (FACTORY_DATA_ACTION) on the flow FACTORY_DATA_FLOW_ID, as one
    PR. Safe to run twice: the branch is the run's, and a PR already opened for it is the answer."""
    run = runlog.get(env.get("FACTORY_RUN", "")) if env.get("FACTORY_RUN") else None
    if run is None:
        raise flow.FlowError("a flow step runs inside a flow run (no FACTORY_RUN)")
    action, flow_id = env.get("FACTORY_DATA_ACTION", ""), env.get("FACTORY_DATA_FLOW_ID", "").strip()
    if action not in flowlib.VERBS or not sdlc.ID.fullmatch(flow_id):
        raise flow.FlowError(f"needs flow.attach, flow.detach or flow.configure and a flow id, not `{action}` `{flow_id}`")
    cfg = config_mod.load(engine.checkout_of(run.project, cwd), run.project)
    verb = flowlib.VERBS[action]
    mine = flowlib.branch(verb, flow_id, run.id)
    if verb == "configure":
        setting = env.get("FACTORY_DATA_SETTING", "")
        change, what = configure_change(setting, env.get("FACTORY_DATA_VALUE", "")), f"set {setting} for {flow_id}"
    else:
        change = attach_change(flow_id) if verb == "attach" else detach_change(flow_id)
        what = f"{verb} {flow_id}"
        if verb == "attach" and (setting := env.get("FACTORY_DATA_SETTING", "")):  # its setting in the same PR
            change = both(change, configure_change(setting, env.get("FACTORY_DATA_VALUE", "")))
            what += f" with {setting} set"
        # another run's change of this flow still open: the same change is answered with its PR, another refused
        try:
            found = flowlib.open_change(delivery.open_heads(cfg.root, gh), flow_id)
        except delivery.DeliveryError as e:
            raise flow.FlowError(f"GitHub could not be read: {e}") from None
        if found is not None and found[1] != mine:
            if found[0] != verb:
                raise flow.FlowError(flowlib.open_words(found))
            if pr := delivery.pr_for(cfg.root, found[1], gh):
                return _said(f"Already open: the PR to {what}", pr["url"])
    made = flow.publish_once(cfg, mine, change, gh=gh)
    return _said(f"Opened the PR to {what}: it applies once merged", made["url"])


def _said(said: str, url: str) -> str:
    if result := os.environ.get("FACTORY_RESULT"):
        Path(result).write_text(json.dumps({"summary": said, "links": [{"label": "PR", "url": url}]}))
    return f"{said}\n{url}"
```

`delivery.py`: `_open_pr_for` becomes public as `pr_for` (its two callers follow), and `open_heads` joins it, so the
factory keeps one place that asks GitHub for a branch's PR:

```python
# plugins/factory/sfactory/delivery.py
def pr_for(root: Path, branch: str, gh: str, state: str = "open") -> dict[str, Any] | None:  # was _open_pr_for
    ...


def open_heads(root: Path, gh: str) -> tuple[tuple[str, int], ...]:
    """(head branch, number) of every open PR of the repo."""
    found = json.loads(_must([gh, "pr", "list", "--state", "open", "--limit", "200",
                              "--json", "headRefName,number"], root) or "[]")
    return tuple((str(p["headRefName"]), int(p["number"])) for p in found)
```

```python
# plugins/factory/sfactory/engine.py  (add; `identity`, `outputs` are imported inside to keep this module's imports)
def checkout_of(project: str, cwd: Path) -> Path:
    """The project's checkout: where a step runs when that is one (a session, a run's worktree), else the engine's
    registered repo of that project (a light run has no checkout of its own). LookupError when there is neither."""
    from . import identity, outputs

    if outputs.is_repo(cwd):
        return cwd
    try:
        repos = settings().get("repos", [])  # the one reader of engine.toml
    except (OSError, tomllib.TOMLDecodeError):
        repos = []
    for entry in repos:
        path = Path(entry).expanduser()
        if path.is_dir() and identity.of(path) == project:
            return path
    raise LookupError(f"no checkout of {project} here or among the engine's repos")
```

In `tasks/steps.py`, delete `repo_root`, the `ENGINE_SETTINGS` import and the now unused `tomllib`, `identity` imports,
and import `checkout_of` and change `context`:

```python
# plugins/factory/sfactory/tasks/steps.py
from ..engine import checkout_of


def context(env: Mapping[str, str], cwd: Path) -> tuple[runlog.Run, Path, TaskSettings, Tracker]:
    run_id = env.get("FACTORY_RUN", "")
    run = runlog.get(run_id) if run_id else None
    if run is None:
        raise StepError("a task step runs inside a flow run (no FACTORY_RUN)")
    try:
        root = checkout_of(run.project, cwd)
    except LookupError as e:
        raise StepError(str(e)) from None
    cfg = config_mod.load(root, run.project)
    try:
        settings = load(cfg, ref=f"origin/{cfg.default_branch}") or load(cfg)
    except SettingsError as e:
        raise StepError(str(e)) from None
    if settings is None:
        raise StepError(f"{run.project} has no {cfg.sdlc.dir}/tasks.toml on {cfg.default_branch}: no tracker")
    return run, root, settings, open_tracker(settings, root, run.project)
```

`flow.py`: `_open_pr` takes `force` and pushes with `--force` when set; add `publish_once`.

```python
# plugins/factory/sfactory/flow.py
def _open_pr(cfg: Config, branch: str, change: Any, gh: str, force: bool = False) -> dict[str, str]:
    """A branch off origin's default branch, `change(tree)` applied in a temporary worktree (it returns the repo paths
    it may touch, a title and a body), committed, pushed and opened as a PR. The checkout itself is never touched.
    `force`: the branch is one run's own, so a push left by an earlier try is replaced."""
    root = cfg.root
    _git(["fetch", "--quiet", "origin", cfg.default_branch], root)
    tree = Path(tempfile.mkdtemp(prefix="factory-sdlc-")).resolve() / "tree"
    _git(["worktree", "add", "--quiet", "-b", branch, str(tree), f"origin/{cfg.default_branch}"], root)
    try:
        allowed, title, body = change(tree)
        touched = set(_git(["diff", "--name-only"], tree).splitlines())
        touched |= set(_git(["ls-files", "--others", "--exclude-standard"], tree).splitlines())
        if not touched or not touched <= set(allowed):
            raise FlowError(f"the change touched {', '.join(sorted(touched - set(allowed))) or 'nothing'}")
        _git(["add", "--all", "--", *sorted(touched)], tree)
        _git(["commit", "--quiet", "-m", title], tree)
        _git(["push", "--quiet", *(["--force"] if force else []), "-u", "origin", branch], tree)
        made = subprocess.run([gh, "pr", "create", "--base", cfg.default_branch, "--head", branch, "--title", title,
                               "--body", body], cwd=tree, capture_output=True, text=True)
        if made.returncode:
            raise FlowError(f"the branch {branch} is pushed, but the PR could not be opened: "
                            f"{(made.stderr or made.stdout).strip()[-300:]}")
        return {"url": made.stdout.strip().splitlines()[-1], "branch": branch, "title": title}
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=root, capture_output=True)
        subprocess.run(["git", "branch", "-D", branch], cwd=root, capture_output=True)


def publish_once(cfg: Config, branch: str, change: Any, *, gh: str = "gh") -> dict[str, str]:
    """`change` as a PR on `branch`, once: a branch that already has a PR (open, merged or closed) is answered with it,
    and what a killed try left behind (its worktree, its local branch) is cleared first. The PR is looked up by
    `delivery.pr_for`, the one lookup of a branch's PR (`delivery` joins flow.py's imports)."""
    try:
        pr = delivery.pr_for(cfg.root, branch, gh, "all")
    except delivery.DeliveryError as e:
        raise FlowError(f"GitHub could not be read: {e}") from None
    if pr:
        return {"url": pr["url"], "branch": branch, "title": pr["title"]}
    held = ""
    for line in _git(["worktree", "list", "--porcelain"], cfg.root).splitlines():
        if line.startswith("worktree "):
            held = line.removeprefix("worktree ")
        elif line == f"branch refs/heads/{branch}":
            subprocess.run(["git", "worktree", "remove", "--force", held], cwd=cfg.root, capture_output=True)
    subprocess.run(["git", "worktree", "prune"], cwd=cfg.root, capture_output=True)
    subprocess.run(["git", "branch", "-D", branch], cwd=cfg.root, capture_output=True)
    return _open_pr(cfg, branch, change, gh, force=True)
```

```python
# plugins/factory/sfactory/targets.py  (no new port: PORTS stays (TRACKER, RECORD))
@dataclass(frozen=True)
class Choice:
    of: str  # what an input's `of` names
    port: Port | None  # where its options come from (an action that asks for one needs that port); None: no outside
    #                    system is behind the list, it is read from the project itself
    options: Callable[[Config, str], tuple[tuple[str, str], ...]]  # (value, label) for (the project, the subject)
    target: str = ""  # the only target an action asking for it may act on; "" for any


# beside _instances
def _flow_settings(cfg: Config, subject: str) -> tuple[tuple[str, str], ...]:
    from . import flowlib

    return tuple((name, s.label) for name, s in flowlib.SETTINGS.items())


def _flow_list(of: str) -> Callable[[Config, str], tuple[tuple[str, str], ...]]:
    def options(cfg: Config, subject: str) -> tuple[tuple[str, str], ...]:
        from . import bindings, flowsteps, sdlc

        try:
            return {"attachable_flows": flowsteps.attachable, "detachable_flows": flowsteps.detachable,
                    "configurable_flows": flowsteps.configurable}[of](cfg)
        except (sdlc.SdlcError, bindings.BindingsError) as e:
            raise TargetError(str(e)) from None
    return options


CHOICES: tuple[Choice, ...] = (
    Choice("kinds", TRACKER, _tracker_list("kinds")),
    Choice("buckets", TRACKER, _tracker_list("buckets")),
    Choice("priorities", TRACKER, _tracker_list("priorities")),
    Choice("sizes", TRACKER, _tracker_list("sizes")),
    Choice("instances", RECORD, _instances, target="environment"),  # the environment's instances, from [deploy]
    Choice("attachable_flows", None, _flow_list("attachable_flows"), target="project"),
    Choice("detachable_flows", None, _flow_list("detachable_flows"), target="project"),
    Choice("configurable_flows", None, _flow_list("configurable_flows"), target="project"),
    Choice("flow_settings", None, _flow_settings, target="project"),
)
```

```python
# engine/engine/actions.py  (in plan: the confirm page's department is flowlib's, by name, as /flows shows it)
        names = {d.id: d.name for d in factory_org.load().departments}
        ...
            flow_department=names.get(factory_flowlib.department(chosen, process or {}, frozenset(names)), ""),
```

```python
# engine/engine/actions.py  (in plan: a choice with no port has nothing to open, and its options are always read)
        ports |= {c.port.key: c.port for c in choices.values() if c.port is not None}
        ...
            choice = choices.get(i["name"])
            if choice is not None and (choice.port is None or choice.port.key in opened):
                try:
                    options = choice.options(cfg, subject)
                except factory_targets.TargetError as e:
                    refused = refused or str(e)
```

`tomledit.py`: a list of text is a value, and `create` adds the table a file doesn't have yet.

```python
# plugins/factory/sfactory/tomledit.py  (replace `value`; `set_key` changes as shown)
def value(v: str | int | bool | list[str]) -> str:
    """A scalar, or a list of text on one line, as TOML writes it."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(value(item) for item in v) + "]"
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def set_key(text: str, table: tuple[str, ...], key: str, new: str | int | bool | list[str] | None,
            create: bool = False) -> str:
    """`text` with `key` in `[table]` set to `new`, or removed when None; the same text when nothing changes.
    `create`: a file without the table gets it at its end."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if (m := HEADER.match(line)) and _name(m.group(1)) == table), None)
    if start is None:
        if not create or new is None:
            raise TomlEditError(f"no [{'.'.join(table)}] table to change")
        eol = "\r\n" if "\r\n" in text else "\n"
        lead = text if not text or text.endswith("\n") else text + eol
        return set_key(f"{lead}{eol if lead else ''}[{'.'.join(table)}]{eol}", table, key, new)
    stop = next((i for i in range(start + 1, len(lines)) if HEADER.match(lines[i]) or lines[i].lstrip().startswith("[[")),
                len(lines))
    at = next((i for i in range(start + 1, stop) if (m := KEYLINE.match(lines[i])) and m.group(2).strip('"') == key), None)
    whole = tomllib.loads(text)
    eol = "\r\n" if "\r\n" in text else "\n"
    if at is None:
        if new is None:
            return text
        # after the table's last line of content (the end of a value that spans lines, too), before the blank lines
        # and comments that lead into the next table
        last = max(i for i in range(start, stop) if i == start or (lines[i].strip()
                                                                    and not lines[i].lstrip().startswith("#")))
        if not lines[last].endswith("\n"):
            lines[last] += eol
        lines.insert(last + 1, f"{key} = {value(new)}{eol}")
    elif new is None:
        del lines[at]
    else:
        m = KEYLINE.match(lines[at].rstrip("\r\n"))
        assert m is not None
        comment = _comment(m.group(4))
        newline = eol if lines[at].endswith("\n") else ""
        body = f"{m.group(1)}{m.group(2)}{m.group(3)}{value(new)}"
        if comment:
            pad = max(1, len(m.group(1) + m.group(2) + m.group(3) + m.group(4)) - len(comment) - len(body))
            body += " " * pad + comment
        lines[at] = body + newline
    out = "".join(lines)
    try:
        got = tomllib.loads(out)
    except tomllib.TOMLDecodeError as e:
        raise TomlEditError(f"{key} in [{'.'.join(table)}] can't be written in place ({e}): change it by hand") from None
    if got != _expected(whole, table, key, new):
        raise TomlEditError(f"{key} in [{'.'.join(table)}] can't be written in place (it spans lines or is set "
                            "elsewhere): change it by hand")
    return out
```

`_expected`'s `new` takes the same type as `set_key`'s.

```python
# engine/engine/actions.py  (add after `act`; add `from engine.factory import flowlib as factory_flowlib` and
# `delivery as factory_delivery`)
@dataclass(frozen=True)
class ProjectChange:
    """One project's part of a picker's answer, checked as its own action."""
    project: str
    verb: str  # attach or detach
    flow_name: str
    means: str  # what a person loses or gains, or why it can't be done
    plan: Plan
    setting: str = ""  # the label of the setting the run sets, "" none


def plan_flow_projects(settings: EngineSettings, flow_id: str, home: str, picked: frozenset[str],
                       was: frozenset[str], said: Mapping[tuple[str, str], str]) -> tuple[ProjectChange, ...]:
    """What the ticks and the typed settings ask for, one checked plan per run (nothing is started)."""
    view = ops.flows_view(settings)
    entry = next((x for x in view.entries if x.id == flow_id and x.home == home), None)
    if entry is None:
        raise ops.OpError(f"no such flow {flow_id}")
    uses = {u.project: u for u in entry.uses}
    now = {(p, n.name): n.value for p, found in entry.needs for n in found}
    labels = {n.name: n.label for _, found in entry.needs for n in found}
    out = []
    for change in factory_flowlib.wanted_changes(frozenset(uses), picked, was, said, now):
        project, verb = change.project, change.verb
        checked = plan(settings, project, f"flow.{verb}", given=given_of(flow_id, change))
        left = [labels.get(n, n) for (p, n), v in now.items()
                if p == project and not v and n != change.setting]
        try:  # a change of this flow still open there is the model's refusal, whatever face asked
            found = factory_flowlib.open_change(factory_delivery.open_heads(view.roots[project], "gh"), flow_id)
        except factory_delivery.DeliveryError as e:
            found, checked = None, dataclasses.replace(checked, refused=checked.refused or f"GitHub could not be read: {e}")
        if found is not None:
            checked = dataclasses.replace(checked, refused=factory_flowlib.open_words(found))
        if checked.refused:
            means = f"can't: {checked.refused}"
        elif verb == "detach":
            means = f"{uses[project].remove[1]}; a PR you merge"
        else:
            sets = f"sets {labels.get(change.setting, change.setting)}; " if change.setting else ""
            means = f"{sets}a PR you merge" + (f"; still to set: {', '.join(left)}" if verb == "attach" and left else "")
        out.append(ProjectChange(project, verb, entry.name, means, checked, labels.get(change.setting, "")))
    return tuple(out)


def given_of(flow_id: str, change: factory_flowlib.Change) -> dict[str, str]:
    """A change's action inputs: the flow, and its setting when it sets one."""
    return {"flow_id": flow_id, **({"setting": change.setting, "value": change.value} if change.setting else {})}


async def act_flow_projects(client: Client, settings: EngineSettings, flow_id: str, home: str, picked: frozenset[str],
                            was: frozenset[str], said: Mapping[tuple[str, str], str],
                            who: Who = "cli") -> tuple[Acted, ...]:
    """One run per change: flow.attach (with its setting), flow.detach or flow.configure. One that can't start
    doesn't stop the others; the refusal names each and how many started."""
    changes = await asyncio.to_thread(plan_flow_projects, settings, flow_id, home, picked, was, said)
    if not changes:
        raise ops.OpError("nothing to change: tick, untick or set something first")
    started, failed = [], []
    for change in changes:
        try:
            started.append(await act(client, settings, change.project, f"flow.{change.verb}",
                                     given=change.plan.given, who=who))
        except ops.OpError as e:
            failed.append(f"{change.verb} in {change.project}: {e}")
    if failed:
        raise ops.OpError(f"Not started: {'; '.join(failed)}. Started: {len(started)}.")
    return tuple(started)
```

```python
# engine/engine/api.py  (beside `_act`; the Action goes in ACTIONS after "act")
def _ticks(f: dict[str, str]) -> tuple[str, str, frozenset[str], frozenset[str], dict[tuple[str, str], str]]:
    [flow_id] = _need(f, "flow_id")

    def ticked(prefix: str) -> frozenset[str]:
        return frozenset(k.removeprefix(prefix) for k, v in f.items() if k.startswith(prefix) and v)

    said = {tuple(k.removeprefix("set.").rsplit(".", 1)): v for k, v in f.items()  # set.<project>.<setting>
            if k.startswith("set.") and k.count(".") >= 2}
    return flow_id, f.get("home", ""), ticked("pick."), ticked("was."), said


def _flow_projects_preview(ctx: Ctx, f: dict[str, str]) -> dict[str, Any]:
    changes = actions.plan_flow_projects(ctx.settings, *_ticks(f))
    if not changes:
        raise Refused("nothing to change: tick, untick or set something first", 409, "refused")
    had, hasnt = "has it", "doesn’t have it"

    def row(c: actions.ProjectChange) -> dict[str, str]:
        before = {"detach": had, "attach": hasnt}.get(c.verb, had)
        after = {"detach": hasnt, "attach": had}.get(c.verb, had)
        if c.setting:
            after += f", with {c.setting.lower()} set" if c.verb == "attach" else f"; {c.setting.lower()} changed"
        return {"where": factory_identity.label(c.project), "setting": "",  # one flow: the title names it
                "before": before, "after": "no change" if c.plan.refused else after, "means": c.means}

    return {"changes": [row(c) for c in changes]}


def _flow_projects(ctx: Ctx, f: dict[str, str]) -> Any:
    ticks = _ticks(f)
    return ctx.on_engine(lambda c: actions.act_flow_projects(c, ctx.settings, *ticks, who=ctx.who))


    Action("flow-projects", "/flows/projects",
           "attach or detach a library flow across projects, and set what each needs: each change opens its own PR",
           _flow_projects,
           (Field("flow_id", "the flow"), Field("home", "the one project whose own it is", False),
            Field("pick.<project>", "a project ticked now", False),
            Field("was.<project>", "a project ticked when the page was read", False),
            Field("set.<project>.<setting>", "a setting typed for a project (one of flow_settings)", False)),
           preview=_flow_projects_preview),
```

```python
# plugins/factory/sfactory/cli.py  (in main(), beside the `report` branch)
    if argv[lead:lead + 1] == ["flows"]:
        import os

        from . import flow, flowsteps

        if argv[lead + 1:] != ["step"]:
            print("factory flows: only `step` (the factory:flow-apply block); read every flow with "
                  "`factory engine get /flows`", file=sys.stderr)
            return 2
        try:
            print(flowsteps.apply_step(os.environ, Path.cwd()))
        except (flow.FlowError, sdlc.SdlcError, config_mod.ConfigError, LookupError, ValueError) as e:
            if result := os.environ.get("FACTORY_RESULT"):
                Path(result).write_text(json.dumps({"summary": f"Not done: {e}"}))
            print(f"factory flows step: {e}", file=sys.stderr)
            return 1
        return 0
```

```toml
# plugins/factory/sdlc/catalog.toml  (after [actions."project.doctor"])
[actions."flow.attach"]
name = "Attach a flow"
does = "takes a flow from the factory's library into the project, as a PR you merge"
on = "project"
flow = "flow-apply"
inputs = [{ name = "flow_id", label = "Flow", type = "choice", of = "attachable_flows", required = true },
          { name = "setting", label = "Setting it needs", type = "choice", of = "flow_settings", required = false },
          { name = "value", label = "Its value", type = "long", required = false }]

[actions."flow.detach"]
name = "Detach a flow"
does = "removes a flow's file from the project, as a PR you merge"
on = "project"
flow = "flow-apply"
inputs = [{ name = "flow_id", label = "Flow", type = "choice", of = "detachable_flows", required = true }]

[actions."flow.configure"]
name = "Change a flow's setting"
does = "sets one of the settings a flow needs in the project's .factory.toml, as a PR you merge"
on = "project"
flow = "flow-apply"
inputs = [{ name = "flow_id", label = "Flow", type = "choice", of = "configurable_flows", required = true },
          { name = "setting", label = "Setting", type = "choice", of = "flow_settings", required = true },
          { name = "value", label = "New value", type = "long", required = true }]
```

```json
// plugins/factory/sdlc/flows/flow-apply.json  (the file itself holds no comment)
{
  "name": "Change a project's flows",
  "description": "The factory's default for attaching, detaching or setting up a project's flow: one step that opens the PR. A project that wants a review first binds a flow of its own.",
  "department": "cos",
  "runs_in": ["engine", "session"],
  "parallel": true,
  "triggers": [{"manual": true}],
  "steps": [
    {"id": "apply", "block": "factory:flow-apply", "stage": "Apply", "description": "Open the PR"}
  ]
}
```

```toml
# plugins/factory/sdlc/blocks/flow-apply.toml
kind = "script"
name = "Open the flow PR"
does = "Attaches a library flow, detaches one or sets a setting a flow needs, as a pull request."
run = ["factory flows step"]
runs_in = ["session", "engine"]
checkout = false
```

Departments to add: `doctor`, `efficiency`, `skills-review`, `upgrade` → `upkeep`; `incident`, `release-notes` →
`release`; `architecture-doc` → `design`; `task-intake` → `product`; `task-apply`, `move-tasks` → `cos`.

```python
# engine/engine/ops.py
from engine.factory import flowlib as factory_flowlib
from engine.factory import flowsteps as factory_flowsteps
from engine.factory import org as factory_org

# RepoView gains:  departments: dict[str, str] = field(default_factory=dict)  # flow id → its department ("" none)
# ProjectsView (the snapshot the project cards read) gains:
#   department_names: tuple[tuple[str, str], ...] = ()  # (id, name), the org's order, loaded once per read
# The org is loaded once per read (`factory_org.load()`), in the function that builds the snapshot or FlowsView, and
# its ids passed down: no page and no per-flow call loads it.
def _repo_view(settings: EngineSettings, entry: str, scheduled: dict[str, ScheduleView],
               known: frozenset[str]) -> RepoView:
    repo = schedules.read_committed(Path(entry))  # never raises: one repo's problem must not fail the page
    merged = sorted(repo.processes.items())
    return RepoView(entry, str(repo.root), repo.project, repo.problem, flow_schedules(str(repo.root), scheduled),
                    {pid: str(proc.get("name", pid)) for pid, proc in merged},
                    {pid: factory_flowlib.department(pid, proc, known) for pid, proc in merged})


@dataclass(frozen=True)
class FlowsView:
    """Every flow, and the projects that have each (flowlib.catalogue), from each repo as merged."""
    entries: tuple[factory_flowlib.Entry, ...]
    projects: tuple[str, ...]  # readable project ids
    roots: dict[str, str]  # project id → checkout, for its open PRs
    departments: tuple[tuple[str, str], ...]  # (id, name), the org's order
    unreadable: tuple[str, ...]  # "name: why", for a repo whose flows are not in the list


def flows_view(settings: EngineSettings) -> FlowsView:
    departments = tuple((d.id, d.name) for d in factory_org.load().departments)
    known = frozenset(d for d, _ in departments)
    lib = factory_flowsteps.library()  # once per read, for every repo
    found, roots, unreadable = {}, {}, []
    for entry in settings.repos:
        repo = schedules.read_committed(Path(entry))
        if repo.problem is not None:
            unreadable.append(f"{factory_identity.label(repo.project) if repo.project else Path(entry).name}: "
                              f"{repo.problem.what}")
            continue
        try:
            with factory_flow.at_ref(repo.root, repo.ref) as project:
                found[repo.project] = factory_flowsteps.project_flows(project, lib)
        except Exception as e:  # noqa: BLE001 — the factory's own words, shown on the page
            unreadable.append(f"{factory_identity.label(repo.project)}: its flows can't be listed ({str(e)[:200]})")
            continue
        roots[repo.project] = str(repo.root)
    return FlowsView(factory_flowlib.catalogue(found, known, lib), tuple(sorted(found)), roots, departments,
                     tuple(unreadable))
```

```python
# engine/engine/ops.py
@dataclass(frozen=True)
class EntryPlan:
    """A flow's steps for the read-only picture on its Flows entry page: `flow.plan` of its definition, in the
    project that holds it (its home, else the first project using it, else the first readable project with the
    library definition probed in, as flowlib.unmet does), so an unattached library flow is drawn too."""
    entries: tuple[dict[str, Any], ...] = ()
    stages: tuple[tuple[str, tuple[str, ...]], ...] = ()
    calls: dict[str, str] = field(default_factory=dict)  # called flow id → its name
    problem: str = ""  # why it can't be drawn, in words

    def title_of(self, flow_id: str) -> str:
        return self.calls.get(flow_id, flow_id)


def entry_plan(settings: EngineSettings, view: FlowsView, entry: factory_flowlib.Entry) -> EntryPlan:
    """Reads the chosen repo at its merged commit (`flow.at_ref`), as flows_view does; a `FlowError` or an unreadable
    repo becomes `problem` ("Its steps can't be drawn: …"), never a failed page. Data only: the page draws it."""
```

`FlowView` gains `department: str = ""` as its last field, and `flow_view` passes
`department=factory_flowlib.department(process, project.processes[process], known)` (the org's ids, loaded once in
`flow_view`). It is shown in the flow page's facts, read only: there is no department setting in the editor (a
project's own flow states it in its file, by PR, like a library flow's).

```python
# engine/engine/api.py  (in READS, after "projects")
    Read("flows", "/flows", "every flow, by department, with the projects that have it",
         lambda ctx, p: ops.flows_view(ctx.settings)),
```

```python
# engine/engine/desk/flows_pages.py
"""The Flows pages (#346): every flow across projects, by department, and one flow with the projects that have it.
Read only; attaching and detaching are catalog actions, so their buttons open the action's confirm page."""

from __future__ import annotations

from urllib.parse import urlencode

from engine import ops
from engine.desk.pages import (OUTCOME_WORDS, cron_words, e, empty, facts, flow_url, layout, lede, link, mark,
                               part, plural, project_label)
from engine.desk.repos import RepoGitHub
from engine.factory import flowgraph, flowlib, ui
from engine.settings import EngineSettings

HOW = {flowlib.AS_IS: "Follows the library", flowlib.CHANGED: "Changed here", flowlib.COPY: "Its own copy",
       flowlib.OWN: "Its own flow"}
NONE = "No department"


def flows_url(**query: str) -> str:
    kept = {k: v for k, v in query.items() if v}
    return "/flows" + ("?" + urlencode(kept) if kept else "")


def entry_url(entry: flowlib.Entry) -> str:
    return "/flows/one?" + urlencode({"id": entry.id, **({"home": entry.home} if entry.home else {})})


def steps_words(entry: flowlib.Entry) -> str:
    """The card's size: its own steps, and how many of them run another flow (the flow page numbers those flows'
    steps too, so the card says why its count is smaller)."""
    calls = sum(k == "flow" for k in entry.shape)
    return plural(len(entry.shape), "step") + (f", {calls} {'runs' if calls == 1 else 'run'} another flow" if calls else "")


def starts_words(entry: flowlib.Entry) -> str:
    words = []
    for t in entry.triggers:
        if "manual" in t:
            words.append("by hand")
        elif "schedule" in t:
            words.append(cron_words(str(t["schedule"])))
        elif "event" in t:
            words.append(f'on {t["event"]}')
    return ", ".join(dict.fromkeys(words)) or "by hand"  # plain text: the caller escapes


def from_words(entry: flowlib.Entry) -> str:
    if entry.home:
        return e(f"{project_label(entry.home)}’s own")
    return "Library: every project" if entry.everywhere else "Library"


def projects_words(entry: flowlib.Entry, total: int) -> str:
    if not entry.uses:
        return '<span class="note">Not attached</span>'
    changed = [f'{e(project_label(u.project))}: <span class="note">{e(HOW[u.how].lower())}</span>'
               for u in entry.uses if u.how in (flowlib.CHANGED, flowlib.COPY)]
    if len(entry.uses) == total and total > 1:
        return "; ".join([f"All {total} projects", *changed])  # "All 2 projects; web-app: changed here"
    return ", ".join(e(project_label(u.project)) + (f': <span class="note">{e(HOW[u.how].lower())}</span>'
                                                    if u.how in (flowlib.CHANGED, flowlib.COPY) else "")
                     for u in entry.uses)  # "software-factory: its own copy"


def open_changes(view: ops.FlowsView, github: dict[str, RepoGitHub], flow_id: str = "") -> str:
    """The attach and detach PRs not merged yet, as GitHub lists them, each by the flow's name: said as open, never
    as done."""
    by_key = {(x.home, x.id): x for x in view.entries}
    out = ""
    for project, root in sorted(view.roots.items()):
        gh = github.get(root)
        for pr in (gh.prs.value or ()) if gh else ():
            if (seen := flowlib.pending(pr.branch)) is None:
                continue
            verb, fid = seen
            if flow_id and fid != flow_id:
                continue
            x = by_key.get((project, fid)) or by_key.get(("", fid))
            use = next((u for u in x.uses if u.project == project), None) if x else None
            words = flowlib.change_words(verb, use.how if use else flowlib.AS_IS, bool(x and x.everywhere))
            said = words.format(name=x.name if x else fid, project=project_label(project)) + ": applies once merged."
            out += (f'<p class="notice" role="status">{mark("running", "PR open")} {e(said)} '
                    f'{link(pr.url, f"PR #{pr.number}", external=True)}</p>')
    return out


def notices(args: dict[str, str], changes: str) -> str:
    """One notice about a change just sent: the open PR when GitHub lists it (`changes`), else that the run is still
    going, with a link to Runs. Never two notices for one PR."""
    if changes or args.get("done") != "act":
        return changes
    return (f'<p class="notice" role="status">{mark("queued", "Sent")} {e(args.get("what", ""))}: the run has not '
            f'opened its PR yet. {link("/runs", "See Runs")}</p>')


def flows_page(settings: EngineSettings, view: ops.FlowsView, github: dict[str, RepoGitHub],
               args: dict[str, str], form: str) -> str:
    project, dept = args.get("project", ""), args.get("department", "")
    names = dict(view.departments)
    in_project = [x for x in view.entries if not project or any(u.project == project for u in x.uses)]
    shown = [x for x in in_project if not dept or (x.department or "none") == dept]
    order = [*(d for d, _ in view.departments), ""]
    counts = {d: sum(1 for x in in_project if x.department == d) for d in order}
    everywhere = sum(x.everywhere for x in view.entries)
    own = sum(bool(x.home) for x in view.entries)
    unused = sum(not x.uses for x in view.entries)
    finding = (f"{plural(len(view.entries), 'flow')}: {everywhere} every project has, "
               f"{len(view.entries) - everywhere - own} more in the library, {own} a project’s own; "
               f"{unused} attached to no project.")
    body = notices(args, open_changes(view, github)) + lede(e(finding))
    if view.unreadable:
        body += f'<p class="note">{mark("unknown")} Not listed: {e("; ".join(view.unreadable))}</p>'
    body += str(ui.chips("Department", [
        ("All", flows_url(project=project), len(in_project), not dept),
        *((names.get(d, NONE), flows_url(project=project, department=d or "none"), counts[d], dept == (d or "none"))
          for d in order if counts[d])]))
    body += str(ui.chips("Project", [
        ("All", flows_url(department=dept), len(view.entries), not project),
        *((project_label(p), flows_url(project=p, department=dept),
           sum(1 for x in view.entries if any(u.project == p for u in x.uses)), project == p)
          for p in view.projects)]))
    body += ('<input type="search" class="filter" data-filter=".flow-card" placeholder="Filter by name, project or called flow" '
             'aria-label="Filter flows" hidden>')
    body += ui.flow_key()
    by_key = {(x.home, x.id): x.name for x in view.entries}

    def card(x: flowlib.Entry) -> ui.FlowCard:
        composed = [f'{word} {e(", ".join(names_))}' for word, names_ in
                    (("Calls", [by_key.get(c, c[1]) for c in x.calls]), ("Called by", x.called_by)) if names_]
        return ui.FlowCard(entry_url(x), x.name, x.id, x.shape,
                           [f"{from_words(x)} · {projects_words(x, len(view.projects))}",
                            f"Starts {e(starts_words(x))} · {steps_words(x)}", *composed])

    for d in order:
        found = [x for x in sorted(shown, key=lambda x: (x.name.lower(), x.home)) if x.department == d]
        if found:
            body += f'<div id="dept-{e(d or "none")}">' + ui.details(
                names.get(d, NONE), ui.flow_cards([card(x) for x in found]), plural(len(found), "flow"),
                open_=True) + "</div>"
    if not shown:
        body += empty("No flow matches.", link("/flows", "Show all"))
    if form and view.projects:
        options = "".join(f'<option value="{e(p)}">{e(project_label(p))}</option>' for p in view.projects)
        body += part("New flow", '<p class="note">Built from one project’s own skills.</p>'
                     f'<form method="get" action="/setup" class="act"><label>Project <select name="project">{options}'
                     '</select></label><button type="submit" class="secondary">New flow…</button></form>')
    return layout("Flows", "/flows", settings, None, body)


def open_prs(view: ops.FlowsView, github: dict[str, RepoGitHub], flow_id: str) -> dict[str, str]:
    """project -> why it can't change: its open attach or detach PR for this flow, by flowlib's rule (the same rule
    `plan_flow_projects` refuses on), read from the PRs the Desk already fetched."""
    out = {}
    for project, root in view.roots.items():
        gh = github.get(root)
        heads = tuple((pr.branch, pr.number) for pr in (gh.prs.value or ())) if gh else ()
        if (found := flowlib.open_change(heads, flow_id)) is not None:
            out[project] = flowlib.open_words(found)
    return out


def setup_html(entry: flowlib.Entry, project: str) -> str:
    """What the project needs for this flow, in place under its row: each setting in plain words, a missing one open
    and said "Needs setup", a set one folded behind "Change"; one that can't be written in place says where to change
    it. Fields only (`set.<project>.<setting>`): the picker's one form sends them with the ticks."""
    out = ""
    for need in dict(entry.needs).get(project, ()):
        body = f"<h3>{e(need.label)}</h3>"
        if need.settable:
            name = f"set.{project}.{need.name}"
            box = (f'<textarea name="{e(name)}" rows="3" aria-label="{e(need.label)}">{e(need.value)}</textarea>'
                   if need.many else
                   f'<input type="text" name="{e(name)}" value="{e(need.value)}" aria-label="{e(need.label)}">')
            hint = "One command per line. " if need.many else ""
            note = f"{hint}Saved to .factory.toml, {need.where}, in the PR."
            body += (f'{box}<p class="note">{e(note)}</p>' if not need.value
                     else f'<details class="answer"><summary>{e(need.value.splitlines()[0])}'
                          f'{" …" if chr(10) in need.value else ""} · Change</summary>{box}<p class="note">{e(note)}'
                          '</p></details>')
        else:
            body += (f'<pre class="text">{e(need.value)}</pre>' if need.value else "")
            body += f'<p class="note">{e(f"Change it in .factory.toml, {need.where}: the desk can’t rewrite it in place.")}</p>'
        out += f'<div class="setting">{body}</div>'
    return out


def project_picks(view: ops.FlowsView, entry: flowlib.Entry, github: dict[str, RepoGitHub],
                  paused: set[tuple[str, str]]) -> list[ui.Pick]:
    """One row per readable project: ticked where it has the flow, how it has it, a paused schedule, its links, and
    what it needs under it."""
    uses = {u.project: u for u in entry.uses}
    needs = dict(entry.needs)
    waiting = open_prs(view, github, entry.id)
    picks = []
    for project in view.projects:
        use = uses.get(project)
        if project in waiting:
            locked = waiting[project]
        elif entry.everywhere:
            locked = "every project has it"
        elif entry.home and project != entry.home:
            locked = f"only {project_label(entry.home)}: it runs that repo’s own skills"
        else:
            locked = use.kept if use else ""
        how = [e(HOW[use.how].lower())] if use else []
        how += ["schedule paused"] if (project, entry.id) in paused else []
        links = link(flow_url(project, entry.id), "Open steps") if use else ""
        if use and entry.everywhere and use.how in (flowlib.CHANGED, flowlib.COPY) and not waiting.get(project):
            links += " · " + link("/confirm?" + urlencode({"action": "act", "project": project, "act": "flow.detach",
                                                          "in.flow_id": entry.id, "back": entry_url(entry)}),
                                  use.remove[0])
        picks.append(ui.Pick(project, project_label(project), on=use is not None, locked=locked,
                             note=" · ".join(how), links=links,
                             unset="Needs setup" if any(not n.value for n in needs.get(project, ())) else "",
                             setup=setup_html(entry, project)))
    return picks


def flow_entry_page(settings: EngineSettings, view: ops.FlowsView, entry: flowlib.Entry, plan: ops.EntryPlan,
                    schedules: list[ops.FlowSchedule], github: dict[str, RepoGitHub], args: dict[str, str],
                    form: str) -> str:
    here = entry_url(entry)
    names = dict(view.departments)
    paused = {(s.project_id, s.process) for s in schedules if s.schedule.paused}
    body = notices(args, open_changes(view, github, entry.id))
    body += lede(e(f"{entry.description} " if entry.description else "")
                 + e(f"Used by {len(entry.uses)} of {plural(len(view.projects), 'project')}."))
    body += facts([("Department", e(names.get(entry.department, NONE))), ("From", from_words(entry)),
                   ("Starts", e(starts_words(entry))),
                   *([("Based on", e(entry.based_on))] if entry.based_on else [])])

    def face(node: flowgraph.Node) -> ui.NodeFace:  # read only: nothing to open; a call names what it runs
        return ui.NodeFace(sub=e(f"flow: {plan.title_of(node.flow)}") if node.flow else "")

    picture = (ui.flowchart(flowgraph.nodes(plan.entries, plan.stages, plan.title_of), face, OUTCOME_WORDS)
               if plan.entries
               else f'<p class="note">{e(plan.problem)}</p>')
    body += part("The flow", ui.flow_key() + picture
                 + '<p class="note">Read only here: open it in a project to change a step.</p>')
    picks = project_picks(view, entry, github, paused)
    body += part("Projects", ui.picker("Projects", picks, "/confirm" if form else "",
                                       {"action": "flow-projects", "flow_id": entry.id, "flow_name": entry.name,
                                        "home": entry.home, "back": here})
                 if picks else '<p class="note">No project can be read.</p>')
    crumbs = f'<p class="crumbs">{link("/flows", "Flows")} › {e(entry.name)}</p>'
    return layout(entry.name, "/flows", settings, None, body, crumbs)
```

```python
# engine/engine/desk/pages.py
NAV = (("/", "Overview"), ("/inbox", "Inbox"), ("/projects", "Projects"), ("/flows", "Flows"),
       ("/backlog", "Backlog"), ("/runs", "Runs"), ("/ci", "CI"), ("/production", "Production"), ("/fleet", "Fleet"),
       ("/costs", "Costs"), ("/engine", "Engine"))


def processes_html(repo: ops.RepoView, departments: tuple[tuple[str, str], ...]) -> str:
    """The repo's flows in one line whatever their number: the count and each department's, each opening the Flows
    page narrowed to it; then what can be done here."""
    if repo.problem is not None:
        return f'<span class="note">not read while {e(repo.problem.what)} (above)</span>'
    add = link("/setup?" + urlencode({"project": repo.project}), "New flow…")
    tasks = link("/backlog?" + urlencode({"project": repo.project}), "Backlog")
    kept = link(templates_url(repo.project), "Templates")
    if not repo.processes:
        return f'<span class="note">none yet</span> · {add} · {kept} · {tasks}'
    names = dict(departments)  # the snapshot's department_names, passed in by project_card
    counts = Counter(repo.departments.get(pid, "") for pid in repo.processes)
    by_dept = ", ".join(
        link("/flows?" + urlencode({"project": repo.project, "department": d or "none"}),
             f"{names.get(d, 'No department')} {counts[d]}")
        for d in [*names, ""] if counts[d])
    every = link("/flows?" + urlencode({"project": repo.project}), plural(len(repo.processes), "flow"))
    return f"{every}: {by_dept} · {add} · {kept} · {tasks}"


def schedules_html(repo: ops.RepoView, settings: EngineSettings) -> str:
    """The repo's flow schedules in a few words: the paused ones by name, the next run, and the rest folded. A repo
    that can't be read keeps the schedules it had, untouched, and says so."""
    if not repo.flows:
        if repo.problem is not None:
            return '<span class="note">none in the engine</span>'
        return '<span class="note">none: flows start by hand or on events</span>'

    def one(fs: ops.FlowSchedule) -> str:
        s = fs.schedule
        state = mark("paused") if s.paused else (f'next {when(s.next_run, settings)}' if s.next_run else "—")
        name = e(fs.process) if repo.problem is not None else link(flow_url(repo.project, fs.process), fs.process)
        return f'{name} {state}'

    paused = [f for f in repo.flows if f.schedule.paused]
    running = sorted((f for f in repo.flows if not f.schedule.paused),
                     key=lambda f: f.schedule.next_run.timestamp() if f.schedule.next_run else float("inf"))
    shown = [one(f) for f in (*paused, *running[:1])]
    rest = " · ".join(one(f) for f in running[1:])
    more = details(f"{len(running) - 1} more on a schedule", rest) if rest else ""
    kept = ('<div class="note">As they were before it broke: left alone until it can be read again.</div>'
            if repo.problem is not None else "")
    return " · ".join(shown) + more + kept
```

`pages.py` imports `Counter` from `collections`; it already has `details`. `project_card` passes the snapshot's
`department_names` to `processes_html`; no page loads the org.

```python
# engine/engine/desk/server.py  (in Desk.page, before `if path == "/report":`)
        if path in ("/flows", "/flows/one"):
            view = ops.flows_view(settings)
            github = self.github.repos([Path(r) for r in view.roots.values()])
            if path == "/flows":
                return Response(200, flows_pages.flows_page(settings, view, github, args, form))
            entry = next((x for x in view.entries if x.id == args.get("id") and x.home == args.get("home", "")), None)
            if entry is None:
                return Response(404, pages.error_page(settings, "Flow", "no such flow", "/flows"))
            live = self.live(settings)
            scheduled = [f for r in live.snap.repos for f in r.flows] if live.snap else []
            plan = ops.entry_plan(settings, view, entry)
            return Response(200, flows_pages.flow_entry_page(settings, view, entry, plan, scheduled, github, args,
                                                             form))

# engine/engine/desk/pages.py
# "flow-projects" joins ACTIONS and CONFIRM, and:
#   CONFIRM_TITLES["flow-projects"] = "Change which projects have {flow_name}?"  (the picker's fields carry
#   `flow_name`, the flow's name, beside `flow_id`; the title's format gets the fields)
# changes_html drops the Setting column when no change names one: this confirm reads Where, Now, After.
#   CONFIRM_LABELS["flow-projects"] = "Open the PRs"

# engine/engine/desk/server.py  (in Desk.confirm, before the `action.startswith("production-")` branch)
        if action == "flow-projects":
            fields = {k: v for k, v in args.items() if k not in ("action", "form", "confirmed")}
            back = act_pages.default_back("", fields)
            try:
                shown = api.perform(api.ACTIONS[action], api.Ctx(settings, "desk",
                                    lambda op: self.on_engine(settings, op), None, self.readings), fields, preview=True)
            except (ops.OpError, api.Refused) as e:
                return Response(409, pages.error_page(settings, "Not possible", str(e), back))
            return Response(200, pages.confirm_preview(settings, api.ACTIONS[action].says, action, shown, fields,
                                                       form, back))

# engine/engine/desk/server.py  (in Desk.after, before `back = pages.flow_url(project, process)`)
        if action == "flow-projects":
            for made in result:
                self.github.forget(ops.repo_root(settings, made.plan.project))
            for made in result:
                ended = self.finished(settings, made.workflow_id)
                if ended is not None and ended.state == "failed":
                    raise ops.OpError(f"{made.plan.project}: {ended.summary or 'see its run'}")
            what = f"{len(result)} project{'' if len(result) == 1 else 's'} to change"
            return act_pages.with_query(act_pages.default_back("", f), {"done": "act", "what": what})

# engine/engine/desk/server.py  (in Desk.after, first lines of `if action == "act":`)
            p = result.plan
            if p.action.startswith("flow."):
                self.github.forget(ops.repo_root(settings, p.project))
```

## Constraints & Verification

- One owner: attach and detach rules live in `flowlib` (`attach_problem`, `detach_problem`, `open_change`); the
  service (`plan_flow_projects`), the pages, choice lists and the step call them. The library's list is `sdlc.starters()`. The branch format is `flowlib.branch` / `flowlib.pending`.
- `flowlib` opens no project file and reads no library itself (`flowsteps.library()` reads it once per read and passes it in); `flowsteps` does its reads and writes only inside the tree `publish_once` gives it.
- The catalogue is read in `ops.flows_view`, never in `schedules.read_committed`: reconcile neither waits on it nor
  stops for it.
- No face writes a repo: the Desk only opens `/confirm` for `flow.attach` / `flow.detach`.
- A page module writes no `<table>`, colour, font or size; `flows_pages.py` joins `tests/test_design_system.py` `PAGES`.
- State is a word and a shape (`mark`), never colour alone.
- Do not add a store, a new setting, a Desk-only mutation, or a way to copy one project's own flow into another.
- Errors: a refused action is `Plan.refused` in words (value not in the list); a failed step fails the run and the Desk
  shows its summary; GitHub unreadable fails `publish_once` before anything is made; an unreadable repo is named on
  `/flows` and its flows are left out.
- A flow's steps are read through `callflow.expand` (`sdlc.process_steps`, `flow.plan`); no other code follows a call.
  `flowgraph` holds no HTML and `ui.html` no flow rule; page modules draw a flow only with `ui.flowchart`,
  `ui.flowline`, `ui.flow_cards` and `ui.flow_key`. The org is loaded once per read in `ops`, never in a page.
- Attach and detach are offered only through `ui.picker`; per-project settings only in place under its rows. A page
  module builds no list of projects, dropdown or gear of its own.
- One setting per `flow.configure` run. `config.WRITABLE_FACTS` (read as `flowlib.SETTINGS`) is the only list of what a
  form can write, beside `FACT_SOURCES`; every `needs` of a shipped block is in it. `[ci]` is written only through
  `ci/write.apply`, so the picker and the CI form share one writer and one check.
- Errors: ticks that change nothing are refused in words; one project that can't start doesn't stop the others and
  is named; a value `.factory.toml` can't hold (two lines for one, a file that would not load, a value spread over
  several lines) fails the run with that reason and opens no PR.
- No inline `style` attribute (the CSP refuses it); no script is needed to read or open a flow.
- A kind is an outline and a word, a loop is words; colour only shows a run's state. A box holds a number, a name and
  one line: nothing else goes on it. No drawn return lines, no sideways scroll, no pan or zoom.
- No workflow or activity changes: the plan is computed where it is today, at the run's pinned commit.
- Gate: `factory verify`.

## Testing Approach

Tiers: **unit** = pure functions on values, no files or processes; **integration** = a temporary git repo, a fake
`gh` script, or the Desk served in-process (`make_repo`, `add_sdlc`, `Isolated`, `Served`); **e2e** = through a local
Temporal (the setup of `test_backlog_engine.py`). The File column says where a test lives (`tests/` stdlib,
`engine/tests/` the engine's virtualenv); the Tier column what it touches. The fake `gh`
for attach and detach is its own: `pr list --head B` answers only the PRs created for branch B of that repo (the
`FAKE_GH` of `test_flow_desk.py` answers every PR it ever created).
Every test is red before its change.

| # | Test | File | Tier | Description |
|---|------|------|------|-------------|
| 1 | Library flows declare an org department | `tests/test_flowlib.py` | unit | every `flowsteps.library().flows` entry's `department` is an id of `org.load()` |
| 2 | Catalogue | same | unit | two synthetic projects: an attached starter appears once with both uses; as-is, changed, copy and own are told apart; action flows list every project; an unattached starter has no uses; two projects' own flows with one id, one called by a third flow of its project, are two entries and only that one lists the caller in `called_by`; `flowlib.read` opens no project file (given raws and bindings, the same answer with the project's folder removed) |
| 3 | Attach and detach rules | same | integration | each refusal's words, none holding a backtick: unknown, every project has it, already there, extended by another, bound in actions.toml; an override of an action flow is detachable; `detach_words` for own, changed action flow and attached library flow; `detachable` labels say what is lost; `attachable` labels a flow with an unset need "(needs a setting first)" and no more; `configurable` lists a flow that needs `verify` and leaves out one whose only need is a setting outside `WRITABLE_FACTS` |
| 4 | Repo changes | same | integration | `attach_change` writes exactly `{"extends": "factory:upgrade"}` and the loaded flow equals `sdlc.shipped("upgrade")`; `detach_change` removes only that file |
| 4a | Branch format | same | unit | `pending(branch("attach", "upgrade", "r1")) == ("attach", "upgrade")`; any other branch, a wrong verb or a bad id is `None`; `open_change` finds an open attach or detach of the flow among (head, number) pairs, ignores a configure branch and another flow's, and `open_words` names the PR number and verb |
| 4e | One change open at a time | same | integration | with the per-branch fake `gh` holding an open attach PR of `upgrade` from run r1: `apply_step` of a second attach run (r2) answers r1's PR and makes no `pr create`; a detach run refuses with `open_words`'s words and makes no branch; the fake `gh` failing `pr list --state open` fails the run with "GitHub could not be read" and no branch or push |
| 4b | Change errors | same | integration | `attach_change` raises with the new load or validation error a broken library flow would bring, and leaves no branch; `detach_change` refuses a flow `actions.toml` starts (bound after the preview), naming it |
| 4c | Step errors | same | integration | `factory flows step` without `FACTORY_RUN`, with an action outside `VERBS`, or with a bad flow id exits 1, writes `{"summary": "Not done: …"}` to `FACTORY_RESULT` and makes no branch |
| 4d | Checkout finder | same | integration | `engine.checkout_of`: a cwd that is a repo is returned; from a non-repo cwd the engine.toml repo whose identity matches; no match, or an unreadable engine.toml, raises `LookupError` naming the project |
| 5 | Publish once | same | integration | two calls of `publish_once` on one branch: one `pr create`; a left-over local branch and worktree do not stop the next try; a branch an earlier try pushed with another commit and no PR is replaced, the one PR's branch holds only the intended file, and a third call answers that PR; the fake `gh` failing `pr list` fails it with "GitHub could not be read" before any branch or push; `flowsteps.apply_step` called twice with one fake run (`FACTORY_RUN`) and the per-branch fake `gh`: one `pr create`, the same URL from both, the branch `factory/flows/attach/upgrade/<run id>` |
| 6 | Attach end to end | `engine/tests/test_flows_desk.py` | e2e | `actions.act(..., "flow.attach", given={"flow_id": "upgrade"})` for two projects: two PR branches, each with the one file; the run is light and ok |
| 6b | Detach end to end | same | e2e | `flow.detach` for an attached library flow and for a project's own flow: one PR per run whose diff removes only that file, its body carrying that origin's `detach_words` loss |
| 6c | Faces start runs, never write | same | e2e | attach and detach posted through the Desk's `/act/act` and through the API: a run-log entry with action `flow.attach` / `flow.detach` for each, and the registered checkout's working tree and HEAD unchanged when the handler returns |
| 6d | CLI | same | integration | `engine act --project <id> --action flow.attach --input flow_id=upgrade` (through `engine.cli` `parser` / `COMMANDS`, as `test_backlog_engine.py` does) starts a run whose data holds `flow_id=upgrade`; this is the proof of the acceptance criterion's `factory engine act …`, which hands `act` and its arguments to the installed engine's same `engine.cli` (a real engine is not started in CI) |
| 6e | A failing step | same | e2e | an attach whose library flow is already in the project by the time the step runs: the run fails and its summary reads "Not done: …" with the reason |
| 7 | Refused preview | same | integration | `actions.plan` with a flow already there: `refused` names the choices and nothing starts; with an `actions.toml` that can't be read, `refused` carries its error (the choice list's `TargetError`) and nothing starts |
| 8 | Flows page | same | integration | every department section, chips filter by project and department, an unreadable repo named, an open `factory/flows/attach/…` PR shown as open; from a fixture of 2 projects, the shipped action flows, one attached starter and one own flow, the lede's counts and each chip's count, each expected number written as its sum in the test from `len(sdlc.action_flows())` and `len(sdlc.starters())` and the fixture's own flows (so a new library flow does not break it), with and without a project filter; a filter matching nothing shows "No flow matches." with "Show all"; the "New flow…" form goes to `/setup` with one option per readable project, and is absent without a form token; an own flow whose `department` the org lacks shows once, under "No department", and is counted there on the card |
| 8a | Catalogue fault stays on the page | same | integration | with `flowlib.read` made to raise for one repo: `/flows` names it as unlisted and lists the others, and `schedules.read_committed` of that repo has no `problem` |
| 9 | Entry page | same | integration | `/flows/one` with an unknown id or home is a 404 naming "no such flow"; `entry_plan` on a repo that can't be read shows "Its steps can't be drawn: …" and the rest of the page; with an unreadable `actions.toml` every row's action cell shows the bindings error, no button; the picker lists every readable project once, always in view (no `<details>` around it, no second table of projects), ticked where it has the flow, each row with how it has it, "schedule paused" where it is, "Open steps" where it has it, setting fields under it only where there is something to set and "Needs setup" where a setting is unset; an own flow's other projects are disabled with why; an action flow's rows are all disabled and there is a button only when one of them has a setting to change; with no form token the same rows show with no box and no field; a changed action flow's row links "Drop changes…" to its confirm page; after an attach, one notice, by the flow's name; an open attach PR reads "Attach <its name> to <project>" and an open detach PR of an own flow "Delete <its name> from <project>"; a disabled row's reason names flows by name and holds no file name or id; a starter attached to no project still shows its steps drawn (`entry_plan`) with the shapes' key; "Used by 1 of 2 projects" from the fixture, and a call node's summary "2 steps" (the component's words); a project whose `verify` is set shows its fields folded under a `<details>` whose summary ends "Change"; one whose `verify` spans several lines in `.factory.toml` shows no field for it and a note naming `[verify] commands` in `.factory.toml` |
| 9a | What the ticks ask for | `tests/test_flowlib.py` | unit | `wanted_changes`: tick attaches, untick detaches, unchanged rows move nothing, a stale page (ticked then, detached since) re-attaches nothing; a ticked project with one typed setting is one `Change("p", "attach", "verify", …)`, with two it is that and one `configure`; a typed setting equal to what the project has, a blank one, and one for a project being detached or left without the flow move nothing; a changed setting on a kept project is one `configure` |
| 9b | Needs and setting a setting | same | integration | every `needs` of a shipped block is in `flowlib.SETTINGS`; `needs` of `upgrade` in a project with and without `verify`; a multi-line value is not settable; `configure_change` writes one line, adds a missing table and file, keeps comments, loads; refuses two lines for `ci.gate`, a blank value, an unknown name and no change; a repo block whose `needs` names a setting `config.fact` doesn't know is left out of `needs`, and `sdlc check` reports it |
| 9c | TOML lists and tables | same | unit | `tomledit.set_key` writes a list on one line; `create=True` adds the table; without it the error stays as before |
| 9d | The picker's answer | `engine/tests/test_flows_desk.py` | e2e | the confirm page of one tick and one untick lists both with before, after and the loss words; confirming starts exactly two runs and opens two PRs; no change is refused; a refused project is named and the other still starts; a project with an open PR is disabled, and the same tick posted straight to the API is refused in `open_words`'s words with no run started; the redirect reads "2 projects to change"; with one of the two runs failing before its first activity (its flow-apply block's command missing) and `LIGHT_RUN_WAIT` injected long, the Desk names that project and its summary; the other run is awaited on its workflow handle's result with a deadline (no sleep) and its PR is opened |
| 9e | Attach with its setting | same | e2e | ticking a project that lacks `verify` and typing its commands: the confirm page shows one row "doesn't have it → has it, with commands that prove the code works set", confirming starts one `flow.attach` run whose one PR adds the flow file and changes `.factory.toml` and nothing else; a setting changed on a project that keeps the flow starts one `flow.configure` run whose PR changes only `.factory.toml`; the checkout is untouched |
| 9f | The picker rule | `tests/test_design_system.py` | unit | `test_giving_a_thing_to_some_of_a_list_is_the_picker`; the scan, run on a page text holding its own `class="picks"` list and on one holding a gear, reports each (so it is seen failing) |
| 10 | Department is read, not set | `engine/tests/test_flows_desk.py` | integration | a project's own flow whose file states `department` shows it in the flow page's facts and on `/flows`; no flow page offers a department field |
| 10d | A patch can't move the department | `tests/test_flowlib.py` | integration | `sdlc check` of a project whose patch of `upgrade` sets `department` warns once, naming the library's |
| 10a | One department per flow | `tests/test_flowlib.py` | unit | a project whose copy of `upgrade` says another department: `flowlib.department`, the catalogue entry and `board.flows_of(...)["upgrade"].department` all give the library's (the card reads the same function: test 11), and `actions.plan(..., "upgrade" bound)`'s `flow_department` is that department's name |
| 10b | The board through a call | same | integration | a task flow whose step calls a flow holding a decision: `board.flow_info`'s stages hold the `call.`-prefixed ids in the caller's stage and `kinds["call.approve"] == "human"`, so a run waiting there lands in that stage's column, marked as waiting for you |
| 10c | One list of writable settings | same | integration | each `config.WRITABLE_FACTS` entry's table and key are where `config.fact` says it lives; `configure_change("ci.gate", …)` gives the same text as `ci/write.apply` with `{"gate": …}`, and a gate `ci/settings.parse` refuses fails the run with its words |
| 11 | Project card | `engine/tests/test_flows_desk.py` | integration | with 20 flows the Flows fact has no flow names, only the count and one link per department, and each link's count equals the rows `/flows` shows for it; with `ScheduleView`s built on fixed `next_run` datetimes, the paused one is named, the soonest is shown next and the other two are folded as "2 more on a schedule"; a project with no flows reads "none yet"; the rendered "next …" words are asserted with `now` injected, the order and names without it |
| 12 | API | same | integration | `GET /api/v1/flows`: the fixture's attached starter comes back with its two projects and their `how` (as-is, changed), and an unreadable repo is listed under `unreadable` |
| 13 | Links | `engine/tests/test_desk_links.py` | integration | unchanged, must pass: the new nav item opens its own page |
| 14 | Expansion | `tests/test_callflow.py` | unit | a caller of a three-step flow with a decision, an `on_fail` and a later step whose input is `{"decision": …}`: the ids in order with `call.` prefixes, references rewritten, a reference to the call step points at its first step, stages the caller's, a two-deep call, `Origin` for each; `sdlc.validate_process` of the caller has no problems (the expanded `inputs.decision` passes `is_step_ref`); the called flow holds one step for each reference kind `_rewrite` re-points (`on_fail.back_to`, `exits`, `requires`, `inputs.from`, `inputs.decision`, `review.files.from`) and one parallel group with a reference inside it, and each is asserted against its `call.`-prefixed id written out by hand |
| 15 | Call rules | same | unit | each refusal's words and no steps from it: unknown flow, self and mutual recursion, one deeper than `call_depth`, a target the called flow doesn't take, `when` on both, an unknown key, a call in a parallel group; `requires` reaches every called step so a deploy inside passes `gate_problems`; an authored dotted id (as a step id and as a `decision` input) is refused; a factory:flow step without `flow` is refused; a repo block declaring `kind = "flow"` is refused at load; a call exactly `call_depth` (3) deep is accepted, one deeper refused; a call to a flow with no steps, and a `back_to` or `requires` naming a refused call step, each report their own problem |
| 16 | A run through a call | same | integration | with `flow.advance` on a temporary repo: the run walks the called steps, `changes` at the called decision goes back inside it, `rejected` ends the run, `needs_checkout` and `has_agents` see the called agent steps; a lost trust is keyed by the called flow; the plan offers no trust streak (0) on a called decision; the trust record's `at` is fixed in the test (no clock read), with `trusted_since` the day before, the same day and the day after |
| 16a | A call in the engine | `engine/tests/test_flows_desk.py` | e2e | with the local Temporal setup of `test_backlog_engine.py`: a flow whose step calls a two-step flow holding a decision runs as one run; the run log holds `call.`-prefixed step ids in order, the called decision waits and resumes (`approved`) inside the same run, and in a second run `rejected` at it ends the run; no other run is started |
| 17 | Shipped flows unchanged | `tests/test_callflow.py` | unit | for every library flow, `expand` gives its own steps and no problems |
| 18 | Layout | `tests/test_flowgraph.py` | unit | nodes of a hand-written plan: stage nodes holding their steps, a stage that opens with a call or a parallel group, a nested call; `numbers` answers a call and a group with their first step's; a name over 28 characters becomes the step id's words with the whole name kept in `full`; `call_state`: one failed among done gives "failed", waiting beats running and failed, all done or skipped gives "done", none run or an empty call gives "" |
| 19 | Components | `tests/test_design_system.py` | unit | `flowchart` and `flowline` give each kind its word and shape; a loop back reads "↩ If it fails: back to 2" and a jump on "↷ …: on to 9", with the target's name only in `title`; an end reads "✕ Reject: ends"; each stage's name is an `li.fc-head` of its own just before its first step, the first one before Start, with no arrow drawn into it (no nested list per stage); a flow of 2 steps and no stages is Start, the 2 boxes and Done in one `ol` with no `fc-head`; a shortened step carries its whole name in `title`; no `style=` attribute; `flow_key` lists every kind with its word; `flowline`'s label counts in plurals; a call with `open` renders `<details open>`; the stylesheet parses (`rules`); `warn`, `danger`, `ink` read at 4.5:1 or more and `line` at 3:1 or more on `bg`, both themes |
| 19a | One face per step | `tests/test_flowlib.py` | integration | a flow with a `deploy` step aimed at production and one aimed at staging: `flowlib.shape` and `flow.plan`'s `face` agree step by step (production, then the block's kind) |
| 20 | Pages draw the flow | `engine/tests/test_flows_desk.py` | integration | an agent step with a model, commands and a cost: its `a.fc-node` holds only `fc-n`, `fc-title` and one `fc-kind` line (no command, no cost), and its `#step-<id>` panel holds the commands and the cost; a flow page of a caller shows the start, every step, the call node with its steps inside and no settings form on a called step; a waiting run's page marks the steps done, the decided one by its answer, waiting and unmarked; a run waiting at a step inside a call shows that call unfolded and marked "Waiting for you"; a run started before its flow gained a step is drawn without that step (its pinned plan); Add a step offers "Flows" and no bare `factory:flow` block in any other group, without the flow itself and without a flow that doesn't take the caller's target, and inserting one publishes the call step; with the fake `gh`, publishing opens one PR whose flow file holds `{"id": …, "block": "factory:flow", "flow": <id>}` |
| 21 | Dozens | same | integration | 40 flows: `/flows` holds 40 cards in department sections, each with its `flowline`, "Calls" and "Called by" on the two that compose; at phone width (`tests/test_design_system.py` parses the stylesheet) `ul.flow-cards` has one column below 600 px (`minmax(280px,1fr)` in a 390 px viewport less the page gutters) and `ol.fc` puts two steps a line; a fixture card whose flow has 4 steps, one a call, reads `steps_words` "4 steps, 1 runs another flow", the counts taken from that fixture |

## Implementation Checklist

1. [x] Create `plugins/factory/sfactory/callflow.py`, `plugins/factory/sdlc/blocks/flow.toml`; add `call_depth` to `plugins/factory/sdlc/catalog.toml`.
2. [x] Add the `flow` kind (refused on any block but factory:flow), `is_step_ref`, `step_face`, `process_steps` and the department warning to `plugins/factory/sfactory/sdlc.py`; move every step-reference check onto `is_step_ref` and every step walker onto the expanded flow.
3. [x] Run `plan` on the expanded flow, take `_entry`'s face from `sdlc.step_face` and key trust by `home` in `plugins/factory/sfactory/flow.py`.
4. [x] Write `tests/test_callflow.py`.
5. [x] Change the tones in `plugins/factory/sfactory/ui/tokens.py`; create `plugins/factory/sfactory/ui/flowgraph.py` (steps by stage, `numbers`, `call_state`) and `tests/test_flowgraph.py`; add `flowchart`, `flowline`, `flow_cards`, `flow_key`, `Pick`, `picker` and their styles to `plugins/factory/sfactory/ui/html.py`, with the Esc focus change.
6. [x] Add `checkout_of` to `plugins/factory/sfactory/engine.py` and move `plugins/factory/sfactory/tasks/steps.py` onto it.
7. [x] Make `_open_pr_for` public as `pr_for` and add `open_heads` in `plugins/factory/sfactory/delivery.py`; add `publish_once` (on `delivery.pr_for`) and `_open_pr(force=…)` to `plugins/factory/sfactory/flow.py`; add lists and `create` to `plugins/factory/sfactory/tomledit.py`.
8. [x] Add `WritableFact` and `WRITABLE_FACTS` to `plugins/factory/sfactory/config.py`.
9. [x] Write `plugins/factory/sfactory/flowlib.py` (the model) and then `plugins/factory/sfactory/flowsteps.py` (the reads, the option lists, the changes and the step).
10. [x] Make `plugins/factory/sfactory/board.py`'s `flow_info` read the expanded flow and `flowlib.department`, with `flows_of(project, known)`, and pass the org's ids from `plugins/factory/sfactory/reports/fill.py`.
11. [x] Make `Choice.port` optional and add the four choice lists in `plugins/factory/sfactory/targets.py`; open a choice's port only when it has one, and take `Plan.flow_department` from `flowlib.department`, in `engine/engine/actions.py`.
12. [x] Add `factory flows step` to `plugins/factory/sfactory/cli.py`.
13. [x] Create `plugins/factory/sdlc/blocks/flow-apply.toml` and `plugins/factory/sdlc/flows/flow-apply.json`.
14. [x] Add the three actions to `plugins/factory/sdlc/catalog.toml`.
15. [x] Add `department` to the ten shipped flows under `plugins/factory/sdlc/`.
16. [x] Write `tests/test_flowlib.py`.
17. [x] Export `flowlib`, `flowsteps`, `callflow` and `flowgraph` in `engine/engine/factory.py`.
18. [x] Add `flows_view`, the departments (the org loaded once per read), `FlowView.department`, `FlowView.calls`, the expanded stages, the "Flows" choices (without kind-`flow` blocks), `entry_plan` and `run_plan` to `engine/engine/ops.py`, then the read to `engine/engine/api.py`.
19. [x] Write `plan_flow_projects` and `act_flow_projects` in `engine/engine/actions.py`, the `flow-projects` action in `engine/engine/api.py`, then `engine/engine/desk/flows_pages.py`.
20. [x] Change `engine/engine/desk/pages.py`: the nav, the card's two functions (departments passed in), the flow page drawn with `ui.flow_key` and `ui.flowchart`, the run page's picture with each state's word and `flowgraph.call_state`, the called step's panel; delete the block grid's styles.
21. [x] Add the routes, the `flow-projects` confirm and redirect and the GitHub re-read in `engine/engine/desk/server.py`, and its names in `engine/engine/desk/pages.py`.
22. [x] Write `engine/tests/test_flows_desk.py` and add the page to `tests/test_design_system.py`.
23. [x] Write the picker rule in `docs/designs/design-system.md` and add the new components to its "The parts" row; write the library rule, the call step and the port-less choice lists in `docs/factory-sdlc.md`, the Flows row in `docs/designs/desk.md` and D-54 in `docs/BACKLOG.md` (it names, as a dependency, the task that moves draft-publish and `sdlc-init` onto actions).
24. [x] Run `factory verify` and fix what it reports.

## Acceptance Criteria

- [x] `/flows` lists every library flow and every project's own flow once, grouped by department (`flows_pages.flows_page`).
- [x] `/flows?department=<id>` and `?project=<id>` narrow the list.
- [x] From `/flows` a person can open, edit (existing flow page), create (`/setup`), attach and detach a flow.
- [x] `flow.attach` run for two projects opens two PRs, each adding only `.factory/processes/<id>.json` with `extends`.
- [x] Attach and detach are flow runs in the run log; no Desk or API handler writes a repo itself.
- [x] Running the `flow-apply` step twice for one run opens one PR (test 5, through `flowsteps.apply_step`).
- [x] A project card's Flows fact grows with the number of departments, not the number of flows.
- [x] A flow has one department everywhere: the card's count for a department equals the rows `/flows` shows for it.
- [x] A flow's page attaches and detaches only through one list of all projects, always in view (`ui.picker`); the
  confirm page says what each unticked project loses.
- [x] A project with something to set shows it in place under its row while ticked, and only there; the page lists
  the projects once.
- [x] Attaching a project and typing the setting it needs is one run and one PR (`flow.attach` with `setting`);
  changing a setting of a project that keeps the flow is a `flow.configure` run whose PR changes only `.factory.toml`.
- [x] `docs/designs/design-system.md` states the picker rule and `tests/test_design_system.py` fails a page that builds
  its own.
- [x] `GET /api/v1/flows` and `factory engine act --project <id> --action flow.attach --input flow_id=upgrade` work (tests 12 and 6d).
- [x] Every shipped flow declares a department of the org.
- [x] A `factory:flow` step runs another flow's steps in the same run, in a session (`tests/test_callflow.py`, test 16) and in the engine (`engine/tests/test_flows_desk.py`, test 16a); no file under `engine/engine/workflows/` changes.
- [x] The flow page and the run page draw the flow with `ui.flowchart`: left to right from Start to Done, wrapping at
  any width with no sideways scroll, each stage starting a new line under its name, outlines with words per kind,
  loops back in words naming their target, a called flow
  openable in place, the run's state on each step (tests 19 and 20).
- [x] A step's box holds its number, a short name and one line; model, commands, cost and outputs are in its panel.
- [x] A missing setting is open and said "Needs setup" in words; a set one is folded behind "Change"; one the desk
  can't write in place says where to change it.
- [x] `/flows` shows cards with each flow's shape and what it calls or is called by, under a key of the shapes, in collapsible departments, one column at 390 px with 40 flows (test 21).
- [x] A flow that calls another is added from the Desk's Add a step, and lands as a PR.
- [x] No inline style in any page; a kind and a state never rest on colour alone.

## Open Questions

- [ ] Should ticking apply at once, with no confirm page? Recommended: keep one confirm page for all the ticks, because
  unticking takes a flow away and each change opens a PR.
- [ ] Should the project list also sit on every card of `/flows`? Recommended: no, only on the flow's page, one click
  from the card; dozens of cards with a list each would bury the shapes.
- [ ] Which settings should the picker's rows change? Recommended: the two that shipped flows need (the verify commands and the
  CI gate job). A value already spread over several lines in `.factory.toml` is shown read only.
- [ ] Should products' frontend practice carry the picker rule too? Recommended: no; it is the factory's design
  system, and a product can adopt it in its own.
- [ ] Should a project's own flow be attachable to another project? Recommended: no, library flows only, because an own
  flow runs that repo's skills. Sharing is a PR to the factory's library.
- [ ] Should the Desk author a new library flow? Recommended: not now; like a new reusable agent (D-12) it lands by PR
  in the factory, and the Desk attaches it once it ships.
- [ ] Should a flow also be switchable off without removing it? Recommended: no; pause its schedule, or detach it.
- [ ] Split this task, now larger than one build step? Recommended: yes, before the build, three sub-tasks in order,
  each usable alone: (1) a flow calls a flow (checklist 1–4, with `is_step_ref` and `step_face`); (2) the picture and
  the Flows page (5, 13–18's read and draw parts); (3) attach and detach (6–12 and the rest). Approving the design as it
  is builds all three in one run, which may not fit the build step's 120 minutes. No sub-tasks are filed.
- [ ] Should a called flow run as its own run, with its own entry in Runs? Recommended: no; its steps run inside the
  caller's run (same code, budget and decisions), and the run page draws them under the flow they come from.
- [ ] Should feature-delivery's landing steps become a shared "Land a change" flow that others call? Recommended: a
  follow-up task, because it renames step ids that projects' changed copies and trust records name.
- [ ] Should a flow hand inputs to the flow it calls? Recommended: not now; a called flow uses its own steps' outputs
  and the run's data. It is added when a flow needs it.
- [ ] The row of a changed or copied action flow links "Drop changes…" (a `flow.detach`), outside the ticks that the
  Constraints name as the only way to attach or detach. Keep it? Recommended: yes, because the project keeps the flow
  and only loses its changes, and that flow's boxes are all disabled.
- [ ] `sdlc-init` and `draft-publish` change repos without a flow run (CLAUDE.md rule 9, older than this task).
  Recommended: file a task to move the editor onto a catalog action (`flow.edit`, a one-step flow like `flow-apply`),
  named in D-54 as this change's dependency. This task adds no new setting to that path;
  "Add a step → Flows" uses the editor's existing step list.
- [ ] Existing copies of a shipped starter will be told "the factory has moved on" once, because the starters gain a
  `department`. Recommended: accept; the warning is true.
- [ ] Should `.factory/actions.toml` (which flow each kind starts) be edited from the Flows page? Recommended: a
  follow-up task; "attached" in this task means to a project.
- [x] "Boxes smaller, horizontal, even if going a step down, for several sizes" (approval, 2026-12-17): a wrapping
  left-to-right line of 148 px boxes, each stage a step down on a line of its own; desk six a line, phone two. See
  "The flow picture" and its table of sizes.
- [x] "The sidebar for config of the project↔flow is not great" (approval, 2026-12-17): the gear, the drawer and the
  second table are gone; one list always in view, the setting in place under a ticked row, sent with the attach in
  one PR. See "Attaching and detaching".
- [x] "Each kind a different shape, a calmer palette" (approval, 2026-12-17): pill, square, hexagon, octagon, stacked;
  greys, with colour only for a run's state.
- [x] "Check how monday.com and n8n draw flows" (approval, 2026-12-17): read from their docs, with Zapier; see "How
  other tools draw flows". monday.com's help pages refused automated reads, so its row rests on its developer docs and
  search summaries.
- [ ] Should the calmer palette apply to the whole Desk? Recommended: yes, because colours have one owner
  (`ui/tokens.py`); a second palette for flows alone would split it.
- [ ] Should a loop back also be drawn as a line? Recommended: no, words only, because a line cannot follow a wrapping
  row without scripts.
- [ ] The mockup could not be checked by eye: no browser runs in the design step's sandbox. Recommended: open
  `mockup.html` in your browser before approving, and say what still looks wrong.
- [ ] All three tools open a step's settings in a side panel. Should a project's setup for a flow use one too?
  Recommended: no; it goes in place under the project's row, because it is filled while deciding to attach and goes
  in the same PR, and a drawer hid it behind a gear. A step's own settings stay in the flow page's side panel.
- [ ] A project being attached whose flow needs two unset settings: the first rides in the attach PR, the second is a
  `flow.configure` PR of its own. Recommended: accept; no shipped library flow needs two, and an action takes a fixed
  set of inputs.
- [ ] Each stage starts a new line, so a flow of three short stages is three short lines. Recommended: keep, because
  a stage's name then always heads its steps, at 2 steps or 19; a flow without stages stays one wrapping line.
- [ ] (build) `FlowView.department` holds the department's name, not its id: the flow page shows it and no page loads
  the org, and `flow_view` already loads it once. Recommended: keep; the id stays `flowlib.department`'s answer.
- [ ] (build) `test_desk_links` must pass unchanged, and it sends the picker as it was read, which asks for nothing.
  Recommended: the `flow-projects` confirm answers "Nothing to change" (200), as an unchanged CI settings form does;
  the API still refuses it (409).
- [ ] (build) `act_flow_projects` started a change its own plan had refused (an open PR of the flow there), so the
  same tick posted to the API started a run. Recommended: a refused change is named and not started, as test 9d asks.
- [ ] (build) Test 7: an `actions.toml` that can't be read is refused by `actions.plan` before any choice list is read
  (its existing `OpError`, naming the file), not as `refused`. Recommended: keep; nothing starts either way.
- [ ] (build) Test 9d's part with a run failing before its first activity (`LIGHT_RUN_WAIT` injected) is not written:
  the redirect path that names the project is covered by reading `Desk.after`. Recommended: a follow-up test.
- [ ] (build) The flow page keeps each stage's rename and join tools beside its name, and a flow whose first steps
  have no stage gets its "+ Add a step" link under the picture. Recommended: keep; the editor loses nothing.
