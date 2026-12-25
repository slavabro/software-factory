"""One end path: every way a run ends goes through `flow.close`, which records the end once, files what the run kept,
writes its report and says what the executor still has to send; a second end of the same run repeats none of it,
and only the run's own workflow ends it (#571).
Run: python3 -m unittest discover -s tests -p 'test_one_end.py'"""

import ast
import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import cli, flow, runlog  # noqa: E402
from sfactory.reports import fill  # noqa: E402
from test_reentry import Session  # noqa: E402

SFACTORY = ROOT / "plugins" / "factory" / "sfactory"
ENGINE = ROOT / "engine" / "engine"


def finishes(path: Path) -> list[str]:
    """The functions of a module that call `runlog.finish` (or `finish` imported from runlog)."""
    tree = ast.parse(path.read_text())
    found = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(fn):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "finish"
                    and isinstance(node.func.value, ast.Name) and node.func.value.id.endswith("runlog")):
                found.append(fn.name)
                break
    return found


class OneEndPath(unittest.TestCase):
    def test_no_code_but_close_records_a_runs_end(self):
        # every way a run ends (a routed end or failure, a person's stop in a flow, the CLI or the Desk, a worktree
        # that cannot be made, the cost cap, the engine failing it) is one call, whichever executor ends it
        callers = {str(p.relative_to(ROOT)): names for p in sorted([*SFACTORY.rglob("*.py"), *ENGINE.rglob("*.py")])
                   if p.name != "runlog.py" and (names := finishes(p))}
        self.assertEqual(callers, {"plugins/factory/sfactory/flow.py": ["_close"]})  # close's body, under the run's lock


    def test_the_engine_has_one_end_activity(self):
        # the engine failing a run and a run's end are one activity, flow_close: no second copy of what an end does
        tree = ast.parse((ENGINE / "activities" / "flows.py").read_text())
        names = {kw.value.value for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "defn"
                 for kw in n.keywords if kw.arg == "name"}
        self.assertIn("flow_close", names)
        self.assertNotIn("flow_fail", names)


class EndsOnce(Session):
    def rejected(self) -> str:
        """A run of `loop` at its end: design and review done, the person rejects it at the approval (routed `end`)."""
        run_id = self.start()
        self.agent(run_id, "design", **{"design.md": "x\n"})
        self.agent(run_id, "review")
        flow.answer(self.p, run_id, "approve", "rejected", who="p", person=True)
        return run_id

    def test_a_routed_end_closes_the_run_once_and_writes_its_report(self):
        with mock.patch.object(fill, "refresh") as wrote:
            run_id = self.rejected()
            done = flow.advance(self.p, runlog.get(run_id))
            self.assertEqual((done["state"], done["result"]), ("done", "rejected"))
            again = flow.advance(self.p, runlog.get(run_id))  # asked again: it has ended, nothing is done twice
            self.assertEqual(again["state"], "done")
            self.assertEqual(flow.close(self.p, run_id, "stopped")["already"], True)
        self.assertEqual(wrote.call_count, 1)
        self.assertEqual(runlog.get(run_id).result, "rejected")

    def test_a_stop_from_the_cli_ends_the_open_step_too_and_writes_the_report(self):
        # the bug it fixes: `factory sdlc run stop` ended the run and left its open step open, with no report
        run_id = self.start()
        self.assertTrue(flow.begin(self.p, run_id, "design")["ok"])
        with mock.patch.object(fill, "refresh") as wrote, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--repo", str(self.repo), "sdlc", "run", "stop", run_id]), 0)
        run = runlog.get(run_id)
        self.assertEqual((run.result, run.open_step, run.steps[-1].result), ("stopped", None, "stopped"))
        self.assertEqual(wrote.call_count, 1)

    def test_only_the_runs_own_workflow_ends_it(self):
        run_id = self.start()
        runlog.set_workflow(run_id, "flow/one")
        with self.assertRaises(flow.Moved):
            flow.close(self.p, run_id, "failed", workflow="flow/other")
        self.assertIsNone(runlog.get(run_id).ended)
        self.assertEqual(flow.close(self.p, run_id, "failed", workflow="flow/one")["result"], "failed")


if __name__ == "__main__":
    unittest.main()
