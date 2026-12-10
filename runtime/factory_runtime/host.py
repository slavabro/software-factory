"""The one place the runtime knows which OS it runs on (software-factory engineering rules §5; `factory os check`).
The runtime ships apart from the factory, so it keeps its own owner; every other runtime module asks this one.

A new OS is one more entry in `PROCESS_START`, with its test in runtime/tests/test_host.py.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

PLATFORM = sys.platform  # the one read of it; read at call time, so tests may stand in another


def _linux_start(pid: int) -> str | None:
    """The start time in clock ticks since boot (/proc/<pid>/stat, field 22), fixed for the process's life. `ps`
    lstart can't be the identity on Linux: procps-ng derives it from the current uptime, so two reads of one
    process can differ by a second."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    fields = stat.rsplit(")", 1)[-1].split()  # after the command, which may hold spaces and parentheses
    return f"tick {fields[19]}" if len(fields) > 19 else None


# pid -> a start time fixed for the process's life, where the OS's `ps lstart` is not one (None: use lstart)
PROCESS_START: dict[str, Callable[[int], str | None]] = {"linux": _linux_start}


def process_start(pid: int) -> str | None:
    """A process's start, fixed for its life, where this OS needs better than `ps` lstart; None: lstart is it."""
    read = PROCESS_START.get(PLATFORM)
    return read(pid) if read else None
