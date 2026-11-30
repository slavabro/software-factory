"""EventPoll: GitHub's events for the flows that listen to them, every two minutes (a Temporal Schedule,
`events/poll`, reconciled by engine/schedules.py). One activity: read, fire what is new, remember it."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior

with workflow.unsafe.imports_passed_through():
    from engine.models import EmitResult


@workflow.defn(name="EventPoll", versioning_behavior=VersioningBehavior.PINNED)
class EventPoll:
    @workflow.run
    async def run(self) -> EmitResult:
        result: EmitResult = await workflow.execute_activity(
            "poll_events", result_type=EmitResult, start_to_close_timeout=timedelta(minutes=5),
            retry_policy=RetryPolicy(maximum_attempts=2), summary="GitHub events for the flows listening")
        return result
