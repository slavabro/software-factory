"""Running a process step by step (sfactory/flow.py, runlog.py): the plan, the deterministic actions before and after
an agent, checks with on_fail, human exits, the run log, spend per step, one setting changed and published as a PR.
Every repo, transcript and `gh` here is local and synthetic.
Run: python3 -m unittest discover -s tests"""

import contextlib
import copy
import datetime as dt
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # test_cost's fixtures

from sfactory import agentsession, config, cost, flow, flowstats, identity, outputs, runlog, runner, sdlc, usage  # noqa: E402

SHOP = "local/shop"  # make_project's id: its origin is a local path, so the checkout's folder names it
from test_cost import Sandbox, at, turn, typed  # noqa: E402
from test_runlog import write_run  # noqa: E402

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]

BLOCKS = {
    "design.toml": 'kind = "agent"\nname = "Design"\ndoes = "Designs a task."\nskill = "design-task"\n'
                   'runs_in = ["session", "engine"]\n',
    "build.toml": 'kind = "agent"\nname = "Build"\ndoes = "Builds a task."\nskill = "implement-feature"\n'
                  'runs_in = ["session", "engine"]\n',
}
FEATURE = {
    "name": "Feature delivery", "description": "Design, approve, build, verify.", "runs_in": ["session"],
    "triggers": [{"manual": True}],
    "steps": [
        {"id": "design", "block": "repo:design", "stage": "Design",
         "before": [{"name": "task is ready", "script": "scripts/ready.sh", "args": ["first"]}],
         "after": [{"name": "note it", "run": "echo after-$FACTORY_STEP-$FACTORY_ATTEMPT >> hooks.log"}]},
        {"id": "approve", "block": "factory:approve", "exits": {"changes": "design", "rejected": "end"}},
        {"id": "build", "block": "repo:build", "stage": "Build", "model": "sonnet",
         "after": [{"name": "soft check", "run": "exit 4", "blocking": False}]},
        {"id": "verify", "block": "factory:verify", "on_fail": {"back_to": "build"}},
    ],
}
READY = '#!/bin/sh\necho "ready $FACTORY_RUN $FACTORY_STEP $FACTORY_PHASE $FACTORY_SUBJECT $1" >> hooks.log\n'


def git(*args: str, cwd: Path) -> str:
    return subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def make_project(base: Path, processes: dict | None = None, toml: str = "") -> Path:
    """A repo cloned from a bare origin whose main holds the project's SDLC, skills and a hook script."""
    origin, seed = base / "origin.git", base / "seed"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    files = {
        ".factory.toml": toml or '[verify]\ncommands = ["test -f built"]\n',
        ".gitignore": "hooks.log\nbuilt\n",
        "scripts/ready.sh": READY,
        ".claude/skills/design-task/SKILL.md": "---\nname: design-task\ndescription: x\n---\n",
        ".claude/skills/implement-feature/SKILL.md": "---\nname: implement-feature\ndescription: x\n---\n",
        **{f".factory/blocks/{k}": v for k, v in BLOCKS.items()},
        **{f".factory/processes/{k}.json": json.dumps(v, indent=2) + "\n"
           for k, v in (processes or {"feature": FEATURE}).items()},
    }
    for rel, text in files.items():
        (seed / rel).parent.mkdir(parents=True, exist_ok=True)
        (seed / rel).write_text(text)
    (seed / "scripts/ready.sh").chmod(0o755)
    git("add", "-A", cwd=seed)
    git("commit", "-qm", "seed", cwd=seed)
    git("remote", "add", "origin", str(origin), cwd=seed)
    git("push", "-q", "origin", "main", cwd=seed)
    repo = base / "shop"  # its id: local/shop (its origin is a local path)
    subprocess.run(["git", "clone", "-q", str(origin), str(repo)], check=True)
    for key, value in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
        git("config", key, value, cwd=repo)  # CI runners have no git identity of their own
    return repo


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        # its own state folder: the run log, and the worktrees and logs named after its runs, together
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state")})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        self.tmp.cleanup()


class PlanTests(Base):
    def test_the_plan_is_the_steps_in_order_with_how_each_runs(self):
        repo = make_project(self.base)
        project = sdlc.load(config.load(repo))
        self.assertEqual(sdlc.check(config.load(repo)).errors, [])
        entries = flow.plan(project, "feature")
        self.assertEqual([(e["id"], e["kind"]) for e in entries],
                         [("design", "agent"), ("approve", "human"), ("build", "agent"), ("verify", "script")])
        design, approve, build, verify = entries
        # the resolved model (the catalog's): a session runs this step in the conversation, the engine on that model
        self.assertEqual((design["skill"], design["runs"], design["model"]), ("design-task", "conversation", "sonnet"))
        self.assertEqual((build["skill"], build["runs"], build["model"]), ("implement-feature", "subagent", "sonnet"))
        self.assertEqual(build["settings"]["model"], {"value": "sonnet", "from": "step"})
        self.assertEqual(design["before"][0]["script"], "scripts/ready.sh")
        self.assertEqual(verify["commands"], ["test -f built"])  # from .factory.toml [verify]
        self.assertEqual(approve["asks"], "always")
        # the project's own, and the factory's incident flow's (an action flow every project has)
        self.assertLessEqual({"design-task", "implement-feature", "factory:fill-template"}, flow.stage_skills(project))  # and the shipped flows' own

    def test_actions_are_validated_and_their_scripts_must_exist_and_run(self):
        bad = json.loads(json.dumps(FEATURE))
        bad["steps"][0]["before"] = [{"run": "x", "script": "y"}, {"script": "/etc/passwd"}, {"script": "a/../b"},
                                     {"run": ""}, {"script": "s.sh", "args": "no"}, {"run": "x", "blocking": "yes"},
                                     {"run": "x", "timeout_seconds": 0}, {"run": "x", "when": "always"}]
        bad["steps"][2]["after"] = [{"script": "scripts/missing.sh"}, {"script": "scripts/plain.sh"}]
        repo = make_project(self.base, {"feature": bad})
        (repo / "scripts/plain.sh").write_text("echo\n")  # not executable
        errors = "\n".join(sdlc.check(config.load(repo)).errors)
        for needle in ("exactly one of `run`", "a path inside the repo", "before[3].run: must be a command line",
                       "args: a list of strings", "blocking: must be true or false", "timeout_seconds",
                       "unknown key `when`", "script `scripts/missing.sh` not found",
                       "script `scripts/plain.sh` is not executable"):
            self.assertIn(needle, errors)

    def test_a_script_or_command_that_reads_a_variable_the_factory_no_longer_sets_is_named(self):
        old = json.loads(json.dumps(FEATURE))
        old["steps"][0]["before"] = [{"script": "scripts/legacy.sh"}, {"script": "scripts/fine.sh"},
                                     {"run": 'test -n "$FACTORY_TASK"'}]
        repo = make_project(self.base, {"feature": old})
        for name, body in (("legacy", 'task="${FACTORY_TASK:-}"\n'),
                           ("fine", 'db="$FACTORY_TASKS_DB"; s="$FACTORY_SUBJECT"\n')):  # another name, and the new one
            (repo / "scripts" / f"{name}.sh").write_text("#!/bin/sh\n" + body)
            (repo / "scripts" / f"{name}.sh").chmod(0o755)
        (repo / ".factory/blocks").mkdir(parents=True, exist_ok=True)
        (repo / ".factory/blocks/legacy.toml").write_text(
            'kind = "script"\nname = "Legacy"\ndoes = "Reads the old name."\nrun = ["echo $FACTORY_TASK"]\n'
            'runs_in = ["session", "engine"]\n')
        errors = sdlc.check(config.load(repo)).errors
        said = "\n".join(errors)
        self.assertIn("script `scripts/legacy.sh` reads $FACTORY_TASK, which the factory no longer sets: use "
                      "FACTORY_SUBJECT, with FACTORY_TARGET set to `task`", said)
        self.assertIn("before command reads $FACTORY_TASK", said)
        self.assertIn("legacy.toml: a command reads $FACTORY_TASK", said)
        self.assertNotIn("fine.sh", said)  # FACTORY_TASKS_DB and FACTORY_SUBJECT are not the retired name

    def test_a_run_keeps_its_event_data_and_depth(self):
        run = runlog.start(SHOP, "/x", "feature", event="pr.merged", data={"pr": "7"}, depth=2)
        got = runlog.get(run.id)
        self.assertEqual((got.event, got.data, got.depth), ("pr.merged", {"pr": "7"}, 2))
        runlog.set_root(run.id, "/y")
        self.assertEqual(runlog.get(run.id).root, "/y")

    def test_the_library_is_a_project_of_its_own_holding_nothing_of_any_project(self):
        with flow.at_library() as library:
            self.assertEqual(library.cfg.project, "")
            self.assertFalse((library.cfg.root / ".factory").exists())
            self.assertEqual([b for b in library.blocks.values() if sdlc.guidance_path(library, b)], [])
            self.assertEqual(library.cfg.review, config.Config(root=library.cfg.root).review)
            self.assertEqual(library.cfg.agent_allowed_tools, list(config.DEFAULT_ALLOWED_TOOLS))
            self.assertEqual(library.catalog.models, sdlc.load_catalog().models)
            self.assertIn("feature-delivery", library.processes)
            library.processes["caller"] = {
                "name": "Caller", "runs_in": ["session", "engine"], "triggers": [{"manual": True}],
                "steps": [{"id": "ok", "block": "factory:approve", "asks": "until-trusted",
                           "trusted_since": "2026-01-01"},
                          {"id": "health", "block": "factory:flow", "flow": "doctor"}]}
            with mock.patch.object(runlog, "trust_lost", side_effect=AssertionError("read a run log")):
                entries = flow.plan(library, "caller")
            called = [e for e in entries if e["calls"]]
            self.assertEqual([e["home"] for e in called],
                             [("doctor", e["id"]) for e in flow.plan(library, "doctor")])
            self.assertEqual(entries[0]["trusted_since"], "2026-01-01")
            self.assertNotIn("trust_lost", entries[0])

    def test_a_session_cant_run_a_script_that_announces(self):
        entries = [{"id": "a", "kind": "script", "announce": "x.done"}, {"id": "b", "kind": "script", "announce": ""},
                   {"id": "c", "kind": "agent"}]
        self.assertEqual(len(flow.session_problems(entries)), 1)


