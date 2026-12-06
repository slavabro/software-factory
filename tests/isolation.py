"""Every test runs on a state folder of its own, never the user's (`~/.local/state/software-factory`): the run log,
the tasks projection, worktrees and outputs that a running engine, Desk or `factory` CLI on this machine uses.
Imported first by every test module (tests/test_isolation.py checks it), before any `sfactory` module reads where
its state is. A test that wants a folder of its own still sets FACTORY_ENGINE_STATE (or FACTORY_RUNS_DB) itself."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile

STATE = tempfile.mkdtemp(prefix="factory-test-state-")
atexit.register(shutil.rmtree, STATE, True)
os.environ["FACTORY_ENGINE_STATE"] = STATE
for name in ("FACTORY_RUNS_DB", "FACTORY_TASKS_DB"):  # an override in the user's shell names the user's files
    os.environ.pop(name, None)
# the engine's settings (engine.toml: the spend switch, the repos), its builds and the user's factory.toml: the
# tests' own, never the ones the installed engine and the user read
os.environ["FACTORY_ENGINE_CONFIG_DIR"] = os.path.join(STATE, "config")
os.environ["FACTORY_ENGINE_CONFIG"] = os.path.join(STATE, "config", "engine.toml")
os.environ["FACTORY_ENGINE_HOME"] = os.path.join(STATE, "share")
os.environ["FACTORY_USER_CONFIG"] = os.path.join(STATE, "config", "factory.toml")
