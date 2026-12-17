# #346: Flows as a first-class part of the Desk

**Design:** reviewed

## Description

Flows are the core of the factory, but the Desk shows them as one comma-separated line per project, and there is no
view of all of them; a flow's own page is a grid of boxes that doesn't read as a flow, and one flow can't use another.
This adds a **Flows** page that stays readable with dozens of flows, **draws every flow as a flow** (nodes, connectors,
branches, loops back, live state on a run), makes **calling a flow a step** of another flow, and lets you attach a
library flow to projects or detach it (each change a flow run that opens a PR).

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/flowlib.py` | Create | The model, pure (opens no file): the catalogue of flows across projects, the attach and detach rules, departments, the PR branch format (`branch`, `pending`) |
| 2 | `plugins/factory/sfactory/flowsteps.py` | Create | The I/O: a project's flows as read (`project_flows`), the two option lists, the two repo changes and the factory:flow-apply block's step |
| 3 | `plugins/factory/sfactory/engine.py` | Modify | `checkout_of(project, cwd)`: the one finder of a project's checkout for a light step |
| 4 | `plugins/factory/sfactory/tasks/steps.py` | Modify | Use `checkout_of`; delete `repo_root` |
| 5 | `plugins/factory/sfactory/flow.py` | Modify | `publish_once` (a PR opened once per branch); `plan` runs the expanded flow; `_entry`'s face is `sdlc.step_face`; trust belongs to the flow that defines the step |
| 6 | `plugins/factory/sfactory/targets.py` | Modify | `Choice.port` optional (`None`: a list with no outside system behind it); the two choice lists |
| 7 | `engine/engine/actions.py` | Modify | `plan` opens a choice's port only when it has one |
| 8 | `plugins/factory/sfactory/cli.py` | Modify | `factory flows step` |
| 9 | `plugins/factory/sdlc/catalog.toml` | Modify | Actions `flow.attach`, `flow.detach`; `call_depth = 3` |
| 10 | `plugins/factory/sdlc/flows/flow-apply.json` | Create | The default flow of both actions |
| 11 | `plugins/factory/sdlc/blocks/flow-apply.toml` | Create | Its one block |
| 12 | `plugins/factory/sdlc/flows/{doctor,incident,task-apply,task-intake,move-tasks}.json`, `plugins/factory/sdlc/processes/{architecture-doc,efficiency,release-notes,skills-review,upgrade}.json` | Modify | Each states its `department` |
| 13 | `engine/engine/factory.py` | Modify | Export `flowlib`, `flowsteps`, `callflow`, `flowgraph` |
| 14 | `engine/engine/ops.py` | Modify | `flows_view` (reads each repo's catalogue at its merged commit, apart from reconcile); `RepoView.departments` and the snapshot's `department_names` (the org loaded once per read); `FlowView.department` (shown, not set); `FlowView.calls`, stages over expanded ids, "Flows" in the Add a step choices; `entry_plan` (a flow's steps for the read-only picture on its Flows page, attached or not) |
| 15 | `engine/engine/api.py` | Modify | Read `flows` (`GET /api/v1/flows`) |
| 16 | `engine/engine/desk/flows_pages.py` | Create | The Flows page and one flow's page across projects |
| 17 | `engine/engine/desk/pages.py` | Modify | Nav entry; a project card's flows and schedules; the flow page and run page draw the flow; a called step's panel is read only |
| 18 | `engine/engine/desk/server.py` | Modify | Routes `/flows`, `/flows/one`; re-read GitHub after a flow action |
| 19 | `tests/test_flowlib.py` | Create | Catalogue, rules, branch format, departments (`flowlib`); reads, option lists and repo changes (`flowsteps`); publish-once |
| 20 | `engine/tests/test_flows_desk.py` | Create | Actions end to end, a call run by the engine, pages, API read, project card |
| 21 | `tests/test_design_system.py` | Modify | `flows_pages.py` joins `PAGES` |
| 22 | `docs/factory-sdlc.md`, `docs/designs/desk.md`, `docs/BACKLOG.md` | Modify | The library rule, the call step, the port-less choice lists, the page, decision D-54 |
| 23 | `plugins/factory/sfactory/callflow.py` | Create | Calling a flow: its rules, and the one expansion of a flow into the steps that run |
| 24 | `plugins/factory/sdlc/blocks/flow.toml` | Create | The `factory:flow` block: a step that runs another flow |
| 25 | `plugins/factory/sfactory/sdlc.py` | Modify | Kind `flow` (factory:flow's alone); `Catalog.call_depth`; `is_step_ref` (the one test of a step reference); `step_face` (the one owner of how a step is drawn); every step walker reads the expanded flow; `check` warns on a library flow's patch or copy that sets `department` |
| 26 | `plugins/factory/sfactory/flowgraph.py` | Create | The picture's layout, no HTML: nodes, nested calls, parallel branches, loops back and their lanes |
| 27 | `plugins/factory/sfactory/ui/html.py` | Modify | Components `flowchart`, `flowline`, `flow_cards`, `flow_key` and their styles |
| 28 | `tests/test_callflow.py`, `tests/test_flowgraph.py` | Create | Contract tests of the call step and of the layout |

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
| One project per run | Attaching to three projects is three runs, three PRs |
| Which flows an action offers | Choice lists `attachable_flows`, `detachable_flows` |
| Run twice | Branch `factory/flows/<verb>/<id>/<run id>`; an existing PR for it is returned |
| "Sent, not merged" | Open PRs whose branch `flowlib.pending` recognises, read from GitHub |
| Where the catalogue is read | `ops.flows_view`, per repo through `flow.at_ref` (cached per commit), not inside `schedules.read_committed` |
| Department | The flow's declared `department`; none, or an id the org doesn't have, reads "No department". One owner, `flowlib.department`: a library flow's is the library's, changed by PR to the factory, and a project's patch or copy can't move it (`sdlc check` warns on one that tries); a project's own flow states it in its file. No editor setting in this task: the editor still publishes without a flow run (Open Questions) |
| What Detach is called | By what the project loses (`flowlib.detach_words`): an attached library flow "Detach…"; a changed or copied action flow "Drop changes…" (back to the library's); a project's own flow "Delete…" (gone from that project) |
| Turning a flow off | Not added; schedules pause as today, detach removes |
| Calling a flow | A step: `{"id": "land", "block": "factory:flow", "flow": "land-change"}`. Its steps run **inside the caller's run** (same worktree, branch, budget, run log), not as a second run |
| Why not a child run | A child run needs a second worktree on the same branch, a way to wake the caller after days at a decision, and a second run on an exclusive task. Expansion needs none, works in a session and the engine alike, and changes no workflow code |
| Which definition a call runs | The project's flow of that id, else the library's (so a project that changed the called flow gets its change, and a library flow can be called without attaching it) |
| The picture | One component (`ui.flowchart`) for the flow page, the run page (with each step's state) and the library; `ui.flowline` is its one-line form on a card. HTML and CSS only: the Desk's CSP allows no inline style and the page works without scripts |
| Dozens of flows | Cards in collapsible department sections, three across on a desk and one on a phone, each with its shape, size and what it calls; chips and the filter box narrow them |

### Data flow

```
/flows ── ops.flows_view ── schedules.read_committed (root, ref; problem) ── flow.at_ref ── flowsteps.project_flows ── flowlib.read ── flowlib.catalogue
Attach ▸ /confirm (actions.plan) ▸ POST /act/act ▸ FlowWorkflow flow-apply ▸ `factory flows step` (flowsteps.apply_step)
        ▸ flow.publish_once ▸ PR ▸ you merge ▸ next fetch ▸ /flows shows it
