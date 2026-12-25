"""Process runs: which run of which process ran which step, when, on which model, with what result, and the
deterministic commands around its steps. The one record every executor writes (a developer's session through
`factory sdlc run …` now, the engine later); spend per step joins it with the usage records (docs/designs/flow-slice.md).

    start(project, root, process, *, target, subject, who, session, executor, billing, event, data, depth) -> Run
    set_root(run_id, root)                      a run's checkout, once known (the engine names its worktree after the run)
    set_subject(run_id, target, subject)        what a run acts on, once it has it (a run that made its task)
    set_workflow(run_id, workflow) / hold(run_id, why)   the engine's workflow running it; what it waits for besides a
                                                step ("spend": its next agent step waits for the spend switch)
    of_workflow(workflow) -> Run | None         the run a workflow runs, by its id (a face reads back what it started)
    await_event(run_id, events, match) / waiting(run)   its open script step waits for an event (held "event")
    begin(run_id, step, model) -> StepRow       a step starts (its attempt counted); one step is open at a time
    end(run_id, result) -> StepRow              the open step ends: ok, failed, or a human step's outcome
    hook(run_id, seq, phase, name, kind, code, seconds)   a command or script around a step, or a script step's command
    output_begin / output_end / outputs(run_id)   what each step attempt left (D-31; sfactory/outputs.py finds it)
    finish(run_id, result) -> Run               the run ends: ok, failed, stopped, or a human outcome that ended it
    lose_trust(project, process, step, reason, run) / trust_lost(...)   D-8: a trusted step asks again, and why
    get(run_id) -> Run | None;  runs(project, process, since) -> list[Run];  recent(limit) -> list[Run]
    reasons(project, since) -> {(run, seq): note}   the words kept with every step attempt of a window, at once

Store: SQLite `runs.v<N>.db` (sfactory/stores.py owns its name and version) in the factory's state folder (`$FACTORY_ENGINE_STATE`, default ~/.local/state/solo;
`$FACTORY_RUNS_DB` overrides the file). Not the usage cache, which is rebuilt from transcripts: runs exist only here.
Only names, times, models, results and exit codes are kept, never a command's output; a step's outputs are kept as
what changed (paths, kinds, line counts), its commit, its kept files' names and hashes, and its result's summary and
links. The kept files themselves live in the output folders beside this file.

A run acts on a subject of a target (sfactory/targets.py): `target` "task" and `subject` "F-12", `target`
"environment" and `subject` "production", or `target` "project" and no subject. `who` started it: the action log's
principal (desk, cli, token:<name>), or `factory` for a schedule or an event no person sent. No migrations: a change to
SCHEMA is a new version of the store in sfactory/stores.py, so its file has a new name (stores.py says why).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import engine, stores
from .causes import (BUDGET as BUDGET, CHANGE as CHANGE, CONTRACT as CONTRACT, ENGINE as ENGINE,  # the run log's causes,
                     RESUMED as RESUMED, WORLD as WORLD, resume, resumed)  # read as runlog.WORLD

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, project TEXT, root TEXT, process TEXT, target TEXT,
    subject TEXT, who TEXT, session TEXT, executor TEXT, billing TEXT, started TEXT, ended TEXT, result TEXT,
    event TEXT NOT NULL, data TEXT NOT NULL, depth INTEGER NOT NULL, workflow TEXT NOT NULL, held TEXT NOT NULL,
    trigger TEXT NOT NULL, person INTEGER NOT NULL, says TEXT NOT NULL, execution TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS steps(run TEXT, seq INTEGER, step TEXT, attempt INTEGER, begun TEXT, ended TEXT,
    result TEXT, model TEXT, auto INTEGER NOT NULL, who TEXT NOT NULL, person INTEGER NOT NULL,
    cause TEXT NOT NULL DEFAULT '', basis TEXT NOT NULL DEFAULT '', PRIMARY KEY(run, seq));
CREATE TABLE IF NOT EXISTS hooks(run TEXT, seq INTEGER, phase TEXT, name TEXT, kind TEXT, code INTEGER,
    seconds REAL, ts TEXT);
CREATE TABLE IF NOT EXISTS trust_lost(project TEXT, process TEXT, step TEXT, at TEXT, reason TEXT, run TEXT);
CREATE TABLE IF NOT EXISTS outputs(run TEXT, seq INTEGER, step TEXT, attempt INTEGER, base TEXT, after TEXT DEFAULT '',
    head TEXT DEFAULT '', commit_sha TEXT DEFAULT '', files TEXT DEFAULT '[]', kept TEXT DEFAULT '[]',
    summary TEXT DEFAULT '', links TEXT DEFAULT '[]', note TEXT DEFAULT '', PRIMARY KEY(run, seq));
"""
# access aids (stores.open_db), made in place with no new version; each for a hot read:
INDEXES = """
CREATE INDEX IF NOT EXISTS runs_project ON runs(project, process, started);  -- a flow's runs (runs, ruler)
CREATE INDEX IF NOT EXISTS runs_subject ON runs(project, target, subject);  -- a subject's open run (busy)
CREATE INDEX IF NOT EXISTS runs_recent ON runs(project, started);  -- a project's latest runs (recent, reasons, waits)
CREATE INDEX IF NOT EXISTS runs_started ON runs(started);  -- the latest runs, runs since (recent, started_since)
CREATE INDEX IF NOT EXISTS runs_open ON runs(started) WHERE ended IS NULL;  -- the open runs (open_runs: wake, places)
CREATE INDEX IF NOT EXISTS runs_execution ON runs(execution);  -- a workflow's run (started_by, a start's retry)
CREATE INDEX IF NOT EXISTS runs_workflow ON runs(workflow);  -- the run a face started (of_workflow)
CREATE INDEX IF NOT EXISTS hooks_run ON hooks(run, seq);  -- a run's hooks (hooks, waits, woke)
CREATE INDEX IF NOT EXISTS runs_handover ON runs(json_extract(data, '$.handover'));  -- a handover's run (find data=)
"""
BILLING = ("plan", "billed")  # plan: the principal's subscription (an equivalent cost); billed: pay per call


class RunLogError(ValueError):
    """A record that doesn't fit the run's state (no such run, a step already open, nothing open to end)."""


