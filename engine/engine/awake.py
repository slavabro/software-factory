"""The machine stays awake while the engine does work. One owner, the worker: every activity of every workflow that is
not upkeep holds it (workflows.UPKEEP), so a new step kind or workflow is covered without asking. It follows what is
executing, never a run's recorded state: a run left open by mistake, or one waiting for a person, holds nothing.
An upkeep pass holds it only when it says it is work (`work`): delivery, while a release is on its way to ship by
itself and waits only for its CI. Without that, a laptop that fell asleep during main's CI shipped the change only
when someone woke it (40 minutes on 23 Dec). The one other holder is the face that hands the worker a person's answer
(`handing`), until the worker holds it itself.

The hold outlives the last activity by LINGER. Without that, the gap between a run's steps is enough for a machine
whose idle timer ran out long ago to fall asleep, and an assertion taken a moment later no longer stops it. A hold
keeps a full wake one and holds through a dark wake where the OS allows it (a Mac on AC: sfactory/hostos.py); it
lights no display. The machine is woken from a dark wake only where one may be: as a person's answer is handed over
(`handing`), and when an agent step notices it slept (activities/agent.py). What no hold stops (a closed lid, a Mac on
battery) is said in the run's log and recovered from: the step runs again (workflows/flow.py)."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import os
import subprocess
from datetime import timedelta
from typing import Any, Callable, Iterator

from temporalio import activity
from temporalio.worker import ActivityInboundInterceptor, ExecuteActivityInput, Interceptor

from engine import process
from engine.workflows import UPKEEP

# longer than the gap between two looks of a wait that is work (a rollout's POLL), so it holds through the wait
LINGER = timedelta(seconds=90)

Held = subprocess.Popen[bytes]

_SAYS: contextvars.ContextVar[Callable[[], None] | None] = contextvars.ContextVar("awake_says", default=None)


@contextlib.contextmanager
def handing() -> Iterator[None]:
    """Held by the face that hands the worker a person's answer (or a resume), from before the run's workflow starts
    until the record shows the worker took it: by then the worker holds the machine (the record is written by its
    activity). A run waiting for a person holds nothing, so the machine's idle timer ran out long ago; without this,
    the moment between the person's last activity and the worker's first is enough for it to sleep (24 Dec: an
    answer given, the hold taken 4 s after the last one ended, the build slept for hours)."""
    process.wake_up()  # it may be in a dark wake (the wait held nothing): a person's answer may light the display
    held = process.keep_awake(os.getpid())  # looked up now, so a test stands in its own
    try:
        yield
    finally:
        process.stop(held)


def work() -> None:
    """Said by an upkeep activity: this pass is work, so it holds the machine like any other activity, through the
    linger after it. Outside an upkeep activity it does nothing (any other activity holds it already)."""
    says = _SAYS.get()
    if says is not None:
        says()


class Awake(Interceptor):
    def __init__(self, linger: timedelta = LINGER,
                 hold: Callable[[int], Held | None] = process.keep_awake,
                 release: Callable[[Held | None], None] = process.stop) -> None:
        self.linger, self._hold, self._release = linger, hold, release
        self.busy = 0
        self.held: Held | None = None
        self.later: asyncio.TimerHandle | None = None
        self.upkeep = {w.__name__ for w in UPKEEP}

    @contextlib.contextmanager
    def working(self) -> Iterator[None]:
        self._begin()
        try:
            yield
        finally:
            self._end()

    def _begin(self) -> None:
        self.busy += 1
        if self.later is not None:
            self.later.cancel()
            self.later = None
        if self.held is None or self.held.poll() is not None:  # none yet, or it was killed from outside
            self.held = self._hold(os.getpid())  # it ends with this worker, however the worker ends

    def _end(self) -> None:
        self.busy -= 1
        if not self.busy:
            self.later = asyncio.get_running_loop().call_later(self.linger.total_seconds(), self.close)

    def close(self) -> None:
        held, self.held, self.later = self.held, None, None
        self._release(held)

    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        awake = self

        class Inbound(ActivityInboundInterceptor):
            async def execute_activity(self, input: ExecuteActivityInput) -> Any:
                if activity.info().workflow_type in awake.upkeep:  # periodic: it holds only a pass that is work
                    began = False

                    def says() -> None:
                        nonlocal began
                        if not began:
                            began = True
                            awake._begin()

                    token = _SAYS.set(says)
                    try:
                        return await self.next.execute_activity(input)
                    finally:
                        _SAYS.reset(token)
                        if began:
                            awake._end()
                with awake.working():
                    return await self.next.execute_activity(input)

        return Inbound(next)
