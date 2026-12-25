"""The week's scenarios, end to end: a task goes through the shipped quick change flow in the engine (a real local
Temporal server, the real worker and activities) from its start to its landing on main, through the landing flow's
lane, with a stand-in agent (a script that does what the step asks, as each scenario has it behave), a stand-in forge
(tests/forge_standin.py: pull requests, labels and CI over the bare origin on disk) and a stand-in tracker. Nothing
here is a new case of one item: each item's own cases are in test_flow_engine.py, tests/test_lane.py and
tests/test_script_outcomes.py. What is proved here is the chain: each step hands the next what it needs, and every
way back the week's failures took leads to a landing."""

from __future__ import annotations

import contextlib
import inspect
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from unittest import mock

from factory_runtime import host
from temporalio.client import WorkflowExecutionStatus

from engine import ops
from engine.factory import flow as factory_flow
from engine.factory import outputs, runlog, tasks_model, tasks_store
from engine.factory import lane_queue
from tests.repo_fixture import git
from tests.test_flow_engine import SESSION_ARGS, EngineCase

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from forge_standin import StandinForge  # noqa: E402
from tracker_standins import COMMANDS_SCRIPT  # noqa: E402

PROJECT = "local/demo"
TRACKER_OPS = ("tasks", "get", "create", "update", "changes", "buckets", "setup")

