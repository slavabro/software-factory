"""A step tried again changes nothing (sfactory/flow.py, engineering rules §4), and a run the engine failed keeps its
reason and can go on (runlog.why, runlog.resumable).
Run: python3 -m unittest discover -s tests"""

import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import engine, flow, runlog  # noqa: E402
from test_flow import FEATURE, SHOP, Base, make_project  # noqa: E402

# the check is slow enough that a second try starts while the first runs, as after a timeout the machine's sleep caused
SLOW = '[verify]\ncommands = ["sleep 1 && echo checked >> hooks.log"]\n'


class Retries(Base):
    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, {"feature": FEATURE}, toml=SLOW)
        self.log = self.repo / "hooks.log"
        self.run_ = runlog.start(SHOP, str(self.repo), "feature", target="task", subject="T-7", executor="engine")
        at = flow.at_ref(self.repo, "origin/main")
        self.project = at.__enter__()
        self.addCleanup(at.__exit__, None, None, None)

    def lines(self, start: str) -> int:
        return sum(line.startswith(start) for line in self.log.read_text().splitlines())

    def to_verify(self) -> None:
        flow.begin(self.project, self.run_.id, "design", attempt=1)
        flow.end(self.project, self.run_.id, "design", "ok", attempt=1)
        flow.answer(self.project, self.run_.id, "approve", "approved", who="p", person=True)
        flow.begin(self.project, self.run_.id, "build", attempt=1)
        flow.end(self.project, self.run_.id, "build", "ok", attempt=1)

    def steps(self) -> list:
        return [(s.step, s.attempt, s.result) for s in runlog.get(self.run_.id).steps]

    def test_a_second_try_while_the_first_still_runs_waits_and_runs_nothing_again(self):
        self.to_verify()
        got: list = []
        tries = [threading.Thread(target=lambda: got.append(
            flow.execute(self.project, self.run_.id, "verify", attempt=1))) for _ in range(2)]
        for t in tries:
            t.start()
        for t in tries:
            t.join(60)
        self.assertEqual([g["result"] for g in got], ["ok", "ok"])
        self.assertEqual(self.lines("checked"), 1)
        self.assertEqual(self.steps()[-1], ("verify", 1, "ok"))
        # and after the run has ended, as when the engine never heard the first try's answer
        self.assertEqual(flow.advance(self.project, runlog.get(self.run_.id))["state"], "done")
        self.assertEqual(flow.execute(self.project, self.run_.id, "verify", attempt=1)["result"], "ok")
        self.assertEqual(self.lines("checked"), 1)

    def test_an_agent_step_begun_or_ended_again_runs_its_actions_once(self):
        flow.begin(self.project, self.run_.id, "design", attempt=1)
        self.assertTrue(flow.begin(self.project, self.run_.id, "design", attempt=1)["ok"])
        first = flow.end(self.project, self.run_.id, "design", "ok", attempt=1)
        again = flow.end(self.project, self.run_.id, "design", "failed", "lost", attempt=1)  # the record stands
        self.assertEqual((again["result"], again["ok"]), (first["result"], first["ok"]))
        self.assertFalse(flow.begin(self.project, self.run_.id, "design", attempt=1)["ok"])  # closed: no new session
        self.assertEqual((self.lines("ready"), self.lines("after-design")), (1, 1))
        self.assertEqual(self.steps(), [("design", 1, "ok")])

    def test_an_answer_sent_again_is_recorded_once(self):
        flow.begin(self.project, self.run_.id, "design", attempt=1)
        flow.end(self.project, self.run_.id, "design", "ok", attempt=1)
        flow.answer(self.project, self.run_.id, "approve", "approved", who="p", person=True)
        flow.answer(self.project, self.run_.id, "approve", "approved", who="p", person=True, again=True)
        self.assertEqual(self.steps(), [("design", 1, "ok"), ("approve", 1, "approved")])
        with self.assertRaises(flow.FlowError):  # a second person's click is no retry
            flow.answer(self.project, self.run_.id, "approve", "approved", who="p", person=True)

    def test_a_start_tried_again_gets_its_own_run_back(self):
        one = runlog.start(SHOP, "", "feature", target="task", subject="T-8", executor="engine", execution="x1")
        self.assertEqual(runlog.start(SHOP, "", "feature", target="task", subject="T-8", executor="engine",
                                      execution="x1").id, one.id)
        with self.assertRaises(runlog.Busy):  # another execution waits its turn
            runlog.start(SHOP, "", "feature", target="task", subject="T-8", executor="engine", execution="x2")

    def test_a_run_the_engine_failed_keeps_why_and_goes_on_but_failed_work_does_not(self):
        self.to_verify()
        runlog.finish(self.run_.id, "failed", says="the engine failed this run: it broke")
        run = runlog.get(self.run_.id)
        self.assertEqual((runlog.why(run), runlog.resumable(run)), ("the engine failed this run: it broke", True))
        self.assertEqual(runlog.reopen(run.id).ended, None)
        self.assertEqual(flow.advance(self.project, runlog.get(run.id))["step"]["id"], "verify")
        runlog.begin(run.id, "verify")
        runlog.end(run.id, "failed")
        runlog.finish(run.id, "failed")
        failed = runlog.get(run.id)
        self.assertFalse(runlog.resumable(failed))
        self.assertIn("step `verify` failed", runlog.why(failed))
        with self.assertRaises(runlog.RunLogError):
            runlog.reopen(run.id)


class SettingsGone(Base):
    def test_an_installed_engine_without_its_settings_says_so_and_a_new_machine_does_not(self):
        path = self.base / "engine.toml"
        with mock.patch.object(engine, "SHARE", self.base / "share"):
            self.assertEqual(engine.settings_problem(path), "")  # nothing installed: the defaults are right
            (self.base / "share").mkdir()
            (self.base / "share" / "current").write_text("abc")
            self.assertIn("settings file is gone", engine.settings_problem(path))
            path.write_text("repos = []\n")
            self.assertEqual(engine.settings_problem(path), "")


if __name__ == "__main__":
    unittest.main()
