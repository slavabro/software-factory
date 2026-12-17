"""Suites (sfactory/ci/suites.py): the contract every adapter keeps, and the proof that shards together are the suite.

`AdapterContract` is what a runner must do for the factory to split, run and time its suite. A new adapter is one more
subclass of it (and one entry in ADAPTERS); nothing else in the factory changes."""

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory.ci import shards, suites  # noqa: E402


class AdapterContract:
    """What a project looks like to an adapter: `make` builds a small suite in `self.root` with three units, one of which
    fails; `ran` reads which units' tests actually ran (the tests log it themselves)."""

    kind = ""

    def make(self) -> tuple[suites.Suite, list[str], str]:
        raise NotImplementedError  # (the suite, its units, the unit that fails)

    def ran(self) -> set[str]:
        return set(self.log.read_text().split()) if self.log.is_file() else set()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)]))
        self.root, self.log = self.tmp, self.tmp / "ran.log"
        os.environ["SUITE_LOG"] = str(self.log)
        self.addCleanup(os.environ.pop, "SUITE_LOG", None)
        self.suite, self.units, self.bad = self.make()
        self.adapter = suites.ADAPTERS[self.kind]

    def test_its_units_are_sorted_without_repeats_and_the_same_every_time(self):
        found = self.adapter.units(self.suite, self.root)
        self.assertEqual(found, sorted(set(found)))
        self.assertEqual(found, self.units)
        self.assertEqual(self.adapter.units(self.suite, self.root), found)  # every shard must see one suite

    def test_running_some_units_runs_exactly_those_and_times_each(self):
        good = [u for u in self.units if u != self.bad][:1]
        outcome = self.adapter.run(self.suite, self.root, good)
        self.assertEqual(outcome.code, 0)
        self.assertEqual(self.ran(), set(good))  # the others did not run
        self.assertEqual(set(outcome.seconds), set(good))
        self.assertTrue(all(s >= 0 for s in outcome.seconds.values()))

    def test_a_failing_unit_fails_the_run_and_only_the_run_that_has_it(self):
        self.assertNotEqual(self.adapter.run(self.suite, self.root, [self.bad]).code, 0)
        self.assertEqual(self.adapter.run(self.suite, self.root, [u for u in self.units if u != self.bad]).code, 0)

    def test_the_whole_suite_run_in_pieces_is_the_whole_suite_run_once(self):
        plan = shards.assign(shards.estimate(self.units, {}), 2)
        for piece in plan.shards:
            self.adapter.run(self.suite, self.root, list(piece))
        self.assertEqual(self.ran(), set(self.units))

    def test_running_no_unit_runs_nothing_and_passes(self):
        outcome = self.adapter.run(self.suite, self.root, [])
        self.assertEqual((outcome.code, outcome.seconds, self.ran()), (0, {}, set()))


