"""What can ship: a product's releases, newest first, each with CI's verdict (docs/designs/deployments.md §4).

One source per `release` option (policy.py): `SOURCES[deploy.release](root, branch, gate, limit)`. The first, "main",
is every commit on the default branch; it is releasable once CI's gate passed on it ([ci] gate, the job merge and
deploy wait for; without one, every check on the commit). A new option (release tags, say) is one more source here
and one more option in policy.py; nothing that reads releases changes.
"""

from __future__ import annotations

import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .. import gh
from .records import pr_of

PASSED, FAILED, RUNNING, NONE = "passed", "failed", "running", "none"  # CI's verdict on a release
GOOD = {"success", "neutral", "skipped"}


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


def verdict(runs: list[dict[str, Any]], gate: str) -> str:
    """CI's verdict on a commit from its check runs. With a gate ([ci] gate): its newest run decides, and only a
    success passes; while it is missing, any other run means CI is still going (a failed one: failed); no run at all
    is no CI (a commit CI skipped, e.g. docs only). Without one: every run, each a success, neutral or skipped."""
    if not runs:
        return NONE
    if gate:
        mine = [r for r in runs if r.get("name") == gate]
        if not mine:
            failed = any(r.get("conclusion") in ("failure", "timed_out", "cancelled") for r in runs)
            return FAILED if failed else RUNNING
        latest = max(mine, key=lambda r: int(r.get("id") or 0))  # a re-run gets a new, higher id
        if latest.get("status") != "completed":
            return RUNNING
        return PASSED if latest.get("conclusion") == "success" else FAILED
    if any(r.get("status") != "completed" for r in runs):
        return RUNNING
    return PASSED if all(r.get("conclusion") in GOOD for r in runs) else FAILED


_PASSED: set[tuple[str, str, str]] = set()  # (checkout, commit, gate) that passed: a pass is kept, a fail may be re-run


def _ci(root: Path, sha: str, gate: str) -> str:
    if (str(root), sha, gate) in _PASSED:
        return PASSED
    got = gh.api(root, f"repos/{{owner}}/{{repo}}/commits/{sha}/check-runs?per_page=100") or {}
    said = verdict(list(got.get("check_runs") or []), gate)
    if said == PASSED:
        _PASSED.add((str(root), sha, gate))
    return said


def main(root: Path, branch: str, gate: str, limit: int = 15) -> list[Release]:
    """The default branch's newest `limit` commits as releases, newest first; GhError when GitHub can't be read."""
    ref = urllib.parse.quote(branch, safe="")
    commits = gh.api(root, f"repos/{{owner}}/{{repo}}/commits?sha={ref}&per_page={limit}") or []

    def one(c: dict[str, Any]) -> Release:
        sha = str(c["sha"])
        pr = pr_of(str(root), sha)
        return Release(sha, _ci(root, sha, gate), pr[0] if pr else None, pr[1] if pr else "")

    if not commits:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(commits))) as pool:
        return list(pool.map(one, commits))


SOURCES: dict[str, Callable[..., list[Release]]] = {"main": main}  # one per policy.RELEASE option