```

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
- No shipped flow is split to call another in this task (Open Questions): the first users are the flows a project
  composes in the editor, and the contract tests' fixtures.

### The flow picture

```
 ○ Starts by hand
 │            DESIGN
 ▼
 ┌─ ○ 1 Start            script                         (● agent  ■ script  ◆ you decide  ⧉ flow  ▲ production)
 │  ▼
 │  ● 2 Design           agent · sonnet
 ▲  ▼
 └─ ◆ 3 Approve          you decide · ↩ changes: 2 Design · ✕ rejected: end
    ▼
    ⧉ 4 Land             flow: Land a change · 3 steps  ▸ open: the called flow drawn inside
    ▼
 ○ Done
```

A loop back is a rail in the left gutter from the step to its target, and always also words on the node (never the
line or a colour alone). More than three crossing loops, or more than 80 rows, draw words only.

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

The other changes, each a small edit at a named function:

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
# plugins/factory/sfactory/flowgraph.py
"""The picture of a flow, as data: which nodes, in what nesting, and which loops back in which lane. No HTML (ui.html
draws it) and no I/O. Standard library only."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

LANES = 3  # loop rails side by side; a fourth crossing loop is said in words only
ROWS = 80  # the most rows the stylesheet can place a rail over


@dataclass(frozen=True)
class Node:
    id: str  # the expanded step id; a call's is its call step's, a parallel group's its group's
    kind: str  # agent, script, human, production, flow, parallel, stage
    title: str
    number: int = 0
    flow: str = ""  # for a call: the flow it runs
    inside: tuple["Node", ...] = ()  # a call's or a group's nodes
    exits: tuple[tuple[str, str], ...] = ()  # (outcome, "end" or a step id) that does not just go on


@dataclass(frozen=True)
class Rail:
    lane: int  # 0 is nearest the nodes
    top: int  # first row, from 1
    span: int  # rows covered, top and bottom included
    label: str


def nodes(entries: Sequence[Mapping[str, Any]], stages: Sequence[tuple[str, Sequence[str]]],
          title_of: Callable[[str], str]) -> tuple[Node, ...]:
    """The flow's top level: a `stage` node before each named stage, then its steps, a call's steps nested under
    one `flow` node (recursively) and a parallel group's under one `parallel` node. `title_of` names a called flow."""
    starts = {ids[0]: name for name, ids in stages if ids and name}
    number = {e["id"]: n for n, e in enumerate(entries, 1)}

    def leaf(e: Mapping[str, Any]) -> Node:
        exits = tuple((o, t) for o, t in (e.get("exits") or {}).items() if t != "next")
        on_fail = e.get("on_fail")
        if isinstance(on_fail, dict):
            exits += (("failure", on_fail["back_to"]),)
        return Node(e["id"], e.get("face", e["kind"]).replace("gate", "human"), e["name"], number[e["id"]], exits=exits)

    def group(items: Sequence[Mapping[str, Any]], depth: int) -> tuple[Node, ...]:
        out: list[Node] = []
        i = 0
        while i < len(items):
            e = items[i]
            head = e.get("group") or e["id"]  # a stage that opens with a parallel group is named by the group
            if depth == 0 and head in starts:
                out.append(Node("stage-" + head, "stage", starts.pop(head)))
            if len(e["calls"]) > depth:
                call_id, flow_id = e["calls"][depth]
                j = i
                while j < len(items) and len(items[j]["calls"]) > depth and items[j]["calls"][depth][0] == call_id:
                    j += 1
                out.append(Node(call_id, "flow", title_of(flow_id), flow=flow_id, inside=group(items[i:j], depth + 1)))
                i = j
            elif e.get("group"):
                j = i
                while j < len(items) and items[j].get("group") == e["group"]:
                    j += 1
                out.append(Node(e["group"], "parallel", "At the same time", inside=tuple(leaf(x) for x in items[i:j])))
                i = j
            else:
                out.append(leaf(e))
                i += 1
        return tuple(out)

    return group(entries, 0)


LIVE = ("waiting", "running", "failed")  # a call holding one of these is unfolded on a run page


def call_state(states: Sequence[str]) -> str:
    """A call node's state from its steps' (each "" when never run): the first live one by LIVE's order, "done"
    when every step is done or skipped, else "" (no mark). The run page opens the call when the answer is live."""
    if live := next((s for s in LIVE if s in states), ""):
        return live
    return "done" if states and all(s in ("done", "skipped") for s in states) else ""


def _holds(node: Node, step: str) -> bool:
    return node.id == step or any(_holds(n, step) for n in node.inside)


def rails(level: Sequence[Node], words: Mapping[str, str]) -> tuple[Rail, ...]:
    """The loops back among the nodes of one level: from the row holding the step to the earlier row holding its
    target, longest outermost. `words`: an outcome as a person reads it."""
    if len(level) > ROWS:
        return ()
    found: list[tuple[int, int, str]] = []
    for row, node in enumerate(level, 1):
        inner = [node, *node.inside] if node.kind == "parallel" else [node]
        for n in inner:
            for outcome, target in n.exits:
                up = next((r for r, other in enumerate(level[:row], 1) if _holds(other, target)), 0)
                if up and up < row:
                    found.append((up, row, words.get(outcome, outcome)))
    lanes: list[list[tuple[int, int]]] = [[] for _ in range(LANES)]
    out = []
    for top, bottom, label in sorted(dict.fromkeys(found), key=lambda f: (f[1] - f[0], f[0])):
        for lane, taken in enumerate(lanes):
            if all(bottom < a or top > b for a, b in taken):
                taken.append((top, bottom))
                out.append(Rail(lane, top, bottom - top + 1, label))
                break
    return tuple(out)
```

