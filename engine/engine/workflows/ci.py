"""CiControl: every minute (a Temporal Schedule, `ci/control`, reconciled by engine/schedules.py), CI control for
every project that declares [ci] (activities/ci.py): CI runs on the first healthy target of its order, and what is
stuck is re-run."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior

with workflow.unsafe.imports_passed_through():
    from engine.models import CiControlResult


PASS = timedelta(minutes=5)  # its one activity's time
LONGEST = PASS  # the longest a run stays open (UPKEEP_LONGEST): one try, the next tick is the retry


@workflow.defn(name="CiControl", versioning_behavior=VersioningBehavior.PINNED)
class CiControl:
    @workflow.run
    async def run(self) -> CiControlResult:
        result: CiControlResult = await workflow.execute_activity(
            "ci_control", result_type=CiControlResult, start_to_close_timeout=PASS,
            retry_policy=RetryPolicy(maximum_attempts=1), summary="CI: route by each project's order, re-run stuck")
        return result
