"""A support case and its rules. Pure: no I/O, the clock is a parameter."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace

from .operations import Operation, applies, known, mode
from .policy import ASK, AUTO, OFF, Policy
from .signals import Signal, stamp

DUE, HANDLING, WAITING, CLOSED = "due", "handling", "waiting", "closed"
VERIFY, FIX, PERSON = "verify", "fix", "person"  # what a waiting case waits for
CLEARED, DISMISSED, MERGED, GONE = "signal cleared", "dismissed", "merged", "what it was about is gone"
QUIET = frozenset({DISMISSED, MERGED})  # closed so: the cause says nothing more for `reopen_hours`
NEXT = "next"  # a `watch`: the cause's next occurrence
OPERATE, TRIAGE, DIAGNOSE, QUESTION, MERGE = "operate", "triage", "diagnose", "ask", "merged"  # what is next
# In escalation order (the highest is how far a case went); changed, every case already logged would read as another.
# source: the case log's stored codes: every attempt it holds says its level by these
CRASH, L1, L2, L3 = 0, 1, 2, 3  # an attempt's level: support's own run died, an operation, a diagnosis, a person
STARTED, DONE, FAILED = "started", "done", "failed"  # an attempt's result
WAKE_LEASE = dt.timedelta(minutes=15)  # a started support run claims its case within this, or it is woken again
WATCH_LIMIT = dt.timedelta(days=8)  # the longest a mend is watched for an end (a weekly schedule fits)
ASK_AGAIN = dt.timedelta(hours=24)  # a question whose run ended with no answer is asked again after this


@dataclass(frozen=True)
class Case:
    id: int
    project: str
    key: str
    kind: str
    summary: str
    opened: str
    updated: str
    state: str = DUE
    waiting_on: str = ""
    count: int = 1
    round: int = 0  # a person's "try again" starts a new round of attempts
    run: str = ""  # the support run handling it
    doing: str = ""  # the operation that run is to do
    since: str = ""  # when its wait began
    until: str = ""  # when a verify wait ends
    watch: str = ""  # what a verify wait watches (`Outcome.watch`); "" once that ended
    awaits: str = ""  # the same for a person
    recurs: str = ""  # its kind's (`Kind.recurs`)
    woken: str = ""
    wakes: int = 0
    task: str = ""  # the ticket filed for it
    note: str = ""  # the person's words
    stopped: str = ""  # why support itself could not go on, in words; "" when it asked properly
    closed: str = ""
    closed_why: str = ""
    seen: str = ""  # when its latest raising signal happened; that signal's event and data
    event: str = ""
    data: Mapping[str, str] = field(default_factory=dict)
    offer: str = ""  # an operation the question offers (its mode is "ask")
    granted: str = ""  # one a person said yes to, for this round


@dataclass(frozen=True)
class Attempt:
    case: int
    round: int
    level: int
    action: str
    run: str
    at: str
    result: str  # STARTED | DONE | FAILED
    says: str = ""  # what came of it, for a person
    detail: Mapping[str, str] = field(default_factory=dict)  # a diagnosis's recommendation, unknown, person_first


def closed_as(case: Case, why: str, now: dt.datetime) -> Case | None:
    if case.state == CLOSED:
        return None
    return replace(case, state=CLOSED, waiting_on="", until="", watch="", closed=stamp(now), closed_why=why,
                   updated=stamp(now))


def requeued(case: Case, now: dt.datetime) -> Case:
    """Back in line: the next support run takes the next rung."""
    return replace(case, state=DUE, waiting_on="", until="", watch="", woken="", doing="", updated=stamp(now))


def _latest(case: Case, signal: Signal) -> Case:
    return replace(case, event=signal.event, data=dict(signal.data), summary=signal.summary, seen=signal.at,
                   recurs=signal.recurs)


def take(open_case: Case | None, last_closed: Case | None, cleared: str, signal: Signal, project: str,
         now: dt.datetime, policy: Policy) -> tuple[Case | None, str]:
    """(the case to save, what happened): opened, joined, reopened, cleared or ignored. An id of 0 is a new case.
    `cleared`: when the cause last cleared ("" never). Signals come in any order: what happened later wins."""
    at = stamp(now)
    if signal.clears:
        if open_case is None or signal.at < open_case.seen:
            return None, "ignored"
        return closed_as(open_case, CLEARED, now), "cleared"
    if cleared and signal.at <= cleared:
        return None, "ignored"
    if open_case is not None:
        joined = replace(_latest(open_case, signal) if signal.at >= open_case.seen else open_case,
                         count=open_case.count + 1, updated=at)
        if joined.state == WAITING and joined.waiting_on == VERIFY and signal.at >= joined.since:  # it did not hold
            joined = requeued(joined, now)
        return joined, "joined"
    if last_closed is not None and at < stamp(
            dt.datetime.fromisoformat(last_closed.closed) + dt.timedelta(hours=policy.reopen_hours)):
        again = replace(_latest(last_closed, signal), count=last_closed.count + 1, updated=at)
        if last_closed.closed_why in QUIET:
            return again, "ignored"
        return replace(requeued(again, now), closed="", closed_why=""), "reopened"
    return Case(0, project, signal.key, signal.kind, signal.summary, at, at, seen=signal.at, event=signal.event,
                data=dict(signal.data), recurs=signal.recurs), "opened"


# The rules of `CaseLog.move`: each reads the case as it is now and gives the case after, or None when it is not in the
# state, or not held by the run, the rule starts from. Run twice by one run, a rule changes nothing the second time.

def claimed(case: Case, run: str, now: dt.datetime) -> Case | None:
    if case.state == HANDLING and case.run == run:
        return case
    if case.state != DUE:
        return None
    return replace(case, state=HANDLING, run=run, woken="", stopped="", doing="", updated=stamp(now))


def held(case: Case, run: str) -> Case | None:
    """The case unchanged, while `run` handles it."""
    return case if case.state == HANDLING and case.run == run else None


def set_to(case: Case, run: str, operation: str) -> Case | None:
    """What the run that holds it is to do."""
    return replace(case, doing=operation) if held(case, run) else None


def released(case: Case, run: str, now: dt.datetime, offer: str = "") -> Case | None:
    """Its run is done with it and nothing is waited for: back in line, with an operation to offer when one is named."""
    return replace(requeued(case, now), offer=offer or case.offer) if held(case, run) else None


def waits(case: Case, run: str, on: str, now: dt.datetime, policy: Policy, watch: str = "", awaits: str = "",
          task: str = "") -> Case | None:
    """The case its run leaves waiting: for a person, for its ticket, or to see a mend hold."""
    if case.state == WAITING and case.run == run:
        return case
    if held(case, run) is None:
        return None
    until = stamp(now + (WATCH_LIMIT if watch else dt.timedelta(minutes=policy.verify_minutes))) if on == VERIFY else ""
    return replace(case, state=WAITING, waiting_on=on, since=stamp(now), until=until, watch=watch, awaits=awaits,
                   doing="", task=task or case.task, updated=stamp(now))


def leased(case: Case, now: dt.datetime) -> bool:
    return bool(case.woken) and now - dt.datetime.fromisoformat(case.woken) < WAKE_LEASE


def woken(case: Case, now: dt.datetime) -> Case | None:
    if case.state != DUE or leased(case, now):
        return None
    return replace(case, woken=stamp(now), wakes=case.wakes + 1)


def answered(case: Case, run: str, note: str, approved: bool, now: dt.datetime) -> Case | None:
    """The person said try again: a new round, which may file a ticket of its own."""
    if case.state != WAITING or case.waiting_on != PERSON or case.run != run:
        return None
    return replace(requeued(case, now), round=case.round + 1, note=note, task="", offer="",
                   granted=case.offer if approved else "")


def stopped(case: Case, why: str, now: dt.datetime) -> Case | None:
    """Support cannot go on by itself and no question is open: it is tried again after `ASK_AGAIN`."""
    if case.state not in (DUE, HANDLING):
        return None
    return replace(case, state=WAITING, waiting_on=PERSON, stopped=why, since=stamp(now), updated=stamp(now))


def orphaned(case: Case, run: str, before: bool, now: dt.datetime) -> Case | None:
    """Its support run ended and left it handling: back in line, or a person's when that happened `before`."""
    if held(case, run) is None:
        return None
    return stopped(case, "support failed twice", now) if before else requeued(case, now)


