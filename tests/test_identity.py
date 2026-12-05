"""A project is its repository: the same id on every machine (sfactory/identity.py, docs/designs/fleet.md)."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import config, identity  # noqa: E402


class IdentityTest(unittest.TestCase):
    def test_every_remote_form_names_the_same_repository(self):
        for url in ("git@github.com:slavabro/FamilyOffice.git", "https://github.com/slavabro/FamilyOffice",
                    "https://token@github.com/slavabro/FamilyOffice.git", "ssh://git@github.com/slavabro/FamilyOffice.git",
                    "https://GitHub.com/slavabro/FamilyOffice.git/"):
            self.assertEqual(identity.from_remote(url), "slavabro/FamilyOffice", url)

    def test_another_forge_keeps_its_host_and_groups(self):
        self.assertEqual(identity.from_remote("git@gitlab.example.com:team/sub/app.git"), "gitlab.example.com/team/sub/app")
        self.assertEqual(identity.from_remote("https://git.example.com:8443/team/app.git"), "git.example.com/team/app")

    def test_a_local_path_or_a_bad_id_names_no_repository(self):
        for url in ("/srv/mirror/app.git", "../app", "file:///srv/app.git", "https://github.com/../etc"):
            self.assertIsNone(identity.from_remote(url), url)
        for bad in ("FamilyOffice", "a/..", "a/b c", "a//b", "/a/b"):
            with self.assertRaises(identity.IdentityError):
                identity.check(bad)

    def test_the_slug_reads_back_and_the_label_is_the_repositorys_name(self):
        for project in ("slavabro/FamilyOffice", "gitlab.example.com/team/sub/app", "local/demo"):
            self.assertEqual(identity.from_slug(identity.slug(project)), project)
            self.assertNotIn("/", identity.slug(project))
        self.assertIsNone(identity.from_slug("demo"))
        self.assertEqual(identity.label("slavabro/FamilyOffice"), "FamilyOffice")

    def test_a_checkout_is_its_origin_and_without_one_it_is_local(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d, "my app")
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            self.assertEqual(identity.of(repo), "local/my-app")
            self.assertTrue(identity.is_local(identity.of(repo)))
            other = Path(d, "clone")
            subprocess.run(["git", "init", "-q", str(other)], check=True)
            subprocess.run(["git", "remote", "add", "origin", "git@github.com:acme/shop.git"], cwd=other, check=True)
            self.assertEqual(identity.of(other), "acme/shop")
            self.assertEqual(config.load(other).project, "acme/shop")

    def test_the_project_is_not_a_setting(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, ".factory.toml").write_text('[repo]\nname = "shop"\n')
            with self.assertRaises(config.ConfigError) as caught:
                config.load(Path(d))
            self.assertIn("repo.name", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
