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
    side: bool = False  # a side step: entered only by a route, off the line and unnumbered (sdlc.following)
    branch: tuple["Node", ...] = ()  # the side path this step routes to (its first route there), drawn off it


TITLE = 28  # the longest name a step's box holds in two lines


def nodes(entries: Sequence[Mapping[str, Any]], stages: Sequence[tuple[str, Sequence[str]]],
          title_of: Callable[[str], str]) -> tuple[Node, ...]:
    """The flow's top level: one `stage` node holding each named stage's steps (a step before the first named stage
    stands alone), a call's steps nested under one `flow` node (recursively) and a parallel group's under one
    `parallel` node. `title_of` names a called flow. A side step (`side`) is off the line: the first step that routes
    to it holds its side path (it and the side steps after it) as `branch`; only the normal pass is numbered."""
    side = {e["id"] for e in entries if e.get("side")}
    # each named stage by its first step on the line; the stage node keeps its own first id (a side step's, maybe)
    starts = {first: (name, ids[0]) for name, ids in stages
              if name and (first := next((i for i in ids if i not in side), None))}
    number = {e["id"]: n for n, e in enumerate((e for e in entries if e["id"] not in side), 1)}
    order = [e["id"] for e in entries]
    drawn: set[str] = set()  # the side steps a branch already holds

    def path(target: str) -> list[Mapping[str, Any]]:
        """The side path from `target`: it and the side steps after it in a row."""
        if target not in side or target in drawn:
            return []
        at, out = order.index(target), []
        while at < len(entries) and entries[at]["id"] in side:
            out.append(entries[at])
            at += 1
        drawn.update(e["id"] for e in out)
        return out

    def leaf(e: Mapping[str, Any]) -> Node:
        exits = tuple((o, t) for o, t in (e.get("exits") or {}).items() if t != "next")
        on_fail = e.get("on_fail")
        if isinstance(on_fail, dict):
            exits += (("failure", on_fail["back_to"]),)
        short = e["name"] if len(e["name"]) <= TITLE else e["id"].rsplit(".", 1)[-1].replace("-", " ").capitalize()
        branch = () if e["id"] in side else next((tuple(leaf(x) for x in found) for _, t in exits
                                                   if (found := path(t))), ())
        return Node(e["id"], e.get("face", e["kind"]).replace("gate", "human"), short, number.get(e["id"], 0),
                    exits=exits, full="" if short == e["name"] else e["name"], side=e["id"] in side, branch=branch)

    def group(items: Sequence[Mapping[str, Any]], depth: int) -> list[Node]:
        out: list[Node] = []
        i = 0
        while i < len(items):
            e = items[i]
            j = i + 1
            if len(e.get("calls", ())) > depth:
                call_id, flow_id = e["calls"][depth]
                while j < len(items) and len(items[j].get("calls", ())) > depth \
                        and items[j]["calls"][depth][0] == call_id:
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

    for node in group([e for e in entries if e["id"] not in side], 0):
        head = node.id
        while head not in starts and (inner := next((n for n in _nodes_of(node, head)), None)):
            head = inner
        if head in starts:
            close()
            (name, first), held = starts.pop(head), []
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
