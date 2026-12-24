"""sfactory/reports/fill.py: the engine's blocks of a report, built from the run that changed, deterministically: the same events
make the same report, and what a step is compared with was recorded as steps finished, never searched for."""

from __future__ import annotations

import datetime as dt
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import board  # noqa: E402
from sfactory.reports import fill, model  # noqa: E402

T0 = dt.datetime(2026, 12, 16, 10, 0, tzinfo=dt.timezone.utc)
INFO = board.FlowInfo("build", "Quality fix", "quality", (("Plan", ("start", "plan")), ("Build", ("build", "complete"))),
                      {"start": "script", "plan": "agent", "build": "agent", "complete": "agent", "approve": "human"})
NAMES = {"start": "Put the task in progress", "plan": "Plan the fix", "build": "Build", "complete": "Complete", "approve": "You decide"}


def at(minutes: float) -> str:
    return (T0 + dt.timedelta(minutes=minutes)).isoformat()


def step(seq, name, begin, end=None, result=None, person=False, attempt=1):
    return types.SimpleNamespace(seq=seq, step=name, attempt=attempt, begun=at(begin), ended=None if end is None else at(end), result=result, person=person)


def run(steps, ended=None, result="", rid="r1", process="build", project="o/p"):
    r = types.SimpleNamespace(id=rid, project=project, process=process, target="task", subject="300", started=at(0), ended=None if ended is None else at(ended),
                              result=result, steps=steps, who="you", trigger="manual")
    r.open_step = steps[-1] if steps and steps[-1].ended is None else None
    return r


NOW = T0 + dt.timedelta(minutes=50)


def blocks(r, usual=lambda step: None, hooks=(), task=None):
    return fill.engine_blocks(r, usual, INFO, NAMES, list(hooks), task, NOW)


class Blocks(unittest.TestCase):
    def test_a_run_at_an_agent_step_is_running_and_at_a_human_step_waits_for_you(self):
        self.assertEqual(blocks(run([step(1, "start", 0, 1, "ok"), step(2, "plan", 1)]))["states"], [{"word": "running", "text": "Running: Plan the fix"}])
        waits = blocks(run([step(1, "start", 0, 1, "ok"), step(2, "approve", 1, person=True)]))
        self.assertEqual(waits["states"], [{"word": "waiting", "text": "Needs you: You decide"}])

    def test_an_ended_run_says_how_it_ended_and_a_failed_one_says_where(self):
        self.assertEqual(blocks(run([step(1, "start", 0, 1, "ok")], ended=2, result="ok"))["states"][0], {"word": "done", "text": "Done"})
        failed = blocks(run([step(1, "start", 0, 1, "ok"), step(2, "build", 1, 40, "failed")], ended=41, result="failed"))
        self.assertEqual(failed["states"][0], {"word": "failed", "text": "Failed at Build"})
        self.assertEqual(failed["stages"], {"items": ["Plan", "Build"], "at": 1, "failed": True, "note": "step Build"})
        self.assertEqual(blocks(run([step(1, "start", 0, 1, "ok")], ended=2, result="interrupted"))["states"][0]["word"], "interrupted")

    def test_a_task_that_is_done_or_dropped_says_so_beside_the_run(self):
        done = blocks(run([step(1, "start", 0, 1, "ok")], ended=2, result="ok"), task=types.SimpleNamespace(status="done"))
        self.assertEqual([s["text"] for s in done["states"]], ["Done", "The task is done"])
        dropped = blocks(run([step(1, "start", 0, 1, "ok")]), task=types.SimpleNamespace(status="dropped"))
        self.assertEqual(dropped["states"][-1], {"word": "cancelled", "text": "The task is dropped"})

    def test_the_timeline_compares_a_step_with_its_usual_and_a_missing_usual_is_none_never_zero(self):
        usual = {"start": 1.0, "plan": 1.2, "build": 6.0}
        r = run([step(1, "start", 0, 1, "ok"), step(2, "plan", 1, 2.2, "ok"), step(3, "approve", 2.2, 3, "approved", person=True), step(4, "build", 3, 43, "failed")], ended=43, result="failed")
        t = blocks(r, usual.get)["timeline"]
        by = {row["step"]: row for row in t["rows"]}
        self.assertEqual((by["Build"]["flag"], by["Build"]["usual"], by["Build"]["duration"]), ("slow", 6.0, 40.0))
        self.assertEqual((by["You decide"]["flag"], by["You decide"]["usual"]), ("you", None))
        self.assertEqual((by["Plan the fix"]["flag"], by["Plan the fix"]["usual"]), ("", 1.2))
        self.assertEqual(t["claim"], "Build took 40 minutes against a usual 6 minutes")
        self.assertEqual(model.check({"schema": model.SCHEMA, "subject": {"kind": "task", "key": "300", "title": "x"}, "timeline": t}), [])
        none = blocks(run([step(1, "plan", 0, 5, "ok")], ended=5, result="ok"))["timeline"]
        self.assertIsNone(none["rows"][0]["usual"])
        self.assertEqual(none["claim"], "1 step in 5 minutes")

    def test_a_step_a_little_over_its_usual_is_not_slow(self):
        r = run([step(1, "plan", 0, 3, "ok")], ended=3, result="ok")
        self.assertEqual(blocks(r, lambda s: 1.2)["timeline"]["rows"][0]["flag"], "slow")  # 3 minutes against 1.2: more than twice and over a minute more
        self.assertEqual(blocks(r, lambda s: 2.0)["timeline"]["rows"][0]["flag"], "")  # 3 against 2: not twice
        self.assertEqual(blocks(r, lambda s: 1.8)["timeline"]["rows"][0]["flag"], "")  # twice, but not a minute more

    def test_a_retried_step_says_which_attempt_and_a_running_step_counts_to_now(self):
        r = run([step(1, "build", 0, 5, "failed"), step(2, "build", 5, None, attempt=2)])
        rows = blocks(r)["timeline"]["rows"]
        self.assertEqual([x["step"] for x in rows], ["Build", "Build (attempt 2)"])
        self.assertEqual(rows[1]["duration"], 45.0)  # from minute 5 to now, minute 50

    def test_the_proof_counts_what_passed_apart_from_what_did_not(self):
        r = run([step(1, "start", 0, 1, "ok"), step(2, "plan", 1, 2, "ok"), step(3, "build", 2, 9, "failed"), step(4, "complete", 9)], ended=9, result="failed")
        proof = blocks(r, hooks=[{"code": 0}, {"code": 1}, {"code": 0}])["proof"]
        self.assertEqual([(b["label"], b["ok"], b["bad"], b["total"]) for b in proof["bars"]],
                         [("Steps that passed", 2, 1, 3), ("Checks of the steps", 2, 1, 3)])
        self.assertEqual(list(proof), ["bars"])  # the engine states counts only; no sentence of anyone's

    def test_a_run_with_nothing_to_show_has_no_empty_blocks(self):
        b = blocks(run([]))
        self.assertEqual((b["timeline"], b["proof"]), (None, None))
        self.assertEqual([d["k"] for d in b["details"]], ["Flow", "Run", "Started", "Started by"])
        self.assertIsNone(fill.engine_blocks(run([]), lambda s: None, None, {}, [], None, NOW)["stages"])

    def test_the_same_run_always_makes_the_same_blocks(self):
        r = run([step(1, "start", 0, 1, "ok"), step(2, "plan", 1, 4, "ok")], ended=4, result="ok")
        self.assertEqual(blocks(r), blocks(r))

    def test_every_block_it_makes_holds_the_contract(self):
        r = run([step(1, "start", 0, 1, "ok"), step(2, "approve", 1, person=True)])
        report = {"schema": model.SCHEMA, "subject": {"kind": "task", "key": "300", "title": "x"}, **{k: v for k, v in blocks(r).items() if v is not None}}
        self.assertEqual(model.check(report), [])


