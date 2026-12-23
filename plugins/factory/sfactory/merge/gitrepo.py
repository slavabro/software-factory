"""The lane's facts from plain git: each about one exact commit, read from the remote, never from the forge's stored view.

    tip      the commit a branch points at on the remote now
    fetch    bring commits here by id (a pull request's head, the base's tip)
    contains whether one commit is in another's history
    build    the candidate: the base and the change merged, as a commit no branch or worktree holds yet; a conflict is
             what git says when it merges them, never the forge's `mergeable` flag, which can lag after a push
    push     put a commit on a branch: a fast-forward only, unless the branch is the lane's own
    beyond   what a merge commit's resolution changed outside the lines its two sides conflicted on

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

    def conflicts(self, base: str, head: str) -> tuple[str, ...]:
        """The paths git cannot merge when it merges `head` into `base` (both fetched); none when they merge clean."""

    def build(self, base: str, head: str, message: str) -> Built:
        """`head` merged into `base`, as a new commit whose parents are the two."""

    def merges(self, old: str, new: str) -> tuple[str, ...] | None:
        """The commits `new` added on top of `old`, when each is a merge (of the default branch, by a sync); None when
        `old` is not under `new` or one of them is work of its own."""

    def beyond(self, merge: str) -> tuple[str, ...]:
        """The paths where the merge commit `merge` differs from git's own merge of its two parents outside the lines
        they conflicted on: none when its resolution stayed within the conflicting lines."""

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

    def _merged(self, base: str, head: str) -> tuple[str, tuple[str, ...]]:
        """(the merged tree, or "" when they conflict; the paths git could not merge)."""
        done = self._git("merge-tree", "--write-tree", "--name-only", "--no-messages", base, head, check=False)
        lines = done.stdout.splitlines()
        if done.returncode == 1:  # the tree, then each path git could not merge
            return "", tuple(dict.fromkeys(line for line in lines[1:] if line.strip()))
        if done.returncode or not lines:
            raise GitError(f"git merge-tree: {done.stderr.strip()[:300]}")
        return lines[0], ()

    def conflicts(self, base: str, head: str) -> tuple[str, ...]:
        self.fetch(base, head)
        return self._merged(base, head)[1]

    def build(self, base: str, head: str, message: str) -> Built:
        tree, conflicts = self._merged(base, head)
        if conflicts:
            return Built(conflicts=conflicts)
        made = self._git("commit-tree", tree, "-p", base, "-p", head, "-m", message)
        return Built(sha=made.stdout.strip())

    def merges(self, old: str, new: str) -> tuple[str, ...] | None:
        if not self.contains(new, old):
            return None
        rows = [line.split() for line in
                self._git("rev-list", "--first-parent", "--parents", f"{old}..{new}").stdout.splitlines()]
        if any(len(row) != 3 for row in rows):
            return None
        return tuple(row[0] for row in reversed(rows))

    def beyond(self, merge: str) -> tuple[str, ...]:
        parents = self._git("rev-list", "--parents", "-n", "1", merge).stdout.split()[1:]
        if len(parents) != 2:
            raise GitError(f"{merge[:10]} is not a merge of two commits")
        done = self._git("merge-tree", "--write-tree", "--name-only", "--no-messages", *parents, check=False)
        lines = done.stdout.splitlines()
        if done.returncode not in (0, 1) or not lines:
            raise GitError(f"git merge-tree: {done.stderr.strip()[:300]}")
        auto, conflicted = lines[0], {line for line in lines[1:] if line.strip()}
        changed = self._git("diff", "--name-only", "--no-renames", auto, merge).stdout.split("\n")
        out = []
        for path in (p for p in changed if p):
            if path not in conflicted:
                out.append(path)  # git merged it clean, and the resolution changed it anyway
                continue
            marked = self._git("show", f"{auto}:{path}", check=False).stdout
            resolved = self._git("show", f"{merge}:{path}", check=False).stdout
            if not within(marked, resolved):
                out.append(path)
        return tuple(out)

    def push(self, sha: str, branch: str, force: bool = False) -> str:
        done = self._git("push", "-q", *(["--force"] if force else []), self.remote, f"{sha}:refs/heads/{branch}",
                         check=False)
        return "" if done.returncode == 0 else (done.stderr or done.stdout).strip()[:300] or "the remote refused"

    def delete(self, branch: str) -> None:
        if self.tip(branch):
            self._git("push", "-q", self.remote, "--delete", branch, check=False)


MARKERS = ("<<<<<<< ", "||||||| ", "=======", ">>>>>>> ")


def within(marked: str, resolved: str) -> bool:
    """Whether `resolved` keeps every line of `marked` (git's merge, with conflict markers) outside its conflict
    blocks, in order and unchanged: what a resolution wrote is only where the two sides conflicted."""
    parts: list[list[str]] = [[]]  # the clean lines before, between and after the conflict blocks
    inside = False
    for line in marked.splitlines():
        if line.startswith("<<<<<<< "):
            inside = True
        elif line.startswith(">>>>>>> ") and inside:
            inside = False
            parts.append([])
        elif not inside:
            parts[-1].append(line)
    lines = resolved.splitlines()
    if len(parts) == 1:
        return lines == parts[0]
    head, *middle, tail = parts
    if lines[:len(head)] != head or (tail and lines[len(lines) - len(tail):] != tail):
        return False
    at, end = len(head), len(lines) - len(tail)
    if at > end:
        return False
    for part in middle:
        found = next((k for k in range(at, end - len(part) + 1) if lines[k:k + len(part)] == part), None)
        if found is None:
            return False
        at = found + len(part)
    return True
