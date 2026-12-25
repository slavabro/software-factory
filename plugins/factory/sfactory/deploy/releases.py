"""What can ship: a product's releases, newest first, each with CI's verdict (docs/designs/deployments.md §4).

One source per `release` option (policy.py): `SOURCES[deploy.release](root, branch, ci policy, running=versions)`. The first,
"merges", is each commit the default branch moved to, on its first-parent line from the checkout's last fetch: each
merge, each change the lane landed by moving the branch to its head, each push by hand; never a PR's own commits
before the one it merged as (`records.landed_as`), which a fast-forward puts on that line too. It is releasable once CI passed on it, by the one
verdict the lane lands by (merge/checks.py `judge`: every gating check, and `[ci] gate` when one is named). A new option (release tags, say) is one more source here
and one more option in policy.py; nothing that reads releases changes.
"""

from __future__ import annotations

import itertools
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from .. import gh
from ..merge.checks import State, judge
from ..merge.decide import Policy
from ..merge.forge import ForgeError
from ..merge.github import GitHubForge
from .records import landed_as, pr_of

PASSED, FAILED, RUNNING, NONE = "passed", "failed", "running", "none"  # CI's verdict on a release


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


def merges(root: Path, branch: str, policy: Policy, running: Iterable[str] = ()) -> list[Release]:
    """The commits the default branch moved to, as releases, newest first, as far down its first-parent line as a
    delivery decision needs: to every version `running` (delivery never goes back past one), else to the newest that
    passed CI (what a first environment takes); the whole line when neither is on it. GhError when GitHub can't be
    read. The work follows what is new since what runs, not the branch's history."""
    running = tuple(running)
    found: list[Release] = []
    with subprocess.Popen(["git", "log", "--first-parent", "--format=%H", f"origin/{branch}"], cwd=root,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as shown, \
            ThreadPoolExecutor(max_workers=8) as pool:
        assert shown.stdout is not None
        line = (sha.strip() for sha in shown.stdout)
        tip = ""

        def one(sha: str) -> Release | None:
            if not landed_as(str(root), sha):
                return None
            pr = pr_of(str(root), sha)
            return Release(sha, _ci(root, sha, policy, sha == tip), pr[0] if pr else None, pr[1] if pr else "")

        def reached(sha: str) -> bool:
            """Every running version is read, or the line is past it (it is not in `sha`'s history)."""
            return all(any(r.version == v for r in found) or not _holds(root, sha, v) for v in running)

        while batch := list(itertools.islice(line, pool._max_workers)):  # read side by side, judged in order
            tip = tip or batch[0]
            for sha, release in zip(batch, pool.map(one, batch)):
                if running and reached(sha):
                    shown.kill()
                    return found
                if release is not None:
                    found.append(release)
                    if not running and release.ci == PASSED:
                        shown.kill()
                        return found
        if shown.wait() != 0:
            raise gh.GhError(f"origin/{branch} can't be read in the checkout: {shown.stderr.read().strip()}")
    return found


def _holds(root: Path, commit: str, version: str) -> bool:
    """`version` is in `commit`'s history (git: it is an ancestor, or the commit itself)."""
    return subprocess.run(["git", "merge-base", "--is-ancestor", version, commit], cwd=root,
                          capture_output=True).returncode == 0


SOURCES: dict[str, Callable[..., list[Release]]] = {"merges": merges}  # one per policy.RELEASE option
