"""The factory's versioned stores (sfactory/stores.py): one owner of their names, and what an upgrade deletes."""

from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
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

    def test_stale_is_every_other_version_and_the_unversioned_name_with_sqlites_companions(self):
        self.touch("runs.v3.db", "runs.v3.db-wal", "runs.v3.db-shm", "runs.v4.db", "runs.v4.db-wal", "runs.db",
                   "runs.db-journal", "api.db", "api.v1.db", "tasks.db", "registry.db", "runs.v3.db.bak", "runsx.db",
                   "actions.jsonl")
        (self.state / "production-events.v1").mkdir()
        (self.state / "production-events.v0").mkdir()
        (self.state / "runs.v2").mkdir()  # not a database: not one of the run log's files
        keep = {"runs.v4.db", "api.v1.db", "production-events.v1"}
        families = {"runs": ".db", "api": ".db", "production-events": ""}
        gone = stores.stale(self.state, keep, families)
        self.assertEqual([p.name for p in gone], ["api.db", "production-events.v0", "runs.db", "runs.db-journal",
                                                  "runs.v3.db", "runs.v3.db-shm", "runs.v3.db-wal"])
        stores.delete(gone)
        self.assertEqual(sorted(p.name for p in self.state.iterdir()),
                         ["actions.jsonl", "api.v1.db", "production-events.v1", "registry.db", "runs.v2",
                          "runs.v3.db.bak", "runs.v4.db", "runs.v4.db-wal", "runsx.db", "tasks.db"])

    def test_a_file_an_environment_variable_names_is_never_deleted(self):
        self.touch("runs.db", "runs.db-wal", "runs.v1.db")
        with mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(self.state / "runs.db")}):
            self.assertEqual(stores.path(self.state, "runs"), self.state / "runs.db")
            self.assertEqual([p.name for p in stores.stale(self.state, {"runs.v4.db"}, {"runs": ".db"})],
                             ["runs.v1.db"])

    def test_files_an_older_build_uses_are_kept(self):
        self.touch("runs.v3.db", "runs.v4.db")
        self.assertEqual(stores.stale(self.state, {"runs.v3.db", "runs.v4.db"}, {"runs": ".db"}), [])
        self.assertEqual(stores.stale(self.state / "missing", set(), {"runs": ".db"}), [])


if __name__ == "__main__":
    unittest.main()
