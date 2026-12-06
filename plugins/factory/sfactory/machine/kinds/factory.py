"""`factory`: the factory itself on this machine (docs/designs/fleet.md). As the control plane it is the engine and
the Desk: setup installs them, teardown backs them up and uninstalls them (`factory engine backup | uninstall`). As a
member it is the agent: setup joins the fleet, teardown leaves it. The factory's own part only; no project names it."""

from __future__ import annotations

import shlex
from typing import Any

from ... import engine
from ..core import SETUP, Host, MachineError, Part, Piece, Step, StepFailed, known, text

CONTROL_PLANE = "control-plane"
MEMBER = "member"


class Factory:
    name = "factory"
    keys = {
        "role": f"{CONTROL_PLANE} (the engine, the Desk, the schedules) or {MEMBER} (joins a control plane)",
        "url": f"{MEMBER}: the control plane's address",
        "as": f"{MEMBER}: this machine's fleet id",
        "code": f"{MEMBER}: the one-time join code from the control plane (factory engine fleet code)",
    }

    def parse(self, raw: dict[str, Any], where: str, before: dict[str, Piece]) -> dict[str, Any]:
        known(raw, self.keys, where)
        role = text(raw, "role", where, required=True)
        if role not in (CONTROL_PLANE, MEMBER):
            raise MachineError(f"{where}.role: {CONTROL_PLANE} or {MEMBER}")
        return {"role": role, **{k: text(raw, k, where) for k in ("url", "as", "code")}}

    def steps(self, piece: Piece, direction: str, part: Part, host: Host) -> list[Step]:
        s, cli = piece.settings, str(engine.FACTORY / "home" / "bin" / "factory")
        if direction == SETUP:
            steps = [Step("check", "Python 3.11+, git and gh are here", _tools(s["role"]), piece.name)]
            if s["role"] == CONTROL_PLANE:
                steps.append(Step("install", "factory engine install (Temporal, the worker, the Desk)",
                                  _cli([cli, "engine", "install"]), piece.name))
            else:
                missing = [k for k in ("url", "as", "code") if not s[k]]
                if missing:
                    raise MachineError(f"joining the fleet needs --join URL --as ID --code CODE (missing {', '.join(missing)})")
                steps.append(Step("install", f"factory fleet join {s['url']} --as {s['as']}",
                                  _cli([cli, "fleet", "join", s["url"], "--as", s["as"], "--code", s["code"]]), piece.name))
            return steps
        if s["role"] == CONTROL_PLANE:
            return [Step("backup", f"factory engine backup --to {part.backups}",
                         _cli([cli, "engine", "backup", "--to", str(part.backups)]), piece.name),
                    Step("remove", "factory engine uninstall --no-backup (every engine service, container, volume, "
                         "build, state and config file; machines that joined it lose their control plane)",
                         _cli([cli, "engine", "uninstall", "--no-backup"]), piece.name)]
        return [Step("remove", "factory fleet leave (its agent stops and its token goes; remove it on the control "
                     "plane with factory engine fleet remove)", _cli([cli, "fleet", "leave"]), piece.name)]


def installed_role() -> str:
    """The factory's role here as installed: the engine's build makes it the control plane, a machine token a member."""
    if engine.current_build():
        return CONTROL_PLANE
    if (engine.CONFIG_DIR / "machine.token").is_file():
        return MEMBER
    return ""


def _tools(role: str):
    def run(host: Host) -> None:
        missing = [t for t in ("git", "gh") if not host.which(t)]
        if role == CONTROL_PLANE and not host.which("docker"):
            missing.append("docker")
        if missing:
            raise StepFailed(f"missing: {', '.join(missing)} (macOS: brew install {' '.join(missing)}; Linux: the "
                             "distribution's packages, gh from cli.github.com)")
        if host.run(["gh", "auth", "status"]).code:
            raise StepFailed("gh is not logged in: gh auth login")
    return run


def _cli(argv: list[str]):
    def run(host: Host) -> None:  # its output is the person's to read as it goes (an install pulls images)
        done = host.sh(shlex.join(argv))
        if done.code:
            raise StepFailed(f"factory {' '.join(argv[1:3])} failed (exit {done.code})")
    return run
