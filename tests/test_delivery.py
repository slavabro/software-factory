"""Delivery (D-31 step 4): Open the PR, Publish the release and Add to a file, as functions and as a flow's script
steps; `factory sdlc init` ends a flow with Open the PR; `[land]` is gone. GitHub is a stand-in `gh` that logs its
calls; git pushes go to a local bare origin.
Run: python3 -m unittest discover -s tests"""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import config, delivery, flow, gh, runlog, sdlc  # noqa: E402
from test_flow import git, make_project  # noqa: E402

# A stand-in gh: logs each call; `pr list` answers from $GH_PRS (a JSON file holding a list of answers, the last one
# repeated); `pr view` answers the body last written; `release view` finds a release only when $GH_RELEASE exists.
FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GH_LOG"], "a") as f:
    f.write(json.dumps(args) + "\\n")
if args[:2] == ["pr", "list"]:
    answers = json.load(open(os.environ["GH_PRS"]))
    print(json.dumps(answers.pop(0) if len(answers) > 1 else answers[0]))
    json.dump(answers, open(os.environ["GH_PRS"], "w"))
elif args[:2] in (["pr", "create"], ["pr", "edit"]):
    body = args[args.index("--body-file") + 1]
    open(os.environ["GH_LOG"] + ".body", "w").write(open(body).read())
    if args[1] == "create":
        print("https://github.com/o/shop/pull/12")
elif args[:2] == ["pr", "view"]:
    print(json.dumps({"body": open(os.environ["GH_LOG"] + ".body").read()}))
elif args[:2] == ["release", "view"]:
    if not os.path.exists(os.environ.get("GH_RELEASE", "/nonexistent")):
        sys.exit("release not found")
    print(json.dumps({"url": "https://github.com/o/shop/releases/tag/" + args[2]}))
elif args[:2] == ["release", "create"]:
    print("https://github.com/o/shop/releases/tag/" + args[2])
"""
PROCESS = {
    "name": "Notes", "description": "Write, add, open.", "runs_in": ["session"], "triggers": [{"manual": True}],
    "steps": [
        {"id": "write", "block": "repo:design", "stage": "Write", "makes": ["notes.md"]},
        {"id": "add", "block": "factory:add-to-file",
         "inputs": {"file": {"from": "write", "file": "notes.md"}, "to": {"path": "CHANGELOG.md"}}},
        {"id": "open-pr", "block": "factory:open-pr", "inputs": {"body": "Reviewed by the notes check."}},
        {"id": "release", "block": "factory:publish-release",
         "inputs": {"notes": {"from": "write", "file": "notes.md"}}},
    ],
}


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class ABodyThatFitsTheForge(unittest.TestCase):
    def test_a_short_body_is_the_record_then_the_review_block_unchanged(self):
        self.assertEqual(delivery.fit_body("record\n", "## Review gate\nok"), "record\n\n## Review gate\nok\n")
        self.assertEqual(delivery.fit_body("record\n", ""), "record\n")

    def test_a_record_as_long_as_the_forge_takes_is_kept_whole(self):
        # GitHub's own limit decides, not a margin below it: fit_body counts what it adds itself
        record = "x" * (gh.BODY_CHARS - len("\n\n## Review gate\nok\n"))
        self.assertEqual(delivery.fit_body(record, "## Review gate\nok"), record + "\n\n## Review gate\nok\n")
        self.assertEqual(len(delivery.fit_body(record, "## Review gate\nok")), gh.BODY_CHARS)
        self.assertIn("the Desk's run page has all of it", delivery.fit_body(record + "y", "## Review gate\nok"))


    def test_a_record_too_long_gives_way_and_the_review_block_stays_whole(self):
        record = "".join(f"| step {i} | ok | kept file {i} |\n" for i in range(20_000))
        gate = "## Review gate\n" + "- a finding\n" * 300
        body = delivery.fit_body(record, gate, limit=60_000)
        self.assertLessEqual(len(body), 60_000)
        self.assertIn(gate.strip(), body)  # what a merge bar reads is never the part that is cut
        self.assertIn("the Desk's run page has all of it", body)
        self.assertTrue(body.startswith("| step 0 | ok"))

    def test_the_record_takes_whatever_room_the_review_block_leaves(self):
        """No margin decides: a record that fits beside the review block in any room is kept up to it."""
        note = "\n\n_(the run's record is longer than a pull request body may be: the Desk's run page has all of it)_"
        gate = "## Review gate\n" + "x" * 9_000
        record = "".join(f"line {i}\n" for i in range(1_000))
        body = delivery.fit_body(record, gate, limit=len(gate) + len(note) + 500)
        self.assertTrue(body.startswith("line 0\n"))
        self.assertIn(gate, body)
        self.assertLessEqual(len(body), len(gate) + len(note) + 500)

    def test_a_review_block_that_alone_is_too_long_is_cut_and_says_so(self):
        body = delivery.fit_body("record\n", "## Review gate\n" + "x\n" * 40_000, limit=10_000)
        self.assertLessEqual(len(body), 10_000)
        self.assertTrue(body.startswith("## Review gate"))
        self.assertIn("the review block is longer than a pull request body may be", body)

    def test_a_step_that_kept_a_folders_worth_names_a_glance_and_counts_the_rest(self):
        """The PR body is a view of the run's record: a glance of what a step kept (the one display setting), then
        how many more; the Desk's run page lists every one."""
        run = mock.Mock(id="r", process="p", subject="1", steps=[mock.Mock(seq=1, step="build", attempt=1, result="ok")])
        kept = [{"name": f"base/f{i}"} for i in range(200)]
        with mock.patch.object(delivery.runlog, "outputs", return_value=[{"seq": 1, "summary": "", "files": [], "kept": kept}]), \
                mock.patch.object(delivery.display, "glance", return_value=3):
            body = delivery.record_body(run)
        self.assertIn("kept base/f0, base/f1, base/f2 and 197 more", body)
        self.assertLess(len(body), 1_000)