def _state() -> Path:
    return Path(os.environ.get("FACTORY_ENGINE_STATE", "~/.local/state/solo")).expanduser()


def db_path() -> Path:
    return stores.path(_state(), "runs")  # FACTORY_RUNS_DB names another file


NUMBERS = "CREATE TABLE last(prefix TEXT PRIMARY KEY, n INTEGER NOT NULL);"  # the run-ids store's one table
# the trigger-reads store's one table: each read a flow that decides at its trigger made (sdlc.trigger_read), what it
# found (idle: nothing to do), what it said and the run it started ("" none: it was idle, or its start was refused)
READS = ("CREATE TABLE IF NOT EXISTS reads(project TEXT NOT NULL, process TEXT NOT NULL, at TEXT NOT NULL, "
         "trigger TEXT NOT NULL, event TEXT NOT NULL, idle INTEGER NOT NULL, said TEXT NOT NULL, run TEXT NOT NULL);")
READS_INDEXES = "CREATE INDEX IF NOT EXISTS reads_flow ON reads(project, process, at);"  # a flow's reads in a window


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
    who: str = ""  # who answered a human step (desk, cli, token:<name>)
    person: bool = False  # a person answered it: a person's face or token, never a script's or a flow step's
    cause: str = ""  # why a failed step failed: its class (causes.py: world, budget, contract, change), the engine's
    # `engine`, or a word the step's block reports (its `outcomes`, routed by the step's `exits`); every failed row has one
    basis: str = ""  # the version of the work a decision was given for (flow.version); "" when it binds to nothing


PLACE = "place"  # held for a run place (`Slots`, `take`)
EVENT = "event"  # held while its open script step waits for an event (`await_event`): it holds no place meanwhile
HOLDS = {"spend": "waits for the spend switch", PLACE: "waits for a run place",
         EVENT: "waits for an event"}  # what holds a run besides a step, and how a page says it
WAITS = "waits"  # the run data of a run held EVENT: what it waits for (`Wait`, as JSON)


@dataclass
class Run:
    id: str
    project: str
    root: str
    process: str
    target: str  # what it acts on (sfactory/targets.py): project, task, environment
    subject: str  # which one: a task's id, an environment's name; "" for the project
    who: str  # who started it: desk, cli, token:<name> (the API), factory (a schedule, an event no person sent)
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
    trigger: str = "manual"  # what started it: manual, schedule, event
    person: bool = False  # a person started it (the Desk, the CLI, a person's API token), not a script or a trigger
    says: str = ""  # why it ended when no step says: refused at its start, or the engine failed it (`why`)
    execution: str = ""  # the engine's workflow execution that started it (Temporal's run id): a retry finds it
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
        """How many times the step's own work failed (the class `change`; "" in a row written before every failure had a
        class): the world's, the engine's, or a word its block reports is not one."""
        return sum(s.step == step and s.result == "failed" and s.cause in (CHANGE, "") for s in self.steps)

    def interruptions(self, step: str) -> int:
        """How many times the machine's sleep cut the step short since a person last let it go on: no verdict on the
        work, so not a failure."""
        count = 0
        for s in reversed(self.steps):  # back to the last time a person let the step go on
            if s.step == step and resumed(s.cause):
                break
            count += s.step == step and s.result == "interrupted"
        return count

    def caused(self, step: str, cause: str) -> int:
        """How many times the step failed with this cause (the world's, or a word its block reports)."""
        return sum(s.step == step and s.result == "failed" and s.cause == cause for s in self.steps)

    def routed(self, step: str, word: str) -> int:
        """How many times the step passed reporting this word."""
        return sum(s.step == step and s.result == "ok" and s.cause == word for s in self.steps)

    def transients(self, step: str) -> int:
        """How many times the step failed because of the world, not its work (a cancelled runner, a network)."""
        return self.caused(step, WORLD)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in RUN_FIELDS if k != "root"} | {"steps": [s.__dict__ for s in self.steps]}


SLOT = "slot"  # the run data of a run that takes a slot, recorded at its start: counting needs no flow of any project
TAKES = "yes"  # SLOT's value: the run takes a place before a step that needs the code
AWAY = "away"  # SLOT's value while the run waits for an event (`await_event`): it holds no place


@dataclass(frozen=True)
class Slots:
    """How many runs may work at once: the run places. A run recorded with `SLOT` holds one while it works, until it
    ends, except while it waits for a person (`waiting`: those runs' ids), for a place itself (held `PLACE`), or for an
    event (`await_event`): the same state rule as the machine's hold (engine/awake.py). A step that merely needs no
    code keeps it. It is recorded waiting for one (`start`), and again when it goes on after a person's answer or an
    event to a step that needs the code (`wait_for_place`) or is resumed (`reopen`): before its first step that works
    it takes one (`take`), or waits its turn."""
    project: int | None  # the project's own ([dispatch] max_parallel); None: only the machine's bounds it
    machine: int
    waiting: frozenset[str] = frozenset()

    @property
    def limit(self) -> int:
        """How many of the project's runs may work at once: its own count, never more than the machine's."""
        return self.machine if self.project is None else min(self.project, self.machine)

    def holds(self, run: Run) -> bool:
        return (bool(run.data.get(SLOT)) and run.data.get(SLOT) != AWAY and not run.ended
                and run.id not in self.waiting and run.held != PLACE)

    def holders(self, runs: Iterable[Run], project: str = "") -> list[Run]:
        return [r for r in runs if self.holds(r) and (not project or r.project == project)]

    def used(self, runs: Iterable[Run], project: str = "") -> int:
        return len(self.holders(runs, project))

    def queue(self, runs: Iterable[Run], project: str = "") -> list[Run]:
        """The runs waiting for a place, in their turn: a resume (a run that has worked) before a new start, then
        the oldest first."""
        return sorted((r for r in runs if r.data.get(SLOT) and not r.ended and r.held == PLACE
                       and r.id not in self.waiting and (not project or r.project == project)), key=turn)

    def free(self, runs: list[Run], project: str) -> int:
        """The places no run holds and none waits for: what a new start would get at once."""
        return max(0, min(self.limit - self.used(runs, project) - len(self.queue(runs, project)),
                          self.machine - self.used(runs) - len(self.queue(runs))))