# The stand-in agent: what a step asks, done in the run's worktree, its result on its last line. How it behaves per task
# is the scenario's ($STANDIN_SCENARIO: {"T-1": ["ask", "red", ...]}), each behaviour once:
#   ask    the build stops to ask a question first; the answer goes on in the same session
#   crash  the build's agent crashes once (an API error: the world's)
#   red    the build leaves a failing test (`ci-red`); sent back with the log, it fixes it
#   flaky  the build's change has a flaky test (`ci-flaky`): its first CI run fails, a re-run passes
#   world  the build's change has a CI job the world ends once (a runner lost): a re-run passes (`ci-world`)
#   shared the build adds its line to the end of shared.txt, where another change may add its own
#   wait   the build waits for the file `go-<task>` beside the repo
#   skill  the build changes a skill (skills/<task>.md), a path the project's `evals` tier covers
#   review the review gate's code lens reports a major finding once: the bar sends it back to the build
#   same   sent back, the build changes nothing
#   answer sent back, the build changes no code and answers in its build.md why the finding stands
# Every build writes work/<task>.txt, and a build sent back adds a line to work/<task>.rounds: it acts on what sent
# it back (the run asks a person when a step comes back to the work unchanged: flow._no_progress); the sync resolves a
# merge by keeping both sides.
AGENT = r'''
import json, os, re, subprocess, sys, time
from pathlib import Path
prompt = " ".join(sys.argv[1:])
base = Path(os.environ["REPO"]).parent
with open(base / "agent-calls.log", "a") as f:
    f.write(prompt + "\x1e")
first = prompt.splitlines()[0].split()
skill, task = first[0].lstrip("/").split(":")[-1], (first[1] if len(first) > 1 else "")
does = json.loads(Path(os.environ["STANDIN_SCENARIO"]).read_text()).get(task, [])
out = Path(re.search(r"for the person who decides\) in (.+?); repo", prompt).group(1))

def once(what):
    mark = base / f"did-{what}-{task}"
    if mark.exists():
        return False
    mark.touch()
    return True

def done():
    print('{"status": "done"}')
    sys.exit(0)

if skill == "review-code":  # the lenses the factory planned each answer in their file, as their prompts say
    found = [{"severity": "major", "place": "work/x.txt", "finding": "the work is unnamed",
              "fix": "name it"}] if "review" in does and once("review") else []
    for lens in json.loads((out / "lens-plan.json").read_text())["lenses"]:
        if lens["rerun"]:
            Path(lens["answer"]).write_text(json.dumps({"findings": found if lens["name"] == "code" else [],
                                                        "looked_at": "the diff"}))
    done()
if "resolve the open merge" in prompt:
    for path in Path(".").rglob("*.txt"):
        text = path.read_text()
        if "<<<<<<<" in text:
            path.write_text("".join(l for l in text.splitlines(True) if not l.startswith(("<<<<<<<", "=======", ">>>>>>>"))))
    done()
if "ask" in does and "The person answered" not in prompt and once("ask"):
    print('{"status": "blocked", "question": "Which table is the source?"}')
    sys.exit(0)
if "crash" in does and once("crash"):
    sys.exit(1)
if "wait" in does:
    for _ in range(600):
        if (base / f"go-{task}").exists():
            break
        time.sleep(0.1)
Path("work").mkdir(exist_ok=True)
Path("work", f"{task}.txt").write_text(f"the work of {task}\n")
if "answer" in does and "the work is unnamed" in prompt:
    (out / "build.md").write_text("Built T-1. The finding stands: the work is named by its task.\n")
    done()
if not once("build") and "The person answered" not in prompt and "same" not in does:  # sent back: it acts on what it was told, as a build does
    with open(Path("work", f"{task}.rounds"), "a") as f:
        f.write("acted on what sent it back\n")
if "shared" in does:
    with open("shared.txt", "a") as f:
        f.write(f"{task} was here\n")
if "red" in does and once("red"):
    Path("ci-red").write_text("a failing test\n")
elif Path("ci-red").exists():
    os.remove("ci-red")
if "flaky" in does:
    Path("ci-flaky").write_text("a flaky test\n")
if "world" in does:
    Path("ci-world").write_text("a runner the world takes away once\n")
if "skill" in does:
    Path("skills").mkdir(exist_ok=True)
    Path("skills", f"{task}.md").write_text(f"the skill {task} changes\n")
(out / "build.md").write_text(f"Built {task}.\n")
done()
'''
def make_scenario_repo(base: Path) -> Path:
    origin, repo = base / "origin.git", base / "demo"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=base)
    git("init", "-q", "-b", "main", str(repo), cwd=base)
    for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git("config", key, value, cwd=repo)
    agent, tracker, db = base / "agent.py", base / "tracker.py", base / "tracker.json"
    agent.write_text(AGENT)
    tracker.write_text(COMMANDS_SCRIPT)
    db.write_text(json.dumps({"n": 0, "log": [], "tasks": {
        f"T-{n}": {"key": f"T-{n}", "title": f"Task {n}", "status": "open", "kind": "feature", "closed": "",
                   "url": f"https://tracker.example/T-{n}", "updated": "2026-12-01T00:00:00Z"} for n in range(1, 5)}}))
    commands = "\n".join(f'{op} = {json.dumps(f"{sys.executable} {tracker} {op} {db}")}' for op in TRACKER_OPS)
    (repo / ".factory.toml").write_text(
        '\n[verify]\ncommands = ["true"]\n\n[ci]\ngate = "CI OK"\n\n[agent]\n'
        f'command = {json.dumps([sys.executable, str(agent), "{prompt}"])}\n' + SESSION_ARGS)
    (repo / ".factory").mkdir()
    (repo / ".factory/tasks.toml").write_text(
        f'[tracker]\nkind = "commands"\nname = "Stand-in"\n\n[tracker.commands]\n{commands}\n\n'
        '[[kinds]]\nid = "feature"\ndepartment = "engineering"\n')
    (repo / "shared.txt").write_text("the shared file\n")
    (repo / ".gitignore").write_text("")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    git("remote", "add", "origin", str(origin), cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)
    return repo