class OneWriterOfTheBody(unittest.TestCase):
    def test_the_body_names_the_subject_and_what_the_run_left_from_its_record(self):
        run = mock.Mock(id="r", process="p", target="task", subject="7",
                        steps=[mock.Mock(seq=1, step="start", attempt=1, result="ok"),
                               mock.Mock(seq=2, step="file", attempt=1, result="ok")])
        found = [{"seq": 1, "summary": "", "links": [{"label": "Task 7", "url": "https://t/7"}]},
                 {"seq": 2, "summary": "", "links": [{"label": "Task 9", "url": "https://t/9"}]}]
        with mock.patch.object(delivery.runlog, "outputs", return_value=found), \
                mock.patch.object(delivery.targets, "naming", return_value=("#7", "Part of #7")):
            body = delivery.pr_body(mock.Mock(), run, "## Review gate\nok")
        self.assertTrue(body.endswith("## Review gate\nok\n\nPart of #7\nLeft for later: https://t/9\n"), body)
        self.assertNotIn("Left for later: https://t/7", body)  # the run's own subject is named, not left

    def test_only_delivery_writes_a_pull_requests_body(self):
        # One owner renders the body whole from the run's record: no step patches text in it, so two cannot race.
        writers = []
        for path in sorted((ROOT / "plugins" / "factory" / "sfactory").rglob("*.py")):
            text = path.read_text()
            if re.search(r'"pr", "edit"[^\n]*"--body', text) and path.name != "delivery.py":
                writers.append(str(path.relative_to(ROOT)))
        self.assertEqual(writers, [])


