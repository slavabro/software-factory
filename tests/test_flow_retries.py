"""A step tried again changes nothing (sfactory/flow.py, engineering rules §4), and a run the engine failed keeps its
reason and can go on (runlog.why, runlog.resumable).
Run: python3 -m unittest discover -s tests"""

import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import cli, config, engine, flow, runlog  # noqa: E402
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

    def test_a_run_the_engine_failed_keeps_why_and_goes_on_with_the_next_step(self):
        self.to_verify()
        runlog.finish(self.run_.id, "failed", says="the engine failed this run: it broke")
        run = runlog.get(self.run_.id)
        self.assertEqual((runlog.why(run), runlog.resumable(run), runlog.reruns(run)),
                         ("the engine failed this run: it broke", True, ""))
        self.assertEqual(runlog.reopen(run.id).ended, None)
        self.assertEqual(flow.advance(self.project, runlog.get(run.id))["step"]["id"], "verify")

    def test_a_failed_step_runs_again_once_resumed_and_the_steps_before_it_do_not(self):
        self.to_verify()
        runlog.begin(self.run_.id, "verify")
        runlog.end(self.run_.id, "failed", cause=runlog.CHANGE)
        runlog.finish(self.run_.id, "failed")
        failed = runlog.get(self.run_.id)
        self.assertEqual((runlog.resumable(failed), runlog.reruns(failed)), (True, "verify"))
        self.assertIn("step `verify` failed", runlog.why(failed))
        runlog.reopen(failed.id)
        nxt = flow.advance(self.project, runlog.get(failed.id))
        self.assertEqual((nxt["step"]["id"], nxt["attempt"]), ("verify", 2))
        self.assertEqual(flow.execute(self.project, failed.id, "verify", attempt=2)["result"], "ok")
        self.assertEqual([s[0] for s in self.steps()], ["design", "approve", "build", "verify", "verify"])

    def test_a_run_a_person_ended_is_not_resumed(self):
        runlog.finish(self.run_.id, "stopped")
        self.assertFalse(runlog.resumable(runlog.get(self.run_.id)))
        with self.assertRaises(runlog.RunLogError):
            runlog.reopen(self.run_.id)


class RunSettings(Base):
    """A run's code is its build, so its settings are the ones it started with, whoever reads them: a setting a later
    merge added, which that code cannot read, never reaches a step (in the worktree or on the branch)."""

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, {"feature": FEATURE})
        self.started = flow.pin_run(self.repo, "r1", "origin/main")
        newer = self.repo / ".factory.toml"
        newer.write_text(newer.read_text() + "\n[a_later_section]\nx = 1\n")
        for args in (["commit", "-qam", "a newer setting"], ["push", "-q", "origin", "HEAD:main"], ["fetch", "-q"]):
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def test_a_step_reads_the_settings_the_run_started_with(self):
        with mock.patch.dict(os.environ, {flow.IN_FLOW: "r1"}):
            for read in (config.governing, config.load_committed, config.trusted):
                self.assertEqual(read(self.repo).verify, ["test -f built"], read.__name__)
            with mock.patch.object(cli, "step", return_value=0) as ran:  # `factory step …`, as `open-pr` runs
                cli.main(["step", "open-pr", "--repo", str(self.repo)])
            self.assertEqual(ran.call_args.args[0].verify, ["test -f built"])
        self.assertEqual(config.load_committed(self.repo, "r1").verify, ["test -f built"])  # the engine names the run

    def test_outside_the_run_and_when_checking_a_tree_the_files_are_read_as_they_are(self):
        for read in (config.governing, config.load_committed, config.trusted):
            with self.assertRaisesRegex(config.ConfigError, "a_later_section"):
                read(self.repo)
        with mock.patch.dict(os.environ, {flow.IN_FLOW: "r1"}):
            with self.assertRaisesRegex(config.ConfigError, "a_later_section"):
                config.load(self.repo)  # a run's own check of its branch still judges the branch's file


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
