"""Production events: what the engine sees change in production, as events flows start on (docs/factory-sdlc.md,
docs/designs/deployments.md §4).

Each turn of delivery control (every minute, activities/delivery.py) reads every product some flow of which listens
for one of these, or whose support is on, the way the Production page reads it (production.read, through the same kept readings), and holds
each instance against what it saw before:

    production.down       its health became down (from anything better), and stayed so for two reads in a row
    production.degraded   its health became degraded (from healthy or unknown), and stayed so for two reads
    production.recovered  its health is healthy again after it was degraded or down, for two reads (unknown is none)
    rollout.failed        a rollout its record says failed, not told before
    rollout.succeeded     a rollout its record says went out healthy (deployed, or superseded since), not told before
    release.paused        its releases became paused (by a person, a flow or its deployer)

Once per change, never per read, and never on a clock: an event is a change of state, so a flapping instance is
held back by its debounce and by the open run, not by a timer:
- **Take stock per kind of reading.** A kind (health, pause, rollouts) is compared only once it was read before for
  that instance; its first good read is only recorded. A record unreadable at first and readable later sends none of
  its history.
- **Debounce.** A changed health counts once the next read confirms it, so one bad read is no event.
- **One at a time.** No event of a kind starts flows on an environment while a run an earlier one started there is open.
  A change either rule keeps from the flows is still sent to the project's support, whose case log joins it
  (`EmitInput.listeners`).
- **At least once, never twice.** Each event is kept in the engine's one outbox for news (`flows.owe`, the owed
  folder a run's news uses too) before what was seen moves (`<state>/production-events.v<N>/<project>.json`, the
  folder named by sfactory/stores.py, written whole and atomically), then sent (`flows.send_owed`). An event that
  couldn't be sent is sent again next turn, or by the upkeep pass, under the same id, which starts each listening
  flow at most once (flows.emit with an `id`). A rollout is news by its id: every rollout told (or taken stock of)
  is kept in `told` with its start, for the run-log retention (`retention_days`), so a read that widens (a record
  that lists its whole history when it can't find where to stop) sends none twice; an older engine's memory of the
  last window (`failed`, `healthy`) seeds it once, with every rollout that ended before that window's newest
  started. An older engine's `unsent` list is moved into the outbox once. A file that can't be read is set aside and
  the next turn takes stock again: said once in the action log, and a finding on the product's Production page.
Every event names its `environment` and `instance`, so a trigger `"on": "environment"` runs on it.

**What it holds is what a rollout reads** (workflows/rollout.py, `held`): each instance's rollouts by their record id,
its debounced health and its pause, for every product whose record takes requests, whether or not a flow listens. A
change to that tells the environment's rollout to `look`, kept like an event until it is sent (one with no rollout
there is dropped: nothing waits). So a rollout reads nothing itself and polls nothing: a read that fails is the feed's,
said in its status, and tried again at its next turn (pushed by the provider's hook, pulled at the feed's setting).
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from temporalio.service import RPCError, RPCStatusCode

from engine import ops, production, schedules
from engine.factory import events as factory_events
from engine.factory import identity, runlog, stores
from engine.models import RolloutCheck
from engine.readings import Readings
from engine.settings import EngineSettings
from engine.support import catalog

EVENTS = factory_events.PRODUCTION_EVENTS
WORSE = {"degraded": 1, "down": 2}  # health, by how bad: an event fires on getting worse into one of these
HEALTHY = ("deployed", "superseded")  # the outcomes of a rollout that went out healthy (merge/rollouts.py OUTCOMES)
HELD = ("health", "paused", "outcomes")  # what a rollout reads of an instance: a change to it is a look


def listening(processes: dict[str, dict[str, Any]], support: Any) -> set[str]:
    """The production events some flow of a project starts on, or its support (`[support]`, parsed) takes."""
    return catalog.wanted(processes, support) & set(EVENTS)


def seen_dir(settings: EngineSettings) -> Path:
    """What was seen, by project; the format's version is in the folder's name (sfactory/stores.py)."""
    folder: Path = stores.path(settings.state, "production-events")
    return folder


def state_path(settings: EngineSettings, project: str) -> Path:
    return seen_dir(settings) / f"{identity.slug(project)}.json"


def _key(r: Any) -> str:
    """A rollout by the record's own id, else by its release and when it started."""
    return str(r.id) if r.id else f"{r.version}@{r.started}"


def _at(when: Any) -> datetime | None:
    """A record's ISO time (one without a zone is UTC); None when it can't be read."""
    try:
        at = datetime.fromisoformat(str(when))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _recent(started: str, cutoff: datetime) -> bool:
    """A rollout that started inside the retention: older is neither news nor kept, so the two never disagree."""
    at = _at(started)
    return at is None or at >= cutoff  # a time that can't be read is kept, never dropped


