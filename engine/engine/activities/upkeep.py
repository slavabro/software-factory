"""Upkeep of the machine the engine runs on: leftover Temporal test servers (factory_runtime/testing/servers.py), and
the lock files of step attempts a crash left (a lock goes as its holder ends, flow.held_folder; locks.sweep removes
only one no one holds), and the images no run can need any more (attachments.sweep).

A test run killed midway can't stop the test server it started, and on a machine where no test runs for a while
nothing else would: the engine sweeps once per liveness bound (`heartbeat_timeout_seconds`). Only servers whose test run is gone are stopped; what was
stopped, or could not be, goes to the action log, where `factory engine status` and the Desk read it."""

from __future__ import annotations

import asyncio

from datetime import datetime, timezone

from temporalio import activity
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.service import RPCError, RPCStatusCode

from factory_runtime.testing import servers
from engine import attachments, settings as settings_mod
from engine.factory import flow as factory_flow
from engine.factory import locks
from engine.models import SweepResult

ACTION = "test-servers"


async def may_begin(client: Client, workflow: str, staged: float) -> bool:
    """Whether the start of `workflow` made at `staged` may still make a run: Temporal has the workflow open, and its
    execution began after the files were staged (an earlier execution of a reused id is not this start). A workflow
    Temporal does not know, or one that ended, can not; a doubt (Temporal does not answer) is a yes."""
    if not workflow:
        return False
    try:
        described = await client.get_workflow_handle(workflow).describe()
    except RPCError as e:
        return e.status != RPCStatusCode.NOT_FOUND
    return described.status == WorkflowExecutionStatus.RUNNING and described.start_time >= datetime.fromtimestamp(
        staged, timezone.utc)


@activity.defn(name="sweep_test_servers")
async def sweep_test_servers() -> SweepResult:
    client, loop = activity.client(), asyncio.get_running_loop()

    def begins(workflow: str, staged: float) -> bool:  # asked from the sweep's thread, answered by the worker's loop
        return asyncio.run_coroutine_threadsafe(may_begin(client, workflow, staged), loop).result()

    def run() -> SweepResult:
        from engine import ops  # ops imports the activities package: imported here, not at module load

        if went := locks.sweep(factory_flow.held_folder()):
            activity.logger.info(f"locks: removed {len(went)} left by step attempts that ended")
        if went := attachments.sweep(settings_mod.load(), begins):
            activity.logger.info(f"attachments: removed {len(went)} of runs that closed")
        stopped, failed = servers.sweep()
        result = SweepResult(stopped=[str(s) for s in stopped], failed=failed)
        if stopped or failed:
            settings = settings_mod.load()
            total = ops.test_server_sweeps(settings).stopped + len(stopped)  # read back to the last sweep's record
            ops.log_action(settings, "engine", ACTION, "this machine", None,
                           {**result.model_dump(), ops.SWEEP_TOTAL: total})
            for line in (*result.stopped, *result.failed):
                activity.logger.info(f"test servers: {line}")
        return result

    return await asyncio.to_thread(run)
