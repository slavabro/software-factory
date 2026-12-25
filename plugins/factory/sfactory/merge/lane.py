"""The lane: one way onto the default branch per project, one change after another (docs/designs/merge-gate.md, "The
lane").

Entry is the yes: `factory pr queue N` writes the change's place in the lane's own record (queue.py) at the head the
yes was for, and puts the lane's label on the pull request, which shows it. A pull request a person labels by hand
enters the same way when the lane next looks. A pull request marked to go first (FIRST), or a revert, jumps the line.

The lane builds a candidate, the base plus the change, as a commit of its own on a branch of its own (BRANCH), runs
the checks on it, and moves the base to that same commit: what was tested is what lands. The change's own branch is
not touched, so the yes still stands for its head. Each fact is about one exact commit:

- a conflict is what git says when it merges the base and the change, never the forge's stored flag;
- the checks are the checks of the candidate; not known yet means wait;
- a change already current with the base lands on its own head's checks, without a second run;
- failed checks are run again once before the change is put out, so one flaky test does not eject it, and checks
  that fail on their own re-run put it out;
- the base moved by someone outside the lane: the candidate is built again on it.

A change that conflicts, fails, was pushed since its yes, or no longer passes the merge gate's rules (`decide.permits`,
the one owner of may-this-land) is put out: the reason, and the failed jobs' log, are written on the pull request and
in the record, with a word its own run routes on (OUTCOMES), and the lane goes on. While the base's own checks are
red, or while production's newest rollout failed, the lane holds; only a change marked to go first (a revert, a fix
forward) may pass. The lane does not wait while a rollout soaks: it records which rollout carries each change it
landed (rollouts.py) and takes the next. `[landing] candidates` changes are tested at once: the
second on the base plus the first, and so on.

`run` is one pass: it lands what it can until nothing is queued, the lane holds, or a candidate's checks are not known
yet; then its flow step waits, holding nothing, for CI to finish on that commit, and runs again. Everything it knows is
in the record, so a pass goes on from where the last one was: a candidate still on the current base keeps its checks.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from ..causes import TEMPFAIL
from .. import config as config_mod
from .. import gh as gh_mod, runlog
from ..events import LANE_HEADS, commit_of
from . import queue
from . import rollouts as rollouts_mod
from .checks import Say, State, judge, newest_failed
from .decide import Policy, permits, short
from .forge import Forge, ForgeError
from .gitrepo import Git, GitError
from .model import MERGED, PullRequest

QUEUED = "lane.queued"  # the event a change entering the lane leaves: the landing flow starts on it
LANDED_EVENT = "lane.landed"  # the lane's word that a change landed and its rollout is final: a run waiting on it goes on
OUT_EVENT = "lane.out"  # the lane's word that a change was put out, or closed outside it
TOLD = (LANDED_EVENT, OUT_EVENT)
LABEL = "landing"  # on a pull request in the lane: it shows the place, and a person labels one made by hand with it
FIRST = "landing:first"  # marked to go first: it jumps the line, and may pass a held lane (keep it rare)
BRANCH = LANE_HEADS  # the lane's own branches, lane/<number>: a candidate's checks run there
OUT_MARKER = "<!-- lane:out -->"
OUTCOMES = ("conflict", "checks", "rules")  # why a change was put out: its resolve step, its build, a person
REVERTS = re.compile(r"^Reverts\s+(?:[\w.-]+/[\w.-]+)?#(\d+)\b", re.M)  # the body the forge writes for a revert


RERUNNING = "lane-reruns.json"  # in the step's output folder: the candidates whose re-run was asked for


def read_rerunning(path: Path | None) -> dict[str, str]:
    try:
        data = json.loads(path.read_text()) if path else {}
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def keep_rerunning(path: Path | None, rerunning: dict[str, str]) -> None:
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rerunning))


class Turn(StrEnum):
    AGAIN = "again"  # something changed: look again now
    WAIT = "wait"  # a candidate's checks are not known yet: look again once CI's word on it comes
    DONE = "done"  # nothing is queued
    HELD = "held"  # the lane holds, and nothing queued may pass it


def reverts(title: str, body: str) -> int:
    """The pull request a revert reverts, from the body the forge writes for one; 0 for any other."""
    found = REVERTS.search(body or "")
    return int(found.group(1)) if found and title.startswith("Revert ") else 0


@dataclass
class Lane:
    project: str
    base: str  # the default branch
    forge: Forge
    git: Git
    policy: Policy
    landing: config_mod.Landing
    log: Callable[[str], str]  # the failed jobs' log of a commit
    say: Say
    rollouts: rollouts_mod.Read | None = None  # production's rollouts; None: the project ships nothing
    # candidates whose re-run was asked for: the newest failure then (checks.newest_failed), kept by the step between
    # its passes; a newer one is the re-run's
    rerunning: dict[str, str] = field(default_factory=dict)
    waits_on: str = ""  # the candidate whose checks the pass ended waiting for
    about: str = ""  # its pull request's url when the candidate is that pull request's own head (its CI is the PR's)

    # ---- entry -------------------------------------------------------------------------------------------------

    def enter(self, number: int, by: str, first: bool = False) -> int:
        """The yes: put the pull request in the queue at its head now. The merge gate's hold comes off (this is the
        person's release), the lane's label goes on. 0 queued; 1 not open, or the forge refused."""
        try:
            pr = self.forge.pull_request(number)
            if pr.state == MERGED:  # the person merged it themselves: it has landed, and the run's wait reads so
                self.merged(queue.queue(self.project, number, pr.head, pr.title, by), pr)
                return 0
            if pr.state != "OPEN":
                self.say(f"#{number} is {pr.state.lower()}: nothing to land")
                return 1
            revert = reverts(pr.title, pr.body)
            entry = queue.queue(self.project, number, pr.head, pr.title, by, first or bool(revert), revert)
            if self.policy.hold_label in pr.labels:
                self.forge.set_label(number, self.policy.hold_label, False)  # the yes is the person's release
            for label in (LABEL, *([FIRST] if entry.priority else [])):
                if label not in pr.labels:
                    self.forge.set_label(number, label, True)
        except ForgeError as e:
            self.say(f"#{number}: {e}")
            return 1
        place = [e.pr for e in queue.waiting(self.project)].index(number) + 1
        self.say(f"QUEUED #{number} at {short(pr.head)}: place {place} in the lane"
                 + (" (marked to go first)" if entry.priority else ""))
        return 0

    def adopt(self) -> None:
        """A pull request labelled by hand enters at its head now; one put out and labelled again takes its place
        back."""
        for number in unknown_labelled(self.project, self.forge):
            pr = self.forge.pull_request(number)
            if pr.state == "OPEN":
                revert = reverts(pr.title, pr.body)
                queue.queue(self.project, number, pr.head, pr.title, "label", FIRST in pr.labels or bool(revert), revert)
                self.say(f"QUEUED #{number} at {short(pr.head)}: labelled `{LABEL}` by hand")

    # ---- the loop ----------------------------------------------------------------------------------------------

    def run(self) -> tuple[int, dict[str, str] | None]:
        """One pass: land what is queued, one after another, until the lane must wait. (0, None) nothing is left or
        the lane holds (the record says why); (0, match) a candidate's checks are not known yet: the step waits for
        CI to finish on that commit (`ci.branch_passed`, `ci.branch_failed` with this data) and runs again, going on
        from the lane's record; (75, None) the world could not be read (the step runs again)."""
        last = ""
        while True:
            self.waits_on = self.about = ""
            try:
                turn, words = self.turn()
            except (ForgeError, GitError) as e:
                self.say(f"LANE: the world could not be read: {e} (exit {TEMPFAIL}: run it again, it goes on from here)")
                return TEMPFAIL, None
            if words != last:
                self.say(f"LANE: {words}")
                last = words
            if turn in (Turn.DONE, Turn.HELD):
                return 0, None
            if turn is not Turn.AGAIN:
                return 0, {"commit": commit_of(self.waits_on)} if self.waits_on else {}

    def turn(self) -> tuple[Turn, str]:
        """One look at the lane, and the one thing it does next."""
        failed = self.follow()
        self.adopt()
        waiting = queue.waiting(self.project)
        holds = [f"the rollout of {failed.release} failed: revert it, or fix forward (a change marked to go first)"
                 ] if failed else []
        if (red := self.forge.base_ci(self.base)).red:  # whether or not a change waits: a red base is the lane's fact
            holds.append(f"{self.base}'s checks are red ({red.url}): nothing lands on top of it but a change marked to "
                         "go first")
        queue.hold(self.project, "; ".join(holds))
        if not waiting:
            return Turn.DONE, "nothing queued" + (f"; held: {holds[0]}" if holds else "")
        if holds:
            waiting = [e for e in waiting if e.priority]
            if not waiting:
                return Turn.HELD, "; ".join(holds)
        tip = self.git.tip(self.base)
        self.git.fetch(tip)
        train: list[queue.Entry] = []
        for entry in waiting[:self.landing.candidates]:
            made = self.prepare(entry, tip, first=not train)
            if made is Turn.AGAIN:
                return made, f"#{entry.pr} left the lane"
            if isinstance(made, Turn):
                break  # it waits for the ones before it to land
            train.append(made)
            tip = made.candidate
        return self.judge(train)

    def prepare(self, entry: queue.Entry, tip: str, first: bool) -> queue.Entry | Turn:
        """The entry's candidate on `tip`, built and pushed when it has none there yet. Turn.AGAIN when the entry left
        the lane; Turn.WAIT when it conflicts with an earlier candidate (it is tested once those landed)."""
        pr = self.forge.pull_request(entry.pr)
        if entry.state == queue.TESTING and entry.candidate:
            try:
                self.git.fetch(entry.candidate)  # a run that goes on may be in another checkout than the one that built it
            except GitError:
                entry = queue.put(entry, state=queue.QUEUED, candidate="", base="", reason="its candidate is gone: "
                                  "building it again")
            else:
                if self.git.contains(tip, entry.candidate):
                    return self.landed(entry, pr.branch, pr.cross_repo)  # moved before the lane stopped: recorded now
        if pr.state == MERGED:  # merged outside the lane: the goal, reached by the person's own hand
            self.merged(entry, pr)
            return Turn.AGAIN
        if pr.state != "OPEN":
            queue.put(entry, state=queue.GONE, reason=f"{pr.state.lower()} outside the lane")
            return Turn.AGAIN
        if pr.head != entry.head:
            return self.put_out(entry, "rules", f"pushed since the yes (now {short(pr.head)}, the yes was for "
                                                f"{short(entry.head)}): its own run queues it again")
        denied = permits(pr, self.forge.files(entry.pr), self.policy)
        if denied:
            return self.put_out(entry, "rules", f"the merge gate says {denied[0]}: {denied[1]}")
        if entry.state == queue.TESTING and entry.candidate and entry.base == tip:
            return entry  # built on this base already: its checks go on
        self.git.fetch(entry.head)
        if self.git.contains(entry.head, tip):
            candidate = entry.head  # current with the base: its own checks are the candidate's
        else:
            built = self.git.build(tip, entry.head, f"Merge pull request #{entry.pr} from {pr.branch}\n\n{pr.title}")
            if built.conflicts:
                if not first:
                    return Turn.WAIT
                return self.put_out(entry, "conflict", f"conflicts with {self.base} at {short(tip)} in "
                                    + ", ".join(built.conflicts[:8]) + (" …" if len(built.conflicts) > 8 else ""),
                                    against=tip)
            candidate = built.sha
            refused = self.git.push(candidate, f"{BRANCH}{entry.pr}", force=True)
            if refused:
                raise GitError(f"the candidate could not be pushed: {refused}")
        return queue.put(entry, state=queue.TESTING, candidate=candidate, base=tip, reruns=0, outcome="", log="",
                         reason=f"testing {short(candidate)}" + ("" if candidate == entry.head else
                                                                 f" ({self.base} at {short(tip)} with the change)"))

    def judge(self, train: list[queue.Entry]) -> tuple[Turn, str]:
        """The first candidate's checks: land it, run them again, put it out, or wait."""
        if not train:
            return Turn.WAIT, "waiting for the changes before it"
        entry = train[0]
        self.waits_on = entry.candidate
        if entry.candidate == entry.head:  # current with the base: its checks run on the pull request, which can be heard
            self.about = self.forge.pull_request(entry.pr).url
        found = self.forge.commit_checks(entry.candidate)
        seen = judge(found, self.policy, entry.candidate)
        asked = self.rerunning.get(entry.candidate)
        if seen.state in (State.RED, State.WORLD) and asked and newest_failed(found) <= asked:
            return Turn.WAIT, f"#{entry.pr}: waiting for the re-run to show"  # what shows is the run before it
        self.rerunning.pop(entry.candidate, None)
        if seen.state in (State.WAIT, State.NONE):
            queue.put(entry, reason=f"testing {short(entry.candidate)}: {seen.words}")
            return Turn.WAIT, f"#{entry.pr} at {short(entry.candidate)}: {seen.words}"
        if seen.state is State.WORLD:  # the world ended a job, not the code: run it again, never at the change's cost
            self.forge.rerun_world_failures(entry.candidate)
            self.rerunning[entry.candidate] = newest_failed(found)
            queue.put(entry, reason=f"checks {seen.words}: the world ended a job, running it again")
            return Turn.WAIT, f"#{entry.pr}: the world ended a job, running it again"
        if seen.state is State.RED:
            if not entry.reruns and self.forge.rerun_failed(entry.candidate):  # once: red again on its re-run counts
                self.rerunning[entry.candidate] = newest_failed(found)
                queue.put(entry, reruns=entry.reruns + 1, reason=f"checks {seen.words}: running them again, once")
                return Turn.WAIT, f"#{entry.pr}: checks {seen.words}, running them again"
            try:
                text = self.log(entry.candidate).strip()
            except Exception as e:  # noqa: BLE001 — whatever the CI system's command does: said, never raised
                text = f"(the log could not be read: {str(e)[:200]})"
            self.put_out(entry, "checks", f"checks {seen.words} on {short(entry.candidate)}"
                         + (f" after {entry.reruns} re-run(s)" if entry.reruns else ""), text)
            self.rebuild(train[1:])  # built on top of it
            return Turn.AGAIN, f"#{entry.pr} put out: checks {seen.words}"
        if self.git.tip(self.base) != entry.base:
            self.rebuild(train)
            return Turn.AGAIN, f"{self.base} moved outside the lane: building the candidate again"
        refused = self.git.push(entry.candidate, self.base)
        if refused:
            self.rebuild(train)
            return Turn.AGAIN, f"{self.base} moved while landing #{entry.pr}: building the candidate again"
        pr = self.forge.pull_request(entry.pr)
        self.landed(entry, pr.branch, pr.cross_repo)
        return Turn.AGAIN, f"#{entry.pr} landed as {short(entry.candidate)}"

    def follow(self) -> rollouts_mod.Rollout | None:
        """Record which rollout carries each landed change and how it went; the newest finished rollout when it
        failed (the lane then holds). A record that cannot be read changes nothing and is said."""
        if self.rollouts is None:
            return None
        try:
            found = self.rollouts()
        except Exception as e:  # noqa: BLE001 — the deploy record is the world's: said, and landing goes on
            self.say(f"LANE: the rollouts could not be read ({str(e)[:200]})")
            return None
        for entry, carrier, seen, key in carried(self.project, found, self.git.contains):
            if (seen, key) != (entry.rollout_state, entry.rollout):
                queue.put(entry, rollout=key, rollout_state=seen)
                if carrier:
                    self.say(f"ROLLOUT #{entry.pr}: {seen} ({carrier.release}, {carrier.version[:7]})")
        return rollouts_mod.newest_failed(found)

    # ---- what becomes of a change ------------------------------------------------------------------------------

    def landed(self, entry: queue.Entry, branch: str, fork: bool) -> Turn:
        queue.put(entry, state=queue.LANDED, landed=entry.candidate, landed_at=queue.now(),
                  rollout_state=rollouts_mod.WAITING if self.rollouts else rollouts_mod.NONE,
                  reason=f"landed on {self.base} as {short(entry.candidate)}")
        self.say(f"LANDED #{entry.pr} as {short(entry.candidate)}  {entry.title}")
        if entry.candidate != entry.head:
            self.git.delete(f"{BRANCH}{entry.pr}")
        try:
            self.forge.set_label(entry.pr, LABEL, False)
        except ForgeError:
            pass  # the forge marks it merged; a label left on a merged pull request is no fact the lane reads
        if not fork:
            self.forge.delete_branch(branch)
        return Turn.AGAIN

    def merged(self, entry: queue.Entry, pr: PullRequest) -> None:
        """A pull request the person merged outside the lane has landed, as the forge merged it (its merge commit,
        else its head): recorded as the lane records its own landings, so its rollout is followed and its run told."""
        at = pr.merge_commit or pr.head
        queue.put(entry, state=queue.LANDED, landed=at, landed_at=queue.now(), candidate="", base="",
                  rollout_state=rollouts_mod.WAITING if self.rollouts else rollouts_mod.NONE,
                  reason=f"merged by hand on {self.base} as {short(at)}")
        self.say(f"LANDED #{entry.pr} as {short(at)}: merged by hand  {entry.title}")

    def put_out(self, entry: queue.Entry, outcome: str, reason: str, log: str = "", against: str | None = None) -> Turn:
        """Out of the lane, with the reason (and the log) on the pull request and in the record; its run takes it back.
        The record keeps the base it failed against (`against`: the tip it conflicts with; else the base its candidate
        was built on), which its run's cause names (`landing`)."""
        queue.put(entry, state=queue.OUT, outcome=outcome, reason=reason, log=log, candidate="",
                  base=entry.base if against is None else against)
        self.say(f"PUT OUT #{entry.pr}: {reason}")
        body = f"{OUT_MARKER}\n**Put out of the lane:** {reason}."
        if log:  # kept as its excerpt ([logs] excerpt_lines); its end, when longer than the forge takes
            fold = ("<details><summary>The failed jobs' log</summary>\n\n```\n", "\n```\n</details>")
            cut = "(cut to what a comment may hold: the lane's record has all of it)\n"
            room = gh_mod.BODY_CHARS - len(body) - len("\n\n") - sum(map(len, fold))
            shown = log if len(log) <= room else cut + log[-(room - len(cut)):]
            body += f"\n\n{fold[0]}{shown}{fold[1]}"
        try:
            self.forge.comment(entry.pr, body)
            self.forge.set_label(entry.pr, LABEL, False)
        except ForgeError as e:
            self.say(f"#{entry.pr}: the forge was not told ({e}); the lane's record says it")
        self.git.delete(f"{BRANCH}{entry.pr}")
        return Turn.AGAIN

    def rebuild(self, entries: list[queue.Entry]) -> None:
        for e in entries:
            queue.put(e, state=queue.QUEUED, candidate="", base="", reruns=0, reason="waiting its turn")


