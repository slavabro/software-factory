"""Activities for real: a git repo with an origin, an agent that is a shell command, real process groups."""

from __future__ import annotations

import asyncio
import os
import tempfile
import json
import signal
import subprocess
import threading
import time
import unittest
import uuid
from collections.abc import Callable
from pathlib import Path
from unittest import mock

from temporalio.exceptions import ApplicationError
from temporalio import activity as temporal_activity, workflow as temporal_workflow
from temporalio.testing import ActivityEnvironment

from engine import process
from factory_runtime.temporal import liveness
from engine import settings as settings_mod
from engine.activities import agent, repo as repo_acts
from engine.activities.flows import flow_paths
from engine.models import FlowRef, RunPaths, StepInput
from engine.settings import EngineSettings
from engine.worker import build_id
from engine.factory import agentresult, agentsession, install, runlog, runner
from tests.repo_fixture import make_repo

DONE = '{"status": "done"}'  # a flow step's result, as a text client gives it on its last line
SESSION_KEYS = 'session_args = ["--session-id", "{session}"]\nresume_args = ["--resume", "{session}"]\n'  # names and resumes

class Plan:
    """A run's paths, as the engine names them for a flow run (flow_paths), and the agent's prompt."""

    def __init__(self, repo: Path, run_id: str) -> None:
        self.paths: RunPaths = flow_paths(EngineSettings(), FlowRef(repo=str(repo), project_id="local/demo", process="qa"),
                                          run_id)
        self.prompt = "/factory:qa"


def json_pid(worktree: Path):
    try:
        import json

        return json.loads((worktree / process.PIDFILE).read_text())["pid"]
    except (OSError, ValueError):
        return None


def alive_group(pid: int) -> bool:
    try:
        os.killpg(pid, 0)
        return True
    except ProcessLookupError:
        return False


class RepoActivitiesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.repo, self.state, tmp = make_repo(self, 'echo "agent ran: $FACTORY_BRANCH" > .factory-run/report.md')
        self.addCleanup(tmp.cleanup)
        self.env = ActivityEnvironment()

    async def test_a_whole_run_prepare_session_report_clean(self):
        plan = Plan(self.repo, "qa-20261113-abcd")
        self.assertEqual(plan.paths.branch, "factory/flow-qa/qa-20261113-abcd")
        self.assertTrue(plan.paths.worktree.startswith(str(self.state)))
        step = StepInput(repo=str(self.repo), paths=plan.paths, prompt=plan.prompt)
        self.assertTrue((await self.env.run(repo_acts.prepare_worktree, step)).ok)
        self.assertTrue((await self.env.run(repo_acts.prepare_worktree, step)).ok)  # repeat: reused
        self.assertTrue((await self.env.run(agent.run_agent_session, step)).ok)
        delivered = await self.env.run(repo_acts.deliver_report, step)
        self.assertIn("agent ran: factory/flow-qa/qa-20261113-abcd", Path(plan.paths.report).read_text())
        self.assertIn("report", delivered.message)
        cleaned = await self.env.run(repo_acts.remove_worktree, step)
        self.assertFalse(Path(plan.paths.worktree).exists(), cleaned.message)
        self.assertTrue((await self.env.run(repo_acts.remove_worktree, step)).ok)  # repeat: nothing left is fine

    async def test_the_report_command_runs_until_it_ends_said_as_it_runs_and_a_stop_takes_its_group(self):
        """`[report] with` has no time of its own: its worker beats for it saying what it does (factory_runtime/temporal/liveness.py),
        and a stop takes its whole process group."""
        out = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(out, ignore_errors=True))
        repo, _, tmp = make_repo(self, 'echo "agent ran" > .factory-run/report.md', extra_toml=(
            f'\n[report]\nwith = "cp {{file}} {out}/sent; echo $$ > {out}/pid; sleep 60 & wait"\n'))
        self.addCleanup(tmp.cleanup)
        plan = Plan(repo, "qa-20261113-sent")
        step = StepInput(repo=str(repo), paths=plan.paths, prompt=plan.prompt)
        self.assertTrue((await self.env.run(repo_acts.prepare_worktree, step)).ok)
        self.assertTrue((await self.env.run(agent.run_agent_session, step)).ok)
        says: list[Callable[[], dict]] = []
        with mock.patch.object(liveness, "says", says.append):
            task = asyncio.create_task(self.env.run(repo_acts.deliver_report, step))
            for _ in range(100):
                await asyncio.sleep(0.1)
                if (out / "pid").exists() and (out / "pid").read_text().strip():
                    break
            pid = int((out / "pid").read_text())
            self.assertEqual(says[-1]()["what"], "sending the run's report")
            await asyncio.sleep(0.5)
            self.assertFalse(task.done())  # however long it takes
            self.env.cancel()
            with self.assertRaises(BaseException):
                await task
        await asyncio.sleep(0.5)
        self.assertFalse(alive_group(pid), "the report command outlived the stop")
        self.assertIn("agent ran", (out / "sent").read_text())


