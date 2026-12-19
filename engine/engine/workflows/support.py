"""SupportSignal: one failure signal written into its project's case log, then the log looked at (engine/support.py).
Its id is the signal's, so a signal sent again writes nothing."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior
from temporalio.exceptions import ActivityError, CancelledError

with workflow.unsafe.imports_passed_through():
    from engine.models import SignalInput, SweepInput

TRY = timedelta(minutes=5)
KEEP_TRYING = timedelta(hours=6)  # the poll and the watch send a signal once: it is not given up on a busy log


@workflow.defn(name="SupportSignal", versioning_behavior=VersioningBehavior.PINNED)
class SupportSignal:
    @workflow.run
    async def run(self, inp: SignalInput) -> str:
        said: str = await workflow.execute_activity(
            "support_take", inp, result_type=str, start_to_close_timeout=TRY, schedule_to_close_timeout=KEEP_TRYING,
            retry_policy=RetryPolicy(maximum_interval=timedelta(minutes=5)), summary="write the signal into the case log")
        try:
            await workflow.execute_activity(
                "support_sweep", SweepInput(repo=inp.repo), result_type=list[str], start_to_close_timeout=TRY,
                retry_policy=RetryPolicy(maximum_attempts=3), summary="wake the cases that are due")
        except ActivityError as e:
            if isinstance(e.cause, CancelledError):
                raise
            workflow.logger.warning("the sweep failed, the support feed sweeps again: %s", e.cause)
        return said
