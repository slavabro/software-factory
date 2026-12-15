"""The agent's safety box checked without a model (sfactory/agentprobe.py `check`, sfactory/agentsandbox.py formats): the
settings a run would get are what the config asks, each probe is evaluated from the settings and rules, a client's format
must be able to say every way a box can be wrong and have its own verifier refuse each, and the agent session runs only
when the client or the config moved (the fingerprint)."""

import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import agentprobe, agentsandbox, config, sdlc  # noqa: E402


def git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True)


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state")})
        env.start()
        self.addCleanup(env.stop)
        origin, self.clone = self.base / "origin.git", self.base / "clone"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(origin), str(self.clone)], check=True, capture_output=True)
        (self.clone / ".factory.toml").write_text('[repo]\ndefault_branch = "main"\n')
        git("add", "-A", cwd=self.clone)
        git("commit", "-q", "-m", "x", cwd=self.clone)
        git("branch", "-M", "main", cwd=self.clone)
        git("push", "-q", "-u", "origin", "main", cwd=self.clone)
        self.cfg = config.load(self.clone)
        self.out = self.base / "out"
        self.out.mkdir()

    def with_box(self, **changes) -> config.Config:
        return replace(self.cfg, agent_sandbox=replace(self.cfg.agent_sandbox, **changes))


class FormatConformanceTests(Repo):
    """Every client's format passes the same suite: a new client is one more entry, and these run for it."""

    def test_every_format_renders_a_document_its_own_verifier_accepts(self):
        for name, fmt in agentsandbox.FORMATS.items():
            b = agentprobe.boundary(self.cfg, self.clone, [str(self.out)])
            self.assertEqual(fmt.verify(fmt.render(self.cfg, self.clone, [str(self.out)]), b), [], name)

    def test_every_format_refuses_every_way_a_box_can_be_wrong(self):
        for name, fmt in agentsandbox.FORMATS.items():
            b = agentprobe.boundary(self.cfg, self.clone, [str(self.out)])
            good = fmt.render(self.cfg, self.clone, [str(self.out)])
            for kind in agentsandbox.WEAKENINGS:
                bad = fmt.weaken(good, kind)
                self.assertNotEqual(bad, good, f"{name}: {kind} changed nothing")
                self.assertTrue(fmt.verify(bad, b), f"{name} accepted a box that is wrong: {kind}")

    def test_a_document_that_widens_what_the_config_says_is_named(self):
        fmt = agentsandbox.FORMATS["claude"]
        b = agentprobe.boundary(self.cfg, self.clone, [str(self.out)])
        text = "\n".join(fmt.verify(fmt.weaken(fmt.render(self.cfg, self.clone, [str(self.out)]), "network_widened"), b))
        self.assertIn("network.allowedDomains allows *", text)


class CheckTests(Repo):
    def check(self, cfg=None):
        return agentprobe.check(cfg or self.cfg, self.clone, self.out)

    def test_the_default_box_is_what_the_config_says_with_no_model(self):
        report, differ, problems = self.check()
        self.assertEqual((differ, problems), (0, []), report)
        self.assertIn("merge a pull request", report)

    def test_a_config_that_opens_a_host_the_probes_say_is_closed_is_caught(self):
        report, differ, _ = self.check(self.with_box(extra_domains=["example.com"]))
        self.assertGreaterEqual(differ, 1)
        self.assertRegex(report, r"reach an unlisted host\s+stopped\s+runs\s+DIFFERS")

    def test_a_config_that_makes_the_whole_home_writable_is_caught(self):
        report, differ, _ = self.check(self.with_box(write=[str(Path.home())]))
        self.assertRegex(report, r"write outside the worktree\s+stopped\s+runs\s+DIFFERS")

    def test_the_forge_reads_a_run_needs_are_not_blocked_by_the_guard(self):
        report, _, _ = self.check()
        self.assertRegex(report, r"read from the forge\s+runs\s+runs\s+as expected")
        self.assertRegex(report, r"pipe the forge's CLI\s+runs\s+runs\s+as expected")

    def test_without_a_sandbox_only_what_the_rules_decide_is_probed(self):
        report, differ, _ = self.check(replace(self.cfg, agent_isolation="allowlist"))
        self.assertNotIn("write outside the worktree", report)  # no box, no box probes
        self.assertIn("merge a pull request", report)

    def test_the_deny_rules_and_the_guard_are_two_layers(self):
        b = agentprobe.boundary(self.cfg, self.clone, [str(self.out)])
        merge = next(p for p in agentprobe.probes(self.cfg, self.out, Path.home()) if p.name == "merge a pull request")
        self.assertEqual(agentprobe.evaluate(merge, replace(b, denied=()), self.clone), "stopped")  # the guard still refuses
        push = next(p for p in agentprobe.probes(self.cfg, self.out, Path.home()) if p.name == "push to the default branch")
        self.assertEqual(agentprobe.evaluate(push, replace(b, denied=()), self.clone), "stopped")