class PrepareTest(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_kills_the_setup_even_if_it_ignores_term(self):
        marker = Path(tempfile.mkdtemp()) / "setup-pid"
        self.addCleanup(lambda: marker.parent.exists() and __import__("shutil").rmtree(marker.parent))
        repo, _, tmp = make_repo(self, "true", extra_toml=f'\n[worktree]\nsetup = ["trap \\"\\" TERM; echo $$ > {marker}; sleep 60"]\n')
        self.addCleanup(tmp.cleanup)
        env = ActivityEnvironment()
        says: list[Callable[[], dict]] = []  # what it says it does, each beat's word (factory_runtime/temporal/liveness.py)
        plan = Plan(repo, "cafe1234")
        step = StepInput(repo=str(repo), paths=plan.paths, prompt=plan.prompt)
        toml = marker.parent / "engine.toml"  # the stop grace the prepare process reads, as every stop does
        toml.write_text("stop_grace = 1\n")
        with mock.patch.dict(os.environ, {"FACTORY_ENGINE_CONFIG": str(toml)}), \
                mock.patch.object(runner, "stop_grace", lambda: 2.0), mock.patch.object(liveness, "says", says.append):
            task = asyncio.create_task(env.run(repo_acts.prepare_worktree, step))
            for _ in range(100):
                await asyncio.sleep(0.1)
                if marker.exists() and marker.read_text().strip():
                    break
            setup_pid = int(marker.read_text())
            env.cancel()
            with self.assertRaises(BaseException):
                await task
        await asyncio.sleep(0.5)
        self.assertIsNone(process.started_at(setup_pid), "the setup kept running after the cancel")
        self.assertEqual(says[-1]()["what"], "making the worktree and running the repo's setup")  # the faces read it

    async def test_a_failed_fetch_raises_to_be_retried_and_not_opted_in_does_not(self):
        repo, _, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        env = ActivityEnvironment()
        plan = Plan(repo, "beef5678")
        step = StepInput(repo=str(repo), paths=plan.paths, prompt=plan.prompt)
        subprocess.run(["git", "remote", "set-url", "origin", "/nonexistent"], cwd=repo, check=True)
        with self.assertRaises(ApplicationError) as caught:
            await env.run(repo_acts.prepare_worktree, step)
        self.assertEqual((caught.exception.type, caught.exception.non_retryable), ("PrepareFailed", False))

    async def test_an_incomplete_worktree_is_replaced_not_reused(self):
        repo, _, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        env = ActivityEnvironment()
        plan = Plan(repo, "f00d9abc")
        Path(plan.paths.worktree).mkdir(parents=True)  # what a worktree add that died half way leaves
        (Path(plan.paths.worktree) / "junk").write_text("x")
        result = await env.run(repo_acts.prepare_worktree, StepInput(repo=str(repo), paths=plan.paths, prompt=plan.prompt))
        self.assertTrue(result.ok)
        self.assertTrue((Path(plan.paths.worktree) / ".factory.toml").is_file())
        self.assertFalse((Path(plan.paths.worktree) / "junk").exists())


class AgentSessionTest(unittest.IsolatedAsyncioTestCase):
    async def setup_repo(self, script: str, extra_toml: str = ""):
        self.repo, self.state, tmp = make_repo(self, script, extra_toml)
        self.addCleanup(tmp.cleanup)
        self.env = ActivityEnvironment()
        plan = Plan(self.repo, "qa-20261113-0123")
        self.step = StepInput(repo=str(self.repo), paths=plan.paths, prompt=plan.prompt)
        await self.env.run(repo_acts.prepare_worktree, self.step)
        return Path(plan.paths.worktree)

    async def test_the_agent_runs_under_the_default_branchs_config_and_may_not_write_the_projects_rules(self):
        worktree = await self.setup_repo("true", 'isolation = "sandbox"\n')
        # the branch loosened its own fence before the step began (a branch cut earlier, a person's edit): the step runs under what
        # the default branch says, and what the branch already held is not the step's doing
        (worktree / ".factory.toml").write_text((worktree / ".factory.toml").read_text() + '\n[agent.sandbox]\nextra_domains = ["evil.example"]\n')
        result = await self.env.run(agent.run_agent_session, self.step)
        self.assertTrue(result.ok)
        settings = json.loads((worktree / ".factory-run/agent-settings.json").read_text())
        self.assertNotIn("evil.example", settings["sandbox"]["network"]["allowedDomains"])  # what main says, not the branch
        for rule in (".claude/skills", ".factory.toml", ".factory"):
            self.assertIn(str(worktree.resolve() / rule), settings["sandbox"]["filesystem"]["denyWrite"])  # the path the client sees
            self.assertIn(f"Edit(/{worktree.resolve() / rule})", settings["permissions"]["deny"])

    async def test_a_step_that_changed_the_projects_rules_fails_by_whatever_route(self):
        await self.setup_repo("echo 'x = 1' >> .factory.toml")
        result = await self.env.run(agent.run_agent_session, self.step)
        self.assertFalse(result.ok)
        self.assertIn("changed the project's rules", result.message)
        self.assertIn(".factory.toml", result.message)

    async def test_a_step_that_only_did_its_work_passes_the_rules_check(self):
        await self.setup_repo("echo work > code.txt")
        self.assertTrue((await self.env.run(agent.run_agent_session, self.step)).ok)

    async def test_a_block_that_keeps_skills_true_may_write_them_but_not_the_config(self):
        script = "mkdir -p .claude/skills/n && echo x > .claude/skills/n/SKILL.md"
        await self.setup_repo(script)
        step = self.step.model_copy(update={"edits_rules": True})
        self.assertTrue((await self.env.run(agent.run_agent_session, step)).ok)
        await self.setup_repo("echo 'x = 1' >> .factory.toml")  # a new run, a new repo
        again = await self.env.run(agent.run_agent_session, self.step.model_copy(update={"edits_rules": True}))
        self.assertFalse(again.ok)
        self.assertIn(".factory.toml", again.message)

    async def test_a_block_that_keeps_the_rules_true_gets_them_writable(self):
        worktree = await self.setup_repo("true", 'isolation = "sandbox"\n')
        step = self.step.model_copy(update={"edits_rules": True})
        self.assertTrue((await self.env.run(agent.run_agent_session, step)).ok)
        settings = json.loads((worktree / ".factory-run/agent-settings.json").read_text())
        shut = settings["sandbox"]["filesystem"]["denyWrite"]
        self.assertIn(str(worktree.resolve() / ".factory.toml"), shut)  # the skills are open to it, the config is not
        self.assertNotIn(str(worktree.resolve() / ".claude/skills"), shut)

    STREAM = ('''command = ["sh", "-c", ''\'
printf '%s\\n' '{"type":"assistant","message":{"content":[{"type":"tool_use","id":"1","name":"Bash","input":{"command":"make build"}}]}}'
printf '%s\\n' '{"type":"assistant","message":{"content":[{"type":"text","text":"Building now."}]}}'
{ending}
''\']
result = "claude-stream"
''')

    async def streaming(self, ending: str):
        """An agent that prints two stream events, then `ending`; the digest is read back from the run's log."""
        self.repo, self.state, tmp = make_repo(self, "", agent_toml=self.STREAM.replace("{ending}", ending))
        self.addCleanup(tmp.cleanup)
        self.env = ActivityEnvironment()
        plan = Plan(self.repo, "qa-20261113-stream")
        self.step = StepInput(repo=str(self.repo), paths=plan.paths, prompt=plan.prompt)
        await self.env.run(repo_acts.prepare_worktree, self.step)
        return Path(plan.paths.log).with_suffix(".agent.md")

    async def test_a_cancelled_step_keeps_what_it_did_and_says_it_was_cancelled(self):
        digest = await self.streaming("sleep 60")
        with mock.patch.object(runner, "stop_grace", lambda: 2.0):
            task = asyncio.create_task(self.env.run(agent.run_agent_session, self.step))
            for _ in range(100):
                await asyncio.sleep(0.1)
                if digest.parent.exists() and Path(self.step.paths.log).with_suffix(".agent.raw").exists() \
                        and "Building now" in Path(self.step.paths.log).with_suffix(".agent.raw").read_text():
                    break
            self.env.cancel()
            with self.assertRaises(BaseException):
                await task
        text = digest.read_text()
        for want in ("Building now.", "Stopped: the step was cancelled", "`make build`"):
            self.assertIn(want, text)

    async def test_an_agent_that_finishes_leaves_no_stop_and_the_box_refusal_is_named_once(self):
        digest = await self.streaming(
            'printf \'%s\\n\' \'{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"1",'
            '"content":"Operation not permitted: ps","is_error":true}]}}\'; '
            'printf \'%s\\n\' \'{"type":"result","result":"Done, with ps blocked.","is_error":false}\'')
        self.assertTrue((await self.env.run(agent.run_agent_session, self.step)).ok)
        text = digest.read_text()
        self.assertIn("Done, with ps blocked.", text)
        self.assertEqual(text.count("Blocked by the box"), 1)
        self.assertNotIn("Stopped:", text)

    async def test_an_agent_stopped_by_a_signal_is_retried_not_failed(self):
        await self.setup_repo("kill -TERM $$")
        with self.assertRaises(ApplicationError) as caught:
            await self.env.run(agent.run_agent_session, self.step)
        self.assertEqual((caught.exception.type, caught.exception.non_retryable), ("AgentInterrupted", False))

    async def refused(self, extra: str = "", work: str = ""):
        """An agent that prints claude's JSON: it could not read the task, and was refused two commands."""
        reply = ('{"result": "I could not read the task.", "is_error": false, "permission_denials": ['
                 '{"tool_name": "Bash", "tool_input": {"command": "scripts/factory task show 221"}}, '
                 '{"tool_name": "Bash", "tool_input": {"command": "kubectl get pods -n prod"}}]}')
        self.repo, self.state, tmp = make_repo(self, "", agent_toml=f'command = ["sh", "-c", """{work}echo \'{reply}\'"""]\n'
                                                              f'result = "claude-json"\n{extra}')
        self.addCleanup(tmp.cleanup)
        self.env = ActivityEnvironment()
        plan = Plan(self.repo, "qa-20261113-feed")
        self.step = StepInput(repo=str(self.repo), paths=plan.paths, prompt=plan.prompt)
        await self.env.run(repo_acts.prepare_worktree, self.step)
        return plan

    async def test_an_agent_refused_commands_it_needed_fails_its_step_and_names_them(self):
        plan = await self.refused()
        result = await self.env.run(agent.run_agent_session, self.step)
        self.assertFalse(result.ok)
        self.assertIn("refused 2 commands", result.message)
        self.assertIn("Bash(scripts/factory task show *), Bash(kubectl get pods *)", result.message)
        # the step's setup refused it, not the world: running it again changes nothing, so a person is asked at once
        self.assertEqual(result.cause, runlog.CONTRACT)
        self.assertIn("I could not read the task.", Path(plan.paths.log).with_suffix(".agent.md").read_text())  # the digest

    async def test_a_refusal_the_agent_worked_around_does_not_fail_a_step_that_produced_its_work(self):
        plan = await self.refused(work="echo done > made.txt; ")
        result = await self.env.run(agent.run_agent_session, self.step)
        self.assertTrue(result.ok, result.message)
        self.assertIn("another way", Path(plan.paths.log).read_text())  # the refusals stay in the log

    async def test_a_repo_can_choose_to_only_note_what_was_refused(self):
        await self.refused('on_denied = "note"\n')
        self.assertTrue((await self.env.run(agent.run_agent_session, self.step)).ok)

    async def test_an_agent_that_crashed_is_the_worlds_failure_and_tried_again(self):
        await self.setup_repo("exit 3")
        with self.assertRaises(ApplicationError) as caught:
            await self.env.run(agent.run_agent_session, self.step)
        self.assertEqual((caught.exception.type, caught.exception.non_retryable), ("AgentFailed", False))

    async def test_says_what_it_does_while_running_and_cancel_kills_the_whole_group(self):
        worktree = await self.setup_repo("sleep 60 & sleep 60; wait")
        beats: list[Callable[[], dict]] = []  # its word, which its worker's beats carry (factory_runtime/temporal/liveness.py)
        with mock.patch.object(runner, "stop_grace", lambda: 2.0), mock.patch.object(liveness, "says", beats.append):
            task = asyncio.create_task(self.env.run(agent.run_agent_session, self.step))
            for _ in range(50):
                await asyncio.sleep(0.1)
                if (worktree / process.PIDFILE).exists() and beats:
                    break
            pid = json_pid(worktree)
            self.assertTrue(alive_group(pid))
            self.env.cancel()
            with self.assertRaises(BaseException):
                await task
        self.assertFalse(alive_group(pid), "the agent's process group outlived the cancel")
        self.assertEqual(json_pid(worktree), None)
        self.assertFalse((worktree / process.PIDFILE).exists())
        self.assertIn("pid", beats[-1]())

    async def kept_session(self, body: str, keys: str = SESSION_KEYS,
                           result: str = DONE, prompted: bool = False) -> tuple[StepInput, Path, Path]:
        """A flow step's agent (its run and step named, so its session is kept) that records its argv (with
        `prompted`, its prompt first), then runs
        `body`, then prints `result` (the step's result, as a text client gives it on its last line); it waits for the
        returned `go` file where `body` says `$GO`. (step, calls log, go file)."""
        aside = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, aside, True)
        calls, go = aside / "calls.log", aside / "go"
        script = f'printf "%s\\n" "$0 $*" >> {calls}; GO={go}; {body}' + (f"; printf '%s\\n' '{result}'" if result else "")
        prompt = ', "{prompt}"' if prompted else ""
        self.repo, self.state, tmp = make_repo(self, "", agent_toml=f"command = [\"sh\", \"-c\", '''{script}'''{prompt}]\n{keys}")
        self.addCleanup(tmp.cleanup)
        self.env = ActivityEnvironment()
        plan = Plan(self.repo, "qa-20261221-0456")
        step = StepInput(repo=str(self.repo), paths=plan.paths, prompt=plan.prompt, run_id="qa-20261221-0456",
                         step="plan")
        await self.env.run(repo_acts.prepare_worktree, step)
        return step, calls, go

    async def until(self, seen, task: asyncio.Task) -> None:  # type: ignore[no-untyped-def]
        for _ in range(100):
            if seen() or task.done():
                return
            await asyncio.sleep(0.1)

    async def test_a_named_session_is_on_disk_while_the_agent_still_runs(self):
        step, calls, go = await self.kept_session('while [ ! -f "$GO" ]; do sleep 0.05; done')
        task = asyncio.create_task(self.env.run(agent.run_agent_session, step))
        await self.until(calls.exists, task)
        self.assertFalse(task.done(), "the agent ended before it was let go")
        named = agentsession.latest(step.run_id, ["plan"], "custom")
        self.assertTrue(named)
        self.assertIn(f"--session-id {named}", calls.read_text())  # the ID it was started with, kept before it ran
        go.write_text("")
        self.assertTrue((await task).ok)
        self.assertEqual(agentsession.latest(step.run_id, ["plan"], "custom"), named)

    async def test_a_session_the_client_reports_is_kept_before_it_ends(self):
        said = '{"type":"system","subtype":"init","session_id":"reported-0456"}'
        step, _, go = await self.kept_session(f"printf '%s\\n' '{said}'; " + 'while [ ! -f "$GO" ]; do sleep 0.05; done',
                                              keys='result = "claude-stream"\n',  # names no session of its own
                                              result='{"type":"result","result":"","structured_output":{"status":"done"}}')
        task = asyncio.create_task(self.env.run(agent.run_agent_session, step))
        await self.until(lambda: agentsession.latest(step.run_id, ["plan"], "custom"), task)
        self.assertFalse(task.done(), "the agent ended before it was let go")
        self.assertEqual(agentsession.latest(step.run_id, ["plan"], "custom"), "reported-0456")
        go.write_text("")
        self.assertTrue((await task).ok)

    async def test_a_session_that_repeats_a_failing_call_is_told_once_then_the_person_is_asked(self):
        """The session's own record shows a failing call made again, failing the same way, with nothing that could
        change the work between (agentresult.Repeats): a cause under the one rule. The first time the session is
        stopped and resumed, told so; the same again in the step asks the person. No time decides it."""
        import shlex

        def use(id_: str) -> str:
            return json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": id_, "name": "Bash", "input": {"command": "pytest -x"}}]}})

        def failed(id_: str) -> str:
            return json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": id_, "is_error": True, "content": "1 failed: test_a"}]}})
        events = " ".join(shlex.quote(e) for e in (use("1"), failed("1"), use("2"), failed("2")))
        step, calls, _ = await self.kept_session(f"printf '%s\\n' {events}; " + 'while [ ! -f "$GO" ]; do sleep 0.05; done',
                                                 keys='result = "claude-stream"\n' + SESSION_KEYS, result="",
                                                 prompted=True)
        run = runlog.start("local/demo", str(self.repo), "qa")
        runlog.begin(run.id, "plan")
        step = step.model_copy(update={"run_id": run.id})
        got = await asyncio.wait_for(self.env.run(agent.run_agent_session, step), 60)
        made = calls.read_text().splitlines()
        self.assertEqual(len(made), 2, made)  # stopped once, resumed once, stopped again
        named = agentsession.latest(run.id, ["plan"], "custom")
        self.assertIn(f"--resume {named}", made[1])
        self.assertIn("failed the same way twice with nothing changed between", made[1])  # told, in its own session
        self.assertEqual((got.ok, got.status), (True, "blocked"))
        self.assertIn("`plan` failed the same way again", got.question)

    async def test_a_call_past_its_own_declared_timeout_asks_once_and_hearing_again_withdraws_it(self):
        """What the session was last heard doing goes in its heartbeat, where the faces read it. A call that declared its own timeout and passed
        it with nothing heard is overdue: the person is asked once, stop or keep waiting, and the run does not wait on
        them; the session heard again withdraws the question. No bound of ours."""
        import shlex

        slow = json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "1", "name": "Bash", "input": {"command": "make all", "timeout": 200}}]}})
        done = json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "1", "content": "ok"}]}})
        script = (f"printf '%s\\n' {shlex.quote(slow)}; " + 'while [ ! -f "$GO" ]; do sleep 0.05; done; '
                  f"printf '%s\\n' {shlex.quote(done)}; " + 'while [ ! -f "$GO.2" ]; do sleep 0.05; done')
        step, _, go = await self.kept_session(script, keys='result = "claude-stream"\n' + SESSION_KEYS, result="")
        run = runlog.start("local/demo", str(self.repo), "qa")
        runlog.begin(run.id, "plan")
        step = step.model_copy(update={"run_id": run.id})

        async def until(check: Callable[[], bool]) -> None:
            while not check():
                await asyncio.sleep(0.05)

        says: list[Callable[[], dict]] = []  # its word, which its worker's beats carry (factory_runtime/temporal/liveness.py)
        self.enterContext(mock.patch.object(liveness, "says", says.append))
        beats = [lambda: says[-1]() if says else {"overdue": False, "what": ""}]
        task = asyncio.create_task(self.env.run(agent.run_agent_session, step))
        await asyncio.wait_for(until(lambda: agentsession.waiting_kind(run.id, "plan") == agentsession.OVERDUE), 60)
        self.assertIn("a Bash call in flight: make all", agentsession.asked(run.id, "plan"))
        await asyncio.wait_for(until(lambda: beats[-1]()["overdue"]), 60)
        self.assertEqual(beats[-1]()["what"], "a Bash call in flight: make all")
        self.assertEqual(len(agentsession.asks(run.id, "plan")), 1)  # once for that call
        go.write_text("")
        await asyncio.wait_for(until(lambda: not agentsession.asked(run.id, "plan")), 60)
        self.assertEqual(agentsession.asks(run.id, "plan"), [])  # withdrawn: no one's wait
        await asyncio.wait_for(until(lambda: beats[-1]()["what"] == "waiting on the model"), 60)
        self.assertFalse(beats[-1]()["overdue"])
        Path(str(go) + ".2").write_text("")
        await asyncio.wait_for(task, 60)

    async def test_a_resume_that_failed_after_changing_a_file_does_not_run_again(self):
        for body, runs in (("echo half > changed.txt; exit 5", 1), ("exit 5", 2)):  # nothing changed: once more, fresh
            with self.subTest(body=body):
                step, calls, _ = await self.kept_session(body)
                agentsession.keep(step.run_id, "plan", "custom", "old-0456")
                with self.assertRaises(ApplicationError) as caught:
                    await self.env.run(agent.run_agent_session, step.model_copy(update={"resume": True}))
                self.assertEqual(caught.exception.type, "AgentFailed")
                made = calls.read_text().splitlines()
                self.assertEqual(len(made), runs, made)
                self.assertIn("--resume old-0456", made[0])
                if runs == 2:
                    self.assertNotIn("--resume", made[1])
                    self.assertIn("--session-id", made[1])
                else:
                    self.assertNotIn("in a fresh session", Path(step.paths.log).read_text())

    async def test_a_flow_steps_result_is_returned_and_none_is_the_contracts_failure(self):
        blocked = '{"status": "blocked", "question": "Which table is the source?"}'
        for printed, want in ((DONE, ("done", "", True, "", "")), (blocked, ("blocked", "Which table is the source?", True, "", "")),
                              ("", ("", "", False, runlog.CONTRACT, agentresult.ASK_AGAIN))):
            with self.subTest(printed=printed):
                step, _, _ = await self.kept_session("true", result=printed)
                got = await self.env.run(agent.run_agent_session, step)
                self.assertEqual((got.status, got.question, got.ok, got.cause, got.feedback), want)
        step, _, _ = await self.kept_session("true", result="")
        bare = step.model_copy(update={"run_id": "", "step": ""})  # not a flow step: no result is asked for
        self.assertTrue((await self.env.run(agent.run_agent_session, bare)).ok)

    async def test_a_stale_agent_from_a_dead_worker_is_stopped_first(self):
        worktree = await self.setup_repo("true")
        stale = subprocess.Popen(["sleep", "60"], start_new_session=True)
        self.addCleanup(lambda: stale.poll() is None and stale.kill())
        process.write_pidfile(worktree, stale.pid)
        with mock.patch.object(runner, "stop_grace", lambda: 2.0):
            await self.env.run(agent.run_agent_session, self.step)
        stale.wait(timeout=5)
        self.assertIn("stopped a stale agent", Path(self.step.paths.log).read_text())


