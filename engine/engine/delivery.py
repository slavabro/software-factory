"""Continuous delivery: what ships next into each environment, and the loop that ships it (docs/designs/deployments.md
§4). One decision, `decide`, read by every face: the Desk and the API show it, and the engine's delivery control
(every minute, workflows/delivery.py) starts the rollouts it says ship by themselves.

Into each environment, in `order`:
- **What comes in.** The first environment takes the newest release that passed CI (releases.py, by `release`); each
  later one takes the release whose rollout through the environment before it finished, healthy for its bake time.
  Build once, promote the same release.
- **When it goes.** Its gate (policy.py): `auto` ships it at once; `ask` holds it for a person's yes.
- **What holds it.** A rollout already going through (one at a time; the newest release goes next); a pause; a
  release that already went out here and failed, stopped or was rolled back (it is never retried by itself: the
  next release ships, or a person releases it again).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import Any

from engine import production
from engine.factory import deploy_releases
from engine.readings import Reading, Readings
from engine.settings import EngineSettings

FACTORY = "the factory (release gate: ships by itself)"  # who asks for a release no person asked for

SHIPS, WAITS, ROLLING, CURRENT, HELD, PAUSED, NOTHING, UNKNOWN, ELSEWHERE = (
    "ships", "waits", "rolling", "current", "held", "paused", "nothing", "unknown", "elsewhere")


@dataclass(frozen=True)
class Next:
    """What ships next into one environment, and why, in a page's words."""

    environment: str
    state: str  # ships | waits | rolling | current | held | paused | nothing | unknown | elsewhere
    says: str
    version: str = ""  # the release it is about, when there is one
    label: str = ""  # how a page names it: its PR, else its short commit
    title: str = ""


def _label(version: str, releases: list[Any]) -> tuple[str, str]:
    got = next((r for r in releases if r.version == version), None)
    return (got.label, got.title) if got else (version[:7], "")


def decide(p: production.ProductView) -> list[Next]:
    """Each environment's next release, in `order`. Reads only what the view holds: nothing is fetched here."""
    record = production.RECORDS[p.deploy.record]
    if not record.takes_requests:
        return [Next(e.name, ELSEWHERE, "the factory deploys itself, from its Engine page")
                for e in p.deploy.environments]
    releases = (p.releases.value if p.releases else None) or []
    out: list[Next] = []
    envs = p.deploy.environments
    for i, env in enumerate(envs):
        out.append(_one(p, env, envs[i - 1] if i else None, releases))
    return out


def _one(p: production.ProductView, env: Any, before: Any, releases: list[Any]) -> Next:
    name, views = env.name, p.environment(env.name)
    run_r = p.rollouts.get(name)
    run = run_r.value if run_r else None
    if run_r is not None and run is None and run_r.error:
        return Next(name, UNKNOWN, f"the engine can't be read: {run_r.error.split(' (')[0]}")
    if run is not None and run.outcome == "running":
        label, title = _label(run.version, releases)
        return Next(name, ROLLING, f"{label} is rolling out", run.version, label, title)
    if before is None:  # the first environment: the newest release that passed CI
        if p.releases is None or p.releases.value is None:
            why = p.releases.error.split(" (")[0] if p.releases and p.releases.error else "not read yet"
            return Next(name, UNKNOWN, f"its releases can't be read: {why}")
        passed = [r for r in releases if r.ci == deploy_releases.PASSED]
        if not passed:
            return Next(name, NOTHING, f"none of the last {len(releases)} commits on main has passed CI yet")
        version = passed[0].version
    else:  # a later one: what finished its rollout through the environment before it
        prev = p.rollouts.get(before.name)
        done = prev.value if prev else None
        if done is None or done.outcome != "done":
            return Next(name, NOTHING, f"no release has finished its rollout through {before.name} yet")
        version = done.version
    label, title = _label(version, releases)
    if any(v.rollouts.value is None for v in views):
        return Next(name, UNKNOWN, "its record can't be read", version, label, title)
    running = [v.running.version if v.running else "" for v in views]
    if all(r == version for r in running):
        return Next(name, CURRENT, f"runs the newest release, {label}", version, label, title)
    order = [r.version for r in releases]
    if before is None and any(r in order and order.index(r) < order.index(version) for r in running):
        return Next(name, CURRENT, f"runs a release newer than {label}, the newest that passed CI", version, label,
                    title)
    tried = (run is not None and run.version == version) or any(
        r.version == version for v in views for r in (v.rollouts.value or []))
    if tried:
        how = (f"its rollout {run.outcome}: {run.says}" if run is not None and run.version == version
               else "it was rolled back or replaced")
        then = "the next release ships by itself" if env.gate == "auto" else "it ships again only on your yes"
        return Next(name, HELD, f"{label} already went out here ({how}); {then}", version, label, title)
    if any(v.paused is not None and v.paused.value is None for v in views):
        return Next(name, UNKNOWN, "whether it is paused can't be read", version, label, title)
    paused = [f"{v.instance.key}: {v.paused.value}" for v in views if v.paused is not None and v.paused.value]
    if paused:
        return Next(name, PAUSED, f"{label} waits: paused ({'; '.join(paused)})", version, label, title)
    if env.gate == "auto":
        return Next(name, SHIPS, f"{label} ships by itself within a minute", version, label, title)
    return Next(name, WAITS, f"{label} waits for your yes", version, label, title)


async def deliver(client: Any, settings: EngineSettings) -> list[str]:
    """One turn of delivery control: every environment whose next release ships by itself starts its rollout. Reads
    are fresh (a kept reading may be a minute old); what it started, or why it couldn't, in words."""
    prod = await asyncio.to_thread(production.read, settings, Readings(background=False))
    said = []
    for p in prod.products:
        if p.problem or not production.RECORDS[p.deploy.record].takes_requests:
            continue
        runs: dict[str, Reading[Any]] = {}
        for env in p.deploy.environments:
            try:
                runs[env.name] = Reading(await production.rollout_run(client, p.project, env.name))
            except Exception as e:  # noqa: BLE001 — the engine read failed: decide says so, nothing starts
                runs[env.name] = Reading(None, error=str(e) or type(e).__name__)
        for n in decide(replace(p, rollouts=runs)):
            if n.state != SHIPS:
                continue
            try:
                await production.deploy(client, settings, p.project, n.environment, n.version, FACTORY, asked=False)
                said.append(f"{p.project}/{n.environment}: started {n.label}")
            except production.ProductionError as e:  # raced a pause or a person's release: said, tried next minute
                said.append(f"{p.project}/{n.environment}: {n.label} not started: {e}")
    return said
