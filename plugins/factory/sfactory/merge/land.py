"""Landing: gate, bring current, wait, re-run what the world ended, merge pinned to the head, watch the deploy."""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass

from .decide import Policy, decide, render, short
from .forge import Forge, ForgeError
from .model import TEMPFAIL, Gate, Snapshot, Verdict

POLL_SECONDS = 30
RISKY_NOTE_MARKER = "<!-- merge-gate:risky -->"
Say = Callable[[str], None]


@dataclass
class Clock:
    now: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep


def gather(forge: Forge, number: int, policy: Policy, now: float, fixes_base: bool = False) -> Gate:
    """One decision from what the forge says now. A forge that cannot be read is a WAIT, never a guess."""
    try:
        pr = forge.pull_request(number)
        snap = Snapshot(pr=pr, files=forge.files(number), behind=forge.compare(pr.head, pr.base),
                        base_ci=forge.base_ci(pr.base), pushed=None if pr.cross_repo else forge.pushed(pr.branch))
    except ForgeError as e:
        return Gate(pr=number, verdict=Verdict.WAIT, reasons=[f"the forge could not be read: {e}"])
    return decide(snap, policy, now, fixes_base)


def bring_current(forge: Forge, g: Gate, base: str = "the base branch") -> Gate:
    """Merge the base into a pull request that is behind in code; the new head re-runs CI."""
    failed = forge.update_branch(g.pr)
    if not failed:
        g.reasons = [f"was behind {base} in code: brought current, CI re-running"]
        return g
    g.verdict, g.update = Verdict.FIX, False
    g.fix = f"updating the branch failed ({failed}). Merge {base} into it, resolve the conflicts, run the checks, push."
    return g


def note_risky(forge: Forge, g: Gate) -> None:
    """One comment naming the risky paths (idempotent by marker); it never blocks, so a forge that cannot be asked
    only means no note."""
    try:
        if g.risky and not forge.noted(g.pr, RISKY_NOTE_MARKER):
            forge.comment(g.pr, f"{RISKY_NOTE_MARKER}\n**Risky paths, merging anyway:** "
                          + ", ".join(f"`{p}`" for p in g.risky) + ".\nThe deploy is watched.")
    except ForgeError:
        pass


def _said(line: str, default: str) -> str:
    """The command's own last line, as the watch's: the factory claims nothing the command did not say (a project
    with nothing to watch exits 0 with a line that says so, and that line is shown, not "live")."""
    return line if line.startswith("DEPLOY") else f"DEPLOY: {line or default}"


def watch(command: str, sha: str, clock: Clock, seconds: float, say: Say, cwd: str | None = None) -> int:
    """Poll the project's deploy command until the merge is live. The command's exit: 0 live, 1 failed, any other
    code (or a command that takes too long) not yet. The watch's: 0 live; 1 failed, or not live by the deadline (the
    step fails, and the flow's own `on_fail` says what that means)."""
    deadline = clock.now() + seconds
    while True:
        try:
            done = subprocess.run(command, shell=True, cwd=cwd, capture_output=True, text=True, timeout=300,
                                  env={**os.environ, "MERGE_SHA": sha})
            code, said = done.returncode, (done.stdout or done.stderr).strip().splitlines()
        except subprocess.TimeoutExpired:
            code, said = 124, ["the deploy command took longer than 300 s"]
        last = said[-1] if said else ""
        if code == 0:
            say(_said(last, "live"))
            return 0
        if code == 1:
            say(_said(last, "failed"))
            return 1
        if clock.now() >= deadline:
            say(f"DEPLOY: not live after {seconds / 60:.0f} min" + (f" ({last})" if last else ""))
            return 1
        clock.sleep(POLL_SECONDS)