class RunTests(Base):
    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base)
        self.log = self.repo / "hooks.log"

    @contextlib.contextmanager
    def merged(self):
        with flow.at_ref(self.repo, "origin/main") as project:
            yield project

    def test_the_merge_page_shows_what_its_step_is_given_in_order_under_the_makers_names(self):
        """The merge brief's sections are its step's inputs in the flow's order, each named as the step that made it:
        a record a flow adds to its merge step is shown with no change to the page's code."""
        from sfactory import cli, config as config_mod

        run = runlog.start(SHOP, str(self.repo), "feature-delivery")
        with self.merged() as p:
            names = {e["id"]: e["name"] for e in flow.plan(p, "feature-delivery")}
        shown = cli.shown_inputs(config_mod.load(self.repo), run, "report-merge")
        self.assertEqual(shown, [("checks", names["checks"]), ("looks", names["look"]), ("evals", names["evals"]),
                                 ("review", names["bar"])])

    def test_a_whole_run_with_actions_a_human_loop_and_a_check_that_goes_back(self):
        run = runlog.start(SHOP, str(self.repo), "feature", target="task", subject="T-7", session="s9")
        with self.merged() as p:
            nxt = flow.advance(p, run)
            self.assertEqual((nxt["step"]["id"], nxt["how"], nxt["attempt"]), ("design", "conversation", 1))
            with self.assertRaisesRegex(flow.FlowError, "next step is `design`"):
                flow.begin(p, run.id, "build")
            began = flow.begin(p, run.id, "design", model="opus")
            self.assertTrue(began["ok"])
            self.assertEqual([(h["name"], h["kind"], h["code"]) for h in began["hooks"]], [("task is ready", "script", 0)])
            self.assertIn(f"ready {run.id} design before T-7 first", self.log.read_text())
            self.assertTrue(flow.end(p, run.id, "design", "ok")["ok"])
            self.assertIn("after-design-1", self.log.read_text())
            # the principal asks for changes: back to design, a second attempt
            self.assertEqual(flow.advance(p, runlog.get(run.id))["how"], "ask")
            flow.answer(p, run.id, "approve", "changes")
            nxt = flow.advance(p, runlog.get(run.id))
            self.assertEqual((nxt["step"]["id"], nxt["attempt"]), ("design", 2))
            flow.begin(p, run.id, "design", model="opus")
            flow.end(p, run.id, "design", "ok")
            self.assertIn("after-design-2", self.log.read_text())
            flow.answer(p, run.id, "approve", "approved")
            nxt = flow.advance(p, runlog.get(run.id))
            self.assertEqual((nxt["step"]["id"], nxt["how"], nxt["step"]["model"]), ("build", "subagent", "sonnet"))
            self.assertEqual(flow.begin(p, run.id, "build", model="opus")["model"], "sonnet")  # its own model wins
            ended = flow.end(p, run.id, "build", "ok")
            self.assertTrue(ended["ok"])  # a non-blocking action failed: recorded, the step stays ok
            self.assertEqual(ended["hooks"][0]["code"], 4)
            # verify fails (nothing built), goes back to build once, then passes
            self.assertFalse(flow.execute(p, run.id, "verify")["ok"])
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "build")
            flow.begin(p, run.id, "build")
            (self.repo / "built").write_text("yes\n")
            flow.end(p, run.id, "build", "ok")
            self.assertTrue(flow.execute(p, run.id, "verify")["ok"])
            self.assertEqual(flow.advance(p, runlog.get(run.id)), {"state": "done", "result": "ok", "run": run.id, "events": []})
        done = runlog.get(run.id)
        self.assertEqual(done.result, "ok")
        self.assertEqual([(s.step, s.attempt, s.result, s.model) for s in done.steps], [
            ("design", 1, "ok", "opus"), ("approve", 1, "changes", ""), ("design", 2, "ok", "opus"),
            ("approve", 2, "approved", ""), ("build", 1, "ok", "sonnet"), ("verify", 1, "failed", ""),
            ("build", 2, "ok", "sonnet"), ("verify", 2, "ok", "")])
        actions = runlog.hooks(run.id)
        self.assertEqual([(a["phase"], a["name"], a["code"]) for a in actions][:3],
                         [("before", "task is ready", 0), ("after", "note it", 0), ("before", "task is ready", 0)])
        self.assertTrue(any(a["phase"] == "run" and a["name"] == "test -f built" and a["code"] == 1 for a in actions))
        self.assertNotIn("output", json.dumps(actions))  # codes and times only

    def test_an_agent_step_blocked_on_a_question_waits_with_it_open_and_the_answer_goes_back_to_it(self):
        from sfactory import brief
        run = runlog.start(SHOP, str(self.repo), "feature", target="task", subject="T-7", session="s9")
        with self.merged() as p:
            flow.begin(p, run.id, "design", model="opus")
            self.assertIsNone(flow.waiting(p, runlog.get(run.id)))  # an agent at work waits for nobody
            for _ in range(2):  # asked again (the engine's retry): one question
                flow.wait_for_person(run.id, "design", p, question="Which table is the source?")
            item = flow.waiting(p, runlog.get(run.id))
            self.assertEqual((item["step"], item["outcomes"], item["question"]),
                             ("design", ["answered"], "Which table is the source?"))
            self.assertEqual([i["run"] for i in brief.waiting()], [run.id])  # its kept brief lists it
            self.assertEqual(flow.answer_prompt(run.id, "design"), "")  # nothing to give it yet
            with self.assertRaisesRegex(flow.FlowError, "your answer is its words"):
                flow.answer(p, run.id, "design", "answered")
            said = "The orders table" + ", and why" * 1_000  # a person's words are kept whole, however many
            flow.answer(p, run.id, "design", "answered", who="cli", person=True, note=said)
            with self.assertRaisesRegex(flow.FlowError, "asks nothing"):
                flow.answer(p, run.id, "design", "answered", who="cli", person=True, note="Another")
            self.assertIsNone(flow.waiting(p, runlog.get(run.id)))
            self.assertEqual(brief.waiting(), [])
            self.assertIn(f"The person answered:\n\n{said}", flow.answer_prompt(run.id, "design"))
            self.assertEqual(runlog.get(run.id).open_step.step, "design")  # the same step goes on
            flow.end(p, run.id, "design", "ok")
            self.assertEqual(flow.answer_prompt(run.id, "design"), "")
        [row] = [s for s in runlog.get(run.id).steps]
        self.assertEqual((row.step, row.attempt, row.result), ("design", 1, "ok"))
        self.assertIn(f"asked “Which table is the source?”, answered “{said}”", runlog.outputs(run.id)[0]["note"])

    def test_a_budget_question_an_earlier_build_asked_is_still_answered_continue_or_stop(self):
        """Nothing asks it now (no wall time bounds a step); one asked before stays answerable, and its wait is the
        person's."""
        old = "This step used its 45-minute time budget across its tries in this run and was stopped where it was."
        run = runlog.start(SHOP, str(self.repo), "feature", target="task", subject="T-7", session="s9")
        with self.merged() as p:
            flow.begin(p, run.id, "design")
            agentsession.ask(run.id, "design", old, agentsession.OVER_BUDGET)
            item = flow.waiting(p, runlog.get(run.id))
            self.assertEqual(item["outcomes"], ["continue", "stop"])
            self.assertIn("45-minute time budget", item["question"])
            with self.assertRaisesRegex(flow.FlowError, "an answer is one of continue, stop"):
                flow.answer(p, run.id, "design", "answered", note="go on")
            flow.answer(p, run.id, "design", "continue", who="cli", person=True)
            self.assertTrue(flow.answer_prompt(run.id, "design").startswith("You were stopped where you were"))
            self.assertEqual(runlog.get(run.id).open_step.step, "design")  # the same step goes on, in its session
            [waited] = [h for h in runlog.hooks(run.id) if h["phase"] == runlog.WAITED]
            self.assertEqual((waited["seq"], waited["kind"]), (runlog.get(run.id).open_step.seq, "person"))
            self.assertEqual(list(runlog.waits(SHOP)), [(run.id, waited["seq"])])
            # past it again, and this time the person says stop: the step fails, class budget, and the run ends
            agentsession.ask(run.id, "design", old, agentsession.OVER_BUDGET)
            flow.answer(p, run.id, "design", "stop", who="cli", person=True)
            self.assertEqual(flow.advance(p, runlog.get(run.id))["state"], "done")
        done = runlog.get(run.id)
        self.assertEqual(([(s.step, s.result, s.cause) for s in done.steps], done.result),
                         ([("design", "failed", runlog.BUDGET)], "failed"))
        self.assertIn("said stop", runlog.outputs(run.id)[0]["note"])

    def test_a_session_step_blocked_on_a_question_waits_and_its_answer_goes_back_to_the_conversation(self):
        run = runlog.start(SHOP, str(self.repo), "feature", target="task", subject="T-7", session="s9")
        with self.merged() as p:
            flow.begin(p, run.id, "design", model="opus")
            with self.assertRaisesRegex(flow.FlowError, "--question"):
                flow.block(p, run.id, "design", " ")
            self.assertEqual(flow.block(p, run.id, "design", "Which table?")["result"], "blocked")
            nxt = flow.session_next(p, runlog.get(run.id))
            self.assertEqual((nxt["step"]["id"], nxt["open"], nxt["asks"]), ("design", True, "Which table?"))
            self.assertEqual(flow.waiting(p, runlog.get(run.id))["outcomes"], ["answered"])
            flow.answer(p, run.id, "design", "answered", who="cli", person=True, note="Orders")
            nxt = flow.session_next(p, runlog.get(run.id))
            self.assertIn("The person answered:\n\nOrders", nxt["answered"])
            flow.end(p, run.id, "design", "ok")
        self.assertEqual([(s.step, s.result) for s in runlog.get(run.id).steps], [("design", "ok")])

    def test_an_agent_step_that_returned_no_result_fails_with_the_contracts_cause_and_ends_the_run(self):
        run = runlog.start(SHOP, str(self.repo), "feature", target="task", subject="T-7", session="s9")
        with self.merged() as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "failed", "no result", cause=runlog.CONTRACT)
            self.assertEqual(flow.advance(p, runlog.get(run.id))["state"], "done")
        done = runlog.get(run.id)
        self.assertEqual(([(s.step, s.result, s.cause) for s in done.steps], done.result),
                         ([("design", "failed", runlog.CONTRACT)], "failed"))

    def test_a_kept_tree_goes_by_state_held_newest_or_pinned_never_by_a_count(self):
        def tree(users: int = 0):
            return flow._Tree(folder=mock.Mock(), project="p", users=users)
        trees = {("/a", "c1"): tree(), ("/a", "c2"): tree(users=1), ("/a", "c3"): tree(), ("/a", "c4"): tree(),
                 ("/b", "d1"): tree(), ("/b", "d2"): tree()}
        self.assertEqual(flow._unwanted(trees, {"/a": {"c3"}}), [("/a", "c1"), ("/b", "d1")])  # c2 held, c3 pinned
        many = {("/a", f"c{n}"): tree() for n in range(50)}
        self.assertEqual(len(flow._unwanted(many, {"/a": {f"c{n}" for n in range(49)}})), 0)  # every one pinned stays

    def test_a_blocking_action_that_fails_fails_the_step_and_ends_the_run(self):
        strict = json.loads(json.dumps(FEATURE))
        strict["steps"][0]["before"] = [{"name": "gate", "run": "echo no >&2; exit 3"}]
        repo = make_project(self.base / "strict", {"feature": strict})
        run = runlog.start(SHOP, str(repo), "feature")
        with flow.at_ref(repo, "origin/main") as p:
            began = flow.begin(p, run.id, "design")
            self.assertFalse(began["ok"])
            self.assertEqual(began["hooks"][0]["excerpt"], "no")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["result"], "failed")
        # why it failed is kept with the step, in a line a person reads: the check, its exit code, what it printed
        self.assertEqual([o["note"] for o in runlog.outputs(run.id)], ["`gate` failed (exit 3):\nno"])
        self.assertIn("note: `gate` failed (exit 3):\nno", flow.outputs_text(runlog.get(run.id)))

    def test_check_runs_the_after_actions_leaving_the_step_open_and_end_does_not_run_them_again(self):
        strict = json.loads(json.dumps(FEATURE))
        strict["steps"][0]["after"] = [{"name": "gate", "run": "test -f fixed || { echo 'fixed is missing'; exit 3; }"}]
        repo = make_project(self.base / "strict", {"feature": strict})
        run = runlog.start(SHOP, str(repo), "feature")
        with flow.at_ref(repo, "origin/main") as p:
            flow.begin(p, run.id, "design")
            first = flow.check(p, run.id, "design", attempt=1)
            self.assertEqual((first["ok"], first["asks"]), (False, ""))  # a first cause: back to the agent
            self.assertEqual(first["why"], "`gate` failed (exit 3):\nfixed is missing")
            self.assertIn("The check `gate` ran after you said you were done and failed (exit 3)", first["feedback"])
            self.assertIn("fixed is missing", first["feedback"])
            self.assertEqual(runlog.get(run.id).open_step.step, "design")  # still open: the agent may fix it
            (repo / "fixed").write_text("yes\n")
            second = flow.check(p, run.id, "design", attempt=1)
            self.assertEqual((second["ok"], second["why"], second["feedback"]), (True, "", ""))
            ended = flow.end(p, run.id, "design", "ok", attempt=1, checked=True)
            self.assertEqual((ended["ok"], ended["hooks"]), (True, []))  # checked: not run a third time
        self.assertEqual([(h["phase"], h["name"], h["code"]) for h in runlog.hooks(run.id)],
                         [("before", "task is ready", 0), ("after", "gate", 3), ("after", "gate", 0)])

    def test_a_check_that_fails_the_same_way_twice_asks_naming_both_tries(self):
        strict = json.loads(json.dumps(FEATURE))
        strict["steps"][0]["after"] = [{"name": "gate", "run": "echo 'fixed is missing'; exit 3"}]
        repo = make_project(self.base / "strict", {"feature": strict})
        run = runlog.start(SHOP, str(repo), "feature")
        with flow.at_ref(repo, "origin/main") as p:
            flow.begin(p, run.id, "design")
            self.assertEqual(flow.check(p, run.id, "design", attempt=1)["asks"], "")
            asks = flow.check(p, run.id, "design", attempt=1)["asks"]
            self.assertIn("`design` failed the same way again", asks)
            self.assertIn("fixed is missing", asks)
            nxt = flow.advance(p, runlog.get(run.id))
            self.assertEqual((nxt["step"]["id"], nxt["how"], nxt["outcomes"]), ("design", "ask", ["continue", "stop"]))

    def test_a_session_that_repeats_a_failing_call_is_a_cause_once_then_asks(self):
        """The session's record says it made a failing call again with nothing changed (agentresult.Repeats): a cause
        under the one rule, as a failing check is. The first time the session goes on, told; the same again asks."""
        run = runlog.start(SHOP, str(self.repo), "feature")
        fact = "`Bash pytest -x` failed the same way twice with nothing changed between: 1 failed"
        with self.merged() as p:
            flow.begin(p, run.id, "design")
            self.assertEqual(flow.stuck(run.id, "design", fact), "")
            asks = flow.stuck(run.id, "design", fact)
            self.assertIn("`design` failed the same way again", asks)
            self.assertIn("pytest -x", asks)
            nxt = flow.advance(p, runlog.get(run.id))
            self.assertEqual((nxt["step"]["id"], nxt["how"], nxt["outcomes"]), ("design", "ask", ["continue", "stop"]))

    def test_a_failed_checks_reason_is_its_excerpt_and_says_where_the_whole_is(self):
        log = self.base / "log.txt"
        env = {**os.environ}
        failed = flow.run_action(self.base, {"name": "gate", "run": "for n in $(seq 1 300); do echo line $n; done; exit 2"},
                                 env, log, lines=10)
        why = flow._why([failed])
        self.assertEqual(why.splitlines()[:2], ["`gate` failed (exit 2):", f"(last 10 of 300 lines; whole: {log})"])
        self.assertTrue(why.endswith("line 291\nline 292\nline 293\nline 294\nline 295\nline 296\nline 297\n"
                                     "line 298\nline 299\nline 300"))
        self.assertEqual(why.split(":\n", 1)[1], failed["excerpt"])  # one excerpt, made when the command ended
        self.assertEqual(flow._why([{"name": "gate", "code": 2, "blocking": True, "excerpt": ""}]), "`gate` failed (exit 2)")
        self.assertEqual(flow._why([{"name": "soft", "code": 2, "blocking": False, "excerpt": "x"}]), "")

    def test_what_a_failure_is_shown_by_keeps_the_line_that_names_it_however_long_the_output(self):
        env = {**os.environ}
        script = "echo 'FAIL: test_total (t.T)'; seq 1 400; exit 3"  # the line that names it is far above the end
        failed = flow.run_action(self.base, {"name": "gate", "run": script}, env, self.base / "log.txt", lines=5)
        shown = flow.failure_text([failed])
        self.assertIn("FAIL: test_total (t.T)", shown)
        self.assertIn("400", shown)
        self.assertNotIn("tail", failed)  # no cut kept beside the excerpt

    def test_a_check_that_fails_is_told_with_the_lines_that_name_the_failure_first(self):
        strict = json.loads(json.dumps(FEATURE))
        strict["steps"][0]["after"] = [{"name": "gate", "run": "echo 'FAIL: test_total (t.T)'; seq 1 400; exit 3"}]
        repo = make_project(self.base / "strict", {"feature": strict}, toml="[logs]\nexcerpt_lines = 5\n")
        run = runlog.start(SHOP, str(repo), "feature")
        with flow.at_ref(repo, "origin/main") as p:
            flow.begin(p, run.id, "design")
            first = flow.check(p, run.id, "design", attempt=1)
        log = outputs.folder(run.id, "design", 1) / "after-log.txt"
        self.assertIn(f"(5 of 401 lines: the 1 that name a failure, then the last 4; whole: {log})", first["feedback"])
        self.assertIn("FAIL: test_total (t.T)\n…\n397\n398\n399\n400", first["feedback"])
        self.assertEqual(first["why"].splitlines()[1:3], [f"(5 of 401 lines: the 1 that name a failure, then the "
                                                          f"last 4; whole: {log})", "FAIL: test_total (t.T)"])
        self.assertTrue(log.read_text().startswith("$ gate\nFAIL: test_total"))

    def test_a_reason_the_caller_knows_is_kept_as_the_failed_steps_note(self):
        run = runlog.start(SHOP, str(self.repo), "feature")
        with self.merged() as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "failed", "the agent was refused 1 command it needed")
        self.assertEqual([o["note"] for o in runlog.outputs(run.id)], ["the agent was refused 1 command it needed"])

    def test_a_check_that_fails_the_same_way_again_asks_and_a_rejection_ends_it(self):
        run = runlog.start(SHOP, str(self.repo), "feature")
        with self.merged() as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            flow.answer(p, run.id, "approve", "rejected")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["result"], "rejected")
        run = runlog.start(SHOP, str(self.repo), "feature")
        with self.merged() as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            flow.answer(p, run.id, "approve", "approved")
            for _ in range(2):
                flow.begin(p, run.id, "build")
                flow.end(p, run.id, "build", "ok")
                flow.execute(p, run.id, "verify")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["how"], "ask")
            flow.answer(p, run.id, "verify", "stop", who="cli", person=True)
            self.assertEqual(runlog.get(run.id).result, "stopped")

    def test_a_script_that_fails_stops_the_flow_or_carries_on_as_it_says(self):
        for on_fail, result in (("stop", "failed"), ("continue", "ok")):
            proc = json.loads(json.dumps(FEATURE))
            proc["steps"][3]["on_fail"] = on_fail
            git("checkout", "-q", "-B", "main", cwd=self.repo)
            (self.repo / ".factory/processes/feature.json").write_text(json.dumps(proc, indent=2) + "\n")
            git("commit", "-qam", f"verify: {on_fail}", cwd=self.repo)
            git("push", "-q", "origin", "main", cwd=self.repo)
            run = runlog.start(SHOP, str(self.repo), "feature")
            with self.merged() as p:
                flow.begin(p, run.id, "design")
                flow.end(p, run.id, "design", "ok")
                flow.answer(p, run.id, "approve", "approved")
                flow.begin(p, run.id, "build")
                flow.end(p, run.id, "build", "ok")
                done = flow.execute(p, run.id, "verify")  # `built` doesn't exist: the check fails
                self.assertFalse(done["ok"])
                self.assertEqual(flow.advance(p, runlog.get(run.id))["result"], result, on_fail)

    def test_a_human_step_that_never_asks_passes_on_its_own(self):
        quiet = json.loads(json.dumps(FEATURE))
        quiet["steps"][1]["asks"] = "never"
        repo = make_project(self.base / "quiet", {"feature": quiet})
        run = runlog.start(SHOP, str(repo), "feature")
        with flow.at_ref(repo, "origin/main") as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "build")
        self.assertEqual(runlog.get(run.id).steps[1].result, "approved")

    def test_runs_read_the_merged_process_not_the_checkout(self):
        changed = json.loads(json.dumps(FEATURE))
        changed["steps"][2]["model"] = "haiku"
        (self.repo / ".factory/processes/feature.json").write_text(json.dumps(changed))
        with self.merged() as p:
            self.assertEqual(flow.plan(p, "feature")[2]["model"], "sonnet")
            self.assertEqual(p.cfg.project, identity.of(self.repo))  # the extracted tree keeps its repository's id

    def test_settings_read_at_a_commit_belong_to_its_repository(self):
        repo = make_project(self.base / "own", toml='[[budgets]]\nproject = "local/shop"\nmonthly_spend_usd = 5\n'
                                                     '[ci]\norder = ["pool"]\n[ci.targets.pool]\nkind = "pool"\n')
        with flow.at_ref(repo, "origin/main") as p:
            self.assertEqual([b.project for b in p.cfg.cost.budgets], [SHOP])  # not the extracted folder's
            self.assertEqual(p.cfg.ci.targets["pool"].label, "shop-ci")

    def test_a_session_run_works_in_a_worktree_and_branch_of_its_own_as_an_engine_run_does(self):
        cfg = config.load(self.repo)
        state, main_before = self.base / "state", git("rev-parse", "main", cwd=self.repo)
        with mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(state)}):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(sdlc.main(["run", "start", "feature"], cfg), 0)
            started = json.loads(buf.getvalue())
            rid = started["run"]
            place = runner.run_place(state, SHOP, "feature", rid)  # the engine names its runs' places with it too
            self.assertEqual((started["root"], started["branch"]), (str(place.worktree), f"factory/flow-feature/{rid}"))
            self.assertEqual(runlog.get(rid).root, str(place.worktree))
            self.assertEqual(git("rev-parse", "--abbrev-ref", "HEAD", cwd=place.worktree), place.branch)
            with flow.at_ref(self.repo, "origin/main") as p:
                flow.begin(p, rid, "design")
                (place.worktree / "design.md").write_text("# plan\n")
                self.assertTrue(flow.end(p, rid, "design", "ok")["ok"])
        self.assertEqual(git("rev-parse", "--abbrev-ref", "HEAD", cwd=self.repo), "main")  # the checkout is not moved
        self.assertIn("design.md", git("show", "--name-only", "--format=", place.branch, cwd=self.repo))
        self.assertEqual(git("rev-parse", "main", cwd=self.repo), main_before)
        self.assertNotIn("design.md", git("show", "--name-only", "--format=", "main", cwd=self.repo))

    def test_the_cli_drives_a_run_with_json_and_exit_codes(self):
        cfg = config.load(self.repo)

        def call(*argv):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                code = sdlc.main(list(argv), cfg)
            return code, json.loads(buf.getvalue()) if buf.getvalue().strip().startswith(("{", "[")) else buf.getvalue()

        code, started = call("run", "start", "feature", "--session", "s1")
        self.assertEqual((code, started["next"]["step"]["id"]), (0, "design"))
        rid = started["run"]
        code, refused = call("run", "start", "feature")  # one at a time: refused, and says so by its exit code
        self.assertEqual((code, refused), (1, ""))
        code, began = call("run", "begin", rid, "design", "--model", "opus")
        self.assertEqual((code, began["ok"], began["next"]["open"]), (0, True, True))
        code, ended = call("run", "end", rid, "design", "--result", "ok")
        self.assertEqual((code, ended["next"]["how"]), (0, "ask"))
        code, _ = call("run", "answer", rid, "approve", "approved")
        code, _ = call("run", "begin", rid, "build")
        code, _ = call("run", "end", rid, "build", "--result", "ok")
        code, verified = call("run", "exec", rid, "verify")
        self.assertEqual((code, verified["ok"], verified["next"]["step"]["id"]), (1, False, "build"))
        code, status = call("run", "status", rid)
        self.assertEqual((status["subject"], status["session"], len(status["steps"]), status["billing"]),
                         ("", "s1", 4, "plan"))
        code, stopped = call("run", "stop", rid)
        self.assertEqual(stopped["result"], "stopped")
        self.assertEqual(call("run", "next", "nope")[0], 1)
        code, given = call("run", "start", "feature", "--data", "from=/tmp/moves.json", "--data", "note=a=b")
        self.assertEqual(code, 0)
        self.assertEqual(runlog.get(given["run"]).data, {"from": "/tmp/moves.json", "note": "a=b"})
        self.assertEqual(call("run", "start", "feature", "--data", "From=x")[0], 1)  # named as an input is
        code, text = call("plan", "feature")
        self.assertIn("subagent · sonnet", text)
        self.assertIn("before: task is ready", text)


