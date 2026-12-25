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
from ..merge import lane
from ..ui import fmt
from . import control
from . import shards as shards_mod
from . import suites as suites_mod
from . import view as view_mod
from .model import Job, Pipeline, Snapshot, State
from .providers import ProviderError, for_project
from .settings import CiSettingsError

STATE_KEY = {State.QUEUED: "queued", State.RUNNING: "running", State.PASSED: "passed", State.FAILED: "failed",
             State.CANCELLED: "cancelled", State.SKIPPED: "skipped"}


def say(state: State, word: str | None = None) -> str:
    return words.text(STATE_KEY[state], word)


span = fmt.duration  # one owner of how a duration reads: sfactory/ui/fmt.py


def where(job: Job, snap_targets: dict) -> str:
    from .policy import target_of

    name = target_of(job, snap_targets)
    runner = f" · {job.runner}" if job.runner else ""
    return (name or ",".join(job.labels) or "—") + runner


def mini(v: view_mod.View | None) -> str:
    """The stages as one line of shapes, the gate as ◆: ✓ ✓ ◷ ◆✓ (plumbing left out)."""
    if v is None:
        return ""
    return " ".join(("◆" if st.gate else "") + words.status(STATE_KEY[st.state]).glyph for st in v.stages)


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
    for p in snap.superseded:
        lines.append(f"superseded   ✕ {p.splitlines()[0]}")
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
        lines.append(f"{'pipeline':<12} {'state':<13} {'workflow':<16} {'branch':<26} {'took':>11}  stages")
        for p in snap.pipelines:
            lines.append(f"{p.id:<12} {say(p.state):<13} {p.workflow[:16]:<16} {p.branch[:26]:<26} "
                         f"{span(p.took()):>11}  {mini(snap.views.get(p.id))}")
    if snap.moves:
        lines.append("")
        for m in snap.moves:  # the latest, as the snapshot keeps them (control.moves)
            lines.append(f"{m.get('at', '')}  {m.get('who', '')}: " + move_words(m))
    return "\n".join(lines)


def move_words(m: dict) -> str:
    if "order" in m:
        return f"order {m.get('was')} → {m.get('order')}"
    if "rerun" in m:
        return f"re-ran {m.get('workflow')} on {m.get('branch')} ({m.get('rerun')}) to {m.get('to')}"
    return f"CI {m.get('from') or 'not set'} → {m.get('to')}: {m.get('why', '')}"


def pipeline_text(v: view_mod.View, gate: str, now: float) -> str:
    p = v.pipeline
    lines = [f"{p.workflow} · {p.branch} · {p.commit[:7]}", f"{say(p.state)}  {view_mod.verdict(v, gate, now)}", ""]
    for st in v.stages:
        lines.append(("◆ " if st.gate else "") + st.name)
        for c in st.checks:
            states = " ".join((f"{x.label} " if x.label else "") + words.status(STATE_KEY[x.job.state]).glyph
                              for x in c.variants)
            usual, slow = fmt.against(c.took(now), c.usual)
            pace = f"  ({'▲ slower than ' if slow else ''}{usual})" if usual else ""
            lines.append(f"  {c.name[:40]:<40} {states:<18} {span(c.took(now)):>11}{pace}"
                         + (f"\n    {c.proves}" if c.proves else ""))
    for run in v.suites:
        lines.append(f"suite {run.name}: {run.says}")
        if run.finding:
            lines.append(f"  ▲ {run.finding}")
    if v.skipped:
        lines.append(f"not run this time: {', '.join(c.name for c in v.skipped)}")
    if v.plumbing:
        lines.append(f"plumbing: {', '.join(j.name for j in v.plumbing)}")
    lines.append(p.url)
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
    sh = sub.add_parser("shard", help="a test suite split across parallel jobs by measured time (docs/designs/test-sharding.md)")
    what = sh.add_subparsers(dest="what", required=True)
    cnt = what.add_parser("count", help="how many shards the next run uses, from the last run's timings")
    cnt.add_argument("suite")
    cnt.add_argument("--timings", type=Path, help="the last run's merged timings (none: a cold start)")
    cnt.add_argument("--matrix", action="store_true", help='print {"shard": [1, …]} for a CI matrix')
    run = what.add_parser("run", help="run shard K of N: discover, take its share, run it, leave its file")
    run.add_argument("suite")
    run.add_argument("shard", type=int)
    run.add_argument("of", type=int)
    run.add_argument("--timings", type=Path)
    run.add_argument("--out", type=Path, default=Path("shard-timings"), help="where its file is left")
    st_ = what.add_parser("setup", help="print what each shard's job installs first, one command per line")
    st_.add_argument("suite")
    ver = what.add_parser("verify", help="prove the shards together ran every unit once; merge their timings")
    ver.add_argument("suite")
    ver.add_argument("dir", type=Path, help="where the shards' files are")
    ver.add_argument("--merge", type=Path, help="write the merged timings here, for the next run")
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
            ci_settings, found = control.pipeline(root, args.id)
            if found is None:
                print(f"factory ci: no pipeline {args.id} among the newest 100", file=sys.stderr)
                return 1
            print(json.dumps(control.view_summary(found, ci_settings.gate, now), indent=2) if args.json
                  else pipeline_text(found, ci_settings.gate, now))
            return 0
        if args.cmd == "use":
            order = None if args.order == "default" else [t.strip() for t in args.order.split(",") if t.strip()]
            print("\n".join(control.use(root, order, who="cli")))
            return 0
        if args.cmd == "tick":
            print("\n".join(control.tick(root, who="cli")) or "nothing to change: CI runs where the order says")
            return 0
        cfg = config_mod.load(root)
        if args.cmd == "shard":
            return shard_command(args, cfg)
        provider = for_project(cfg.root, cfg.ci)
        if args.cmd == "init":
            for path, text in {**provider.router_files(), **provider.suite_files()}.items():
                target = cfg.root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                changed = not target.is_file() or target.read_text() != text
                target.write_text(text)
                print(f"{'wrote' if changed else 'unchanged'} {path}")
            print("every other job: runs-on: ${{ fromJSON(needs.<router job>.outputs.light) }} (or .heavy); "
                  "`factory ci check` lists any that isn't, and any workflow a pull request starts without the "
                  "factory's concurrency (a new push cancels the pull request's older runs; a branch runs its newest push)")
            return 0
        if args.cmd == "check":
            files = provider.ci_files(None)
            problems = (provider.router_problems(files) + provider.suite_problems(files)
                        + provider.branch_problems(files, f"{lane.BRANCH}1") + provider.concurrency_problems(files))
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


