"""The run log's slot limit (sfactory/runlog.py `Slots`): how many runs may work at once, counted in the same
transaction as the insert, so two processes (two engine builds side by side) never take one free slot twice; and
`reasons`, the words of a window's step attempts. `write_run` writes runs at given times for any test that needs them.
Run: python3 -m unittest discover -s tests"""

from __future__ import annotations

import datetime as dt
import multiprocessing
import os
import sqlite3
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest import mock

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import runlog  # noqa: E402

HOLDS = {runlog.SLOT: "yes"}
DEADLINE = 60.0


def start(project: str, key: str, within: runlog.Slots | None = None, data: dict[str, str] | None = None) -> runlog.Run:
    return runlog.start(project, "", "feature", target="task", subject=key, executor="engine",
                        data=HOLDS if data is None else data, within=within)


def compete(db: str, key: str, about_to_call: Any, said: Any) -> None:
    """One engine process taking the last free slot."""
    os.environ["FACTORY_RUNS_DB"] = db
    about_to_call.set()
    try:
        said.put(("started", start("p", key, runlog.Slots(1, 9)).subject))
    except runlog.Full:
        said.put(("full", key))


class SlotsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = str(Path(tmp.name) / "runs.db")
        env = mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": self.db})
        env.start()
        self.addCleanup(env.stop)

    def test_a_waiting_run_an_ended_one_and_one_with_no_slot_hold_none(self) -> None:
        waits, ended = start("p", "1"), start("p", "2")
        start("p", "3", data={})  # an approval's own run
        start("p", "4")
        start("other", "5")
        runlog.finish(ended.id, "ok")
        slots = runlog.Slots(project=3, machine=3, waiting=frozenset({waits.id}))
        runs = runlog.open_runs()
        self.assertEqual((slots.used(runs, "p"), slots.used(runs)), (1, 2))  # p: task 4; the machine: 4 and 5
        self.assertEqual(slots.free(runs, "p"), 1)  # the project has 2 left, the machine 1

    def test_the_project_and_the_machine_each_bind(self) -> None:
        start("p", "1")
        start("other", "2")
        runs = runlog.open_runs()
        for project, machine, free in ((1, 9, 0), (2, 9, 1), (9, 2, 0), (9, 3, 1), (4, 4, 2), (1, 1, 0)):
            self.assertEqual(runlog.Slots(project, machine).free(runs, "p"), free, (project, machine))
        with self.assertRaises(runlog.Full):
            start("p", "3", runlog.Slots(1, 9))
        with self.assertRaises(runlog.Full):
            start("p", "3", runlog.Slots(9, 2))
        self.assertEqual([r.subject for r in runlog.runs("p")], ["1"])  # nothing recorded for a refused start
        start("p", "3", runlog.Slots(2, 3))
        start("p", "4")  # a person's start is held to no limit

    def test_the_latest_runs_of_one_project_among_others_newer_ones(self) -> None:
        for n, (project, key) in enumerate((("p", "1"), ("p", "2"), ("p", "3"), ("other", "4"), ("other", "5"))):
            run = start(project, key)
            with sqlite3.connect(self.db) as con:  # each a minute after the one before
                con.execute("UPDATE runs SET started = ? WHERE id = ?", (f"2026-12-01T10:0{n}:00+00:00", run.id))
            con.close()
        self.assertEqual([r.subject for r in runlog.recent(2, "p")], ["3", "2"])
        self.assertEqual([r.subject for r in runlog.recent(3)], ["5", "4", "3"])
        self.assertEqual(runlog.recent(3, "nowhere"), [])

    def test_two_processes_on_one_free_slot_record_one_run(self) -> None:
        runlog.connect().close()  # the schema is there before the lock is held
        ctx = multiprocessing.get_context("spawn")
        said, ready = ctx.Queue(), [ctx.Event(), ctx.Event()]
        both = [ctx.Process(target=compete, args=(self.db, key, event, said)) for key, event in zip(("1", "2"), ready)]
        gate = sqlite3.connect(self.db, isolation_level=None)
        self.addCleanup(gate.close)
        gate.execute("BEGIN IMMEDIATE")  # neither can count or insert until both are about to
        try:
            for proc in both:
                proc.start()
                self.addCleanup(proc.kill)
            for event in ready:
                self.assertTrue(event.wait(DEADLINE), "a process never reached its start")
        finally:
            gate.execute("ROLLBACK")
        got = dict(said.get(timeout=DEADLINE) for _ in both)
        for proc in both:
            proc.join(DEADLINE)
        self.assertEqual(sorted(got), ["full", "started"])
        self.assertEqual([r.subject for r in runlog.open_runs()], [got["started"]])


