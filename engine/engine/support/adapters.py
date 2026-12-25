"""The engine's side of the module's ports: how an operation is done here, where a ticket is filed, how a person is
told. None of them decides anything: the rules are `Support`'s."""

from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
from collections.abc import Callable, Coroutine, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypeVar

from temporalio.client import Client

from factory_runtime.support.bindings.command.operator import CommandOperator
from factory_runtime.support.core.evidence import sentence
from factory_runtime.support.core.model import NEXT, Case
from factory_runtime.support.core.operations import Operation, Outcome

from engine import ops
from engine.activities import flows as flow_acts
from engine.factory import ci_providers, config, events as factory_events, hostos, runenv, runlog, tasks_model, tasks_steps
from engine.factory import flow as factory_flow, limits as factory_limits, runner, tasks_store
from engine.models import FlowRef
from engine.settings import EngineSettings

WHO = "support"
ENDED_BY = "your answer to support"  # end-stop runs only asked (support.toml): the person's yes
RUN, PIPELINE = "run/", "pipeline/"  # what an `Outcome.watch` names
T = TypeVar("T")


def branch_of(settings: EngineSettings, run: Any) -> str:
    """The branch an engine run works on."""
    return flow_acts.flow_paths(settings, FlowRef(repo="", project_id=run.project, process=run.process), run.id).branch


def run_of(settings: EngineSettings, branch: str) -> Any | None:
    """The run whose branch this is (a run's branch is named by its id), open or ended."""
    run = runlog.get(branch.rpartition("/")[2])
    return run if run is not None and run.executor == "engine" and branch_of(settings, run) == branch else None


def owner(settings: EngineSettings, branch: str) -> Any | None:
    """The open run that owns the branch: while it runs, what happens there is its business. One that waits on
    whether it goes on after failing the same way again (flow.asks_again) works no more, as one that failed."""
    run = run_of(settings, branch)
    return run if run is not None and not run.ended and not factory_flow.asks_again(run) else None


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    done: subprocess.CompletedProcess[str] = runner.outside(["git", *args], cwd=cwd)
    return done


def heads(root: Path) -> set[str] | None:
    """The branches origin has now; None when it can't be asked."""
    try:
        done = git(root, "ls-remote", "--heads", "origin")
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode:
        return None
    return {line.split("refs/heads/", 1)[1] for line in done.stdout.splitlines() if "refs/heads/" in line}


def scrubbed() -> dict[str, str]:
    """The environment a project's own command runs in: this one, minus this process's interpreter setup."""
    return {k: v for k, v in os.environ.items() if k not in runenv.SCRUB}


@contextmanager
def committed_tree(repo: Path) -> Iterator[Path]:
    """A detached tree of the commit the project's settings were read at (`config.governing_ref`), removed after: what
    a project's own command runs in, never the served checkout with whatever branch or edits a person has there."""
    with tempfile.TemporaryDirectory(prefix="support-") as tmp:
        tree = Path(tmp) / "tree"
        done = git(repo, "worktree", "add", "--detach", "--quiet", str(tree), config.governing_ref(repo))
        if done.returncode:
            raise RuntimeError(f"no tree at the default branch: {(done.stderr or done.stdout).strip()[-200:]}")
        try:
            yield tree
        finally:
            git(repo, "worktree", "remove", "--force", str(tree))


