"""The full test suite as a flow other flows may call (`test-suite`, `deprecation-check`): no shipped delivery flow
runs it (CI is the one full run), and a flow of a project's own that calls it gets where a call's failure and pass go,
the condition after a step that changed files, the deprecation step, removing a call, and the log of a failed command. Every repo
and `gh` here is local and synthetic. Run: python3 -m unittest discover -s tests"""

import contextlib
import dataclasses
import io
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # test_flow's fixtures

from sfactory import callflow, causes, cli, config, flow, outputs, runlog, sdlc, upgrade  # noqa: E402
from sfactory.ui import flowgraph  # noqa: E402
from test_flow import SHOP, Base, git, make_project  # noqa: E402

MANUAL = [{"manual": True}]
OK = 'kind = "script"\nname = "Ok"\ndoes = "Passes."\nrun = ["true"]\nruns_in = ["session", "engine"]\n'
GATE = '[verify]\ncommands = ["test ! -f broken"]\n'
CALLERS = ("feature-delivery", "quick-change", "upgrade")  # the delivery flows: CI's checks prove their change


def flow_of(*steps, **over):
    return {"name": "A flow", "runs_in": ["session", "engine"], "triggers": MANUAL, "steps": list(steps), **over}


def call(sid, target, **over):
    return {"id": sid, "block": "factory:flow", "flow": target, **over}


# a project's own flow that proves its change with the full suite, and again after a later step that changed files
PROVED = flow_of(
    {"id": "build", "block": "factory:implement-feature", "description": "Build"},
    call("verify", "test-suite", description="Tests on the finished work", on_fail={"back_to": "build"}),
    {"id": "docs", "block": "factory:sync-docs", "description": "Docs"},
    {"id": "docs-changed", "block": "factory:changed-since", "description": "Did the docs change files?",
     "inputs": {"step": "docs"}, "exits": {"changed": "tests-after-docs"}},
    call("tests-after-docs", "test-suite", description="Tests after the docs", side=True,
         exits={"ok": "open-pr"}, on_fail={"back_to": "build"}),
    {"id": "open-pr", "block": "factory:open-pr", "description": "Open the PR"})


class Suite(Base):
    def make(self, flows: dict, toml: str = GATE) -> Path:
        repo = make_project(self.base, flows, toml=toml)
        (repo / ".factory/blocks/ok.toml").write_text(OK)
        self.push(repo, "the ok block")
        path = mock.patch.dict(os.environ, {"PATH": f"{ROOT / 'home/bin'}{os.pathsep}{os.environ['PATH']}"})
        path.start()
        self.addCleanup(path.stop)
        self.repo = repo
        return repo

    def push(self, repo: Path, words: str) -> None:
        git("add", "-A", cwd=repo)
        git("commit", "-qm", words, cwd=repo)
        git("push", "-q", "origin", "HEAD:main", cwd=repo)

    def project(self) -> sdlc.Project:
        return sdlc.load(config.load(self.repo))

    def start(self, pid: str) -> str:
        """A run on a branch of its own, reading the flow as pushed (as the engine's does)."""
        self.p = self.project()
        git("checkout", "-qB", f"factory/{pid}", "origin/main", cwd=self.repo)
        self.run_id = runlog.start(SHOP, str(self.repo), pid).id
        return self.run_id

    def next(self) -> str:
        view = flow.advance(self.p, runlog.get(self.run_id))
        return view["step"]["id"] if view["state"] == "step" else f"done:{view['result']}"

    def agent(self, step: str, *, keep: dict | None = None, **files: str) -> dict:
        self.assertEqual(self.next(), step)
        began = flow.begin(self.p, self.run_id, step)
        for name, text in files.items():
            (self.repo / name).write_text(text)
        for name, text in (keep or {}).items():
            (Path(began["out"]) / name).write_text(text)
        with mock.patch.dict(os.environ, {"PATH": f"{ROOT / 'home' / 'bin'}{os.pathsep}{os.environ['PATH']}"}):
            self.assertTrue(flow.end(self.p, self.run_id, step, "ok")["ok"])  # a check runs `factory`, from here
        return began

    def script(self, step: str) -> dict:
        self.assertEqual(self.next(), step)
        return flow.execute(self.p, self.run_id, step)

    def ran(self) -> list[str]:
        return [s.step for s in runlog.get(self.run_id).steps]


