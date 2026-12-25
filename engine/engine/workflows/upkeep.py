"""TestServerSweep: the engine's upkeep pass, every 10 minutes (a Temporal Schedule, `upkeep/test-servers`, reconciled by
engine/schedules.py), always there. It stops the Temporal test servers whose test run is gone (activities/upkeep.py),
and it is the one net for what could not be sent when it happened: the news owed, and the signals a waiting run missed
(`send_missed`: activities/flows.py, ops.tell_waiters). Each is one try: the next tick is the retry."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior

with workflow.unsafe.imports_passed_through():
    from engine.models import SweepResult


PASS = timedelta(minutes=5)  # each activity's time
LONGEST = PASS  # the longest a run stays open (UPKEEP_LONGEST): its two activities run side by side
ONCE = RetryPolicy(maximum_attempts=1)


@workflow.defn(name="TestServerSweep", versioning_behavior=VersioningBehavior.PINNED)
class TestServerSweep:
    @workflow.run
    async def run(self) -> SweepResult:
        sweeping = workflow.start_activity("sweep_test_servers", result_type=SweepResult, start_to_close_timeout=PASS,
                                           retry_policy=ONCE, summary="Stop test servers whose test run is gone")
        sending = workflow.start_activity("send_missed", result_type=list[str], start_to_close_timeout=PASS,
                                          retry_policy=ONCE, summary="Send the news and signals that were missed")
        try:  # side by side: one failing holds back neither, and the pass fails saying so
            told: list[str] = await sending
        finally:
            swept: SweepResult = await sweeping
        return SweepResult(stopped=swept.stopped, failed=swept.failed, told=told)
