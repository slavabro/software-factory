"""Wait for the checks on a pull request's head: its own part, apart from whether it may land (decide.permits).

It answers one question, the checks of the exact head the forge has: passed, red (with the failed jobs' log handed
back, so the build that made the head can fix it), or ended by the world (a cancelled or timed-out job, re-run once
per head). Holds, reviews, conflicts and a behind branch are the lane's. Read once: not known yet, a flow step waits
for the next CI run to finish on the branch (`ci.branch_passed`, `ci.branch_failed`) and reads again; no time ends it.

    factory pr checks <n>    exit 0 passed, 1 red or not open, 75 the world (run the step again); not yet: a step's
                             result says what it waits for (exit 0), and by hand it says so and exits 75

Passed, it keeps `checks.md` in the step's output folder: the commit they passed on, which a report cites.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from ..causes import TEMPFAIL
from .decide import Policy, ci_words, gate_green, short, standing, world_failed
from .forge import Forge, ForgeError
from .model import FAILED_CONCLUSIONS, MERGED, WORLD_CONCLUSIONS, Check, PullRequest

Say = Callable[[str], None]


MERGED_WORD = "merged"  # the step's outcome for a pull request the person merged (blocks/ci-checks.toml `outcomes`)
KEPT = "checks.md"  # what a step that waited keeps: CI passed on the pull request, and the commit it passed on


class State(StrEnum):
    PASSED = "passed"
    RED = "red"  # the code's: a check failed
    WORLD = "world"  # every red check was ended by the world (cancelled, timed out, never started)
    WAIT = "wait"  # not known yet
    NONE = "none"  # no checks on the commit (yet, or CI skipped it)
    GONE = "gone"  # the pull request closed without merging
    MERGED = "merged"  # the person merged it: the goal, which the landing takes from here


@dataclass(frozen=True)
class Reading:
    state: State
    words: str
    head: str = ""


def read(pr: PullRequest, pushed: str | None, files: tuple[str, ...], policy: Policy) -> Reading:
    """The checks of the pull request's head, judged once none of them runs; a docs-only change (the paths CI skips)
    with none passes. Pure."""
    if pr.state == MERGED:
        return Reading(State.MERGED, "the pull request is merged: the landing takes it from here", pr.head)
    if pr.state != "OPEN":
        return Reading(State.GONE, f"the pull request is {pr.state.lower()}", pr.head)
    if pushed and pushed != pr.head:
        return Reading(State.WAIT, f"the forge has not yet put the push ({short(pushed)}) on the pull request", pr.head)
    seen = judge(pr.checks, policy, pr.head)
    if seen.state is State.NONE and policy.is_docs_only(files):
        return Reading(State.PASSED, "docs-only, no checks", pr.head)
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


ASKED = "checks-asked.json"  # in the step's output folder: the re-runs asked for on each head, kept between its reads


def _asked(out: Path | None) -> dict[str, dict[str, object]]:
    try:
        data = json.loads((out / ASKED).read_text()) if out else {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _ask(out: Path | None, asked: dict[str, dict[str, object]], head: str, **mark: object) -> None:
    asked[head] = {**asked.get(head, {}), **mark}
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / ASKED).write_text(json.dumps(asked))


def newest_failed(checks: tuple[Check, ...]) -> str:
    """When the newest failed check run on a commit started: a re-run asked for has shown once a failure is newer."""
    return max((c.started for c in standing(checks) if c.conclusion in FAILED_CONCLUSIONS), default="")


def check_once(forge: Forge, number: int, policy: Policy, say: Say, log: Callable[[str], str],
               hold: Callable[[str], tuple[bool, str] | None] = lambda head: None,
               passed: Callable[[Reading], None] = lambda seen: None, out: Path | None = None,
               configured: Callable[[], bool] = lambda: True,
               failed_on: Callable[[str], None] = lambda head: None,
               outcome: Callable[[str], None] = lambda word: None) -> tuple[int | None, str, str]:
    """One read of the checks on the pull request's head: (exit, its branch, its url). 0 passed, or merged by the
    person (the goal: `outcome(MERGED_WORD)`, which the step's flow routes to the landing, never back to the build); 1
    red, with `log(head)` said last (where a step's tail shows it), closed without merging, or no CI that could ever
    judge it; 75 the forge could not be read, or the world ended a job again after one re-run (the step runs again:
    never the work before it); None not known yet,
    a re-run asked for, or the CI system re-running it itself (`hold(head)`, as the merge gate reads it): the step
    waits for the next CI run to finish on the branch. A head with no checks is read once more for whether CI could
    run at all: docs-only (`[merge] docs_only`, the paths CI skips) passes, and a repo with no CI configured
    (`configured`, the CI system's own answer) passes unless a gate check is named that can never be green. Red
    checks run again once before they count, so one flaky test does not send the work back, and checks red on their
    own re-run count; a job the world ended has its own one re-run. Whether a head was re-run, and for which kind, is
    the CI system's record (`forge.reran`: how the attempts it ran again had ended); `out` keeps only that a re-run
    asked for has not shown yet. Red, `failed_on(head)` is told the commit it failed on: the step's cause
    names it."""
    try:
        pr = forge.pull_request(number)
        seen = read(pr, None if pr.cross_repo else forge.pushed(pr.branch),
                    forge.files(number) if not pr.checks else (), policy)
    except ForgeError as e:
        say(f"NOT KNOWN #{number}: the forge could not be read ({e}) (exit {TEMPFAIL}: run it again)")
        return TEMPFAIL, "", ""
    say(f"CHECKS #{number}" + (f" at {short(seen.head)}" if seen.head else "") + f": {seen.words}")
    if seen.state is State.PASSED:
        passed(seen)
        return 0, pr.branch, pr.url
    if seen.state is State.MERGED:
        outcome(MERGED_WORD)
        return 0, pr.branch, pr.url
    if seen.state is State.GONE:
        return 1, pr.branch, pr.url
    if seen.state is State.NONE:
        try:
            runs = configured()
        except Exception as e:  # noqa: BLE001 — whatever the CI system's read raises: said, the world's
            say(f"NOT KNOWN #{number}: whether CI runs here could not be read ({e}) (exit {TEMPFAIL}: run it again)")
            return TEMPFAIL, pr.branch, pr.url
        if not runs:
            if policy.gate_check:
                say(f"NO CI #{number}: no CI is configured here, so '{policy.gate_check}' ([ci] gate) can never pass")
                return 1, pr.branch, pr.url
            say(f"CHECKS #{number}: no CI is configured here: nothing to wait for")
            passed(Reading(State.PASSED, "no CI configured", seen.head))
            return 0, pr.branch, pr.url
    asked = _asked(out)
    mine = asked.get(seen.head, {})
    if mine.get("since") is not None:
        if seen.state in (State.RED, State.WORLD) and mine["since"] and newest_failed(pr.checks) <= str(mine["since"]):
            return None, pr.branch, pr.url  # a re-run was asked for, and what shows is still the run before it (a CI system
            # that gives no start time is taken at its word)
        _ask(out, asked, seen.head, since=None)  # it showed
    if seen.state in (State.WAIT, State.NONE):
        return None, pr.branch, pr.url
    try:
        ended = forge.reran(seen.head)  # the CI system's own record: how each attempt it ran again had ended
    except ForgeError as e:
        say(f"NOT KNOWN #{number}: the forge could not be read ({e}) (exit {TEMPFAIL}: run it again)")
        return TEMPFAIL, pr.branch, pr.url
    if ended is None:
        return None, pr.branch, pr.url  # a re-run goes: the next CI run to finish is the word
    if seen.state is State.WORLD:
        if ended & WORLD_CONCLUSIONS:  # its one re-run for what the world ended was had
            say(f"NOT KNOWN #{number}: the world, not the code, ended a CI job again (exit {TEMPFAIL}: run it again)")
            return TEMPFAIL, pr.branch, pr.url
        say(f"CI: the world ended a job, not the code: re-running {short(seen.head)}")
        try:
            taken = forge.rerun_world_failures(seen.head)
        except ForgeError:
            taken = False
        if not taken:
            say(f"NOT KNOWN #{number}: the re-run was not taken (exit {TEMPFAIL}: run it again)")
            return TEMPFAIL, pr.branch, pr.url
        _ask(out, asked, seen.head, since=newest_failed(pr.checks))
        return None, pr.branch, pr.url
    answer = hold(seen.head)
    if answer is None and not ended & (FAILED_CONCLUSIONS - WORLD_CONCLUSIONS):  # once: red on their own re-run counts
        try:
            taken = forge.rerun_failed(seen.head)
        except ForgeError:
            taken = False
        if taken:
            say(f"CI: {seen.words}: running the failed jobs again, once, before it counts")
            _ask(out, asked, seen.head, since=newest_failed(pr.checks))
            return None, pr.branch, pr.url
    if answer:
        say(f"CI SYSTEM: {answer[1]}")
        if answer[0]:
            return None, pr.branch, pr.url
    try:
        text = log(seen.head).strip()
    except Exception as e:  # noqa: BLE001 — whatever the CI system's command does: said, never raised
        text = f"(the log could not be read: {str(e)[:200]})"
    failed_on(seen.head)
    say(f"RED #{number} at {short(seen.head)}: fix it on this branch. The failed jobs' log:")
    say(text or "(the CI system kept no log of the failed jobs)")
    return 1, pr.branch, pr.url
