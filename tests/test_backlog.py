"""Tasks in a tracker, above the port (docs/designs/backlog.md): the model's rules, the project's settings and their
check, the projection store, the board's read model, the task steps a flow runs, the move job, and the SDLC parts
they stand on (catalog actions, the factory's action flows, light flows, step events). Trackers here are the
in-memory adapter; every repo is local.
Run: python3 -m unittest discover -s tests"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(ROOT / "tests"))

from sfactory import bindings as bindings_mod, board, config, flow, outputs, runlog, sdlc, targets  # noqa: E402
from sfactory.tasks import migrate, settings as ts, steps  # noqa: E402
from sfactory.tasks.model import Change, Draft, Task, applied, change_problems, draft_problems, move_problems  # noqa: E402
from sfactory.tasks.port import Bucket, Refused, open_tracker  # noqa: E402
from sfactory.tasks.providers import memory  # noqa: E402
from sfactory.tasks.store import TaskStore  # noqa: E402
from test_designcheck import whole  # noqa: E402
from test_flow import git, make_project  # noqa: E402

KNOWN = frozenset({"cos", "product", "design", "engineering", "quality", "release", "upkeep"})  # the org's departments

TASKS_TOML = """
[tracker]
kind = "memory"
board = "shop"

[buckets]
order = ["Now", "M1"]
parked = ["Icebox"]

[[kinds]]
id = "feature"
department = "engineering"