class EngineOperator:
    """The factory's operations through `ops`, a project's through its declared commands. `run` is called off the event
    loop (a step and a sweep call `Support` in a thread); what it asks of Temporal runs on `loop`."""

    def __init__(self, client: Client, settings: EngineSettings, cfg: Any, repo: Path,
                 loop: asyncio.AbstractEventLoop | None = None) -> None:
        self.client, self.settings, self.cfg, self.repo = client, settings, cfg, repo
        self.loop = loop or asyncio.get_running_loop()
        self._commands = {c.id: c.run for c in cfg.support.commands}
        self._does: dict[str, Callable[[Operation, Case], Outcome]] = {
            **{id: self._command for id in self._commands},
            "resume-run": lambda _, case: self.resume(case.data["run"]),
            "rerun-ci": self._rerun_ci,
            "resume-schedule": self._resume_schedule,
            "release-hold": self._release_hold,
            "sync-branch": self._sync_branch,
            "end-stop": self._end_stop,
        }

    def run(self, operation: Operation, case: Case) -> Outcome:
        try:
            return self._does[operation.id](operation, case)
        except Exception as e:  # noqa: BLE001 — the port's contract: what cannot be done is said, never raised
            return Outcome(False, f"could not {operation.says}: {str(e)[:300]}")

    def _command(self, operation: Operation, case: Case) -> Outcome:
        """A project's own command, run in the default branch's tree: what its committed settings declared."""
        with committed_tree(self.repo) as tree:
            # what it says counts as heard; silent for the liveness bound, it is taken as gone (runner.streamed)
            return CommandOperator(self._commands, tree, scrubbed(), runner.streamed).run(operation, case)

    def _wait(self, work: Coroutine[Any, Any, T]) -> T:
        return asyncio.run_coroutine_threadsafe(work, self.loop).result()

    def resume(self, run_id: str) -> Outcome:
        """Go on with a run that ended early, on its branch as origin has it now; when its worktree is gone after a
        step used it (`ops.worktree_lost`, the rule a resume by hand follows), start it again, if its flow may be
        started by hand. A run that never used a worktree resumes: the steps it did are not done again. One that waits
        on whether it goes on after failing the same way again (flow.asks_again) is answered `continue`, there."""
        run = runlog.get(run_id)
        if run is None:
            return Outcome(False, f"run {run_id} is not on record")
        if not run.ended and (step := factory_flow.asks_again(run)):
            if stuck := self._fast_forward(run):
                return Outcome(False, stuck)
            self._wait(ops.answer_flow(self.client, self.settings, run_id, step, factory_flow.CONTINUE, who=WHO,
                                       person=False))
            return self._runs(f"run {run_id} goes on past {step}", run_id)
        if not run.ended:
            return self._runs(f"run {run_id} is going on already", run_id)
        if ops.worktree_lost(self.settings, run):
            started = self._start(run.process, run.target, run.subject, dict(run.data))
            return self._runs(f"its worktree was gone: started run {started} in its place", started)
        if stuck := self._fast_forward(run):
            return Outcome(False, stuck)
        self._wait(ops.resume_run(self.client, self.settings, run_id, who=WHO))
        return self._runs(f"resumed run {run_id}", run_id)

    def _runs(self, says: str, run_id: str) -> Outcome:
        return Outcome(True, says, f"{RUN}{run_id}", "the run to end")

    def _start(self, process: str, target: str, subject: str, data: dict[str, str]) -> str:
        workflow_id = self._wait(ops.run_flow(self.client, self.settings, str(self.repo), process, target, subject,
                                              data, who=WHO, person=False))
        # the run it started is the workflow's to say (its `status` query); run_flow returned once it was recorded
        return str(self._wait(self.client.get_workflow_handle(workflow_id).query("status"))["run"])

    def _fast_forward(self, run: Any) -> str:
        """Bring the run's worktree to its branch on origin, when that is there; why it could not be, or ""."""
        tree, branch = Path(run.root), branch_of(self.settings, run)
        if not (tree / ".git").exists():
            return ""  # a light run's own folder
        there = heads(self.repo)
        if there is None:
            return "origin could not be asked for the run's branch"
        if branch not in there:
            return ""
        for args in (("fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"),
                     ("merge", "--ff-only", "--quiet", f"origin/{branch}")):
            done = git(tree, *args)
            if done.returncode:
                return f"its worktree could not follow origin/{branch}: {(done.stderr or done.stdout).strip()[-200:]}"
        return ""

    def _rerun_ci(self, operation: Operation, case: Case) -> Outcome:
        provider = ci_providers.for_project(self.repo, self.cfg.ci)
        id = case.data["run"]
        found = provider.pipeline(id)
        if found is None:
            return Outcome(False, f"CI run {id} is not there any more")
        if found.state.finished:
            provider.rerun(found)
        return Outcome(True, f"CI run {id} {'runs again' if found.state.finished else 'is going on already'}",
                       f"{PIPELINE}{id}", "the CI run to end")

    def _resume_schedule(self, operation: Operation, case: Case) -> Outcome:
        flow = case.data.get("flow", "")
        ids = self._wait(ops.flow_schedule_ids(self.client, str(self.repo), flow))
        if not ids:
            return Outcome(False, f"{flow} has no schedule")
        for id in ids:
            self._wait(ops.resume(self.client, self.settings, id, note="resumed by support", who=WHO))
        return Outcome(True, f"resumed {len(ids)} schedule{'' if len(ids) == 1 else 's'} of {flow}", NEXT, case.recurs)

    def _release_hold(self, operation: Operation, case: Case) -> Outcome:
        id = case.data["run"]
        run = runlog.get(id)
        if run is None or run.held != "spend":
            return Outcome(False, f"run {id} is not held")
        if id not in self._wait(ops.release_held(self.client, self.settings)):
            return Outcome(False, f"run {id} could not be told: no workflow runs it")
        return self._runs(f"released run {id}", id)

    def _end_stop(self, operation: Operation, case: Case) -> Outcome:
        """The person's word, given through support's ask: the crossings over now stop nothing while they stay over."""
        over = [f.key for f in ops.limits(self.settings, self.cfg.project).over]
        if not over:
            return Outcome(False, "the line is under every limit: there is no stop to end")
        factory_limits.end(self.cfg.project, over, ENDED_BY)
        return Outcome(True, f"ended the stop for {', '.join(over)}: tasks start again while they stay over; a new "
                             "crossing stops the line again")

    def _sync_branch(self, operation: Operation, case: Case) -> Outcome:
        branch, pr = case.data["branch"], case.data["pr"]
        if going := next((r for r in runlog.open_runs() if r.project == self.cfg.project and r.process == operation.flow
                          and r.data.get("branch") == branch), None):
            return self._runs(f"run {going.id} is bringing {branch} up to date already", going.id)
        if said := refused_branch(self.settings, self.repo, branch):
            return Outcome(False, said)
        run_id = self._start(operation.flow, "project", "", {"pr": pr, "branch": branch})
        return self._runs(f"run {run_id} brings {branch} up to date", run_id)