class Delivery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        (bin_dir / "gh").write_text(FAKE_GH)
        (bin_dir / "gh").chmod(0o755)
        self.log, self.prs = self.base / "gh.log", self.base / "prs.json"
        self.answer_prs([[]])
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                           "GH_LOG": str(self.log), "GH_PRS": str(self.prs),
                                           "GH_RELEASE": str(self.base / "release-exists"),
                                           "PATH": f"{bin_dir}:{ROOT / 'home/bin'}:{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)
        self.repo = make_project(self.base, {"notes": PROCESS})
        git("checkout", "-qb", "notes-1.2", cwd=self.repo)
        (self.repo / "CHANGELOG.md").write_text("# Changelog\n\nEvery release, newest first.\n\n## 1.1\n\n- Old.\n")
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "changelog", cwd=self.repo)
        self.cfg = config.load(self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    def answer_prs(self, answers):
        self.prs.write_text(json.dumps(answers))

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_a_branchs_pr_is_its_newest_asked_for_as_one_and_publishing_reads_it_the_same_way(self):
        newest = {"number": 9, "url": "https://github.com/o/shop/pull/9", "state": "OPEN", "title": "Again"}
        self.answer_prs([[newest]])
        self.assertEqual(delivery.pr_for(self.repo, "notes-1.2", "gh", "all"), newest)
        made = flow.publish_change(self.cfg, "factory/settings", lambda tree: ([], "t", "b"), "k")
        self.assertEqual((made["url"], made["title"]), (newest["url"], "Again"))  # the open PR, as it is
        lists = [c for c in self.calls() if c[:2] == ["pr", "list"]]
        self.assertEqual(len(lists), 2)
        for asked in lists:  # one lookup of a branch's PR, the newest: GitHub lists the newest first
            self.assertEqual(asked[asked.index("--limit") + 1], "1")

    def test_a_flow_adds_its_notes_opens_its_pr_and_publishes_the_release(self):
        run = runlog.start("shop", str(self.repo), "notes", data={"tag": "v1.2.0"})  # the release's tag: run data
        with flow.at_ref(self.repo, "origin/main") as p:
            began = flow.begin(p, run.id, "write")
            (Path(began["out"]) / "notes.md").write_text("## 1.2\n\n- Export to CSV.\n")
            flow.end(p, run.id, "write", "ok")
            added = flow.execute(p, run.id, "add")
            self.assertTrue(added["ok"], added)
            self.assertEqual(added["outputs"]["summary"], "Added notes.md to the top of CHANGELOG.md")
            self.assertEqual((self.repo / "CHANGELOG.md").read_text(),
                             "# Changelog\n\nEvery release, newest first.\n\n## 1.2\n\n- Export to CSV.\n\n## 1.1\n\n- Old.\n")
            self.assertEqual(git("log", "-1", "--format=%s", cwd=self.repo), "Add")
            opened = flow.execute(p, run.id, "open-pr")
            self.assertTrue(opened["ok"], opened)
            self.assertEqual(opened["outputs"]["links"], [{"label": "PR #12", "url": "https://github.com/o/shop/pull/12"}])
            create = next(c for c in self.calls() if c[:2] == ["pr", "create"])
            self.assertEqual(create[2:8], ["--base", "main", "--head", "notes-1.2", "--title", "Add"])
            self.assertEqual(git("rev-parse", "origin/notes-1.2", cwd=self.repo), git("rev-parse", "HEAD", cwd=self.repo))
            # the PR merged: the release is published, its tag the run's data and its notes the kept file
            self.answer_prs([[{"number": 12, "url": "u", "state": "MERGED", "mergedAt": "2026-12-02T10:00:00Z"}]])
            released = flow.execute(p, run.id, "release")
            self.assertTrue(released["ok"], released)
        self.assertEqual(released["outputs"]["links"], [{"label": "Release v1.2.0",
                                                         "url": "https://github.com/o/shop/releases/tag/v1.2.0"}])
        self.assertEqual(self.calls()[-1][:7], ["release", "create", "v1.2.0", "--target", "main", "--title", "v1.2.0"])
        body = Path(str(self.log) + ".body").read_text()
        self.assertIn("| write | ok | kept notes.md |", body)
        self.assertIn("| add | ok | Added notes.md to the top of CHANGELOG.md; changed 1 doc in ", body)
        self.assertTrue(body.rstrip().endswith("Reviewed by the notes check."))

    def test_the_pr_body_is_the_runs_record_and_an_open_pr_is_updated(self):
        run = runlog.start("shop", str(self.repo), "notes", target="task", subject="T-7")
        with flow.at_ref(self.repo, "origin/main") as p:
            began = flow.begin(p, run.id, "write")
            (self.repo / "src.py").write_text("x = 1\n")
            (Path(began["out"]) / "notes.md").write_text("- x\n")
            flow.end(p, run.id, "write", "ok")
        body = delivery.record_body(runlog.get(run.id))
        self.assertIn("Run `" + run.id + "` of **notes** for T-7.", body)
        self.assertIn("| write | ok | changed 1 code in ", body)
        self.assertIn("kept notes.md |", body)
        self.assertIn("**Files** (1 code):\n- code: `src.py`", body)
        made = delivery.open_pr(self.cfg, runlog.get(run.id))
        self.assertEqual((made["number"], made["updated"]), (12, False))
        self.answer_prs([[{"number": 12, "url": "https://github.com/o/shop/pull/12", "state": "OPEN"}]])
        again = delivery.open_pr(self.cfg, runlog.get(run.id), title="Better title")
        self.assertTrue(again["updated"])
        edit = self.calls()[-1]
        self.assertEqual((edit[:3], edit[-2:]), (["pr", "edit", "12"], ["--title", "Better title"]))

    def test_every_step_after_the_pr_is_open_renders_its_body_again_from_the_run(self):
        run = runlog.start("shop", str(self.repo), "notes", data={"tag": "v1.2.0"})
        body = Path(str(self.log) + ".body")
        with flow.at_ref(self.repo, "origin/main") as p:
            began = flow.begin(p, run.id, "write")
            (Path(began["out"]) / "notes.md").write_text("## 1.2\n")
            flow.end(p, run.id, "write", "ok")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "add")
            self.assertEqual(self.calls(), [])  # no PR yet: nothing is asked of the forge
            flow.execute(p, run.id, "add")
            flow.execute(p, run.id, "open-pr")
            self.assertIn("| open-pr | open | — |", body.read_text())  # written while the step that opens it runs
            body.write_text(body.read_text() + "\nA line written by hand\n")  # the body is the run's: not kept
            flow.advance(p, runlog.get(run.id))
            self.assertIn("| open-pr | ok | Opened PR #12 from notes-1.2 |", body.read_text())
            self.assertNotIn("A line written by hand", body.read_text())
            asked = len(self.calls())
            flow.advance(p, runlog.get(run.id))
            self.assertEqual(len(self.calls()), asked)  # the run has not changed since: the forge is not asked
            self.answer_prs([[{"number": 12, "url": "u", "state": "MERGED", "mergedAt": "2026-12-02T10:00:00Z"}]])
            flow.execute(p, run.id, "release")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["state"], "done")
            self.assertFalse(flow.keep_pr_body(p, runlog.get(run.id)))  # what the forge holds is the one rendering
        text = body.read_text()
        self.assertIn("| release | ok | Published the release v1.2.0 |", text)  # the run's real state, to its end
        self.assertEqual(text.count("Run `" + run.id), 1)
        self.assertTrue(text.rstrip().endswith("Reviewed by the notes check."))  # the open-pr step's `body` input
        self.assertNotIn(["pr", "view"], [c[:2] for c in self.calls()])  # never read back and patched

    def test_the_default_branch_is_never_pushed(self):
        git("checkout", "-q", "main", cwd=self.repo)
        with self.assertRaisesRegex(delivery.DeliveryError, "the default branch: the factory never pushes it"):
            delivery.open_pr(self.cfg, None, body="b")
        with self.assertRaisesRegex(delivery.DeliveryError, "the default branch"):
            delivery.open_pr(self.cfg, None, body="b", branch="main")
        self.assertEqual(self.calls(), [])

    def test_the_release_follows_the_landing_and_never_waits_for_a_merge(self):
        # The flow puts the PR in the lane and waits for its landing (`landed`); publishing reads the PR's state once.
        notes = self.base / "notes.md"
        notes.write_text("- x\n")
        self.answer_prs([[{"number": 3, "state": "OPEN"}]])
        with self.assertRaisesRegex(delivery.DeliveryError, "PR #3 is not merged: the release follows its landing"):
            delivery.publish_release(self.cfg, None, "v2.0.0", notes)
        self.answer_prs([[{"number": 3, "state": "MERGED", "mergedAt": "2026-12-02T10:00:00Z"}]])
        (self.base / "release-exists").write_text("")
        made = delivery.publish_release(self.cfg, None, "v2.0.0", notes)
        self.assertEqual((made["updated"], made["url"]), (True, "https://github.com/o/shop/releases/tag/v2.0.0"))
        self.assertEqual(self.calls()[-1], ["release", "edit", "v2.0.0", "--notes-file", str(notes)])
        self.answer_prs([[{"number": 3, "state": "CLOSED"}]])
        with self.assertRaisesRegex(delivery.DeliveryError, "closed without merging"):
            delivery.publish_release(self.cfg, None, "v2.0.0", notes)
        self.answer_prs([[]])
        with self.assertRaisesRegex(delivery.DeliveryError, "no PR for notes-1.2: open it first"):
            delivery.publish_release(self.cfg, None, "v2.0.0", notes)
        with self.assertRaisesRegex(delivery.DeliveryError, "is not a tag"):
            delivery.publish_release(self.cfg, None, "two words", notes)

    def test_the_shipped_release_flow_lands_its_pr_before_it_publishes(self):
        steps = [s["block"] for s in sdlc.shipped("release-notes")["steps"]]
        self.assertLess(steps.index("factory:queue"), steps.index("factory:landed"))
        self.assertLess(steps.index("factory:landed"), steps.index("factory:publish-release"))

    def test_add_to_a_file_at_the_top_or_bottom_and_never_outside_the_repo(self):
        src = self.base / "entry.md"
        src.write_text("\n- New.\n\n")
        delivery.add_to_file(self.repo, src, "docs/NEW.md")
        self.assertEqual((self.repo / "docs/NEW.md").read_text(), "- New.\n")
        (self.repo / "plain.md").write_text("old line\n")
        delivery.add_to_file(self.repo, src, "plain.md")
        self.assertEqual((self.repo / "plain.md").read_text(), "- New.\n\nold line\n")
        delivery.add_to_file(self.repo, src, "plain.md", "bottom")
        self.assertEqual((self.repo / "plain.md").read_text(), "- New.\n\nold line\n\n- New.\n")
        with self.assertRaisesRegex(delivery.DeliveryError, "outside the repo"):
            delivery.add_to_file(self.repo, src, "../elsewhere.md")
        with self.assertRaisesRegex(delivery.DeliveryError, "top or bottom"):
            delivery.add_to_file(self.repo, src, "plain.md", "middle")

    def test_the_cli_reads_the_steps_inputs_and_writes_its_result(self):
        src = self.base / "entry.md"
        src.write_text("- From the CLI.\n")
        result = self.base / "result.json"
        done = subprocess.run([str(ROOT / "home/bin/factory"), "step", "add-to-file"], cwd=self.repo,
                              capture_output=True, text=True,
                              env={**os.environ, "FACTORY_IN_FILE": str(src), "FACTORY_IN_TO": "CHANGELOG.md",
                                   "FACTORY_IN_AT": "bottom", "FACTORY_RESULT": str(result)})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(result.read_text())["summary"], "Added entry.md to the bottom of CHANGELOG.md")
        done = subprocess.run([str(ROOT / "home/bin/factory"), "step", "publish-release"], cwd=self.repo,
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertIn("give the release notes", done.stderr)
        # not landed yet: the step fails at once, and its result says why
        self.answer_prs([[{"number": 12, "url": "u", "state": "OPEN", "mergedAt": None}]])
        done = subprocess.run([str(ROOT / "home/bin/factory"), "step", "publish-release", "--tag", "v1.2.0"],
                              cwd=self.repo, capture_output=True, text=True,
                              env={**os.environ, "FACTORY_IN_NOTES": str(src), "FACTORY_RESULT": str(result)})
        self.assertEqual(done.returncode, 1)
        self.assertIn("Not done: PR #12 is not merged: the release follows its landing",
                      json.loads(result.read_text())["summary"])
        self.assertFalse(any(c[:2] == ["release", "create"] for c in self.calls()))

    def test_land_is_gone_and_an_agent_may_not_publish_a_release(self):
        (self.repo / ".factory.toml").write_text('[land]\nwith = "skill:land"\n')
        with self.assertRaisesRegex(config.ConfigError, "land"):
            config.load(self.repo)
        self.assertIn("Bash(factory step publish-release*)", config.DEFAULT_DISALLOWED_TOOLS)
        done = subprocess.run([str(ROOT / "home/bin/factory"), "sdlc", "check"], cwd=self.repo, capture_output=True,
                              text=True)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stderr.startswith("factory: ") and "unknown section [land]" in done.stderr, done.stderr)
        self.assertNotIn("Traceback", done.stderr)


if __name__ == "__main__":
    unittest.main()
