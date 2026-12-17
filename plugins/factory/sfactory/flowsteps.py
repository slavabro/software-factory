"""The factory:flow-apply block (`factory flows step`): the run's attach, detach or new setting as one PR, and the reads
flowlib's rules take (a project's flows as merged, the factory's library) and the option lists the actions offer. The
rules are flowlib's; this writes only inside the temporary tree flow.publish_once gives it, and the run's result
file."""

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
        try:
            bound = bindings_mod.load(cfg)
        except bindings_mod.BindingsError as e:
            raise flow.FlowError(str(e)) from None
        if why := detach_problem(project, bound, flow_id):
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