```python
# plugins/factory/sfactory/ui/html.py  (new components; add `from .. import flowgraph` to the imports)
NODE_WORDS = {"agent": "Agent", "script": "Script", "human": "You decide", "production": "Touches production",
              "flow": "Flow"}
# a shape per kind, told apart without colour: circle, square, diamond, triangle, doubled square
NODE_SHAPES = {
    "agent": '<circle cx="8" cy="8" r="6"/>',
    "script": '<rect x="2.5" y="2.5" width="11" height="11"/>',
    "human": '<path d="M8 1.5 14.5 8 8 14.5 1.5 8Z"/>',
    "production": '<path d="M8 2 14.5 13.5h-13Z"/>',
    "flow": '<rect x="1.5" y="1.5" width="9" height="9"/><rect x="5.5" y="5.5" width="9" height="9"/>',
}


# how many of a kind, in words (flowline's text): (one, many)
NODE_COUNTS = {"agent": ("agent step", "agent steps"), "script": ("script step", "script steps"),
               "human": ("decision", "decisions"), "production": ("step touching production", "steps touching production"),
               "flow": ("called flow", "called flows")}
END_SHAPE = '<circle cx="8" cy="8" r="4"/>'  # start and done: a small filled dot, no kind's shape


def node_shape(kind: str) -> str:
    return (f'<svg class="shape shape-{e(kind)}" viewBox="0 0 16 16" aria-hidden="true">'
            f'{NODE_SHAPES.get(kind, NODE_SHAPES["script"])}</svg>')


def flow_key() -> str:
    """The shapes' key, once per page above the first flowline or flowchart: each shape with its word, so a sighted
    reader decodes a card without a tooltip."""
    items = "".join(f'<li>{node_shape(k)} {e(w)}</li>' for k, w in NODE_WORDS.items())
    return f'<ul class="flow-key" aria-label="Kinds of step">{items}</ul>'


@dataclass(frozen=True)
class NodeFace:
    """What a page says on a node; the shape, the kind's word and the connectors are the component's."""
    href: str = ""  # "" for a node that opens nothing
    sub: str = ""  # HTML: the model, the commands
    notes: Sequence[str] = ()  # HTML: branches in words, what it makes, cost
    state: str = ""  # a status key on a run page
    word: str = ""  # the state's word
    open: bool = False  # a call node: show its steps unfolded (the run page opens a call holding live state)


def flowchart(level: Sequence[flowgraph.Node], face_of: Callable[[flowgraph.Node], NodeFace],
              words: Mapping[str, str], start: str, end: str = "Done", label: str = "Steps",
              stage_of: Callable[[flowgraph.Node], str] | None = None) -> str:
    """A flow drawn top to bottom: start, the nodes on one spine, the loops back as rails on the left, end."""
    dot = f'<svg class="shape shape-end" viewBox="0 0 16 16" aria-hidden="true">{END_SHAPE}</svg>'
    return (f'<div class="flowchart"><p class="fc-end">{dot} {e(start)}</p>'
            f'{_fc_level(level, face_of, words, label, stage_of)}'
            f'<p class="fc-end">{dot} {e(end)}</p></div>')


def _fc_level(level: Sequence[flowgraph.Node], face_of: Callable[[flowgraph.Node], NodeFace],
              words: Mapping[str, str], label: str,
              stage_of: Callable[[flowgraph.Node], str] | None) -> str:
    rows = "".join(f'<li class="fc-row r{n}">{_fc_node(node, face_of, words, stage_of)}</li>'
                   for n, node in enumerate(level, 1))
    rails = "".join(f'<li class="fc-rail l{r.lane} r{r.top} s{r.span}" aria-hidden="true" title="{e(r.label)}"></li>'
                    for r in flowgraph.rails(level, words))
    return f'<ol class="fc" aria-label="{e(label)}">{rows}{rails}</ol>'


def _fc_node(node: flowgraph.Node, face_of: Callable[[flowgraph.Node], NodeFace], words: Mapping[str, str],
             stage_of: Callable[[flowgraph.Node], str] | None) -> str:
    if node.kind == "stage":
        head = stage_of(node) if stage_of else ""
        return head or f'<h3 class="fc-stage">{e(node.title)}</h3>'
    if node.kind == "parallel":
        branches = "".join(f'<li>{_fc_node(n, face_of, words, stage_of)}</li>' for n in node.inside)
        return f'<p class="note">{e(node.title)}</p><ul class="fc-par">{branches}</ul>'
    face = face_of(node)
    state = f' <span class="fc-state">{mark(face.state, face.word or None)}</span>' if face.state else ""
    notes = "".join(f'<span class="fc-note">{n}</span>' for n in face.notes)
    number = f'<span class="n">{node.number}</span> ' if node.number else ""
    body = (f'{node_shape(node.kind)}<span class="fc-text">{number}<strong>{e(node.title)}</strong>'
            f'<span class="fc-kind">{e(NODE_WORDS.get(node.kind, node.kind))}{" · " + face.sub if face.sub else ""}'
            f'</span>{notes}{state}</span>')
    box = (f'<a class="block fc-node kind-{e(node.kind)}" data-state="{e(face.state)}" href="{e(face.href)}">{body}</a>'
           if face.href else f'<div class="fc-node kind-{e(node.kind)}" data-state="{e(face.state)}">{body}</div>')
    if node.kind != "flow":
        return box
    count = len(node.inside)
    return (f'{box}<details class="fc-call"{" open" if face.open else ""}>'
            f'<summary>Show its {count} step{"" if count == 1 else "s"}</summary>'
            f'{_fc_level(node.inside, face_of, words, node.title, stage_of)}</details>')


def flowline(kinds: Sequence[str]) -> str:
    """A flow's shape in one line: its nodes' shapes joined, with the count of each in words for a reader of text."""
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


# appended to CSS (sizes and colours are the tokens'; the row classes are generated once)
FLOW_CSS = """
ul.flow-cards{list-style:none;padding:0;margin:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));
gap:var(--space-m)}
.flow-card{display:flex;flex-direction:column;gap:var(--space-xs);padding:var(--space-m);border:1px solid var(--border);
border-radius:var(--radius);background:var(--card);position:relative;min-width:0}
.flow-card[hidden]{display:none}
.flow-card:hover,.flow-card:focus-within{border-color:var(--ink)}
.flow-card-title{font-family:var(--serif);font-size:var(--size-finding);min-height:var(--tap);display:flex;align-items:center}
.flow-card-title::after{content:"";position:absolute;inset:0}
.flow-card-line{font-size:var(--size-note);color:var(--muted)}
.flowline{display:flex;flex-wrap:wrap;align-items:center;margin:var(--space-xs) 0}
.fl-node{display:inline-flex;align-items:center}
.fl-node+.fl-node::before{content:"";width:var(--space-s);border-top:1px solid var(--muted)}
svg.shape{width:14px;height:14px;flex:none;fill:none;stroke:var(--fg);stroke-width:1.5}
svg.shape-agent{stroke:var(--ink)}svg.shape-human{stroke:var(--warn)}svg.shape-production{stroke:var(--danger)}
svg.shape-end{fill:var(--muted);stroke:none}
ul.flow-key{list-style:none;padding:0;margin:0 0 var(--space-m);display:flex;flex-wrap:wrap;gap:var(--space-s) var(--space-m);
font-size:var(--size-note);color:var(--muted)}
ul.flow-key>li{display:inline-flex;align-items:center;gap:var(--space-xs)}
ol.fc{list-style:none;padding:0;margin:0;display:grid;grid-template-columns:repeat(3,12px) minmax(0,1fr)}
.fc-row{grid-column:4;position:relative;padding-top:var(--space-l);min-width:0;max-width:640px}
.fc-row::before{content:"";position:absolute;top:0;left:21px;height:var(--space-l);border-left:1px solid var(--muted)}
.fc-row::after{content:"";position:absolute;top:calc(var(--space-l) - 6px);left:18px;border:4px solid transparent;
border-bottom:0;border-top:6px solid var(--muted)}
.fc-rail{border:1px solid var(--muted);border-right:0;border-radius:var(--radius) 0 0 var(--radius);position:relative;
margin:calc(var(--space-l) + var(--space-m)) 0 var(--space-m);pointer-events:none}
.fc-rail::after{content:"";position:absolute;top:-4px;right:0;border:4px solid transparent;border-right:0;
border-left:6px solid var(--muted)}
.fc-rail.l0{grid-column:3/4}.fc-rail.l1{grid-column:2/4}.fc-rail.l2{grid-column:1/4}
.fc-node{display:flex;gap:var(--space-s);align-items:flex-start;min-height:var(--tap);padding:var(--space-s) var(--space-m);
border:1px solid var(--border);border-radius:var(--radius);background:var(--card);color:var(--fg);text-decoration:none}
a.fc-node:hover,a.fc-node:focus-visible{border-color:var(--ink);background:var(--track)}
.fc-node>svg.shape{margin-top:3px}
.fc-node.kind-human{border-style:dashed;border-color:var(--warn)}
.fc-node.kind-production{border-color:var(--danger)}
.fc-node.kind-flow{border-width:3px;border-style:double;border-color:var(--fg)}
.fc-node[data-state="running"]{border-width:2px;border-style:solid;border-color:var(--ink)}
.fc-text{display:flex;flex-direction:column;gap:2px;min-width:0;overflow-wrap:anywhere}
.fc-kind,.fc-note{font-size:var(--size-note);color:var(--muted)}
.fc-stage{font-size:var(--size-label);text-transform:uppercase;letter-spacing:.05em;color:var(--muted);margin:0}
.fc-end{display:flex;align-items:center;gap:var(--space-s);margin:0;padding-left:50px;font-size:var(--size-note);
color:var(--muted)}
.fc-call{margin-left:var(--space-l)}
.fc-call>summary{cursor:pointer;min-height:var(--tap);display:flex;align-items:center;color:var(--ink)}
ul.fc-par{list-style:none;padding:0;margin:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));
gap:var(--space-s)}
@media (max-width:640px){ol.fc{grid-template-columns:repeat(3,7px) minmax(0,1fr)}.fc-row::before{left:21px}
.fc-end{padding-left:35px}.fc-call{margin-left:var(--space-s)}}
""" + "".join(f".fc>.r{n}{{grid-row-start:{n}}}.fc>.s{n}{{grid-row-end:span {n}}}" for n in range(1, flowgraph.ROWS + 1))
CSS += FLOW_CSS
```

