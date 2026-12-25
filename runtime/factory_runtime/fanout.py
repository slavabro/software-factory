"""A fan-out of awaitables, at most a given number at once: the one place async code and workflows make one.

How many is always a setting of the caller's (engineering rules §6), never a number here; None runs every one that is
planned. Only asyncio's own primitives, so a workflow may use it: they run on the workflow's deterministic loop. A
gather of a fixed set of parts of one thing (`gather(errors(), events())`) is a join, not a fan-out, and needs none."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Iterable
from typing import TypeVar

T = TypeVar("T")


async def gather(n: int | None, awaitables: Iterable[Awaitable[T]]) -> list[T]:
    """Each awaitable's result, in their order, with at most `n` of them running at once (None: all). The first to
    raise is raised, as `asyncio.gather` does."""
    planned = list(awaitables)
    if n is None or n >= len(planned):
        return list(await asyncio.gather(*planned))
    gate = asyncio.Semaphore(n)

    async def one(a: Awaitable[T]) -> T:
        async with gate:
            return await a

    return list(await asyncio.gather(*(one(a) for a in planned)))
