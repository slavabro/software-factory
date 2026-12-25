"""A script step that waits for an event (sfactory/flow.py `execute`, runlog.py `await_event`): its command reads the
state once and says what it waits for; the step stays open, the run is held for the event and holds no place, and no
time ends the wait. Run again (the event came), it reads anew; ended, nothing holds the run. Through the real layers:
a temp run log, a real git repo, the real flow runner. Run: python3 -m unittest discover -s tests -p test_step_waits.py"""

import ast
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import config, flow, runlog, sdlc  # noqa: E402
from test_flow import SHOP, Base, git, make_project  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
# The wait's command: while $STATE holds "not yet" it says it waits for the event on pr 7; else it passes. The command
# after it marks that it ran.
WAIT = """if [ "$(cat "$STATE")" = "not yet" ]; then
  printf '{"summary": "#7 is not settled", "waits": {"pr": "7"}}' > "$FACTORY_RESULT"
fi
"""
FLOW = {"name": "Wait", "description": "Waits for the lane.", "runs_in": ["session"], "triggers": [{"manual": True}],
        "steps": [{"id": "landed", "block": "repo:wait"}, {"id": "after", "block": "repo:ok"}]}


class StepWaits(Base):
    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, {"wait": FLOW})
        script, self.state, self.ran = self.base / "wait.sh", self.base / "settled", self.base / "ran"
        script.write_text(WAIT)
        blocks = {
            "wait.toml": f'kind = "script"\nname = "Wait"\ndoes = "Waits."\nrun = ["sh {script}", "touch {self.ran}"]\n'
                         'runs_in = ["session"]\nwaits = ["lane.landed", "lane.out"]\ncheckout = false\n',
            "ok.toml": 'kind = "script"\nname = "Ok"\ndoes = "Passes."\nrun = ["true"]\nruns_in = ["session"]\n',
        }
        for name, text in blocks.items():
            (self.repo / ".factory/blocks" / name).write_text(text)
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "blocks", cwd=self.repo)
        env = mock.patch.dict(os.environ, {"STATE": str(self.state)})
        env.start()
        self.addCleanup(env.stop)
        self.p = sdlc.load(config.load(self.repo))
        self.assertEqual(sdlc.check(config.load(self.repo)).errors, [])

    def started(self) -> str:
        run = runlog.start(SHOP, str(self.repo), "wait", data={runlog.SLOT: runlog.TAKES})
        runlog.take(run.id, runlog.Slots(2, 2))  # it holds a run place, as a delivery run at its landing does
        return run.id

    def test_not_yet_the_step_stays_open_and_the_run_waits_holding_no_place(self):
        self.state.write_text("not yet")
        run_id = self.started()
        done = flow.execute(self.p, run_id, "landed")
        self.assertEqual((done["ok"], done["result"]), (False, "waiting"))
        self.assertEqual(done["waits"], {"events": ["lane.landed", "lane.out"], "match": {"pr": "7"},
                                         "says": "#7 is not settled"})
        self.assertFalse(self.ran.exists())  # what comes after the wait runs once the event came
        run = runlog.get(run_id)
        self.assertEqual((run.held, run.open_step.step, run.open_step.result), (runlog.EVENT, "landed", None))
        self.assertEqual(runlog.Slots(2, 2).used(runlog.open_runs()), 0)  # it holds no place while it waits
        wait = runlog.waiting(run)
        self.assertTrue(wait.wakes("lane.landed", {"pr": "7", "rollout": "healthy"}))
        self.assertFalse(wait.wakes("lane.landed", {"pr": "8"}))
        self.assertFalse(wait.wakes("lane.queued", {"pr": "7"}))
        self.assertIn("waits for lane.landed or lane.out on pr 7, since ", runlog.holds_words(run.held, run.data))

    def test_run_again_after_the_event_it_reads_anew_and_ends_with_nothing_holding_the_run(self):
        self.state.write_text("not yet")
        run_id = self.started()
        flow.execute(self.p, run_id, "landed")
        since = runlog.waiting(runlog.get(run_id)).since
        self.assertEqual(flow.execute(self.p, run_id, "landed")["result"], "waiting")  # a wake with no change
        self.assertEqual(runlog.waiting(runlog.get(run_id)).since, since)  # the same wait: it began when it began
        self.state.write_text("landed")
        done = flow.execute(self.p, run_id, "landed")
        self.assertEqual((done["ok"], done["result"]), (True, "ok"))
        self.assertTrue(self.ran.exists())
        run = runlog.get(run_id)
        self.assertEqual((run.held, runlog.WAITS in run.data, run.steps[-1].attempt), ("", False, 1))  # one attempt
        self.assertEqual(flow.advance(self.p, run)["step"]["id"], "after")

    def test_a_block_whose_events_are_not_the_catalogs_is_refused(self):
        (self.repo / ".factory/blocks/bad.toml").write_text(
            'kind = "script"\nname = "Bad"\ndoes = "Waits."\nrun = ["true"]\nruns_in = ["session"]\n'
            'waits = ["lane.nowhere"]\n')
        errors = sdlc.check(config.load(self.repo)).errors
        self.assertTrue(any("unknown event `lane.nowhere`" in e for e in errors), errors)