On the pages:

- **Flow page** (`pages.flow_page`): `ui.flow_key()` above the picture; the `section.stage` / `.blocks` grid and the `.blocks` / `a.block` rules in
  `pages.py`'s stylesheet (all but `.add-tile`) are deleted; the body is `ui.flowchart(flowgraph.nodes(view.plan,
  view.stages, title_of), face, OUTCOME_WORDS, start)`. `face(node)` gives: `href="#step-<id>"` (the panel, as
  today; for a call node `flow_url(project, node.flow)`); `sub` = the model, "your conversation", the commands or who
  asks, as `flow_page` works out today; `notes` = the branches in words ("↩ changes: 2 Design", "✕ rejected: ends the
  run"), `makes_words`, the cost and its share bar, "change open" and the draft mark; `stage_of(node)` returns
  `stage_head` plus the stage's "+ Add a step" link when the form token is there, and `""` otherwise.
- A panel of a called step shows its sentence, access, spend, output and runs, and in place of Settings, Checks, Inputs
  and Place: `Part of <called flow>` with a link "Open it to change this step".
- **Run page**: above the Steps table, the same `flowchart` with each node's `state`/`word` from its latest attempt,
  one word per state: `ok` → `done` "Done", a decided human step → its answer ("Approved", "Changes asked",
  "Rejected"), `failed` "Failed", `skipped` "Skipped", open → `running` "Running", open human step → `waiting`
  "Waiting for you", never run → no mark; the attempts when more than one. A call node shows the state of the steps
  inside it, `flowgraph.call_state` (the one rule): "Waiting for you" or "Running" when one inside is, "Failed" when
  one failed, "Done" when all ran, else no mark; its `open` is set when that state is in `flowgraph.LIVE`, so live
  state is never folded away. `href`
  is empty. When a step id in the run's log is missing from today's plan (the flow has changed since), one note above
  the picture says "The flow has changed since this run: the picture is today's; the table lists every step it ran",
  and the table keeps every run row.
- The run page has no key: every node carries its kind's word.
- **Add a step** (`ops.step_choices`): one more group, "Flows", one `Choice(f"flow:{id}", name, "flow", description)`
  per flow the project could call (its own and the library's) that `callflow.expand` accepts as a call here; the draft
  `insert` turns `flow:<id>` into `{"id": _new_id(view, ref), "block": "factory:flow", "flow": id}`.
- `FlowView` gains `calls: dict[str, str]` (called flow id → its name); `title_of` is
  `view.calls.get(id, id)`. `flow_view` takes `stages` from `sdlc.stages(sdlc.process_steps(project, process,
  project.processes[process])["steps"])`, and the editor's `_edit_ops` groups from the raw process (a call is one step).

```python
# plugins/factory/sfactory/flowlib.py
"""Flows across projects (docs/factory-sdlc.md, "The library"): the factory's library, how each project takes each
flow, and the rules for the two changes to that: attach a library flow (a one-line reference in the project) and
detach a flow. The model only, pure: it takes a loaded project and what flowsteps read for it (bindings, raw files)
and opens no file; the reads, the option lists and the changes are flowsteps.py's. Standard library only."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from . import bindings as bindings_mod
from . import callflow, sdlc

AS_IS, CHANGED, COPY, OWN = "as-is", "changed", "copy", "own"
PREFIX = "factory/flows/"  # the one format of a change's branch: factory/flows/<verb>/<flow id>/<run id>
VERBS = {"flow.attach": "attach", "flow.detach": "detach"}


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


@dataclass(frozen=True)
class ProjectFlows:
    """One project's flows as merged: what the catalogue needs, plain data that outlives the tree it was read from."""
    processes: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    origins: Mapping[str, str] = field(default_factory=dict)  # id -> AS_IS, CHANGED, COPY, OWN
    bases: Mapping[str, str] = field(default_factory=dict)  # a project's flow that extends another -> that one
    kept: Mapping[str, str] = field(default_factory=dict)  # id -> why it can't be detached ("" when it can)
    unmet: Mapping[str, str] = field(default_factory=dict)  # attachable library id -> the setting it still needs, plain
    shapes: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # id -> its own steps' kinds, in order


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


def library() -> dict[str, dict[str, Any]]:
    """Every shipped flow, whole, by id."""
    out = {}
    for flow_id in sorted(sdlc.starters()):
        data = sdlc.shipped(flow_id)
        if data is not None:
            out[flow_id] = data
    return out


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
    """Why the library flow can't be attached to the project, or ""."""
    if flow_id not in sdlc.starters():
        return f"{flow_id} is not in the factory's library"
    if flow_id in sdlc.action_flows():
        return f"every project has {flow_id} already"
    if flow_id in project.processes:
        return f"{project.cfg.project} already has a flow {flow_id}"
    return ""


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
        return f"{dependents[0]} extends it: detach that one first"
    callers = sorted(pid for pid, data in project.processes.items()
                     if pid != flow_id and flow_id in callflow.calls(data))
    if callers and flow_id not in sdlc.starters():  # nothing else by that id: the caller would break
        return f"{callers[0]} calls it: take that step out first"
    for action, table in sorted(bound.by_action.items()):
        if flow_id in table.values():
            return f"{bindings_mod.FILE} starts it for {action}: bind another flow there first"
    return ""


EVERYWHERE = "every project has this flow: it can't be detached"


def change_words(verb: str, how: str, everywhere: bool) -> str:
    """The pending change in a notice, by what the project gains or loses ("Attach", "Detach", "Drop the changes
    to", "Delete"): the same choice as detach_words, so the notice says what the button said."""
    if verb == "attach":
        return "Attach"
    return {"Delete…": "Delete", "Drop changes…": "Drop the changes to"}.get(detach_words(how, everywhere)[0], "Detach")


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
         raws: Mapping[str, Mapping[str, Any] | None]) -> ProjectFlows:
    """A project's flows for the catalogue, from what flowsteps.project_flows read: the loaded project, its bindings
    (or why they can't be read) and each flow file as written. Pure."""
    unread = bound if isinstance(bound, str) else ""
    table = bound if not isinstance(bound, str) else bindings_mod.Bindings()
    return ProjectFlows(
        processes=dict(project.processes),
        origins={pid: origin(project, pid, raws.get(pid)) for pid in project.processes},
        bases={pid: base for pid, base in project.patched.items() if pid not in project.factory_flows},
        kept={pid: unread or detach_problem(project, table, pid) for pid in project.processes},
        unmet={fid: why for fid, data in library().items()
               if not attach_problem(project, fid) and (why := unmet(project, fid, data))},
        shapes={pid: shape(data, project.blocks, project.catalog) for pid, data in project.processes.items()})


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


