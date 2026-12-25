"""The run log's run places (sfactory/runlog.py `Slots`, `take`): how many runs may work at once, every start and
every resume taking one in one transaction, so two processes (two engine builds side by side) never take one free
place twice, and a run with none free waiting its turn, a resume before a new start; and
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


def start(project: str, key: str, data: dict[str, str] | None = None, placed: bool = True) -> runlog.Run:
    """A run on a task; `placed`: it took its run place (a roomy limit), else it is recorded waiting for one."""
    run = runlog.start(project, "", "feature", target="task", subject=key, executor="engine",
                       data=HOLDS if data is None else data)
    if placed:
        assert runlog.take(run.id, runlog.Slots(99, 99)).go
    return run


def compete(db: str, run_id: str, about_to_call: Any, said: Any) -> None:
    """One engine process taking the last free place."""
    os.environ["FACTORY_RUNS_DB"] = db
    about_to_call.set()
    said.put(("placed" if runlog.take(run_id, runlog.Slots(1, 9)).go else "waits", run_id))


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
        third = start("p", "3", placed=False)
        self.assertEqual(runlog.get(third.id).held, "place")  # recorded waiting for a place
        self.assertEqual(runlog.Slots(2, 9).free(runlog.open_runs(), "p"), 0)  # the place left is its, not a new one's
        self.assertEqual(runlog.take(third.id, runlog.Slots(1, 9)).limit, "project")
        self.assertEqual(runlog.take(third.id, runlog.Slots(9, 2)).limit, "machine")
        self.assertTrue(runlog.take(third.id, runlog.Slots(2, 3)).go)
        self.assertEqual(runlog.get(third.id).held, "")

    def test_a_third_start_waits_while_two_hold_the_places_and_says_who(self) -> None:
        slots = runlog.Slots(2, 9)
        one, two, three = start("p", "1", placed=False), start("p", "2", placed=False), start("p", "3", placed=False)
        self.assertTrue(runlog.take(one.id, slots).go and runlog.take(two.id, slots).go)
        place = runlog.take(three.id, slots)
        self.assertFalse(place.go)
        self.assertEqual([r.id for r in place.holders], [one.id, two.id])
        self.assertEqual(place.says, f"waits for a run place: this project's 2 held by feature on task 1 ({one.id}); "
                                     f"feature on task 2 ({two.id})")
        runs = runlog.open_runs()
        self.assertEqual((runlog.get(three.id).held, slots.used(runs, "p"), slots.free(runs, "p")), ("place", 2, 0))
        self.assertEqual(runlog.take(three.id, slots).go, False)  # asked again: still its turn to wait
        runlog.finish(one.id, "ok")
        self.assertTrue(runlog.take(three.id, slots).go)
        self.assertEqual(runlog.get(three.id).held, "")
        self.assertTrue(runlog.take(three.id, slots).go)  # asked again: it keeps its place

    def test_a_resume_goes_before_a_waiting_new_start(self) -> None:
        working, waiting = start("p", "1", placed=False), start("p", "2")
        asking = runlog.Slots(1, 9, frozenset({waiting.id}))  # it waits for a person: it holds no place
        self.assertTrue(runlog.take(working.id, asking).go)
        late_start = start("p", "3", placed=False)
        self.assertFalse(runlog.take(late_start.id, asking).go)  # the new start waits first
        slots = runlog.Slots(1, 9)
        runlog.begin(waiting.id, "design")  # the waiting run has worked; the person answers and it goes on
        runlog.wait_for_place(waiting.id)
        self.assertFalse(runlog.take(waiting.id, slots).go)
        self.assertEqual([r.id for r in slots.queue(runlog.open_runs(), "p")], [waiting.id, late_start.id])
        runlog.finish(working.id, "ok")
        place = runlog.take(late_start.id, slots)
        self.assertEqual((place.go, place.ahead), (False, 1))  # the resume is ahead of it
        self.assertTrue(runlog.take(waiting.id, slots).go)
        self.assertIn("feature on task 2", runlog.take(late_start.id, slots).says)

    def test_a_run_waiting_for_a_person_or_with_no_slot_goes_at_once_or_holds_none(self) -> None:
        light = start("p", "1", data={}, placed=False)
        self.assertEqual(runlog.get(light.id).held, "")
        self.assertTrue(runlog.take(light.id, runlog.Slots(1, 1)).go)
        runlog.wait_for_place(light.id)
        self.assertEqual(runlog.get(light.id).held, "")
        asks = start("p", "2", placed=False)
        self.assertTrue(runlog.take(asks.id, runlog.Slots(1, 1)).go)
        third = start("p", "3", placed=False)
        self.assertTrue(runlog.take(third.id, runlog.Slots(1, 1, frozenset({asks.id}))).go)

    def test_a_run_waiting_for_an_event_holds_no_place_and_takes_one_again_to_work(self) -> None:
        slots = runlog.Slots(1, 9)
        landing, other = start("p", "1"), start("p", "2", placed=False)
        runlog.begin(landing.id, "landed")
        self.assertFalse(runlog.take(other.id, slots).go)
        self.assertTrue(runlog.await_event(landing.id, ["lane.landed"], {}))  # it waits for the lane: the place goes back
        self.assertFalse(runlog.await_event(landing.id, ["lane.landed"], {}))  # once
        runs = runlog.open_runs()
        self.assertEqual((slots.used(runs, "p"), [r.id for r in slots.queue(runs, "p")]), (0, [other.id]))
        self.assertTrue(runlog.take(other.id, slots).go)
        runlog.wait_for_place(landing.id)  # put out of the lane: its sync needs the code
        self.assertEqual((runlog.get(landing.id).held, runlog.get(landing.id).data[runlog.SLOT]), ("place", "yes"))
        self.assertFalse(runlog.take(landing.id, slots).go)  # the other holds the one place now
        runlog.finish(other.id, "ok")
        self.assertTrue(runlog.take(landing.id, slots).go)
        self.assertEqual(slots.used(runlog.open_runs(), "p"), 1)

    def test_a_run_waiting_for_a_place_or_with_none_gives_nothing_back(self) -> None:
        waiting, light = start("p", "1", placed=False), start("p", "2", data={})
        for run in (waiting, light):
            runlog.begin(run.id, "landed")
        self.assertFalse(runlog.await_event(waiting.id, ["e"], {}) or runlog.await_event(light.id, ["e"], {}))

    def test_the_latest_runs_of_one_project_among_others_newer_ones(self) -> None:
        for n, (project, key) in enumerate((("p", "1"), ("p", "2"), ("p", "3"), ("other", "4"), ("other", "5"))):
            run = start(project, key)
            with sqlite3.connect(self.db) as con:  # each a minute after the one before
                con.execute("UPDATE runs SET started = ? WHERE id = ?", (f"2026-12-01T10:0{n}:00+00:00", run.id))
            con.close()
        self.assertEqual([r.subject for r in runlog.recent(2, "p")], ["3", "2"])
        self.assertEqual([r.subject for r in runlog.recent(3)], ["5", "4", "3"])
        self.assertEqual(runlog.recent(3, "nowhere"), [])

    def test_a_column_matched_against_a_list_is_any_of_them_however_long_the_list(self) -> None:
        on = {key: start("p", key).id for key in ("1", "2", "3")}
        start("other", "1")
        self.assertEqual({r.id for r in runlog.find("p", subject=["1", "3"])}, {on["1"], on["3"]})
        self.assertEqual(runlog.find("p", subject=[]), [])
        with sqlite3.connect(self.db) as con:  # more values than one statement takes as its own
            many = con.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER) + 1
        con.close()
        self.assertEqual({r.id for r in runlog.find("p", subject=[str(n) for n in range(many)])}, {on["1"], on["2"],
                                                                                                    on["3"]})

    def test_two_processes_on_one_free_place_place_one_run(self) -> None:
        ids = [start("p", key, placed=False).id for key in ("1", "2")]
        ctx = multiprocessing.get_context("spawn")
        said, ready = ctx.Queue(), [ctx.Event(), ctx.Event()]
        both = [ctx.Process(target=compete, args=(self.db, key, event, said)) for key, event in zip(ids, ready)]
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
        self.assertEqual(sorted(got), ["placed", "waits"])
        self.assertEqual(runlog.get(got["waits"]).held, "place")
        self.assertEqual(runlog.get(got["placed"]).held, "")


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


class EachTest(unittest.TestCase):
    """runlog.each: the runs `find` matches, newest first, each read only when the walk reaches it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(Path(tmp.name) / "runs.db")})
        env.start()
        self.addCleanup(env.stop)
        now = dt.datetime.now(dt.timezone.utc)
        write_run([{"id": "old", "process": "d", "started": 300, "ended": 290, "steps": [{"step": "s", "begun": 300}]},
                   {"id": "other", "process": "x", "started": 200, "ended": 190},
                   {"id": "new", "process": "d", "started": 100, "ended": None},
                   {"id": "elsewhere", "project": "q", "process": "d", "started": 50, "ended": None}], now)
        self.now = now

    def test_it_walks_newest_first_through_what_matches(self):
        self.assertEqual([r.id for r in runlog.each("p", process="d")], ["new", "old"])
        self.assertEqual([r.id for r in runlog.each("p", since=self.now - dt.timedelta(seconds=250))], ["new", "other"])
        self.assertEqual([s.step for s in list(runlog.each("p", process="d"))[1].steps], ["s"])  # with its steps
        with self.assertRaises(runlog.RunLogError):
            next(runlog.each("p", nothing="d"))

    def test_a_walk_that_stops_reads_no_further(self):
        with mock.patch.object(runlog, "_load", wraps=runlog._load) as load:
            walk = runlog.each("p")
            self.assertEqual(next(walk).id, "new")
            walk.close()
        self.assertEqual(load.call_count, 1)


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

    def test_a_long_streak_is_counted_whole(self) -> None:
        for _ in range(600):  # a step trusted only after hundreds of answers as is still counts every one
            self.answer("approved")
        self.assertEqual(runlog.streak("p", "feature", "approve"), 600)
        self.answer("changes", "rename it")
        self.assertEqual(runlog.streak("p", "feature", "approve"), 0)


if __name__ == "__main__":
    unittest.main()
