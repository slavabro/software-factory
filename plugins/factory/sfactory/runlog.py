"""Process runs: which run of which process ran which step, when, on which model, with what result, and the
deterministic commands around its steps. The one record every executor writes (a developer's session through
`factory sdlc run …` now, the engine later); spend per step joins it with the usage records (docs/designs/flow-slice.md).

    start(project, root, process, *, target, subject, who, session, executor, billing, event, data, depth) -> Run
    set_root(run_id, root)                      a run's checkout, once known (the engine names its worktree after the run)
    set_subject(run_id, target, subject)        what a run acts on, once it has it (a run that made its task)
    set_workflow(run_id, workflow) / hold(run_id, why)   the engine's workflow running it; what it waits for besides a
                                                step ("spend": its next agent step waits for the spend switch)
    begin(run_id, step, model) -> StepRow       a step starts (its attempt counted); one step is open at a time
    end(run_id, result) -> StepRow              the open step ends: ok, failed, or a human step's outcome
    hook(run_id, seq, phase, name, kind, code, seconds)   a command or script around a step, or a script step's command
    output_begin / output_end / outputs(run_id)   what each step attempt left (D-31; sfactory/outputs.py finds it)
    finish(run_id, result) -> Run               the run ends: ok, failed, stopped, or a human outcome that ended it
    lose_trust(project, process, step, reason, run) / trust_lost(...)   D-8: a trusted step asks again, and why
    get(run_id) -> Run | None;  runs(project, process, since) -> list[Run];  recent(limit) -> list[Run]

Store: SQLite `runs.db` in the factory's state folder (`$FACTORY_ENGINE_STATE`, default ~/.local/state/software-factory;
`$FACTORY_RUNS_DB` overrides the file). Not the usage cache, which is rebuilt from transcripts: runs exist only here.
Only names, times, models, results and exit codes are kept, never a command's output; a step's outputs are kept as
what changed (paths, kinds, line counts), its commit, its kept files' names and hashes, and its result's summary and
links. The kept files themselves live in the output folders beside this file.

A run acts on a subject of a target (sfactory/targets.py): `target` "task" and `subject` "F-12", `target`
"environment" and `subject` "production", or `target` "project" and no subject. `who` started it: the action log's
principal (desk, cli, token:<name>), or `engine` for a trigger (a schedule, an event). No migrations: a file of another
SCHEMA_VERSION is set aside as `runs.v<n>.db` and a new one starts.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import secrets
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2  # 2: a run's target and subject (was its task), who started it, its workflow, what holds it
SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, project TEXT, root TEXT, process TEXT, target TEXT,
    subject TEXT, who TEXT, session TEXT, executor TEXT, billing TEXT, started TEXT, ended TEXT, result TEXT,
    event TEXT DEFAULT '', data TEXT DEFAULT '{}', depth INTEGER DEFAULT 0, workflow TEXT DEFAULT '',
    held TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS runs_project ON runs(project, process, started);
CREATE INDEX IF NOT EXISTS runs_subject ON runs(project, target, subject);
CREATE TABLE IF NOT EXISTS steps(run TEXT, seq INTEGER, step TEXT, attempt INTEGER, begun TEXT, ended TEXT,
    result TEXT, model TEXT, auto INTEGER DEFAULT 0, PRIMARY KEY(run, seq));
CREATE TABLE IF NOT EXISTS hooks(run TEXT, seq INTEGER, phase TEXT, name TEXT, kind TEXT, code INTEGER,
    seconds REAL, ts TEXT);
CREATE TABLE IF NOT EXISTS trust_lost(project TEXT, process TEXT, step TEXT, at TEXT, reason TEXT, run TEXT);
CREATE TABLE IF NOT EXISTS outputs(run TEXT, seq INTEGER, step TEXT, attempt INTEGER, base TEXT, after TEXT DEFAULT '',
    head TEXT DEFAULT '', commit_sha TEXT DEFAULT '', files TEXT DEFAULT '[]', kept TEXT DEFAULT '[]',
    summary TEXT DEFAULT '', links TEXT DEFAULT '[]', note TEXT DEFAULT '', PRIMARY KEY(run, seq));
"""
BILLING = ("plan", "billed")  # plan: the principal's subscription (an equivalent cost); billed: pay per call


class RunLogError(ValueError):
    """A record that doesn't fit the run's state (no such run, a step already open, nothing open to end)."""


def db_path() -> Path:
    if override := os.environ.get("FACTORY_RUNS_DB"):
        return Path(override).expanduser()
    return Path(os.environ.get("FACTORY_ENGINE_STATE", "~/.local/state/software-factory")).expanduser() / "runs.db"


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds")


