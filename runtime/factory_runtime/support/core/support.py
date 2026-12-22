"""The support department: what it does with a case at each rung, the same in every system. A composition gives it the
ports and its operations, and calls these from whatever runs its work (a flow's steps, a product's workflow)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from ..ports import CaseLog, Notifier, Operator, Tickets
from . import model
from .evidence import redact, sentence
from .model import Attempt, Case, Step
from .operations import Operation, Outcome
from .policy import Policy
from .signals import stamp

NOTHING = "nothing"  # the case is no longer this run's: the run ends well
BODY_LIMIT = 4000  # characters of a ticket's body


@dataclass(frozen=True)
class Facts:
    """What the system knows that the case log does not, by case id. `ended` is keyed by the case and by what it was read
    for (`read_for`): a sweep whose facts are older than the case's latest claim or wait leaves the case alone."""
    ended: frozenset[tuple[int, str]] = frozenset()  # (case, run or watch): that support run, or what it watches, ended
    gone: frozenset[int] = frozenset()  # what the case is about exists no more
    busy: frozenset[int] = frozenset()  # an open run owns the work the case is about

    @staticmethod
    def read_for(case: Case) -> str:
        """What `ended` is read for: what a verify or fix wait watches, else the support run that holds or asked it."""
        return case.watch if case.state == model.WAITING and case.waiting_on != model.PERSON else case.run

    def has_ended(self, case: Case) -> bool:
        return (case.id, self.read_for(case)) in self.ended


@dataclass(frozen=True)
class Wake:
    """A support run to start for a case. `key` names the start: the same key starts nothing twice."""
    case: Case
    step: str  # what the run is for: model.OPERATE | TRIAGE | QUESTION
    key: str


@dataclass(frozen=True)
class Question:
    case: Case
    offer: Operation | None
    finding: str  # "" when nothing is known beyond the case's summary
    tried: tuple[str, ...]
    recommended: str  # "approved" | "changes" | "rejected"
    recommendation: str
    unknown: str
    delivered: bool  # the person was told


