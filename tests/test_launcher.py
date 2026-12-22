"""Which code `factory` runs: its own clone's, or the one the process tree is pinned to ($FACTORY_CODE, set by the
engine to its build), and the plugin's hooks the same. Run: python3 -m unittest discover -s tests"""

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
import sys  # noqa: E402
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import config, engine, hostos, runner  # noqa: E402

LAUNCHER = ROOT / "home" / "bin" / "factory"
# The only files that may say how factory code starts, each with why.
CHECKOUT = "runs the very code it checked out (a CI runner, the project's gate on its own tree)"
OWN_WAY = {
    "plugins/factory/launch": "the launcher",
    "plugins/factory/sfactory/cost.py": "Python starting itself again: same interpreter, same code",
    "plugins/factory/sfactory/runenv.py": "names PYTHONPATH only to remove it",
    ".factory.toml": CHECKOUT, ".github/workflows/ci.yml": CHECKOUT, "action.yml": CHECKOUT,
    ".github/workflows/factory-ci-suite.yml": CHECKOUT, "plugins/factory/sfactory/ci/github.py": CHECKOUT,
}


class Pinned(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.build = Path(self.tmp.name) / "build"
        for package in ("sfactory", "skillcheck"):  # real packages, as a build's are: a run's gate runs these tests
            (self.build / package).mkdir(parents=True)  # with the factory's own on PYTHONPATH, which would win
            (self.build / package / "__init__.py").write_text("")  # over a folder that is not one
        (self.build / "sfactory" / "__main__.py").write_text("print('the pinned build')\n")

    def run_factory(self, pin):
        env = {**os.environ, "FACTORY_CODE": pin}
        return subprocess.run([str(LAUNCHER), "--help"], env=env, capture_output=True, text=True)

    def test_a_pinned_tree_runs_the_pinned_code_whichever_launcher_path_finds(self):
        self.assertEqual(self.run_factory(str(self.build)).stdout, "the pinned build\n")

    def test_unpinned_runs_the_launchers_own_clone(self):
        done = self.run_factory("")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("usage: factory", done.stdout)

    def test_a_pin_to_nothing_is_refused_never_swapped_for_other_code(self):
        done = self.run_factory(str(self.build / "gone"))
        self.assertEqual(done.returncode, 1)
        self.assertIn("holds no factory code", done.stderr)

    def test_every_hook_and_command_follows_the_pin(self):
        hooks = json.loads((ROOT / "plugins/factory/hooks/hooks.json").read_text())["hooks"]
        commands = [h["command"] for entries in hooks.values() for e in entries for h in e["hooks"]]
        env = {**os.environ, "FACTORY_CODE": str(self.build), "FACTORY_RUN": "r",
               "CLAUDE_PLUGIN_ROOT": str(ROOT / "plugins/factory")}
        for package in ("sfactory", "skillcheck"):
            (self.build / package / "__main__.py").write_text("print('the pinned build')\n")
        (self.build / "sfactory" / "guard.py").write_text("print('the pinned build')\n")
        ran = []
        for command in commands:
            if "/launch" in command and ">/dev/null 2>&1" not in command:
                done = subprocess.run(["sh", "-c", command], env=env, capture_output=True, text=True)
                self.assertEqual(done.stdout, "the pinned build\n", command)
                ran.append(command)
        self.assertTrue(any("sfactory.guard" in c for c in ran), "the guard's hook was not among the commands run")
        done = subprocess.run([str(ROOT / "home/bin/skillcheck")], env=env, capture_output=True, text=True)
        self.assertEqual(done.stdout, "the pinned build\n", done.stderr)

    def test_nothing_else_starts_factory_code(self):
        """A new script or hook that sets PYTHONPATH or runs `-m sfactory` itself would skip the pin."""
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
        starts = re.compile(r"""PYTHONPATH|-m["', ]+(sfactory|skillcheck)\b""")
        found = set()
        for name in tracked.stdout.splitlines():
            if name.endswith((".md", ".swp")) or name.startswith(("docs/", "tests/", "engine/tests/", "runtime/tests/")):
                continue
            if starts.search((ROOT / name).read_text(errors="ignore")):
                found.add(name)
        self.assertEqual(found - set(OWN_WAY), set(), "start it through plugins/factory/launch")
        self.assertEqual(set(OWN_WAY) - found, set(), "no longer starts code itself: take it off OWN_WAY")

    def test_a_pinned_trees_agent_loads_the_pinned_plugin(self):
        cfg = config.Config(root=self.build, project="shop")
        with mock.patch.dict(os.environ, {"FACTORY_CODE": str(self.build)}):
            argv = runner.agent_argv(cfg, "go")
        self.assertEqual(argv[argv.index("--plugin-dir") + 1], str(self.build))
        with mock.patch.dict(os.environ, {"FACTORY_CODE": ""}):
            self.assertNotIn("--plugin-dir", runner.agent_argv(cfg, "go"))  # a person's session keeps its own

    def test_what_is_started_detached_runs_the_code_it_names(self):
        with mock.patch.object(hostos, "spawn_detached", return_value="started") as spawn:
            engine.spawn_detached("deploy", ["x"], Path(self.tmp.name), Path(self.tmp.name) / "log")
        self.assertEqual(spawn.call_args.args[4]["FACTORY_CODE"], "")


if __name__ == "__main__":
    unittest.main()
