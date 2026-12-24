"""The machine stays awake while work executes, across the gaps between steps, and no longer (engine/awake.py)."""

from __future__ import annotations

import asyncio
import unittest
from datetime import timedelta
from unittest import mock

from engine import awake
from engine.workflows import UPKEEP, WORKFLOWS, flow, rollout


class Held:
    def __init__(self) -> None:
        self.released = False

    def poll(self) -> int | None:
        return 0 if self.released else None


class TestAwake(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.holds: list[Held] = []
        self.awake = awake.Awake(timedelta(milliseconds=50), self.hold, self.release)

    def hold(self, pid: int) -> Held:  # type: ignore[override]
        self.holds.append(Held())
        return self.holds[-1]

    def release(self, held: Held) -> None:  # type: ignore[override]
        held.released = True

    async def test_one_hold_spans_overlapping_work_and_the_gap_between_steps(self) -> None:
        with self.awake.working():
            with self.awake.working():
                pass
        await asyncio.sleep(0.01)  # between two steps of a run
        with self.awake.working():
            await asyncio.sleep(0.1)  # longer than the linger: work holds however long it takes
            self.assertEqual([h.released for h in self.holds], [False])

    async def test_it_lets_go_once_nothing_has_run_for_the_linger(self) -> None:
        with self.assertRaises(RuntimeError), self.awake.working():  # failing work lets go too
            raise RuntimeError("step failed")
        await asyncio.sleep(0.15)
        self.assertEqual([h.released for h in self.holds], [True])
        with self.awake.working():
            self.assertEqual(len(self.holds), 2)

    async def test_every_activity_but_upkeeps_holds_it(self) -> None:
        class Next:
            async def execute_activity(self, input: object) -> str:
                return "done"

        for workflow in WORKFLOWS:
            self.holds.clear()
            fresh = awake.Awake(timedelta(0), self.hold, self.release)
            with mock.patch.object(awake.activity, "info", return_value=mock.Mock(workflow_type=workflow.__name__)):
                said = await fresh.intercept_activity(Next()).execute_activity(mock.Mock())  # type: ignore[arg-type]
            self.assertEqual((said, len(self.holds)), ("done", 0 if workflow in UPKEEP else 1), workflow.__name__)

    async def test_an_upkeep_pass_that_says_it_is_work_holds_it_like_any_work(self) -> None:
        class Next:
            def __init__(self, work: bool) -> None:
                self.work = work

            async def execute_activity(self, input: object) -> str:
                if self.work:
                    awake.work()  # delivery: a release is on its way, waiting only for its CI
                    awake.work()  # said twice, held once
                return "read"

        awake.work()  # outside an activity: nothing to hold, and no error
        fresh = awake.Awake(timedelta(milliseconds=50), self.hold, self.release)
        upkeep = mock.Mock(workflow_type=UPKEEP[0].__name__)
        with mock.patch.object(awake.activity, "info", return_value=upkeep):
            await fresh.intercept_activity(Next(False)).execute_activity(mock.Mock())  # type: ignore[arg-type]
            self.assertEqual(self.holds, [])
            await fresh.intercept_activity(Next(True)).execute_activity(mock.Mock())  # type: ignore[arg-type]
        self.assertEqual([h.released for h in self.holds], [False])  # held past the pass, for the linger
        self.assertEqual(fresh.busy, 0)
        await asyncio.sleep(0.1)
        self.assertEqual([h.released for h in self.holds], [True])

    def test_a_face_handing_over_a_persons_answer_holds_until_it_is_done_and_lets_go_after(self) -> None:
        from engine import process
        held = Held()
        order = mock.Mock()
        with mock.patch.object(process, "keep_awake", return_value=held) as hold, \
                mock.patch.object(process, "wake_up") as wake_up, mock.patch.object(process, "stop") as stop:
            order.attach_mock(wake_up, "wake_up")
            order.attach_mock(hold, "keep_awake")
            with self.assertRaises(RuntimeError), awake.handing():
                # the run's wait held nothing, so the machine may be in a dark wake: woken first, then held
                self.assertEqual([c[0] for c in order.mock_calls], ["wake_up", "keep_awake"])
                stop.assert_not_called()
                raise RuntimeError("the answer was refused")
            stop.assert_called_once_with(held)  # however the hand-over ended

    def test_the_linger_holds_through_a_working_wait_and_ends_in_a_wait_for_a_person(self) -> None:
        self.assertLess(rollout.POLL, awake.LINGER)
        self.assertLess(awake.LINGER, flow.HOLD_RECHECK)

    def test_the_linger_holds_from_one_delivery_read_to_the_next(self) -> None:
        from engine import feeds
        self.assertLess(feeds.kinds()["delivery"].pull, awake.LINGER.total_seconds())


if __name__ == "__main__":
    unittest.main()
