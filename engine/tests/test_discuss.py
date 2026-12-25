"""A discussion (engine/discuss.py): Revise done by a person in their own session with the agent that wrote the work,
then recorded as the answer `revise` and committed by the revise step, with no agent session of its own. Against a
real local Temporal server, the real worker and activities, and the repo of `test_flow_engine`, whose
`[agent] interactive_command` is a stand-in person's session: a shell script that records its argv and environment,
then does what the test asks (`person-does.sh`). No test starts a real agent."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import subprocess
from pathlib import Path
from unittest import mock

from engine import api, discuss, ops
from engine.factory import agentsession, locks, runlog
from engine.factory import flow as factory_flow
from tests.repo_fixture import git
from tests.test_flow_engine import EngineCase, make_flow_repo

PERSON = r"""base=@BASE@
printf '%s\036' "$*" >> "$base/person-calls.log"
printf '%s\n' "${FACTORY_FLOW_RUN-unset}" >> "$base/person-env.log"
out=$(printf '%s\n' "$*" | sed -n 's/.*who decides) in \([^;]*\);.*/\1/p')
if [ -f "$base/person-does.sh" ]; then . "$base/person-does.sh"; fi
"""
MAKES = {  # a flow whose work is a file it keeps (`plan.md`, as an incident report's `incident.md`)
    "name": "Makes", "runs_in": ["engine"], "triggers": [{"manual": True, "on": "task"}],
    "steps": [{"id": "write", "block": "repo:plan", "makes": ["plan.md"]},
              {"id": "approve", "block": "factory:approve", "exits": {"revise": "revise-write"}},
              {"id": "revise-write", "block": "repo:plan", "side": True, "resume": "write",
               "instructions": "Change only what the person asked for.", "exits": {"ok": "approve"}}],
}


class DiscussCase(EngineCase):
    """The engine fixture, with a stand-in person's session as the project's `[agent] interactive_command`."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        outside = mock.patch.dict(os.environ)  # a person's terminal: outside any flow step, even when the suite runs in one
        outside.start()
        self.addCleanup(outside.stop)
        os.environ.pop(factory_flow.IN_FLOW, None)

    def make_repo(self) -> Path:
        repo = make_flow_repo(self.base)
        person = self.base / "person.sh"
        person.write_text(PERSON.replace("@BASE@", shlex.quote(str(self.base))))
        with (repo / ".factory.toml").open("a") as toml:  # [agent] is its last section
            toml.write(f"interactive_command = {json.dumps(['sh', str(person), '{prompt}'])}\n")
        (repo / ".factory/processes/makes.json").write_text(json.dumps(MAKES, indent=2))
        git("add", "-A", cwd=repo)
        git("commit", "-q", "-m", "a person's session", cwd=repo)
        git("push", "-q", "origin", "main", cwd=repo)
        return repo

    def person_does(self, script: str) -> None:
        """What the person's session does in the run's worktree (`$out`: the revise attempt's output folder)."""
        (self.base / "person-does.sh").write_text(script)

    def person_calls(self) -> list[str]:
        path = self.base / "person-calls.log"
        return [c for c in path.read_text().split("\036") if c] if path.exists() else []

    def person_env(self) -> list[str]:
        path = self.base / "person-env.log"
        return path.read_text().splitlines() if path.exists() else []

    async def waiting(self, process: str = "revise", subject: str = "T-1") -> str:
        """A run of `process` on `subject`, waiting for its decision: its id."""
        first = await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), process, "task", subject))
        self.assertEqual(first["state"], "waiting")
        return first["run_id"]

    async def asked_again(self, run_id: str, process: str = "revise") -> dict:
        """The workflow the recorded answer started, to its end."""
        return await self.result(f"flow/local/demo/{process}/{run_id}/approve-1")

    def steps(self, run_id: str) -> list[tuple[str, str | None]]:
        run = runlog.get(run_id)
        assert run is not None
        return [(s.step, s.result) for s in run.steps]

    def output(self, run_id: str, step: str) -> dict:
        return next(o for o in runlog.outputs(run_id) if o["step"] == step)

    def waits(self, run_id: str) -> bool:
        return any(i["run"] == run_id for i in ops.inbox(self.settings))


