"""Agent session IDs, one file per run and step, in the factory's state folder: written by the factory only (no
agent's box lets it write there), never a dependency (a run's record is enough to start fresh). Beside them, what a
step's session asked a person and was answered while the step is open (`ask`, `answer`): a step that is blocked waits
for the person with its step open, and its answer goes back to that same session. A session overdue by the bound its own
call declared asks the same way, whether to stop it (`OVERDUE`). Each ask keeps when it was asked and answered: the person's wait, which the
ruler counts as theirs, not the machine's. Standard library only."""

from __future__ import annotations

import json
import shutil
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from . import runlog

# an ask's kind: the step ran past its time budget, and the person says continue or stop. Builds before the budget was
# dropped asked it; it is still answered, and nothing asks it now
OVER_BUDGET = "budget"
# an ask's kind: a call the session made declared a bound and it passed with nothing heard; the session works on, and
# the person says stop it or keep waiting (it is not a wait for the person: the run holds its place)
OVERDUE = "overdue"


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


def _asks_path(run_id: str, step: str) -> Path:
    return folder(run_id) / f"{step}.asks.json"


ASK_FIELDS = ("question", "answer", "who", "kind", "asked", "answered")  # kind: "" (the agent asked) or OVER_BUDGET


def asks(run_id: str, step: str) -> list[dict[str, str]]:
    """What the open step's session asked a person, oldest first: {"question", "answer", "who", "kind", "asked",
    "answered"} (the two times as the run log writes them); "" answer: it waits."""
    try:
        data = json.loads(_asks_path(run_id, step).read_text())
    except (OSError, ValueError):
        return []
    return [{k: str(a.get(k, "")) for k in ASK_FIELDS} for a in data if isinstance(a, dict)] \
        if isinstance(data, list) else []


def _write_asks(run_id: str, step: str, found: list[dict[str, str]]) -> None:
    path = _asks_path(run_id, step)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(found))
    tmp.replace(path)


def asked(run_id: str, step: str) -> str:
    """The question the step waits on a person's answer to; "" when none waits."""
    found = asks(run_id, step)
    return found[-1]["question"] if found and not found[-1]["answer"] else ""


def waiting_kind(run_id: str, step: str) -> str:
    """The kind of the ask the step waits on ("" the agent's question, OVER_BUDGET); "" when none waits."""
    found = asks(run_id, step)
    return found[-1]["kind"] if found and not found[-1]["answer"] else ""


def ask(run_id: str, step: str, question: str, kind: str = "") -> None:
    """The step's session is blocked on `question` (`kind`: OVERDUE, or an ask of its own): it waits for a person's
    answer. Asked again while it waits, the same question is recorded once."""
    if asked(run_id, step) == question:
        return
    _write_asks(run_id, step, [*asks(run_id, step), {"question": question, "answer": "", "who": "", "kind": kind,
                                                      "asked": runlog.now(), "answered": ""}])


def answer(run_id: str, step: str, words: str, who: str) -> dict[str, str] | None:
    """A person's answer to the question the step waits on, as kept; None when none waits (an answer given twice is
    one)."""
    found = asks(run_id, step)
    if not found or found[-1]["answer"]:
        return None
    found[-1] = {**found[-1], "answer": words, "who": who, "answered": runlog.now()}
    _write_asks(run_id, step, found)
    return found[-1]


def withdraw(run_id: str, step: str, kind: str) -> bool:
    """The question of `kind` the step waits on no longer stands (the session was heard again, or ended): it goes,
    unanswered, and was no one's wait. Whether one went."""
    found = asks(run_id, step)
    if not found or found[-1]["answer"] or found[-1]["kind"] != kind:
        return False
    _write_asks(run_id, step, found[:-1])
    return True


def _heard_path(run_id: str, step: str) -> Path:
    return folder(run_id) / f"{step}.heard.json"


def hear(run_id: str, step: str, what: str, at: str, overdue: bool = False) -> None:
    """What the step's session was last heard doing, and when (as the run log writes a time): what a face shows of a
    session at work. `overdue`: the bound that state declared has passed with nothing heard since."""
    path = _heard_path(run_id, step)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".heard.tmp")
    tmp.write_text(json.dumps({"what": what, "at": at, "overdue": overdue}))
    tmp.replace(path)


def heard(run_id: str, step: str) -> dict[str, object] | None:
    """What the step's session was last heard doing ({"what", "at", "overdue"}); None when nothing was heard."""
    try:
        data = json.loads(_heard_path(run_id, step).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def waiting_since(run_id: str, step: str) -> str:
    """When the question the open step waits on was asked (as the run log writes a time); "" when none waits."""
    found = asks(run_id, step)
    return found[-1]["asked"] if found and not found[-1]["answer"] else ""


def settle(run_id: str, step: str, seq: int) -> list[dict[str, str]]:
    """The step (attempt `seq`) has ended: what it asked and was answered, for its record; the asks go. A question
    still waiting was the person's wait until now: kept as a `runlog.WAITED` hook, as an answered one is."""
    found = asks(run_id, step)
    if waiting_kind(run_id, step) == OVERDUE:  # asked while the session worked on: no one's wait
        withdraw(run_id, step, OVERDUE)
    elif since := waiting_since(run_id, step):
        start, end = runlog.parse_ts(since), runlog.parse_ts(runlog.now())
        if start and end and end > start:
            runlog.hook(run_id, seq, runlog.WAITED, "a person's answer to its question, never given", "person", 0,
                        (end - start).total_seconds())
    _asks_path(run_id, step).unlink(missing_ok=True)
    return found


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
