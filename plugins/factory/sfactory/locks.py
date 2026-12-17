"""One exclusive file lock, for work two processes (or two threads of one) must not do at once."""

from __future__ import annotations

import contextlib
import fcntl
import os
from collections.abc import Iterator
from pathlib import Path


@contextlib.contextmanager
def held(lock: Path, blocking: bool = True) -> Iterator[int]:
    """An exclusive flock on `lock` (made if missing). It goes with the block or the process, so it is never left
    stale. Not `blocking`: BlockingIOError when someone else holds it."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        try:
            yield fd
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
