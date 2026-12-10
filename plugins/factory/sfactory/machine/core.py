"""The core of setting up and leaving a machine (docs/designs/machines.md): the stages and their order, a step, a
part, the `Kind` interface every framework implements, and the host steps act through. Framework-free: no kind,
no Docker, no service manager is named here.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .. import hostos

SETUP = "setup"
TEARDOWN = "teardown"
STAGES = {  # the factory's order; a stage with nothing to do is skipped
    SETUP: ("tools", "check", "checkout", "join", "install", "start", "resume", "record"),
    TEARDOWN: ("pause", "backup", "stop", "remove", "retire", "forget"),
}
ROLES = ("production", "dev")  # what a project's part on a machine is
FACTORY = "factory"  # the factory's own part


class MachineError(ValueError):
    """A part, a setting or a step that can't be used, in words."""


class StepFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class Done:
    code: int
    out: str = ""
    err: str = ""


class Host:
    """What steps act through: commands and files on this machine. Tests give a stand-in that records instead."""

    platform = hostos.PLATFORM
    home = Path.home()

    def run(self, argv: list[str], cwd: Path | None = None, env: dict[str, str] | None = None,
            stdout: Path | None = None, input: str | None = None, tty: bool = False) -> Done:
        """`input` goes to its stdin; `tty`: only its stdout is captured, so it can ask the person (a password)."""
        full = dict(os.environ, **(env or {}))
        if tty:
            proc = subprocess.run(argv, cwd=cwd, env=full, stdout=subprocess.PIPE, text=True)
            return Done(proc.returncode, proc.stdout)
        if stdout is not None:
            stdout.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(stdout, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                proc = subprocess.run(argv, cwd=cwd, env=full, stdout=f, stderr=subprocess.PIPE, text=True)
            return Done(proc.returncode, "", proc.stderr)
        proc = subprocess.run(argv, cwd=cwd, env=full, input=input, capture_output=True, text=True)
        return Done(proc.returncode, proc.stdout, proc.stderr)

    def sh(self, command: str, cwd: Path | None = None, env: dict[str, str] | None = None) -> Done:
        """A project's own command: its output goes straight to the person, as it would in their terminal."""
        proc = subprocess.run(["sh", "-c", command], cwd=cwd, env=dict(os.environ, **(env or {})), text=True)
        return Done(proc.returncode)

    def ok(self, command: str) -> bool:
        """A check: `sh -c command` succeeds, saying nothing."""
        return subprocess.run(["sh", "-c", command], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0

    def exists(self, path: Path) -> bool:
        return path.exists()

    def which(self, tool: str) -> bool:
        return shutil.which(tool) is not None

    def glob(self, folder: Path, pattern: str) -> list[Path]:
        return sorted(folder.glob(pattern)) if folder.is_dir() else []

    def copy(self, src: Path, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    def remove(self, path: Path) -> None:
        path.unlink(missing_ok=True)

    def mkdir(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)


def must(done: Done, what: str) -> Done:
    """A step's command must succeed: StepFailed with the end of what it said otherwise."""
    if done.code:
        said = (done.err or done.out).strip()[-1500:]
        raise StepFailed(f"{what} failed (exit {done.code})" + (f":\n{said}" if said else ""))
    return done


@dataclass(frozen=True)
class Step:
    stage: str
    says: str  # what it does, in words: the dry run prints exactly this
    run: Callable[[Host], None]
    piece: str = ""  # the piece it belongs to ("" for the part's own steps)


@dataclass(frozen=True)
class Piece:
    name: str
    kind: str
    settings: dict[str, Any]


@dataclass
class Part:
    """One thing a machine hosts: `factory`, `<owner>/<repo>:production` or `<owner>/<repo>:dev`."""

    id: str
    checkout: Path | None = None  # a project's checkout on this machine
    backups: Path | None = None  # where this run's backups of the part go
    machine: str = ""  # this machine's fleet id
    pieces: list[Piece] = field(default_factory=list)
    skip: tuple[str, ...] = ()
    options: dict[str, str] = field(default_factory=dict)  # the factory part: role, join URL, id, code

    @property
    def project(self) -> str:
        return self.id.rsplit(":", 1)[0] if self.id != FACTORY else ""

    @property
    def role(self) -> str:
        return self.id.rsplit(":", 1)[1] if self.id != FACTORY else FACTORY

    def env(self) -> dict[str, str]:
        """What a project's own command sees."""
        return {"FACTORY_MACHINE": self.machine, "FACTORY_PART": self.id,
                "FACTORY_BACKUPS": str(self.backups or "")}

    def piece(self, name: str) -> Piece:
        for p in self.pieces:
            if p.name == name:
                return p
        raise MachineError(f"{self.id}: no piece {name!r}")


def parse_part(text: str) -> str:
    """A part's id as typed: `factory`, or `<owner>/<repo>:production|dev`."""
    if text == FACTORY:
        return text
    project, _, role = text.rpartition(":")
    owner, _, repo = project.partition("/")
    if not owner or not repo or "/" in repo or role not in ROLES:
        raise MachineError(f"{text!r} is not a part: factory, or <owner>/<repo>:{'|'.join(ROLES)}")
    return text


class Kind(Protocol):
    """One framework's life on a machine (docs/designs/machines.md §4). A kind is one module in `kinds/`, registered
    in `kinds.KINDS`, and passes the conformance suite (tests/test_machine_kinds.py)."""

    name: str
    keys: dict[str, str]  # its settings and what each means; `kind` is implied, anything else is refused

    def parse(self, raw: dict[str, Any], where: str, before: dict[str, Piece]) -> dict[str, Any]:
        """Its settings, checked (MachineError naming `where`); `before` are the part's pieces listed before it."""
        ...

    def steps(self, piece: Piece, direction: str, part: Part, host: Host) -> list[Step]:
        """Its steps for `direction`, each tagged with a stage of that direction. Building them only reads."""
        ...


def known(raw: dict[str, Any], keys: dict[str, str], where: str) -> None:
    unknown = sorted(set(raw) - set(keys) - {"kind"})
    if unknown:
        raise MachineError(f"{where}: unknown {', '.join(unknown)} (known: {', '.join(sorted(keys))})")


def strings(raw: dict[str, Any], key: str, where: str) -> list[str]:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise MachineError(f"{where}.{key}: a list of non-empty strings")
    return list(value)


def text(raw: dict[str, Any], key: str, where: str, required: bool = False, default: str = "") -> str:
    value = raw.get(key, default)
    if not isinstance(value, str) or (required and not value.strip()):
        raise MachineError(f"{where}.{key}: " + ("required, " if required else "") + "a string")
    return value


def ordered(steps: list[Step], direction: str) -> list[Step]:
    """Steps in the factory's stage order; within a stage, in the order given."""
    rank = {s: i for i, s in enumerate(STAGES[direction])}
    bad = [s for s in steps if s.stage not in rank]
    if bad:
        raise MachineError(f"a {direction} step in stage {bad[0].stage!r} (stages: {', '.join(STAGES[direction])})")
    return sorted(steps, key=lambda s: rank[s.stage])  # sorted() is stable
