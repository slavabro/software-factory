"""Support in the engine (docs/designs/approve-and-walk-away.md §2): a signal to its closed case through the real worker,
activities, flows and run log, on a real repo with an origin, a local Temporal server and stand-ins on PATH (`gh`, the
notifier). The department's own rules are the runtime module's (runtime/tests/test_support_module.py)."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import datetime as dt
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any
from unittest import mock

from temporalio import activity
from temporalio.client import WorkflowFailureError, WorkflowHistory
from temporalio.exceptions import ActivityError, ApplicationError, CancelledError
from temporalio.testing import ActivityEnvironment
from temporalio.worker import Replayer
from factory_runtime.support.bindings.sqlite.store import SqliteCaseLog
from factory_runtime.support.core import model
from factory_runtime.support.core.operations import Operation, Outcome, applies
from factory_runtime.support.core.signals import read, stamp
from factory_runtime.support.testing.cases import NotifierCases, OperatorCases, TicketCases
from factory_runtime.temporal import build_workflow_runner, data_converter
from factory_runtime.testing import make_worker as make_test_worker, time_skipping_env

from engine import attributes
from engine import api, behind, feeds, ops, schedules, steps, watch
from engine.activities import flows as flow_acts
from engine.activities.flows import FlowActivities
from engine.activities.support import SupportActivities
from engine.factory import (config, flow, hostos, identity, install, outputs, runlog, runner, stores, supportsettings,
                            tasks_store)
from engine.models import (BEHIND, EmitInput, EmitResult, FeedRef, FlowRef, FlowStepInput, RunPaths, SignalInput,
                           SweepInput)
from factory_runtime.temporal.liveness import Liveness
from engine.settings import EngineSettings
from engine.cli import parser
from engine.support import adapters, catalog, cli as support_cli, service
from engine.worker import PASSTHROUGH
from engine.workflows.flow import FlowWorkflow
from engine.workflows.support import SupportSignal
from tests import test_flow_engine as flow_engine
from tests.repo_fixture import PROJECT, git

WORKS = {"name": "Works", "runs_in": ["engine"], "triggers": [{"manual": True}],
         "steps": [{"id": "check", "block": "factory:verify"}]}

ON_BRANCH = {**WORKS, "name": "On a branch", "starts_at": "branch"}


class SupportTest(flow_engine.EngineCase):
    """The engine as test_flow_engine.py sets it up: one served repo, `local/demo`, its worker and a Temporal server."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.merge({".factory/processes/works.json": json.dumps(WORKS)})

    def merge(self, files: dict[str, str], append: bool = False) -> None:
        """These files are on the default branch, and the served checkout has fetched it."""
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text((path.read_text() if append and path.exists() else "") + text)
            git("add", name, cwd=self.repo)
        git("commit", "-q", "-m", "a change", cwd=self.repo)
        git("push", "-q", "origin", "HEAD:main", cwd=self.repo)

    def stand_in(self, name: str, text: str) -> None:
        """A program of this name, first on PATH, for this process and the steps it starts."""
        folder = self.base / "bin"
        folder.mkdir(exist_ok=True)
        (folder / name).write_text(text)
        (folder / name).chmod(0o755)
        if not os.environ["PATH"].startswith(f"{folder}:"):
            path = mock.patch.dict(os.environ, {"PATH": f"{folder}:{os.environ['PATH']}"})
            path.start()
            self.addCleanup(path.stop)


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from tracker_standins import COMMANDS_SCRIPT  # noqa: E402

# The agent's stand-in: it keeps its argv and, for the skill its prompt opens with, does what answers.json says for that
# call (the last answer repeats): files kept in the step's output folder, files written in the repo, its exit code.
AGENT = r"""
import json, re, sys
from pathlib import Path
base, argv = Path(sys.argv[1]), sys.argv[2:]
skill = re.search(r"/(?:factory:)?([a-z-]+)", argv[0]).group(1)
log = base / "agent-calls.json"
calls = json.loads(log.read_text()) if log.exists() else []
log.write_text(json.dumps([*calls, {"skill": skill, "argv": argv}]))
answers = json.loads((base / "answers.json").read_text())[skill]
answer = answers[min(sum(c["skill"] == skill for c in calls), len(answers) - 1)]
out = Path(re.search(r"for the person who decides\) in (.+?); repo", argv[0]).group(1))
for name, value in answer.get("files", {}).items():
    (out / name).write_text(value if isinstance(value, str) else json.dumps(value))
for name, text in answer.get("repo", {}).items():
    Path(name).write_text(text)
print('{"status": "done"}')  # the step's result, on its last line
sys.exit(answer.get("exit", 0))
"""
# a program that keeps what it was called with, one JSON line each, and ends with the code in <name>.exit
RECORDER = """#!{python}
import json, sys
from pathlib import Path
base = Path({base!r})
with open(base / "{name}.calls", "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
code = base / "{name}.exit"
sys.exit(int(code.read_text()) if code.exists() else 0)
"""
# `gh`: what its state file says for the first two words of the call (an `api` call: its path, less the query)
GH = """#!{python}
import json, sys
from pathlib import Path
base = Path({base!r})
with open(base / "gh.calls", "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
state = json.loads((base / "gh.json").read_text()) if (base / "gh.json").exists() else {{}}
words = [a for a in sys.argv[1:] if not a.startswith("-")]
path = next((w for w in words if w.startswith("repos/")), "")
found = state.get(path.split("?")[0].removeprefix("repos/{{owner}}/{{repo}}/") if path else " ".join(words[:2]))
if found is None:  # GitHub's words for a path it has nothing at; gh's own for any other call
    print("gh: Not Found (HTTP 404)" if path else "no such thing", file=sys.stderr); sys.exit(1)
print(found if isinstance(found, str) else json.dumps(found))
"""
BROKEN = {**WORKS, "name": "Broken", "steps": [{"id": "check", "block": "repo:check"}]}
FLAKY = {**WORKS, "name": "Flaky", "steps": [{"id": "check", "block": "repo:world"}]}
BLOCK = 'kind = "script"\nname = "{0}"\ndoes = "Checks."\nrun = [{1}]\nruns_in = ["engine"]\n'
FIX = {"cause": "the check is wrong", "recommendation": "Mend it", "unknown": "", "person_first": False,
       "fix": {"title": "Mend the check", "body": "**Problem.** It fails.", "kind": "bug"}}
NO_FIX = {"cause": "the account is closed", "recommendation": "Open the account", "unknown": "since when",
          "person_first": False, "fix": None}
DIAGNOSE = {"files": {"triage.json": {"next": "diagnose", "operation": None, "same_as": None, "why": "not known"}}}


def diagnosis(found: dict[str, Any]) -> dict[str, Any]:
    return {"files": {"diagnosis.json": found, "diagnosis.md": "# Finding"}}


class Department(SupportTest):
    """A project with support on, and everything it reaches: an agent, a tracker, `gh` and the notifier, each a
    stand-in that keeps what it was asked."""

    SUPPORT = "enabled = true\n"

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        host, port = self.client.service_client.config.target_host.rsplit(":", 1)
        self.toml.write_text(self.toml.read_text() + f'server_host = "{host}"\nserver_port = {port}\n')
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_CONFIG": str(self.toml)})  # a step's own process reads it
        env.start()
        self.addCleanup(env.stop)
        (self.base / "agent.py").write_text(AGENT)
        (self.base / "tracker.py").write_text(COMMANDS_SCRIPT)
        ops_of = "\n".join(f'{op} = {json.dumps(f"{sys.executable} {self.base}/tracker.py {op} {self.base}/tracker.json")}'
                           for op in ("tasks", "get", "create", "update", "changes", "buckets", "setup"))
        self.stand_in("gh", GH.format(python=sys.executable, base=str(self.base)))
        self.notifier = hostos.NOTIFIERS[hostos.PLATFORM]("t", "m")[0]
        self.recorder(self.notifier)
        (self.base / "bin" / "factory").symlink_to(ROOT / "home" / "bin" / "factory")
        self.answers({"support-triage": [DIAGNOSE], "support-diagnose": [diagnosis(NO_FIX)]})
        agent = json.dumps([sys.executable, str(self.base / "agent.py"), str(self.base), "{prompt}", "{allowed_tools}"])
        (self.repo / ".factory.toml").unlink()
        self.merge({
            ".factory.toml": f'[verify]\ncommands = ["test ! -f broken"]\n\n[agent]\ncommand = {agent}\n\n[support]\n'
                             + self.SUPPORT,
            ".factory/tasks.toml": f'[tracker]\nkind = "commands"\nname = "Stand-in"\n\n[tracker.commands]\n{ops_of}\n\n'
                                   '[[kinds]]\nid = "bug"\ndepartment = "engineering"\n',
            ".factory/blocks/check.toml": BLOCK.format("Check", '"exit 1"'),
            ".factory/blocks/world.toml": BLOCK.format("World", json.dumps(f"test -f {self.base}/mains || exit 75")),
            ".factory/processes/broken.json": json.dumps(BROKEN),
            ".factory/processes/flaky.json": json.dumps(FLAKY)})

    def switch(self, on: bool) -> None:
        self.toml.write_text(self.toml.read_text().replace(f"unattended = {str(not on).lower()}",
                                                           f"unattended = {str(on).lower()}"))

    def recorder(self, name: str) -> None:
        self.stand_in(name, RECORDER.format(python=sys.executable, base=str(self.base), name=name))

    def called(self, name: str) -> list[list[str]]:
        path = self.base / f"{name}.calls"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def answers(self, by_skill: dict[str, Any]) -> None:
        (self.base / "answers.json").write_text(json.dumps(by_skill))

    def sessions(self) -> list[str]:
        path = self.base / "agent-calls.json"
        return [c["skill"] for c in json.loads(path.read_text())] if path.exists() else []

    def tasks(self) -> list[dict[str, Any]]:
        path = self.base / "tracker.json"
        return list(json.loads(path.read_text())["tasks"].values()) if path.exists() else []

    @property
    def log(self) -> Any:
        return service.case_log(self.settings)

    def case(self, id: int = 1) -> model.Case:
        got = self.log.get(id)
        assert got is not None
        return got

    async def until(self, what: Callable[[], Any], says: str) -> Any:
        """Wait for something the engine does by itself, looked at after each activity's end (worker_fixture.Ends)."""
        try:
            return await self.ends.until(what, says, self.settings.heartbeat_timeout_seconds)
        except AssertionError as never:
            why = str(never)
        cases = [(c.summary, c.state, c.waiting_on, c.doing, c.stopped) for c in self.log.cases(PROJECT, closed=True)]
        runs = [(r.id, r.result, runlog.why(r), [(s.step, s.result) for s in r.steps]) for r in runlog.recent()]
        self.fail(f"{why}; cases {cases}; runs {runs}")

    async def waits(self, on: str, id: int = 1) -> model.Case:
        def there() -> bool:
            case = self.log.get(id)
            return case is not None and (case.state, case.waiting_on) == (model.WAITING, on)
        await self.until(there, f"case {id} waits for {on}")
        return self.case(id)

    async def closed(self, id: int = 1) -> model.Case:
        await self.until(lambda: (c := self.log.get(id)) is not None and c.state == model.CLOSED, f"case {id} closed")
        return self.case(id)

    async def send(self, event: str, id: str = "", at: str = "", **data: str) -> None:
        await flow_acts.emit(self.client, self.settings, EmitInput(event=event, repo=str(self.repo), data=data, id=id,
                                                                  at=at))

    async def sweep(self, later: dt.timedelta = dt.timedelta(0)) -> list[str]:
        return await service.sweep(self.client, self.settings, self.repo, service.now() + later)

    async def run_flow(self, flow_id: str, **data: str) -> dict[str, Any]:
        return await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), flow_id, data=data))

    async def support_run(self, id: int = 1, after: Any = None) -> Any:
        """The newest support run of the case but `after`, once it has stopped (ended, or waiting for a person)."""
        def stopped() -> Any:
            runs = [r for r in runlog.recent() if r.event == service.DUE and r.data.get("case") == str(id)
                    and (after is None or r.started > after.started)]
            run = max(runs, key=lambda r: r.started, default=None)
            return run if run is not None and (run.ended or run.id in ops.waiting_ids(self.settings)) else None
        return await self.until(stopped, f"a support run of case {id}")

    async def asked(self) -> Any:
        """A case that reached a person: nothing known fixes it and its diagnosis found no fix. Its waiting run."""
        await self.send("support.reported", key="bill", title="The bill bounced")
        await self.until(lambda: (c := self.log.get(1)) and c.state == model.DUE and len(self.log.attempts(1)) == 1,
                         "its diagnosis")
        await self.until(lambda: all(r.ended for r in runlog.recent()), "its run to end")
        await self.sweep()
        await self.waits(model.PERSON)
        return await self.support_run()

    def levels(self, id: int = 1) -> list[int]:
        return [a.level for a in self.log.attempts(id)]

    def stopped(self) -> bool:
        """Every run has ended or waits (for a person, or on support's case: `handled`)."""
        return all(r.ended or r.id in ops.waiting_ids(self.settings) for r in runlog.recent())

    async def asks_again(self, run_id: str) -> str:
        """The step the run waits on, failing the same way again."""
        return str(await self.until(lambda: (r := runlog.get(run_id)) and flow.asks_again(r), f"run {run_id} to ask"))


