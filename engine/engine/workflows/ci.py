"""CiControl: every `poll_seconds` (a Temporal Schedule, `ci/control`, reconciled by engine/schedules.py), CI control for
every project that declares [ci] (activities/ci.py): CI runs on the first healthy target of its order, and what is
stuck is re-run."""

from __future__ import annotations


from temporalio import workflow
from temporalio.common import VersioningBehavior

with workflow.unsafe.imports_passed_through():
    from factory_runtime.process import STEP_RETRY
    from engine.models import CiControlResult


@workflow.defn(name="CiControl", versioning_behavior=VersioningBehavior.PINNED)
class CiControl:
    @workflow.run
    async def run(self) -> CiControlResult:
        result: CiControlResult = await workflow.execute_activity(
            "ci_control", result_type=CiControlResult,
            retry_policy=STEP_RETRY, summary="CI: route by each project's order, re-run stuck")
        return result