class UnittestAdapterTest(AdapterContract, unittest.TestCase):
    kind = "unittest"

    def make(self):
        pkg = f"suite_{uuid.uuid4().hex[:8]}"  # a package of its own: discovery imports in this process
        (self.root / pkg).mkdir()
        (self.root / pkg / "__init__.py").write_text("")
        body = '''
            import os, unittest
            def note(name):
                with open(os.environ["SUITE_LOG"], "a") as f:
                    f.write(name + "\\n")
            class Alpha(unittest.TestCase):
                def test_one(self): note("{pkg}.test_x.Alpha")
                def test_two(self): note("{pkg}.test_x.Alpha")
            class Beta(unittest.TestCase):
                def test_one(self): note("{pkg}.test_x.Beta")
            class Broken(unittest.TestCase):
                def test_one(self):
                    note("{pkg}.test_x.Broken")
                    self.fail("on purpose")
        '''.format(pkg=pkg)
        (self.root / pkg / "test_x.py").write_text(textwrap.dedent(body))
        self.addCleanup(lambda: [sys.modules.pop(m) for m in list(sys.modules) if m.startswith(pkg)])
        suite = suites.Suite("demo", "Demo", "unittest", ".", pkg, ".")
        units = sorted(f"{pkg}.test_x.{c}" for c in ("Alpha", "Beta", "Broken"))
        return suite, units, f"{pkg}.test_x.Broken"

    def test_a_suite_runs_in_a_clean_process_so_its_import_time_setup_is_never_too_late(self):
        # The incident this is for: the engine's tests point their state folders at a temp dir when their package is
        # imported, which protects the real settings only if nothing of the factory was imported before. A suite run inside
        # the factory's own process lost that protection and a real engine.toml with it.
        pkg = f"iso_{uuid.uuid4().hex[:8]}"
        (self.root / pkg).mkdir()
        (self.root / pkg / "__init__.py").write_text("import os\nos.environ['SUITE_WORLD'] = 'set when imported'\n")
        (self.root / pkg / "test_iso.py").write_text(textwrap.dedent("""
            import os, sys, unittest
            class World(unittest.TestCase):
                def test_it_is_a_clean_interpreter_whose_package_set_its_world_first(self):
                    self.assertEqual(os.environ["SUITE_WORLD"], "set when imported")
                    self.assertNotIn("sfactory", sys.modules)  # nothing of the factory was imported before the tests
                    self.assertEqual(os.path.basename(os.getcwd()), os.path.basename(os.environ["SUITE_ROOT"]))
        """))
        os.environ["SUITE_ROOT"] = str(self.root)
        self.addCleanup(os.environ.pop, "SUITE_ROOT", None)
        suite = suites.Suite("iso", "Iso", "unittest", ".", pkg, ".")
        outcome = self.adapter.run(suite, self.root, [f"{pkg}.test_iso.World"])
        self.assertEqual(outcome.code, 0)
        self.assertNotIn("SUITE_WORLD", os.environ)  # and the factory's own process is as it was
        self.assertFalse([m for m in sys.modules if m.startswith(pkg)])

    def test_a_module_that_fails_to_import_is_a_unit_that_fails_not_a_test_that_vanishes(self):
        (self.root / self.suite.start / "test_y.py").write_text("raise RuntimeError('does not import')\n")
        found = self.adapter.units(self.suite, self.root)
        broken = [u for u in found if "_FailedTest" in u]
        self.assertTrue(broken, found)
        self.assertNotEqual(self.adapter.run(self.suite, self.root, broken).code, 0)


class CommandAdapterTest(AdapterContract, unittest.TestCase):
    kind = "command"

    def make(self):
        (self.root / "units.py").write_text('print("zeta"); print("alpha"); print("bad"); print("alpha")\n')
        (self.root / "run.py").write_text(textwrap.dedent('''
            import os, sys
            with open(os.environ["SUITE_LOG"], "a") as f:
                f.write(" ".join(sys.argv[1:]) + " ")
            sys.exit(1 if "bad" in sys.argv[1:] else 0)
        '''))
        suite = suites.Suite("cmd", "Cmd", "command", ".", list=f"{sys.executable} units.py",
                             run=f"{sys.executable} run.py {{units}}")
        return suite, ["alpha", "bad", "zeta"], "bad"

    def test_a_command_that_cannot_list_says_why(self):
        broken = suites.Suite("cmd", "Cmd", "command", ".", list=f"{sys.executable} -c 'import sys; sys.exit(3)'")
        with self.assertRaises(suites.SuiteError):
            self.adapter.units(broken, self.root)