class SignalToClose(Department):
    """The sequences support is for, from the event to the closed case."""

    SUPPORT = """enabled = true

[[support.signal]]
kind = "feed"
says = "The {feed} feed is stale"
raise = "feed.stale"
clear = "feed.fresh"
key = ["feed"]

[[support.operation]]
id = "refetch"
says = "fetch the feed again"
kinds = ["feed"]
run = ["refetch", "FEED={feed}"]
"""

    async def test_the_world_failed_and_the_mend_holds(self) -> None:
        async with self.worker:
            await self.current()
            self.merge({".factory/blocks/world.toml": BLOCK.format("World", json.dumps(
                f"echo x >> {self.base}/tries; test $(wc -l < {self.base}/tries) -gt 3 || exit 75"))})
            # its second try failed as its first: it asks, and the question is support's case, not the inbox's
            self.assertEqual((await self.run_flow("flaky"))["state"], "waiting")
            self.assertEqual(ops.inbox(self.settings), [])
            done = await self.closed()  # support said go on: a third try, which fails anew, and the fourth holds
            mended = await self.support_run()
        ran = [r.result for r in runlog.runs(PROJECT, "flaky")]
        self.assertEqual((done.closed_why, ran, self.levels()), (model.CLEARED, ["ok"], [model.L1]))
        self.assertEqual((mended.process, [s.step for s in mended.steps]), ("support", ["open", "mend"]))
        self.assertFalse((Path(mended.root) / ".git").exists())  # no checkout
        self.assertEqual((self.sessions(), self.called(self.notifier)), ([], []))

    async def test_a_run_failing_the_same_way_twice_asks_the_person_once_by_its_case(self) -> None:
        """With support on, a run's question whether it goes on is its case's: the person is asked once, by the case,
        and their answer is the step's."""
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text()
                    + '\n[support.operations]\nresume-run = "off"\n'})
        async with self.worker:
            await self.current()
            flaky = (await self.run_flow("flaky"))["run_id"]
            await self.until(lambda: model.L2 in self.levels(), "a diagnosis")
            await self.until(self.stopped, "every run to stop")
            await self.sweep()
            await self.waits(model.PERSON)
            asking = await self.support_run()
            [item] = ops.inbox(self.settings)
            self.assertEqual((item["run"], len(self.called(self.notifier))), (asking.id, 1))
            self.assertIn(flaky, ops.waiting_ids(self.settings))  # it waits: its run place is free, and it is no stall
            await self.result(await ops.answer_flow(self.client, self.settings, asking.id, "ask", "rejected"))
            await self.closed()
            await self.sweep()  # the case is closed: the run stops where it asked
            done = await self.until(lambda: (r := runlog.get(flaky)) and r.ended and r, "the run to stop")
        self.assertEqual((done.result, ops.inbox(self.settings)), ("stopped", []))
        self.assertIn("support case 1 closed", runlog.why(done))

    async def test_with_support_off_the_runs_own_question_reaches_the_person(self) -> None:
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text().replace("enabled = true",
                                                                                      "enabled = false")})
        async with self.worker:
            await self.current()
            flaky = (await self.run_flow("flaky"))["run_id"]
            [item] = ops.inbox(self.settings)
        self.assertEqual((item["run"], item["step"], item["outcomes"]), (flaky, "check", [flow.CONTINUE, flow.STOP]))
        self.assertEqual(self.log.cases(PROJECT, closed=True), [])

    async def test_the_work_failed_and_a_fix_is_filed_once(self) -> None:
        self.answers({"support-triage": [DIAGNOSE], "support-diagnose": [diagnosis(FIX)]})
        async with self.worker:
            await self.current()
            for n in (1, 2, 3):
                self.assertEqual((await self.run_flow("broken"))["state"], "failed")
                await self.waits(model.FIX)
                await self.until(lambda n=n: self.case().count == n, f"signal {n}")
        [task] = self.tasks()
        self.assertEqual((task["title"], task["status"], task["kind"]), ("Mend the check", "open", "bug"))
        case = self.case()
        self.assertEqual((case.task, case.count, self.levels()), (task["key"], 3, [model.L2]))
        self.assertEqual((self.sessions(), ops.inbox(self.settings), self.called(self.notifier)),
                         (["support-triage", "support-diagnose"], [], []))
        for call in json.loads((self.base / "agent-calls.json").read_text()):
            self.assertEqual(set(call["argv"][1].split(",")), set(runner.READ_ONLY_TOOLS))

    async def test_the_world_keeps_failing_until_a_person_is_asked_once(self) -> None:
        async with self.worker:
            await self.current()
            flaky = (await self.run_flow("flaky"))["run_id"]
            await self.until(lambda: model.L2 in self.levels(), "a diagnosis")
            await self.until(self.stopped, "every run to stop")
            await self.sweep()
            await self.waits(model.PERSON)
            run = await self.support_run()
            [item] = ops.inbox(self.settings)  # the case's question; the run's own is the case's to answer
            self.assertEqual(await self.asks_again(flaky), "check")
        self.assertEqual(self.levels(), [model.L1, model.L2, model.L3])
        self.assertEqual((item["run"], item["title"], item["case"]["question"], item["case"]["why"]),
                         (run.id, "Flaky failed the same way again", "What should support do about it?",
                          "Open the account"))
        self.assertEqual(item["case"]["headline"], "Flaky failed the same way again. the account is closed")
        self.assertEqual(item["case"]["unknown"], ["since when"])
        self.assertRegex(item["case"]["words"],
                         rf"^Tried: resume the run: run {flaky} goes on past check; one diagnosis$")
        self.assertEqual([o["recommended"] for o in item["case"]["options"]], [True, False, False])
        self.assertEqual(len(self.called(self.notifier)), 1)

    async def test_a_projects_own_trouble_is_mended_by_its_own_command(self) -> None:
        self.recorder("refetch")
        async with self.worker:
            await self.current()
            await self.send("feed.stale", feed="fx")
            await self.waits(model.VERIFY)
            await self.send("feed.fresh", feed="fx")
            done = await self.closed()
        self.assertEqual((done.summary, done.closed_why), ("The fx feed is stale", model.CLEARED))
        self.assertEqual((self.called("refetch"), self.sessions()), ([["FEED=fx"]], []))

    async def test_try_again_starts_a_round_that_reads_the_persons_words(self) -> None:
        async with self.worker:
            await self.current()
            run = await self.asked()
            await self.result(await ops.answer_flow(self.client, self.settings, run.id, "ask", "changes",
                                                    note="look at the fuse"))
            case = self.case()
            self.assertEqual((case.state, case.round, case.note), (model.DUE, 1, "look at the fuse"))
            await self.sweep()
            again = await self.support_run(after=run)
            page = (outputs.folder(again.id, "open", 1) / "case.md").read_text()
        self.assertIn("## What the person said\n\nlook at the fuse", page)

    async def test_a_bad_proposal_goes_back_once_and_then_the_case_is_back_in_line(self) -> None:
        self.answers({"support-triage": [{"files": {"triage.json": {"next": "dance"}}}]})
        async with self.worker:
            await self.current()
            await self.send("support.reported", key="bill", title="The bill bounced")
            run = await self.support_run()  # its second proposal failed as its first: support's own run asks a person
            self.assertEqual((await self.asks_again(run.id), self.sessions(), self.case().state),
                             ("route", ["support-triage"] * 2, model.HANDLING))
            [item] = ops.inbox(self.settings)
            self.assertIn('"next" must be operate, diagnose, ask or merged', item["question"])
            await self.result(await ops.answer_flow(self.client, self.settings, run.id, "route", flow.STOP))
            await self.until(lambda: (r := runlog.get(run.id)) and r.ended, "the run to stop")
            await self.sweep()  # taken back, and started anew
            again = await self.support_run(after=run)
        self.assertEqual((again.process, again.data["step"]), ("support-diagnose", model.TRIAGE))

    async def test_a_case_found_to_be_another_is_closed_into_it(self) -> None:
        self.answers({"support-triage": [DIAGNOSE, {"files": {"triage.json": {"next": "merged", "same_as": 1}}}],
                      "support-diagnose": [diagnosis(FIX)]})
        async with self.worker:
            await self.current()
            await self.send("support.reported", key="bill", title="The bill bounced")
            await self.waits(model.FIX)
            await self.send("support.reported", key="invoice", title="The invoice bounced")
            done = await self.closed(2)
        self.assertEqual((done.closed_why, self.case().count), (model.MERGED, 2))

    async def test_a_ticket_that_could_not_be_filed_is_filed_once_by_the_retry(self) -> None:
        self.answers({"support-triage": [DIAGNOSE], "support-diagnose": [diagnosis(FIX)]})
        tracker = self.base / "tracker.py"
        tracker.write_text("import sys\nif sys.argv[1] == 'create': sys.exit('the tracker is down')\n" + COMMANDS_SCRIPT)
        async with self.worker:
            await self.current()
            await self.send("support.reported", key="bill", title="The bill bounced")
            run = await self.support_run()  # it could not file twice, the same way: support's own run asks a person
            self.assertEqual((await self.asks_again(run.id), self.case().state, self.tasks()),
                             ("file", model.HANDLING, []))
            tracker.write_text(COMMANDS_SCRIPT)
            await self.result(await ops.answer_flow(self.client, self.settings, run.id, "file", flow.CONTINUE))
            await self.waits(model.FIX)
        self.assertEqual(len(self.tasks()), 1)

    async def test_a_ci_log_that_cannot_be_read_is_said_on_the_case_page(self) -> None:
        git("push", "-q", "origin", "HEAD:refs/heads/factory/x", cwd=self.repo)
        async with self.worker:
            await self.current()
            await self.send("ci.branch_failed", workflow="CI", branch="factory/x", run="77", cause="work")
            run = await self.support_run()
        page = (outputs.folder(run.id, "open", 1) / "case.md").read_text()
        self.assertIn("(the CI log could not be read: gh run view failed: no such thing)", page)


