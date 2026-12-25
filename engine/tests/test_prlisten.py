"""The streams on the pull requests runs wait on (engine/prlisten.py `serve`): each attach and each event is one read of
the pull request, a stream that ends after it attached attaches again while a run waits on it, one the forge never
lets attach is left to the poll and never tried again by itself, and on each poke the set follows the run log's.
Against a stand-in `gh event listen` whose every start plays the next of a script's sessions. Then the workflow that
holds them (engine/workflows/prlisten.py), with stand-in activities."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

from engine import attributes
from engine import prlisten
from engine.models import PrListenInput, PrListenResult
from factory_runtime.temporal.liveness import Liveness
from engine.settings import EngineSettings

A, B = "https://github.com/acme/app/pull/1", "https://github.com/acme/app/pull/2"
# Each start of the stand-in plays the url's next session: attach (the status line on stderr), then `events` event
# lines, then it ends with `code` (as a subscription that expired does), or, with `hold`, stays open until stopped.
LISTEN = """#!/usr/bin/env python3
import json, os, sys, time
url = sys.argv[sys.argv.index("--resource") + 1]
script = json.load(open(os.environ["STANDIN_LISTEN"]))
count = os.environ["STANDIN_LISTEN"] + "." + url.rsplit("/", 1)[1]
n = int(open(count).read()) if os.path.exists(count) else 0
open(count, "w").write(str(n + 1))
sessions = script[url]
s = sessions[min(n, len(sessions) - 1)]
if s.get("attach", True):
    print("Listening for events.", file=sys.stderr, flush=True)
    print("Changes made before this point are not reported; read the current state now.", file=sys.stderr, flush=True)
else:
    print(s.get("says", "HTTP 422: subscription limit reached"), file=sys.stderr, flush=True)
for i in range(s.get("events", 0)):
    print(json.dumps({"type": "com.github.pull_request.check_suite.status.changed.v1",
                      "data": {"conclusion": "success", "api_url": "u"}}), flush=True)
if s.get("hold"):
    time.sleep(3600)