class WholeGate(Suite):
    def test_the_quality_flow_runs_every_tier_whatever_the_change_touches(self):
        tier = '[[verify.tier]]\nname = "slow"\nwhen = ["slow/**"]\ncommands = ["exit 7"]\n'
        self.make({}, toml=GATE + tier)
        self.start("test-suite")
        done = self.script("run")
        self.assertFalse(done["ok"])
        self.assertEqual([h["name"] for h in done["hooks"]], ["test ! -f broken", "exit 7"])


class CallRoutes(Suite):
    def test_no_delivery_flow_runs_the_full_suite_and_ci_sends_red_back_to_the_work(self):
        with flow.at_library() as library:
            for fid in ("test-suite", "deprecation-check"):
                self.assertEqual(library.processes[fid]["department"], "quality")
            for pid in CALLERS:
                entries = flow.plan(library, pid)
                # no full test run: only the tiers that never run in CI, when the change touches them (gate.named)
                local = [e for e in entries if e.get("run_from") == "verify"]
                self.assertEqual([e["inputs"].get("tiers") for e in local], ["evals"] if pid != "upgrade" else [], pid)
                checks = [e for e in entries if e["block"] == "factory:ci-checks"]
                work = "upgrade" if pid == "upgrade" else "build"
                # one CI wait, on the head the person is asked about: nothing changes it after the checks
                self.assertEqual([c["on_fail"] for c in checks], [{"back_to": work}], pid)
                self.assertEqual({e["calls"][-1][1] for e in entries if e["block"] == "factory:deprecations"},
                                 {"deprecation-check"} if pid == "upgrade" else set())
                nodes = list(flowgraph.nodes(entries, sdlc.stages(callflow.expand(library, pid).steps), str))
                titles = []
                while nodes:
                    node = nodes.pop()
                    titles.append(node.title)
                    nodes += [*node.inside, *node.branch]
                self.assertNotIn("Run", titles, pid)

    def test_a_calls_failure_and_pass_go_where_the_caller_says(self):
        two = flow_of({"id": "one", "block": "repo:ok"}, {"id": "own", "block": "repo:ok", "on_fail": "continue"})
        self.make({"two": two, "main": flow_of(
            {"id": "work", "block": "repo:ok"}, call("prove", "two", on_fail={"back_to": "work"}),
            call("suite", "test-suite", description="Prove it", side=True, exits={"ok": "last"},
                 on_fail={"back_to": "work"}),
            {"id": "last", "block": "repo:ok", "on_fail": {"back_to": "suite"}})})
        made = callflow.expand(self.project(), "main")
        self.assertEqual(made.problems, [])
        by = {s["id"]: s for s in made.steps}
        self.assertEqual(by["prove.one"]["on_fail"], {"back_to": "work"})
        self.assertEqual(by["prove.own"]["on_fail"], "continue")  # a step's own wins
        self.assertEqual(by["suite.run"]["exits"], {"ok": "last"})
        self.assertEqual(by["suite.run"]["description"], "Prove it")  # one step goes by the call's name
        self.assertNotIn("description", by["prove.one"])
        self.assertEqual(sdlc.check(config.load(self.repo)).errors, [])

    def test_a_failure_in_the_called_flow_goes_back_to_the_callers_step(self):
        self.make({"proved": PROVED})
        self.start("proved")
        self.agent("build", broken="x\n")
        self.assertFalse(self.script("verify.run")["ok"])
        self.assertEqual(self.next(), "build")

    def test_inside_a_flow_that_is_itself_called_the_routes_keep_their_prefix(self):
        self.make({"proved": PROVED, "outer": flow_of(call("ship", "proved"))})
        by = {s["id"]: s for s in callflow.expand(self.project(), "outer").steps}
        self.assertEqual(by["ship.verify.run"]["on_fail"]["back_to"], "ship.build")
        self.assertEqual(by["ship.tests-after-docs.run"]["exits"], {"ok": "ship.open-pr"})
        self.assertEqual(by["ship.docs-changed"]["exits"], {"changed": "ship.tests-after-docs.run"})

    def test_what_a_call_may_not_say_is_refused(self):
        human = flow_of({"id": "ask", "block": "factory:approve"})
        agent = flow_of({"id": "work", "block": "repo:build"})
        self.make({"human": human, "agent": agent, "main": flow_of({"id": "a", "block": "repo:ok"})})
        project = self.project()
        for step, words in (
                (call("c", "test-suite", exits={"changed": "a"}), "`exits` on a call is"),
                (call("c", "test-suite", exits={"ok": "a", "x": "a"}), "`exits` on a call is"),
                (call("c", "agent", exits={"ok": "a"}), "must end in a script step"),
                (call("c", "human", on_fail={"back_to": "a"}), "has no script step")):
            with self.subTest(words):
                made = callflow.expand(project, "main", flow_of({"id": "a", "block": "repo:ok"}, step))
                self.assertTrue(any(words in p for p in made.problems), made.problems)