class SyncABranch(Department):
    """A factory pull request's branch brought up to date: merged, checked and pushed, or left as it was. Every push
    here goes to the test's own throwaway origin."""

    MAIN, MINE = "line of main\n", "line of the branch\n"

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.answers({"support-resolve": [{"repo": {"text": self.MAIN + self.MINE}}]})
        self.merge({"text": "line\n"})

    def publish(self, branch: str, ref: str = "HEAD", cwd: Path | None = None) -> None:
        git("push", "-q", "origin", f"{ref}:refs/heads/{branch}", cwd=cwd or self.repo)

    def branch(self, name: str = "factory/work", conflicting: bool = False) -> str:
        """A branch with work of its own, behind main since."""
        git("checkout", "-q", "-b", "work", cwd=self.repo)
        (self.repo / ("text" if conflicting else "mine")).write_text(self.MINE)
        git("add", "-A", cwd=self.repo)
        git("commit", "-q", "-m", "work", cwd=self.repo)
        self.publish(name)
        git("checkout", "-q", "main", cwd=self.repo)
        self.merge({"text": self.MAIN})
        return name

    def gate(self, command: str) -> None:
        """The project's gate runs this instead."""
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text().replace("test ! -f broken", command)})

    def origin(self, *args: str) -> str:
        return adapters.git(self.base / "origin.git", *args).stdout

    def files(self, branch: str) -> dict[str, str]:
        names = self.origin("ls-tree", "--name-only", branch).split()
        return {n: self.origin("show", f"{branch}:{n}") for n in ("text", "mine") if n in names}

    async def sync(self, branch: str) -> Any:
        done = await self.run_flow("support-sync", branch=branch, pr="7")
        run = runlog.get(done["run_id"])
        assert run is not None
        return run

    async def test_a_branch_behind_is_merged_checked_and_pushed_with_no_agent(self) -> None:
        branch = self.branch()
        async with self.worker:
            await self.current()
            run = await self.sync(branch)
        self.assertEqual([(s.step, s.result) for s in run.steps], [("merge", "ok"), ("verify", "ok"), ("push", "ok")],
                         runlog.why(run))
        self.assertEqual((self.files(branch), self.sessions()), ({"text": self.MAIN, "mine": self.MINE}, []))

    async def test_conflicts_are_resolved_by_an_agent_then_checked_and_pushed(self) -> None:
        branch = self.branch(conflicting=True)
        async with self.worker:
            await self.current()
            run = await self.sync(branch)
        self.assertEqual([s.step for s in run.steps], ["merge", "resolve", "verify", "push"], runlog.why(run))
        self.assertEqual((self.files(branch), self.sessions()), ({"text": self.MAIN + self.MINE}, ["support-resolve"]))
        self.assertEqual(self.origin("merge-base", "main", branch), self.origin("rev-parse", "main"))

    async def test_nothing_is_pushed_when_the_conflict_or_the_gate_is_not_settled(self) -> None:
        conflicting, failing = self.branch(conflicting=True), "factory/breaks"
        git("checkout", "-q", "-b", "breaks", "main~1", cwd=self.repo)
        (self.repo / "broken").touch()
        git("add", "-A", cwd=self.repo)
        git("commit", "-q", "-m", "broken", cwd=self.repo)
        self.publish(failing)
        git("checkout", "-q", "main", cwd=self.repo)
        self.answers({"support-resolve": [{"exit": 1}]})
        heads = {b: self.origin("rev-parse", b) for b in (conflicting, failing)}
        async with self.worker:
            await self.current()
            for branch, head in heads.items():
                with self.subTest(branch):
                    run = await self.sync(branch)  # it failed as it did before: support's own run asks a person
                    self.assertEqual((bool(await self.asks_again(run.id)), "push" in [s.step for s in run.steps]),
                                     (True, False))
                    self.assertEqual(self.origin("rev-parse", branch), head)

    async def test_the_run_that_stopped_on_the_branch_goes_on_from_the_new_head(self) -> None:
        self.merge({".factory/blocks/work.toml": BLOCK.format("Work", '"echo made > mine"'),
                    ".factory/processes/flaky.json": json.dumps({**FLAKY, "steps": [
                        {"id": "work", "block": "repo:work"}, *FLAKY["steps"]]})})
        self.switch(False)
        async with self.worker:
            await self.current()
            stopped = runlog.get((await self.run_flow("flaky"))["run_id"])
            assert stopped is not None
            self.assertEqual(await self.asks_again(stopped.id), "check")  # failed the same way again: it waits
            self.assertTrue(Path(stopped.root).is_dir())  # it holds unpushed work: it stays
            # (support itself waits, the spend switch is off: the push is what has it go on)
            branch = adapters.branch_of(self.settings, stopped)
            self.publish(branch, cwd=Path(stopped.root))
            self.merge({"text": self.MAIN})
            (self.base / "mains").touch()
            run = await self.sync(branch)
            self.assertEqual(run.result, "ok", runlog.why(run))
            await self.until(lambda: (r := runlog.get(stopped.id)) and r.result == "ok", "the stopped run to end well")
        said = next(o["summary"] for o in runlog.outputs(run.id) if o["step"] == "push")
        self.assertEqual(said, f"{branch} is up to date on origin; run {stopped.id} goes on past check")

    async def test_a_push_someone_else_was_faster_than_is_refused_and_theirs_stays(self) -> None:
        branch, theirs = self.branch(), self.base / "theirs"
        git("clone", "-q", "-b", branch, str(self.base / "origin.git"), str(theirs), cwd=self.base)
        git("-c", "user.name=o", "-c", "user.email=o@example.com", "commit", "-q", "--allow-empty", "-m", "theirs",
            cwd=theirs)
        self.gate(f"git -C {theirs} push -q origin {branch}")
        async with self.worker:
            await self.current()
            run = await self.sync(branch)
        self.assertEqual((run.result, run.steps[-1].step), ("failed", "push"), runlog.why(run))
        self.assertEqual(self.origin("log", "-1", "--format=%s", branch).strip(), "theirs")

    async def test_a_branch_that_is_not_the_factorys_or_that_an_open_run_owns_is_left_alone(self) -> None:
        person = self.branch("someone/work")
        owning = runlog.start(PROJECT, str(self.repo), "works", executor="engine")
        owned = adapters.branch_of(self.settings, owning)
        self.publish(owned)
        self.merge({"text": "more of main\n"})
        async with self.worker:
            await self.current()
            for branch in (person, owned):
                with self.subTest(branch):
                    head = self.origin("rev-parse", branch)
                    run = await self.sync(branch)
                    self.assertEqual((run.result, [s.step for s in run.steps]), ("failed", ["merge"]))
                    self.assertEqual(self.origin("rev-parse", branch), head)

    async def test_a_run_resumed_on_the_branch_during_the_gate_stops_the_push(self) -> None:
        owning = runlog.start(PROJECT, str(self.repo), "works", executor="engine")
        runlog.finish(owning.id, "failed")
        branch = self.branch(adapters.branch_of(self.settings, owning))
        (self.base / "reopen.py").write_text(
            f"import sys\nsys.path.insert(0, {str(ROOT / 'plugins/factory')!r})\nfrom sfactory import runlog\n"
            f"runlog.reopen({owning.id!r})\n")
        self.gate(f"{sys.executable} {self.base}/reopen.py")
        head = self.origin("rev-parse", branch)
        async with self.worker:
            await self.current()
            run = await self.sync(branch)
        self.assertEqual((run.result, run.steps[-1].step), ("failed", "push"), runlog.why(run))
        self.assertEqual(self.origin("rev-parse", branch), head)


