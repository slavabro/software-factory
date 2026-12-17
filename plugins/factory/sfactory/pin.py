"""The factory code a process tree runs: $FACTORY_CODE, a plugins/factory folder, when it is pinned to one (the engine
pins everything it starts to its own build). Its readers: `launch` (the code a shell starts) and the runner (the plugin
an agent session loads)."""

from __future__ import annotations

import os

VAR = "FACTORY_CODE"


def code() -> str:
    """The pinned folder; "" when this tree is not pinned (a person's own session keeps what it has installed)."""
    return os.environ.get(VAR, "")