@temporal_activity.defn(name="busy")
async def _busy(words: bool) -> None:
    """Says it runs (a heartbeat with what it does, or a bare one), then waits to be let go."""
    from factory_runtime.temporal.liveness import heard

    temporal_activity.heartbeat(heard("running the repo's setup", _Busy.log)) if words else temporal_activity.heartbeat()
    _Busy.beaten.set()
    await _Busy.go.wait()


@temporal_workflow.defn(name="Busy", sandboxed=False)
class _Busy:
    log: Path
    beaten: asyncio.Event
    go: asyncio.Event

    @temporal_workflow.run
    async def run(self, words: bool) -> None:
        from datetime import timedelta

        await temporal_workflow.execute_activity("busy", words, start_to_close_timeout=timedelta(hours=1))


class HeardTest(unittest.IsolatedAsyncioTestCase):
    """Every face reads what a running activity was last heard doing from Temporal: its heartbeat's details, else its
    last heartbeat. No file of ours keeps it."""

    async def test_a_running_activitys_last_word_is_read_from_its_heartbeat(self):
        from types import SimpleNamespace

        from temporalio.worker import UnsandboxedWorkflowRunner, Worker

        from engine import ops
        from factory_runtime.testing import time_skipping_env

        env = await time_skipping_env()
        self.addAsyncCleanup(env.shutdown)
        log = Path(tempfile.mkdtemp()) / "run.log"
        log.write_text("cloning\n")
        beaten, go = asyncio.Event(), asyncio.Event()
        _Busy.log, _Busy.beaten, _Busy.go = log, beaten, go
        busy, Busy = _busy, _Busy
        queue = f"heard-{uuid.uuid4().hex[:6]}"
        async with Worker(env.client, task_queue=queue, workflows=[Busy], activities=[busy],
                          workflow_runner=UnsandboxedWorkflowRunner()):
            for words, what in ((True, "running the repo's setup"), (False, "busy")):
                beaten.clear()
                go.clear()
                wid = f"heard-{uuid.uuid4().hex[:6]}"
                handle = await env.client.start_workflow("Busy", words, id=wid, task_queue=queue)
                await asyncio.wait_for(beaten.wait(), 30)
                run = SimpleNamespace(ended=None, open_step=SimpleNamespace(step="prepare"), workflow=wid)
                got = None
                for _ in range(100):  # the heartbeat reaches the server once the worker sends it
                    if (got := await ops.run_heard(env.client, run)) is not None:
                        break
                    await asyncio.sleep(0.05)
                assert got is not None
                self.assertEqual((got.step, got.what, got.overdue), ("prepare", what, False))
                self.assertGreaterEqual(got.seconds, 0)
                go.set()
                await handle.result()
                self.assertIsNone(await ops.run_heard(env.client, run))  # nothing runs: nothing heard
        self.assertIsNone(await ops.run_heard(env.client, SimpleNamespace(ended=None, open_step=None, workflow="x")))