class DiscussTest(DiscussCase):
    """T11: a discussion, recorded or not."""

    async def test_a_discussion_that_changes_nothing_leaves_the_decision_waiting(self):
        async with self.worker:
            await self.current()
            run_id = await self.waiting()
            said = await discuss.discuss(self.client, self.settings, run_id)
            self.assertEqual(said, "Nothing changed: the decision still waits.")
            self.assertEqual(len(self.person_calls()), 1)
            self.assertFalse(discuss.pending(run_id).exists())  # nothing to credit
            self.assertEqual(self.steps(run_id), [("plan", "ok"), ("review", "ok"), ("approve", None)])
            self.assertTrue(self.waits(run_id))
            done = await self.result(await ops.answer_flow(self.client, self.settings, run_id, "approve", "approved"))
            self.assertEqual(done["state"], "ok")  # an answer is taken as before

    async def test_a_discussion_is_recorded_as_the_revise_step_with_no_agent_session_then_asked_again(self):
        self.person_does('echo "risks: none" > notes.md\n')
        async with self.worker:
            await self.current()
            run_id = await self.waiting()
            said = await discuss.discuss(self.client, self.settings, run_id)
            self.assertEqual(said, "Recorded: 1 files changed. The run goes on and asks you again.")
            self.assertEqual((await self.asked_again(run_id))["state"], "waiting")
            self.assertEqual(self.steps(run_id), [("plan", "ok"), ("review", "ok"), ("approve", "revise"),
                                                  ("revise-plan", "ok"), ("approve", None)])
            plan, review = self.prompts()  # no agent session for the revise step: the person's was it
            self.assertTrue(plan.startswith("/write-plan T-1") and review.startswith("/build-note T-1"))
            [talk] = self.person_calls()
            self.assertTrue(talk.startswith("/write-plan T-1"))
            self.assertIn("The person is here. Ask what to change", talk)
            self.assertEqual(self.session(talk), ("resume", self.session(plan)[1]))  # the plan's own session
            self.assertEqual(self.person_env(), [run_id])  # FACTORY_FLOW_RUN: no CLI in it answers the decision
            revised = self.output(run_id, "revise-plan")
            self.assertEqual([f["path"] for f in revised["files"]], ["notes.md"])
            self.assertTrue(revised["commit_sha"])  # committed as the revise step
            run = runlog.get(run_id)
            assert run is not None
            head = subprocess.run(["git", "log", "-1", "--format=%H"], cwd=run.root, capture_output=True, text=True)
            self.assertEqual(head.stdout.strip(), revised["commit_sha"])  # the head of the run's branch
            self.assertFalse(discuss.pending(run_id).exists())  # its record goes once the step has ended
            self.assertIn(discuss.NOTE, json.dumps(runlog.outputs(run_id)))

    async def test_a_change_only_to_a_kept_file_is_recorded(self):
        self.person_does('echo "the plan, as we said" > "$out/plan.md"\n')
        async with self.worker:
            await self.current()
            run_id = await self.waiting("makes")
            said = await discuss.discuss(self.client, self.settings, run_id)
            self.assertEqual(said, "Recorded: 1 files changed. The run goes on and asks you again.")
            self.assertEqual((await self.asked_again(run_id, "makes"))["state"], "waiting")
            self.assertEqual(self.steps(run_id), [("write", "ok"), ("approve", "revise"), ("revise-write", "ok"),
                                                  ("approve", None)])
            self.assertEqual(len(self.prompts()), 1)  # the write step's only
            revised = self.output(run_id, "revise-write")
            self.assertEqual((revised["files"], [k["name"] for k in revised["kept"]]), ([], ["plan.md"]))

    async def test_a_file_the_step_makes_that_the_discussion_did_not_leave_goes_back_to_its_session(self):
        self.person_does('echo "risks: none" > notes.md\n')  # the tree, and no plan.md
        async with self.worker:
            await self.current()
            run_id = await self.waiting("makes")
            await discuss.discuss(self.client, self.settings, run_id)
            self.assertEqual((await self.asked_again(run_id, "makes"))["state"], "waiting")  # the run went on
            self.assertEqual(self.steps(run_id), [("write", "ok"), ("approve", "revise"), ("revise-write", "ok"),
                                                  ("approve", None)])
            write, asked = self.prompts()
            self.assertTrue(asked.startswith("Save plan.md in "), asked)
            self.assertIn("; change nothing else.", asked)
            [talk] = self.person_calls()
            self.assertEqual(self.session(asked), ("resume", self.session(talk)[1]))  # the discussion's own session
            revised = self.output(run_id, "revise-write")
            self.assertEqual(([f["path"] for f in revised["files"]], [k["name"] for k in revised["kept"]]),
                             (["notes.md"], ["plan.md"]))

    async def test_while_a_discussion_is_open_no_answer_stop_or_second_discussion_is_taken(self):
        go = self.base / "go"
        self.person_does(f'while [ ! -f {shlex.quote(str(go))} ]; do sleep 0.05; done\necho "risks" > notes.md\n')
        async with self.worker:
            await self.current()
            run_id = await self.waiting()
            talking = asyncio.create_task(discuss.discuss(self.client, self.settings, run_id))
            await self.until(lambda: discuss.is_open(run_id), "the discussion opened")
            try:
                self.assertEqual(discuss.state(run_id, Path(runlog.get(run_id).root)), "open")
                with self.assertRaisesRegex(ops.OpError, "a discussion is open on this run: end it first"):
                    await ops.answer_flow(self.client, self.settings, run_id, "approve", "approved")
                with self.assertRaisesRegex(ops.OpError, "a discussion is open on this run: end it first"):
                    ops.stop_preview(self.settings, run_id)
                with self.assertRaisesRegex(ops.OpError, "a discussion is open on this run: end it first"):
                    await ops.stop_run(self.client, self.settings, run_id)
                with self.assertRaisesRegex(ops.OpError, "a discussion is already open on this run: go on in it"):
                    await discuss.discuss(self.client, self.settings, run_id)
                self.assertEqual(len(self.person_calls()), 1)
                self.assertEqual(self.steps(run_id)[-1], ("approve", None))
            finally:
                go.touch()
            self.assertTrue((await talking).startswith("Recorded: 1 files changed."))
            self.assertEqual((await self.asked_again(run_id))["state"], "waiting")
            run = runlog.get(run_id)
            assert run is not None
            self.assertFalse(run.ended)  # never stopped

    async def test_a_request_from_another_machine_only_shows_the_command(self):
        async with self.worker:
            await self.current()
            run_id = await self.waiting()
            ctx = api.Ctx(self.settings, "test", lambda op: None, local=False)
            with mock.patch.object(api.factory_terminals, "open_in") as opener:
                said = api.perform(api.ACTIONS["discuss"], ctx, {"run": run_id})
            opener.assert_not_called()
            self.assertEqual(said, {"opened": False, "command": f"factory engine flow discuss {run_id}",
                                    "machine": self.settings.machine})
            with mock.patch.object(api.factory_terminals, "open_in", return_value=True) as opener:  # the person is here
                said = api.perform(api.ACTIONS["discuss"], api.Ctx(self.settings, "test", lambda op: None, local=True),
                                   {"run": run_id})
            self.assertEqual(opener.call_args.args[2], ["factory", "engine", "flow", "discuss", run_id])
            self.assertTrue(said["opened"])
            with self.assertRaises(api.Refused) as refused:  # a script's token
                api.perform(api.ACTIONS["discuss"], api.Ctx(self.settings, "t", lambda op: None, person=False),
                            {"run": run_id})
            self.assertEqual(refused.exception.status, 403)
            self.assertEqual(self.person_calls(), [])  # no session started on any of them
            self.assertFalse(discuss.pending(run_id).exists())
            self.assertTrue(self.waits(run_id))