class Condition(Suite):
    def summary(self, step: str) -> str:
        return [o["summary"] for o in runlog.outputs(self.run_id) if o["step"] == step][-1]

    def to_the_docs(self, **docs: str) -> None:
        self.agent("build", **{"a.txt": "work\n"})
        self.assertTrue(self.script("verify.run")["ok"])
        self.agent("docs", **docs)

    def test_an_unchanged_step_runs_no_tests_and_says_so(self):
        self.make({"proved": PROVED})
        self.start("proved")
        self.to_the_docs()
        self.assertTrue(self.script("docs-changed")["ok"])
        self.assertEqual(self.next(), "open-pr")
        self.assertNotIn("tests-after-docs.run", self.ran())
        self.assertEqual(self.summary("docs-changed"), "Docs changed no files since the tests last passed")

    def test_a_changed_step_runs_them_and_a_loop_back_that_proves_the_tree_skips_them(self):
        self.make({"proved": PROVED})
        self.start("proved")
        self.to_the_docs(broken="the docs step breaks the tests\n")
        self.script("docs-changed")
        self.assertEqual(self.summary("docs-changed"), "Docs changed files since the tests last passed")
        self.assertFalse(self.script("tests-after-docs.run")["ok"])
        self.assertEqual(self.next(), "build")
        flow.begin(self.p, self.run_id, "build")
        (self.repo / "broken").unlink()
        flow.end(self.p, self.run_id, "build", "ok")
        self.assertTrue(self.script("verify.run")["ok"])
        self.agent("docs")
        self.script("docs-changed")
        self.assertEqual(self.next(), "open-pr")  # `verify` proved the tree the first docs step left
        self.assertEqual(self.ran().count("tests-after-docs.run"), 1)

    def test_a_changed_step_whose_tests_pass_goes_on_to_the_pr(self):
        self.make({"proved": PROVED})
        self.start("proved")
        self.to_the_docs(**{"b.txt": "a fix\n"})
        self.script("docs-changed")
        self.assertTrue(self.script("tests-after-docs.run")["ok"])
        self.assertEqual(self.next(), "open-pr")

    def test_inside_a_calling_flow_the_prefixed_step_is_read(self):
        self.make({"proved": PROVED, "outer": flow_of(call("ship", "proved"))})
        self.start("outer")
        self.agent("ship.build", **{"a.txt": "work\n"})
        self.script("ship.verify.run")
        self.agent("ship.docs", **{"b.txt": "a fix\n"})
        self.assertTrue(self.script("ship.docs-changed")["ok"])
        self.assertEqual(self.next(), "ship.tests-after-docs.run")

    def test_a_step_whose_tree_could_not_be_read_counts_as_a_change(self):
        self.make({"proved": PROVED})
        self.start("proved")
        self.agent("build", **{"a.txt": "work\n"})
        self.script("verify.run")
        with mock.patch.object(outputs, "snapshot", side_effect=OSError("no git")):
            flow.begin(self.p, self.run_id, "docs")
            flow.end(self.p, self.run_id, "docs", "ok")
        run = runlog.get(self.run_id)
        self.assertEqual(flow.changed_since_tests(self.p, run, "docs", "docs-changed"), (True, "Docs"))

    def test_a_step_that_is_not_an_earlier_one_is_refused_by_check_and_fails_when_it_runs(self):
        self.make({"proved": PROVED})
        for step in ("nothing", "open-pr"):
            bad = json.loads(json.dumps(PROVED))
            next(x for x in bad["steps"] if x["id"] == "docs-changed")["inputs"] = {"step": step}
            (self.repo / ".factory/processes/proved.json").write_text(json.dumps(bad))
            errors = sdlc.check(config.load(self.repo)).errors
            self.assertTrue(any(f"step `docs-changed`: inputs.step: `{step}` is not an earlier step" in e
                                for e in errors), errors)
        gone = json.loads(json.dumps(PROVED))
        gone["steps"] = [x for x in gone["steps"] if x["id"] != "docs"]  # a removed step is found the same way
        (self.repo / ".factory/processes/proved.json").write_text(json.dumps(gone))
        self.assertTrue(any("`docs` is not an earlier step" in e for e in sdlc.check(config.load(self.repo)).errors))
        run = runlog.start(SHOP, str(self.repo), "proved")
        with self.assertRaisesRegex(flow.FlowError, "no step `nothing` in this flow"):
            flow.changed_since_tests(self.project(), run, "nothing", "docs-changed")

    def test_the_command_fails_on_a_step_the_flow_does_not_have(self):
        self.make({"proved": PROVED})
        self.start("proved")
        self.to_the_docs()
        entry = next(e for e in flow.plan(self.p, "proved") if e["id"] == "docs-changed")
        result = flow.run_action(self.repo, {"run": "factory step changed"}, flow.step_env(
            runlog.get(self.run_id), entry["id"], "run", 1, {"step": "gone"}))
        self.assertEqual(result["code"], 1)
        self.assertIn("no step `gone` in this flow", "\n".join(result["tail"]))

    def test_the_pinned_flow_is_read_not_the_one_merged_since(self):
        self.make({"proved": PROVED})
        self.start("proved")
        flow.pin_run(self.repo, self.run_id, "origin/main")
        self.to_the_docs(**{"b.txt": "a fix\n"})
        gone = json.loads(json.dumps(PROVED))
        gone["steps"] = [x for x in gone["steps"] if x["id"] not in ("docs", "docs-changed", "tests-after-docs")]
        (self.repo / ".factory/processes/proved.json").write_text(json.dumps(gone))
        self.push(self.repo, "the flow without the docs step")
        self.assertTrue(self.script("docs-changed")["ok"])
        self.assertEqual(self.next(), "tests-after-docs.run")

    def test_git_that_cannot_tell_is_an_error(self):
        self.make({"proved": PROVED})
        run = runlog.start(SHOP, str(self.base), "proved")  # no repository there
        with self.assertRaisesRegex(flow.FlowError, "git cannot tell what changed against main"):
            flow.branch_changed(self.project(), run)


