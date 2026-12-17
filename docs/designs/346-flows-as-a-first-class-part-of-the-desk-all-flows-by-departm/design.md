# #346: Flows as a first-class part of the Desk

**Design:** reviewed

## Description

Flows are the core of the factory, but the Desk shows them as one comma-separated line per project, and there is no
view of all of them. This adds a **Flows** page (every flow, by department, with the projects that use it), lets you
attach a library flow to any number of projects or detach it (each change a flow run that opens a PR), and replaces the
long line on a project's card with a short summary by department.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/flowlib.py` | Create | The model, no I/O beyond loading a project: the catalogue of flows across projects, the attach and detach rules, the PR branch format (`branch`, `pending`) |
| 2 | `plugins/factory/sfactory/flowsteps.py` | Create | The I/O: the two repo changes and the factory:flow-apply block's step |
| 3 | `plugins/factory/sfactory/engine.py` | Modify | `checkout_of(project, cwd)`: the one finder of a project's checkout for a light step |
| 4 | `plugins/factory/sfactory/tasks/steps.py` | Modify | Use `checkout_of`; delete `repo_root` |
| 5 | `plugins/factory/sfactory/flow.py` | Modify | `publish_once` (a PR opened once per branch); `department` is a flow setting, which `preview` refuses on a library flow |
| 6 | `plugins/factory/sfactory/targets.py` | Modify | `Choice.port` optional (`None`: a list with no outside system behind it); the two choice lists |
| 7 | `engine/engine/actions.py` | Modify | `plan` opens a choice's port only when it has one |
| 8 | `plugins/factory/sfactory/cli.py` | Modify | `factory flows step` |
| 9 | `plugins/factory/sdlc/catalog.toml` | Modify | Actions `flow.attach`, `flow.detach` |
| 10 | `plugins/factory/sdlc/flows/flow-apply.json` | Create | The default flow of both actions |
| 11 | `plugins/factory/sdlc/blocks/flow-apply.toml` | Create | Its one block |
| 12 | `plugins/factory/sdlc/flows/{doctor,incident,task-apply,task-intake,move-tasks}.json`, `plugins/factory/sdlc/processes/{architecture-doc,efficiency,release-notes,skills-review,upgrade}.json` | Modify | Each states its `department` |
| 13 | `engine/engine/factory.py` | Modify | Export `flowlib` |
| 14 | `engine/engine/ops.py` | Modify | `flows_view` (reads each repo's catalogue at its merged commit, apart from reconcile); `RepoView.departments`; `FlowView.department` and its setting |
| 15 | `engine/engine/api.py` | Modify | Read `flows` (`GET /api/v1/flows`) |
| 16 | `engine/engine/desk/flows_pages.py` | Create | The Flows page and one flow's page across projects |
| 17 | `engine/engine/desk/pages.py` | Modify | Nav entry; a project card's flows and schedules |
| 18 | `engine/engine/desk/server.py` | Modify | Routes `/flows`, `/flows/one`; re-read GitHub after a flow action |
| 19 | `tests/test_flowlib.py` | Create | Catalogue, rules, branch format, departments (`flowlib`); repo changes (`flowsteps`); publish-once |
| 20 | `engine/tests/test_flows_desk.py` | Create | Actions end to end, pages, API read, project card |
| 21 | `tests/test_design_system.py` | Modify | `flows_pages.py` joins `PAGES` |
| 22 | `docs/factory-sdlc.md`, `docs/designs/desk.md`, `docs/BACKLOG.md` | Modify | The library rule and the port-less choice lists, the page, decision D-54 |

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

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Where a shared flow lives | The factory's library; a project holds a one-line reference | One definition, no copy to drift; sessions, CI and the engine already resolve `extends: factory:<id>` with no new store. A store on the engine machine would be invisible to them (D-14) |
| What can be attached | Library flows only | A project's own flow runs that repo's skills and blocks, which another repo lacks. Sharing one means adding it to the library by PR (as D-12 for skills) |
| Attach and detach | Catalog actions `flow.attach` / `flow.detach`, project target, one light flow `flow-apply`, no `needs` | Every change is a flow run (CLAUDE.md rule 9); CLI (`factory engine act`), API and Desk get both with no code of their own. No outside system decides whether a project can take a flow, so there is no port to check: the choice lists say what is allowed |
| One project per run | Attaching to three projects is three runs, three PRs | A run and a PR belong to one repo |
| Which flows an action offers | Choice lists `attachable_flows`, `detachable_flows` | `actions.plan` already refuses a value outside a choice list, so preview and start share the rule |
| Run twice | Branch `factory/flows/<verb>/<id>/<run id>`; an existing PR for it is returned | `workflows.idempotent-activities`: keyed by the run, not a timestamp |
| "Sent, not merged" | Open PRs whose branch `flowlib.pending` recognises, read from GitHub | The page says a PR is open and never shows the change as done; no new store. `flowlib` owns the branch format both ways (`branch`, `pending`) |
| Where the catalogue is read | `ops.flows_view`, per repo through `flow.at_ref` (cached per commit), not inside `schedules.read_committed` | That read feeds reconcile: a fault in a read only one page uses must never freeze a project's schedules, and reconcile must not pay for bindings it doesn't use |
| Department | The flow's declared `department`; none, or an id the org doesn't have, reads "No department". A project's own flow sets it on its flow page (draft, then PR); a library flow's is the library's (`flowlib.department`), changed by PR to the factory, and a project's patch or copy can't move it | The by-department view follows what the flow says, never a guess from bindings; one department per flow, so the card, the Flows page and the flow's page always agree |
| What Detach is called | By what the project loses (`flowlib.detach_words`): an attached library flow "Detach…"; a changed or copied action flow "Drop changes…" (back to the library's); a project's own flow "Delete…" (gone from that project) | The one action does three different things; the button and the confirm page's choice say which |
| Turning a flow off | Not added; schedules pause as today, detach removes | The ask's "managed" is met by see, create, edit, attach, detach, pause |

### Data flow

```
/flows ── ops.flows_view ── schedules.read_committed (root, ref; problem) ── flow.at_ref ── flowlib.read ── flowlib.catalogue
Attach ▸ /confirm (actions.plan) ▸ POST /act/act ▸ FlowWorkflow flow-apply ▸ `factory flows step` (flowsteps.apply_step)
        ▸ flow.publish_once ▸ PR ▸ you merge ▸ next fetch ▸ /flows shows it
```

### Code Examples

```python
# plugins/factory/sfactory/flowlib.py
"""Flows across projects (docs/factory-sdlc.md, "The library"): the factory's library, how each project takes each
flow, and the rules for the two changes to that: attach a library flow (a one-line reference in the project) and
detach a flow. The model only: it reads loaded projects and writes nothing; the changes themselves are
flowsteps.py's. Standard library only."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from . import bindings as bindings_mod
from . import config as config_mod
from . import org, sdlc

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


def library() -> dict[str, dict[str, Any]]:
    """Every shipped flow, whole, by id."""
    out = {}
    for flow_id in sorted(sdlc.starters()):
        data = sdlc.shipped(flow_id)
        if data is not None:
            out[flow_id] = data
    return out


def _origin(project: sdlc.Project, pid: str, shipped: frozenset[str]) -> str:
    if pid in project.factory_flows:
        return AS_IS
    if pid not in shipped:
        return OWN
    try:
        raw = json.loads(project.paths[pid].read_text())
    except (OSError, json.JSONDecodeError):
        return COPY
    if raw.get("extends") != f"factory:{pid}":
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
        return ""  # the factory's takes its place, so nothing that names it breaks
    dependents = sorted(pid for pid, base in project.patched.items()
                        if base == flow_id and pid not in project.factory_flows)
    if dependents:
        return f"{dependents[0]} extends it: detach that one first"
    for action, table in sorted(bound.by_action.items()):
        if flow_id in table.values():
            return f"{bindings_mod.FILE} starts it for {action}: bind another flow there first"
    return ""


EVERYWHERE = "every project has this flow: it can't be detached"


def detach_words(how: str, everywhere: bool) -> tuple[str, str]:
    """(the button, what the project loses) for detaching a flow it holds this way: one owner of the words the page,
    the choice list and the PR say."""
    if how == OWN:
        return "Delete…", "the flow is removed from the project"
    if everywhere:
        return "Drop changes…", "the project goes back to the library's version"
    return "Detach…", "the project no longer runs it; it stays in the library"


def department(flow_id: str, data: Mapping[str, Any]) -> str:
    """A flow's department: the library's for a library id (a project's patch or copy can't move it), else its own;
    "" (No department) for none and for an id the org doesn't have, so every face lists such a flow once, there."""
    shipped = sdlc.shipped(flow_id) if flow_id in sdlc.starters() else None
    said = str((shipped if shipped is not None else data).get("department", ""))
    return said if org.load().department(said) is not None else ""


def _unmet(project: sdlc.Project, flow_id: str, data: Mapping[str, Any]) -> str:
    """The first setting the project would still need to run the library flow, in plain words ("" when none)."""
    probe = dataclasses.replace(project, processes={**project.processes, flow_id: dict(data)})
    unmet = sdlc.unmet_needs(probe, flow_id)
    return unmet[0].replace("`", "") if unmet else ""


def read(project: sdlc.Project) -> ProjectFlows:
    """A project's flows for the catalogue, read from the loaded project."""
    shipped = library()
    try:
        bound, unread = bindings_mod.load(project.cfg), ""
    except bindings_mod.BindingsError as e:
        bound, unread = bindings_mod.Bindings(), str(e)
    return ProjectFlows(
        processes=dict(project.processes),
        origins={pid: _origin(project, pid, frozenset(shipped)) for pid in project.processes},
        bases={pid: base for pid, base in project.patched.items() if pid not in project.factory_flows},
        kept={pid: unread or detach_problem(project, bound, pid) for pid in project.processes},
        unmet={fid: why for fid, data in shipped.items()
               if not attach_problem(project, fid) and (why := _unmet(project, fid, data))})


def _entry(flow_id: str, home: str, data: Mapping[str, Any], uses: list[Use], **more: Any) -> Entry:
    return Entry(id=flow_id, home=home, name=str(data.get("name", flow_id)),
                 description=str(data.get("description", "")), department=department(flow_id, data),
                 triggers=tuple(t for t in data.get("triggers", []) if isinstance(t, dict)),
                 uses=tuple(uses), **more)


def catalogue(projects: Mapping[str, ProjectFlows]) -> tuple[Entry, ...]:
    """Every flow once: each library flow with the projects that have it (attached or not), then each project's own."""
    shipped, everywhere = library(), sdlc.action_flows()
    out = [_entry(fid, "", data,
                  [Use(p, f.origins[fid], f.kept.get(fid, ""), detach_words(f.origins[fid], fid in everywhere))
                   for p, f in sorted(projects.items()) if fid in f.origins],
                  everywhere=fid in everywhere,
                  unmet=tuple((p, f.unmet[fid]) for p, f in sorted(projects.items()) if fid in f.unmet))
           for fid, data in shipped.items()]
    for project, found in sorted(projects.items()):
        for fid, data in sorted(found.processes.items()):
            if fid not in shipped:
                out.append(_entry(fid, project, data,
                                  [Use(project, OWN, found.kept.get(fid, ""), detach_words(OWN, False))],
                                  based_on=found.bases.get(fid, "").removeprefix("factory:")))
    return tuple(out)


def attachable(cfg: config_mod.Config) -> tuple[tuple[str, str], ...]:
    """(id, label) of every library flow the project can take. A label stays short (it is a <select> option on a
    phone): one that would still need a setting says so, and the flow's page names the setting."""
    project = sdlc.load(cfg)
    out = []
    for fid, data in library().items():
        if attach_problem(project, fid):
            continue
        name = str(data.get("name", fid))
        out.append((fid, f"{name} (needs a setting first)" if _unmet(project, fid, data) else name))
    return tuple(out)


def detachable(cfg: config_mod.Config) -> tuple[tuple[str, str], ...]:
    """(id, label) of every flow the project can detach; the label says what the project loses."""
    project = sdlc.load(cfg)
    bound = bindings_mod.load(cfg)
    shipped, everywhere = frozenset(sdlc.starters()), sdlc.action_flows()
    return tuple((fid, f"{data.get('name', fid)}: "
                       f"{detach_words(_origin(project, fid, shipped), fid in everywhere)[1]}")
                 for fid, data in sorted(project.processes.items()) if not detach_problem(project, bound, fid))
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
        if flow_id in after.processes:  # a need the project has not set is said at preview, and refused at a run's start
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
        how = flowlib.read(project).origins[flow_id]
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

`flow.py`: `_open_pr` takes `force` and pushes with `--force` when set; add `publish_once`; add `department`.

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
# plugins/factory/sfactory/flow.py
PROCESS_SETTINGS = ("limits.budget_usd", "limits.budget_minutes", "runs_in", "department")  # and schedule.<trigger index>


# in preview, after `proc = ...` is found (pid is known here, not in _set; `ops` is read twice, so listed first):
    ops = list(ops)
    if pid in sdlc.starters() and any(isinstance(op, Change) and not op.step and op.key == "department" for op in ops):
        raise FlowError("a library flow's department is the library's: change it by a PR to the factory")



def _set(process: dict[str, Any], change: Change, project: sdlc.Project) -> None:
    if change.step:
        target = _find(process, change.step)
        block = project.blocks.get(target.get("block", ""))
        kind = block.kind if block else "parallel"
        allowed = sdlc.KIND_SETTINGS.get(kind, frozenset()) | {"description", "stage"}  # its name, its stage
        if change.key not in allowed:
            raise FlowError(f"`{change.key}` is not a setting of a {kind} step ({', '.join(sorted(allowed))})")
        if change.value is None:
            target.pop(change.key, None)
        else:
            target[change.key] = change.value
    elif change.key.startswith("schedule."):
        index = int(change.key.split(".", 1)[1])
        triggers = process.get("triggers", [])
        if index >= len(triggers) or "schedule" not in triggers[index]:
            raise FlowError(f"trigger {index} of this flow is not a schedule")
        if change.value is None:
            del triggers[index]
        else:
            triggers[index]["schedule"] = change.value
    elif change.key.startswith("limits."):
        limits = process.setdefault("limits", {})
        if change.value is None:
            limits.pop(change.key.split(".", 1)[1], None)
        else:
            limits[change.key.split(".", 1)[1]] = change.value
    elif change.key in PROCESS_SETTINGS:
        if change.value is None:
            process.pop(change.key, None)
        else:
            process[change.key] = change.value
    else:
        raise FlowError(f"`{change.key}` is not a flow setting ({', '.join(PROCESS_SETTINGS)}, schedule.<n>)")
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
        from . import bindings, flowlib, sdlc

        try:
            return flowlib.attachable(cfg) if of == "attachable_flows" else flowlib.detachable(cfg)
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
from engine.factory import org as factory_org

# RepoView gains:  departments: dict[str, str] = field(default_factory=dict)  # flow id → its department ("" none)
def _repo_view(settings: EngineSettings, entry: str, scheduled: dict[str, ScheduleView]) -> RepoView:
    repo = schedules.read_committed(Path(entry))  # never raises: one repo's problem must not fail the page
    merged = sorted(repo.processes.items())
    return RepoView(entry, str(repo.root), repo.project, repo.problem, flow_schedules(str(repo.root), scheduled),
                    {pid: str(proc.get("name", pid)) for pid, proc in merged},
                    {pid: factory_flowlib.department(pid, proc) for pid, proc in merged})


@dataclass(frozen=True)
class FlowsView:
    """Every flow, and the projects that have each (flowlib.catalogue), from each repo as merged."""
    entries: tuple[factory_flowlib.Entry, ...]
    projects: tuple[str, ...]  # readable project ids
    roots: dict[str, str]  # project id → checkout, for its open PRs
    departments: tuple[tuple[str, str], ...]  # (id, name), the org's order
    unreadable: tuple[str, ...]  # "name: why", for a repo whose flows are not in the list


def flows_view(settings: EngineSettings) -> FlowsView:
    found, roots, unreadable = {}, {}, []
    for entry in settings.repos:
        repo = schedules.read_committed(Path(entry))
        if repo.problem is not None:
            unreadable.append(f"{factory_identity.label(repo.project) if repo.project else Path(entry).name}: "
                              f"{repo.problem.what}")
            continue
        try:  # its own read, apart from reconcile's: a fault here leaves the repo out of this page only
            with factory_flow.at_ref(repo.root, repo.ref) as project:
                found[repo.project] = factory_flowlib.read(project)
        except Exception as e:  # noqa: BLE001 — the factory's own words, shown on the page
            unreadable.append(f"{factory_identity.label(repo.project)}: its flows can't be listed ({str(e)[:200]})")
            continue
        roots[repo.project] = str(repo.root)
    return FlowsView(factory_flowlib.catalogue(found), tuple(sorted(found)), roots,
                     tuple((d.id, d.name) for d in factory_org.load().departments), tuple(unreadable))
```

`FlowView` gains `department: str = ""` as its last field, and `flow_view` passes
`department=factory_flowlib.department(process, project.processes[process])`. The setting:

```python
# engine/engine/ops.py
# in flow_fields, before `return out` (a project's own flow only: a library flow's department is the library's):
    if view.process not in factory_sdlc.starters():
        out.append(Field("department", "Department", "choice",
                         options=(("", "No department"), *((d.id, d.name) for d in factory_org.load().departments))))

# in field_now, inside `if entry is None:`, before the runs_in return:
        if f.key == "department":
            return view.department, ""

# CHANGE_LABELS gains: "department": "Department"
```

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
from engine.desk.pages import (Col, anchor, confirm_button, cron_words, e, empty, facts, flow_url, hidden, layout,
                               lede, link, mark, part, plural, project_label, table)
from engine.desk.repos import RepoGitHub
from engine.factory import flowlib, ui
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
    return e(", ".join(dict.fromkeys(words)) or "by hand")


def from_words(entry: flowlib.Entry) -> str:
    if entry.home:
        return e(f"{project_label(entry.home)}’s own")
    return "Library: every project" if entry.everywhere else "Library"


def projects_words(entry: flowlib.Entry, total: int) -> str:
    if not entry.uses:
        return '<span class="note">Not attached</span>'
    changed = [f'{e(project_label(u.project))} <span class="note">{e(HOW[u.how].lower())}</span>'
               for u in entry.uses if u.how in (flowlib.CHANGED, flowlib.COPY)]
    if len(entry.uses) == total and total > 1:
        return " ".join([f"All {total}", *changed])  # "All 2 FamilyOffice changed here"
    return ", ".join(e(project_label(u.project)) + (f' <span class="note">{e(HOW[u.how].lower())}</span>'
                                                    if u.how in (flowlib.CHANGED, flowlib.COPY) else "")
                     for u in entry.uses)


def open_changes(view: ops.FlowsView, github: dict[str, RepoGitHub], flow_id: str = "") -> str:
    """The attach and detach PRs not merged yet, as GitHub lists them, each by the flow's name: said as open, never
    as done."""
    names = {x.id: x.name for x in view.entries if not x.home}
    out = ""
    for project, root in sorted(view.roots.items()):
        gh = github.get(root)
        for pr in (gh.prs.value or ()) if gh else ():
            if (seen := flowlib.pending(pr.branch)) is None:
                continue
            verb, fid = seen
            if flow_id and fid != flow_id:
                continue
            said = (f"{verb.capitalize()} {names.get(fid, fid)} {'to' if verb == 'attach' else 'from'} "
                    f"{project_label(project)}: applies once merged.")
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
    body += ('<input type="search" class="filter" data-filter=".flows tbody tr" placeholder="Filter by name or project" '
             'aria-label="Filter flows" hidden>')
    for d in order:
        rows = [[f"<strong>{link(entry_url(x), x.name)}</strong><div class=\"note\">{e(x.id)}</div>", from_words(x),
                 projects_words(x, len(view.projects)), starts_words(x)]
                for x in sorted(shown, key=lambda x: (x.name.lower(), x.home)) if x.department == d]
        if rows:
            body += part(names.get(d, NONE), table(
                [Col("Flow", phone=False), Col("From"), Col("Projects"), Col("Starts")], rows, cls="flows"),
                anchor=f"dept-{d or 'none'}")
    if not shown:
        body += empty("No flow matches.", link("/flows", "Show all"))
    if form and view.projects:
        options = "".join(f'<option value="{e(p)}">{e(project_label(p))}</option>' for p in view.projects)
        body += part("New flow", '<p class="note">Built from one project’s own skills.</p>'
                     f'<form method="get" action="/setup" class="act"><label>Project <select name="project">{options}'
                     '</select></label><button type="submit" class="secondary">New flow…</button></form>')
    return layout("Flows", "/flows", settings, None, body)


def flow_entry_page(settings: EngineSettings, view: ops.FlowsView, entry: flowlib.Entry,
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
                   ("Starts", starts_words(entry)),
                   *([("Based on", e(entry.based_on))] if entry.based_on else [])])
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


def processes_html(repo: ops.RepoView) -> str:
    """The repo's flows in one line whatever their number: the count and each department's, each opening the Flows
    page narrowed to it; then what can be done here."""
    if repo.problem is not None:
        return f'<span class="note">not read while {e(repo.problem.what)} (above)</span>'
    add = link("/setup?" + urlencode({"project": repo.project}), "New flow…")
    tasks = link("/backlog?" + urlencode({"project": repo.project}), "Backlog")
    kept = link(templates_url(repo.project), "Templates")
    if not repo.processes:
        return f'<span class="note">none yet</span> · {add} · {kept} · {tasks}'
    names = {d.id: d.name for d in org.load().departments}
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

`pages.py` imports `Counter` from `collections` and adds `org` to its `engine.factory` import; it already has
`details`. `project_card` is unchanged: it already calls both functions.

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
            return Response(200, flows_pages.flow_entry_page(settings, view, entry, scheduled, github, args, form))

# engine/engine/desk/server.py  (in Desk.after, first lines of `if action == "act":`)
            p = result.plan
            if p.action.startswith("flow."):
                self.github.forget(ops.repo_root(settings, p.project))  # the PR shows on the page it goes back to
```

## Constraints & Verification

- One owner: attach and detach rules live in `flowlib` (`attach_problem`, `detach_problem`); the pages, choice lists and
  the step call them. The library's list is `sdlc.starters()`. The branch format is `flowlib.branch` / `flowlib.pending`.
- `flowlib` does no I/O beyond loading a project; `flowsteps` writes only inside the tree `publish_once` gives it.
- The catalogue is read in `ops.flows_view`, never in `schedules.read_committed`: reconcile neither waits on it nor
  stops for it.
- No face writes a repo: the Desk only opens `/confirm` for `flow.attach` / `flow.detach`.
- A page module writes no `<table>`, colour, font or size; `flows_pages.py` joins `tests/test_design_system.py` `PAGES`.
- State is a word and a shape (`mark`), never colour alone.
- Do not add a store, a new setting, a Desk-only mutation, or a way to copy one project's own flow into another.
- Errors: a refused action is `Plan.refused` in words (value not in the list); a failed step fails the run and the Desk
  shows its summary; GitHub unreadable fails `publish_once` before anything is made; an unreadable repo is named on
  `/flows` and its flows are left out.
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
| 2 | Catalogue | same | unit | two synthetic projects: an attached starter appears once with both uses; as-is, changed, copy and own are told apart; action flows list every project; an unattached starter has no uses |
| 3 | Attach and detach rules | same | unit | each refusal's words, none holding a backtick: unknown, every project has it, already there, extended by another, bound in actions.toml; an override of an action flow is detachable; `detach_words` for own, changed action flow and attached library flow; `detachable` labels say what is lost; `attachable` labels a flow with an unset need "(needs a setting first)" and no more |
| 4 | Repo changes | same | unit | `attach_change` writes exactly `{"extends": "factory:upgrade"}` and the loaded flow equals `sdlc.shipped("upgrade")`; `detach_change` removes only that file |
| 4a | Branch format | same | unit | `pending(branch("attach", "upgrade", "r1")) == ("attach", "upgrade")`; any other branch, a wrong verb or a bad id is `None` |
| 4b | Change errors | same | unit | `attach_change` raises with the new load or validation error a broken library flow would bring, and leaves no branch; `detach_change` refuses a flow `actions.toml` starts (bound after the preview), naming it |
| 4c | Step errors | same | unit | `factory flows step` without `FACTORY_RUN`, with an action outside `VERBS`, or with a bad flow id exits 1, writes `{"summary": "Not done: …"}` to `FACTORY_RESULT` and makes no branch |
| 4d | Checkout finder | same | unit | `engine.checkout_of`: a cwd that is a repo is returned; from a non-repo cwd the engine.toml repo whose identity matches; no match, or an unreadable engine.toml, raises `LookupError` naming the project |
| 5 | Publish once | same | unit | two calls of `publish_once` on one branch: one `pr create`; a left-over local branch and worktree do not stop the next try; a branch an earlier try pushed with another commit and no PR is replaced, the one PR's branch holds only the intended file, and a third call answers that PR; the fake `gh` failing `pr list` fails it with "GitHub could not be read" before any branch or push |
| 6 | Attach end to end | `engine/tests/test_flows_desk.py` | engine | `actions.act(..., "flow.attach", given={"flow_id": "upgrade"})` for two projects: two PR branches, each with the one file; the run is light and ok |
| 6b | Detach end to end | same | engine | `flow.detach` for an attached library flow and for a project's own flow: one PR per run whose diff removes only that file, its body carrying that origin's `detach_words` loss |
| 6c | Faces start runs, never write | same | engine | attach and detach posted through the Desk's `/act/act` and through the API: a run-log entry with action `flow.attach` / `flow.detach` for each, and the registered checkout's working tree and HEAD unchanged when the handler returns |
| 6d | CLI | same | engine | `engine act --project <id> --action flow.attach --input flow_id=upgrade` (through `engine.cli` `parser` / `COMMANDS`, as `test_backlog_engine.py` does) starts a run whose data holds `flow_id=upgrade` |
| 6e | A failing step | same | engine | an attach whose library flow is already in the project by the time the step runs: the run fails and its summary reads "Not done: …" with the reason |
| 7 | Refused preview | same | engine | `actions.plan` with a flow already there: `refused` names the choices and nothing starts |
| 8 | Flows page | same | engine | every department section, chips filter by project and department, an unreadable repo named, an open `factory/flows/attach/…` PR shown as open; from a fixture of 2 projects, the shipped action flows, one attached starter and one own flow, the lede's counts and each chip's count worked out by hand, with and without a project filter; an own flow whose `department` the org lacks shows once, under "No department", and is counted there on the card |
| 8a | Catalogue fault stays on the page | same | engine | with `flowlib.read` made to raise for one repo: `/flows` names it as unlisted and lists the others, and `schedules.read_committed` of that repo has no `problem` |
| 9 | Entry page | same | engine | Attach lists only projects without it and names an unmet setting under the form; an own flow has no attach form and says why; its button reads "Delete…", a changed action flow's "Drop changes…", an attached library flow's "Detach…", and the `/confirm` page each button opens shows the choice with the same loss words; an action flow says once that it can't be detached, not on every row; after an attach, one notice, by the flow's name |
| 10 | Department setting | same | engine | on a project's own flow the department choice goes into the draft and publishes as a patch holding `department`; a library flow's page has no such field and `flow.preview` refuses one |
| 10a | One department per flow | `tests/test_flowlib.py` | unit | a project whose copy of `upgrade` says another department: `flowlib.department` and the catalogue entry both give the library's (the card reads the same function: test 11) |
| 11 | Project card | `engine/tests/test_flows_desk.py` | engine | with 20 flows the Flows fact has no flow names, only the count and one link per department, and each link's count equals the rows `/flows` shows for it; paused schedules are named, others folded |
| 12 | API | same | engine | `GET /api/v1/flows` returns entries with `uses` |
| 13 | Links | `engine/tests/test_desk_links.py` | engine | unchanged, must pass: the new nav item opens its own page |

## Implementation Checklist

1. Add `checkout_of` to `plugins/factory/sfactory/engine.py` and move `plugins/factory/sfactory/tasks/steps.py` onto it.
2. Add `publish_once`, `_open_pr(force=…)` and the `department` setting to `plugins/factory/sfactory/flow.py`.
3. Write `plugins/factory/sfactory/flowlib.py` (the model) and then `plugins/factory/sfactory/flowsteps.py` (the changes and the step).
4. Make `Choice.port` optional and add the two choice lists in `plugins/factory/sfactory/targets.py`; open a choice's port only when it has one in `engine/engine/actions.py`.
5. Add `factory flows step` to `plugins/factory/sfactory/cli.py`.
6. Create `plugins/factory/sdlc/blocks/flow-apply.toml` and `plugins/factory/sdlc/flows/flow-apply.json`.
7. Add the two actions to `plugins/factory/sdlc/catalog.toml`.
8. Add `department` to the ten shipped flows under `plugins/factory/sdlc/`.
9. Write `tests/test_flowlib.py`.
10. Export `flowlib` in `engine/engine/factory.py`.
11. Add `flows_view`, the departments and the setting to `engine/engine/ops.py`, then the read to `engine/engine/api.py`.
12. Write `engine/engine/desk/flows_pages.py`.
13. Change the nav and the card's two functions in `engine/engine/desk/pages.py`.
14. Add the routes and the GitHub re-read in `engine/engine/desk/server.py`.
15. Write `engine/tests/test_flows_desk.py` and add the page to `tests/test_design_system.py`.
16. Write the library rule and the port-less choice lists in `docs/factory-sdlc.md`, the Flows row in `docs/designs/desk.md` and D-54 in `docs/BACKLOG.md` (it names, as a dependency, the task that moves draft-publish and `sdlc-init` onto actions).
17. Run `factory verify` and fix what it reports.

## Acceptance Criteria

- [ ] `/flows` lists every library flow and every project's own flow once, grouped by department (`flows_pages.flows_page`).
- [ ] `/flows?department=<id>` and `?project=<id>` narrow the list.
- [ ] From `/flows` a person can open, edit (existing flow page), create (`/setup`), attach and detach a flow.
- [ ] `flow.attach` run for two projects opens two PRs, each adding only `.factory/processes/<id>.json` with `extends`.
- [ ] Attach and detach are flow runs in the run log; no Desk or API handler writes a repo itself.
- [ ] Running the `flow-apply` step twice for one run opens one PR.
- [ ] A project card's Flows fact grows with the number of departments, not the number of flows.
- [ ] A flow has one department everywhere: the card's count for a department equals the rows `/flows` shows for it.
- [ ] Detach says what the project loses: Detach…, Drop changes… or Delete…, on the button and in the confirm page's choice.
- [ ] `GET /api/v1/flows` and `factory engine act --project <id> --action flow.attach --input flow_id=upgrade` work.
- [ ] Every shipped flow declares a department of the org.

## Open Questions

- [ ] Should a project's own flow be attachable to another project? Recommended: no, library flows only, because an own
  flow runs that repo's skills and a copy would drift. Sharing is a PR to the factory's library.
- [ ] Should the Desk author a new library flow? Recommended: not now; like a new reusable agent (D-12) it lands by PR
  in the factory, and the Desk attaches it once it ships.
- [ ] Should a flow also be switchable off without removing it? Recommended: no; pause its schedule, or detach it.
- [ ] Split this XL task? Recommended: three sub-tasks in order, each usable alone: (1) catalogue, departments, Flows
  page and API read (checklist 3's `flowlib`, 8, 10–15 read parts); (2) attach and detach (1, 2, 3's `flowsteps`, 4–7);
  (3) project card summary (13).
  This design covers the whole task; an unattended run files no sub-tasks.
- [ ] `sdlc-init` and `draft-publish` change repos without a flow run (CLAUDE.md rule 9, older than this task); the
  new department setting goes through draft-publish too. Recommended: file a task to move them onto actions, and name
  it in D-54 as this change's dependency; not folded in here.
- [ ] Existing copies of a shipped starter will be told "the factory has moved on" once, because the starters gain a
  `department`. Recommended: accept; the warning is true.
- [ ] Should `.factory/actions.toml` (which flow each kind starts) be edited from the Flows page? Recommended: a
  follow-up task; "attached" in this task means to a project.