def turn(run: Run) -> tuple[bool, str, str]:
    """A run's place in the queue for run places: a resume goes before a new start, then by when it started."""
    return (not run.steps, run.started, run.id)


def wait_for_place(run_id: str) -> None:
    """A run that takes a place goes on after a person's answer, or from a step that needs no code to one that does:
    it waits for one again until it takes it (`take`)."""
    run = _need(run_id)
    if run.data.get(SLOT) and not run.ended and (run.held != PLACE or run.data[SLOT] == AWAY):
        _set(run_id, held=PLACE, data=json.dumps({**run.data, SLOT: TAKES}))


@dataclass(frozen=True)
class Wait:
    """What a run's open script step waits for: one of `events` whose data holds `match` (the step's command says
    which, its block which events it may wait on). No time ends it: the event does, or a person stops the run."""
    events: tuple[str, ...]
    match: dict[str, str]
    says: str = ""  # the step's own words on what it waits for
    since: str = ""  # when the wait began (ISO, UTC)
    about: str = ""  # what it is about, when its forge can stream that one's events (a pull request's url): the
    # engine listens to it while a run waits on it (engine/prlisten.py); never part of the match

    def wakes(self, event: str, data: dict[str, str]) -> bool:
        """Whether the event is one this wait is for: its name is one of `events` and its data holds `match`."""
        return event in self.events and all(data.get(k) == v for k, v in self.match.items())

    @property
    def words(self) -> str:
        """How a page and the status line say it: "waits for lane.landed or lane.out on pr 12, since 2026-12-24T21:00"."""
        on = ", ".join(f"{k} {v}" for k, v in sorted(self.match.items()))
        return f"waits for {' or '.join(self.events)}" + (f" on {on}" if on else "") + f", since {self.since[:16]}"


def waiting(run: Run) -> Wait | None:
    """The event the run waits for, while it is open and held EVENT; None otherwise."""
    return None if run.ended else wait_of(run.held, run.data)


def wait_of(held: str, data: dict[str, str]) -> Wait | None:
    """The wait a run's hold and data record (a page that has the run as a dict reads it too); None when not held EVENT."""
    if held != EVENT:
        return None
    try:
        raw = json.loads(data.get(WAITS, ""))
        return Wait(tuple(raw["events"]), dict(raw["match"]), str(raw.get("says", "")), str(raw.get("since", "")),
                    str(raw.get("about", "")))
    except (ValueError, KeyError, TypeError):
        return None


def holds_words(held: str, data: dict[str, str] | None = None) -> str:
    """What holds an open run, in words: a wait for an event names it and since when ("waits for lane.landed or
    lane.out on pr 12, since …"); another hold says HOLDS' words."""
    wait = wait_of(held, data or {})
    return wait.words if wait else HOLDS.get(held, held)


def listened(project: str) -> set[str]:
    """What the project's open runs wait on that can be listened to (each wait's `about`): the engine holds one
    stream for each while any run waits on it, and none once none does."""
    return {w.about for r in open_runs() if r.project == project and (w := waiting(r)) and w.about}


def await_event(run_id: str, events: Iterable[str], match: dict[str, str], says: str = "", about: str = "") -> bool:
    """The run's open step waits for one of `events` whose data holds `match`: the run is held EVENT and gives its run
    place back until a step that needs the code takes one again. The same wait again keeps when
    it began. Whether it gave a place back. Safe to run twice: the second finds the same wait and changes nothing."""
    run = _need(run_id)
    if run.ended or run.open_step is None:
        raise RunLogError(f"run `{run_id}` has no open step to wait")
    was = waiting(run)
    events = tuple(events)
    since = was.since if was and (was.events, was.match) == (events, match) else now()
    data = {**run.data, WAITS: json.dumps({"events": list(events), "match": match, "says": says, "since": since,
                                           **({"about": about} if about else {})})}
    gave = bool(run.data.get(SLOT)) and run.data[SLOT] != AWAY and run.held != PLACE
    if gave:
        data[SLOT] = AWAY
    _set(run_id, held=EVENT, data=json.dumps(data))
    return gave


@dataclass(frozen=True)
class Place:
    """What `take` found: whether the run may work now, else who holds the places and how many wait before it."""
    go: bool
    holders: tuple[Run, ...] = ()
    ahead: int = 0
    limit: str = ""  # the limit that holds it back: "project" or "machine"

    @property
    def says(self) -> str:
        if self.go:
            return ""
        whose = "this project's" if self.limit == "project" else "this machine's"
        held = "; ".join(f"{r.process} on {r.target} {r.subject}".strip() + f" ({r.id})" for r in self.holders)
        before = f"; {self.ahead} waiting before it" if self.ahead else ""
        return f"{HOLDS[PLACE]}: {whose} {len(self.holders)} held by {held}{before}"


def take(run_id: str, slots: Slots) -> Place:
    """The one check every start and every resume passes before it works: the run takes a run place, or waits its
    turn for one, held `PLACE` (a resume before a new start, `turn`). Counted and written in one transaction, so two
    engine processes never take one free place twice. A run that waits for no place (no `SLOT`, or it holds one)
    goes at once, so it is safe to run twice."""
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")  # the count and the mark hold the write lock together
        runs = _open(con)
        run = next((r for r in runs if r.id == run_id), None)
        if run is None or run.held != PLACE:  # it holds its place, or takes none
            con.execute("ROLLBACK")
            return Place(go=True)
        others = [r for r in runs if r.id != run_id]
        ahead = [r for r in slots.queue(others) if turn(r) < turn(run)]
        mine = slots.holders(others, run.project)
        if slots.project is not None and len(mine) + sum(r.project == run.project for r in ahead) >= slots.project:
            place = Place(False, tuple(mine), sum(r.project == run.project for r in ahead), "project")
        elif slots.used(others) + len(ahead) >= slots.machine:
            place = Place(False, tuple(slots.holders(others)), len(ahead), "machine")
        else:
            place = Place(go=True)
        want = "" if place.go else PLACE
        if run.held != want:
            con.execute("UPDATE runs SET held=? WHERE id=?", (want, run_id))
        con.execute("COMMIT")
        return place
    finally:
        con.close()


def connect() -> sqlite3.Connection:
    return store(db_path(), SCHEMA, INDEXES)


