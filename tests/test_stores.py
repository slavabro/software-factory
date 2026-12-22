"""The factory's versioned stores (sfactory/stores.py): one owner of their names, and what an upgrade deletes."""

from __future__ import annotations

import os
import re
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import runlog, stores  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
VERSIONED = re.compile(r"\.v\{|[\w-]\.v\d+(?:\.db|['\"/])")  # a store's file name with its version in it


class StoresTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)

    def touch(self, *names: str) -> None:
        for name in names:
            (self.state / name).write_text("x")

    def test_only_the_owner_names_a_versioned_store(self):
        found = []
        for folder in ("plugins", "engine", "runtime", "home"):
            for path in (ROOT / folder).rglob("*.py"):
                if "tests" in path.parts or path == ROOT / "plugins/factory/sfactory/stores.py":
                    continue
                found += [f"{path.relative_to(ROOT)}:{n}" for n, line in enumerate(path.read_text().splitlines(), 1)
                          if VERSIONED.search(line)]
        self.assertEqual(found, [], "a versioned store's name belongs in sfactory/stores.py (STORES)")

    def test_each_store_has_one_entry_and_its_code_takes_its_path_from_it(self):
        self.assertEqual(len(stores.BY_NAME), len(stores.STORES))
        self.assertEqual(stores.path(self.state, "runs"), self.state / f"runs.v{stores.BY_NAME['runs'].version}.db")
        self.assertEqual(runlog.db_path().name, stores.BY_NAME["runs"].file)

    def test_the_support_log_is_a_store_of_its_own_and_its_variable_names_another(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("FACTORY_SUPPORT_DB", None)
            self.assertEqual(stores.path(self.state, "support"),
                             self.state / f"support.v{stores.BY_NAME['support'].version}.db")
            os.environ["FACTORY_SUPPORT_DB"] = str(self.state / "other.db")
            self.assertEqual(stores.path(self.state, "support"), self.state / "other.db")
        self.assertTrue((ROOT / stores.BY_NAME["support"].owner).is_file())

    def db(self, name: str, *ids: str) -> None:
        with closing(sqlite3.connect(self.state / name)) as con:
            con.execute("CREATE TABLE runs(id TEXT PRIMARY KEY)")
            con.executemany("INSERT INTO runs VALUES(?)", [(i,) for i in ids])
            con.commit()

    def outputs(self, *ids: str) -> None:
        for i in ids:
            (self.state / "outputs" / i / "step-1").mkdir(parents=True)

    def left(self) -> list[str]:
        return sorted(str(p.relative_to(self.state)) for p in self.state.rglob("*") if p.parent == self.state
                      or p.parent == self.state / "outputs")

    def test_older_versions_and_the_unversioned_name_go_with_sqlites_companions_newer_ones_stay(self):
        runs, api = stores.BY_NAME["runs"].version, stores.BY_NAME["api"].version
        self.touch(f"runs.v{runs - 1}.db", f"runs.v{runs - 1}.db-wal", f"runs.v{runs - 1}.db-shm", f"runs.v{runs}.db",
                   f"runs.v{runs}.db-wal", f"runs.v{runs + 1}.db", "runs.db", "runs.db-journal", "api.db",
                   f"api.v{api}.db", "tasks.db", "registry.db", f"runs.v{runs - 1}.db.bak", "runsx.db", "actions.jsonl")
        (self.state / f"production-events.v{stores.BY_NAME['production-events'].version}").mkdir()
        (self.state / "production-events").mkdir()
        (self.state / "runs.v2").mkdir()  # not a database: not one of the run log's files
        gone = stores.prune(self.state, set(), {})
        self.assertEqual([p.name for p in gone], sorted(["api.db", "production-events", "runs.db", "runs.db-journal",
                                                         f"runs.v{runs - 1}.db", f"runs.v{runs - 1}.db-shm",
                                                         f"runs.v{runs - 1}.db-wal"]))
        stores.delete(gone)
        self.assertIn(f"runs.v{runs + 1}.db", self.left())  # a newer schema's (a rollback): never deleted

    def test_files_an_older_build_uses_are_kept(self):
        runs = stores.BY_NAME["runs"].version
        self.touch(f"runs.v{runs - 1}.db", f"runs.v{runs}.db")
        self.assertEqual(stores.prune(self.state, {f"runs.v{runs - 1}.db"}, {}), [])
        self.assertEqual(stores.prune(self.state / "missing", set(), {}), [])

    def test_a_file_an_environment_variable_names_is_never_deleted_and_its_runs_keep_their_outputs(self):
        self.db("runs.db", "r-env")
        self.db("runs.v1.db", "r-old")
        self.outputs("r-env", "r-old")
        protect = stores.named([{}, {"FACTORY_RUNS_DB": str(self.state / "runs.db")}])
        self.assertEqual(protect, {"runs": {(self.state / "runs.db").resolve()}})
        with mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(self.state / "runs.db")}):
            self.assertEqual(stores.path(self.state, "runs"), self.state / "runs.db")
        gone = stores.prune(self.state, set(), protect)
        self.assertEqual([str(p.relative_to(self.state)) for p in gone], ["outputs/r-old", "runs.v1.db"])

    def test_a_runs_outputs_go_with_the_last_log_that_names_it(self):
        runs = stores.BY_NAME["runs"].version
        self.db(f"runs.v{runs - 1}.db", "r-old", "r-both")
        self.db(f"runs.v{runs}.db", "r-new", "r-both")
        self.outputs("r-old", "r-both", "r-new")
        gone = stores.prune(self.state, set(), {})
        self.assertEqual([str(p.relative_to(self.state)) for p in gone], ["outputs/r-old", f"runs.v{runs - 1}.db"])
        self.assertEqual(stores.prune(self.state / "x", set(), {}), [])

    def test_outputs_stay_when_a_remaining_log_cant_be_read(self):
        runs = stores.BY_NAME["runs"].version
        self.db(f"runs.v{runs - 1}.db", "r-old")
        self.touch(f"runs.v{runs}.db")  # not a database: which runs it holds can't be told
        self.outputs("r-old")
        self.assertEqual([p.name for p in stores.prune(self.state, set(), {})], [f"runs.v{runs - 1}.db"])

    def test_outputs_are_left_alone_when_no_run_log_goes(self):
        runs = stores.BY_NAME["runs"].version
        self.db(f"runs.v{runs}.db")
        self.outputs("r-gone")
        self.touch(f"runs.v{runs - 1}.db-wal")  # only a companion left behind
        self.assertEqual([p.name for p in stores.prune(self.state, set(), {})], [f"runs.v{runs - 1}.db-wal"])


if __name__ == "__main__":
    unittest.main()
