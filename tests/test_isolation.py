"""No test may resolve the user's own state folder (~/.local/state/solo): the installed engine, Desk and
`factory` CLI on this machine read it, and a test that writes there (a run log in another schema, a task) breaks
them. tests/isolation.py and engine/tests/__init__.py point the state at a temp folder; this checks they do, and
that every test module takes it before it imports the factory."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import costconfig, engine, runlog  # noqa: E402
from sfactory.tasks import store  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
USERS = Path("~/.local/state/solo").expanduser()


class Isolation(unittest.TestCase):
    def test_tests_launched_inside_a_flow_step_do_not_inherit_its_run(self):
        import os
        import subprocess
        env = {**os.environ, "FACTORY_RUN": "a-run", "FACTORY_SUBJECT": "7", "FACTORY_IN_BODY": "x", "FACTORY_DATA_TASK": "7",
               "FACTORY_ENGINE_PYTHON": "/a/builds/python"}
        code = ("import sys, os; sys.path.insert(0, 'tests'); import isolation; "
                "print(isolation.IN_A_RUN, [k for k in os.environ if k.startswith('FACTORY_') and k in isolation.RUN_VARS "
                "or k.startswith(('FACTORY_IN_', 'FACTORY_DATA_'))])")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True).stdout.strip()
        self.assertEqual(out, "True []")  # it knows it was launched from a run, and hands every test a clean environment


    def test_the_run_log_the_tasks_and_the_engine_state_resolve_outside_the_users_state(self):
        for path in (runlog.db_path(), store.db_path(), engine.state_dir()):
            self.assertFalse(path.resolve().is_relative_to(USERS.resolve()), path)
            self.assertTrue(path.resolve().is_relative_to(Path(isolation.STATE).resolve()), path)

    def test_a_support_log_named_outside_is_not_the_one_a_test_writes(self):
        import os
        import subprocess
        env = {**os.environ, "FACTORY_SUPPORT_DB": str(USERS / "support.db"), "FACTORY_ENGINE_PYTHON": "/a/builds/python"}
        code = ("import sys, os; sys.path[:0] = ['tests', 'plugins/factory']; import isolation; from pathlib import Path; "
                "from sfactory import engine, stores; found = stores.path(engine.state_dir(), 'support'); "
                "print(found.is_relative_to(isolation.STATE), 'FACTORY_ENGINE_PYTHON' in os.environ)")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "True False", out.stderr)

    def test_the_engines_settings_builds_and_the_users_config_are_the_tests_own(self):
        users = [Path(p).expanduser().resolve() for p in ("~/.config/solo", "~/.local/share/solo")]
        for path in (engine.SETTINGS, engine.CONFIG_DIR, engine.SHARE, costconfig.USER_CONFIG):
            self.assertFalse(any(path.resolve().is_relative_to(u) for u in users), path)
            self.assertTrue(path.resolve().is_relative_to(Path(isolation.STATE).resolve()), path)

    def test_no_test_starts_a_hold_on_this_machine(self):
        """caffeinate lights a Mac's display and holds it awake; systemd-inhibit holds a session: what the tests ask
        sfactory/hostos.py to start is recorded (isolation.STARTED), and no process starts."""
        from sfactory import hostos
        from unittest import mock
        for os_name in hostos.KEEP_AWAKE:
            with self.subTest(os_name), mock.patch.object(hostos, "PLATFORM", os_name), \
                    mock.patch.object(hostos.shutil, "which", lambda t: "/bin/" + t), \
                    mock.patch.object(hostos.subprocess, "Popen", side_effect=AssertionError("a test started a hold")):
                isolation.STARTED.clear()
                self.assertIsNone(hostos.keep_awake(os.getpid()))
                hostos.wake_up()
                self.assertEqual(isolation.STARTED[0], hostos.KEEP_AWAKE[os_name](os.getpid()))

    def test_no_test_reads_this_machines_own_record_of_its_sleep(self):
        """A real nap during a test would change what it sees: the record a test reads is the one it sets."""
        from sfactory import hostos
        from unittest import mock
        with mock.patch.object(hostos, "run_here", side_effect=AssertionError("a test read the machine's record")):
            self.assertTrue(hostos.knows_sleep())
            self.assertIsNone(hostos.last_sleep())  # never slept, until a test says so
            isolation.slept(100.0, 200.0)
            try:
                self.assertEqual((hostos.last_sleep().began, hostos.last_sleep().ended), (100.0, 200.0))
            finally:
                isolation.SLEPT.clear()

    def test_every_test_module_takes_the_isolation_before_the_factory(self):
        for path in sorted((ROOT / "tests").glob("test_*.py")):
            text = path.read_text()
            first_factory = re.search(r"^(from|import) (sfactory|skillcheck|test_)", text, re.M)
            taken = re.search(r"^import isolation\b", text, re.M)
            self.assertIsNotNone(taken, f"{path.name} doesn't import isolation")
            if first_factory:
                self.assertLess(taken.start(), first_factory.start(), f"{path.name} imports the factory first")

    def test_the_engines_tests_take_it_when_their_package_loads(self):
        """engine/tests/__init__.py takes this module's state, so the engine's tests and a helper of these share one."""
        names = ("FACTORY_ENGINE_STATE", "FACTORY_ENGINE_CONFIG", "FACTORY_ENGINE_CONFIG_DIR", "FACTORY_ENGINE_HOME",
                 "FACTORY_USER_CONFIG", "FACTORY_HOME")
        code = ("import os, json; from tests import STATE; "
                f"print(json.dumps([STATE, [os.environ[n] for n in {names!r}], os.environ.get('FACTORY_RUNS_DB')]))")
        env = {**os.environ, "FACTORY_RUNS_DB": str(Path.home() / ".local/state/solo/runs.db")}
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "engine", env=env, capture_output=True, text=True)
        state, paths, runs = json.loads(out.stdout or "null") or self.fail(out.stderr)
        for path in paths:
            self.assertTrue(Path(path).is_relative_to(state), path)
        self.assertIsNone(runs)

if __name__ == "__main__":
    unittest.main()