class Usuals(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(Path(tmp.name) / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.usual = fill.Usual("o/p")

    def passed(self, rid, minutes, name="build", person=False, result="ok"):
        return run([step(1, name, 0, minutes, result, person=person)], ended=minutes, result="ok", rid=rid)

    def test_a_usual_needs_three_earlier_steps_and_is_their_median(self):
        for i, m in enumerate((5, 7)):
            self.usual.record(self.passed(f"r{i}", m))
        self.assertIsNone(self.usual.usual("build", "build"))  # two is not a usual
        self.usual.record(self.passed("r2", 6))
        self.assertEqual(self.usual.usual("build", "build"), 6.0)
        self.assertIsNone(self.usual.usual("build", "plan"))
        self.assertIsNone(self.usual.usual("other", "build"))

    def test_recording_a_step_again_changes_nothing(self):
        for _ in range(3):
            self.usual.record(self.passed("r1", 5))
        self.assertIsNone(self.usual.usual("build", "build"))  # one step, however often it was recorded
        self.assertEqual(len(self.usual._read()["build"]["build"]), 1)

    def test_only_a_step_that_passed_and_that_a_person_did_not_wait_on_counts(self):
        for i in range(4):
            self.usual.record(self.passed(f"f{i}", 30, result="failed"))
            self.usual.record(self.passed(f"p{i}", 30, person=True, result="approved"))
        self.assertIsNone(self.usual.usual("build", "build"))

    def test_only_the_last_twelve_are_kept(self):
        for i in range(15):
            self.usual.record(self.passed(f"r{i:02d}", i + 1))
        kept = list(self.usual._read()["build"]["build"])
        self.assertEqual((len(kept), kept[0], kept[-1]), (12, "r03:1", "r14:1"))
        self.assertEqual(self.usual.usual("build", "build"), 9.5)

    def test_each_project_keeps_its_own(self):
        for i in range(3):
            self.usual.record(self.passed(f"r{i}", 5))
        self.assertEqual(self.usual.usual("build", "build"), 5.0)
        self.assertIsNone(fill.Usual("o/other").usual("build", "build"))


if __name__ == "__main__":
    unittest.main()