class ProcessTest(unittest.TestCase):
    def test_a_group_whose_leader_exited_is_still_stopped(self):
        with tempfile.TemporaryDirectory() as tmp:
            worktree = Path(tmp)
            leader = subprocess.Popen(["sh", "-c", "sleep 60 & echo $!; exit 0"], stdout=subprocess.PIPE, text=True,
                                      start_new_session=True)
            child = int(leader.stdout.readline())
            leader.wait()
            self.addCleanup(lambda: process.group_alive(leader.pid) and os.killpg(leader.pid, signal.SIGKILL))
            (worktree / process.PIDFILE).parent.mkdir(parents=True)
            (worktree / process.PIDFILE).write_text(json.dumps({"pid": leader.pid, "started": "Fri Nov 13 00:00:00 2026"}))
            self.assertEqual(process.kill_stale(worktree, grace=2), leader.pid)
            time.sleep(0.3)
            self.assertIsNone(process.started_at(child), "the leader's child kept running")

    def test_a_killed_group_is_gone_when_kill_group_returns(self):
        """The agent's cancel test once found the group still there: a killed member stays in its group until it is
        reaped, so kill_group waits for that before it returns."""
        leader = subprocess.Popen(["sh", "-c", "trap '' TERM; sleep 60 & sleep 60 & wait"], start_new_session=True)
        self.addCleanup(lambda: process.group_alive(leader.pid) and os.killpg(leader.pid, signal.SIGKILL))
        reaper = threading.Thread(target=leader.wait, daemon=True)  # the leader's parent reaps it, as asyncio does
        reaper.start()
        time.sleep(0.3)
        process.kill_group(leader.pid, grace=0.2)
        self.assertFalse(process.group_alive(leader.pid), "the group outlived kill_group")

    def test_a_reused_pid_is_not_killed(self):
        with tempfile.TemporaryDirectory() as tmp:
            worktree = Path(tmp)
            bystander = subprocess.Popen(["sleep", "60"], start_new_session=True)
            self.addCleanup(lambda: bystander.poll() is None and bystander.kill())
            (worktree / process.PIDFILE).parent.mkdir(parents=True)
            (worktree / process.PIDFILE).write_text(json.dumps({"pid": bystander.pid, "started": "Mon Jan  1 00:00:00 2001"}))
            self.assertIsNone(process.kill_stale(worktree, grace=1))
            self.assertIsNone(bystander.poll(), "an unrelated process with a reused pid was killed")

    def test_only_its_own_pidfile_is_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            worktree = Path(tmp)
            process.write_pidfile(worktree, os.getpid())
            process.clear_pidfile(worktree, 1)  # an older attempt's cleanup
            self.assertTrue((worktree / process.PIDFILE).exists())
            process.clear_pidfile(worktree, os.getpid())
            self.assertFalse((worktree / process.PIDFILE).exists())

    def test_one_session_per_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            first, second = process.WorktreeLock(Path(tmp)), process.WorktreeLock(Path(tmp))
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            first.release()
            self.assertTrue(second.acquire())
            second.release()

    def test_a_session_waits_for_the_one_holding_its_worktree_until_that_one_ends_with_no_time_of_its_own(self):
        """The earlier session's end releases the lock (flock): that event, not a number of seconds, lets the next
        one in; meanwhile its worker beats for it (factory_runtime/temporal/liveness.py), so the server and a person see it is alive and can
        stop it."""
        import asyncio
        import inspect

        self.assertNotIn("timeout", inspect.signature(process.WorktreeLock.acquire).parameters)
        self.assertFalse(hasattr(agent, "LOCK_WAIT"))

        async def go(tmp: str) -> None:
            first, second = process.WorktreeLock(Path(tmp)), process.WorktreeLock(Path(tmp))
            self.assertTrue(first.acquire())
            waiting = asyncio.create_task(second.held())
            await asyncio.sleep(0.3)
            self.assertFalse(waiting.done())
            first.release()
            await asyncio.wait_for(waiting, 5)
            self.assertFalse(process.WorktreeLock(Path(tmp)).acquire())  # the second holds it now
            second.release()
            # stopped while it waits: it never holds the worktree afterwards
            self.assertTrue(first.acquire())
            third = process.WorktreeLock(Path(tmp))
            stopped = asyncio.create_task(third.held())
            await asyncio.sleep(0.1)
            stopped.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await stopped
            first.release()
            await asyncio.sleep(0.2)
            fourth = process.WorktreeLock(Path(tmp))
            self.assertTrue(fourth.acquire())
            fourth.release()

        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(go(tmp))

    def test_a_stop_gives_the_engines_stop_grace_and_no_more(self):
        """engine.toml's stop_grace is the one chosen time stopped work gets to save; a group that ignores TERM is
        killed once it has passed."""
        with tempfile.TemporaryDirectory() as tmp:
            toml = Path(tmp) / "engine.toml"
            toml.write_text("stop_grace = 1\n")
            leader = subprocess.Popen(["sh", "-c", "trap '' TERM; sleep 60 & wait"], start_new_session=True)
            self.addCleanup(lambda: process.group_alive(leader.pid) and os.killpg(leader.pid, signal.SIGKILL))
            threading.Thread(target=leader.wait, daemon=True).start()
            time.sleep(0.3)
            began = time.monotonic()
            with mock.patch.object(install, "SETTINGS", toml):
                process.kill_group(leader.pid)
            self.assertLess(time.monotonic() - began, 10)
            self.assertFalse(process.group_alive(leader.pid))

    def test_a_group_that_ends_on_term_is_not_waited_for_past_its_end(self):
        leader = subprocess.Popen(["sh", "-c", "sleep 60 & wait"], start_new_session=True)
        self.addCleanup(lambda: process.group_alive(leader.pid) and os.killpg(leader.pid, signal.SIGKILL))
        threading.Thread(target=leader.wait, daemon=True).start()
        time.sleep(0.3)
        began = time.monotonic()
        process.kill_group(leader.pid, grace=60)
        self.assertLess(time.monotonic() - began, 10)
        self.assertFalse(process.group_alive(leader.pid))

    def test_a_killed_member_not_yet_reaped_is_not_alive(self):
        """An exited process its parent has not reaped yet runs nothing: the group is gone, on every OS."""
        leader = subprocess.Popen(["sh", "-c", "exec sleep 60"], start_new_session=True)
        self.addCleanup(leader.wait)
        os.killpg(leader.pid, signal.SIGKILL)
        time.sleep(0.5)  # dead, and not reaped: nothing here waits on it
        self.assertFalse(process.group_alive(leader.pid))