def unknown_labelled(project: str, forge: Forge) -> list[int]:
    """The open pull requests labelled for the lane that it does not hold: labelled by hand, or put out and labelled
    again."""
    labelled = tuple(forge.labelled(LABEL))
    known = {e.pr: e.state for e in queue.entries(project, prs=labelled)} if labelled else {}
    return [n for n in labelled if known.get(n) not in (*queue.WAITING, queue.LANDED)]


def carried(project: str, found: list[rollouts_mod.Rollout], contains: rollouts_mod.Contains,
            ) -> list[tuple[queue.Entry, rollouts_mod.Rollout | None, str, str]]:
    """What the rollout record says of each landed change whose rollout the lane has not recorded final: (the change,
    the rollout carrying it or None, its state, the rollout's key). The one reading the lane records (`follow`) and
    looks for work by (`pending`)."""
    out = []
    for entry in queue.entries(project, (queue.LANDED,), rollout_not_in=tuple(rollouts_mod.FINAL)):
        carrier = rollouts_mod.carrying(found, entry.landed, contains)
        out.append((entry, carrier, rollouts_mod.state(carrier), (carrier.id or carrier.version) if carrier else ""))
    return out


def pending(project: str, base: str, forge: Forge, rollouts: rollouts_mod.Read | None = None,
            contains: rollouts_mod.Contains | None = None) -> str:
    """What the lane has to do, in words; "" when it has nothing: no change waits, no landed change's rollout ended
    without the lane recording it, it holds nothing, the base's checks are not red, and no pull request is labelled for
    it by hand. Read from the lane's record, the rollout record (`rollouts`, with `contains` to tell which rollout
    carries a change) and the forge, with no checkout: a landing that has nothing to do starts no run. A rollout not
    begun or still going is no work: only its own event (`rollout.succeeded`, `rollout.failed`) can end it, and that
    starts the landing. A red base is work: the lane's run records the hold, which shows where a person looks."""
    if waiting := queue.waiting(project):
        return "waiting: " + ", ".join(f"#{e.pr}" for e in waiting)
    if words := owed(project):
        return "a run waits for the lane's word on " + ", ".join(f"#{w['data']['pr']}" for w in words)
    if landed := queue.entries(project, (queue.LANDED,), rollout_not_in=tuple(rollouts_mod.FINAL)):
        if rollouts is None or contains is None:  # no record to read it from: the lane's run reads it
            return "the rollout of " + ", ".join(f"#{e.pr}" for e in landed) + " is not recorded yet"
        try:
            ended = [e for e, _, seen, _ in carried(project, rollouts(), contains) if seen in rollouts_mod.FINAL]
        except Exception as e:  # noqa: BLE001 — the deploy record is the world's: the lane's run reads it and says
            return f"the rollouts could not be read ({str(e)[:200]}): the lane's run reads them"
        if ended:
            return "the rollout of " + ", ".join(f"#{e.pr}" for e in ended) + " ended, and the lane has not recorded it"
    if held := queue.held(project)[0]:
        return f"it holds ({held}): the next look may lift it"
    if (red := forge.base_ci(base)).red:
        return f"{base}'s checks are red ({red.url}): the lane records the hold"
    if labelled := unknown_labelled(project, forge):
        return "labelled by hand: " + ", ".join(f"#{n}" for n in labelled)
    return ""


