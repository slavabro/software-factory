"""How an agent step is scheduled and how its end is read (engine/workflows/flow.py): no wall time bounds a session;
Temporal tries it once, and a world failure waits one pause before the flow runs it again."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone

from temporalio.exceptions import ActivityError, ApplicationError, TimeoutError, TimeoutType

from engine.workflows import flow


def error(cause: BaseException) -> ActivityError:
    e = ActivityError("x", scheduled_event_id=1, started_event_id=2, identity="w", activity_type="run_agent_session",
                      activity_id="1", retry_state=None)
    e.__cause__ = cause
    return e


class Scheduling(unittest.TestCase):
    def test_no_wall_time_bounds_a_session_only_its_heartbeat(self):
        """A session runs until it ends: the client bounds its own requests, a call past the timeout it declared asks
        the person, and a person can stop the run. Temporal's own bound is only the heartbeat (a worker that died)."""
        o = flow.AGENT_OPTIONS
        self.assertEqual(o["start_to_close_timeout"], flow.UNTIL_IT_ENDS)
        self.assertNotIn("schedule_to_close_timeout", o)  # one try: no window for retries
        self.assertEqual(o["heartbeat_timeout"], flow.HEARTBEAT_TIMEOUT)
        self.assertFalse(any(hasattr(flow, name) for name in ("SETTLE_GRACE", "agent_options", "over_budget")))

    def test_temporal_tries_a_session_once_and_the_flow_s_rule_takes_every_failure(self):
        """A session the world failed (a crash, a signal, a worker that died) ends the step `failed` with the world's
        class, and the flow's one rule runs it again once for each cause (sfactory/flow.py `_failed_again`): no count
        of tries here."""
        self.assertEqual(flow.AGENT_OPTIONS["retry_policy"].maximum_attempts, 1)
        self.assertFalse(hasattr(flow, "WORLD_TRIES") or hasattr(flow, "INTERRUPT_RETRY"))

    def test_the_class_the_workflow_sets_is_the_run_logs(self):
        from engine.factory import runlog

        self.assertEqual(flow.WORLD, runlog.WORLD)

    def test_no_step_carries_a_time_budget(self):
        from engine.factory import flow as factory_flow
        from engine.models import FlowNext, FlowStepInput, StepInput

        for model in (FlowNext, StepInput, FlowStepInput):
            self.assertFalse({"budget_minutes", "timed_out"} & set(model.model_fields), model)
        self.assertFalse(any(hasattr(factory_flow, n) for n in ("step_minutes", "budget_left", "over_budget_question")))


class LostRoute(unittest.TestCase):
    def test_a_timeout_is_a_lost_session_and_nothing_else_is(self):
        for kind in (TimeoutType.HEARTBEAT, TimeoutType.SCHEDULE_TO_CLOSE, TimeoutType.START_TO_CLOSE):
            self.assertTrue(flow.is_lost(error(TimeoutError("x", type=kind, last_heartbeat_details=[]))))
        for cause in (ApplicationError("x", type="AgentFailed", non_retryable=True),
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
        self.assertNotIn("pause", flow.AGENT_OPTIONS)


if __name__ == "__main__":
    unittest.main()
