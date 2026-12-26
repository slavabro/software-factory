"""The tracker port's conformance suite (docs/designs/backlog.md, section 4): one contract, run against every adapter
the factory ships. An adapter that passes it plugs in; a new one adds a class here, against a stand-in of its
tracker (tests/tracker_standins.py)."""

from __future__ import annotations

import dataclasses
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(ROOT / "tests"))

from sfactory import runner  # noqa: E402
from sfactory.tasks import port  # noqa: E402
from sfactory.tasks.model import Change, Draft  # noqa: E402
from sfactory.tasks.port import NotFound, Refused, TrackerError  # noqa: E402
from sfactory.tasks.providers import jira as jira_provider  # noqa: E402
from sfactory.tasks.providers import memory  # noqa: E402
from sfactory.tasks.providers.github import GitHubTracker  # noqa: E402
from sfactory.tasks.settings import Kind, TaskSettings  # noqa: E402
from tracker_standins import COMMANDS_SCRIPT, FakeGitHub, FakeJira, serve_jira  # noqa: E402

KINDS = (Kind("feature", "engineering"), Kind("bug", "quality"))


def settings(kind: str, **tracker: object) -> TaskSettings:
    return TaskSettings(path="tasks.toml", tracker_kind=kind, tracker=tracker, kinds=KINDS, order=("Now", "M1"))