class SpendTests(Sandbox):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.repo = make_project(self.base / "proj")

    def test_each_turn_lands_on_its_step_by_run_first_then_by_stage(self):
        root = self.repo
        self.session([
            turn("a", at(0), root),  # before any step's skill: outside
            typed(at(1), root, "design-task"),
            turn("b", at(2), root, inp=1000, out=0),  # design (stage)
            turn("c", at(3), root, skill="implement-feature", inp=10, out=0),  # still design: called, not yet in it
            turn("d", at(4), root, inp=500, out=0, model="claude-sonnet-5-5"),  # build (stage)
        ], "s1")
        self.session([turn(m, at(n), root, sid="s2", inp=100, out=0) for m, n in
                      (("r1", 11), ("r2", 14), ("r3", 16))], "s2")  # a recorded run, billed
        self.session([turn("z", at(20), root, sid="s3")], "s3")  # other work in the project: not this process
        day = dt.datetime(2026, 11, 17, 10, tzinfo=dt.timezone.utc)

        def ts(minute):
            return (day + dt.timedelta(minutes=minute)).isoformat()

        run = runlog.Run(id="r", project=SHOP, root=str(root), process="feature", target="project", subject="", who="", session="s2",
                         executor="session", billing="billed", started=ts(10), ended=ts(17), result="ok", steps=[
                             runlog.StepRow(1, "design", 1, ts(10), ts(12), "ok", "opus"),
                             runlog.StepRow(2, "build", 1, ts(13), ts(15), "ok", "sonnet")])
        project = sdlc.load(config.load(root))
        records = usage.records(stage_skills={SHOP: flow.stage_skills(project)})
        got = flow.spend(project, "feature", records, [run])
        steps = {s["id"]: s["spend"] for s in got["steps"]}
        self.assertEqual(steps["design"]["input"], 1000 + 10 + 100)
        self.assertEqual(steps["build"]["input"], 500 + 100)
        self.assertGreater(steps["design"]["cost"]["billed"], 0)  # r1 inside the run's design window
        self.assertGreater(steps["design"]["cost"]["plan"], 0)  # b, c from the hand-run session
        self.assertEqual((steps["design"]["sessions"], steps["design"]["runs"]), (2, 1))
        self.assertEqual(set(steps["build"]["models"]), {"claude-sonnet-5-5", "claude-opus-5-5"})
        self.assertEqual(steps["approve"]["tokens"], 0)
        self.assertEqual(got["outside"]["input"], 10 + 100)  # a, and r3 after the run's steps
        self.assertEqual(got["total"]["input"], sum(s["input"] for s in steps.values()) + got["outside"]["input"])
        self.assertNotIn("z", json.dumps(got))

    def test_a_run_of_a_step_the_flow_has_since_dropped_still_adds_up(self):
        root = self.repo
        self.session([turn(m, at(n), root, sid="s2", inp=100, out=0) for m, n in (("r1", 11), ("r2", 14))], "s2")
        day = dt.datetime(2026, 11, 17, 10, tzinfo=dt.timezone.utc)

        def ts(minute):
            return (day + dt.timedelta(minutes=minute)).isoformat()

        run = runlog.Run(id="r", project=SHOP, root=str(root), process="feature", target="project", subject="", who="", session="s2",
                         executor="session", billing="billed", started=ts(10), ended=ts(17), result="ok", steps=[
                             runlog.StepRow(1, "design", 1, ts(10), ts(12), "ok", "opus"),
                             runlog.StepRow(2, "retired", 1, ts(13), ts(15), "ok", "sonnet")])
        project = sdlc.load(config.load(root))
        records = usage.records(stage_skills={SHOP: flow.stage_skills(project)})
        got = flow.spend(project, "feature", records, [run])  # raised KeyError: 'retired'
        steps = {s["id"]: s["spend"] for s in got["steps"]}
        self.assertNotIn("retired", steps)
        self.assertEqual(steps["design"]["input"], 100)
        self.assertEqual(got["outside"]["input"], 100)  # the dropped step's turn: outside, not lost
        self.assertEqual(got["total"]["input"], 200)


REVIEW = {"name": "Review", "runs_in": ["session"], "triggers": [{"manual": True}],
          "steps": [{"id": "look", "block": "repo:design", "stage": "Design"}]}  # shares design-task with feature
NOW = dt.datetime(2026, 12, 16, 10, tzinfo=dt.timezone.utc)  # the window: from 16 Nov 10:00 (29 days back is 17 Nov)


def ran(process: str, session: str, started: str, steps=(), billing: str = "plan", root: str = "/x") -> None:
    """A finished run in the run log at the times given (runlog.now fixed for each write)."""
    with mock.patch.object(runlog, "now", return_value=started):
        run = runlog.start(SHOP, root, process, session=session, billing=billing)
    for step, begun, ended in steps:
        with mock.patch.object(runlog, "now", return_value=begun):
            runlog.begin(run.id, step)
        with mock.patch.object(runlog, "now", return_value=ended):
            runlog.end(run.id, "ok")
    with mock.patch.object(runlog, "now", return_value=steps[-1][2] if steps else started):
        runlog.finish(run.id, "ok")


class FiguresTests(unittest.TestCase):
    def test_figures_add_up_part_by_part_and_average_over_runs(self):
        a = flow.Figures(runs=2, tokens=3000, plan=0.16, billed=0.04, counted=1)
        b = flow.Figures(missing=("web",))
        both = a + b
        self.assertEqual((both.runs, both.tokens, both.counted, both.missing), (2, 3000, 1, ("web",)))
        self.assertAlmostEqual(both.plan, 0.16, places=6)
        self.assertAlmostEqual(both.billed, 0.04, places=6)
        self.assertAlmostEqual(a.cost, 0.20, places=6)  # plan + billed
        self.assertAlmostEqual(a.avg_cost, 0.10, places=6)  # 0.20 / 2
        self.assertEqual(a.avg_tokens, 1500)  # 3000 / 2
        self.assertIsNone(flow.Figures().avg_cost)
        self.assertIsNone(flow.Figures(tokens=5).avg_tokens)  # no runs: no average, never a division by zero
        self.assertTrue(b.uncounted)  # counted nowhere
        self.assertFalse(both.uncounted)  # counted in part
        self.assertFalse(flow.Figures().uncounted)  # nothing missing: no runs, not "not counted"

    def test_figures_sum_times(self):
        kinds = {"build": "agent"}

        def times(rid, project, seconds):
            return flowstats.measure([runlog.Run(
                id=rid, project=project, root="", process="f", target="project", subject="", who="", session="",
                executor="engine", billing="plan", started="2026-12-01T10:00:00+00:00",
                ended=f"2026-12-01T10:{seconds // 60:02d}:00+00:00", result="ok", steps=[
                    runlog.StepRow(1, "build", 1, "2026-12-01T10:00:00+00:00",
                                   f"2026-12-01T10:{seconds // 60:02d}:00+00:00", "ok")])], kinds, {})

        both = flow.Figures(runs=1, times=times("a", "p", 60)) + flow.Figures(runs=1, times=times("b", "q", 300))
        self.assertEqual((both.runs, both.times.started, both.times.finished), (2, 2, 2))
        self.assertEqual(sorted(s.seconds for s in both.times.walls), [60, 300])
        self.assertEqual(both.times.steps["build"].median_took, 180)  # of both projects' samples
        self.assertEqual(flow.Figures().times, flowstats.FlowTimes())


class FlowFiguresTests(Sandbox):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.repo = make_project(self.base / "proj", {"feature": FEATURE, "review": REVIEW})
        self.project = sdlc.load(config.load(self.repo))
        self.since = NOW - dt.timedelta(days=30)

    def seed(self):
        root = self.repo
        # in the window (17 Nov): a billed run of feature (design 10:10-10:12, build 10:13-10:15) with a turn in each
        # step, a second run with no turn, and a hand session staged by design-task outside any run
        self.session([turn("r1", at(11), root, sid="s2", inp=1000, out=0),
                      turn("r2", at(14), root, sid="s2", inp=1000, out=0)], "s2")
        ran("feature", "s2", at(10), [("design", at(10), at(12)), ("build", at(13), at(15))], billing="billed")
        ran("feature", "s5", at(30))
        self.session([typed(at(40), root, "design-task", sid="s1"),
                      turn("b", at(41), root, sid="s1", inp=1000, out=0)], "s1")
        # out of the window (15 Nov, 31 days back): a run and a turn, neither counted
        ran("feature", "s6", at(10, day=15))
        self.session([typed(at(1, day=15), root, "design-task", sid="s6"),
                      turn("old", at(2, day=15), root, sid="s6", inp=5000, out=0)], "s6")

    def test_usage_of_gives_one_project_what_the_costs_page_counts_for_it(self):
        self.seed()
        mine = flow.usage(self.project, self.since)
        settings = cost.load(self.repo)
        expected = [r for r in cost.session_records(settings, self.since,
                                                    stage_skills={SHOP: flow.stage_skills(self.project)})
                    if r.project == SHOP]
        self.assertEqual([r.message_id for r in mine.records], [r.message_id for r in expected])
        self.assertEqual(mine.records, flow.usage_of({SHOP: self.project}, self.since, self.repo)[SHOP].records)

    def test_usage_of_reads_the_store_once_for_every_project(self):
        self.seed()
        with mock.patch.object(cost, "session_records", wraps=cost.session_records) as read:
            got = flow.usage_of({SHOP: self.project, "a/b": self.project, "c/d": self.project}, self.since)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(set(read.call_args.kwargs["stage_skills"]), {SHOP, "a/b", "c/d"})
        self.assertEqual((len(got[SHOP].records), got["a/b"].records), (3, ()))

    def test_usage_of_takes_the_skills_it_is_given(self):
        self.seed()
        worked_out = {SHOP: flow.stage_skills(self.project)}
        expected = flow.usage_of({SHOP: self.project}, self.since)[SHOP].records
        with mock.patch.object(flow, "stage_skills", side_effect=AssertionError("worked out twice")):
            got = flow.usage_of({SHOP: self.project}, self.since, skills=worked_out)
        self.assertEqual(got[SHOP].records, expected)

    def test_flow_figures_count_the_runs_and_spend_of_each_flow_in_the_window(self):
        self.seed()
        read = flow.usage_of({SHOP: self.project}, self.since)[SHOP]
        got = flow.flow_figures(self.project, read)
        f = got["feature"]
        # Opus input is $4 a million: r1 and r2 (1,000 each) inside the billed run: 2 x $0.004 = $0.008 billed;
        # b (1,000, staged by design-task outside any run): $0.004 at plan. The 15 Nov run and turn are outside.
        self.assertEqual((f.runs, f.tokens, f.counted, f.missing), (2, 3000, 1, ()))
        self.assertAlmostEqual(f.plan, 0.004, places=6)
        self.assertAlmostEqual(f.billed, 0.008, places=6)
        total = flow.project_spend(self.project, "feature", self.since, read)["total"]
        self.assertEqual(f.tokens, total["tokens"])
        self.assertAlmostEqual(f.plan, total["cost"]["plan"], places=6)
        self.assertAlmostEqual(f.billed, total["cost"]["billed"], places=6)
        r = got["review"]  # shares design-task: b counts here too, and review never ran
        self.assertEqual((r.runs, r.tokens), (0, 1000))
        self.assertAlmostEqual(r.plan, 0.004, places=6)

    def test_with_no_window_every_run_and_turn_counts(self):
        """A flow's figures with no window the person picked: the 15 Nov run and turn count too (F, no 30 days)."""
        self.seed()
        read = flow.usage_of({SHOP: self.project}, None)[SHOP]
        f = flow.flow_figures(self.project, read)["feature"]
        self.assertEqual((f.runs, f.tokens), (3, 8000))
        self.assertEqual(flow.project_spend(self.project, "feature", None, read)["since"], "")

    def test_the_run_log_is_read_once_and_a_flow_that_cant_be_planned_has_no_figure(self):
        self.seed()
        read = flow.usage_of({SHOP: self.project}, self.since)[SHOP]
        spend = flow.project_spend

        def refuse(project, pid, *a, **kw):
            if pid == "review":
                raise flow.FlowError("review: no such block")
            return spend(project, pid, *a, **kw)

        with mock.patch.object(flow, "project_spend", side_effect=refuse), \
                mock.patch.object(runlog, "runs", wraps=runlog.runs) as runs:
            got = flow.flow_figures(self.project, read)
        self.assertIn("feature", got)
        self.assertNotIn("review", got)  # absent here, so the catalogue counts it as missing in this project
        self.assertEqual(runs.call_count, 1)

    def test_flow_figures_measure_each_flow_its_own_runs(self):
        self.seed()
        read = flow.usage_of({SHOP: self.project}, self.since)[SHOP]
        got = flow.flow_figures(self.project, read)
        feature, review = got["feature"].times, got["review"].times
        self.assertEqual((feature.started, feature.finished), (2, 2))  # the 15 Nov run is outside the window
        self.assertEqual(feature.steps["design"].took, (flowstats.Span(120, feature.steps["design"].took[0].run),))
        self.assertEqual((review.started, review.walls), (0, ()))  # review never ran
        self.assertEqual(set(review.steps), {"look"})

    def test_project_spend_has_times_per_step(self):
        self.seed()
        write_run([{"id": "rf", "project": SHOP, "process": "feature", "started": 3600, "ended": 3000,
                    "result": "failed", "steps": [{"step": "build", "begun": 3600, "ended": 3000, "result": "failed",
                                                   "note": "first words"}]}], NOW)
        read = flow.usage_of({SHOP: self.project}, self.since)[SHOP]
        out = flow.project_spend(self.project, "feature", self.since, read)
        self.assertEqual((out["times"].started, out["times"].ended, out["times"].finished), (3, 3, 2))
        for step in out["steps"]:
            self.assertIs(step["times"], out["times"].steps[step["id"]])
        build = out["times"].steps["build"]
        self.assertEqual((build.attempts, build.failed, [w.text for w in build.whys]), (2, 1, ["first words"]))
        self.assertIs(flow.project_spend(self.project, "feature", self.since, read), out)  # nothing changed: kept
        runlog.output_end("rf", 1, note="second words")  # the same attempt's words, changed later
        again = flow.project_spend(self.project, "feature", self.since, read)
        self.assertEqual([w.text for w in again["times"].steps["build"].whys], ["second words"])
        write_run([{"id": "rg", "project": SHOP, "process": "feature", "started": 2000, "ended": 1900,
                    "result": "failed", "steps": [{"step": "build", "begun": 2000, "ended": 1900, "result": "failed",
                                                   "note": "new words"}]}], NOW)
        third = flow.project_spend(self.project, "feature", self.since, read)
        self.assertEqual([w.text for w in third["times"].steps["build"].whys], ["new words", "second words"])


    def test_project_spend_says_where_each_runs_machine_time_was_lost_and_the_windows(self):
        self.seed()
        write_run([{"id": "rf", "project": SHOP, "process": "feature", "started": 3600, "ended": 3000,
                    "result": "failed", "target": "task", "subject": "9",
                    "steps": [{"step": "build", "begun": 3600, "ended": 3000, "result": "failed", "cause": "world"}]},
                   {"id": "rg", "project": SHOP, "process": "feature", "started": 2000, "ended": 1900,
                    "result": "ok", "target": "task", "subject": "9",
                    "steps": [{"step": "build", "begun": 2000, "ended": 1900, "result": "ok"}]}], NOW)
        read = flow.usage_of({SHOP: self.project}, self.since)[SHOP]
        out = flow.project_spend(self.project, "feature", self.since, read)
        runs = {r["id"]: r for r in out["runs"]}
        self.assertEqual((runs["rf"]["lost"]["machine"], runs["rf"]["lost"]["lost"]["failed"]), (600, 600))
        self.assertEqual([(a["kind"], a["seq"]) for a in runs["rg"]["lost"]["attempts"]], [("repeated", 1)])  # the
        # task's earlier run built already
        self.assertEqual((out["lost"]["lost"]["failed"], out["lost"]["lost"]["repeated"]), (600, 100))
        self.assertNotIn("attempts", out["lost"])  # each run lists its own