class ChatDriven(Suite):
    def test_beginning_and_ending_an_agent_step_from_a_chat_holds_and_frees_that_chat(self):
        self.make({"proved": PROVED})
        self.start("proved")
        self.assertEqual(self.next(), "build")

        def sdlc_run(*argv: str) -> None:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["--repo", str(self.repo), "sdlc", "run", *argv]), 0)

        sdlc_run("begin", self.run_id, "build", "--session", "chat-1")
        held = runlog.driven("chat-1")
        self.assertEqual(held.id if held else "", self.run_id)
        sdlc_run("end", self.run_id, "build", "--result", "ok")
        self.assertIsNone(runlog.driven("chat-1"))


NOTHING_KEPT = {"tasks.json": '{"tasks": []}\n'}  # the upgrade step's kept tasks: none


# The plan step's `factory`: the real command, with only the outside faked (no open PR, no advisory, a registry
# where every package has one newer minor version).
PLAN_FACTORY = f"""#!/usr/bin/env python3
import os, sys
if sys.argv[1:3] != ["step", "upgrade-plan"]:
    os.execv("{ROOT / 'home/bin/factory'}", ["factory", *sys.argv[1:]])
sys.path.insert(0, "{ROOT / 'plugins/factory'}")
from sfactory import cli, gh, registries
gh.api = lambda root, *args: [[]]
registries.LOOKUP["pip"] = lambda name, fetch: (["1.0.0", "1.1.0"], [], [])
sys.exit(cli.main(sys.argv[1:]))
"""