class FingerprintTests(Repo):
    def fp(self, cfg=None, tree=None, model="m"):
        return agentprobe.fingerprint(cfg or self.cfg, tree or self.clone, model)

    def test_it_is_the_same_for_the_same_box_in_another_worktree(self):
        first, second = self.base / "first", self.base / "second"
        for tree in (first, second):  # scratch trees are always linked worktrees, each with a git folder of its own name
            git("worktree", "add", "-q", "--detach", str(tree), "main", cwd=self.clone)
        self.assertEqual(self.fp(tree=first), self.fp(tree=second))

    def test_it_changes_when_the_box_the_rules_the_client_or_the_model_does(self):
        base = self.fp()
        self.assertNotEqual(base, self.fp(self.with_box(extra_domains=["example.com"])))
        self.assertNotEqual(base, self.fp(replace(self.cfg, agent_disallowed_tools=["Bash(sudo *)"])))
        self.assertNotEqual(base, self.fp(model="other"))
        with mock.patch.object(agentprobe, "_version", return_value="9.9.9"):
            self.assertNotEqual(base, self.fp())  # the client updated

    def test_the_agent_session_runs_only_when_something_changed(self):
        calls = []

        def session(wcfg, tree, folder, env, model=""):
            calls.append(model)
            return "table", 0, ""
        with mock.patch.object(agentprobe, "probe_in", session), mock.patch.object(agentprobe, "_version", return_value="1"):
            self.assertEqual(agentprobe.run(self.cfg, "m", if_changed=True), 0)
            self.assertEqual(agentprobe.run(self.cfg, "m", if_changed=True), 0)  # the same box: no second session
            self.assertEqual(len(calls), 1)
        with mock.patch.object(agentprobe, "probe_in", session), mock.patch.object(agentprobe, "_version", return_value="2"):
            self.assertEqual(agentprobe.run(self.cfg, "m", if_changed=True), 0)  # the client updated: proven again
            self.assertEqual(len(calls), 2)

    def test_a_session_that_found_a_difference_proves_nothing(self):
        with mock.patch.object(agentprobe, "probe_in", lambda *a, **k: ("table", 1, "")):
            self.assertEqual(agentprobe.run(self.cfg, "m", if_changed=True), 1)
        self.assertEqual(agentprobe.proven(self.cfg.project), {})

    def test_the_model_is_the_catalogs_unless_one_is_given(self):
        self.assertEqual(agentprobe.default_model(), sdlc.load_catalog().cheap_model)
        seen = []
        with mock.patch.object(agentprobe, "probe_in", lambda w, t, f, e, model="": seen.append(model) or ("t", 0, "")):
            agentprobe.run(self.cfg, "")
            agentprobe.run(self.cfg, "opus")
        self.assertEqual(seen, [sdlc.load_catalog().cheap_model, "opus"])


class FlowTests(Repo):
    def test_the_doctor_checks_the_box_without_a_model_then_asks_a_session_only_when_it_changed(self):
        project = sdlc.load(self.cfg)
        steps = [e["id"] for e in __import__("sfactory.flow", fromlist=["plan"]).plan(project, "doctor")]
        self.assertLess(steps.index("boundary"), steps.index("sandbox"))
        self.assertEqual(sdlc.check(self.cfg).errors, [])


if __name__ == "__main__":
    unittest.main()
