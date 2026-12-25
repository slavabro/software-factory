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


class IndexesTest(unittest.TestCase):
    """A store's tables are its format (part of its version); its indexes are access aids, made in place when it opens,
    with no new version: an older file gains them and keeps every row, and an older build neither sees nor needs them.
    Each hot query of the run log seeks through an index, so its work scales with what it reads, not with history."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "runs.db"
        self.enterContext(mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(self.db)}))

    def indexes(self) -> set[str]:
        with closing(sqlite3.connect(self.db)) as con:
            return {n for (n,) in con.execute("SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")}

    def test_an_older_file_opens_gains_the_indexes_and_keeps_its_rows(self):
        with closing(sqlite3.connect(self.db)) as con:  # a file as a build before the indexes made it: tables only
            con.executescript(runlog.SCHEMA)
            con.execute("INSERT INTO hooks VALUES('r1', 1, 'run', 'check', 'command', 0, 1.0, 't')")
            con.commit()
        self.assertNotIn("hooks_run", self.indexes())
        self.assertEqual(runlog.hooks("r1")[0]["name"], "check")  # opened by the new code: the row is there
        self.assertLessEqual({"hooks_run", "runs_execution", "runs_open", "runs_started", "runs_recent",
                              "runs_workflow", "runs_handover"},
                             self.indexes())

    def test_the_run_logs_hot_queries_seek_through_an_index(self):
        runlog.connect().close()
        hot = {
            "a run's hooks": ("SELECT * FROM hooks WHERE run=? ORDER BY ts", ("r",)),
            "a wake's check": ("SELECT 1 FROM hooks WHERE run=? AND seq=? AND phase=? AND name=? AND ts=?",
                               ("r", 1, "woke", "e", "t")),
            "the open runs": ("SELECT * FROM runs WHERE ended IS NULL ORDER BY started", ()),
            "a run by its execution": ("SELECT * FROM runs WHERE execution=?", ("x",)),
            "the latest runs": ("SELECT * FROM runs ORDER BY started DESC LIMIT ?", (20,)),
            "a project's latest runs": ("SELECT * FROM runs WHERE project=? ORDER BY started DESC LIMIT ?", ("p", 20)),
            "runs since": ("SELECT * FROM runs WHERE started >= ? ORDER BY started DESC", ("t",)),
            "a flow's runs": ("SELECT * FROM runs WHERE project=? AND process=? ORDER BY started", ("p", "f")),
            "a workflow's run": ("SELECT * FROM runs WHERE project=? AND workflow=? ORDER BY started DESC LIMIT ?",
                                 ("p", "w", 1)),
            "a handover's run": ("SELECT * FROM runs WHERE project=? AND json_extract(data, '$.handover')=? "
                                 "ORDER BY started", ("p", "h")),
            "the steps of runs": ("SELECT * FROM steps WHERE run IN (?, ?) ORDER BY run, seq", ("a", "b")),
            "a board's runs": ("SELECT * FROM runs WHERE project=? AND target=? ORDER BY started", ("p", "task")),
            "a flow's runs newest first": ("SELECT * FROM runs WHERE project=? AND process=? ORDER BY started DESC",
                                           ("p", "f")),
        }
        with closing(sqlite3.connect(self.db)) as con:
            for name, (sql, args) in hot.items():
                plan = " ".join(row[-1] for row in con.execute("EXPLAIN QUERY PLAN " + sql, args))
                with self.subTest(name):
                    self.assertNotRegex(plan, r"SCAN (hooks|runs|steps)(?! USING)", plan)


class OtherStoresIndexesTest(unittest.TestCase):
    """The lane's and support's hot reads seek too: a project's waiting entries past every one it landed, and a
    project's cases by key, open or closed."""

    def plan(self, schema: str, indexes: str, sql: str, args: tuple) -> str:
        with closing(sqlite3.connect(":memory:")) as con:
            con.executescript(schema + indexes)
            return " ".join(row[-1] for row in con.execute("EXPLAIN QUERY PLAN " + sql, args))

    def test_the_lane_and_support_seek(self):
        from sfactory.merge import queue
        sys.path.insert(0, str(ROOT / "runtime"))
        from factory_runtime.support.bindings.sqlite import store as support
        lane = {"entries_state": ("SELECT * FROM entries WHERE project=? AND state IN (?, ?)", ("p", "queued", "testing")),
                "entries_by": ("SELECT * FROM entries WHERE project=? AND state IN (?) AND by=?", ("p", "landed", "r")),
                "entries_updated": ("SELECT * FROM entries WHERE project=? AND state IN (?, ?) ORDER BY updated DESC "
                                    "LIMIT ?", ("p", "out", "gone", 5))}
        for index, (sql, args) in lane.items():
            with self.subTest(index):
                self.assertNotIn("SCAN entries", self.plan(queue.SCHEMA, queue.INDEXES, sql, args))
        landed = self.plan(queue.SCHEMA, queue.INDEXES, "SELECT * FROM entries WHERE project=? AND state IN (?) AND "
                           "landed_at >= ?", ("p", "landed", "t"))
        self.assertIn("entries_state (project=? AND state=? AND landed_at>?)", landed)
        for sql in ("SELECT id, body FROM cases WHERE project=? AND key=? ORDER BY id",
                    "SELECT id, body FROM cases WHERE project=? ORDER BY id"):
            with self.subTest(sql):
                self.assertIn("cases_by_key", self.plan(support.SCHEMA, support.INDEXES, sql,
                                                        ("p", "k") if "key" in sql else ("p",)))


class TriggerReadCountsTest(unittest.TestCase):
    """A flow's reads at its trigger over a window, counted by one indexed SQL read: as many as it holds, read in
    the database, not loaded."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": tmp.name}))

    def test_the_window_is_counted_with_its_last_idle_read(self):
        with mock.patch.object(runlog, "now", side_effect=["2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00",
                                                           "2026-01-03T00:00:00+00:00", "2026-01-04T00:00:00+00:00"]):
            runlog.read_at_trigger("p", "f", "schedule", "", True, "nothing old")
            runlog.read_at_trigger("p", "f", "schedule", "", True, "nothing here")
            runlog.read_at_trigger("p", "f", "event", "e.x", False, "work to do", "run-1")
            runlog.read_at_trigger("p", "g", "schedule", "", True, "another flow")
        self.assertEqual(runlog.trigger_read_counts("p", "f", "2026-01-02T00:00:00+00:00"),
                         (2, 1, 1, "2026-01-02T00:00:00+00:00", "nothing here"))
        self.assertEqual(runlog.trigger_read_counts("p", "none", ""), (0, 0, 0, "", ""))
        with closing(sqlite3.connect(stores.path(Path(os.environ["FACTORY_ENGINE_STATE"]), "trigger-reads"))) as con:
            for sql in runlog.TRIGGER_COUNTS:
                plan = " ".join(r[-1] for r in con.execute("EXPLAIN QUERY PLAN " + sql, ("p", "f", "")))
                self.assertIn("reads_flow", plan)


if __name__ == "__main__":
    unittest.main()
