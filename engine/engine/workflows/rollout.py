"""RolloutWorkflow: a release through one environment, wave by wave (docs/designs/deployments.md §4). Each wave's
instances are asked for the release through their record; the next wave starts only once every instance of this one
runs it and has stayed healthy for the environment's soak time. A failure stops the rollout where it is: the product's
own deployer rolls back what it must (it works while the factory is down); the run says what happened and where.

The factory never deploys: it asks, then reads. If the control plane goes down, the rollout stalls in a safe state
(nothing new is asked) and goes on when it is back."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior

with workflow.unsafe.imports_passed_through():
    from engine.models import RolloutCheck, RolloutInput, RolloutPlan, RolloutResult

POLL = timedelta(seconds=30)
DEPLOY_WITHIN = timedelta(hours=2)  # an instance that hasn't run the release by then: the rollout stops
READ_TIME = timedelta(minutes=2)
READ_RETRY = RetryPolicy(maximum_attempts=5)


@workflow.defn(name="RolloutWorkflow", versioning_behavior=VersioningBehavior.PINNED)
class RolloutWorkflow:
    @workflow.run
    async def run(self, inp: RolloutInput) -> RolloutResult:
        plan: RolloutPlan = await workflow.execute_activity(
            "production_plan", args=[inp.project, inp.environment], result_type=RolloutPlan, start_to_close_timeout=READ_TIME, retry_policy=READ_RETRY,
            summary=f"plan {inp.environment}'s waves")
        reached: list[str] = []
        for n, wave in enumerate(plan.waves, 1):
            for key in wave.instances:
                await workflow.execute_activity("production_request", args=[inp.project, key, inp.version, inp.by],
                                                result_type=str, start_to_close_timeout=READ_TIME, retry_policy=READ_RETRY, summary=f"ask {key} for {inp.version[:7]}")
            failed = await self._until_deployed(inp, wave.instances)
            if failed:
                return RolloutResult(outcome="failed", says=f"wave {n}: {failed}", reached=reached)
            unwell = await self._soak(inp, wave.instances, plan.soak_minutes)
            if unwell:
                return RolloutResult(outcome="stopped", says=f"wave {n}: {unwell}", reached=reached)
            reached += wave.instances
        return RolloutResult(outcome="done", says=f"{len(reached)} instance(s) run {inp.version[:7]}, healthy",
                             reached=reached)

    async def _check(self, inp: RolloutInput, key: str) -> RolloutCheck:
        got: RolloutCheck = await workflow.execute_activity(
            "production_check", args=[inp.project, key, inp.version], result_type=RolloutCheck, start_to_close_timeout=READ_TIME, retry_policy=READ_RETRY,
            summary=f"read {key}")
        return got

    async def _until_deployed(self, inp: RolloutInput, keys: list[str]) -> str:
        """"" once every instance runs the release; else why it stopped."""
        deadline = workflow.now() + DEPLOY_WITHIN
        while True:
            checks = {k: await self._check(inp, k) for k in keys}
            failed = [k for k, c in checks.items() if c.outcome == "failed"]
            if failed:
                return f"{', '.join(failed)} failed to deploy {inp.version[:7]}"
            if all(c.outcome == "deployed" for c in checks.values()):
                return ""
            if workflow.now() >= deadline:
                waiting = [k for k, c in checks.items() if c.outcome != "deployed"]
                return f"{', '.join(waiting)} did not run {inp.version[:7]} within {DEPLOY_WITHIN}"
            await workflow.sleep(POLL)

    async def _soak(self, inp: RolloutInput, keys: list[str], minutes: int) -> str:
        """"" once every instance has stayed healthy (or has no health check) for `minutes` in a row; else why."""
        if minutes <= 0:
            return ""
        healthy_since = workflow.now()
        deadline = workflow.now() + DEPLOY_WITHIN
        while workflow.now() - healthy_since < timedelta(minutes=minutes):
            if workflow.now() >= deadline:
                return f"did not stay healthy for {minutes} min within {DEPLOY_WITHIN}"
            await workflow.sleep(POLL)
            checks = {k: await self._check(inp, k) for k in keys}
            if any(c.health not in ("healthy", "unchecked") for c in checks.values()):
                healthy_since = workflow.now()  # the soak starts again from the next healthy read
        return ""
