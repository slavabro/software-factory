"""`factory doctor`: the project's doctor flow, run in a scratch worktree prepared like a run (sfactory/doctor.py,
sdlc/flows/doctor.json). The point of each case is a gap a real ticket once found at the cost of a run: a tool the gate
calls by name that a step's environment did not have, a flow that reads a variable the factory no longer sets, a setup
that fails. The doctor is a flow, so a project adds a check, and the verdict is the run's own result."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import config, doctor, flow, runlog, sdlc  # noqa: E402

TOOL = "#!/bin/sh\necho tool-ran\n"


def git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True)


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        env = unittest.mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state")})
        env.start()
        self.addCleanup(env.stop)

    def repo(self, toml: str, files: dict[str, str] | None = None) -> config.Config:
        origin, clone = self.base / "origin.git", self.base / "clone"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True)
        (clone / ".factory.toml").write_text(toml)
        for name, text in {"bin/repo-tool": TOOL, **(files or {})}.items():
            path = clone / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            path.chmod(0o755)
        git("add", "-A", cwd=clone)
        git("commit", "-q", "-m", "x", cwd=clone)
        git("branch", "-M", "main", cwd=clone)
        git("push", "-q", "-u", "origin", "main", cwd=clone)
        return config.load(clone)

    def diagnose(self, cfg: config.Config) -> tuple[int, list[str]]:
        lines: list[str] = []
        code = doctor.run(cfg, agent=False, out=lines.append)
        return code, lines

    def test_a_gate_that_calls_a_repo_tool_by_name_passes_when_the_repos_path_reaches_a_step(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[verify]\ncommands = ["repo-tool"]\n[worktree]\npath = ["bin"]\n')
        code, lines = self.diagnose(cfg)
        self.assertEqual(code, 0, "\n".join(lines))
        self.assertRegex(lines[-1], r"all \d+ pass \(1 skipped\)$")  # the sandbox probe is the one skipped without an agent

    def test_the_same_gate_fails_by_name_when_the_tool_is_not_on_the_path(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[verify]\ncommands = ["repo-tool"]\n')
        code, lines = self.diagnose(cfg)
        text = "\n".join(lines)
        self.assertEqual(code, 1, text)
        self.assertIn("The project's own gate", text)
        self.assertIn("FAILS", text)
        self.assertIn("not found", text)  # the line that says why: the shell's own words
        self.assertIn("flow doctor, step gate: `repo-tool`", text)  # and the commands check names the step that calls it
        self.assertRegex(lines[-1], r"\n2 of \d+ failed")  # one cause, found twice, each by the check made to find it

    def test_every_check_runs_after_one_fails_and_the_report_names_each(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[verify]\ncommands = ["exit 3"]\n',
                        {".factory/processes/p.json": self.FLOW % ', "no_such_setting": 1',
                         "package.json": '{"name": "app", "dependencies": {"react": "^19.0.0"}}\n'})
        code, lines = self.diagnose(cfg)
        text = "\n".join(lines)
        self.assertEqual(code, 1, text)
        for name in ("The project's own gate", "Every flow's commands are found", "The flows are valid", "The agent's safety box is what the config says",
                     "A project with a UI can be looked at"):
            self.assertIn(name, text)  # one failure did not stop the rest
        self.assertRegex(text, r"(?s)A project with a UI can be looked at +FAILS .*\[look\] serve")  # with what says why
        self.assertRegex(lines[-1], r"\n3 of \d+ failed")  # the gate, the flows and the look; the commands check passed

    FLOW = '{"name": "P", "description": "d", "runs_in": ["engine"], "triggers": [{"manual": true, "on": "project"}], "steps": [{"id": "s", "block": "factory:verify"%s}]}'

    def test_the_self_test_starts_its_flow_where_the_flow_may_run_and_records_it(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[verify]\ncommands = ["true"]\n')
        code, lines = self.diagnose(cfg)
        self.assertEqual(code, 0, "\n".join(lines))
        self.assertEqual([(r.process, r.executor) for r in runlog.recent()], [("doctor", "session")])

    def test_the_self_test_runs_the_flow_the_project_binds_to_its_action(self):
        """The doctor is the catalog's `project.doctor` action: a project's binding names the flow it runs."""
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[verify]\ncommands = ["true"]\n',
                        {".factory/processes/p.json": self.FLOW.replace('["engine"]', '["engine", "session"]') % "",
                         ".factory/actions.toml": '["project.doctor"]\n"*" = "p"\n'})
        code, lines = self.diagnose(cfg)
        self.assertEqual(code, 0, "\n".join(lines))
        self.assertEqual([r.process for r in runlog.recent()], ["p"])

    def test_a_valid_flow_passes_the_flows_check(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[verify]\ncommands = ["true"]\n',
                        {".factory/processes/p.json": self.FLOW % ""})
        code, lines = self.diagnose(cfg)
        self.assertEqual(code, 0, "\n".join(lines))

    def test_a_flow_the_factory_cannot_run_fails_the_flows_check_and_names_the_problem(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[verify]\ncommands = ["true"]\n',
                        {".factory/processes/p.json": self.FLOW % ', "no_such_setting": 1'})
        code, lines = self.diagnose(cfg)
        text = "\n".join(lines)
        self.assertEqual(code, 1, text)
        self.assertIn("The flows are valid", text)
        self.assertIn("no_such_setting", text)

    def test_a_flow_that_calls_a_tool_that_is_not_there_fails_the_commands_check_and_names_the_step(self):
        step = ', "block": "repo:x"'
        block = 'kind = "script"\nname = "X"\ndoes = "d"\nrun = ["no-such-tool-anywhere --go"]\nruns_in = ["engine"]\n'
        flow_json = ('{"name": "P", "description": "d", "runs_in": ["engine"], "triggers": [{"manual": true, "on": "project"}], '
                     '"steps": [{"id": "s"%s}]}' % step)
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[verify]\ncommands = ["true"]\n',
                        {".factory/processes/p.json": flow_json, ".factory/blocks/x.toml": block})
        code, lines = self.diagnose(cfg)
        text = "\n".join(lines)
        self.assertEqual(code, 1, text)
        self.assertIn("no-such-tool-anywhere", text)
        self.assertIn("flow p, step s", text)

    def test_a_setup_that_fails_stops_the_checks_that_need_it_and_says_why(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[worktree]\nsetup = ["echo broken >&2; exit 7"]\n')
        code, lines = self.diagnose(cfg)
        text = "\n".join(lines)
        self.assertEqual(code, 1, text)
        self.assertIn("prepare the worktree", text)
        self.assertIn("FAILS", text)
        self.assertNotIn("The project's own gate", text)  # nothing else ran on an unprepared tree

    def test_the_scratch_worktree_and_branch_are_removed_unless_kept(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n')
        self.diagnose(cfg)
        listing = subprocess.run(["git", "worktree", "list"], cwd=cfg.root, capture_output=True, text=True).stdout
        self.assertEqual(len(listing.strip().splitlines()), 1)
        branches = subprocess.run(["git", "branch", "--list", "factory/doctor-*"], cwd=cfg.root, capture_output=True, text=True).stdout
        self.assertEqual(branches.strip(), "")

    def test_the_reason_is_the_line_that_names_the_problem_not_the_end_of_a_trace(self):
        trace = ["Error: Cannot find module 'debug'", "Require stack:", "- /x/eslint.js", "    at Module._load (node:internal)",
                 "    at wrapModuleLoad (node:internal)", "make: *** [lint-fe] Error 2"]
        self.assertEqual(flow.cause_line(trace), "Error: Cannot find module 'debug' | ... | make: *** [lint-fe] Error 2")
        self.assertEqual(flow.cause_line(["only line"]), "only line")
        self.assertEqual(flow.cause_line([]), "")

    def test_a_count_of_zero_failures_names_no_problem(self):
        tail = ["test result: ok. 2 passed; 0 failed; 0 ignored", "errors: 0", "make: *** [tasks-check] Error 1"]
        self.assertEqual(flow.cause_line(tail), "make: *** [tasks-check] Error 1")

    def test_a_branch_can_be_checked_before_it_merges(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[verify]\ncommands = ["test ! -f broken"]\n')
        clone = cfg.root
        git("switch", "-q", "-c", "fix", cwd=clone)
        (clone / "broken").write_text("x")
        git("add", "-A", cwd=clone)
        git("commit", "-q", "-m", "break it", cwd=clone)
        git("push", "-q", "origin", "fix", cwd=clone)
        lines: list[str] = []
        self.assertEqual(doctor.run(cfg, agent=False, out=lines.append), 0)  # main is fine
        self.assertEqual(doctor.run(cfg, agent=False, out=lines.append, ref="origin/fix"), 1)  # the branch is not

    def test_the_doctor_runs_every_slow_tier_not_only_the_ones_a_change_touches(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[verify]\ncommands = ["true"]\n'
                        '[[verify.tier]]\nname = "slow"\nwhen = ["nothing-here/**"]\ncommands = ["echo slow tier broke >&2; exit 5"]\n')
        code, lines = self.diagnose(cfg)  # a scratch copy of main has no change at all
        text = "\n".join(lines)
        self.assertEqual(code, 1, text)
        self.assertIn("slow tier broke", text)

    def test_a_project_adds_a_check_by_a_flow_of_its_own(self):
        own = json.dumps({"name": "Health", "description": "d", "runs_in": ["engine", "session"],
                          "triggers": [{"manual": True, "on": "project"}], "steps": [
                              {"id": "gate", "block": "factory:verify", "on_fail": "continue"},
                              {"id": "db", "block": "repo:db", "description": "The database answers", "on_fail": "continue"},
                              {"id": "report", "block": "factory:health-report"}]})
        block = 'kind = "script"\nname = "DB"\ndoes = "d"\nrun = ["echo no route to db >&2; exit 4"]\nruns_in = ["engine", "session"]\n'
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[verify]\ncommands = ["true"]\n',
                        {".factory/processes/doctor.json": own, ".factory/blocks/db.toml": block})
        code, lines = self.diagnose(cfg)
        text = "\n".join(lines)
        self.assertEqual(code, 1, text)
        self.assertIn("The database answers", text)
        self.assertIn("no route to db", text)
        self.assertNotIn("The flows are valid", text)  # the project dropped the factory's other checks

    def test_a_flow_with_a_step_that_is_not_a_script_is_refused_not_half_run(self):
        own = json.dumps({"name": "Health", "description": "d", "runs_in": ["session"],
                          "triggers": [{"manual": True, "on": "project"}],
                          "steps": [{"id": "ask", "block": "factory:approve"}]})
        cfg = self.repo('[repo]\ndefault_branch = "main"\n', {".factory/processes/doctor.json": own})
        code, lines = self.diagnose(cfg)
        self.assertEqual(code, 1)
        self.assertIn("script steps only", "\n".join(lines))

    def test_the_doctor_comes_with_every_project_as_a_flow_and_a_desk_action(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n')
        project = sdlc.load(cfg)
        self.assertIn("doctor", project.factory_flows)
        self.assertEqual(project.catalog.actions["project.doctor"]["flow"], "doctor")
        self.assertIn("doctor", sdlc.starters())  # a project starts a flow of its own from it

    def test_the_verdict_step_ends_failed_when_any_check_failed(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n')
        project = sdlc.load(cfg)
        run = runlog.start(cfg.project, str(cfg.root), "doctor", executor="session")
        for step, result in (("gate", "failed"), ("commands", "ok"), ("sandbox", "skipped")):
            runlog.begin(run.id, step)
            runlog.end(run.id, result, cause=runlog.CHANGE if result == "failed" else "")
        lines: list[str] = []
        self.assertEqual(doctor.report(cfg, run.id, lines.append), 1)
        text = "\n".join(lines)
        self.assertIn("1 of 2 failed (1 skipped)", text)
        runlog.finish(run.id, "failed")
        ok = runlog.start(cfg.project, str(cfg.root), "doctor", executor="session")
        runlog.begin(ok.id, "gate")
        runlog.end(ok.id, "ok")
        self.assertEqual(doctor.report(cfg, ok.id, [].append), 0)

    def test_the_table_names_each_verdict_in_words(self):
        text = doctor.table([{"name": "a", "result": "ok", "seconds": 0.5, "why": ""},
                             {"name": "b", "result": "failed", "seconds": 1.25, "why": "why it broke"},
                             {"name": "c", "result": "skipped", "seconds": 0.0, "why": ""}])
        for word in ("passes", "FAILS", "skipped", "why it broke", "1 of 2 failed (1 skipped)"):
            self.assertIn(word, text)

    def test_no_run_means_no_report(self):
        lines: list[str] = []
        self.assertEqual(doctor.report(self.repo('[repo]\ndefault_branch = "main"\n'), "nope", lines.append), 1)


class ACdBeforeACommandMovesWhereItIsLookedFor(unittest.TestCase):
    def test_words_carry_the_folder_a_cd_moved_to(self):
        from sfactory import runenv
        self.assertEqual(runenv._words("cd runtime && ../.venv/bin/python -m x"), [("../.venv/bin/python", "runtime")])
        self.assertEqual(runenv._words("cd a && cd ../b && tool"), [("tool", "b")])
        self.assertEqual(runenv._words("cd a; ls && cd .. && ls"), [("ls", "a"), ("ls", "")])
        self.assertEqual(runenv._words("cd $DIR && ./tool"), [("./tool", "")])  # not followed, not guessed

    def test_a_relative_tool_is_found_from_the_folder_the_line_moved_to(self):
        import tempfile
        from pathlib import Path
        from sfactory import runenv
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp)
            (tree / "runtime").mkdir()
            (tree / ".venv/bin").mkdir(parents=True)
            (tree / ".venv/bin/python").write_text("")
            line = {"flow p, step verify": ["cd runtime && ../.venv/bin/python -m unittest"]}
            self.assertEqual(runenv.unresolved(line, tree, {"PATH": ""}), [])  # `../.venv` from `runtime` is the worktree's venv
            missing = {"flow p, step verify": ["cd runtime && ../.venv/bin/nope -m unittest"]}
            self.assertEqual(len(runenv.unresolved(missing, tree, {"PATH": ""})), 1)


class RunEnvTest(unittest.TestCase):
    """The one owner of a run's environment (sfactory/runenv.py): what it resolves, and what a flow's commands need."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tree = Path(self.tmp.name)
        (self.tree / "bin").mkdir()
        (self.tree / "bin" / "repo-tool").write_text(TOOL)
        (self.tree / "bin" / "repo-tool").chmod(0o755)
        (self.tree / "bin" / "factory").write_text("#!/bin/sh\n")  # the factory's own CLI is on a run's PATH
        (self.tree / "bin" / "factory").chmod(0o755)
        self.env = {"PATH": f"{self.tree}/bin:/usr/bin:/bin"}

    def test_the_first_word_of_every_command_in_a_shell_line_is_what_must_be_found(self):
        from sfactory import runenv
        words = lambda line: [w for w, _ in runenv._words(line)]  # noqa: E731 - the folder a cd moved to has its own test
        self.assertEqual(words("cd web && npm ci | tee log; FOO=1 ruff check ."), ["npm", "tee", "ruff"])  # `cd` is the shell's own
        self.assertEqual(words("if test -f x; then make a; else make b; fi"), ["test", "make", "make"])
        self.assertEqual(words("a\nb x\n# note\nc"), ["a", "b", "c"])  # line by line, comments dropped
        self.assertEqual(words("tool 2>&1 >/dev/null"), ["tool"])  # redirections are not commands
        self.assertEqual(words("echo 'a && b'"), ["echo"])  # a quoted operator is not a split
        self.assertEqual(words("make ci  # the gate"), ["make"])

    def test_a_tool_on_the_run_path_or_a_builtin_or_a_file_in_the_worktree_is_found(self):
        from sfactory import runenv
        for word in ("repo-tool", "ls", "cd", "echo", "./bin/repo-tool", "$HOME/x", "{{input.x}}"):
            self.assertTrue(runenv.findable(word, self.tree, self.env), word)

    def test_a_tool_that_is_nowhere_is_not_found(self):
        from sfactory import runenv
        self.assertFalse(runenv.findable("ruff-not-installed", self.tree, self.env))
        self.assertFalse(runenv.findable("./no/such/file", self.tree, self.env))

    def test_unresolved_names_the_place_the_command_is_declared(self):
        from sfactory import runenv
        problems = runenv.unresolved({"flow p, step verify": ["repo-tool && ruff-not-installed check ."]}, self.tree, self.env)
        self.assertEqual(len(problems), 1)
        self.assertIn("flow p, step verify", problems[0])
        self.assertIn("`ruff-not-installed`", problems[0])
        self.assertIn("not on the run's PATH", problems[0])

    def test_with_tools_puts_the_repos_folders_first_and_leaves_a_repo_that_sets_none_alone(self):
        from sfactory import config, runenv
        (self.tree / ".factory.toml").write_text('[worktree]\npath = ["bin", "tools"]\n')
        cfg = config.load(self.tree)
        out = runenv.with_tools(cfg, self.tree, {"PATH": "/usr/bin"})
        self.assertEqual(out["PATH"], f"{self.tree}/bin{os.pathsep}{self.tree}/tools{os.pathsep}/usr/bin")
        (self.tree / ".factory.toml").write_text("")
        plain = {"PATH": "/usr/bin"}
        self.assertEqual(runenv.with_tools(config.load(self.tree), self.tree, plain), plain)

    def test_the_run_names_come_from_start(self):
        from sfactory import config, runenv
        (self.tree / ".factory.toml").write_text('[repo]\ndefault_branch = "trunk"\n')
        env = runenv.start(config.load(self.tree), self.tree / "w", "r1", "factory/r1")
        self.assertEqual((env["FACTORY_RUN"], env["FACTORY_BRANCH"], env["FACTORY_DEFAULT_BRANCH"], env["WORKTREE"]),
                         ("r1", "factory/r1", "trunk", str(self.tree / "w")))
        self.assertNotIn("PYTHONPATH", env)  # the caller's interpreter setup is not the run's

    def test_a_flows_script_step_that_calls_a_missing_tool_is_refused_by_the_preflight(self):
        from sfactory import config, runenv
        block = 'kind = "script"\nname = "Check"\ndoes = "d"\nrun = ["ruff-not-installed check ."]\nruns_in = ["engine"]\n'
        flow = ('{"name": "P", "description": "d", "runs_in": ["engine"], "triggers": [{"manual": true, "on": "project"}], '
                '"steps": [{"id": "lint", "block": "repo:check"}]}')
        (self.tree / ".factory" / "blocks").mkdir(parents=True)
        (self.tree / ".factory" / "processes").mkdir(parents=True)
        (self.tree / ".factory" / "blocks" / "check.toml").write_text(block)
        (self.tree / ".factory" / "processes" / "p.json").write_text(flow)
        (self.tree / ".factory.toml").write_text("")
        cfg = config.load(self.tree)
        problems = runenv.preflight(cfg, self.tree, self.env)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("flow p, step lint", problems[0])
        (self.tree / ".factory" / "blocks" / "check.toml").write_text(block.replace("ruff-not-installed check .", "repo-tool"))
        self.assertEqual(runenv.preflight(cfg, self.tree, {"PATH": f"{self.tree}/bin:/usr/bin:/bin"}), [])
