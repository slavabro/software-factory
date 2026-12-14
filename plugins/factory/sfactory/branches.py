"""`factory branches tidy`: a merged branch leaves no trace, locally or on GitHub.

A branch is **merged** when its tip is an ancestor of the default branch (origin's, as last fetched); nothing on it
can be lost by deleting it. The two places a merged branch lives each have one rule:

- **GitHub** deletes a PR's branch when it merges (the repo setting `delete_branch_on_merge`, which `tidy` turns on
  and `--local` leaves alone); any merged branch left there is deleted too, unless a pull request is open from it.
- **This clone** prunes branches GitHub deleted (`fetch.prune`, which `tidy` sets) and deletes merged local
  branches that no worktree has checked out.

`--local` touches only this clone and never the network, so a session start can run it silently."""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import gh

Run = gh.Run


def git(root: Path, *args: str, runner: Run | None = None) -> subprocess.CompletedProcess[str]:
    return (runner or subprocess.run)(["git", *args], cwd=root, capture_output=True, text=True, timeout=30,
                                      stdin=subprocess.DEVNULL)


def lines(out: subprocess.CompletedProcess[str]) -> list[str]:
    return [x.strip() for x in out.stdout.splitlines() if x.strip()] if out.returncode == 0 else []


def default_branch(root: Path) -> str | None:
    """`main` from origin/HEAD, else None (no remote: nothing is known to be merged)."""
    out = git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    return out.stdout.strip().removeprefix("origin/") or None if out.returncode == 0 else None


@dataclass
class Plan:
    local: list[str] = field(default_factory=list)   # local branches to delete
    remote: list[str] = field(default_factory=list)  # origin branches to delete


def merged(root: Path, default: str, remote: bool) -> list[str]:
    """Branches (local, or origin's) fully merged into origin/<default>, with commits of their own: the default
    itself and a branch still at the default's tip (just created, nothing on it yet) are left out."""
    ref = f"refs/remotes/origin/{default}"
    tip = git(root, "rev-parse", ref).stdout.strip()
    prefix = "refs/remotes/origin/" if remote else "refs/heads/"
    out = []
    for row in lines(git(root, "for-each-ref", "--merged", ref, "--format=%(objectname) %(refname)", prefix)):
        sha, name = row.split(" ", 1)
        name = name.removeprefix(prefix)
        if sha != tip and name not in (default, "HEAD"):
            out.append(name)
    return out


def checked_out(root: Path) -> set[str]:
    """Branches some worktree (this checkout included) has checked out: never deleted from under it."""
    return {x.removeprefix("branch refs/heads/") for x in lines(git(root, "worktree", "list", "--porcelain"))
            if x.startswith("branch refs/heads/")}


def plan(root: Path, remote_too: bool, open_prs: set[str]) -> Plan:
    default = default_branch(root)
    if not default:
        return Plan()
    held = checked_out(root)
    p = Plan(local=[b for b in merged(root, default, False) if b not in held])
    if remote_too:
        p.remote = [b for b in merged(root, default, True) if b not in open_prs]
    return p


def open_pr_branches(root: Path, run_: Run | None = None) -> set[str]:
    rows = gh.run(root, "pr", "list", "--state", "open", "--limit", "200", "--json", "headRefName", runner=run_)
    return {r["headRefName"] for r in rows or []}


def tidy(root: Path, local_only: bool = False, dry_run: bool = False, run_: Run | None = None) -> int:
    notes: list[str] = []
    if not local_only:
        git(root, "fetch", "--prune", "--quiet", "origin", runner=run_)
    git(root, "config", "fetch.prune", "true")
    try:
        prs = set() if local_only else open_pr_branches(root, run_)
        if not local_only and not dry_run:
            gh.api(root, "repos/{owner}/{repo}", method="PATCH", body={"delete_branch_on_merge": True}, run_=run_)
    except gh.GhError as e:
        print(f"factory branches: {e}; nothing on GitHub was touched", file=sys.stderr)
        local_only = True
        prs = set()
    todo = plan(root, not local_only, prs)
    for b in todo.local:
        if not dry_run:
            git(root, "branch", "-d", b, runner=run_)
        notes.append(f"local  {b}")
    for b in todo.remote:
        if not dry_run:
            git(root, "push", "--quiet", "origin", "--delete", b, runner=run_)
        notes.append(f"remote {b}")
    if not dry_run and todo.remote:
        git(root, "fetch", "--prune", "--quiet", "origin", runner=run_)
    verb = "would delete" if dry_run else "deleted"
    for n in notes:
        print(f"{verb} {n}")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="factory branches", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="action", required=True)
    t = sub.add_parser("tidy", help="delete merged branches here and on GitHub; turn on auto-delete there")
    t.add_argument("--local", action="store_true", help="this clone only: no network, silent when nothing is left")
    t.add_argument("--dry-run", action="store_true", help="list what would be deleted")
    t.add_argument("--repo", type=Path, default=Path.cwd())
    args = ap.parse_args(argv)
    return tidy(args.repo, args.local, args.dry_run)