class BuildIdTest(unittest.TestCase):
    def test_stable_and_blind_to_tests_and_caches(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ("engine/engine/a.py", "runtime/factory_runtime/b.py", "plugins/factory/sfactory/c.py",
                        "engine/tests/t.py", "engine/engine/__pycache__/a.pyc", "engine/infra/x.yml"):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(rel)
            first = build_id(root)
            (root / "engine/tests/t.py").write_text("changed")
            (root / "docs").mkdir()
            (root / "docs/x.md").write_text("docs")
            self.assertEqual(build_id(root), first)
            (root / "engine/engine/a.py").write_text("changed")
            second = build_id(root)
            self.assertNotEqual(second, first)
            (root / "plugins/factory/sfactory/c.py").write_text("changed")  # the runner the activities use
            self.assertNotEqual(build_id(root), second)


class SettingsTest(unittest.TestCase):
    def test_the_default_time_zone_is_this_machines(self):
        with mock.patch.dict(os.environ, {"TZ": "Europe/Lisbon"}):
            self.assertEqual(settings_mod.local_time_zone(), "Europe/Lisbon")
        with mock.patch.dict(os.environ, {"TZ": ""}), mock.patch.object(settings_mod.os.path, "realpath",
                                                                         return_value="/var/db/timezone/zoneinfo/Asia/Jerusalem"):
            self.assertEqual(settings_mod.local_time_zone(), "Asia/Jerusalem")

    def test_unknown_keys_are_refused(self):
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write('repos = ["~/x"]\nserver_prot = 1\n')
        self.addCleanup(os.unlink, f.name)
        with self.assertRaises(ValueError):
            settings_mod.load(Path(f.name))


if __name__ == "__main__":
    unittest.main()