[[kinds]]
id = "bug"
department = "quality"
"""
SETTINGS = ts.parse(TASKS_TOML, "tasks.toml")


def task(key: str, **values: object) -> Task:
    return Task(key=key, title=values.pop("title", f"Task {key}"), updated="2026-12-01T00:00:00Z", **values)  # type: ignore[arg-type]


class Model(unittest.TestCase):
    def test_a_draft_and_a_change_are_checked_against_the_rules(self):
        self.assertEqual(draft_problems(Draft(title="x", kind="feature"), ["feature"]), [])
        self.assertEqual(len(draft_problems(Draft(title=" ", priority="P7", size="XXL", kind="z"), ["feature"])), 4)
        self.assertIn("`url` can't be changed", change_problems(Change({"url": "x"}))[0])
        self.assertIn("at least one", change_problems(Change({}))[0])
        self.assertIn("is not a task key", change_problems(Change({"blocked_by": ("a b",)}))[0])

    def test_a_named_move_is_made_from_one_stage_only_and_repeating_it_is_harmless(self):
        said = {(action, status): move_problems("#4", status, action) for action in ("task.approve", "task.unapprove")
                for status in ("open", "approved", "in_progress", "done", "dropped")}
        self.assertEqual({k: v for k, v in said.items() if v}, {
            ("task.approve", "in_progress"): ["#4 is in progress, not open"],
            ("task.approve", "done"): ["#4 is done, not open"],
            ("task.approve", "dropped"): ["#4 is dropped, not open"],
            ("task.unapprove", "in_progress"): ["#4 is in progress, not approved"],
            ("task.unapprove", "done"): ["#4 is done, not approved"],
            ("task.unapprove", "dropped"): ["#4 is dropped, not approved"]})
        self.assertEqual(move_problems("#4", "done", "task.drop"), [])  # no named move: nothing to say

    def test_closing_stamps_closed_and_reopening_clears_it(self):
        done = applied(task("1"), Change({"status": "done"}), "2026-12-02T00:00:00Z")
        self.assertEqual((done.status, done.closed), ("done", "2026-12-02T00:00:00Z"))
        self.assertEqual(applied(done, Change({"status": "open"}), "x").closed, "")

    def test_a_task_round_trips_through_its_dict_with_extra_and_prs(self):
        t = task("7", blocked_by=("3",), extra={"assignees": ["a"]},
                 prs=({"number": 4, "url": "u", "state": "open", "title": "t"},))
        self.assertEqual(Task.from_dict(json.loads(json.dumps(t.to_dict()))), t)


class Settings(unittest.TestCase):
    def test_the_file_reads_with_its_kinds_buckets_and_tracker_options(self):
        self.assertEqual((SETTINGS.tracker_kind, dict(SETTINGS.tracker), SETTINGS.order, SETTINGS.parked),
                         ("memory", {"board": "shop"}, ("Now", "M1"), ("Icebox",)))
        self.assertEqual([(k.id, k.department) for k in SETTINGS.kinds], [("feature", "engineering"), ("bug", "quality")])

    def test_a_malformed_file_names_every_problem(self):
        with self.assertRaises(ts.SettingsError) as e:
            ts.parse('surprise = 1\n[tracker]\n[[kinds]]\nid = "x"\n', "t.toml")
        self.assertIn("unknown key `surprise`", str(e.exception))
        self.assertIn("names its `kind`", str(e.exception))
        self.assertIn("its `department`", str(e.exception))

    def test_bindings_pick_a_values_flow_then_every_value_then_the_default(self):
        b = bindings_mod.parse('[task.start]\nfeature = "build"\n"*" = "triage"\n[env.restart]\nproduction = "careful"\n',
                           "actions.toml")
        self.assertEqual((b.flow("task.start", "feature", "review"), b.flow("task.start", "bug", "review"),
                          b.flow("task.drop", "bug", "task-apply"), b.flow("env.restart", "production", "restart"),
                          b.flow("env.restart", "staging", "restart")),
                         ("build", "triage", "task-apply", "careful", "restart"))


class Store(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = TaskStore(Path(tmp.name) / "tasks.db")

    def test_a_read_says_what_moved_and_a_full_read_drops_what_is_gone(self):
        moved = self.store.apply("p", "Mem", [task("1"), task("2")], "c1", full=True, buckets=[Bucket("Now")])
        self.assertEqual([m.event for m in moved], ["task.created", "task.created"])
        self.assertEqual(self.store.apply("p", "Mem", [task("1")], "c2"), [])  # unchanged: nothing moved
        moved = self.store.apply("p", "Mem", [task("1", status="done")], "c3")
        self.assertEqual([m.event for m in moved], ["task.done"])
        self.store.apply("p", "Mem", [task("1", status="done")], "c4", full=True)
        self.assertEqual([t.key for t in self.store.tasks("p")], ["1"])
        feed = self.store.feed("p")
        self.assertEqual((feed.cursor, feed.source, feed.error), ("c4", "Mem", ""))
        self.assertEqual([b.name for b in self.store.buckets("p")], ["Now"])

    def test_entering_approved_is_an_event_and_taking_it_back_is_a_change(self):
        def events(**values: object) -> list[str]:
            return [m.event for m in self.store.apply("p", "Mem", [task("1", **values)])]

        self.store.apply("p", "Mem", [task("1")])
        self.assertEqual(events(status="approved"), ["task.approved"])
        self.assertEqual(events(status="approved", title="Other"), ["task.changed"])
        self.assertEqual(events(status="open"), ["task.changed"])
        events(status="approved")
        self.assertEqual(events(status="in_progress"), ["task.started"])
        self.assertEqual(events(status="open"), ["task.reopened"])
        [new] = self.store.apply("p", "Mem", [task("2", status="approved")])
        self.assertEqual(new.event, "task.created")  # first read already approved

    def test_a_failed_read_keeps_the_copy_and_says_why(self):
        self.store.apply("p", "Mem", [task("1")], "c1")
        self.store.failed("p", "Mem", "rate limited")
        self.assertEqual((self.store.feed("p").error, len(self.store.tasks("p"))), ("rate limited", 1))
        self.store.apply("p", "Mem", [], "c2")
        self.assertEqual(self.store.feed("p").error, "")

    def test_another_schema_is_rebuilt_not_migrated(self):
        self.store.apply("p", "Mem", [task("1")], "c1")
        import sqlite3
        con = sqlite3.connect(self.store.path)
        con.execute("PRAGMA user_version=99")
        con.close()
        self.assertEqual(self.store.tasks("p"), [])


@contextlib.contextmanager
def runs_db():
    with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": f"{tmp}/state"}):
        yield


class Board(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 5, tzinfo=dt.timezone.utc)

    def flows(self) -> dict[str, board.FlowInfo]:
        project = sdlc.load(config.load(ROOT))
        return board.flows_of(project, KNOWN)

    def make(self, tasks: list[Task], runs: list = (), filters: board.Filters | None = None,
             bindings: bindings_mod.Bindings | None = None) -> board.Board:
        return board.build("o/r", SETTINGS, tasks, [Bucket("M1", due="2027-01-31"), Bucket("M0", state="closed")],
                           None, list(runs), self.flows(),
                           bindings or bindings_mod.Bindings(), "feature-delivery", filters or board.Filters(),
                           {"engineering": "Engineering", "quality": "Quality"}, now=self.NOW)

    def test_stages_merge_keeping_the_first_order_and_placing_a_new_one_after_its_neighbour(self):
        self.assertEqual(board.merged_stages([]), [])
        self.assertEqual(board.merged_stages([["Design", "Build", "Land"], ["Design", "Land"]]), ["Design", "Build", "Land"])
        self.assertEqual(board.merged_stages([["Design", "Land"], ["Design", "QA", "Land"]]), ["Design", "QA", "Land"])
        self.assertEqual(board.merged_stages([["A", "B"], ["B", "A", "C"]]), ["A", "C", "B"])
        self.assertEqual(board.merged_stages([["Design"], ["QA", "Design"]]), ["QA", "Design"])
        self.assertEqual(board.merged_stages([["Design", "Land"], ["Own"]]), ["Design", "Land", "Own"])

    def test_the_plan_order_lists_only_buckets_that_exist(self):
        settings = ts.parse(TASKS_TOML, "tasks.toml")
        object.__setattr__(settings, "order", ("gone", "kept", "used"))
        got = board.bucket_order(settings, [Bucket("new"), Bucket("kept")], [task("1", bucket="used")])
        self.assertEqual(got, ["kept", "used", "new", ""])

    def test_columns_are_one_set_of_stages_however_many_flows_run(self):
        b = self.make([task("1"), task("2", status="done", closed="2026-12-04T00:00:00Z")])
        self.assertEqual([c.id for c in b.columns],
                         ["open", "approved", "stage:Design", "stage:Build", "stage:Land", "done", "dropped"])
        self.assertEqual(b.card("2").column, "done")

    def test_a_board_reads_the_runs_on_its_tasks_and_no_others(self):
        with runs_db():
            on_task = runlog.start("o/r", "/x", "feature-delivery", target="task", subject="1", executor="engine")
            runlog.start("o/r", "/x", "dispatch", executor="engine")  # on the project: not the board's
            runlog.start("o/other", "/x", "feature-delivery", target="task", subject="1", executor="engine")
            self.assertEqual([r.id for r in board.runs_of("o/r", None, tasks=[task("1")])], [on_task.id])

    def test_a_board_reads_the_runs_of_open_work_and_its_window_however_long_the_log(self):
        """What the board reads is the runs of the tasks still open, of those closed inside the done window, of a task
        a run is still going on and of one a link opens: a task closed before the window costs it nothing, so its
        read stays the same while the log's history grows ten times; and the board it builds is the one every run
        gives."""
        long_ago, lately = "2026-11-01T00:00:00Z", "2026-12-04T00:00:00Z"
        tasks = [task("1"), task("2", status="done", closed=long_ago), task("3", status="done", closed=long_ago),
                 task("4", status="done", closed=lately)]

        def ran(key: str, ended: bool = True) -> str:
            r = runlog.start("o/r", "/x", "feature-delivery", target="task", subject=key, executor="engine")
            runlog.begin(r.id, "build")
            if ended:
                runlog.end(r.id, "ok")
                runlog.finish(r.id, "ok")
            return r.id

        with runs_db():
            wanted = {ran("1"), ran("1"), ran("3"), ran("3", ended=False), ran("4")}
            old = {ran("2"), ran("2")}
            read: list[int] = []
            loads = runlog._loads

            def counted(con, rows):
                got = loads(con, rows)
                read.append(len(got))
                return got

            self.assertEqual({r.id for r in board.runs_of("o/r", 14, ["2"], tasks=tasks, now=self.NOW)},
                             wanted | old)  # a link opens a task closed before the window: its card is whole
            with mock.patch.object(runlog, "_loads", counted):
                self.assertEqual({r.id for r in board.runs_of("o/r", 14, tasks=tasks, now=self.NOW)}, wanted)
            first, read[:] = sum(read), []
            more = [task(f"h{n}", status="done", closed=long_ago) for n in range(10 * len(tasks))]
            for t in more:
                ran(t.key)
            with mock.patch.object(runlog, "_loads", counted):
                self.assertEqual({r.id for r in board.runs_of("o/r", 14, tasks=tasks + more, now=self.NOW)}, wanted)
            self.assertEqual(sum(read), first)  # the open run read twice: going on, and among its task's
            every = runlog.find("o/r", target="task")
            bounded = board.runs_of("o/r", 14, tasks=tasks + more, now=self.NOW)
        window = board.Filters(days=14)
        whole, cut = self.make(tasks + more, every, window), self.make(tasks + more, bounded, window)
        self.assertEqual([(c.task.key, c.column, c.run, c.stopped, c.runs) for c in cut.cards],
                         [(c.task.key, c.column, c.run, c.stopped, c.runs) for c in whole.cards])
        self.assertEqual((cut.counts, cut.columns), (whole.counts, whole.columns))
        everything = board.Filters(days=None)  # the whole board counts every task: only open runs place a closed one
        self.assertEqual([(c.task.key, c.column, c.run) for c in self.make(tasks + more, bounded, everything).cards],
                         [(c.task.key, c.column, c.run) for c in self.make(tasks + more, every, everything).cards])

    def test_an_approved_task_sits_in_its_column_until_a_run_takes_it(self):
        from sfactory.tasks import cli as tasks_cli
        b = self.make([task("1", status="approved"), task("2")])
        self.assertEqual((b.card("1").column, b.column("approved").name, b.column("approved").count),
                         ("approved", "Approved · To do", 1))
        self.assertEqual((b.counts["open"], b.counts["approved"]), (2, 1))
        self.assertIn("2 open · 1 approved · ", tasks_cli.header(b))
        head, row = tasks_cli.render_plan(b).splitlines()[-2:]
        self.assertIn("  Approved · To do  ", head)
        end = head.index("Approved · To do") + len("Approved · To do")
        self.assertEqual((len(row), row[end - 1]), (len(head), "1"))  # the figure stands under its column's name
        with runs_db():
            r = runlog.start("o/r", "/x", "feature-delivery", target="task", subject="1", executor="engine")
            runlog.begin(r.id, "start")
            b = self.make([task("1", status="approved")], [runlog.get(r.id)])
            self.assertEqual((b.card("1").column, b.counts["approved"]), ("stage:Design", 0))
            runlog.end(r.id, "failed", cause=runlog.CHANGE)
            runlog.finish(r.id, "failed")
            b = self.make([task("1", status="approved")], [runlog.get(r.id)])
        self.assertEqual((b.card("1").column, b.card("1").stopped.result), ("approved", "failed"))

    def test_a_run_in_flight_puts_its_card_in_its_stage_and_a_human_step_waits(self):
        with runs_db():
            runs = []
            for key, pid in (("1", "feature-delivery"), ("2", "quality-fix")):
                r = runlog.start("o/r", "/x", pid, target="task", subject=key, executor="engine")
                runlog.begin(r.id, "start")
                runlog.end(r.id, "ok")
                runlog.begin(r.id, "approve")
                runs.append(runlog.get(r.id))
            b = self.make([task("1", status="in_progress"), task("2", kind="bug", status="in_progress")], runs)
        self.assertEqual([(c.column, c.waits) for c in b.cards], [("stage:Design", True)] * 2)
        self.assertEqual(b.column("stage:Design").count, 2)
        self.assertEqual(b.counts["in_flow"], 2)

    def test_a_flow_outside_the_kinds_adds_its_columns_only_while_it_runs(self):
        flows = self.flows()
        project = sdlc.load(config.load(ROOT))
        flows["own"] = board.flow_info("own", {"name": "Own", "steps": [
            {"id": "check", "block": "factory:approve", "stage": "Sign-off"}]}, project, KNOWN)
        flows["plain"] = board.flow_info("plain", {"name": "Plain", "steps": [{"id": "s", "block": "x"}]}, project, KNOWN)

        def names(runs: list) -> list[str]:
            b = board.build("o/r", SETTINGS, [task("1", status="in_progress")], [], None, runs, flows,
                            bindings_mod.Bindings(), "feature-delivery", board.Filters(), {}, now=self.NOW)
            return [c.name for c in b.columns]

        stages = ["Open", "Approved · To do", "Design", "Build", "Land", "Done", "Dropped"]
        self.assertEqual([n for n in names([]) if n != "In progress"], stages)
        for pid, step, column in (("own", "check", "Sign-off"), ("plain", "s", "Plain"), ("quality-fix", "start", None)):
            with self.subTest(pid), runs_db():
                r = runlog.start("o/r", "/x", pid, target="task", subject="1", executor="engine")
                runlog.begin(r.id, step)
                got = names([runlog.get(r.id)])
                self.assertEqual(got, stages[:5] + ([column] if column else []) + stages[5:])

    def test_in_progress_by_hand_gets_its_own_column_only_when_there_is_one(self):
        b = self.make([task("1", status="in_progress")])
        self.assertEqual(b.card("1").column, "progress")
        self.assertIn("progress", [c.id for c in b.columns])

    def test_a_task_left_in_progress_stays_in_the_stage_its_run_reached(self):
        for result, stopped in (("failed", "failed"), ("ok", None)):
            with self.subTest(result), runs_db():
                r = runlog.start("o/r", "/x", "feature-delivery", target="task", subject="1", executor="engine")
                runlog.begin(r.id, "build")
                runlog.finish(r.id, result)
                card = self.make([task("1", status="in_progress")], [runlog.get(r.id)]).card("1")
                self.assertEqual((card.column, card.stopped and card.stopped.result), ("stage:Build", stopped))

    def test_a_failed_run_marks_an_open_task_stopped(self):
        with runs_db():
            r = runlog.start("o/r", "/x", "feature-delivery", target="task", subject="1", executor="engine")
            runlog.finish(r.id, "failed")
            b = self.make([task("1")], [runlog.get(r.id)])
        self.assertEqual((b.card("1").column, b.card("1").stopped.result), ("open", "failed"))

    def test_blocked_names_where_the_dependency_sits_and_unmapped_has_a_column(self):
        b = self.make([task("1", blocked_by=("2",)), task("2", status="in_progress"), task("3", kind="epic")])
        self.assertEqual(b.card("1").blocked, (("2", "Task 2", "In progress"),))
        self.assertEqual(b.card("3").column, "unmapped")
        self.assertEqual(b.counts["blocked"], 1)

    def test_done_outside_the_window_is_counted_but_not_shown(self):
        tasks = [task("1", status="done", closed="2026-10-01T00:00:00Z"),
                 task("2", status="done", closed="2026-12-04T00:00:00Z")]
        b = self.make(tasks, filters=board.Filters(days=14))  # a window the person picks
        done = b.column("done")
        self.assertEqual((done.count, done.total), (1, 2))
        self.assertIsNone(b.card("1"))

    def test_by_default_done_shows_the_open_works_by_state_with_no_count_of_days(self):
        tasks = [task("1", status="done", bucket="M0", closed="2026-12-04T00:00:00Z"),  # its bucket closed: not shown
                 task("2", status="done", bucket="M1", closed="2001-01-01T00:00:00Z"),  # its bucket still open: shown
                 Task(key="3", title="open", created="2026-11-20T00:00:00Z"),
                 task("4", status="done", closed="2026-11-01T00:00:00Z"),  # before the oldest open task began
                 task("5", status="dropped", closed="2026-11-25T00:00:00Z")]  # since it began
        b = self.make(tasks)
        self.assertEqual(sorted(c.task.key for c in b.cards if c.column in ("done", "dropped")), ["2", "5"])
        self.assertEqual(b.column("done").total, 3)  # the whole count still says
        self.assertEqual(board.Filters().query(), {})  # the default is no window at all
        nothing_open = self.make([t for t in tasks if t.key != "3"])
        self.assertEqual([c.task.key for c in nothing_open.cards], ["2"])

    def test_filters_narrow_and_lanes_follow_the_plan(self):
        tasks = [task("1", bucket="M1", kind="feature", title="Feeds"), task("2", bucket="Now", kind="bug"),
                 task("3"), task("4", bucket="Icebox")]
        b = self.make(tasks)
        self.assertEqual([lane.name for lane in b.lanes], ["Now", "M1", "No bucket", "Icebox"])
        self.assertEqual([lane.note for lane in b.lanes], ["", "due 2027-01-31", "", "parked"])
        self.assertEqual([c.task.key for c in self.make(tasks, filters=board.Filters(q="feeds")).cards], ["1"])
        self.assertEqual([c.task.key for c in self.make(tasks, filters=board.Filters(department="quality")).cards], ["2"])
        self.assertEqual([c.task.key for c in self.make(tasks, filters=board.Filters(bucket="-")).cards], ["3"])
        lanes = self.make(tasks, filters=board.Filters(lanes="department")).lanes
        self.assertEqual([lane.name for lane in lanes], ["Engineering", "Quality", "No department"])

    def test_filters_round_trip_through_their_query(self):
        f = board.Filters(view="list", kind="bug", blocked=True, fold=("M1",))
        self.assertEqual(f.query(), {"view": "list", "kind": "bug", "blocked": "1", "fold": "M1"})
        self.assertEqual(board.Filters.parse(f.query()), f)
        self.assertEqual(board.Filters.parse({"view": "nope", "days": "-3"}), board.Filters())

    def test_every_done_task_is_one_window_and_no_count_of_days_stands_for_all(self):
        every = board.Filters(days=None)  # all: no window at all
        self.assertEqual(every.query(), {"days": "all"})
        self.assertEqual(board.Filters.parse(every.query()), every)
        self.assertEqual(board.Filters.parse({"days": "40000"}).days, 40000)  # any count of days the person asks for
        old = [Task(key="1", title="long done", status="done", closed="2001-01-01T00:00:00Z")]
        self.assertEqual([c.task.key for c in self.make(old, filters=every).cards], ["1"])
        self.assertEqual(self.make(old, filters=board.Filters()).cards, [])  # the open work's: no open task, no bucket

    def test_run_menu_lists_the_kinds_flow_first(self):
        flows = self.flows()
        out = board.runnable(SETTINGS, bindings_mod.Bindings(), flows, "feature", "feature-delivery")
        self.assertEqual((out[0][0].id, out[0][1]), ("feature-delivery", True))
        self.assertEqual([bound for _, bound in out[1:]], [False] * (len(out) - 1))

    def test_a_kind_bound_to_a_flow_that_is_not_there_gets_no_other_in_its_place(self):
        gone = bindings_mod.parse('[task.start]\nfeature = "decide"\n', "actions.toml")
        out = board.runnable(SETTINGS, gone, self.flows(), "feature", "feature-delivery")
        self.assertTrue(out)
        self.assertEqual([bound for _, bound in out], [False] * len(out))

    def test_as_json_it_carries_every_field_and_where_each_card_sits(self):
        data = board.board_json(self.make([task("1", extra={"assignees": ["a"]})]))
        self.assertEqual(data["tasks"][0]["column"], "open")
        self.assertEqual(data["tasks"][0]["extra"], {"assignees": ["a"]})
        self.assertEqual([(lane["name"], lane["cards"]) for lane in data["lanes"]],
                         [("M1", {}), ("No bucket", {"open": ["1"]})])  # the tracker's planned buckets, even empty

    def test_a_design_is_found_as_a_file_or_as_a_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("docs/designs/12-vault.md", "docs/designs/123-other.md",
                         "docs/designs/7-docket/design.md", "docs/designs/7-docket/mockup.html"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text("x")
            self.assertEqual(board.find_design(root, "docs/designs/{key}-{slug}.md", task("12")),
                             "docs/designs/12-vault.md")  # not 123-other
            self.assertEqual(board.find_design(root, "docs/designs/{key}-{slug}/design.md", task("7")),
                             "docs/designs/7-docket/design.md")
            self.assertEqual(board.find_design(root, "docs/designs/{key}-{slug}/design.md", task("12")), "")
            self.assertEqual(board.find_design(None, "docs/designs/{key}-{slug}.md", task("12")), "")


class Steps(unittest.TestCase):
    """The task blocks inside a run: they change the task in the tracker, refresh the projection and leave the event."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        patch = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                             "FACTORY_TASKS_DB": str(self.base / "tasks.db")})
        patch.start()
        self.addCleanup(patch.stop)
        memory.BOARDS.clear()
        self.repo = make_project(self.base)
        (self.repo / ".factory/tasks.toml").write_text(TASKS_TOML)
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "tasks", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        self.project = config.load(self.repo).project
        self.tracker = open_tracker(SETTINGS, self.repo)

    def env(self, run: runlog.Run, **data: str) -> dict[str, str]:
        result = self.base / f"{run.id}.json"
        return {"FACTORY_RUN": run.id, "FACTORY_RESULT": str(result),
                **{f"FACTORY_DATA_{k.upper()}": v for k, v in data.items()}}

    def test_intake_compares_with_the_projection_and_fills_it_when_the_feed_has_not_read_the_tracker(self):
        """§4.9: the drafting step reads the tasks the feed keeps, never the whole tracker per draft; a project whose
        feed has not read this tracker yet is read once, and the projection keeps it for the next."""
        self.tracker.create(Draft(title="Search the backlog", kind="feature", bucket="M1"))
        run = runlog.start(self.project, str(self.repo), "task-intake")
        env = {**self.env(run, ask="search tasks"), "FACTORY_OUT": str(self.base / "out")}
        self.assertIsNone(TaskStore().feed(self.project))
        steps.intake_context(env, self.repo, gh="false")
        self.assertEqual([t.title for t in TaskStore().tasks(self.project)], ["Search the backlog"])
        draft = self.base / "draft.json"
        draft.write_text(json.dumps({"title": "Filter", "body": "No filter.", "kind": "feature"}))
        with mock.patch.object(type(self.tracker), "tasks", side_effect=AssertionError("read the tracker")):
            steps.intake_context(env, self.repo, gh="false")
            steps.intake_check({**env, "FACTORY_IN_DRAFT": str(draft)}, self.repo)
        self.assertIn("Search the backlog", (self.base / "out" / "backlog.md").read_text())

    def test_apply_creates_the_task_names_it_on_the_run_and_leaves_its_event(self):
        run = runlog.start(self.project, str(self.repo), "task-apply")
        env = self.env(run, action="task.create", title="Feeds", kind="feature", bucket="M1", blocked_by="")
        self.assertIn("Feeds: open", steps.apply(env, self.repo))
        got = runlog.get(run.id)
        key = got.subject
        self.assertEqual(got.target, "task")
        self.assertEqual(self.tracker.get(key).bucket, "M1")
        self.assertEqual(TaskStore().get(self.project, key).title, "Feeds")
        self.assertEqual(json.loads(Path(env["FACTORY_RESULT"]).read_text())["events"],
                         [{"event": "task.created", "data": {"task": key}}])

    def test_start_puts_the_task_in_progress_and_no_step_closes_it_before_it_lands(self):
        key = self.tracker.create(Draft(title="Review me", kind="bug")).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        steps.start(self.env(run), self.repo)
        self.assertEqual(self.tracker.get(key).status, "in_progress")
        # whatever was decided in the run, no task step ends the task (`apply` runs a record action a person asked for)
        for decided in ("approved", "rejected"):
            runlog.begin(run.id, "approve")
            runlog.end(run.id, decided)
            for name, step in steps.STEPS.items():
                if name in ("apply", "move", "move-check"):
                    continue
                with contextlib.suppress(steps.StepError):
                    step(self.env(run), self.repo)
                with self.subTest(step=name, decided=decided):
                    self.assertEqual(self.tracker.get(key).status, "in_progress")

    def test_start_refuses_a_task_while_one_it_is_blocked_by_is_open(self):
        first = self.tracker.create(Draft(title="Lay the base")).key
        key = self.tracker.create(Draft(title="Build on it", blocked_by=(first,))).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        with self.assertRaisesRegex(steps.StepError, rf"{key} is blocked by {first} \(Lay the base, open\): it starts "
                                                     "once that is done"):
            steps.start(self.env(run), self.repo)
        self.assertEqual(self.tracker.get(key).status, "open")
        self.tracker.update(first, Change({"status": "done"}))
        self.assertIn("in progress", steps.start(self.env(run), self.repo))

    def design(self, key: str, files: tuple[str, ...] = ("app.py",), blocked: str = "", status: str = "drafting",
               looks: str = "", criteria: str = "- [ ] it holds") -> None:
        """The task's design in design-task's format: these files in its table, `blocked` in its Scope block."""
        path = self.repo / f"docs/designs/{key}-x/design.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(whole(files, blocked=blocked, status=status, title=f"# #{key}: x", looks=looks, criteria=criteria,
                              example=f"# {files[0]}\n" if files else "",
                              checklist="\n".join(f"{n}. Change `{f}`." for n, f in enumerate(files, 1)),
                              ids=tuple(steps.principle_ids(config.load(self.repo)))))

    def judged(self, findings: list[dict], flags: list[dict]) -> tuple[str, Path, dict[str, str]]:
        """`design-unasked` on a review that kept these findings and flags: what it said, its folder, its env."""
        kept, out = (Path(tempfile.mkdtemp(dir=self.base)) for _ in range(2))  # the rule reads files, not the run
        (kept / "review.json").write_text(json.dumps({"lenses": [{"name": "architect", "reported": True}],
                                                      "findings": findings}))
        (kept / "flags.json").write_text(json.dumps({"flags": flags}))
        env = {"FACTORY_RESULT": str(out / "result.json"), "FACTORY_OUT": str(out), "FACTORY_IN_REVIEW": str(kept / "review.json"),
               "FACTORY_IN_FLAGS": str(kept / "flags.json")}
        return steps.design_unasked(env, self.repo), out, env

    def test_design_unasked_keeps_auto_ok_only_with_no_blocking_finding_left_and_no_red_flag(self):
        """Whether the person sees the design is the rule's, from the review's typed findings and the flags it named:
        the agent only says which flags apply."""
        blocking = {"lenses": ["architect"], "severity": "blocking", "place": "Technical Design",
                    "finding": "two owners of the table", "applied": False}
        said, out, _ = self.judged([blocking], [])
        self.assertFalse((out / "auto-ok.md").exists())
        self.assertIn("a blocking finding is left: Technical Design: two owners of the table", said)
        said, out, _ = self.judged([], [{"flag": "interface", "why": "the CLI's output changes"}])
        self.assertFalse((out / "auto-ok.md").exists())
        self.assertIn("red flag interface: the CLI's output changes", said)
        said, out, _ = self.judged([{**blocking, "applied": True}, {**blocking, "severity": "major"}], [])
        self.assertEqual((out / "auto-ok.md").read_text().strip(), said)
        self.assertIn("no blocking finding is left and no red flag applies", said)

    def test_design_unasked_refuses_flags_out_of_the_triage_list_and_findings_without_applied(self):
        with self.assertRaisesRegex(steps.StepError, "`risky` is not a red flag \\(data, interface"):
            self.judged([], [{"flag": "risky", "why": "x"}])
        with self.assertRaisesRegex(steps.StepError, "finding 1 \\(p\\): set `applied` to true or false"):
            self.judged([{"lenses": ["architect"], "severity": "minor", "place": "p", "finding": "f"}], [])

    def test_scope_adds_the_designs_blockers_to_the_task_and_writes_no_result(self):
        first, second = (self.tracker.create(Draft(title=t)).key for t in ("One", "Two"))
        key = self.tracker.create(Draft(title="Three", blocked_by=(first,))).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        self.design(key, blocked=f'blocked_by = ["#{second}"]')
        env = self.env(run)
        self.assertIn(f"now blocked by {first}, {second}", steps.scope(env, self.repo))
        self.assertEqual(self.tracker.get(key).blocked_by, (first, second))  # added; none taken away
        self.assertEqual(TaskStore().get(self.project, key).blocked_by, (first, second))
        self.assertFalse(Path(env["FACTORY_RESULT"]).exists())  # the design step's result is its agent's
        self.assertEqual(steps.scope(env, self.repo), "1 files declared")  # a rerun changes nothing

    def test_review_files_draws_reviews_lists_from_the_files_table(self):
        key = self.tracker.create(Draft(title="Nine")).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        self.design(key, ("app.py", "lib.py"))
        self.assertEqual(steps.review_files(self.env(run), self.repo), "no REVIEW.md beside the design yet")
        review = next((self.repo / "docs/designs").glob(f"{key}-*/design.md")).parent / "REVIEW.md"
        review.write_text("# Review\n\n## What This Does\n\nIt does.\n\n## Modified Files\n\n- `x.py`\n  old\n\n"
                          "## Approval\n\n- [ ] Approved\n")
        self.assertEqual(steps.review_files(self.env(run), self.repo), "REVIEW.md lists the Files table's 2 files")
        self.assertIn("## Modified Files\n\n- `app.py`\n  why\n- `lib.py`\n  why\n\nTotals: 0 new, 2 modified, 0 deleted\n\n"
                      "## Approval", review.read_text())
        self.assertNotIn("x.py", review.read_text())
        bare = runlog.start(self.project, str(self.repo), "feature-delivery")  # on no task
        self.assertEqual(steps.review_files(self.env(bare), self.repo), steps.NO_TASK_DESIGN)

    def test_scope_keeps_what_the_shape_check_found_where_the_runs_page_shows_it(self):
        key = self.tracker.create(Draft(title="Eight")).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        self.design(key, criteria="- [ ] it reads `engine/desk/server.py` as it is")
        out = Path(tempfile.mkdtemp(dir=self.base))
        said = steps.scope({**self.env(run), "FACTORY_OUT": str(out)}, self.repo)
        self.assertEqual(said, "1 files declared; named, not in scope: engine/desk/server.py")
        kept = (out / steps.DESIGN_CHECK).read_text()
        self.assertIn("The design holds", kept)
        self.assertIn("Named, not in scope: `engine/desk/server.py`", kept)
        path = next((self.repo / "docs/designs").glob(f"{key}-*/design.md"))
        path.write_text(path.read_text().replace("## Principles", "## Principle"))
        with self.assertRaisesRegex(steps.StepError, "no `## Principles` section"):
            steps.scope({**self.env(run), "FACTORY_OUT": str(out)}, self.repo)
        self.assertIn("- no `## Principles` section", (out / steps.DESIGN_CHECK).read_text())  # kept when it fails too

    def test_scope_refuses_a_cited_look_with_no_looks_section_in_look_plans_own_words(self):
        key = self.tracker.create(Draft(title="Six")).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        self.design(key, criteria="- [ ] the home page reads (look:home)")
        with self.assertRaisesRegex(steps.StepError, "`look:home` is cited but the design has no `## Looks` section"):
            steps.scope(self.env(run), self.repo)

    def test_scope_has_nothing_to_check_where_the_design_is_no_tasks(self):
        run = runlog.start(self.project, str(self.repo), "feature-delivery")  # on no task
        self.assertEqual(steps.scope(self.env(run), self.repo), steps.NO_TASK_DESIGN)
        git("rm", "-q", ".factory/tasks.toml", cwd=self.repo)  # a project whose tasks live in no tracker
        git("commit", "-qm", "no tracker", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject="T-1")
        self.assertEqual(steps.scope(self.env(run), self.repo), "not a task's design: nothing to check")

    def test_scope_refuses_a_design_without_a_valid_block(self):
        key = self.tracker.create(Draft(title="Four")).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        with self.assertRaisesRegex(steps.StepError, "has no design file"):
            steps.scope(self.env(run), self.repo)
        self.design(key, (), blocked='blocked_by = ["prose, not a key"]')
        with self.assertRaisesRegex(steps.StepError, "the Files table lists no file.*not a task key"):
            steps.scope(self.env(run), self.repo)
        self.design(key, ("a.py",), blocked=f'blocked_by = ["{key}"]')
        with self.assertRaisesRegex(steps.StepError, "the task itself"):
            steps.scope(self.env(run), self.repo)

    def test_scope_refuses_a_design_that_changes_page_code_and_declares_no_look(self):
        # page code is what the project's designer lens covers; looks can be taken only where `[look] serve` is set
        with (self.repo / ".factory.toml").open("a") as toml:
            toml.write('\n[look]\nserve = "serve-the-app"\n\n[[lens]]\nname = "designer"\nwhen_also = ["desk/**"]\n')
        git("commit", "-qam", "looks", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        key = self.tracker.create(Draft(title="Five")).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        self.design(key, ("desk/pages.py", "app.py"))
        with self.assertRaisesRegex(steps.StepError, r"changes page code \(desk/pages\.py\).*add a `## Looks` section"):
            steps.scope(self.env(run), self.repo)
        self.design(key, ("app.py", "styles/site.css"))  # the factory's own globs for a page
        with self.assertRaisesRegex(steps.StepError, r"styles/site\.css"):
            steps.scope(self.env(run), self.repo)
        self.design(key)
        self.assertEqual(steps.scope(self.env(run), self.repo), "1 files declared")
        self.design(key, ("desk/pages.py",), looks='```toml\n[[look]]\nid = "home"\npage = "/"\n```',
                    criteria="- [ ] the home page reads (look:home)")
        self.assertEqual(steps.scope(self.env(run), self.repo), "1 files declared")

    def at(self, run: runlog.Run, step: str, result: str, cause: str = "") -> None:
        """A step of the run ends `result`, with the work committed as it stands (the head a later approval reads)."""
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", step, "--allow-empty", cwd=self.repo)
        row = runlog.begin(run.id, step)
        runlog.output_begin(run.id, row.seq, step, row.attempt, "")
        runlog.output_end(run.id, row.seq, head=git("rev-parse", "HEAD", cwd=self.repo))
        runlog.end(run.id, result, cause=cause)

    def test_widened_names_the_rules_files_the_build_added_to_the_approved_scope(self):
        key = self.tracker.create(Draft(title="Cases")).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        self.design(key, ("app.py", ".factory/tasks.toml"))
        self.at(run, "design", "ok")
        self.at(run, "approve", "approved")
        env = self.env(run) | {"FACTORY_OUT": str(self.base / "out")}
        said = steps.widened(env, self.repo)
        self.assertNotIn("outcome", json.loads(Path(env["FACTORY_RESULT"]).read_text()))  # nothing new: it goes on
        self.assertIn("within the approved scope", said)
        # the build found it needs the project's settings, and a plain file: only the rule needs a person's yes
        self.design(key, ("app.py", ".factory/tasks.toml", ".factory.toml", "lib.py"))
        self.at(run, "build", "ok")
        said = steps.widened(env, self.repo)
        self.assertEqual(json.loads(Path(env["FACTORY_RESULT"]).read_text()),
                         {"summary": said, "outcome": "widened"})
        self.assertIn("`.factory.toml`", said)
        self.assertNotIn("lib.py", said)
        self.assertNotIn("tasks.toml", said)  # approved already
        self.at(run, "scope", "ok", cause="widened")
        self.at(run, "approve", "approved")  # the person approved the wider scope
        self.assertIn("within the approved scope", steps.widened(env, self.repo))
        self.assertNotIn("outcome", json.loads(Path(env["FACTORY_RESULT"]).read_text()))

    def test_approved_puts_the_persons_answer_on_the_designs_status_line(self):
        key = self.tracker.create(Draft(title="Seven")).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        with self.assertRaisesRegex(steps.StepError, "has no design file"):
            steps.approved({**self.env(run), "FACTORY_IN_DESIGN_DECISION": "approved"}, self.repo)
        self.design(key, status="awaiting review")  # a status from before the approval
        path = next((self.repo / "docs/designs").glob(f"{key}-*/design.md"))
        with self.assertRaisesRegex(steps.StepError, "not approved"):  # the build's input is the person's answer
            steps.approved(self.env(run), self.repo)
        env = {**self.env(run), "FACTORY_IN_DESIGN_DECISION": "approved"}
        self.assertIn("approved", steps.approved(env, self.repo))
        text = path.read_text()
        self.assertTrue(text.startswith(f"# #{key}: x\n\n**Design:** approved\n\n## Description"), text)
        self.assertNotIn("awaiting review", text)
        steps.approved(env, self.repo)
        self.assertEqual(path.read_text(), text)  # a rerun changes nothing
        path.write_text(text.replace("**Design:** approved\n\n", "", 1))  # no status line: one is added under the title
        steps.approved(env, self.repo)
        self.assertTrue(path.read_text().startswith(f"# #{key}: x\n\n**Design:** approved\n\n## Description"))

    def test_a_project_with_nothing_to_look_at_is_not_asked_for_looks(self):
        key = self.tracker.create(Draft(title="Six")).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        self.design(key, ("site/index.html",))  # no `[look] serve`: no look can be taken
        self.assertEqual(steps.scope(self.env(run), self.repo), "1 files declared")

    def test_only_a_landed_change_with_a_healthy_rollout_closes_the_task(self):
        from sfactory.merge import queue, rollouts

        key = self.tracker.create(Draft(title="Ship me", kind="bug")).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        steps.start(self.env(run), self.repo)
        with self.assertRaisesRegex(steps.StepError, "stays open"):
            steps.close(self.env(run), self.repo)  # not in the lane: nothing landed
        entry = queue.queue(self.project, 7, "a" * 40, "ship", by=run.id)
        entry = queue.put(entry, state=queue.LANDED, landed="b" * 40, rollout_state=rollouts.RUNNING)
        with self.assertRaisesRegex(steps.StepError, "stays open"):
            steps.close(self.env(run), self.repo)  # merged, its rollout not healthy yet: merging closes nothing
        self.assertEqual(self.tracker.get(key).status, "in_progress")
        queue.put(entry, rollout_state=rollouts.HEALTHY)
        env = self.env(run)
        self.assertIn("done (#7 landed as bbbbbbbbbb, its rollout healthy)", steps.close(env, self.repo))
        self.assertEqual((self.tracker.get(key).status, TaskStore().get(self.project, key).status), ("done", "done"))
        self.assertEqual(json.loads(Path(env["FACTORY_RESULT"]).read_text())["events"],
                         [{"event": "task.done", "data": {"task": key}}])
        steps.close(self.env(run), self.repo)  # a rerun finds it closed
        self.assertEqual(self.tracker.get(key).status, "done")

    def test_once_its_change_landed_a_tracker_that_fails_to_close_the_task_is_the_worlds_not_the_changes(self):
        # the change is on the default branch: whatever the tracker says, the step runs again (exit 75) and never
        # sends the run back to its build
        from sfactory.merge import queue, rollouts
        from sfactory.causes import TEMPFAIL

        key = self.tracker.create(Draft(title="Ship me", kind="bug")).key
        run = runlog.start(self.project, str(self.repo), "feature-delivery", target="task", subject=key)
        steps.start(self.env(run), self.repo)
        entry = queue.queue(self.project, 7, "a" * 40, "ship", by=run.id)
        queue.put(entry, state=queue.LANDED, landed="b" * 40, rollout_state=rollouts.HEALTHY)
        for failure in (steps.TrackerError("the tracker is down"), Refused("db.json: Expecting value")):
            with mock.patch.object(memory.MemoryTracker, "update", side_effect=failure), \
                    contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertEqual(steps.main("close", self.env(run), self.repo), TEMPFAIL)
            self.assertIn("#7 landed", said.getvalue())
        self.assertEqual(self.tracker.get(key).status, "in_progress")
        self.assertEqual(steps.main("close", self.env(run), self.repo), 0)  # the tracker back: the step runs again
        self.assertEqual(self.tracker.get(key).status, "done")

    def test_a_run_with_no_task_has_nothing_to_close_and_the_pr_only_names_the_task(self):
        run = runlog.start(self.project, str(self.repo), "feature-delivery")
        self.assertEqual(steps.close(self.env(run), self.repo), "the run has no task: nothing to close")
        self.assertNotIn("Closes", self.tracker.reference("1", closing=False))

    def kept(self, run: runlog.Run, step: str, tasks: list[dict] | str) -> dict[str, str]:
        """A step of the run that ended keeping `tasks` in its tasks.json, as the run's record shows it."""
        row = runlog.begin(run.id, step)
        out = outputs.folder(run.id, step, row.attempt)
        out.mkdir(parents=True, exist_ok=True)
        text = tasks if isinstance(tasks, str) else json.dumps({"tasks": tasks})
        (out / steps.KEPT_TASKS).write_text(text)
        runlog.output_begin(run.id, row.seq, step, row.attempt, base="")
        runlog.output_end(run.id, row.seq, kept=[{"name": steps.KEPT_TASKS, "bytes": len(text)}])
        runlog.end(run.id, "ok")
        return self.env(run)

    def test_each_kept_task_is_filed_once_with_its_priority(self):
        # an agent's box cannot write the task store (#484, #519): a step keeps its tasks, and one step outside the box files them
        run = runlog.start(self.project, str(self.repo), "upgrade")
        env = self.kept(run, "upgrade", [{"title": "Upgrade db 15 → 17", "body": "Needs a migration.", "priority": "P1"},
                                         {"title": "Adopt streams from http 3.2", "body": "Replaces our poller."}])
        said = steps.file_tasks(env, self.repo)
        made = json.loads(Path(env["FACTORY_RESULT"]).read_text())["events"]
        self.assertEqual(steps.file_tasks(env, self.repo), "nothing new to file")  # run again (a retry): nothing twice
        tasks = sorted(self.tracker.tasks(), key=lambda t: t.title)
        self.assertEqual([(t.title, t.body, t.priority) for t in tasks],
                         [("Adopt streams from http 3.2", "Replaces our poller.", ""),
                          ("Upgrade db 15 → 17", "Needs a migration.", "P1")])
        self.assertEqual(sorted(e["data"]["task"] for e in made if e["event"] == "task.created"),
                         sorted(t.key for t in tasks))  # one event per task, in the step's one result
        self.assertTrue(all(t.title in said for t in tasks))
        self.assertEqual({TaskStore().get(self.project, t.key).title for t in tasks}, {t.title for t in tasks})

    def test_every_step_of_the_run_that_kept_tasks_is_filed_and_a_later_round_keeps_its_task_current(self):
        run = runlog.start(self.project, str(self.repo), "quality-fix")
        self.kept(run, "gate", [{"title": "The bar: name the signal", "body": "Said twice."}])
        env = self.kept(run, "bar", [{"title": "Left by the review", "body": "- one"}])
        steps.file_tasks(env, self.repo)
        self.assertEqual(sorted(t.title for t in self.tracker.tasks()), ["Left by the review", "The bar: name the signal"])
        env = self.kept(run, "bar", [{"title": "Left by the review", "body": "- one\n- two"}])  # the bar's next round
        steps.file_tasks(env, self.repo)
        left = [t for t in self.tracker.tasks() if t.title == "Left by the review"]
        self.assertEqual([t.body for t in left], ["- one\n- two"])  # the same task holds what is left now

    def test_a_task_open_under_its_title_is_not_filed_again_and_takes_the_higher_priority(self):
        key = self.tracker.create(Draft(title="The bar: name the signal", priority="P2")).key
        run = runlog.start(self.project, str(self.repo), "quality-fix")
        env = self.kept(run, "gate", [{"title": "the bar: Name the signal", "body": "Again.", "priority": "P1"}])
        steps.file_tasks(env, self.repo)
        self.assertEqual([(t.key, t.priority) for t in self.tracker.tasks()], [(key, "P1")])  # given twice: raised
        env = self.kept(run, "gate", [{"title": "The bar: name the signal", "body": "Again.", "priority": "P3"}])
        self.assertEqual(steps.file_tasks(env, self.repo), "nothing new to file")
        self.assertEqual(self.tracker.get(key).priority, "P1")  # never lowered

    def test_a_run_that_ends_before_its_filer_still_files_what_it_kept_once(self):
        # the one end path (flow.close): a person's stop, a failure, any end files what the run kept and did not file
        run = runlog.start(self.project, str(self.repo), "upgrade")
        self.kept(run, "upgrade", [{"title": "Upgrade db 15 → 17", "body": "Needs a migration."}])
        with flow.at_ref(self.repo, "origin/main") as project:
            ended = flow.close(project, run.id, "stopped")
            self.assertTrue(flow.close(project, run.id, "failed", cause=runlog.ENGINE)["already"])  # ends once
        self.assertEqual([t.title for t in self.tracker.tasks()], ["Upgrade db 15 → 17"])
        self.assertEqual([e["event"] for e in ended["events"]], ["task.created"])  # for its executor to send
        self.assertEqual(runlog.get(run.id).result, "stopped")

    def test_a_filing_that_fails_at_the_end_is_said_and_the_run_still_ends(self):
        run = runlog.start(self.project, str(self.repo), "upgrade")
        self.kept(run, "upgrade", [{"title": "Upgrade db", "body": "x"}])
        with mock.patch.object(memory.MemoryTracker, "create", side_effect=steps.TrackerError("the tracker is down")), \
                flow.at_ref(self.repo, "origin/main") as project:
            flow.close(project, run.id, "stopped")
        ended = runlog.get(run.id)
        self.assertEqual(ended.result, "stopped")
        self.assertRegex(ended.says, "could not be filed .*the tracker is down.*kept in .*tasks.json")

    def test_a_leftover_of_a_leftover_is_named_after_the_work_it_came_from(self):
        # #579 was titled "Left by the review of Left by the review of ...": the title comes from the first subject,
        # found through the run that filed each leftover (its marker), and names the task it was left by
        made = self.tracker.create(Draft(title="Export to CSV", kind="feature"))
        TaskStore().apply(self.project, self.tracker.where(), [made])
        key = made.key
        first = runlog.start(self.project, str(self.repo), "upgrade", target="task", subject=key)
        cfg = config.load(self.repo)
        title = steps.left_title(cfg, first)
        self.assertEqual(title, f"Left by the review of Export to CSV (#{key})")
        steps.file_tasks(self.kept(first, "upgrade", [{"title": title, "body": "- one"}]), self.repo)
        left = next(t for t in self.tracker.tasks() if t.title == title)
        TaskStore().apply(self.project, self.tracker.where(), [left])
        second = runlog.start(self.project, str(self.repo), "upgrade", target="task", subject=left.key)
        self.assertEqual(steps.left_title(cfg, second), f"Left by the review of Export to CSV (#{left.key})")

    def test_nothing_kept_files_nothing(self):
        run = runlog.start(self.project, str(self.repo), "efficiency")
        self.assertEqual(steps.file_tasks(self.env(run), self.repo), "nothing to file")  # no step kept any
        self.assertEqual(steps.file_tasks(self.kept(run, "efficiency", []), self.repo), "nothing to file")
        self.assertEqual(self.tracker.tasks(), [])

    def test_kept_tasks_not_of_the_shape_fail_the_step_naming_the_file(self):
        run = runlog.start(self.project, str(self.repo), "upgrade")
        for text, said in (("## Upgrade db\nx\n", "not JSON"), (json.dumps({"tasks": [{"body": "x"}]}), "title"),
                           (json.dumps({"tasks": [{"title": "x", "priority": "urgent"}]}), "priority")):
            with self.subTest(text=text), self.assertRaisesRegex(steps.StepError, f"tasks.json.*{said}"):
                steps.file_tasks(self.kept(run, "upgrade", text), self.repo)
        self.assertEqual(self.tracker.tasks(), [])

    def test_kept_tasks_that_cannot_be_filed_fail_the_step_and_say_where_they_are_kept(self):
        run = runlog.start(self.project, str(self.repo), "upgrade")
        env = self.kept(run, "upgrade", [{"title": "Upgrade db", "body": "x"}])
        with mock.patch.object(memory.MemoryTracker, "create", side_effect=steps.TrackerError("the tracker is down")):
            with self.assertRaisesRegex(steps.StepError, "could not be filed .*the tracker is down.*kept in .*tasks.json"):
                steps.file_tasks(env, self.repo)

    def test_a_failure_after_some_kept_tasks_are_filed_still_records_those(self):
        run = runlog.start(self.project, str(self.repo), "upgrade")
        env = self.kept(run, "upgrade", [{"title": "Upgrade db", "body": "x"}, {"title": "Upgrade cache", "body": "y"}])
        create = memory.MemoryTracker.create
        calls = []

        def second_fails(tracker, draft):
            calls.append(draft.title)
            if len(calls) == 2:
                raise steps.TrackerError("the tracker is down")
            return create(tracker, draft)

        with mock.patch.object(memory.MemoryTracker, "create", second_fails):
            with self.assertRaisesRegex(steps.StepError, "could not be filed .*kept in .*tasks.json"):
                steps.file_tasks(env, self.repo)
        [filed] = self.tracker.tasks()
        self.assertEqual(filed.title, "Upgrade db")
        self.assertEqual(TaskStore().get(self.project, filed.key).title, "Upgrade db")  # the projection shows it
        events = json.loads(Path(env["FACTORY_RESULT"]).read_text())["events"]
        self.assertEqual([e["data"]["task"] for e in events if e["event"] == "task.created"], [filed.key])

    def test_every_shipped_flow_files_what_a_step_kept_before_a_person_is_asked(self):
        # one path: a step keeps its tasks typed (tasks.json) and a filing step after it files them, before any person
        # is asked (an answer may end the run). Not always the very next step: the delivery flows file with the other
        # no-code steps before the merge question rather than between the bar and Open the PR.
        flows = {f"starter {name}": json.loads(path.read_text()).get("steps", []) for name, path in sdlc.starters().items()}
        project = sdlc.load(config.load(ROOT))
        flows.update({name: flow.plan(project, name) for name in project.processes})
        keeping = set()
        for name, plan in flows.items():
            if any(e.get("block") == "factory:review-code" for e in plan) and not name.startswith("starter "):
                self.assertIn(steps.KEPT_TASKS, next(e for e in plan if e["block"] == "factory:review-bar")["makes"])
            for step in (e for e in plan if steps.KEPT_TASKS in (e.get("makes") or [])):
                keeping.add(name)
                with self.subTest(flow=name, step=step["id"]):
                    after = plan[plan.index(step) + 1:]
                    filer = next(i for i, e in enumerate(after) if e.get("block") == "factory:task-file")
                    asked = [e["id"] for e in after[:filer] if project.blocks[e["block"]].kind == "human"]
                    self.assertEqual(asked, [])
                    self.assertFalse(after[filer].get("inputs"))  # it reads what the run kept: nothing to wire
        self.assertLessEqual({"starter upgrade", "starter efficiency", "feature-delivery", "quick-change"}, keeping)

    def test_no_skill_an_unattended_step_runs_writes_the_task_store_itself(self):
        # filing has one path: the agent keeps tasks.json. A line naming `factory task new|change` says not to, except
        # design-task's split into sub-tasks, which runs with a person there and says never in an unattended run.
        for path in sorted((ROOT / "plugins" / "factory" / "skills").rglob("*.md")):
            if "design-task" in path.parts:
                continue
            for line in path.read_text().splitlines():
                if re.search(r"factory task (new|change)\b", line):
                    with self.subTest(file=str(path.relative_to(ROOT)), line=line[:80]):
                        self.assertRegex(line, r"\b(Do not|never)\b")

    def test_change_leaves_blank_fields_and_clears_a_dash(self):
        key = self.tracker.create(Draft(title="x", bucket="Now", priority="P2")).key
        run = runlog.start(self.project, str(self.repo), "task-apply", target="task", subject=key)
        steps.apply(self.env(run, action="task.update", title="", bucket="-", priority="P0"), self.repo)
        got = self.tracker.get(key)
        self.assertEqual((got.title, got.bucket, got.priority), ("x", "", "P0"))

    def test_approve_moves_the_task_once_and_unapprove_moves_it_back(self):
        key = self.tracker.create(Draft(title="Wanted")).key
        TaskStore().apply(self.project, "Mem", [self.tracker.get(key)])

        def said(action: str) -> list[str]:
            run = runlog.start(self.project, str(self.repo), "task-apply", target="task", subject=key)
            env = self.env(run, action=action)
            steps.apply(env, self.repo)
            runlog.finish(run.id, "ok")  # one run on a task at a time
            return [x["event"] for x in json.loads(Path(env["FACTORY_RESULT"]).read_text())["events"]]

        self.assertEqual(said("task.approve"), ["task.approved"])
        self.assertEqual((self.tracker.get(key).status, TaskStore().get(self.project, key).status), ("approved",) * 2)
        before, writes = self.tracker.get(key), len(memory.board("shop").log)
        self.assertEqual(said("task.approve"), [])  # a rerun of the step: the move is made
        self.assertEqual((self.tracker.get(key), len(memory.board("shop").log)), (before, writes))
        self.assertEqual(said("task.unapprove"), ["task.changed"])
        self.assertEqual((self.tracker.get(key).status, TaskStore().get(self.project, key).status), ("open",) * 2)

    def test_approve_asks_the_tracker_not_the_copy_and_refuses_another_stage(self):
        key = self.tracker.create(Draft(title="Over")).key
        TaskStore().apply(self.project, "Mem", [self.tracker.get(key)])  # the copy says open
        done = self.tracker.update(key, Change({"status": "done"}))
        run = runlog.start(self.project, str(self.repo), "task-apply", target="task", subject=key)
        with self.assertRaisesRegex(steps.StepError, f"^{key} is done, not open$"):
            steps.apply(self.env(run, action="task.approve"), self.repo)
        self.assertEqual(self.tracker.get(key), done)

    def test_a_stage_the_project_has_not_named_is_refused_before_anything_runs(self):
        open_task = targets.Subject(id="FO-1", title="x", value="", fields={"status": "open"})

        def refused(tracker: str, action: str = "task.approve") -> str:
            (self.repo / ".factory/tasks.toml").write_text(tracker)
            return targets.TASK.refuses(config.load(self.repo), action, open_task)

        jira = '[tracker]\nkind = "jira"\nurl = "https://x.atlassian.net"\nproject = "FO"\n'
        self.assertIn("set it in Tasks settings", refused(jira))
        self.assertIn("Jira status for Approved", refused(jira))
        self.assertEqual(refused(jira, "task.drop"), "")
        self.assertEqual(refused(jira + '[tracker.map]\napproved = "status:Ready"\n'), "")
        self.assertEqual(refused('[tracker]\nkind = "github"\nrepo = "o/r"\n'), "")

    def test_the_drafting_step_lists_the_images_that_are_there_and_reads_bad_input_as_none(self):
        here = self.base / "1.png"
        here.write_bytes(b"\x89PNG\r\n\x1a\n")
        good = {"name": "shot.png", "path": str(here)}
        for kept, listed in ((json.dumps([good]), ([("shot.png", str(here))], [])),
                             ("", ([], [])), ("not json", ([], [])), ("{}", ([], [])), ('"text"', ([], [])),
                             ("[1, \"a\", null]", ([], [])),
                             (json.dumps([{"name": "x"}]), ([], [])),  # no path
                             (json.dumps([{"path": str(here)}]), ([], [])),  # no name
                             (json.dumps([good, {"name": "gone.png", "path": str(self.base / "gone.png")}]),
                              ([("shot.png", str(here))], ["gone.png"])),  # file gone: said, not dropped
                             (json.dumps([{"name": "n", "path": 7}]), ([], []))):
            self.assertEqual(steps._images(kept), listed, kept)

    def test_the_cli_sends_each_image_file_with_a_task_from_your_words(self):
        from sfactory.tasks import cli as tasks_cli
        cfg = config.load(self.repo)
        with mock.patch.object(tasks_cli, "_engine", return_value=0) as engine:
            self.assertEqual(tasks_cli.main(["new", "--ask", "like this", "--image", "a.png", "--image", "b.jpg"], cfg), 0)
        argv = engine.call_args.args[0]
        self.assertEqual([argv[i + 1] for i, w in enumerate(argv) if w == "--image"], ["a.png", "b.jpg"])
        self.assertIn("task.capture", argv)

    def test_the_cli_shows_the_board_a_task_and_checks_the_settings(self):
        from sfactory.tasks import cli as tasks_cli
        run = runlog.start(self.project, str(self.repo), "task-apply")
        steps.apply(self.env(run, action="task.create", title="Feeds", kind="feature", bucket="M1"), self.repo)
        key = runlog.get(run.id).subject
        runlog.finish(run.id, "ok")  # while it runs, the card sits in its stage
        cfg = config.load(self.repo)

        def said(*argv: str) -> tuple[int, str]:
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = tasks_cli.main(list(argv), cfg)
            return code, out.getvalue()

        code, text = said("board", "--json")
        data = json.loads(text)
        self.assertEqual((code, [t["key"] for t in data["tasks"]], data["tasks"][0]["column"]), (0, [key], "open"))
        code, text = said("board", "--view", "plan")
        self.assertEqual(code, 0)
        self.assertIn("M1", text)
        code, text = said("show", key)
        self.assertEqual(code, 0, text)
        self.assertIn("Feeds", text)
        # a comment is part of the ask: the step that reads the task (`factory task show`) reads its words
        self.tracker.outside_comment(key, "ana", "Also cover the empty board.\nIt counts as done only then.")
        TaskStore().apply(self.project, "Mem", [self.tracker.get(key)])
        code, text = said("show", key)
        self.assertIn("Also cover the empty board.", text)
        self.assertIn("It counts as done only then.", text)
        self.assertIn("ana", text)
        code, text = said("show", key, "--json")
        self.assertEqual([(c["author"], c["body"]) for c in json.loads(text)["comments"]],
                         [("ana", "Also cover the empty board.\nIt counts as done only then.")])
        self.assertEqual(said("show", "nope")[0], 1)
        code, text = said("check")
        self.assertEqual(code, 0, text)

    def test_the_move_job_checks_then_moves_and_a_rerun_skips(self):
        source = self.base / "move.json"
        source.write_text(json.dumps({"tasks": [{"marker": "F-1", "title": "One", "kind": "feature"},
                                                {"marker": "F-2", "title": "Two", "blocked_by": ["F-1"]}]}))
        run = runlog.start(self.project, str(self.repo), "move-tasks")
        env = self.env(run, **{"from": str(source)}) | {"FACTORY_OUT": str(self.base / "out")}
        self.assertEqual(steps.move_check(env, self.repo).split(",")[0], "would make 2")
        self.assertEqual(self.tracker.tasks(), [])
        with mock.patch.object(migrate.time, "sleep") as slept:
            self.assertTrue(steps.move(env, self.repo).startswith("made 2, linked 1"))
            self.assertIn("skipped 2", steps.move(env, self.repo))
        self.assertEqual({c.args[0] for c in slept.call_args_list}, {self.tracker.pace})  # the tracker's own pace
        by = {t.marker: t for t in TaskStore().tasks(self.project)}
        self.assertEqual(by["F-2"].blocked_by, (by["F-1"].key,))
        self.assertIn("F-1", (self.base / "out" / "moved.txt").read_text())

    def test_outside_a_run_it_refuses(self):
        out = io.StringIO()
        with contextlib.redirect_stderr(out):
            self.assertEqual(steps.main("apply", env={}, cwd=self.repo), 1)
        self.assertIn("inside a flow run", out.getvalue())


class Migrate(unittest.TestCase):
    def setUp(self):
        memory.BOARDS.clear()
        self.tracker = open_tracker(SETTINGS, Path("."))

    def test_tasks_come_in_then_their_links_and_a_rerun_skips_them(self):
        entries = [{"marker": "F-1", "title": "Parent", "kind": "feature", "bucket": "M1"},
                   {"marker": "F-2", "title": "Child", "parent": "F-1", "blocked_by": ["F-3"], "status": "in_progress"},
                   {"marker": "F-3", "title": "Decided", "kind": "bug", "status": "done"}]
        said: list[str] = []
        done = migrate.run(self.tracker, entries, say=said.append)
        self.assertEqual(done, {"made": 3, "skipped": 0, "linked": 1})
        by = {t.marker: t for t in self.tracker.tasks()}
        self.assertEqual((by["F-2"].parent, by["F-2"].blocked_by, by["F-3"].status),
                         (by["F-1"].key, (by["F-3"].key,), "done"))
        self.assertEqual(migrate.run(self.tracker, entries, say=said.append)["skipped"], 3)

    def test_a_file_with_a_dangling_link_is_refused(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"tasks": [{"marker": "A", "title": "a", "parent": "B"}]}, f)
        self.addCleanup(os.unlink, f.name)
        with self.assertRaises(ValueError) as e:
            migrate.read(Path(f.name))
        self.assertIn("no task B", str(e.exception))


