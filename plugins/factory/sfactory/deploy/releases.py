"""What can ship: a product's releases, newest first, each with CI's verdict (docs/designs/deployments.md §4).

One source per `release` option (policy.py): `SOURCES[deploy.release](root, branch, gate, limit)`. The first,
"merges", is each commit the default branch moved to, on its first-parent line from the checkout's last fetch: each
merge, each change the lane landed by moving the branch to its head, each push by hand; never a PR's own commits
before the one it merged as (`records.landed_as`), which a fast-forward puts on that line too. It is releasable once
CI's gate passed on it ([ci] gate, the job merge and
deploy wait for; without one, every check on the commit). A new option (release tags, say) is one more source here
and one more option in policy.py; nothing that reads releases changes.
"""

from __future__ import annotations

import subprocess
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .. import gh
from .records import landed_as, pr_of

PASSED, FAILED, RUNNING, NONE = "passed", "failed", "running", "none"  # CI's verdict on a release
GOOD = {"success", "neutral", "skipped"}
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


def verdict(runs: list[dict[str, Any]], gate: str) -> str:
    """CI's verdict on a commit from its check runs. A check that passed on the commit stays passed (as `_PASSED`
    keeps it): a commit is tested more than once (the lane's candidate is the very commit it lands, and the push to
    the default branch runs CI on it again; a re-run), and a later run doesn't undo the pass. A check with no pass
    is its newest run (a re-run gets a new, higher id). With a gate ([ci] gate): only the gate decides, and only a
    success passes; while it is missing, any other run means CI is still going (a failed one: failed); no run at all
    is no CI (a commit CI skipped, e.g. docs only). Without one: every check, each a success, neutral or skipped."""
    if not runs:
        return NONE
    if gate:
        mine = [r for r in runs if r.get("name") == gate]
        if not mine:
            failed = any(r.get("conclusion") in ("failure", "timed_out", "cancelled") for r in runs)
            return FAILED if failed else RUNNING
        return _check(mine, {"success"})
    said = [_check([r for r in runs if r.get("name") == name], GOOD) for name in {r.get("name") for r in runs}]
    if RUNNING in said:
        return RUNNING
    return PASSED if all(s == PASSED for s in said) else FAILED


def _check(runs: list[dict[str, Any]], good: set[str]) -> str:
    """One check's verdict from its runs on a commit: passed once any run passed, else its newest run's."""
    if any(r.get("status") == "completed" and r.get("conclusion") in good for r in runs):
        return PASSED
    latest = max(runs, key=lambda r: int(r.get("id") or 0))
    if latest.get("status") != "completed":
        return RUNNING
    return FAILED


_PASSED: set[tuple[str, str, str]] = set()  # (checkout, commit, gate) that passed: a pass is kept, a fail may be re-run


def _ci(root: Path, sha: str, gate: str) -> str:
    """CI's verdict from the commit's check runs (the gate's own first: its runs are few, whatever else ran)."""
    if (str(root), sha, gate) in _PASSED:
        return PASSED
    base = f"repos/{{owner}}/{{repo}}/commits/{sha}/check-runs?per_page=100"
    runs: list[dict[str, Any]] = []
    if gate:
        runs = list((gh.api(root, f"{base}&check_name={urllib.parse.quote(gate)}") or {}).get("check_runs") or [])
    if not runs:  # no gate run yet: whether anything runs tells "still going" from "no CI on it"
        runs = list((gh.api(root, base) or {}).get("check_runs") or [])
    said = verdict(runs, gate)
    if said == PASSED:
        _PASSED.add((str(root), sha, gate))
    return said


def merges(root: Path, branch: str, gate: str, limit: int = 15) -> list[Release]:
    """The newest `limit` commits the default branch moved to, as releases, newest first; GhError when GitHub can't
    be read. The first-parent line is read a page at a time until that many are found (at most SCAN pages)."""
    if limit < 1:
        return []
    found: list[str] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for page in range(SCAN):
            shown = subprocess.run(["git", "log", "--first-parent", "--format=%H", "-n", str(limit), "--skip",
                                    str(page * limit), f"origin/{branch}"], cwd=root, capture_output=True, text=True)
            if shown.returncode != 0:
                raise gh.GhError(f"origin/{branch} can't be read in the checkout: {shown.stderr.strip()[:200]}")
            commits = shown.stdout.split()
            found += [sha for sha, kept in zip(commits, pool.map(lambda c: landed_as(str(root), c), commits)) if kept]
            if len(found) >= limit or len(commits) < limit:  # enough, or the line ends here
                break

        def one(sha: str) -> Release:
            pr = pr_of(str(root), sha)
            return Release(sha, _ci(root, sha, gate), pr[0] if pr else None, pr[1] if pr else "")

        return list(pool.map(one, found[:limit]))


SOURCES: dict[str, Callable[..., list[Release]]] = {"merges": merges}  # one per policy.RELEASE option