class VerifyTest(unittest.TestCase):
    """The proof the shards together ran every unit exactly once: each way it can fail is named."""

    UNITS = ["a", "b", "c", "d"]

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.dir)]))

    def shard(self, k, of, assigned, every=None, suite="demo", seconds=None):
        suites.write_shard(self.dir / suites.shard_file(suite, k), suite, k, of, every or self.UNITS, assigned,
                           seconds if seconds is not None else {u: 1.0 for u in assigned})

    def check(self, suite="demo"):
        return suites.verify(sorted(self.dir.glob("timings-*.json")), suite)

    def test_shards_that_ran_every_unit_once_pass_and_their_timings_merge_for_the_next_run(self):
        self.shard(1, 2, ["a", "c"], seconds={"a": 2.0, "c": 3.0})
        self.shard(2, 2, ["b", "d"], seconds={"b": 4.0, "d": 5.0})
        problems, merged = self.check()
        self.assertEqual((problems, merged), ([], {"a": 2.0, "c": 3.0, "b": 4.0, "d": 5.0}))

    def test_a_shard_that_did_not_run_is_named_and_so_are_the_units_it_took_with_it(self):
        self.shard(1, 3, ["a"])
        self.shard(3, 3, ["c"])
        problems, _ = self.check()
        self.assertTrue(any("shard 2 of 3 left no file" in p for p in problems), problems)

    def test_a_unit_run_twice_and_a_unit_run_by_no_one_are_each_named(self):
        self.shard(1, 2, ["a", "b"])
        self.shard(2, 2, ["b", "c"])  # b twice; d by no one
        problems, _ = self.check()
        self.assertTrue(any("b was run by shards 1 and 2" in p for p in problems), problems)
        self.assertTrue(any("ran in no shard" in p and "d" in p for p in problems), problems)

    def test_shards_that_found_different_suites_fail_naming_what_one_of_them_lacks(self):
        self.shard(1, 2, ["a", "b"], every=["a", "b", "c", "d"])
        self.shard(2, 2, ["c"], every=["a", "b", "c"])  # this one never found d
        problems, _ = self.check()
        self.assertTrue(any("shard 2 discovered a different suite" in p and "d" in p for p in problems), problems)

    def test_shards_that_disagree_on_how_many_there_are_cannot_be_trusted(self):
        self.shard(1, 2, ["a", "b"])
        self.shard(2, 3, ["c", "d"])
        problems, _ = self.check()
        self.assertTrue(any("disagree on how many" in p for p in problems), problems)

    def test_no_file_at_all_a_garbled_file_and_another_suites_files_are_each_said_not_ignored(self):
        self.assertTrue(self.check()[0])  # nothing: the suite did not run
        (self.dir / "timings-demo-1.json").write_text("not json")
        self.shard(1, 1, self.UNITS, suite="other")
        problems, _ = self.check()
        self.assertTrue(any("not a shard's file" in p for p in problems), problems)
        self.assertTrue(any("no shard of demo" in p for p in problems), problems)  # `other`'s file is not demo's

    def test_every_shards_share_of_a_real_discovery_is_the_suite_exactly_once(self):
        pkg = f"vsuite_{uuid.uuid4().hex[:8]}"
        (self.dir / pkg).mkdir()
        (self.dir / pkg / "__init__.py").write_text("")
        (self.dir / pkg / "test_z.py").write_text("import unittest\n" + "".join(
            f"class C{i}(unittest.TestCase):\n    def test_x(self): pass\n" for i in range(9)))
        self.addCleanup(lambda: [sys.modules.pop(m) for m in list(sys.modules) if m.startswith(pkg)])
        suite = suites.Suite("real", "Real", "unittest", ".", pkg, ".")
        adapter, timings = suites.ADAPTERS["unittest"], {f"{pkg}.test_z.C{i}": float(i + 1) for i in range(6)}  # 3 are new
        for k in (1, 2, 3, 4):
            every, mine = suites.plan_for(suite, adapter, self.dir, timings, k, 4)
            suites.write_shard(self.dir / suites.shard_file("real", k), "real", k, 4, every, mine, {})
        problems, _ = suites.verify(sorted(self.dir.glob("timings-real-*.json")), "real")
        self.assertEqual(problems, [])  # new units (no timing) are placed by the same plan in every shard


class TimingsFileTest(unittest.TestCase):
    def test_a_missing_or_broken_file_is_a_cold_start_never_a_failure(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(tmp)]))
        (tmp / "bad.json").write_text("{")
        (tmp / "odd.json").write_text(json.dumps({"seconds": {"a": 1.5, "b": "slow", "c": -1, "d": True}}))
        self.assertEqual(suites.read_timings(None), {})
        self.assertEqual(suites.read_timings(tmp / "nowhere.json"), {})
        self.assertEqual(suites.read_timings(tmp / "bad.json"), {})
        self.assertEqual(suites.read_timings(tmp / "odd.json"), {"a": 1.5})  # only real, non-negative seconds


