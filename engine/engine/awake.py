"""The machine is held while some run has work in flight, and no longer. One holder per worker process, keyed by run
(its workflow id): every activity of a workflow that is not upkeep (workflows.UPKEEP) puts its run in flight, so a new
step kind or workflow is covered without asking. An activity that ends a run's turn (each workflow module's TURN_ENDS:
it waits on a person, or it is done) takes the run out at once. Between two activities a run stays in flight for
LINGER, the longest the engine itself waits there (a retry's backoff, a world pause, a rollout's look), derived from
those waits: a safety net for a turn that ends some other way. A wait for a person, a run place or the engine's build
is not the run's work and holds nothing. It follows what executes, never a run's recorded state: a run left open by
mistake holds nothing.

An upkeep pass holds only when it says it is work (`work`), for as long as it says: delivery, while a release is on its
way to ship by itself, until its next pull (engine/delivery.py). A pass that no longer says so lets go at once.

A hold keeps a full wake one and holds through a dark wake where the OS allows it (a Mac on AC: sfactory/hostos.py);
it lights no display. What no hold stops (a closed lid, a Mac on battery) is recovered from: the step runs again
(workflows/flow.py)."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Callable, Iterator

from temporalio import activity
from temporalio.common import RetryPolicy
from temporalio.worker import ActivityInboundInterceptor, ExecuteActivityInput, Interceptor

from engine import process
from engine.factory import flow as factory_flow
from engine.workflows import UPKEEP, WORKFLOWS, flow, rollout, support

Held = subprocess.Popen[bytes]


def backoff(policy: RetryPolicy) -> timedelta:
    """The longest Temporal waits between two tries of an activity under `policy` (its defaults where unset)."""
    initial = policy.initial_interval or timedelta(seconds=1)
    cap = policy.maximum_interval or initial * 100
    if policy.maximum_attempts == 1:
        return timedelta(0)
    if policy.maximum_attempts > 1:
        return min(initial * policy.backoff_coefficient ** (policy.maximum_attempts - 2), cap)
    return cap


# From a timer that fires (or a retry that is due) to the next activity starting on this worker: a workflow task, then
# an activity task, each handed over by the server.
DISPATCH = timedelta(seconds=30)
_WORLD = timedelta(seconds=factory_flow.WORLD_PAUSE)
LINGER = max(
    _WORLD * 2 ** (flow.WORLD_TRIES - 2),  # an agent session the world failed: its last retry's backoff
    _WORLD,  # a step the world failed waits this before it runs again
    backoff(flow.SHORT), backoff(flow.PATIENT),
    rollout.POLL, backoff(rollout.READ_RETRY),
    backoff(support.TAKE_RETRY),
) + DISPATCH

TURN_ENDS: frozenset[str] = frozenset(name for w in WORKFLOWS if w not in UPKEEP
                                      for name in getattr(sys.modules[w.__module__], "TURN_ENDS", ()))


@dataclass
class _Pass:
    awake: "Awake"
    key: str
    said: bool = False


_PASS: contextvars.ContextVar[_Pass | None] = contextvars.ContextVar("awake_pass", default=None)


@contextlib.contextmanager
def handing() -> Iterator[None]:
    """Held by the face that hands the worker a person's answer (or a resume), from before the run's workflow starts
    until the record shows the worker took it: by then the worker holds the machine (the record is written by its
    activity)."""
    process.wake_up()  # it may be in a dark wake (the wait held nothing): a person's answer may light the display
    held = process.keep_awake(os.getpid())  # looked up now, so a test stands in its own
    try:
        yield
    finally:
        process.stop(held)


def work(for_: timedelta) -> None:
    """Said by an upkeep activity: its run has work in flight for `for_` from now (until its next pass, which says it
    again or lets go). Outside an upkeep activity it does nothing (any other activity holds already)."""
    now = _PASS.get()
    if now is not None:
        now.said = True
        now.awake.until(now.key, for_)


class Awake(Interceptor):
    def __init__(self, linger: timedelta = LINGER,
                 hold: Callable[[int], Held | None] = process.keep_awake,
                 release: Callable[[Held | None], None] = process.stop,
                 clock: Callable[[], float] = time.time) -> None:
        self.linger, self._hold, self._release, self._clock = linger, hold, release, clock
        self.running: dict[str, int] = {}  # run -> its activities executing now
        self.deadline: dict[str, float] = {}  # run -> the wall-clock time it stays in flight to, between activities
        self.held: Held | None = None
        self.later: asyncio.TimerHandle | None = None
        self.upkeep = {w.__name__ for w in UPKEEP}

    def in_flight(self) -> set[str]:
        return set(self.running) | set(self.deadline)

    def begin(self, key: str) -> None:
        self.running[key] = self.running.get(key, 0) + 1
        self.settle()

    def end(self, key: str, turn_ends: bool) -> None:
        self.running[key] -= 1
        if not self.running[key]:
            del self.running[key]
        if turn_ends:
            self.deadline.pop(key, None)
            self.settle()
        elif key not in self.running:
            self.until(key, self.linger)

    def until(self, key: str, for_: timedelta) -> None:
        self.deadline[key] = max(self.deadline.get(key, 0.0), self._clock() + for_.total_seconds())
        self.settle()

    def drop(self, key: str) -> None:
        self.deadline.pop(key, None)
        self.settle()

    def settle(self) -> None:
        """Hold while some run is in flight, release when none is, and settle again at the next deadline. The
        deadlines are wall-clock: a sleep counts against them (the event loop's clock stops while the machine
        sleeps)."""
        now = self._clock()
        for key in [k for k, t in self.deadline.items() if t <= now]:
            del self.deadline[key]
        if self.later is not None:
            self.later.cancel()
            self.later = None
        if not self.in_flight():
            held, self.held = self.held, None
            if held is not None:
                self._release(held)
            return
        if self.held is None or self.held.poll() is not None:  # none yet, or it was killed from outside
            self.held = self._hold(os.getpid())  # it ends with this worker, however the worker ends
        if self.deadline:
            self.later = asyncio.get_running_loop().call_later(max(0.0, min(self.deadline.values()) - now),
                                                               self.settle)

    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        awake = self

        class Inbound(ActivityInboundInterceptor):
            async def execute_activity(self, input: ExecuteActivityInput) -> Any:
                info = activity.info()
                key = info.workflow_id or info.activity_id
                if info.workflow_type in awake.upkeep:  # periodic: it holds only a pass that says it is work
                    now = _Pass(awake, key)
                    token = _PASS.set(now)
                    try:
                        return await self.next.execute_activity(input)
                    finally:
                        _PASS.reset(token)
                        if not now.said:
                            awake.drop(key)
                awake.begin(key)
                try:
                    return await self.next.execute_activity(input)
                finally:
                    awake.end(key, info.activity_type in TURN_ENDS)

        return Inbound(next)