sys.exit(s.get("code", 0 if s.get("attach", True) else 1))
"""


class Serve(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.gh = self.base / "gh"
        self.gh.write_text(LISTEN)
        self.gh.chmod(self.gh.stat().st_mode | stat.S_IEXEC)
        self.script = self.base / "script.json"
        os.environ["STANDIN_LISTEN"] = str(self.script)
        self.addCleanup(os.environ.pop, "STANDIN_LISTEN", None)
        self.reads: list[str] = []
        self.waiting = {A}

    def plays(self, **sessions: list[dict]) -> None:
        self.script.write_text(json.dumps({A if k == "a" else B: v for k, v in sessions.items()}))

    def argv(self, url: str) -> list[str] | None:
        return [sys.executable, str(self.gh), "event", "listen", "--resource", url, "--follow"]

    async def read(self, url: str) -> None:
        self.reads.append(url)

    async def wanted(self) -> set[str]:
        return set(self.waiting)

    async def serve(self, urls: set[str], argv=None) -> prlisten.Served:  # noqa: ANN001
        return await asyncio.wait_for(prlisten.serve(urls, argv or self.argv, self.read, self.wanted), timeout=30)

    async def reads_of(self, url: str, n: int) -> None:
        for _ in range(200):
            if self.reads.count(url) >= n:
                return
            await asyncio.sleep(0.05)
        self.fail(f"{url} was read {self.reads.count(url)} times, never {n}")

    async def test_each_attach_and_each_event_is_one_read_and_an_expired_stream_attaches_again(self):
        # attached, two events, expired; attached again (one event), expired, and by then no run waits on it
        self.plays(a=[{"events": 2}, {"events": 1}])
        reads = self.reads

        async def wanted() -> set[str]:
            return {A} if len(reads) < 5 else set()
        served = await asyncio.wait_for(prlisten.serve({A}, self.argv, self.read, wanted), timeout=30)
        self.assertEqual((served.attached[A], served.heard[A]), (2, 3))
        self.assertEqual(self.reads, [A] * 5)  # an attach is a read (nothing before it is replayed), so is an event

    async def test_a_stream_the_forge_refuses_is_said_left_to_the_poll_and_not_tried_again(self):
        self.plays(a=[{"attach": False, "says": "HTTP 422: subscription limit reached"}])
        served = await self.serve({A})
        self.assertEqual(served.refused[A], "HTTP 422: subscription limit reached")
        self.assertEqual(self.reads, [])  # no stream is left: it returns
        self.assertEqual((self.base / "script.json.1").read_text(), "1")  # one try: no timer tries it again

    async def test_a_forge_with_no_stream_has_none(self):
        served = await self.serve({A}, argv=lambda url: None)
        self.assertEqual((served.refused[A], self.reads), ("its forge has no event stream", []))

    async def test_a_poke_starts_the_streams_runs_now_wait_on_and_stops_the_others(self):
        self.plays(a=[{"hold": True}], b=[{"hold": True}])
        asked = []

        async def wanted() -> set[str]:
            asked.append(set(self.waiting))
            return set(self.waiting)
        poked = asyncio.Event()
        task = asyncio.ensure_future(prlisten.serve({A}, self.argv, self.read, wanted, poked))
        await self.reads_of(A, 1)
        self.waiting = {A, B}
        poked.set()  # a step began waiting on B
        await self.reads_of(B, 1)  # its stream attached: read once
        self.waiting = {A}
        poked.set()  # B's step went on
        for _ in range(200):
            if {A} in asked:
                break
            await asyncio.sleep(0.05)
        self.waiting = set()
        poked.set()  # A's too: no stream is left, and it returns
        served = await asyncio.wait_for(task, timeout=30)
        self.assertEqual(served.stopped, [B, A])  # each when its run stopped waiting, not before
        self.assertEqual(self.reads, [A, B])

    async def test_streams_past_the_machines_count_are_left_to_the_poll_until_one_ends(self):
        self.plays(a=[{"hold": True}], b=[{"hold": True}])
        self.waiting = {A, B}
        poked = asyncio.Event()
        task = asyncio.ensure_future(prlisten.serve({A, B}, self.argv, self.read, self.wanted, poked, at_once=1))
        await self.reads_of(A, 1)
        self.assertEqual(self.reads, [A])  # one stream at once: B is not started
        self.assertFalse((self.base / "script.json.2").exists())
        self.waiting = {B}
        poked.set()  # A's step went on: its stream stops, and B's takes its place
        await self.reads_of(B, 1)
        self.waiting = set()
        poked.set()
        served = await asyncio.wait_for(task, timeout=30)
        self.assertEqual(served.polled, [B])  # said: left to the poll while the streams were full
        self.assertEqual(served.stopped, [A, B])

    async def test_cancelled_it_stops_every_stream(self):
        self.plays(a=[{"hold": True}])
        task = asyncio.ensure_future(prlisten.serve({A}, self.argv, self.read, self.wanted))
        await self.reads_of(A, 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task


class Listener(unittest.IsolatedAsyncioTestCase):
    """PrListen, `pr-listen/<project>` (engine/workflows/prlisten.py), on a time-skipping server with stand-in
    activities: each `look` pokes its running streams, which follow the run log's set themselves; an empty set ends
    it; a set the forge refused waits for the set to change, whatever the clock does; streams no worker's poke reaches
    are started again on a new set. It is upkeep: no awake hold, and it moves at a deploy."""

    async def asyncSetUp(self):
        from factory_runtime.testing import time_skipping_env

        self.env = await time_skipping_env(search_attributes=attributes.KEYS)
        self.addAsyncCleanup(self.env.shutdown)
        self.waiting: list[str] = [A]
        self.served: list[list[str]] = []
        self.pokes = 0
        self.reaches = True  # whether a poke reaches the running streams (they run in this worker)
        self.ends = asyncio.Event()  # set: the running stream activity ends by itself with `self.result`
        self.result: PrListenResult | None = None

    async def start(self):
        import uuid
        from datetime import timedelta

        from temporalio import activity
        from temporalio.worker import Worker

        from engine.workflows.prlisten import PrListen

        @activity.defn(name="pr_wanted")
        async def pr_wanted(project: str) -> list[str]:
            return sorted(self.waiting)

        @activity.defn(name="pr_listen")
        async def pr_listen(inp: PrListenInput) -> PrListenResult:
            self.served.append(list(inp.urls))
            while not self.ends.is_set():
                activity.heartbeat()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(asyncio.shield(self.ends.wait()), timeout=0.1)
            self.ends.clear()
            return self.result or PrListenResult()

        @activity.defn(name="pr_poke")
        async def pr_poke(project: str) -> bool:
            self.pokes += 1
            if self.reaches and not self.waiting:
                self.ends.set()  # the streams read the set: none is wanted, so none is left
            return self.reaches

        queue = f"listen-{uuid.uuid4().hex[:6]}"
        worker = Worker(self.env.client, task_queue=queue,
                        interceptors=[Liveness.of(EngineSettings())],  # as engine/worker.py
                        workflows=[PrListen],
                        activities=[pr_wanted, pr_listen, pr_poke],
                        max_heartbeat_throttle_interval=timedelta(milliseconds=50),
                        default_heartbeat_throttle_interval=timedelta(milliseconds=50))
        await worker.__aenter__()
        self.addAsyncCleanup(worker.__aexit__, None, None, None)
        return await self.env.client.start_workflow(PrListen.run, "acme/app", id=f"pr-listen/acme-app-{queue}",
                                                    task_queue=queue)

    async def until(self, true, what: str) -> None:  # noqa: ANN001
        with self.env.auto_time_skipping_disabled():
            for _ in range(200):
                if true():
                    return
                await asyncio.sleep(0.05)
        self.fail(f"never: {what} (served {self.served}, poked {self.pokes})")

    async def test_a_look_pokes_the_running_streams_which_follow_the_set_themselves(self):
        from engine.workflows.prlisten import PrListen

        handle = await self.start()
        await self.until(lambda: self.served, "it serves")
        self.waiting = [A, B]
        await handle.signal(PrListen.look)  # a step began waiting on another pull request
        await self.until(lambda: self.pokes == 1, "it pokes")
        self.assertEqual(self.served, [[A]])  # nothing restarted: the streams started B's themselves

    async def test_once_no_run_waits_on_a_pull_request_it_ends(self):
        from engine.workflows.prlisten import PrListen

        handle = await self.start()
        await self.until(lambda: self.served, "it serves")
        self.waiting = []
        await handle.signal(PrListen.look)
        await asyncio.wait_for(handle.result(), timeout=30)  # by state: the set is empty
        self.assertEqual(self.served, [[A]])

    async def test_streams_no_poke_reaches_are_started_again_on_a_new_set(self):
        from engine.workflows.prlisten import PrListen

        handle = await self.start()
        await self.until(lambda: self.served, "it serves")
        self.reaches = False  # they run in a worker that is gone, say
        await handle.signal(PrListen.look)  # the same set: left as it is
        await self.until(lambda: self.pokes == 1, "it pokes")
        self.waiting = [A, B]
        await handle.signal(PrListen.look)
        await self.until(lambda: len(self.served) == 2, "it serves the new set")
        self.assertEqual(self.served, [[A], [A, B]])

    async def test_a_set_the_forge_refused_waits_for_the_set_to_change_never_for_the_clock(self):
        from datetime import timedelta

        from engine.workflows.prlisten import PrListen

        handle = await self.start()
        await self.until(lambda: self.served, "it serves")
        self.result = PrListenResult(refused={A: "HTTP 422: subscription limit reached"})
        self.ends.set()
        await self.env.sleep(timedelta(days=3).total_seconds())  # no timer tries it again
        self.assertEqual(self.served, [[A]])
        self.assertEqual((await handle.query(PrListen.status))["refused"], {A: "HTTP 422: subscription limit reached"})
        self.waiting = [A, B]
        await handle.signal(PrListen.look)
        await self.until(lambda: len(self.served) == 2, "it serves the new set")
        self.assertEqual(self.served[-1], [A, B])

    async def test_at_a_deploy_it_moves_and_serves_on(self):
        from engine.workflows.prlisten import PrListen

        handle = await self.start()
        await self.until(lambda: self.served, "it serves")
        await handle.signal(PrListen.move)
        await self.until(lambda: len(self.served) == 2, "it serves on the new build")  # each attach reads again
        self.assertEqual(self.served, [[A], [A]])

    def test_it_is_upkeep_holding_no_awake_hold(self):
        from engine import awake
        from engine.workflows import MOVES, UPKEEP
        from engine.workflows.prlisten import PrListen

        self.assertIn(PrListen, UPKEEP)
        self.assertIn(PrListen, MOVES)
        self.assertNotIn("PrListen", awake.TURN_ENDED)  # no activity of it puts anything in flight