class SettingsTest(unittest.TestCase):
    """`[ci.suites.<name>]` as the project writes it."""

    def parse(self, suites_raw):
        from sfactory.ci import settings
        return settings.parse({"suites": suites_raw}, "x/.factory.toml", "o/r")

    def test_a_suite_has_defaults_for_everything_but_the_check_it_is(self):
        got = self.parse({"engine": {"check": "Engine*"}}).suites["engine"]
        self.assertEqual((got.kind, got.workdir, got.start, got.budget_seconds, got.max_shards), ("unittest", ".", "tests", 90, 6))

    def test_each_mistake_is_refused_naming_the_suite_and_the_key(self):
        from sfactory.ci import settings
        cases = {
            "no check": ({"e": {}}, "ci.suites.e.check is required"),
            "unknown key": ({"e": {"check": "A", "speed": 1}}, "speed is not a key of a suite"),
            "unknown kind": ({"e": {"check": "A", "kind": "nope"}}, "kind must be one of"),
            "a unittest suite's run": ({"e": {"check": "A", "run": "x {units}"}}, "run is not a key of a unittest suite"),
            "a command without its list": ({"e": {"check": "A", "kind": "command", "run": "x {units}"}}, "list is required"),
            "a command that cannot be given its units": ({"e": {"check": "A", "kind": "command", "list": "l", "run": "x"}}, "{units}"),
            "a folder outside the project": ({"e": {"check": "A", "workdir": "../x"}}, "inside the project"),
            "a budget too small": ({"e": {"check": "A", "budget_seconds": 1}}, "budget_seconds"),
            "no shards": ({"e": {"check": "A", "max_shards": 0}}, "max_shards"),
            "a bad name": ({"E": {"check": "A"}}, "lowercase"),
            "two suites the same check": ({"a": {"check": "A"}, "b": {"check": "A"}}, "already"),
        }
        for name, (raw, said) in cases.items():
            with self.assertRaises(settings.CiSettingsError, msg=name) as caught:
                self.parse(raw)
            self.assertIn(said, str(caught.exception), name)

    def test_this_repos_own_suites_are_declared_and_valid(self):
        from sfactory import config
        got = config.load(Path(__file__).resolve().parents[1]).ci.suites
        self.assertTrue({"engine"} <= set(got), list(got))  # the engine's tests are the suite that is split


