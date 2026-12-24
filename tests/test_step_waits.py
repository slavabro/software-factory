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
    """The waits of `factory pr` are events, not polls: no wait in merge/ sleeps (the lane's own candidate wait goes
    with the CI waits)."""

    def test_the_landing_wait_has_no_sleep_and_no_clock(self):
        tree = ast.parse((ROOT / "plugins/factory/sfactory/merge/lane.py").read_text())
        fns = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        for name in ("landing", "settled", "owed"):
            called = {ast.unparse(c.func) for c in ast.walk(fns[name]) if isinstance(c, ast.Call)}
            self.assertFalse({c for c in called if "sleep" in c or "clock" in c}, name)
        self.assertNotIn("await_landing", fns)
        self.assertNotIn("DEFAULT_LANDING_MINUTES", (ROOT / "plugins/factory/sfactory/merge/cli.py").read_text())


if __name__ == "__main__":
    unittest.main()
