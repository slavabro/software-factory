"""Temporal test servers never outlive their test run (factory_runtime/testing/servers.py): the rules that decide
what is a leftover, a test run killed with SIGKILL, a sweep from outside, and the SDK's real servers."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from factory_runtime.temporal.settings import TemporalSettings
from factory_runtime.testing import servers
from factory_runtime.testing.servers import Proc, Record, leftovers

ME = os.getuid()
SERVER = "/var/folders/x/T/temporal-sdk-python-1.36.0 server start-dev --port 5"
TEST_SERVER = "/tmp/temporal-test-server-sdk-python-1.35.0 50654"


class ReadsTheTableWithoutPs(unittest.TestCase):
    def test_processes_does_not_need_ps_so_it_runs_inside_an_agents_box(self):
        with mock.patch.object(subprocess, "run", side_effect=PermissionError("ps")), \
                mock.patch.object(subprocess, "Popen", side_effect=PermissionError("ps")):
            found = servers.processes()
        self.assertIn(os.getpid(), found)
        me = found[os.getpid()]
        self.assertEqual((me.uid, me.started != "", Path(me.command).name != ""), (os.getuid(), True, True))


def table(*procs: Proc) -> dict[int, Proc]:
    base = [Proc(1, 0, 0, "Mon Oct  5 09:00:00 2026", "/sbin/launchd")]
    return {p.pid: p for p in (*base, *procs)}


def proc(pid: int, ppid: int, command: str, uid: int = ME, started: str = "Fri Dec  4 10:00:00 2026") -> Proc:
    return Proc(pid, ppid, uid, started, command)


class RulesTest(unittest.TestCase):
    """Only a server whose test run is gone is stopped; nothing else, ever."""

    def test_an_unrecorded_orphan_is_stopped_and_a_running_tests_server_is_not(self):
        procs = table(proc(10, 1, SERVER), proc(20, 30, TEST_SERVER), proc(30, 1, "python -m pytest"))
        stop, stale = leftovers(procs, [], ME)
        self.assertEqual([p.pid for p, _ in stop], [10])
        self.assertEqual(stale, [])

    def test_an_orphan_under_systemd_or_init_is_stopped_too(self):
        for reaper in ("/usr/lib/systemd/systemd --user", "/sbin/init"):
            procs = table(proc(5, 1, reaper), proc(10, 5, SERVER))
            self.assertEqual([p.pid for p, _ in leftovers(procs, [], ME)[0]], [10], reaper)

    def test_other_temporals_and_other_users_are_never_touched(self):
        procs = table(proc(10, 1, "/opt/homebrew/bin/temporal server start-dev"),  # someone's own, by hand
                      proc(11, 1, SERVER, uid=ME + 1),  # another user's
                      proc(12, 1, "vim /tmp/temporal-sdk-python-1.36.0"),  # the name, not as the program
                      proc(13, 1, "/tmp/temporal-sdk-python"))  # no version: not an SDK download
        self.assertEqual(leftovers(procs, [], ME)[0], [])

    def test_a_recorded_server_lives_exactly_as_long_as_its_test_run(self):
        owner = proc(30, 2, "python -m unittest", started="Fri Dec  4 09:59:00 2026")
        server = proc(10, 30, SERVER)
        rec = Record(10, server.started, 30, owner.started)
        self.assertEqual(leftovers(table(owner, server), [rec], ME), ([], []))  # alive: kept, record kept
        reused = proc(30, 2, "zsh", started="Fri Dec  4 11:00:00 2026")  # the run is gone, its pid reused
        stop, stale = leftovers(table(reused, proc(10, 2, SERVER)), [rec], ME)
        self.assertEqual(([p.pid for p, _ in stop], stale), ([10], [rec]))

    def test_a_record_whose_server_ended_is_forgotten_and_a_reused_server_pid_is_left_alone(self):
        rec = Record(10, "Fri Dec  4 10:00:00 2026", 30, "Fri Dec  4 09:59:00 2026")
        self.assertEqual(leftovers(table(), [rec], ME), ([], [rec]))
        other = proc(10, 40, "/usr/bin/ssh host", started="Fri Dec  4 12:00:00 2026")
        self.assertEqual(leftovers(table(other, proc(40, 1, "zsh")), [rec], ME), ([], [rec]))


OWNER = textwrap.dedent("""
    import subprocess, sys, time
    from pathlib import Path
    from factory_runtime.testing import servers
    fake, where, watch = sys.argv[1], Path(sys.argv[2]), sys.argv[3] == "watch"
    child = subprocess.Popen([fake, "-c", "import time; time.sleep(300)"])
    for _ in range(100):
        procs = servers.processes()
        if child.pid in procs:
            break
        time.sleep(0.1)
    import os
    servers.guard(procs[child.pid], procs[os.getpid()], where, watch=watch)
    print(child.pid, flush=True)
    time.sleep(300)