def _seed(rollouts: list[Any], window: list[str], now: datetime) -> dict[str, str]:
    """`told` for a file from before it: what an older engine's last window (`failed`, `healthy`) already told, each with
    its start from the read (else `now`), and every rollout of the read that ended before the newest of that window
    started: it was past when the window was written (the read widens at an engine switch, the upgrade among them, and
    lists the whole history), so it is not news. A rollout that ends after that start is news, sent once."""
    here = {_key(r): r for r in rollouts}
    told = {i: str(here[i].started) if i in here else now.isoformat() for i in window}
    newest = max((at for i in window if i in here and (at := _at(here[i].started)) is not None), default=None)
    if newest is None:
        return told
    for r in rollouts:
        ended = _at(getattr(r, "ended", None) or r.started)
        if ended is not None and ended < newest:
            told.setdefault(_key(r), str(r.started))
    return told


def changes(views: Iterable[Any], state: dict[str, Any], now: datetime, kept: timedelta,
            quiet: Callable[[str, str], bool] = lambda event, environment: False
            ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(the events to send, each with its id, `"flows": False` on one that starts none; the state after) for a
    product's instances (production.InstanceView) against the state before ({"seen": by instance key}); the state's
    `looks` gains each environment where what a rollout reads changed (HELD). `kept` is the retention
    (`settings.retention_days`): how far back a rollout can be news and a told id is remembered.
    `quiet(event, environment)`: an earlier event's run is still open there. Pure: nothing is read or written here."""
    seen = dict(state.get("seen", {}))
    out: list[dict[str, Any]] = []
    at = now.isoformat(timespec="seconds")

    def send(key: str, name: str, discriminator: str, data: dict[str, str]) -> None:
        ev: dict[str, Any] = {"id": f"{name}:{key}:{discriminator}", "event": name, "data": data, "at": at}
        if quiet(name, data["environment"]):
            ev["flows"] = False
        out.append(ev)

    looks = list(state.get("looks", []))
    for v in views:
        inst = v.instance
        mine = dict(seen.get(inst.key, {}))
        before = {k: mine.get(k) for k in HELD}
        mine["probe"] = v.health is not None
        base = {"environment": inst.environment, "instance": inst.name}
        health = v.health.value if v.health is not None and not v.health.error else None
        if health is not None:
            state_now = health.state
            if "health" not in mine:  # its first good read: take stock
                mine["health"], mine["last"] = state_now, state_now
                mine["bad"] = state_now if state_now in WORSE else ""
            else:
                confirmed = state_now == mine["last"]  # the read before said the same: not a blip
                mine["last"] = state_now
                mine.pop("agree", None)  # an older engine's count of reads that agreed
                was = mine["health"]
                if confirmed and state_now != was:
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
            cutoff = now - kept
            failed = [r for r in rollouts if r.outcome == "failed" and _recent(str(r.started), cutoff)]
            healthy = [r for r in rollouts if r.outcome in HEALTHY and _recent(str(r.started), cutoff)]
            told: dict[str, str] | None = mine.get("told")  # id -> start, of each rollout sent or taken stock of
            if told is None and ("failed" in mine or "healthy" in mine):  # a file from before `told`: what it already told
                told = _seed(list(rollouts), [*mine.get("failed", ()), *mine.get("healthy", ())], now)
            have = {k: s for k, s in (told or {}).items() if _recent(s, cutoff)}
            for r in (*reversed(failed), *reversed(healthy)):
                if told is not None and _key(r) not in have:
                    if r.outcome == "failed":
                        send(inst.key, "rollout.failed", _key(r),
                             {**base, "release": r.release, "version": r.version, "says": r.says, "url": r.url})
                    else:
                        send(inst.key, "rollout.succeeded", _key(r),
                             {**base, "release": r.release, "version": r.version, "url": r.url})
                have[_key(r)] = str(r.started)  # a duplicate in this very read is told once too
            mine["told"] = have
            for old in ("failed", "healthy", "succeeded"):  # an older engine's memory of the last window
                mine.pop(old, None)
            mine["outcomes"] = {_key(r): r.outcome for r in rollouts}
        seen[inst.key] = mine
        if {k: mine.get(k) for k in HELD} != before and inst.environment not in looks:
            looks.append(inst.environment)
    return out, {"seen": seen, "looks": looks}


async def _with_asked(client: Any, root: Path, p: Any, said: list[str]) -> list[Any]:
    """The product's instance views, each holding every rollout its environment's running rollout asked of it: one
    the record's listing no longer holds (newer deployments came since) is read by its id. What can't be read is said;
    the rollout waits, and the next turn reads it again."""
    record = production.RECORDS[p.deploy.record]
    if "request" not in record.can:
        return list(p.instances)
    asked: dict[str, str] = {}
    for env in p.deploy.environments:
        try:
            run = await production.rollout_run(client, p.project, env.name)
        except Exception as e:  # noqa: BLE001 — the engine read failed: said, and read again next turn
            said.append(f"{p.project}/{env.name}: its rollout not read: {str(e)[:200]}")
            continue
        if run is not None and run.outcome == "running":
            asked.update(run.asked)
    views = []
    for v in p.instances:
        rid = asked.get(v.instance.key)
        listed = v.rollouts.value if not v.rollouts.error else None
        if rid and listed is not None and all(r.id != rid for r in listed):
            try:
                found = await asyncio.to_thread(record.rollout, root, v.instance.record_name, rid)
            except Exception as e:  # noqa: BLE001 — GitHub, the record: said, and read again next turn
                said.append(f"{p.project}/{v.instance.key}: rollout {rid} not read: {str(e)[:200]}")
                found = None
            if found is not None:
                v = replace(v, rollouts=replace(v.rollouts, value=[*listed, found]))
        views.append(v)
    return views


def held(settings: EngineSettings, project: str, key: str, rollout: str) -> RolloutCheck:
    """What the feed holds of instance `key` for the rollout `rollout` (its record id): its outcome ("none" until the
    feed has read it), the instance's debounced health ("unchecked" with no probe, "unknown" while its probe can't
    be read) and its pause. Read from the engine's own state, never from the record."""
    path = state_path(settings, project)
    try:
        mine = json.loads(path.read_text()).get("seen", {}).get(key, {}) if path.is_file() else {}
    except ValueError:
        mine = {}  # set aside by the next turn, which takes stock again
    health = mine.get("health") or ("unknown" if mine.get("probe") else "unchecked")
    return RolloutCheck(outcome=mine.get("outcomes", {}).get(rollout, "none"), health=health,
                        paused=mine.get("paused") or "")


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


async def _look(client: Any, project: str, environment: str) -> None:
    """Tell the environment's rollout what it reads changed; none there (or ended): nothing waits for it."""
    from engine.workflows.rollout import RolloutWorkflow, rollout_id
    try:
        await client.get_workflow_handle(rollout_id(project, environment)).signal(RolloutWorkflow.look)
    except RPCError as e:
        if e.status != RPCStatusCode.NOT_FOUND:
            raise


async def watch(client: Any, settings: EngineSettings, readings: Readings) -> list[str]:
    """One turn: every product a flow listens to production for, or whose record takes requests (a rollout reads what
    is held of it), read, its changes kept, then every event owed, sent, and every look. One product's failure
    is said and never stops the others."""
    from engine.activities import flows as flow_acts
    from engine.models import EmitInput, EmitResult

    def wanted() -> dict[str, tuple[Path, bool]]:
        out = {}
        for root in settings.repo_paths():
            repo = schedules.read_committed(root)  # kept per commit: the turn's other reads share it
            if repo.problem is None and repo.cfg is not None and repo.cfg.deploy.declared:
                listens = bool(listening(repo.processes, repo.cfg.support))
                if listens or "request" in production.RECORDS[repo.cfg.deploy.record].can:
                    out[repo.project] = (repo.root, listens)
        return out

    roots = await asyncio.to_thread(wanted)
    if not roots:
        return []
    prod = await asyncio.to_thread(production.read, settings, readings, None, lambda project, d: project in roots,
                                   False)
    said: list[str] = []
    owed: list[tuple[str, str]] = []  # (its id, what it is) of each event this turn kept to send
    for p in prod.products:
        if p.problem or p.project not in roots:
            continue
        try:
            root, listens = roots[p.project]
            path = state_path(settings, p.project)
            before = await asyncio.to_thread(_read, settings, path, p.project)
            quiet = await asyncio.to_thread(_open_runs_of, p.project)
            views = await _with_asked(client, root, p, said)
            events, state = changes(views, before, datetime.now(timezone.utc), timedelta(days=settings.retention_days),
                                    quiet)
            events = events if listens else []  # held for its rollouts only: no flow takes them
            for ev in [*before.get("unsent", []), *events]:  # an older engine's unsent news, moved once, and the new
                where = f"{p.project}/{ev['data']['environment']}/{ev['data']['instance']}"
                if ev in events:
                    ops.log_action(settings, "engine", "production-event", where, None, ev["event"])
                await asyncio.to_thread(flow_acts.owe, settings, EmitInput(
                    event=ev["event"], repo=str(root), data=ev["data"], id=ev["id"], at=ev.get("at", ""),
                    listeners=ev.get("flows", True)))  # kept before what was seen moves: sent at least once
                owed.append((ev["id"], f"{where}: {ev['event']}"))  # said as before: what it started, or why not
            _write(path, state)
            waiting = []
            for environment in state["looks"]:
                try:
                    await _look(client, p.project, environment)
                except Exception as e:  # noqa: BLE001 — kept, and sent again next turn
                    waiting.append(environment)
                    said.append(f"{p.project}/{environment}: look not sent yet: {str(e)[:200]}")
            if waiting != state["looks"]:
                _write(path, {**state, "looks": waiting})
        except Exception as e:  # noqa: BLE001 — one product's failure is said; the others go on
            said.append(f"{p.project}: production events not read: {str(e)[:300]}")
    # Every product's news through the one outbox (flows.owed_folder), this turn's and what an earlier turn could not
    # send: each under its own id, so a second send starts nothing twice; what fails stays owed for the next turn.
    sent = await flow_acts.send_owed(client, settings)
    for event_id, what in owed:
        done = sent.get(event_id, "still owed: sent at the next pass")
        said.append(f"{what}, started {len(done.started)}" + (f" ({done.stopped})" if done.stopped else "")
                    if isinstance(done, EmitResult) else f"{what} not sent yet: {done}")
    return said
