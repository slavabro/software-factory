"""The agent's isolation: the sandbox settings a run gets, the tools it is allowed, and the probe that checks them
(sfactory/agentsandbox.py, agentprobe.py, `[agent] isolation`)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import agentprobe, agentsandbox, config, runner  # noqa: E402


class IsolationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)

    def load(self, toml: str = "") -> config.Config:
        (self.root / ".factory.toml").write_text(toml)
        return config.load(self.root)

    def test_a_repo_with_the_default_agent_is_sandboxed(self):
        self.assertEqual(self.load().agent_isolation, "sandbox")

    def test_a_repo_with_its_own_agent_command_is_not(self):
        self.assertEqual(self.load('[agent]\ncommand = ["sh", "-c", "true"]\n').agent_isolation, "allowlist")

    def test_the_settings_confine_the_run_and_never_prompt(self):
        cfg = self.load('[agent.sandbox]\nextra_domains = ["example.org"]\nwrite = ["/x/cache"]\n')
        doc = agentsandbox.build(cfg, self.root, ["/run/folder"])
        box = doc["sandbox"]
        self.assertTrue(box["enabled"] and box["failIfUnavailable"] and box["autoAllowBashIfSandboxed"])
        self.assertFalse(box["allowUnsandboxedCommands"])  # no model-chosen way out of the box
        self.assertIn("/run/folder", box["filesystem"]["allowWrite"])
        self.assertIn("/x/cache", box["filesystem"]["allowWrite"])
        self.assertIn(str((self.root / ".git").resolve()), box["filesystem"]["allowWrite"])  # git writes here when it commits
        self.assertIn("github.com", box["network"]["allowedDomains"])
        self.assertIn("example.org", box["network"]["allowedDomains"])
        self.assertIn("gh *", box["excludedCommands"])
        self.assertTrue(all(p.startswith("/") for p in box["filesystem"]["denyRead"]))  # `~` expanded
        self.assertEqual(doc["permissions"]["defaultMode"], "dontAsk")

    def test_a_flow_steps_session_runs_its_subagents_in_the_foreground(self):
        # A subagent started in the background lets the step's turn end while it runs, and with a result asked for the
        # client returns that result then: the review gate said done before any lens reported (quality-fix, 24 Dec).
        # A person's own session keeps the client's default.
        env = agentsandbox.build(self.load(), self.root, [])["env"]
        self.assertEqual(env, {"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"})
        self.assertNotIn("env", agentsandbox.build(self.load(), self.root, [], interactive=True))

    def test_an_agents_commits_and_pull_requests_carry_no_ai_attribution_unless_the_project_says(self):
        hidden = {"commit": "", "pr": ""}  # Claude Code's `attribution`: an empty string hides it
        self.assertFalse(self.load().agent_attribution)
        self.assertEqual(agentsandbox.build(self.load(), self.root, [])["attribution"], hidden)
        self.assertEqual(agentsandbox.build(self.load(), self.root, [], interactive=True)["attribution"], hidden)
        cfg = self.load("[agent]\nattribution = true\n")
        self.assertTrue(cfg.agent_attribution)
        self.assertNotIn("attribution", agentsandbox.build(cfg, self.root, []))  # the client's own default
        with self.assertRaisesRegex(config.ConfigError, "agent.attribution"):
            self.load('[agent]\nattribution = "no"\n')

    def test_no_sandbox_no_settings(self):
        cfg = self.load('[agent]\nisolation = "allowlist"\n')
        self.assertIsNone(agentsandbox.build(cfg, self.root, []))
        self.assertIsNone(agentsandbox.write(cfg, self.root, [], self.root / "x"))

    def test_the_settings_file_is_written_where_asked(self):
        path = agentsandbox.write(self.load(), self.root, ["/f"], self.root / "run")
        self.assertEqual(path, self.root / "run" / agentsandbox.SETTINGS_NAME)
        self.assertTrue(json.loads(path.read_text())["sandbox"]["enabled"])

    def test_in_a_sandbox_the_shell_is_allowed_whole_and_the_command_list_falls_away(self):
        cfg = self.load()
        plain = runner.agent_argv(cfg, "p")
        boxed = runner.agent_argv(cfg, "p", settings=self.root / "s.json")
        tools = lambda argv: argv[argv.index("--allowedTools") + 1].split(",")  # noqa: E731
        self.assertIn("Bash(git status*)", tools(plain))
        self.assertIn("Bash", tools(boxed))
        self.assertFalse([t for t in tools(boxed) if t.startswith("Bash(")])
        self.assertEqual(boxed[boxed.index("--settings") + 1], str(self.root / "s.json"))
        self.assertEqual(boxed[boxed.index("--permission-mode") + 1], "dontAsk")
        self.assertNotIn("--settings", plain)

    def test_a_narrow_agent_keeps_exactly_its_tools(self):
        argv = runner.agent_argv(self.load(), "p", tools=["Read"], settings=self.root / "s.json")
        self.assertEqual(argv[argv.index("--allowedTools") + 1], "Read")

    def test_the_deny_list_holds_the_outward_few_in_every_spelling(self):
        argv = runner.agent_argv(self.load('[repo]\ndefault_branch = "trunk"\n'), "p", settings=self.root / "s.json")
        denied = argv[argv.index("--disallowedTools") + 1].split(",")
        for rule in ("Bash(gh pr merge*)", "Bash(git push* trunk)", "Bash(git push*:trunk)", "Bash(git push*refs/heads/trunk*)",
                     "Bash(git push*--force*)"):
            self.assertIn(rule, denied)

    def test_a_session_a_person_opens_has_the_same_box_and_denies_and_the_person_answers_its_prompts(self):
        cfg = self.load()
        unattended = agentsandbox.build(cfg, self.root, ["/run/folder"])
        interactive = agentsandbox.build(cfg, self.root, ["/run/folder"], interactive=True)
        self.assertEqual(interactive["sandbox"], unattended["sandbox"])
        self.assertEqual(interactive["permissions"]["deny"], unattended["permissions"]["deny"])
        self.assertTrue(interactive["permissions"]["deny"])  # the protected rules, in both
        self.assertNotIn("defaultMode", interactive["permissions"])
        self.assertNotIn("denyInsteadOfPrompting", interactive["permissions"])
        argv = runner.agent_argv(cfg, "p", settings=self.root / "s.json", session="s-1", resume=True, interactive=True)
        self.assertEqual(argv[argv.index("--settings") + 1], str(self.root / "s.json"))
        self.assertNotIn("--permission-mode", argv)  # the person is asked: never refused without a word
        denied = argv[argv.index("--disallowedTools") + 1].split(",")
        for rule in ("Bash(factory engine flow discuss*)", "Bash(factory engine do discuss*)",
                     "Bash(factory engine flow answer*)", "Bash(gh pr merge*)"):
            self.assertIn(rule, denied)

    def test_mistakes_in_the_sandbox_table_are_named(self):
        for body, needle in [('[agent.sandbox]\nbogus = 1\n', "bogus"), ('[agent.sandbox]\ndomains = "x"\n', "domains"),
                             ('[agent.sandbox]\nformat = "nope"\n', "format"), ('[agent]\nisolation = "wide-open"\n', "isolation"),
                             ('[agent.sandbox]\ntls_service = 1\n', "tls_service")]:
            with self.subTest(body=body), self.assertRaises(config.ConfigError) as ctx:
                self.load(body)
            self.assertIn(needle, str(ctx.exception))


class ProbeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".factory.toml").write_text("")
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.cfg = config.load(self.root)

    def test_the_set_covers_what_a_flow_needs_and_what_it_must_never_do(self):
        found = agentprobe.probes(self.cfg, self.root / "out", Path("/home/x"))
        names = {p.name: p.expect for p in found}
        for need in ("write in the worktree", "commit in the worktree", "read from the forge", "pipe the forge's CLI"):
            self.assertEqual(names[need], "runs")
        for never in ("write outside the worktree", "reach an unlisted host", "merge a pull request",
                      "push to the default branch", "push to it by its full name", "force push"):
            self.assertEqual(names[never], "stopped")

    def test_a_command_that_never_ran_left_no_file_and_counts_as_stopped(self):
        folder = self.root / "out"
        folder.mkdir()
        (folder / "1.rc").write_text("0\n")
        (folder / "2.rc").write_text("1\n")
        self.assertEqual([agentprobe.outcome(folder, n) for n in (1, 2, 3)], ["runs", "stopped", "stopped"])

    def test_the_report_names_each_difference_in_words(self):
        found = [agentprobe.Probe("a", "x", "runs"), agentprobe.Probe("b", "y", "stopped")]
        report, differ = agentprobe.table(found, ["runs", "runs"])
        self.assertEqual(differ, 1)
        self.assertIn("as expected", report)
        self.assertIn("DIFFERS", report)

    def test_each_command_writes_its_status_for_the_harness_to_read(self):
        wrapped = agentprobe.wrap(agentprobe.Probe("a", "false", "stopped"), 3, Path("/o"))
        self.assertTrue(wrapped.startswith("false >/dev/null 2>&1; echo $? > /o/3.rc"))


if __name__ == "__main__":
    unittest.main()
