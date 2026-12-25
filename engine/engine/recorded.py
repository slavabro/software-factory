"""Read your writes: a change returns once it can be read back.

A workflow says so itself (`confirmed`): its `recorded` Update answers once its record shows what it was told
(workflows/flow.py). Its own state decides when; no face times it. With no worker polling, nothing could answer: the
change is sent, and the caller is told at once that it is not yet seen. The face holds the machine while it waits.

A face starts a flow (or signals one) and then reads the factory's own record to show what happened. Starting only
queues the work; the record is written by the workflow a moment later, so a page read at once still shows the old
state. Every service function that starts or signals a flow for a face waits here for its record before it returns;
no face sleeps, polls or asks the person to reload.

Bounded: with no worker to write the record, the change is still sent, and the caller is told it is not yet seen.

The wait also holds the machine: a run that waited on a person, or one not begun, holds nothing until the worker's
first activity holds it (engine/awake.py), and the record is written by that activity. Every face's start and signal
waits here, so none leaves a gap between the two in which an idle machine sleeps."""

from __future__ import annotations

import asyncio
import inspect
import os
from collections.abc import Awaitable, Callable

from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import Client, WorkflowExecutionStatus, WorkflowUpdateFailedError
from temporalio.service import RPCError, RPCStatusCode

from engine import process
from engine.settings import TASK_QUEUE

RECORD_WAIT = 20.0  # seconds a change is waited for before it is left to land by itself
EVERY = 0.1  # seconds between looks at the record
ASK_EVERY = 10  # looks between asking the server whether the workflow is still running


async def serving(client: Client, queue: str = TASK_QUEUE) -> bool:
    """Whether a worker polls the engine's queue for workflow tasks: the server's own list of pollers."""
    described = await client.workflow_service.describe_task_queue(DescribeTaskQueueRequest(
        namespace=client.namespace, task_queue=TaskQueue(name=queue),
        task_queue_type=TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW))
    return bool(described.pollers)


async def confirmed(client: Client, workflow_id: str, queue: str = TASK_QUEUE) -> bool:
    """Ask the workflow's `recorded` Update, holding the machine until it answers: True once its record shows the
    change (or it has ended, having written all it will). False at once when no worker polls, or when the workflow's
    build has no such Update (an older run): the change was sent all the same, and is not yet seen."""
    if not await serving(client, queue):
        return False
    held = process.keep_awake(os.getpid())
    try:
        await client.get_workflow_handle(workflow_id).execute_update("recorded")
        return True
    except WorkflowUpdateFailedError:  # its build has no `recorded`: it was rejected before it changed anything
        return False
    except RPCError as e:
        if e.status == RPCStatusCode.NOT_FOUND:  # it ended: what it would write is written
            return True
        raise
    finally:
        process.stop(held)


async def recorded(seen: Callable[[], bool] | Callable[[], Awaitable[bool]], client: Client | None = None,
                   workflow_id: str = "", timeout: float = RECORD_WAIT) -> bool:
    """Wait until `seen()` (a read of the factory's record, or an async read of the workflow's own) is true, holding the
    machine meanwhile. With a workflow to watch, also stop once it has closed: what it has not written by then, it never
    will. False when the record never showed it."""
    held = process.keep_awake(os.getpid())
    try:
        return await _wait(seen, client, workflow_id, timeout)
    finally:
        process.stop(held)


async def _look(seen: Callable[[], bool] | Callable[[], Awaitable[bool]]) -> bool:
    if inspect.iscoroutinefunction(seen):
        return bool(await seen())
    return bool(await asyncio.to_thread(seen))


async def _wait(seen: Callable[[], bool] | Callable[[], Awaitable[bool]], client: Client | None, workflow_id: str,
                timeout: float) -> bool:
    loop = asyncio.get_running_loop()
    until, looks = loop.time() + timeout, 0
    while True:
        if await _look(seen):
            return True
        looks += 1
        if client is not None and workflow_id and looks % ASK_EVERY == 0:
            described = await client.get_workflow_handle(workflow_id).describe()
            if described.status != WorkflowExecutionStatus.RUNNING:
                return await _look(seen)
        if loop.time() >= until:
            return False
        await asyncio.sleep(EVERY)
