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

from dataclasses import dataclass

from .model import Health, Job, Pipeline, State, Stuck, Target

MAX_ATTEMPTS = 3  # a run re-run twice and still stuck is left for a person: CI control never loops on it


REFUSAL_HOLD = 3 * 3600.0  # a target that refused jobs on billing stays down this long after the last refusal (a person must fix it)


def hold_refused(health: dict[str, Health], refused_at: dict[str, float], now: float,
                 hold: float = REFUSAL_HOLD) -> tuple[dict[str, Health], dict[str, float]]:
    """Health with a billing refusal remembered. The refusal is read from recent failed runs, and those stop being evidence once CI
    has moved away and the runs are rescued or age out: the target then looks healthy with nothing having proved it, CI moves
    back, the next runs are refused, and CI flaps. So a refusal marks the target down for `hold` after the last one seen (one
    trial per hold instead of one every few minutes). Returns the health and the refusals still remembered."""
    seen = {name: at for name, at in refused_at.items() if now - at < hold}
    out = dict(health)
    for name, h in health.items():
        if h.refused:
            seen[name] = now
        elif name in seen and h.ok:
            ago, left = round((now - seen[name]) / 60), max(1, round((hold - (now - seen[name])) / 60))
            out[name] = Health(name, False, f"GitHub refused its runs on billing {ago} min ago (Actions minutes or the spending "
                                            f"limit); CI tries it again in about {left} min", refused=True)
    return out, seen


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
    workflow on its branch (re-running an older one could cancel the newer one, and its result is stale), and only
    below MAX_ATTEMPTS."""
    newest: dict[tuple[str, str], Pipeline] = {}
    for p in pipelines:
        key = (p.workflow, p.branch)
        if key not in newest or (p.created or 0.0) > (newest[key].created or 0.0):
            newest[key] = p
    seen: dict[str, Pipeline] = {}
    for s in found:
        p = s.pipeline
        last = newest.get((p.workflow, p.branch))
        if s.rescue and p.id not in seen and last is not None and last.id == p.id and p.attempt < MAX_ATTEMPTS:
            seen[p.id] = p
    return list(seen.values())
