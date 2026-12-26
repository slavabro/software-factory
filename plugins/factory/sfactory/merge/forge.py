"""The port a forge implements for the lane. The core knows pull requests, checks and labels, not GitHub."""

from __future__ import annotations

from typing import Protocol

from .model import BaseCi, Check, PullRequest


class ForgeError(Exception):
    """The forge could not be read or refused, in words. The lane waits; it never guesses."""


class Forge(Protocol):
    def pull_request(self, number: int) -> PullRequest:
        """The pull request with the checks of its head commit."""

    def files(self, number: int) -> tuple[str, ...]:
        """Every path the pull request changes."""

    def base_ci(self, base: str) -> BaseCi:
        """Whether the base branch's newest commit CI has a verdict on is red, by the one verdict (checks.judge)."""

    def pushed(self, branch: str) -> str | None:
        """The commit the branch points at on the forge now (its ref moves before the pull request's view can lag)."""

    def comment(self, number: int, body: str) -> None: ...

    def delete_branch(self, branch: str) -> str:
        """Delete the merged branch; words saying what remains (a local branch a worktree holds stays)."""

    def set_label(self, number: int, label: str, on: bool) -> None:
        """Put `label` on the pull request, or take it off; making the label when the forge has none. Raises ForgeError."""

    def rerun_world_failures(self, head: str) -> bool:
        """Re-run the runs of `head` the world ended (cancelled, timed out); True when the forge took one."""

    def rerun_failed(self, head: str) -> bool:
        """Re-run the failed jobs of every run of `head` that failed, whatever ended it; True when the forge took one."""

    def reran(self, head: str) -> frozenset[str] | None:
        """How each run of `head` CI already ran again had ended before it was (a run on its second attempt or more:
        the earlier attempts' conclusions, `failure` or the world's `cancelled`, say): empty when none was run again,
        None while a re-run still goes. Raises ForgeError."""

    def listen(self, url: str) -> list[str] | None:
        """The command that streams the pull request's events as they happen, one JSON object a line, saying on
        stderr each time it attaches; None when this forge has no such stream (the engine's poll is then the net)."""

    def commit_checks(self, sha: str) -> tuple[Check, ...]:
        """The checks of one commit, whatever branch it is on (the lane's candidate has no pull request)."""

    def labelled(self, label: str) -> tuple[int, ...]:
        """The open pull requests that carry `label`, oldest first."""
