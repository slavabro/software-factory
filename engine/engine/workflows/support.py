"""SupportSignal: one failure signal written into its project's case log, then the log looked at (engine/support.py).
Its id is the signal's, so a signal sent again writes nothing. A repo whose config needs a newer engine build is waited
for: the workflow sleeps and goes on as new on the current build, until a deadline set on its first turn."""

from __future__ import annotations

import datetime as dt
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior
from temporalio.exceptions import ActivityError, ApplicationError, CancelledError

with workflow.unsafe.imports_passed_through():
    from engine.models import BEHIND, SignalInput, SweepInput

TRY = timedelta(minutes=5)
KEEP_TRYING = timedelta(hours=6)  # the poll and the watch send a signal once: it is not given up on a busy log
WAIT_FOR_BUILD = timedelta(minutes=10)  # between looks for a build that reads the repo's config
BUILD_DEADLINE = timedelta(days=2)  # a repo still ahead of the engine by then: the signal fails, and says why


def turn_ended(activity: str, result: object) -> bool:
    """After this activity the signal has no work in flight (engine/awake.py): it is in and looked at, or it waits
    for the engine's build."""
    return activity == "support_sweep" or activity == "support_take" and result == BEHIND


@workflow.defn(name="SupportSignal", versioning_behavior=VersioningBehavior.PINNED)
class SupportSignal:
    @workflow.run
    async def run(self, inp: SignalInput) -> str:
        until = inp.until or (workflow.now() + BUILD_DEADLINE).isoformat()
        said: str = await workflow.execute_activity(
            "support_take", inp, result_type=str, start_to_close_timeout=TRY, schedule_to_close_timeout=KEEP_TRYING,
            retry_policy=RetryPolicy(), summary="write the signal into the case log")  # Temporal's own backoff: nothing
        # else sends the signal again, and its write is once per signal id
        if said == BEHIND:
            if workflow.now() >= dt.datetime.fromisoformat(until):
                raise ApplicationError(f"the repo stayed ahead of this engine build until {until}", non_retryable=True)
            await workflow.sleep(WAIT_FOR_BUILD, summary="wait for an engine build that reads the repo's config")
            # The next run's first task goes to the current build (and is pinned there): how the signal reaches it.
            workflow.continue_as_new(inp.model_copy(update={"until": until}),
                                     initial_versioning_behavior=workflow.ContinueAsNewVersioningBehavior.AUTO_UPGRADE)
        try:
            await workflow.execute_activity(
                "support_sweep", SweepInput(repo=inp.repo), result_type=list[str], start_to_close_timeout=TRY,
                retry_policy=RetryPolicy(maximum_attempts=1), summary="wake the cases that are due")
        except ActivityError as e:
            if isinstance(e.cause, CancelledError):
                raise
            workflow.logger.warning("the sweep failed, the support feed sweeps again: %s", e.cause)
        return said