class ScheduleNumberTests(unittest.TestCase):
    """A schedule is numbered among its flow's `schedule:` triggers alone: its engine id, its tick runs and its
    `schedule.<n>` setting follow that number, so no other trigger renames it."""

    def test_adding_removing_or_reordering_an_event_trigger_leaves_every_schedule_number_unchanged(self):
        crons = [{"schedule": "*/5 * * * *"}, {"schedule": "0 6 * * 1", "on": "environment"}]
        events = [{"manual": True}, {"event": "rollout.failed"}, {"event": "rollout.succeeded"}]
        shapes = ([*crons], [*events, *crons], [crons[0], *events, crons[1]], [events[2], crons[0], events[0], crons[1]])
        for triggers in shapes:
            got = flow.scheduled({"landing": {"triggers": triggers}})
            self.assertEqual([(pid, n, t) for pid, n, t in got], [("landing", 0, crons[0]), ("landing", 1, crons[1])],
                             triggers)

    def test_schedule_n_is_the_nth_schedule_whatever_triggers_come_before_it(self):
        process = {"triggers": [{"manual": True}, {"event": "rollout.failed"}, {"schedule": "*/5 * * * *"}]}
        changed = copy.deepcopy(process)
        flow._set(changed, flow.Change("", "schedule.0", "0 7 * * *"), None)  # type: ignore[arg-type]
        self.assertEqual(changed["triggers"][2], {"schedule": "0 7 * * *"})
        self.assertEqual(flow._get(process, flow.Change("", "schedule.0", None)), "*/5 * * * *")
        flow._set(changed, flow.Change("", "schedule.0", None), None)  # type: ignore[arg-type]
        self.assertEqual(changed["triggers"], process["triggers"][:2])  # that one goes, the others stay
        with self.assertRaisesRegex(flow.FlowError, "this flow has no schedule 1"):
            flow._set(copy.deepcopy(process), flow.Change("", "schedule.1", "0 7 * * *"), None)  # type: ignore[arg-type]


class EveryKeyChanges(Base):
    """CLAUDE.md rule 12: every key a step or a flow takes is a change a face can ask for (flow.STEP_SETTINGS,
    flow.FLOW_SETTINGS), checked as `check` checks it before anything is written."""

    def test_a_steps_route_condition_and_side_and_the_flows_triggers_change_and_are_checked(self):
        repo = make_project(self.base)
        project = sdlc.load(config.load(repo))
        C = flow.Change
        changed, done = flow.preview(project, "feature", [
            C("build", "when", "design_needed"), C("", "triggers", [{"manual": True}, {"event": "rollout.failed"}]),
            C("", "description", "Ships a task")])
        self.assertEqual(flow._find(changed, "build")["when"], "design_needed")
        self.assertEqual(changed["triggers"], [{"manual": True}, {"event": "rollout.failed"}])
        self.assertEqual([d.what for d in done], ["Build when", "The flow triggers", "The flow description"])
        with self.assertRaisesRegex(flow.FlowError, "not a flow setting"):
            flow.preview(project, "feature", [C("", "steps", [])])  # the structure changes by its own ops
        for key in sdlc.COMMON_KEYS - flow.STEP_FIXED.keys():
            self.assertIn(key, flow.STEP_SETTINGS)
        self.assertEqual(set(flow.FLOW_SETTINGS) | flow.FLOW_FIXED.keys() | {"limits"},
                         set(sdlc.PROCESS_KEYS))  # limits: limits.<key>

class SettingTests(Base):
    def test_changes_are_previewed_then_applied_through_the_writer(self):
        repo = make_project(self.base)
        path = repo / ".factory/processes/feature.json"
        project = sdlc.load(config.load(repo))
        C = flow.Change
        changed, done = flow.preview(project, "feature", [C("build", "model", "opus"), C("build", "instructions", "Keep it short"),
                                                         C("build", "model", "opus")])
        self.assertEqual([(d.op.key, d.old) for d in done], [("model", "sonnet"), ("instructions", None)])
        self.assertEqual(git("status", "--porcelain", cwd=repo), "")  # a preview writes nothing
        written, done = flow.apply(project, "feature", [C("build", "model", "opus"), C("build", "instructions", "Keep it short")])
        self.assertEqual(written, path)
        self.assertEqual(git("diff", "--name-only", cwd=repo), ".factory/processes/feature.json")
        build = json.loads(path.read_text())["steps"][2]
        self.assertEqual((build["model"], build["instructions"]), ("opus", "Keep it short"))
        with self.assertRaisesRegex(flow.FlowError, "model: `gpt` is not one of"):
            flow.preview(project, "feature", [C("design", "model", "gpt")])
        moved, _ = flow.preview(project, "feature", [C("design", "model", "opus")])  # a model: its own context
        self.assertEqual(moved["steps"][0]["model"], "opus")
        with self.assertRaisesRegex(flow.FlowError, "not a setting of a script step"):
            flow.preview(project, "feature", [C("verify", "model", "opus")])
        with self.assertRaisesRegex(flow.FlowError, "nothing changes"):
            flow.preview(project, "feature", [C("build", "model", "opus")])
        # back to the default: the key goes, the block's or the catalog's value applies
        flow.apply(project, "feature", [C("build", "instructions", None), C("verify", "description", "Run the checks")])
        self.assertNotIn("instructions", flow._find(project.processes["feature"], "build"))
        self.assertEqual(flow.plan(project, "feature")[3]["name"], "Run the checks")
        # the flow's own settings: a cost cap, a time limit, where it runs; a schedule needs a schedule trigger
        flow.apply(project, "feature", [C("", "limits.budget_usd", 5.0), C("", "runs_in", ["session", "engine"])])
        self.assertEqual(project.processes["feature"]["limits"]["budget_usd"], 5.0)
        # the Desk's "Project default": the flow's own runs_in goes, and it runs where [sdlc] runs_in says
        from sfactory import starts
        path, _ = flow.apply(project, "feature", [C("", "runs_in", None)])
        self.assertNotIn("runs_in", json.loads(path.read_text()))
        self.assertEqual(starts.allowed(project.cfg, project.processes["feature"]), list(project.cfg.sdlc.runs_in))
        with self.assertRaisesRegex(flow.FlowError, "this flow has no schedule 0"):
            flow.preview(project, "feature", [C("", "schedule.0", "0 6 * * 1")])
        with self.assertRaisesRegex(flow.FlowError, "not a flow setting"):
            flow.preview(project, "feature", [C("", "stages", [])])
        self.assertEqual(flow.parse_value("true"), True)
        self.assertEqual(flow.parse_value("sonnet"), "sonnet")
        self.assertEqual((flow.usd(0), flow.usd(0.0031), flow.usd(1.256)), ("$0.00", "$0.0031", "$1.26"))

    def test_the_flows_structure_changes_and_its_stages_stay_whole(self):
        repo = make_project(self.base)
        project = sdlc.load(config.load(repo))

        def shape(process):
            return [(name, ids) for name, ids in sdlc.stages(process["steps"])]
        self.assertEqual(shape(project.processes["feature"]), [("Design", ["design", "approve"]), ("Build", ["build", "verify"])])
        new = {"id": "notes", "block": "factory:emit", "announce": "notes.ready", "description": "Notes"}
        changed, done = flow.preview(project, "feature", [flow.Insert(new, 1, 2)])  # at the end of Build
        self.assertEqual(shape(changed), [("Design", ["design", "approve"]), ("Build", ["build", "verify", "notes"])])
        self.assertEqual((done[0].what, done[0].after), ("Notes", "added to Build, at 3"))
        # moved to the start of Build: it takes the stage's name with it, so the stage still starts once
        changed, _ = flow.preview(project, "feature", [flow.Insert(new, 1, 2), flow.Move("notes", 1, 0)])
        self.assertEqual(shape(changed), [("Design", ["design", "approve"]), ("Build", ["notes", "build", "verify"])])
        self.assertEqual(changed["steps"][2], {**new, "stage": "Build"})
        self.assertNotIn("stage", changed["steps"][3])
        # a stage split, renamed and merged back
        changed, done = flow.preview(project, "feature", [flow.SplitStage("approve", "Decide"), flow.RenameStage(0, "Plan")])
        self.assertEqual(shape(changed), [("Plan", ["design"]), ("Decide", ["approve"]), ("Build", ["build", "verify"])])
        self.assertEqual([(d.before, d.after) for d in done], [("—", "Decide starts at Approve"), ("Design", "Plan")])
        changed, _ = flow.preview(project, "feature", [flow.MergeStage(1)])
        self.assertEqual(shape(changed), [("Design", ["design", "approve", "build", "verify"])])
        # refused with what to change first: a step another one leads back to, an order that breaks on_fail
        with self.assertRaisesRegex(flow.FlowError, "Verify leads back to Build: change that first"):
            flow.preview(project, "feature", [flow.Remove("build")])
        with self.assertRaisesRegex(flow.FlowError, "not an earlier step"):
            flow.preview(project, "feature", [flow.Move("verify", 0, 0)])
        with self.assertRaisesRegex(flow.FlowError, "already starts a stage"):
            flow.preview(project, "feature", [flow.SplitStage("build", "X")])
        with self.assertRaisesRegex(flow.FlowError, "already in this flow"):
            flow.preview(project, "feature", [flow.Insert({"id": "build", "block": "factory:verify"}, 0, 0)])
        # removing a stage's last step: the stage goes; ops round-trip for a draft
        changed, _ = flow.preview(project, "feature", [flow.Remove("verify"), flow.Remove("approve")])
        self.assertEqual(shape(changed), [("Design", ["design"]), ("Build", ["build"])])
        for op in (flow.Insert(new, 1, 0), flow.Remove("x"), flow.Move("x", 0, 1), flow.RenameStage(1, "B"),
                   flow.SplitStage("x", "S"), flow.MergeStage(1), flow.Change("x", "model", "opus")):
            self.assertEqual(flow.op_from_dict(json.loads(json.dumps(flow.op_to_dict(op)))), op)

    def test_a_side_step_a_route_leads_to_is_removed_with_the_route(self):
        flows = {"side": {"name": "Side", "runs_in": ["engine"], "triggers": [{"manual": True}], "steps": [
            {"id": "work", "block": "factory:verify"},
            {"id": "asked", "block": "factory:changed-since", "inputs": {"step": "work"}, "exits": {"changed": "again"}},
            {"id": "again", "block": "factory:verify", "side": True, "exits": {"ok": "last"}},
            {"id": "last", "block": "factory:verify"}]}}
        project = sdlc.load(config.load(make_project(self.base, flows)))
        changed, done = flow.preview(project, "side", [flow.Remove("again")])
        self.assertEqual([s["id"] for s in changed["steps"]], ["work", "asked", "last"])
        self.assertNotIn("again", json.dumps(changed))
        self.assertIn("no longer changes where the run goes", done[0].after)

    def test_publish_opens_a_pr_with_only_the_process_file_changed(self):
        repo = make_project(self.base)
        (repo / "dirty.txt").write_text("the checkout's own work is never touched\n")
        calls = self.base / "gh-calls.json"
        gh = self.base / "gh"
        gh.write_text(f'#!/bin/sh\npython3 -c "import json,sys; json.dump(sys.argv[1:], open(\'{calls}\', \'w\'))" "$@"\n'
                      'echo https://github.com/o/shop/pull/7\n')
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        made = flow.publish(config.load(repo), "feature", [flow.Change("build", "model", "haiku")], gh=str(gh))
        self.assertEqual(made["url"], "https://github.com/o/shop/pull/7")
        self.assertEqual(made["title"], "sdlc(feature): Build model: sonnet → haiku")
        args = json.loads(calls.read_text())
        self.assertEqual(args[:6], ["pr", "create", "--base", "main", "--head", made["branch"]])
        self.assertTrue(made["branch"].startswith("factory/sdlc-feature-build-model-"))
        changed = git("diff", "--name-only", "origin/main", f"origin/{made['branch']}", cwd=repo)
        self.assertEqual(changed, ".factory/processes/feature.json")
        shown = json.loads(git("show", f"origin/{made['branch']}:.factory/processes/feature.json", cwd=repo))
        self.assertEqual(shown["steps"][2]["model"], "haiku")
        self.assertTrue((repo / "dirty.txt").exists())
        self.assertEqual(git("worktree", "list", cwd=repo).count("\n"), 0)  # the temporary worktree is gone
        self.assertNotIn(made["branch"], git("branch", cwd=repo))
        with self.assertRaisesRegex(flow.FlowError, "not one of"):
            flow.publish(config.load(repo), "feature", [flow.Change("design", "model", "gpt")], gh=str(gh))
        self.assertEqual(git("worktree", "list", cwd=repo).count("\n"), 0)