class SdlcParts(unittest.TestCase):
    def test_the_catalogs_actions_and_their_default_flows_are_every_projects(self):
        project = sdlc.load(config.load(ROOT))
        self.assertLessEqual({"environment.incident", "environment.run", "flow.attach", "flow.configure", "flow.detach",
                              "project.doctor", "settings.change", "task.approve", "task.capture", "task.create",
                              "task.drop", "task.move", "task.start", "task.unapprove", "task.update"},
                             set(project.catalog.actions))
        self.assertEqual({project.catalog.actions[a]["flow"] for a in ("task.approve", "task.unapprove")}, {"task-apply"})
        self.assertIn("task.approved", project.catalog.events)
        self.assertLessEqual({"dispatch", "feature-delivery", "quality-fix", "design-to-main", "task-apply", "move-tasks", "incident",
                              "flow-apply", "settings-change"}, project.factory_flows)
        self.assertEqual(sdlc.check(config.load(ROOT)).errors, [])

    def test_task_flows_are_light_and_spend_nothing(self):
        project = sdlc.load(config.load(ROOT))
        for pid in ("task-apply", "move-tasks", "settings-change"):
            self.assertFalse(flow.needs_checkout(project, pid), pid)
            self.assertFalse(flow.has_agents(project, pid), pid)

    def test_a_malformed_action_and_an_unknown_department_are_named(self):
        self.assertTrue(sdlc.action_problems({"name": "x", "does": "y", "on": "nowhere", "flow": "f",
                                              "inputs": [{"name": "k", "label": "K", "type": "choice"}]}))
        project = sdlc.load(config.load(ROOT))
        found = sdlc.process_problems({**project.processes["task-apply"], "department": "nope"}, project,
                                      set(project.catalog.events))
        self.assertTrue(any("department" in p for p in found))

    def test_a_steps_events_are_read_from_its_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "step-1"
            outputs.result_path(out).write_text(json.dumps({"summary": "s", "events": [
                {"event": "task.done", "data": {"task": "4"}}, {"event": "Bad Name"}]}))
            self.assertEqual(outputs.read_events(out), [{"event": "task.done", "data": {"task": "4"}}])


if __name__ == "__main__":
    unittest.main()
