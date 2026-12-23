"""`factory pr checks <n>`, `factory pr gate <n>` and `factory pr land <n>`: the checks on its head, may it land, and
landing it; `factory pr queue <n>`, `factory pr lane` and `factory pr queued`: the lane onto the default branch. See
docs/designs/merge-gate.md."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from .. import config as config_mod
from . import checks as head_checks
from . import land as landing
from . import lane as lane_mod
from . import queue as lane_queue
from . import rollouts
from .decide import render
from .github import GitHubForge
from .gitrepo import PlainGit
from .settings import command_hold, policy

trusted_config = config_mod.trusted  # the one reader: a pull request cannot change the gate it is judged by


DEFAULT_WAIT_MINUTES = 45  # a full CI run after bringing the branch current, plus queueing
DEFAULT_WATCH_MINUTES = 30  # the deploy, after the merge


def ci_log(cfg: config_mod.Config) -> Callable[[str], str]:
    """The failed jobs' log of a commit, read from the project's CI system (`[ci]`)."""
    from ..ci import providers

    return lambda head: providers.for_project(cfg.root, cfg.ci).failed_logs(head, head_checks.LOG_LINES)


def main(argv: list[str], repo: Path | None = None) -> int:
    ap = argparse.ArgumentParser(prog="factory pr", description=__doc__)
    sub = ap.add_subparsers(dest="action", required=True)
    checks = sub.add_parser("checks", help="wait for the checks on the pull request's head: 0 passed, 1 red (the failed "
                            "jobs' log is printed last), 75 the world ended a job again or they are not known in time")
    checks.add_argument("number", type=int)
    checks.add_argument("--wait-minutes", type=float, default=DEFAULT_WAIT_MINUTES)
    gate = sub.add_parser("gate", help="the verdict for a pull request: MERGE, ASK, FIX or WAIT; with --wait-minutes, "
                          "wait for MERGE (bringing the branch current, re-running what the world ended once)")
    gate.add_argument("number", type=int)
    gate.add_argument("--json", action="store_true")
    gate.add_argument("--no-update", action="store_true", help="do not bring a behind branch current")
    gate.add_argument("--wait-minutes", type=float, default=0)
    merge = sub.add_parser("merge", help="merge a pull request the gate says MERGE for, pinned to its head")
    merge.add_argument("number", type=int)
    merge.add_argument("--head", default="", help="merge only if the pull request is at this commit (what a decision was for)")
    watch = sub.add_parser("watch", help="poll [merge] watch_deploy until a merged pull request's commit is live")
    watch.add_argument("number", type=int)
    watch.add_argument("--minutes", type=float, default=DEFAULT_WATCH_MINUTES)
    land = sub.add_parser("land", help="gate --wait-minutes, merge and watch in one call")
    land.add_argument("number", type=int)
    land.add_argument("--wait-minutes", type=float, default=DEFAULT_WAIT_MINUTES)
    land.add_argument("--watch-minutes", type=float, default=DEFAULT_WATCH_MINUTES)
    land.add_argument("--no-watch", action="store_true")
    queue = sub.add_parser("queue", help="put the pull request in the lane at its head now (the yes): it lands after the "
                           "ones before it, on its own candidate's checks")
    queue.add_argument("number", type=int)
    queue.add_argument("--first", action="store_true", help="mark it to go first: it jumps the line and may pass a held "
                       "lane (a revert, an urgent fix; keep it rare)")
    lane = sub.add_parser("lane", help="land what is queued, one after another: exit 0 when nothing is left or the lane "
                          "holds, 75 when a candidate's checks are still running at the deadline")
    lane.add_argument("--wait-minutes", type=float, default=DEFAULT_WAIT_MINUTES)
    queued = sub.add_parser("queued", help="the lane: each change in its order, with its state and why")
    queued.add_argument("--json", action="store_true")
    for name, text in (("hold", "put the hold label on a pull request: the gate answers ASK until it is released"),
                       ("release", "take the hold label off: the principal said yes, the gate may merge it")):
        p = sub.add_parser(name, help=text)
        p.add_argument("number", type=int, nargs="?", help="default: the open pull request of the current branch")
        p.add_argument("--repo", type=Path, default=repo or Path("."))
    for p in (gate, merge, land):
        p.add_argument("--fixes-base", action="store_true", help="this PR repairs a red default branch")
    for p in (checks, gate, merge, watch, land, queue, lane, queued):
        p.add_argument("--repo", type=Path, default=repo or Path("."))
    args = ap.parse_args(argv)
    cfg = trusted_config(args.repo.resolve())
    pol = policy(cfg)
    forge = GitHubForge(cfg.root, gate_check=cfg.ci.gate)
    clock = landing.Clock()
    hold = command_hold(cfg.merge.ci_hold, cfg.root) if cfg.merge.ci_hold else (lambda head: None)

    def deploy(sha: str, minutes: float) -> int:
        if cfg.merge.watch_deploy:  # the project's own command says when it is live
            return landing.watch(cfg.merge.watch_deploy, sha, clock, minutes * 60, print, str(cfg.root))
        read = rollouts.reader(cfg)
        if read is None:
            print("DEPLOY: nothing ships ([deploy] declares no environment, [merge] watch_deploy names no command)")
            return 0
        return rollouts.watch(read, PlainGit(cfg.root).contains, sha, clock, minutes * 60, print)

    if args.action in ("queue", "lane", "queued"):
        return lane_command(args, cfg, pol, forge, clock)
    if args.action in ("hold", "release"):
        number = args.number
        if number is None:
            branch = subprocess.run(["git", "branch", "--show-current"], cwd=cfg.root, capture_output=True, text=True).stdout.strip()
            try:
                number = forge.number_for(branch) if branch else None
            except landing.ForgeError as e:
                print(f"factory pr: {e}")
                return 1
            if number is None:
                print(f"factory pr: no open pull request for the branch `{branch or '(none)'}`: name one")
                return 1
        return landing.hold(forge, number, cfg.merge.hold_label, args.action == "hold")
    if args.action == "checks":
        return head_checks.await_checks(forge, args.number, pol, clock, args.wait_minutes * 60, print, ci_log(cfg), hold)
    if args.action == "gate":
        if args.wait_minutes:
            code, g = landing.await_merge(forge, args.number, pol, clock, args.wait_minutes * 60, print, args.fixes_base, hold)
        else:
            g = landing.gather(forge, args.number, pol, clock.now(), args.fixes_base)
            if g.update and not args.no_update:
                g = landing.bring_current(forge, g, cfg.default_branch)
            print(json.dumps(asdict(g), default=str) if args.json else render(g))
            code = {"MERGE": 0, "WAIT": 2}.get(g.verdict, 1)  # 1: FIX or ASK, a person has work; 2: nothing to do yet
        if g.outcome and (result := os.environ.get("FACTORY_RESULT")):  # a flow step routes on the word (its `exits`)
            Path(result).write_text(json.dumps({"summary": " ".join(g.reasons) or (g.fix or ""), "outcome": g.outcome}))
        return code
    if args.action == "merge":
        code, g = landing.await_merge(forge, args.number, pol, clock, 0, print, args.fixes_base, hold)
        if not code and args.head and not g.head.startswith(args.head):
            print(f"NOT MERGED #{args.number}: it is at {g.head[:10]}, the decision was for {args.head[:10]}: ask again")
            return 1
        return code or landing.merge_now(forge, g, cfg.merge.method)[0]
    if args.action == "watch":
        sha = forge.pull_request(args.number).merge_commit
        if not sha:
            print(f"DEPLOY: #{args.number} is not merged")
            return 1
        files = forge.files(args.number)  # what the merge changed: documentation ships nothing, unless it is risky
        if pol.is_docs_only(files) and not any(r.search(f) for r in pol.risky for f in files):
            print("DEPLOY: docs-only, nothing to ship")
            return 0
        return deploy(sha, args.minutes)
    return landing.land(forge, args.number, pol, clock, args.wait_minutes * 60, print, cfg.merge.method, args.fixes_base,
                        None if args.no_watch else lambda sha: deploy(sha, args.watch_minutes), hold)


def lane_command(args: argparse.Namespace, cfg: config_mod.Config, pol, forge: GitHubForge, clock: landing.Clock) -> int:
    if args.action == "queued":
        held, since = lane_queue.held(cfg.project)
        shown = lane_queue.entries(cfg.project)
        if args.json:
            print(json.dumps({"held": held, "since": since, "entries": [asdict(e) for e in shown]}, indent=2))
            return 0
        print(f"LANE {cfg.default_branch}: " + (f"held since {since[:16]}: {held}" if held else "goes on"))
        for e in shown:
            print(f"   #{e.pr:<6} {e.state:<8} {e.reason}  {e.title}")
        return 0
    lane = lane_mod.Lane(cfg.project, cfg.default_branch, forge, PlainGit(cfg.root), pol, cfg.landing, ci_log(cfg),
                         clock, print, rollouts.reader(cfg))
    if args.action == "queue":
        return lane.enter(args.number, os.environ.get("FACTORY_RUN") or "cli", args.first)
    return lane.run(args.wait_minutes * 60)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
