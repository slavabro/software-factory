"""What a design declares it will change (sfactory/designscope.py): its `## Scope` block read, the rules files among
its files, the design as a person approved it (what the guard opens), and the changes in flight that touch the same
files, as the brief shows them before the approval. Every repo here is local and synthetic.
Run: python3 -m unittest discover -s tests -p 'test_designscope.py'"""

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import brief, config, designscope, flow, runlog, sdlc  # noqa: E402
from test_flow import git, make_project  # noqa: E402

DESIGN = "docs/designs/{key}-x/design.md"


def design(files: str, blocked: str = "") -> str:
    """A design whose Files table lists `files` (quoted, comma-separated) and whose Scope block holds `blocked`."""
    rows = "".join(f"| {n} | `{f}` | Modify | why |\n" for n, f in enumerate(re.findall(r'"([^"]*)"', files), 1))
    return (f"# #7: x\n\n**Design:** drafting\n\n## Files to Create/Modify\n\n| # | File | Action | Description |\n"
            f"|---|---|---|---|\n{rows}\n## Scope\n\n```toml\n{blocked}\n```\n\n## Technical Design\n\nWords.\n")


APPROVED_DESIGN = {
    "name": "Feature delivery", "description": "Design, approve, build.", "runs_in": ["session"],
    "triggers": [{"manual": True}],
    "steps": [
        {"id": "design", "block": "repo:design", "stage": "Design"},
        {"id": "approve", "block": "factory:approve", "exits": {"changes": "design", "rejected": "end"},
         "review": {"set": "design"}},
        {"id": "build", "block": "repo:build", "stage": "Build"},
        {"id": "approve-merge", "block": "factory:approve", "exits": {"changes": "build", "rejected": "end"},
         "review": {"set": "code"}},
    ],
}


class Reading(unittest.TestCase):
    def test_a_valid_block_gives_its_files_and_blockers_as_keys(self):
        found, problems = designscope.read(design('"a.py", ".factory.toml", "a.py"', 'blocked_by = ["#12", "OPS-3"]'))
        self.assertEqual(problems, [])
        self.assertEqual(found, designscope.Scope(("a.py", ".factory.toml"), ("12", "OPS-3")))

    def test_each_wrong_block_says_what_to_fix(self):
        cases = {
            "# x\n## Technical Design\n": "no `## Files to Create/Modify` table",
            design('"a.py"').replace("```toml\n\n```", "```toml\n\n```\n```toml\n\n```"): "at most one ```toml block",
            design('"a.py"', 'file = 1'): "unknown key `file`",
            design('"/etc/x"'): "`/etc/x` is a file's path from the repo's root",
            design('"../x"'): "`../x` is a file's path",
            design('"src/*.py"'): "no wildcard",
            design('"a.py"', 'blocked_by = ["the auth work"]'): "`the auth work` in `blocked_by` is not a task key",
            design(""): "the Files table lists no file",
        }
        for text, said in cases.items():
            with self.subTest(said=said):
                found, problems = designscope.read(text)
                self.assertIsNone(found)
                self.assertIn(said, "; ".join(problems))