def beside(name: str) -> Path:
    """The file of the store `name` in the run log's state folder (sfactory/stores.py)."""
    return stores.path(_state(), name)


def store(path: Path, schema: str, indexes: str = "") -> sqlite3.Connection:
    """The run log, or a store beside it (the run-ids, the trigger-reads, the line's ended stops): a write waits this
    long for the one before it."""
    return stores.open_db(path, schema, timeout=30, indexes=indexes)


RUN_FIELDS = ("id", "project", "root", "process", "target", "subject", "who", "session", "executor", "billing",
              "started", "ended", "result", "event", "data", "depth", "workflow", "held", "trigger", "person", "says", "execution")
TRIGGERS = ("manual", "schedule", "event")
RUN_COLUMNS = ", ".join(RUN_FIELDS)


STEP_COLUMNS = "run, seq, step, attempt, begun, ended, result, model, auto, who, person, cause, basis"


def _step(r: tuple) -> StepRow:
    return StepRow(*r[1:8], auto=bool(r[8]), who=r[9], person=bool(r[10]), cause=r[11], basis=r[12])


def _loads(con: sqlite3.Connection, rows: Iterable[tuple]) -> list[Run]:
    """Runs from their rows, each with its steps: the steps of all of them read together (by the steps' key), as
    many runs at a time as SQLite takes values in one statement, so a list costs a query per batch, not per run."""
    runs = []
    for row in rows:
        got = dict(zip(RUN_FIELDS, row))
        runs.append(Run(**{**got, "data": json.loads(got["data"]), "person": bool(got["person"])}))
    batch = max(con.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER), 1)
    by = {r.id: r for r in runs}
    ids = list(by)
    for start in range(0, len(ids), batch):
        part = ids[start:start + batch]
        for r in con.execute(f"SELECT {STEP_COLUMNS} FROM steps WHERE run IN ({', '.join('?' * len(part))}) "
                             "ORDER BY run, seq", part):
            by[r[0]].steps.append(_step(r))
    return runs


def _load(con: sqlite3.Connection, row: tuple) -> Run:
    return _loads(con, [row])[0]


FIND_BY = ("process", "target", "subject", "executor", "execution")  # columns `find` matches, each indexed
# (a workflow's run is Temporal's to say: the flow workflow's `status` query names it)
FIND_DATA = ("handover",)  # keys of a run's data `find` matches (runs_handover)


def _where(project: str, since: dt.datetime | str | None, open_only: bool, data: dict[str, str] | None,
           match: dict[str, str]) -> tuple[str, list[Any]]:
    """The WHERE clause of `find` and `each`, and its values."""
    if bad := set(match) - set(FIND_BY) | set(data or {}) - set(FIND_DATA):
        raise RunLogError(f"find matches {FIND_BY} and data {FIND_DATA}, not {sorted(bad)}")
    where, args = [], []
    if project:
        where.append("project=?")
        args.append(project)
    for column, value in match.items():
        where.append(f"{column}=?")
        args.append(value)
    for key, value in (data or {}).items():
        where.append(f"json_extract(data, '$.{key}')=?")
        args.append(value)
    if since:
        where.append("started >= ?")
        when = dt.datetime.fromisoformat(since) if isinstance(since, str) else since  # compared as stored: UTC, µs
        args.append(when.astimezone(dt.timezone.utc).isoformat(timespec="microseconds"))
    if open_only:
        where.append("ended IS NULL")
    return (" WHERE " + " AND ".join(where) if where else ""), args


def find(project: str = "", *, since: dt.datetime | str | None = None, open_only: bool = False,
         newest_first: bool = False, limit: int = 0, data: dict[str, str] | None = None, **match: str) -> list[Run]:
    """The runs that match, through the run log's indexes, each with its steps (one read per batch): of `project`
    ("" every project), started at `since` or later, only those not ended, the columns in `match` (FIND_BY) and
    the data keys in `data` (FIND_DATA) equal; oldest first, or newest first; at most `limit` (0 all). The one way a
    caller looks for runs, so what it reads grows with what it asks for, never with the log's history."""
    where, args = _where(project, since, open_only, data, match)
    sql = (f"SELECT {RUN_COLUMNS} FROM runs{where} ORDER BY started{' DESC' if newest_first else ''}"
           + (" LIMIT ?" if limit else ""))
    con = connect()
    try:
        return _loads(con, con.execute(sql, [*args, *([limit] if limit else [])]).fetchall())
    finally:
        con.close()


def each(project: str = "", *, since: dt.datetime | str | None = None, data: dict[str, str] | None = None,
         **match: str) -> Iterator[Run]:
    """The runs `find` matches, newest first, read as the caller walks them: a run (and its steps) is read only when
    it is reached, so a caller that stops at the first that differs reads what it looked at, however long the log."""
    where, args = _where(project, since, False, data, match)
    con = connect()
    try:
        rows = con.execute(f"SELECT {RUN_COLUMNS} FROM runs{where} ORDER BY started DESC", args)
        for row in rows:
            yield _load(con, row)
    finally:
        con.close()


def latest_subjects(project: str, processes: Sequence[str], target: str, before: dt.datetime | str,
                    count: int) -> list[tuple[str, str]]:
    """The last `count` subjects on `target` that runs of these processes started on before `before`, by when the
    first of them started: (subject, that start), oldest first, the later name last on the same start. A refused
    start (skipped) and a run on no subject are not counted. Read newest first through the indexes (runs_recent for
    the order, runs_subject to tell a subject's first run), stopping at the `count`-th: the work grows with the
    runs since the window began, never with the log's history."""
    if not processes or count <= 0:
        return []
    when = dt.datetime.fromisoformat(before) if isinstance(before, str) else before
    marks = ", ".join("?" * len(processes))
    sql = (f"SELECT DISTINCT subject, started FROM runs r WHERE project=? AND target=? AND subject != '' "
           f"AND process IN ({marks}) AND result IS NOT 'skipped' AND started < ? AND NOT EXISTS ("
           f"SELECT 1 FROM runs e WHERE e.project=r.project AND e.target=r.target AND e.subject=r.subject "
           f"AND e.process IN ({marks}) AND e.result IS NOT 'skipped' AND e.started < r.started) "
           "ORDER BY started DESC, subject DESC LIMIT ?")
    con = connect()
    try:
        rows = con.execute(sql, [project, target, *processes,
                                 when.astimezone(dt.timezone.utc).isoformat(timespec="microseconds"),
                                 *processes, count]).fetchall()
    finally:
        con.close()
    return [(subject, started) for subject, started in reversed(rows)]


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


