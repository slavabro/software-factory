"""How an agent step is scheduled and how its end is read (engine/workflows/flow.py): one owner of the budget, one route
to `timed_out`; Temporal tries a session once, and a world failure waits one pause before the flow runs it again."""

from __future__ import annotations

import inspect
import unittest
from datetime import datetime, timedelta, timezone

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
        self.assertNotIn("schedule_to_close_timeout", o)  # one try: no window for retries
        self.assertEqual(o["heartbeat_timeout"], flow.HEARTBEAT_TIMEOUT)

    def test_temporal_tries_a_session_once_and_the_flow_s_rule_takes_every_failure(self):
        """A session the world failed (a crash, a signal, a worker that died) ends the step `failed` with the world's
        class, and the flow's one rule runs it again once for each cause (sfactory/flow.py `_failed_again`): no count
        of tries here."""
        policy = flow.agent_options(timedelta(minutes=5))["retry_policy"]
        self.assertEqual(policy.maximum_attempts, 1)
        self.assertFalse(hasattr(flow, "WORLD_TRIES") or hasattr(flow, "INTERRUPT_RETRY"))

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


class WorldPause(unittest.TestCase):
    """The one wait between a world failure and its one rerun: the failure's own later `retry_after` when it gives
    one, else the engine's `world_pause_seconds` (engine.toml), a person's chosen value with one owner."""

    def test_a_later_retry_after_wins_and_else_the_setting_is_the_pause(self):
        from engine.activities.flows import world_pause
        from engine.settings import EngineSettings

        now = datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc)
        settings = EngineSettings(world_pause_seconds=45)
        self.assertEqual(world_pause(settings, "2026-12-25T10:02:00+00:00", now), 120)
        for none_later in ("", "2026-12-25T09:59:00+00:00", "soon"):
            self.assertEqual(world_pause(settings, none_later, now), 45, none_later)

    def test_no_other_owner_of_the_pause_is_left(self):
        from engine.factory import flow as factory_flow
        from engine.models import FlowNext

        self.assertFalse(hasattr(factory_flow, "WORLD_PAUSE"))
        self.assertEqual(FlowNext(state="done").world_pause, 0)
        self.assertNotIn("pause", inspect.signature(flow.agent_options).parameters)