class DiscussRefusedOrCutShort(DiscussCase):
    """T11b: refused, or cut short."""

    async def refused(self, run_id: str, words: str) -> None:
        """`refusal` says `words`, and `discuss` refuses in them, having changed nothing."""
        self.assertEqual(discuss.refusal(self.settings, run_id), words)
        with self.assertRaises(ops.OpError) as caught:
            await discuss.discuss(self.client, self.settings, run_id)
        self.assertEqual(str(caught.exception), words)
        self.assertEqual(self.person_calls(), [])
        self.assertFalse(discuss.pending(run_id).exists())

    async def test_each_refusal_says_why_in_words_and_changes_nothing(self):
        self.person_does('echo "risks" > notes.md\n')
        async with self.worker:
            await self.current()
            run_id = await self.waiting()  # pinned while the project can open a session for a person
            demo = await self.waiting("demo", "T-2")  # a decision with no Revise
            toml = (self.repo / ".factory.toml").read_text()
            self.commit({".factory.toml": "".join(ln + "\n" for ln in toml.splitlines()
                                                  if not ln.startswith("interactive_command"))})
            no_session = await self.waiting(subject="T-3")
            in_session = runlog.start("local/demo", str(self.repo), "revise", target="task", subject="T-9",
                                      session="s-1")
            not_waiting = runlog.start("local/demo", str(self.repo), "revise", target="task", subject="T-8",
                                       executor="engine")
            with mock.patch.dict(os.environ, {factory_flow.IN_FLOW: "R-7"}):
                await self.refused(run_id, "a flow step (run R-7) can't open a discussion: a person does")
            await self.refused("nope", "no run nope")
            await self.refused(in_session.id, "this run is in a developer's session: you are already talking to it")
            await self.refused(not_waiting.id, "the run is not waiting for a person's decision")
            await self.refused(demo, "“Approve the plan” has no Revise: there is no agent to discuss it with")
            await self.refused(no_session, "the agent client `custom` cannot open a session for a person")
            root = runlog.get(run_id).root
            runlog.set_root(run_id, str(self.base / "elsewhere"))
            try:
                await self.refused(run_id, f"the run's worktree is not on this machine ({self.settings.machine})")
            finally:
                runlog.set_root(run_id, root)
            with locks.held(discuss.held(run_id), blocking=False):  # another terminal's session
                await self.refused(run_id, "a discussion is already open on this run: go on in it")
            for waiting in (run_id, demo, no_session):
                self.assertTrue(self.waits(waiting))
            self.assertEqual(self.steps(run_id), [("plan", "ok"), ("review", "ok"), ("approve", None)])
            self.assertEqual(await discuss.discuss(self.client, self.settings, run_id),
                             "Recorded: 1 files changed. The run goes on and asks you again.")  # and then it can
            self.assertEqual((await self.asked_again(run_id))["state"], "waiting")

    async def test_a_changed_rule_records_nothing_and_a_second_discussion_keeps_the_first_ones_base(self):
        self.person_does('echo "risks: none" > notes.md\necho "{}" > .mcp.json\n')
        async with self.worker:
            await self.current()
            run_id = await self.waiting()
            run = runlog.get(run_id)
            assert run is not None
            with self.assertRaisesRegex(ops.OpError, r"changed the project's rules, which no step may: \.mcp\.json\. "
                                                     r"Nothing is recorded"):
                await discuss.discuss(self.client, self.settings, run_id)
            first = discuss.record(run_id)
            assert first is not None  # kept: its changes are not recorded
            self.assertEqual(self.steps(run_id), [("plan", "ok"), ("review", "ok"), ("approve", None)])
            self.assertEqual(discuss.state(run_id, Path(run.root)), "unrecorded")
            with self.assertRaisesRegex(ops.OpError, "a discussion left changes that are not recorded: run "
                                                     f"`factory engine flow discuss {run_id}` again"):
                await ops.answer_flow(self.client, self.settings, run_id, "approve", "approved")
            self.person_does("rm .mcp.json\n")  # the person puts the rule back, and changes nothing else
            said = await discuss.discuss(self.client, self.settings, run_id)
            self.assertEqual(said, "Recorded: 1 files changed. The run goes on and asks you again.")
            self.assertEqual((await self.asked_again(run_id))["state"], "waiting")
            revised = self.output(run_id, "revise-plan")
            self.assertEqual(revised["base"], first["base"])  # measured from where the first one started
            self.assertEqual([f["path"] for f in revised["files"]], ["notes.md"])  # the first one's work, credited
            self.assertEqual(len(self.prompts()), 2)  # plan and review: no agent session for the revision

    async def test_a_resumed_session_that_fails_having_changed_nothing_runs_once_more_fresh(self):
        self.person_does('case "$*" in *--resume*) exit 4 ;; esac\necho "risks" > notes.md\n')
        async with self.worker:
            await self.current()
            run_id = await self.waiting()
            said = await discuss.discuss(self.client, self.settings, run_id)
            self.assertTrue(said.startswith("Recorded: 1 files changed."))
            resumed, fresh = self.person_calls()
            plan = self.prompts()[0]
            self.assertEqual(self.session(resumed), ("resume", self.session(plan)[1]))
            how, new = self.session(fresh)
            self.assertEqual(how, "new")
            self.assertNotEqual(new, self.session(plan)[1])
            self.assertIn("The person is here.", fresh)
            self.assertIn(f"/outputs/{run_id}/plan-1", fresh)  # a fresh session is told where the work is
            self.assertNotIn(f"/outputs/{run_id}/plan-1", resumed)
            self.assertEqual((await self.asked_again(run_id))["state"], "waiting")

    async def test_a_closed_window_still_records_the_work(self):
        # the window closes (SIGHUP) and a Ctrl-C reaches the parent (SIGINT) while the session runs: it records all the same
        self.person_does('sleep 0.3\nkill -HUP "$PPID"\nkill -INT "$PPID"\necho "risks" > notes.md\n')
        async with self.worker:
            await self.current()
            run_id = await self.waiting()
            said = await discuss.discuss(self.client, self.settings, run_id)
            self.assertEqual(said, "Recorded: 1 files changed. The run goes on and asks you again.")
            self.assertEqual((await self.asked_again(run_id))["state"], "waiting")
            self.assertEqual(self.steps(run_id)[-2], ("revise-plan", "ok"))


