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
        users = Path("~/.local/state/software-factory").expanduser().resolve()
        for path in (runlog.db_path(), tasks_store.db_path(), EngineSettings().state):
            self.assertFalse(Path(path).expanduser().resolve().is_relative_to(users), path)
        self.assertTrue(runlog.db_path().resolve().is_relative_to(Path(STATE).resolve()))

    def test_a_support_log_or_an_engine_named_outside_is_not_what_a_test_sees(self):
        outside = Path("~/.local/state/software-factory/support.db").expanduser()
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


if __name__ == "__main__":
    unittest.main()
