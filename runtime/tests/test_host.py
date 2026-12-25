"""factory_runtime/host.py: the runtime's one owner of what differs between operating systems (the process table)."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from factory_runtime import host


class RealReader(unittest.TestCase):
    """The reader of the OS this runs on, against a real child process; CI runs it on macOS and on Linux."""

    def spawn(self, code="import time; time.sleep(30)"):
        before = time.time()
        child = subprocess.Popen([sys.executable, "-c", code])
        self.addCleanup(lambda: (child.kill(), child.wait()))
        return child, before, time.time()

    def test_a_child_is_described_by_its_own_facts(self):
        child, before, after = self.spawn()
        time.sleep(0.2)
        info = host.reader().one(child.pid)
        assert info is not None
        self.assertEqual((info.pid, info.ppid, info.uid, info.zombie), (child.pid, os.getpid(), os.getuid(), False))
        self.assertEqual(info.pgid, os.getpgid(child.pid))
        self.assertTrue(info.command, "a command")
        self.assertGreaterEqual(info.epoch, before - 1.0)  # an independent bound: the clock around the spawn
        self.assertLessEqual(info.epoch, after + 1.0)

    def test_the_start_is_the_same_whichever_way_it_is_read(self):
        child, _, _ = self.spawn()
        table = host.process_table()
        self.assertIn(child.pid, table)
        self.assertEqual(host.process_start(child.pid), table[child.pid].start)
        self.assertEqual(host.process_start(child.pid), host.process_start(child.pid))  # fixed for its life

    def test_an_exited_child_not_yet_reaped_is_never_reported_as_live(self):
        """macOS does not describe a zombie at all; Linux describes it, flagged: either way it is not a live process."""
        child, _, _ = self.spawn("pass")
        time.sleep(1.0)
        info = host.reader().one(child.pid)
        self.assertTrue(info is None or info.zombie)
        child.wait()
        self.assertIsNone(host.process_start(child.pid))  # reaped: gone
        self.assertIsNone(host.process_start(2 ** 22 + 1))

    def test_it_never_runs_ps(self):
        with mock.patch.object(subprocess, "run", side_effect=PermissionError("ps")), \
                mock.patch.object(subprocess, "Popen", side_effect=PermissionError("ps")):
            self.assertIn(os.getpid(), host.process_table())
            self.assertIsNotNone(host.process_start(os.getpid()))


class ProcFsReader(unittest.TestCase):
    """/proc, from a tree written under a temp root (Linux's own format), so it is proved on every OS."""

    def tree(self, root: Path, pid: int, comm: str, state: str, ppid: int, tick: int, uid: int = 1000, exe: str | None = None):
        d = root / str(pid)
        d.mkdir()
        tail = [state, str(ppid)] + ["0"] * 17 + [str(tick)] + ["0"] * 20  # fields 3.. : tick is field 22
        (d / "stat").write_text(f"{pid} ({comm}) " + " ".join(tail) + "\n")
        (d / "status").write_text(f"Name:\t{comm}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
        if exe:
            (d / "exe").symlink_to(exe)

    def test_the_start_tick_is_read_after_a_command_with_spaces_and_parentheses(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "stat").write_text("cpu 1 2 3\nbtime 1000\n")
            self.tree(root, 4242, "my (odd) cmd", "S", 7, 22, exe="/usr/bin/odd")
            info = host.ProcFs(root, ticks=100).one(4242)
        assert info is not None
        self.assertEqual((info.start, info.ppid, info.uid, info.command, info.zombie, info.epoch),
                         ("tick 22", 7, 1000, "/usr/bin/odd", False, 1000.22))

    def test_a_zombie_a_missing_process_and_a_vanishing_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for pid in (1, 2, 3, 4, 5):
                self.tree(root, pid, f"p{pid}", "Z" if pid == 2 else "S", 1, pid * 10)
            (root / "3" / "stat").unlink()  # it ended between the listing and the read
            reader = host.ProcFs(root, ticks=100)
            table = reader.all()
            self.assertEqual(sorted(table), [1, 2, 4, 5])
            self.assertTrue(table[2].zombie and not table[1].zombie)
            self.assertIsNone(reader.one(3))
            self.assertIsNone(reader.one(99))
            self.assertEqual(table[1].command, "p1")  # no exe link readable: its name


class LibprocReader(unittest.TestCase):
    """macOS's reader, fed the real structure the library fills (not a mock of our own code)."""

    class Lib:
        def __init__(self, procs, fail=()):
            self.procs, self.fail = procs, set(fail)

        def proc_listallpids(self, buf, size):
            if buf is None:
                return len(self.procs)
            for i, pid in enumerate(self.procs):
                buf[i] = pid
            return len(self.procs)

        def proc_pidinfo(self, pid, flavor, arg, ref, size):
            if pid in self.fail or pid not in self.procs:
                return 0
            info = ref._obj
            ppid, uid, status, sec, usec, name = self.procs[pid]
            info.pbi_ppid, info.pbi_uid, info.pbi_status = ppid, uid, status
            info.pbi_start_tvsec, info.pbi_start_tvusec, info.pbi_name = sec, usec, name
            return size

        def proc_pidpath(self, pid, buf, size):
            path = self.procs[pid][5]
            if not path.startswith(b"/"):
                return 0  # the OS will not say
            buf.value = path
            return len(path)

    PROCS = {10: (1, 501, 2, 1_700_000_000, 123, b"/sbin/launchd"), 11: (10, 501, 5, 1_700_000_001, 5, b"/bin/zzz"),
             12: (10, 502, 2, 1_700_000_002, 9, b"temporal"), 13: (10, 501, 2, 1_700_000_003, 0, b"/bin/gone")}

    def test_the_fields_the_library_fills_are_read(self):
        info = host.Libproc(self.Lib(self.PROCS)).one(10)
        assert info is not None
        self.assertEqual((info.pid, info.ppid, info.uid, info.start, info.command, info.zombie),
                         (10, 1, 501, "1700000000.000123", "/sbin/launchd", False))
        self.assertAlmostEqual(info.epoch, 1_700_000_000.000123, places=3)

    def test_a_zombie_is_flagged_and_a_name_stands_in_when_the_path_is_withheld(self):
        reader = host.Libproc(self.Lib(self.PROCS))
        self.assertTrue(reader.one(11).zombie)  # type: ignore[union-attr]
        self.assertEqual(reader.one(12).command, "temporal")  # type: ignore[union-attr]

    def test_one_process_the_os_will_not_describe_leaves_the_others(self):
        table = host.Libproc(self.Lib(self.PROCS, fail=[13])).all()
        self.assertEqual(sorted(table), [10, 11, 12])
        self.assertIsNone(host.Libproc(self.Lib(self.PROCS, fail=[13])).one(13))
        self.assertIsNone(host.Libproc(self.Lib(self.PROCS)).one(99))

    def test_the_structure_is_the_size_the_library_returns(self):
        self.assertEqual(ctypes.sizeof(host._BsdInfo), 136)


class Platforms(unittest.TestCase):
    def test_an_os_with_no_reader_is_named_and_there_is_no_second_path(self):
        with mock.patch.object(host, "PLATFORM", "plan9"):
            with self.assertRaisesRegex(host.HostError, "no process reader for plan9"):
                host.process_table()

    def test_each_os_has_a_reader_that_builds(self):
        self.assertEqual(sorted(host.PROCESS_READERS), ["darwin", "linux"])
        self.assertIsInstance(host.PROCESS_READERS["linux"](), host.ProcFs)


if __name__ == "__main__":
    unittest.main()
