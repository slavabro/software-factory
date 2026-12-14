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
from sfactory import branches  # noqa: E402


def sh(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=cwd, capture_output=True,
                         text=True, check=True)
    return out.stdout.strip()


class FakeGh:
    """gh answers from a script; git runs for real."""

    def __init__(self, open_prs=(), fail=False):
        self.open_prs, self.fail, self.calls = list(open_prs), fail, []

    def __call__(self, cmd, **kw):
        if cmd[0] == "git":
            return subprocess.run(cmd, **kw)
        self.calls.append(cmd[1:])
        if self.fail:
            return subprocess.CompletedProcess(cmd, 1, "", "HTTP 401")
        if cmd[1:3] == ["pr", "list"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps([{"headRefName": b} for b in self.open_prs]), "")
        return subprocess.CompletedProcess(cmd, 0, "{}", "")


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

    def run_tidy(self, gh, **kw):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(err):
            rc = branches.tidy(self.root, run_=gh, **kw)
        return rc, out.getvalue(), err.getvalue()

    def test_merged_branches_go_here_and_on_github_the_rest_stay(self):
        gh = FakeGh(open_prs=["old-open-pr"])
        rc, out, _ = self.run_tidy(gh)
        self.assertEqual(rc, 0)
        self.assertEqual(self.local(), {"main", "fresh", "wip"})
        self.assertEqual(self.remote(), {"main", "wip", "old-open-pr"})
        self.assertIn("deleted remote old", out)
        self.assertEqual(sh(self.root, "config", "fetch.prune"), "true")
        self.assertTrue(any(c[:4] == ["api", "-X", "PATCH", "repos/{owner}/{repo}"] for c in gh.calls), gh.calls)

    def test_a_branch_a_worktree_holds_is_never_deleted(self):
        wt = self.root.parent / "wt"
        sh(self.root, "worktree", "add", "-q", str(wt), "old")
        self.run_tidy(FakeGh(), local_only=True)
        self.assertIn("old", self.local())

    def test_local_only_never_asks_github(self):
        gh = FakeGh()
        rc, out, _ = self.run_tidy(gh, local_only=True)
        self.assertEqual(gh.calls, [])
        self.assertNotIn("old", self.local())
        self.assertEqual(self.remote(), {"main", "old", "old-open-pr", "wip"})

    def test_github_down_still_tidies_here(self):
        rc, _, err = self.run_tidy(FakeGh(fail=True))
        self.assertEqual(rc, 0)
        self.assertIn("nothing on GitHub was touched", err)
        self.assertNotIn("old", self.local())
        self.assertIn("old", self.remote())

    def test_dry_run_changes_nothing_and_says_what_it_would(self):
        before = (self.local(), self.remote())
        _, out, _ = self.run_tidy(FakeGh(), dry_run=True)
        self.assertEqual((self.local(), self.remote()), before)
        self.assertIn("would delete local  old", out)

    def test_silent_when_nothing_is_left(self):
        self.run_tidy(FakeGh())
        _, out, err = self.run_tidy(FakeGh())
        self.assertEqual((out, err), ("", ""))


if __name__ == "__main__":
    unittest.main()
