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
