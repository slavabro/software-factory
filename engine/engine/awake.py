"""The machine is held while some run has work in flight, and no longer, by state alone. One holder per worker
process, keyed by run (its workflow id). A run is in flight from its first activity until its turn ends: each workflow
module says after which activity that is (`turn_ended`: it is done, or it waits on a person, another run or the
engine's build). Every activity of a workflow that is not upkeep (workflows.UPKEEP) puts its run in flight, so a new
step kind or workflow is covered without asking, and so is every wait the engine itself sets between two of a run's
activities (a retry's backoff, a world pause, a rollout's look): the run stays in flight through it. No time decides a
hold.

A run whose workflow ends without its turn's end (terminated or reset from outside) is dropped by state too: at each
activity's end the holder asks Temporal which of its runs with no activity executing are still open, and drops the
closed ones. A worker that dies releases its hold with it (the hold watches its pid, sfactory/hostos.py).

An upkeep pass holds only when it says it is work (`work`): delivery, while its plan has a release on its way to ship
by itself (engine/delivery.py). Its run stays in flight between passes, until a pass that no longer says so.

The holder also keeps the machine's record of its sleep current (engine/sleeps.py): it reads the OS's own record at
every activity start, before the body runs, and at every heartbeat it relays, so a sleep is in the record before any
step asks about it, whatever the step's kind. A sleep it sees while holding is the one moment it wakes the machine.

A face that starts or signals a run holds the machine itself until the record shows the worker took it
(engine/recorded.py). A hold keeps a full wake one and holds through a dark wake where the OS allows it (a Mac on AC:
sfactory/hostos.py); it lights no display. What no hold stops (a closed lid, a Mac on battery) is recovered from: the
step runs again (workflows/flow.py)."""

from __future__ import annotations

import asyncio
import contextvars
import os
import subprocess
import sys
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Any, Callable

from temporalio import activity
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.service import RPCError, RPCStatusCode
from temporalio.worker import ActivityInboundInterceptor, ActivityOutboundInterceptor, ExecuteActivityInput, Interceptor

from factory_runtime import fanout

from engine import process, sleeps
from engine.workflows import UPKEEP, WORKFLOWS

Held = subprocess.Popen[bytes]
IsOpen = Callable[[str], Awaitable[bool]]

# workflow type -> whether an activity (by name, with its result) ended its run's turn
TURN_ENDED: dict[str, Callable[[str, object], bool]] = {
    w.__name__: sys.modules[w.__module__].turn_ended for w in WORKFLOWS if w not in UPKEEP}


def still_open(client: Client) -> IsOpen:
    """Temporal's own record of whether a workflow is open: one describe. A read that fails says open, so a hold is
    never dropped on a guess; the next activity's end asks again."""
    async def is_open(workflow_id: str) -> bool:
        try:
            described = await client.get_workflow_handle(workflow_id).describe()
        except RPCError as e:
            return e.status != RPCStatusCode.NOT_FOUND
        return described.status == WorkflowExecutionStatus.RUNNING
    return is_open


@dataclass
class _Pass:
    awake: "Awake"
    key: str
    said: bool = False


_PASS: contextvars.ContextVar[_Pass | None] = contextvars.ContextVar("awake_pass", default=None)


def work() -> None:
    """Said by an upkeep activity: its run has work in flight, now and until a pass of it that does not say so.
    Outside an upkeep activity it does nothing (any other activity holds already)."""
    now = _PASS.get()
    if now is not None:
        now.said = True
        now.awake.flying.add(now.key)
        now.awake.settle()