class Contract:
    """What every adapter must do. A subclass gives `make()` and `setUp` state."""

    def make(self) -> port.Tracker:
        raise NotImplementedError

    def test_declares_known_capabilities_and_its_settings_hold(self):
        t = self.make()
        self.assertLessEqual(set(t.can), set(port.CAPABILITIES))
        self.assertIn("create", t.can)
        self.assertEqual(t.check(), [])
        self.assertTrue(t.where())
        self.assertGreaterEqual(t.pace, 0)  # seconds between a move's writes: the tracker's own, never the caller's

    def test_a_created_task_reads_back_with_every_field(self):
        t = self.make()
        made = t.create(Draft(title="Feeds", body="Keep the board current.", kind="feature", bucket="M1",
                              priority="P1", size="M", marker="F-81"))
        self.assertTrue(made.key)
        got = t.get(made.key)
        for name in ("title", "body", "kind", "bucket", "priority", "size", "status", "marker"):
            self.assertEqual(getattr(got, name), getattr(made, name), name)
        self.assertEqual((got.title, got.body, got.kind, got.bucket, got.priority, got.size, got.status, got.marker),
                         ("Feeds", "Keep the board current.", "feature", "M1", "P1", "M", "open", "F-81"))
        self.assertTrue(got.url and got.created and got.updated)
        self.assertEqual(got.closed, "")

    def test_fields_change_and_a_bucket_clears(self):
        t = self.make()
        key = t.create(Draft(title="Old", kind="bug", bucket="Now", priority="P2")).key
        t.update(key, Change({"title": "New", "kind": "feature", "priority": "P0", "size": "S"}))
        got = t.get(key)
        self.assertEqual((got.title, got.kind, got.priority, got.size, got.bucket), ("New", "feature", "P0", "S", "Now"))
        t.update(key, Change({"bucket": "", "priority": ""}))
        got = t.get(key)
        self.assertEqual((got.bucket, got.priority, got.kind), ("", "", "feature"))

    def test_status_moves_through_every_one_and_back(self):
        t = self.make()
        key = t.create(Draft(title="Move me", kind="feature")).key
        self.assertEqual(t.update(key, Change({"status": "in_progress"})).status, "in_progress")
        done = t.update(key, Change({"status": "done"}))
        self.assertEqual((done.status, bool(done.closed)), ("done", True))
        self.assertEqual(t.update(key, Change({"status": "open"})).closed, "")
        self.assertEqual(t.update(key, Change({"status": "dropped"})).status, "dropped")
        self.assertEqual(t.get(key).status, "dropped")

    def test_approved_is_a_stage_a_task_enters_keeps_and_leaves(self):
        t = self.make()
        key = t.create(Draft(title="Approve me", kind="feature")).key
        _, cursor = t.changes("")
        approved = t.update(key, Change({"status": "approved"}))
        self.assertEqual((approved.status, approved.closed), ("approved", ""))
        self.assertEqual((t.get(key).status, t.get(key).closed), ("approved", ""))
        later, _ = t.changes(cursor)
        self.assertEqual([x.status for x in later if x.key == key], ["approved"])
        self.assertEqual(t.update(key, Change({"title": "Approved still"})).status, "approved")  # a field, not the stage
        for leaves in ("open", "in_progress", "dropped"):
            with self.subTest(leaves):
                t.update(key, Change({"status": "open"}))
                self.assertEqual(t.update(key, Change({"status": "approved"})).status, "approved")
                t.update(key, Change({"status": leaves}))
                self.assertEqual(t.get(key).status, leaves)

    def test_every_task_is_listed_open_or_closed(self):
        t = self.make()
        a = t.create(Draft(title="A")).key
        b = t.create(Draft(title="B", status="done")).key
        c = t.create(Draft(title="C")).key
        self.assertEqual({x.key: x.status for x in t.tasks() if x.key in (a, b, c)},
                         {a: "open", b: "done", c: "open"})

    def test_changes_from_nothing_and_from_a_cursor(self):
        t = self.make()
        a = t.create(Draft(title="A")).key
        b = t.create(Draft(title="B")).key
        first, cursor = t.changes("")
        self.assertLessEqual({a, b}, {x.key for x in first})
        t.update(b, Change({"title": "B2"}))
        later, cursor2 = t.changes(cursor)
        self.assertIn(b, {x.key for x in later})
        self.assertEqual(next(x for x in later if x.key == b).title, "B2")
        self.assertNotEqual(cursor2, "")

    def test_parent_and_blocked_by_are_kept_and_removed(self):
        t = self.make()
        if not {"parent", "blocked_by"} <= t.can:
            self.skipTest("links not supported")
        parent = t.create(Draft(title="Parent")).key
        blocker = t.create(Draft(title="Blocker")).key
        child = t.create(Draft(title="Child", parent=parent, blocked_by=(blocker,))).key
        got = t.get(child)
        self.assertEqual((got.parent, got.blocked_by), (parent, (blocker,)))
        t.update(child, Change({"parent": "", "blocked_by": ()}))
        got = t.get(child)
        self.assertEqual((got.parent, got.blocked_by), ("", ()))
        with self.assertRaises(Refused):
            t.update(child, Change({"blocked_by": (child,)}))

    def test_bad_values_are_refused_and_a_missing_task_is_not_found(self):
        t = self.make()
        with self.assertRaises(Refused):
            t.create(Draft(title="x", priority="P9"))
        with self.assertRaises(Refused):
            t.create(Draft(title="x", kind="unknown"))
        with self.assertRaises(Refused):
            t.create(Draft(title=" "))
        key = t.create(Draft(title="x")).key
        with self.assertRaises(Refused):
            t.update(key, Change({"key": "9"}))
        with self.assertRaises(NotFound):
            t.get("424242")

    def test_setup_is_idempotent_and_the_plan_has_its_buckets(self):
        t = self.make()
        if "setup" in t.can:
            t.setup()
            self.assertEqual(t.setup(), [])
            self.assertLessEqual({"Now", "M1"}, {b.name for b in t.buckets()})

    def comment(self, key: str, author: str, body: str) -> None:
        """Someone comments on the task in the tracker itself (each stand-in's own way)."""
        raise NotImplementedError

    def test_its_comments_read_back_with_their_text_author_and_time_every_one(self):
        t = self.make()
        key = t.create(Draft(title="Cases", body="Add the eval cases.")).key
        _, cursor = t.changes("")
        said = [f"Also cover case {n}.\nIt is part of the ask." for n in range(3)]  # more than a stand-in's page
        for text in said:
            self.comment(key, "ana", text)
        got = t.get(key)
        self.assertEqual([c["body"] for c in got.comments], said)
        self.assertEqual([c["author"] for c in got.comments], ["ana"] * 3)
        self.assertTrue(all(c["at"] for c in got.comments))
        self.assertEqual(got.body, "Add the eval cases.")
        later, _ = t.changes(cursor)  # a comment is a change: the next read carries it
        self.assertEqual([c["body"] for c in next(x for x in later if x.key == key).comments], said)
        self.assertEqual([c["body"] for c in next(x for x in t.tasks() if x.key == key).comments], said)

    def test_a_pr_names_the_task_by_its_key(self):
        t = self.make()
        key = t.create(Draft(title="x")).key
        self.assertIn(key, t.reference(key, closing=True))


class MemoryTracker(Contract, unittest.TestCase):
    def setUp(self):
        memory.BOARDS.clear()

    def make(self):
        return port.open_tracker(settings("memory", board=self.id()), Path("."))

    def comment(self, key, author, body):
        self.make().outside_comment(key, author, body)