def absorbed(case: Case, count: int, now: dt.datetime) -> Case | None:
    """Another case turned out to be this one."""
    return None if case.state == CLOSED else replace(case, count=case.count + count, updated=stamp(now))


def tried(case: Case, attempts: Sequence[Attempt], level: int) -> int:
    return sum(a.case == case.id and a.round == case.round and a.level == level for a in attempts)


def may(case: Case, operation: Operation, policy: Policy) -> bool:
    """The operation fits the case and the project lets support consider it (auto or ask)."""
    return mode(operation, policy) != OFF and applies(operation, case.kind, case.event, case.data)


@dataclass(frozen=True)
class Step:
    what: str  # OPERATE | TRIAGE | DIAGNOSE | QUESTION | MERGE
    operation: str = ""  # to do, or with QUESTION to offer
    same_as: int = 0  # with MERGE: the case it belongs to


def next_step(case: Case, attempts: Sequence[Attempt], operations: Sequence[Operation], policy: Policy) -> Step:
    """What the ladder says next: the operation a person granted; a known one once a round; else triage, which
    may choose another or a diagnosis; after one diagnosis, a person. Once asked in this round, it is theirs."""
    if case.offer or tried(case, attempts, L3):
        return Step(QUESTION, case.offer)
    fit = [o for o in operations if may(case, o, policy)]
    if case.granted and not tried(case, attempts, L1) and any(o.id == case.granted for o in fit):
        return Step(OPERATE, case.granted)
    sure = [o for o in fit if known(o, case.data)]
    if sure and not tried(case, attempts, L1):  # once a round: the case is the cause, and it came back
        first = next((o for o in sure if mode(o, policy) == AUTO), None)
        return Step(OPERATE, first.id) if first else Step(QUESTION, sure[0].id)
    return Step(TRIAGE) if tried(case, attempts, L2) < 1 else Step(QUESTION)


