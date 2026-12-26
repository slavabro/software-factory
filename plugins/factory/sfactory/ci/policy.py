"""Where CI should run, and what is stuck: pure decisions over the model, for any CI system.

**The order.** A project lists its targets in order of preference (`[ci] order`, or a live order set from the Desk).
CI runs on the first target that is healthy. A target in use that goes down keeps CI for `fail_over` seconds, unless the CI system refuses it (billing): then at once (a pool
rebuilding its image, a blip on GitHub's side) before CI moves to the next healthy one; when a target earlier in the
order is healthy again, CI moves back at once. When none is healthy, CI stays where it is: jobs wait in the queue
rather than run nowhere.

**Stuck.** A job queued longer than `stall` seconds is stuck when nothing will take it: its target is no longer where
CI runs (re-running the pipeline places it again: a rescue), its target is down, or no target of the project carries
its labels. A job the CI system refused (billing) is stuck too, and is rescued once CI runs somewhere else.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .model import Health, Job, Kind, Pipeline, State, Stuck, Target

def refusals(pipelines: list[Pipeline], targets: dict[str, Target]) -> tuple[dict[str, float], dict[str, float]]:
    """(refused, started): for each of the CI system's own targets, when the newest run read was made that had a job
    there the CI system refused to start (billing), and the newest that had a job there a runner took."""
    refused: dict[str, float] = {}
    started: dict[str, float] = {}
    for p in pipelines:
        for name, t in targets.items():
            if t.kind is not Kind.HOSTED:
                continue
            mine = [j for j in p.jobs or () if set(j.labels) & set(t.light + t.heavy)]
            at = p.created or 0.0
            if any(j.refused for j in mine):
                refused[name] = max(at, refused.get(name, at))
            if any(j.runner and not j.refused for j in mine):
                started[name] = max(at, started.get(name, at))
    return refused, started


def hold_refused(health: dict[str, Health], refused: dict[str, float], started: dict[str, float],
                 held: dict[str, float], seen: dict[str, float], now: float,
                 retry: float) -> tuple[dict[str, Health], dict[str, float], dict[str, float]]:
    """Health with each billing refusal held as a state. A refusal not seen before (`seen`: the newest one counted,
    by when its run was made) holds its target from `now`; the hold ends when a run there newer than the refusal
    starts, when a person sets the order (control.use clears `held`), or after `retry` seconds, when the target is
    tried once: GitHub says nothing when a spending limit is raised or a billing cycle resets, and a target CI moved
    away from gets no run that could show it. Returns the health and the holds and refusals counted, to keep."""
    held, seen, out = dict(held), dict(seen), dict(health)
    for name, h in health.items():
        if name in refused and refused[name] > seen.get(name, float("-inf")):
            held[name], seen[name] = now, refused[name]
        if name in held and started.get(name, float("-inf")) > seen.get(name, float("-inf")):
            del held[name]  # a run there started since it was refused: it works again
        if name in held and now < held[name] + retry:
            again = time.strftime("%H:%M", time.localtime(held[name] + retry))
            out[name] = Health(name, False, f"GitHub refused its runs on billing (Actions minutes or the spending "
                                            f"limit); CI tries there again at {again}, or now if you set the order",
                               refused=True)
    return out, held, seen


@dataclass(frozen=True)
class Decision:
    target: str
    why: str
    moved: bool  # differs from the current target


def choose(order: tuple[str, ...], health: dict[str, Health], current: str, down_since: float | None, now: float,
           fail_over: float) -> Decision:
    """The target new runs should go to. `down_since`: since when the current target has been down (None: it isn't,
    or it has no record yet)."""
    healthy = [t for t in order if health.get(t) is not None and health[t].ok]
    best = healthy[0] if healthy else ""
    if current not in order:
        target = best or order[0]
        why = (f"{target} is the first healthy target in the order" if best
               else f"no target is healthy; jobs wait for {target}, the first in the order")
        return Decision(target, why, target != current)
    current_ok = health.get(current) is not None and health[current].ok
    if current_ok:
        if best and order.index(best) < order.index(current):
            return Decision(best, f"{best} comes first in the order and is healthy again", True)
        return Decision(current, f"{current} is healthy ({health[current].why})", False)
    reason = health[current].why if current in health else "its health could not be read"
    if best and order.index(best) < order.index(current):
        return Decision(best, f"{best} comes first in the order and is healthy; {current} is down ({reason})", True)
    down_for = now - down_since if down_since is not None else 0.0
    # the grace is for a blip or a pool rebuilding its image; a target the CI system refuses to start jobs on (billing) is not
    # coming back by waiting, so CI moves to the next healthy one at once
    if down_for < fail_over and not (current in health and health[current].refused):
        left = max(1, round((fail_over - down_for) / 60))
        return Decision(current, f"{current} is down ({reason}); CI moves in about {left} min if it stays down", False)
    others = [t for t in healthy if t != current]
    if not others:
        return Decision(current, f"{current} is down ({reason}) and no other target is healthy: jobs wait", False)
    return Decision(others[0], f"{current} has been down for {round(down_for / 60)} min ({reason})", True)


def target_of(job: Job, targets: dict[str, Target]) -> str:
    """The target whose labels the job asked for ("" when none of the project's targets carries them)."""
    asked = set(job.labels)
    for t in targets.values():
        if asked and (asked == set(t.light) or asked == set(t.heavy)):
            return t.name
    return ""


def stuck(pipelines: list[Pipeline], targets: dict[str, Target], health: dict[str, Health], current: str,
          now: float, stall: float) -> list[Stuck]:
    out: list[Stuck] = []
    for p in pipelines:
        for job in p.jobs or ():
            if job.state is State.QUEUED and (job.waited(now) or 0.0) >= stall:
                out.append(_queued(p, job, targets, health, current, now))
            elif job.refused and p.state is State.FAILED:
                here = current and health.get(current) is not None and health[current].ok
                where = target_of(job, targets)
                rescue = bool(here and where != current)
                fix = (f"re-run it: CI now runs on {current}" if rescue else
                       "move CI to a target that can run it (the Desk's CI page), or add Actions credit")
                out.append(Stuck(p, job, f"the CI system refused it: {job.refused}", fix, rescue))
    return out


def _queued(p: Pipeline, job: Job, targets: dict[str, Target], health: dict[str, Health], current: str,
            now: float) -> Stuck:
    minutes = round((job.waited(now) or 0.0) / 60)
    where = target_of(job, targets)
    if not where:
        return Stuck(p, job, f"queued {minutes} min for labels {', '.join(job.labels) or '(none)'}, which no target "
                             "of this project carries", "re-run it: the router places it again", True)
    if current and where != current:
        return Stuck(p, job, f"queued {minutes} min on {where}, where CI no longer runs",
                     f"re-run it: it goes to {current}", True)
    h = health.get(where)
    if h is not None and not h.ok:
        return Stuck(p, job, f"queued {minutes} min on {where}: {h.why}",
                     f"bring {where} back, or put another target first in the order", False)
    return Stuck(p, job, f"queued {minutes} min on {where}, which is healthy but has not taken it",
                 "wait for a free runner, or add runners", False)


def rescues(found: list[Stuck], pipelines: list[Pipeline]) -> list[Pipeline]:
    """The pipelines to re-run: those with a stuck job a re-run would place again, each once, only the newest of its
    workflow on its branch (re-running an older one could cancel the newer one, and its result is stale), and only on
    its first attempt (the CI system's own count): a re-run stuck again is a person's, so CI control never loops."""
    newest: dict[tuple[str, str], Pipeline] = {}
    for p in pipelines:
        key = (p.workflow, p.branch)
        if key not in newest or (p.created or 0.0) > (newest[key].created or 0.0):
            newest[key] = p
    seen: dict[str, Pipeline] = {}
    for s in found:
        p = s.pipeline
        last = newest.get((p.workflow, p.branch))
        if s.rescue and p.id not in seen and last is not None and last.id == p.id and p.attempt <= 1:
            seen[p.id] = p
    return list(seen.values())
