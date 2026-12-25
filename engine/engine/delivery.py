"""Continuous delivery: what ships next into each environment, and the loop that ships it (docs/designs/deployments.md
§4). One decision, `decide`, read by every face: the Desk and the API show it, and the engine's delivery control
(every minute, workflows/delivery.py) starts the rollouts it says ship by themselves.

Into each environment, in `order`:
- **What comes in.** The first environment takes the newest release that passed CI (releases.py, by `release`); each
  later one takes the release the environment before it runs on every instance, healthy, past its bake time, read
  from its record (which outlives any workflow run). Build once, promote the same release.
- **When it goes.** Its gate (policy.py): one whose option is `alone` (auto) ships it at once; ask holds it for a
  person's yes.
- **What holds it.** A rollout already going through (one at a time; the newest release goes next); a pause; a
  release that already went out here and failed, stopped or was rolled back (it is never retried by itself: the
  next release ships, or a person releases it again); a release older than what runs (delivery never goes back: a
  person rolls back).
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from factory_runtime import fanout

from engine import awake, production, schedules
from engine.factory import deploy_policy, deploy_releases
from engine.readings import Reading, Readings
from engine.settings import EngineSettings

FACTORY = "the factory (release gate: ships by itself)"  # who asks for a release no person asked for

SHIPS, WAITS, ROLLING, CURRENT, HELD, PAUSED, NOTHING, EMPTY, UNKNOWN, ELSEWHERE = (
    "ships", "waits", "rolling", "current", "held", "paused", "nothing", "empty", "unknown", "elsewhere")


@dataclass(frozen=True)
class Next:
    """What ships next into one environment, and why, in a page's words."""

    environment: str
    state: str  # ships | waits | rolling | current | held | paused | nothing | empty | unknown | elsewhere
    says: str
    version: str = ""  # the release it is about, when there is one
    label: str = ""  # how a page names it: its PR, else its short commit
    title: str = ""
    tried: bool = False  # it already went out here (held): a person's release of it is "again"


def names(p: production.ProductView) -> dict[str, tuple[str, str]]:
    """Each known commit's (name, title) as every page says it: its PR when known, from the releases, then from the
    record's rollouts. The one owner of how a release is named."""
    out = {r.version: (r.label, r.title) for r in ((p.releases.value if p.releases else None) or [])}
    for v in p.instances:
        for r in (v.rollouts.value or []):
            out.setdefault(r.version, (r.release, r.title))
    return out


def _label(version: str, known: dict[str, tuple[str, str]]) -> tuple[str, str]:
    return known.get(version) or (version[:7], "")


def decide(p: production.ProductView, now: float | None = None) -> list[Next]:
    """Each environment's next release, in `order`. Reads only what the view holds: nothing is fetched here."""
    record = production.RECORDS[p.deploy.record]
    if "request" not in record.can:
        return [Next(e.name, ELSEWHERE, "its record takes no requests: it deploys another way")
                for e in p.deploy.environments]
    at = time.time() if now is None else now
    envs = p.deploy.environments
    return [_one(p, env, envs[i - 1] if i else None, at) for i, env in enumerate(envs)]


def _why(read: Any) -> str:
    return read.error.split(" (")[0] if read is not None and read.error else "not read yet"


def _baked(p: production.ProductView, before: Any, releases: list[Any], now: float) -> tuple[str, str]:
    """(the release the environment before runs on every instance, healthy and past its bake time, or "";
    else why not). Read from its record and health, which outlive any workflow run. Health is read now, not through
    the bake: the rollout's own soak watched it there."""
    views = p.environment(before.name)
    if any(v.rollouts.value is None for v in views):
        return "", f"{before.name}'s record can't be read"
    if not views:
        return "", f"{before.name} has no instance to take a release from"
    on = {v.running.version if v.running else "" for v in views}
    if len(on) != 1 or "" in on:
        return "", f"{before.name} doesn't run one release on all its instances yet"
    version = on.pop()
    label = _label(version, names(p))[0]
    run = (p.rollouts.get(before.name) or Reading()).value
    if run is not None and run.version == version and run.outcome in ("running", "failed", "stopped"):
        said = "is still rolling out" if run.outcome == "running" else f"didn't finish its rollout ({run.outcome})"
        return "", f"{label} {said} in {before.name}"
    ends = [v.running.ended for v in views]
    if any(e is None for e in ends):
        return "", f"{label} is still deploying in {before.name}"
    baked = min(now - datetime.fromisoformat(e).timestamp() for e in ends) / 60
    if baked < before.soak_minutes:
        return "", f"{label} is baking in {before.name}: {int(baked)} of {before.soak_minutes} min"
    unwell = [v.instance.key for v in views if v.health is not None
              and (v.health.value is None or v.health.value.state != "healthy")]
    if unwell:
        return "", f"{label} waits: {', '.join(unwell)} in {before.name} isn't healthy"
    return version, ""


