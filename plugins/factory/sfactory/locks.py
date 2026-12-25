"""One exclusive file lock, for work two processes (or two threads of one) must not do at once.

A lock file may be removed (`held(..., gone=True)`, `sweep`), and only while it is held: whoever gets a lock checks
that its path still names the file it locked, else it locks the path again. So a waiter on a removed file never
holds it beside one who made the path anew."""

from __future__ import annotations

import contextlib
import fcntl
import os
from collections.abc import Iterator
from pathlib import Path


def _same(fd: int, lock: Path) -> bool:
    try:
        now = os.stat(lock)
    except FileNotFoundError:
        return False
    mine = os.fstat(fd)
    return (now.st_dev, now.st_ino) == (mine.st_dev, mine.st_ino)


@contextlib.contextmanager
def held(lock: Path, blocking: bool = True, gone: bool = False) -> Iterator[int]:
    """An exclusive flock on `lock` (made if missing). It goes with the block or the process, so it is never left
    stale. Not `blocking`: BlockingIOError when someone else holds it. `gone`: the file is removed as the block ends,
    still held (a lock no one asks for again, one per attempt); a file a crash left is `sweep`'s."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    while True:
        fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BaseException:
            os.close(fd)
            raise
        if _same(fd, lock):
            break
        os.close(fd)  # the file was removed while we waited: the lock is the path's file now
    try:
        yield fd
    finally:
        try:
            if gone:
                lock.unlink(missing_ok=True)
            fcntl.flock(fd, fcntl.LOCK_UN)  # a child that inherited the fd holds nothing either
        finally:
            os.close(fd)


def sweep(folder: Path) -> list[str]:
    """Removes each lock file in `folder` no one holds (one a crash left, or one never removed): what went."""
    went: list[str] = []
    try:
        names = sorted(os.listdir(folder))
    except FileNotFoundError:
        return went
    for name in names:
        if not (folder / name).is_file():
            continue
        try:
            with held(folder / name, blocking=False, gone=True):
                went.append(name)
        except BlockingIOError:
            continue
    return went
