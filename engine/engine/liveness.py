"""What a running activity is doing, as the faces read it: its heartbeat's details (ops.run_heard reads them from
Temporal's pending activity), the one record of it."""

from __future__ import annotations

import contextlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def heard(what: str, log: Path | None = None, **more: Any) -> dict[str, Any]:
    """A heartbeat's details: `what` the activity does, and when it was last heard (`at`, as the run log writes a
    time): its log's last write, so a command that runs on with nothing to say shows how long it has been quiet."""
    out: dict[str, Any] = {"what": what, "at": "", "overdue": False, "output_bytes": 0}
    if log is not None:
        with contextlib.suppress(OSError):
            st = log.stat()
            out["output_bytes"] = st.st_size
            out["at"] = datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="microseconds")
    return out | more
