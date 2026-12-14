"""`factory branches tidy`: a merged branch leaves no trace, in this clone or on its remote.

A branch is **merged** when its tip is an ancestor of the default branch (the remote's, as last fetched; the local one
when there is no remote); nothing on it can be lost by deleting it. Settings (`[branches]`, settings.py) say what may
go; the rules that are not settings:

- the default branch, a branch still at the default's tip (just created, nothing on it yet), a branch a worktree has
  checked out, and a branch with a pull request open (the host says, hosts.py) are never deleted;
- the host is asked to delete a request's branch itself on merge, so the remote needs no sweeping after it;
- `--local` touches only this clone and never the network, so a session start can run it silently.

This module knows git and the settings, not which system hosts the remote."""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .. import config as config_mod
from . import hosts
from .settings import BranchSettings


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=30,
                          stdin=subprocess.DEVNULL)


def lines(out: subprocess.CompletedProcess[str]) -> list[str]:
    return [x.strip() for x in out.stdout.splitlines() if x.strip()] if out.returncode == 0 else []


def has_remote(root: Path, remote: str) -> bool:
    return git(root, "remote", "get-url", remote).returncode == 0


def base_ref(root: Path, settings: BranchSettings, default: str) -> str | None:
    """What "merged" means merged into: the remote's default branch, else the local one; None when neither exists."""
    for ref in (f"refs/remotes/{settings.remote}/{default}", f"refs/heads/{default}"):
        if git(root, "rev-parse", "--verify", "--quiet", ref).returncode == 0:
            return ref
    return None


@dataclass
class Plan:
    local: list[str] = field(default_factory=list)   # local branches to delete
    remote: list[str] = field(default_factory=list)  # remote branches to delete


def merged(root: Path, ref: str, prefix: str, default: str) -> list[str]:
    """Branches under `prefix` fully merged into `ref` with commits of their own (not the default, not at its tip)."""
    tip = git(root, "rev-parse", ref).stdout.strip()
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


def plan(root: Path, settings: BranchSettings, default: str, remote_too: bool, open_prs: set[str]) -> Plan:
    ref = base_ref(root, settings, default)
    if ref is None:
        return Plan()
    kept = lambda b: any(fnmatch.fnmatchcase(b, g) for g in settings.keep)  # noqa: E731
    p = Plan()
    if settings.delete_local:
        held = checked_out(root)
        p.local = [b for b in merged(root, ref, "refs/heads/", default) if b not in held and not kept(b)]
    if remote_too and settings.delete_remote and ref.startswith("refs/remotes/"):
        p.remote = [b for b in merged(root, ref, f"refs/remotes/{settings.remote}/", default)
                    if b not in open_prs and not kept(b)]
    return p


def tidy(root: Path, settings: BranchSettings, local_only: bool = False, dry_run: bool = False,
         host: hosts.Host | None = None, default: str | None = None) -> int:
    default = default or config_mod.default_branch(root)
    remote = has_remote(root, settings.remote)
    if remote and not local_only:
        git(root, "fetch", "--prune", "--quiet", settings.remote)
    if remote:
        git(root, "config", "fetch.prune", "true")
    open_prs: set[str] = set()
    if remote and not local_only and settings.delete_remote:
        try:
            host = host or hosts.for_project(root, settings)
            open_prs = host.open_branches()
            if not dry_run:
                host.delete_on_merge()
        except hosts.HostError as e:
            print(f"factory branches: {e}; the remote's branches were not touched", file=sys.stderr)
            local_only = True
    todo = plan(root, settings, default, not local_only, open_prs)
    verb = "would delete" if dry_run else "deleted"
    for b in todo.local:
        if not dry_run:
            git(root, "branch", "-D", b)  # merged into the base, which may be the remote's: -d would refuse a local ahead of HEAD
        print(f"{verb} local  {b}")
    for b in todo.remote:
        if not dry_run:
            git(root, "push", "--quiet", settings.remote, "--delete", b)
        print(f"{verb} remote {b}")
    if not dry_run and todo.remote:
        git(root, "fetch", "--prune", "--quiet", settings.remote)
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="factory branches", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="action", required=True)
    t = sub.add_parser("tidy", help="delete merged branches here and on the remote; settings: [branches]")
    t.add_argument("--local", action="store_true", help="this clone only: no network, silent when nothing is left")
    t.add_argument("--dry-run", action="store_true", help="list what would be deleted")
    t.add_argument("--repo", type=Path, default=Path.cwd())
    args = ap.parse_args(argv)
    try:
        cfg = config_mod.load(args.repo)
    except config_mod.ConfigError as e:
        print(f"factory branches: {e}", file=sys.stderr)
        return 1
    return tidy(args.repo, cfg.branches, args.local, args.dry_run)