class Guards(Department):
    """No signal is lost, none is written twice, and support never starts itself."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.signals: list[str] = []  # the SupportSignal workflows started, by id, as the client started them
        real = self.client.start_workflow

        async def start(*args: Any, **kwargs: Any) -> Any:
            handle = await real(*args, **kwargs)
            if str(kwargs.get("id", "")).startswith("support-signal/"):
                self.signals.append(kwargs["id"])
            return handle
        patch = mock.patch.object(self.client, "start_workflow", start)
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def signal_id(id: str) -> str:
        return f"support-signal/{identity.slug(PROJECT)}/{hashlib.sha256(id.encode()).hexdigest()[:16]}"

    async def test_the_same_signal_twice_is_written_once(self) -> None:
        self.switch(False)
        async with self.worker:
            await self.current()
            for _ in range(2):
                await self.send("support.reported", id="one", key="bill", title="The bill bounced")
            await self.until(lambda: self.log.get(1), "the case")
            await self.send("support.reported", id="two", key="bill", title="The bill bounced")
            await self.until(lambda: self.case().count == 2, "the second signal")
        self.assertEqual(self.signals, [self.signal_id("one"), self.signal_id("two")])

    async def test_with_the_spend_switch_off_a_case_waits_until_it_is_on(self) -> None:
        self.switch(False)
        async with self.worker:
            await self.current()
            await self.send("support.reported", key="bill", title="The bill bounced")
            await self.until(lambda: self.log.get(1), "the case")
            self.assertEqual((await self.sweep(), self.case().state), ([], model.DUE))
            self.switch(True)
            await self.sweep()
            self.assertEqual((await self.support_run()).process, "support-diagnose")

    async def test_a_project_without_support_records_and_starts_nothing(self) -> None:
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text().replace("enabled = true", "")})
        async with self.worker:
            await self.current()
            await self.run_flow("broken")
            await self.send("support.reported", key="bill", title="The bill bounced")
            self.assertEqual((await self.sweep(), self.log.cases(PROJECT, closed=True)), ([], []))
        self.assertEqual(self.signals, [])

    async def test_supports_own_flows_raise_nothing_and_another_flow_does(self) -> None:
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text() + '\n[support.flows]\nfeed = "mine"\n'})
        self.switch(False)
        async with self.worker:
            await self.current()
            for flow_id in (*sorted(supportsettings.OWN_FLOWS), "mine", "broken"):
                await self.send("run.failed", id=flow_id, flow=flow_id, run="r", cause="work")
            await self.until(lambda: self.log.get(1), "the one case")
            self.assertEqual([c.data["flow"] for c in self.log.cases(PROJECT)], ["broken"])
        self.assertEqual(self.signals, [self.signal_id("broken")])

    async def test_a_locked_log_still_takes_the_signal(self) -> None:
        real, tries = service.case_log, []

        def locked(settings: Any) -> Any:
            tries.append(1)
            if len(tries) < 3:
                raise sqlite3.OperationalError("database is locked")
            return real(settings)
        self.switch(False)
        path = stores.path(self.settings.state, "support")
        async with self.worker:
            await self.current()
            with mock.patch.object(service, "case_log", locked):
                await self.send("support.reported", key="bill", title="The bill bounced")
                await self.until(lambda: SqliteCaseLog(path, self.settings.heartbeat_timeout_seconds).get(1), "the case")

    async def test_a_failed_preparation_opens_a_case_that_knows_whether_trying_again_can_help(self) -> None:
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text()
                    + f'\n[worktree]\nsetup = ["test -f {self.base}/tool"]\n'})
        self.switch(False)
        async with self.worker:
            await self.current()
            self.assertEqual((await self.run_flow("broken"))["state"], "failed")
            await self.until(lambda: self.log.get(1), "its case")
            with mock.patch.object(steps, "FINAL", {runner._SETUP_FAILED}):  # what a retry cannot change
                self.assertEqual((await self.run_flow("flaky"))["state"], "failed")
            await self.until(lambda: self.log.get(2), "the refused one's case")
        crashed, refused = self.case(1), self.case(2)
        self.assertEqual((crashed.data["cause"], crashed.data["world"]), ("world", "yes"))
        self.assertEqual((refused.data["cause"], refused.data["world"]), ("refused", ""))
        settings = config.load_committed(self.repo).support
        told = [model.next_step(c, [], catalog.operations(settings), catalog.policy(settings)) for c in (crashed, refused)]
        self.assertEqual([(t.what, t.operation) for t in told], [(model.OPERATE, "resume-run"), (model.TRIAGE, "")])

    async def test_pausing_a_flows_schedules_is_told_each_time(self) -> None:
        """A run failing the way the one before it did pauses the schedules; resumed and failed again the same way,
        they are paused again, and that is news."""
        self.merge({".factory/processes/broken.json": json.dumps({
            **BROKEN, "triggers": [{"manual": True}, {"schedule": "0 6 * * 1"}]})})
        self.switch(False)
        await schedules.reconcile(self.client, self.settings)
        [sid] = await ops.flow_schedule_ids(self.client, str(self.repo), "broken")
        told: list[EmitInput] = []
        real = flow_acts.emit

        async def keep(client: Any, settings: Any, inp: EmitInput) -> Any:
            told.append(inp)
            return await real(client, settings, inp)
        with mock.patch.object(flow_acts, "emit", keep):
            async with self.worker:
                await self.current()
                for _ in range(2):
                    await self.run_flow("broken")
                await ops.resume(self.client, self.settings, sid)
                await self.run_flow("broken")
        paused = [e for e in told if e.event == "schedule.paused"]
        self.assertEqual((len(paused), len({e.id for e in paused}), paused[0].data["cause"]), (2, 2, "change"))

    async def test_a_run_whose_repo_moved_ahead_of_the_build_keeps_its_result_and_its_signal(self) -> None:
        run = runlog.start(PROJECT, str(self.repo), "broken", executor="engine")
        runlog.finish(run.id, "failed")
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text().replace(
            "[support]", "[tomorrow]\nx = 1\n\n[support]")})  # a table this build does not know
        acts = FlowActivities(self.client, self.settings)
        ref = FlowRef(repo=str(self.repo), project_id=PROJECT, process="broken")
        await ActivityEnvironment().run(acts.ended, FlowStepInput(ref=ref, run_id=run.id))
        kept = runlog.get(run.id)
        assert kept is not None
        self.assertEqual(kept.result, "failed")
        # its signal is started; what it does on a build that cannot read the repo: the test below and Signal's
        self.assertEqual(self.signals, [self.signal_id(f"run:{run.id}:{kept.ended}")])

    def signal(self, id: str = "s1") -> SignalInput:
        return SignalInput(repo=str(self.repo), project=PROJECT, event="run.failed", id=id,
                           data={"flow": "broken", "run": "r", "cause": "work"}, at=stamp(service.now()))

    async def test_a_config_this_build_cannot_read_waits_for_the_next_build_and_is_then_written(self) -> None:
        toml = (self.repo / ".factory.toml").read_text()
        self.merge({".factory.toml": toml.replace("[support]", "[tomorrow]\nx = 1\n\n[support]")})
        take = SupportActivities(self.client, self.settings).support_take
        with mock.patch.object(install, "newer_reads", return_value=True):  # a newer build reads it
            self.assertEqual(await ActivityEnvironment().run(take, self.signal()), BEHIND)
        with mock.patch.object(install, "newer_reads", return_value=False), \
                self.assertRaises(ApplicationError) as wrong:  # no build reads it: simply wrong
            await ActivityEnvironment().run(take, self.signal())
        self.assertTrue(wrong.exception.non_retryable)
        with mock.patch.object(install, "newer_reads", return_value=False), \
                mock.patch.object(config, "load_committed", side_effect=OSError("git: index.lock exists")), \
                self.assertRaises(OSError):  # passing trouble reading it: raised as it is, so Temporal tries again
            await ActivityEnvironment().run(take, self.signal())
        self.assertIsNone(self.log.get(1))
        self.merge({".factory.toml": toml})  # the next build reads it
        await ActivityEnvironment().run(take, self.signal())
        self.assertEqual(self.case().data["flow"], "broken")

    async def test_settings_with_a_problem_still_record_the_signal(self) -> None:
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text()
                    + '\n[support.operations]\nrerunci = "off"\n'})
        await ActivityEnvironment().run(SupportActivities(self.client, self.settings).support_take, self.signal())
        self.assertEqual(self.case().data["flow"], "broken")

    def test_a_paused_schedule_is_the_worlds_only_when_the_world_failed_every_run(self) -> None:
        def failed(process: str, cause: str) -> Any:
            run = runlog.start(PROJECT, str(self.repo), process, executor="engine")
            if cause == "engine":
                return runlog.finish(run.id, "failed", says="the engine failed: no worker")
            runlog.begin(run.id, "check")
            runlog.end(run.id, "failed", cause=cause)
            return runlog.finish(run.id, "failed")
        for process, causes, said in (("world", ("world", "engine", "world"), "world"),
                                      ("mixed", ("world", "change", "engine"), "change")):
            with self.subTest(process):
                row = [failed(process, c) for c in causes][::-1]  # newest first, as runlog.failed_row reads them
                self.assertEqual(flow_acts._cause_of_all(row), said)

    async def test_one_repos_failed_send_holds_back_no_other(self) -> None:
        other = self.base / "other"
        git("clone", "-q", str(self.base / "origin.git"), str(other), cwd=self.base)
        settings = dataclasses.replace(self.settings, repos=(str(self.repo), str(other)))
        (self.base / "gh.json").write_text(json.dumps({"run list": [], "pr list": [], "pulls": []}))
        acts = FlowActivities(self.client, settings)
        await acts.poll_events()
        red = {"databaseId": 5, "status": "completed", "conclusion": "failure", "workflowName": "CI", "headSha": "a"}
        (self.base / "gh.json").write_text(json.dumps({"run list": [{**red, "headBranch": "factory/x"}], "pr list": [],
                                                                "pulls": []}))
        sent: list[str] = []

        async def send(client: Any, settings: Any, inp: EmitInput) -> EmitResult:
            if inp.repo == str(self.repo):
                raise OSError("no server")
            sent.append(inp.event)
            return EmitResult()
        with mock.patch.object(flow_acts, "emit", send), self.assertRaisesRegex(ApplicationError, "no server"):
            await acts.poll_events()
        self.assertEqual(sorted(sent), ["ci.branch_failed", "ci.failed"])


class WhatIsRead(unittest.TestCase):
    def test_a_long_ci_log_is_its_excerpt_naming_the_run_where_the_whole_is(self) -> None:
        cfg = config.Config(Path("."))
        cfg.logs.excerpt_lines = 3
        case = model.Case(id=1, project="p", key="k", kind="ci", summary="CI failed", opened="", updated="",
                          data={"run": "77", "url": "https://ci/77"})
        log = "\n".join(["FAIL: test_x (t.T)", *(f"n{i}" for i in range(50))])
        provider = mock.Mock(failed_log=mock.Mock(return_value=log))
        with mock.patch.object(service.ci_providers, "for_project", return_value=provider):
            said = service._log_text(EngineSettings(), Path("."), cfg, case, [])
        provider.failed_log.assert_called_once_with("77")
        self.assertEqual(said.splitlines(), ["(3 of 51 lines: the 1 that name a failure, then the last 2; whole: "
                                             "https://ci/77)", "FAIL: test_x (t.T)", "…", "n48", "n49"])


class Catalog(unittest.TestCase):
    """The factory's kinds and operations, and a project's own beside them."""

    OWN = supportsettings.parse({
        "enabled": True,
        "signal": [{"kind": "feed", "says": "The {feed} feed is stale", "raise": "feed.stale", "clear": "feed.fresh",
                    "key": ["feed"]},
                   {"kind": "mail", "says": "Mail waits", "raise": "mail.stuck"}],
        "operation": [{"id": "refetch", "says": "fetch it again", "kinds": ["feed"], "run": ["refetch", "{feed}"]},
                      {"id": "flush", "says": "send the mail", "kinds": ["mail"], "run": ["flush"], "when": "triage",
                       "mode": "ask"}]}, ".factory.toml")

    def test_each_factory_event_is_read_as_its_cause(self) -> None:
        kinds = catalog.kinds(supportsettings.SupportSettings())
        at = dt.datetime(2026, 3, 2, 13, 31, tzinfo=dt.timezone.utc)
        run = {"flow": "works", "subject": "7", "run": "r1"}
        ci = {"workflow": "CI", "branch": "main", "run": "5"}
        there = {"environment": "production", "instance": "eu"}
        for event, data, key, clears, says in (
                ("run.failed", {**run, "cause": "world"}, "run:works:7", False, "Works failed on #7"),
                ("run.stuck", run, "run:works:7", False, "Works is stuck on #7"),
                ("schedule.paused", run, "run:works:7", False, "Works is paused after repeated failures on #7"),
                ("run.succeeded", run, "run:works:7", True, None),
                ("ci.failed", ci, "ci:CI:main", False, "CI workflow CI failed on main"),
                ("ci.branch_passed", ci, "ci:CI:main", True, None),
                ("pr.conflicted", {"pr": "7"}, "pr:7", False, "Pull request #7 conflicts with the default branch"),
                ("pr.behind", {"pr": "7"}, "pr:7", False, "Pull request #7 is behind the default branch"),
                ("pr.merged", {"pr": "7"}, "pr:7", True, None),
                ("production.down", {**there, "health": "down"}, "production:production/eu", False,
                 "eu in production is down"),
                ("production.recovered", there, "production:production/eu", True, None),
                ("rollout.failed", there, "rollout:production/eu", False, "A rollout failed on eu in production"),
                ("support.reported", {"key": "bill", "title": "The bill bounced"}, "reported:bill", False,
                 "The bill bounced")):
            with self.subTest(event):
                got = read(kinds, event, data, "i", at)
                assert got is not None
                self.assertEqual((got.key, got.clears), (key, clears))
                if says:
                    self.assertEqual(got.summary, says)
        self.assertIsNone(read(kinds, "release.paused", there, "i", at))
        self.assertIsNone(read(kinds, "run.failed", {"run": "r1"}, "i", at))
        for data, world in (({"cause": "world"}, "yes"), ({"cause": "interrupted"}, "yes"), ({"cause": "change"}, ""),
                            ({"cause": "budget"}, ""), ({"cause": "contract"}, ""),
                            ({"cause": "refused"}, ""), ({"held": "spend"}, "yes")):
            with self.subTest(data):
                got = read(kinds, "run.failed", {**run, **data}, "i", at)
                assert got is not None
                self.assertEqual(got.data["world"], world)

    def test_a_projects_operation_is_for_its_own_signal_only(self) -> None:
        offered = catalog.operations(self.OWN)
        self.assertEqual([o.id for o in offered][-2:], ["refetch", "flush"])
        for kind, event, data, fit in (("feed", "feed.stale", {"feed": "fx"}, ["refetch"]), ("feed", "feed.stale", {}, []),
                                       ("mail", "mail.stuck", {}, ["flush"])):
            with self.subTest(kind, data=data):
                self.assertEqual([o.id for o in offered if applies(o, kind, event, data)], fit)

    def test_what_a_project_wants_read_is_its_flows_events_and_supports(self) -> None:
        processes = {"x": {"triggers": [{"event": "pr.opened"}]}}
        self.assertEqual(catalog.wanted(processes, supportsettings.SupportSettings()), {"pr.opened"})
        self.assertTrue({"pr.opened", "ci.failed", "production.recovered", "feed.fresh"}
                        <= catalog.wanted(processes, self.OWN))

    def test_the_stdlib_side_names_the_same_kinds_and_operations(self) -> None:
        self.assertEqual(supportsettings.OWN_KINDS, tuple(k.name for k in catalog.KINDS))
        self.assertEqual(supportsettings.OWN_OPERATIONS, tuple(o.id for o in catalog.OPERATIONS))

    def test_what_the_parse_cannot_see_is_a_problem_in_words(self) -> None:
        self.assertEqual(catalog.problems(self.OWN), [])
        wrong = supportsettings.parse({
            "signal": [{"kind": "ci", "says": "x", "raise": "x.y"}], "operations": {"dance": "off"},
            "operation": [{"id": "rerun-ci", "says": "x", "kinds": ["nothing"], "run": ["x"]}]}, ".factory.toml")
        self.assertEqual(catalog.problems(wrong), [
            "support.signal: ci is one of the factory's own kinds", "support.operation: rerun-ci is defined twice",
            "support.operation rerun-ci: nothing raises nothing", "support.operations: there is no operation dance"])


class Operations(Department):
    """Each of the factory's operations, done for real."""

    async def operate(self, id: str, kind: str, event: str, **data: str) -> Outcome:
        cfg = config.load_committed(self.repo)
        support = service.compose(self.client, self.settings, self.repo, cfg)
        operation = support.operation(id)
        assert operation is not None
        case = model.Case(1, PROJECT, "k", kind, "s", "", "", event=event, data=data, recurs="the next run")
        self.assertTrue(applies(operation, kind, event, data), "the operation fits its own event")
        return await asyncio.to_thread(support.operator.run, operation, case)

    async def test_ci_runs_again_once_and_one_going_on_is_left_to_end(self) -> None:
        def gh(status: str) -> None:
            run = {"id": 5, "name": "CI", "status": status, "conclusion": "failure" if status == "completed" else None,
                   "head_branch": "main", "head_sha": "a", "event": "push"}
            (self.base / "gh.json").write_text(json.dumps({
                "actions/runs": {"workflow_runs": [run]}, "actions/runs/5": run, "actions/runs/5/rerun": ""}))

        def reruns() -> int:
            return sum("/rerun" in " ".join(c) for c in self.called("gh"))
        for status, says, times in (("completed", "CI run 5 runs again", 1), ("in_progress", "CI run 5 is going on already", 1)):
            with self.subTest(status):
                gh(status)
                done = await self.operate("rerun-ci", "ci", "ci.failed", run="5")
                self.assertEqual(done, Outcome(True, says, "pipeline/5", "the CI run to end"))
                self.assertEqual(reruns(), times)
        gone = await self.operate("rerun-ci", "ci", "ci.failed", run="6")
        self.assertEqual((gone.done, gone.says), (False, "CI run 6 is not there any more"))

    async def test_paused_schedules_are_resumed_and_the_next_run_is_watched(self) -> None:
        self.merge({".factory/processes/broken.json": json.dumps({**BROKEN, "triggers": [{"schedule": "0 6 * * 1"}]})})
        await schedules.reconcile(self.client, self.settings)
        [sid] = await ops.flow_schedule_ids(self.client, str(self.repo), "broken")
        await ops.pause(self.client, self.settings, sid)
        done = await self.operate("resume-schedule", "run", "schedule.paused", flow="broken")
        self.assertEqual(done, Outcome(True, "resumed 1 schedule of broken", model.NEXT, "the next run"))
        self.assertFalse((await self.client.get_schedule_handle(sid).describe()).schedule.state.paused)
        self.assertFalse((await self.operate("resume-schedule", "run", "schedule.paused", flow="flaky")).done)

    async def test_a_run_held_for_a_switch_that_is_on_is_released(self) -> None:
        self.switch(False)
        async with self.worker:
            await self.current()
            wid = await ops.run_flow(self.client, self.settings, str(self.repo), "demo", "task", "T-1")
            run = await self.until(lambda: next((r for r in runlog.open_runs() if r.held == "spend"), None),
                                   "a run held for the switch")  # it took its run place first
            self.switch(True)
            done = await self.operate("release-hold", "run", "run.stuck", run=run.id, held="spend")
            self.assertEqual((done.done, done.watch), (True, f"run/{run.id}"))
            await self.client.get_workflow_handle(wid).terminate()
        runlog.finish(run.id, "stopped")
        again = await self.operate("release-hold", "run", "run.stuck", run=run.id, held="spend")
        self.assertFalse(again.done)

    async def test_a_branch_is_brought_up_to_date_by_its_own_flow(self) -> None:
        git("push", "-q", "origin", "HEAD:refs/heads/factory/x", cwd=self.repo)
        data = {"pr": "7", "branch": "factory/x"}
        did = await self.worked(self.operate("sync-branch", "pr", "pr.behind", **data))
        self.assertTrue(did.done, did.says)
        run = runlog.get(did.watch.removeprefix("run/"))
        assert run is not None
        self.assertEqual((run.process, run.data), ("support-sync", data))

    async def worked(self, what: Any) -> Any:
        """Something asked while the engine runs."""
        async with self.worker:
            await self.current()
            got = await what
            await self.until(lambda: all(r.ended for r in runlog.recent()), "every run to end")
            return got

    async def test_an_operation_set_to_off_is_never_next_and_one_that_cannot_act_spends_the_round_s_try(self) -> None:
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text() + """
[support.operations]
resume-run = "off"

[[support.signal]]
kind = "feed"
says = "The feed is stale"
raise = "feed.stale"

[[support.operation]]
id = "refetch"
says = "fetch the feed again"
kinds = ["feed"]
run = ["refetch"]
"""})
        self.recorder("refetch")
        (self.base / "refetch.exit").write_text("1")
        async with self.worker:
            await self.current()
            await self.run_flow("flaky")
            self.assertEqual((await self.support_run()).process, "support-diagnose")
            await self.until(lambda: self.case().state == model.DUE, "its diagnosis")
            self.merge({".factory.toml": (self.repo / ".factory.toml").read_text().replace(
                "enabled = true", "enabled = true\nmax_handling = 3")})
            await self.send("feed.stale")
            await self.until(lambda: self.log.get(2) and self.case(2).state == model.DUE
                             and len(self.levels(2)) == 1 and len(self.called("refetch")) == 1, "its one try")
            await self.until(self.stopped, "its run to end")
            await self.sweep()
            await self.until(lambda: model.L2 in self.levels(2), "the diagnosis after its one try")
        self.assertEqual([a.result for a in self.log.attempts(2)], [model.FAILED, model.DONE])

    async def test_an_operation_set_to_ask_is_offered_and_runs_on_a_yes(self) -> None:
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text() + """
[[support.signal]]
kind = "feed"
says = "The feed is stale"
raise = "feed.stale"

[[support.operation]]
id = "refetch"
says = "fetch the feed again"
kinds = ["feed"]
run = ["refetch"]
mode = "ask"
"""})
        self.recorder("refetch")
        async with self.worker:
            await self.current()
            await self.send("feed.stale")
            run = await self.support_run()
            [item] = ops.inbox(self.settings)
            self.assertEqual((item["case"]["options"][0]["label"], self.called("refetch")),
                             ("Approve: fetch the feed again", []))
            await self.result(await ops.answer_flow(self.client, self.settings, run.id, "ask", "approved", ticked=True))
            await self.sweep()
            await self.waits(model.VERIFY)
        self.assertEqual(len(self.called("refetch")), 1)


class Sweeps(Department):
    """What one look at a project knows, starts, ends and leaves alone."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.support = service.compose(self.client, self.settings, self.repo, config.load_committed(self.repo))

    def took(self, event: str, at: dt.datetime | None = None, **data: str) -> model.Case:
        """A signal already in the log."""
        at = at or service.now()
        got = read(catalog.KINDS, event, data, f"{event}:{data}:{at}", at)
        assert got is not None
        case, _ = self.log.take(PROJECT, got, at, self.support.policy)
        assert case is not None
        return case

    async def facts(self) -> Any:
        return await service.facts(self.client, self.settings, self.support, self.repo, service.now())

    async def started(self) -> list[Any]:
        return [w async for w in self.client.list_workflows("WorkflowType = 'FlowWorkflow'")]

    async def test_a_run_that_stands_still_is_signalled_once(self) -> None:
        self.merge({".factory/processes/asks.json": json.dumps(
            {**WORKS, "name": "Asks", "steps": [{"id": "approve", "block": "factory:approve"}]}),
            ".factory/processes/mine.json": json.dumps({**WORKS, "name": "Mine"}),
            ".factory.toml": (self.repo / ".factory.toml").read_text() + '\n[support.flows]\nrun = "mine"\n'})
        stuck, held, asks, mine = (runlog.start(PROJECT, str(self.repo), p, executor="engine")
                                   for p in ("broken", "flaky", "asks", "mine"))
        runlog.begin(stuck.id, "check")
        runlog.begin(mine.id, "check")  # support's own flow, by the project's [support.flows]: support takes none of it
        runlog.begin(asks.id, "approve")  # it waits for a person: never stuck, however long
        runlog.hold(held.id, "spend")
        sent: list[EmitInput] = []

        async def keep(client: Any, settings: Any, inp: EmitInput) -> EmitResult:
            sent.append(inp)
            return EmitResult()
        with mock.patch.object(flow_acts, "emit", keep):
            # held for a switch that is on stands still too, by the same policy (stuck_minutes, 4 h), from its hold
            for hours, told in ((0, set()), (1, set()), (5, {"broken", "flaky"})):
                with self.subTest(hours=hours):
                    sent.clear()
                    await self.sweep(dt.timedelta(hours=hours))
                    self.assertEqual({e.data["flow"] for e in sent}, told)
            ids = {e.id for e in sent}
            sent.clear()
            await self.sweep(dt.timedelta(hours=6))
        self.assertEqual(({e.id for e in sent}, {e.data.get("held", "") for e in sent}), (ids, {"", "spend"}))

    async def test_the_line_over_a_limit_is_one_case_that_clears_when_it_is_back_under(self) -> None:
        """Plan item 10: a crossing reaches the Inbox as a case, once; back under every limit, the case clears."""
        from engine.factory import limits as factory_limits

        def reading(hours: float) -> Any:
            figure = factory_limits.Figure("open_hours", "the oldest open change", "hours", hours, 10, 1, 1)
            return factory_limits.Reading(20, ("7",), "", (figure,))
        sent: list[EmitInput] = []

        async def keep(client: Any, settings: Any, inp: EmitInput) -> EmitResult:
            sent.append(inp)
            return EmitResult()
        with mock.patch.object(flow_acts, "emit", keep):
            with mock.patch.object(ops, "limits", lambda settings, project: reading(4.0)):
                await self.sweep()
            self.assertEqual(sent, [])  # under every limit, and no case: nothing to say
            with mock.patch.object(ops, "limits", lambda settings, project: reading(11.0)):
                await self.sweep()
                self.assertEqual([(e.event, e.data) for e in sent], [("support.reported", {
                    "key": "limits", "title": "The line is over a limit: the oldest open change is 11.0 h, over its "
                                              "limit of 10 h"})])
                case = self.took("support.reported", **sent[0].data)
                sent.clear()
                await self.sweep(dt.timedelta(minutes=5))
                self.assertEqual(sent, [])  # its case is open: reported once
            with mock.patch.object(ops, "limits", lambda settings, project: reading(2.0)):
                await self.sweep(dt.timedelta(minutes=10))
        self.assertEqual([(e.event, e.data) for e in sent], [("support.cleared", {"key": "limits"})])
        self.assertEqual(case.key, "reported:limits")

    async def test_a_held_lane_and_a_change_made_by_hand_put_out_of_it_are_cases(self) -> None:
        """Plan item 6: the lane held (main red, a rollout failed) asks through the Inbox, once, and clears when it goes
        on; a change made by hand that the lane put out is a case of its own until it is back or gone."""
        sent: list[EmitInput] = []
        lane = {"held": "", "since": "", "queue": [], "recent": []}

        async def keep(client: Any, settings: Any, inp: EmitInput) -> EmitResult:
            sent.append(inp)
            return EmitResult()
        with mock.patch.object(flow_acts, "emit", keep), mock.patch.object(ops, "landing", lambda s, p: lane):
            await self.sweep()
            self.assertEqual(sent, [])
            lane["held"] = "main's checks are red"
            lane["recent"] = [{"pr": 12, "state": "out", "by": "label", "reason": "conflicts with main"},
                              {"pr": 14, "state": "landed", "by": "label", "reason": "landed"}]
            await self.sweep(dt.timedelta(minutes=1))
            self.assertEqual(sorted((e.event, e.data["key"]) for e in sent),
                             [("support.reported", "landing"), ("support.reported", "landing:12")])
            for e in sent:
                self.took("support.reported", **e.data)
            sent.clear()
            await self.sweep(dt.timedelta(minutes=5))
            self.assertEqual(sent, [])  # open: reported once
            lane["held"], lane["recent"] = "", []
            await self.sweep(dt.timedelta(minutes=10))
        self.assertEqual(sorted((e.event, e.data["key"]) for e in sent),
                         [("support.cleared", "landing"), ("support.cleared", "landing:12")])

    async def test_the_support_feed_sweeps_each_project_with_support_on_or_a_question_open(self) -> None:
        kind = feeds.kinds()["support"]
        self.assertEqual(await kind.subjects(self.settings), [feeds.Subject(PROJECT, str(self.repo))])
        case = self.took("support.reported", key="bill", title="The bill bounced")
        ref = FeedRef(repo=str(self.repo), project_id=PROJECT, kind="support")
        got, _ = await kind.read(feeds.Context(self.client, self.settings, None), ref, False)  # type: ignore[arg-type]
        self.assertEqual((got.ok, got.changed, self.case(case.id).wakes), (True, 1, 1))
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text().replace("enabled = true", "")})
        self.assertEqual(await kind.subjects(self.settings), [])
        asking = runlog.start(PROJECT, str(self.repo), "support", executor="engine", event=service.DUE,
                              data={"case": str(case.id)})
        runlog.begin(asking.id, model.QUESTION)  # a question still open, with support off
        self.assertEqual(await kind.subjects(self.settings), [feeds.Subject(PROJECT, str(self.repo))])

    async def test_a_case_whose_branch_is_gone_is_closed_and_not_when_origin_cannot_be_asked(self) -> None:
        self.switch(False)
        case = self.took("pr.conflicted", pr="7", branch="factory/gone")
        (self.base / "origin.git").rename(self.base / "away")
        await self.sweep()
        self.assertEqual(self.case(case.id).state, model.DUE)
        (self.base / "away").rename(self.base / "origin.git")
        await self.sweep()
        self.assertEqual(self.case(case.id).closed_why, model.GONE)

    async def test_a_conflict_on_an_open_runs_branch_waits_and_wakes_when_that_run_fails(self) -> None:
        run = runlog.start(PROJECT, str(self.repo), "works", executor="engine")
        branch = adapters.branch_of(self.settings, run)
        git("push", "-q", "origin", f"HEAD:refs/heads/{branch}", cwd=self.repo)
        case = self.took("pr.conflicted", pr="7", branch=branch)
        self.assertEqual((await self.facts()).busy, {case.id})
        self.assertEqual((await self.sweep(), self.case().wakes), ([], 0))
        with mock.patch.object(service, "owner", side_effect=OSError("locked")):  # not known is not free
            self.assertEqual((await self.facts()).busy, {case.id})
        runlog.finish(run.id, "failed")
        self.assertEqual(await self.sweep(), ["case 1: support started to operate"])

    async def test_a_flow_that_is_not_there_stops_the_case_and_says_so(self) -> None:
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text()
                    + '\n[support.flows]\nreported = "nowhere"\n'})
        self.took("support.reported", key="bill", title="The bill bounced")
        [said] = await self.sweep()
        self.assertEqual(said, "case 1: stopped, this project has no flow nowhere that support can start")
        self.assertEqual((self.case().stopped, len(self.called(self.notifier))),
                         ("this project has no flow nowhere that support can start", 1))

    async def test_a_start_the_flow_refuses_stops_the_case_and_says_so_once(self) -> None:
        self.took("support.reported", key="bill", title="The bill bounced")
        async with self.worker:
            await self.current()
            with mock.patch.object(flow_acts.factory_starts, "check", return_value="a start check refused it"):
                [said] = await self.sweep()
        why = "support-diagnose could not start: a start check refused it"
        self.assertEqual(said, f"case 1: stopped, {why}")
        self.assertEqual((self.case().stopped, len(self.called(self.notifier))), (why, 1))
        self.assertEqual(await self.sweep(), [])  # stopped: it is not woken again

    async def test_a_question_whose_run_is_still_open_is_being_handled_on_the_board(self) -> None:
        case = self.took("support.reported", key="bill", title="The bill bounced")
        run = runlog.start(PROJECT, str(self.repo), "support", executor="engine")
        self.log.move(case.id, lambda c: dataclasses.replace(c, state=model.WAITING, waiting_on=model.PERSON,
                                                             run=run.id, since=stamp(service.now())))
        [line] = service.board(self.settings, self.repo, frozenset()).lines or ()
        self.assertEqual(line.state(service.when), "being handled")  # answered, its next step not yet open
        runlog.finish(run.id, "ok")
        [line] = service.board(self.settings, self.repo, frozenset()).lines or ()
        self.assertEqual(line.state(service.when), "its question ended with no answer; asked again")

    async def test_a_board_that_cannot_be_read_says_its_cases_are_not_known(self) -> None:
        self.took("support.reported", key="bill", title="The bill bounced")
        with mock.patch.object(service.config, "load_committed", side_effect=ValueError("no such table")):
            broken = service.board(self.settings, self.repo, frozenset())
        with mock.patch.object(service, "case_log", side_effect=sqlite3.OperationalError("database is locked")):
            locked = service.board(self.settings, self.repo, frozenset())
        self.assertEqual((broken.lines, broken.problems, broken.shown), (None, ("no such table",), True))
        self.assertEqual((locked.lines, locked.problems), (None, ("its case log could not be read: database is locked",)))
        self.assertIsNone(service.as_data(locked)["cases"])

    async def test_with_support_off_an_open_case_stays_as_it_is(self) -> None:
        self.took("support.reported", key="bill", title="The bill bounced")
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text().replace("enabled = true",
                                                                                      "enabled = false")})
        board = service.board(self.settings, self.repo, frozenset())
        [line] = board.lines or ()
        self.assertEqual((board.enabled, board.shown, line.state(service.when)), (False, True, service.OFF_WORDS))

    async def test_a_support_run_nothing_runs_any_more_frees_its_case(self) -> None:
        case = self.took("support.reported", key="bill", title="The bill bounced")
        run = runlog.start(PROJECT, str(self.repo), "support", executor="engine", workflow="flow/local/demo/support/gone")
        self.log.move(case.id, lambda c: model.claimed(c, run.id, service.now()))
        self.assertEqual((await self.facts()).ended, {(case.id, run.id)})
        with mock.patch.object(service, "_alive", mock.AsyncMock(return_value=None)):  # Temporal could not be asked
            self.assertEqual((await self.facts()).ended, frozenset())
        await self.sweep()
        self.assertEqual((self.case().run, self.levels()), (run.id, [model.CRASH]))

    async def test_what_a_mend_watches_ends_with_its_run_its_pipeline_or_the_next_one(self) -> None:
        run = runlog.start(PROJECT, str(self.repo), "works", executor="engine")
        pipe = {"id": 5, "name": "CI", "status": "in_progress", "conclusion": None, "head_branch": "main", "head_sha": "a",
                "event": "push", "created_at": stamp(service.now() + dt.timedelta(minutes=1))}
        (self.base / "gh.json").write_text(json.dumps({"actions/runs": {"workflow_runs": [pipe]}, "actions/runs/5": pipe}))
        for watch, event, data in ((f"run/{run.id}", "support.reported", {"key": "a", "title": "a"}),
                                   ("pipeline/5", "support.reported", {"key": "b", "title": "b"}),
                                   (model.NEXT, "run.failed", {"flow": "works"}),
                                   (model.NEXT, "ci.failed", {"workflow": "CI", "branch": "main"})):
            case, at = self.took(event, **data), service.now() - dt.timedelta(minutes=1)
            self.log.move(case.id, lambda c: model.claimed(c, "r", at))
            self.log.move(case.id, lambda c, w=watch: model.waits(c, "r", model.VERIFY, at, self.support.policy, w, "it"))
        self.assertEqual((await self.facts()).ended, frozenset())
        runlog.finish(run.id, "failed")
        done = {**pipe, "status": "completed", "conclusion": "success"}
        (self.base / "gh.json").write_text(json.dumps({"actions/runs": {"workflow_runs": [done]}, "actions/runs/5": done}))
        self.assertEqual((await self.facts()).ended,
                         {(1, f"run/{run.id}"), (2, "pipeline/5"), (3, model.NEXT), (4, model.NEXT)})

    async def test_a_question_stays_open_however_long_and_ends_once_its_case_closed_also_with_support_off(self) -> None:
        async with self.worker:
            await self.current()
            run = await self.asked()
            self.merge({".factory.toml": (self.repo / ".factory.toml").read_text().replace("enabled = true", "")})
            self.assertEqual(await self.sweep(dt.timedelta(days=365)), [])  # no time ends it
            self.assertIsNone(runlog.get(run.id).ended)
            self.support.close(1, "not needed", service.now())
            self.assertEqual(await self.sweep(), ["case 1: its question ended with no answer"])
            await self.until(lambda: (r := runlog.get(run.id)) and r.ended, "the question to end")

    async def test_a_wake_whose_run_never_started_or_ended_frees_its_place_by_temporal_status(self) -> None:
        case = self.took("support.reported", key="a", title="a")
        self.log.move(case.id, lambda c: model.woken(c, service.now()))
        self.assertEqual((await self.facts()).starting, frozenset())  # Temporal has no run under its wake's key


class Adapters(unittest.TestCase):
    """What the engine's adapters share: a project with a command, a tracker and a run."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = flow_engine.make_flow_repo(self.base)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                           "FACTORY_RUNS_DB": str(self.base / "runs.db")})
        env.start()
        self.addCleanup(env.stop)
        super().setUp()


