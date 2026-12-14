"""`factory branches tidy`: merged branches go, here and on GitHub; everything else is left alone."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
from sfactory.branches import hosts, settings, tidy as branches  # noqa: E402


def sh(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=cwd, capture_output=True,
                         text=True, check=True)
    return out.stdout.strip()


class FakeHost(hosts.Host):
    """A host that answers from a script and records what it was asked."""
    name = "fake"

    def __init__(self, open_prs=(), fail=False):
        super().__init__(Path("."), settings.BranchSettings())
        self.open_prs, self.fail, self.asked = set(open_prs), fail, []

    def open_branches(self):
        self.asked.append("open")
        if self.fail:
            raise hosts.HostError("host down")
        return self.open_prs

    def delete_on_merge(self):
        self.asked.append("delete_on_merge")


class Tidy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.origin, self.root = base / "origin.git", base / "clone"
        sh(base, "init", "-q", "--bare", "-b", "main", str(self.origin))
        sh(base, "clone", "-q", str(self.origin), str(self.root))
        (self.root / "f").write_text("1")
        sh(self.root, "add", "f")
        sh(self.root, "commit", "-qm", "base")
        sh(self.root, "push", "-q", "origin", "main")
        sh(self.root, "remote", "set-head", "origin", "main")
        self.merged("old")
        self.merged("old-open-pr")
        sh(self.root, "branch", "fresh")  # at main's tip: just created, nothing on it
        self.unmerged("wip")

    def merged(self, name):
        sh(self.root, "switch", "-q", "-c", name)
        (self.root / f"{name}.txt").write_text(name)
        sh(self.root, "add", ".")
        sh(self.root, "commit", "-qm", name)
        sh(self.root, "push", "-q", "origin", name)
        sh(self.root, "switch", "-q", "main")
        sh(self.root, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
        sh(self.root, "push", "-q", "origin", "main")

    def unmerged(self, name):
        sh(self.root, "switch", "-q", "-c", name)
        (self.root / f"{name}.txt").write_text(name)
        sh(self.root, "add", ".")
        sh(self.root, "commit", "-qm", name)
        sh(self.root, "push", "-q", "origin", name)
        sh(self.root, "switch", "-q", "main")

    def local(self):
        return set(sh(self.root, "branch", "--format=%(refname:short)").split())

    def remote(self):
        return {b.split("refs/heads/")[1] for b in sh(self.root, "ls-remote", "--heads", "origin").splitlines()}

    def run_tidy(self, host, cfg=None, **kw):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(err):
            rc = branches.tidy(self.root, cfg or settings.BranchSettings(), host=host, default="main", **kw)
        return rc, out.getvalue(), err.getvalue()

    def test_merged_branches_go_here_and_on_the_remote_the_rest_stay(self):
        host = FakeHost(open_prs=["old-open-pr"])
        rc, out, _ = self.run_tidy(host)
        self.assertEqual(rc, 0)
        self.assertEqual(self.local(), {"main", "fresh", "wip"})
        self.assertEqual(self.remote(), {"main", "wip", "old-open-pr"})
        self.assertIn("deleted remote old", out)
        self.assertEqual(sh(self.root, "config", "fetch.prune"), "true")
        self.assertEqual(host.asked, ["open", "delete_on_merge"])

    def test_a_branch_a_worktree_holds_is_never_deleted(self):
        sh(self.root, "worktree", "add", "-q", str(self.root.parent / "wt"), "old")
        self.run_tidy(FakeHost(), local_only=True)
        self.assertIn("old", self.local())

    def test_local_only_never_asks_the_host_or_the_remote(self):
        host = FakeHost()
        self.run_tidy(host, local_only=True)
        self.assertEqual(host.asked, [])
        self.assertNotIn("old", self.local())
        self.assertEqual(self.remote(), {"main", "old", "old-open-pr", "wip"})

    def test_a_host_that_is_down_still_lets_this_clone_be_tidied(self):
        rc, _, err = self.run_tidy(FakeHost(fail=True))
        self.assertEqual(rc, 0)
        self.assertIn("remote's branches were not touched", err)
        self.assertNotIn("old", self.local())
        self.assertIn("old", self.remote())

    def test_dry_run_changes_nothing_and_says_what_it_would(self):
        before = (self.local(), self.remote())
        host = FakeHost()
        _, out, _ = self.run_tidy(host, dry_run=True)
        self.assertEqual((self.local(), self.remote()), before)
        self.assertIn("would delete local  old", out)
        self.assertNotIn("delete_on_merge", host.asked)

    def test_silent_when_nothing_is_left(self):
        self.run_tidy(FakeHost())
        _, out, err = self.run_tidy(FakeHost())
        self.assertEqual((out, err), ("", ""))

    def test_keep_globs_and_the_switches_are_settings(self):
        sh(self.root, "branch", "release/1", "old")
        self.run_tidy(FakeHost(), settings.BranchSettings(keep=("release/*",), delete_remote=False))
        self.assertIn("release/1", self.local())
        self.assertNotIn("old", self.local())
        self.assertIn("old", self.remote())  # delete_remote is off
        self.run_tidy(FakeHost(), settings.BranchSettings(delete_local=False, delete_remote=True))
        self.assertIn("release/1", self.local())

    def test_a_repo_with_no_remote_tidies_against_its_own_default_branch(self):
        solo = self.root.parent / "solo"
        sh(self.root.parent, "init", "-q", "-b", "main", str(solo))
        (solo / "f").write_text("1")
        sh(solo, "add", "f")
        sh(solo, "commit", "-qm", "base")
        sh(solo, "switch", "-q", "-c", "done")
        (solo / "g").write_text("2")
        sh(solo, "add", "g")
        sh(solo, "commit", "-qm", "g")
        sh(solo, "switch", "-q", "main")
        sh(solo, "merge", "-q", "--no-ff", "-m", "merge", "done")
        with contextlib.redirect_stdout(io.StringIO()):
            branches.tidy(solo, settings.BranchSettings(host="none"), default="main")
        self.assertEqual(set(sh(solo, "branch", "--format=%(refname:short)").split()), {"main"})


if __name__ == "__main__":
    unittest.main()
