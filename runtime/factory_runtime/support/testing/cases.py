"""What every implementation of the module's ports must do, and what the department does on any case log. Each is a
mixin: subclass it with `unittest.TestCase` and its `make()`.

`SupportCases` drives the whole department through the sequences support is for, on a kind no system has, so a product
runs the same proof on its own case log."""

from __future__ import annotations

import datetime as dt
import unittest
from typing import TYPE_CHECKING

from ..core import model
from ..core.operations import ALWAYS, WORLD, Operation, Outcome
from ..core.policy import ASK, OFF, Policy
from ..core.signals import Kind, Signal, read, stamp
from ..core.support import NOTHING, Facts, Support, Wake
from ..ports import CaseLog, Notifier, Operator, Tickets
from .fakes import MemoryNotifier, MemoryOperator, MemoryTickets

if TYPE_CHECKING:
    _Cases = unittest.TestCase
else:
    _Cases = object

NOW = dt.datetime(2026, 3, 2, 13, 31, tzinfo=dt.timezone.utc)
MOMENT = dt.timedelta(seconds=1)  # source: signals.stamp writes whole seconds, the least that tells two times apart
QUIET = dt.timedelta(hours=Policy().reopen_hours)  # a closed case's cause stays that case for this long (the policy's)
LONG = QUIET + dt.timedelta(minutes=Policy().verify_minutes)  # past every time the policy names: none ends a wait here
SOON = QUIET - MOMENT  # later, and still within it
PROJECT = "local/demo"

# a made-up source of trouble: a lamp that goes out, for the world's reason when its data says the mains failed
LAMP = Kind("lamp", ("lamp.out",), ("lamp.lit",), lambda d: d.get("lamp", ""),
            lambda event, d: f"Lamp {d.get('lamp')} is out", lambda event, d: d.get("why") == "mains")
RELIGHT = Operation("relight", "light the lamp again", ("lamp",), known=WORLD, needs=("lamp",))


def signal(event: str = "lamp.out", at: dt.datetime = NOW, id: str = "", lamp: str = "a", why: str = "") -> Signal:
    got = read([LAMP], event, {"lamp": lamp, "why": why}, id or f"{event}:{lamp}:{stamp(at)}", at)
    assert got is not None
    return got


