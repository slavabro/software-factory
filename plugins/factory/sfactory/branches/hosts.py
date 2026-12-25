"""The systems that hold a remote's pull requests. Each is a `Host`: it says which branches have a pull request open
(never deleted) and makes the system delete a request's branch itself when it merges. Nothing above this layer
knows which system a project uses, so adding one (GitLab, Gitea, …) is a new class here and an entry in HOSTS.

A host is built for one project checkout (`root`) and its `[branches]` settings; a git remote with no host at all
(a bare repo, a local mirror) is the `none` host: nothing to ask and nothing to change.
"""

from __future__ import annotations

import subprocess
from abc import ABC, abstractmethod
from pathlib import Path

from .. import gh
from .settings import BranchSettings


class HostError(RuntimeError):
    """The host could not be asked or changed; the message is the reason in words."""


class Host(ABC):
    name: str = ""

    def __init__(self, root: Path, settings: BranchSettings) -> None:
        self.root = root
        self.settings = settings

    @abstractmethod
    def open_branches(self) -> set[str]:
        """Branch names that have a pull request open: deleting one would close the request."""

    @abstractmethod
    def delete_on_merge(self) -> None:
        """Make the host delete a pull request's branch when it merges (idempotent)."""


class NoHost(Host):
    name = "none"

    def open_branches(self) -> set[str]:
        return set()

    def delete_on_merge(self) -> None:
        return None


class GitHub(Host):
    name = "github"

    def __init__(self, root: Path, settings: BranchSettings, run_: gh.Run | None = None) -> None:
        super().__init__(root, settings)
        self.run_ = run_

    def open_branches(self) -> set[str]:
        try:
            rows = gh.every(lambda limit: gh.run(self.root, "pr", "list", "--state", "open", "--limit", str(limit),
                                                 "--json", "headRefName", runner=self.run_) or [])
        except gh.GhError as e:
            raise HostError(str(e)) from None
        return {r["headRefName"] for r in rows or []}

    def delete_on_merge(self) -> None:
        try:
            gh.api(self.root, "repos/{owner}/{repo}", method="PATCH", body={"delete_branch_on_merge": True},
                   run_=self.run_)
        except gh.GhError as e:
            raise HostError(str(e)) from None


HOSTS: dict[str, type[Host]] = {GitHub.name: GitHub, NoHost.name: NoHost}


def detect(root: Path, remote: str) -> str:
    """`github` when the remote's URL names github.com, else `none`."""
    url = subprocess.run(["git", "remote", "get-url", remote], cwd=root, capture_output=True, text=True)
    return GitHub.name if url.returncode == 0 and "github.com" in url.stdout else NoHost.name


def for_project(root: Path, settings: BranchSettings, run_: gh.Run | None = None) -> Host:
    name = detect(root, settings.remote) if settings.host == "auto" else settings.host
    cls = HOSTS[name]
    return cls(root, settings, run_) if cls is GitHub else cls(root, settings)
