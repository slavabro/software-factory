"""Upkeep of the machine the engine runs on: leftover Temporal test servers (factory_runtime/testing/servers.py).

A test run killed midway can't stop the test server it started, and on a machine where no test runs for a while
nothing else would: the engine sweeps every 10 minutes. Only servers whose test run is gone are stopped; what was
stopped, or could not be, goes to the action log, where `factory engine status` and the Desk read it."""

from __future__ import annotations

import asyncio

from temporalio import activity

from factory_runtime.testing import servers
from engine import settings as settings_mod
from engine.models import AutoDeployResult, SweepResult

ACTION = "test-servers"


@activity.defn(name="sweep_test_servers")
async def sweep_test_servers() -> SweepResult:
    def run() -> SweepResult:
        from engine import ops  # ops imports the activities package: imported here, not at module load

        stopped, failed = servers.sweep()
        result = SweepResult(stopped=[str(s) for s in stopped], failed=failed)
        if stopped or failed:
            ops.log_action(settings_mod.load(), "engine", ACTION, "this machine", None, result.model_dump())
            for line in (*result.stopped, *result.failed):
                activity.logger.info(f"test servers: {line}")
        return result

    return await asyncio.to_thread(run)


@activity.defn(name="auto_deploy")
async def auto_deploy() -> AutoDeployResult:
    def run() -> AutoDeployResult:
        from engine import ops

        result = ops.auto_deploy(settings_mod.load())
        if result.started or result.held:
            activity.logger.info(f"auto-deploy: {result.started and 'started ' + result.started or 'held: ' + result.held}")
        return result

    return await asyncio.to_thread(run)
