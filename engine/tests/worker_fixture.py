"""A test's worker made the engine's current build, and serving: what every face's wait on a run's record
(recorded.confirmed) asks first, so a test that acts right after its worker starts reads what it acted on."""

from __future__ import annotations

import asyncio
import unittest

from temporalio.client import Client

from engine.settings import EngineSettings


async def current(case: unittest.TestCase, client: Client, settings: EngineSettings, build: str) -> None:
    """Route new runs to `build` (the version exists once its worker has polled), then wait until the server lists a
    worker polling the queue."""
    from engine import recorded
    from engine.cli import COMMANDS, parser

    args = parser().parse_args(["set-current", "--build-id", build])
    for _ in range(50):
        try:
            await COMMANDS["set-current"](client, settings, args)
            break
        except Exception:  # noqa: BLE001
            await asyncio.sleep(0.2)
    else:
        case.fail("the worker's build never became current")
    for _ in range(50):
        if await recorded.serving(client):
            return
        await asyncio.sleep(0.2)
    case.fail("no worker polls the engine's queue")
