"""The facts a landing decision reads, and the verdict a rule gives. Plain values: no forge, no clock, no I/O."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Verdict(StrEnum):
    ASK = "ASK"  # a person holds it (the hold label): only they release it
    FIX = "FIX"  # the work is wrong: red CI, a conflict, no review block
    WAIT = "WAIT"  # the world is busy: CI running, the forge computing, the default branch red


# A check that ended this way says nothing about the code (a runner lost, a job superseded, one that never started); a
# `failure` does. The flow runs a step again on exit 75 (sysexits' "temporary failure"), never the work before it.
WORLD_CONCLUSIONS = frozenset({"cancelled", "timed_out", "startup_failure"})
FAILED_CONCLUSIONS = WORLD_CONCLUSIONS | {"failure", "action_required"}
PASSED_CONCLUSIONS = frozenset({"success", "skipped", "neutral"})
TEMPFAIL = 75
MERGED = "MERGED"  # a pull request's state once the forge merged it (`gh pr view --json state`): the goal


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
    head: str = ""  # the commit the checks below are about
    base: str = ""  # the branch it lands on
    branch: str = ""
    body: str = ""
    author: str = ""
    labels: tuple[str, ...] = ()
    cross_repo: bool = False  # from a fork: its branch is not ours to read or delete
    merge_commit: str = ""  # merged: the commit the forge says it merged as (on its base)
    updated: float = 0.0  # epoch seconds
    checks: tuple[Check, ...] = ()


@dataclass(frozen=True)
class BaseCi:
    red: bool
    url: str = ""
