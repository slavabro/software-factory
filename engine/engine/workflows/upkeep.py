"""TestServerSweep: every 10 minutes (a Temporal Schedule, `upkeep/test-servers`, reconciled by engine/schedules.py),
stop the Temporal test servers whose test run is gone (activities/upkeep.py)."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior

with workflow.unsafe.imports_passed_through():
    from engine.models import SweepResult


PASS = timedelta(minutes=5)  # its one activity's time
LONGEST = PASS  # the longest a run stays open (UPKEEP_LONGEST): one try, the next tick is the retry


@workflow.defn(name="TestServerSweep", versioning_behavior=VersioningBehavior.PINNED)
class TestServerSweep:
    @workflow.run
    async def run(self) -> SweepResult:
        result: SweepResult = await workflow.execute_activity(
            "sweep_test_servers", result_type=SweepResult, start_to_close_timeout=PASS,
            retry_policy=RetryPolicy(maximum_attempts=1), summary="Stop test servers whose test run is gone")
        return result
