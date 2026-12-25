"""What the dispatch flow may start: the approved tasks in the board's order, why each other one is held, the free
slots, and the guard on the agent's triage. A read model: it starts nothing (the engine's hand-over does)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from itertools import takewhile
from typing import Any

from . import board as board_mod
from . import designscope, flow, limits, outputs, runlog, sdlc, starts, targets
from .config import Dispatch

RETRYABLE = ("failed", "interrupted")
SEES = ("ready", "free", "prs")  # the parts of queue.json a choice rests on
PREAPPROVED = "design_preapproved"  # the run data the delivery flows' design approval reads
LEVELS = ("simple", "standard", "complex")
FLAGS = ("data", "interface", "security", "money", "irreversible", "unclear")  # any one makes a task complex


class DispatchError(ValueError):
    """A triage that is not the agreed shape."""


@dataclass(frozen=True)
class Candidate:
    key: str
    title: str
    kind: str
    size: str
    priority: str
    ask: str
    flows: tuple[str, ...]  # the kind's own first, then the main flow, then the ones for a simple task
    simple_only: tuple[str, ...]  # of `flows`: only for a simple task that may skip the design approval
    asks: tuple[str, ...]  # of `flows`: those that show a person the design; a complex task needs one
    may_skip: bool  # the project lets some level of this kind skip the design approval
    last: str = ""  # "<flow> <result>" of its last delivery run; "": none


@dataclass(frozen=True)
class Held:
    key: str
    why: str


@dataclass(frozen=True)
class Queue:
    ready: tuple[Candidate, ...]
    held: tuple[Held, ...]
    free: int
    running: int  # this project's runs holding a slot
    max_parallel: int  # the project's run places: its own count, never more than the machine's (runlog.Slots.limit)
    auto_approve: str = ""  # the highest level that may skip the design approval; "": none
    ask_kinds: tuple[str, ...] = ()  # the kinds that always ask, for the page that turns dispatch on
    extra_flows: tuple[str, ...] = ()  # the flows offered to a simple task
    prs: tuple[int, ...] | None = None  # the open pull requests; None: not read
    stop: str = ""  # the limits the line is over (limits.Reading.says): only a fix to the line starts; "": none


def same(queue: Mapping[str, Any], before: Mapping[str, Any]) -> bool:
    """Both as queue.json holds them: an agent asked again would see nothing new."""
    return all(queue.get(k) == before.get(k) for k in SEES)


def delivery_ends(card: board_mod.Card, delivery: Collection[str]) -> list[Any]:
    """The task's ended delivery runs, newest first."""
    return [m for m in card.runs if m.ended and m.flow in delivery and m.result != "skipped"]


def held_because(card: board_mod.Card, delivery: Collection[str], cfg: Dispatch, stop: str = "",
                 fixers: Collection[str] = ()) -> str:
    """Why an approved task is not started now; "" when it may be. `stop`: the limits the line is over (the stop
    rule): a task that is not a fix to the line waits until it is back under them."""
    if card.blocked:
        return "blocked by " + ", ".join(targets.TASK.display(key) for key, _, _ in card.blocked)
    if card.unmapped:
        return card.unmapped[0]
    if card.run is not None:
        return "a run is going"
    if cfg.kinds and card.task.kind not in cfg.kinds:
        return "its kind is not dispatched"
    if stop and card.department not in fixers:
        return f"the line is over a limit, and only a fix to it starts: {stop}"
    ends = delivery_ends(card, delivery)
    if not ends:
        return ""
    if ends[0].result not in RETRYABLE:
        return f"its last run ended {ends[0].result}: start it by hand"
    row = [runlog.get(m.run) for m in takewhile(lambda m: m.result in RETRYABLE, ends) if m.result == "failed"]
    return ("its last run failed the way an earlier one in a row did: start it by hand" if flow.failed_before(row)
            else "")


