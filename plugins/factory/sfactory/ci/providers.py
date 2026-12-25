"""The CI systems the factory can read and steer. Each is a `Provider`: it reads its system's API into the model's
types (sfactory/ci/model.py) and makes the few changes routing needs. Nothing above this layer knows which system a
project uses, so adding one (GitLab CI, Buildkite, …) is a new class here and an entry in PROVIDERS.

A provider is built for one project checkout (`root`) and its `[ci]` settings.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path

from .. import excerpt
from .model import Health, Job, Pipeline, Runner, State, Target
from .settings import CiSettings


class ProviderError(RuntimeError):
    """The CI system could not be read or changed; the message is the reason in words."""


class Provider(ABC):
    name: str = ""

    def __init__(self, root: Path, settings: CiSettings) -> None:
        self.root = root
        self.settings = settings

    # ---- reads -------------------------------------------------------------------------------------------------

    @abstractmethod
    def pipelines(self, since: float) -> list[Pipeline]:
        """The pipelines now, newest first, without their jobs: every one not finished, whenever it started, and every
        one started at or after `since` or after the oldest unfinished one, whichever is earlier (so the newest of each
        workflow on its branch is among them)."""

    @abstractmethod
    def pipeline(self, pipeline_id: str) -> Pipeline | None:
        """One pipeline, read by its id; None when the system has no such pipeline."""

    @abstractmethod
    def pipelines_where(self, commit: str = "", branch: str = "", since: float | None = None, failed: bool = False,
                        enough: Callable[[list[Pipeline]], bool] | None = None) -> list[Pipeline]:
        """Every pipeline of `commit`, of `branch`, started at or after `since`, that failed: each one asked for,
        newest first, however many there are; with `enough`, read until what is read is enough."""

    @abstractmethod
    def jobs(self, pipeline: Pipeline) -> tuple[Job, ...]:
        """A pipeline's jobs (its latest attempt)."""

    @abstractmethod
    def failed_log(self, pipeline_id: str) -> str:
        """What the pipeline's failed jobs printed, whole; "" when the system keeps none."""

    def failed_logs(self, commit: str, lines: int) -> str:
        """What the failed pipelines of `commit` printed (each one's excerpt of `lines`, under its name and link); ""
        when none of them failed or the system keeps no log."""
        failed = [p for p in self.pipelines_where(commit=commit, failed=True) if p.state is State.FAILED]
        return "\n\n".join(f"{p.workflow} ({p.url or p.id}):\n{excerpt.excerpt(self.failed_log(p.id), lines, p.url or p.id)}"
                           for p in failed)

    def suite_files(self) -> dict[str, str]:
        """The workflow files that run `[ci.suites]` in shards, by path; none for a system that has not got them."""
        return {}

    def branch_problems(self, files: dict[str, str], branch: str) -> list[str]:
        """Why a push to `branch` would start no CI run (the lane's candidates run their checks on such a branch);
        none when it would, or the system cannot tell."""
        return []

    def concurrency_problems(self, files: dict[str, str]) -> list[str]:
        """Why a pull request's superseded runs would keep going (a new push does not cancel them); none when they
        would not, or the system cannot tell."""
        return []

    def suite_problems(self, files: dict[str, str]) -> list[str]:
        """Why a declared suite would not run in shards; none when it would, or none are declared."""
        return []

    @abstractmethod
    def runners(self) -> list[Runner]:
        """The project's own runners, as the CI system sees them."""

    @abstractmethod
    def health(self, target: Target, runners: list[Runner], now: float) -> Health:
        """Whether `target` can take jobs now."""

    @abstractmethod
    def live(self) -> dict[str, str]:
        """The routing state kept in the CI system: `order` (a live override, "" for none) and `target` (where new
        runs go; "" before the controller first set it)."""

    @abstractmethod
    def routes_to(self, live: dict[str, str], target: Target) -> bool:
        """Whether the routing state read by `live` sends new runs to `target` (all of it, not only its name)."""

    # ---- changes -----------------------------------------------------------------------------------------------

    @abstractmethod
    def route(self, target: Target) -> None:
        """Send new runs to `target`."""

    @abstractmethod
    def set_order(self, order: tuple[str, ...] | None) -> None:
        """Keep a live order (None: back to the project's file)."""

    @abstractmethod
    def rerun(self, pipeline: Pipeline) -> None:
        """Cancel the pipeline if it still runs, then run it again (a new attempt is placed again)."""

    @abstractmethod
    def plumbing(self) -> tuple[str, ...]:
        """Names (globs) of the jobs this provider adds to run CI itself (its router): folded away, never a stage."""

    # ---- the project's files -----------------------------------------------------------------------------------

    @abstractmethod
    def router_files(self) -> dict[str, str]:
        """The files that make the project's jobs take their runner from the routing state: repo path → text."""

    @abstractmethod
    def router_problems(self, files: dict[str, str]) -> list[str]:
        """Given the project's CI files (repo path → text), why its jobs would not follow the routing state."""

    @abstractmethod
    def configured(self) -> bool:
        """Whether the CI system runs anything for the repo at all (a workflow that is on): asked when a head has no
        checks, so a wait for CI that can never come ends at once."""

    @abstractmethod
    def ci_files(self, ref: str | None) -> dict[str, str]:
        """The project's CI files at `ref`, or in the checkout when None (repo path → text)."""


def providers() -> dict[str, type[Provider]]:
    from .github import GitHubActions

    return {GitHubActions.name: GitHubActions}


PROVIDERS = ("github-actions",)  # the names settings accept; providers() maps them to classes (a test keeps them equal)


def for_project(root: Path, settings: CiSettings) -> Provider:
    return providers()[settings.provider](root, settings)