class Busy(RunLogError):
    """A run on the same subject is still open: the one-at-a-time rule (`busy`) refused this one."""

    def __init__(self, open_run: Run) -> None:
        on = f" on {open_run.target} {open_run.subject}" if open_run.subject else ""
        super().__init__(f"{open_run.process} is still running{on} ({open_run.id}): it finishes first")
        self.run = open_run

    @property
    def stop_command(self) -> str:
        """How to end the run that keeps this one back: an engine run in the engine, a session's in a session."""
        return (f"factory engine flow stop {self.run.id}" if self.run.executor == "engine"
                else f"factory sdlc run stop {self.run.id}")


def _exclusive(target: str) -> bool:
    from . import targets

    return targets.BY_KEY[target].exclusive if target in targets.BY_KEY else False


def _busy(con: sqlite3.Connection, project: str, process: str, target: str, subject: str) -> Run | None:
    exclusive = _exclusive(target)
    rows = con.execute(f"SELECT {RUN_COLUMNS} FROM runs WHERE ended IS NULL AND project=? AND target=? AND subject=? "
                       "AND trigger != 'event' ORDER BY started", (project, target, subject)).fetchall()
    return next((r for r in (_load(con, row) for row in rows) if exclusive or r.process == process), None)


def busy(project: str, process: str, target: str, subject: str, trigger: str = "manual",
         parallel: bool = False) -> Run | None:
    """The open run that keeps this one from starting, or None: the one owner of the one-at-a-time rule. A run
    started by an event is never kept back and never keeps one back (two merged PRs are two runs); any other waits
    for an open one on its subject: any flow's on an exclusive target (a task), else its own flow's (an environment,
    the project: an open incident flow never blocks another flow). Nor is a `parallel` flow's run kept back by
    another run of it (several drafts may wait for a person at once); an exclusive target still takes one at a time."""
    if trigger == "event" or (parallel and not _exclusive(target)):
        return None
    con = connect()
    try:
        return _busy(con, project, process, target or "project", subject)
    finally:
        con.close()


def start(project: str, root: str, process: str, *, target: str = "project", subject: str = "", who: str = "",
          session: str = "", executor: str = "session", billing: str = "plan", event: str = "",
          data: dict[str, str] | None = None, depth: int = 0, workflow: str = "", trigger: str = "manual",
          person: bool = False, execution: str = "", parallel: bool = False) -> Run:
    """A new run, in one transaction with the one-at-a-time rule (`busy`): Busy when an open run keeps it back. An
    engine start names its workflow `execution`: started again by a retry of the same execution (an attempt that
    died after it recorded the run), it gets that run back, never Busy on itself. A run that takes a run place takes
    it later, before its first step that works (`take`)."""
    if billing not in BILLING:
        raise RunLogError(f"billing is one of {', '.join(BILLING)}")
    if trigger not in TRIGGERS:
        raise RunLogError(f"trigger is one of {', '.join(TRIGGERS)}")
    run = _new(project, root, process, target=target, subject=subject, who=who, session=session, executor=executor,
               billing=billing, event=event, data=data, depth=depth, workflow=workflow, trigger=trigger,
               person=person, execution=execution)
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")  # the check and the insert hold the write lock together
        if execution and (row := con.execute(f"SELECT {RUN_COLUMNS} FROM runs WHERE execution=? AND ended IS NULL",
                                             (execution,)).fetchone()):
            con.execute("ROLLBACK")
            return _load(con, row)  # this execution's own run, recorded by an attempt that didn't return
        kept_back = trigger != "event" and not (parallel and not _exclusive(run.target))
        if kept_back and (holder := _busy(con, project, process, run.target, subject)):
            con.execute("ROLLBACK")
            raise Busy(holder)
        _insert(con, _named(con, run))
        con.execute("COMMIT")
    finally:
        con.close()
    return run


def _new(project: str, root: str, process: str, **fields: Any) -> Run:
    fields["target"] = fields.get("target") or "project"
    fields["data"] = dict(fields.get("data") or {})
    held = PLACE if fields["data"].get(SLOT) else ""  # it waits for a run place until it takes one (`take`)
    return Run(id="", project=project, root=root, process=process, started=now(), held=held, **fields)


def _named(con: sqlite3.Connection, run: Run) -> Run:
    """The run with its id, `<flow>-<UTC second>-<machine>-<n>`. The machine is this machine's fleet id, unique in the
    fleet, so no two machines' runs share an id, though their branches meet in one origin (runner.run_place). n, in
    hex, is the next of that flow in that second on this machine: one more than the last the machine's run-ids store
    took, which every run log of the machine numbers from (a version change's old and new file, a second log), and
    than the highest this run log holds (a build from before the run-ids store writes only here). The caller holds
    this run log's write lock (BEGIN IMMEDIATE) from here to the insert, and the run-ids store's is held while it
    numbers, so no two runs of one machine share an id however many start at once, in however many run logs. n holds
    no hyphen, so an id's last part is its n and the rest its flow, second and machine: one id, one machine."""
    prefix = f"{run.process}-{dt.datetime.now(dt.timezone.utc):%Y%m%d-%H%M%S}-{engine.machine_id()}-"
    taken = [row[0][len(prefix):] for row in
             con.execute("SELECT id FROM runs WHERE id >= ? AND id < ?", (prefix, prefix + "\x7f"))]
    here = max((int(s, 16) for s in taken if re.fullmatch(r"[0-9a-f]+", s)), default=-1) + 1
    with contextlib.closing(store(beside("run-ids"), NUMBERS)) as numbers:
        numbers.execute("BEGIN IMMEDIATE")
        last = numbers.execute("SELECT n FROM last WHERE prefix=?", (prefix,)).fetchone()
        n = max(here, last[0] + 1 if last else 0)
        numbers.execute("INSERT OR REPLACE INTO last VALUES(?, ?)", (prefix, n))
        numbers.execute("COMMIT")
    run.id = f"{prefix}{n:04x}"
    return run


