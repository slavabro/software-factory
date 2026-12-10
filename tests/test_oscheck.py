"""sfactory/oscheck.py (`factory os check`): OS-specific code only in a project's owners of it."""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import config, oscheck  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class OsCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def files(self, **texts: str) -> list[str]:
        for rel, text in texts.items():
            path = self.tmp / rel.replace("__", "/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return [rel.replace("__", "/") for rel in texts]

    def test_each_kind_of_os_name_is_found_outside_the_owners(self):
        files = self.files(**{
            "a.py": "import sys\nif sys.platform == 'darwin':\n    pass\n",
            "b.sh": "launchctl bootout gui/1/x\n",
            "Makefile": "setup:\n\tbrew install jq\n",
            "c.toml": 'with = "osascript -e x"\n',
            "lib__host.py": "subprocess.run(['systemctl', '--user'])\n",
            "img.png": "launchctl",
        })  # fmt: skip
        settings = oscheck.OsSettings(True, ("lib/host.py",), {"c.toml": "a flow that runs on one Mac"})
        found = oscheck.scan(self.tmp, settings, files)
        self.assertEqual([(f.path, f.line) for f in found], [("a.py", 2), ("b.sh", 1), ("Makefile", 2)])
        self.assertEqual({f.what for f in found}, {"the OS's name", "a service manager", "a package manager"})

    def test_the_usual_ways_of_asking_the_os_are_found_and_lockfiles_are_not(self):
        lines = ['if [ "$(uname)" = Darwin ]; then', 'case "$OSTYPE" in', "from sys import platform",
                 "if os.name == 'nt':", "sw_vers -productVersion", "defaults write com.x y 1",
                 "security find-generic-password -s x", "pmset -g"]  # fmt: skip
        files = self.files(**{"x.sh": "\n".join(lines) + "\n", "package-lock.json": '{"os": ["darwin"]}\n'})
        found = oscheck.scan(self.tmp, oscheck.OsSettings(True), files)
        self.assertEqual([f.line for f in found], list(range(1, len(lines) + 1)))
        self.assertTrue(all(f.path == "x.sh" for f in found))

    def test_install_recipes_in_factory_toml_are_data_and_the_rest_of_it_is_checked(self):
        files = self.files(**{".factory.toml": '[report]\nwith = "osascript -e x"\n\n[machine.tools."python3.15"]\n'
                                               'brew = "brew install python@3.15"\n[machine.dev]\nrequires = []\n'
                                               'x = "apt-get install y"\n'})  # fmt: skip
        found = oscheck.scan(self.tmp, oscheck.OsSettings(True), files)
        self.assertEqual([f.line for f in found], [2, 8])

    def test_an_os_s_own_files_and_tools_are_found(self):
        files = self.files(**{"m.py": "open('/proc/meminfo')\n", "h.sh": "shasum -a 256 f\n"})
        self.assertEqual(len(oscheck.scan(self.tmp, oscheck.OsSettings(True), files)), 2)

    def test_outside_a_git_checkout_it_says_so(self):
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(oscheck.check(self.tmp, oscheck.OsSettings(True)), 2)
        self.assertIn("not a git checkout", out.getvalue())

    def test_settings_are_checked_and_a_repo_without_them_is_not(self):
        self.assertEqual(oscheck.parse(None, "x"), oscheck.OsSettings())
        for raw, says in (({"owner": []}, "unknown key os.owner"), ({"owners": "x"}, "list"),
                          ({"exempt": {"a": ""}}, "why")):
            with self.subTest(says=says), self.assertRaises(oscheck.OsSettingsError) as caught:
                oscheck.parse(raw, "x")
            self.assertIn(says, str(caught.exception))
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(oscheck.check(self.tmp, oscheck.OsSettings()), 0)
        self.assertIn("nothing to check", out.getvalue())

    def test_a_finding_fails_the_check_and_names_the_fix(self):
        subprocess.run(["git", "init", "-q", str(self.tmp)], check=True)
        self.files(**{"run.py": "subprocess.run(['xdg-open', p])\n"})
        subprocess.run(["git", "-C", str(self.tmp), "add", "."], check=True)
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(oscheck.check(self.tmp, oscheck.OsSettings(True, ("host.py",))), 1)
        self.assertIn("run.py:1: names a desktop tool", out.getvalue())
        self.assertIn("Move the difference there", out.getvalue())

    def test_the_factory_itself_keeps_every_os_difference_in_hostos(self):
        settings = config.load(ROOT).os
        self.assertTrue(settings.enabled)
        self.assertEqual(oscheck.scan(ROOT, settings), [])


if __name__ == "__main__":
    unittest.main()