""")


class KilledTestRunTest(unittest.TestCase):
    """A real test run killed with SIGKILL: no cleanup of its own runs, yet its server is stopped."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.where = Path(tmp.name) / "records"
        # A stand-in server: Python under the SDK's name (not `sleep`: a multi-call coreutils refuses another name)
        self.fake = Path(tmp.name) / "temporal-sdk-python-0.0.1"
        self.fake.symlink_to(Path(sys.executable))

    def start_owner(self, watch: bool) -> tuple[subprocess.Popen[str], int]:
        owner = subprocess.Popen([sys.executable, "-c", OWNER, str(self.fake), str(self.where),
                                  "watch" if watch else "no"], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: owner.poll() is None and owner.kill())
        assert owner.stdout is not None
        self.addCleanup(owner.stdout.close)
        server = int(owner.stdout.readline())
        self.addCleanup(lambda: _kill(server))
        return owner, server

    def gone_within(self, pid: int, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if pid not in servers.processes():
                return True
            time.sleep(0.25)
        return False

    def test_the_watcher_stops_the_server_once_its_run_is_killed(self):
        owner, server = self.start_owner(watch=True)
        time.sleep(1.5)
        self.assertIn(server, servers.processes())  # alive while its run is
        owner.send_signal(signal.SIGKILL)
        owner.wait()
        self.assertTrue(self.gone_within(server, 20), "the server outlived its killed test run")

    def test_a_sweep_stops_a_server_whose_run_was_killed(self):
        owner, server = self.start_owner(watch=False)  # as if the watcher had been killed with it
        # (a sweep covers the whole machine: another run's leftover may be stopped too, so only this one is checked)
        self.assertNotIn(server, [s.pid for s in servers.sweep(self.where)[0]])  # its run is alive: kept
        owner.send_signal(signal.SIGKILL)
        owner.wait()
        found, failed = servers.sweep(self.where)
        stopped = {s.pid: s for s in found}
        self.assertIn(server, stopped, failed)
        self.assertEqual(stopped[server].why, "its test run had ended")
        self.assertFalse(list(self.where.glob("*.json")))  # its record is gone too


class StopTest(unittest.TestCase):
    """A server is stopped by SIGTERM, and by SIGKILL when it ignores that for the liveness bound; each wait ends when
    the OS says it exited, never after a look on a timer."""

    def child(self, on_term: str) -> subprocess.Popen[str]:
        """A process that does `on_term` on SIGTERM, reaped by a thread as launchd reaps an orphan."""
        code = (f"import signal, sys, time; signal.signal(signal.SIGTERM, {on_term}); print(flush=True); "
                "time.sleep(300)")
        child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: _kill(child.pid))
        assert child.stdout is not None
        self.addCleanup(child.stdout.close)
        child.stdout.readline()  # its handler is set from here
        threading.Thread(target=child.wait, daemon=True).start()
        return child

    def stop(self, child: subprocess.Popen[str]) -> bool:
        with mock.patch.object(servers.time, "sleep", side_effect=AssertionError("a look on a timer")), \
                mock.patch.object(TemporalSettings, "heartbeat_timeout_seconds", 1):
            return servers.stop(servers.processes()[child.pid])

    def test_a_server_that_takes_a_moment_to_leave_on_sigterm_is_stopped_at_its_exit(self):
        child = self.child("lambda *_: (time.sleep(0.5), sys.exit(3))")  # its own wind-down: not one a stop chooses
        self.assertTrue(self.stop(child))
        self.assertEqual(child.wait(), 3)

    def test_a_server_that_ignores_sigterm_is_killed_once_the_bound_passes(self):
        child = self.child("signal.SIG_IGN")
        self.assertTrue(self.stop(child))
        self.assertEqual(child.wait(), -signal.SIGKILL)


def _kill(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


class StartWaitTest(unittest.TestCase):
    """A busy machine starts a server in more than the SDK's 5 seconds: the kit gives every server START_WAIT."""

    def started_with(self, name: str, start: str, **given) -> dict:
        seen: dict = {}

        async def fake(**kwargs):
            seen.update(kwargs)
            return mock.Mock()

        async def passthrough(start_it):
            return await start_it()

        with mock.patch.object(servers.WorkflowEnvironment, start, side_effect=fake), \
                mock.patch.object(servers, "guarded", passthrough):
            asyncio.run(getattr(servers, name)(**given))
        return seen

    def test_both_kinds_wait_start_wait_and_a_caller_may_choose_another(self):
        self.assertEqual(servers.START_WAIT, timedelta(seconds=TemporalSettings.heartbeat_timeout_seconds))  # the one bound
        for name, start, key in (("local_env", "start_local", "dev_server_startup_timeout"),
                                 ("time_skipping_env", "start_time_skipping", "test_server_startup_timeout")):
            with self.subTest(env=name):
                self.assertEqual(self.started_with(name, start)[key], servers.START_WAIT)
                self.assertEqual(self.started_with(name, start, **{key: timedelta(seconds=7)})[key],
                                 timedelta(seconds=7))


class RealServersTest(unittest.IsolatedAsyncioTestCase):
    """The SDK's own servers, started through the kit: recorded while they run, forgotten when shut down."""

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        before = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = tmp.name
        self.addCleanup(lambda: os.environ.__setitem__("XDG_STATE_HOME", before) if before is not None
                        else os.environ.pop("XDG_STATE_HOME", None))

    async def test_both_kinds_are_guarded_and_leave_nothing_behind(self):
        for start in (servers.local_env, servers.time_skipping_env):
            env = await start()
            async with env:
                recs = servers.read_records()
                procs = servers.processes()
                self.assertEqual(len(recs), 1, start.__name__)
                server = procs[recs[0][1].server_pid]
                self.assertTrue(server.is_server and server.ppid == os.getpid(), server)
            self.assertEqual(servers.read_records(), [], start.__name__)
            self.assertNotIn(server.pid, servers.processes())


if __name__ == "__main__":
    unittest.main()
