"""EventPoll: GitHub's events for the flows that listen to them, every `poll_seconds` (a Temporal Schedule,
`events/poll`, reconciled by engine/schedules.py). One activity: read, fire what is new, remember it."""

from __future__ import annotations


from temporalio import workflow
from temporalio.common import VersioningBehavior

with workflow.unsafe.imports_passed_through():
    from factory_runtime.process import STEP_RETRY
    from engine.models import EmitResult


@workflow.defn(name="EventPoll", versioning_behavior=VersioningBehavior.PINNED)
class EventPoll:
    @workflow.run
    async def run(self) -> EmitResult:
        result: EmitResult = await workflow.execute_activity(
            "poll_events", result_type=EmitResult,
            retry_policy=STEP_RETRY, summary="GitHub events for the flows listening")
        return result