class NoPollInMerge(unittest.TestCase):
    """The waits of `factory pr` are events, not polls: nothing in merge/ sleeps or keeps a deadline, and none of the
    numbers a poll needed is left."""

    def test_nothing_in_merge_sleeps_or_keeps_a_deadline(self):
        for path in sorted((ROOT / "plugins/factory/sfactory/merge").glob("*.py")):
            tree = ast.parse(path.read_text())
            called = {ast.unparse(c.func) for c in ast.walk(tree) if isinstance(c, ast.Call)}
            self.assertFalse({c for c in called if "sleep" in c or "clock" in c.lower()}, path.name)
            names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
            self.assertFalse(names & {"await_landing", "await_checks", "Clock"}, path.name)
        merge = "\n".join(p.read_text() for p in (ROOT / "plugins/factory/sfactory/merge").glob("*.py"))
        for gone in ("DEFAULT_LANDING_MINUTES", "DEFAULT_WAIT_MINUTES", "POLL_SECONDS", "RERUN_SHOWS",
                     "DOCS_SETTLE_SECONDS", "wait-minutes", "wait_seconds"):
            self.assertNotIn(gone, merge)


class CiWaits(unittest.TestCase):
    """The CI waits are the CI events: each step that waits for CI names them, the event reader reads them because a
    step waits on them, and CI on the lane's candidates is sent too, with the commit the lane's wait matches."""

    def test_the_steps_that_wait_for_ci_name_its_events_and_the_reader_reads_them(self):
        project = sdlc.load(config.load(ROOT))
        waited = flow.events_waited(project)
        self.assertLessEqual({"ci.branch_passed", "ci.branch_failed", "lane.landed", "lane.out"}, waited)
        for pid, step in (("feature-delivery", "checks"), ("quick-change", "checks"), ("landing", "land")):
            entry = next(e for e in flow.plan(project, pid) if e["id"] == step)
            self.assertLessEqual({"ci.branch_passed", "ci.branch_failed"}, set(entry["waits"]), (pid, step))

    def test_ci_on_a_lane_candidate_is_sent_with_the_commit_a_waiting_pass_matches(self):
        from sfactory import events
        from sfactory.merge import lane

        sha = "c" * 40
        runs = [{"databaseId": 9, "status": "completed", "conclusion": "success", "workflowName": "CI",
                 "headSha": sha, "headBranch": f"{lane.BRANCH}12", "url": "u", "attempt": 1},
                {"databaseId": 10, "status": "completed", "conclusion": "failure", "workflowName": "CI",
                 "headSha": sha, "headBranch": "someones-branch", "url": "u", "attempt": 1}]
        got = events._ci(runs, events.CI_BRANCH, "", set(events.CI_BRANCH), "now")
        self.assertEqual([(e.name, e.data["branch"]) for e in got], [("ci.branch_passed", "lane/12")])
        self.assertTrue(runlog.Wait(("ci.branch_passed",), {"commit": events.commit_of(sha)}, "", "")
                        .wakes(got[0].name, got[0].data))


if __name__ == "__main__":
    unittest.main()
