"""Test Temporal code exactly the way production runs it.

- `make_worker(client, passthrough=…, **kwargs)`: a drop-in for `Worker(...)` built with the production sandbox
  runner and the strict import policy, so a workflow that pulls settings or I/O into the sandbox is reported in
  tests, not in production, and with the one liveness rule (`Liveness`, temporal/liveness.py) unless `interceptors=`
  carries one. Pass `workflow_runner=` to override.
- `time_skipping_env(...)`: the SDK's time-skipping test server with the shared data converter.
- `local_env(**kwargs)`: the SDK's local dev server (`WorkflowEnvironment.start_local`), the shared data converter
  unless one is passed. Both are guarded so the server never outlives its test run, however the run ends
  (`factory_runtime.testing.servers`, which also has the `sweep()` a long-running host calls on a timer).
- `after_each_task(...)`: a check of a run, made now and again after each workflow task its history records (the one
  moment its state changes), never on a timer; `query_eventually(...)`: a query's answer once a predicate holds, so.
- `factory_runtime.testing.golden`: golden runs of the process engine (`GoldenHarness`), with the generic stubs in
  `factory_runtime.testing.golden_stubs`; imported by its own name.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import Any, Callable, Iterable

from temporalio.api.enums.v1 import EventType

from temporalio.client import Client, WorkflowHandle
from temporalio.common import SearchAttributeKey
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from factory_runtime.temporal.converter import data_converter
from factory_runtime.temporal.sandbox import STRICT_IMPORT_POLICY, build_workflow_runner
from factory_runtime.temporal.settings import BLOB_SIZE_WARN, TemporalSettings
from factory_runtime.testing import servers
from factory_runtime.testing.servers import local_env

__all__ = ["TEST_PASSTHROUGH_MODULES", "after_each_task", "liveness_bound", "local_env", "make_worker", "query_eventually",
           "servers", "time_skipping_env"]

# Workflow classes defined in test modules (a product's, and this kit's golden stubs), and the test runners' own
# machinery those modules import.
TEST_PASSTHROUGH_MODULES = ("tests", "factory_runtime.testing", "_pytest", "pytest", "unittest")


def make_worker(client: Client, passthrough: Iterable[str] = (), **kwargs: Any) -> Worker:
    if "workflow_runner" not in kwargs:
        kwargs["workflow_runner"] = build_workflow_runner(
            (*passthrough, *TEST_PASSTHROUGH_MODULES), import_policy=STRICT_IMPORT_POLICY
        )
    from factory_runtime.temporal.liveness import Liveness

    given = list(kwargs.get("interceptors", ()))
    if not any(isinstance(i, Liveness) for i in given):
        kwargs["interceptors"] = [*given, Liveness.of()]  # as every worker the runtime builds (WorkerDefinition.worker)
    return Worker(client, **kwargs)


async def time_skipping_env(
    min_bytes: int = BLOB_SIZE_WARN, warn_bytes: int = BLOB_SIZE_WARN,
    search_attributes: Iterable[SearchAttributeKey[Any]] = (),
) -> WorkflowEnvironment:
    """Start the time-skipping test server (downloaded on first use), guarded, with `search_attributes` registered;
    `async with` it, or `shutdown()`."""
    return await servers.time_skipping_env(search_attributes, data_converter=data_converter(min_bytes, warn_bytes))


def liveness_bound() -> float:
    """The one liveness bound a wait of the kit has, in seconds (TemporalSettings.heartbeat_timeout_seconds, as every
    worker's Liveness): it turns a hang into a failure and decides nothing else."""
    return float(TemporalSettings.heartbeat_timeout_seconds)


async def after_each_task(
    handle: WorkflowHandle[Any, Any], check: Callable[[], Awaitable[Any]], what: str, *, bound: float | None = None,
) -> Any:
    """What `check()` gives once it is true: made now, then again after each workflow task the run's history records
    (a run's state changes only in one), read as Temporal sends it (a long poll), never on a timer. A run whose history
    says nothing new for `bound` seconds (default: the liveness bound), or that closes first, fails the wait."""
    bound = liveness_bound() if bound is None else bound
    if got := await check():
        return got
    events = handle.fetch_history_events(wait_new_event=True).__aiter__()
    while True:
        try:
            event = await asyncio.wait_for(events.__anext__(), bound)
        except StopAsyncIteration:  # closed: its last task is in
            break
        except TimeoutError:
            raise AssertionError(f"{what}: the run's history said nothing new for {bound:g} s") from None
        if event.event_type == EventType.EVENT_TYPE_WORKFLOW_TASK_COMPLETED and (got := await check()):
            return got
    if got := await check():
        return got
    raise AssertionError(f"{what}: the run closed first")


async def query_eventually(
    handle: WorkflowHandle[Any, Any],
    query_fn: Any,
    predicate: Callable[[Any], bool],
    *,
    bound: float | None = None,
) -> Any:
    """The answer of `query_fn` once `predicate` holds, asked after each workflow task (`after_each_task`); a query
    that can't be answered yet (no task has run) is asked again after the next."""
    last: list[Any] = [None]

    async def holds() -> bool:
        try:
            last[0] = await handle.query(query_fn)
        except Exception:  # noqa: BLE001 — not answerable yet: the next task asks again
            return False
        return bool(predicate(last[0]))

    try:
        await after_each_task(handle, holds, f"{query_fn}", bound=bound)
    except AssertionError as e:
        raise AssertionError(f"{e}; never satisfied the predicate, last={last[0]}") from None
    return last[0]
