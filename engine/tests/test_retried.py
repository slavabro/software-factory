"""Every activity of a flow may be run twice (a timeout the machine's sleep caused, a worker that stopped before it
answered), so each one says here why that is safe (engineering rules §4). A new activity fails this until it does."""

from __future__ import annotations

import inspect
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine.activities.flows import FlowActivities
from engine.desk import overview
from engine.factory import runlog

TWICE = {
    "flow_start": "runlog.start gives an execution its own run back",
    "flow_resume": "an open run is left as it is",
    "flow_next": "advance holds the run's lock and returns the open step again",
    "flow_hold": "writes the current state of the switch",
    "flow_place": "runlog.take: a run that holds its place keeps it, one that waits reads its turn again",
    "flow_away": "runlog.step_away gives a place back once; a run that holds none gives nothing, and tells no one",
    "flow_begin": "names its attempt: flow.begin",
    "flow_check": "runs the step's checks again on the open step, which it never closes; a closed one is refused",
    "flow_end": "names its attempt: flow.end",
    "flow_exec": "names its attempt: flow.execute; its events carry ids, and each start it hands over a once-only key",
    "flow_wait": "keeps the decision again; the step opens once; run.waiting carries an id",
    "flow_answer": "Temporal tries it once; run twice, the second finds nothing waiting and is refused, changing nothing",
    "flow_close": "pausing a paused schedule changes nothing; its events carry the run's id and end, run.ended an id",
    "flow_fail": "an ended run is left as it is; its event carries the run's id and end, run.ended an id",
    "flow_wake": "a second signal asks the same run to look once more",
    "emit_event": "the event's id starts each listener once",
    "poll_events": "an event carries its id, which starts each listener once and records one signal",
    "send_missed": "owed news carries its id, which starts each listener once; a second signal only reads again",
    "pr_wanted": "reads the run log and writes nothing",
    "pr_listen": "each attach reads what stands, and what it sends carries the poll's ids, which start each listener once",
    "pr_poke": "a second poke asks the streams to read the set once more",
}


class EveryActivityMayRunTwice(unittest.TestCase):
    def test_each_says_why(self):
        named = {getattr(f, "__temporal_activity_definition").name
                 for _, f in inspect.getmembers(FlowActivities, inspect.isfunction)
                 if hasattr(f, "__temporal_activity_definition")}
        self.assertEqual(named, set(TWICE))


class AFailedRunIsShown(unittest.TestCase):
    """What failed is in "Needs you" with why, and leaves once a newer run takes up the work."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(Path(tmp.name) / "state")})
        env.start()
        self.addCleanup(env.stop)

    def listed(self) -> list:
        return overview.failed_runs(overview.Reads(live=None, runs=runlog.recent()), "f")  # type: ignore[arg-type]

    def test_with_why_and_a_way_on_until_the_work_is_taken_up_again(self):
        run = runlog.start("local/demo", "", "fix", target="task", subject="T-1", executor="engine")
        runlog.finish(run.id, "failed", says="the engine failed this run: it <broke>")
        [shown] = self.listed()
        said = str(shown)
        self.assertIn("it &lt;broke&gt;", said)
        self.assertIn("flow-resume", said)
        runlog.reopen(run.id)  # an older run resumed clears a newer failure too
        newer = runlog.start("local/demo", "", "fix", target="task", subject="T-2", executor="engine")
        self.assertEqual(self.listed(), [])
        runlog.finish(run.id, "ok")
        older = runlog.start("local/demo", "", "fix", target="task", subject="T-3", executor="engine")
        runlog.finish(older.id, "failed", says="it broke")
        runlog.finish(newer.id, "ok")
        runlog.reopen(older.id)
        self.assertEqual(self.listed(), [])


if __name__ == "__main__":
    unittest.main()
