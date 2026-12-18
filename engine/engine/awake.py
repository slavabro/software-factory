"""The machine stays awake while the engine does work. One owner, the worker: every activity of every workflow that is
not upkeep holds it (workflows.UPKEEP), so a new step kind or workflow is covered without asking. It follows what is
executing, never a run's recorded state: a run left open by mistake, or one waiting for a person, holds nothing.

The hold outlives the last activity by LINGER. Without that, the gap between a run's steps is enough for a machine
whose idle timer ran out long ago to fall asleep, and an assertion taken a moment later no longer stops it. What no
assertion stops (a closed lid, a flat battery) is recovered from instead: the step runs again (workflows/flow.py)."""

from __future__ import annotations

import asyncio
import contextlib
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
        self.busy += 1
        if self.later is not None:
            self.later.cancel()
            self.later = None
        if self.held is None or self.held.poll() is not None:  # none yet, or it was killed from outside
            self.held = self._hold(os.getpid())  # it ends with this worker, however the worker ends
        try:
            yield
        finally:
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
                if activity.info().workflow_type in awake.upkeep:  # periodic: it would never let the machine sleep
                    return await self.next.execute_activity(input)
                with awake.working():
                    return await self.next.execute_activity(input)

        return Inbound(next)