class Scenario(EngineCase):
    """The shipped quick change flow on a task, the landing flow, and the stand-ins."""

    def make_repo(self) -> Path:
        return make_scenario_repo(self.base)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.forge = StandinForge(self.base, self.base / "origin.git")
        self.scenario = self.base / "scenario.json"
        self.scenario.write_text("{}")
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        (bin_dir / "factory").symlink_to(ROOT / "home" / "bin" / "factory")  # what the script steps run
        forge = self.forge.env()
        env = mock.patch.dict(os.environ, {
            **forge, "PATH": f"{bin_dir}{os.pathsep}{forge['PATH']}", "STANDIN_SCENARIO": str(self.scenario),
            "FACTORY_ENGINE_CONFIG": str(self.toml)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(stop_leftovers)
        tasks_store.TaskStore().apply(PROJECT, "Stand-in", [
            tasks_model.Task(key=f"T-{n}", title=f"Task {n}", kind="feature", updated="2026-12-01T00:00:00Z")
            for n in range(1, 5)])

    async def read_ci(self) -> None:
        """GitHub's events, read as the engine's event reader reads them (its schedule, every few minutes there):
        the steps that wait for CI hear it through it, from the stand-in forge."""
        from engine.activities.flows import FlowActivities

        await FlowActivities(self.client, self.settings).poll_events()

    async def until(self, true, what: str) -> None:  # noqa: ANN001
        """`until`, with CI's events read on each look."""
        async def and_ci() -> object:
            await self.read_ci()
            said = true()
            return await said if inspect.isawaitable(said) else said

        await super().until(and_ci, what)

    async def result(self, workflow_id: str) -> dict:
        """The run's result once it ends, with CI's events read while it goes."""
        done: list[dict] = []

        async def ended() -> bool:
            desc = await self.client.get_workflow_handle(workflow_id).describe()
            if desc.status != WorkflowExecutionStatus.RUNNING:
                done.append(await EngineCase.result(self, workflow_id))
            return bool(done)

        await self.until(ended, f"{workflow_id} ends")
        return done[0]

    def behave(self, **tasks: list[str]) -> None:
        self.scenario.write_text(json.dumps({k.replace("_", "-"): v for k, v in tasks.items()}))

    async def start(self, task: str) -> str:
        """Start the quick change on a task; its run's id once the engine recorded it."""
        await ops.run_flow(self.client, self.settings, str(self.repo), "quick-change", "task", task)
        found: list[str] = []

        def recorded() -> bool:
            found[:] = [r.id for r in runlog.runs(PROJECT) if r.process == "quick-change" and r.subject == task]
            return bool(found)
        await self.until(recorded, f"a run on {task}")
        return found[0]

    def waits_at(self, run_id: str) -> str:
        """The step a run waits at for a person, or ""."""
        item = next((i for i in ops.inbox(self.settings) if i["run"] == run_id), None)
        return item["step"] if item else ""

    def story(self, run_id: str) -> str:
        """What a run did, for a failure's message: each step's result and cause, the last steps' logs, the lane, the
        pull requests and the agent's calls."""
        run = runlog.get(run_id)
        lines = [f"{run_id} ({run.result or 'open'}): {runlog.why(run)}",
                 *(f"{s.step}: {s.result} {s.cause}".strip() for s in run.steps)]
        for row in run.steps[-2:]:
            log = outputs.folder(run_id, row.step, row.attempt) / "log.txt"
            lines.append(f"  {row.step}'s log: {log.read_text()[-2500:] if log.exists() else '(none)'}")
        lines += [f"the lane: {[(e.pr, e.state, e.reason) for e in lane_queue.entries(PROJECT)]}",
                  f"pull requests: {[(n, p['branch'], p.get('labels')) for n, p in self.forge.read()['prs'].items()]}",
                  f"unknown to the forge: {self.forge.unknown()}",
                  "the agent was called as:", *(c.splitlines()[0][:200] for c in self.prompts())]
        return "\n".join(lines)

    async def watch(self, true, what: str, *run_ids: str) -> None:  # noqa: ANN001
        """`until`, and when it never holds, what each run did."""
        try:
            await self.until(true, what)
        except AssertionError:
            self.fail(f"never: {what}\n" + "\n".join(self.story(r) for r in run_ids))

    async def answer(self, run_id: str, step: str, outcome: str = "approved", note: str = "") -> None:
        """Wait until the run asks a person at `step`, and answer it (an approval with every box ticked)."""
        await self.watch(lambda: self.waits_at(run_id) == step or runlog.get(run_id).ended, f"it waits at {step}", run_id)
        if self.waits_at(run_id) != step:
            self.fail(self.story(run_id))
        await ops.answer_flow(self.client, self.settings, run_id, step, outcome, ticked=True, note=note)

    async def land(self, *run_ids: str) -> None:
        """Once each run's change is in the lane, run the landing flow until none of them waits in it."""
        await self.watch(lambda: all(self.lane_entry(r) or runlog.get(r).ended for r in run_ids),
                         "each change is in the lane", *run_ids)
        for _ in range(10):
            entries = [self.lane_entry(r) for r in run_ids]
            if not all(entries):
                self.fail("\n".join(self.story(r) for r in run_ids))
            if all(e.state not in lane_queue.WAITING for e in entries):
                return
            await self.result(await ops.run_flow(self.client, self.settings, str(self.repo), "landing"))
        self.fail("the lane never finished:\n" + "\n".join(self.story(r) for r in run_ids))

    def pr_of(self, run_id: str) -> int | None:
        return next((int(n) for n, p in self.forge.read()["prs"].items() if p["branch"].endswith(f"/{run_id}")), None)

    def lane_entry(self, run_id: str) -> lane_queue.Entry | None:
        number = self.pr_of(run_id)
        return lane_queue.get(PROJECT, number) if number else None

    async def ended(self, run_id: str) -> runlog.Run:
        await self.watch(lambda: runlog.get(run_id).ended, "the run ends", run_id)
        return runlog.get(run_id)

    def ran(self, run_id: str) -> list[str]:
        return [s.step for s in runlog.get(run_id).steps]

    def on_main(self) -> str:
        """The default branch on the origin, as `path: text` lines of the files the scenarios write."""
        git("fetch", "-q", "origin", cwd=self.repo)
        names = git_out("ls-tree", "-r", "--name-only", "origin/main", cwd=self.repo).split()
        return "".join(f"{n}: {git_out('show', f'origin/main:{n}', cwd=self.repo)}" for n in names
                       if n.startswith(("work/", "shared", "ci-")))

    def task_status(self, key: str) -> str:
        return json.loads((self.base / "tracker.json").read_text())["tasks"][key]["status"]

    def calls_of(self, task: str, skill: str = "quick-change") -> list[str]:
        """The agent's calls for one task's build (or another skill), each its whole prompt."""
        return [c for c in self.prompts() if c.startswith(f"/factory:{skill} {task}")]

    def assert_landed(self, run_id: str, task: str, asked: int = 1) -> runlog.Run:
        """The run ended ok after its change landed through the lane, its task is done, the person was asked `asked`
        times, no step failed for a reason outside the change, and the forge was asked nothing it does not know."""
        run = runlog.get(run_id)
        self.assertEqual(run.result, "ok", self.story(run_id))
        self.assertEqual(self.lane_entry(run_id).state, lane_queue.LANDED)
        self.assertIn(f"work/{task}.txt: the work of {task}\n", self.on_main())
        self.assertEqual(self.task_status(task), "done")
        self.assertEqual(sum(s.step == "approve-merge" and not s.auto for s in run.steps), asked, self.ran(run_id))
        self.assertEqual(self.forge.unknown(), [])
        return run

    # ---- the scenarios -----------------------------------------------------------------------------------------

    async def test_a_clean_task_lands_through_the_lane(self):
        async with self.worker:
            await self.current()
            run_id = await self.start("T-1")
            await self.answer(run_id, "approve-merge")
            await self.land(run_id)
            await self.ended(run_id)
            # the lane has nothing left to do: the next landing run ends at its look, before any worktree or setup
            wid = await ops.run_flow(self.client, self.settings, str(self.repo), "landing")
            idle = runlog.get((await self.result(wid))["run_id"])
            self.assertEqual([(s.step, s.result, s.cause) for s in idle.steps], [("look", "ok", "idle")])
            history = await self.client.get_workflow_handle(wid).fetch_history()
            ran = {e.activity_task_scheduled_event_attributes.activity_type.name for e in history.events} - {""}
            self.assertNotIn("prepare_worktree", ran)
        self.assert_landed(run_id, "T-1")
        self.assertEqual(self.ran(run_id), ["start", "build", "gate", "bar", "open-pr", "checks", "evals", "name-in-pr",
                                            "unasked", "approve-merge", "queue", "landed"])  # each once
        self.assertNotIn("hold", self.forge.pr(self.pr_of(run_id)).get("labels"))  # the yes released it

    def local_tier(self) -> Path:
        """Give the project an `evals` tier on skills/**: a stand-in for tests that never run in CI. Its first run fails
        (an eval the change broke), and each run is counted in the file returned."""
        ran = self.base / "evals-ran"
        command = (f"echo run >> {ran}; test $(wc -l < {ran}) -gt 1 || "
                   "{ echo 'eval blocked-when-unclear: no result returned'; exit 1; }")
        toml = (self.repo / ".factory.toml").read_text()
        self.commit({".factory.toml": toml.replace("[ci]", "[[verify.tier]]\nname = \"evals\"\nwhen = [\"skills/**\"]\n"
                                                   f"commands = [{json.dumps(command)}]\n\n[ci]")})
        return ran

    async def test_a_change_to_what_the_local_tier_covers_runs_it_and_a_failure_goes_back_to_the_build(self):
        ran = self.local_tier()
        self.behave(T_1=["skill"])
        async with self.worker:
            await self.current()
            run_id = await self.start("T-1")
            await self.answer(run_id, "approve-merge")
            await self.land(run_id)
            await self.ended(run_id)
        run = self.assert_landed(run_id, "T-1")
        self.assertEqual(ran.read_text(), "run\nrun\n")  # failed once, then passed: the tier alone, not the gate
        self.assertEqual(self.ran(run_id)[:11], ["start", "build", "gate", "bar", "open-pr", "checks", "evals", "build",
                                                 "gate", "bar", "open-pr"])
        self.assertIn("eval blocked-when-unclear: no result returned", self.calls_of("T-1")[1])  # the log, to the build
        self.assertEqual(run.failures("evals"), 1)

    async def test_a_change_the_local_tier_does_not_cover_passes_it_at_once(self):
        ran = self.local_tier()
        async with self.worker:
            await self.current()
            run_id = await self.start("T-1")
            await self.answer(run_id, "approve-merge")
            await self.land(run_id)
            await self.ended(run_id)
        self.assert_landed(run_id, "T-1")
        self.assertFalse(ran.exists())  # nothing ran
        self.assertEqual(self.ran(run_id).count("build"), 1)

    async def test_an_agent_that_is_blocked_is_answered_and_its_task_lands(self):
        self.behave(T_1=["ask"])
        async with self.worker:
            await self.current()
            run_id = await self.start("T-1")
            await self.answer(run_id, "build", "answered", note="The orders table")
            await self.answer(run_id, "approve-merge")
            await self.land(run_id)
            await self.ended(run_id)
        run = self.assert_landed(run_id, "T-1")
        asked, answered = self.calls_of("T-1")[0], next(c for c in self.prompts() if c.startswith("You stopped to ask"))
        self.assertEqual(self.session(answered), ("resume", self.session(asked)[1]))  # the same session goes on
        self.assertIn("The orders table", answered)
        self.assertEqual(run.failures("build"), 0)  # a question is not a failure
        self.assertEqual(self.ran(run_id).count("build"), 1)

    async def test_the_worlds_failures_are_tried_again_without_using_a_try(self):
        self.behave(T_1=["crash", "world"])  # the agent crashes once; a CI job is cancelled once
        async with self.worker:
            await self.current()
            run_id = await self.start("T-1")
            await self.answer(run_id, "approve-merge")
            await self.land(run_id)
            await self.ended(run_id)
        run = self.assert_landed(run_id, "T-1")
        calls = self.prompts()
        crashed = calls.index(self.calls_of("T-1")[0])
        again = calls[crashed + 1]  # the rule's one rerun: its own session goes on from where it stopped
        self.assertEqual(self.session(again), ("resume", self.session(calls[crashed])[1]))  # by its ID
        self.assertIn(factory_flow.WORLD_GO_ON, again)
        self.assertGreaterEqual(self.forge.reruns(), 1)  # the job the world ended was run again
        self.assertEqual([run.failures(s) for s in ("build", "checks")], [0, 0])
        self.assertEqual([(s.result, s.cause) for s in run.steps if s.step == "build"],
                         [("failed", runlog.WORLD), ("ok", "")])  # no lap through the build: the world's, then done

    async def test_red_checks_go_back_to_the_build_with_the_log_and_then_land(self):
        self.behave(T_1=["red"])
        async with self.worker:
            await self.current()
            run_id = await self.start("T-1")
            await self.answer(run_id, "approve-merge")
            await self.land(run_id)
            await self.ended(run_id)
        run = self.assert_landed(run_id, "T-1")
        first, fixed = self.calls_of("T-1")
        self.assertIn("FAILED tests/test_work.py::test_it - ci-red is in the tree", fixed)  # the failed jobs' log
        self.assertEqual(self.ran(run_id)[:8], ["start", "build", "gate", "bar", "open-pr", "checks", "build", "gate"])
        self.assertEqual((run.failures("checks"), self.forge.reruns()), (1, 1))  # re-run once before it counted
        self.assertNotIn("ci-red", self.on_main())

    async def test_a_finding_at_the_review_bar_goes_back_to_the_build_before_anything_is_pushed(self):
        self.behave(T_1=["review"])
        async with self.worker:
            await self.current()
            run_id = await self.start("T-1")
            await self.answer(run_id, "approve-merge")
            await self.land(run_id)
            await self.ended(run_id)
        run = self.assert_landed(run_id, "T-1")  # asked once, on the head the second review and the checks passed
        self.assertEqual(self.ran(run_id)[:7], ["start", "build", "gate", "bar", "build", "gate", "bar"])
        self.assertIn("`work/x.txt`: the work is unnamed. Fix: name it.", self.calls_of("T-1")[1])  # to the build
        self.assertEqual((run.failures("bar"), run.failures("checks")), (1, 0))

    async def test_a_build_sent_back_that_changes_nothing_asks_a_person_before_the_review_runs_again(self):
        self.behave(T_1=["review", "same"])
        async with self.worker:
            await self.current()
            run_id = await self.start("T-1")
            await self.watch(lambda: factory_flow.asks_again(runlog.get(run_id)) == "gate", "it asks at the gate", run_id)
            self.assertEqual(self.ran(run_id)[-4:], ["gate", "bar", "build", "gate"])
            self.assertEqual(len(self.calls_of("T-1", "review-code")), 1)  # the same tree is not reviewed again
            await self.result(await ops.answer_flow(self.client, self.settings, run_id, "gate", factory_flow.STOP))
            await self.ended(run_id)

    async def test_a_build_that_answers_a_finding_in_its_build_md_has_the_review_judge_the_answer(self):
        """No code changed, but what the gate reads did (the author's answer): it reviews again, and nobody is asked."""
        self.behave(T_1=["review", "answer"])
        async with self.worker:
            await self.current()
            run_id = await self.start("T-1")
            await self.answer(run_id, "approve-merge")
            await self.land(run_id)
            await self.ended(run_id)
        self.assert_landed(run_id, "T-1")
        self.assertEqual(self.ran(run_id)[:7], ["start", "build", "gate", "bar", "build", "gate", "bar"])
        self.assertEqual(len(self.calls_of("T-1", "review-code")), 2)
        self.assertIn("The finding stands", (outputs.folder(run_id, "build", 2) / "build.md").read_text())
        self.assertIn(str(outputs.folder(run_id, "build", 2) / "build.md"), self.calls_of("T-1", "review-code")[1])

    async def test_a_flaky_check_passes_on_its_re_run_with_no_lap_through_the_build(self):
        self.behave(T_1=["flaky"])
        async with self.worker:
            await self.current()
            run_id = await self.start("T-1")
            await self.answer(run_id, "approve-merge")
            await self.land(run_id)
            await self.ended(run_id)
        run = self.assert_landed(run_id, "T-1")
        self.assertEqual(self.ran(run_id).count("build"), 1)
        self.assertEqual(run.failures("checks"), 0)
        # once, on the pull request's head; the lane lands that head as it is (current with main, and green on its
        # re-run), so it is not tested again
        self.assertEqual(self.forge.reruns(), 1)

    async def test_a_conflict_in_the_lane_goes_back_to_the_sync_and_lands(self):
        self.behave(T_1=["shared"])
        async with self.worker:
            await self.current()
            run_id = await self.start("T-1")
            await self.answer(run_id, "approve-merge")
            await self.watch(lambda: self.lane_entry(run_id), "it is in the lane", run_id)
            self.main_moves("shared.txt", "the shared file\nmain was here\n")  # another change took the same line
            await self.land(run_id)
            self.assertEqual(self.lane_entry(run_id).outcome, "conflict")  # put out: git could not merge it
            await self.watch(lambda: self.lane_entry(run_id).state in lane_queue.WAITING or runlog.get(run_id).ended,
                             "it is in the lane again", run_id)
            await self.land(run_id)
            await self.ended(run_id)
        run = self.assert_landed(run_id, "T-1")
        ran = self.ran(run_id)
        self.assertEqual(ran[ran.index("landed"):][:7], ["landed", "sync", "gate", "bar", "open-pr", "checks", "evals"])
        self.assertEqual(ran.count("build"), 1)  # the work before was not done again
        self.assertEqual(self.on_main().count("was here"), 2)  # both sides kept
        self.assertTrue([s for s in run.steps if s.step == "approve-merge"][-1].auto)  # the yes still stands

    def main_moves(self, path: str, text: str) -> None:
        other = self.base / "elsewhere"
        if not other.exists():
            git("clone", "-q", str(self.base / "origin.git"), str(other), cwd=self.base)
        git("pull", "-q", "origin", "main", cwd=other)
        (other / path).write_text(text)
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "main moves", cwd=other)
        git("push", "-q", "origin", "HEAD:main", cwd=other)

    async def test_two_tasks_ready_at_once_land_one_after_the_other(self):
        async with self.worker:
            await self.current()
            one, two = await self.start("T-1"), await self.start("T-2")
            await self.answer(one, "approve-merge")
            await self.answer(two, "approve-merge")
            await self.land(one, two)
            await self.ended(one)
            await self.ended(two)
        for run_id, task in ((one, "T-1"), (two, "T-2")):
            self.assert_landed(run_id, task)
            self.assertEqual([len(self.calls_of(task, s)) for s in ("quick-change", "review-code")], [1, 1], task)
        first, second = self.lane_entry(one), self.lane_entry(two)
        git("fetch", "-q", "origin", cwd=self.repo)
        self.assertEqual(git_out("rev-list", "--first-parent", "-n", "2", "origin/main", cwd=self.repo).split(),
                         [second.landed, first.landed])  # one after the other, in the order of the yes, on main

    async def test_the_run_limit_makes_a_third_start_wait_for_a_place(self):
        self.behave(T_1=["wait"], T_2=["wait"], T_3=["wait"])
        self.toml.write_text(self.toml.read_text() + "max_parallel = 2\n")  # two run places here, whatever its cores
        async with self.worker:
            await self.current()
            runs = [await self.start(t) for t in ("T-1", "T-2", "T-3")]
            await self.watch(lambda: len(self.calls_of("T-1") + self.calls_of("T-2")) == 2, "two builds work", *runs)
            await self.watch(lambda: runlog.get(runs[2]).held == runlog.PLACE, "the third waits for a place", *runs)
            self.assertEqual(self.calls_of("T-3"), [])  # it has not begun
            for task in ("T-1", "T-2", "T-3"):
                (self.base / f"go-{task}").touch()
            for run_id in runs[:2]:  # answered, each goes on before the third: a resume before a new start
                await self.answer(run_id, "approve-merge")
            await self.land(*runs[:2])
            await self.answer(runs[2], "approve-merge")  # the third began once a place was free: a run waits on a person
            await self.land(runs[2])
            for run_id in runs:
                await self.ended(run_id)
        for run_id, task in zip(runs, ("T-1", "T-2", "T-3")):
            self.assert_landed(run_id, task)
            self.assertEqual([len(self.calls_of(task, s)) for s in ("quick-change", "review-code")], [1, 1], task)
        third = runlog.get(runs[2])
        built = min(runlog.parse_ts(s.begun) for s in third.steps if s.step == "build")  # its first step with code
        # a run keeps its place through its steps that need no code (name-in-pr, the bar's reads), until it waits on a
        # person: so the third works only once one of the first two is asked the merge question
        asked = min(runlog.parse_ts(s.begun) for r in runs[:2] for s in runlog.get(r).steps if s.step == "approve-merge")
        self.assertGreater(built, asked)


    async def test_two_changes_waiting_to_land_do_not_stop_a_third_task_from_working(self):
        async with self.worker:
            await self.current()
            waiting = [await self.start(t) for t in ("T-1", "T-2")]
            for run_id in waiting:
                await self.answer(run_id, "approve-merge")
            await self.watch(lambda: all(self.lane_entry(r) for r in waiting), "both wait for their landing", *waiting)
            await self.watch(lambda: all((step := runlog.get(r).open_step) is not None and step.step == "landed"
                                         for r in waiting), "both wait in the landing step", *waiting)  # one read each
            third = await self.start("T-3")
            await self.answer(third, "approve-merge")  # it worked to its approval while the two waited, holding none
            self.assertEqual([self.lane_entry(r).state for r in waiting], [lane_queue.QUEUED] * 2)  # still waiting
            await self.land(*waiting, third)
            for run_id in (*waiting, third):
                await self.ended(run_id)
        for run_id, task in zip((*waiting, third), ("T-1", "T-2", "T-3")):
            self.assert_landed(run_id, task)

    async def test_a_change_put_out_of_the_lane_takes_a_place_again_before_its_sync_works(self):
        self.behave(T_1=["shared"], T_2=["wait"], T_3=["wait"])
        self.toml.write_text(self.toml.read_text() + "max_parallel = 2\n")  # two run places here, whatever its cores
        async with self.worker:
            await self.current()
            one = await self.start("T-1")
            await self.answer(one, "approve-merge")
            await self.watch(lambda: self.lane_entry(one), "it is in the lane", one)
            others = [await self.start(t) for t in ("T-2", "T-3")]  # they take both places while T-1 waits to land
            await self.watch(lambda: len(self.calls_of("T-2") + self.calls_of("T-3")) == 2, "two builds work", one, *others)
            self.main_moves("shared.txt", "the shared file\nmain was here\n")
            await self.land(one)  # put out: a conflict, back to its sync, which needs a place
            await self.watch(lambda: runlog.get(one).held == runlog.PLACE, "the sync waits for a place", one, *others)
            self.assertNotIn("sync", self.ran(one))
            for task in ("T-2", "T-3"):
                (self.base / f"go-{task}").touch()
            for run_id in others:
                await self.answer(run_id, "approve-merge")
            await self.watch(lambda: self.lane_entry(one).state in lane_queue.WAITING, "it is in the lane again", one)
            await self.land(one, *others)
            for run_id in (one, *others):
                await self.ended(run_id)
        for run_id, task in zip((one, *others), ("T-1", "T-2", "T-3")):
            self.assert_landed(run_id, task)


def stop_leftovers() -> None:
    """Stop what a failed scenario left running under this test (a step still waiting for the lane or for CI, an agent
    waiting for its go): it would keep the test process alive for its whole wait."""
    table = host.process_table()
    mine, grew = {os.getpid()}, True
    while grew:
        kids = {p for p, info in table.items() if info.ppid in mine and not info.zombie} - mine
        grew = bool(kids)
        mine |= kids
    for pid in mine - {os.getpid()}:
        if "python" in table[pid].name.lower():  # a step's command or the stand-in agent; never the server's watcher
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGTERM)


def git_out(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout
