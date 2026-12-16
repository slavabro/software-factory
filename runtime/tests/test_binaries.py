"""factory_runtime/testing/binaries.py: the Temporal test servers' executables live in one folder per user and are fetched
once, ahead, so a test (above all one inside an agent's box, which has its own temp folder and no route to the download host)
never downloads."""

from __future__ import annotations

import asyncio
import os
import stat
import tempfile
import unittest
from importlib import metadata
from pathlib import Path
from unittest import mock

from factory_runtime.testing import binaries, servers

VERSION = metadata.version("temporalio")


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.dev, self.test_server = binaries.expected()

    def make(self, path: Path, script: str = "#!/bin/sh\nexit 0\n") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(script)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path


class Where(Folder):
    def test_the_folder_is_per_user_under_the_cache_home(self):
        self.assertEqual(binaries.directory(), self.home / "factory-runtime" / "temporal")
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": ""}):
            self.assertEqual(binaries.directory(), Path("~/.cache").expanduser() / "factory-runtime" / "temporal")

    def test_the_two_executables_are_named_as_the_sdk_names_them(self):
        self.assertEqual([p.name for p in binaries.expected()],
                         [f"temporal-sdk-python-{VERSION}", f"temporal-test-server-sdk-python-{VERSION}"])

    def test_the_test_environments_give_the_sdk_that_folder_and_a_caller_may_choose_another(self):
        for name, start in (("local_env", "start_local"), ("time_skipping_env", "start_time_skipping")):
            for given, want in ((None, str(binaries.directory())), ("/elsewhere", "/elsewhere")):
                with self.subTest(env=name, given=given):
                    seen = {}

                    async def fake(**kwargs):
                        seen.update(kwargs)
                        return mock.Mock()

                    async def passthrough(start_it):
                        return await start_it()

                    with mock.patch.object(servers.WorkflowEnvironment, start, side_effect=fake), \
                            mock.patch.object(servers, "guarded", passthrough):
                        extra = {"download_dest_dir": given} if given else {}
                        asyncio.run(getattr(servers, name)(**extra))
                    self.assertEqual(seen["download_dest_dir"], want)


    def test_a_machine_with_no_folder_yet_gets_it_made_before_the_sdk_is_asked_to_download_into_it(self):
        self.assertFalse(binaries.directory().exists())  # a fresh machine, as CI is
        seen = {}

        async def fake(**kwargs):
            seen["existed"] = Path(kwargs["download_dest_dir"]).is_dir()  # the SDK fails with "No such file" if it is not there
            return mock.Mock()

        async def passthrough(start_it):
            return await start_it()

        with mock.patch.object(servers.WorkflowEnvironment, "start_local", side_effect=fake), \
                mock.patch.object(servers, "guarded", passthrough):
            asyncio.run(servers.local_env())
        self.assertTrue(seen["existed"])


class Check(Folder):
    def test_a_missing_executable_is_named_with_the_command_that_fetches_it(self):
        found = binaries.check()
        self.assertEqual(len(found), 2)
        self.assertIn(str(self.dev), found[0])
        self.assertIn("binaries provision", found[0])

    def test_present_and_runnable_is_clean(self):
        self.make(self.dev)
        self.make(self.test_server)
        self.assertEqual(binaries.check(), [])

    def test_present_but_not_runnable_from_here_is_named(self):
        self.make(self.dev)
        self.make(self.test_server)
        with mock.patch.object(binaries.subprocess, "run", side_effect=PermissionError("operation not permitted")):
            found = binaries.check()
        self.assertEqual(len(found), 2)
        self.assertIn("cannot be run from here", found[0])


class Provision(Folder):
    def started(self, present: list[Path]):
        """Run provision with a fake SDK: the servers it starts are recorded, and each leaves its executable behind."""
        for path in present:
            self.make(path)
        calls = []

        def fake(kind: str, path: Path):
            async def start(**kwargs):
                calls.append((kind, kwargs["download_dest_dir"]))
                self.make(path)
                env = mock.Mock()
                env.shutdown = mock.AsyncMock()
                return env
            return start

        with mock.patch.object(servers.WorkflowEnvironment, "start_local", side_effect=fake("dev", self.dev)), \
                mock.patch.object(servers.WorkflowEnvironment, "start_time_skipping", side_effect=fake("test", self.test_server)):
            asyncio.run(binaries.provision())
        return calls

    def test_a_machine_that_has_both_starts_nothing(self):
        self.assertEqual(self.started([self.dev, self.test_server]), [])

    def test_only_what_is_missing_is_fetched_into_the_users_folder(self):
        self.assertEqual(self.started([self.dev]), [("test", str(binaries.directory()))])
        self.assertEqual(binaries.check(), [])

    def test_a_fresh_machine_fetches_both(self):
        self.assertEqual([k for k, _ in self.started([])], ["dev", "test"])

    def test_other_sdk_versions_are_pruned_and_this_ones_are_kept(self):
        old = [self.make(binaries.directory() / "temporal-sdk-python-0.0.1"),
               self.make(binaries.directory() / "temporal-test-server-sdk-python-0.0.1")]
        self.started([self.dev, self.test_server])
        self.assertEqual([p.exists() for p in old], [False, False])
        self.assertTrue(self.dev.exists() and self.test_server.exists())

    def test_main_checks_and_provisions_and_says_what_is_wrong(self):
        self.assertEqual(binaries.main(["check"]), 1)
        self.assertEqual(binaries.main(["nonsense"]), 2)
        self.make(self.dev)
        self.make(self.test_server)
        self.assertEqual(binaries.main(["check"]), 0)


if __name__ == "__main__":
    unittest.main()