def queue(cards: Iterable[board_mod.Card], flow_of: Callable[[str], str], main: str, kinds: Iterable[str],
          cfg: Dispatch, can: Callable[[str, str], bool], asks: Callable[[str], bool], free: int, running: int,
          limit: int, stop: str = "") -> Queue:
    """`cards`: the approved ones in the board's order. `flow_of(kind)`: the kind's bound flow; `main`: the one
    `task.start` runs by default. `can(flow, key)`: the flow may start on the task in the engine. `asks(flow)`: it shows
    a person the design. `limit`: the project's run places (runlog.Slots.limit). `stop`: the limits the line is over
    (limits.Reading.says), "" when none."""
    delivery = {flow_of(k) for k in (*kinds, "")} | {main} | set(cfg.flows)
    fixers = limits.fixers() if stop else frozenset()  # read once, and only when the line is over a limit
    ready, held = [], []
    for card in cards:
        task = card.task
        why = held_because(card, delivery, cfg, stop, fixers)
        bound = flow_of(task.kind)
        if not why and not can(bound, task.key):
            why = f"its flow `{bound}` cannot start here"
        if why:
            held.append(Held(task.key, why))
            continue
        may = bool(cfg.auto_approve) and task.kind not in cfg.ask_kinds
        ends = delivery_ends(card, delivery)
        full = (bound, main) if main != bound and can(main, task.key) else (bound,)
        extra = tuple(f for f in cfg.flows if may and not ends and f not in full and can(f, task.key))
        flows = (*full, *extra)
        last = f"{ends[0].flow} {ends[0].result}" if ends else ""
        ready.append(Candidate(task.key, task.title, task.kind, task.size, task.priority, task.body,
                               flows, extra, tuple(f for f in flows if asks(f)), may, last))
    return Queue(tuple(ready), tuple(held), free, running, limit, cfg.auto_approve, tuple(cfg.ask_kinds),
                 tuple(cfg.flows), stop=stop)


def simple_flows(project: sdlc.Project) -> list[str]:
    """The flows a simple task may take besides its kind's own: the project's [dispatch] flows when it gives them, else
    every flow whose file says `simple` (fit for a small, plain change), whatever it is called."""
    if "dispatch.flows" in project.cfg.explicit:
        return list(project.cfg.dispatch.flows)
    return sorted(pid for pid, proc in project.processes.items() if isinstance(proc, dict) and proc.get("simple") is True)


def of_project(project: sdlc.Project, open_runs: list[runlog.Run], waiting: Collection[str],
               machine_max: int, runs: list[runlog.Run] | None = None) -> Queue:
    """The queue of a project as merged, from its board, the run log and the line's limits (the stop rule); `runs`:
    the board's runs when the caller has read them already (board.runs_of). Only the Approved cards count, and an
    approved task is open: the board's own window reads no closed task's history. board.BoardError with no task
    settings."""
    built, settings, bindings = board_mod.load(project, board_mod.Filters(), runs=runs)
    default = str(project.catalog.actions["task.start"]["flow"])
    cards = [c for lane in built.lanes for c in lane.cards.get(board_mod.APPROVED, [])]
    name, cfg = project.cfg.project, dataclasses.replace(project.cfg.dispatch, flows=simple_flows(project))
    slots = runlog.Slots(cfg.max_parallel, machine_max, frozenset(waiting))
    return queue(cards, lambda kind: bindings.flow("task.start", kind, default), default, settings.kind_ids, cfg,
                 lambda pid, key: pid in project.processes
                 and not starts.check(project, pid, "engine", "task", key),
                 lambda pid: any(designscope.approves_design(project, e) for e in flow.plan(project, pid)),
                 slots.free(open_runs, name), slots.used(open_runs, name), slots.limit, limits.read(project).says())


def kept(run: runlog.Run, name: str) -> Any:
    """The run's latest kept JSON file of that name; None when there is none, {} when it is not JSON (an agent wrote
    it: the run it failed says so, its readers go on)."""
    for row in reversed(runlog.outputs(run.id)):
        if path := outputs.kept_file(run.id, row["seq"], name):
            try:
                return json.loads(path.read_text())
            except ValueError:
                return {}
    return None


def flow_id(project: sdlc.Project) -> str:
    """The project's dispatch flow: the one with a step that starts what the dispatch chose (its block's role
    `dispatch_start`), whatever it is called; a project's own before the factory's. "" when it has none."""
    def starts(pid: str, proc: Any) -> bool:
        return isinstance(proc, dict) and any(
            (block := project.blocks.get(str(s.get("block", "")))) is not None and block.role == "dispatch_start"
            for s in sdlc._all_steps(sdlc.process_steps(project, pid, proc)))
    found = sorted((pid in project.factory_flows, pid) for pid, proc in project.processes.items() if starts(pid, proc))
    return found[0][1] if found else ""


