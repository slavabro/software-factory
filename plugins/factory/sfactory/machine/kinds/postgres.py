"""`postgres`: a Postgres database inside a `compose` piece. Teardown dumps it before anything stops: one database
with `pg_dump -Fc` (restore with `pg_restore`), or every database with `pg_dumpall` (restore with `psql`). A
stopped database is started alone for the dump and stopped again. Setup starts nothing of its own: the database
starts with its Compose project, empty (starting is clean; a restore is the product's, on purpose)."""

from __future__ import annotations

import time
from typing import Any

from ..core import SETUP, Host, MachineError, Part, Piece, Step, StepFailed, known, must, text
from . import compose


class Postgres:
    name = "postgres"
    keys = {
        "compose": "the compose piece it runs in (listed before it)",
        "service": "its service in that Compose project",
        "user": "the user the dump runs as (default postgres)",
        "database": "one database to dump (pg_dump -Fc); none: every database (pg_dumpall)",
    }

    def parse(self, raw: dict[str, Any], where: str, before: dict[str, Piece]) -> dict[str, Any]:
        known(raw, self.keys, where)
        inside = text(raw, "compose", where, required=True)
        if inside not in before or before[inside].kind != "compose":
            raise MachineError(f"{where}.compose: {inside!r} is not a compose piece listed before it")
        return {"compose": inside, "service": text(raw, "service", where, required=True),
                "user": text(raw, "user", where, default="postgres") or "postgres",
                "database": text(raw, "database", where)}

    def steps(self, piece: Piece, direction: str, part: Part, host: Host) -> list[Step]:
        if direction == SETUP:
            return []
        s = piece.settings
        what = f"database {s['database']}" if s["database"] else "every database"
        return [Step("backup", f"dump {what} of {s['compose']}/{s['service']} into {part.backups}",
                     _dump(piece, part), piece.name)]


def _dump(piece: Piece, part: Part):
    def run(host: Host) -> None:
        s = piece.settings
        stack = part.piece(s["compose"])
        running = host.run(compose.argv(stack, part, "ps", "--status", "running", "--quiet", s["service"]),
                           cwd=part.checkout)
        started = not running.out.strip()
        if started:
            must(host.run(compose.argv(stack, part, "up", "-d", "--wait", s["service"]), cwd=part.checkout),
                 f"starting {s['service']} for its dump")
        try:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            if s["database"]:
                cmd = ["pg_dump", "-Fc", "-U", s["user"], s["database"]]
                out = part.backups / f"{piece.name}-{s['database']}-{stamp}.dump"
            else:
                cmd = ["pg_dumpall", "-U", s["user"], "--clean", "--if-exists"]
                out = part.backups / f"{piece.name}-all-{stamp}.sql"
            host.mkdir(part.backups)
            must(host.run(compose.argv(stack, part, "exec", "-T", s["service"], *cmd), cwd=part.checkout, stdout=out),
                 f"dumping {s['service']}")
            if host.exists(out) and not out.stat().st_size:
                raise StepFailed(f"the dump of {s['service']} is empty: {out}")
        finally:
            if started:
                host.run(compose.argv(stack, part, "stop", s["service"]), cwd=part.checkout)
    return run
