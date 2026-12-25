"""Where a run may start (sfactory/starts.py, docs/factory-sdlc.md "Where a run executes"): a flow's `runs_in`, else
the project's `[sdlc] runs_in`, checked in one function every starter calls, and the one place a run is inserted.
Every repo here is local and synthetic.
Run: python3 -m unittest discover -s tests"""

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import config, runlog, sdlc, starts, targets  # noqa: E402
from sfactory.tasks.store import TaskStore  # noqa: E402
from test_backlog import TASKS_TOML, task  # noqa: E402
from test_flow import git, make_project  # noqa: E402
from test_targets import DEPLOY  # noqa: E402

FLOWS = ROOT / "plugins" / "factory" / "sdlc" / "flows"
SUBJECTS = {"project": "", "task": "7", "environment": "production"}  # one subject of each kind the fixture has
ONE_STEP = {"name": "Decide", "triggers": [{"manual": True}], "steps": [{"id": "approve", "block": "factory:approve"}]}


def shipped_runs_in(pid: str) -> list[str] | None:
    """A shipped flow's own `runs_in` as its file says it, else the one of the flow it extends (None: it says none)."""
    raw = json.loads((FLOWS / f"{pid}.json").read_text())
    if "runs_in" in raw:
        return raw["runs_in"]
    return shipped_runs_in(raw["extends"]) if raw.get("extends") else None


class StartBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        patch = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                             "FACTORY_TASKS_DB": str(self.base / "tasks.db")})
        patch.start()
        self.addCleanup(patch.stop)

    def project(self, processes: dict | None = None, sdlc_toml: str = "") -> sdlc.Project:
        """A project with a task, environments and a tracker: every shipped flow's blocks have what they need."""
        toml = '[verify]\ncommands = ["true"]\n' + DEPLOY.format(record="github-deployments") + sdlc_toml
        repo = make_project(self.base, processes or {"decide": ONE_STEP}, toml=toml)
        (repo / ".factory/tasks.toml").write_text(TASKS_TOML)
        git("add", "-A", cwd=repo)
        git("commit", "-qm", "settings", cwd=repo)
        git("push", "-q", "origin", "HEAD:main", cwd=repo)
        project = sdlc.load(config.load(repo))
        TaskStore().apply(project.cfg.project, "memory", [task("7", kind="feature")])
        return project


class EveryShippedFlow(StartBase):
    def test_each_shipped_flow_starts_exactly_in_the_executors_it_names(self):
        project = self.project(sdlc_toml='\n[sdlc]\nruns_in = ["session"]\n')
        executors = project.catalog.executors
        shipped = sorted(p.stem for p in FLOWS.glob("*.json"))
        self.assertGreaterEqual(len(shipped), 1)
        for pid in shipped:
            expected = shipped_runs_in(pid) or ["session"]  # a flow that says nothing: the fixture's default
            triggers = project.processes[pid]["triggers"]
            trigger = next((t for t in triggers if t.get("manual")), triggers[0])  # by hand, where the flow allows it
            kinds = targets.BY_HAND if trigger.get("manual") else ("event",)
            target = targets.trigger_target(trigger).key
            for executor in executors:
                with self.subTest(flow=pid, executor=executor):
                    db = self.base / f"runs-{pid}-{executor}.db"
                    with mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(db)}):
                        if executor in expected:
                            run = starts.begin(project, pid, executor, target=target, subject=SUBJECTS[target],
                                               root=str(project.cfg.root), who="cli", kinds=kinds)
                            self.assertEqual((run.process, run.executor, run.subject),
                                             (pid, executor, SUBJECTS[target]))
                            continue
                        with self.assertRaises(starts.StartRefused) as refused:
                            starts.begin(project, pid, executor, target=target, subject=SUBJECTS[target], who="cli",
                                         kinds=kinds)
                        said = str(refused.exception)
                        self.assertIn(f"doesn't run in the {executor}", said)
                        self.assertIn(starts.START_COMMANDS[expected[0]].format(process=pid), said)
                        self.assertEqual(runlog.open_runs(), [])  # refused: nothing inserted


class Allowed(StartBase):
    def test_a_flows_own_runs_in_wins_and_one_without_takes_the_project_default(self):
        own = {**ONE_STEP, "runs_in": ["session"]}
        project = self.project({"own": own, "plain": ONE_STEP}, '\n[sdlc]\nruns_in = ["engine", "session"]\n')
        self.assertEqual(starts.allowed(project.cfg, project.processes["own"]), ["session"])
        self.assertEqual(starts.allowed(project.cfg, project.processes["plain"]), ["engine", "session"])
        self.assertEqual(config.Sdlc().runs_in, ["engine"])  # the default when .factory.toml says nothing

    def test_a_flow_with_no_executor_left_is_refused_by_name(self):
        project = self.project({"plain": ONE_STEP}, "\n[sdlc]\nruns_in = []\n")
        said = starts.check(project, "plain", "session", "project", "")
        self.assertEqual(said, "flow `plain` runs nowhere: `runs_in` is empty and [sdlc] runs_in gives no default")
        self.assertEqual(starts.check(project, "gone", "session", "project", ""), "no flow `gone`")

    def test_every_executor_in_the_catalog_has_a_start_command(self):
        self.assertEqual(set(starts.START_COMMANDS), set(sdlc.load_catalog().executors))


class SessionStart(StartBase):
    def call(self, project: sdlc.Project, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sdlc.main(list(argv), config.load(project.cfg.root))
        return code, out.getvalue(), err.getvalue()

    def test_the_session_start_refuses_an_engine_only_flow_and_starts_one_it_may_carry(self):
        project = self.project({"engine-only": {**ONE_STEP, "runs_in": ["engine"]},
                                "here": {**ONE_STEP, "runs_in": ["session"]}})
        code, _, err = self.call(project, "run", "start", "engine-only")
        self.assertEqual(code, 1)
        self.assertIn("flow `engine-only` doesn't run in the session (runs_in: engine); start it with "
                      "factory engine flow run --repo REPO --process engine-only", err)
        self.assertEqual(runlog.open_runs(), [])
        code, out, err = self.call(project, "run", "start", "here")
        self.assertEqual(code, 0, err)
        self.assertEqual(runlog.get(json.loads(out)["run"]).executor, "session")


class OneOwner(unittest.TestCase):
    """Source scans: `runs_in` is read through starts.allowed, and a run is inserted only by starts.begin."""

    SOURCES = [*(ROOT / "plugins" / "factory" / "sfactory").rglob("*.py"), *(ROOT / "engine" / "engine").rglob("*.py")]

    def test_runs_in_is_read_only_through_allowed(self):
        own = {"starts.py", "sdlc.py", "flow.py",  # the owner; sdlc's validation of a file; flow's settings editor
               "settingskinds.py"}  # the `executors` kind's form field, which is the project default, not a flow's
        found = [f"{p.relative_to(ROOT)}:{n}" for p in self.SOURCES if p.name not in own
                 for n, line in enumerate(p.read_text().splitlines(), 1) if 'get("runs_in"' in line]
        self.assertEqual(found, [])

    def test_a_run_is_inserted_only_by_begin(self):
        call = re.compile(r"\brunlog\.start\(")
        found = [f"{p.relative_to(ROOT)}:{n}" for p in self.SOURCES if p.name not in ("starts.py", "runlog.py")
                 for n, line in enumerate(p.read_text().splitlines(), 1) if call.search(line)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
