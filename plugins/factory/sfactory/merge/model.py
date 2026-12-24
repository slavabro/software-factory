"""The facts a merge decision reads, and the verdict it gives. Plain values: no forge, no clock, no I/O."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Verdict(StrEnum):
    MERGE = "MERGE"  # every rule holds: merge now
    ASK = "ASK"  # a person holds it (the hold label): only they release it
    FIX = "FIX"  # the work is wrong: red CI, a conflict, no review block
    WAIT = "WAIT"  # the world is busy: CI running, the forge computing, the default branch red


# A check that ended this way says nothing about the code (a runner lost, a job superseded, one that never started); a
# `failure` does. The flow runs a step again on exit 75 (sysexits' "temporary failure"), never the work before it.
WORLD_CONCLUSIONS = frozenset({"cancelled", "timed_out", "startup_failure"})
FAILED_CONCLUSIONS = WORLD_CONCLUSIONS | {"failure", "action_required"}
PASSED_CONCLUSIONS = frozenset({"success", "skipped", "neutral"})
TEMPFAIL = 75


@dataclass(frozen=True)
class Check:
    name: str
    completed: bool
    conclusion: str = ""  # lower case: success, failure, cancelled, ...; "" while it runs
    started: str = ""  # when this run of it started (ISO, UTC): which of a check's runs is the newest
    url: str = ""


@dataclass(frozen=True)
class PullRequest:
    number: int
    title: str = ""
    url: str = ""
    state: str = "OPEN"
    draft: bool = False
    mergeable: str = "MERGEABLE"  # MERGEABLE, CONFLICTING or UNKNOWN (the forge is still computing)
    head: str = ""  # the commit the checks below are about
    base: str = ""  # the branch it lands on
    branch: str = ""
    body: str = ""
    author: str = ""
    labels: tuple[str, ...] = ()
    cross_repo: bool = False  # from a fork: its branch is not ours to read or delete
    merge_commit: str = ""  # the commit it was merged as, once it is
    updated: float = 0.0  # epoch seconds
    checks: tuple[Check, ...] = ()


@dataclass(frozen=True)
class Compare:
    """The default branch's commits the head lacks."""
    count: int
    paths: tuple[str, ...]
    capped: bool = False  # the forge lists at most so many files: a full page may hide code changes


@dataclass(frozen=True)
class BaseCi:
    red: bool
    url: str = ""


@dataclass(frozen=True)
class Snapshot:
    """Everything one decision reads, gathered once."""
    pr: PullRequest
    files: tuple[str, ...]
    behind: Compare
    base_ci: BaseCi
    pushed: str | None = None  # the commit the branch points at now (None: unknown, or a fork's)


@dataclass
class Gate:
    pr: int
    verdict: Verdict
    title: str = ""
    url: str = ""
    branch: str = ""
    head: str = ""
    docs_only: bool = False
    ci: str = ""
    reasons: list[str] = field(default_factory=list)  # WAIT
    ask: list[str] = field(default_factory=list)  # ASK
    fix: str | None = None  # FIX: what the owner of the work does
    outcome: str = ""  # FIX: a word the merge-gate block reports, so a flow may route on it ("conflict")
    notes: list[str] = field(default_factory=list)  # never blocking
    risky: list[str] = field(default_factory=list)
    update: bool = False  # behind in code: bring current, then wait for CI
    retry: bool = True  # a WAIT that clears by itself; False: don't sit waiting on it
    fork: bool = False  # from a fork: its branch is not ours to delete
    world: bool = False  # red CI that is the world's doing, not the code's (set only when red CI is why it is FIX)
    settled: bool = False  # no check is still running
