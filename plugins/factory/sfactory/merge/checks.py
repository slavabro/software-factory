"""Wait for the checks on a pull request's head: its own part, apart from whether it may land (decide.permits).

It answers one question, the checks of the exact head the forge has: passed, red (with the failed jobs' log handed
back, so the build that made the head can fix it), or ended by the world (a cancelled or timed-out job, re-run once
per head). Holds, reviews, conflicts and a behind branch are the lane's. Not known yet means wait; still not
known at the deadline is the world's, never the code's.

    factory pr checks <n> [--wait-minutes M]    exit 0 passed, 1 red or not open, 75 the world (run the step again)

Passed, it keeps `checks.md` in the step's output folder: the commit they passed on, which a report cites.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from .decide import DOCS_SETTLE_SECONDS, Policy, ci_words, gate_green, short, world_failed
from .forge import Forge, ForgeError
from .model import TEMPFAIL, Check, PullRequest

POLL_SECONDS = 30
Say = Callable[[str], None]

RERUN_SHOWS = 300  # seconds a re-run of red checks may take to show as running; red after that is red again

LOG_LINES = 200  # of each failed run's log: the end of a test run is where it says what broke

KEPT = "checks.md"  # what a step that waited keeps: CI passed on the pull request, and the commit it passed on


@dataclass
class Clock:
    now: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep


class State(StrEnum):
    PASSED = "passed"
    RED = "red"  # the code's: a check failed
    WORLD = "world"  # every red check was ended by the world (cancelled, timed out, never started)
    WAIT = "wait"  # not known yet
    NONE = "none"  # no checks on the commit (yet, or CI skipped it)
    GONE = "gone"  # the pull request is not open


@dataclass(frozen=True)
class Reading:
    state: State
    words: str
    head: str = ""


def read(pr: PullRequest, pushed: str | None, files: tuple[str, ...], policy: Policy, now: float) -> Reading:
    """The checks of the pull request's head, judged once none of them runs. Pure."""
    if pr.state != "OPEN":
        return Reading(State.GONE, f"the pull request is {pr.state.lower()}", pr.head)
    if pushed and pushed != pr.head:
        return Reading(State.WAIT, f"the forge has not yet put the push ({short(pushed)}) on the pull request", pr.head)
    seen = judge(pr.checks, policy, pr.head)
    if seen.state is State.NONE:
        if policy.is_docs_only(files) and now - pr.updated >= DOCS_SETTLE_SECONDS:
            return Reading(State.PASSED, "docs-only, no checks", pr.head)
        return Reading(State.WAIT, seen.words, pr.head)
    return seen


def judge(checks: tuple[Check, ...], policy: Policy, head: str = "") -> Reading:
    """CI's one verdict on a commit from all its check runs, which every reader uses: the lane on its candidate and on
    the default branch (the forge's `base_ci`), and a release (deploy/releases.py). Each check as it
    stands (`decide.standing`); judged once none of them goes; with a gate named (`[ci] gate`), passed only once it
    passed too. Pure."""
    checks = tuple(c for c in checks if c.name)
    words, failed, pending = ci_words(checks, policy)
    if words == "no checks yet":
        return Reading(State.NONE, words, head)
    if pending:
        return Reading(State.WAIT, words, head)
    if failed:
        return Reading(State.WORLD if world_failed(checks, policy) else State.RED, words, head)
    if not gate_green(checks, policy):
        return Reading(State.WAIT, f"no green '{policy.gate_check}' yet", head)
    return Reading(State.PASSED, words, head)


def keep(out: Path | None, seen: Reading, number: int) -> None:
    """Keep the passed checks in a step's output folder, saying what they are (CI on the pull request) and naming the
    whole commit they ran on: whoever reads only this file (a report, the brief's written pass) knows CI passed."""
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / KEPT).write_text(f"CI on pull request #{number} passed on commit {seen.head}: {seen.words}.\n")