def _one(p: production.ProductView, env: Any, before: Any, now: float) -> Next:
    name, views = env.name, p.environment(env.name)
    releases = (p.releases.value if p.releases else None) or []
    run_r = p.rollouts.get(name)
    run = run_r.value if run_r else None
    if run_r is not None and run is None and run_r.error:
        return Next(name, UNKNOWN, f"the engine can't be read: {_why(run_r)}")
    if run is not None and run.outcome == "running":
        label, title = _label(run.version, names(p))
        return Next(name, ROLLING, f"{label} is rolling out", run.version, label, title)
    if p.inventory is None or p.inventory.value is None:
        return Next(name, UNKNOWN, f"its instances can't be read: {_why(p.inventory)}")
    if not views:  # asked before any release: "every instance runs the newest" is true of none
        if any(i.environment == name for i in p.silent):
            return Next(name, EMPTY, f"nothing ships to {name}: none of its instances has been seen lately")
        return Next(name, EMPTY, f"nothing runs {name}: no instance has joined it "
                                 "(`factory machine setup` on a machine joins one)")
    if p.releases is None or p.releases.value is None:
        return Next(name, UNKNOWN, f"its releases can't be read: {_why(p.releases)}")
    if before is None:  # the first environment: the newest release that passed CI
        passed = [r for r in releases if r.ci == deploy_releases.PASSED]
        if not passed:
            return Next(name, NOTHING, f"none of the {len(releases)} releases it may take has passed CI yet "
                                       "(none older than what runs)")
        version = passed[0].version
    else:  # a later one: what the environment before runs, healthy past its bake time
        version, why = _baked(p, before, releases, now)
        if not version:
            return Next(name, NOTHING, why)
    label, title = _label(version, names(p))
    if any(v.rollouts.value is None for v in views):
        return Next(name, UNKNOWN, "its record can't be read", version, label, title)
    running = [v.running.version if v.running else "" for v in views]
    if all(r == version for r in running):
        return Next(name, CURRENT, f"runs the newest release, {label}", version, label, title)
    order = [r.version for r in releases]
    rank = order.index(version) if version in order else len(order)
    if any(r in order and order.index(r) < rank for r in running):  # never back: a person rolls back
        return Next(name, CURRENT, f"runs a release newer than {label}", version, label, title)
    if run is not None and run.outcome != "done" and not run.version:
        return Next(name, HELD, f"its last rollout {run.outcome} ({run.says}); nothing ships by itself until a "
                                "release is asked for", version, label, title)
    failed_here = run is not None and run.version == version and run.outcome in ("failed", "stopped")
    left = [v.instance.key for v in views if any(r.version == version for r in (v.rollouts.value or []))
            and (v.running is None or v.running.version != version)]  # had it, and doesn't run it now
    if failed_here or left:
        how = (f"its rollout {run.outcome}: {run.says}" if failed_here and run is not None
               else f"{', '.join(left)} no longer runs it: failed, refused or rolled back")
        then = "the next release ships by itself" if deploy_policy.alone(env.gate) else "it ships again only on your yes"
        return Next(name, HELD, f"{label} already went out here ({how}); {then}", version, label, title, True)
    if any(v.paused is not None and v.paused.value is None for v in views):
        return Next(name, UNKNOWN, "whether it is paused can't be read", version, label, title)
    paused = [f"{v.instance.name}: {v.paused.value}" if len(views) > 1 else v.paused.value
              for v in views if v.paused is not None and v.paused.value]
    if paused:
        return Next(name, PAUSED, f"{label} waits: paused ({'; '.join(paused)})", version, label, title)
    if deploy_policy.alone(env.gate):
        return Next(name, SHIPS, f"{label} ships by itself within a minute", version, label, title)
    return Next(name, WAITS, f"{label} waits for your yes", version, label, title)


