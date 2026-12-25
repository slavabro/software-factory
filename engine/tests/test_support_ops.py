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
from factory_runtime.support.core.policy import ASK
from factory_runtime.support.core.support import Question

from engine import ops  # noqa: F401 — first, as the engine loads: the support package and the activities import each other
from engine.factory import config, limits as factory_limits, runlog, supportsettings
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
        sync = next(op for op in catalog.OPERATIONS if op.id == "sync-branch")  # it names the flow it starts
        going = runlog.start(PROJECT, str(self.repo), sync.flow, executor="engine",
                             data={"pr": "7", "branch": "factory/work"})
        case = model.Case(1, PROJECT, "k", "pr", "s", "", "", data={"pr": "7", "branch": "factory/work"})
        done = self.operator().run(sync, case)
        self.assertEqual((done.done, done.says, done.watch),
                         (True, f"run {going.id} is bringing factory/work up to date already", f"run/{going.id}"))
        self.assertEqual([r.id for r in runlog.open_runs()], [going.id])


class AResumeWhoseWorktreeIsGone(OnARepo):
    """The rule a resume by hand follows (`ops.worktree_lost`): only a run that used its worktree starts again."""

    def failed_run(self, *done: str) -> Any:
        run = runlog.start(PROJECT, str(self.base / "gone"), "demo", subject="7", executor="engine")
        for step in done:
            runlog.begin(run.id, step)
            runlog.end(run.id, "done")
        runlog.finish(run.id, "failed")
        return runlog.get(run.id)

    def resumed(self, run: Any) -> tuple[Any, mock.Mock, mock.Mock]:
        operator = self.operator()
        with mock.patch.object(adapters.ops, "resume_run", mock.Mock(return_value="resuming")) as resume, \
                mock.patch.object(operator, "_wait", side_effect=lambda work: work), \
                mock.patch.object(operator, "_start", return_value="fresh") as start:
            return operator.resume(run.id), resume, start

    def test_a_run_that_never_used_its_worktree_resumes_and_its_done_steps_are_not_done_again(self) -> None:
        run = self.failed_run("approve")  # a decision: no checkout
        done, resume, start = self.resumed(run)
        resume.assert_called_once_with(mock.ANY, self.settings, run.id, who=adapters.WHO)
        start.assert_not_called()
        self.assertEqual((done.done, done.says, done.watch), (True, f"resumed run {run.id}", f"run/{run.id}"))

    def test_a_run_whose_used_worktree_is_gone_is_started_again_in_its_place(self) -> None:
        run = self.failed_run("plan")  # an agent step: the worktree was made and used
        done, resume, start = self.resumed(run)
        resume.assert_not_called()
        start.assert_called_once_with("demo", run.target, "7", {})
        self.assertEqual((done.done, done.watch), (True, "run/fresh"))


class TheSupportFeedsSubjects(OnARepo):
    """One repo's config that cannot be read never holds back another project's support feed."""

    def setUp(self) -> None:
        super().setUp()
        self.publish(self.repo, (self.repo / ".factory.toml").read_text() + "\n[support]\nenabled = true\n")
        (self.base / "second").mkdir()
        self.broken = flow_engine.make_flow_repo(self.base / "second")
        self.settings = EngineSettings(repos=(str(self.broken), str(self.repo)))

    def publish(self, repo: Path, toml: str) -> None:
        (repo / ".factory.toml").write_text(toml)
        git("commit", "-q", "-am", "settings", cwd=repo)
        git("push", "-q", "origin", "HEAD:main", cwd=repo)

    def subjects(self) -> list[Any]:
        import asyncio
        from engine import feeds
        return asyncio.run(feeds.kinds()["support"].subjects(self.settings))

    def test_a_broken_config_next_to_a_healthy_one_leaves_out_only_its_own(self) -> None:
        self.publish(self.broken, "[support\nenabled = true\n")
        self.assertEqual([s.repo for s in self.subjects()], [str(self.repo)])

    def test_a_config_that_turns_unreadable_between_reads_is_read_once(self) -> None:
        read, seen = config.load_committed, set()

        def once(root: Path, run: str = "") -> Any:  # a fetch in between can bring a config this build refuses
            if root == self.broken and root in seen:
                raise config.ConfigError("needs a newer build")
            seen.add(root)
            return read(root, run)
        with mock.patch.object(config, "load_committed", side_effect=once):
            self.assertEqual([s.repo for s in self.subjects()], [str(self.repo)])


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


class EndingTheStop(OnARepo):
    """The stop rule ends when the person says so (sfactory/limits.py `end`): support asks it through the Inbox, the
    one answer path, never on its own (the operation's default mode is ask), and only on the limits case."""

    def test_end_stop_is_asked_on_the_limits_case_and_ends_the_crossings_over_now(self) -> None:
        (op,) = [o for o in catalog.OPERATIONS if o.id == "end-stop"]
        self.assertEqual((op.kinds, dict(op.when), op.default), (("reported",), {"key": "limits"}, ASK))
        case = model.Case(1, PROJECT, "reported:limits", "reported", "s", "", "", data={"key": "limits"})
        over = SimpleNamespace(over=(SimpleNamespace(key="open_hours"), SimpleNamespace(key="failed_percent")))
        with mock.patch.object(ops, "limits", return_value=over):
            done = self.operator().run(op, case)
        self.assertTrue(done.done, done.says)
        self.assertEqual(factory_limits.ended(PROJECT)[0], ("failed_percent", "open_hours"))
        with mock.patch.object(ops, "limits", return_value=SimpleNamespace(over=())):
            self.assertFalse(self.operator().run(op, case).done)  # nothing over: nothing to end


class WhatApprovingDoes(unittest.TestCase):
    def test_the_approve_option_says_the_operation_may_come_again_before_the_cause_is_looked_for(self) -> None:
        case = model.Case(1, PROJECT, "k", "ci", "s", "", "")
        asked = Question(case, Operation("rerun-ci", "run CI again", ("ci",)), "", (), "approved", "", "", True)
        approve = steps._options(asked, 24)[0]
        self.assertEqual((approve["label"], approve["effect"]), (
            "Approve: run CI again",
            "Support will run CI again. If that does not hold, it looks for the cause, then asks you."))


if __name__ == "__main__":
    unittest.main()
