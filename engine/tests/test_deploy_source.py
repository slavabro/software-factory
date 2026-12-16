"""The engine deploys from its deploy-only clone of origin, whatever the person has checked out (sfactory/enginesource.py).

Nothing on the deploy path is mocked: a real remote, a real clone, and a real detached `start_deploy` that runs the
`home/bin/factory` of the commit it was asked for. The person's own checkout stands on a topic branch with an edit, the
way it is while they work, and must not matter."""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from engine import ops, settings as settings_mod
from engine.factory import install
from tests import STATE
from tests.repo_fixture import git

SCRIPT = '#!/bin/sh\necho "$(git rev-parse HEAD) $(pwd)" >> "{out}"\n'  # what an upgrade would be run from


class DeploySourceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        for name, value in (("SETTINGS", self.base / "engine.toml"), ("BUILDS", self.base / "builds"),
                            ("CURRENT", self.base / "current"), ("SOURCE", self.base / "source"),
                            ("DEPLOY_SOURCE", self.base / "deploy-source.toml"),
                            ("DEPLOY_CLONE", self.base / "deploy-clone"), ("DEPLOY_LOCK", self.base / "deploy.lock"),
                            ("DESK_TOKEN", self.base / "desk.token")):
            patch = mock.patch.object(install, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        os.environ["FACTORY_ENGINE_STATE"] = str(self.base / "state")  # its own deploys: an id is a second's name
        self.addCleanup(os.environ.__setitem__, "FACTORY_ENGINE_STATE", STATE)
        install.SETTINGS.write_text('repos = []\ntime_zone = "UTC"\n')
        self.settings = settings_mod.load()
        self.out = self.base / "upgrade-ran"
        self.remote = self.base / "remote.git"
        git("init", "-q", "--bare", "-b", "main", str(self.remote), cwd=self.base)
        # the person's checkout, which the engine was installed from
        self.mine = self.base / "mine"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.mine)], check=True, capture_output=True)
        for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
            git("config", key, value, cwd=self.mine)
        self.first = self.merge("v1")
        install.record_source(self.mine)
        (install.BUILDS / "b1").mkdir(parents=True)
        (install.BUILDS / "b1" / install.COMMIT).write_text(self.first + "\n")
        install.CURRENT.write_text("b1")

    def merge(self, text: str) -> str:
        """A commit merged to main, made from the person's checkout (their branch is left where it was)."""
        factory = self.mine / "home" / "bin" / "factory"
        factory.parent.mkdir(parents=True, exist_ok=True)
        factory.write_text(SCRIPT.format(out=self.out) + f"# {text}\n")
        factory.chmod(0o755)
        git("add", ".", cwd=self.mine)
        git("commit", "-qm", text, cwd=self.mine)
        git("push", "-q", "origin", "HEAD:main", cwd=self.mine)
        return subprocess.run(["git", "-C", str(self.mine), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()

    def wait_done(self, run: ops.DeployRun) -> ops.DeployRun:
        for _ in range(100):
            got = ops.read_deploy(self.settings, run.deploy_id)
            if got is not None and got.state in ("done", "failed"):
                return got
            time.sleep(0.1)
        self.fail("the deploy never ended")

    def test_a_merge_deploys_from_the_clone_while_the_persons_checkout_is_on_a_topic_branch_with_an_edit(self):
        second = self.merge("v2")
        git("checkout", "-q", "-b", "topic", cwd=self.mine)  # what they are doing meanwhile
        (self.mine / "home" / "bin" / "factory").write_text("#!/bin/sh\necho SHOULD-NEVER-RUN\n")
        run = ops.start_deploy(self.settings, "engine", commit=second)
        done = self.wait_done(run)
        self.assertEqual(done.state, "done", done.log)
        ran = self.out.read_text().split()
        self.assertEqual(ran[0], second)  # the upgrade ran at the merged commit ...
        self.assertEqual(Path(ran[1]).resolve(), install.DEPLOY_CLONE.resolve())  # ... in the clone, never in their folder
        self.assertNotIn("SHOULD-NEVER-RUN", self.out.read_text())
        self.assertEqual(done.meta["head"], second)

    def test_the_button_deploys_the_newest_commit_and_a_commit_off_the_branch_is_refused(self):
        newest = self.merge("v2")
        run = ops.start_deploy(self.settings, "desk")  # no commit named: the branch's newest, as last fetched
        self.assertEqual(self.wait_done(run).meta["head"], newest)
        git("commit", "-q", "--allow-empty", "-m", "local only, never pushed", cwd=self.mine)
        local = subprocess.run(["git", "-C", str(self.mine), "rev-parse", "HEAD"], capture_output=True, text=True,
                               check=True).stdout.strip()
        with self.assertRaises(ops.OpError) as caught:
            ops.start_deploy(self.settings, "engine", commit=local)  # not in origin/main: its tree is never made
        self.assertIn("only merged code", str(caught.exception))

    def test_a_deploy_does_not_start_while_another_runs(self):
        with mock.patch.object(install, "deploy_running", lambda: "an upgrade"):
            with self.assertRaises(ops.OpError) as caught:
                ops.start_deploy(self.settings, "engine")
        self.assertIn("is running", str(caught.exception))
        self.assertFalse(install.DEPLOY_CLONE.exists())  # not even cloned: nothing touches the tree during a deploy

    def test_a_file_the_engine_refuses_is_said_with_the_fix_and_starts_nothing(self):
        install.DEPLOY_SOURCE.write_text('from = "ftp"\n')
        with self.assertRaises(ops.OpError) as caught:
            ops.start_deploy(self.settings, "engine")
        self.assertIn("one of origin, checkout", str(caught.exception))


if __name__ == "__main__":
    unittest.main()


class DeploySourcePartTest(unittest.TestCase):
    """The Production page's part for the engine's own release: every setting in words from the one registry."""

    def test_every_setting_is_shown_and_asked_for_from_its_registry_and_a_read_only_page_has_no_form(self):
        from engine.desk import pages
        from engine.factory import enginesource
        page = pages.deploy_source_html(enginesource.Config(), True, "waiting since 2026-12-16 18:00 UTC: offline", "x")
        for st in enginesource.SETTINGS:
            self.assertIn(st.label, page)
            self.assertIn(f'name="{st.key}"', page)  # a field for each, so a new setting appears without a page change
            for option in st.options:
                self.assertIn(option.label, page)
        self.assertIn("waiting since", page)
        self.assertIn("factory fleet do deploy-source-set", page)  # from another machine too
        quiet = pages.deploy_source_html(enginesource.Config(), False, "", "")
        self.assertNotIn("Change…", quiet)  # read-only: no way to change it
        self.assertNotIn('name="ci"', quiet)
        self.assertIn("A deploy-only clone of origin", quiet)  # but it still says what it is