class Upgrade(Suite):
    TOML = GATE + '[upgrade]\ndeprecation_check = ["test ! -f old"]\n'

    def setUp(self):
        super().setUp()
        self.make({"upgrade": {"extends": "factory:upgrade"}}, toml=self.TOML)
        bin_dir = self.base / "plan-bin"
        bin_dir.mkdir()
        (bin_dir / "factory").write_text(PLAN_FACTORY)
        (bin_dir / "factory").chmod(0o755)
        path = mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"})
        path.start()
        self.addCleanup(path.stop)

    def planned(self) -> None:
        """A pin with a newer version: code plans it, and the agent is started on the plan."""
        (self.repo / "requirements.txt").write_text("a==1.0.0\n")
        self.push(self.repo, "a pin")
        self.start("upgrade")
        made = self.script("plan")
        self.assertTrue(made["ok"], made)

    def test_nothing_to_upgrade_ends_with_no_agent_no_tests_and_no_pr(self):
        self.start("upgrade")
        self.assertTrue(self.script("plan")["ok"])
        self.assertEqual(self.next(), "done:ok")
        self.assertEqual(self.ran(), ["plan"])

    def test_an_attempt_that_changes_nothing_after_a_failed_check_never_ends_ok_without_a_pr(self):
        self.planned()
        self.agent("upgrade", keep={"pr.md": "a 1 → 2\n", **NOTHING_KEPT}, old="calls the old API\n")
        self.script("file-tasks")
        self.script("moved")
        self.assertFalse(self.script("deprecations.run")["ok"])
        self.agent("upgrade", keep={"pr.md": "a 1 → 2\n", **NOTHING_KEPT})  # changes nothing
        self.script("file-tasks")
        self.script("moved")
        self.assertFalse(self.script("deprecations.run")["ok"])  # the check runs again, and fails the same way
        view = flow.advance(self.p, runlog.get(self.run_id))  # a person decides: it never ends ok without a PR
        self.assertEqual((view["step"]["id"], view["how"]), ("deprecations.run", "ask"))
        self.assertEqual(self.ran().count("deprecations.run"), 2)

    def test_a_clean_upgrade_goes_on_to_its_pr(self):
        self.planned()
        self.agent("upgrade", keep={"pr.md": "a 1 → 2\n", **NOTHING_KEPT}, **{"a.txt": "2\n"})
        for step in ("file-tasks", "moved", "deprecations.run"):
            self.assertTrue(self.script(step)["ok"], step)
        self.assertEqual(self.next(), "open-pr")