def write_run(rows: Sequence[Mapping[str, Any]], now: dt.datetime) -> list[runlog.Run]:
    """Runs, their steps and the words kept with each step, written straight into the run log (`$FACTORY_RUNS_DB`) at
    given times, because `runlog.start`, `begin` and `end` stamp the real clock. A row: `id`, `project` ("p"), `process`
    ("flow"), `target` ("project") and `subject` (""), `started` and `ended` in seconds before `now` (`ended` None: still open), `result`, and `steps`, each
    `step`, `begun`, `ended`, `result`, `person`, `auto`, `cause`, `note` (the words, "" for none)."""
    def at(ago: float | None) -> str | None:
        return None if ago is None else (now - dt.timedelta(seconds=ago)).astimezone(dt.timezone.utc).isoformat(
            timespec="microseconds")

    out = []
    con = runlog.connect()
    try:
        for row in rows:
            run = runlog.Run(id=row["id"], project=row.get("project", "p"), root="", process=row.get("process", "flow"),
                             target=row.get("target", "project"), subject=row.get("subject", ""), who="desk", session="", executor="engine", billing="plan",
                             started=at(row["started"]) or "", ended=at(row.get("ended")), result=row.get("result"))
            runlog._insert(con, run)
            for seq, s in enumerate(row.get("steps", ()), 1):
                attempt = sum(x["step"] == s["step"] for x in row["steps"][:seq])
                con.execute("INSERT INTO steps(run, seq, step, attempt, begun, ended, result, model, auto, who, person, "
                            "cause) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                            (run.id, seq, s["step"], attempt, at(s["begun"]), at(s.get("ended")), s.get("result"), "",
                             int(s.get("auto", False)), "desk" if s.get("person") else "", int(s.get("person", False)),
                             s.get("cause", "")))
                con.execute("INSERT INTO outputs(run, seq, step, attempt, base, note) VALUES(?,?,?,?,?,?)",
                            (run.id, seq, s["step"], attempt, "", s.get("note", "")))
            out.append(run)
        con.commit()
    finally:
        con.close()
    return out


class ReasonsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(Path(tmp.name) / "runs.db")})
        env.start()
        self.addCleanup(env.stop)

    def test_reasons_reads_the_window(self) -> None:
        now = dt.datetime(2026, 12, 22, 12, tzinfo=dt.timezone.utc)
        day = 86400
        write_run([
            {"id": "new", "started": day, "ended": day - 60, "result": "failed",
             "steps": [{"step": "build", "begun": day, "ended": day - 30, "result": "ok"},
                       {"step": "build", "begun": day - 30, "ended": day - 60, "result": "failed",
                        "note": "the tests did not pass"}]},
            {"id": "old", "started": 40 * day, "ended": 40 * day - 60, "result": "failed",
             "steps": [{"step": "build", "begun": 40 * day, "ended": 40 * day - 60, "result": "failed",
                        "note": "too old"}]},
            {"id": "theirs", "project": "q", "started": day, "ended": day - 60, "result": "failed",
             "steps": [{"step": "build", "begun": day, "ended": day - 60, "result": "failed", "note": "not ours"}]},
        ], now)
        self.assertEqual(runlog.reasons("p", now - dt.timedelta(days=30)), {("new", 2): "the tests did not pass"})
        self.assertEqual(runlog.reasons("p"), {("new", 2): "the tests did not pass", ("old", 1): "too old"})
        self.assertEqual(runlog.reasons("q"), {("theirs", 1): "not ours"})
        self.assertEqual(runlog.reasons("nowhere"), {})


class StreakTest(unittest.TestCase):
    """T5c: the trust streak (D-7) counts approvals as is: one that carried a note was not, so it ends the count."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(Path(tmp.name) / "runs.db")})
        env.start()
        self.addCleanup(env.stop)

    def answer(self, result: str, note: str = "") -> None:
        run = runlog.start("p", "", "feature", subject=f"{result}-{note}")
        row = runlog.begin(run.id, "approve")
        runlog.end(run.id, result, who="desk", person=True)
        if note:  # kept with the answer, as flow.answer keeps a person's words
            runlog.output_begin(run.id, row.seq, "approve", row.attempt, "")
            runlog.output_end(run.id, row.seq, note=note)
        runlog.finish(run.id, "stopped")

    def test_an_approval_with_a_note_ends_the_streak_and_one_without_counts(self) -> None:
        self.answer("approved")
        self.answer("approved", "keep the old name in the docs")
        self.assertEqual(runlog.streak("p", "feature", "approve"), 0)  # the newest was not as is
        self.answer("approved")
        self.answer("approved")
        self.assertEqual(runlog.streak("p", "feature", "approve"), 2)  # back to the one with a note
        self.answer("changes", "rename it")
        self.assertEqual(runlog.streak("p", "feature", "approve"), 0)


if __name__ == "__main__":
    unittest.main()
