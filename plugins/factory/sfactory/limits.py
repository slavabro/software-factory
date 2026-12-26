"""The line's limits and the stop rule (docs/factory-sdlc.md, "The stop rule"; settings `[limits]`, config.Limits).

The line is a project's delivery flows: those with a step that lands (flowstats.deploys). Its numbers are the ruler's
(flowstats.rule), measured over the last `window` tasks the line started, and the age of the oldest change open now.
Over a limit, dispatch starts no new task but a fix to the line: a task whose kind belongs to the release department
(it lands work: pull requests, the gate, CI, deploys), and support opens a case for it in the Inbox. The stop ends
when every number is back under its limit, or when the principal says so: a task they start by hand is never held, and
a limit they change (a settings change) is in force once it merges.

`judge` is the model: the runs in, a `Reading` out, no I/O. `read` reads the run log and the flows as merged: the
dispatch flow's queue, support's sweep and the engine's read (`/projects/{project}/limits`) all call it."""

from __future__ import annotations

import dataclasses
import datetime as dt
import math
import sqlite3
import statistics
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from typing import Any

from . import config as config_mod
from . import flowstats, runlog, sdlc

CASE_KEY = "limits"  # the key of support's case for a crossing (`support.reported`)


# How many a median must rest on before one value alone can't set it: the least the lead time is judged from
# source: the median's breakdown point is one half (Huber, Robust Statistics, 1981): among fewer than three, one value is half
MEDIAN_LEAST = 3


def least(limit_percent: int) -> int:
    """How many a share must rest on before it is judged against its limit: enough that no one of them carries it over
    by itself (one of n is 100/n percent of it), derived from the person's own limit."""
    return max(1, math.ceil(100 / limit_percent)) if limit_percent > 0 else 1


@dataclass(frozen=True)
class Figure:
    """One number against its limit. `value` None: nothing to measure; `backing` below `least`: too few to judge."""
    key: str  # its setting in [limits]
    words: str
    unit: str  # hours | percent
    value: float | None
    limit: int
    backing: int  # how many it rests on: tasks, runs, landings or open changes
    least: int

    @property
    def over(self) -> bool:
        return self.value is not None and self.backing >= self.least and self.value > self.limit

    def said(self) -> str:
        shown = (f"{self.value:.1f} h" if self.unit == "hours" else f"{self.value:.0f}%") if self.value is not None else "—"
        limit = f"{self.limit} h" if self.unit == "hours" else f"{self.limit}%"
        return f"{self.words} is {shown}, over its limit of {limit}"

    def as_dict(self) -> dict[str, Any]:
        return {**dataclasses.asdict(self), "over": self.over}


@dataclass(frozen=True)
class Reading:
    """The line's numbers over the window, each against its limit."""
    window: int  # the tasks it is measured over, at most
    tasks: tuple[str, ...]  # the window's tasks, oldest first
    until: str
    figures: tuple[Figure, ...]
    machine: float = 0.0  # the window's machine time, seconds
    lost: tuple[flowstats.Lost, ...] = ()  # the part of it that brought no value (flowstats.lost): shown, no limit
    ended: tuple[str, ...] = ()  # crossings a person ended the stop for (`end`) that are still over
    ended_by: str = ""
    ended_at: str = ""

    @property
    def over(self) -> tuple[Figure, ...]:
        return tuple(f for f in self.figures if f.over)

    @property
    def stops(self) -> tuple[Figure, ...]:
        """The crossings that stop the line: those over that no person ended the stop for."""
        return tuple(f for f in self.over if f.key not in self.ended)

    def says(self) -> str:
        """Which limits stop the line, in words; "" when none does."""
        return "; ".join(f.said() for f in self.stops)

    def as_dict(self) -> dict[str, Any]:
        return {"window": self.window, "tasks": list(self.tasks), "until": self.until,
                "figures": [f.as_dict() for f in self.figures], "over": [f.key for f in self.over],
                "stops": [f.key for f in self.stops], "says": self.says(),
                "machine": self.machine, "lost": flowstats.lost_by_class(self.lost),
                "lost_parts": [p.as_dict() for p in flowstats.parts(self.lost, by_cause=False)],
                "ended": {"keys": list(self.ended), "by": self.ended_by, "at": self.ended_at} if self.ended else None}


