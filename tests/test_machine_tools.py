"""The tools stage (plugins/factory/sfactory/machine/tools.py and tools.toml): how a tool is found and installed is
data, changed by a project and then by the machine; a missing tool is installed with the machine's package manager
and checked again; what can't be installed is said in words."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory.machine import settings, tools  # noqa: E402
from sfactory.machine.core import Done, MachineError, StepFailed  # noqa: E402
from test_machine_kinds import StandIn  # noqa: E402


class Machine(StandIn):
    """A machine with `have` on PATH, where a tool is ready once installed."""

    def __init__(self, platform="linux", have=("apt-get",), ready=()):
        super().__init__(Path("/nowhere"), platform)
        self.loose, self.have, self.ready = True, set(have), set(ready)

    def which(self, tool):
        return tool in self.have

    def ok(self, command):
        return command in self.ready

    def sh(self, command, cwd=None, env=None):
        self.calls.append(("sh", command))
        for check in list(self.installs.get(command, [])):
            self.ready.add(check)
        return Done(0)

    installs: dict = {}


class CatalogTest(unittest.TestCase):
    def test_a_tool_without_an_entry_is_found_on_path_and_installed_by_its_name(self):
        cat = tools.catalog()
        self.assertEqual(cat.check("make"), "command -v make")
        self.assertEqual(cat.install("make", "apt"), "sudo apt-get update -qq && sudo apt-get install -y make")
        self.assertEqual(cat.install("make", "brew"), "brew install make")
        self.assertEqual(cat.install("make", None), "")

    def test_the_project_then_the_machine_change_an_entry_key_by_key(self):
        project = {"docker": {"brew": "brew install colima docker && colima start"}, "jq": {"package": "jq1"}}
        machine = {"docker": {"check": "docker info"}}
        cat = tools.catalog(project, machine)
        self.assertEqual(cat.install("docker", "brew"), "brew install colima docker && colima start")
        self.assertEqual(cat.check("docker"), "docker info")
        self.assertIn("get.docker.com", cat.install("docker", "apt"))  # the factory's default stays
        self.assertEqual(cat.install("jq", "dnf"), "sudo dnf install -y jq1")

    def test_the_package_manager_is_the_platforms_first_found_or_the_machines_choice(self):
        cat = tools.catalog()
        self.assertEqual(tools.manager(cat, Machine("linux", {"dnf", "brew"})), "dnf")
        self.assertEqual(tools.manager(cat, Machine("darwin", {"brew"})), "brew")
        self.assertIsNone(tools.manager(cat, Machine("darwin", set())))
        self.assertEqual(tools.manager(tools.catalog(manager="pacman"), Machine("linux", {"apt-get"})), "pacman")
        with self.assertRaises(MachineError):
            tools.catalog(manager="nix")

    def test_mistakes_in_an_entry_are_named(self):
        for raw, says in (({"docker": "x"}, "one table per tool"), ({"x": {"brw": "y"}}, "unknown brw"),
                          ({"x": {"check": ""}}, "non-empty")):
            with self.subTest(says=says), self.assertRaises(MachineError) as caught:
                tools.parse(raw, "machine.tools")
            self.assertIn(says, str(caught.exception))


class EnsureTest(unittest.TestCase):
    def test_a_ready_tool_is_left_alone_and_a_missing_one_installed_then_checked(self):
        host = Machine("linux", {"apt-get"}, ready={"command -v git"})
        host.installs = {"sudo apt-get update -qq && sudo apt-get install -y make": ["command -v make"]}
        with mock.patch("builtins.print"):
            tools.ensure(["git", "make"], tools.catalog(), host)
        self.assertEqual(host.calls, [("sh", "sudo apt-get update -qq && sudo apt-get install -y make")])

    def test_installed_but_not_ready_says_the_tools_hint(self):
        host = Machine("darwin", {"brew"})
        with mock.patch("builtins.print"), self.assertRaises(StepFailed) as caught:
            tools.ensure(["docker"], tools.catalog(), host)
        self.assertIn("still fails: start Docker", str(caught.exception))

    def test_no_package_manager_says_how_to_go_on(self):
        with self.assertRaises(StepFailed) as caught:
            tools.ensure(["make"], tools.catalog(), Machine("linux", set()))
        self.assertIn('[machine.tools.make] default = "<install command>"', str(caught.exception))


class LocalSettingsTest(unittest.TestCase):
    def test_the_machines_own_section_changes_tools_manager_and_store(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        f = tmp / "factory.toml"
        f.write_text('[machine]\npackage_manager = "dnf"\n[machine.tools.docker]\ndefault = "install-podman"\n'
                     '[machine.secret_store]\nkind = "folder"\npath = "~/vault"\n')
        here = settings.local(f)
        self.assertEqual(settings.catalog(None, here).install("docker", "dnf"), "install-podman")
        self.assertEqual(settings.store(settings.MachineSettings(), here).kind, "folder")
        f.write_text('[machine]\nroles = 1\n')
        with self.assertRaises(MachineError):
            settings.local(f)
        self.assertEqual(settings.local(tmp / "none.toml"), settings.LocalSettings())

    def test_the_user_file_may_carry_it_beside_the_cost_sections(self):
        from sfactory import costconfig
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "factory.toml").write_text('[machine]\npackage_manager = "apt"\n')
        costconfig.load_user(tmp / "factory.toml")


if __name__ == "__main__":
    unittest.main()
