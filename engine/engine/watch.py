"""Production events: what the engine sees change in production, as events flows start on (docs/factory-sdlc.md,
docs/designs/deployments.md §4).

Each turn of delivery control (every minute, activities/delivery.py) reads every product some flow of which listens
for one of these, the way the Production page reads it (production.read, through the same kept readings), and holds
each instance against what it saw last:

    production.down       its health became down (from anything better)
    production.degraded   its health became degraded (from healthy, unknown or not read)
    rollout.failed        a rollout its record says failed, not seen failed before
    release.paused        its releases became paused (by a person, a flow or its deployer)

Each fires once per change, never per read: what was seen is kept in the engine's state
(`<state>/production-events.v1/<project>.json`, its format's version in its name), written before the events are sent, so a later turn, a restart or a
retry never sends one twice. The first read of an instance only takes stock. A read that failed changes nothing.
Every event names its `environment` and `instance`, so a trigger `"on": "environment"` runs on it; each is in the
action log (who `engine`).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from engine import ops, production, schedules
from engine.factory import events as factory_events
from engine.factory import flow as factory_flow
from engine.factory import identity
from engine.readings import Readings
from engine.settings import EngineSettings

EVENTS = factory_events.PRODUCTION_EVENTS
WORSE = {"degraded": 1, "down": 2}  # health, by how bad: an event fires on getting worse into one of these
FAILED_KEPT = 20  # failed rollouts remembered per instance (a record lists its newest 8)


def listening(processes: dict[str, dict[str, Any]]) -> set[str]:
    """The production events some flow of a project starts on."""
    found: set[str] = factory_flow.events_listened(processes) & set(EVENTS)
    return found


SEEN_DIR = "production-events.v1"  # what was seen, by project; the format's version is in the folder's name


def _state(path: Path) -> dict[str, Any]:
    """What was seen of a project's instances; nothing before its first turn."""
    if not path.is_file():
        return {}
    data: dict[str, Any] = json.loads(path.read_text())
    return data


def changes(views: Iterable[Any], seen: dict[str, Any]) -> tuple[list[tuple[str, dict[str, str]]], dict[str, Any]]:
    """(the events to send, what is seen now) for a product's instances (production.InstanceView) against what was
    seen before, by instance key. Pure: nothing is read or written here."""
    events: list[tuple[str, dict[str, str]]] = []
    now = dict(seen)
    for v in views:
        inst = v.instance
        before = seen.get(inst.key)
        mine = dict(before or {})
        base = {"environment": inst.environment, "instance": inst.name}
        health = v.health.value if v.health is not None and not v.health.error else None
        if health is not None:
            was = str(mine.get("health", ""))
            mine["health"] = health.state
            if before is not None and WORSE.get(health.state, 0) > WORSE.get(was, 0):
                events.append((f"production.{health.state}",
                               {**base, "health": health.state, "was": was or "not read", "says": health.says}))
        paused = v.paused.value if v.paused is not None and not v.paused.error else None
        if paused is not None:
            mine["paused"] = paused
            if before is not None and paused and not before.get("paused"):
                events.append(("release.paused", {**base, "reason": paused}))
        rollouts = v.rollouts.value if not v.rollouts.error else None
        if rollouts is not None:
            failed = [r for r in rollouts if r.outcome == "failed"]
            known = list(mine.get("failed", []))
            if before is not None:
                events += [("rollout.failed", {**base, "release": r.release, "version": r.version, "says": r.says,
                                               "url": r.url})
                           for r in reversed(failed) if (r.id or r.version) not in known]
            mine["failed"] = ([r.id or r.version for r in failed]
                              + [k for k in known if k not in {r.id or r.version for r in failed}])[:FAILED_KEPT]
        now[inst.key] = mine
    return events, now


async def watch(client: Any, settings: EngineSettings, readings: Readings) -> list[str]:
    """One turn: every product a flow listens to production for, read, its changes sent as events once. One
    product's failure is said and never stops the others."""
    from engine.activities import flows as flow_acts
    from engine.models import EmitInput

    def wanted() -> dict[str, Path]:
        out = {}
        for root in settings.repo_paths():
            repo = schedules.read_committed(root)
            if repo.problem is None and repo.cfg is not None and repo.cfg.deploy.declared and listening(repo.processes):
                out[repo.project] = repo.root
        return out

    roots = await asyncio.to_thread(wanted)
    if not roots:
        return []
    prod = await asyncio.to_thread(production.read, settings, readings, None, lambda project, d: project in roots,
                                   False)
    said = []
    for p in prod.products:
        if p.problem or p.project not in roots:
            continue
        try:
            path = settings.state / SEEN_DIR / f"{identity.slug(p.project)}.json"
            events, now = changes(p.instances, _state(path))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(now, indent=1, sort_keys=True))  # before sending: never sent twice
            for name, data in events:
                where = f"{p.project}/{data['environment']}/{data['instance']}"
                ops.log_action(settings, "engine", "production-event", where, None, name)
                started = await flow_acts.emit(client, settings, EmitInput(event=name, repo=str(roots[p.project]),
                                                                           data=data))
                said.append(f"{where}: {name}, started {len(started.started)}"
                            + (f" ({started.stopped})" if started.stopped else ""))
        except Exception as e:  # noqa: BLE001 — one product's failure is said; the others go on
            said.append(f"{p.project}: production events not read: {str(e)[:300]}")
    return said