def landing(project: str, number: int, say: Say,
            outcome: Callable[[str, str, dict[str, str]], None] = lambda word, summary, facts: None) -> int | None:
    """One read of the lane's record for the pull request: the delivery run's "wait for the landing". The landing flow
    writes the record; this only reads it. 0 landed and its rollout healthy (or the project ships nothing); 1 put out
    (`outcome(word, why, facts)`: conflict, checks or rules, the failed jobs' log said last, so the step it goes back
    to reads it; `facts`, the base it failed against, which the step's cause names), its rollout failed (`rollout`), closed outside the lane, or not in the lane; None while it is not settled: the
    step waits for the lane's word on it (TOLD), which the landing flow sends once it is."""
    entry = queue.get(project, number)
    if entry is None:
        say(f"NOT QUEUED #{number}: the lane has no record of it (factory pr queue {number})")
        return 1
    held = queue.held(project)[0]
    words = f"{entry.state}: {entry.reason}" + (f" (the lane holds: {held})" if held and entry.state in
                                                 queue.WAITING else "")
    if entry.state == queue.LANDED:
        words = f"landed as {short(entry.landed)}; its rollout: {entry.rollout_state or rollouts_mod.WAITING}"
    say(f"LANDING #{number}: {words}")
    if entry.state == queue.OUT:
        outcome(entry.outcome, entry.reason, {"against": entry.base} if entry.base else {})
        if entry.log:
            say("The failed jobs' log:")
            say(entry.log)
        return 1
    if entry.state == queue.GONE:
        return 1
    if entry.state == queue.LANDED and entry.rollout_state in rollouts_mod.FINAL:
        if entry.rollout_state == rollouts_mod.FAILED:
            outcome("rollout", f"the rollout that carries it failed ({entry.rollout}): revert it, or fix forward",
                    {"landed": entry.landed})
            return 1
        return 0
    return None


