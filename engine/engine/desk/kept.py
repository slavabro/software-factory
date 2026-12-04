"""Reads the desk keeps and refreshes behind its pages, so a page never waits for a slow read it has made before.

The first read of a key waits for its answer (there is nothing to show yet). After that a page gets the last answer
at once; one older than `fresh` starts a single refresh in the background, and the next page shows it. A failed read
keeps the last good value with the reason it failed, and is tried again after `retry` seconds (`fresh` when 0).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import Generic, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class Read(Generic[T]):
    """One kept read: the last good value and when it was read, and why the latest try failed ("" if it didn't)."""

    value: T | None = None
    read_at: float | None = None
    error: str = ""
    tried_at: float = 0.0

    def age(self, now: float | None = None) -> float | None:
        return None if self.read_at is None else (now or time.time()) - self.read_at


def _reason(e: Exception) -> str:
    return (str(e) or type(e).__name__)[:300]


class Kept(Generic[T]):
    """Reads by key, shared by the desk's request threads; at most one read of a key runs at a time."""

    def __init__(self, fresh: float, retry: float = 0.0, background: bool = True) -> None:
        self.fresh, self.retry, self.background = fresh, retry, background
        self._lock = threading.Lock()  # guards the dicts
        self._reads: dict[Hashable, Read[T]] = {}
        self._key_locks: dict[Hashable, threading.Lock] = {}
        self._refreshing: set[Hashable] = set()

    def _key_lock(self, key: Hashable) -> threading.Lock:
        with self._lock:
            return self._key_locks.setdefault(key, threading.Lock())

    def _read(self, key: Hashable, fetch: Callable[[], T]) -> Read[T]:
        now = time.time()
        with self._lock:
            have = self._reads.get(key, Read())
        try:
            got: Read[T] = Read(fetch(), time.time(), "", now)
        except Exception as e:  # noqa: BLE001 — a read that fails keeps the last good value, with why
            got = Read(have.value, have.read_at, _reason(e), now)
        with self._lock:
            self._reads[key] = got
        return got

    def _refresh(self, key: Hashable, fetch: Callable[[], T]) -> None:
        try:
            with self._key_lock(key):
                self._read(key, fetch)
        finally:
            with self._lock:
                self._refreshing.discard(key)

    def get(self, key: Hashable, fetch: Callable[[], T]) -> Read[T]:
        with self._lock:
            have = self._reads.get(key, Read())
        now = time.time()
        if have.read_at is not None:
            if now - have.tried_at >= (self.retry if have.error and self.retry else self.fresh):
                self.refresh(key, fetch)
                if not self.background:
                    return self.peek(key)
            return have
        with self._key_lock(key):  # nothing to show yet: pages asking at once wait for one read
            with self._lock:
                have = self._reads.get(key, Read())
            if have.read_at is not None or (have.error and now - have.tried_at < self.retry):
                return have
            return self._read(key, fetch)

    def refresh(self, key: Hashable, fetch: Callable[[], T]) -> None:
        """Read `key` again behind the pages (inline when `background` is off, as in tests); one at a time."""
        with self._lock:
            if key in self._refreshing:
                return
            self._refreshing.add(key)
        if self.background:
            threading.Thread(target=self._refresh, args=(key, fetch), name="desk-refresh", daemon=True).start()
        else:
            self._refresh(key, fetch)

    def reread(self, key: Hashable, fetch: Callable[[], T]) -> Read[T]:
        """Read `key` now and keep it, waiting for it (after a change: the next page shows what it did)."""
        with self._key_lock(key):
            return self._read(key, fetch)

    def peek(self, key: Hashable) -> Read[T]:
        with self._lock:
            return self._reads.get(key, Read())
