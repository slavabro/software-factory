"""What an agent session said and what it was refused (sfactory/agentresult.py), and the `[agent]` keys that choose how
its output is read."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import agentresult, config  # noqa: E402

REPLY = {"result": "I could not read the task.", "is_error": False, "permission_denials": [
    {"tool_name": "Bash", "tool_input": {"command": "scripts/factory task show 221"}},
    {"tool_name": "Bash", "tool_input": {"command": "gh issue view 221 --repo o/r"}},
    {"tool_name": "Bash", "tool_input": {"command": "make ci"}},
    {"tool_name": "WebFetch", "tool_input": {"url": "https://example.com"}}]}
GARBAGE = ["", "\n", "{", '{"result":', '{"result": 1', "[]", "null", '{"result": null}', "\x00\xff", "x" * 100_000,
           '{"result": "ok", "permission_denials": [1, null, {"tool_name": 3}, {"tool_input": []}]}']


class EveryFormatTest(unittest.TestCase):
    def test_a_reader_never_raises_and_keeps_what_it_cannot_read(self):
        for name, read in agentresult.FORMATS.items():
            for raw in GARBAGE:
                with self.subTest(format=name, raw=raw[:20]):
                    got = agentresult.read(name, raw)
                    self.assertIsInstance(got, agentresult.AgentResult)
                    self.assertIsInstance(got.message, str)
        for name in agentresult.FORMATS:
            self.assertEqual(agentresult.read(name, "killed half way").message, "killed half way")
        self.assertEqual(agentresult.read("no-such-format", "plain").message, "plain")

    def test_a_format_that_has_no_structure_reports_no_refusals(self):
        self.assertEqual(agentresult.read("text", json.dumps(REPLY)).denials, ())


class ClaudeJsonTest(unittest.TestCase):
    def test_the_message_and_every_refusal_are_read_after_warning_lines(self):
        raw = 'Plugin "x" is enabled but not installed\n' + json.dumps(REPLY) + "\n"
        got = agentresult.read("claude-json", raw)
        self.assertEqual(got.message, "I could not read the task.")
        self.assertEqual([(d.tool, d.what) for d in got.denials],
                         [("Bash", "scripts/factory task show 221"), ("Bash", "gh issue view 221 --repo o/r"),
                          ("Bash", "make ci"), ("WebFetch", "")])
        self.assertFalse(got.failed)

    def test_the_last_session_counts_when_a_retry_appended_to_the_same_output(self):
        first = json.dumps({**REPLY, "result": "first"})
        second = json.dumps({"result": "second", "permission_denials": []})
        got = agentresult.read("claude-json", first + "\n" + second + "\n")
        self.assertEqual((got.message, got.denials), ("second", ()))

    def test_a_session_the_client_calls_an_error_says_so(self):
        self.assertTrue(agentresult.read("claude-json", json.dumps({"result": "x", "is_error": True})).failed)

    def test_the_rule_that_would_allow_a_refusal(self):
        rule = lambda tool, what="": agentresult.Denial(tool, what).rule()  # noqa: E731
        self.assertEqual(rule("Bash", "scripts/factory task show 221"), "Bash(scripts/factory task show *)")
        self.assertEqual(rule("Bash", "make ci"), "Bash(make ci)")  # short: exactly, never `make *`
        self.assertEqual(rule("WebFetch"), "WebFetch")

    def test_the_reason_names_each_rule_once_and_stays_short(self):
        denials = tuple(agentresult.Denial("Bash", f"tool{i} run now {i}") for i in range(12)) * 2
        said = agentresult.blocked(denials)
        self.assertIn("refused 24 commands", said)
        self.assertIn("and 4 more", said)
        self.assertEqual(said.count("Bash(tool0 run now *)"), 1)


class PartsTest(unittest.TestCase):
    ALLOWED = ["Read", "Bash(grep *)", "Bash(mkdir *)", "Bash(cp *)", "Bash(ls *)", "Bash(cat *)", "Bash(head *)", "Bash(sed *)"]

    def test_a_line_is_its_simple_commands(self):
        line = "mkdir -p a b\ncd a\ncat > d.md <<'EOF'\n# x; rm -rf y | z\nEOF\ngrep -n foo f | head; ls && pwd || true"
        self.assertEqual(agentresult.simple_commands(line),
                         ["mkdir -p a b", "cd a", "cat > d.md <<'EOF'", "grep -n foo f", "head", "ls", "pwd", "true"])

    def test_only_the_parts_the_allow_list_misses_get_a_rule(self):
        denial = agentresult.Denial("Bash", "grep -rn foo . | head; scripts/factory task show 221; mkdir -p x")
        said = agentresult.blocked((denial,), self.ALLOWED)
        self.assertIn("Bash(scripts/factory task show *)", said)
        self.assertNotIn("grep", said)
        self.assertNotIn("mkdir", said)

    def test_a_refusal_the_list_would_permit_is_about_where_it_reached(self):
        denial = agentresult.Denial("Bash", "mkdir -p /elsewhere/out && cp a /elsewhere/out")
        said = agentresult.blocked((denial,), self.ALLOWED)
        self.assertIn("dir_args", said)
        self.assertNotIn("extra_allowed_tools", said)

    def test_without_an_allow_list_every_part_is_named(self):
        said = agentresult.blocked((agentresult.Denial("Bash", "a one; b two"),))
        self.assertIn("Bash(a one)", said)
        self.assertIn("Bash(b two)", said)


class DirArgsTest(unittest.TestCase):
    def argv(self, toml: str, **kw) -> list[str]:
        from sfactory import runner
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".factory.toml").write_text(toml)
            return runner.agent_argv(config.load(Path(tmp)), "p", **kw)

    def test_each_folder_is_given_to_the_agent(self):
        argv = self.argv("", dirs=("/x/one", "/x/two"))
        self.assertEqual([(a, b) for a, b in zip(argv, argv[1:]) if a == "--add-dir"],
                         [("--add-dir", "/x/one"), ("--add-dir", "/x/two")])

    def test_none_given_adds_nothing_and_a_client_may_have_no_flag(self):
        self.assertNotIn("--add-dir", self.argv(""))
        self.assertEqual(self.argv("[agent]\ndir_args = []\n", dirs=("/x",)), self.argv("[agent]\ndir_args = []\n"))


class DidWorkTest(unittest.TestCase):
    def setUp(self):
        import subprocess
        from sfactory import outputs, runner
        self.runner, self.outputs = runner, outputs
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tree = Path(self.tmp.name) / "tree"
        self.tree.mkdir()
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *args], cwd=self.tree, check=True)
        self.before = outputs.snapshot(self.tree)

    def test_a_step_that_changed_nothing_produced_nothing(self):
        self.assertFalse(self.runner.did_work(self.tree, self.before, [], 0))

    def test_a_changed_tree_is_work_even_when_the_agent_committed_it(self):
        (self.tree / "a.md").write_text("x")
        self.assertTrue(self.runner.did_work(self.tree, self.before, [], 0))

    def test_a_file_in_the_run_folder_is_work(self):
        folder = Path(self.tmp.name) / "out"
        folder.mkdir()
        (folder / "design.md").write_text("x")
        self.assertTrue(self.runner.did_work(self.tree, self.before, [folder], 0))
        self.assertFalse(self.runner.did_work(self.tree, self.before, [folder], 4_000_000_000))  # older than the step


class ConfigTest(unittest.TestCase):
    def load(self, toml: str) -> config.Config:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".factory.toml").write_text(toml)
            return config.load(Path(tmp))

    def test_the_default_agent_prints_json_and_is_read_as_json(self):
        cfg = self.load("")
        self.assertEqual(cfg.agent_command[-2:], ["--output-format", "json"])
        self.assertEqual((cfg.agent_result, cfg.agent_on_denied), ("claude-json", "fail"))

    def test_a_command_a_repo_sets_is_read_as_text_unless_it_says_otherwise(self):
        self.assertEqual(self.load('[agent]\ncommand = ["x"]\n').agent_result, "text")
        self.assertEqual(self.load('[agent]\ncommand = ["x"]\nresult = "claude-json"\n').agent_result, "claude-json")

    def test_a_format_or_policy_that_does_not_exist_is_refused(self):
        for body, word in (('result = "yaml"', "agent.result"), ('on_denied = "ignore"', "agent.on_denied")):
            with self.subTest(body), self.assertRaisesRegex(config.ConfigError, word):
                self.load(f"[agent]\n{body}\n")


if __name__ == "__main__":
    unittest.main()