class CliTest(unittest.TestCase):
    """`factory ci shard count | run | verify` end to end, as the workflow's three jobs use it."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.root)]))
        pkg = f"cli_{uuid.uuid4().hex[:8]}"
        (self.root / pkg).mkdir()
        (self.root / pkg / "__init__.py").write_text("")
        (self.root / pkg / "test_k.py").write_text("import unittest\n" + "".join(
            f"class K{i}(unittest.TestCase):\n    def test_x(self): pass\n" for i in range(7)))
        self.addCleanup(lambda: [sys.modules.pop(m) for m in list(sys.modules) if m.startswith(pkg)])
        (self.root / ".factory.toml").write_text(f'[repo]\n[ci.suites.demo]\ncheck = "Demo*"\nstart = "{pkg}"\nbudget_seconds = 10\nmax_shards = 4\n')
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.root)], check=True)
        self.pkg = pkg
        self.out = self.root / "out"

    def ci(self, *argv: str) -> tuple[int, str, str]:
        import contextlib
        import io
        from sfactory.ci import cli
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--repo", str(self.root), *argv])
        return code, out.getvalue(), err.getvalue()

    def test_the_first_run_takes_the_ceiling_and_a_later_one_follows_the_budget(self):
        code, out, err = self.ci("shard", "count", "demo", "--matrix")
        self.assertEqual((code, json.loads(out)), (0, {"shard": [1, 2, 3, 4]}))
        self.assertIn("cold start", err)
        timings = self.root / "t.json"
        suites.merged_file(timings, "demo", {f"{self.pkg}.test_k.K{i}": 12.0 for i in range(7)})  # 84 s over a 10 s budget
        self.assertEqual(json.loads(self.ci("shard", "count", "demo", "--matrix", "--timings", str(timings))[1])["shard"], [1, 2, 3, 4])
        suites.merged_file(timings, "demo", {f"{self.pkg}.test_k.K{i}": 1.0 for i in range(7)})  # 7 s: one shard is enough
        self.assertEqual(self.ci("shard", "count", "demo", "--timings", str(timings))[1].strip(), "1")

    def test_the_shards_together_pass_verify_and_a_shard_that_never_ran_fails_it(self):
        for k in (1, 2, 3):
            code, out, err = self.ci("shard", "run", "demo", str(k), "3", "--out", str(self.out))
            self.assertEqual(code, 0, err)
        code, out, err = self.ci("shard", "verify", "demo", str(self.out), "--merge", str(self.root / "merged.json"))
        self.assertEqual((code, "every unit ran exactly once" in out), (0, True), err)
        self.assertEqual(len(suites.read_timings(self.root / "merged.json")), 7)  # what the next run plans from
        (self.out / suites.shard_file("demo", 2)).unlink()
        code, _, err = self.ci("shard", "verify", "demo", str(self.out))
        self.assertEqual(code, 1)
        self.assertIn("shard 2 of 3 left no file", err)

    def test_an_unknown_suite_or_a_shard_that_does_not_exist_is_said(self):
        self.assertEqual(self.ci("shard", "count", "nope")[0], 1)
        self.assertEqual(self.ci("shard", "run", "demo", "4", "3")[0], 2)


class SuiteWorkflowTest(unittest.TestCase):
    """The reusable workflow `factory ci init` writes, and what `factory ci check` says about it and its callers."""

    def settings(self, *suite_names):
        from sfactory.ci import settings
        return settings.parse({"suites": {n: {"check": f"{n.title()}*"} for n in suite_names}}, "x", "o/r")

    def files(self, settings, caller=True, edited=False):
        from sfactory.ci import github
        suite = github.render_suite() + ("# edited by hand\n" if edited else "")
        out = {github.SUITE_PATH: suite}
        if caller:
            out[".github/workflows/ci.yml"] = ("jobs:\n  engine:\n    uses: ./" + github.SUITE_PATH
                                              + "\n    with:\n      suite: engine\n")
        return out

    def test_it_is_the_same_for_every_suite_and_needs_the_permission_it_asks_for(self):
        from sfactory.ci import github
        text = github.render_suite()
        self.assertEqual(text, github.render_suite())
        self.assertTrue(all(job in text for job in ("  plan:", "  shard:", "  verify:")))
        self.assertIn("actions: read", text)  # plan reads the last run's timings

    def test_a_project_with_no_suites_gets_no_workflow_and_no_findings(self):
        from sfactory.ci import github
        s = self.settings()
        self.assertEqual((github.suite_problems(s, {}), github.GitHubActions(Path("."), s).suite_files()), ([], {}))

    def test_a_declared_suite_with_its_workflow_and_a_caller_is_fine(self):
        from sfactory.ci import github
        s = self.settings("engine")
        self.assertEqual(github.suite_problems(s, self.files(s)), [])

    def test_each_way_it_would_not_run_in_shards_is_said(self):
        from sfactory.ci import github
        s = self.settings("engine")
        gone = {k: v for k, v in self.files(s).items() if k != github.SUITE_PATH}
        self.assertTrue(any("is missing" in p for p in github.suite_problems(s, gone)))
        self.assertTrue(any("differs" in p for p in github.suite_problems(s, self.files(s, edited=True))))
        self.assertTrue(any("no job calls" in p and "engine" in p for p in github.suite_problems(s, self.files(s, caller=False))))
        other = self.settings("engine", "unit")  # a second suite nobody calls
        self.assertTrue(any("suite: unit" in p for p in github.suite_problems(other, self.files(other))))

    def test_this_repos_workflow_is_the_generated_one_and_its_callers_grant_what_it_asks_for(self):
        import re
        from sfactory import config
        from sfactory.ci import github
        root = Path(__file__).resolve().parents[1]
        cfg = config.load(root)
        files = {f".github/workflows/{p.name}": p.read_text() for p in sorted((root / ".github/workflows").glob("*.yml"))}
        self.assertEqual(github.suite_problems(cfg.ci, files), [])  # generated, and every declared suite is called
        for path, text in files.items():
            if "uses: ./" + github.SUITE_PATH in text:
                # a called workflow cannot hold more than its caller: without this the run does not even start
                perms = re.search(r"^permissions:\n((?:  .*\n)+)", text, re.M)
                self.assertTrue(perms and "actions: read" in perms.group(1), f"{path} must grant actions: read")


if __name__ == "__main__":
    unittest.main()
