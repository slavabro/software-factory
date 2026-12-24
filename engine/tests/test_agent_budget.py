"""How an agent step is scheduled and how its end is read (engine/workflows/flow.py): one owner of the budget, one route
to `timed_out`, and an interrupted step retried only inside a stated window."""

from __future__ import annotations

import unittest
from datetime import timedelta

from temporalio.exceptions import ActivityError, ApplicationError, TimeoutError, TimeoutType

from engine.workflows import flow


def error(cause: BaseException) -> ActivityError:
    e = ActivityError("x", scheduled_event_id=1, started_event_id=2, identity="w", activity_type="run_agent_session",
                      activity_id="1", retry_state=None)
    e.__cause__ = cause
    return e


class Scheduling(unittest.TestCase):
    def test_the_timeouts_come_from_the_budget_and_nothing_else(self):
        o = flow.agent_options(timedelta(minutes=20))
        self.assertEqual(o["start_to_close_timeout"], timedelta(minutes=22))  # the budget and the grace to settle in
        self.assertEqual(o["schedule_to_close_timeout"], timedelta(minutes=52))  # and the window an interrupt may retry in
        self.assertEqual(o["heartbeat_timeout"], flow.HEARTBEAT_TIMEOUT)

    def test_a_session_the_world_failed_is_tried_again_after_a_pause_but_one_over_its_budget_is_not(self):
        policy = flow.agent_options(timedelta(minutes=5), timedelta(seconds=40))["retry_policy"]
        self.assertEqual((policy.maximum_attempts, policy.initial_interval, policy.backoff_coefficient),
                         (flow.WORLD_TRIES, timedelta(seconds=40), 2))
        self.assertEqual(sorted(policy.non_retryable_error_types), ["AgentMissing", "AgentOverBudget"])
        for world in ("AgentFailed", "AgentInterrupted"):  # a crash, a signal: the world's, not the change's
            self.assertNotIn(world, policy.non_retryable_error_types)

    def test_the_class_the_workflow_sets_is_the_run_logs(self):
        from engine.factory import runlog

        self.assertEqual(flow.WORLD, runlog.WORLD)

    def test_the_grace_covers_a_stop_one_heartbeat_late(self):
        from engine.activities import agent

        self.assertLess(timedelta(seconds=agent.HEARTBEAT_EVERY), flow.SETTLE_GRACE)


class OneRouteToTimedOut(unittest.TestCase):
    def test_the_activitys_own_stop_and_temporals_backstop_are_both_over_budget(self):
        self.assertTrue(flow.over_budget(error(ApplicationError("x", type="AgentOverBudget", non_retryable=True))))
        self.assertTrue(flow.over_budget(error(TimeoutError("x", type=TimeoutType.START_TO_CLOSE, last_heartbeat_details=[]))))

    def test_a_worker_that_died_or_a_spent_retry_window_is_the_worlds(self):
        for kind in (TimeoutType.HEARTBEAT, TimeoutType.SCHEDULE_TO_CLOSE):
            self.assertFalse(flow.over_budget(error(TimeoutError("x", type=kind, last_heartbeat_details=[]))))

    def test_any_other_failure_is_not(self):
        for cause in (ApplicationError("x", type="AgentFailed", non_retryable=True), ApplicationError("x", type="AgentInterrupted"),
                      RuntimeError("x")):
            with self.subTest(cause=str(cause)):
                self.assertFalse(flow.over_budget(error(cause)))


if __name__ == "__main__":
    unittest.main()


class LostRoute(unittest.TestCase):
    def test_only_a_timeout_that_is_not_the_budget_is_lost(self):
        for kind in (TimeoutType.HEARTBEAT, TimeoutType.SCHEDULE_TO_CLOSE):  # the machine may have slept through these
            self.assertTrue(flow.is_lost(error(TimeoutError("x", type=kind, last_heartbeat_details=[]))))
        for cause in (TimeoutError("x", type=TimeoutType.START_TO_CLOSE, last_heartbeat_details=[]),  # the budget's
                      ApplicationError("x", type="AgentOverBudget", non_retryable=True),
                      ApplicationError("x", type="AgentFailed", non_retryable=True),
                      ApplicationError("x", type="AgentInterrupted"), RuntimeError("x")):
            with self.subTest(cause=str(cause)):
                self.assertFalse(flow.is_lost(error(cause)))

    def test_the_last_beat_is_the_first_heartbeat_detail_when_it_is_ours(self):
        beat = {"worker": 1, "wall": 2.0, "mono": 3.0, "slept": 0, "awake": 4}
        lost = TimeoutError("x", type=TimeoutType.HEARTBEAT, last_heartbeat_details=[beat, "later"])
        self.assertEqual(flow.last_beat(error(lost)), beat)
        for details in ([], ["not a dict"], [None]):
            with self.subTest(details=details):
                self.assertEqual(flow.last_beat(error(TimeoutError("x", type=TimeoutType.HEARTBEAT,
                                                                   last_heartbeat_details=details))), {})
        self.assertEqual(flow.last_beat(error(ApplicationError("x", type="AgentFailed"))), {})
