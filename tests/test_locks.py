"""A lock file goes only while held, and whoever waited on a removed one never holds it beside a newcomer."""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import locks  # noqa: E402


class LocksTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.lock = self.folder / "run-1.build.1"

    def test_a_lock_held_once_is_removed_as_it_ends_and_a_waiter_on_it_holds_the_paths_file_alone(self):
        got = threading.Event()
        go = threading.Event()
        done = threading.Event()

        def waiter() -> None:
            with locks.held(self.lock):
                got.set()
                go.wait(10)
            done.set()

        with locks.held(self.lock, gone=True):
            t = threading.Thread(target=waiter)
            t.start()
            self.assertFalse(got.wait(0.3))  # it waits
        self.assertTrue(got.wait(10))  # the first went, file and all: the waiter holds the path's new file
        self.assertTrue(self.lock.exists())
        with self.assertRaises(BlockingIOError):  # a newcomer finds it held, not a second free file
            with locks.held(self.lock, blocking=False):
                pass
        go.set()
        t.join(10)
        self.assertTrue(done.is_set())
        self.assertTrue(self.lock.exists())  # a lock not said to go stays

    def test_a_sweep_removes_the_lock_files_no_one_holds_and_keeps_a_held_one(self):
        for name in ("a.x.1", "b.x.1", "c.x.1"):
            (self.folder / name).touch()
        (self.folder / "sub").mkdir()
        with locks.held(self.folder / "b.x.1"):
            self.assertEqual(locks.sweep(self.folder), ["a.x.1", "c.x.1"])
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["b.x.1", "sub"])
        self.assertEqual(locks.sweep(self.folder / "none"), [])


if __name__ == "__main__":
    unittest.main()