def passed_over(project: str, flow_id: str, at: dt.datetime) -> dict[str, str]:
    """Task -> why the last triage of the past day (by the dispatch flow `flow_id`) left it where it is: skipped by the
    agent, refused by the guard, or chosen and not started."""
    for run in runlog.each(project, process=flow_id, since=at - dt.timedelta(days=1)):
        if run.ended and (triage := kept(run, "triage.json")) is not None:
            if run.result != "ok":
                return {}
            since = runlog.parse_ts(run.started)
            begun = {r.subject for r in runlog.find(project, target="task", since=since)}  # started after all
            return {**{key: "it could not start: see dispatch's last run"
                       for s in triage["starts"] if (key := s["task"].lstrip("#")) not in begun},
                    **{str(s["task"]).lstrip("#"): f"passed over: {s['why']}" for s in triage.get("skipped", [])
                       if isinstance(s, Mapping) and s.get("task") and s.get("why")},
                    **(kept(run, "refused.json") or {})}
    return {}


def _shaped(item: Any) -> bool:
    return (isinstance(item, Mapping) and all(isinstance(item.get(k), str) for k in ("task", "level", "why"))
            and isinstance(item.get("flow", ""), str)
            and item["level"] in LEVELS and isinstance(item.get("flags"), list)
            and all(f in FLAGS for f in item["flags"]))


def route(task: Candidate, level: str) -> str:
    """The flow a task of this level takes when the triage names none: a complex one the first of its flows that shows a
    person the design, else its own (the first). "" when no flow of it may take it. A `simple_only` flow is never
    routed to: whether a simple task's ask fits one plainly is the triage's judgement."""
    if level == "complex":
        return next(iter(task.asks), "")
    return next((f for f in task.flows if f not in task.simple_only), "")


def check(triage: Any, now: Queue) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """The agent's triage against the queue as it is now: (the hand-overs that hold, task -> why it is refused).
    The judgement is the agent's; here are only the ceilings: a red flag makes a task complex, only a level within
    `auto_approve` skips the design approval, only a simple task that skips it may take a `simple_only` flow, and a
    complex one takes a flow that shows a person its design. A start that names no flow takes `route`'s."""
    if not (isinstance(triage, Mapping) and isinstance(triage.get("starts"), list)
            and all(_shaped(s) for s in triage["starts"]) and isinstance(triage.get("skipped", []), list)):
        raise DispatchError('triage.json is {"starts": [{"task", "level": ' + "|".join(LEVELS)
                            + ', "flags": [' + "|".join(FLAGS) + '], "why", "flow" (only a simple task\'s simple-only flow)}], '
                            '"skipped": [{"task", "why"}]}')
    ready = {c.key: c for c in now.ready}
    out: list[dict[str, Any]] = []
    refused: dict[str, str] = {}
    for item in triage["starts"]:
        key = item["task"].lstrip("#")
        level = "complex" if item["flags"] else item["level"]
        found = ready.pop(key, None)  # popped: a task named twice is started once
        if found is None:
            refused.setdefault(key, "not ready to start")
            continue
        pid = item.get("flow") or route(found, level)
        if not pid:
            refused[key] = f"{level}, and none of its flows shows anybody the design: use Start, by hand"
            continue
        skips = found.may_skip and bool(now.auto_approve) and LEVELS.index(level) <= LEVELS.index(now.auto_approve)
        if pid not in found.flows:
            refused[key] = f"flow `{pid}` is not one of {', '.join(found.flows)}"
        elif pid in found.simple_only and not (level == "simple" and skips):
            refused[key] = f"flow `{pid}` is only for a simple task with no red flag"
        elif level == "complex" and pid not in found.asks:
            refused[key] = (f"complex, and flow `{pid}` shows nobody the design: use "
                            f"{' or '.join(found.asks) or 'Start, by hand'}")
        elif len(out) >= now.free:
            refused[key] = "no free slot"
        else:
            flags = f" ({', '.join(item['flags'])})" if item["flags"] else ""
            out.append({"action": "task.start", "subject": key, "flow": pid, "level": level,
                        "data": {PREAPPROVED: "yes"} if skips else {},
                        "note": f"dispatch judged it {level}{flags}: {item['why']}"})
    return out, refused
