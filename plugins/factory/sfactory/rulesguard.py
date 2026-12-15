"""Did a step change the project's rules? Standard library only.

The agent's fence (agentsandbox) keeps a step from writing the project's rules by the tools it has. This is the check that does
not depend on knowing every route to them: after a step, the rules in the work tree are compared with what they were when the
step began, and with what the remote's default branch really has (a merge of main brings legitimate changes). Anything else is a
violation, whatever tool, git plumbing or ref move made it. Paths are those of `config.protected_paths`, plus the skills that judge
the work for a step that may edit the others.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from . import config as config_mod
from . import lenses


def _git(root: Path, *args: str) -> str | None:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=120)
    return done.stdout if done.returncode == 0 else None


def base_of(root: Path, branch: str) -> str:
    """The commit of the remote's default branch as this clone has it right now: what a step is measured against ("" when none)."""
    return (_git(root, "rev-parse", "--verify", "-q", f"origin/{branch}") or "").strip()


def remote_tip(root: Path, branch: str) -> str:
    """The commit the remote itself says its default branch is at ("" when it cannot be asked: no remote, offline)."""
    out = _git(root, "ls-remote", "origin", f"refs/heads/{branch}") or ""
    return out.split()[0] if out.split() else ""


def paths_for(cfg: config_mod.Config, edits_rules: bool) -> list[str]:
    return [*config_mod.protected_paths(cfg, edits_rules), *(lenses.judging_skills(cfg) if edits_rules else [])]


def violations(root: Path, cfg: config_mod.Config, base: str, edits_rules: bool = False, tip: str = "") -> list[str]:
    """The protected paths whose content in the work tree is neither what it was at `base` nor what the remote's tip has."""
    if not base:
        return []  # nothing to measure against: a checkout with no remote default branch (the fence still applies)
    paths = paths_for(cfg, edits_rules)
    changed: set[str] = set()
    names = _git(root, "diff", "--name-only", "-z", "--no-renames", base, "--", *paths)
    changed |= {p for p in (names or "").split("\0") if p}
    new = _git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", *paths)
    changed |= {p for p in (new or "").split("\0") if p}
    bad = []
    for path in sorted(changed):
        mine = (_git(root, "hash-object", "--", path) or "").strip() if (root / path).is_file() else ""
        theirs = ""
        if tip:
            blob = _git(root, "rev-parse", "-q", "--verify", f"{tip}:{path}")
            theirs = blob.strip() if blob else ""
        if mine != theirs or not tip:
            bad.append(path)
    return bad