class GitHubIssues(Contract, unittest.TestCase):
    def setUp(self):
        self.fake = FakeGitHub()

    def make(self):
        return GitHubTracker(settings("github", repo="o/r"), Path("."), (self.fake.rest, self.fake.graphql))

    def comment(self, key, author, body):
        self.fake.comment(int(key), author, body)

    def test_status_is_native_state_and_a_label(self):
        t = self.make()
        key = t.create(Draft(title="x", kind="feature", status="in_progress")).key
        issue = self.fake.issues[int(key)]
        self.assertEqual((issue["state"], sorted(issue["labels"])), ("OPEN", ["kind:feature", "status:in-progress"]))
        t.update(key, Change({"status": "dropped"}))
        self.assertEqual((issue["state"], issue["stateReason"], issue["labels"]), ("CLOSED", "NOT_PLANNED", ["kind:feature"]))
        self.assertEqual(t.reference(key, closing=True), f"Closes #{key}")

    def test_approved_is_a_label_beside_the_others(self):
        t = self.make()
        key = t.create(Draft(title="x", kind="bug")).key
        labels = self.fake.issues[int(key)]["labels"]
        labels += ["good first issue", "status:approved"]  # added by hand, on GitHub
        got = t.get(key)
        self.assertEqual((got.status, got.extra["labels"]), ("approved", ["good first issue"]))
        t.update(key, Change({"status": "open"}))
        self.assertEqual(sorted(self.fake.issues[int(key)]["labels"]), ["good first issue", "kind:bug"])
        t.update(key, Change({"status": "approved"}))
        self.assertEqual(sorted(self.fake.issues[int(key)]["labels"]), ["good first issue", "kind:bug", "status:approved"])
        self.fake.issues[int(key)]["labels"].append("status:in-progress")  # both: work has started
        got = t.get(key)
        self.assertEqual((got.status, got.extra["labels"]), ("in_progress", ["good first issue"]))
        t.setup()
        self.assertIn("status:approved", self.fake.labels)

    def test_every_list_of_an_issue_and_of_the_repo_is_read_whole(self):
        t = self.make()
        key = t.create(Draft(title="x", kind="bug")).key
        issue = self.fake.issues[int(key)]
        issue["labels"] += [f"area:{n}" for n in range(5)]
        issue["assignees"] = [f"dev{n}" for n in range(3)]
        issue["prs"] = [{"number": n, "url": f"u{n}", "state": "MERGED", "title": f"t{n}"} for n in range(3)]
        got = t.get(key)
        self.assertEqual(got.extra["labels"], [f"area:{n}" for n in range(5)])
        self.assertEqual((got.extra["assignees"], [p["number"] for p in got.prs]), ([f"dev{n}" for n in range(3)],
                                                                                    [0, 1, 2]))
        for n in range(150):  # more labels than GitHub's first page: none of the wanted ones is made twice
            self.fake.labels[f"other {n}"] = {"name": f"other {n}"}
        t.setup()
        made = len([c for c in self.fake.calls if c == ("POST", "repos/o/r/labels")])
        t.setup()
        self.assertEqual(len([c for c in self.fake.calls if c == ("POST", "repos/o/r/labels")]), made)

    def test_labels_it_does_not_map_are_kept_and_shown(self):
        t = self.make()
        key = t.create(Draft(title="x", kind="bug")).key
        self.fake.issues[int(key)]["labels"].append("good first issue")
        t.update(key, Change({"kind": "feature"}))
        self.assertEqual(sorted(self.fake.issues[int(key)]["labels"]), ["good first issue", "kind:feature"])
        self.assertEqual(t.get(key).extra["labels"], ["good first issue"])

    def test_a_mapping_outside_its_vocabulary_is_named(self):
        bad = TaskSettings(path="t", tracker_kind="github", tracker={"repo": "o/r"}, map={"bucket": "label:b:", "x": "y"})
        problems = GitHubTracker(bad, Path("."), (self.fake.rest, self.fake.graphql)).check()
        self.assertEqual(len(problems), 2)


