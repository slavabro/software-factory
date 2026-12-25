"""Liveness: the one rule by which Temporal knows a running activity is still being worked on, for any worker that
carries it (`interceptors=[Liveness(bound)]`; the factory's engine: `Liveness.of(settings)`, engine.toml
`heartbeat_timeout_seconds`).

Every activity on the worker's own task queue is scheduled with no time of its own (UNTIL_IT_ENDS) and the worker's one
chosen liveness bound: what a step takes is its own, a worker that died is noticed within the bound, and the activity
goes to its retry policy. An activity sent to another queue keeps the times its caller gave: whether that queue's worker
beats is not this rule's to know.
While any activity runs, its worker beats for it, so a stop (a cancel, which Temporal delivers on a heartbeat)
reaches every activity, and its children go with it (the engine's process.py).

A beat proves the worker alive, not the activity progressing. So a beat carries the activity's own last word, never a
new one: what it says it is doing (`says`, read at each beat: a command's log, whose last write is its `at`), else the
details it last sent itself (an agent's session: what its record last said), else its name and its start. The run
page, the API's run and `factory engine status` show that word and its age (ops.run_heard), and a hung step is seen
there, quiet since its last word, where a person stops it.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import inspect
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from temporalio import activity, workflow
from temporalio.worker import (
    ActivityInboundInterceptor,
    ActivityOutboundInterceptor,
    ExecuteActivityInput,
    Interceptor,
    StartActivityInput,
    WorkflowInboundInterceptor,
    WorkflowInterceptorClassInput,
    WorkflowOutboundInterceptor,
)

from factory_runtime.process.steps import UNTIL_IT_ENDS  # an activity's no time of its own, held alive by its beats
from factory_runtime.temporal.settings import TemporalSettings

# An activity's heartbeats are sent at most every "per-activity heartbeat timeout * 0.8": a beat each such interval is
# the slowest pace that keeps every window of the throttle holding one, so each reaches the server within the bound.
# source: temporalio 1.38.0 worker/_worker.py, `default_heartbeat_throttle_interval`
THROTTLE = 0.8


def heard(what: str, log: Path | None = None, **more: Any) -> dict[str, Any]:
    """A heartbeat's details, the one record of what a running activity is doing that every face reads
    (ops.run_heard, from Temporal's pending activity): `what` it does, and when it was last heard (`at`, as the run
    log writes a time): its log's last write, so a command that runs on with nothing to say shows how long it has
    been quiet."""
    out: dict[str, Any] = {"what": what, "at": "", "overdue": False, "output_bytes": 0}
    if log is not None:
        with contextlib.suppress(OSError):
            st = log.stat()
            out["output_bytes"] = st.st_size
            out["at"] = datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="microseconds")
    return out | more


class _Word:
    """A running activity's last word: what it says it is doing (read at each beat), else what it last sent."""

    def __init__(self, first: dict[str, Any]) -> None:
        self.saying: Callable[[], dict[str, Any]] | None = None
        self.sent: tuple[Any, ...] = (first,)

    def now(self) -> tuple[Any, ...]:
        return (self.saying(),) if self.saying is not None else self.sent


_WORD: contextvars.ContextVar[_Word | None] = contextvars.ContextVar("liveness_word", default=None)


def says(what: Callable[[], dict[str, Any]]) -> None:
    """What this activity is doing, read at each of its beats (`heard` over its log): it need not beat itself."""
    if (word := _WORD.get()) is not None:
        word.saying = what


def every(heartbeat_timeout: timedelta | None) -> float | None:
    """How often a running activity is beaten for: the SDK's own throttle interval for its bound; None without one."""
    return heartbeat_timeout.total_seconds() * THROTTLE if heartbeat_timeout else None


class Liveness(Interceptor):
    """Schedules every activity with no time of its own and the one liveness bound, and beats while each runs."""

    def __init__(self, heartbeat_timeout: timedelta) -> None:
        self.heartbeat_timeout = heartbeat_timeout

    @classmethod
    def of(cls, settings: Any = None) -> Liveness:
        """The rule as settings give it (their `heartbeat_timeout_seconds`; the engine's: engine.toml; none: the
        runtime's own, TemporalSettings'): what every worker that runs the runtime's workflows carries, the engine's
        own, a product's and a test's alike (WorkerDefinition.worker and testing.make_worker add it)."""
        seconds = (settings or TemporalSettings).heartbeat_timeout_seconds
        return cls(timedelta(seconds=seconds))

    def workflow_interceptor_class(self, input: WorkflowInterceptorClassInput) -> type[WorkflowInboundInterceptor]:
        bound = self.heartbeat_timeout

        class Outbound(WorkflowOutboundInterceptor):
            def start_activity(self, input: StartActivityInput) -> Any:
                if input.task_queue and input.task_queue != workflow.info().task_queue:
                    # another queue's worker runs it: whether that worker beats is not this rule's to know, so the
                    # activity keeps exactly the times its caller gave
                    return super().start_activity(input)
                if not input.start_to_close_timeout:
                    input.start_to_close_timeout = UNTIL_IT_ENDS
                input.heartbeat_timeout = input.heartbeat_timeout or bound
                return super().start_activity(input)

        class Inbound(WorkflowInboundInterceptor):
            def init(self, outbound: WorkflowOutboundInterceptor) -> None:
                super().init(Outbound(outbound))

        return Inbound

    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        class Outbound(ActivityOutboundInterceptor):
            def heartbeat(self, *details: Any) -> None:
                if details and (word := _WORD.get()) is not None:
                    word.sent = details  # its own last word: the beats repeat it
                super().heartbeat(*details)

        class Inbound(ActivityInboundInterceptor):
            def init(self, outbound: ActivityOutboundInterceptor) -> None:
                self.sends = Outbound(outbound)
                super().init(self.sends)

            async def execute_activity(self, input: ExecuteActivityInput) -> Any:
                info = activity.info()
                pace = every(info.heartbeat_timeout)
                if pace is None:  # scheduled by no workflow of the engine's (a test's own): nothing to keep alive
                    return await self.next.execute_activity(input)
                word = _Word(heard(info.activity_type, at=info.started_time.isoformat(timespec="microseconds")))
                token = _WORD.set(word)
                # the beats go the way the activity's own go (`activity.heartbeat`), but for an activity that runs on
                # a thread: there the SDK points `activity.heartbeat` at a hop onto this loop, which a beat already on
                # it would wait on for ever, so its beats go through the outbound chain itself
                on_thread = not (inspect.iscoroutinefunction(input.fn)
                                 or inspect.iscoroutinefunction(getattr(input.fn, "__call__", None)))
                send = self.sends.heartbeat if on_thread else activity.heartbeat
                beating = asyncio.create_task(_beat(send, word, pace))
                try:
                    return await self.next.execute_activity(input)
                finally:
                    beating.cancel()
                    _WORD.reset(token)

        return Inbound(next)


async def _beat(send: Callable[..., None], word: _Word, pace: float) -> None:
    """Beat with the activity's last word now, and every `pace` seconds after, until it ends."""
    while True:
        send(*word.now())
        await asyncio.sleep(pace)