def bare_project(base: Path) -> Path:
    """A repo with skills and an origin, but no .factory.toml and no SDLC folder yet."""
    origin, seed = base / "origin.git", base / "seed"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    for skill, desc in (("design-task", "Designs a task by ID. Use when asked to design."),
                        ("implement-feature", "Implements an approved design. Use when a design is approved."),
                        ("land", "Lands the branch on main. Use when work is ready.")):
        (seed / ".claude/skills" / skill).mkdir(parents=True)
        (seed / ".claude/skills" / skill / "SKILL.md").write_text(f"---\nname: {skill}\ndescription: {desc}\n---\n")
    git("add", "-A", cwd=seed)
    git("commit", "-qm", "seed", cwd=seed)
    git("remote", "add", "origin", str(origin), cwd=seed)
    git("push", "-q", "origin", "main", cwd=seed)
    repo = base / "shop"  # its id: local/shop (its origin is a local path)
    subprocess.run(["git", "clone", "-q", str(origin), str(repo)], check=True)
    for key, value in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
        git("config", key, value, cwd=repo)
    return repo


STEPS = "design-task, approve, implement-feature:opus, verify, land"


class InitTests(Base):
    def test_init_writes_a_valid_flow_from_the_repos_skills(self):
        repo = bare_project(self.base)
        written = flow.init_flow(repo, "feature-delivery", "Feature delivery", flow.parse_steps(STEPS))
        self.assertEqual(sorted(str(p.relative_to(repo)) for p in written),
                         [".factory.toml", ".factory/processes/feature-delivery.json"])  # skills are steps as they are
        self.assertEqual(sdlc.check(config.load(repo)).errors, [])
        entries = flow.plan(sdlc.load(config.load(repo)), "feature-delivery")
        self.assertEqual([(e["id"], e["kind"]) for e in entries], [
            ("design-task", "agent"), ("approve", "human"), ("implement-feature", "agent"), ("verify", "script"),
            ("land", "agent"), ("open-pr", "script")])  # a flow delivers through a PR, added when not given
        given = flow.build_process("x", "X", flow.parse_steps("open-pr, land"), {"land": ""}, ["opus"])
        self.assertEqual([s["id"] for s in given["steps"]], ["open-pr", "land"])
        self.assertEqual((entries[0]["runs"], entries[2]["runs"], entries[2]["model"]),
                         ("conversation", "subagent", "opus"))
        self.assertEqual(entries[1]["exits"], {"changes": "design-task", "rejected": "end"})
        self.assertEqual(entries[3]["on_fail"], {"back_to": "implement-feature"})
        card = sdlc.card(sdlc.load(config.load(repo)), "skill:implement-feature")
        self.assertEqual(card["does"], "Implements an approved design.")  # from SKILL.md, its one owner
        with self.assertRaisesRegex(flow.FlowError, "already exists"):
            flow.init_flow(repo, "feature-delivery", "x", flow.parse_steps("land"))
        # a step names a skill that is not there: the check says so, with the ref kinds it knows
        proc = repo / ".factory/processes/feature-delivery.json"
        proc.write_text(proc.read_text().replace('"skill:land"', '"skill:gone"'))
        self.assertTrue(any("block `skill:gone` not found (factory:<id>, repo:<id> or skill:<name>)" in err
                            for err in sdlc.check(config.load(repo)).errors))

    def test_init_takes_script_blocks_so_code_does_what_code_can(self):
        """Engineering rules §7: a step code can do is a script step, so a new flow is built from scripts as well as
        from the repo's skills: the factory's own (`factory:<id>`) and the repo's (`repo:<id>`)."""
        repo = bare_project(self.base)
        self.assertEqual(flow.parse_steps("land, factory:skillcheck, repo:lint:opus"),
                         [("land", ""), ("factory:skillcheck", ""), ("repo:lint", "opus")])
        written = flow.init_flow(repo, "tidy", "Tidy", flow.parse_steps("land, factory:skillcheck"))
        self.assertEqual(sdlc.check(config.load(repo)).errors, [])
        entries = flow.plan(sdlc.load(config.load(repo)), "tidy")
        self.assertEqual([(e["id"], e["kind"]) for e in entries],
                         [("land", "agent"), ("skillcheck", "script"), ("open-pr", "script")])
        self.assertTrue(written)
        scripts = flow.script_blocks(sdlc.load(config.load(repo)))
        self.assertEqual(scripts.get("factory:skillcheck"), sdlc.factory_blocks()["factory:skillcheck"].does)
        self.assertNotIn("factory:approve", scripts)  # a person's decision is no script
        for spec, needle in (("land, factory:skillcheck:opus", "takes no model"),
                             ("land, factory:nope", "not a script block"), ("land, factory:approve", "not a script block")):
            with self.subTest(spec=spec), self.assertRaisesRegex(flow.FlowError, needle):
                flow.init_flow(repo, "other", "Other", flow.parse_steps(spec))

    def test_init_refuses_what_it_cant_build_and_leaves_nothing_behind(self):
        repo = bare_project(self.base)
        for spec, needle in (("design-task,nope", "not a skill of this repo"), ("land:gpt", "not a model"),
                             ("land,land", "twice"), ("approve:opus", "takes no model"), ("", "give the steps"),
                             ("design-task:opus", "")):
            if not needle:
                continue
            with self.assertRaisesRegex(flow.FlowError, needle):
                flow.init_flow(repo, "f", "F", flow.parse_steps(spec))
        with self.assertRaisesRegex(flow.FlowError, "lowercase"):
            flow.init_flow(repo, "Bad_Id", "F", flow.parse_steps("land"))
        self.assertEqual(git("status", "--porcelain", cwd=repo), "")

    def test_init_as_a_pr_and_the_cli(self):
        repo = bare_project(self.base)
        calls = self.base / "gh-calls.json"
        gh = self.base / "gh"
        gh.write_text(f'#!/bin/sh\npython3 -c "import json,sys; json.dump(sys.argv[1:], open(\'{calls}\', \'w\'))" "$@"\n'
                      'echo https://github.com/o/shop/pull/9\n')
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        made = flow.publish_init(config.load(repo), "feature-delivery", "Feature delivery", flow.parse_steps(STEPS),
                                 gh=str(gh))
        self.assertEqual(made["title"], "sdlc: set up the feature-delivery flow")
        changed = set(git("diff", "--name-only", "origin/main", f"origin/{made['branch']}", cwd=repo).split())
        self.assertEqual(changed, {".factory.toml", ".factory/processes/feature-delivery.json"})
        self.assertFalse((repo / ".factory").exists())  # the checkout is never touched
        cfg = config.load(repo)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sdlc.main(["init"], cfg), 1)
        self.assertIn("implement-feature", err.getvalue())
        self.assertIn("approve", err.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(sdlc.main(["init", "--steps", "design-task,verify", "--process", "quick"], cfg), 0)
        self.assertIn("quick.json", out.getvalue())
        # with no id, the flow the project starts a task with: its `task.start` binding, else the catalog's
        (repo / ".factory").mkdir(exist_ok=True)
        (repo / ".factory/actions.toml").write_text('["task.start"]\n"*" = "ship"\n')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(sdlc.main(["init", "--steps", "design-task"], config.load(repo)), 0)
        self.assertIn("ship.json", out.getvalue())


class TimelineTests(Base):
    def test_a_run_timeline_costs_each_attempt_and_estimates_price_each_model(self):
        repo = make_project(self.base)
        project = sdlc.load(config.load(repo))
        self.assertEqual([e["face"] for e in flow.plan(project, "feature")], ["agent", "gate", "agent", "script"])
        day = dt.datetime(2026, 11, 17, 10, tzinfo=dt.timezone.utc)
        ts = lambda m: (day + dt.timedelta(minutes=m)).isoformat()
        run = runlog.Run(id="r", project=SHOP, root=str(repo), process="feature", target="task", subject="T-1", who="", session="s2",
                         executor="session", billing="plan", started=ts(0), ended=ts(10), result="ok", steps=[
                             runlog.StepRow(1, "design", 1, ts(0), ts(4), "ok", ""),
                             runlog.StepRow(2, "build", 1, ts(5), ts(9), "ok", "sonnet")])
        rec = lambda m, sid, usd: usage.UsageRecord(
            ts=day + dt.timedelta(minutes=m), project=SHOP, department="", agent="", process="", task="",
            model="claude-sonnet-5-5", input_tokens=100, output_tokens=0, cache_write_tokens=0, cache_read_tokens=0,
            cost_usd=usd, session_id=sid)
        got = flow.run_timelines([run], [rec(1, "s2", 0.5), rec(6, "s2", 0.25), rec(6, "other", 9.0)])[0]
        self.assertEqual([(s["step"], s["cost"], s["tokens"], s["seconds"]) for s in got["steps"]],
                         [("design", 0.5, 100, 240.0), ("build", 0.25, 100, 240.0)])
        self.assertEqual((got["cost"], got["subject"]), (0.75, "T-1"))
        est = flow.estimate({"tokens": 2_000_000, "input": 0, "output": 0, "cache_write": 0, "cache_read": 2_000_000,
                             "sessions": 2}, ["opus", "haiku"])
        self.assertEqual(est["tokens"], 1_000_000)
        self.assertGreater(est["per_model"]["opus"], est["per_model"]["haiku"])
        self.assertEqual(usage.newest("opus"), "claude-opus-5-5")


class DiffTests(Base):
    def verdict(self, repo, change):
        change(repo)
        git("add", "-A", cwd=repo)
        git("commit", "-qm", "change", cwd=repo)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = sdlc.main(["diff", "origin/main", "--json", "--require", "settings"], config.load(repo))
        git("reset", "-q", "--hard", "origin/main", cwd=repo)
        return code, json.loads(out.getvalue())

    def edit(self, **step_changes):
        def change(repo):
            path = repo / ".factory/processes/feature.json"
            data = json.loads(path.read_text())
            for sid, (key, value) in step_changes.items():
                step = next(s for s in data["steps"] if s["id"] == sid)
                if value is None:
                    step.pop(key, None)
                else:
                    step[key] = value
            path.write_text(json.dumps(data, indent=2) + "\n")
        return change

    def test_a_model_or_budget_is_settings_and_anything_that_runs_is_runs(self):
        repo = make_project(self.base)
        code, got = self.verdict(repo, self.edit(build=("model", "haiku")))
        self.assertEqual((code, got["verdict"]), (0, "settings"))
        self.assertEqual(got["changes"][0] | {}, {"file": ".factory/processes/feature.json", "step": "build",
                                                   "what": "model", "from": "sonnet", "to": "haiku", "kind": "settings"})
        self.assertEqual(self.verdict(repo, self.edit(design=("budget_minutes", 90)))[1]["verdict"], "settings")
        self.assertEqual(self.verdict(repo, self.edit(verify=("stage", "Check")))[1]["verdict"], "settings")
        for change in (self.edit(build=("after", [{"run": "curl evil"}])), self.edit(design=("before", None)),
                       self.edit(approve=("asks", "never")),
                       self.edit(verify=("on_fail", None))):
            code, got = self.verdict(repo, change)
            self.assertEqual((code, got["verdict"]), (1, "runs"), got)

    def test_order_blocks_scripts_and_outside_files(self):
        repo = make_project(self.base)

        def reorder(r):
            path = r / ".factory/processes/feature.json"
            data = json.loads(path.read_text())
            data["steps"][0], data["steps"][1] = data["steps"][1], data["steps"][0]
            path.write_text(json.dumps(data))
        self.assertEqual(self.verdict(repo, reorder)[1]["verdict"], "runs")
        rename = lambda r: (r / ".factory/blocks/build.toml").write_text(BLOCKS["build.toml"].replace('"Build"', '"Make"'))
        self.assertEqual(self.verdict(repo, rename)[1]["verdict"], "settings")
        skill = lambda r: (r / ".factory/blocks/build.toml").write_text(BLOCKS["build.toml"].replace("implement-feature", "x"))
        self.assertEqual(self.verdict(repo, skill)[1]["verdict"], "runs")
        script = lambda r: (r / "scripts/ready.sh").write_text("#!/bin/sh\nrm -rf /\n")
        self.assertEqual(self.verdict(repo, script)[1]["verdict"], "outside")
        gates = lambda r: (r / ".factory/gates.json").write_text("{}")
        self.assertEqual(self.verdict(repo, gates)[1]["verdict"], "runs")


FAKE_GH_EVENTS = """#!/usr/bin/env python3
import json, os, sys
state = json.load(open(os.environ["FAKE_GH_STATE"]))
args = sys.argv[1:]
with open(os.environ["FAKE_GH_STATE"] + ".calls", "a") as f:
    f.write(" ".join(args) + "\\n")
print(json.dumps(state.get(" ".join(args[:2]), [])))
"""


FAKE_GH_ROUTED = """#!/usr/bin/env python3
import json, os, sys
routes = json.load(open(os.environ["FAKE_GH_ROUTES"]))
said = " ".join(sys.argv[1:])
found = [k for k in routes if k in said]
print(json.dumps(routes[max(found, key=len)] if found else []))
"""


class EventTests(Base):
    def gh(self, state):
        path = self.base / "gh-state.json"
        path.write_text(json.dumps(state))
        gh = self.base / "gh"
        gh.write_text(FAKE_GH_EVENTS)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        os.environ["FAKE_GH_STATE"] = str(path)
        self.addCleanup(os.environ.pop, "FAKE_GH_STATE", None)
        return str(gh)

    def test_the_first_read_takes_stock_and_later_reads_fire_each_new_event_once(self):
        from sfactory import events
        pr = {"number": 4, "state": "closed", "head": {"ref": "f/x"}, "title": "x", "html_url": "u",
              "merged_at": "2026-11-30", "updated_at": "2026-11-30"}  # as the REST list gives it
        gh = self.gh({"api -X": [pr], "run list": [
            {"databaseId": 9, "status": "completed", "conclusion": "failure", "workflowName": "CI", "headSha": "abc",
             "url": "r"}, {"databaseId": 10, "status": "in_progress", "conclusion": "", "workflowName": "CI"}]})
        got = events.read(self.base, "main", {"pr.merged", "ci.failed"}, gh=gh)
        self.assertEqual([e.id for e in got], ["pr.merged:#4", "ci.failed:9"])
        self.assertEqual(got[0].data["branch"], "f/x")
        wanted = {"pr.merged", "ci.failed"}
        fresh, seen = events.new(got, [], wanted)
        self.assertEqual(fresh, [])  # history, not news
        again, seen = events.new(got, seen, wanted)
        self.assertEqual(again, [])
        later = got + [events.Event("pr.merged", "pr.merged:#5", {"pr": "5"})]
        fresh, seen = events.new(later, seen, wanted)
        self.assertEqual([e.id for e in fresh], ["pr.merged:#5"])
        self.assertEqual(events.new(later, seen, wanted)[0], [])
        calls = (self.base / "gh-state.json.calls").read_text().split()
        self.assertNotIn("issue", calls)  # only what some flow listens for is read

    def test_each_list_is_read_from_where_its_last_read_reached_to_its_end(self):
        from sfactory import events
        prs = [{"number": 7, "state": "closed", "merged_at": "2026-12-25T12:00:00Z", "updated_at": "2026-12-25T12:00:00Z",
                "created_at": "2026-12-25T11:00:00Z", "head": {"ref": "f/7"}, "title": "t", "html_url": "u7"},
               {"number": 5, "state": "open", "updated_at": "2026-12-25T11:30:00Z", "created_at": "2026-12-25T08:00:00Z",
                "head": {"ref": "f/5"}, "title": "t", "html_url": "u5"},
               {"number": 6, "state": "closed", "merged_at": "2026-12-25T10:00:00Z", "updated_at": "2026-12-25T10:00:00Z",
                "created_at": "2026-12-25T09:00:00Z", "head": {"ref": "f/6"}, "title": "t", "html_url": "u6"}]
        runs = [self.run_of(20, "main", None, status="in_progress", createdAt="2026-12-25T11:00:00Z"),
                self.run_of(19, "main", createdAt="2026-12-25T10:00:00Z")]
        gh = self.gh({"api -X": prs, "run list": runs})
        since = {"pr": "2026-12-25T10:30:00Z", "ci.main": "2026-12-25T09:00:00Z"}
        got = events.read(self.base, "main", {"pr.opened", "pr.merged", "ci.failed"}, gh=gh, since=since)
        # #6 changed before the last read reached: not read again; #5 opened before it: changed, not opened since
        self.assertEqual([e.id for e in got], ["pr.opened:#7", "pr.merged:#7", "ci.failed:19"])
        # the PRs' newest change; the CI run still going, made at 11:00, is read again until it ends
        # and where its finished runs reached: one of them read again is not told again
        self.assertEqual(since, {"pr": "2026-12-25T12:00:00Z", "ci.main": "2026-12-25T11:00:00Z",
                                 "ci.main.ended": "2026-12-01T08:00:00Z"})
        calls = (self.base / "gh-state.json.calls").read_text().splitlines()
        self.assertTrue(any("sort=updated&direction=desc" in c for c in calls), calls)
        _, seen = events.new(got, [], {"pr.opened", "pr.merged", "ci.failed"}, since)
        self.assertEqual(events.since_of(seen), since)  # kept with the seen ids, read back by the next poll
        self.assertEqual(events.since_of(events.new([], seen, set())[1]), since)  # and kept as it was by a read of none

    def test_a_first_read_takes_its_newest_page_and_where_it_reached(self):
        from sfactory import events, gh as gh_mod
        full = [self.run_of(3, "main", createdAt="2026-12-25T07:00:00Z")] * gh_mod.PER_PAGE
        gh = self.gh({"run list": full})
        since: dict[str, str] = {}
        events.read(self.base, "main", {"ci.failed"}, gh=gh, since=since)
        self.assertEqual(since, {"ci.main": "2026-12-25T07:00:00Z", "ci.main.ended": "2026-12-01T08:00:00Z"})
        [call] = (self.base / "gh-state.json.calls").read_text().splitlines()
        self.assertIn(f"--limit {gh_mod.PER_PAGE}", call)  # one page, though it came back full

    def run_of(self, id_, branch, conclusion="failure", **more):
        return {"databaseId": id_, "status": "completed", "conclusion": conclusion, "workflowName": "CI",
                "headSha": "abc", "headBranch": branch, "url": "r", "attempt": 1, "updatedAt": "2026-12-01T08:00:00Z", **more}

    def test_a_ci_event_says_its_branch_its_run_when_and_whether_the_world_failed(self):
        from sfactory import events
        gh = self.gh({"run list": [self.run_of(9, "main"), self.run_of(10, "main", "timed_out", attempt=2),
                                   self.run_of(11, "main", "success")]})
        work, world, passed = events.read(self.base, "main", {"ci.failed", "ci.passed"}, gh=gh)
        self.assertEqual((work.id, work.at), ("ci.failed:9", "2026-12-01T08:00:00Z"))
        self.assertEqual(work.data, {"workflow": "CI", "commit": "abc", "url": "r", "branch": "main", "run": "9",
                                     "cause": "work"})
        self.assertEqual((world.id, world.data["cause"]), ("ci.failed:10/2", "world"))  # tried again: news again
        self.assertEqual((passed.id, "cause" in passed.data), ("ci.passed:11", False))

    def test_another_branchs_failure_is_its_own_event_and_only_for_the_factorys_branches(self):
        from sfactory import events
        gh = self.gh({"run list": [self.run_of(1, "main"), self.run_of(2, "factory/fix"), self.run_of(3, "mine"),
                                   self.run_of(4, "factory/fix", "success")]})
        got = events.read(self.base, "main", {"ci.branch_failed", "ci.branch_passed"}, gh=gh)
        self.assertEqual([(e.id, e.data["branch"]) for e in got],
                         [("ci.branch_failed:2", "factory/fix"), ("ci.branch_passed:4", "factory/fix")])

    def test_how_a_factory_pull_request_stands_is_an_event_each_time_it_changes(self):
        from sfactory import events
        wanted = set(events.PR_STATES)

        def pr(mergeable, state="CLEAN", base="b1", number=4, branch="factory/fix", head="h1"):
            return {"number": number, "headRefName": branch, "headRefOid": head, "baseRefOid": base, "url": "u",
                    "mergeable": mergeable, "mergeStateStatus": state}

        def fired(seen, *prs):
            fresh, seen = events.new(events.read(self.base, "main", wanted, gh=self.gh({"pr list": list(prs)}),
                                                 conflicts=lambda base, head: True), seen, wanted)
            return [e.id for e in fresh], seen
        self.assertEqual(fired([], pr("CONFLICTING"))[0], [])  # what stands when it is first read is history
        _, seen = fired([])
        got = []
        for step in (pr("CONFLICTING"), pr("CONFLICTING"), pr("CONFLICTING", base="b2"), pr("UNKNOWN", "UNKNOWN", "b3"),
                     pr("MERGEABLE", base="b3"), pr("CONFLICTING", base="b4"), pr("MERGEABLE", "BEHIND", "b5"),
                     pr("MERGEABLE", "BEHIND", "b5", head="h2")):
            ids, seen = fired(seen, step, pr("CONFLICTING", number=5, branch="a-persons"))
            got += ids
        self.assertEqual(got, ["pr.conflicted:#4:h1:b1", "pr.clean:#4:h1:b3", "pr.conflicted:#4:h1:b4",
                               "pr.behind:#4:h1:b5", "pr.behind:#4:h2:b5"])
        data = events.read(self.base, "main", wanted, gh=self.gh({"pr list": [pr("CONFLICTING")]}),
                           conflicts=lambda base, head: True)[0]
        self.assertEqual(data.data, {"pr": "4", "branch": "factory/fix", "head": "h1", "url": "u"})
        self.assertTrue(data.at.endswith("+00:00"))

    def test_a_conflict_the_forge_says_is_sent_to_repair_only_once_git_says_so_too(self):
        from sfactory import events
        wanted = set(events.PR_STATES)
        stale = {"number": 4, "headRefName": "factory/fix", "headRefOid": "h1", "baseRefOid": "b1", "url": "u",
                 "mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"}
        read = lambda said: [e.name for e in events.read(  # noqa: E731
            self.base, "main", wanted, gh=self.gh({"pr list": [stale]}), conflicts=lambda base, head: said)]
        self.assertEqual(read(True), ["pr.conflicted"])
        self.assertEqual(read(False), ["pr.behind"])  # the forge's flag lagged: git merges it clean
        self.assertEqual(read(None), [])  # git can't be asked yet: not known, so no repair starts

    def test_git_says_whether_a_head_conflicts_with_its_base(self):
        from sfactory import events
        repo = self.base / "conf"
        run = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=repo,  # noqa: E731
                                        check=True, capture_output=True, text=True).stdout.strip()
        repo.mkdir()
        run("init", "-q", "-b", "main")
        (repo / "a").write_text("1\n")
        run("add", "-A")
        run("commit", "-qm", "a")
        run("remote", "add", "origin", str(repo))
        start = run("rev-parse", "HEAD")
        for name, text in (("x", "2\n"), ("y", "3\n")):
            run("checkout", "-q", "-b", name, start)
            (repo / "a").write_text(text)
            run("commit", "-qam", name)
        run("checkout", "-q", "-b", "z", start)
        (repo / "b").write_text("b\n")
        run("add", "-A")
        run("commit", "-qm", "z")
        ask = events.git_conflicts(repo)
        x, y, z = (run("rev-parse", b) for b in ("x", "y", "z"))
        self.assertEqual((ask(x, y), ask(x, z), ask("f" * 40, x)), (True, False, None))

    def routed_gh(self, routes):
        """A gh answering each call by the longest route its words contain (a REST path, `run list`)."""
        path = self.base / "gh-routes.json"
        path.write_text(json.dumps(routes))
        gh = self.base / "gh-routed"
        gh.write_text(FAKE_GH_ROUTED)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        os.environ["FAKE_GH_ROUTES"] = str(path)
        self.addCleanup(os.environ.pop, "FAKE_GH_ROUTES", None)
        return str(gh)

    def test_a_pr_or_issue_listed_again_says_nothing_twice_and_what_is_kept_does_not_grow_with_history(self):
        from sfactory import events

        def at(minute):
            return f"2026-12-01T{minute // 60:02d}:{minute % 60:02d}:00Z"

        def merged(number, when, updated):
            return {"number": number, "state": "closed", "merged_at": at(when), "updated_at": at(updated),
                    "created_at": at(when), "head": {"ref": f"f/{number}"}, "title": "t", "html_url": f"u{number}"}
        wanted = {"pr.merged", "issue.labeled"}
        seen: list[str] = []
        fired, sizes = [], []
        labels = [{"event": "labeled", "label": {"name": "bug"}, "created_at": at(0)}]
        for minute in range(41):
            if minute == 20:
                labels.append({"event": "labeled", "label": {"name": "urgent"}, "created_at": at(20)})
            on = [{"name": e["label"]["name"]} for e in labels]
            # #1 merged at the start and is commented on every minute since; one more merges each minute
            prs = [merged(1, 0, minute)] + [merged(n, n - 1, n - 1) for n in range(minute + 1, 1, -1)]
            prs.sort(key=lambda pr: pr["updated_at"], reverse=True)
            issue = {"number": 1, "title": "x", "html_url": "i1", "labels": on, "updated_at": at(minute),
                     "created_at": at(0)}  # changed every minute: a comment, not a label
            gh = self.routed_gh({"/pulls?": prs, "/issues?": [issue], "/issues/1/events": labels})
            since = events.since_of(seen)
            fresh, seen = events.new(events.read(self.base, "main", wanted, gh=gh, since=since), seen, wanted, since)
            fired += [e.id for e in fresh]
            sizes.append(len(seen))
        self.assertEqual(fired, [f"pr.merged:#{n}" for n in range(2, 22)] + ["issue.labeled:#1:urgent"]
                         + [f"pr.merged:#{n}" for n in range(22, 42)])  # each once: #1 and bug never again
        self.assertEqual(sizes[-1], sizes[5])  # 35 more merged since, and what is kept is still one read's worth

    def test_a_stand_github_has_not_worked_out_yet_forgets_nothing_and_a_closed_pr_is_forgotten(self):
        from sfactory import events
        wanted = set(events.PR_STATES)

        def pr(mergeable, number=4, state="DIRTY"):
            return {"number": number, "headRefName": "factory/fix", "headRefOid": "h1", "baseRefOid": "b1",
                    "url": "u", "mergeable": mergeable, "mergeStateStatus": state}
        seen: list[str] = []
        fired = []
        for prs in ([], [pr("CONFLICTING")], [pr("UNKNOWN", state="UNKNOWN")], [pr("CONFLICTING")],
                    [pr("CONFLICTING"), pr("CONFLICTING", 5)], [pr("CONFLICTING", 5)]):
            since = events.since_of(seen)
            got = events.read(self.base, "main", wanted, gh=self.gh({"pr list": prs}), since=since,
                              conflicts=lambda base, head: True)
            fresh, seen = events.new(got, seen, wanted, since)
            fired += [e.id for e in fresh]
        self.assertEqual(fired, ["pr.conflicted:#4:h1:b1", "pr.conflicted:#5:h1:b1"])  # #4 once, across the gap
        self.assertFalse(any(i.startswith("pr.conflicted:#4") for i in seen))  # #4 is no longer open: forgotten

    def test_a_ci_run_read_again_while_an_older_one_goes_on_is_told_once(self):
        from sfactory import events
        going = self.run_of(20, "main", None, status="in_progress", createdAt="2026-12-25T10:00:00Z")
        done = self.run_of(19, "main", createdAt="2026-12-25T10:05:00Z", updatedAt="2026-12-25T10:20:00Z")
        wanted = {"ci.failed"}
        seen: list[str] = []
        fired = []
        for runs in ([going], [done, going], [done, going], [done, going],
                     [done, {**going, "status": "completed", "conclusion": "failure",
                             "updatedAt": "2026-12-25T11:00:00Z"}]):
            since = events.since_of(seen)
            got = events.read(self.base, "main", wanted, gh=self.gh({"run list": runs}), since=since)
            fresh, seen = events.new(got, seen, wanted, since)
            fired += [e.id for e in fresh]
        self.assertEqual(fired, ["ci.failed:19", "ci.failed:20"])
        self.assertEqual(events.since_of(seen)["ci.main.ended"], "2026-12-25T11:00:00Z")

    def test_a_newly_wanted_event_takes_stock_and_the_others_go_on(self):
        from sfactory import events
        merged = [events.Event("pr.merged", f"pr.merged:#{n}") for n in (1, 2)]
        failed = [events.Event("ci.failed", f"ci.failed:{n}") for n in (7, 8)]
        _, seen = events.new(merged[:1], [], {"pr.merged"})
        fresh, seen = events.new(merged + failed[:1], seen, {"pr.merged", "ci.failed"})
        self.assertEqual([e.id for e in fresh], ["pr.merged:#2"])  # the failure was there before it was wanted
        fresh, seen = events.new(merged + failed, seen, {"pr.merged", "ci.failed"})
        self.assertEqual([e.id for e in fresh], ["ci.failed:8"])

    def test_trust_a_streak_of_approvals_and_a_trusted_step_approves_itself(self):
        trusting = json.loads(json.dumps(FEATURE))
        trusting["steps"][1]["asks"] = "until-trusted"
        repo = make_project(self.base, {"feature": trusting})
        for answer in ("changes", "approved", "approved"):
            run = runlog.start(SHOP, str(repo), "feature")
            with flow.at_ref(repo, "origin/main") as p:
                flow.begin(p, run.id, "design")
                flow.end(p, run.id, "design", "ok")
                flow.answer(p, run.id, "approve", answer)
            runlog.finish(run.id, "stopped")  # one open run of a flow at a time: the next starts once this one ends
        self.assertEqual(runlog.streak(SHOP, "feature", "approve"), 2)
        run = runlog.start(SHOP, str(repo), "feature")
        with flow.at_ref(repo, "origin/main") as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            item = flow.waiting(p, runlog.get(run.id)) or {}
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "approve")  # still asks
        runlog.finish(run.id, "stopped")
        trusting["steps"][1]["trusted_since"] = "2026-11-30"
        trusted = make_project(self.base / "t", {"feature": trusting})
        run = runlog.start(SHOP, str(trusted), "feature")
        with flow.at_ref(trusted, "origin/main") as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "build")  # approved itself
            self.assertTrue(runlog.get(run.id).steps[-1].auto)  # marked: never a person's approval
            self.assertEqual(runlog.streak(SHOP, "feature", "approve"), 2)
            # D-8: what it let through went wrong, so it loses its trust at once, with the reason
            flow.begin(p, run.id, "build")
            flow.end(p, run.id, "build", "failed")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["result"], "failed")
        lost = runlog.trust_lost(SHOP, "feature", "approve")
        self.assertIn(f"run {run.id} ended failed after this step approved itself", lost["reason"])
        self.assertEqual(runlog.streak(SHOP, "feature", "approve"), 0)  # the streak starts again
        runlog.finish(run.id, "failed")
        run = runlog.start(SHOP, str(trusted), "feature")
        with flow.at_ref(trusted, "origin/main") as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["how"], "ask")  # asks again
            gate = next(e for e in flow.plan(p, "feature") if e["id"] == "approve")
            self.assertEqual(gate["trust_lost"]["run"], lost["run"])  # what the Desk and the inbox show
            self.assertFalse(flow.passes(gate))
            flow.answer(p, run.id, "approve", "approved")
        self.assertEqual(runlog.streak(SHOP, "feature", "approve"), 1)
        runlog.finish(run.id, "stopped")
        # a run stopped by hand says nothing about the checkpoint
        flow_run = runlog.start(SHOP, str(trusted), "feature")
        runlog.finish(flow_run.id, "stopped")
        self.assertEqual(flow.miss(runlog.get(flow_run.id), {}), [])
        bad = json.loads(json.dumps(FEATURE))
        bad["steps"][1]["trusted_since"] = "soon"
        errors = "\n".join(sdlc.check(config.load(make_project(self.base / "b", {"feature": bad}))).errors)
        self.assertIn("trusted_since: the date", errors)
        self.assertIn("belongs only to a step that asks until-trusted", errors)


