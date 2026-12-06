"""The engine's tests never resolve the user's state folder: engine/tests/__init__.py points it at a temp one."""

from __future__ import annotations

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

    def test_engine_toml_and_the_builds_are_the_tests_own_so_no_test_flips_the_real_spend_switch(self):
        for path in (install.SETTINGS, install.CONFIG_DIR, install.SHARE):
            self.assertTrue(Path(path).resolve().is_relative_to(Path(STATE).resolve()), path)


if __name__ == "__main__":
    unittest.main()
