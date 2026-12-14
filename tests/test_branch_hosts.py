"""`[branches]` settings and the hosts that hold a remote's pull requests: one contract every host passes."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
from sfactory import config as config_mod  # noqa: E402
from sfactory.branches import hosts, settings  # noqa: E402


def parse(**kw):
    return settings.parse(kw or None, "x")


class Settings(unittest.TestCase):
    def test_absent_means_everything_on_with_the_defaults(self):
        s = settings.parse(None, "x")
        self.assertEqual((s.host, s.remote, s.keep, s.delete_local, s.delete_remote), ("auto", "origin", (), True, True))

    def test_every_key_is_read(self):
        s = parse(host="none", remote="up", keep=["release/*"], delete_local=False, delete_remote=False)
        self.assertEqual((s.host, s.remote, s.keep, s.delete_local, s.delete_remote),
                         ("none", "up", ("release/*",), False, False))

    def test_a_mistake_names_the_key(self):
        for bad, word in (({"hosst": 1}, "branches.hosst"), ({"host": "svn"}, "branches.host"),
                          ({"remote": "-x"}, "branches.remote"), ({"keep": "main"}, "branches.keep"),
                          ({"delete_local": "yes"}, "branches.delete_local")):
            with self.assertRaisesRegex(settings.BranchSettingsError, word):
                settings.parse(bad, "x")

    def test_the_factory_toml_section_is_known_to_the_config(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".factory.toml").write_text('[branches]\nhost = "none"\nkeep = ["a"]\n')
            self.assertEqual(config_mod.load(Path(d)).branches.keep, ("a",))
            (Path(d) / ".factory.toml").write_text('[branches]\nhost = "svn"\n')
            with self.assertRaises(config_mod.ConfigError):
                config_mod.load(Path(d))

    def test_settings_and_hosts_name_the_same_systems(self):
        self.assertEqual(set(settings.HOSTS) - {"auto"}, set(hosts.HOSTS))


class FakeGh:
    def __init__(self, open_prs=(), fail=False):
        self.open_prs, self.fail, self.calls = list(open_prs), fail, []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd[1:])
        if self.fail:
            return subprocess.CompletedProcess(cmd, 1, "", "HTTP 401")
        if cmd[1:3] == ["pr", "list"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps([{"headRefName": b} for b in self.open_prs]), "")
        return subprocess.CompletedProcess(cmd, 0, "{}", "")


class HostContract:
    """What every host does; a subclass builds one (`make`) and says what an open request looks like."""

    def make(self, open_branches):
        raise NotImplementedError

    def test_it_lists_the_branches_with_an_open_request(self):
        got = self.make(["feature"]).open_branches()
        self.assertIsInstance(got, set)
        self.assertEqual(got, self.expected_open(["feature"]))

    def test_asking_it_to_delete_on_merge_twice_is_harmless(self):
        host = self.make([])
        host.delete_on_merge()
        host.delete_on_merge()


class GitHubHost(HostContract, unittest.TestCase):
    def make(self, open_branches):
        return hosts.GitHub(Path("."), settings.BranchSettings(), FakeGh(open_branches))

    def expected_open(self, names):
        return set(names)

    def test_it_turns_the_repo_setting_on(self):
        gh = FakeGh()
        hosts.GitHub(Path("."), settings.BranchSettings(), gh).delete_on_merge()
        self.assertEqual(gh.calls[0][:4], ["api", "-X", "PATCH", "repos/{owner}/{repo}"])

    def test_a_refusal_is_a_host_error_in_words(self):
        with self.assertRaisesRegex(hosts.HostError, "401"):
            hosts.GitHub(Path("."), settings.BranchSettings(), FakeGh(fail=True)).open_branches()


class NoHostHost(HostContract, unittest.TestCase):
    def make(self, open_branches):
        return hosts.NoHost(Path("."), settings.BranchSettings())

    def expected_open(self, names):
        return set()  # plain git has no requests


class Choosing(unittest.TestCase):
    def repo(self, url):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        subprocess.run(["git", "init", "-q", tmp.name], check=True)
        if url:
            subprocess.run(["git", "remote", "add", "origin", url], cwd=tmp.name, check=True)
        return Path(tmp.name)

    def test_auto_follows_the_remote_url(self):
        self.assertEqual(hosts.detect(self.repo("git@github.com:a/b.git"), "origin"), "github")
        self.assertEqual(hosts.detect(self.repo("https://git.example.org/a/b"), "origin"), "none")
        self.assertEqual(hosts.detect(self.repo(None), "origin"), "none")

    def test_a_named_host_wins_over_the_url(self):
        root = self.repo("git@github.com:a/b.git")
        self.assertIsInstance(hosts.for_project(root, settings.BranchSettings(host="none")), hosts.NoHost)
        self.assertIsInstance(hosts.for_project(root, settings.BranchSettings()), hosts.GitHub)


if __name__ == "__main__":
    unittest.main()