class PreapprovedTests(Base):
    """A human step a run was started to pass (its data says so) and an earlier step agreed to (it kept a file): through
    `flow.advance` on the shipped flows' own plans and a real run log; nothing runs."""

    RULE = {"data": "design_preapproved", "if_kept": {"from": "design-unasked", "file": "auto-ok.md"}}

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base)
        self.p = sdlc.load(config.load(self.repo))

    def start(self, pid: str = "feature-delivery", **data: str) -> str:
        return runlog.start(SHOP, str(self.repo), pid, target="task", subject=f"{pid}-{len(runlog.runs(SHOP))}",
                            data=data).id

    def next(self, run_id: str) -> str:
        view = flow.advance(self.p, runlog.get(run_id))
        return view["step"]["id"] if view["state"] == "step" else f"done:{view['result']}"

    def to_approval(self, run_id: str, kept: int | None) -> None:
        """Every step up to the design approval ends ok; the rule after the review keeps `auto-ok.md` of `kept` bytes
        (None: none)."""
        order = [e["id"] for e in flow.plan(self.p, runlog.get(run_id).process)]
        first = order.index(self.next(run_id))
        for step in order[first:order.index("approve")]:
            row = runlog.begin(run_id, step)
            runlog.output_begin(run_id, row.seq, step, row.attempt, "")
            if step == "design-unasked" and kept is not None:
                runlog.output_end(run_id, row.seq, kept=[{"name": "auto-ok.md", "bytes": kept, "sha256": ""}])
            runlog.end(run_id, "ok")

    def test_it_passes_on_the_runs_data_and_the_reviews_file_and_build_may_start(self):
        run_id = self.start(design_preapproved="yes")
        self.to_approval(run_id, 40)
        self.assertEqual(self.next(run_id), "build")
        run = runlog.get(run_id)
        row = run.steps[-1]
        self.assertEqual((row.step, row.result, row.auto, row.person), ("approve", "approved", True, False))
        build = {e["id"]: e for e in flow.plan(self.p, "feature-delivery")}["build"]
        self.assertEqual(flow.unmet(self.p, run, build), "")  # `requires` holds on the recorded approval

    def test_it_asks_without_the_data_or_without_the_file(self):
        for data, kept in (({}, 40), ({"design_preapproved": "yes"}, None), ({"design_preapproved": "yes"}, 0)):
            with self.subTest(data=data, kept=kept):
                run_id = self.start(**data)
                self.to_approval(run_id, kept)
                self.assertEqual(self.next(run_id), "approve")

    def test_only_the_latest_review_counts(self):
        run_id = self.start(design_preapproved="yes")
        self.to_approval(run_id, 40)
        row = runlog.begin(run_id, "design-unasked")  # judged once more, and this time it kept no file
        runlog.output_begin(run_id, row.seq, "design-unasked", row.attempt, "")
        runlog.end(run_id, "ok")
        entry = {e["id"]: e for e in flow.plan(self.p, "feature-delivery")}["approve"]
        self.assertFalse(flow.preapproved(self.p, runlog.get(run_id), entry))

    def unasked(self, run_id: str, kept: bool) -> None:
        row = runlog.begin(run_id, "unasked")
        runlog.output_begin(run_id, row.seq, "unasked", row.attempt, "")
        if kept:
            runlog.output_end(run_id, row.seq, kept=[{"name": "yes.md", "bytes": 60, "sha256": ""}])
        runlog.end(run_id, "ok", cause="unasked" if kept else "")

    def test_the_merge_approval_passes_after_a_repair_only_on_the_landing_rules_command(self):
        entry = {e["id"]: e for e in flow.plan(self.p, "feature-delivery")}["approve-merge"]
        run_id = self.start()
        self.unasked(run_id, False)
        self.assertFalse(flow.preapproved(self.p, runlog.get(run_id), entry))  # no file: the person is asked
        runlog.begin(run_id, "approve-merge")
        runlog.end(run_id, "approved", person=True, basis="h1")
        self.unasked(run_id, True)  # after a sync: the command said the yes still stands
        self.assertTrue(flow.preapproved(self.p, runlog.get(run_id), entry))
        self.assertEqual(self.next(run_id), "queue")  # the word skips the report, and the approval passes on its own
        row = runlog.get(run_id).steps[-1]
        self.assertEqual((row.step, row.result, row.auto), ("approve-merge", "approved", True))
        runlog.begin(run_id, "approve-merge")
        runlog.end(run_id, "changes", person=True, basis="h2")
        self.unasked(run_id, True)
        self.assertFalse(flow.preapproved(self.p, runlog.get(run_id), entry))  # the last answer sent it back: asked

    def test_a_person_who_sent_the_design_back_is_asked_again(self):
        run_id = self.start(design_preapproved="yes")
        self.to_approval(run_id, None)
        flow.answer(self.p, run_id, "approve", "changes", who="desk", person=True)
        self.assertEqual(self.next(run_id), "design")
        self.to_approval(run_id, 40)  # the review is satisfied now
        self.assertEqual(self.next(run_id), "approve")

    def build_widens(self, run_id: str) -> None:
        """The build ends done, having listed a rules file in the design's Scope; the step after it reports it."""
        for step, cause, note in (("build", "", "built all but the eval cases' tier"),
                                  ("scope", "widened", "the design's Scope now lists `.factory.toml`, which the "
                                                       "approved design did not")):
            self.assertEqual(self.next(run_id), step)
            row = runlog.begin(run_id, step)
            runlog.output_begin(run_id, row.seq, step, row.attempt, "")
            runlog.output_end(run_id, row.seq, summary=note)
            runlog.end(run_id, "ok", cause=cause)

    def test_a_wider_scope_goes_to_the_person_even_where_the_design_passed_by_itself(self):
        run_id = self.start(design_preapproved="yes")
        self.to_approval(run_id, 40)
        self.assertEqual(self.next(run_id), "build")  # the design passed by itself
        self.build_widens(run_id)
        self.assertEqual(self.next(run_id), "approve")  # asked: no auto pass for what the review never saw
        self.assertFalse(any(r.step in ("docs", "complete", "gate", "bar") for r in runlog.get(run_id).steps))

    def test_the_build_goes_on_in_its_own_session_once_the_wider_scope_is_approved(self):
        run_id = self.start()
        self.to_approval(run_id, None)
        flow.answer(self.p, run_id, "approve", "approved", who="desk", person=True)
        self.build_widens(run_id)
        flow.answer(self.p, run_id, "approve", "approved", who="desk", person=True)
        self.assertEqual(self.next(run_id), "build")
        run = runlog.get(run_id)
        build = {e["id"]: e for e in flow.plan(self.p, "feature-delivery")}["build"]
        self.assertEqual(flow.unmet(self.p, run, build), "")  # the latest yes is the one that counts
        said = flow.goes_on(self.p, run, build)
        self.assertIn("`.factory.toml`, which the approved design did not", said)
        self.assertFalse(flow.catches_up(self.p, run, build))  # nothing was sent back: no merge before it
        # a build that is sent back (a failure, a person's changes) starts afresh, told why
        row = runlog.begin(run_id, "build")
        runlog.end(run_id, "ok")
        runlog.begin(run_id, "approve-merge")
        runlog.end(run_id, "changes", person=True)
        self.assertEqual(flow.goes_on(self.p, runlog.get(run_id), build), "")

    def test_which_shipped_approvals_carry_the_rule(self):
        def rules(pid: str) -> dict:
            return {e["id"]: e["preapproved"] for e in flow.plan(self.p, pid) if e["kind"] == "human"}
        landing = {"if_kept": {"from": "unasked", "file": "yes.md"}}  # only the project's [landing] rules, by a command
        self.assertEqual(rules("feature-delivery"), {"approve": self.RULE, "approve-merge": landing})
        self.assertEqual(rules("design-to-main"), {"approve": {}, "approve-merge": landing})

    def test_a_quick_fix_has_no_review_so_its_plan_is_always_asked(self):
        run_id = self.start("quality-fix", design_preapproved="yes")
        self.to_approval(run_id, None)
        self.assertEqual(self.next(run_id), "approve")

    def test_a_step_needs_the_checkout_when_it_is_an_agents_or_its_block_says_so(self):
        needs = {e["id"]: flow.step_needs_checkout(self.p, e) for pid in ("feature-delivery", "dispatch")
                 for e in flow.plan(self.p, pid)}
        self.assertEqual({k: needs[k] for k in ("design", "approve", "open-pr", "checks", "look", "triage")},
                         {"design": True, "approve": False, "open-pr": True, "checks": True, "look": False, "triage": True})
        self.assertTrue(flow.needs_checkout(self.p, "dispatch"))

    def test_the_landing_flow_looks_at_the_lane_before_any_checkout_and_ends_there_when_it_has_nothing_to_do(self):
        steps = flow.plan(self.p, "landing")
        self.assertEqual([(e["id"], flow.step_needs_checkout(self.p, e)) for e in steps], [("look", False), ("land", True)])
        self.assertEqual(steps[0]["exits"], {"idle": "end"})


