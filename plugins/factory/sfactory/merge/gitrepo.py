"""The lane's facts from plain git: each about one exact commit, read from the remote, never from the forge's stored view.

    tip      the commit a branch points at on the remote now
    fetch    bring commits here by id (a pull request's head, the base's tip)
    contains whether one commit is in another's history
    build    the candidate: the base and the change merged, as a commit no branch or worktree holds yet; a conflict is
             what git says when it merges them, never the forge's `mergeable` flag, which can lag after a push
    push     put a commit on a branch: a fast-forward only, unless the branch is the lane's own

The lane (lane.py) calls the port; `PlainGit` is its one implementation, over `git` in a checkout of the project. It
touches no working tree (`git merge-tree --write-tree`, `git commit-tree`), so it runs beside a person's or a run's
own work. Standard library only.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

TIMEOUT = 300  # seconds a fetch or a push may take


class GitError(Exception):
    """Git or the remote could not be asked: the world's, never the change's. The lane waits and asks again."""


@dataclass(frozen=True)
class Built:
    """A candidate: `sha` the merged commit, or the paths git could not merge (`sha` is then "")."""
    sha: str = ""
    conflicts: tuple[str, ...] = ()


class Git(Protocol):
    def tip(self, branch: str) -> str:
        """The commit `branch` points at on the remote now; "" when there is no such branch."""

    def fetch(self, *shas: str) -> None:
        """Bring these commits here from the remote."""

    def contains(self, sha: str, ancestor: str) -> bool:
        """Whether `ancestor` is `sha` or in its history (either is fetched when it is not here yet)."""

    def build(self, base: str, head: str, message: str) -> Built:
        """`head` merged into `base`, as a new commit whose parents are the two."""

    def push(self, sha: str, branch: str, force: bool = False) -> str:
        """Point the remote's `branch` at `sha`: "" when done, else why not. Without `force` only a fast-forward is
        taken, so a branch that moved meanwhile refuses it."""

    def delete(self, branch: str) -> None:
        """Delete the remote's `branch`; one already gone is no error."""


class PlainGit:
    def __init__(self, root: Path, remote: str = "origin") -> None:
        self.root, self.remote = root, remote

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        try:
            done = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, timeout=TIMEOUT,
                                  stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise GitError(f"git {args[0]}: {e}") from None
        if check and done.returncode:
            raise GitError(f"git {args[0]}: {(done.stderr or done.stdout).strip()[:300]}")
        return done

    def tip(self, branch: str) -> str:
        out = self._git("ls-remote", self.remote, f"refs/heads/{branch}").stdout.split()
        return out[0] if out else ""

    def fetch(self, *shas: str) -> None:
        if shas:
            self._git("fetch", "-q", "--no-tags", self.remote, *shas)

    def contains(self, sha: str, ancestor: str) -> bool:
        done = self._git("merge-base", "--is-ancestor", ancestor, sha, check=False)
        if done.returncode not in (0, 1):  # a commit not here yet: bring both, and ask once more
            self.fetch(sha, ancestor)
            done = self._git("merge-base", "--is-ancestor", ancestor, sha, check=False)
        if done.returncode not in (0, 1):
            raise GitError(f"git merge-base: {done.stderr.strip()[:300]}")
        return done.returncode == 0

    def build(self, base: str, head: str, message: str) -> Built:
        done = self._git("merge-tree", "--write-tree", "--name-only", "--no-messages", base, head, check=False)
        lines = done.stdout.splitlines()
        if done.returncode == 1:  # the tree, then each path git could not merge
            return Built(conflicts=tuple(dict.fromkeys(line for line in lines[1:] if line.strip())))
        if done.returncode or not lines:
            raise GitError(f"git merge-tree: {done.stderr.strip()[:300]}")
        made = self._git("commit-tree", lines[0], "-p", base, "-p", head, "-m", message)
        return Built(sha=made.stdout.strip())

    def push(self, sha: str, branch: str, force: bool = False) -> str:
        done = self._git("push", "-q", *(["--force"] if force else []), self.remote, f"{sha}:refs/heads/{branch}",
                         check=False)
        return "" if done.returncode == 0 else (done.stderr or done.stdout).strip()[:300] or "the remote refused"

    def delete(self, branch: str) -> None:
        if self.tip(branch):
            self._git("push", "-q", self.remote, "--delete", branch, check=False)
