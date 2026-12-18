"""A step sent back works on the branch as main is now, and the factory, not the agent, does the merge
(sfactory/outputs.py catch_up): an agent's box refuses to write `.factory.toml`, which a merge rewrites.
Run: python3 -m unittest discover -s tests"""

import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import flow, outputs, runlog  # noqa: E402
from test_flow import FEATURE, SHOP, Base, git, make_project  # noqa: E402


class SentBack(Base):
    def setUp(self):
        super().setUp()
        repo = make_project(self.base, {"feature": FEATURE})
        self.seed = self.base / "seed"
        self.tree = self.base / "worktree"
        git("worktree", "add", "-q", "-b", "work", str(self.tree), "origin/main", cwd=repo)
        self.run_ = runlog.start(SHOP, str(self.tree), "feature", target="task", subject="T-7", executor="engine")
        at = flow.at_ref(repo, "origin/main")
        self.project = at.__enter__()
        self.addCleanup(at.__exit__, None, None, None)

    def main_moves(self, **files: str) -> None:
        for name, text in files.items():
            (self.seed / name.replace("_toml", ".toml").replace("factory.", ".factory.")).write_text(text)
        git("add", "-A", cwd=self.seed)
        git("commit", "-qm", "main moves", cwd=self.seed)
        git("push", "-q", "origin", "main", cwd=self.seed)

    def design(self, attempt: int, text: str) -> dict:
        flow.begin(self.project, self.run_.id, "design", attempt=attempt)
        (self.tree / "note").write_text(text)
        return flow.end(self.project, self.run_.id, "design", "ok", attempt=attempt)

    def sent_back(self) -> None:
        self.design(1, "the run's\n")
        flow.answer(self.project, self.run_.id, "approve", "changes", who="p", person=True, note="again")

    def test_what_main_brought_in_is_merged_by_the_factory_and_is_not_the_steps_change(self):
        self.sent_back()
        self.main_moves(factory_toml='[verify]\ncommands = ["true"]\n')
        ended = self.design(2, "repaired\n")
        self.assertEqual((ended["result"], [f["path"] for f in ended["outputs"]["files"]]), ("ok", ["note"]))
        self.assertIn('commands = ["true"]', (self.tree / ".factory.toml").read_text())

    def test_a_conflict_is_left_for_the_agent_and_committed_once_it_is_resolved(self):
        self.sent_back()
        self.main_moves(note="main's\n")
        flow.begin(self.project, self.run_.id, "design", attempt=2)
        self.assertEqual(outputs.conflicted(self.tree), ["note"])
        (self.tree / "note").write_text("both\n")
        self.assertEqual(flow.end(self.project, self.run_.id, "design", "ok", attempt=2)["result"], "ok")
        self.assertFalse(outputs.merging(self.tree))
        self.assertEqual(len(git("log", "-1", "--format=%P", cwd=self.tree).split()), 2)  # a merge commit

    def test_a_step_that_leaves_the_conflict_fails_and_the_next_try_finds_it_still_there(self):
        self.sent_back()
        self.main_moves(note="main's\n")
        flow.begin(self.project, self.run_.id, "design", attempt=2)
        ended = flow.end(self.project, self.run_.id, "design", "ok", attempt=2)
        self.assertEqual(ended["result"], "failed")
        self.assertIn("conflicts left unresolved in note", ended["outputs"]["note"])
        runlog.finish(self.run_.id, "failed")
        runlog.reopen(self.run_.id)
        flow.begin(self.project, self.run_.id, "design", attempt=3)
        self.assertTrue(outputs.merging(self.tree))

    def test_a_first_attempt_starts_from_the_branch_as_it_is(self):
        self.main_moves(note="main's\n")
        flow.begin(self.project, self.run_.id, "design", attempt=1)
        self.assertFalse((self.tree / "note").exists())


if __name__ == "__main__":
    unittest.main()