class Jira(Contract, unittest.TestCase):
    def setUp(self):
        self.fake = FakeJira()
        self.server = serve_jira(self.fake)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        os.environ["TEST_JIRA_USER"], os.environ["TEST_JIRA_TOKEN"] = "me@example.com", "secret"

    def make(self, **mapped: str):
        base = settings("jira", url=f"http://127.0.0.1:{self.server.server_port}", project="FO",
                        user_env="TEST_JIRA_USER", token_env="TEST_JIRA_TOKEN")
        return port.open_tracker(dataclasses.replace(base, map=mapped or {"approved": "status:Approved"}), Path("."))

    def comment(self, key, author, body):
        self.fake.comment(key, author, body)

    def test_approved_is_the_status_the_project_names(self):
        t = self.make()
        key = t.create(Draft(title="x")).key
        t.update(key, Change({"status": "approved"}))
        self.assertEqual(self.fake.issues[key]["status"], "Approved")
        t.update(key, Change({"status": "open"}))
        self.assertEqual(self.fake.issues[key]["status"], "To Do")  # never Approved, though it is listed first

    def test_a_status_the_workflow_lacks_is_refused_naming_the_setting(self):
        t = self.make(approved="status:Ready")
        key = t.create(Draft(title="x")).key
        with self.assertRaisesRegex(Refused, r"\[tracker\.map\] approved"):
            t.update(key, Change({"status": "approved"}))
        [problem] = self.make(approved="label:approved").check()
        self.assertIn("[tracker.map] approved", problem)

    def test_with_no_status_named_nothing_is_approved(self):
        t = self.make(size="label:size:")  # a map that leaves approved out
        key = t.create(Draft(title="x")).key
        self.fake.issues[key]["status"] = "Approved"  # the team's own status: not the factory's approval
        self.assertEqual(t.get(key).status, "open")
        with self.assertRaisesRegex(Refused, r"\[tracker\.map\] approved"):
            t.update(key, Change({"status": "approved"}))
        self.assertEqual(t.check(), [])

    def test_an_approved_status_in_progress_by_its_category_is_still_approved(self):
        self.fake.CATEGORIES = {"To Do": "new", "Approved": "indeterminate", "In Progress": "indeterminate", "Done": "done"}
        t = self.make()
        key = t.create(Draft(title="x")).key
        self.assertEqual(t.update(key, Change({"status": "approved"})).status, "approved")
        self.assertEqual(t.update(key, Change({"status": "in_progress"})).status, "in_progress")
        self.assertEqual(self.fake.issues[key]["status"], "In Progress")

    def test_a_rate_limit_is_waited_out_as_jira_says_never_past_the_liveness_bound(self):
        t = self.make()
        self.fake.busy = ["2", str(10 ** 9)]  # one bad header must not stall a move
        with mock.patch.object(jira_provider.time, "sleep") as slept, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as said:
            key = t.create(Draft(title="x")).key
        self.assertIn(key, self.fake.issues)
        self.assertEqual([c.args[0] for c in slept.call_args_list], [2.0, runner.liveness_bound()])
        self.assertIn("Retry-After", said.getvalue())

    def test_a_rate_limit_with_no_retry_after_is_said_not_guessed(self):
        t = self.make()
        self.fake.busy = ["soon"]
        with mock.patch.object(jira_provider.time, "sleep") as slept, self.assertRaisesRegex(TrackerError, "429"):
            t.create(Draft(title="x"))
        slept.assert_not_called()

    def test_it_paces_no_writes_of_its_own(self):
        self.assertEqual(self.make().pace, 0)  # Jira says when to wait: its 429 and Retry-After

    def tearDown(self):
        os.environ.pop("TEST_JIRA_USER", None)
        os.environ.pop("TEST_JIRA_TOKEN", None)


class Commands(Contract, unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        script = Path(self.tmp.name) / "tracker.py"
        script.write_text(COMMANDS_SCRIPT)
        db = Path(self.tmp.name) / "db.json"
        self.commands = {op: f"{sys.executable} {script} {op} {db}"
                         for op in ("tasks", "get", "create", "update", "changes", "buckets", "setup")}

    def make(self):
        return port.open_tracker(settings("commands", commands=self.commands, can=["parent", "blocked_by"]),
                                 Path(self.tmp.name))

    def comment(self, key, author, body):
        db = Path(self.tmp.name) / "db.json"
        data = json.loads(db.read_text())
        task = data["tasks"][key]
        data["n"] += 1
        task.setdefault("comments", []).append({"author": author, "at": f"2026-01-02T00:00:{data['n']:02d}Z",
                                                "body": body})
        task["updated"] = f"2026-01-02T00:00:{data['n']:02d}Z"
        data["log"].append(key)
        db.write_text(json.dumps(data))

    def test_a_command_that_refuses_a_stage_says_why_in_its_last_line(self):
        key = self.make().create(Draft(title="x")).key
        self.commands["update"] = "echo reading >&2; echo 'no stage approved here' >&2; exit 1"
        with self.assertRaisesRegex(Refused, "no stage approved here$"):
            self.make().update(key, Change({"status": "approved"}))


    def test_a_write_replaces_the_file_whole_so_a_reader_meanwhile_reads_the_one_before(self):
        # two runs' steps write it at once (both told by one lane pass): a write truncating it in place gave the
        # other an empty file to read
        t = self.make()
        key = t.create(Draft(title="x")).key
        db = Path(self.tmp.name) / "db.json"
        with db.open() as before:  # opened as a reader is, before the write
            t.update(key, Change({"status": "done"}))
            self.assertEqual(json.loads(before.read())["tasks"][key]["status"], "open")
        self.assertEqual(json.loads(db.read_text())["tasks"][key]["status"], "done")

if __name__ == "__main__":
    unittest.main()
