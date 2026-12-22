"""The engine's tests run on a state folder of their own, never the user's (`~/.local/state/software-factory`):
the run log, the tasks projection, worktrees, outputs, engine.toml (the spend switch) and the builds that the installed engine, Desk and `factory` CLI use. Set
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
os.environ["FACTORY_HOME"] = os.path.join(STATE, "cache")  # the usage store and run logs, not ~/.cache
os.environ.pop("FACTORY_CODE", None)  # a run pins it to the engine's build: the tests run the code under test
# an override in the user's shell names the user's files; a run names the interpreter of the build it belongs to
for _name in ("FACTORY_RUNS_DB", "FACTORY_TASKS_DB", "FACTORY_SUPPORT_DB", "FACTORY_ENGINE_PYTHON"):
    os.environ.pop(_name, None)
# the engine's settings (engine.toml: the spend switch, the repos), its builds and the user's factory.toml: the
# tests' own, never the ones the installed engine and the user read
os.environ["FACTORY_ENGINE_CONFIG_DIR"] = os.path.join(STATE, "config")
os.environ["FACTORY_ENGINE_CONFIG"] = os.path.join(STATE, "config", "engine.toml")
os.environ["FACTORY_ENGINE_HOME"] = os.path.join(STATE, "share")
os.environ["FACTORY_USER_CONFIG"] = os.path.join(STATE, "config", "factory.toml")
