"""`compose`: a Docker Compose project. Setup brings it up and waits until it is healthy (bounded by `wait_seconds`); teardown takes it down
and keeps its volumes (its data is a `postgres` piece's backup or the project's own; a volume is never deleted)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core import SETUP, Host, MachineError, Part, Piece, Step, StepFailed, known, must, text


class Compose:
    name = "compose"
    keys = {
        "file": "its compose file, in the checkout",
        "project": "its Compose project name",
        "env_file": "the env file it reads, in the checkout (often a secret)",
        "build": "build its images on start (true or false; default false)",
        "wait_seconds": "how long start waits for it to be healthy before failing (default 600)",
    }

    def parse(self, raw: dict[str, Any], where: str, before: dict[str, Piece]) -> dict[str, Any]:
        known(raw, self.keys, where)
        build = raw.get("build", False)
        if not isinstance(build, bool):
            raise MachineError(f"{where}.build: true or false")
        wait = raw.get("wait_seconds", 600)
        if isinstance(wait, bool) or not isinstance(wait, int) or not 10 <= wait <= 3600:
            raise MachineError(f"{where}.wait_seconds: whole seconds from 10 to 3600")
        return {"file": text(raw, "file", where, required=True), "project": text(raw, "project", where, required=True),
                "env_file": text(raw, "env_file", where), "build": build, "wait_seconds": wait}

    def steps(self, piece: Piece, direction: str, part: Part, host: Host) -> list[Step]:
        s, name = piece.settings, piece.name
        if direction == SETUP:
            # bounded: a container that keeps restarting fails the step instead of holding it forever
            up = ["up", "-d", "--wait", "--wait-timeout", str(s.get("wait_seconds", 600))] + (["--build"] if s["build"] else [])
            return [Step("check", "Docker Compose v2 is here", _check, name),
                    Step("start", f"Compose project {s['project']}: {' '.join(up)}", _call(piece, part, up), name)]
        down = ["down", "--remove-orphans"]  # never --volumes
        return [Step("stop", f"Compose project {s['project']}: {' '.join(down)} (volumes kept)",
                     _call(piece, part, down), name)]


def argv(piece: Piece, part: Part, *args: str) -> list[str]:
    """`docker compose …` for this piece, its paths in the part's checkout. Other kinds (postgres) call it."""
    s = piece.settings
    root = part.checkout or Path(".")
    head = ["docker", "compose", "-p", s["project"], "-f", str(root / s["file"])]
    if s["env_file"]:
        head += ["--env-file", str(root / s["env_file"])]
    return head + list(args)


def _check(host: Host) -> None:
    if not host.which("docker") or host.run(["docker", "compose", "version"]).code:
        raise StepFailed("Docker with Compose v2 is needed: install Docker Desktop (macOS) or docker-ce with the "
                         "compose plugin (Linux)")


def _call(piece: Piece, part: Part, args: list[str]):
    def run(host: Host) -> None:
        must(host.run(argv(piece, part, *args), cwd=part.checkout), f"docker compose {' '.join(args)}")
    return run
