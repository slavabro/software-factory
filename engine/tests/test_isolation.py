"""The engine's tests never resolve the user's state folder: engine/tests/__init__.py points it at a temp one."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

from engine.factory import install, runlog, tasks_store
from engine.settings import EngineSettings
from tests import STATE


class IsolationTest(unittest.TestCase):
    def test_the_run_log_the_tasks_and_the_engine_state_are_the_tests_own(self):
        """What importing the package sets, read in an interpreter of its own: in this one, the tests that ran before
        (a shard runs any subset of the suite, in any company) may point the state at a folder of their own."""
        code = ("from pathlib import Path; from tests import STATE; from engine.factory import runlog, tasks_store; "
                "from engine.settings import EngineSettings; "
                "print(repr([str(p) for p in (runlog.db_path(), tasks_store.db_path(), EngineSettings().state)]), STATE)")
        out = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        listed, _, state = out.stdout.strip().rpartition(" ")
        paths = [Path(p).expanduser().resolve() for p in __import__("ast").literal_eval(listed)]
        users = Path("~/.local/state/solo").expanduser().resolve()
        for path in paths:
            self.assertFalse(path.is_relative_to(users), path)
        self.assertTrue(paths[0].is_relative_to(Path(state).resolve()), (paths[0], state))

    def test_a_support_log_or_an_engine_named_outside_is_not_what_a_test_sees(self):
        outside = Path("~/.local/state/solo/support.db").expanduser()
        env = {**os.environ, "FACTORY_SUPPORT_DB": str(outside), "FACTORY_ENGINE_PYTHON": "/a/builds/python"}
        code = ("import os; from tests import STATE; from engine.factory import stores; from engine.settings import "
                "EngineSettings; found = stores.path(EngineSettings().state, 'support'); "
                "print(str(found).startswith(STATE), 'FACTORY_ENGINE_PYTHON' in os.environ)")
        out = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], env=env,
                             capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "True False", out.stderr)

    def test_engine_toml_and_the_builds_are_the_tests_own_so_no_test_flips_the_real_spend_switch(self):
        for path in (install.SETTINGS, install.CONFIG_DIR, install.SHARE):
            self.assertTrue(Path(path).resolve().is_relative_to(Path(STATE).resolve()), path)

    def test_a_helper_from_the_plain_tests_keeps_the_engine_tests_state(self):
        """A test module that imports a helper of the plain tests (`tests/`) imports their isolation with it; the state
        every engine test sees afterwards is still this package's, whichever module the runner loaded first."""
        code = ("import os, sys; from tests import STATE; sys.path.insert(0, sys.argv[1]); import test_runlog; "
                "print(os.environ['FACTORY_ENGINE_STATE'] == STATE)")
        out = subprocess.run([sys.executable, "-c", code, str(Path(__file__).resolve().parents[2] / "tests")],
                             cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "True", out.stderr)


if __name__ == "__main__":
    unittest.main()
