"""The pull requests a run waits on, heard as they change (docs/designs/merge-gate.md, "Heard, not polled").

A step that waits names what its wait is about (its result's `about`, a pull request's url; runlog.Wait.about). While
any open run of a project waits on a pull request its forge can stream (Forge.listen: on GitHub, `gh event listen`),
the engine holds one stream on it: one upkeep workflow per project (`pr-listen/<project>`, workflows/prlisten.py),
whose one activity holds a stream for each such pull request (`serve`). The set is the run log's, never a timer's:
a step that begins or stops waiting sends `look` (`look`, from flow_exec and a stopped run), and the workflow reads
the set again; empty, it ends.

A stream says on stderr each time it attaches; nothing before that is replayed, so each attach is read as a fresh
look at the pull request, and so is each event, which may come twice: a read (sfactory/events.py `read_pr`) gives
the events the event reader's poll would give for it, under the same ids, sent through `emit`, so the steps waiting
on them wake within seconds and a word heard twice, or heard and polled, starts nothing twice. A stream that ends
after it attached (its subscription expired, the connection was lost) attaches again while a run still waits on it.
One that never attached (the forge's own refusal: its limit on subscriptions, no access) is said and left to the
poll, the net, until the set changes; so is one past the machine's count of streams (`[at_once] streams`), until a
stream ends. A forge with no stream has none: the poll is all it has."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

# source: `gh event listen --help`: "A status message is printed each time the event stream is attached"; it reads
# "Listening for events."
ATTACHED = "Listening for events"


async def safely(read: Callable[[str], Awaitable[None]], url: str) -> None:
    """A read that fails is said; the stream goes on, and the next attach or event reads again (the poll too)."""
    try:
        await read(url)
    except Exception as e:  # noqa: BLE001 — the forge's or the engine's: one read, never the stream
        log.warning(f"{url}: the read after its event failed ({str(e)[:300]})")


WORKFLOW = "PrListen"  # workflows/prlisten.py


def workflow_id(project: str) -> str:
    from engine.factory import identity

    return f"pr-listen/{identity.slug(project)}"


async def look(client: Any, project: str) -> None:
    """A step of the project began or stopped waiting on a pull request: its listener reads the set again, started
    when it has none (signal-with-start: a second look while it runs is only a signal)."""
    from engine.settings import TASK_QUEUE

    await client.start_workflow(WORKFLOW, project, id=workflow_id(project), task_queue=TASK_QUEUE, start_signal="look")


@dataclass
class Served:
    """What `serve` did, for its caller and a test: each url's attaches and events heard, and why one stopped."""
    attached: dict[str, int] = field(default_factory=dict)
    heard: dict[str, int] = field(default_factory=dict)
    refused: dict[str, str] = field(default_factory=dict)  # url → what the forge said when it never attached
    stopped: list[str] = field(default_factory=list)  # the urls it stopped once no run waited on them
    polled: list[str] = field(default_factory=list)  # urls left to the poll a while: the machine's streams were full


POKES: dict[str, asyncio.Event] = {}  # project → the poke of the `serve` running for it in this worker (`poke`)
STREAMS: set[str] = set()  # the urls streamed in this worker now, over every project's `serve`: what `at_once` counts


def poke(project: str) -> bool:
    """Tell the project's running streams to reconcile with what runs wait on now; False when none runs in this
    worker (its workflow then starts them again)."""
    if (ev := POKES.get(project)) is None:
        return False
    ev.set()
    return True


async def serve(urls: set[str], argv_of: Callable[[str], list[str] | None], read: Callable[[str], Awaitable[None]],
                wanted: Callable[[], Awaitable[set[str]]], poked: asyncio.Event | None = None,
                at_once: int | None = None) -> Served:
    """A stream on each pull request runs wait on, starting with `urls`: `read(url)` on each attach and each event. On
    each `poked`, and after any stream ends, it reconciles with `wanted()` (what runs wait on now): it starts the
    missing streams and stops the unwanted ones; one the forge refused is not started again until the set it was
    refused in changed. `at_once` (the machine's at_once.streams, over every project's streams in this worker; None:
    every one): past it, a pull request is left to the poll until a stream ends. Returns once no stream is left.
    Cancelled, it stops every stream."""
    served = Served()
    running: dict[str, asyncio.Future[None]] = {}
    refused_in: dict[str, frozenset[str]] = {}  # url → the set it was refused in
    changed = asyncio.Event()  # a stream ended: reconcile

    async def one(url: str) -> None:
        STREAMS.add(url)
        try:
            while True:
                argv = argv_of(url)
                if argv is None:
                    served.refused[url] = "its forge has no event stream"
                    return
                if not await stream(url, argv) or url not in await wanted():
                    return  # never attached (the forge's word, said), or no run waits on it: it ends
        finally:
            STREAMS.discard(url)
            changed.set()

    async def stream(url: str, argv: list[str]) -> bool:
        proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        attached, said = False, []
        try:
            async def errors() -> None:
                nonlocal attached
                assert proc.stderr is not None
                async for line in proc.stderr:
                    text = line.decode(errors="replace").strip()
                    if ATTACHED in text:
                        attached = True
                        served.attached[url] = served.attached.get(url, 0) + 1
                        await safely(read, url)  # nothing before an attach is replayed: read what stands now
                    elif text:
                        said.append(text)

            async def events() -> None:
                assert proc.stdout is not None
                async for line in proc.stdout:
                    if line.strip():
                        served.heard[url] = served.heard.get(url, 0) + 1
                        await safely(read, url)  # an event is a reason to read, never the state itself

            await asyncio.gather(errors(), events())
            await proc.wait()
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
        if not attached:
            served.refused[url] = "; ".join(said)[-500:] or f"it ended with {proc.returncode} before it attached"
            log.warning(f"{url}: no event stream ({served.refused[url]}); the poll hears it")
        return attached

    def reconcile(now: set[str]) -> None:
        for url in sorted(set(running) - now):
            running.pop(url).cancel()
            STREAMS.discard(url)
            served.stopped.append(url)
        for url in sorted(now - set(running) - set(refused_in)):  # refused in this very set: left to the poll
            if at_once is not None and len(STREAMS | set(running)) >= at_once:  # full: the poll hears it until one ends
                if url not in served.polled:
                    served.polled.append(url)
                    log.info(f"{url}: {at_once} streams at once already; the poll hears it")
                continue
            served.refused.pop(url, None)
            running[url] = asyncio.ensure_future(one(url))

    poke_ = poked or asyncio.Event()
    reconcile(set(urls))
    try:
        while running:
            waiting = [asyncio.ensure_future(poke_.wait()), asyncio.ensure_future(changed.wait())]
            try:
                await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for w in waiting:
                    w.cancel()
            poke_.clear()  # woken: what comes while it reconciles wakes the next turn
            changed.clear()
            now = await wanted()
            for url in [u for u, among in refused_in.items() if among != frozenset(now)]:
                refused_in.pop(url)  # what runs wait on changed since: it may be tried again
            for url, task in list(running.items()):  # the ones that ended by themselves
                if task.done():
                    running.pop(url)
                    if url in served.refused:
                        refused_in[url] = frozenset(now)  # refused in this set: the poll hears it until it changes
            reconcile(now)
    finally:
        for task in running.values():
            task.cancel()
        if running:
            await asyncio.wait(running.values())  # each was cancelled: until each has ended
    return served
