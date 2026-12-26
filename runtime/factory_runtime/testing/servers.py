"""Temporal test servers that never outlive their test run.

The SDK's test servers (`WorkflowEnvironment.start_local`, `start_time_skipping`) are child processes of the test
run. A run that ends normally shuts them down; a run killed midway (a timeout, a closed agent session, `kill -9`)
can't, and macOS never stops a child when its parent dies, so the server runs on for weeks. Three layers, each
catching what the one before can miss:

1. **Watched.** `local_env` and `time_skipping_env` start the server as the SDK does, then a small watcher (its own
   session, so it outlives a killed process group) stops the server the moment its test run is gone.
2. **Recorded.** Each server is recorded with its test run (pid and start time, since pids are reused) under
   `records_dir()`; the first server a test run starts sweeps first, stopping every server whose run is gone.
3. **Swept from outside.** `sweep()` is also what a long-running host calls on a timer (the factory engine does,
   every 10 minutes), so a machine where no test runs for a while is cleaned too, and what it stopped is said.

A server is a **leftover**, and only then stopped, when it is an SDK-downloaded test server binary
(`temporal-sdk-<lang>-<version>`, `temporal-test-server-sdk-<lang>-<version>`), owned by this user, and either its
recorded test run is gone, or it is unrecorded and its parent is gone (re-parented to pid 1, or to launchd, systemd
or init). A server whose test run is alive is never touched, nor any other `temporal` (a `temporal server start-dev`
someone runs by hand is not an SDK download), nor another user's process.

Standard library only (plus the SDK for the environments), on macOS and Linux (`ps -A -ww -o …`).
"""

from __future__ import annotations

import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

from factory_runtime import host

from temporalio.api.enums.v1 import IndexedValueType
from temporalio.api.operatorservice.v1 import AddSearchAttributesRequest
from temporalio.common import SearchAttributeKey
from temporalio.testing import WorkflowEnvironment

from factory_runtime.temporal.converter import data_converter
from factory_runtime.temporal.settings import TemporalSettings

SERVER_NAME = re.compile(r"temporal-(?:test-server-)?sdk-[a-z]+-[0-9][0-9A-Za-z.\-]*(?:\.exe)?")
REAPERS = {"launchd", "systemd", "init"}  # where an orphan is re-parented: its test run is gone
# how long a server may take to start: the one liveness bound (TemporalSettings.heartbeat_timeout_seconds), since the
# SDK's 5 s fails on a busy machine. The SDK's start spawns the server and only polls its port until this ends (its one
# start failure is "ephemeral server at <addr> did not start within <wait>", sdk-core's ephemeral_server), so neither
# readiness nor the process exiting can end the wait sooner: the bound turns a server that never answers into a failure
START_WAIT = timedelta(seconds=TemporalSettings.heartbeat_timeout_seconds)
WATCH = """
owner=$1 server=$2
while kill -0 "$owner" 2>/dev/null && kill -0 "$server" 2>/dev/null; do sleep 1; done
kill -0 "$server" 2>/dev/null || exit 0
kill -TERM "$server" 2>/dev/null
i=0; while [ $i -lt 5 ] && kill -0 "$server" 2>/dev/null; do sleep 1; i=$((i+1)); done
kill -KILL "$server" 2>/dev/null
exit 0
"""


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    uid: int
    started: str  # with the pid, the process's identity (pids are reused): see `processes`
    command: str
    since: str = ""  # when it started, in words (`ps` lstart)

    @property
    def name(self) -> str:
        return Path(self.command.split(" ", 1)[0]).name

    @property
    def is_server(self) -> bool:
        return SERVER_NAME.fullmatch(self.name) is not None

    @property
    def kind(self) -> str:
        return "Temporal time-skipping test server" if "test-server" in self.name else "Temporal dev server"


@dataclass(frozen=True)
class Record:
    server_pid: int
    server_started: str
    owner_pid: int
    owner_started: str


@dataclass(frozen=True)
class Stopped:
    pid: int
    kind: str
    started: str
    why: str

    def __str__(self) -> str:
        return f"{self.kind} (pid {self.pid}, running since {self.started}): {self.why}"


def records_dir() -> Path:
    """Where each server's record is kept: per user, shared by every repo's tests and the engine."""
    base = os.environ.get("XDG_STATE_HOME") or "~/.local/state"
    return Path(base).expanduser() / "factory-runtime" / "test-servers"


def processes() -> dict[int, Proc]:
    """Every live process, by pid; a zombie (already dead, waiting to be reaped) is not one. Read through the OS
    (`host.process_table`), never by running `ps`, so it works inside an agent's sandbox."""
    return {pid: Proc(pid, p.ppid, p.uid, p.start, p.command,
                      time.strftime("%a %b %e %H:%M:%S %Y", time.localtime(p.epoch)))
            for pid, p in host.process_table().items() if not p.zombie}


def leftovers(procs: dict[int, Proc], records: Iterable[Record], uid: int) -> tuple[list[tuple[Proc, str]], list[Record]]:
    """(the servers to stop, each with why; the records to delete). Pure, so every rule is tested on its own."""
    stop: list[tuple[Proc, str]] = []
    stale: list[Record] = []
    recorded: set[int] = set()
    for r in records:
        server = procs.get(r.server_pid)
        if server is None or server.started != r.server_started or server.uid != uid:
            stale.append(r)  # the server ended (or its pid is someone else's now)
            continue
        recorded.add(server.pid)
        owner = procs.get(r.owner_pid)
        if owner is not None and owner.started == r.owner_started:
            continue  # its test run is alive: never touched
        stop.append((server, "its test run had ended"))
        stale.append(r)
    for p in procs.values():
        if p.pid in recorded or p.uid != uid or not p.is_server:
            continue
        parent = procs.get(p.ppid)
        if p.ppid == 1 or parent is None or parent.name in REAPERS:
            stop.append((p, "its test run had ended (left without a record)"))
    return stop, stale


def read_records(where: Path | None = None) -> list[tuple[Path, Record]]:
    where = where or records_dir()
    out = []
    for path in sorted(where.glob("*.json")) if where.is_dir() else []:
        try:
            out.append((path, Record(**json.loads(path.read_text()))))
        except (OSError, ValueError, TypeError):
            path.unlink(missing_ok=True)  # a torn write: the orphan rule still covers its server
    return out


def _gone(pid: int, started: str) -> bool:
    p = processes().get(pid)
    return p is None or p.started != started


def _exits(p: Proc, within: float) -> bool:
    """Whether `p` is gone, once the OS says it exited (a pidfd on Linux, kqueue's exit note on macOS and the BSDs) or
    `within` seconds pass first; never a look on a timer."""
    if _gone(p.pid, p.started):
        return True
    try:
        if sys.platform == "linux":
            fd = os.pidfd_open(p.pid)
            try:
                exited = bool(select.select([fd], [], [], within)[0])
            finally:
                os.close(fd)
        else:
            kq = select.kqueue()
            try:
                exited = bool(kq.control([select.kevent(
                    p.pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                    fflags=select.KQ_NOTE_EXIT)], 1, within))
            finally:
                kq.close()
    except ProcessLookupError:  # it exited between the look and the watch
        return True
    return exited or _gone(p.pid, p.started)  # exited: gone, even before whoever reaps it has


def stop(p: Proc) -> bool:
    """SIGTERM, then SIGKILL if it has not exited within the liveness bound; only while the pid is still the same
    process. Each wait ends when the OS says it exited (`_exits`); the bound turns a process that never does (one stuck
    in the kernel, which even SIGKILL waits for) into a failure."""
    bound = TemporalSettings.heartbeat_timeout_seconds
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if _gone(p.pid, p.started):
            return True
        try:
            os.kill(p.pid, sig)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        if _exits(p, bound):
            return True
    return _gone(p.pid, p.started)


def sweep(where: Path | None = None) -> tuple[list[Stopped], list[str]]:
    """Stop every leftover test server of this user; (what was stopped, what could not be, in words)."""
    where = where or records_dir()
    recs = read_records(where)
    to_stop, stale = leftovers(processes(), [r for _, r in recs], os.getuid())
    for path, r in recs:
        if r in stale:
            path.unlink(missing_ok=True)
    stopped, failed = [], []
    for p, why in to_stop:
        if stop(p):
            stopped.append(Stopped(p.pid, p.kind, p.since or p.started, why))
        else:
            failed.append(f"{p.kind} (pid {p.pid}): did not stop")
    return stopped, failed


def guard(server: Proc, owner: Proc, where: Path | None = None, watch: bool = True) -> None:
    """Record `server` as `owner`'s and (unless `watch` is False) start its watcher."""
    where = where or records_dir()
    where.mkdir(parents=True, exist_ok=True)
    record = Record(server.pid, server.started, owner.pid, owner.started)
    tmp = where / f".{server.pid}.json.tmp"
    tmp.write_text(json.dumps(asdict(record)))
    tmp.replace(where / f"{server.pid}.json")
    if watch:
        subprocess.Popen(["/bin/sh", "-c", WATCH, "watch", str(owner.pid), str(server.pid)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)


def _my_servers() -> dict[int, Proc]:
    me = os.getpid()
    return {p.pid: p for p in processes().values() if p.ppid == me and p.is_server}


_swept = False


async def guarded(start: Callable[[], Awaitable[WorkflowEnvironment]]) -> WorkflowEnvironment:
    """Start a test server with `start`, sweeping leftovers first (once per test run), then guard what it started."""
    global _swept
    if not _swept:
        _swept = True
        sweep()
    before = set(_my_servers())
    env = await start()
    owner = processes()[os.getpid()]
    mine = [s for pid, s in _my_servers().items() if pid not in before]
    for server in mine:
        guard(server, owner)
    shutdown = env.shutdown

    async def shutdown_and_forget() -> None:  # a server shut down normally leaves no record behind
        try:
            await shutdown()
        finally:
            for server in mine:
                (records_dir() / f"{server.pid}.json").unlink(missing_ok=True)

    env.shutdown = shutdown_and_forget  # type: ignore[method-assign]
    return env


def _binaries() -> str:
    from factory_runtime.testing import binaries  # here, so `python -m factory_runtime.testing.binaries` imports it once

    where = binaries.directory()
    where.mkdir(parents=True, exist_ok=True)  # the SDK downloads into a folder it is given but never makes it: a fresh machine has none
    return str(where)


async def local_env(**kwargs: Any) -> WorkflowEnvironment:
    """`WorkflowEnvironment.start_local(**kwargs)`, guarded; the shared data converter and START_WAIT unless others
    are passed."""
    kwargs.setdefault("data_converter", data_converter())
    kwargs.setdefault("download_dest_dir", _binaries())  # one folder per user: the SDK downloads only what is missing
    kwargs.setdefault("dev_server_startup_timeout", START_WAIT)
    return await guarded(lambda: WorkflowEnvironment.start_local(**kwargs))


async def time_skipping_env(search_attributes: Iterable[SearchAttributeKey[Any]] = (),
                            **kwargs: Any) -> WorkflowEnvironment:
    """`WorkflowEnvironment.start_time_skipping(**kwargs)`, guarded; the shared data converter and START_WAIT unless
    others are passed. `search_attributes` are registered on it, as `local_env` takes them: a workflow that sets one
    the server doesn't know fails its task."""
    kwargs.setdefault("data_converter", data_converter())
    kwargs.setdefault("download_dest_dir", _binaries())
    kwargs.setdefault("test_server_startup_timeout", START_WAIT)
    env = await guarded(lambda: WorkflowEnvironment.start_time_skipping(**kwargs))
    if keys := {k.name: IndexedValueType.ValueType(k.indexed_value_type) for k in search_attributes}:  # the API's enum
        await env.client.operator_service.add_search_attributes(
            AddSearchAttributesRequest(namespace=env.client.namespace, search_attributes=keys))
    return env