def parse_ts(value: str | None) -> dt.datetime | None:
    return dt.datetime.fromisoformat(value) if value else None


@dataclass
class StepRow:
    seq: int
    step: str
    attempt: int
    begun: str
    ended: str | None = None
    result: str | None = None
    model: str = ""
    auto: bool = False  # a human step that passed on its own (asks never, or trusted)


HOLDS = {"spend": "waits for the spend switch"}  # what holds a run besides a step, and how a page says it


@dataclass
class Run:
    id: str
    project: str
    root: str
    process: str
    target: str  # what it acts on (sfactory/targets.py): project, task, environment
    subject: str  # which one: a task's id, an environment's name; "" for the project
    who: str  # who started it: desk, cli, token:<name>, engine (a trigger)
    session: str
    executor: str
    billing: str
    started: str
    ended: str | None = None
    result: str | None = None
    event: str = ""
    data: dict[str, str] = field(default_factory=dict)
    depth: int = 0
    workflow: str = ""  # the engine's workflow running it ("" for a session's run)
    held: str = ""  # what it waits for besides a step (a HOLDS key); "" when nothing
    steps: list[StepRow] = field(default_factory=list)

    @property
    def about(self) -> str:
        """What it acts on, in words: "task F-12", "environment production"; "" for the project."""
        return f"{self.target} {self.subject}" if self.subject else ""

    def on(self, target: str) -> str:
        """Its subject when it acts on `target` ("" otherwise): `run.on("task")` is the task it works on."""
        return self.subject if self.target == target else ""

    @property
    def open_step(self) -> StepRow | None:
        return self.steps[-1] if self.steps and self.steps[-1].ended is None else None

    def attempts(self, step: str) -> int:
        return sum(s.step == step for s in self.steps)

    def failures(self, step: str) -> int:
        return sum(s.step == step and s.result == "failed" for s in self.steps)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in RUN_FIELDS if k != "root"} | {"steps": [s.__dict__ for s in self.steps]}


def connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION and con.execute("SELECT 1 FROM sqlite_master WHERE name='runs'").fetchone():
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # another schema: set aside whole, never migrated
        con.close()
        path.replace(path.with_name(f"{path.stem}.v{version}{path.suffix}"))
        for extra in ("-wal", "-shm"):
            path.with_name(path.name + extra).unlink(missing_ok=True)
        con = sqlite3.connect(path, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    if version != SCHEMA_VERSION:
        con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    return con


RUN_FIELDS = ("id", "project", "root", "process", "target", "subject", "who", "session", "executor", "billing",
              "started", "ended", "result", "event", "data", "depth", "workflow", "held")
RUN_COLUMNS = ", ".join(RUN_FIELDS)


def _load(con: sqlite3.Connection, row: tuple) -> Run:
    got = dict(zip(RUN_FIELDS, row))
    run = Run(**{**got, "data": json.loads(got["data"] or "{}"), "depth": int(got["depth"] or 0),
                 "workflow": got["workflow"] or "", "held": got["held"] or ""})
    run.steps = [StepRow(*r[:7], auto=bool(r[7])) for r in con.execute(
        "SELECT seq, step, attempt, begun, ended, result, model, auto FROM steps WHERE run=? ORDER BY seq", (run.id,))]
    return run


def get(run_id: str) -> Run | None:
    con = connect()
    try:
        row = con.execute(f"SELECT {RUN_COLUMNS} FROM runs WHERE id=?", (run_id,)).fetchone()
        return _load(con, row) if row else None
    finally:
        con.close()


def _need(run_id: str) -> Run:
    run = get(run_id)
    if run is None:
        raise RunLogError(f"no run `{run_id}`")
    return run


def start(project: str, root: str, process: str, *, target: str = "project", subject: str = "", who: str = "",
          session: str = "", executor: str = "session", billing: str = "plan", event: str = "",
          data: dict[str, str] | None = None, depth: int = 0, workflow: str = "") -> Run:
    if billing not in BILLING:
        raise RunLogError(f"billing is one of {', '.join(BILLING)}")
    run = Run(id=f"{process}-{dt.datetime.now(dt.timezone.utc):%Y%m%d-%H%M%S}-{secrets.token_hex(2)}",
              project=project, root=root, process=process, target=target or "project", subject=subject, who=who,
              session=session, executor=executor, billing=billing, started=now(), event=event,
              data=dict(data or {}), depth=depth, workflow=workflow)
    values = {k: getattr(run, k) for k in RUN_FIELDS} | {"data": json.dumps(run.data)}
    con = connect()
    try:
        con.execute(f"INSERT INTO runs({RUN_COLUMNS}) VALUES({', '.join('?' * len(RUN_FIELDS))})",
                    tuple(values[k] for k in RUN_FIELDS))
        con.commit()
    finally:
        con.close()
    return run


def set_root(run_id: str, root: str) -> None:
    _set(run_id, root=root)


def _set(run_id: str, **values: str) -> None:
    con = connect()
    try:
        con.execute(f"UPDATE runs SET {', '.join(f'{k}=?' for k in values)} WHERE id=?", (*values.values(), run_id))
        con.commit()
    finally:
        con.close()


def set_subject(run_id: str, target: str, subject: str) -> None:
    """What a run acts on, once it has it (a run that created its task names it then)."""
    _set(run_id, target=target, subject=subject)


def set_workflow(run_id: str, workflow: str) -> None:
    """The engine's workflow that runs it (a signal reaches the run through it)."""
    _set(run_id, workflow=workflow)


def hold(run_id: str, why: str) -> None:
    """What the run waits for besides a step (a HOLDS key), or "" once nothing holds it."""
    if why and why not in HOLDS:
        raise RunLogError(f"a run is held by one of {', '.join(HOLDS)}")
    _set(run_id, held=why)


def begin(run_id: str, step: str, model: str = "") -> StepRow:
    run = _need(run_id)
    if run.ended:
        raise RunLogError(f"run `{run_id}` has ended ({run.result})")
    if run.open_step:
        raise RunLogError(f"step `{run.open_step.step}` is still open in run `{run_id}`")
    row = StepRow(seq=len(run.steps) + 1, step=step, attempt=run.attempts(step) + 1, begun=now(), model=model)
    con = connect()
    try:
        con.execute("INSERT INTO steps(run, seq, step, attempt, begun, ended, result, model) VALUES(?,?,?,?,?,?,?,?)",
                    (run_id, row.seq, row.step, row.attempt, row.begun, None, None, row.model))
        con.commit()
    finally:
        con.close()
    return row


def end(run_id: str, result: str, auto: bool = False) -> StepRow:
    run = _need(run_id)
    row = run.open_step
    if row is None:
        raise RunLogError(f"no step is open in run `{run_id}`")
    row.ended, row.result, row.auto = now(), result, auto
    con = connect()
    try:
        con.execute("UPDATE steps SET ended=?, result=?, auto=? WHERE run=? AND seq=?",
                    (row.ended, result, int(auto), run_id, row.seq))
        con.commit()
    finally:
        con.close()
    return row


def hook(run_id: str, seq: int, phase: str, name: str, kind: str, code: int, seconds: float) -> None:
    con = connect()
    try:
        con.execute("INSERT INTO hooks VALUES(?,?,?,?,?,?,?,?)", (run_id, seq, phase, name, kind, code, seconds, now()))
        con.commit()
    finally:
        con.close()


def hooks(run_id: str) -> list[dict]:
    con = connect()
    try:
        return [dict(zip(("seq", "phase", "name", "kind", "code", "seconds", "ts"), r)) for r in con.execute(
            "SELECT seq, phase, name, kind, code, seconds, ts FROM hooks WHERE run=? ORDER BY ts", (run_id,))]
    finally:
        con.close()


OUTPUT_COLUMNS = ("seq", "step", "attempt", "base", "after", "head", "commit_sha", "files", "kept", "summary", "links",
                  "note")
_JSON_COLUMNS = {"files", "kept", "links"}


def output_begin(run_id: str, seq: int, step: str, attempt: int, base: str) -> None:
    """A step attempt starts: the working tree it starts from (a snapshot's tree id)."""
    con = connect()
    try:
        con.execute("INSERT OR IGNORE INTO outputs(run, seq, step, attempt, base) VALUES(?,?,?,?,?)",
                    (run_id, seq, step, attempt, base))
        con.commit()
    finally:
        con.close()


def output_end(run_id: str, seq: int, **found: Any) -> None:
    """What the attempt left: after (tree id), head, commit_sha, files, kept, summary, links, note."""
    unknown = set(found) - set(OUTPUT_COLUMNS[4:])
    if unknown:
        raise RunLogError(f"unknown output fields {sorted(unknown)}")
    if not found:
        return
    cols = ", ".join(f"{k}=?" for k in found)
    values = [json.dumps(v) if k in _JSON_COLUMNS else v for k, v in found.items()]
    con = connect()
    try:
        con.execute(f"UPDATE outputs SET {cols} WHERE run=? AND seq=?", (*values, run_id, seq))
        con.commit()
    finally:
        con.close()


def outputs(run_id: str) -> list[dict[str, Any]]:
    """Every step attempt's outputs in the run, in order."""
    con = connect()
    try:
        rows = con.execute(f"SELECT {', '.join(OUTPUT_COLUMNS)} FROM outputs WHERE run=? ORDER BY seq",
                           (run_id,)).fetchall()
    finally:
        con.close()
    return [{k: json.loads(v or "[]") if k in _JSON_COLUMNS else v for k, v in zip(OUTPUT_COLUMNS, row)}
            for row in rows]


def finish(run_id: str, result: str) -> Run:
    run = _need(run_id)
    if run.ended:
        return run
    run.ended, run.result = now(), result
    con = connect()
    try:
        con.execute("UPDATE runs SET ended=?, result=? WHERE id=?", (run.ended, result, run_id))
        con.commit()
    finally:
        con.close()
    return run


def streak(project: str, process: str, step: str) -> int:
    """How many of a person's answers to this human step in a row, newest first, were approvals as is (D-7's
    record). Self-approvals don't count, and the count starts again after the step last lost its trust (D-8)."""
    lost = trust_lost(project, process, step)
    con = connect()
    try:
        rows = con.execute(
            "SELECT s.result FROM steps s JOIN runs r ON r.id = s.run WHERE r.project=? AND r.process=? AND s.step=? "
            "AND s.ended IS NOT NULL AND s.auto = 0 AND s.ended > ? ORDER BY s.ended DESC LIMIT 500",
            (project, process, step, lost["at"] if lost else "")).fetchall()
    finally:
        con.close()
    count = 0
    for (result,) in rows:
        if result != "approved":
            break
        count += 1
    return count


def failed_in_a_row(project: str, process: str, executor: str = "engine") -> int:
    """Failed runs of a process in a row, newest first: an ok run ends the count; an interrupted, stopped, skipped or
    person-ended run neither counts nor ends it (the engine pauses a flow's schedules at PAUSE_AFTER_FAILURES)."""
    con = connect()
    try:
        rows = con.execute("SELECT result FROM runs WHERE project=? AND process=? AND executor=? AND ended IS NOT NULL "
                           "ORDER BY ended DESC LIMIT 200", (project, process, executor)).fetchall()
    finally:
        con.close()
    count = 0
    for (result,) in rows:
        if result == "ok":
            break
        count += result == "failed"
    return count


def lose_trust(project: str, process: str, step: str, reason: str, run: str = "") -> None:
    """D-8: a trusted human step asks again from now on, with the reason; trust comes back only through a new
    `trusted_since` after it, once a person's approvals have built the streak again."""
    con = connect()
    try:
        con.execute("INSERT INTO trust_lost VALUES(?,?,?,?,?,?)", (project, process, step, now(), reason, run))
        con.commit()
    finally:
        con.close()


def trust_lost(project: str, process: str, step: str) -> dict | None:
    """The latest time this step lost its trust ({at, reason, run}), or None."""
    con = connect()
    try:
        row = con.execute("SELECT at, reason, run FROM trust_lost WHERE project=? AND process=? AND step=? "
                          "ORDER BY at DESC LIMIT 1", (project, process, step)).fetchone()
    finally:
        con.close()
    return dict(zip(("at", "reason", "run"), row)) if row else None


def open_runs() -> list[Run]:
    """Every run that has not ended, oldest first: the inbox reads the ones waiting for a person."""
    con = connect()
    try:
        return [_load(con, row) for row in con.execute(
            f"SELECT {RUN_COLUMNS} FROM runs WHERE ended IS NULL ORDER BY started").fetchall()]
    finally:
        con.close()


def recent(limit: int = 20) -> list[Run]:
    """The latest runs of every project and process on this machine, newest first."""
    con = connect()
    try:
        return [_load(con, row) for row in con.execute(
            f"SELECT {RUN_COLUMNS} FROM runs ORDER BY started DESC LIMIT ?", (limit,)).fetchall()]
    finally:
        con.close()


def started_since(when: dt.datetime) -> list[Run]:
    """Every run of every project and process on this machine that started at `when` or later, newest first."""
    con = connect()
    try:
        return [_load(con, row) for row in con.execute(
            f"SELECT {RUN_COLUMNS} FROM runs WHERE started >= ? ORDER BY started DESC",
            (when.astimezone(dt.timezone.utc).isoformat(timespec="microseconds"),)).fetchall()]
    finally:
        con.close()


def runs(project: str, process: str | None = None, since: dt.datetime | None = None) -> list[Run]:
    con = connect()
    try:
        sql, args = f"SELECT {RUN_COLUMNS} FROM runs WHERE project=?", [project]
        if process:
            sql += " AND process=?"
            args.append(process)
        if since:
            sql += " AND started >= ?"
            args.append(since.astimezone(dt.timezone.utc).isoformat(timespec="microseconds"))
        return [_load(con, row) for row in con.execute(sql + " ORDER BY started", args).fetchall()]
    finally:
        con.close()