class Repo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        patch = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state")})
        patch.start()
        self.addCleanup(patch.stop)
        self.repo = make_project(self.base, {"feature": APPROVED_DESIGN})
        self.cfg = config.load(self.repo)

    def commit(self, files: str, text: str = "") -> str:
        path = self.repo / DESIGN.format(key="7")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text or design(files))
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "design", cwd=self.repo)
        return git("rev-parse", "HEAD", cwd=self.repo)

    def step(self, run: runlog.Run, step: str, result: str, head: str = "") -> None:
        row = runlog.begin(run.id, step)
        runlog.output_begin(run.id, row.seq, step, row.attempt, "")
        runlog.output_end(run.id, row.seq, head=head)
        runlog.end(run.id, result)

    def test_the_rules_among_the_files_are_the_protected_paths(self):
        files = ["app.py", ".factory.toml", ".factory/tasks.toml", ".claude/skills/x/SKILL.md", ".factoryish"]
        self.assertEqual(designscope.rules(self.cfg, files),
                         [".factory.toml", ".factory/tasks.toml", ".claude/skills/x/SKILL.md"])

    def test_the_design_is_read_as_a_commit_has_it(self):
        first = self.commit('"a.py"')
        self.commit('"a.py", "b.py"')
        self.assertEqual(designscope.read(designscope.at(self.repo, DESIGN, "7", first))[0].files, ("a.py",))
        self.assertIsNone(designscope.at(self.repo, DESIGN, "8", first))
        self.assertIsNone(designscope.at(self.repo, DESIGN, "7", ""))

    def test_the_guard_opens_the_rules_the_design_declared_when_it_was_approved_and_nothing_before(self):
        run = runlog.start(self.cfg.project, str(self.repo), "feature", target="task", subject="7")
        approved = self.commit('"app.py", ".factory.toml"')
        self.step(run, "design", "ok", approved)
        self.assertEqual(designscope.allowed(run.id, self.repo), ())  # not approved yet
        self.step(run, "approve", "approved")
        later = self.commit('"app.py", ".factory.toml", ".factory/processes/feature.json"')  # the build widened it
        self.step(run, "build", "ok", later)
        self.assertEqual(designscope.allowed(run.id, self.repo), (".factory.toml",))
        self.step(run, "approve-merge", "changes")  # a merge sent back leaves the design's approval standing
        self.assertEqual(designscope.allowed(run.id, self.repo), (".factory.toml",))
        self.step(run, "approve", "changes")  # the design sent back: nothing is open any more
        self.assertEqual(designscope.allowed(run.id, self.repo), ())

    def test_a_design_approved_with_its_files_in_the_scope_block_keeps_the_same_allowed_set(self):
        """Designs approved before the Files table owned the list carry `files` in their Scope block: a run in flight,
        or resumed, keeps exactly what was approved."""
        run = runlog.start(self.cfg.project, str(self.repo), "feature", target="task", subject="7")
        old = ("# #7: x\n\n**Design:** approved\n\n## Files to Create/Modify\n\n| # | File | Action | Description |\n"
               "|---|---|---|---|\n| 1 | `src/{a,b}.py` | Modify | a table of its day, with braces |\n\n## Scope\n\n```toml\n"
               'files = ["app.py", ".factory.toml"]\nblocked_by = ["12"]\n```\n')
        self.step(run, "design", "ok", self.commit("", old))
        self.step(run, "approve", "approved")
        self.assertEqual(designscope.allowed(run.id, self.repo), (".factory.toml",))
        self.assertEqual(designscope.read(old)[0], designscope.Scope(("app.py", ".factory.toml"), ("12",)))
        found, problems = designscope.read(old, strict=True)  # a design written or edited now: the table owns them
        self.assertIsNone(found)
        self.assertIn("`files`: move these to the Files table: app.py, .factory.toml", "; ".join(problems))

    def test_the_brief_names_the_rules_a_build_added_since_the_design_was_approved(self):
        run = runlog.start(self.cfg.project, str(self.repo), "feature", target="task", subject="7")
        self.step(run, "design", "ok", self.commit('"app.py", ".factory/tasks.toml"'))

        def scope() -> str:
            with mock.patch.object(designscope, "open_prs", return_value=([], "")), \
                    flow.at_ref(self.repo, "HEAD") as project:
                return brief._scope(rec=brief.record(runlog.get(run.id)), run=runlog.get(run.id), root=self.repo,
                                    project=project)["text"]

        self.assertNotIn("New since", scope())  # the first approval: everything is new to the person
        self.step(run, "approve", "approved")
        self.step(run, "build", "ok", self.commit('"app.py", ".factory/tasks.toml", ".factory.toml", "lib.py"'))
        self.assertIn("New since the design was approved: the build found it needs these, and the approval asked for "
                      "now is for them:\n- .factory.toml\n", scope())

    def test_a_run_with_no_task_opens_nothing(self):
        run = runlog.start(self.cfg.project, str(self.repo), "feature")
        self.assertEqual(designscope.allowed(run.id, self.repo), ())
        self.assertEqual(designscope.allowed("", self.repo), ())

    def test_the_brief_lists_the_rules_and_the_changes_in_flight_that_touch_the_same_files(self):
        run = runlog.start(self.cfg.project, str(self.repo), "feature", target="task", subject="7")
        head = self.commit('"app.py", ".factory.toml", "lib.py"')
        self.step(run, "design", "ok", head)
        other = runlog.start(self.cfg.project, str(self.repo), "feature", target="task", subject="9")
        row = runlog.begin(other.id, "build")
        runlog.output_begin(other.id, row.seq, "build", 1, "")
        runlog.output_end(other.id, row.seq, files=[{"path": "lib.py", "kind": "code", "added": 1, "removed": 0}])
        prs = [{"number": 41, "title": "Tune the gate", "headRefName": "x", "files": [{"path": ".factory.toml"}]}]
        with mock.patch.object(designscope, "open_prs", return_value=(prs, "")), \
                flow.at_ref(self.repo, "HEAD") as project:
            view = brief._scope(rec=brief.record(runlog.get(run.id)), run=runlog.get(run.id), root=self.repo,
                                project=project)
        text = view["text"]
        self.assertIn("3 files.", text)
        self.assertIn("approving lets the build change these, and no other rule:\n- .factory.toml", text)
        self.assertIn("- .factory.toml: PR #41 (Tune the gate)", text)
        self.assertIn(f"- lib.py: run {other.id} (feature on task 9)", text)
        self.assertNotIn("- app.py:", text)
        with mock.patch.object(designscope, "open_prs", return_value=([], "gh: not logged in")), \
                flow.at_ref(self.repo, "HEAD") as project:
            text = brief._scope(rec=brief.record(runlog.get(run.id)), run=runlog.get(run.id), root=self.repo,
                                project=project)["text"]
        self.assertIn("Open pull requests could not be read (gh: not logged in): this covers the open runs only.", text)


class ApprovesDesign(unittest.TestCase):
    """A decision approves a design when what it shows a person holds the design's scope (its effective review: the
    step's own, else the project's [review]), whatever its set is called."""

    def test_by_what_the_decision_shows(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = make_project(Path(tmp.name).resolve())
        project = sdlc.load(config.load(repo))
        human = {"id": "ask", "kind": "human"}
        self.assertTrue(designscope.approves_design(project, {**human, "review": {"set": "design"}}))
        self.assertTrue(designscope.approves_design(project, {**human, "review": {"views": ["summary", "scope"]}}))
        self.assertFalse(designscope.approves_design(project, {**human, "review": {"set": "code"}}))
        self.assertFalse(designscope.approves_design(project, {**human, "kind": "agent", "review": {"set": "design"}}))
        (repo / ".factory.toml").write_text((repo / ".factory.toml").read_text() + '\n[review]\nset = "design"\n')
        project = sdlc.load(config.load(repo))
        self.assertTrue(designscope.approves_design(project, human))  # the project's own default shows the design


if __name__ == "__main__":
    unittest.main()
