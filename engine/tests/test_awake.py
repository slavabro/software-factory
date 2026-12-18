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

    def test_the_linger_holds_through_a_working_wait_and_ends_in_a_wait_for_a_person(self) -> None:
        self.assertLess(rollout.POLL, awake.LINGER)
        self.assertLess(awake.LINGER, flow.HOLD_RECHECK)


if __name__ == "__main__":
    unittest.main()
