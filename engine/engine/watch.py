"""Production events: what the engine sees change in production, as events flows start on (docs/factory-sdlc.md,
docs/designs/deployments.md §4).

Each turn of delivery control (every minute, activities/delivery.py) reads every product some flow of which listens
for one of these, or whose support is on, the way the Production page reads it (production.read, through the same kept readings), and holds
each instance against what it saw before:

    production.down       its health became down (from anything better), and stayed so for two reads in a row
    production.degraded   its health became degraded (from healthy or unknown), and stayed so for two reads
    production.recovered  its health is healthy again after it was degraded or down, for two reads (unknown is none)
    rollout.failed        a rollout its record says failed, not seen failed before
    rollout.succeeded     the first rollout deployed after one that failed
    release.paused        its releases became paused (by a person, a flow or its deployer)

Once per change, never per read, and never a storm:
- **Take stock per kind of reading.** A kind (health, pause, rollouts) is compared only once it was read before for
  that instance; its first good read is only recorded. A record unreadable at first and readable later sends none of
  its history.
- **Debounce.** A worse health counts once two reads in a row agree on it, so one bad read is no event.
- **Cool-down.** One event of a kind per instance per COOL_DOWN starts flows.
- **One at a time.** No event of a kind starts flows on an environment while a run an earlier one started there is open.
  A change either rule keeps from the flows is still sent to the project's support, whose case log joins it
  (`EmitInput.listeners`).
- **At least once, never twice.** What was seen, and each event not yet sent, is kept in the engine's state
  (`<state>/production-events.v<N>/<project>.json`, the folder named by sfactory/stores.py, written whole and
  atomically) before anything is sent. An event that couldn't be sent is sent again next turn, under the same id,
  which starts each listening flow at most once (flows.emit with an `id`). A file that can't be read is set aside and the next turn takes stock again: said once
  in the action log, and a finding on the product's Production page.
Every event names its `environment` and `instance`, so a trigger `"on": "environment"` runs on it.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from engine import ops, production, schedules
from engine.factory import events as factory_events
from engine.factory import identity, runlog, stores
from engine.readings import Readings
from engine.settings import EngineSettings
from engine.support import catalog

EVENTS = factory_events.PRODUCTION_EVENTS
WORSE = {"degraded": 1, "down": 2}  # health, by how bad: an event fires on getting worse into one of these
AGREE = 2  # reads in a row that must agree on a worse health before it counts
COOL_DOWN = timedelta(minutes=30)  # per instance and kind of event
FAILED_KEPT = 20  # failed rollouts remembered per instance (a record lists its newest 8)


def listening(processes: dict[str, dict[str, Any]], support: Any) -> set[str]:
    """The production events some flow of a project starts on, or its support (`[support]`, parsed) takes."""
    return catalog.wanted(processes, support) & set(EVENTS)


def seen_dir(settings: EngineSettings) -> Path:
    """What was seen, by project; the format's version is in the folder's name (sfactory/stores.py)."""
    folder: Path = stores.path(settings.state, "production-events")
    return folder


def state_path(settings: EngineSettings, project: str) -> Path:
    return seen_dir(settings) / f"{identity.slug(project)}.json"


def _failed_key(r: Any) -> str:
    """A failed rollout by the record's own id, else by its release and when it started."""
    return str(r.id) if r.id else f"{r.version}@{r.started}"


