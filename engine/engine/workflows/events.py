"""EventPoll: GitHub's events for the flows that listen to them, every two minutes (a Temporal Schedule,
`events/poll`, reconciled by engine/schedules.py). One activity: read, fire what is new, remember it."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior

with workflow.unsafe.imports_passed_through():
    from engine.models import EmitResult


PASS = timedelta(minutes=5)  # its one activity's time
LONGEST = PASS  # the longest a run stays open (UPKEEP_LONGEST): one try, the next tick is the retry


@workflow.defn(name="EventPoll", versioning_behavior=VersioningBehavior.PINNED)
class EventPoll:
    @workflow.run
    async def run(self) -> EmitResult:
        result: EmitResult = await workflow.execute_activity(
            "poll_events", result_type=EmitResult, start_to_close_timeout=PASS,
            retry_policy=RetryPolicy(maximum_attempts=1), summary="GitHub events for the flows listening")
        return result