REVISING = {
    "name": "Revising", "description": "Design, approve or revise, build.", "runs_in": ["session"],
    "triggers": [{"manual": True}],
    "steps": [
        {"id": "design", "block": "repo:design", "stage": "Design", "model": "opus", "makes": ["design.md"],
         "instructions": "Write the design."},
        {"id": "approve", "block": "factory:approve",
         "exits": {"revise": "revise-design", "changes": "design", "rejected": "end"}},
        {"id": "revise-design", "block": "repo:design", "side": True, "resume": "design",
         "instructions": flow.REVISE_ONLY, "exits": {"ok": "approve"}},
        {"id": "build", "block": "repo:build", "stage": "Build", "model": "sonnet",
         "inputs": {"design": {"from": "design", "file": "design.md"}}},
        {"id": "verify", "block": "factory:verify"},
    ],
}


CHECKED = {
    "name": "Checked", "description": "Build, then CI's checks.", "runs_in": ["session"],
    "triggers": [{"manual": True}],
    "steps": [
        {"id": "build", "block": "repo:build", "stage": "Build"},
        {"id": "checks", "block": "factory:ci-checks", "on_fail": {"back_to": "build"}},
    ],
}
GH_HINT = ("hint: if you need to wait for this pull request to be reviewed, merged, or closed before continuing, use "
           "this instead of polling:\n    gh event listen --resource https://github.com/o/r/pull/7 --event x\n"
           "  - It prints the first event as a JSON line on stdout and exits; run it again to wait for the next one.\n"
           "  - See `gh event listen --help` for other event types.\n")


class RedChecksTests(Base):
    """CI red on the pull request sends the run back to its build, which is told what broke: the failed job's log,
    never the hints gh prints for people (`gh.without_hints`)."""

    def test_the_build_is_told_the_failed_jobs_log_tail_and_not_ghs_hints(self):
        repo = make_project(self.base, {"checked": CHECKED})
        tools = self.base / "bin"
        tools.mkdir()
        log = "\n".join([f"test_{i} ... ok" for i in range(40)] + [
            "ERROR: test_four_looks (test_look.RealTest.test_four_looks)",
            "BrowserError: chrome did not open its debugging port", "Ran 1908 tests", "FAILED (errors=1)"])
        (tools / "gh").write_text(f"#!/bin/sh\nprintf '%s' '{GH_HINT}' >&2\necho 7\n")
        (tools / "factory").write_text("#!/bin/sh\necho 'CHECKS #7 FAILED: Tests'\necho 'CI (https://x/runs/1):'\n"
                                       f"cat <<'EOF'\n{log}\nEOF\nexit 1\n")
        for tool in ("gh", "factory"):
            (tools / tool).chmod(0o755)
        p = sdlc.load(config.load(repo))
        run = runlog.start(SHOP, str(repo), "checked", target="task", subject="T-7")
        with mock.patch.dict(os.environ, {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}):
            flow.begin(p, run.id, "build")
            flow.end(p, run.id, "build", "ok")
            self.assertFalse(flow.execute(p, run.id, "checks")["ok"])
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "build")
            told = flow.begin(p, run.id, "build")["context"]
        self.assertIn("FAILED (errors=1)", told)
        self.assertIn("BrowserError: chrome did not open its debugging port", told)
        for noise in ("hint:", "gh event listen", "It prints the first event"):
            self.assertNotIn(noise, told)


class InstructionsTests(Base):
    """A step's instructions name the run's facts as the step's commands do ($FACTORY_SUBJECT, ${FACTORY_DATA_X});
    `advance` gives them filled in, so a session and the engine show the agent the same words."""

    def test_the_runs_facts_in_instructions_are_filled_in_and_others_are_left(self):
        named = {"name": "Named", "description": "One agent step.", "runs_in": ["session"],
                 "triggers": [{"manual": True}],
                 "steps": [{"id": "design", "block": "repo:design",
                            "instructions": "The subject is task-$FACTORY_SUBJECT in ${FACTORY_PROCESS}, "
                                            "run $FACTORY_RUN; for $FACTORY_DATA_SIZE; $HOME and $NOT_OURS stay."}]}
        repo = make_project(self.base, {"named": named})
        p = sdlc.load(config.load(repo))
        run = runlog.start(SHOP, str(repo), "named", target="task", subject="246", data={"size": "S"})
        said = flow.advance(p, run)["step"]["instructions"]
        self.assertEqual(said, f"The subject is task-246 in named, run {run.id}; for S; $HOME and $NOT_OURS stay.")
        self.assertIn("$FACTORY_SUBJECT", flow.plan(p, "named")[0]["instructions"])  # the plan itself is not changed
        flow.begin(p, run.id, "design")
        self.assertIn("task-246", flow.advance(p, runlog.get(run.id))["step"]["instructions"])  # the open step too


