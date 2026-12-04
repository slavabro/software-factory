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
import signal
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

from temporalio.testing import WorkflowEnvironment

from factory_runtime.temporal.converter import data_converter

SERVER_NAME = re.compile(r"temporal-(?:test-server-)?sdk-[a-z]+-[0-9][0-9A-Za-z.\-]*(?:\.exe)?")
REAPERS = {"launchd", "systemd", "init"}  # where an orphan is re-parented: its test run is gone
STOP_WAIT = 5.0  # seconds a server has to exit on SIGTERM before SIGKILL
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


def _proc_start(pid: int) -> str | None:
    """Linux: the start time in clock ticks since boot (/proc/<pid>/stat, field 22), fixed for the process's life.
    `ps` lstart can't be the identity there: procps-ng derives it from the current uptime, so two reads of one
    process can differ by a second."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    fields = stat.rsplit(")", 1)[-1].split()  # after the command, which may hold spaces and parentheses
    return f"tick {fields[19]}" if len(fields) > 19 else None


def processes() -> dict[int, Proc]:
    """Every live process, by pid; a zombie (already dead, waiting to be reaped) is not one. `lstart` is five
    words, so each line is split into exactly nine fields."""
    out = subprocess.run(["ps", "-A", "-ww", "-o", "pid=", "-o", "ppid=", "-o", "uid=", "-o", "stat=", "-o",
                          "lstart=", "-o", "command="], capture_output=True, text=True, check=True,
                         env={**os.environ, "LC_ALL": "C"}).stdout
    linux = Path("/proc/self/stat").exists()
    found = {}
    for line in out.splitlines():
        parts = line.split(None, 9)
        if len(parts) < 10 or not parts[0].isdigit() or parts[3].startswith("Z"):
            continue
        pid, ppid, uid, since = int(parts[0]), int(parts[1]), int(parts[2]), " ".join(parts[4:9])
        started = (_proc_start(pid) if linux else None) or since
        found[pid] = Proc(pid, ppid, uid, started, parts[9], since)
    return found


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


def stop(p: Proc) -> bool:
    """SIGTERM, up to STOP_WAIT seconds, then SIGKILL; only while the pid is still the same process."""
    for sig, wait in ((signal.SIGTERM, STOP_WAIT), (signal.SIGKILL, 2.0)):
        if _gone(p.pid, p.started):
            return True
        try:
            os.kill(p.pid, sig)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if _gone(p.pid, p.started):
                return True
            time.sleep(0.2)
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


async def local_env(**kwargs: Any) -> WorkflowEnvironment:
    """`WorkflowEnvironment.start_local(**kwargs)`, guarded; the shared data converter unless one is passed."""
    kwargs.setdefault("data_converter", data_converter())
    return await guarded(lambda: WorkflowEnvironment.start_local(**kwargs))


async def time_skipping_env(**kwargs: Any) -> WorkflowEnvironment:
    """`WorkflowEnvironment.start_time_skipping(**kwargs)`, guarded; the shared data converter unless one is passed."""
    kwargs.setdefault("data_converter", data_converter())
    return await guarded(lambda: WorkflowEnvironment.start_time_skipping(**kwargs))
