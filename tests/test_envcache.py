"""Dependencies built once per change of their inputs and linked into every run (sfactory/envcache.py)."""

import fcntl
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import config, envcache, hostos, runner  # noqa: E402


def running(pid: int) -> bool:
    """Whether `pid` runs, as the process table says: a zombie (exited, waiting for its parent to reap it) runs
    nothing, though a signal 0 still finds it."""
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


class EnvCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.store = self.base / "store"
        self.builds = self.base / "builds.log"
        # The build fills $ENV_DIR and notes that it ran, as a venv or node_modules build would.
        self.env = envcache.Env(
            "python", ".venv", f'mkdir -p "$ENV_DIR/bin" && echo "$ENV_DIR" >> {self.builds} && echo x > "$ENV_DIR/bin/python"',
            inputs=["requirements.txt"], private_for=["upgrade"])

    def worktree(self, name: str, requirements: str = "a==1\n") -> Path:
        tree = self.base / name
        tree.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=tree, check=True)
        (tree / "requirements.txt").write_text(requirements)
        return tree

    def ensure(self, tree: Path, process: str = "feature-delivery", env=None) -> tuple[bool, str]:
        path = self.base / "run.log"
        with open(path, "a") as log:
            ok = envcache.ensure(self.store, [env or self.env], tree, {"PATH": "/usr/bin:/bin"}, log, process)
        return ok, path.read_text()

    def built(self) -> int:
        return len(self.builds.read_text().splitlines()) if self.builds.is_file() else 0

    def test_the_first_run_builds_and_every_other_run_links_it(self):
        first, second = self.worktree("a"), self.worktree("b")
        self.assertTrue(self.ensure(first)[0])
        ok, log = self.ensure(second)
        self.assertTrue(ok)
        self.assertEqual(self.built(), 1)
        self.assertIn("is ready, linked", log)
        self.assertTrue((second / ".venv").is_symlink())
        self.assertEqual((first / ".venv").resolve(), (second / ".venv").resolve())
        self.assertTrue((second / ".venv" / "bin" / "python").is_file())

    def test_a_relative_store_still_builds_where_it_says(self):
        tree = self.worktree("a")
        here = os.getcwd()
        os.chdir(self.base)
        self.addCleanup(os.chdir, here)
        with open(self.base / "run.log", "a") as log:
            self.assertTrue(envcache.ensure(Path("store"), [self.env], tree, {"PATH": "/usr/bin:/bin"}, log, "x"))
        self.assertTrue((tree / ".venv" / "bin" / "python").is_file())
        self.assertTrue(Path(self.builds.read_text().strip()).is_absolute())

    def test_a_tool_that_finds_its_dependencies_by_folder_name_gets_that_name(self):
        """node resolves `require("dep")` by walking up from a module's real path to a folder NAMED node_modules: a link to
        a folder named by a hash hides it. `inside` makes the link point at the folder with the right name."""
        node = envcache.Env("node", "web/node_modules",
                            'mkdir -p "$ENV_DIR/node_modules/dep" "$ENV_DIR/node_modules/tool" && echo d > "$ENV_DIR/node_modules/dep/i.js"',
                            inputs=["requirements.txt"], inside="node_modules")
        tree = self.worktree("a")
        (tree / "web").mkdir()
        self.assertTrue(self.ensure(tree, env=node)[0])
        module = (tree / "web" / "node_modules" / "tool").resolve()
        ancestors = [p.name for p in module.parents]
        self.assertEqual(module.parent.name, "node_modules")  # the real path still has the folder named as the tool expects
        self.assertIn("node_modules", ancestors)
        self.assertTrue((module.parent / "dep" / "i.js").is_file())  # and a sibling dependency is found from it
        again = self.worktree("b")
        (again / "web").mkdir()
        self.assertTrue(self.ensure(again, env=node)[0])
        self.assertEqual((again / "web" / "node_modules").resolve(), (tree / "web" / "node_modules").resolve())  # shared

    def test_a_build_that_leaves_nothing_inside_fails(self):
        node = envcache.Env("node", "nm", 'mkdir -p "$ENV_DIR"', inputs=["requirements.txt"], inside="node_modules")
        ok, log = self.ensure(self.worktree("a"), env=node)
        self.assertFalse(ok)
        self.assertIn("it left no $ENV_DIR/node_modules", log)

    def test_changed_inputs_are_a_new_environment(self):
        self.ensure(self.worktree("a"))
        self.ensure(self.worktree("b", "a==2\n"))
        self.assertEqual(self.built(), 2)

    def test_the_build_runs_where_the_environment_will_live(self):
        tree = self.worktree("a")
        self.ensure(tree)
        self.assertEqual(Path(self.builds.read_text().strip()), envcache.folder(self.store.resolve(), self.env, tree.resolve()))

    def test_a_flow_that_changes_the_environment_gets_its_own(self):
        tree = self.worktree("a")
        self.assertTrue(self.ensure(tree, "upgrade")[0])
        self.assertTrue((tree / ".venv" / "bin" / "python").is_file())
        own = (tree / ".factory-run" / "env" / "python").resolve()
        self.assertEqual((tree / ".venv").resolve(), own)  # in the run's own folder, never in the shared store
        self.assertFalse(self.store.exists() and any(self.store.rglob(envcache.READY)))

    def test_a_failed_build_leaves_nothing_and_reports_it(self):
        bad = envcache.Env("python", ".venv", 'mkdir -p "$ENV_DIR" && exit 3', inputs=["requirements.txt"])
        tree = self.worktree("a")
        ok, log = self.ensure(tree, env=bad)
        self.assertFalse(ok)
        self.assertIn("the build failed", log)
        self.assertEqual([p for p in self.store.rglob("*") if p.is_dir() and p.name != "python"], [])
        self.assertFalse((tree / ".venv").exists())

    def test_a_build_past_its_setting_is_stopped_with_its_group_and_says_so(self):
        """engine.toml's env_build_minutes bounds a shared environment's build: the tools build quietly (`pip -q`,
        `npm ci --silent`), so no output says a build is stuck, and a person sets how long one may take. Past it, the
        whole group is stopped (what it started too), nothing is kept, and the log says which setting ended it."""
        pids = self.base / "pids"
        stuck = envcache.Env("python", ".venv", f'mkdir -p "$ENV_DIR"; sleep 60 & echo $! > {pids}; wait',
                             inputs=["requirements.txt"])
        tree = self.worktree("a")
        with mock.patch.object(envcache, "build_limit", lambda: 0.5), mock.patch.object(runner, "stop_grace", lambda: 0.5):
            ok, log = self.ensure(tree, env=stuck)
        self.assertFalse(ok)
        self.assertIn("env_build_minutes", log)
        child = int(pids.read_text())
        # The build's own child went with it. The stop sent the group its KILL before it returned; the child's exit is
        # the OS's event (hostos.watch_exit, None: gone already), and a zombie its new parent hasn't reaped yet has
        # exited all the same
        watch = hostos.watch_exit(child)
        # chosen: a broken stop fails the test rather than hangs it; a KILL already sent ends a process at once
        self.assertTrue(watch is None or watch.wait(10), "the build's child is still running")
        self.assertFalse(running(child))
        self.assertFalse(any(self.store.rglob(envcache.READY)))
        self.assertFalse((tree / ".venv").exists())

    def test_the_build_limit_is_engine_tomls_setting(self):
        from sfactory import engine as install

        with tempfile.TemporaryDirectory() as tmp:
            toml = Path(tmp) / "engine.toml"
            with mock.patch.object(install, "SETTINGS", toml):
                self.assertEqual(envcache.build_limit(), install.Shared().env_build_minutes * 60)  # no file: the default
                toml.write_text("env_build_minutes = 2\n")
                self.assertEqual(envcache.build_limit(), 120)

    def test_a_build_that_makes_no_folder_fails(self):
        none = envcache.Env("python", ".venv", 'true "$ENV_DIR"', inputs=["requirements.txt"])
        ok, log = self.ensure(self.worktree("a"), env=none)
        self.assertFalse(ok)
        self.assertIn("left no $ENV_DIR", log)

    def test_the_link_stays_out_of_git(self):
        tree = self.worktree("a")
        self.ensure(tree)
        status = subprocess.run(["git", "status", "--porcelain"], cwd=tree, capture_output=True, text=True).stdout
        self.assertNotIn(".venv", status)

    def test_a_stale_folder_in_the_way_is_replaced(self):
        tree = self.worktree("a")
        (tree / ".venv").mkdir()
        (tree / ".venv" / "old").write_text("x")
        self.assertTrue(self.ensure(tree)[0])
        self.assertTrue((tree / ".venv").is_symlink())

    def repo_with_worktree(self) -> tuple[Path, Path]:
        main = self.worktree("main")
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*git, "add", "."], cwd=main, check=True)
        subprocess.run([*git, "commit", "-qm", "x"], cwd=main, check=True)
        other = self.base / "other"
        subprocess.run(["git", "worktree", "add", "-q", str(other)], cwd=main, check=True, capture_output=True)
        (other / "requirements.txt").write_text("a==2\n")
        return main, other

    def test_a_key_no_worktree_of_the_repo_links_is_removed_by_state(self):
        main, other = self.repo_with_worktree()
        self.ensure(main)
        self.ensure(other)
        store = self.store / "python"
        self.assertEqual(len(list(store.glob(f"*/{envcache.READY}"))), 2)  # both linked: both kept, however old
        subprocess.run(["git", "worktree", "remove", "--force", str(other)], cwd=main, check=True)
        self.ensure(main)
        self.assertEqual([m.parent.name for m in store.glob(f"*/{envcache.READY}")],
                         [envcache.key(self.env, main)])  # the run that linked the other is gone: so is its key

    def test_a_key_a_run_holds_is_never_removed_and_nothing_goes_when_the_worktrees_cant_be_read(self):
        main, _ = self.repo_with_worktree()
        self.ensure(main)
        store, key = self.store / "python", envcache.key(self.env, main)
        with open(store / f".{key}.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_SH)  # a run between its build and its link
            self.assertEqual(envcache.prune(store, set()), [])
        self.assertEqual(envcache.prune(store, None), [])  # git couldn't say what is linked: nothing is unwanted
        self.assertEqual(envcache.prune(store, set()), [key])


class EnvConfigTest(unittest.TestCase):
    def load(self, body: str):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, ".factory.toml").write_text("[repo]\ndefault_branch = \"main\"\n" + body)
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            return config.load(Path(tmp))

    def test_an_environment_is_read(self):
        cfg = self.load('[worktree.env.python]\nlink = ".venv"\ninputs = ["requirements.txt"]\n'
                        'build = "python3 -m venv $ENV_DIR"\nprivate_for = ["upgrade"]\n')
        env = cfg.worktree_envs[0]
        self.assertEqual((env.name, env.link, env.inputs, env.private_for), ("python", ".venv", ["requirements.txt"], ["upgrade"]))

    def test_inside_is_read_and_checked(self):
        cfg = self.load('[worktree.env.n]\nlink = "nm"\nbuild = "mk $ENV_DIR"\ninside = "node_modules"\n')
        self.assertEqual(cfg.worktree_envs[0].inside, "node_modules")
        for bad in ('"../x"', '"/abs"', "3"):
            with self.subTest(bad=bad), self.assertRaises(config.ConfigError):
                self.load(f'[worktree.env.n]\nlink = "nm"\nbuild = "mk $ENV_DIR"\ninside = {bad}\n')

    def test_mistakes_are_named(self):
        for body, needle in [
            ('[worktree.env.p]\nlink = "../x"\nbuild = "mk $ENV_DIR"\n', "link"),
            ('[worktree.env.p]\nlink = ".venv"\nbuild = "make venv"\n', "$ENV_DIR"),
            ('[worktree.env.p]\nlink = ".venv"\nbuild = "mk $ENV_DIR"\nbogus = 1\n', "bogus"),
            ('[worktree.env.p]\nlink = ".venv"\nbuild = "mk $ENV_DIR"\ninputs = [1]\n', "inputs"),
        ]:
            with self.subTest(body=body), self.assertRaises(config.ConfigError) as ctx:
                self.load(body)
            self.assertIn(needle, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