def choose(case: Case, attempts: Sequence[Attempt], operations: Sequence[Operation], policy: Policy,
           proposed: Mapping[str, object], others: Collection[int]) -> Step:
    """What a triage's proposal comes to: the rules have the last word. `others`: the project's other open cases.
    ValueError, in words for the agent that wrote it, when it is no proposal at all."""
    what, wanted, same = proposed.get("next"), proposed.get("operation"), proposed.get("same_as")
    if what not in (OPERATE, DIAGNOSE, QUESTION, MERGE):
        raise ValueError(f'"next" must be operate, diagnose, ask or merged, not {what!r}')
    if what == MERGE:
        if not isinstance(same, int) or same not in others:
            raise ValueError(f'"same_as" must be another open case, not {same!r}')
        return Step(MERGE, same_as=same)
    if what == OPERATE:
        op = next((o for o in operations if o.id == wanted and may(case, o, policy)), None)
        if op is not None and not tried(case, attempts, L1):
            return Step(QUESTION if mode(op, policy) == ASK else OPERATE, op.id)
        what = DIAGNOSE  # nothing fits, or the tries are spent
    return Step(QUESTION) if what == DIAGNOSE and tried(case, attempts, L2) else Step(str(what))


def expired(case: Case, ended: bool, ticket: str, now: dt.datetime, policy: Policy) -> Case | None:
    """The case after its wait ran out, or None while it still waits. `ended`: what it watches has ended (for a person's
    wait, the run that asked); `ticket`: its ticket's status."""
    if case.state != WAITING:
        return None
    if case.waiting_on == PERSON:
        over = now - dt.datetime.fromisoformat(case.since) >= ASK_AGAIN
        return requeued(case, now) if over and (ended or case.stopped) else None
    if case.waiting_on == FIX:
        if ticket == "dropped":  # the person's answer: not worth fixing
            return closed_as(case, DISMISSED, now)
        if ticket != "done":
            return None
        wait = WATCH_LIMIT if case.recurs else dt.timedelta(minutes=policy.verify_minutes)
        return replace(case, waiting_on=VERIFY, since=stamp(now), watch=NEXT if case.recurs else "",
                       awaits=case.recurs, until=stamp(now + wait), updated=stamp(now))
    if case.watch and ended:  # its clear is on the way: the grace
        return replace(case, watch="", until=stamp(now + dt.timedelta(minutes=policy.verify_minutes)),
                       updated=stamp(now))
    return requeued(case, now) if stamp(now) >= case.until else None


def question_is_old(case: Case, now: dt.datetime) -> bool:
    """Its question has been open longer than `ASK_AGAIN`: the composition ends it with no answer."""
    return (case.state == WAITING and case.waiting_on == PERSON
            and now - dt.datetime.fromisoformat(case.since) >= ASK_AGAIN)


def handled(case: Case, attempts: Sequence[Attempt]) -> str:
    """How far support got in this round, for a person: the highest level tried. A triage that went no further (it chose
    to ask you) is a first look, not a diagnosis."""
    now = [a for a in attempts if a.round == case.round]
    top = max((a.level for a in now), default=CRASH)
    if top == L2 and all(a.action == "triage" for a in now if a.level == L2):
        return "a first look"
    return {CRASH: "nothing yet", L1: "automatic action", L2: "diagnosis", L3: "asked you"}[top]


def state_words(case: Case, asking: bool, spend: bool, busy: bool, when: Callable[[str], str],
                running: bool = False) -> str:
    """The case's state for a person, the same on every face. `asking`: its question is open; `busy`: an open run owns
    its work; `running`: the case's own support run is still open (between its answer, or its escalation, and the next
    step); `when`: the face's time."""
    again = when(stamp(dt.datetime.fromisoformat(case.since) + ASK_AGAIN)) if case.since else ""
    if case.state == CLOSED:
        return f"closed: {case.closed_why}"
    if case.state == HANDLING:
        return "being handled"
    if case.state == DUE:
        return "waits: an open run is on it" if busy else "next in line" if spend else "waits: the spend switch is off"
    if case.waiting_on == FIX:
        return f"waits for the fix, task {case.task}"
    if case.waiting_on == PERSON:
        if asking:
            return "waits for you"
        if running:
            return "being handled"
        return f"stopped: {case.stopped}; tried again after {again}" if case.stopped \
            else f"your answer did not come; asked again after {again}"
    return f"waits for {case.awaits}" if case.watch else f"checking it holds until {when(case.until)}"


def wakeable(cases: Sequence[Case], busy: Collection[int], now: dt.datetime, policy: Policy) -> list[Case]:
    """The due cases to wake now, oldest first, within `max_handling` (a woken case counts until its lease ends). A case
    whose work an open run owns is left to that run, and wakes when the run ends."""
    due = [c for c in cases if c.state == DUE]
    taken = sum(leased(c, now) for c in due) + sum(c.state == HANDLING for c in cases)
    waiting = sorted((c for c in due if not leased(c, now) and c.id not in busy), key=lambda c: (c.updated, c.id))
    return waiting[:max(0, policy.max_handling - taken)]
