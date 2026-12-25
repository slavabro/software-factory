"""The one place the runtime knows which OS it runs on (solo engineering rules §5; `factory os check`).
The runtime ships apart from the factory, so it keeps its own owner; every other runtime module asks this one.

What it knows is the process table: who is running, whose child, since when. It is read through the OS's own interface
(libproc on macOS, /proc on Linux), never by running `ps`: an agent's sandbox refuses to execute `ps` but lets a
program read its own process table, so the tests that look at processes can run inside it.

A new OS is one more entry in `PROCESS_READERS`, with its test in runtime/tests/test_host.py. A platform with no entry
raises `HostError` naming it: there is no second path to fall back to.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Callable
from typing import Any, Protocol

PLATFORM = sys.platform  # the one read of it; read at call time, so tests may stand in another


class HostError(RuntimeError):
    """This OS has no process reader."""


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    ppid: int
    pgid: int  # its process group: what a stop signals as one
    uid: int
    start: str  # fixed for the process's life: with the pid, its identity (pids are reused)
    epoch: float  # when it started, in seconds since the epoch: for a person to read, never an identity
    command: str  # the executable's path (its name when the OS will not say more); the name is its basename
    zombie: bool  # already dead, waiting to be reaped (macOS does not describe one at all: it is absent there)

    @property
    def name(self) -> str:
        return Path(self.command.split(" ", 1)[0]).name


class ProcessReader(Protocol):
    """One per OS: a single process, or the whole table. A process that is gone, or that the OS will not describe, is
    absent: `one` gives None and `all` leaves it out. `resolution`: the most, in seconds, an `epoch` it reads may be
    from the true start, derived from what it reads."""

    @property
    def resolution(self) -> float: ...

    def one(self, pid: int) -> ProcessInfo | None: ...

    def all(self) -> dict[int, ProcessInfo]: ...


# ---- Linux: /proc ----------------------------------------------------------------------------------------------

class ProcFs:
    """/proc. The start is the tick count since boot (field 22 of /proc/<pid>/stat), fixed for the process's life: `ps`
    lstart cannot be the identity, procps-ng derives it from the current uptime, so two reads of one process can differ
    by a second."""

    def __init__(self, root: Path = Path("/proc"), ticks: int | None = None) -> None:
        self.root = root
        self.ticks = ticks or os.sysconf("SC_CLK_TCK")

    def _btime(self) -> str:
        try:
            for line in (self.root / "stat").read_text().splitlines():
                if line.startswith("btime "):
                    return line.split()[1]
        except OSError:
            pass
        return ""

    def _boot(self) -> float:
        try:
            return float(self._btime())
        except ValueError:
            return 0.0

    @property
    def resolution(self) -> float:
        """The boot time's last written digit (the kernel writes whole seconds) and one tick (the start is counted in
        whole ticks): each truncates."""
        fraction = self._btime().partition(".")[2]
        return 10.0 ** -len(fraction) + 1 / self.ticks

    def one(self, pid: int) -> ProcessInfo | None:
        return self._read(pid, self._boot())

    def _read(self, pid: int, boot: float) -> ProcessInfo | None:
        try:
            stat = (self.root / str(pid) / "stat").read_text()
            status = (self.root / str(pid) / "status").read_text()
        except OSError:
            return None
        fields = stat.rsplit(")", 1)[-1].split()  # after the command, which may hold spaces and parentheses
        if len(fields) < 20:
            return None
        uid = next((int(line.split()[1]) for line in status.splitlines() if line.startswith("Uid:")), -1)
        try:
            command = os.readlink(self.root / str(pid) / "exe")
        except OSError:  # a kernel thread, or another user's process
            comm = stat.partition("(")[2].rpartition(")")[0]
            command = comm
        tick = int(fields[19])
        return ProcessInfo(pid=pid, ppid=int(fields[1]), pgid=int(fields[2]), uid=uid, start=f"tick {tick}", epoch=boot + tick / self.ticks,
                           command=command, zombie=fields[0] == "Z")

    def all(self) -> dict[int, ProcessInfo]:
        boot, found = self._boot(), {}
        try:
            names = [p.name for p in self.root.iterdir() if p.name.isdigit()]
        except OSError:
            return {}
        for name in names:
            info = self._read(int(name), boot)
            if info is not None:
                found[info.pid] = info
        return found


# ---- macOS: libproc --------------------------------------------------------------------------------------------

PROC_PIDTBSDINFO = 3  # source: macOS <sys/proc_info.h>
PROC_PIDPATHINFO_MAXSIZE = 4096  # source: macOS <sys/proc_info.h>, 4 * MAXPATHLEN
SZOMB = 5  # source: macOS <sys/proc.h>, a zombie process's p_stat


class _BsdInfo(ctypes.Structure):  # struct proc_bsdinfo, <sys/proc_info.h>
    _fields_ = [("pbi_flags", ctypes.c_uint32), ("pbi_status", ctypes.c_uint32), ("pbi_xstatus", ctypes.c_uint32),
                ("pbi_pid", ctypes.c_uint32), ("pbi_ppid", ctypes.c_uint32), ("pbi_uid", ctypes.c_uint32),
                ("pbi_gid", ctypes.c_uint32), ("pbi_ruid", ctypes.c_uint32), ("pbi_rgid", ctypes.c_uint32),
                ("pbi_svuid", ctypes.c_uint32), ("pbi_svgid", ctypes.c_uint32), ("rfu_1", ctypes.c_uint32),
                ("pbi_comm", ctypes.c_char * 16), ("pbi_name", ctypes.c_char * 32), ("pbi_nfiles", ctypes.c_uint32),
                ("pbi_pgid", ctypes.c_uint32), ("pbi_pjobc", ctypes.c_uint32), ("e_tdev", ctypes.c_uint32),
                ("e_tpgid", ctypes.c_uint32), ("pbi_nice", ctypes.c_int32), ("pbi_start_tvsec", ctypes.c_uint64),
                ("pbi_start_tvusec", ctypes.c_uint64)]


class Libproc:
    """macOS's process interface. The start is seconds and microseconds since the epoch, fixed for the process's life.
    `lib` is the loaded library; a test hands in one that fills the same structures."""

    resolution = 1e-6  # source: <sys/proc_info.h>, pbi_start_tvusec counts microseconds

    def __init__(self, lib: Any = None) -> None:
        if lib is None:
            found = ctypes.util.find_library("proc")
            if not found:
                raise HostError("libproc is not available on this macOS")
            lib = ctypes.CDLL(found, use_errno=True)
        self.lib = lib

    def one(self, pid: int) -> ProcessInfo | None:
        info = _BsdInfo()
        if self.lib.proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, ctypes.byref(info), ctypes.sizeof(info)) != ctypes.sizeof(info):
            return None  # gone, or the OS will not describe it
        path = ctypes.create_string_buffer(PROC_PIDPATHINFO_MAXSIZE)
        got = self.lib.proc_pidpath(pid, path, ctypes.sizeof(path))
        command = path.value.decode(errors="replace") if got > 0 else (info.pbi_name or info.pbi_comm).decode(errors="replace")
        return ProcessInfo(pid=pid, ppid=info.pbi_ppid, pgid=info.pbi_pgid, uid=info.pbi_uid, start=f"{info.pbi_start_tvsec}.{info.pbi_start_tvusec:06d}",
                           epoch=info.pbi_start_tvsec + info.pbi_start_tvusec / 1e6, command=command,
                           zombie=info.pbi_status == SZOMB)

    def all(self) -> dict[int, ProcessInfo]:
        count = self.lib.proc_listallpids(None, 0)
        if count <= 0:
            return {}
        pids = (ctypes.c_int * (count + 64))()  # some slack: processes start between the two calls
        filled = self.lib.proc_listallpids(pids, ctypes.sizeof(pids))
        found = {}
        for pid in pids[:max(0, min(filled, len(pids)))]:
            if pid <= 0:
                continue
            info = self.one(pid)  # a process that ended since the listing is simply not there
            if info is not None:
                found[pid] = info
        return found


def _darwin() -> ProcessReader:
    return Libproc()


def _linux() -> ProcessReader:
    return ProcFs()


# platform -> how to build its reader: a new OS is one more entry
PROCESS_READERS: dict[str, Callable[[], ProcessReader]] = {"darwin": _darwin, "linux": _linux}


def reader() -> ProcessReader:
    make = PROCESS_READERS.get(PLATFORM)
    if make is None:
        raise HostError(f"no process reader for {PLATFORM}: add one to host.PROCESS_READERS")
    return make()


def process_table() -> dict[int, ProcessInfo]:
    """Every live process, by pid. A zombie is flagged where the OS describes one (Linux) and absent where it does not
    (macOS): callers skip `zombie` and need nothing else."""
    return reader().all()


def process_start(pid: int) -> str | None:
    """The identity of the process `pid` (fixed for its life), or None when no such process is running."""
    info = reader().one(pid)
    return info.start if info is not None else None
