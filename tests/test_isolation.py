"""No test may resolve the user's own state folder (~/.local/state/software-factory): the installed engine, Desk and
`factory` CLI on this machine read it, and a test that writes there (a run log in another schema, a task) breaks
them. tests/isolation.py and engine/tests/__init__.py point the state at a temp folder; this checks they do, and
that every test module takes it before it imports the factory."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import engine, runlog  # noqa: E402
from sfactory.tasks import store  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
USERS = Path("~/.local/state/software-factory").expanduser()


class Isolation(unittest.TestCase):
    def test_the_run_log_the_tasks_and_the_engine_state_resolve_outside_the_users_state(self):
        for path in (runlog.db_path(), store.db_path(), engine.state_dir()):
            self.assertFalse(path.resolve().is_relative_to(USERS.resolve()), path)
            self.assertTrue(path.resolve().is_relative_to(Path(isolation.STATE).resolve()), path)

    def test_every_test_module_takes_the_isolation_before_the_factory(self):
        for path in sorted((ROOT / "tests").glob("test_*.py")):
            text = path.read_text()
            first_factory = re.search(r"^(from|import) (sfactory|skillcheck|test_)", text, re.M)
            taken = re.search(r"^import isolation\b", text, re.M)
            self.assertIsNotNone(taken, f"{path.name} doesn't import isolation")
            if first_factory:
                self.assertLess(taken.start(), first_factory.start(), f"{path.name} imports the factory first")

    def test_the_engines_tests_take_it_when_their_package_loads(self):
        text = (ROOT / "engine" / "tests" / "__init__.py").read_text()
        self.assertIn('os.environ["FACTORY_ENGINE_STATE"] = STATE', text)
        self.assertIn("FACTORY_RUNS_DB", text)


if __name__ == "__main__":
    unittest.main()