def catalogue(projects: Mapping[str, ProjectFlows], known: frozenset[str]) -> tuple[Entry, ...]:
    """Every flow once: each library flow with the projects that have it (attached or not), then each project's own.
    A flow is `(home, id)`: two projects' own flows may share an id and are two entries with their own callers."""
    shipped, everywhere = library(), sdlc.action_flows()
    catalog = sdlc.load_catalog()
    blocks = sdlc.factory_blocks(catalog)
    out = [_entry(fid, "", data,
                  [Use(p, f.origins[fid], f.kept.get(fid, ""), detach_words(f.origins[fid], fid in everywhere))
                   for p, f in sorted(projects.items()) if fid in f.origins],
                  known, tuple(("", c) for c in callflow.calls(data)),
                  everywhere=fid in everywhere,
                  unmet=tuple((p, f.unmet[fid]) for p, f in sorted(projects.items()) if fid in f.unmet),
                  shape=shape(data, blocks, catalog))
           for fid, data in shipped.items()]
    for project, found in sorted(projects.items()):
        for fid, data in sorted(found.processes.items()):
            if fid not in shipped:
                out.append(_entry(fid, project, data,
                                  [Use(project, OWN, found.kept.get(fid, ""), detach_words(OWN, False))],
                                  known, tuple(_resolve(project, c, projects) for c in callflow.calls(data)),
                                  based_on=found.bases.get(fid, "").removeprefix("factory:"),
                                  shape=found.shapes.get(fid, ())))
    callers: dict[tuple[str, str], set[str]] = {}
    for entry in out:
        for target in entry.calls:
            callers.setdefault(target, set()).add(entry.name)
    return tuple(dataclasses.replace(x, called_by=tuple(sorted(callers.get((x.home, x.id), ())))) for x in out)
```

```python
# plugins/factory/sfactory/flowsteps.py
"""The factory:flow-apply block (`factory flows step`): the run's attach or detach as one PR. The rules are
flowlib's; this writes only inside the temporary tree flow.publish_once gives it, and the run's result file."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from pathlib import Path

from . import bindings as bindings_mod
from . import config as config_mod
from . import engine, flow, flowlib, runlog, sdlc
from .flowlib import attach_problem, detach_problem


def project_flows(project: sdlc.Project) -> flowlib.ProjectFlows:
    """The reads flowlib.read needs (bindings, each flow file as written), then its pure answer."""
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
    return flowlib.read(project, bound, raws)


def attachable(cfg: config_mod.Config) -> tuple[tuple[str, str], ...]:
    """(id, label) of every library flow the project can take (targets' `attachable_flows`). A label stays short (it
    is a <select> option on a phone): one that would still need a setting says so; the flow's page names it."""
    project = sdlc.load(cfg)
    out = []
    for fid, data in flowlib.library().items():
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


