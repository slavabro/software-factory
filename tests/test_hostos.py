"""sfactory/hostos.py: the one owner of what differs between operating systems. Every OS it knows passes the same
contract (a service written, started, read back, stopped; a notification; keeping awake; memory), so a new OS is one
entry in each table and nothing else changes."""

from __future__ import annotations

import io
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import hostos  # noqa: E402

SVC = hostos.Service(
    label="com.example.job", description="an example job", argv=["/opt/my tools/run", "--x", "50%"],
    cwd=Path("/srv/my job"), log=Path("/tmp/job %d.log"), env={"PATH": "/usr/bin", "A": 'quote " and space'},
    restart=hostos.Restart.ON_FAILURE, stop_timeout=40, stop_main_only=True,
)  # fmt: skip


class Recorded:
    def __init__(self, codes=None):
        self.calls, self.codes = [], codes or {}

    def __call__(self, argv):
        self.calls.append(argv)
        for prefix, code in self.codes.items():
            if tuple(argv[: len(prefix)]) == prefix:
                return code, "said no"
        return 0, ""


class Until(unittest.TestCase):
    """An answer no event gives, asked again at the pace a person waiting on it never notices."""

    def test_it_asks_again_at_its_pace_until_yes_or_the_deadline(self):
        now, slept = [0.0], []

        def sleep(s: float) -> None:
            slept.append(s)
            now[0] += s
        answers = iter([False, False, True])
        self.assertTrue(hostos.until(None, lambda: next(answers), lambda: now[0], sleep))
        self.assertEqual(slept, [hostos.PACE, hostos.PACE])
        self.assertLess(hostos.PACE, 0.5)  # quicker than the half second it was: a wait ends sooner
        slept.clear()
        self.assertFalse(hostos.until(3 * hostos.PACE, lambda: False, lambda: len(slept) * hostos.PACE, slept.append))
        self.assertEqual(len(slept), 3)


class EveryOsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_every_os_is_in_every_table(self):
        oses = set(hostos.MANAGERS)
        for table in (hostos.KEEP_AWAKE, hostos.WAKE_UP, hostos.SLEEPS_ANYWAY, hostos.AWAKE_WRAPPERS, hostos.NOTIFIERS, hostos.MEMORY, hostos.OPENERS,
                      hostos.TOOL_DIRS, hostos.BROWSERS, hostos.TERMINALS):
            self.assertEqual(set(table), oses)

    def test_what_is_started_detached_is_asked_after_by_its_own_process_and_its_end_is_an_event(self):
        """No time says whether a detached start still runs: its process (with the machine's boot, so a pid a reboot
        handed on is not it) or its unit; and waiting for it is waiting for its exit, which the OS reports."""
        self.assertEqual(set(hostos.BOOT_TIMES), set(hostos.MANAGERS))
        self.assertEqual(set(hostos.EXIT_WATCHES), set(hostos.MANAGERS))
        self.assertGreater(hostos.boot_time(), 0)
        log = self.tmp / "d.log"
        with mock.patch.object(hostos, "manager", lambda: None):  # a session of its own
            spawned = hostos.spawn_detached("x", ["sh", "-c", "exec sleep 60"], self.tmp, log, {})
        self.assertTrue(spawned.how.startswith("its own session"))
        self.assertEqual(hostos.Spawned.from_json(spawned.to_json()), spawned)
        self.assertEqual(hostos.spawned_pid(spawned), spawned.pid)
        self.assertEqual(hostos.spawned_pid(hostos.Spawned("x", spawned.pid, boot=spawned.boot - 1)), 0)  # rebooted since
        self.assertEqual(hostos.spawned_pid(hostos.Spawned("")), 0)  # nothing recorded: nothing runs
        watch = hostos.watch_exit(spawned.pid)
        assert watch is not None
        self.assertFalse(hostos.watch_exit(spawned.pid).wait(0.2))  # type: ignore[union-attr]  # not yet, within that
        ended = threading.Thread(target=watch.wait)
        ended.start()
        ended.join(0.3)
        self.assertTrue(ended.is_alive())  # it runs: no answer yet, and no look again either
        os.kill(spawned.pid, 15)
        ended.join(10)
        self.assertFalse(ended.is_alive())
        for _ in range(100):  # reaped by the starter's thread
            if not hostos.spawned_pid(spawned):
                break
            threading.Event().wait(0.05)
        self.assertEqual(hostos.spawned_pid(spawned), 0)
        self.assertIsNone(hostos.watch_exit(spawned.pid))  # gone: nothing to wait for

    def test_every_os_that_finds_tools_knows_where_a_browser_lives(self):
        for os_name in hostos.TOOL_DIRS:
            with self.subTest(os_name):
                self.assertTrue(hostos.BROWSERS.get(os_name))

    def test_a_browser_is_the_override_else_the_first_of_this_os_that_exists(self):
        folder = self.tmp / "apps"
        folder.mkdir()
        first, second = folder / "sf-browser-a", folder / "sf-browser-b"
        for exe in (first, second):
            exe.write_text("#!/bin/sh\n")
            exe.chmod(0o755)
        plain = folder / "sf-not-executable"
        plain.write_text("")
        table = {"testos": [str(plain), "sf-no-such-browser", "sf-browser-b", str(first)]}
        with mock.patch.object(hostos, "PLATFORM", "testos"), mock.patch.object(hostos, "BROWSERS", table), \
                mock.patch.object(hostos, "TOOL_DIRS", {}), mock.patch.dict(os.environ, {"PATH": str(folder)}):
            self.assertEqual(hostos.find_browser(), str(second))  # a non-executable path and a missing command skipped
            self.assertEqual(hostos.find_browser(str(first)), str(first))  # the override wins
            self.assertEqual(hostos.find_browser("sf-browser-a"), str(first))  # an override command, on PATH
            self.assertIsNone(hostos.find_browser(str(plain)))  # an absolute path must be executable
            self.assertIsNone(hostos.find_browser("sf-no-such-browser"))  # the override alone is tried
        with mock.patch.object(hostos, "PLATFORM", "plan9"):
            self.assertIsNone(hostos.find_browser())

    def test_a_service_is_written_under_its_label_and_read_back(self):
        for os_name, sm in hostos.MANAGERS.items():
            with self.subTest(os_name):
                files = sm.render(SVC)
                self.assertTrue(files)
                for name in files:
                    self.assertTrue(name.startswith(SVC.label) and Path(name).suffix in sm.suffixes, name)
                folder = sm.folder(self.tmp / os_name)
                folder.mkdir(parents=True)
                for name, content in files.items():
                    (folder / name).write_bytes(content)
                self.assertEqual(sm.env(SVC.label, folder), SVC.env)  # what it runs with, read back exactly
                self.assertEqual(sm.env("com.example.none", folder), {})

    def test_start_says_why_it_failed_and_stop_reaches_each_of_its_files(self):
        for os_name, sm in hostos.MANAGERS.items():
            with self.subTest(os_name), mock.patch.object(hostos.time, "sleep", lambda s: None):
                gone = Recorded({("launchctl", "print"): 113})
                self.assertEqual(sm.start(SVC.label, self.tmp, gone), "")
                failing = Recorded({("launchctl", "print"): 113, ("launchctl", "bootstrap"): 37,
                                    ("systemctl", "--user", "restart"): 1})  # fmt: skip
                self.assertIn("said no", sm.start(SVC.label, self.tmp, failing))
                for suffix in sm.suffixes:
                    self.assertTrue(any(SVC.label in " ".join(c) for c in sm.stop_commands(SVC.label, suffix)))

    def test_install_writes_starts_and_leaves_an_unchanged_one_alone(self):
        for os_name, sm in hostos.MANAGERS.items():
            with self.subTest(os_name), mock.patch.object(hostos, "PLATFORM", os_name), \
                    mock.patch.object(hostos.shutil, "which", lambda t: "/bin/" + t), \
                    mock.patch.object(hostos, "_home", lambda: self.tmp / os_name), \
                    mock.patch.object(hostos.time, "sleep", lambda s: None):
                run = Recorded({("launchctl", "print"): 113})
                svc = hostos.Service("com.example.x", "x", ["x"], self.tmp, self.tmp / "logs" / "x.log")
                self.assertEqual(hostos.install(svc, run), f"{sm.name} com.example.x")
                self.assertTrue(hostos.installed("com.example."))
                running = Recorded()
                self.assertIsNone(hostos.install(svc, running, unchanged_ok=True))
                self.assertEqual(hostos.remove("com.example.x", Recorded()), f"stopped {sm.name} com.example.x")
                self.assertEqual(hostos.installed("com.example."), [])

    def test_a_tool_is_found_on_path_else_in_this_os_app_folders(self):
        for os_name in hostos.TOOL_DIRS:
            home = self.tmp / os_name
            first = hostos.TOOL_DIRS[os_name][0]
            folder = home / first[2:] if first.startswith("~/") else self.tmp / "apps" / os_name
            folder.mkdir(parents=True)
            tool = folder / "sf-demo-tool"
            tool.write_text("#!/bin/sh\n")
            tool.chmod(0o755)
            dirs = {os_name: [str(folder) if not first.startswith("~/") else first]}
            with self.subTest(os_name), mock.patch.object(hostos, "PLATFORM", os_name), \
                    mock.patch.object(hostos, "_home", lambda home=home: home), \
                    mock.patch.object(hostos, "TOOL_DIRS", dirs), mock.patch.dict(os.environ, {"PATH": "/nonexistent"}):
                self.assertEqual(hostos.find_tool("sf-demo-tool"), str(tool))
                self.assertIsNone(hostos.find_tool("sf-no-such-tool"))
                self.assertEqual(hostos.find_tool("sh"), shutil.which("sh", path="/nonexistent") or None)  # PATH is empty
            with self.subTest(os_name, on="path"), mock.patch.dict(os.environ, {"PATH": str(folder)}):
                self.assertEqual(hostos.find_tool("sf-demo-tool"), str(tool))

    def test_an_os_it_does_not_know_says_so_in_words(self):
        with mock.patch.object(hostos, "PLATFORM", "plan9"):
            self.assertIsNone(hostos.manager())
            with self.assertRaises(RuntimeError) as caught:
                hostos.install(SVC, Recorded())
            self.assertIn("plan9", str(caught.exception))
            self.assertIsNone(hostos.keep_awake(1))
            self.assertEqual(hostos.sleeps_anyway(Recorded()), "")
            self.assertIsNone(hostos.memory_bytes())
            with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertFalse(hostos.notify("Title", "words"))
            self.assertEqual(out.getvalue().strip(), "Title: words")

    def test_a_notification_runs_this_os_tool_or_is_printed(self):
        for os_name in hostos.NOTIFIERS:
            with self.subTest(os_name), mock.patch.object(hostos, "PLATFORM", os_name), \
                    mock.patch.object(hostos.shutil, "which", lambda t: "/bin/" + t):
                run = Recorded()
                self.assertTrue(hostos.notify('A "title"', "done", run))
                (call,) = run.calls
                self.assertEqual(call, hostos.NOTIFIERS[os_name]('A "title"', "done"))
                self.assertIn("done", " ".join(call))
                with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                    self.assertFalse(hostos.notify("T", "m", Recorded({(call[0],): 1})))  # it failed: printed
                self.assertIn("T: m", out.getvalue())

    def test_a_hold_only_holds_and_waking_a_mac_from_a_dark_wake_is_asked_for_apart(self):
        for os_name in hostos.KEEP_AWAKE:
            with self.subTest(os_name), mock.patch.object(hostos, "PLATFORM", os_name), \
                    mock.patch.object(hostos.shutil, "which", lambda t: "/bin/" + t):
                isolation.STARTED.clear()  # what a test asks hostos to start is recorded, never started
                hostos.keep_awake(42)
                self.assertEqual(isolation.STARTED, [hostos.KEEP_AWAKE[os_name](42)])  # no wake: the display stays off
                isolation.STARTED.clear()
                hostos.wake_up()
                wake = hostos.WAKE_UP[os_name]
                self.assertEqual(isolation.STARTED, [wake] if wake else [])
        # macOS: -u ends a dark wake; -s holds through one (AC), -i holds off idle sleep from a full wake
        self.assertEqual(hostos.WAKE_UP["darwin"][:2], ["caffeinate", "-u"])
        self.assertEqual(hostos.KEEP_AWAKE["darwin"](42), ["caffeinate", "-s", "-i", "-w", "42"])
        self.assertIsNone(hostos.WAKE_UP["linux"])  # a Linux machine that runs code is awake
        self.assertIn("--what=idle:sleep", hostos.KEEP_AWAKE["linux"](42))

    def test_on_battery_a_mac_says_a_hold_may_not_hold_and_on_ac_says_nothing(self):
        ac = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t80%; AC attached; not charging present: true"
        battery = "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t55%; discharging; 4:10 remaining"
        with mock.patch.object(hostos, "PLATFORM", "darwin"):
            for said, expected in ((ac, False), (battery, True), ("pmset: no such thing", False)):
                asked = []
                with self.subTest(said[:30]):
                    words = hostos.sleeps_anyway(lambda argv: (asked.append(argv), (0, said))[1])
                    self.assertEqual(asked, [["pmset", "-g", "batt"]])
                    self.assertEqual("on battery" in words, expected)
                    self.assertEqual(bool(words), expected)
        with mock.patch.object(hostos, "PLATFORM", "linux"):  # systemd-inhibit holds on battery too
            run = Recorded()
            self.assertEqual(hostos.sleeps_anyway(run), "")
            self.assertEqual(run.calls, [])

    def test_each_os_reads_its_own_record_of_the_last_sleep_and_one_with_none_says_so(self):
        darwin = hostos.SLEEP_RECORD["darwin"]
        said = ("{ sec = 1798142167, usec = 730408 } Thu Dec 24 21:56:07 2026\n"
                "{ sec = 1798142409, usec = 852315 } Thu Dec 24 22:00:09 2026")
        asked: list[list[str]] = []
        got = darwin(lambda argv: (asked.append(argv), (0, said))[1])
        self.assertEqual(asked, [["sysctl", "-n", "kern.sleeptime", "kern.waketime"]])
        self.assertEqual((got.began, got.ended), (1798142167.730408, 1798142409.852315))
        self.assertEqual(darwin(lambda argv: (0, said)).mark, got.mark)  # one sleep, one mark, whoever reads it
        never = "{ sec = 0, usec = 0 } Thu Jan  1 01:00:00 1970\n{ sec = 0, usec = 0 } Thu Jan  1 01:00:00 1970"
        self.assertIsNone(darwin(lambda argv: (0, never)))  # no sleep since boot
        self.assertIsNone(darwin(lambda argv: (1, "unknown oid")))
        linux = hostos.SLEEP_RECORD["linux"]
        self.assertEqual(linux(lambda argv: (0, "b00t\n3")), hostos.LastSleep("b00t:3"))  # a count: no times kept
        self.assertIsNone(linux(lambda argv: (0, "b00t\n0")))
        self.assertIsNone(linux(lambda argv: (1, "No such file or directory")))
        with mock.patch.object(hostos, "PLATFORM", "plan9"):
            self.assertFalse(isolation._real_knows_sleep())
            self.assertIsNone(isolation._real_last_sleep(Recorded()))  # unknown: never guessed from clocks

    def test_a_running_job_is_left_running_when_asked_not_to_restart_it(self):
        run = Recorded()
        hostos.Systemd().start("com.example.w", self.tmp, run, restart=False)
        self.assertEqual(run.calls[-1], ["systemctl", "--user", "start", "com.example.w.service"])  # no-op if running
        run = Recorded()
        hostos.Systemd().start("com.example.w", self.tmp, run)
        self.assertEqual(run.calls[-1], ["systemctl", "--user", "restart", "com.example.w.service"])

    def test_opening_uses_this_os_opener_and_says_when_there_is_none(self):
        for os_name, opener in hostos.OPENERS.items():
            with self.subTest(os_name), mock.patch.object(hostos, "PLATFORM", os_name), \
                    mock.patch.object(hostos.shutil, "which", lambda t: "/bin/" + t):
                run = Recorded()
                self.assertTrue(hostos.open_target("https://x", run))
                self.assertEqual(run.calls, [[*opener, "https://x"]])
                self.assertFalse(hostos.open_target("https://x", Recorded({(opener[0],): 1})))
        with mock.patch.object(hostos.shutil, "which", lambda t: None):
            self.assertFalse(hostos.open_target("https://x", Recorded()))  # no desktop: never a terminal browser

    def test_a_terminal_runs_the_line_in_a_new_window_of_this_os_or_says_it_cannot(self):
        line = 'cd \'/my work\' && say "hi" \\ there'
        for os_name, terminal in hostos.TERMINALS.items():
            with self.subTest(os_name), mock.patch.object(hostos, "PLATFORM", os_name), \
                    mock.patch.object(hostos.shutil, "which", lambda t: "/bin/" + t):
                run = Recorded()
                self.assertTrue(hostos.open_terminal(line, run))
                self.assertEqual(run.calls, [terminal.argv(line)])
                self.assertFalse(hostos.open_terminal(line, Recorded({(terminal.argv(line)[0],): 1})))  # it failed
            with self.subTest(os_name, tool="missing"), mock.patch.object(hostos, "PLATFORM", os_name), \
                    mock.patch.object(hostos.shutil, "which", lambda t: None):
                run = Recorded()
                self.assertFalse(hostos.open_terminal(line, run))
                self.assertEqual(run.calls, [])
        with mock.patch.object(hostos, "PLATFORM", "plan9"):
            self.assertFalse(hostos.open_terminal(line, Recorded()))

    def test_a_quote_or_backslash_in_the_line_reaches_the_shell_as_it_was(self):
        line = 'cd \'/my work\' && say "hi" \\ there'
        script = hostos.TERMINALS["darwin"].argv(line)[2]
        # AppleScript's string: every backslash and quote escaped, so it ends where the line ends
        self.assertEqual(script, 'tell application "Terminal" to do script "cd \'/my work\' && say \\"hi\\" \\\\ there"')
        self.assertEqual(hostos.TERMINALS["linux"].argv(line)[-3:], ["sh", "-c", line])

    def test_a_window_is_open_once_its_line_runs_and_one_that_fails_at_once_is_reported(self):
        """No settling time: the line says it ran (a pipe it opens), or the window's command ends and says how."""
        pid_file = self.tmp / "pid"

        def opened(argv) -> bool:
            with mock.patch.dict(hostos.TERMINALS, {hostos.PLATFORM: hostos.Terminal(argv, window=True)}), \
                    mock.patch.object(hostos.shutil, "which", lambda t: "/bin/" + t):
                return hostos.open_terminal(f'echo $$ > "{pid_file}"')

        started = time.monotonic()
        self.assertTrue(opened(lambda line: ["sh", "-c", f"{line}; exec sleep 30"]))  # the window stays: it ran
        self.assertLess(time.monotonic() - started, 10)
        os.kill(int(pid_file.read_text()), signal.SIGTERM)
        self.assertFalse(opened(lambda line: ["sh", "-c", "exit 3"]))  # ended at once, failed, its line never ran
        self.assertTrue(opened(lambda line: ["true"]))  # handed on: the command ended well
        self.assertFalse(opened(lambda line: [str(self.tmp / "no-such-program")]))

    @unittest.skipIf(isolation.IN_A_RUN, "a flow step's box refuses reading the machine's memory size")
    def test_this_machine_reads_its_own_size_and_name(self):
        self.assertTrue(hostos.system())
        self.assertTrue(hostos.hostname())
        if hostos.PLATFORM in hostos.MEMORY:
            self.assertGreater(hostos.memory_bytes() or 0, 0)


if __name__ == "__main__":
    unittest.main()