def _insert(con: sqlite3.Connection, run: Run) -> None:
    values = {k: getattr(run, k) for k in RUN_FIELDS} | {"data": json.dumps(run.data), "person": int(run.person)}
    con.execute(f"INSERT INTO runs({RUN_COLUMNS}) VALUES({', '.join('?' * len(RUN_FIELDS))})",
                tuple(values[k] for k in RUN_FIELDS))


def refused(project: str, process: str, *, target: str, subject: str, who: str, trigger: str, event: str = "",
            data: dict[str, str] | None = None, says: str, executor: str = "engine", depth: int = 0,
            execution: str = "") -> Run:
    """A run a trigger asked for that didn't start, recorded ended `skipped` with why in words (`says`)."""
    run = _new(project, "", process, target=target, subject=subject, who=who, session="", executor=executor,
               billing="plan", event=event, data=data, depth=depth, trigger=trigger, person=False, says=says,
               execution=execution)
    run.ended, run.result = run.started, "skipped"
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")  # named and inserted under the write lock
        _insert(con, _named(con, run))
        con.execute("COMMIT")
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


def started_by(execution: str) -> Run | None:
    """The run the engine's workflow execution `execution` started (Temporal's run id); None while it has not."""
    con = connect()
    try:
        row = con.execute(f"SELECT {RUN_COLUMNS} FROM runs WHERE execution=?", (execution,)).fetchone()
        return _load(con, row) if row else None
    finally:
        con.close()


def of_workflow(workflow: str) -> Run | None:
    """The run the engine's workflow `workflow` (its id) runs; None while it has not recorded it. By key: it reads
    one run, however long the log."""
    con = connect()
    try:
        row = con.execute(f"SELECT {RUN_COLUMNS} FROM runs WHERE workflow=? ORDER BY started DESC LIMIT 1",
                          (workflow,)).fetchone()
        return _load(con, row) if row else None
    finally:
        con.close()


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
        con.execute("INSERT INTO steps(run, seq, step, attempt, begun, ended, result, model, auto, who, person) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, row.seq, row.step, row.attempt, row.begun, None, None, row.model, int(row.auto),
                     row.who, int(row.person)))
        con.commit()
    finally:
        con.close()
    return row


def end(run_id: str, result: str, auto: bool = False, who: str = "", person: bool = False, cause: str = "",
        basis: str = "") -> StepRow:
    """End the run's open step. A failed one says its class (`cause`): a failure always has one."""
    if result == "failed" and not cause:
        raise RunLogError("a failed step records its class: world, budget, contract or change (causes.py)")
    run = _need(run_id)
    row = run.open_step
    if row is None:
        raise RunLogError(f"no step is open in run `{run_id}`")
    row.ended, row.result, row.auto, row.who, row.person = now(), result, auto, who, person
    row.cause, row.basis = cause, basis
    con = connect()
    try:
        con.execute("UPDATE steps SET ended=?, result=?, auto=?, who=?, person=?, cause=?, basis=? WHERE run=? AND seq=?",
                    (row.ended, result, int(auto), who, int(person), cause, basis, run_id, row.seq))
        con.commit()
    finally:
        con.close()
    if run.held == EVENT:  # the step that waited has ended: nothing holds the run now
        _set(run_id, held="", data=json.dumps({k: v for k, v in run.data.items() if k != WAITS}))
    undrive(run_id)
    return row


def hook(run_id: str, seq: int, phase: str, name: str, kind: str, code: int, seconds: float, at: str = "") -> None:
    """A row of what a step did around its work; `at`: when it happened, when that is not now (an event's own time)."""
    con = connect()
    try:
        con.execute("INSERT INTO hooks VALUES(?,?,?,?,?,?,?,?)",
                    (run_id, seq, phase, name, kind, code, seconds, at or now()))
        con.commit()
    finally:
        con.close()


def woke(run_id: str, seq: int, event: str, at: str = "") -> None:
    """The event step `seq` waited for came (`at`: when it happened, by its source; "" now): a WOKE hook at that time,
    its seconds how long after it the engine heard it, the wait's dead part. The same event at the same time again
    (a send repeated) adds nothing."""
    heard = now()
    try:
        happened = parse_ts(at) or parse_ts(heard)
    except ValueError:  # a source's time that can't be read: when it was heard, with no lag
        happened, at = parse_ts(heard), ""
    assert happened is not None
    at = at or heard
    lag = max((parse_ts(heard) - happened).total_seconds(), 0.0)  # type: ignore[operator]
    con = connect()
    try:
        with con:
            if con.execute("SELECT 1 FROM hooks WHERE run=? AND seq=? AND phase=? AND name=? AND ts=?",
                           (run_id, seq, WOKE, event, at)).fetchone() is None:
                con.execute("INSERT INTO hooks VALUES(?,?,?,?,?,?,?,?)", (run_id, seq, WOKE, event, "event", 0, lag, at))
    finally:
        con.close()


WAITED = "waited"  # a hook phase: inside an agent step, a person's answer to its question was waited for (`seconds`)
WOKE = "woke"  # a hook phase: the event a step waited for came; its time is the event's own, its seconds the lag to hear it
NOT_CHECKS = (WAITED, WOKE)  # hook phases that record a step's time, not a command it ran


def checks(hooks: list[dict]) -> list[dict]:
    """The hooks that are commands a step ran (its checks), without those that record its time (NOT_CHECKS)."""
    return [h for h in hooks if h["phase"] not in NOT_CHECKS]


def waits(project: str, since: dt.datetime | None = None) -> dict[tuple[str, int], float]:
    """How long each step attempt of a project's runs waited for a person inside it (an agent step blocked on a
    question, or past its budget): (run id, step seq) → seconds, only where it did. One query, as `reasons`."""
    con = connect()
    try:
        sql, args = ("SELECT h.run, h.seq, SUM(h.seconds) FROM hooks h JOIN runs r ON r.id = h.run "
                     "WHERE r.project=? AND h.phase=?"), [project, WAITED]
        if since:
            sql += " AND r.started >= ?"
            args.append(since.astimezone(dt.timezone.utc).isoformat(timespec="microseconds"))
        return {(run, seq): float(total or 0) for run, seq, total in con.execute(sql + " GROUP BY h.run, h.seq", args)}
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


