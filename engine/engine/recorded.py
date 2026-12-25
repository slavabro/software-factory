"""Read your writes: a change returns once it can be read back.

A face starts a workflow (or signals one) and then reads the factory's record to show what happened. Starting only
queues the work, so a page read at once would still show the old state. Every service function that starts or signals
one for a face asks it here (`confirmed`) before it returns: the workflow's `recorded` Update answers once its own
state shows what it was told (workflows/flow.py, feed.py, rollout.py). No face sleeps, polls, times the wait or asks the
person to reload.

With no worker polling, nothing could answer: the change is sent, and the caller is told at once that it is not yet
seen. The same when the workflow went on as new before acting on it, or its build has no such Update.

The wait also holds the machine: a run that waited on a person, or one not begun, holds nothing until the worker's
first activity holds it (engine/awake.py). Every face's start and signal waits here, so none leaves a gap between the
two in which an idle machine sleeps."""

from __future__ import annotations

import os

from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import Client, WorkflowUpdateFailedError
from temporalio.service import RPCError, RPCStatusCode

from engine import process
from engine.settings import TASK_QUEUE


async def serving(client: Client, queue: str = TASK_QUEUE) -> bool:
    """Whether a worker polls the engine's queue for workflow tasks: the server's own list of pollers."""
    described = await client.workflow_service.describe_task_queue(DescribeTaskQueueRequest(
        namespace=client.namespace, task_queue=TaskQueue(name=queue),
        task_queue_type=TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW))
    return bool(described.pollers)


async def confirmed(client: Client, workflow_id: str, queue: str = TASK_QUEUE) -> bool:
    """Ask the workflow's `recorded` Update, holding the machine until it answers: True once its record shows the
    change (or it has ended, having written all it will). False when it answers that it went on as new first, and at
    once when no worker polls or its build has no such Update (an older run): the change was sent all the same, and is
    not yet seen."""
    if not await serving(client, queue):
        return False
    held = process.keep_awake(os.getpid())
    try:
        return await client.get_workflow_handle(workflow_id).execute_update("recorded") is not False
    except WorkflowUpdateFailedError:  # its build has no `recorded`: it was rejected before it changed anything
        return False
    except RPCError as e:
        if e.status == RPCStatusCode.NOT_FOUND:  # it ended: what it would write is written
            return True
        raise
    finally:
        process.stop(held)