class Awake(Interceptor):
    def __init__(self, is_open: IsOpen, record: sleeps.Record,
                 hold: Callable[[int], Held | None] = process.keep_awake,
                 release: Callable[[Held | None], None] = process.stop,
                 wake: Callable[[], None] = process.wake_up, at_once: int | None = None) -> None:
        self._is_open, self.record, self._hold, self._release, self._wake = is_open, record, hold, release, wake
        self._at_once = at_once  # how many runs are asked about at once: the machine's at_once.temporal
        self._noticing: set[asyncio.Future[None]] = set()
        self.running: dict[str, int] = {}  # run -> its activities executing now
        self.flying: set[str] = set()  # runs whose turn has not ended
        self.held: Held | None = None
        self._reconciling: asyncio.Task[None] | None = None

    def in_flight(self) -> set[str]:
        return set(self.running) | self.flying

    def begin(self, key: str) -> None:
        self.running[key] = self.running.get(key, 0) + 1
        self.flying.add(key)
        self.settle()

    def end(self, key: str, turn_ended: bool) -> None:
        self.running[key] -= 1
        if not self.running[key]:
            del self.running[key]
        if turn_ended:
            self.flying.discard(key)
        self.settle()
        self.reconcile()

    def drop(self, key: str) -> None:
        self.flying.discard(key)
        self.settle()
        self.reconcile()

    def settle(self) -> None:
        """Hold while some run is in flight, release when none is."""
        if not self.in_flight():
            held, self.held = self.held, None
            if held is not None:
                self._release(held)
            return
        if self.held is None or self.held.poll() is not None:  # none yet, or it was killed from outside
            self.held = self._hold(os.getpid())  # it ends with this worker, however the worker ends

    def reconcile(self) -> None:
        """Ask Temporal about the runs in flight with no activity executing, and drop those that have closed. One at
        a time: an end while one runs is covered by the next end."""
        idle = self.flying - set(self.running)
        if idle and (self._reconciling is None or self._reconciling.done()):
            self._reconciling = asyncio.get_running_loop().create_task(self._drop_closed(idle))

    async def _drop_closed(self, idle: set[str]) -> None:
        keys = sorted(idle)
        still = await fanout.gather(self._at_once, (self._is_open(k) for k in keys))
        for key, open_ in zip(keys, still):
            if not open_ and key not in self.running:
                self.flying.discard(key)
        self.settle()

    def notice(self) -> None:
        """Read the machine's record of its sleep (engine/sleeps.py). A sleep seen while holding: the machine may be
        only in a dark wake (woken for a moment, about to sleep again), so it is brought to a full one, where the hold
        holds. The one place it is woken."""
        try:
            seen = self.record.tick()
        except OSError as e:  # the record can't be written: the work goes on, and the next reading tries again
            activity.logger.warning("the machine's sleep record could not be written: %s", e)
            return
        if seen is not None and self.held is not None:
            self._wake()

    def _notice_soon(self) -> None:
        """From a heartbeat, which may not wait: read on a thread."""
        future = asyncio.get_running_loop().run_in_executor(None, self.notice)
        self._noticing.add(future)
        future.add_done_callback(self._noticing.discard)

    async def noticed(self) -> None:
        """Until the readings a heartbeat asked for are done."""
        if self._noticing:
            await asyncio.wait(self._noticing)  # already running: a join, not a fan-out

    async def settled(self) -> None:
        """Until the reconcile in progress, if any, is done."""
        if self._reconciling is not None:
            await self._reconciling

    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        awake = self

        class Outbound(ActivityOutboundInterceptor):
            def heartbeat(self, *details: Any) -> None:
                awake._notice_soon()  # a long step: the machine may have slept under it
                super().heartbeat(*details)

        class Inbound(ActivityInboundInterceptor):
            def init(self, outbound: ActivityOutboundInterceptor) -> None:
                super().init(Outbound(outbound))

            async def execute_activity(self, input: ExecuteActivityInput) -> Any:
                info = activity.info()
                key = info.workflow_id or info.activity_id
                ended = TURN_ENDED.get(info.workflow_type or "")
                if ended is None:  # upkeep: it holds only a pass that says it is work
                    await asyncio.to_thread(awake.notice)  # before its body: a sleep is recorded before it is read
                    now = _Pass(awake, key)
                    token = _PASS.set(now)
                    try:
                        return await self.next.execute_activity(input)
                    finally:
                        _PASS.reset(token)
                        if now.said:
                            awake.reconcile()
                        else:
                            awake.drop(key)
                awake.begin(key)
                await asyncio.to_thread(awake.notice)  # held now; before its body: recorded before it is read
                result: object = None
                try:
                    result = await self.next.execute_activity(input)
                    return result
                finally:
                    awake.end(key, ended(info.activity_type, result))

        return Inbound(next)
