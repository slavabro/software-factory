"""`host-service`: jobs a project installed in this machine's service manager (sfactory/hostos.py: launchd agents on
macOS, systemd user units on Linux). Teardown keeps a copy of each job's file with the part's backups, then stops the job and deletes
the file. Setup installs none: a project installs its own (its `commands` piece), and teardown removes whatever
matches, so nothing it installed is left behind."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any

from ... import hostos
from ..core import SETUP, Host, MachineError, Part, Piece, Step, known, strings

LABEL = re.compile(r"^[A-Za-z0-9._-]+\*?$")  # a job's label, or a prefix ending in *


class HostService:
    name = "host-service"
    keys = {"labels": "its jobs' labels (launchd label or systemd unit name), exact or ending in *"}

    def parse(self, raw: dict[str, Any], where: str, before: dict[str, Piece]) -> dict[str, Any]:
        known(raw, self.keys, where)
        labels = strings(raw, "labels", where)
        if not labels:
            raise MachineError(f"{where}.labels: at least one label")
        bad = [label for label in labels if not LABEL.match(label) or label == "*"]
        if bad:
            raise MachineError(f"{where}.labels: {bad[0]!r} is not a label or a prefix ending in *")
        return {"labels": labels}

    def steps(self, piece: Piece, direction: str, part: Part, host: Host) -> list[Step]:
        if direction == SETUP:
            return []
        found = jobs(piece.settings["labels"], host)
        if not found:
            return []
        names = ", ".join(label for label, _ in found)
        return [Step("backup", f"keep a copy of the job files of {names}", _keep(found, part), piece.name),
                Step("remove", f"stop and delete {names}", _remove(found), piece.name)]


def _manager(host: Host) -> hostos.ServiceManager | None:
    return hostos.MANAGERS.get(host.platform)


def jobs(patterns: list[str], host: Host) -> list[tuple[str, Path]]:
    """(label, its file) for every installed job that matches."""
    sm = _manager(host)
    if sm is None:
        return []
    found = []
    for path in host.glob(sm.folder(host.home), "*"):
        if path.suffix not in sm.suffixes:
            continue
        label = path.name[: -len(path.suffix)]
        if any(fnmatch.fnmatchcase(label, p) for p in patterns):
            found.append((label, path))
    return found


def _keep(found: list[tuple[str, Path]], part: Part):
    def run(host: Host) -> None:
        for _, path in found:
            host.copy(path, part.backups / "host-services" / path.name)
    return run


def _remove(found: list[tuple[str, Path]]):
    def run(host: Host) -> None:
        sm = _manager(host)
        assert sm is not None  # jobs() found none otherwise
        for label, path in found:
            for cmd in sm.stop_commands(label, path.suffix):
                host.run(cmd)
            host.remove(path)
        for cmd in sm.after_stop():
            host.run(cmd)
    return run
