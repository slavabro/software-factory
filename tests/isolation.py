"""Every test runs on a state folder of its own, never the user's (`~/.local/state/solo`): the run log,
the tasks projection, worktrees and outputs that a running engine, Desk or `factory` CLI on this machine uses.
Imported first by every test module (tests/test_isolation.py checks it), before any `sfactory` module reads where
its state is. A test that wants a folder of its own still sets FACTORY_ENGINE_STATE (or FACTORY_RUNS_DB) itself."""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import unittest

# The tests may run inside a flow step (an agent proving its build runs `factory verify`), whose environment names its run: a test
# that asks "am I inside a flow step?" must get the answer it sets up, not the one it was launched under. What a run's environment
# sets is cleared before any module reads it; IN_A_RUN keeps whether the tests were launched from one, for the few that need the host
# (the processes, the memory) and cannot have it inside a box.
RUN_VARS = ("FACTORY_RUN", "FACTORY_FLOW_RUN", "FACTORY_TARGET", "FACTORY_SUBJECT", "FACTORY_BRANCH", "FACTORY_REPORT",
            "FACTORY_DEFAULT_BRANCH", "FACTORY_ATTEMPT", "FACTORY_OUT", "FACTORY_ENGINE_PYTHON")
IN_A_RUN = any(os.environ.get(name) for name in RUN_VARS)
for name in [*RUN_VARS, *(n for n in os.environ if n.startswith(("FACTORY_IN_", "FACTORY_DATA_")))]:
    os.environ.pop(name, None)

STATE = tempfile.mkdtemp(prefix="factory-test-state-")
atexit.register(shutil.rmtree, STATE, True)
os.environ["FACTORY_ENGINE_STATE"] = STATE
os.environ["FACTORY_HOME"] = os.path.join(STATE, "cache")  # the usage store and run logs, not ~/.cache
# a run pins it to the engine's build: the tests run the code under test. A pin to this checkout's own code is that code
# (the engine's tests import helpers from here after `engine.factory` pinned their tree to it), so it stays.
_OWN = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "plugins", "factory")
if os.path.realpath(os.environ.get("FACTORY_CODE") or os.devnull) != _OWN:
    os.environ.pop("FACTORY_CODE", None)
for name in ("FACTORY_RUNS_DB", "FACTORY_TASKS_DB", "FACTORY_SUPPORT_DB", "FACTORY_LANE_DB"):  # an override in the user's shell names the user's files
    os.environ.pop(name, None)
# the engine's settings (engine.toml: the spend switch, the repos), its builds and the user's factory.toml: the
# tests' own, never the ones the installed engine and the user read
os.environ["FACTORY_ENGINE_CONFIG_DIR"] = os.path.join(STATE, "config")
os.environ["FACTORY_ENGINE_CONFIG"] = os.path.join(STATE, "config", "engine.toml")
os.environ["FACTORY_ENGINE_HOME"] = os.path.join(STATE, "share")
os.environ["FACTORY_USER_CONFIG"] = os.path.join(STATE, "config", "factory.toml")


# No test starts a hold on this machine: caffeinate lights a Mac's display and keeps it awake, systemd-inhibit holds a
# session. What a test asks sfactory/hostos.py to start to keep the machine awake or wake it is recorded here instead,
# and nothing starts (hostos has no state to read, so it is imported now; tests/test_isolation.py checks it).
STARTED: list[list[str]] = []
if _OWN not in sys.path:
    sys.path.insert(0, _OWN)
from sfactory import hostos as _hostos  # noqa: E402

_hostos._start = lambda cmd: STARTED.append(list(cmd))  # type: ignore[assignment]  # recorded; None: nothing held

# No test reads this machine's own record of its sleep: a real nap during a test would change what it sees. The
# machine a test runs on has a record and never slept, until the test says it did (`slept`).
SLEPT: list[_hostos.LastSleep] = []
_real_last_sleep, _real_knows_sleep = _hostos.last_sleep, _hostos.knows_sleep
_hostos.last_sleep = lambda run=_hostos.run_here: SLEPT[-1] if SLEPT else None  # type: ignore[assignment]
_hostos.knows_sleep = lambda: True  # type: ignore[assignment]


def slept(began: float, ended: float) -> None:
    """The machine slept from `began` to `ended` (wall-clock seconds), as its OS would record it."""
    SLEPT.append(_hostos.LastSleep(f"test-{len(SLEPT)}-{began}-{ended}", began, ended))


def need_node() -> None:
    """Node runs the pages' own scripts. Where it is missing the test is skipped, except in CI, where it must be there."""
    if not shutil.which("node"):
        if os.environ.get("CI"):
            raise AssertionError("node is needed in CI: the pages' scripts are run by it")
        raise unittest.SkipTest("node is needed to run the pages' scripts")