def await_checks(forge: Forge, number: int, policy: Policy, clock: Clock, wait_seconds: float, say: Say,
                 log: Callable[[str], str],
                 hold: Callable[[str], tuple[bool, str] | None] = lambda head: None, reruns: int = 0,
                 passed: Callable[[Reading], None] = lambda seen: None) -> int:
    """Wait until the head's checks are known. Exit 0 passed; 1 red, with `log(head)` said last (where a step's tail
    shows it), or the pull request is not open; 75 the world ended a job again after one re-run, or the checks are
    still not known at the deadline. `hold(head)`: whether red checks are the CI system's own doing and it re-runs them
    ((wait?, words) or None), as the merge gate reads it. `reruns` (`[landing] reruns`): times red checks run again
    before they count, so one flaky test does not send the work back; a re-run counts once it shows as running.
    `passed(reading)` is told the head they passed on."""
    deadline, last, held = clock.now() + wait_seconds, "", ""
    reran: set[str] = set()
    red_reruns: dict[str, int] = {}
    rerunning: dict[str, float] = {}  # heads whose re-run was asked for and has not shown as running yet: when
    while True:
        try:
            pr = forge.pull_request(number)
            seen = read(pr, None if pr.cross_repo else forge.pushed(pr.branch),
                        forge.files(number) if not pr.checks else (), policy, clock.now())
        except ForgeError as e:
            seen = Reading(State.WAIT, f"the forge could not be read: {e}")
        shown = f"CHECKS #{number}" + (f" at {short(seen.head)}" if seen.head else "") + f": {seen.words}"
        if shown != last:
            say(shown)
            last = shown
        if seen.state is State.PASSED:
            passed(seen)
            return 0
        if seen.state is State.GONE:
            return 1
        waiting = seen.state is State.WAIT
        if waiting:
            rerunning.pop(seen.head, None)
        showing = clock.now() - rerunning.get(seen.head, -RERUN_SHOWS) >= RERUN_SHOWS
        answer = hold(seen.head) if seen.state is State.RED and showing else None
        if seen.state is State.RED and not showing:
            waiting = True  # the re-run was asked for; what shows is still the run before it
        elif seen.state is State.RED and answer is None and red_reruns.get(seen.head, 0) < reruns:
            red_reruns[seen.head] = red_reruns.get(seen.head, 0) + 1
            try:
                taken = forge.rerun_failed(seen.head)
            except ForgeError:
                taken = False
            if taken:
                say(f"CI: {seen.words}: running the failed jobs again ({red_reruns[seen.head]} of {reruns}) before "
                    "it counts")
                rerunning[seen.head] = clock.now()
                waiting = True
        if seen.state is State.RED and not waiting:
            if answer and answer[1] != held:
                say(f"CI SYSTEM: {answer[1]}")
                held = answer[1]
            if not (answer and answer[0]):
                try:
                    text = log(seen.head).strip()
                except Exception as e:  # noqa: BLE001 — whatever the CI system's command does: said, never raised
                    text = f"(the log could not be read: {str(e)[:200]})"
                say(f"RED #{number} at {short(seen.head)}: fix it on this branch. The failed jobs' log:")
                say(text or "(the CI system kept no log of the failed jobs)")
                return 1
            waiting = True
        if seen.state is State.WORLD:
            if seen.head in reran:
                say(f"NOT KNOWN #{number}: the world, not the code, ended a CI job again (exit {TEMPFAIL}: run it again)")
                return TEMPFAIL
            reran.add(seen.head)
            say(f"CI: the world ended a job, not the code: re-running {short(seen.head)}")
            try:
                waiting = forge.rerun_world_failures(seen.head)
            except ForgeError:
                waiting = False
            if not waiting:
                say(f"NOT KNOWN #{number}: the re-run was not taken (exit {TEMPFAIL}: run it again)")
                return TEMPFAIL
        if waiting and clock.now() >= deadline:
            say(f"NOT KNOWN #{number}: still running after {wait_seconds / 60:.0f} min (exit {TEMPFAIL}: run it again)")
            return TEMPFAIL
        clock.sleep(POLL_SECONDS)
