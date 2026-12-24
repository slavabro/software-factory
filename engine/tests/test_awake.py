"""The machine is held while some run has work in flight, and no longer (engine/awake.py)."""

from __future__ import annotations

import asyncio
import inspect
import unittest
from datetime import timedelta
from typing import Any
from unittest import mock

from engine import awake, delivery, feedkinds, feeds
from engine.factory import flow as factory_flow
from engine.workflows import UPKEEP, WORKFLOWS, feed, flow, rollout, support


class Held:
    def __init__(self) -> None:
        self.released = False

    def poll(self) -> int | None:
        return 0 if self.released else None


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Next:
    """The activity the interceptor wraps: it runs `body` (which may say `awake.work`), or waits for `go`."""

    def __init__(self, body: Any = None) -> None:
        self.body, self.go = body, asyncio.Event()

    async def execute_activity(self, input: object) -> str:
        if self.body is not None:
            self.body()
        else:
            await self.go.wait()
        return "done"


class TestAwake(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.holds: list[Held] = []
        self.clock = Clock()
        self.awake = awake.Awake(timedelta(seconds=90), self.hold, self.release, self.clock)

    def hold(self, pid: int) -> Held:  # type: ignore[override]
        self.holds.append(Held())
        return self.holds[-1]

    def release(self, held: Held) -> None:  # type: ignore[override]
        held.released = True

    def held(self) -> bool:
        return bool(self.holds) and not self.holds[-1].released

    async def act(self, run: str, name: str, body: Any = None, workflow: type = flow.FlowWorkflow) -> Any:
        info = mock.Mock(workflow_id=run, workflow_type=workflow.__name__, activity_type=name)
        with mock.patch.object(awake.activity, "info", return_value=info):
            return await self.awake.intercept_activity(Next(body)).execute_activity(mock.Mock())  # type: ignore[arg-type]

    async def test_a_person_wait_lets_go_at_once_while_another_runs_retry_wait_stays_held(self) -> None:
        await self.act("a", "flow_next", lambda: None)
        await self.act("b", "run_agent_session", lambda: None)  # b's session failed: Temporal waits, then tries again
        await self.act("a", "flow_wait", lambda: None)  # a waits on a person
        self.clock.now += 60
        self.awake.settle()
        self.assertTrue(self.held())  # b's retry backoff is in flight
        self.assertEqual(self.awake.in_flight(), {"b"})
        await self.act("b", "flow_close", lambda: None)  # b ends
        self.assertEqual(self.awake.in_flight(), set())
        self.assertEqual([h.released for h in self.holds], [True])  # at once: no timer

    async def test_while_any_run_has_an_activity_in_flight_a_hold_exists(self) -> None:
        for workflow in WORKFLOWS:
            if workflow in UPKEEP:
                continue
            self.holds.clear()
            self.awake = awake.Awake(timedelta(0), self.hold, self.release, self.clock)
            step = Next()
            info = mock.Mock(workflow_id="r", workflow_type=workflow.__name__, activity_type="any")
            with mock.patch.object(awake.activity, "info", return_value=info):
                going = asyncio.ensure_future(
                    self.awake.intercept_activity(step).execute_activity(mock.Mock()))  # type: ignore[arg-type]
                await asyncio.sleep(0)
                self.clock.now += 3600  # however long it takes
                self.awake.settle()
                self.assertTrue(self.held(), workflow.__name__)
                step.go.set()
                await going

    async def test_once_every_run_waits_on_a_person_or_is_done_no_hold_remains_within_the_safety_net(self) -> None:
        await self.act("a", "flow_next", lambda: None)
        await self.act("b", "flow_hold", lambda: None)  # b waits for the spend switch: no turn end by name
        await self.act("a", "flow_wait", lambda: None)
        self.assertTrue(self.held())  # b lingers: it may be between two activities
        self.clock.now += self.awake.linger.total_seconds()
        self.awake.settle()
        self.assertFalse(self.held())

    async def test_a_hold_killed_from_outside_is_taken_again(self) -> None:
        await self.act("a", "flow_next", lambda: None)
        self.holds[-1].released = True  # the hold was killed from outside
        await self.act("a", "flow_exec", lambda: None)
        self.assertEqual([h.released for h in self.holds], [True, False])

    async def test_an_upkeep_pass_holds_only_while_it_says_it_is_work_for_as_long_as_it_says(self) -> None:
        awake.work(timedelta(minutes=1))  # outside an activity: nothing to hold, and no error
        await self.act("feed/delivery", "feed_read", lambda: None, feed.FeedWorkflow)
        self.assertEqual(self.holds, [])
        await self.act("feed/delivery", "feed_read", lambda: awake.work(timedelta(minutes=10)), feed.FeedWorkflow)
        self.clock.now += 9 * 60
        self.awake.settle()
        self.assertTrue(self.held())  # until the next pass, however far the feed sets it
        await self.act("feed/delivery", "feed_read", lambda: None, feed.FeedWorkflow)  # nothing on its way now
        self.assertFalse(self.held())  # at once

    def test_the_linger_covers_every_wait_between_two_activities_of_a_run_in_flight(self) -> None:
        world = timedelta(seconds=factory_flow.WORLD_PAUSE)
        waits = {
            "an agent session's world retry, at its longest": world * 2 ** (flow.WORLD_TRIES - 2),
            "a step the world failed, before it runs again": world,
            "a state activity's retry": awake.backoff(flow.SHORT),
            "the report's retry": awake.backoff(flow.PATIENT),
            "a rollout's look": rollout.POLL,
            "a rollout's read retry": awake.backoff(rollout.READ_RETRY),
            "a support signal's retry": awake.backoff(support.TAKE_RETRY),
        }
        for what, wait in waits.items():
            self.assertLessEqual(wait + awake.DISPATCH, awake.LINGER, what)
        self.assertEqual(awake.LINGER, max(waits.values()) + awake.DISPATCH)  # derived, not sized by hand
        # waits for a person, a run place or the engine's build are not the run's work: the linger does not cover them
        self.assertLess(awake.LINGER, min(flow.HOLD_RECHECK, flow.PLACE_RECHECK, support.WAIT_FOR_BUILD))

    def test_each_workflow_that_holds_says_which_activities_end_its_turn(self) -> None:
        self.assertEqual(awake.TURN_ENDS, {"flow_wait", "flow_close", "flow_fail", "production_done", "support_sweep"})
        source = {w: inspect.getsource(inspect.getmodule(w)) for w in WORKFLOWS if w not in UPKEEP}  # type: ignore[arg-type]
        for name in awake.TURN_ENDS:
            self.assertTrue(any(f'"{name}"' in s for s in source.values()), name)

    def test_a_face_handing_over_a_persons_answer_holds_until_it_is_done_and_lets_go_after(self) -> None:
        from engine import process
        held = Held()
        with mock.patch.object(process, "keep_awake", return_value=held), mock.patch.object(process, "wake_up"), \
                mock.patch.object(process, "stop") as stop:
            with self.assertRaises(RuntimeError), awake.handing():
                stop.assert_not_called()
                raise RuntimeError("the answer was refused")
            stop.assert_called_once_with(held)  # however the hand-over ended

    def test_delivery_holds_from_one_pull_to_the_next_whatever_the_feed_sets(self) -> None:
        said: list[timedelta] = []
        with mock.patch.object(delivery, "deliver", mock.AsyncMock(return_value=[])) as deliver, \
                mock.patch.object(feedkinds, "rescue", lambda s: []), \
                mock.patch.object(feedkinds.watch, "watch", mock.AsyncMock(return_value=[])):
            for pull in (30, 60, 600):
                ref = mock.Mock(pull_seconds=pull)
                asyncio.run(feedkinds._delivery_read(mock.Mock(), ref, False))
                said.append(deliver.call_args.args[3])
        self.assertEqual(said, [timedelta(seconds=p) + feed.READ for p in (30, 60, 600)])
        self.assertEqual(feeds.kinds()["delivery"].read, feedkinds._delivery_read)


if __name__ == "__main__":
    unittest.main()