def on_its_way(p: production.ProductView, nexts: list[Next]) -> bool:
    """Whether a release is on its way into an environment whose gate ships by itself: it ships or rolls now, or, into
    the first environment, a release newer than what runs waits only for its CI. Delivery has work then, and holds the
    machine awake for it (awake.work): asleep, it would ship nothing until someone woke the machine."""
    first = p.deploy.environments[0].name if p.deploy.environments else ""
    releases = (p.releases.value if p.releases else None) or []
    order = [r.version for r in releases]
    for env, n in zip(p.deploy.environments, nexts):
        if not deploy_policy.alone(env.gate):
            continue
        if n.state in (SHIPS, ROLLING):
            return True
        running = [v.running.version for v in p.environment(env.name) if v.running]
        if env.name != first or not running:
            continue
        newest = min(order.index(r) if r in order else len(order) for r in running)  # never back: newer than all
        if any(r.ci == deploy_releases.RUNNING for r in releases[:newest]):
            return True
    return False


def ships_alone(deploy: Any) -> bool:
    """Whether any environment's gate lets a release through with no one asked: only then is there work here."""
    return any(deploy_policy.alone(e.gate) for e in deploy.environments)


def _wanted(project: str, deploy: Any) -> bool:
    return bool("request" in production.RECORDS[deploy.record].can) and ships_alone(deploy)


async def _runs(client: Any, p: production.ProductView) -> dict[str, Reading[Any]]:
    runs: dict[str, Reading[Any]] = {}
    for env in p.deploy.environments:
        try:
            runs[env.name] = Reading(await production.rollout_run(client, p.project, env.name))
        except Exception as e:  # noqa: BLE001 — the engine read failed: decide says so, nothing starts
            runs[env.name] = Reading(None, error=str(e) or type(e).__name__)
    return runs


async def deliver(client: Any, settings: EngineSettings, readings: Readings) -> list[str]:
    """One turn of delivery control: every environment whose next release ships by itself starts its rollout.
    Each project's default branch is fetched first (a merged policy applies at once). Only products with a gate that
    ships by itself are read; readings are kept between turns, each refreshed by its own reader, and a release about
    to start is decided again from fresh reads (a kept record may predate the rollout that just finished), with its
    pause read fresh too (production.deploy). One product's failure is said and never stops the others. A turn with a
    release on its way holds the machine (awake.work) until a turn with none."""
    async def fetch(root: Any) -> None:
        try:
            await asyncio.to_thread(schedules.fetch_default, root)
        except Exception:  # noqa: BLE001 — offline: the last fetched branch stands, as for every action
            pass
    await fanout.gather(settings.at_once.remote, (fetch(root) for root in settings.repo_paths() if root.is_dir()))
    prod = await asyncio.to_thread(production.read, settings, readings, None, _wanted, False)
    said = []
    for p in prod.products:
        if p.problem:
            continue
        try:
            p = replace(p, rollouts=await _runs(client, p))
            nexts = decide(p)
            if on_its_way(p, nexts):
                awake.work()
            due = [n for n in nexts if n.state == SHIPS]
            if due:  # decided again on fresh reads before anything starts: this product's kept reads are redone
                for kind in ("deploy.record", "deploy.paused", "deploy.releases", "instance.health"):
                    kept = readings.of(kind)
                    for key in kept.keys():
                        if key == p.project or (isinstance(key, tuple) and key[0] == p.project):
                            kept.forget(key)
                again = await asyncio.to_thread(production.read, settings, readings, None,
                                                lambda project, d: project == p.project, False)
                fresh = next(iter(again.products), None)
                due = [n for n in decide(replace(fresh, rollouts=await _runs(client, fresh)))
                       if n.state == SHIPS] if fresh is not None and not fresh.problem else []
        except Exception as e:  # noqa: BLE001 — a bad read or a bug in one product: said, the others go on
            said.append(f"{p.project}: not decided: {str(e)[:300]}")
            continue
        for n in due:
            try:
                await production.deploy(client, settings, p.project, n.environment, n.version, FACTORY, asked=False)
                said.append(f"{p.project}/{n.environment}: started {n.label}")
            except Exception as e:  # noqa: BLE001 — a pause raced it, or GitHub failed: said, tried next minute
                said.append(f"{p.project}/{n.environment}: {n.label} not started: {str(e)[:300]}")
    return said
