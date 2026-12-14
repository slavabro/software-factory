"""`factory doctor`: a scratch worktree prepared like a run and checked (sfactory/doctor.py). The point of each case is a
gap a real ticket once found at the cost of a run: a tool the gate calls by name that a step's environment did not have,
a flow that reads a variable the factory no longer sets, a setup that fails."""

import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import config, doctor  # noqa: E402

TOOL = "#!/bin/sh\necho tool-ran\n"


def git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True)


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        # The factory's own flows call `factory`: on a run's PATH on a machine that has it, not on every CI runner.
        stub = self.base / "stub-bin"
        stub.mkdir()
        (stub / "factory").write_text("#!/bin/sh\n")
        (stub / "factory").chmod(0o755)
        patch = unittest.mock.patch.dict(os.environ, {"PATH": f"{stub}{os.pathsep}{os.environ['PATH']}"})
        patch.start()
        self.addCleanup(patch.stop)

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
        self.assertIn("all 4 pass", lines[-1])

    def test_the_same_gate_fails_by_name_when_the_tool_is_not_on_the_path(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[verify]\ncommands = ["repo-tool"]\n')
        code, lines = self.diagnose(cfg)
        text = "\n".join(lines)
        self.assertEqual(code, 1, text)
        self.assertIn("gate: repo-tool", text)
        self.assertIn("FAILS", text)
        self.assertIn("not found", text)  # the line that says why: the shell's own words
        self.assertIn("1 of 4 failed", lines[-1])

    FLOW = '{"name": "P", "description": "d", "runs_in": ["engine"], "triggers": [{"manual": true, "on": "project"}], "steps": [{"id": "s", "block": "factory:verify"%s}]}'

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
        self.assertIn("flows are valid", text)
        self.assertIn("no_such_setting", text)

    def test_a_setup_that_fails_stops_the_checks_that_need_it_and_says_why(self):
        cfg = self.repo('[repo]\ndefault_branch = "main"\n[worktree]\nsetup = ["echo broken >&2; exit 7"]\n')
        code, lines = self.diagnose(cfg)
        text = "\n".join(lines)
        self.assertEqual(code, 1, text)
        self.assertIn("prepare the worktree", text)
        self.assertIn("FAILS", text)
        self.assertNotIn("gate:", text)  # nothing else ran on an unprepared tree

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
        self.assertEqual(doctor._tail(trace), "Error: Cannot find module 'debug' | ... | make: *** [lint-fe] Error 2")
        self.assertEqual(doctor._tail(["only line"]), "only line")
        self.assertEqual(doctor._tail([]), "")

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

    def test_the_report_names_each_verdict_in_words(self):
        text = doctor.report([doctor.Check("a", True, 0.5), doctor.Check("b", False, 1.25, "why it broke")])
        self.assertIn("passes", text)
        self.assertIn("FAILS", text)
        self.assertIn("why it broke", text)
        self.assertIn("1 of 2 failed", text)

    def test_a_check_that_raises_is_a_failed_check_not_a_crash(self):
        def boom() -> str:
            raise RuntimeError("no luck")
        check = doctor._timed("x", boom)
        self.assertFalse(check.passed)
        self.assertEqual(check.why, "RuntimeError: no luck")


if __name__ == "__main__":
    unittest.main()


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
        self.assertEqual(runenv._words("cd web && npm ci | tee log; FOO=1 ruff check ."), ["cd", "npm", "tee", "ruff"])
        self.assertEqual(runenv._words("if test -f x; then make a; else make b; fi"), ["test", "make", "make"])
        self.assertEqual(runenv._words("a\nb x\n# note\nc"), ["a", "b", "c"])  # line by line, comments dropped
        self.assertEqual(runenv._words("tool 2>&1 >/dev/null"), ["tool"])  # redirections are not commands
        self.assertEqual(runenv._words("echo 'a && b'"), ["echo"])  # a quoted operator is not a split
        self.assertEqual(runenv._words("make ci  # the gate"), ["make"])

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