def shard_command(args: argparse.Namespace, cfg: config_mod.Config) -> int:
    """`factory ci shard count | run | verify` for a suite declared in `[ci.suites]`."""
    suite = cfg.ci.suites.get(args.suite)
    if suite is None:
        known = ", ".join(cfg.ci.suites) or "none declared"
        print(f"factory ci: no suite {args.suite} in [ci.suites] ({known})", file=sys.stderr)
        return 1
    if args.what == "setup":
        print("\n".join(suite.setup))
        return 0
    if args.what == "count":
        timings = suites_mod.read_timings(args.timings)
        n = shards_mod.shard_count(timings, suite.budget_seconds, suite.max_shards)
        if not timings:
            print(f"{suite.name}: no timings yet: a cold start takes the ceiling ({n})", file=sys.stderr)
        print(json.dumps({"shard": list(range(1, n + 1))}) if args.matrix else n)
        return 0
    if args.what == "run":
        n, k = args.of, args.shard
        if not 1 <= k <= n:
            print(f"factory ci: shard {k} of {n}: a shard is 1..{n}", file=sys.stderr)
            return 2
        adapter = suites_mod.ADAPTERS[suite.kind]
        every, mine = suites_mod.plan_for(suite, adapter, cfg.root, suites_mod.read_timings(args.timings), k, n)
        print(f"{suite.name} shard {k} of {n}: {len(mine)} of {len(every)} units", flush=True)
        outcome = adapter.run(suite, cfg.root, mine)
        suites_mod.write_shard(args.out / suites_mod.shard_file(suite.name, k), suite.name, k, n, every, mine, outcome.seconds)
        return outcome.code
    problems, merged = suites_mod.verify(sorted(args.dir.glob("timings-*.json")), suite.name)
    for problem in problems:
        print(f"{suite.name}: {problem}", file=sys.stderr)
    if problems:
        print(f"factory ci: {suite.name}'s shards together are not the suite ({len(problems)} problem(s))", file=sys.stderr)
        return 1
    if args.merge:
        suites_mod.merged_file(args.merge, suite.name, merged)
    print(f"{suite.name}: every unit ran exactly once ({len(merged)} units, {sum(merged.values()):.0f} s of tests; "
          f"budget {suite.budget_seconds} s a shard)")
    return 0


def _root(repo: Path | None) -> Path:
    import subprocess

    if repo is not None:
        return repo.expanduser().resolve()
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return Path(top.stdout.strip()) if top.returncode == 0 else Path.cwd()