def await_merge(forge: Forge, number: int, policy: Policy, clock: Clock, wait_seconds: float, say: Say = print,
                fixes_base: bool = False, hold: Callable[[str], tuple[bool, str] | None] = lambda head: None
                ) -> tuple[int, Gate]:
    """Gate, bring current, wait and re-run what the world ended until the verdict is MERGE. (exit, the last gate)
    Exit: 0 MERGE; 1 FIX, ASK, or a WAIT that will not clear; 2 still WAIT at the deadline; 75 the world, not the
    code, ended a CI job again after a re-run (the flow runs this step again, never the work before it).
    `hold(head)`: whether red CI is the CI system's own doing and it re-runs it ((wait?, words) or None)."""
    deadline, last, held = clock.now() + wait_seconds, "", ""
    reran: set[str] = set()  # heads whose world failures were re-run, once each
    while True:
        g = gather(forge, number, policy, clock.now(), fixes_base)
        if g.update:
            g = bring_current(forge, g)
        shown = render(g)
        if shown != last:
            say(shown)
            last = shown
        if g.verdict is Verdict.MERGE:
            return 0, g
        waiting = g.verdict is Verdict.WAIT
        red_ci_only = g.verdict is Verdict.FIX and g.head and g.settled and g.reasons[-1:] == [f"CI {g.ci}"]
        answer = hold(g.head) if red_ci_only else None
        if answer and answer[1] != held:
            say(f"CI SYSTEM: {answer[1]}")
            held = answer[1]
        waiting = waiting or bool(answer and answer[0])
        world = g.verdict is Verdict.FIX and g.world
        if world and not g.settled:
            waiting = True  # a code failure may still show in what is running
        elif world and g.head not in reran:  # the world ended a job: run it again, once per head
            reran.add(g.head)
            say(f"CI: the world ended a job, not the code: re-running {short(g.head)}")
            try:
                waiting = forge.rerun_world_failures(g.head)
            except ForgeError:
                waiting = False  # it could not be asked: the world's failure stands
        if world and not waiting:
            say(f"NOT MERGED #{number}: the world, not the code, ended a CI job (exit {TEMPFAIL}: run it again)")
            return TEMPFAIL, g
        if not waiting or (g.verdict is Verdict.WAIT and not g.retry):
            say(f"NOT MERGED #{number}: {g.verdict}")
            return 1, g
        if clock.now() >= deadline:
            say(f"NOT MERGED #{number}: still WAIT after {wait_seconds / 60:.0f} min")
            return 2, g
        clock.sleep(POLL_SECONDS)


def merge_now(forge: Forge, g: Gate, method: str = "merge", say: Say = print) -> tuple[int, str]:
    """Merge a pull request the gate said MERGE for, pinned to the head it said it for: a push since fails it.
    (exit, the merge commit)"""
    note_risky(forge, g)
    try:
        sha = forge.merge(g.pr, g.head, method)
    except ForgeError as e:
        try:  # the forge may have merged and been slow to say so: look before calling it a failure
            done = forge.pull_request(g.pr)
        except ForgeError:
            done = None
        if done is None or done.state != "MERGED" or not done.merge_commit:
            say(f"MERGE FAILED #{g.pr}: {e}")
            return 1, ""
        sha = done.merge_commit
    left = "a fork's branch is left alone" if g.fork else forge.delete_branch(g.branch)  # a fork's name is not ours
    say(f"MERGED #{g.pr} as {short(sha)} ({left})  {g.title}")
    return 0, sha


def land(forge: Forge, number: int, policy: Policy, clock: Clock, wait_seconds: float, say: Say = print,
         method: str = "merge", fixes_base: bool = False, deploy: Callable[[str], int] | None = None,
         hold: Callable[[str], tuple[bool, str] | None] = lambda head: None) -> int:
    """`await_merge`, `merge_now` and the deploy watch in a row: what a flow does as separate steps, in one call."""
    code, g = await_merge(forge, number, policy, clock, wait_seconds, say, fixes_base, hold)
    if code:
        return code
    code, sha = merge_now(forge, g, method, say)
    if code or deploy is None or (g.docs_only and not g.risky):
        return code
    return deploy(sha)


def hold(forge: Forge, number: int, label: str, on: bool, say: Say = print) -> int:
    """`factory pr hold|release`: put the hold label on the pull request, or take it off (the decision's side of the gate:
    a held pull request is ASK until a person releases it). Said in words; 1 when the forge refuses or the PR is not open."""
    try:
        pr = forge.pull_request(number)
        if pr.state != "OPEN":
            say(f"#{number} is {pr.state.lower()}: nothing to {'hold' if on else 'release'}")
            return 1
        if (label in pr.labels) == on:
            say(f"#{number} is already {'held' if on else 'released'} (`{label}` is {'on' if on else 'off'})")
            return 0
        forge.set_label(number, label, on)
    except ForgeError as e:
        say(f"#{number}: {e}")
        return 1
    say(f"#{number} {'held' if on else 'released'}: `{label}` is {'on' if on else 'off'}")
    return 0
