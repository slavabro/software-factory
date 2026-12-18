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
