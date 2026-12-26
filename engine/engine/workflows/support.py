"""SupportSignal: one failure signal written into its project's case log, then the log looked at (engine/support.py).
Its id is the signal's, so a signal sent again writes nothing. A repo whose config needs a newer engine build is waited
for: its wait is recorded (engine/behind.py), and once a new build is current (the deploy tells it, or the server says
so) it goes on as new on that build. No time ends the wait; it holds nothing meanwhile."""

from __future__ import annotations

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior
from temporalio.exceptions import ActivityError, CancelledError

with workflow.unsafe.imports_passed_through():
    from factory_runtime.process import STEP_RETRY
    from engine.models import BEHIND, SignalInput, SweepInput


def turn_ended(activity: str, result: object) -> bool:
    """After this activity the signal has no work in flight (engine/awake.py): it is in and looked at, or it waits
    for the engine's build."""
    return activity == "support_sweep" or activity == "support_take" and result == BEHIND


@workflow.defn(name="SupportSignal", versioning_behavior=VersioningBehavior.PINNED)
class SupportSignal:
    @workflow.init
    def __init__(self, inp: SignalInput) -> None:
        self.build_current = False  # the `build_current` signal came: a new build is current (engine/behind.py)

    @workflow.signal(name="build_current")
    def a_new_build_is_current(self) -> None:
        self.build_current = True

    @workflow.run
    async def run(self, inp: SignalInput) -> str:
        said: str = await workflow.execute_activity(
            "support_take", inp, result_type=str, retry_policy=RetryPolicy(),
            summary="write the signal into the case log")  # no time of its own (the liveness rule's): the poll and the
        # watch send a signal once, so passing trouble (a busy log) is tried again, on Temporal's own backoff, until it
        # lands; its write is once per signal id. Each try and its last failure show in Temporal's history and on the
        # run page, where a person can stop it.
        if said == BEHIND:
            if not workflow.info().is_target_worker_deployment_version_changed():
                await workflow.wait_condition(lambda: self.build_current)
            # The next run's first task goes to the current build (and is pinned there): how the signal reaches it.
            workflow.continue_as_new(inp, initial_versioning_behavior=workflow.ContinueAsNewVersioningBehavior.AUTO_UPGRADE)
        try:
            await workflow.execute_activity(
                "support_sweep", SweepInput(repo=inp.repo), result_type=list[str],
                retry_policy=STEP_RETRY, summary="wake the cases that are due")
        except ActivityError as e:
            if isinstance(e.cause, CancelledError):
                raise
            workflow.logger.warning("the sweep failed, the support feed sweeps again: %s", e.cause)
        return said