SCHEMA = "CREATE TABLE IF NOT EXISTS ended(project TEXT PRIMARY KEY, keys TEXT, by TEXT, at TEXT);"


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    with closing(runlog.store(runlog.beside("line"), SCHEMA)) as con:  # beside the run log, waiting as it does
        with con:
            yield con


def end(project: str, keys: Iterable[str], by: str) -> None:
    """A person ends the stop for these crossings: they stop nothing while they stay over."""
    at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    with _db() as con:
        con.execute("INSERT INTO ended(project, keys, by, at) VALUES (?, ?, ?, ?) ON CONFLICT(project) DO UPDATE SET "
                    "keys=excluded.keys, by=excluded.by, at=excluded.at", (project, " ".join(sorted(keys)), by, at))


def ended(project: str) -> tuple[tuple[str, ...], str, str]:
    """(the crossings a person ended the stop for, who, when); ((), "", "") when none is."""
    with _db() as con:
        row = con.execute("SELECT keys, by, at FROM ended WHERE project=?", (project,)).fetchone()
    return (tuple(row[0].split()), row[1], row[2]) if row else ((), "", "")


def _spent(project: str) -> None:
    with _db() as con:
        con.execute("DELETE FROM ended WHERE project=?", (project,))


def fixers(org: Any = None) -> frozenset[str]:
    """The departments whose tasks fix the line itself (the org's `fixes_line`): the stop never holds them."""
    from . import org as org_mod

    return frozenset(d.id for d in (org or org_mod.load()).departments if d.fixes_line)


def _merged(units: Sequence[flowstats.Elapsed], end: str) -> flowstats.Elapsed:
    """One task's time over every delivery flow it ran in."""
    ended = None if any(u.ended is None for u in units) else max(str(u.ended) for u in units)
    started = min(u.started for u in units)
    return flowstats.Elapsed(units[0].unit, tuple(r for u in units for r in u.runs), started, ended,
                             flowstats.seconds(started, ended or end) or 0.0, sum(u.machine for u in units),
                             sum(u.person for u in units), sum(u.repeated for u in units), any(u.landed for u in units),
                             tuple(x for u in units for x in u.lost))


