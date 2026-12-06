"""The engine's tests run on a state folder of their own, never the user's (`~/.local/state/software-factory`):
the run log, the tasks projection, worktrees and outputs that the installed engine, Desk and `factory` CLI use. Set
here, when the package is imported, before any test module imports `engine.factory`; a test that wants a folder of
its own still sets FACTORY_ENGINE_STATE (or FACTORY_RUNS_DB) itself."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile

STATE = tempfile.mkdtemp(prefix="factory-engine-test-state-")
atexit.register(shutil.rmtree, STATE, True)
os.environ["FACTORY_ENGINE_STATE"] = STATE
for _name in ("FACTORY_RUNS_DB", "FACTORY_TASKS_DB"):  # an override in the user's shell names the user's files
    os.environ.pop(_name, None)