class Support:
    def __init__(self, log: CaseLog, operator: Operator, tickets: Tickets, notifier: Notifier,
                 operations: Sequence[Operation], policy: Policy) -> None:
        self.log, self.operator, self.tickets, self.notifier = log, operator, tickets, notifier
        self.operations, self.policy = tuple(operations), policy

    def operation(self, id: str) -> Operation | None:
        return next((o for o in self.operations if o.id == id), None)

    def _next(self, case: Case) -> Step:
        return model.next_step(case, self.log.attempts(case.id), self.operations, self.policy)

    def _attempt(self, case: Case, run: str, level: int, action: str, result: str, says: str, now: dt.datetime,
                 detail: Mapping[str, str] | None = None) -> Attempt:
        return Attempt(case.id, case.round, level, action, run, stamp(now), result, redact(says),
                       {k: redact(v) for k, v in (detail or {}).items()})

    def _mine(self, case: Case, run: str, level: int) -> Attempt | None:
        return next((a for a in self.log.attempts(case.id) if a.run == run and a.level == level), None)

    def open(self, case_id: int, run: str, step: str, now: dt.datetime) -> str:
        """Claim the case for a run that was started for `step`. That step, or NOTHING: the case was taken or closed, or
        something else is next by now, and it goes back in line."""
        case = self.log.move(case_id, lambda c: model.claimed(c, run, now))
        if case is None:
            return NOTHING
        told = self._next(case)
        if told.what != step:
            self.log.move(case_id, lambda c: model.released(c, run, now))
            return NOTHING
        self.log.move(case_id, lambda c: model.set_to(c, run, told.operation))
        return step

    def choose(self, case_id: int, run: str, proposed: Mapping[str, object], now: dt.datetime) -> str:
        """Settle a triage's proposal (ValueError when it is none): OPERATE, DIAGNOSE or MERGE for the same run to go on
        with, or QUESTION: back in line, and the next run asks."""
        case = self.log.get(case_id)
        if case is None or model.held(case, run) is None:
            return NOTHING
        others = [c.id for c in self.log.cases(case.project) if c.id != case.id]
        step = model.choose(case, self.log.attempts(case.id), self.operations, self.policy, proposed, others)
        if step.what == model.OPERATE:
            self.log.move(case_id, lambda c: model.set_to(c, run, step.operation))
        elif step.what == model.MERGE:
            if self.log.move(case_id, lambda c: model.closed_as(c, model.MERGED, now) if model.held(c, run) else None):
                self.log.move(step.same_as, lambda c: model.absorbed(c, case.count, now))
        elif step.what == model.QUESTION:
            why = self._attempt(case, run, model.L2, "triage", model.DONE, str(proposed.get("why") or ""), now,
                                {"person_first": "" if step.operation else "yes"})
            self.log.move(case_id, lambda c: model.released(c, run, now, offer=step.operation), why)
        return step.what

    def mend(self, case_id: int, run: str, now: dt.datetime) -> Outcome:
        """Do the operation the case is set to, at most once for this run: that it starts is kept before it acts, so a
        step run again never acts again. Not done: the case is back in line, one try spent."""
        case = self.log.get(case_id)
        if case is None:
            return Outcome(False, "no such case")
        before = self._mine(case, run, model.L1)
        if model.held(case, run) is None:
            return Outcome(before is not None and before.result == model.DONE,
                           before.says if before else "the case is no longer this run's")
        if before is not None:
            said = Outcome(False, f"{before.action} was cut off and may have acted")
        else:
            op = self.operation(case.doing)
            started = self._attempt(case, run, model.L1, case.doing, model.STARTED, "", now)
            if op is None or self.log.move(case_id, lambda c: model.held(c, run), started) is None:
                return Outcome(False, "the case is no longer this run's")
            said = self.operator.run(op, case)
        end = self._attempt(case, run, model.L1, case.doing, model.DONE if said.done else model.FAILED, said.says, now)
        self.log.move(case_id, lambda c: model.waits(c, run, model.VERIFY, now, self.policy, said.watch, said.awaits)
                      if said.done else model.released(c, run, now), end)
        return said

    def file(self, case_id: int, run: str, diagnosis: Mapping[str, object], now: dt.datetime) -> str:
        """Keep a diagnosis: with a fix, the key of the one ticket filed for it; else "", and the next run asks."""
        cause, fix = diagnosis.get("cause"), diagnosis.get("fix")
        if not isinstance(cause, str) or not cause.strip():
            raise ValueError('"cause" must say what is wrong, in words')
        if fix is not None and not (isinstance(fix, dict) and all(isinstance(fix.get(k), str) and fix[k].strip()
                                                                  for k in ("title", "body", "kind"))):
            raise ValueError('"fix" must be null or have title, body and kind')
        case = self.log.get(case_id)
        if case is None or model.held(case, run) is None:
            return case.task if case else ""
        detail = {k: str(diagnosis.get(k) or "") for k in ("recommendation", "unknown")}
        detail["person_first"] = "yes" if diagnosis.get("person_first") is True else ""
        found = self._attempt(case, run, model.L2, "diagnosis", model.DONE, cause, now, detail)
        if fix is None:
            self.log.move(case_id, lambda c: model.released(c, run, now), found)
            return ""
        key = self.tickets.file_once(
            f"support-{case.id}-{case.opened}-r{case.round}", redact(fix["title"]),
            f"{redact(fix['body'])[:BODY_LIMIT]}\n\nFiled by support case {case.id}", fix["kind"])
        self.log.move(case_id, lambda c: model.waits(c, run, model.FIX, now, self.policy, task=key), found)
        return key

    def ask(self, case_id: int, run: str, now: dt.datetime) -> Question | None:
        """Make the case a person's and tell them, once for this run. None: it is no longer this run's."""
        case = self.log.get(case_id)
        if case is None or case.run != run or case.state not in (model.HANDLING, model.WAITING):
            return None
        attempts = [a for a in self.log.attempts(case_id) if a.round == case.round and a.level in (model.L1, model.L2)]
        found = next((a for a in reversed(attempts) if a.level == model.L2), None)
        offer = self.operation(case.doing or case.offer)
        before = self._mine(case, run, model.L3)
        finding = found.says if found and found.says != case.summary else ""
        delivered = before.result == model.DONE if before else self.notifier.send(
            case.summary, " ".join(filter(None, (sentence(finding), "Support needs your answer."))))
        if before is None:
            asked = self._attempt(case, run, model.L3, "question", model.DONE if delivered else model.FAILED, "", now)
            self.log.move(case_id, lambda c: self._asked(c, run, offer, now), asked)
        detail = found.detail if found else {}
        best = "changes" if detail.get("person_first") else "approved" if offer or found is None else \
            "rejected" if not detail.get("recommendation") else "approved"
        names = {o.id: o.says for o in self.operations}
        tried = tuple(f"{names.get(a.action, a.action)}: {a.says or a.result}" if a.level == model.L1
                      else f"one {a.action}" for a in attempts)
        if case.task:  # a fix waits until its ticket is done: the trouble came back after it
            tried += (f"the fix filed as task {case.task}: done, and the trouble came back",)
        return Question(case, offer, finding, tried, best, detail.get("recommendation", ""), detail.get("unknown", ""),
                        delivered)

    def _asked(self, case: Case, run: str, offer: Operation | None, now: dt.datetime) -> Case | None:
        after = model.waits(case, run, model.PERSON, now, self.policy)
        return replace(after, offer=offer.id if offer else "") if after else None

    def answer(self, case_id: int, run: str, outcome: str, note: str, now: dt.datetime) -> Case | None:
        """The person's answer: "approved" and "changes" start a new round, "rejected" closes the case."""
        if outcome == "rejected":
            return self.log.move(case_id, lambda c: model.closed_as(c, model.DISMISSED, now) if c.run == run else None)
        return self.log.move(case_id, lambda c: model.answered(c, run, note, outcome == "approved", now))

    def close(self, case_id: int, reason: str, now: dt.datetime) -> Case | None:
        return self.log.move(case_id, lambda c: model.closed_as(c, f"closed by hand: {reason}", now))

    def stop(self, case_id: int, why: str, now: dt.datetime) -> None:
        """The composition could not start a run for it: a person is told."""
        if (case := self.log.move(case_id, lambda c: model.stopped(c, why, now))) is not None:
            self.notifier.send(case.summary, why)

    def sweep(self, project: str, facts: Facts, now: dt.datetime, start: bool = True) -> list[Wake]:
        """Look at every open case: take back one whose run died, end a wait that ran out, close what is gone, and say
        which runs to start (none unless `start`). Safe at any time and as often as wanted."""
        for case in self.log.cases(project):
            if case.id in facts.gone:
                self.log.move(case.id, lambda c: model.closed_as(c, model.GONE, now))
            elif case.state == model.HANDLING and facts.has_ended(case):
                before = any(a.level == model.CRASH and a.round == case.round for a in self.log.attempts(case.id))
                died = self._attempt(case, case.run, model.CRASH, "support run", model.FAILED, "it ended early", now)
                after = self.log.move(case.id, lambda c: model.orphaned(c, case.run, before, now), died)
                if after is not None and after.stopped:
                    self.notifier.send(after.summary, after.stopped)
            elif case.state == model.WAITING:
                ticket = self.tickets.status(case.task) if case.waiting_on == model.FIX else ""
                self.log.move(case.id, lambda c: model.expired(c, facts.has_ended(c), ticket, now, self.policy)
                              if Facts.read_for(c) == Facts.read_for(case) else None)
        wakes = []
        for case in model.wakeable(self.log.cases(project), facts.busy, now, self.policy) if start else ():
            woke = self.log.move(case.id, lambda c: model.woken(c, now))
            if woke is not None:
                opened = "".join(ch for ch in woke.opened if ch.isdigit())
                wakes.append(Wake(woke, self._next(woke).what, f"support-{woke.id}-{opened}-{woke.wakes}"))
        return wakes
