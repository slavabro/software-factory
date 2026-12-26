"""CI control for one project: read its CI (`snapshot`), keep it running where the order says (`tick`), and change
the order (`use`). The engine ticks every project each minute (engine/workflows/ci.py); `factory ci` and the Desk call
the same functions.

What a tick does, in order:

1. reads the order in force (the live one, else `.factory.toml`), every target's health and the routing state;
2. decides the target (policy.choose) and, when it changed or the CI system's routing state is not that target's,
   routes there, recording the move and why;
3. re-runs the pipelines a re-run would place again (policy.rescues): jobs left queued on a target CI moved away
   from, and runs the CI system refused while CI was somewhere that can't take them.

Its memory between ticks (since when each target has been down), the jobs of the finished runs a usual is read from
(`held_jobs`) and the moves it made live in the factory's state folder (`$FACTORY_ENGINE_STATE/ci/`), so the history
survives restarts and the Desk shows it.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

from .. import config as config_mod
from .. import display, identity, locks
from .. import engine as install
from ..ui import fmt
from . import policy
from . import view as view_mod
from . import write as write_mod
from .model import Health, Job, Pipeline, Snapshot, State
from .providers import Provider, ProviderError, for_project
from .settings import CiSettings, CiSettingsError


def state_dir() -> Path:
    from .. import engine  # the one owner of the factory's state folder

    return engine.state_dir() / "ci"


@dataclass
class Project:
    root: Path
    name: str
    settings: CiSettings
    default_branch: str


def project(root: Path) -> Project:
    """The project's CI settings as its default branch has them (what every run uses)."""
    root = root.expanduser().resolve()
    cfg = config_mod.load_committed(root)
    return Project(root, cfg.project, cfg.ci, cfg.default_branch)


# ---- memory between ticks ------------------------------------------------------------------------------------------

def _memory_path(project: str) -> Path:
    return state_dir() / f"{identity.slug(project)}.json"


def moves_path(project: str) -> Path:
    """Where every change CI's controller and people made for the project is kept (a moves list shows the latest)."""
    return _moves_path(project)


def _moves_path(project: str) -> Path:
    return state_dir() / f"{identity.slug(project)}.moves.jsonl"


def read_memory(name: str) -> dict:
    try:
        data = json.loads(_memory_path(name).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_memory(name: str, data: dict) -> None:
    path = _memory_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True))
    os.replace(tmp, path)


def update_memory(name: str, change: Callable[[dict], dict]) -> dict:
    """Changes the memory as `change` makes it of what is there now, under its lock: a tick and a view (or two) write
    it, and neither loses what the other wrote."""
    path = _memory_path(name)
    with locks.held(path.with_name(path.name + ".lock")):
        data = change(read_memory(name))
        write_memory(name, data)
    return data


def record_move(name: str, entry: dict) -> None:
    path = _moves_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:  # one write per line: appends never interleave
        f.write(json.dumps(entry, sort_keys=True) + "\n")


def moves(name: str, limit: int | None = None) -> tuple[dict, ...]:
    """The controller's and people's changes for this project, newest first: the latest `limit`, else the latest a
    list shows at a glance (display.glance: none needs the person); the whole log is `moves_path`."""
    limit = display.glance() if limit is None else limit
    try:
        lines = _moves_path(name).read_text(errors="replace").splitlines()
    except OSError:
        return ()
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
        if len(out) >= limit:
            break
    return tuple(out)


