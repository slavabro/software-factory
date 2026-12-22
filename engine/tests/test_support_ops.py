"""Support's operations and steps on a real repo with an origin, with no Temporal server: what the engine's operator
answers when it cannot go on, a push tried again, a project's command's tree, and what a person is told an approval
does. The flows end to end are engine/tests/test_support.py's."""

from __future__ import annotations

import dataclasses
import datetime as dt
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from factory_runtime.support.core import model
from factory_runtime.support.core.operations import Operation
from factory_runtime.support.core.support import Question

from engine import ops  # noqa: F401 — first, as the engine loads: the support package and the activities import each other
from engine.factory import config, runlog, supportsettings
from engine.settings import EngineSettings
from engine.support import adapters, catalog, steps
from tests import test_flow_engine as flow_engine
from tests.repo_fixture import PROJECT, git


class OnARepo(unittest.TestCase):
    """The served checkout `demo` with its origin, and its own run log."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = flow_engine.make_flow_repo(self.base)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                           "FACTORY_RUNS_DB": str(self.base / "runs.db")})
        env.start()
        self.addCleanup(env.stop)
        self.settings = EngineSettings(repos=(str(self.repo),))
        self.cfg = config.load(self.repo)

    def operator(self, cfg: Any = None) -> adapters.EngineOperator:
        return adapters.EngineOperator(mock.Mock(), self.settings, cfg or self.cfg, self.repo, loop=mock.Mock())

    def commit(self, tree: Path, name: str) -> None:
        (tree / name).write_text(name)
        git("add", name, cwd=tree)
        git("commit", "-q", "-m", name, cwd=tree)

    def run_on_its_branch(self, ended: str = "failed") -> tuple[Any, str, Path]:
        """An engine run with its own worktree on its branch, which origin has; `ended` "": still open."""
        tree = self.base / "tree"
        run = runlog.start(PROJECT, str(tree), "works", executor="engine")
        branch = adapters.branch_of(self.settings, run)
        git("worktree", "add", "-q", "-b", branch, str(tree), cwd=self.repo)
        git("push", "-q", "origin", f"{branch}:refs/heads/{branch}", cwd=self.repo)
        if ended:
            runlog.finish(run.id, ended)
        found = runlog.get(run.id)
        assert found is not None
        return found, branch, tree


class WhenTheOperatorCannotGoOn(OnARepo):
    def test_a_resume_says_origin_could_not_be_asked(self) -> None:
        run, _, _ = self.run_on_its_branch()
        git("remote", "set-url", "origin", str(self.base / "nowhere.git"), cwd=self.repo)
        done = self.operator().resume(run.id)
        self.assertEqual((done.done, done.says), (False, "origin could not be asked for the run's branch"))

    def test_a_resume_says_the_worktree_could_not_follow_its_branch(self) -> None:
        run, branch, tree = self.run_on_its_branch()
        self.commit(tree, "mine")  # the worktree's own, never pushed
        git("checkout", "-q", "-b", "elsewhere", cwd=self.repo)
        self.commit(self.repo, "theirs")
        git("push", "-q", "-f", "origin", f"HEAD:refs/heads/{branch}", cwd=self.repo)
        done = self.operator().resume(run.id)
        self.assertFalse(done.done)
        self.assertTrue(done.says.startswith(f"its worktree could not follow origin/{branch}: "), done.says)
        self.assertFalse((tree / "theirs").exists())

    def test_a_sync_of_a_branch_already_being_synced_says_so_and_starts_none(self) -> None:
        going = runlog.start(PROJECT, str(self.repo), adapters.SYNC_FLOW, executor="engine",
                             data={"pr": "7", "branch": "factory/work"})
        case = model.Case(1, PROJECT, "k", "pr", "s", "", "", data={"pr": "7", "branch": "factory/work"})
        done = self.operator().run(Operation("sync-branch", "bring the branch up to date", ("pr",)), case)
        self.assertEqual((done.done, done.says, done.watch),
                         (True, f"run {going.id} is bringing factory/work up to date already", f"run/{going.id}"))
        self.assertEqual([r.id for r in runlog.open_runs()], [going.id])


class APushTriedAgain(OnARepo):
    def job(self, tree: Path, branch: str, operator: mock.Mock) -> steps.Job:
        return steps.Job(SimpleNamespace(root=str(tree), project=PROJECT), self.repo, self.cfg, self.settings,
                         mock.Mock(), operator, {"FACTORY_DATA_BRANCH": branch}, dt.datetime.now(dt.timezone.utc))

    def test_a_push_origin_has_already_stands_though_the_run_it_resumed_owns_the_branch(self) -> None:
        owning, branch, tree = self.run_on_its_branch(ended="")  # resumed by the first try, which then died
        operator = mock.Mock()
        job = self.job(tree, branch, operator)
        self.assertEqual(steps.push(job), (f"{branch} is up to date on origin", ""))
        operator.resume.assert_not_called()  # the run is open: resumed already
        self.commit(tree, "more")  # not on origin: the open run's branch is still refused
        with self.assertRaisesRegex(steps.StepError, f"run {owning.id} is open on {branch}"):
            steps.push(job)


class AProjectsCommand(OnARepo):
    def test_it_runs_at_the_default_branchs_commit_not_the_branch_checked_out(self) -> None:
        cfg = dataclasses.replace(self.cfg, support=supportsettings.parse({"operation": [
            {"id": "look", "says": "look", "kinds": ["lamp"], "run": ["test", "-e", "on-a-branch"]}]}, "x"))
        git("checkout", "-q", "-b", "a-persons", cwd=self.repo)
        self.commit(self.repo, "on-a-branch")
        done = self.operator(cfg).run(Operation("look", "look", ("lamp",)), model.Case(1, PROJECT, "k", "lamp", "s", "", ""))
        self.assertFalse(done.done, done.says)


class TheCatalog(unittest.TestCase):
    def test_every_kind_of_the_one_list_is_read_here_and_every_operation_is_done(self) -> None:
        self.assertEqual(tuple(catalog.READS), supportsettings.OWN_KINDS)
        self.assertEqual(tuple(k.name for k in catalog.KINDS), supportsettings.OWN_KINDS)
        self.assertEqual(tuple(o.id for o in catalog.OPERATIONS), supportsettings.OWN_OPERATIONS)
        operator = adapters.EngineOperator(mock.Mock(), EngineSettings(), SimpleNamespace(
            support=supportsettings.SupportSettings()), Path("."), loop=mock.Mock())
        self.assertEqual(set(operator._does), set(supportsettings.OWN_OPERATIONS))


class WhatApprovingDoes(unittest.TestCase):
    def test_the_approve_option_says_the_operation_may_come_again_before_the_cause_is_looked_for(self) -> None:
        case = model.Case(1, PROJECT, "k", "ci", "s", "", "")
        asked = Question(case, Operation("rerun-ci", "run CI again", ("ci",)), "", (), "approved", "", "", True)
        approve = steps._options(asked, 24)[0]
        self.assertEqual((approve["label"], approve["effect"]), (
            "Approve: run CI again",
            "Support will run CI again. If that does not hold, it may do it again while the project's tries are left "
            "(asking you first if this operation is set to ask), then looks for the cause, then asks you."))


if __name__ == "__main__":
    unittest.main()