class TheEnginesOperator(Adapters, OperatorCases):
    def make(self) -> Any:
        cfg = dataclasses.replace(config.load(self.repo), support=supportsettings.parse({"operation": [
            {"id": "say", "says": "say it", "kinds": ["lamp"], "run": ["echo", "{lamp}"]},
            {"id": "fail", "says": "fail", "kinds": ["lamp"], "run": ["false"]}]}, "x"))
        settings = EngineSettings(repos=(str(self.repo),))
        return adapters.EngineOperator(mock.Mock(), settings, cfg, self.repo, loop=mock.Mock())

    def about(self, id: str, kind: str, **data: str) -> tuple[Operation, model.Case]:
        return Operation(id, id, (kind,)), model.Case(1, PROJECT, "k", kind, "s", "", "", data=data)

    def can(self) -> tuple[Operation, model.Case]:
        return self.about("say", "lamp", lamp="a")

    def cannot(self) -> dict[str, tuple[Operation, model.Case]]:
        return {"a command that fails": self.about("fail", "lamp"), "no usable value": self.about("say", "lamp", lamp="-x"),
                "a run not on record": self.about("resume-run", "run", run="gone"),
                "a run that is not held": self.about("release-hold", "run", run="gone"),
                "a branch that is a person's": self.about("sync-branch", "pr", pr="7", branch="someone/work"),
                "data that is missing": self.about("rerun-ci", "ci")}


