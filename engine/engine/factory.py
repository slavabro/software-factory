"""The factory's standard-library package (`sfactory`, in plugins/factory) from this engine's checkout: the runner
and the config reader the activities reuse, so an engine run behaves like one in a session."""

from __future__ import annotations

import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "factory"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

from sfactory import brief, config, cost, events, flow, outputs, runlog, runner, sdlc, sdlcdiff, sources, templates, usage  # noqa: E402,E501
from sfactory import engine as install  # noqa: E402
from sfactory import status  # noqa: E402

__all__ = ["brief", "config", "cost", "events", "flow", "install", "outputs", "runlog", "runner", "sdlc", "sdlcdiff", "sources", "status",
           "templates", "usage"]
