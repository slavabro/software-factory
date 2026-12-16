"""TestServerSweep: every 10 minutes (a Temporal Schedule, `upkeep/test-servers`, reconciled by engine/schedules.py),
stop the Temporal test servers whose test run is gone (activities/upkeep.py)."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior

with workflow.unsafe.imports_passed_through():
    from engine.models import AutoDeployResult, SweepResult


PASS = timedelta(minutes=5)  # its one activity's time
TRIES = 1
LONGEST = PASS * TRIES  # the longest a run stays open (UPKEEP_LONGEST)


@workflow.defn(name="TestServerSweep", versioning_behavior=VersioningBehavior.PINNED)
class TestServerSweep:
    @workflow.run
    async def run(self) -> SweepResult:
        result: SweepResult = await workflow.execute_activity(
            "sweep_test_servers", result_type=SweepResult, start_to_close_timeout=PASS,
            retry_policy=RetryPolicy(maximum_attempts=TRIES), summary="Stop test servers whose test run is gone")
        return result


@workflow.defn(name="AutoDeploy", versioning_behavior=VersioningBehavior.PINNED)
class AutoDeploy:
    """Every 5 minutes (`upkeep/auto-deploy`): when the machine opted in, deploy the engine from its deploy source if there is
    a build to ship (sfactory/enginesource.py); a no-op otherwise."""

    @workflow.run
    async def run(self) -> AutoDeployResult:
        result: AutoDeployResult = await workflow.execute_activity(
            "auto_deploy", result_type=AutoDeployResult, start_to_close_timeout=PASS,
            retry_policy=RetryPolicy(maximum_attempts=TRIES), summary="Deploy the engine when a repo is ahead of it")
        return result