def apply_step(env: Mapping[str, str], cwd: Path, gh: str = "gh") -> str:
    """The factory:flow-apply block: the run's action (FACTORY_DATA_ACTION) on the flow FACTORY_DATA_FLOW_ID, as one
    PR. Safe to run twice: the branch is the run's, and a PR already opened for it is the answer."""
    run = runlog.get(env.get("FACTORY_RUN", "")) if env.get("FACTORY_RUN") else None
    if run is None:
        raise flow.FlowError("a flow step runs inside a flow run (no FACTORY_RUN)")
    action, flow_id = env.get("FACTORY_DATA_ACTION", ""), env.get("FACTORY_DATA_FLOW_ID", "").strip()
    if action not in flowlib.VERBS or not sdlc.ID.fullmatch(flow_id):
        raise flow.FlowError(f"needs flow.attach or flow.detach and a flow id, not `{action}` `{flow_id}`")
    cfg = config_mod.load(engine.checkout_of(run.project, cwd), run.project)
    verb = flowlib.VERBS[action]
    change = attach_change(flow_id) if verb == "attach" else detach_change(flow_id)
    made = flow.publish_once(cfg, flowlib.branch(verb, flow_id, run.id), change, gh=gh)
    said = f"Opened the PR to {verb} {flow_id}: it applies once merged"
    if result := os.environ.get("FACTORY_RESULT"):
        Path(result).write_text(json.dumps({"summary": said, "links": [{"label": "PR", "url": made["url"]}]}))
    return f"{said}\n{made['url']}"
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
    and what a killed try left behind (its worktree, its local branch) is cleared first."""
    found = subprocess.run([gh, "pr", "list", "--head", branch, "--state", "all", "--json", "url,title", "--limit", "1"],
                           cwd=cfg.root, capture_output=True, text=True)
    if found.returncode:
        raise FlowError(f"GitHub could not be read: {(found.stderr or found.stdout).strip()[-300:]}")
    if rows := json.loads(found.stdout or "[]"):
        return {"url": rows[0]["url"], "branch": branch, "title": rows[0]["title"]}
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
def _flow_list(of: str) -> Callable[[Config, str], tuple[tuple[str, str], ...]]:
    def options(cfg: Config, subject: str) -> tuple[tuple[str, str], ...]:
        from . import bindings, flowsteps, sdlc

        try:
            return flowsteps.attachable(cfg) if of == "attachable_flows" else flowsteps.detachable(cfg)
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
)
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
inputs = [{ name = "flow_id", label = "Flow", type = "choice", of = "attachable_flows", required = true }]

[actions."flow.detach"]
name = "Detach a flow"
does = "removes a flow's file from the project, as a PR you merge"
on = "project"
flow = "flow-apply"
inputs = [{ name = "flow_id", label = "Flow", type = "choice", of = "detachable_flows", required = true }]
```

```json
// plugins/factory/sdlc/flows/flow-apply.json  (the file itself holds no comment)
{
  "name": "Attach or detach a flow",
  "description": "The factory's default for attaching or detaching a project's flow: one step that opens the PR. A project that wants a review first binds a flow of its own.",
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
does = "Attaches a library flow to the project or detaches one, as a pull request."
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
    found, roots, unreadable = {}, {}, []
    for entry in settings.repos:
        repo = schedules.read_committed(Path(entry))
        if repo.problem is not None:
            unreadable.append(f"{factory_identity.label(repo.project) if repo.project else Path(entry).name}: "
                              f"{repo.problem.what}")
            continue
        try:
            with factory_flow.at_ref(repo.root, repo.ref) as project:
                found[repo.project] = factory_flowsteps.project_flows(project)
        except Exception as e:  # noqa: BLE001 — the factory's own words, shown on the page
            unreadable.append(f"{factory_identity.label(repo.project)}: its flows can't be listed ({str(e)[:200]})")
            continue
        roots[repo.project] = str(repo.root)
    return FlowsView(factory_flowlib.catalogue(found, known), tuple(sorted(found)), roots, departments,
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
from engine.desk.pages import (OUTCOME_WORDS, Col, anchor, confirm_button, cron_words, e, empty, facts, flow_url,
                               hidden, layout, lede, link, mark, part, plural, project_label, table)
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
            said = f"{words} {x.name if x else fid} in {project_label(project)}: applies once merged."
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
                            f"Starts {e(starts_words(x))} · {plural(len(x.shape), 'step')}", *composed])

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


def flow_entry_page(settings: EngineSettings, view: ops.FlowsView, entry: flowlib.Entry, plan: ops.EntryPlan,
                    schedules: list[ops.FlowSchedule], github: dict[str, RepoGitHub], args: dict[str, str],
                    form: str) -> str:
    here = entry_url(entry)
    names = dict(view.departments)
    paused = {(s.project_id, s.process) for s in schedules if s.schedule.paused}
    rows = []
    for use in entry.uses:
        if use.kept == flowlib.EVERYWHERE:
            act = ""  # said once under the table
        elif use.kept:
            act = f'<span class="note">{e(use.kept)}</span>'
        elif form:
            act = confirm_button("act", {"project": use.project, "act": "flow.detach", "in.flow_id": entry.id,
                                         "back": here}, use.remove[0], quiet=True)  # Detach… · Drop changes… · Delete…
        else:
            act = ""
        state = f' {mark("paused")}' if (use.project, entry.id) in paused else ""
        rows.append([link("/projects#" + anchor(use.project), project_label(use.project)), e(HOW[use.how]) + state,
                     link(flow_url(use.project, entry.id), "Open and edit"), act])
    used = {u.project for u in entry.uses}
    free = [p for p in view.projects if p not in used]
    body = notices(args, open_changes(view, github, entry.id))
    body += lede(e(f"{entry.description} " if entry.description else "")
                 + e(f"Used by {len(entry.uses)} of {plural(len(view.projects), 'project')}."))
    body += facts([("Department", e(names.get(entry.department, NONE))), ("From", from_words(entry)),
                   ("Starts", e(starts_words(entry))),
                   *([("Based on", e(entry.based_on))] if entry.based_on else [])])
    def face(node: flowgraph.Node) -> ui.NodeFace:  # read only: nothing to open; a call names what it runs
        return ui.NodeFace(sub=e(f"flow: {plan.title_of(node.flow)}") if node.flow else "")

    picture = (ui.flowchart(flowgraph.nodes(plan.entries, plan.stages, plan.title_of), face, OUTCOME_WORDS,
                            f"Starts {starts_words(entry)}") if plan.entries
               else f'<p class="note">{e(plan.problem)}</p>')
    body += part("The flow", ui.flow_key() + picture
                 + '<p class="note">Read only here: open it in a project to change a step.</p>')
    body += part("Projects", table([Col("Project"), Col("How"), Col("", phone=False), Col("", phone=False)], rows,
                                   empty_text="No project has it yet."))
    if entry.everywhere:
        body += '<p class="note">Every project has this flow; it can’t be detached, only its changes dropped.</p>'
    if form and free and not entry.home and not entry.everywhere:
        unmet = dict(entry.unmet)
        options = "".join(f'<option value="{e(p)}">{e(project_label(p))}'
                          f'{" (needs a setting first)" if p in unmet else ""}</option>' for p in free)
        fields = hidden({"action": "act", "act": "flow.attach", "in.flow_id": entry.id, "back": here})
        needs = "".join(f'<li>{e(project_label(p))}: {e(why)}</li>' for p, why in entry.unmet if p in free)
        body += part("Attach to a project", f'<form method="get" action="/confirm" class="act">{fields}'
                     f'<label>Project <select name="project">{options}</select></label>'
                     '<button type="submit">Attach…</button></form>'
                     + (f'<p class="note">It can be attached now and runs once the setting is there:</p><ul>{needs}</ul>'
                        if needs else ""))
    elif entry.home:
        body += ('<p class="note">It runs this repo’s own skills, so it stays here. To share a flow, add it to the '
                 'factory’s library by PR.</p>')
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

# engine/engine/desk/server.py  (in Desk.after, first lines of `if action == "act":`)
            p = result.plan
            if p.action.startswith("flow."):
                self.github.forget(ops.repo_root(settings, p.project))
```

## Constraints & Verification

- One owner: attach and detach rules live in `flowlib` (`attach_problem`, `detach_problem`); the pages, choice lists and
  the step call them. The library's list is `sdlc.starters()`. The branch format is `flowlib.branch` / `flowlib.pending`.
- `flowlib` is pure (it opens no file); `flowsteps` does its reads and writes only inside the tree `publish_once` gives it.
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
- No inline `style` attribute (the CSP refuses it); no script is needed to read or open a flow.
- A kind is a shape and a word, a loop is a rail and words; colour only adds.
- No workflow or activity changes: the plan is computed where it is today, at the run's pinned commit.
- Gate: `factory verify`.

## Testing Approach

Tiers: **unit** = `tests/` (stdlib, a temporary repo, a fake `gh` script); **engine** = `engine/tests/` (reuse
`make_repo`, `add_sdlc`, `Isolated`, `Served`, and the local Temporal setup of `test_backlog_engine.py`). The fake `gh`
for attach and detach is its own: `pr list --head B` answers only the PRs created for branch B of that repo (the
`FAKE_GH` of `test_flow_desk.py` answers every PR it ever created).
Every test is red before its change.

| # | Test | File | Tier | Description |
|---|------|------|------|-------------|
| 1 | Library flows declare an org department | `tests/test_flowlib.py` | unit | every `flowlib.library()` entry's `department` is an id of `org.load()` |
| 2 | Catalogue | same | unit | two synthetic projects: an attached starter appears once with both uses; as-is, changed, copy and own are told apart; action flows list every project; an unattached starter has no uses; two projects' own flows with one id, one called by a third flow of its project, are two entries and only that one lists the caller in `called_by`; `flowlib.read` opens no file (given raws and bindings, the same answer with the project's folder removed) |
| 3 | Attach and detach rules | same | unit | each refusal's words, none holding a backtick: unknown, every project has it, already there, extended by another, bound in actions.toml; an override of an action flow is detachable; `detach_words` for own, changed action flow and attached library flow; `detachable` labels say what is lost; `attachable` labels a flow with an unset need "(needs a setting first)" and no more |
| 4 | Repo changes | same | unit | `attach_change` writes exactly `{"extends": "factory:upgrade"}` and the loaded flow equals `sdlc.shipped("upgrade")`; `detach_change` removes only that file |
| 4a | Branch format | same | unit | `pending(branch("attach", "upgrade", "r1")) == ("attach", "upgrade")`; any other branch, a wrong verb or a bad id is `None` |
| 4b | Change errors | same | unit | `attach_change` raises with the new load or validation error a broken library flow would bring, and leaves no branch; `detach_change` refuses a flow `actions.toml` starts (bound after the preview), naming it |
| 4c | Step errors | same | unit | `factory flows step` without `FACTORY_RUN`, with an action outside `VERBS`, or with a bad flow id exits 1, writes `{"summary": "Not done: …"}` to `FACTORY_RESULT` and makes no branch |
| 4d | Checkout finder | same | unit | `engine.checkout_of`: a cwd that is a repo is returned; from a non-repo cwd the engine.toml repo whose identity matches; no match, or an unreadable engine.toml, raises `LookupError` naming the project |
| 5 | Publish once | same | unit | two calls of `publish_once` on one branch: one `pr create`; a left-over local branch and worktree do not stop the next try; a branch an earlier try pushed with another commit and no PR is replaced, the one PR's branch holds only the intended file, and a third call answers that PR; the fake `gh` failing `pr list` fails it with "GitHub could not be read" before any branch or push; `flowsteps.apply_step` called twice with one fake run (`FACTORY_RUN`) and the per-branch fake `gh`: one `pr create`, the same URL from both, the branch `factory/flows/attach/upgrade/<run id>` |
| 6 | Attach end to end | `engine/tests/test_flows_desk.py` | engine | `actions.act(..., "flow.attach", given={"flow_id": "upgrade"})` for two projects: two PR branches, each with the one file; the run is light and ok |
| 6b | Detach end to end | same | engine | `flow.detach` for an attached library flow and for a project's own flow: one PR per run whose diff removes only that file, its body carrying that origin's `detach_words` loss |
| 6c | Faces start runs, never write | same | engine | attach and detach posted through the Desk's `/act/act` and through the API: a run-log entry with action `flow.attach` / `flow.detach` for each, and the registered checkout's working tree and HEAD unchanged when the handler returns |
| 6d | CLI | same | engine | `engine act --project <id> --action flow.attach --input flow_id=upgrade` (through `engine.cli` `parser` / `COMMANDS`, as `test_backlog_engine.py` does) starts a run whose data holds `flow_id=upgrade` |
| 6e | A failing step | same | engine | an attach whose library flow is already in the project by the time the step runs: the run fails and its summary reads "Not done: …" with the reason |
| 7 | Refused preview | same | engine | `actions.plan` with a flow already there: `refused` names the choices and nothing starts; with an `actions.toml` that can't be read, `refused` carries its error (the choice list's `TargetError`) and nothing starts |
| 8 | Flows page | same | engine | every department section, chips filter by project and department, an unreadable repo named, an open `factory/flows/attach/…` PR shown as open; from a fixture of 2 projects, the shipped action flows, one attached starter and one own flow, the lede's counts and each chip's count, each expected number written as its sum in the test from `len(sdlc.action_flows())` and `len(sdlc.starters())` and the fixture's own flows (so a new library flow does not break it), with and without a project filter; a filter matching nothing shows "No flow matches." with "Show all"; the "New flow…" form goes to `/setup` with one option per readable project, and is absent without a form token; an own flow whose `department` the org lacks shows once, under "No department", and is counted there on the card |
| 8a | Catalogue fault stays on the page | same | engine | with `flowlib.read` made to raise for one repo: `/flows` names it as unlisted and lists the others, and `schedules.read_committed` of that repo has no `problem` |
| 9 | Entry page | same | engine | `/flows/one` with an unknown id or home is a 404 naming "no such flow"; `entry_plan` on a repo that can't be read shows "Its steps can't be drawn: …" and the rest of the page; with an unreadable `actions.toml` every row's action cell shows the bindings error, no button; Attach lists only projects without it and names an unmet setting under the form; an own flow has no attach form and says why; its button reads "Delete…", a changed action flow's "Drop changes…", an attached library flow's "Detach…", and the `/confirm` page each button opens shows the choice with the same loss words; an action flow says once that it can't be detached, not on every row; after an attach, one notice, by the flow's name; an open detach PR of an own flow reads "Delete <its name> in <project>"; a starter attached to no project still shows its steps drawn (`entry_plan`) with the shapes' key |
| 10 | Department is read, not set | same | engine | a project's own flow whose file states `department` shows it in the flow page's facts and on `/flows`; no flow page offers a department field; `sdlc check` of a project whose patch of `upgrade` sets `department` warns once, naming the library's |
| 10a | One department per flow | `tests/test_flowlib.py` | unit | a project whose copy of `upgrade` says another department: `flowlib.department` and the catalogue entry both give the library's (the card reads the same function: test 11) |
| 11 | Project card | `engine/tests/test_flows_desk.py` | engine | with 20 flows the Flows fact has no flow names, only the count and one link per department, and each link's count equals the rows `/flows` shows for it; with `ScheduleView`s built on fixed `next_run` datetimes, the paused one is named, the soonest is shown next and the other two are folded as "2 more on a schedule"; a project with no flows reads "none yet" |
| 12 | API | same | engine | `GET /api/v1/flows`: the fixture's attached starter comes back with its two projects and their `how` (as-is, changed), and an unreadable repo is listed under `unreadable` |
| 13 | Links | `engine/tests/test_desk_links.py` | engine | unchanged, must pass: the new nav item opens its own page |
| 14 | Expansion | `tests/test_callflow.py` | unit | a caller of a three-step flow with a decision, an `on_fail` and a later step whose input is `{"decision": …}`: the ids in order with `call.` prefixes, references rewritten, a reference to the call step points at its first step, stages the caller's, a two-deep call, `Origin` for each; `sdlc.validate_process` of the caller has no problems (the expanded `inputs.decision` passes `is_step_ref`) |
| 15 | Call rules | same | unit | each refusal's words and no steps from it: unknown flow, self and mutual recursion, one deeper than `call_depth`, a target the called flow doesn't take, `when` on both, an unknown key, a call in a parallel group; `requires` reaches every called step so a deploy inside passes `gate_problems`; an authored dotted id (as a step id and as a `decision` input) is refused; a factory:flow step without `flow` is refused; a repo block declaring `kind = "flow"` is refused at load |
| 16 | A run through a call | same | unit | with `flow.advance` on a temporary repo: the run walks the called steps, `changes` at the called decision goes back inside it, `rejected` ends the run, `needs_checkout` and `has_agents` see the called agent steps; a lost trust is keyed by the called flow; the plan offers no trust streak (0) on a called decision |
| 16a | A call in the engine | `engine/tests/test_flows_desk.py` | engine | with the local Temporal setup of `test_backlog_engine.py`: a flow whose step calls a two-step flow holding a decision runs as one run; the run log holds `call.`-prefixed step ids in order, the called decision waits and resumes (`approved`) inside the same run, and in a second run `rejected` at it ends the run; no other run is started |
| 17 | Shipped flows unchanged | same | unit | for every library flow, `expand` gives its own steps and no problems |
| 18 | Layout | `tests/test_flowgraph.py` | unit | nodes of a hand-written plan: stage nodes, a nested call, a parallel group; rails for two nested and one disjoint loop get lanes 0, 1, 0 worked out by hand; a fourth crossing loop and a level over 80 rows get none; `call_state`: one failed among done gives "failed", waiting beats running and failed, all done or skipped gives "done", none run or an empty call gives "" |
| 19 | Components | `tests/test_design_system.py` | unit | `flowchart` and `flowline` give each kind its word and shape, a loop both a rail and words, no `style=` attribute; start and done use the end dot, no kind's shape; `flow_key` lists every kind with its word; `flowline`'s label counts in plurals ("1 decision", "2 agent steps"); a call node with `open` renders `<details open>`; the stylesheet parses (`rules`) |
| 19a | One face per step | `tests/test_flowlib.py` | unit | a flow with a `deploy` step aimed at production and one aimed at staging: `flowlib.shape` and `flow.plan`'s `face` agree step by step (production, then the block's kind) |
| 20 | Pages draw the flow | `engine/tests/test_flows_desk.py` | engine | a flow page of a caller shows the start, every step, the call node with its steps inside and no settings form on a called step; a waiting run's page marks the steps done, the decided one by its answer, waiting and unmarked; a run waiting at a step inside a call shows that call unfolded and marked "Waiting for you"; a run whose log names a step today's plan lacks shows the "has changed since" note; Add a step offers "Flows", without the flow itself and without a flow that doesn't take the caller's target, and inserting one publishes the call step |
| 21 | Dozens | same | engine | 40 flows: `/flows` holds 40 cards in department sections, each with its `flowline`, "Calls" and "Called by" on the two that compose; at phone width (`tests/test_design_system.py` parses the stylesheet) `ul.flow-cards` has one column below 600 px (`minmax(280px,1fr)` in a 390 px viewport less the page gutters) and `ol.fc` uses the narrow rail grid |

## Implementation Checklist

1. Create `plugins/factory/sfactory/callflow.py`, `plugins/factory/sdlc/blocks/flow.toml`; add `call_depth` to `plugins/factory/sdlc/catalog.toml`.
2. Add the `flow` kind (refused on any block but factory:flow), `is_step_ref`, `step_face`, `process_steps` and the department warning to `plugins/factory/sfactory/sdlc.py`; move every step-reference check onto `is_step_ref` and every step walker onto the expanded flow.
3. Run `plan` on the expanded flow, take `_entry`'s face from `sdlc.step_face` and key trust by `home` in `plugins/factory/sfactory/flow.py`.
4. Write `tests/test_callflow.py`.
5. Create `plugins/factory/sfactory/flowgraph.py` (layout and `call_state`) and `tests/test_flowgraph.py`; add `flowchart`, `flowline`, `flow_cards`, `flow_key` and their styles to `plugins/factory/sfactory/ui/html.py`.
6. Add `checkout_of` to `plugins/factory/sfactory/engine.py` and move `plugins/factory/sfactory/tasks/steps.py` onto it.
7. Add `publish_once` and `_open_pr(force=…)` to `plugins/factory/sfactory/flow.py`.
8. Write `plugins/factory/sfactory/flowlib.py` (the pure model) and then `plugins/factory/sfactory/flowsteps.py` (the reads, the option lists, the changes and the step).
9. Make `Choice.port` optional and add the two choice lists in `plugins/factory/sfactory/targets.py`; open a choice's port only when it has one in `engine/engine/actions.py`.
10. Add `factory flows step` to `plugins/factory/sfactory/cli.py`.
11. Create `plugins/factory/sdlc/blocks/flow-apply.toml` and `plugins/factory/sdlc/flows/flow-apply.json`.
12. Add the two actions to `plugins/factory/sdlc/catalog.toml`.
13. Add `department` to the ten shipped flows under `plugins/factory/sdlc/`.
14. Write `tests/test_flowlib.py`.
15. Export `flowlib`, `flowsteps`, `callflow` and `flowgraph` in `engine/engine/factory.py`.
16. Add `flows_view`, the departments (the org loaded once per read), `FlowView.department`, `FlowView.calls`, the expanded stages, the "Flows" choices and `entry_plan` to `engine/engine/ops.py`, then the read to `engine/engine/api.py`.
17. Write `engine/engine/desk/flows_pages.py`.
18. Change `engine/engine/desk/pages.py`: the nav, the card's two functions (departments passed in), the flow page drawn with `ui.flow_key` and `ui.flowchart`, the run page's picture with each state's word and `flowgraph.call_state`, the called step's panel; delete the block grid's styles.
19. Add the routes and the GitHub re-read in `engine/engine/desk/server.py`.
20. Write `engine/tests/test_flows_desk.py` and add the page to `tests/test_design_system.py`.
21. Write the library rule, the call step and the port-less choice lists in `docs/factory-sdlc.md`, the Flows row in `docs/designs/desk.md` and D-54 in `docs/BACKLOG.md` (it names, as a dependency, the task that moves draft-publish and `sdlc-init` onto actions).
22. Run `factory verify` and fix what it reports.

## Acceptance Criteria

- [ ] `/flows` lists every library flow and every project's own flow once, grouped by department (`flows_pages.flows_page`).
- [ ] `/flows?department=<id>` and `?project=<id>` narrow the list.
- [ ] From `/flows` a person can open, edit (existing flow page), create (`/setup`), attach and detach a flow.
- [ ] `flow.attach` run for two projects opens two PRs, each adding only `.factory/processes/<id>.json` with `extends`.
- [ ] Attach and detach are flow runs in the run log; no Desk or API handler writes a repo itself.
- [ ] Running the `flow-apply` step twice for one run opens one PR (test 5, through `flowsteps.apply_step`).
- [ ] A project card's Flows fact grows with the number of departments, not the number of flows.
- [ ] A flow has one department everywhere: the card's count for a department equals the rows `/flows` shows for it.
- [ ] Detach says what the project loses: Detach…, Drop changes… or Delete…, on the button and in the confirm page's choice.
- [ ] `GET /api/v1/flows` and `factory engine act --project <id> --action flow.attach --input flow_id=upgrade` work.
- [ ] Every shipped flow declares a department of the org.
- [ ] A `factory:flow` step runs another flow's steps in the same run, in a session (`tests/test_callflow.py`, test 16) and in the engine (`engine/tests/test_flows_desk.py`, test 16a); no file under `engine/engine/workflows/` changes.
- [ ] The flow page and the run page draw the flow with `ui.flowchart`: start, connectors, kind shapes with words, loops back as rails and words, a called flow openable in place, the run's state on each node.
- [ ] `/flows` shows cards with each flow's shape and what it calls or is called by, under a key of the shapes, in collapsible departments, one column at 390 px with 40 flows (test 21).
- [ ] A flow that calls another is added from the Desk's Add a step, and lands as a PR.
- [ ] No inline style in any page; a kind and a state never rest on colour alone.

## Open Questions

- [ ] Should a project's own flow be attachable to another project? Recommended: no, library flows only, because an own
  flow runs that repo's skills and a copy would drift. Sharing is a PR to the factory's library.
- [ ] Should the Desk author a new library flow? Recommended: not now; like a new reusable agent (D-12) it lands by PR
  in the factory, and the Desk attaches it once it ships.
- [ ] Should a flow also be switchable off without removing it? Recommended: no; pause its schedule, or detach it.
- [ ] Split this task, now larger than one build step? Recommended: yes, before the build, three sub-tasks in order,
  each usable alone: (1) a flow calls a flow (checklist 1–4, with `is_step_ref` and `step_face`); (2) the picture and
  the Flows page (5, 13–18's read and draw parts); (3) attach and detach (6–12 and the rest). Approving the design as it
  is builds all three in one run, which may not fit the build step's 120 minutes. This design covers the whole task; an
  unattended run files no sub-tasks.
- [ ] Should a called flow run as its own run, with its own entry in Runs? Recommended: no; its steps run inside the
  caller's run (same code, budget and decisions), and the run page draws them under the flow they come from.
- [ ] Should feature-delivery's landing steps become a shared "Land a change" flow that others call? Recommended: a
  follow-up task, because it renames step ids that projects' changed copies and trust records name.
- [ ] Should a flow hand inputs to the flow it calls? Recommended: not now; a called flow uses its own steps' outputs
  and the run's data. It is added when a flow needs it.
- [ ] `sdlc-init` and `draft-publish` change repos without a flow run (CLAUDE.md rule 9, older than this task).
  Recommended: file a task to move the editor onto a catalog action (`flow.edit`, a one-step flow like `flow-apply`),
  named in D-54 as this change's dependency. Applied here: the department setting is left out (a flow states its
  department in its file, by PR), so this task adds no new setting to that path. "Add a step → Flows" stays: it is one
  more option in the editor's existing step list, no new write path; it moves onto the action with the rest of the editor.
- [ ] Existing copies of a shipped starter will be told "the factory has moved on" once, because the starters gain a
  `department`. Recommended: accept; the warning is true.
- [ ] Should `.factory/actions.toml` (which flow each kind starts) be edited from the Flows page? Recommended: a
  follow-up task; "attached" in this task means to a project.
