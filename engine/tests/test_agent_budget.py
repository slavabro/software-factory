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

    def test_a_step_over_its_budget_or_that_failed_is_never_retried_but_an_interrupted_one_is(self):
        policy = flow.agent_options(timedelta(minutes=5))["retry_policy"]
        self.assertEqual(policy.maximum_attempts, 2)
        self.assertEqual(sorted(policy.non_retryable_error_types), ["AgentFailed", "AgentMissing", "AgentOverBudget"])
        self.assertNotIn("AgentInterrupted", policy.non_retryable_error_types)

    def test_the_grace_covers_a_stop_one_heartbeat_late(self):
        from engine.activities import agent

        self.assertLess(timedelta(seconds=agent.HEARTBEAT_EVERY), flow.SETTLE_GRACE)


class OneRouteToTimedOut(unittest.TestCase):
    def test_the_activitys_own_stop_and_temporals_backstop_are_both_over_budget(self):
        self.assertTrue(flow.over_budget(error(ApplicationError("x", type="AgentOverBudget", non_retryable=True))))
        self.assertTrue(flow.over_budget(error(TimeoutError("x", type=TimeoutType.START_TO_CLOSE, last_heartbeat_details=[]))))

    def test_any_other_failure_is_not(self):
        for cause in (ApplicationError("x", type="AgentFailed", non_retryable=True), ApplicationError("x", type="AgentInterrupted"),
                      RuntimeError("x")):
            with self.subTest(cause=str(cause)):
                self.assertFalse(flow.over_budget(error(cause)))


if __name__ == "__main__":
    unittest.main()
