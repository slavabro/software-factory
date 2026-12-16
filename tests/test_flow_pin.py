"""sfactory/flow.py: a run is pinned to the commit its flow was read at when it started (a git ref per open run), so a step reads the
project as it began, whatever the branch does and whichever build runs the step."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import flow  # noqa: E402


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class Pin(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        git("init", "-q", "-b", "main", cwd=self.repo)
        for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
            git("config", key, value, cwd=self.repo)
        (self.repo / "f").write_text("one")
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "one", cwd=self.repo)
        self.first = git("rev-parse", "HEAD", cwd=self.repo)

    def test_a_run_is_pinned_to_the_commit_the_branch_was_at_and_the_branch_moving_does_not_move_it(self):
        self.assertEqual(flow.pin_run(self.repo, "r1", "main"), self.first)
        (self.repo / "f").write_text("two")
        git("commit", "-qam", "two", cwd=self.repo)
        self.assertEqual(flow.pinned(self.repo, "r1"), self.first)
        self.assertNotEqual(git("rev-parse", "main", cwd=self.repo), self.first)

    def test_each_run_has_its_own_pin_and_it_goes_when_the_run_ends(self):
        flow.pin_run(self.repo, "r1", "main")
        (self.repo / "f").write_text("two")
        git("commit", "-qam", "two", cwd=self.repo)
        second = flow.pin_run(self.repo, "r2", "main")
        self.assertEqual((flow.pinned(self.repo, "r1"), flow.pinned(self.repo, "r2")), (self.first, second))
        flow.unpin_run(self.repo, "r1")
        self.assertEqual((flow.pinned(self.repo, "r1"), flow.pinned(self.repo, "r2")), ("", second))
        flow.unpin_run(self.repo, "r1")  # a pin already gone is the same end
        flow.unpin_run(self.repo, "")  # no run, nothing to do

    def test_no_run_means_no_pin_and_an_unknown_ref_cannot_be_pinned(self):
        self.assertEqual(flow.pinned(self.repo, ""), "")
        self.assertEqual(flow.pinned(self.repo, "never"), "")
        with self.assertRaises(flow.FlowError):
            flow.pin_run(self.repo, "r1", "origin/main")  # no such ref here


if __name__ == "__main__":
    unittest.main()