def judge(runs: Mapping[str, Sequence[runlog.Run]], plans: Mapping[str, Sequence[Mapping[str, Any]]],
          limits: config_mod.Limits, until: dt.datetime, window: Sequence[str],
          waits: Mapping[tuple[str, int], float] | None = None, lane: Sequence[Any] = (), **found: Any) -> Reading:
    """The reading of the line. `runs`: each delivery flow's runs; `plans`: each one's plan (flow.plan); `waits`: a
    person's waits inside agent steps (flow.person_waits); `lane`: the lane's record (merge/queue.py); `found`: what
    flowstats.rule reads to say where time was lost (outputs, keys, reasons). `window`: the tasks
    measured, oldest first, as the run log gives them (runlog.latest_subjects: the last `limits.window` tasks the
    line started before `until`); a run on no task is not the line's."""
    end = until.isoformat(timespec="microseconds")
    live = {pid: [r for r in rs if r.on("task") and r.result != "skipped" and (runlog.parse_ts(r.started) or until) < until]
            for pid, rs in runs.items()}
    chosen = set(window)
    rules = [flowstats.rule([r for r in rs if r.subject in chosen], plans[pid], until, waits, lane, **found)
             for pid, rs in live.items()]
    units: dict[str, list[flowstats.Elapsed]] = {}
    for rule in rules:
        for t in rule.tasks:
            units.setdefault(t.unit, []).append(t)
    tasks = [_merged(us, end) for us in units.values()]
    done = [t.seconds for t in tasks if t.ended]
    ended, failed = sum(r.ended for r in rules), sum(r.failed for r in rules)
    machine, repeated = sum(t.machine for t in tasks), sum(t.repeated for t in tasks)
    landings, rollouts = sum(r.landings for r in rules), sum(r.troubled for r in rules)
    ages = [flowstats.seconds(r.started, end) or 0.0 for rs in live.values() for r in rs if not r.ended]
    values: dict[str, tuple[float | None, int, int]] = {  # key → (value, backing, least)
        "lead_hours": (statistics.median(done) / 3600 if done else None, len(done), MEDIAN_LEAST),
        "open_hours": (max(ages) / 3600 if ages else None, len(ages), 1),  # one change open too long is enough
        "failed_percent": (100 * failed / ended if ended else None, ended, least(limits.failed_percent)),
        "repeated_percent": (100 * repeated / machine if machine else None, len(tasks), least(limits.repeated_percent)),
        "rollout_failed_percent": (100 * rollouts / landings if landings else None, landings,
                                   least(limits.rollout_failed_percent)),
    }
    figures = tuple(Figure(key, words, key.rpartition("_")[2], values[key][0], getattr(limits, key), values[key][1],
                           values[key][2]) for key, words in config_mod.LIMIT_WORDS.items())
    return Reading(limits.window, tuple(window), end, figures, machine, tuple(x for t in tasks for x in t.lost))


def delivery_flows(project: sdlc.Project) -> dict[str, list[dict[str, Any]]]:
    """The line: each flow of the project with a step that lands, and its plan. A flow that can't be read is left out
    (`factory sdlc check` says why)."""
    from . import flow

    out = {}
    for pid in sorted(project.processes):
        try:
            entries = flow.plan(project, pid)
        except flow.FlowError:
            continue
        if any(flowstats.deploys(e) for e in entries):
            out[pid] = entries
    return out


def read(project: sdlc.Project, until: dt.datetime | None = None) -> Reading:
    """The line's reading now (or at `until`), from the run log and the flows as `project` has them. The run log is
    asked for the window's tasks first (runlog.latest_subjects), then for the runs since the window began and the
    open ones: what is read grows with the window, never with the log's history."""
    from . import flow
    from .merge import queue as lane_queue

    until = until or dt.datetime.now(dt.timezone.utc)
    plans = delivery_flows(project)
    pid = project.cfg.project
    firsts = runlog.latest_subjects(pid, sorted(plans), "task", until, project.cfg.limits.window)
    window = [subject for subject, _ in firsts]
    since = runlog.parse_ts(firsts[0][1]) if firsts else None  # the window's first start: every run of it is later
    runs = {p: [r for r in (runlog.find(pid, process=p, since=since) if since else []) if r.on("task") in window]
            for p in plans}
    mine = [r for rs in runs.values() for r in rs]
    for p in plans:  # a change still open counts for how long the line holds one open, whenever it began
        runs[p] += [r for r in runlog.find(pid, process=p, open_only=True) if r.on("task") and r.subject not in window]
    ids = [r.id for r in mine]
    lane = lane_queue.entries(pid, (lane_queue.LANDED,), landed_since=since.astimezone(dt.timezone.utc).isoformat(
        timespec="microseconds")) if since else []  # the window's landings, and their reverts
    reading = judge(runs, plans, project.cfg.limits, until, window, flow.person_waits(pid, mine, since, until), lane,
                    outputs=runlog.outputs_of(ids), keys=flow.cause_keys(mine), reasons=runlog.reasons_of(ids))
    keys, by, at = ended(pid)
    still = tuple(k for k in keys if k in {f.key for f in reading.over})
    if keys and not still:
        _spent(pid)  # none of them is over any more: the next crossing stops the line again
    return dataclasses.replace(reading, ended=still, ended_by=by if still else "", ended_at=at if still else "")