def output_begin(run_id: str, seq: int, step: str, attempt: int, base: str, head: str = "") -> None:
    """A step attempt starts: the working tree it starts from (a snapshot's tree id) and the commit it starts on
    (`head`, until `output_end` records the one it left)."""
    con = connect()
    try:
        con.execute("INSERT OR IGNORE INTO outputs(run, seq, step, attempt, base, head) VALUES(?,?,?,?,?,?)",
                    (run_id, seq, step, attempt, base, head))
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


def outputs_of(run_ids: Iterable[str]) -> dict[tuple[str, int], dict[str, Any]]:
    """Every step attempt's outputs in these runs: (run id, step seq) → its row, as `outputs` gives it. One query
    for the lot, whatever their number (the ids go in as one JSON value)."""
    con = connect()
    try:
        rows = con.execute(f"SELECT run, {', '.join(OUTPUT_COLUMNS)} FROM outputs WHERE run IN "
                           "(SELECT value FROM json_each(?))", (json.dumps(list(run_ids)),)).fetchall()
    finally:
        con.close()
    return {(row[0], row[1]): {k: json.loads(v or "[]") if k in _JSON_COLUMNS else v
                               for k, v in zip(OUTPUT_COLUMNS, row[1:])} for row in rows}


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


def finish(run_id: str, result: str, says: str = "") -> Run:
    """End the run. `says`: why, when no step of it says (the engine failed it between steps)."""
    run = _need(run_id)
    if run.ended:
        return run
    run.ended, run.result, run.says = now(), result, says or run.says
    con = connect()
    try:
        con.execute("UPDATE runs SET ended=?, result=?, says=? WHERE id=?", (run.ended, result, run.says, run_id))
        con.commit()
    finally:
        con.close()
    undrive(run_id)
    return run


def driven_dir() -> Path:
    """One file per chat that has an agent step of a session run open, named by the chat's id and holding the run's:
    the guard's hook looks here before it starts any code. Empty when no chat drives a step."""
    return Path(os.environ.get("FACTORY_ENGINE_STATE", "~/.local/state/solo")).expanduser() / "driven"


def drive(run_id: str, session: str) -> None:
    """`session` has the run's agent step open now; a run resumed in another chat is that chat's."""
    undrive(run_id)
    if re.fullmatch(r"[\w-]+", session):
        driven_dir().mkdir(parents=True, exist_ok=True)
        (driven_dir() / session).write_text(run_id)


def undrive(run_id: str) -> None:
    """The run's agent step is closed: no chat is held to it."""
    for mark in driven_dir().glob("*"):
        with contextlib.suppress(OSError):
            if mark.read_text() == run_id:
                mark.unlink(missing_ok=True)


def driven(session: str) -> Run | None:
    """The run whose agent step this chat has open, else None (a marker left behind by a closed step counts for nothing)."""
    mark = driven_dir() / session
    if not re.fullmatch(r"[\w-]+", session) or not mark.is_file():
        return None
    run = get(mark.read_text())
    return run if run and not run.ended and run.open_step else None


def why(run: Run) -> str:
    """Why a failed or refused run ended, in words: what the run says, else what its failed step left. Every page that
    shows a failed run reads this one."""
    if run.says:
        return run.says
    if run.result != "failed":
        return ""
    failed = next((s for s in reversed(run.steps) if s.result == "failed"), None)
    if failed is None:
        return "no step failed: the engine failed the run between steps"
    note = next((str(o["note"]) for o in outputs(run.id) if o["seq"] == failed.seq and o["note"]), "")
    said = f"step `{failed.step}` failed"
    if failed.cause == WORLD:  # outside the change: what is left is a person's
        said += " outside the change; resume the run once what failed it is back"
    return said + (f": {note}" if note else "")


def resumable(run: Run) -> bool:
    """A run that can go on from where it is: one that failed (its last step runs again, or the next one if the engine
    failed it between steps), or one the machine's sleep cut short. A run a person ended starts anew."""
    last = run.steps[-1] if run.steps else None
    if not run.ended:
        return False
    if run.result == "interrupted":
        return last is not None and last.result == "interrupted"
    return run.result == "failed"


def reruns(run: Run) -> str:
    """The step that runs again when `run` is resumed; "" when it goes on with the next one."""
    last = run.steps[-1] if run.steps else None
    return last.step if last and (last.result in ("failed", "interrupted") or last.cause == ENGINE) else ""


def reopen(run_id: str) -> Run:
    """Open a resumable run again, unless another run now holds its work (`Busy`); one that takes a run place waits
    for one again (`take`). Already open: left as it is."""
    run = _need(run_id)
    if not run.ended:
        return run
    if not resumable(run):
        raise RunLogError(f"run `{run_id}` ended {run.result} on its own: start a new run")
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")  # the check and the write as one, as in `start`
        if other := _busy(con, run.project, run.process, run.target, run.subject):
            raise Busy(other)
        con.execute("UPDATE runs SET ended=NULL, result=NULL, says='', held=?, data=? WHERE id=?",  # it takes a place again
                    (PLACE if run.data.get(SLOT) else run.held,
                     json.dumps({**run.data, SLOT: TAKES} if run.data.get(SLOT) else run.data), run_id))
        if reruns(run):  # it runs again, however often it failed or was cut short: a person says its cause is fixed. The
            # class it failed with stays beside the mark, so the ruler still counts the failure by its class
            last = run.steps[-1]
            con.execute("UPDATE steps SET cause=? WHERE run=? AND seq=?", (resume(last.cause), run_id, last.seq))
        con.commit()
    finally:
        con.close()
    return _need(run_id)


def streak(project: str, process: str, step: str) -> int:
    """How many of a person's answers to this human step in a row, newest first, were approvals as is (D-7's
    record): one that carried a note ends the count, as a change does. Self-approvals don't count, and the count starts again after the step last lost its trust (D-8)."""
    lost = trust_lost(project, process, step)
    con = connect()
    count = 0
    try:
        rows = con.execute(  # read newest first, a row at a time, up to the first answer that ends the count
            "SELECT s.result, COALESCE(o.note, '') FROM steps s JOIN runs r ON r.id = s.run "
            "LEFT JOIN outputs o ON o.run = s.run AND o.seq = s.seq WHERE r.project=? AND r.process=? AND s.step=? "
            "AND s.ended IS NOT NULL AND s.auto = 0 AND s.ended > ? ORDER BY s.ended DESC",
            (project, process, step, lost["at"] if lost else ""))
        for result, note in rows:
            if result != "approved" or note.strip():
                break
            count += 1
    finally:
        con.close()
    return count


