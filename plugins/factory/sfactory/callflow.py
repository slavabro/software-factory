"""Calling a flow (docs/factory-sdlc.md, "A step that runs a flow"): a `flow` step stands for the called flow's
steps, run inside the caller's run. `expand` is the one place that turns a flow into the steps that run; every reader of
a flow's steps reads its result. Pure: it reads a loaded project. Standard library only."""

from __future__ import annotations

import copy
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from . import targets

KIND = "flow"
BLOCK = "factory:flow"  # the one block of kind `flow` (sdlc.load_block refuses the kind on any other)
SEP = "."  # between a call step's id and a called step's: an authored id cannot hold one
CALL_KEYS = frozenset({"id", "block", "flow", "stage", "description", "when", "requires", "side"})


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
    notes: list[str] = field(default_factory=list)  # routes to side steps left out, and why (sdlc.side_pruned)
    left_out: list[dict[str, Any]] = field(default_factory=list)  # the side steps left out, for `check` to read


def is_call(step: Any) -> bool:
    """A step is a call by its block, the one owner of a step's kind; `_call` refuses one without `flow`."""
    return isinstance(step, dict) and step.get("block") == BLOCK


def called(project: Any, flow_id: str) -> dict[str, Any] | None:
    """The definition a call of `flow_id` runs: the project's flow of that id, else the library's; None for none."""
    from . import sdlc

    return project.processes.get(flow_id) or sdlc.shipped(flow_id)


def calls(process: Mapping[str, Any]) -> tuple[str, ...]:
    """The flows a definition calls itself, once each, in order (not what those call)."""
    found = [str(s["flow"]) for s in process.get("steps", []) if is_call(s) and "flow" in s]
    return tuple(dict.fromkeys(found))


def _takes(process: Mapping[str, Any]) -> set[str]:
    return {str(t.get("on", targets.PROJECT.key)) for t in process.get("triggers", []) if isinstance(t, dict)}


def _ids(steps: list[dict[str, Any]]) -> list[str]:
    out = []
    for step in steps:
        out.append(str(step.get("id")))
        out += [str(s.get("id")) for s in step.get("steps", []) if isinstance(s, dict)]
    return out


class _Prefixed(Mapping[str, str]):
    """The new id of each reference to one of a called flow's own steps (its prefix put first), an expanded one of a
    call inside it (`land.approve`) included."""

    def __init__(self, prefix: str, ids: list[str]) -> None:
        self.prefix, self.ids = prefix, set(ids)

    def __getitem__(self, ref: str) -> str:
        if ref.split(SEP)[0] not in self.ids:
            raise KeyError(ref)
        return self.prefix + ref

    def __iter__(self) -> Iterator[str]:
        return iter(self.ids)

    def __len__(self) -> int:
        return len(self.ids)


def _rewrite(step: dict[str, Any], rename: Mapping[str, str]) -> None:
    """Point every reference of `step` that `rename` knows at its new id (in place)."""
    to = lambda ref: rename.get(ref, ref)  # noqa: E731
    on_fail = step.get("on_fail")
    if isinstance(on_fail, dict) and isinstance(on_fail.get("back_to"), str):
        on_fail["back_to"] = to(on_fail["back_to"])
    if isinstance(step.get("exits"), dict):
        step["exits"] = {k: to(v) for k, v in step["exits"].items()}
    if isinstance(step.get("resume"), str):
        step["resume"] = to(step["resume"])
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
    steps, each step that resumes another filled in as that step again (sdlc.resumed_steps), and the side steps that
    cannot run here left out (sdlc.side_pruned). A call that breaks a rule adds its
    problem and contributes no steps."""
    from . import sdlc

    process = process if process is not None else project.processes[pid]
    out = Expanded()
    out.steps, out.notes, out.left_out = sdlc.side_pruned(
        project, sdlc.resumed_steps(_expand(project, pid, process, (pid,), (), "", out)))
    return out


def _expand(project: Any, pid: str, process: Mapping[str, Any], stack: tuple[str, ...],
            path: tuple[tuple[str, str], ...], prefix: str, out: Expanded) -> list[dict[str, Any]]:
    raw = process.get("steps", [])
    steps = [copy.deepcopy(s) for s in raw if isinstance(s, dict)] if isinstance(raw, list) else []
    rename: Mapping[str, str] = _Prefixed(prefix, _ids(steps)) if prefix else {}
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
    if not inner:
        return refuse(f"`{target}` has no steps")
    every = [s for top in inner for s in (top, *top.get("steps", [])) if "steps" not in s]
    if "side" in step and not isinstance(step["side"], bool):
        return refuse(sdlc.SIDE_SHAPE)
    if step.get("side"):  # a side call: its steps are one side path, entered by the route to the call
        if group := next((s for s in inner if "steps" in s), None):
            return refuse(f"a side call runs single steps: `{target}` has the parallel group `{group['id']}`")
        for s in inner:
            s["side"] = True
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
