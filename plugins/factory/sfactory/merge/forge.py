"""The port a forge implements for the merge gate. The core knows pull requests, checks and merges, not GitHub."""

from __future__ import annotations

from typing import Protocol

from .model import BaseCi, Check, Compare, PullRequest


class ForgeError(Exception):
    """The forge could not be read or refused, in words. The gate answers WAIT; it never guesses."""


class Forge(Protocol):
    def pull_request(self, number: int) -> PullRequest:
        """The pull request with the checks of its head commit."""

    def files(self, number: int) -> tuple[str, ...]:
        """Every path the pull request changes."""

    def compare(self, head: str, base: str) -> Compare:
        """The base branch's commits the head lacks."""

    def base_ci(self, base: str) -> BaseCi:
        """Whether the base branch's newest commit CI has a verdict on is red, by the one verdict (checks.judge)."""

    def pushed(self, branch: str) -> str | None:
        """The commit the branch points at on the forge now (its ref moves before the pull request's view can lag)."""

    def update_branch(self, number: int) -> str:
        """Merge the base into the pull request's branch; "" when done, else why not."""

    def noted(self, number: int, marker: str) -> bool:
        """Whether a comment carrying `marker` is already on the pull request."""

    def comment(self, number: int, body: str) -> None: ...

    def merge(self, number: int, head: str, method: str) -> str:
        """Merge, pinned to `head` (a push since the decision fails it); the merge commit's id. Raises ForgeError."""

    def delete_branch(self, branch: str) -> str:
        """Delete the merged branch; words saying what remains (a local branch a worktree holds stays)."""

    def number_for(self, branch: str) -> int | None:
        """The open pull request of `branch`, or None."""

    def set_label(self, number: int, label: str, on: bool) -> None:
        """Put `label` on the pull request, or take it off; making the label when the forge has none. Raises ForgeError."""

    def rerun_world_failures(self, head: str) -> bool:
        """Re-run the runs of `head` the world ended (cancelled, timed out); True when the forge took one."""

    def rerun_failed(self, head: str) -> bool:
        """Re-run the failed jobs of every run of `head` that failed, whatever ended it; True when the forge took one."""

    def commit_checks(self, sha: str) -> tuple[Check, ...]:
        """The checks of one commit, whatever branch it is on (the lane's candidate has no pull request)."""

    def labelled(self, label: str) -> tuple[int, ...]:
        """The open pull requests that carry `label`, oldest first."""
