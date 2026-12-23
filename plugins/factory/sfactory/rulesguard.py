"""Did a step change the project's rules? Standard library only.

The agent's fence (agentsandbox) keeps a step from writing the project's rules by the tools it has. This is the check that does
not depend on knowing every route to them: the rules are fingerprinted as a step begins and again as it ends, in the work tree
and in the branch's own head, and anything that differs and is not what the remote's default branch really has (a merge of main
brings legitimate changes) is a violation, whatever tool, git plumbing or ref move made it. What a branch had before the step, or
how far it lags main, is not the step's doing and is never counted. Paths are those of `config.protected_paths`, plus the skills
that judge the work for a step that may edit the others; the rules files a run's approved design declares are its to change.
"""

from __future__ import annotations

import subprocess
from collections.abc import Collection
from pathlib import Path

from . import config as config_mod
from . import lenses


def _git(root: Path, *args: str) -> str | None:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=120)
    return done.stdout if done.returncode == 0 else None


def remote_tip(root: Path, branch: str) -> str:
    """The commit the remote itself says its default branch is at ("" when it cannot be asked: no remote, offline)."""
    out = _git(root, "ls-remote", "origin", f"refs/heads/{branch}") or ""
    return out.split()[0] if out.split() else ""


def paths_for(cfg: config_mod.Config, edits_rules: bool) -> list[str]:
    return [*config_mod.protected_paths(cfg, edits_rules), *(lenses.judging_skills(cfg) if edits_rules else [])]


def snapshot(root: Path, cfg: config_mod.Config, edits_rules: bool = False) -> dict[str, str]:
    """A fingerprint of every protected file: `w:<path>` is what the work tree holds (tracked or not), `h:<path>` what the
    branch's head holds. A file that is not there has no entry."""
    paths = paths_for(cfg, edits_rules)
    found: dict[str, str] = {}
    listed = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *paths) or ""
    for path in sorted({p for p in listed.split("\0") if p}):
        if (root / path).is_file():
            found[f"w:{path}"] = (_git(root, "hash-object", "--", path) or "").strip()
    tree = _git(root, "ls-tree", "-r", "-z", "HEAD", "--", *paths) or ""
    for row in tree.split("\0"):
        meta, _, path = row.partition("\t")
        if path:
            found[f"h:{path}"] = meta.split()[2] if len(meta.split()) > 2 else ""
    return found


def violations(root: Path, cfg: config_mod.Config, before: dict[str, str], edits_rules: bool = False, tip: str = "",
               allowed: Collection[str] = ()) -> list[str]:
    """The protected paths a step changed (its fingerprint now differs from `before`) to something the remote's default branch does
    not have either. `allowed`: the rules files the run's approved design declares (designscope.allowed), exactly those."""
    after = snapshot(root, cfg, edits_rules)
    bad = set()
    for key in before.keys() | after.keys():
        if before.get(key) == after.get(key):
            continue
        path = key[2:]
        if path in allowed:
            continue
        theirs = ""
        if tip:
            blob = _git(root, "rev-parse", "-q", "--verify", f"{tip}:{path}")
            theirs = blob.strip() if blob else ""
        if after.get(key, "") != theirs or not tip:
            bad.add(path)
    return sorted(bad)
