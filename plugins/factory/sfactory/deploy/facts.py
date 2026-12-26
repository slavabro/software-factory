"""An environment's production facts, written for a reader (an incident report's agent, a person): what each instance
runs, its health from its probe, whether its releases are paused, and its recent rollouts. Read the way the
Production page reads them (its record and its probe) and only read: nothing here changes production. `factory step
production-facts` keeps them as a flow step's `facts.md`.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .. import gh
from ..config import Config
from . import health as health_mod
from . import inventory, model, records



class FactsError(ValueError):
    """Why the facts can't be gathered, in words."""


def _rollout(r: model.Rollout) -> str:
    named = f"{r.release} {r.title}".strip() if r.title else r.release
    took = r.took()
    return (f"- {r.started[:16].replace('T', ' ')} UTC: {named} ({r.version[:12]}) {r.outcome}"
            + (f" after {round(took / 60, 1)} min" if took is not None else "")
            + (f": {r.says}" if r.says else "")
            + ("; steps " + ", ".join(f"{s.name} {s.state}" for s in r.steps) if r.steps else ""))


def gather(cfg: Config, environment: str, now: datetime | None = None) -> str:
    """The environment's facts as Markdown. A read that fails is said in its place, never left out: a report must
    know what it could not see."""
    deploy = cfg.deploy
    if not deploy.declared:
        raise FactsError(f"{cfg.project} declares no [deploy] in .factory.toml")
    env = next((e for e in deploy.environments if e.name == environment), None)
    if env is None:
        raise FactsError(f"{cfg.project}'s [deploy] names no environment {environment!r}")
    record = records.RECORDS[deploy.record]
    at = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    lines = [f"# Production facts: {cfg.project}, {environment}", "",
             f"Read at {at} from its deploy record ({deploy.record}) and its health checks.", "",
             f"- Gate: {env.gate}; bake time {env.soak_minutes} min; a wave waits for a yes up to {env.yes_within_days} days; waves "
             + " then ".join("+".join(w) for w in env.waves)]
    try:
        live = inventory.instances(deploy, cfg.root, record, environment, with_silent=True)
    except (gh.GhError, OSError) as e:
        return "\n".join(lines + ["", f"- Instances: can't be read from the record ({str(e)[:200]})"]) + "\n"
    if not live:
        lines += ["", "- Instances: none has joined (`factory machine setup` on a machine joins one)"]
    answering = [i for i in live if not i.silent]
    if env.min_instances and len(answering) < env.min_instances:
        lines.append(f"- Fewer instances than its floor: {len(answering)} answering, of at least {env.min_instances}")
    for inst in live:
        lines += ["", f"## Instance {inst.key}", ""]
        places = ", ".join(f"{p.kind} {p.words()}" + ("" if p.serving else " (warming)") for p in inst.places)
        lines.append(f"- Runs on: {places or 'not said'}" + (f"; address {inst.url}" if inst.url else "")
                     + (f"; held by {inst.holder} since {inst.since[:16].replace('T', ' ')} UTC (generation "
                        f"{inst.generation})" if inst.holder else "")
                     + (f"; labels {', '.join(inst.labels)}" if inst.labels else ""))
        if inst.silent:
            lines.append(f"- Silent: not seen since {(inst.seen or inst.since)[:16].replace('T', ' ')} UTC (releases "
                         "skip it; retire it if its machine is gone)")
        if inst.health is None:
            lines.append("- Health: not checked (no probe in [deploy])")
        else:
            h = health_mod.probe(inst.health)
            parts = ", ".join(f"{k} {v}" for k, v in h.parts.items())
            lines.append(f"- Health: {h.state}" + (f" ({h.says})" if h.says else "") + (f"; services: {parts}" if parts else ""))
        try:
            paused = record.paused(cfg.root, inst.record_name) if "pause" in record.can else None
            lines.append(f"- Releases: paused ({paused})" if paused else "- Releases: not paused")
        except (gh.GhError, OSError) as e:
            lines.append(f"- Releases: whether paused can't be read ({str(e)[:200]})")
        try:
            rollouts = record.rollouts(cfg.root, inst.record_name, model.through_previous)
        except (gh.GhError, OSError) as e:
            lines.append(f"- Rollouts: can't be read ({str(e)[:200]})")
            continue
        now_on = model.running(rollouts)
        lines.append(f"- Running: {now_on.release} {now_on.title}".rstrip() + f" ({now_on.version[:12]}), since "
                     f"{(now_on.ended or now_on.started)[:16].replace('T', ' ')} UTC" if now_on else "- Running: nothing yet")
        lines += ["", "Recent rollouts, newest first:", ""] + ([_rollout(r) for r in rollouts] or ["- none"])
    return "\n".join(lines) + "\n"


def keep(cfg: Config, environment: str, out: Path) -> Path:
    """The facts written to `out`/facts.md (a step's output folder)."""
    out.mkdir(parents=True, exist_ok=True)
    path = out / "facts.md"
    path.write_text(gather(cfg, environment))
    return path
