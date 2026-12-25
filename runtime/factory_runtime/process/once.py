"""Once for each cause: the one rule for running a workflow's activity again, with no count of tries.

Temporal tries each activity once (STEP_RETRY, a decision's `_ONCE`). When it fails, the workflow that awaited it
runs it again at once, while each failure has a cause this call has not seen. The same cause twice takes the caller's
failed path. A cause is the error's class and its first line with what varies masked (numbers, hex ids), so a lock
that waited 5012 ms and one that waited 31 ms are one cause. The causes live in the call's own frame: replay rebuilds
them from the history, so nothing is stored.

Not run again: a failure the activity marks final (`non_retryable`), and a cancel. A history recorded before the
rule (`PATCH`) replays as it ran.
"""

from __future__ import annotations

import re
from typing import Awaitable, Callable, TypeVar

from temporalio import workflow
from temporalio.exceptions import ActivityError, ApplicationError, FailureError, is_cancelled_exception

PATCH = "once-per-cause"

T = TypeVar("T")

_VARYING = re.compile(r"0x[0-9a-fA-F]+|\b[0-9a-fA-F]*\d[0-9a-fA-F]*\b")  # a number, or an id with a digit in it


def cause_of(error: BaseException) -> str:
    """The cause of an activity's failure: its class and its first line, what varies masked."""
    inner = error.cause if isinstance(error, ActivityError) and error.cause is not None else error
    kind = inner.type if isinstance(inner, ApplicationError) and inner.type else type(inner).__name__
    text = inner.message if isinstance(inner, FailureError) else str(inner)
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return f"{kind}: {_VARYING.sub('#', first)}"


def final(error: BaseException) -> bool:
    """A failure no rerun can change: the activity said so, or the call was cancelled."""
    inner = error.cause if isinstance(error, ActivityError) and error.cause is not None else error
    return is_cancelled_exception(error) or (isinstance(inner, ApplicationError) and inner.non_retryable)


async def once_per_cause(start: Callable[[], Awaitable[T]]) -> T:
    """Await `start()` (it schedules the activity); on an activity's failure with a new cause, start it again."""
    seen: set[str] = set()
    while True:
        try:
            return await start()
        except ActivityError as error:
            cause = cause_of(error)
            if final(error) or cause in seen or not workflow.patched(PATCH):
                raise
            seen.add(cause)
            workflow.logger.warning("an activity failed (%s): running it again, once for this cause", cause)