class AProjectsCommand(Adapters):
    def test_it_runs_in_the_default_branchs_tree_not_the_served_checkout(self) -> None:
        cfg = dataclasses.replace(config.load(self.repo), support=supportsettings.parse({"operation": [
            {"id": "here", "says": "look", "kinds": ["lamp"], "run": ["test", "-e", "only-here"]},
            {"id": "committed", "says": "look", "kinds": ["lamp"], "run": ["test", "-e", ".factory.toml"]}]}, "x"))
        (self.repo / "only-here").write_text("a person's edit, never committed")
        operator = adapters.EngineOperator(mock.Mock(), EngineSettings(repos=(str(self.repo),)), cfg, self.repo,
                                           loop=mock.Mock())
        case = model.Case(1, PROJECT, "k", "lamp", "s", "", "")
        self.assertFalse(operator.run(Operation("here", "look", ("lamp",)), case).done)
        self.assertTrue(operator.run(Operation("committed", "look", ("lamp",)), case).done)
        trees = adapters.git(self.repo, "worktree", "list", "--porcelain").stdout.count("worktree ")
        self.assertEqual(trees, 1)  # the tree it ran in is gone


class TheEnginesTickets(Adapters, TicketCases):
    def setUp(self) -> None:
        super().setUp()
        (self.base / "tracker.py").write_text(COMMANDS_SCRIPT)
        (self.repo / ".factory/tasks.toml").write_text(
            '[tracker]\nkind = "commands"\n\n[tracker.commands]\n' + "\n".join(
                f'{op} = {json.dumps(f"{sys.executable} {self.base}/tracker.py {op} {self.base}/tracker.json")}'
                for op in ("tasks", "get", "create", "update", "changes", "buckets", "setup")) +
            '\n\n[[kinds]]\nid = "bug"\ndepartment = "engineering"\n')
        git("add", "-A", cwd=self.repo)
        git("commit", "-q", "-m", "tasks", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        self.run_id = runlog.start(PROJECT, str(self.repo), "support", executor="engine").id

    def make(self) -> Any:
        return adapters.TrackerTickets(PROJECT, self.repo, {"FACTORY_RUN": self.run_id})

    def settle(self, key: str, status: str) -> None:
        store = tasks_store.TaskStore()
        task = store.get(PROJECT, key)
        assert task is not None
        store.apply(PROJECT, "Stand-in", [dataclasses.replace(task, status=status, updated="2027-01-01T00:00:00Z")])


class TheEnginesNotifier(unittest.TestCase, NotifierCases):
    def make(self, delivers: bool) -> Any:
        patch = mock.patch.dict(hostos.NOTIFIERS, {hostos.PLATFORM: lambda title, message: [
            "true" if delivers else "false", title, message]})
        patch.start()
        self.addCleanup(patch.stop)
        return adapters.DesktopNotifier()


class Signal(unittest.IsolatedAsyncioTestCase):
    """SupportSignal alone, on stand-in activities and a clock that jumps."""

    async def run_signal(self, take: Exception | None = None, sweep: Exception | None = None,
                         cancel: bool = False, said: tuple[str, ...] = ("opened",),
                         build_after: float = 0.0, busy_for: float = 0.0) -> tuple[Any, list[str]]:
        """`said`: what each take answers in turn (the last repeats). `build_after`: seconds of the clock after which
        a new build is made current and the waiting signal told (engine/behind.py), each time it waits. `busy_for`:
        seconds of the clock from the first take during which every take fails as passing trouble (a busy log)."""
        called: list[str] = []
        sweeping, released = asyncio.Event(), asyncio.Event()

        @activity.defn(name="support_take")
        async def support_take(inp: SignalInput) -> str:
            called.append("take")
            if take:
                raise take
            info = activity.info()
            if (info.current_attempt_scheduled_time - info.scheduled_time).total_seconds() < busy_for:
                raise OSError("database is locked")
            return said[min(called.count("take"), len(said)) - 1]

        @activity.defn(name="support_sweep")
        async def support_sweep(inp: SweepInput) -> list[str]:
            called.append("sweep")
            sweeping.set()
            if cancel:
                await released.wait()
            if sweep:
                raise sweep
            return []
        given = SignalInput(repo="/r", project=PROJECT, event="e", id="i", at="2026-03-02T13:31:00+00:00")
        async with await time_skipping_env(search_attributes=attributes.KEYS) as env:
            async with make_test_worker(env.client, task_queue="t", workflows=[SupportSignal],
                                        activities=[support_take, support_sweep],
                                        interceptors=[Liveness.of(EngineSettings())]):
                handle = await env.client.start_workflow(SupportSignal.run, given, id="s", task_queue="t")
                if build_after:
                    for _ in range(said.count(BEHIND)):
                        await env.sleep(build_after)
                        self.takes_before_told = called.count("take")
                        await env.client.get_workflow_handle("s").signal(behind.SIGNAL)
                if cancel:
                    await sweeping.wait()
                    await handle.cancel()
                try:
                    return await handle.result(), called
                except WorkflowFailureError as e:
                    return e.cause, called
                finally:
                    released.set()  # the cancelled sweep ends, so the worker can stop

    async def test_a_wrong_config_fails_at_once_and_a_failed_sweep_does_not(self) -> None:
        got, called = await self.run_signal(take=ApplicationError("no such kind", non_retryable=True))
        self.assertIsInstance(got, ActivityError)
        self.assertEqual(called, ["take"])
        got, called = await self.run_signal(sweep=OSError("no origin"))
        self.assertEqual((got, called), ("opened", ["take", "sweep"]))  # one try: the next tick sweeps again

    async def test_a_signal_sent_once_is_never_given_up_on_a_log_busy_for_long(self) -> None:
        day = dt.timedelta(days=1).total_seconds()  # no time of its own ends the tries: the take lands once it can
        got, called = await self.run_signal(busy_for=day)
        self.assertEqual(got, "opened")
        self.assertGreater(called.count("take"), 1)

    async def test_a_cancelled_one_is_cancelled(self) -> None:
        got, _ = await self.run_signal(cancel=True)
        self.assertIsInstance(got, CancelledError)

    async def test_a_repo_ahead_of_the_build_waits_with_no_timer_and_is_written_on_the_build_it_is_told_of(self) -> None:
        week = dt.timedelta(days=7).total_seconds()  # no time ends the wait, nor reads again: only the new build
        got, called = await self.run_signal(said=(BEHIND, BEHIND, "opened"), build_after=week)
        self.assertEqual((got, called), ("opened", ["take", "take", "take", "sweep"]))
        self.assertEqual(self.takes_before_told, 2)  # a week went by on the second wait with no take


class Preparation(SupportTest):
    """A run whose worktree could not be prepared ends failed, and is prepared again when it is resumed."""

    async def test_a_refused_preparation_ends_the_run_failed_with_why(self) -> None:
        self.merge({".factory.toml": '\n[worktree]\nsetup = ["false"]\n'}, append=True)
        with mock.patch.object(steps, "FINAL", {runner._SETUP_FAILED}):  # what a retry cannot change
            async with self.worker:
                await self.current()
                done = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "works"))
        run = runlog.get(done["run_id"])
        assert run is not None
        self.assertEqual((done["state"], run.result, bool(run.ended)), ("failed", "failed", True))
        self.assertIn("worktree setup failed", runlog.why(run))

    async def test_a_preparation_that_keeps_failing_ends_the_run_failed_and_a_resume_prepares_it_again(self) -> None:
        self.merge({".factory.toml": f'\n[worktree]\nsetup = ["test -f {self.base}/tool && touch built"]\n'}, append=True)
        async with self.worker:
            await self.current()
            done = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "works"))
            run = runlog.get(done["run_id"])
            assert run is not None
            self.assertEqual((done["state"], run.result, run.steps), ("failed", "failed", []))
            self.assertIn("worktree setup failed", runlog.why(run))
            (self.base / "tool").write_text("")  # the world is put right
            await ops.resume_run(self.client, self.settings, run.id)
            again = await self.result(f"flow/local/demo/works/{run.id}/resume-0")
        run = runlog.get(run.id)
        assert run is not None
        self.assertEqual((again["state"], [(s.step, s.result) for s in run.steps]), ("ok", [("check", "ok")]))

    async def test_a_flow_starts_its_worktree_at_the_branch_it_is_given(self) -> None:
        self.merge({".factory/processes/on-branch.json": json.dumps(ON_BRANCH)})
        git("checkout", "-q", "-b", "factory/work", cwd=self.repo)
        (self.repo / "built").write_text("x")
        git("add", "-f", "built", cwd=self.repo)  # what the project's gate looks for is only on this branch
        git("commit", "-q", "-m", "work", cwd=self.repo)
        git("rm", "-q", ".factory.toml", cwd=self.repo)
        git("commit", "-q", "-m", "no config", cwd=self.repo)
        git("push", "-q", "origin", "HEAD~1:refs/heads/factory/work", "HEAD:refs/heads/factory/bare", cwd=self.repo)
        git("checkout", "-q", "main", cwd=self.repo)
        async with self.worker:
            await self.current()
            start = partial(ops.run_flow, self.client, self.settings, str(self.repo), "on-branch")
            done = await self.result(await start(data={"branch": "factory/work"}))
            bare = await self.result(await start(data={"branch": "factory/bare"}))
            with self.assertRaisesRegex(ops.OpError, "starts at the branch in `branch`, and it was given none"):
                await start()
        self.assertEqual(done["state"], "ok")
        self.assertEqual((bare["state"], "not opted in" in bare["summary"]), ("failed", True))


