"""The engine's tests run on a state folder of their own, never the user's (`~/.local/state/solo`): the run log, the
tasks projection, worktrees, outputs, engine.toml (the spend switch), the builds and the user's factory.toml that the
installed engine, Desk and `factory` CLI use. Set here, when the package is imported, before any test module imports
`engine.factory`, by the plain tests' own isolation (tests/isolation.py): one module, imported once, so a test module
that imports a helper of the plain tests later keeps this state. A test that wants a folder of its own still sets
FACTORY_ENGINE_STATE (or FACTORY_RUNS_DB) itself."""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
from isolation import IN_A_RUN, STATE  # noqa: E402

os.environ.pop("FACTORY_CODE", None)  # a run pins it to the engine's build: the tests run the code under test

__all__ = ["IN_A_RUN", "STATE"]