class CaseLogCases(_Cases):
    def make(self) -> CaseLog:  # pragma: no cover - supplied by the subclass
        raise NotImplementedError

    def setUp(self) -> None:
        self.log, self.policy = self.make(), Policy()

    def opened(self, lamp: str = "a", project: str = PROJECT) -> model.Case:
        case, what = self.log.take(project, signal(lamp=lamp), NOW, self.policy)
        assert case is not None
        self.assertEqual(what, "opened")
        return case

    def test_a_signal_opens_one_case_per_cause_and_the_same_signal_again_changes_nothing(self) -> None:
        case = self.opened()
        self.assertTrue(case.id)
        self.assertEqual(self.log.take(PROJECT, signal(), NOW + SOON, self.policy), (case, "duplicate"))
        joined, what = self.log.take(PROJECT, signal(at=NOW + MOMENT), NOW + MOMENT, self.policy)
        assert joined is not None
        self.assertEqual((what, joined.id, joined.count), ("joined", case.id, 2))
        other = self.opened("b")
        self.assertEqual([c.id for c in self.log.cases(PROJECT)], [case.id, other.id])
        self.assertEqual(self.log.get(case.id), joined)

    def test_projects_do_not_see_each_other(self) -> None:
        mine, theirs = self.opened(), self.opened(project="local/other")
        self.assertNotEqual(mine.id, theirs.id)
        self.assertEqual([c.id for c in self.log.cases(PROJECT)], [mine.id])

    def test_a_clear_closes_and_a_raise_soon_after_reopens_the_same_case(self) -> None:
        case = self.opened()
        closed, what = self.log.take(PROJECT, signal("lamp.lit", NOW + MOMENT), NOW + MOMENT, self.policy)
        assert closed is not None
        self.assertEqual((what, closed.state, closed.closed_why), ("cleared", model.CLOSED, model.CLEARED))
        self.assertEqual(self.log.cases(PROJECT), [])
        self.assertEqual([c.id for c in self.log.cases(PROJECT, closed=True)], [case.id])
        again, what = self.log.take(PROJECT, signal(at=NOW + SOON), NOW + SOON, self.policy)
        assert again is not None
        self.assertEqual((what, again.id, again.state, again.count), ("reopened", case.id, model.DUE, 2))

    def test_signals_out_of_order_the_one_that_happened_later_wins(self) -> None:
        self.assertEqual(self.log.take(PROJECT, signal("lamp.lit", NOW + MOMENT), NOW + SOON, self.policy),
                         (None, "ignored"))  # nothing is open: when it cleared is kept all the same
        self.assertEqual(self.log.take(PROJECT, signal(at=NOW), NOW + SOON, self.policy), (None, "ignored"))
        case, what = self.log.take(PROJECT, signal(at=NOW + 2 * MOMENT), NOW + SOON, self.policy)
        self.assertEqual(what, "opened")
        self.assertEqual(self.log.take(PROJECT, signal("lamp.lit", NOW + MOMENT, id="late"), NOW + SOON, self.policy),
                         (None, "ignored"))
        assert case is not None
        self.assertEqual(self.log.get(case.id), case)

    def test_a_move_keeps_the_case_and_its_attempt_together_or_nothing(self) -> None:
        case = self.opened()
        first = model.Attempt(case.id, 0, model.L1, "relight", "r1", stamp(NOW), model.STARTED)
        moved = self.log.move(case.id, lambda c: model.claimed(c, "r1", NOW), first)
        assert moved is not None
        self.assertEqual((moved.state, moved.run), (model.HANDLING, "r1"))
        self.assertEqual(self.log.get(case.id), moved)
        other = model.Attempt(case.id, 0, model.L2, "diagnosis", "r1", stamp(NOW), model.DONE, "why", {"unknown": "x"})
        self.log.move(case.id, lambda c: c, other)
        ended = model.Attempt(case.id, 0, model.L1, "relight", "r1", stamp(NOW), model.DONE, "lit")
        self.log.move(case.id, lambda c: c, ended)  # the same run and level: replaced, and now the newest
        self.assertEqual(self.log.attempts(case.id), [other, ended])
        self.assertIsNone(self.log.move(case.id, lambda c: model.claimed(c, "r2", NOW), first))
        self.assertEqual(self.log.attempts(case.id), [other, ended])
        self.assertIsNone(self.log.move(case.id + 100, lambda c: c))
        self.assertIsNone(self.log.get(case.id + 100))


class OperatorCases(_Cases):
    """`can`: an operation and a case it does; `cannot`: ones it must refuse in words, by name."""

    def make(self) -> Operator:  # pragma: no cover - supplied by the subclass
        raise NotImplementedError

    def can(self) -> tuple[Operation, model.Case]:  # pragma: no cover - supplied by the subclass
        raise NotImplementedError

    def cannot(self) -> dict[str, tuple[Operation, model.Case]]:  # pragma: no cover - supplied by the subclass
        raise NotImplementedError

    def test_what_it_can_do_is_done_and_said(self) -> None:
        done = self.make().run(*self.can())
        self.assertTrue(done.done, done.says)
        self.assertTrue(done.says)

    def test_what_it_cannot_is_not_done_and_never_raises(self) -> None:
        for name, (operation, case) in self.cannot().items():
            with self.subTest(name):
                said = self.make().run(operation, case)
                self.assertFalse(said.done, said.says)
                self.assertTrue(said.says)