def refused_branch(settings: EngineSettings, root: Path, branch: str, owned: bool = False) -> str:
    """Why support may not push to the branch, or "": only the factory's own, that is there, and no open run owns
    (`owned`: one may, as when support's own push is there already and it resumed that run)."""
    if not branch.startswith(factory_events.FACTORY_HEADS):  # the factory's own runs' branches: all support may touch
        return f"{branch or 'no branch'} is not one of the factory's branches"
    there = heads(root)
    if there is None or branch not in there:
        return "origin could not be asked for its branches" if there is None else f"{branch} is gone"
    if not owned and (run := owner(settings, branch)):
        return f"run {run.id} is open on {branch}"
    return ""


class TrackerTickets:
    """The project's own tracker. `file_once` runs inside a flow's step, which names its run (`env`)."""

    def __init__(self, project: str, root: Path, env: Mapping[str, str]) -> None:
        self.project, self.root, self.env = project, root, env

    def file_once(self, marker: str, title: str, body: str, kind: str) -> str:
        run, _, _, tracker = tasks_steps.context(self.env, self.root)
        draft = tasks_model.Draft(title=title, body=body, kind=kind, status="open", marker=marker)
        return str(tasks_steps.create_once(run, tracker, draft, self.env).key)

    def status(self, key: str) -> str:
        task = tasks_store.TaskStore().get(self.project, key)
        return task.status if task is not None and task.is_closed else "open"


class DesktopNotifier:
    def send(self, title: str, message: str) -> bool:
        try:
            return bool(hostos.notify(title, " ".join(filter(None, (sentence(message), "Open the Inbox.")))))
        except Exception:  # noqa: BLE001 — telling a person is best effort: the question waits on the Inbox either way
            return False