class Deprecations(Base):
    def cfg(self, *commands: str) -> config.Config:
        (self.base / "sub").mkdir(exist_ok=True)
        for rel in ("ours.py", "sub/inner.py"):
            (self.base / rel).write_text("x\n")
        cfg = config.load(self.base)
        return dataclasses.replace(cfg, upgrade=dataclasses.replace(cfg.upgrade, deprecation_check=list(commands)))

    def test_a_warning_from_our_file_fails_also_after_a_cd(self):
        for command, named in (("echo 'ours.py:3: DeprecationWarning: old'", "ours.py:3"),
                               ("cd sub && echo 'inner.py:7: DeprecationWarning: old'", "sub/inner.py:7")):
            with self.assertRaisesRegex(ValueError, f"deprecations in our code: {named}"):
                upgrade.check_deprecations(self.cfg(command), lambda line: None)

    def test_a_failing_command_fails_by_name_and_none_set_says_not_checked(self):
        with self.assertRaisesRegex(ValueError, "`exit 3` failed \\(exit 3\\)"):
            upgrade.check_deprecations(self.cfg("exit 3"), lambda line: None)
        self.assertTrue(upgrade.check_deprecations(self.cfg()).startswith("Not checked"))
        other = "echo '/x/site-packages/dep.py:3: DeprecationWarning: theirs'"
        self.assertEqual(upgrade.check_deprecations(self.cfg(other), lambda line: None), "No deprecations from our code")

    def test_the_output_reaches_the_caller_line_by_line_as_it_comes(self):
        """The command waits for a file the test writes only once it has been given the first line."""
        go, said = self.base / "go", []

        def out(line: str) -> None:
            said.append(line)
            if line == "one":
                go.write_text("")

        command = f"echo one; n=0; until [ -f '{go}' ] || [ $n -ge 100 ]; do n=$((n+1)); sleep 0.1; done; [ -f '{go}' ] && echo two"
        upgrade.check_deprecations(self.cfg(command), out)
        self.assertEqual(said, [f"$ {command}", "one", "two"])


class Removal(Suite):
    def gh(self) -> str:
        gh = self.base / "gh"
        gh.write_text('#!/bin/sh\necho "$@" >> "$0.log"\necho https://example.test/pr/9\n')
        gh.chmod(0o755)
        return str(gh)

    def published(self, pid: str, steps: list[str], first: tuple[flow.Op, ...] = ()) -> tuple[list[flow.Done], sdlc.Project]:
        cfg, gh = config.load(self.repo), self.gh()
        ops = [*first, *(flow.Remove(s) for s in steps)]
        _, done = flow.preview(self.project(), pid, ops)
        made = flow.publish(cfg, pid, ops, gh=gh)
        self.assertEqual(Path(gh + ".log").read_text().count("pr create"), 1)
        git("fetch", "-q", "origin", made["branch"], cwd=self.repo)
        git("checkout", "-q", "FETCH_HEAD", cwd=self.repo)
        return done, self.project()

    def test_every_test_run_of_a_flow_leaves_in_one_pr(self):
        self.make({"proved": PROVED})
        done, after = self.published("proved", ["verify", "tests-after-docs"])
        self.assertFalse([e["id"] for e in flow.plan(after, "proved") if e.get("run_from") == "verify"])
        self.assertEqual(sdlc.check(config.load(self.repo)).errors, [])
        rows = {d.op.step: d.after for d in done}
        self.assertEqual(rows["verify"], "removed")
        self.assertIn('"changed" from Did the docs change files? no longer changes where the run goes',
                      rows["tests-after-docs"])

    def test_the_upgrades_check_leaves_in_one_pr(self):
        self.make({"upgrade": {"extends": "factory:upgrade"}})
        done, after = self.published("upgrade", ["deprecations"])
        self.assertEqual([e["id"] for e in flow.plan(after, "upgrade")], ["plan", "upgrade", "file-tasks", "moved", "open-pr", "checks"])
        self.assertEqual([d.after for d in done], ["removed"])