def changes(views: Iterable[Any], state: dict[str, Any], now: datetime,
            quiet: Callable[[str, str], bool] = lambda event, environment: False
            ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(the events to send, each with its id, `"flows": False` on one that starts none; the state after) for a product's instances (production.InstanceView)
    against the state before ({"seen": by instance key, "sent": instance key → event → when}). `quiet(event,
    environment)`: an earlier event's run is still open there. Pure: nothing is read or written here."""
    seen, sent = dict(state.get("seen", {})), {k: dict(v) for k, v in state.get("sent", {}).items()}
    out: list[dict[str, Any]] = []
    at = now.isoformat(timespec="seconds")

    def send(key: str, name: str, discriminator: str, data: dict[str, str]) -> None:
        last = sent.get(key, {}).get(name)
        ev: dict[str, Any] = {"id": f"{name}:{key}:{discriminator}", "event": name, "data": data, "at": at}
        if last and now - datetime.fromisoformat(last) < COOL_DOWN or quiet(name, data["environment"]):
            ev["flows"] = False
        else:
            sent.setdefault(key, {})[name] = at
        out.append(ev)

    for v in views:
        inst = v.instance
        mine = dict(seen.get(inst.key, {}))
        base = {"environment": inst.environment, "instance": inst.name}
        health = v.health.value if v.health is not None and not v.health.error else None
        if health is not None:
            state_now = health.state
            if "health" not in mine:  # its first good read: take stock
                mine["health"], mine["last"], mine["agree"] = state_now, state_now, AGREE
                mine["bad"] = state_now if state_now in WORSE else ""
            else:
                mine["agree"] = mine["agree"] + 1 if state_now == mine["last"] else 1
                mine["last"] = state_now
                was = mine["health"]
                if mine["agree"] >= AGREE and state_now != was:
                    mine["health"] = state_now
                    if WORSE.get(state_now, 0) > WORSE.get(was, 0):
                        send(inst.key, f"production.{state_now}", at,
                             {**base, "health": state_now, "was": was, "says": health.says})
                    elif state_now == "healthy" and mine.get("bad"):  # also by way of unknown, which says nothing
                        send(inst.key, "production.recovered", at, {**base, "health": state_now, "was": mine["bad"]})
                    mine["bad"] = state_now if state_now in WORSE else "" if state_now == "healthy" else mine.get("bad", "")
        paused = v.paused.value if v.paused is not None and not v.paused.error else None
        if paused is not None:
            if "paused" in mine and paused and not mine["paused"]:
                send(inst.key, "release.paused", at, {**base, "reason": paused})
            mine["paused"] = paused
        rollouts = v.rollouts.value if not v.rollouts.error else None
        if rollouts is not None:
            failed = [r for r in rollouts if r.outcome == "failed"]
            if "failed" in mine:
                for r in reversed(failed):
                    if _failed_key(r) not in mine["failed"]:
                        send(inst.key, "rollout.failed", _failed_key(r),
                             {**base, "release": r.release, "version": r.version, "says": r.says, "url": r.url})
            ended = next((r for r in rollouts if r.outcome in ("failed", "deployed")), None)  # the newest first
            last = _failed_key(failed[0]) if failed else next(iter(mine.get("failed", [])), "")
            if ended is not None and ended.outcome == "deployed" and last and mine.get("succeeded") != last:
                if "failed" in mine:
                    send(inst.key, "rollout.succeeded", _failed_key(ended),
                         {**base, "release": ended.release, "version": ended.version, "url": ended.url})
                mine["succeeded"] = last  # the failed one it came after: said once
            keys = [_failed_key(r) for r in failed]
            mine["failed"] = (keys + [k for k in mine.get("failed", []) if k not in keys])[:FAILED_KEPT]
        seen[inst.key] = mine
    return out, {"seen": seen, "sent": sent, "unsent": list(state.get("unsent", []))}


def _write(path: Path, state: dict[str, Any]) -> None:
    """The whole state, atomically: a crash leaves the old file or the new one, never half of one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
    os.replace(tmp, path)


def _read(settings: EngineSettings, path: Path, project: str) -> dict[str, Any]:
    """The state before; nothing before the first turn. One that can't be read (a disk fault) is set aside, said
    once, and the turn takes stock again."""
    if not path.is_file():
        return {}
    try:
        state: dict[str, Any] = json.loads(path.read_text())
        return state
    except (OSError, ValueError) as e:
        aside = path.with_name(f"{path.stem}.unreadable-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.json")
        os.replace(path, aside)
        ops.log_action(settings, "engine", "production-events", project, None,
                       f"its record of what was seen couldn't be read ({str(e)[:200]}): set aside as {aside.name}; "
                       "taking stock again")
        return {}


def findings(settings: EngineSettings, project: str) -> list[str]:
    """What the Production page says about this watch: a record of what was seen that couldn't be read."""
    folder = seen_dir(settings)
    set_aside = sorted(folder.glob(f"{identity.slug(project)}.unreadable-*.json")) if folder.is_dir() else []
    if not set_aside:
        return []
    when = set_aside[-1].stem.rsplit("-", 1)[-1]
    return [f"The engine's record of what it saw in production couldn't be read ({when[:8]}): it took stock again, "
            f"so a change in between sent no event. The unreadable file is kept as {set_aside[-1].name}."]


def _open_runs_of(project: str) -> Callable[[str, str], bool]:
    open_ = [r for r in runlog.open_runs() if r.project == project and r.target == "environment" and r.event]
    return lambda event, environment: any(r.event == event and r.subject == environment for r in open_)


async def watch(client: Any, settings: EngineSettings, readings: Readings) -> list[str]:
    """One turn: every product a flow listens to production for, read, its changes kept, then every event not yet
    sent, sent. One product's failure is said and never stops the others."""
    from engine.activities import flows as flow_acts
    from engine.models import EmitInput

    def wanted() -> dict[str, Path]:
        out = {}
        for root in settings.repo_paths():
            repo = schedules.read_committed(root)  # kept per commit: the turn's other reads share it
            if repo.problem is None and repo.cfg is not None and repo.cfg.deploy.declared \
                    and listening(repo.processes, repo.cfg.support):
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
            path = state_path(settings, p.project)
            before = await asyncio.to_thread(_read, settings, path, p.project)
            quiet = await asyncio.to_thread(_open_runs_of, p.project)
            events, state = changes(p.instances, before, datetime.now(timezone.utc), quiet)
            for ev in events:
                where = f"{p.project}/{ev['data']['environment']}/{ev['data']['instance']}"
                ops.log_action(settings, "engine", "production-event", where, None, ev["event"])
            state["unsent"] += events
            _write(path, state)  # before sending: an event is kept until it is sent
            left = []
            for ev in state["unsent"]:
                where = f"{p.project}/{ev['data']['environment']}/{ev['data']['instance']}"
                try:
                    started = await flow_acts.emit(client, settings, EmitInput(
                        event=ev["event"], repo=str(roots[p.project]), data=ev["data"], id=ev["id"],
                        at=ev.get("at", ""), listeners=ev.get("flows", True)))
                except Exception as e:  # noqa: BLE001 — kept, and sent again next turn under the same id
                    left.append(ev)
                    said.append(f"{where}: {ev['event']} not sent yet: {str(e)[:200]}")
                    continue
                said.append(f"{where}: {ev['event']}, started {len(started.started)}"
                            + (f" ({started.stopped})" if started.stopped else ""))
            if left != state["unsent"]:
                _write(path, {**state, "unsent": left})
        except Exception as e:  # noqa: BLE001 — one product's failure is said; the others go on
            said.append(f"{p.project}: production events not read: {str(e)[:300]}")
    return said
