"""Agent session IDs, one file per run and step, in the factory's state folder: written by the factory only (no
agent's box lets it write there), never a dependency (a run's record is enough to start fresh). Standard library only."""

from __future__ import annotations

import json
import shutil
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from . import runlog


def folder(run_id: str) -> Path:
    return runlog.db_path().parent / "sessions" / run_id


def keep(run_id: str, step: str, client: str, session: str, at: int = 0) -> None:
    """Record the session `step` runs in, at `at` (now; a test names its own). An empty ID records nothing."""
    if not session:
        return
    path = folder(run_id) / f"{step}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"client": client, "session": session, "at": at or time.time_ns()}))
    tmp.replace(path)


def how(run_id: str, step: str) -> Path:
    """What a revision's session was (`Choice.said`), in words: written as it starts, read into the step's note as it
    ends (`flow._close_outputs`)."""
    return folder(run_id) / f"{step}.how"


def forget(run_id: str) -> None:
    """The run is over: its session records go (the client's own transcripts are the client's)."""
    shutil.rmtree(folder(run_id), ignore_errors=True)


def latest(run_id: str, steps: Sequence[str], client: str) -> str:
    """The newest session ID any of `steps` recorded in this run with this client; "" when there is none. A record
    of another client, or one that cannot be read, is none."""
    found: list[tuple[int, str]] = []
    for step in steps:
        try:
            data = json.loads((folder(run_id) / f"{step}.json").read_text())
            if data["client"] == client and data["session"]:
                found.append((int(data["at"]), str(data["session"])))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return max(found)[1] if found else ""


@dataclass(frozen=True)
class Choice:
    session: str  # "" when the client names its own new session
    resume: bool
    said: str  # what happened, for a step that wanted an earlier session; else ""


def choose(run_id: str, step: str, resume_from: str, own: bool, client: str, can_resume: bool, can_name: bool,
           fresh: bool = False) -> Choice:
    """The one rule, the engine's and a discussion's. Wanted: with `own` (a check sent back) the step's own session;
    with `resume_from` (a revision) the newest of the step's and that step's. No record, another client, a client
    that cannot resume, or `fresh` (a resume that failed): a new session, named here where the client allows."""
    wanted = [step] if own else [step, resume_from] if resume_from else []
    found = latest(run_id, wanted, client) if wanted and can_resume else ""
    if found and not fresh:
        return Choice(found, True, f"resumed the {resume_from or step} step's session")
    why = "the session could not be resumed" if fresh else "no session to resume" if wanted else ""
    return Choice(str(uuid.uuid4()) if can_name else "", False, f"started fresh: {why}" if why else "")