def settled(entry: queue.Entry) -> dict[str, Any] | None:
    """The lane's word on a change it is done with, as an event: LANDED_EVENT once it landed and its rollout is final
    (or nothing ships), OUT_EVENT once it was put out or closed outside the lane; None while it is not settled."""
    data = {"pr": str(entry.pr)}
    if entry.state == queue.LANDED and entry.rollout_state in rollouts_mod.FINAL:
        return {"event": LANDED_EVENT, "data": {**data, "landed": entry.landed, "rollout": entry.rollout_state}}
    if entry.state in (queue.OUT, queue.GONE):
        return {"event": OUT_EVENT, "data": {**data, "outcome": entry.outcome or entry.state}}
    return None


def owed(project: str) -> list[dict[str, Any]]:
    """The lane's word owed to the runs waiting on it: for each open run of the project waiting for a TOLD event on a
    pull request (runlog.waiting), that change's `settled` event once it is settled. Read from the lane's record and the
    run log, so a word lost on its way (an engine that was down, the lane run by hand) is sent by the next pass."""
    prs = {w.match["pr"] for r in runlog.open_runs() if r.project == project and (w := runlog.waiting(r)) is not None
           and set(w.events) & set(TOLD) and w.match.get("pr", "").isdigit()}
    out = []
    for pr in sorted(prs, key=int):
        entry = queue.get(project, int(pr))
        if entry is not None and (said := settled(entry)) is not None:
            out.append(said)
    return out