def failed_row(project: str, process: str, executor: str = "engine") -> list[Run]:
    """The failed runs of a process in a row, newest first: an ok run ends the row; an interrupted, stopped, skipped or
    person-ended run is not in it and does not end it (the engine pauses a flow's schedules by it:
    flow.failed_before)."""
    con = connect()
    try:
        rows = con.execute(f"SELECT {RUN_COLUMNS} FROM runs WHERE project=? AND process=? AND executor=? "
                           "AND ended IS NOT NULL ORDER BY ended DESC", (project, process, executor))  # up to an ok
        found = []
        for row in rows:
            run = _load(con, row)
            if run.result == "ok":
                break
            if run.result == "failed":
                found.append(run)
        return found
    finally:
        con.close()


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


def _open(con: sqlite3.Connection) -> list[Run]:
    return _loads(con, con.execute(f"SELECT {RUN_COLUMNS} FROM runs WHERE ended IS NULL ORDER BY started").fetchall())


def open_runs() -> list[Run]:
    """Every run that has not ended, oldest first: the inbox reads the ones waiting for a person."""
    con = connect()
    try:
        return _open(con)
    finally:
        con.close()


def recent(limit: int = 20, project: str = "") -> list[Run]:
    """The latest runs of every process on this machine, newest first; of one project when named."""
    return find(project, newest_first=True, limit=limit)


def started_since(when: dt.datetime) -> list[Run]:
    """Every run of every project and process on this machine that started at `when` or later, newest first."""
    return find(since=when, newest_first=True)


def runs(project: str, process: str | None = None, since: dt.datetime | None = None) -> list[Run]:
    return find(project, since=since, **({"process": process} if process else {}))


def reasons_of(run_ids: Iterable[str]) -> dict[tuple[str, int], str]:
    """The words kept with each step attempt of these runs, as `reasons` gives them; one query for the lot."""
    con = connect()
    try:
        return {(run, seq): note for run, seq, note in con.execute(
            "SELECT run, seq, note FROM outputs WHERE note != '' AND run IN (SELECT value FROM json_each(?))",
            (json.dumps(list(run_ids)),)).fetchall()}
    finally:
        con.close()


def runs_on(project: str, target: str, subject: str) -> list[Run]:
    """Every run of a project on one subject (a task), oldest first: one indexed read (runs_subject)."""
    con = connect()
    try:
        return [_load(con, row) for row in con.execute(
            f"SELECT {RUN_COLUMNS} FROM runs WHERE project=? AND target=? AND subject=? ORDER BY started",
            (project, target, subject)).fetchall()]
    finally:
        con.close()


def reasons(project: str, since: dt.datetime | None = None) -> dict[tuple[str, int], str]:
    """The words kept with each step attempt of a project's runs (a failed step's problem, a person's note with an
    answer): (run id, step seq) → text, only where there are some. One query, so a window of runs is read at once."""
    con = connect()
    try:
        sql, args = ("SELECT o.run, o.seq, o.note FROM outputs o JOIN runs r ON r.id = o.run "
                     "WHERE r.project=? AND o.note != ''"), [project]
        if since:
            sql += " AND r.started >= ?"
            args.append(since.astimezone(dt.timezone.utc).isoformat(timespec="microseconds"))
        return {(run, seq): note for run, seq, note in con.execute(sql, args).fetchall()}
    finally:
        con.close()


@dataclass(frozen=True)
class TriggerRead:
    """One read of a flow that decides at its trigger: when, what started it, what it found, and the run it started
    ("" none)."""

    at: str
    trigger: str
    event: str
    idle: bool  # it found nothing to do: no run started
    said: str
    run: str


def read_at_trigger(project: str, process: str, trigger: str, event: str, idle: bool, said: str,
                    run: str = "") -> None:
    """Record a read a flow made at its trigger (flow_start): every one, whether it started a run or not."""
    with contextlib.closing(store(beside("trigger-reads"), READS, READS_INDEXES)) as con, con:
        con.execute("INSERT INTO reads VALUES(?,?,?,?,?,?,?,?)",
                    (project, process, now(), trigger, event, int(idle), said, run))


def trigger_reads(project: str, process: str, since: str = "") -> list[TriggerRead]:
    """The reads a flow made at its trigger since `since` (all when ""), oldest first."""
    with contextlib.closing(store(beside("trigger-reads"), READS, READS_INDEXES)) as con:
        rows = con.execute("SELECT at, trigger, event, idle, said, run FROM reads WHERE project=? AND process=? AND at>=? "
                           "ORDER BY at", (project, process, since)).fetchall()
    return [TriggerRead(at, trigger, event, bool(idle), said, run) for at, trigger, event, idle, said, run in rows]


# a flow's reads at its trigger since a time, counted in the database through reads_flow: (looked, started a run,
# found nothing), then the last read that found nothing
TRIGGER_COUNTS = ("SELECT COUNT(*), COUNT(NULLIF(run, '')), COALESCE(SUM(idle), 0) FROM reads "
                  "WHERE project=? AND process=? AND at>=?",
                  "SELECT at, said FROM reads WHERE project=? AND process=? AND at>=? AND idle=1 ORDER BY at DESC LIMIT 1")


def trigger_read_counts(project: str, process: str, since: str = "") -> tuple[int, int, int, str, str]:
    """(looked, started a run, found nothing, the last that found nothing's time and words) over the reads a flow made
    at its trigger since `since` (all when ""): what its page shows, counted where the rows are."""
    with contextlib.closing(store(beside("trigger-reads"), READS, READS_INDEXES)) as con:
        looked, started, idle = con.execute(TRIGGER_COUNTS[0], (project, process, since)).fetchone()
        last = con.execute(TRIGGER_COUNTS[1], (project, process, since)).fetchone() or ("", "")
    return int(looked), int(started), int(idle), str(last[0]), str(last[1])
