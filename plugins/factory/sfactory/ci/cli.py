"""`factory ci`: see a project's CI and choose where it runs (docs/factory-ci.md).

    factory ci status [--json]            where CI runs and why, each target's health, runners, recent pipelines,
                                          what is stuck, the last moves
    factory ci pipeline ID [--json]       one pipeline's stages and jobs: state, where each ran, waited, took
    factory ci use TARGET[,TARGET…]       the order to try targets in, live (the first healthy one runs CI)
    factory ci use default                back to .factory.toml [ci] order
    factory ci tick                       one pass of CI control now: route by the order, re-run what is stuck
    factory ci init                       write the router workflow from .factory.toml [ci]
    factory ci check                      [ci] is valid and the workflows follow the router (for the repo's CI)

Every command takes --repo PATH (default: the repo of the current directory). status, pipeline, use and tick read
the project's settings as its default branch has them; init and check read the checkout.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .. import config as config_mod
from .. import status as words
from . import control, graph
from .model import Job, Pipeline, Snapshot, State
from .providers import ProviderError, for_project
from .settings import CiSettingsError

STATE_KEY = {State.QUEUED: "queued", State.RUNNING: "running", State.PASSED: "passed", State.FAILED: "failed",
             State.CANCELLED: "cancelled", State.SKIPPED: "skipped"}


def say(state: State, word: str | None = None) -> str:
    return words.text(STATE_KEY[state], word)


def span(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} m {seconds % 60:02d} s"
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} m"


def ago(at: float | None, now: float) -> str:
    return "—" if at is None else f"{span(now - at)} ago"


def where(job: Job, snap_targets: dict) -> str:
    from .policy import target_of

    name = target_of(job, snap_targets)
    runner = f" · {job.runner}" if job.runner else ""
    return (name or ",".join(job.labels) or "—") + runner


def mini(p: Pipeline, gate: str) -> str:
    """The stages as one line of shapes, the gate as ◆: ✓ ✓ ◷ ◆."""
    if p.jobs is None:
        return ""
    out = []
    for st in graph.stages(p.jobs, gate):
        glyph = words.status(STATE_KEY[st.state]).glyph
        out.append(f"◆{glyph}" if st.gate else glyph)
    return " ".join(out)


def status_text(snap: Snapshot, now: float) -> str:
    lines = [f"project      {snap.project}   ({snap.provider or 'no CI system'})"]
    if snap.error:
        lines.append(f"note         {snap.error}")
    if snap.order:
        lines.append(f"order        {' → '.join(snap.order)}   (from {'the Desk / factory ci use' if snap.order_source == 'live' else '.factory.toml'})")
    lines.append(f"runs on      {snap.current or 'not set yet (factory ci tick sets it)'}")
    if not snap.steered:
        lines.append("steered      no: .factory.toml has no [ci], so CI is shown here but not moved")
    if not snap.routable:
        lines.append("router       ✕ its jobs don't take their runner from the router, so CI can't be moved:")
        lines += [f"             {p}" for p in snap.problems]
    for name, t in snap.targets.items():
        h = snap.health.get(name)
        state = "—" if h is None else (f"✓ healthy: {h.why}" if h.ok else f"✕ down: {h.why}")
        label = f" label {t.label}" if t.label else f" {'/'.join(t.light + t.heavy)}"
        lines.append(f"target       {name:<10} {t.kind.value:<6}{label}   {state}")
    for r in snap.runners:
        lines.append(f"runner       {r.name:<28} {'online' if r.online else 'offline':<8} "
                     f"{'busy' if r.busy else 'idle':<5} {', '.join(r.labels)}")
    for s in snap.stuck:
        lines.append(f"stuck        {words.text('stuck')}  {s.pipeline.workflow} · {s.job.name}: {s.why}. {s.fix}")
    if snap.pipelines:
        lines.append("")
        lines.append(f"{'pipeline':<12} {'state':<13} {'workflow':<16} {'branch':<26} {'took':>9}  stages")
        for p in snap.pipelines:
            lines.append(f"{p.id:<12} {say(p.state):<13} {p.workflow[:16]:<16} {p.branch[:26]:<26} "
                         f"{span(p.took()):>9}  {mini(p, snap.gate)}")
    if snap.moves:
        lines.append("")
        for m in snap.moves[:5]:
            lines.append(f"{m.get('at', '')}  {m.get('who', '')}: " + move_words(m))
    return "\n".join(lines)


def move_words(m: dict) -> str:
    if "order" in m:
        return f"order {m.get('was')} → {m.get('order')}"
    if "rerun" in m:
        return f"re-ran {m.get('workflow')} on {m.get('branch')} ({m.get('rerun')}) to {m.get('to')}"
    return f"CI {m.get('from') or 'not set'} → {m.get('to')}: {m.get('why', '')}"


def pipeline_text(snap: Snapshot, p: Pipeline, now: float) -> str:
    lines = [f"{p.workflow} · {p.branch} · {p.commit[:12]} · {say(p.state)} · took {span(p.took())}", p.url, ""]
    for i, st in enumerate(graph.stages(p.jobs or (), snap.gate), 1):
        lines.append(f"{'gate' if st.gate else f'stage {i}'}")
        for j in st.jobs:
            lines.append(f"  {say(j.state):<13} {j.name[:40]:<40} {where(j, snap.targets)[:48]:<48} "
                         f"waited {span(j.waited(now)):>9}  took {span(j.took(now)):>9}"
                         + (f"  refused: {j.refused}" if j.refused else ""))
    return "\n".join(lines)


def main(argv: list[str], repo: Path | None = None) -> int:
    ap = argparse.ArgumentParser(prog="factory ci", description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", type=Path, default=repo)
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("status")
    st.add_argument("--json", action="store_true")
    pl = sub.add_parser("pipeline")
    pl.add_argument("id")
    pl.add_argument("--json", action="store_true")
    us = sub.add_parser("use")
    us.add_argument("order", help="targets in order, comma-separated (e.g. pool,hosted), or `default`")
    sub.add_parser("tick")
    sub.add_parser("init")
    sub.add_parser("check")
    for p in sub.choices.values():
        p.add_argument("--repo", type=Path, default=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    root = _root(args.repo)
    now = time.time()
    try:
        if args.cmd == "status":
            snap = control.snapshot(root, now=now)
            print(json.dumps(control.summary(snap, now), indent=2) if args.json else status_text(snap, now))
            return 1 if snap.error and not snap.targets else 0
        if args.cmd == "pipeline":
            snap = control.snapshot(root, now=now)
            _, found = control.pipeline(root, args.id)
            if found is None:
                print(f"factory ci: no pipeline {args.id} among the newest 100", file=sys.stderr)
                return 1
            from dataclasses import replace

            if args.json:
                print(json.dumps(control.summary(replace(snap, pipelines=(found,)), now)["pipelines"][0], indent=2))
            else:
                print(pipeline_text(snap, found, now))
            return 0
        if args.cmd == "use":
            order = None if args.order == "default" else [t.strip() for t in args.order.split(",") if t.strip()]
            print("\n".join(control.use(root, order, who="cli")))
            return 0
        if args.cmd == "tick":
            print("\n".join(control.tick(root, who="cli")) or "nothing to change: CI runs where the order says")
            return 0
        cfg = config_mod.load(root)
        provider = for_project(cfg.root, cfg.ci)
        if args.cmd == "init":
            for path, text in provider.router_files().items():
                target = cfg.root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                changed = not target.is_file() or target.read_text() != text
                target.write_text(text)
                print(f"{'wrote' if changed else 'unchanged'} {path}")
            print("every other job: runs-on: ${{ fromJSON(needs.<router job>.outputs.light) }} (or .heavy); "
                  "`factory ci check` lists any that isn't")
            return 0
        if args.cmd == "check":
            files = provider.ci_files(None)
            problems = provider.router_problems(files)
            for p in problems:
                print(p)
            if problems:
                print(f"factory ci check: {len(problems)} problem(s)", file=sys.stderr)
                return 1
            print(f"factory ci check passed: [ci] is valid; every job takes its runner from the router "
                  f"(targets: {', '.join(cfg.ci.targets)}; order {' → '.join(cfg.ci.order)})")
            return 0
    except (config_mod.ConfigError, CiSettingsError, ProviderError) as e:
        print(f"factory ci: {e}", file=sys.stderr)
        return 1
    return 2


def _root(repo: Path | None) -> Path:
    import subprocess

    if repo is not None:
        return repo.expanduser().resolve()
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return Path(top.stdout.strip()) if top.returncode == 0 else Path.cwd()
