"""sfactory/reports/fill.py: the engine's blocks of a report, built from the run that changed, deterministically: the same events
make the same report, and what a step is compared with is the runs of its flow that started before it, read from the run store."""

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

from sfactory import board, runlog  # noqa: E402
from sfactory import engine as install  # noqa: E402
from sfactory.reports import fill, model  # noqa: E402
from sfactory.ui import fmt  # noqa: E402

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
        usual = {"start": fmt.Spread(0.9, 1.0, 1.1, 8), "plan": fmt.Spread(1.0, 1.2, 1.4, 8), "build": fmt.Spread(5.0, 6.0, 7.0, 8)}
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

    def test_a_step_is_slow_only_past_how_far_its_own_runs_stray(self):
        r = run([step(1, "plan", 0, 3, "ok")], ended=3, result="ok")
        steady, noisy = fmt.Spread(1.0, 1.2, 1.4, 8), fmt.Spread(1.0, 2.0, 3.0, 8)  # fences at 2.0 and 6.0 minutes
        self.assertEqual(blocks(r, lambda s: steady)["timeline"]["rows"][0]["flag"], "slow")
        self.assertEqual(blocks(r, lambda s: noisy)["timeline"]["rows"][0]["flag"], "")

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
    """A step's usual is read from the run store: the passed attempts of the flow's runs that started before this one,
    as far back as the record keeps."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(Path(tmp.name) / "state"),
                                           "FACTORY_RUNS_DB": str(Path(tmp.name) / "runs.db")})
        env.start()
        self.addCleanup(env.stop)
        self.clock = T0
        clock = mock.patch.object(runlog, "now", lambda: self.clock.isoformat(timespec="microseconds"))
        clock.start()
        self.addCleanup(clock.stop)

    def ran(self, minutes, *, name="build", process="build", project="o/p", person=False, result="ok", days=0.0):
        """A run of `process` that started `days` after T0, with one step that took `minutes`."""
        self.clock = T0 + dt.timedelta(days=days)
        r = runlog.start(project, "/x", process)
        runlog.begin(r.id, name)
        self.clock += dt.timedelta(minutes=minutes)
        runlog.end(r.id, result, person=person, cause="change" if result == "failed" else "")
        runlog.finish(r.id, "ok")
        return runlog.get(r.id)

    def test_a_usual_needs_four_earlier_runs_and_is_their_median(self):
        for i, m in enumerate((5, 7, 6)):
            self.ran(m, days=i)
        self.assertIsNone(fill.usual_of(self.ran(9, days=3))("build"))  # three earlier is not a usual
        later = self.ran(9, days=4)
        self.assertEqual(fill.usual_of(later)("build").median, 6.5)  # 5, 7, 6 and 9: this run's own time is not in it
        self.assertIsNone(fill.usual_of(later)("plan"))

    def test_only_a_step_that_passed_and_that_a_person_did_not_wait_on_counts(self):
        for i in range(4):
            self.ran(30, result="failed", days=i)
            self.ran(30, person=True, result="approved", days=i + 0.5)
        self.assertIsNone(fill.usual_of(self.ran(1, days=5))("build"))

    def test_runs_older_than_the_record_keeps_do_not_count(self):
        kept = install.Shared().retention_days
        for i in range(4):
            self.ran(5, days=i)
        self.assertIsNotNone(fill.usual_of(self.ran(5, days=kept))("build"))
        self.assertIsNone(fill.usual_of(self.ran(5, days=kept + 4))("build"))  # the four are past the window now

    def test_each_project_and_flow_keeps_its_own(self):
        for i in range(4):
            self.ran(5, days=i)
        self.assertIsNone(fill.usual_of(self.ran(5, project="o/other", days=5))("build"))
        self.assertIsNone(fill.usual_of(self.ran(5, process="other", days=6))("build"))

    def test_the_same_run_always_gets_the_same_usuals_whatever_ran_after_it(self):
        for i in range(4):
            self.ran(5, days=i)
        r = self.ran(5, days=4)
        first = fill.usual_of(r)("build")
        self.ran(50, days=5)
        self.assertEqual(fill.usual_of(r)("build"), first)


if __name__ == "__main__":
    unittest.main()