class DiscussionSurvivesAFailure(DiscussCase):
    """T11c: a discussion whose answer is recorded still credits its work when the engine fails before its step."""

    async def test_a_failure_between_the_answer_and_the_revise_step_then_resume_commits_the_discussion(self):
        self.person_does('echo "risks: none" > notes.md\n')
        real = factory_flow.advance

        def broken(project, run, *args, **kwargs):  # noqa: ANN001 — fails once the answer is recorded
            if ("approve", "revise") in [(s.step, s.result) for s in run.steps] and \
                    "revise-plan" not in [s.step for s in run.steps]:
                raise factory_flow.FlowError("the flow cannot be read")
            return real(project, run, *args, **kwargs)

        async with self.worker:
            await self.current()
            run_id = await self.waiting()
            base = None
            with mock.patch.object(factory_flow, "advance", side_effect=broken):
                await discuss.discuss(self.client, self.settings, run_id)
                base = discuss.record(run_id)
                self.assertEqual((await self.asked_again(run_id))["state"], "failed")
            assert base is not None and base["answered"]
            run = runlog.get(run_id)
            assert run is not None
            self.assertEqual((run.result, self.steps(run_id)),
                             ("failed", [("plan", "ok"), ("review", "ok"), ("approve", "revise")]))
            self.assertEqual(discuss.record(run_id), base)  # kept until its step has ended
            await ops.resume_run(self.client, self.settings, run_id)
            again = await self.result(f"flow/local/demo/revise/{run_id}/resume-{len(run.steps)}")
            self.assertEqual(again["state"], "waiting")
            self.assertEqual(self.steps(run_id), [("plan", "ok"), ("review", "ok"), ("approve", "revise"),
                                                  ("revise-plan", "ok"), ("approve", None)])
            self.assertEqual(len(self.prompts()), 2)  # no first session ran for the revision
            revised = self.output(run_id, "revise-plan")
            self.assertEqual((revised["base"], [f["path"] for f in revised["files"]]), (base["base"], ["notes.md"]))
            self.assertTrue(revised["commit_sha"])
            self.assertIsNone(discuss.record(run_id))

    async def test_a_flow_begin_that_died_after_its_row_was_written_fails_the_run_and_its_resume_keeps_the_base(self):
        self.person_does('echo "risks: none" > notes.md\n')
        real, tries = factory_flow.begin, []

        def cut_off(project, run_id, step, *args, **kwargs):  # noqa: ANN001 — the first try dies once it has written
            began = real(project, run_id, step, *args, **kwargs)
            if step != "revise-plan":
                return began
            tries.append(began.get("already", False))
            if len(tries) == 1:
                raise RuntimeError("the worker died")
            return began

        async with self.worker:
            await self.current()
            run_id = await self.waiting()
            with mock.patch.object(factory_flow, "begin", side_effect=cut_off):
                await discuss.discuss(self.client, self.settings, run_id)
                kept = discuss.record(run_id)
                self.assertEqual((await self.asked_again(run_id))["state"], "failed")  # one try: a run to resume
                await ops.resume_run(self.client, self.settings, run_id)  # what support's resume-run does
                resumed = runlog.get(run_id)
                assert resumed is not None
                self.assertEqual((await self.result(resumed.workflow))["state"], "waiting")
            assert kept is not None
            self.assertEqual(len(tries), 2)
            self.assertEqual(self.steps(run_id), [("plan", "ok"), ("review", "ok"), ("approve", "revise"),
                                                  ("revise-plan", "failed"), ("revise-plan", "ok"), ("approve", None)])
            self.assertEqual(len(self.prompts()), 2)  # and ran no session on the second try either
            *_, revised = [o for o in runlog.outputs(run_id) if o["step"] == "revise-plan"]  # the resumed one's
            self.assertEqual((revised["base"], [f["path"] for f in revised["files"]]), (kept["base"], ["notes.md"]))
            self.assertFalse(agentsession.folder(run_id).joinpath("discussion", "record.json").exists())
