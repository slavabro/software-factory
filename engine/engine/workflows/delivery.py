"""DeliveryControl: every minute (a Temporal Schedule, `delivery/control`, reconciled by engine/schedules.py), each
environment whose next release ships by itself starts its rollout (engine/delivery.py, activities/delivery.py)."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior

with workflow.unsafe.imports_passed_through():
    from engine.models import DeliveryResult


PASS = timedelta(minutes=5)  # its one activity's time
TRIES = 1
LONGEST = PASS * TRIES  # the longest a run stays open (UPKEEP_LONGEST)


@workflow.defn(name="DeliveryControl", versioning_behavior=VersioningBehavior.PINNED)
class DeliveryControl:
    @workflow.run
    async def run(self) -> DeliveryResult:
        result: DeliveryResult = await workflow.execute_activity(
            "delivery_control", result_type=DeliveryResult, start_to_close_timeout=PASS,
            retry_policy=RetryPolicy(maximum_attempts=TRIES), summary="Delivery: ship each environment's next release")
        return result