class TicketCases(_Cases):
    def make(self) -> Tickets:  # pragma: no cover - supplied by the subclass
        raise NotImplementedError

    def settle(self, key: str, status: str) -> None:  # pragma: no cover - supplied by the subclass
        """Someone finished ("done") or dropped ("dropped") the ticket in the tracker."""
        raise NotImplementedError

    def test_one_marker_is_one_ticket_and_it_is_open(self) -> None:
        tickets = self.make()
        key = tickets.file_once("support-1-r0", "Fix the lamp", "It is out.", "bug")
        self.assertTrue(key)
        self.assertEqual(tickets.file_once("support-1-r0", "Fix the lamp", "It is out.", "bug"), key)
        self.assertNotEqual(tickets.file_once("support-2-r0", "Another", "x", "bug"), key)
        self.assertEqual(tickets.status(key), "open")

    def test_its_end_is_read(self) -> None:
        tickets = self.make()
        for status in ("done", "dropped"):
            key = tickets.file_once(f"support-{status}", status, "x", "bug")
            self.settle(key, status)
            self.assertEqual(tickets.status(key), status)


class NotifierCases(_Cases):
    def make(self, delivers: bool) -> Notifier:  # pragma: no cover - supplied by the subclass
        raise NotImplementedError

    def test_it_says_whether_it_was_delivered_and_never_raises(self) -> None:
        self.assertTrue(self.make(True).send("Lamp a is out", "Support needs your answer."))
        self.assertFalse(self.make(False).send("Lamp a is out", "Support needs your answer."))


FIX: dict[str, object] = {"cause": "the switch is broken", "recommendation": "", "unknown": "", "person_first": False,
                          "fix": {"title": "Mend the switch", "body": "It sticks.", "kind": "bug"}}
NO_FIX: dict[str, object] = {"cause": "the bill is unpaid", "recommendation": "Pay the bill", "unknown": "since when",
                             "person_first": True, "fix": None}


