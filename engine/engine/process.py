"""Supervising the processes a run starts (the agent CLI, the repo's setup): each in its own process group, recorded
in a pidfile with its start time so a reused pid is never mistaken for it, one at a time per worktree (a lock), and
killed as a group (docs/designs/engine.md, section 3).

Everything here blocks; activities call it through `asyncio.to_thread` so the worker's event loop never stalls.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO

from factory_runtime import host

from engine.factory import hostos, runner

STATE_DIR = Path(runner.RUN_DIR)  # inside a worktree; git-excluded by the runner
PIDFILE = STATE_DIR / "agent.pid"
LOCKFILE = STATE_DIR / "agent.lock"


def started_at(pid: int) -> str | None:
    """The process's identity (its start, fixed for its life: `host.process_start`), or None when no such process is
    running."""
    return host.process_start(pid)


def members(pgid: int) -> list[int]:
    """The group's live processes. One that has exited and waits to be reaped runs nothing: not a member."""
    return [p.pid for p in host.process_table().values() if p.pgid == pgid and not p.zombie]


def group_alive(pgid: int) -> bool:
    return bool(members(pgid))


def _until_gone(pgid: int, within: float | None) -> bool:
    """Until every member has exited, each exit an event the OS gives (hostos.watch_exit), or `within` seconds have
    passed (None: until they have). A member started meanwhile is waited for too."""
    deadline = None if within is None else time.monotonic() + within
    while left_in := members(pgid):
        for pid in left_in:
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                return False
            watch = hostos.watch_exit(pid)
            if watch is not None:
                watch.wait(left)
    return True


def kill_group(pgid: int, grace: float | None = None) -> None:
    """TERM the process group and give it `grace` seconds (the engine's stop_grace) to end, then KILL what is left; return
    once every member has exited, so a caller that goes on at once (a retry in the same worktree, a test that checks)
    never meets one. A KILL is never ignored: what follows it is waited for, not timed."""
    grace = runner.stop_grace() if grace is None else grace
    for sig, within in ((signal.SIGTERM, grace), (signal.SIGKILL, None)):
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            return
        if _until_gone(pgid, within):
            return


def write_pidfile(worktree: Path, pid: int) -> None:
    path = worktree / PIDFILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"pid": pid, "started": started_at(pid)}))
    tmp.replace(path)


def clear_pidfile(worktree: Path, pid: int) -> None:
    """Remove the pidfile only if it is still ours (a later attempt may have written its own)."""
    path = worktree / PIDFILE
    try:
        if json.loads(path.read_text()).get("pid") == pid:
            path.unlink()
    except (OSError, ValueError):
        pass


def kill_stale(worktree: Path, grace: float | None = None) -> int | None:
    """Kill the agent group a previous attempt or a dead worker left in `worktree`, if the recorded process is still
    the same one (pid and start time match); returns its pid."""
    path = worktree / PIDFILE
    try:
        record = json.loads(path.read_text())
        pid = int(record["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    killed = None
    now = started_at(pid)
    same_leader = bool(record.get("started")) and now == record["started"]
    leader_gone_group_left = now is None and group_alive(pid)  # its pid can't be reused while the group exists
    if same_leader or leader_gone_group_left:
        kill_group(pid, grace)
        killed = pid
    path.unlink(missing_ok=True)
    return killed


class WorktreeLock:
    """An exclusive lock on the worktree for one session; released when the holder exits, even if it crashed."""

    def __init__(self, worktree: Path) -> None:
        self.path = worktree / LOCKFILE
        self.handle: IO[str] | None = None

    def acquire(self) -> bool:
        """Take the worktree now, or False when a session holds it."""
        return self._take(blocking=False)

    async def held(self, beat: Callable[[], None], every: float) -> None:
        """Take the worktree once the session that holds it ends: its end releases the lock (flock), the event this
        waits for, with no time of its own. `beat` is called every `every` seconds meanwhile (the activity's heartbeat,
        so the server and a person see it alive and can stop it). Stopped while it waits, it never holds it after."""
        if self.acquire():
            return
        loop = asyncio.get_running_loop()
        took: asyncio.Future[bool] = loop.create_future()

        def wait() -> None:  # a daemon thread: a worker that exits never waits on it
            got = self._take(blocking=True)
            if not loop.is_closed():
                loop.call_soon_threadsafe(lambda: took.set_result(got) if not took.done() else self.release())
            elif got:
                self.release()
        threading.Thread(target=wait, name=f"worktree-lock {self.path.parent.name}", daemon=True).start()
        try:
            while not took.done():
                await asyncio.wait({took}, timeout=every)
                if not took.done():
                    beat()
        except asyncio.CancelledError:
            took.cancel()  # the thread releases what it takes after this
            raise

    def _take(self, blocking: bool) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            handle.close()
            return False
        self.handle = handle
        return True

    def release(self) -> None:
        if self.handle is not None:
            fcntl.flock(self.handle, fcntl.LOCK_UN)
            self.handle.close()
            self.handle = None


def keep_awake(pid: int) -> subprocess.Popen[bytes] | None:
    """Hold off sleep while `pid` lives; None where this OS has no way (sfactory/hostos.py). It wakes nothing."""
    held: subprocess.Popen[bytes] | None = hostos.keep_awake(pid)
    return held


def wake_up() -> None:
    """From a dark wake (the machine slept anyway and woke for a moment) to a full wake, where the hold holds."""
    hostos.wake_up()


def sleeps_anyway() -> str:
    """Why the machine may sleep now even while held (a Mac on battery), in words; "" when the hold holds."""
    said: str = hostos.sleeps_anyway()
    return said


def stop(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
