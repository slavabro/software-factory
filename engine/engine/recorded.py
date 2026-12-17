"""Read your writes: a change returns once it can be read back.

A face starts a flow (or signals one) and then reads the factory's own record to show what happened. Starting only
queues the work; the record is written by the workflow a moment later, so a page read at once still shows the old
state. Every service function that starts or signals a flow for a face waits here for its record before it returns;
no face sleeps, polls or asks the person to reload.

Bounded: with no worker to write the record, the change is still sent, and the caller is told it is not yet seen."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from temporalio.client import Client, WorkflowExecutionStatus

RECORD_WAIT = 20.0  # seconds a change is waited for before it is left to land by itself
EVERY = 0.1  # seconds between looks at the record
ASK_EVERY = 10  # looks between asking the server whether the workflow is still running


async def recorded(seen: Callable[[], bool], client: Client | None = None, workflow_id: str = "",
                   timeout: float = RECORD_WAIT) -> bool:
    """Wait until `seen()` (a read of the factory's record) is true. With a workflow to watch, also stop once it has
    closed: what it has not written by then, it never will. False when the record never showed it."""
    loop = asyncio.get_running_loop()
    until, looks = loop.time() + timeout, 0
    while True:
        if await asyncio.to_thread(seen):
            return True
        looks += 1
        if client is not None and workflow_id and looks % ASK_EVERY == 0:
            described = await client.get_workflow_handle(workflow_id).describe()
            if described.status != WorkflowExecutionStatus.RUNNING:
                return await asyncio.to_thread(seen)
        if loop.time() >= until:
            return False
        await asyncio.sleep(EVERY)