class SupportCases(_Cases):
    """The department on any case log. Time is a parameter: each step happens a minute after the one before."""

    def make(self) -> CaseLog:  # pragma: no cover - supplied by the subclass
        raise NotImplementedError

    def setUp(self) -> None:
        self.log = self.make()
        self.operator, self.tickets, self.notifier = MemoryOperator(), MemoryTickets(), MemoryNotifier()
        self.now = NOW
        self.support = self.department()

    def department(self, operations: tuple[Operation, ...] = (RELIGHT,), policy: Policy = Policy()) -> Support:
        return Support(self.log, self.operator, self.tickets, self.notifier, operations, policy)

    def tick(self, by: dt.timedelta = MOMENT) -> dt.datetime:
        self.now += by
        return self.now

    def signal(self, event: str = "lamp.out", lamp: str = "a", why: str = "") -> model.Case:
        at = self.tick()
        case, _ = self.log.take(PROJECT, signal(event, at, lamp=lamp, why=why), at, self.support.policy)
        assert case is not None
        return case

    def wakes(self, facts: Facts = Facts()) -> list[Wake]:
        return self.support.sweep(PROJECT, facts, self.tick())

    def case(self, id: int) -> model.Case:
        got = self.log.get(id)
        assert got is not None
        return got

    def run_for(self, wake: Wake, diagnosis: dict[str, object] | None = None) -> None:
        """What a support run does for a wake, from its claim to its end."""
        id, run = wake.case.id, wake.key
        self.assertEqual(self.support.open(id, run, wake.step, self.tick()), wake.step)
        if wake.step == model.OPERATE:
            self.support.mend(id, run, self.tick())
        elif wake.step == model.QUESTION:
            self.assertIsNotNone(self.support.ask(id, run, self.tick()))
        else:
            self.assertEqual(self.support.choose(id, run, {"next": "diagnose", "why": "not known"}, self.tick()),
                             model.DIAGNOSE)
            self.support.file(id, run, diagnosis or NO_FIX, self.tick())

    def only(self, wakes: list[Wake], step: str) -> Wake:
        self.assertEqual([w.step for w in wakes], [step])
        return wakes[0]

    def levels(self, id: int) -> list[int]:
        return [a.level for a in self.log.attempts(id)]

    def asked(self) -> model.Case:
        """A case that reached a person: its one diagnosis found no fix."""
        case = self.signal()
        self.run_for(self.only(self.wakes(), model.TRIAGE))
        self.run_for(self.only(self.wakes(), model.QUESTION))
        return self.case(case.id)

    def test_the_world_failed_and_the_mend_holds(self) -> None:
        case = self.signal(why="mains")
        self.run_for(self.only(self.wakes(), model.OPERATE))
        waiting = self.case(case.id)
        self.assertEqual((waiting.state, waiting.waiting_on), (model.WAITING, model.VERIFY))
        self.assertEqual(self.wakes(), [])
        self.signal("lamp.lit")
        done = self.case(case.id)
        self.assertEqual((done.state, done.closed_why), (model.CLOSED, model.CLEARED))
        self.assertEqual((self.operator.calls, self.levels(case.id)), ([("relight", case.id)], [model.L1]))

    def test_the_work_failed_and_a_fix_is_filed_once(self) -> None:
        case = self.signal()
        self.run_for(self.only(self.wakes(), model.TRIAGE), FIX)
        self.signal()
        self.signal()
        self.assertEqual(self.wakes(), [])
        waiting = self.case(case.id)
        self.assertEqual((waiting.state, waiting.waiting_on, waiting.count), (model.WAITING, model.FIX, 3))
        self.assertEqual([t["status"] for t in self.tickets.filed.values()], ["open"])
        self.assertEqual((waiting.task, self.operator.calls, self.notifier.sent), ("T-1", [], []))

    def test_the_world_keeps_failing_until_a_person_is_asked_once(self) -> None:
        case = self.signal(why="mains")
        self.run_for(self.only(self.wakes(), model.OPERATE))
        self.signal(why="mains")  # it came back after its operation: the case is the cause, so the next rung
        self.run_for(self.only(self.wakes(), model.TRIAGE))
        self.run_for(self.only(self.wakes(), model.QUESTION))
        self.assertEqual(self.levels(case.id), [model.L1, model.L2, model.L3])
        asked = self.case(case.id)
        self.assertEqual((asked.waiting_on, len(self.notifier.sent)), (model.PERSON, 1))
        self.signal(why="mains")
        self.assertEqual(self.wakes(), [])  # it is theirs now

    def test_try_again_starts_a_round_with_the_persons_words(self) -> None:
        case = self.asked()
        self.support.answer(case.id, case.run, "changes", "look at the fuse", self.tick())
        again = self.case(case.id)
        self.assertEqual((again.state, again.round, again.note), (model.DUE, 1, "look at the fuse"))
        self.only(self.wakes(), model.TRIAGE)

    def test_leave_it_closes_the_case_and_keeps_the_cause_quiet_for_a_while(self) -> None:
        case = self.asked()
        self.support.answer(case.id, case.run, "rejected", "", self.tick())
        self.signal()
        self.assertEqual((self.case(case.id).closed_why, self.wakes()), (model.DISMISSED, []))
        self.tick(QUIET)
        self.assertNotEqual(self.signal().id, case.id)

    def test_a_question_stays_open_until_answered_and_one_whose_run_ended_is_asked_again(self) -> None:
        case = self.asked()
        self.tick(LONG)
        self.assertEqual(self.wakes(), [])  # its run still asks, however long: no time ends it
        self.assertEqual(self.case(case.id).waiting_on, model.PERSON)
        self.run_for(self.only(self.wakes(Facts(ended=frozenset({(case.id, case.run)}))), model.QUESTION))
        self.assertEqual(len(self.notifier.sent), 2)

    def test_a_mend_cut_off_and_run_again_acts_once(self) -> None:
        self.signal(why="mains")
        wake = self.only(self.wakes(), model.OPERATE)
        self.support.open(wake.case.id, wake.key, wake.step, self.tick())

        class Dies(MemoryOperator):
            def run(self, operation: Operation, case: model.Case) -> Outcome:
                super().run(operation, case)
                raise KeyboardInterrupt

        self.support.operator = dying = Dies()
        with self.assertRaises(KeyboardInterrupt):
            self.support.mend(wake.case.id, wake.key, self.tick())
        self.support.operator = self.operator
        said = self.support.mend(wake.case.id, wake.key, self.tick())
        self.assertEqual((len(dying.calls), self.operator.calls, said.done), (1, [], False))
        self.assertEqual((self.case(wake.case.id).state, self.levels(wake.case.id)), (model.DUE, [model.L1]))

    def test_a_mend_run_again_after_it_ended_says_the_same(self) -> None:
        self.signal(why="mains")
        wake = self.only(self.wakes(), model.OPERATE)
        self.run_for(wake)
        before = self.case(wake.case.id)
        self.assertTrue(self.support.mend(wake.case.id, wake.key, self.tick()).done)
        self.assertEqual((self.case(wake.case.id), len(self.operator.calls)), (before, 1))

    def test_an_operation_that_cannot_act_spends_the_rounds_try_and_moves_the_case_up(self) -> None:
        self.operator.outcomes["relight"] = Outcome(False, "no mains")
        case = self.signal(why="mains")
        self.run_for(self.only(self.wakes(), model.OPERATE))
        self.assertEqual(self.case(case.id).state, model.DUE)
        self.only(self.wakes(), model.TRIAGE)

    def test_an_operation_set_to_ask_is_offered_and_runs_on_a_yes(self) -> None:
        self.support = self.department(policy=Policy(modes={"relight": ASK}))
        case = self.signal(why="mains")
        wake = self.only(self.wakes(), model.QUESTION)
        self.support.open(case.id, wake.key, wake.step, self.tick())
        asked = self.support.ask(case.id, wake.key, self.tick())
        assert asked is not None
        self.assertEqual((asked.offer, asked.recommended, self.operator.calls), (RELIGHT, "approved", []))
        self.support.answer(case.id, wake.key, "approved", "", self.tick())
        self.run_for(self.only(self.wakes(), model.OPERATE))
        self.assertEqual(self.operator.calls, [("relight", case.id)])

    def test_an_operation_set_to_off_never_runs(self) -> None:
        self.support = self.department((Operation("relight", "light it", ("lamp",), known=ALWAYS),),
                                       Policy(modes={"relight": OFF}))
        case = self.signal(why="mains")
        wake = self.only(self.wakes(), model.TRIAGE)
        self.support.open(case.id, wake.key, wake.step, self.tick())
        proposed = {"next": "operate", "operation": "relight", "why": "x"}
        self.assertEqual(self.support.choose(case.id, wake.key, proposed, self.tick()), model.DIAGNOSE)
        self.assertEqual(self.operator.calls, [])

    def test_a_case_found_to_be_another_is_added_to_it(self) -> None:
        lamps = ("a", "b")
        self.support = self.department(policy=Policy(max_handling=len(lamps)))  # both handled at once
        kept, same = (self.signal(lamp=lamp) for lamp in lamps)
        self.signal(lamp=lamps[1])
        wake = next(w for w in self.wakes() if w.case.id == same.id)
        self.support.open(same.id, wake.key, wake.step, self.tick())
        self.support.choose(same.id, wake.key, {"next": "merged", "same_as": kept.id}, self.tick())
        self.assertEqual((self.case(same.id).closed_why, self.case(kept.id).count), (model.MERGED, 3))

    def test_a_busy_case_waits_and_wakes_when_the_run_that_owns_it_ended(self) -> None:
        case = self.signal(why="mains")
        self.assertEqual(self.wakes(Facts(busy=frozenset({case.id}))), [])
        self.assertEqual(self.case(case.id).state, model.DUE)
        self.only(self.wakes(), model.OPERATE)

    def test_one_at_a_time_and_a_start_that_never_claimed_is_woken_again(self) -> None:
        first, second = self.signal(lamp="a"), self.signal(lamp="b")
        self.assertEqual([w.case.id for w in self.wakes()], [first.id])
        going = Facts(starting=frozenset({first.id}))  # the run started for it goes on: it holds the one place
        self.assertEqual(self.wakes(going), [])
        self.tick(LONG)
        self.assertEqual(self.wakes(going), [])  # by its run's state: no time takes the place back
        [again] = self.wakes()  # that run ended and never claimed it
        self.assertEqual((again.case.id, again.case.wakes), (first.id, 2))
        self.assertNotEqual(again.key, model.wake_key(first))
        self.assertEqual(self.support.sweep(PROJECT, Facts(), self.tick(), start=False), [])

    def test_a_run_that_dies_twice_is_stopped_and_a_person_told(self) -> None:
        case = self.signal()
        for _ in range(2):
            wake = self.only(self.wakes(), model.TRIAGE)
            self.support.open(case.id, wake.key, wake.step, self.tick())
            self.support.sweep(PROJECT, Facts(ended=frozenset({(case.id, wake.key)})), self.tick(), start=False)
        stopped = self.case(case.id)
        self.assertEqual((stopped.state, stopped.waiting_on, stopped.stopped),
                         (model.WAITING, model.PERSON, "support failed twice"))
        self.assertEqual(len(self.notifier.sent), 1)

    def test_facts_read_for_a_run_that_no_longer_holds_the_case_leave_it_alone(self) -> None:
        case = self.signal()
        first = self.only(self.wakes(), model.TRIAGE)
        self.support.open(case.id, first.key, first.step, self.tick())
        stale = Facts(ended=frozenset({(case.id, first.key)}))  # an older sweep saw the first run end
        self.support.sweep(PROJECT, stale, self.tick(), start=False)
        second = self.only(self.wakes(), model.TRIAGE)
        self.support.open(case.id, second.key, second.step, self.tick())
        self.support.sweep(PROJECT, stale, self.tick(), start=False)  # the older sweep's facts, applied late
        held = self.case(case.id)
        self.assertEqual((held.state, held.run, held.stopped), (model.HANDLING, second.key, ""))
        self.assertEqual(self.levels(case.id), [model.CRASH])
        self.assertEqual(self.support.choose(case.id, second.key, {"next": "diagnose", "why": "x"}, self.tick()),
                         model.DIAGNOSE)

    def test_what_is_gone_is_closed(self) -> None:
        case = self.signal()
        self.assertEqual(self.wakes(Facts(gone=frozenset({case.id}))), [])
        self.assertEqual(self.case(case.id).closed_why, model.GONE)

    def test_a_dropped_ticket_closes_the_case_and_a_done_one_is_checked(self) -> None:
        tickets = (("a", "dropped", model.CLOSED, ""), ("b", "done", model.WAITING, model.VERIFY))
        self.support = self.department(policy=Policy(max_handling=len(tickets)))  # all handled at once
        for lamp, status, state, on in tickets:
            case = self.signal(lamp=lamp)
            self.run_for(self.only(self.wakes(), model.TRIAGE), FIX)
            self.tickets.filed[self.case(case.id).task]["status"] = status
            self.assertEqual(self.wakes(), [])
            self.assertEqual((self.case(case.id).state, self.case(case.id).waiting_on), (state, on))

    def test_a_run_started_for_what_is_no_longer_next_does_nothing(self) -> None:
        case = self.signal()
        wake = self.only(self.wakes(), model.TRIAGE)
        self.signal(why="mains")  # by now the operation is known
        self.assertEqual(self.support.open(case.id, wake.key, wake.step, self.tick()), NOTHING)
        self.assertEqual(self.case(case.id).state, model.DUE)
        self.support.close(case.id, "I did it", self.tick())
        self.assertEqual(self.support.open(case.id, wake.key, wake.step, self.tick()), NOTHING)
        self.assertEqual(self.case(case.id).closed_why, "closed by hand: I did it")