class ReviseTests(Base):
    """Approve with a note, Revise and the Revise setting (#456), through a real run log on a project's flow and the
    shipped feature delivery; nothing runs an agent."""

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, {"feature": FEATURE, "revising": REVISING})
        self.p = sdlc.load(config.load(self.repo))

    def designed(self, text: str = "# v1\n") -> str:
        run = runlog.start(SHOP, str(self.repo), "revising")
        out = Path(flow.begin(self.p, run.id, "design")["out"])
        (out / "design.md").write_text(text)
        self.assertTrue(flow.end(self.p, run.id, "design", "ok")["ok"])
        return run.id

    def test_revise_is_offered_only_where_a_route_leads_to_it(self):
        outcomes = {(pid, e["id"]): e["outcomes"] for pid in ("feature", "revising") for e in flow.plan(self.p, pid)
                    if e["kind"] == "human"}
        self.assertIn("revise", outcomes[("revising", "approve")])
        self.assertNotIn("revise", outcomes[("feature", "approve")])
        self.assertEqual(sdlc.check(config.load(self.repo)).errors, [])
        run = runlog.start(SHOP, str(self.repo), "feature")
        flow.begin(self.p, run.id, "design")
        flow.end(self.p, run.id, "design", "ok")
        with self.assertRaisesRegex(flow.FlowError, "an answer is one of approved, changes"):
            flow.answer(self.p, run.id, "approve", "revise", who="desk", person=True, note="shorter")

    def test_revise_needs_a_person_and_their_words(self):
        run_id = self.designed()
        for who, person, note in (("token:ci", False, "shorter"), ("desk", True, ""), ("desk", True, "   ")):
            with self.subTest(who=who, note=note), self.assertRaisesRegex(flow.FlowError, "revise is a person's"):
                flow.answer(self.p, run_id, "approve", "revise", who=who, person=person, note=note)
        self.assertEqual(runlog.get(run_id).steps[-1].step, "design")  # nothing recorded
        flow.answer(self.p, run_id, "approve", "revise", who="desk", person=True, note="Name the retry limit.")
        self.assertEqual(flow.advance(self.p, runlog.get(run_id))["step"]["id"], "revise-design")

    def test_an_answer_is_refused_by_one_rule_in_words(self):
        outcomes = ["approved", "revise", "changes", "rejected"]
        self.assertEqual(flow.answer_refusal(outcomes, True, "approved", True, "keep the name"), "")
        self.assertEqual(flow.answer_refusal(outcomes, False, "approved", True, ""), "")
        self.assertIn("this approval takes no note", flow.answer_refusal(outcomes, False, "approved", True, "a note"))
        self.assertIn("an answer is one of", flow.answer_refusal(outcomes[:1], True, "revise", True, "x"))
        self.assertEqual(flow.answer_refusal(outcomes, True, "changes", False, ""), "")  # words optional there
        self.assertEqual((flow.takes_note({"binds": "head"}), flow.takes_note({"binds": "none"}), flow.takes_note({})),
                         (False, True, True))

    def test_a_note_with_an_approval_goes_to_later_agent_steps(self):
        run_id = self.designed()
        flow.answer(self.p, run_id, "approve", "approved", who="desk", person=True, note="Keep the old name in the docs.")
        self.assertEqual(flow.advance(self.p, runlog.get(run_id))["step"]["id"], "build")  # it goes on
        began = flow.begin(self.p, run_id, "build")
        self.assertIn("The person approved and added these notes (for your work; nothing to re-check):\n"
                      "- Approve: Keep the old name in the docs.", began["context"])
        self.assertNotIn("asked for changes", began["context"])  # it is not sent back

    def test_a_revision_goes_back_to_the_decision_and_later_steps_read_its_file(self):
        run_id = self.designed("# v1\n")
        flow.answer(self.p, run_id, "approve", "revise", who="desk", person=True, note="Name the retry limit.")
        nxt = flow.advance(self.p, runlog.get(run_id))
        # it is design again: design's model and the file it must leave, then the instructions of both
        self.assertEqual((nxt["step"]["id"], nxt["step"]["model"], nxt["step"]["makes"]),
                         ("revise-design", "opus", ["design.md"]))
        self.assertEqual(nxt["step"]["instructions"].split("\n\n")[:2], ["Write the design.", flow.REVISE_ONLY])
        began = flow.begin(self.p, run_id, "revise-design")
        self.assertIn("the person asked for changes, in these words: Name the retry limit.", began["context"])
        out = Path(began["out"])
        (out / "design.md").write_text("# v2: three retries\n")
        self.assertTrue(flow.end(self.p, run_id, "revise-design", "ok")["ok"])
        self.assertEqual(flow.advance(self.p, runlog.get(run_id))["step"]["id"], "approve")  # exits.ok
        flow.answer(self.p, run_id, "approve", "approved", who="desk", person=True)
        self.assertEqual(flow.advance(self.p, runlog.get(run_id))["step"]["id"], "build")
        run = runlog.get(run_id)
        build = {e["id"]: e for e in flow.plan(self.p, "revising")}["build"]
        given = flow.input_values(self.p, run, build, 1)["design"]
        self.assertEqual(Path(given).read_text(), "# v2: three retries\n")  # the revision's, not the original
        self.assertEqual([o["work"] for o in flow.produced(self.p, run) if o["kept"]], ["design", "design"])

    def test_a_merge_revision_proves_the_work_again_and_asks_for_the_new_head(self):
        run_id = runlog.start(SHOP, str(self.repo), "feature-delivery", target="task", subject="7").id

        def walk_to(target: str) -> list[str]:
            """Every step `advance` names, ended as it passes (a decision approved), up to `target`."""
            seen: list[str] = []
            kinds = {e["id"]: e["kind"] for e in flow.plan(self.p, "feature-delivery")}
            for _ in range(40):
                step = flow.advance(self.p, runlog.get(run_id))["step"]["id"]
                if step == target:
                    return seen
                seen.append(step)
                runlog.begin(run_id, step)
                runlog.end(run_id, "approved" if kinds[step] == "human" else "ok")
            self.fail(f"never reached {target}: {seen}")

        walk_to("approve-merge")
        with self.assertRaisesRegex(flow.FlowError, "this approval takes no note"):
            flow.answer(self.p, run_id, "approve-merge", "approved", who="desk", person=True, note="ship it")
        flow.answer(self.p, run_id, "approve-merge", "revise", who="desk", person=True, note="Rename the flag.")
        merge = {e["id"]: e for e in flow.plan(self.p, "feature-delivery")}["queue"]
        self.assertIn("it was revise", flow.unmet(self.p, runlog.get(run_id), merge))  # the earlier answer is gone
        self.assertEqual(flow.advance(self.p, runlog.get(run_id))["step"]["id"], "revise-merge")
        row = runlog.begin(run_id, "revise-merge")
        runlog.output_begin(run_id, row.seq, "revise-merge", row.attempt, "")
        runlog.output_end(run_id, row.seq, head="c0ffee2")
        runlog.end(run_id, "ok")
        again = walk_to("approve-merge")
        self.assertEqual(again[:5], ["gate", "bar", "open-pr", "checks", "look"])  # reviewed, pushed and proved by CI
        self.assertEqual(again[-1], "report-merge")
        self.assertFalse({"design", "review", "build", "docs"} & set(again))
        flow.answer(self.p, run_id, "approve-merge", "approved", who="desk", person=True)
        run = runlog.get(run_id)
        self.assertEqual(run.steps[-1].basis, "c0ffee2")  # bound to the revised head
        self.assertEqual(flow.unmet(self.p, run, merge), "")

    def test_the_revise_setting_writes_its_route_and_step_and_takes_them_away(self):
        on = flow.SetRevise("approve", "design", "approve")
        changed, done = flow.preview(self.p, "feature", [on])
        steps = {s["id"]: s for s in changed["steps"]}
        self.assertEqual([s["id"] for s in changed["steps"]][:3], ["design", "approve", "revise-approve"])
        self.assertEqual(steps["approve"]["exits"], {"revise": "revise-approve", "changes": "design", "rejected": "end"})
        side = steps["revise-approve"]
        self.assertEqual((side["block"], side["side"], side["resume"], side["instructions"], side["exits"]),
                         ("repo:design", True, "design", flow.REVISE_ONLY, {"ok": "approve"}))
        self.assertEqual((done[0].what, done[0].before), ("Approve Revise", "off"))
        flow.apply(self.p, "feature", [on])
        project = sdlc.load(config.load(self.repo))
        self.assertEqual(sdlc.check(config.load(self.repo)).errors, [])
        self.assertIn("revise", {e["id"]: e for e in flow.plan(project, "feature")}["approve"]["outcomes"])
        off, _ = flow.preview(project, "feature", [flow.SetRevise("approve", "", "")])
        self.assertEqual(off["steps"], FEATURE["steps"])  # route and step gone, the rest as it was
        with self.assertRaisesRegex(flow.FlowError, "nothing changes"):
            flow.preview(project, "feature", [on])
        for op in (on, flow.SetRevise("approve", "", "")):
            self.assertEqual(flow.op_from_dict(json.loads(json.dumps(flow.op_to_dict(op)))), op)
        self.assertEqual(flow.revise_defaults(flow.plan(self.p, "feature"), "approve"), ("design", "approve"))


class DecisionsTest(unittest.TestCase):
    """A person's decision at a human step is the run's own record: a later step can require it or be given it, and
    nothing in the worktree stands for it (sfactory/flow.py `decision`, `unmet`)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        steps = [
            {"id": "gate", "block": "factory:approve", "asks": "always"},
            {"id": "build", "block": "factory:verify", "requires": {"gate": "approved"}},
            {"id": "tell", "block": "factory:verify", "inputs": {"said": {"decision": "gate"}}},
        ]
        (self.repo / ".factory" / "processes").mkdir(parents=True)
        (self.repo / ".factory" / "processes" / "p.json").write_text(json.dumps(
            {"name": "P", "description": "d", "runs_in": ["engine"], "steps": steps}))
        (self.repo / ".factory.toml").write_text("")
        self.project = sdlc.load(config.load(self.repo))

    def run_with(self, *rows):
        run = runlog.Run(id="r", project="x", root=str(self.repo), process="p", target="project", subject="", who="",
                         session="", executor="engine", billing="plan", started="t")
        run.steps = [runlog.StepRow(seq=i, step=row[0], attempt=1, begun="t", ended="t", result=row[1],
                                    cause=row[2] if len(row) > 2 else "") for i, row in enumerate(rows)]
        return run

    def entry(self, step):
        return {e["id"]: e for e in flow.plan(self.project, "p")}[step]

    def test_a_step_waits_for_the_decision_it_requires(self):
        entry = self.entry("build")
        self.assertEqual(entry["requires"], {"gate": ["approved"]})
        self.assertIn("none was given", flow.unmet(self.project, self.run_with(), entry))
        self.assertEqual(flow.unmet(self.project, self.run_with(("gate", "approved")), entry), "")

    def test_another_outcome_is_named_and_the_latest_answer_counts(self):
        entry = self.entry("build")
        self.assertIn("it was changes", flow.unmet(self.project, self.run_with(("gate", "changes")), entry))
        self.assertEqual(flow.unmet(self.project, self.run_with(("gate", "changes"), ("gate", "approved")), entry), "")
        self.assertIn("it was changes", flow.unmet(self.project, self.run_with(("gate", "approved"), ("gate", "changes")), entry))

    def test_a_step_that_failed_or_is_open_is_no_decision(self):
        self.assertIn("none was given", flow.unmet(self.project, self.run_with(("gate", None), ("gate", "failed")), self.entry("build")))

    def test_a_step_can_be_given_the_decision_as_an_input(self):
        got = flow.input_values(self.project, self.run_with(("gate", "rejected")), self.entry("tell"), 1)
        self.assertEqual(got["said"], "rejected")
        self.assertEqual(flow.input_values(self.project, self.run_with(), self.entry("tell"), 1)["said"], "")

    def check(self, steps):
        """`factory sdlc check` on a one-process project made of `steps`: its errors."""
        (self.repo / ".factory" / "processes" / "p.json").write_text(json.dumps(
            {"name": "P", "description": "d", "runs_in": ["engine"], "steps": steps}))
        return sdlc.check(config.load(self.repo)).errors

    def test_the_check_accepts_a_requirement_and_a_decision_input_on_an_earlier_human_step(self):
        errors = self.check([
            {"id": "gate", "block": "factory:approve", "asks": "always"},
            {"id": "build", "block": "factory:verify", "requires": {"gate": "approved"},
             "inputs": {"said": {"decision": "gate"}}},
        ])
        self.assertEqual([e for e in errors if "requires" in e or "decision" in e], [], errors)

    def test_the_check_refuses_a_requirement_or_a_decision_input_on_a_step_that_is_not_an_earlier_human_one(self):
        errors = self.check([
            {"id": "first", "block": "factory:verify", "requires": {"gate": "approved"}},
            {"id": "gate", "block": "factory:approve", "asks": "always"},
            {"id": "mid", "block": "factory:verify", "requires": {"first": "approved"},
             "inputs": {"said": {"decision": "first"}, "later": {"decision": "last"}}},
            {"id": "last", "block": "factory:approve", "asks": "always"},
        ])
        text = "\n".join(errors)
        self.assertIn("step `first`: requires: `gate` is not an earlier human step", text)  # a later step
        self.assertIn("step `mid`: requires: `first` is not an earlier human step", text)  # earlier, but not human
        self.assertIn("step `mid`: inputs.said: `first` is not an earlier human step", text)
        self.assertIn("step `mid`: inputs.later: `last` is not an earlier human step", text)

    ANY = {"any": [{"gate": "approved"}, {"checks": "merged"}]}  # a person's yes, or a merge they made by hand

    def alternatives(self):
        return self.check([
            {"id": "gate", "block": "factory:approve", "asks": "always"},
            {"id": "checks", "block": "factory:ci-checks", "exits": {"merged": "land"}},
            {"id": "land", "block": "factory:verify", "requires": self.ANY},
        ])

    def test_a_requirement_with_alternatives_is_met_by_any_one_of_them(self):
        self.assertEqual([e for e in self.alternatives() if "requires" in e], [])
        self.project = sdlc.load(config.load(self.repo))
        entry = {e["id"]: e for e in flow.plan(self.project, "p")}["land"]
        self.assertEqual(entry["requires"], {"any": [{"gate": ["approved"]}, {"checks": ["merged"]}]})
        unmet = flow.unmet(self.project, self.run_with(), entry)
        self.assertIn("`gate`", unmet)
        self.assertIn("`checks`", unmet)  # each way it could be met is said
        self.assertEqual(flow.unmet(self.project, self.run_with(("gate", "approved")), entry), "")
        self.assertEqual(flow.unmet(self.project, self.run_with(("checks", "ok", "merged")), entry), "")
        self.assertNotEqual(flow.unmet(self.project, self.run_with(("checks", "ok")), entry), "")  # passed, not merged
        self.assertNotEqual(flow.unmet(self.project, self.run_with(("gate", "changes")), entry), "")

    def test_every_way_to_a_gated_step_is_a_persons_decision_or_their_own_act(self):
        steps = [{"id": "gate", "block": "factory:approve", "asks": "always"},
                 {"id": "unasked", "block": "factory:unasked"},
                 {"id": "land", "block": "factory:landed", "requires": {"any": [{"gate": "approved"},
                                                                                 {"unasked": "unasked"}]}}]
        self.assertIn("requires none of them in one of its ways", "\n".join(self.check(steps)))  # a script's word alone
        steps[2]["requires"] = {"any": [{"gate": "approved"}, {"checks": "merged"}]}
        steps.insert(1, {"id": "checks", "block": "factory:ci-checks", "exits": {"merged": "land"}})
        self.assertNotIn("requires none", "\n".join(self.check(steps)))  # a merge the person made is their yes

    def test_each_alternative_is_checked_as_a_requirement_is(self):
        for bad, needle in [
            ({"any": []}, "requires.any"),
            ({"any": [{"gate": "approved"}, {"later": "merged"}]}, "`later` is not an earlier step"),
            ({"any": [{"gate": "approved"}, {"checks": "maybe"}]}, "requires.checks: one or more of merged"),
            ({"any": [{"checks": "approved"}]}, "requires.checks: one or more of merged"),
        ]:
            problems = sdlc.requires_problems(bad, self.project.catalog, ["gate", "checks"],
                                              {"gate": self.project.catalog.human_outcomes, "checks": ["merged"]})
            self.assertTrue(any(needle in p for p in problems), (bad, problems))
        self.assertEqual(sdlc.requires_problems({"gate": "approved"}, self.project.catalog, ["gate"],
                                                {"gate": self.project.catalog.human_outcomes}), [])  # the one form

    def test_a_requirement_that_cannot_be_met_is_refused_at_check_time(self):
        for bad, needle in [({"later": "approved"}, "not an earlier step"), ({"gate": "maybe"}, "one or more of"), ({}, "requires")]:
            problems = sdlc.requires_problems(bad, self.project.catalog, ["gate"],
                                              {"gate": self.project.catalog.human_outcomes})
            self.assertTrue(any(needle in p for p in problems), (bad, problems))


class RunPathTest(unittest.TestCase):
    """Everything the factory runs in a run's worktree finds the repo's own tools (`[worktree] path`), not only its agent."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".factory.toml").write_text('[worktree]\npath = [".venv/bin", "tools"]\n')
        tool = self.root / ".venv" / "bin" / "repo-tool"
        tool.parent.mkdir(parents=True)
        tool.write_text("#!/bin/sh\necho found\n")
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
        self.run_ = runlog.Run(id="r", project="x", root=str(self.root), process="p", target="project", subject="",
                               who="", session="", executor="engine", billing="plan", started="t")

    def test_a_steps_environment_has_the_repos_folders_first_on_path(self):
        path = flow._env(self.run_, "verify", "run", 1)["PATH"].split(os.pathsep)
        self.assertEqual(path[:2], [str(self.root / ".venv/bin"), str(self.root / "tools")])
        self.assertIn(os.environ["PATH"].split(os.pathsep)[0], path)  # the rest of PATH follows

    def test_a_command_a_step_runs_finds_a_tool_the_repos_environment_installs(self):
        done = flow.run_action(self.root, {"run": "repo-tool", "name": "t"}, flow._env(self.run_, "verify", "run", 1))
        self.assertEqual(done["code"], 0, done)

    def test_a_repo_without_the_setting_gets_the_path_it_always_had(self):
        (self.root / ".factory.toml").write_text("")
        self.assertEqual(flow._env(self.run_, "verify", "run", 1)["PATH"], os.environ["PATH"])

    def test_a_broken_config_leaves_the_step_its_environment(self):
        (self.root / ".factory.toml").write_text("[nonsense\n")
        self.assertEqual(flow._env(self.run_, "verify", "run", 1)["PATH"], os.environ["PATH"])


if __name__ == "__main__":
    unittest.main()