class Poll(SupportTest):
    """GitHub's events reach what wants them, also when a send fails on the way."""

    async def test_an_event_that_could_not_be_sent_is_read_and_sent_again(self) -> None:
        merged = {"number": 7, "state": "closed", "head": {"ref": "f/x"}, "title": "x", "html_url": "u",
                  "merged_at": "now"}  # as the REST list of pull requests gives it
        self.stand_in("gh", flow_engine.FAKE_GH)
        state = self.base / "gh.json"
        acts = FlowActivities(self.client, self.settings)
        with mock.patch.dict(os.environ, {"FAKE_GH_STATE": str(state)}):
            state.write_text(json.dumps({"api -X": [merged]}))
            self.assertEqual((await acts.poll_events()).started, [])  # the first read takes stock
            state.write_text(json.dumps({"api -X": [merged, {**merged, "number": 8}]}))
            async with self.worker:
                await self.current()
                with mock.patch.object(flow_acts, "start_flow", side_effect=OSError("no server")):
                    with self.assertRaises(Exception):
                        await acts.poll_events()
                [started] = (await acts.poll_events()).started
                self.assertIsNotNone(runlog.get((await self.result(started))["run_id"]))
                self.assertEqual((await acts.poll_events()).started, [])


class Faces(Department):
    """What a person asks and says from the CLI and the API, in the same words."""

    async def cli(self, *args: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.chdir(self.repo):
            self.assertEqual(await support_cli.cmd_support(self.client, self.settings,
                                                           parser().parse_args(["support", *args])), 0)
        return out.getvalue()

    async def api(self, entry: api.Read | api.Action, preview: bool = False, **fields: str) -> Any:
        loop = asyncio.get_running_loop()
        ctx = api.Ctx(self.settings, "test", lambda op: asyncio.run_coroutine_threadsafe(op(self.client), loop).result())
        return await asyncio.to_thread(api.run, entry, ctx, {"project": PROJECT, **fields}, preview)

    async def test_a_run_support_handles_is_marked_by_its_case_never_as_waiting_for_you(self) -> None:
        """Its wait is the case's (flow.waiting `handled`): every mark of it names the case, as the inbox leaves its
        question to the case; no face says the person is waited on."""
        from engine import cli as engine_cli
        from engine.desk import pages
        from engine.readings import Reading

        self.switch(False)  # the case opens and stays: support starts nothing
        async with self.worker:
            await self.current()
            flaky = (await self.run_flow("flaky"))["run_id"]
            await self.until(lambda: self.log.get(1), "the case")
            [now] = ops.open_flow_runs(self.settings, PROJECT)
            line = engine_cli.run_line(runlog.get(flaky), ops.waits(self.settings))
            html = pages.flow_runs_now_html(PROJECT, Reading(ops.open_flow_runs(self.settings, PROJECT)))
        self.assertEqual((now.id, now.waits_for_you, now.support_case), (flaky, False, 1))
        for said in (line, html):
            self.assertIn("Support case 1", said)
            self.assertNotIn("Waits for you", said)

    async def test_a_case_is_reported_listed_shown_and_closed(self) -> None:
        self.switch(False)
        self.assertEqual(await self.cli("list"), "No open support cases.\n")
        close = api.ACTIONS["support-close"]
        async with self.worker:
            await self.current()
            self.assertEqual(await self.cli("report", "--key", "bill", "--title", "The bill bounced"),
                             "reported: The bill bounced\n")
            await self.until(lambda: self.log.get(1), "the case")
            listed, shown = await self.cli("list"), await self.cli("show", "1")
            said = await self.api(api.READS["support"])
            [case] = said["cases"]
            self.assertEqual((case["summary"], case["state"], case["tried"], case["count"]),
                             ("The bill bounced", "waits: the spend switch is off", "nothing yet", 1))
            for words in (case["summary"], case["state"], case["tried"], "seen 1 time, since"):
                self.assertIn(words, listed)
            self.assertIn("The bill bounced", shown)
            self.assertEqual(json.loads(await self.cli("list", "--json")), [said])
            with self.assertRaisesRegex(api.Refused, "reason"):
                await self.api(close, case="1")
            self.assertEqual((await self.api(close, preview=True, case="1", reason="paid"))["flow"], "support-close")
            self.assertNotEqual(self.case().state, model.CLOSED)  # a preview changes nothing
            await self.api(close, case="1", reason="paid by hand")
            self.assertIn("paid by hand", (await self.closed()).closed_why)
            self.assertEqual(await self.cli("list"), "No open support cases.\n")
            self.assertIn("closed: ", await self.cli("list", "--all"))
            [run] = runlog.runs(PROJECT, "support-close")
            await self.until(lambda: runlog.get(run.id).ended, "its run to end")  # type: ignore[union-attr]
            await self.cli("report", "--key", "rent", "--title", "The rent is late")
            await self.until(lambda: self.log.get(2), "the second case")
            self.assertIn("started: ", await self.cli("close", "2", "--reason", "paid too"))
            await self.closed(2)

    async def test_each_operation_is_listed_with_how_it_is_set(self) -> None:
        self.merge({".factory.toml": (self.repo / ".factory.toml").read_text()
                    + '\n[support.operations]\nresume-run = "ask"\nrerun-ci = "off"\n'})
        said = {o["id"]: o for o in (await self.api(api.READS["support"]))["operations"]}
        self.assertEqual([said[o]["mode_says"] for o in ("resume-run", "rerun-ci", "sync-branch")],
                         ["asks you first", "off", "automatic"])
        listed = await self.cli("operations")
        for o in said.values():
            self.assertIn(f"{o['id']}: {o['says']} ({', '.join(o['kinds'])}): {o['mode_says']}", listed)
        self.assertEqual({o["id"]: o for o in json.loads(await self.cli("operations", "--json"))[0]["operations"]}, said)


class WatchClears(Department):
    """Production's changes, from what the watch sees to the case."""

    async def test_a_second_fall_reaches_the_case_and_starts_its_flow_like_the_first(self) -> None:
        from tests import test_production_flows as production_flows  # it reaches test_desk.py, which imports this file

        self.merge({".factory/processes/guard.json": json.dumps({**WORKS, "name": "Guard",
                                                                 "triggers": [{"event": "production.down"}]})})
        self.switch(False)
        seen: dict[str, Any] = {}
        states: list[str] = []
        started: list[str] = []  # the flows each event started, as Temporal names them
        async with self.worker:
            await self.current()
            for i, health in enumerate(("healthy", "down", "down", "healthy", "healthy", "down", "down")):
                events, seen = watch.changes([production_flows.view("production/eu", health, "")], seen,
                                             production_flows.minutes(i), production_flows.KEPT)
                for ev in events:
                    started += (await flow_acts.emit(self.client, self.settings, EmitInput(
                        event=ev["event"], repo=str(self.repo), data=ev["data"], id=ev["id"], at=ev["at"],
                        listeners=ev.get("flows", True)))).started
                    want = model.CLOSED if ev["event"] == "production.recovered" else model.DUE
                    await self.until(lambda want=want, n=len(states): (c := self.log.get(1)) and c.state == want
                                     and c.count == 1 + (n == 2), f"the case after {ev['event']}")
                    states.append(ev["event"])
            for workflow_id in started:  # each one's close (its record is written before it): not a look that
                # finds no run because its first step has not recorded it yet
                await asyncio.wait_for(self.client.get_workflow_handle(workflow_id).result(),
                                       self.settings.heartbeat_timeout_seconds)
            await self.until(lambda: all(r.ended for r in runlog.recent()), "every run to end")
        self.assertEqual(states, ["production.down", "production.recovered", "production.down"])
        self.assertEqual(len(runlog.runs(PROJECT, "guard")), 2)  # a change of state, each: no timer keeps one quiet


class OpenRuns(unittest.IsolatedAsyncioTestCase):
    async def test_a_run_begun_before_support_goes_on_under_this_code(self) -> None:
        kept = json.loads((Path(__file__).parent / "histories" / "flow-417.json").read_text())
        history = WorkflowHistory.from_json(kept["workflow_id"], {"events": kept["events"]})
        replayer = Replayer(workflows=[FlowWorkflow], data_converter=data_converter(),
                            workflow_runner=build_workflow_runner(PASSTHROUGH),
                            # as the worker runs it: its activities' times are the one rule's now, not the history's
                            interceptors=[Liveness.of(EngineSettings())])
        got = await replayer.replay_workflow(history, raise_on_replay_failure=False)
        self.assertIsNone(got.replay_failure)


class Environment(unittest.TestCase):
    def test_a_runs_environment_names_the_engine_it_belongs_to(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = flow_engine.make_flow_repo(Path(tmp).resolve())
            paths = RunPaths(worktree=f"{tmp}/w", branch="b", log=f"{tmp}/l", report=f"{tmp}/r")
            env = steps.run_env(config.load(repo), paths, "run-1")
            self.assertEqual(env["FACTORY_ENGINE_PYTHON"], sys.executable)
            run = runlog.Run("r", "local/demo", str(repo), "works", "project", "", "", "", "engine", "", "")
            self.assertEqual(flow.step_env(run, "check", "run", 1)["FACTORY_ENGINE_PYTHON"], sys.executable)


if __name__ == "__main__":
    unittest.main()