class FailedLog(Suite):
    def test_a_failed_commands_whole_output_is_kept_and_the_step_sent_back_is_told_where(self):
        self.make({"proved": PROVED}, toml='[verify]\ncommands = ["seq 1 3000; echo the last line; exit 1"]\n')
        self.start("proved")
        self.agent("build", **{"a.txt": "x\n"})
        self.assertFalse(self.script("verify.run")["ok"])
        log = outputs.folder(self.run_id, "verify.run", 1) / "log.txt"
        self.assertEqual(log.read_text().splitlines()[1:3], ["1", "2"])
        self.assertTrue(log.read_text().endswith("the last line\n"))
        entry = next(e for e in flow.plan(self.p, "proved") if e["id"] == "build")
        told = flow.feedback(self.p, runlog.get(self.run_id), entry)
        self.assertIn(f"Full output: {log}", told)
        self.assertIn("the last line", told)
        self.assertIn("run the tests you name", told)

    def test_a_long_note_keeps_its_first_two_lines_and_its_end(self):
        said = "what failed\nwhere\n" + "x" * 2000 + "\nthe end"
        cut = flow._clip(said)
        self.assertTrue(cut.startswith("what failed\nwhere\n…\n"))
        self.assertTrue(cut.endswith("the end"))
        self.assertLess(len(cut), 710)
        self.assertEqual(flow._clip("short"), "short")

    def test_a_command_cut_off_by_its_limit_leaves_what_it_had_written(self):
        log = self.base / "out" / "log.txt"
        done = flow.run_action(self.base, {"run": "echo begun; exec sleep 30", "timeout_seconds": 1}, dict(os.environ), log)
        self.assertEqual(done["code"], causes.TIMED_OUT)
        self.assertEqual(log.read_text().splitlines()[1:], ["begun", "timed out after 1 s"])

    def test_a_passing_command_leaves_no_log(self):
        log = self.base / "log.txt"
        flow.run_action(self.base, {"run": "echo fine"}, dict(os.environ), log)
        self.assertFalse(log.exists())



def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def until(check, what: str) -> None:
    """Wait for `check()`, a state the test is about, up to the one deadline a test run has."""
    deadline = time.monotonic() + 10
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError(f"still not {what}")
        time.sleep(0.05)


class Commands(Suite):
    """A script step's commands end when they end: the factory gives them no time of its own, so a step that waits
    (for CI, for its landing) ends at its own declared wait. A command that is stopped, at a limit its project declared
    or because the step is stopped under it, goes with every process it started."""

    def test_a_steps_commands_are_given_no_time_limit(self):
        self.make({"proved": PROVED}, toml='[verify]\ncommands = ["true"]\n')
        self.start("proved")
        self.agent("build", **{"a.txt": "x\n"})
        given, real = [], flow.run_action

        def spy(root, action, env, log=None, started=None, always=False):
            given.append(action)
            return real(root, action, env, log, started, always)

        with mock.patch.object(flow, "run_action", spy):
            self.assertTrue(self.script("verify.run")["ok"])
        self.assertTrue(given)
        self.assertEqual([a["name"] for a in given if "timeout_seconds" in a], [])

    def test_a_command_stopped_at_its_declared_limit_takes_every_process_it_started(self):
        child = self.base / "child"
        done = flow.run_action(self.base, {"run": f"sleep 30 & echo $! > {child}; wait", "timeout_seconds": 1},
                               dict(os.environ))
        self.assertEqual(done["code"], causes.TIMED_OUT)
        until(lambda: not alive(int(child.read_text())), "gone: the command's own child")

    def test_a_command_whose_step_is_stopped_under_it_takes_every_process_it_started(self):
        child, leader = self.base / "child", []

        def started(pid: int) -> None:
            leader.append(pid)
            until(lambda: child.exists() and child.read_text().strip(), "started: the command's child")
            raise KeyboardInterrupt  # the step stopped: a cancel, a shutdown

        with self.assertRaises(KeyboardInterrupt):
            flow.run_action(self.base, {"run": f"sleep 30 & echo $! > {child}; wait"}, dict(os.environ),
                            started=started)
        until(lambda: not alive(int(child.read_text())), "gone: the command's own child")
        until(lambda: not alive(leader[0]), "gone: the command")


if __name__ == "__main__":
    unittest.main()