def _now_iso(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds")


# ---- reads ---------------------------------------------------------------------------------------------------------

def order_in_force(settings: CiSettings, live: dict[str, str]) -> tuple[tuple[str, ...], str, str]:
    """(order, "live" or "file", a problem with the live order in words)."""
    raw = live.get("order", "").strip()
    if not raw:
        return settings.order, "file", ""
    try:
        return settings.check_order([t.strip() for t in raw.split(",") if t.strip()]), "live", ""
    except CiSettingsError as e:
        return settings.order, "file", f"the live order {raw!r} is not usable ({e}); the file's order is in force"


def routable(provider: Provider, ref: str, files: dict[str, str] | None = None) -> tuple[bool, list[str]]:
    problems = provider.router_problems(provider.ci_files(ref) if files is None else files)
    return not problems, problems


@dataclass
class Read:
    """What one pass over the CI system found (shared by snapshot and tick)."""

    live: dict[str, str]
    order: tuple[str, ...]
    order_source: str
    health: dict[str, Health]
    runners: list = field(default_factory=list)
    pipelines: list[Pipeline] = field(default_factory=list)
    note: str = ""
    held: dict[str, float] = field(default_factory=dict)  # targets refused on billing, held since (policy.hold_refused)
    seen: dict[str, float] = field(default_factory=dict)  # the newest refusal counted per target (kept by tick)


def read(proj: Project, provider: Provider, now: float) -> Read:
    """CI now: the live routing, each target's health with its billing refusals held (policy.hold_refused), and the
    pipelines (provider.pipelines): every one still going and every one of the last `[ci] listed_hours`, each with
    its jobs (a finished one's are kept, read once), and any older one the newest of its workflow on its branch is
    told from, without them."""
    s = proj.settings
    live = provider.live()
    order, source, note = order_in_force(s, live)
    runners = provider.runners()
    since = now - s.listed_hours * 3600
    pipelines = [_with_jobs(provider, p) if not p.state.finished or (p.created or 0.0) >= since else p
                 for p in provider.pipelines(since)]
    memory = read_memory(proj.name)
    held, seen = (_times(memory.get(k)) for k in ("held", "seen"))
    refused, started = policy.refusals(pipelines, s.targets)
    health, held, seen = policy.hold_refused({name: provider.health(t, runners, now) for name, t in s.targets.items()},
                                             refused, started, held, seen, now, s.refused_retry_minutes * 60)
    return Read(live, order, source, health, runners, pipelines, note, held, seen)


def _times(kept: object) -> dict[str, float]:
    return {k: float(v) for k, v in kept.items() if isinstance(v, (int, float))} if isinstance(kept, dict) else {}


def _with_jobs(provider: Provider, p: Pipeline) -> Pipeline:
    return replace(p, jobs=provider.jobs(p))


def snapshot(root: Path, provider: Provider | None = None, now: float | None = None) -> Snapshot:
    """One project's CI now. A part that can't be read leaves `error` saying why; the rest is what could be read."""
    now = time.time() if now is None else now
    try:
        proj = project(root)
    except (config_mod.ConfigError, CiSettingsError, OSError) as e:
        return Snapshot(Path(root).name, "", (), "file", "", False, error=str(e))
    provider = provider or for_project(proj.root, proj.settings)
    s = proj.settings
    try:
        files = provider.ci_files(f"origin/{proj.default_branch}")
        ok, problems = routable(provider, "", files)
        superseded = provider.concurrency_problems(files)
        r = read(proj, provider, now)
    except ProviderError as e:
        return Snapshot(proj.name, s.provider, s.order, "file", "", False, s.declared, (), dict(s.targets),
                        gate=s.gate, moves=moves(proj.name), error=str(e), default_branch=proj.default_branch)
    found = will_rescue(policy.stuck(r.pipelines, s.targets, r.health, r.live.get("target", ""), now,
                                     s.stall_minutes * 60), r.pipelines)
    plumbing = provider.plumbing()
    return Snapshot(proj.name, s.provider, r.order, r.order_source, r.live.get("target", ""), ok, s.declared,
                    tuple(problems), dict(s.targets), r.health, tuple(r.runners), tuple(r.pipelines), tuple(found),
                    s.gate, moves(proj.name), error=r.note,
                    views={p.id: view_mod.build(p, s, plumbing) for p in r.pipelines if p.jobs is not None},
                    fields=write_mod.to_fields(s), superseded=tuple(superseded), default_branch=proj.default_branch)


def will_rescue(found: list, pipelines: list[Pipeline]) -> list:
    """The stuck jobs, each marked rescued only when CI control's next tick will re-run its pipeline (the newest of
    its workflow on its branch, below the attempt cap): what the Desk, `factory ci status` and a lander read."""
    chosen = {p.id for p in policy.rescues(found, pipelines)}
    return [replace(x, rescue=x.pipeline.id in chosen) for x in found]


HELD = "jobs"  # the memory's key for the finished runs' jobs a usual is read from (held_jobs)


def pipeline(root: Path, pipeline_id: str, provider: Provider | None = None,
             now: float | None = None) -> tuple[CiSettings, view_mod.View | None]:
    """One pipeline's meaning (view.py), with its usual times from the earlier passing runs of the same workflow on the
    default branch, every one the record's window holds (engine.toml `retention_days`); None when the CI system has
    no such pipeline."""
    proj = project(root)
    provider = provider or for_project(proj.root, proj.settings)
    found = provider.pipeline(pipeline_id)
    if found is None:
        return proj.settings, None
    until = found.created if found.created is not None else (time.time() if now is None else now)
    since = until - install.shared().retention_days * fmt.DAY

    def older(got: list[Pipeline]) -> bool:  # listed newest first: a page reaching past the window is the last
        return any(p.created is not None and p.created < since for p in got)
    earlier = [p for p in provider.pipelines_where(branch=proj.default_branch, enough=older)
               if p.workflow == found.workflow and p.state is State.PASSED and p.id != found.id
               and p.created is not None and since <= p.created < until]
    history = held_jobs(proj.name, provider, earlier, since)
    return proj.settings, view_mod.build(_with_jobs(provider, found), proj.settings, provider.plumbing(), history)


def held_jobs(name: str, provider: Provider, runs: list[Pipeline], since: float) -> list[Pipeline]:
    """`runs` (finished), each with its jobs. A finished run's jobs never change, so each run's are asked of the CI
    system once and held in the memory, keyed by the run, until the run is older than `since` (the record's window): a
    view costs calls only for the runs it has not seen, however many the window holds. What is held is what a usual
    reads of a job: its name, state and times."""
    held = read_memory(name).get(HELD, {})
    held = held if isinstance(held, dict) else {}
    got: dict[str, dict] = {}
    out = []
    for p in runs:
        jobs = _jobs_of(held.get(p.id))
        if jobs is None:
            jobs = tuple(provider.jobs(p))
            got[p.id] = {"at": p.created, "jobs": [[j.name, j.state.value, j.created, j.started, j.finished]
                                                   for j in jobs]}
        out.append(replace(p, jobs=jobs))
    if got:
        def keep(m: dict) -> dict:
            was = m.get(HELD) if isinstance(m.get(HELD), dict) else {}
            return {**m, HELD: {k: v for k, v in {**was, **got}.items()
                                if isinstance(v, dict) and (v.get("at") or 0) >= since}}
        update_memory(name, keep)
    return out


def _jobs_of(kept: object) -> tuple[Job, ...] | None:
    """A held run's jobs; None when it isn't held, or what is held can't be read (it is asked again)."""
    if not isinstance(kept, dict) or not isinstance(kept.get("jobs"), list):
        return None
    try:
        return tuple(Job("", str(n), State(st), c, s, f) for n, st, c, s, f in kept["jobs"])
    except (TypeError, ValueError):
        return None





# ---- changes -------------------------------------------------------------------------------------------------------

def tick(root: Path, provider: Provider | None = None, now: float | None = None, who: str = "control") -> list[str]:
    """Keep the project's CI where its order says; what it did, in words ([] when nothing changed)."""
    now = time.time() if now is None else now
    proj = project(root)
    provider = provider or for_project(proj.root, proj.settings)
    s = proj.settings
    r = read(proj, provider, now)
    report = [r.note] if r.note else []
    memory = read_memory(proj.name)
    down: dict[str, float] = {k: float(v) for k, v in memory.get("down_since", {}).items() if isinstance(v, (int, float))}
    for name, h in r.health.items():
        if h.ok:
            down.pop(name, None)
        else:
            down.setdefault(name, now)
    current = r.live.get("target", "")
    decision = policy.choose(r.order, r.health, current, down.get(current), now, s.fail_over_minutes * 60)
    target = s.targets[decision.target]
    if decision.moved or not provider.routes_to(r.live, target):
        provider.route(target)
        entry = {"at": _now_iso(now), "who": who, "from": current, "to": target.name, "why": decision.why}
        record_move(proj.name, entry)
        report.append(f"CI now runs on {target.name} (was {current or 'not set'}): {decision.why}")
        current = target.name
    update_memory(proj.name, lambda m: {**m, "down_since": down, "checked_at": now, "target": current, "held": r.held,
                                        "seen": r.seen})
    ok, _ = routable(provider, f"origin/{proj.default_branch}")
    if not ok:
        return report  # its jobs don't follow the router: a re-run would land where it already waits
    found = policy.stuck(r.pipelines, s.targets, r.health, current, now, s.stall_minutes * 60)
    for p in policy.rescues(found, r.pipelines):
        try:
            provider.rerun(p)
            report.append(f"re-ran {p.workflow} on {p.branch} ({p.id}): it goes to {current}")
            record_move(proj.name, {"at": _now_iso(now), "who": who, "rerun": p.id, "workflow": p.workflow,
                                    "branch": p.branch, "to": current})
        except ProviderError as e:  # someone re-ran it first, or GitHub was slow: said, the next tick tries again
            report.append(f"could not re-run {p.workflow} on {p.branch} ({p.id}): {e}")
    return report


def live_order(root: Path) -> str:
    """The live order as the CI system keeps it ("" for none: the file's order is in force)."""
    proj = project(root)
    return for_project(proj.root, proj.settings).live().get("order", "")


def use(root: Path, order: list[str] | None, who: str, provider: Provider | None = None,
        now: float | None = None) -> list[str]:
    """Set the live order (None: back to the project's file), then tick at once so it takes effect now."""
    now = time.time() if now is None else now
    proj = project(root)
    provider = provider or for_project(proj.root, proj.settings)
    checked = proj.settings.check_order(order) if order is not None else None
    before = provider.live().get("order", "")
    provider.set_order(checked)
    if read_memory(proj.name).get("held"):  # a person set the order: a target held as refused is tried now
        update_memory(proj.name, lambda m: {**m, "held": {}})
    after = ",".join(checked) if checked else ""
    if before != after:
        record_move(proj.name, {"at": _now_iso(now), "who": who, "order": after or "file",
                                "was": before or "file"})
    said = (f"order: {' → '.join(checked)}" if checked else
            f"order: back to .factory.toml ({' → '.join(proj.settings.order)})")
    return [said, *tick(root, provider, now, who)]


def _median(usual: fmt.Spread | None) -> float | None:
    return usual.median if usual is not None else None


def check_summary(c: view_mod.Check, now: float) -> dict:
    return {"name": c.name, "proves": c.proves, "state": c.state.value, "took": c.took(now), "usual": _median(c.usual),
            "variants": [{"label": v.label, "state": v.job.state.value, "runner": v.job.runner,
                          "labels": list(v.job.labels), "waited": v.job.waited(now), "took": v.job.took(now),
                          "refused": v.job.refused} for v in c.variants]}


def view_summary(v: view_mod.View, gate: str, now: float) -> dict:
    """One pipeline's meaning as plain data (`factory ci pipeline --json`)."""
    p = v.pipeline
    return {"id": p.id, "workflow": p.workflow, "state": p.state.value, "branch": p.branch, "commit": p.commit,
            "verdict": view_mod.verdict(v, gate, now), "took": p.took(), "usual": _median(v.usual), "url": p.url,
            "stages": [{"name": st.name, "gate": st.gate, "state": st.state.value,
                        "checks": [check_summary(c, now) for c in st.checks]} for st in v.stages],
            "suites": [{"name": r.name, "shards": r.shards, "slowest": r.slowest, "budget": r.budget, "ceiling": r.ceiling,
                        "proof": r.proof.value if r.proof else None, "says": r.says, "finding": r.finding}
                       for r in v.suites],
            "skipped": [c.name for c in v.skipped], "plumbing": [j.name for j in v.plumbing]}


def summary(snap: Snapshot, now: float) -> dict:
    """The snapshot as plain data (`factory ci status --json`, and the Desk's tests)."""
    def check(c):
        return check_summary(c, now)

    return {
        "project": snap.project, "provider": snap.provider, "order": list(snap.order), "order_source": snap.order_source,
        "current": snap.current, "routable": snap.routable, "steered": snap.steered, "problems": list(snap.problems),
        "superseded": list(snap.superseded), "gate": snap.gate, "error": snap.error,
        "default_branch": snap.default_branch,
        "health": {k: {"ok": h.ok, "why": h.why, "online": h.online, "busy": h.busy} for k, h in snap.health.items()},
        "runners": [{"name": r.name, "online": r.online, "busy": r.busy, "labels": list(r.labels)} for r in snap.runners],
        "pipelines": [{"id": p.id, "workflow": p.workflow, "state": p.state.value, "branch": p.branch,
                       "commit": p.commit[:12], "event": p.event, "title": p.title, "url": p.url, "took": p.took(),
                       "stages": [{"name": st.name, "gate": st.gate, "state": st.state.value,
                                   "checks": [check(c) for c in st.checks]} for st in snap.views[p.id].stages]
                       if p.id in snap.views else None} for p in snap.pipelines],
        "stuck": [{"pipeline": s.pipeline.id, "commit": s.pipeline.commit, "workflow": s.pipeline.workflow,
                   "job": s.job.name, "refused": s.job.refused, "why": s.why, "fix": s.fix, "rescue": s.rescue}
                  for s in snap.stuck],
        "moves": list(snap.moves),
    }


# ---- changing the project's [ci]: reviewed, then one PR ------------------------------------------------------------

def _committed_toml(proj: Project) -> str:
    return config_mod.text_at(proj.root, f"origin/{proj.default_branch}") or ""


def settings_preview(root: Path, fields: dict[str, str]) -> list[tuple[str, str, str]]:
    """What the form would change in the project's [ci], as its default branch has it: (what, before, after) rows,
    validated by the reader every run uses. CiSettingsError with the reason when the form can't be written."""
    from . import write

    proj = project(root)
    _, _, changed = write.apply(_committed_toml(proj), proj.name, fields)
    return changed


def settings_change(cfg: config_mod.Config, name: str, fields: dict[str, str]) -> Callable[[Path], tuple[list[str], str, str]]:
    """The `ci` kind of a settings change (sfactory/settingskinds.py): the form's change to [ci], applied to the tree
    off the default branch: `.factory.toml`, and the router workflow when the settings change what it falls back to
    (the provider's files, rendered from the new settings). Runs read the default branch, so it applies once merged.
    CiSettingsError when the form can't be written or changes nothing."""
    from . import write

    if name:
        raise CiSettingsError(f"a change to [ci] takes no name (given {name!r})")

    def change(tree: Path) -> tuple[list[str], str, str]:
        path = tree / config_mod.CONFIG_NAME
        text, after, changed = write.apply(path.read_text() if path.is_file() else "", cfg.project, fields)
        if not changed:
            raise CiSettingsError("nothing to change: the form matches the project's [ci]")
        path.write_text(text)
        touched = [config_mod.CONFIG_NAME]
        for rel, body in for_project(tree, after).router_files().items():
            target = tree / rel
            if target.is_file() and target.read_text() != body:  # only a project that uses the router
                target.write_text(body)
                touched.append(rel)
        lines = "\n".join(f"- **{what}:** {before} → {after_}" for what, before, after_ in changed)
        title = (f"ci: {changed[0][0][0].lower()}{changed[0][0][1:]}" if len(changed) == 1
                 else f"ci: {len(changed)} changes to [ci]")
        body = (f"Changes `[ci]` in `.factory.toml` from the Solo Desk:\n\n{lines}\n\n"
                + ("The router workflow is rewritten to match (`factory ci init`).\n\n" if len(touched) > 1 else "")
                + "Runs read the default branch, so this applies once it merges.")
        return touched, title, body

    return change
