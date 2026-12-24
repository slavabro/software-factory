"""What can ship: a product's releases, newest first, each with CI's verdict (docs/designs/deployments.md §4).

One source per `release` option (policy.py): `SOURCES[deploy.release](root, branch, ci policy, limit)`. The first,
"merges", is each commit the default branch moved to, on its first-parent line from the checkout's last fetch: each
merge, each change the lane landed by moving the branch to its head, each push by hand; never a PR's own commits
before the one it merged as (`records.landed_as`), which a fast-forward puts on that line too. It is releasable once CI passed on it, by the one
verdict the lane lands by (merge/checks.py `judge`: every gating check, and `[ci] gate` when one is named). A new option (release tags, say) is one more source here
and one more option in policy.py; nothing that reads releases changes.
"""

from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .. import gh
from ..merge.checks import State, judge
from ..merge.decide import Policy
from ..merge.forge import ForgeError
from ..merge.github import GitHubForge
from .records import landed_as, pr_of

PASSED, FAILED, RUNNING, NONE = "passed", "failed", "running", "none"  # CI's verdict on a release
SCAN = 10  # first-parent commits read per release asked for, at most: a landed branch's own commits are passed over


@dataclass(frozen=True)
class Release:
    version: str  # the commit
    ci: str  # passed | failed | running | none (no CI on it yet)
    pr: int | None = None
    title: str = ""

    @property
    def label(self) -> str:
        """How a page names it: its PR when known, else its short commit."""
        return f"#{self.pr}" if self.pr else self.version[:7]


WORDS = {State.PASSED: PASSED, State.RED: FAILED, State.WORLD: FAILED, State.WAIT: RUNNING, State.NONE: NONE}
_SETTLED: dict[tuple[str, str, str, tuple[str, ...]], str] = {}  # (checkout, commit, gate, plumbing): a kept verdict


def ci(root: Path, sha: str, policy: Policy) -> str:
    """CI's verdict on a commit as a release: the one verdict every reader of CI uses (merge/checks.py `judge`) on the
    commit's check runs; GhError when GitHub can't be read."""
    try:
        return WORDS[judge(GitHubForge(root, policy=policy).commit_checks(sha), policy, sha).state]
    except ForgeError as e:
        raise gh.GhError(str(e)) from None


def _ci(root: Path, sha: str, policy: Policy, tip: bool) -> str:
    """`ci`, kept once it can only change by a run nobody starts: a commit below the branch's tip whose CI is over.
    The tip is read every time (its CI is re-run when it fails), and so is a commit CI still runs on."""
    key = (str(root), sha, policy.gate_check, policy.non_gating)
    if key in _SETTLED:
        return _SETTLED[key]
    said = ci(root, sha, policy)
    if not tip and said != RUNNING:
        _SETTLED[key] = said
    return said


def merges(root: Path, branch: str, policy: Policy, limit: int = 15) -> list[Release]:
    """The newest `limit` commits the default branch moved to, as releases, newest first; GhError when GitHub can't
    be read. The first-parent line is read a page at a time until that many are found (at most SCAN pages)."""
    if limit < 1:
        return []
    found: list[str] = []
    tip = ""
    with ThreadPoolExecutor(max_workers=8) as pool:
        for page in range(SCAN):
            shown = subprocess.run(["git", "log", "--first-parent", "--format=%H", "-n", str(limit), "--skip",
                                    str(page * limit), f"origin/{branch}"], cwd=root, capture_output=True, text=True)
            if shown.returncode != 0:
                raise gh.GhError(f"origin/{branch} can't be read in the checkout: {shown.stderr.strip()[:200]}")
            commits = shown.stdout.split()
            tip = tip or (commits[0] if commits else "")
            found += [sha for sha, kept in zip(commits, pool.map(lambda c: landed_as(str(root), c), commits)) if kept]
            if len(found) >= limit or len(commits) < limit:  # enough, or the line ends here
                break

        def one(sha: str) -> Release:
            pr = pr_of(str(root), sha)
            return Release(sha, _ci(root, sha, policy, sha == tip), pr[0] if pr else None, pr[1] if pr else "")

        return list(pool.map(one, found[:limit]))


SOURCES: dict[str, Callable[..., list[Release]]] = {"merges": merges}  # one per policy.RELEASE option
