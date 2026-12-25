"""The factory owns every commit: an agent step leaves its changes in the worktree, and the factory commits them after
the step, named by `flow.commit_message`, the one naming path. A step during which HEAD moved (a commit, a rebase, a
reset) fails with the step's contract as its class, whatever it was told, and the commands are denied to the agent
(`runner.FLOW_DENIED`). The review gate changes nothing in the worktree: its report names the head it read, and its
check holds the work to it.
Run: python3 -m unittest discover -s tests -p 'test_factory_commits.py'"""

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import delivery, config, flow, lenses, runlog, runner, sdlc, targets  # noqa: E402
from test_reentry import Session  # noqa: E402

SKILLS = ROOT / "plugins" / "factory" / "skills"


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


class NoAgentStepCommits(Session):
    def test_what_an_agent_step_leaves_is_committed_once_by_the_factory(self):
        run_id = self.start("gate")
        before = git(self.repo, "rev-parse", "HEAD")
        done = self.agent(run_id, "build", **{"code.py": "x = 1\n"})
        self.assertTrue(done["ok"], done)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD~1"), before)  # one commit, the factory's
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), done["outputs"]["commit"])
        self.assertEqual(git(self.repo, "log", "-1", "--format=%B").strip(),
                         flow.commit_message(self.p, runlog.get(run_id), runlog.get(run_id).steps[-1],
                                             {e["id"]: e for e in flow.plan(self.p, "gate")}["build"], True,
                                             done["outputs"]["files"]).strip())

    def test_an_agent_step_during_which_head_moved_fails_as_its_contract(self):
        moves = {"commit": [["add", "-A"], ["commit", "-qm", "my own"]],
                 "reset": [["reset", "-q", "--hard", "HEAD~1"]]}  # back past the commit the step began on
        for name, commands in moves.items():
            with self.subTest(move=name):
                run_id = self.start("gate", subject=f"T-{name}")
                self.agent(run_id, "build", **{"code.py": f"x = {name!r}\n"})  # a commit of the factory's own
                runlog.finish(run_id, "ok")
                run_id = self.start("gate", subject=f"T-{name}-2")
                self.assertTrue(flow.begin(self.p, run_id, "build")["ok"])
                (self.repo / "code.py").write_text(f"x = {name!r} again\n")
                for command in commands:
                    git(self.repo, *command)
                done = flow.end(self.p, run_id, "build", "ok")
                self.assertFalse(done["ok"])
                row = runlog.get(run_id).steps[-1]
                self.assertEqual((row.result, row.cause), ("failed", runlog.CONTRACT))
                self.assertIn("HEAD moved during the step", done["outputs"]["note"])
                runlog.finish(run_id, "failed")

    def test_an_agent_is_denied_the_commands_that_move_head(self):
        for command in ("git commit -m x", "git commit --amend", "git reset --hard HEAD~1", "git rebase main"):
            self.assertTrue(any(re.fullmatch(d.removeprefix("Bash(").removesuffix(")").replace("*", ".*"), command)
                                for d in runner.FLOW_DENIED if d.startswith("Bash(")), command)

    def test_no_agent_step_is_told_to_commit(self):
        """No prompt the factory writes, no step's instructions and no skill an agent step runs says to commit: the
        factory commits what is left."""
        project = sdlc.load(self.p.cfg)
        tells = re.compile(r"(?i)\bgit commit\b|^#+ .*\bcommit\b|\bcommit (the|it|your|them|this|everything)\b|"
                           r"\ba commit you make\b|\bstop after the commit\b", re.M)
        skills = set()
        with flow.at_library() as library:
            for pid in library.processes:
                for e in flow.plan(library, pid):
                    if e["kind"] != "agent":
                        continue
                    with self.subTest(flow=pid, step=e["id"]):
                        self.assertIsNone(tells.search(e.get("instructions") or ""), e.get("instructions"))
                    if e.get("skill"):
                        skills.add(e["skill"].split(":")[-1])
        run_id = self.start("gate")
        row = runlog.begin(run_id, "build")
        entry = {e["id"]: e for e in flow.plan(project, "gate")}["build"]
        self.assertIsNone(tells.search(flow.context(project, entry, runlog.get(run_id), row.attempt)))
        for skill in sorted(skills):
            text = (SKILLS / skill / "SKILL.md").read_text()
            with self.subTest(skill=skill):
                self.assertIsNone(tells.search(text), skill)


class TheGateChangesNothing(Session):
    def setUp(self):
        super().setUp()
        tools = ROOT / "home" / "bin"  # `factory`, as an installed machine has it, for the gate's check
        patch = mock.patch.dict(os.environ, {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"})
        patch.start()
        self.addCleanup(patch.stop)

    def review(self, run_id: str, *, edit: str = "", commit: bool = False) -> dict:
        began = flow.begin(self.p, run_id, "gate")
        self.assertTrue(began["ok"], began)
        if edit:
            (self.repo / "code.py").write_text(edit)
        if commit:
            git(self.repo, "commit", "-qam", "the gate's own fix")
        for e in json.loads((Path(began["out"]) / lenses.PLAN).read_text())["lenses"]:
            Path(e["answer"]).write_text(json.dumps({"findings": [], "looked_at": "the diff"}))
        return flow.check(self.p, run_id, "gate")

    def test_a_report_of_the_head_as_it_is_keeps_the_contract(self):
        run_id = self.start("gate")
        self.agent(run_id, "build", **{"code.py": "x = 1\n"})
        self.assertTrue(self.review(run_id)["ok"])

    def test_a_gate_that_changed_the_work_is_sent_back_to_undo_it(self):
        run_id = self.start("gate")
        self.agent(run_id, "build", **{"code.py": "x = 1\n"})
        checked = self.review(run_id, edit="x = 2\n")
        self.assertFalse(checked["ok"])
        self.assertIn("the work changed during the review", checked["feedback"])
        self.assertIn("code.py", checked["feedback"])

    def test_a_gate_that_moved_the_head_is_sent_back(self):
        run_id = self.start("gate")
        self.agent(run_id, "build", **{"code.py": "x = 1\n"})
        checked = self.review(run_id, edit="x = 2\n", commit=True)
        self.assertFalse(checked["ok"])
        self.assertIn("the branch's head moved from", checked["feedback"])


class TheProjectsCommitConvention(unittest.TestCase):
    """`[commits] style`: the project's own convention for the commits the factory makes, read from what is known: the
    run's task (its kind and title) and its reference (`targets`), never a template."""

    def message(self, style: str, target: str = "task", kind: str = "bug") -> str:
        cfg = config.parse(ROOT, f'[commits]\nstyle = "{style}"\n', ROOT / ".factory.toml")
        run = mock.Mock(id="r1", process="quick-change", target=target, subject="12" if target == "task" else "")
        row = mock.Mock(seq=3, attempt=1)
        found = targets.Subject(id="12", title="Tidy the scan", value=kind)
        with mock.patch.object(targets, "naming", return_value=("#12", "Part of #12") if target == "task" else ("", "")), \
                mock.patch.object(targets, "found", return_value=found if target == "task" else None):
            return flow.commit_message(mock.Mock(cfg=cfg), run, row, {"name": "Build"}, True,
                                       [{"path": "a.py", "kind": "code"}])

    def test_plain_names_the_subject_and_the_step_as_before(self):
        self.assertEqual(self.message("plain").splitlines()[0], "#12 Build: Tidy the scan")
        self.assertEqual(config.parse(ROOT, "", ROOT / ".factory.toml").commits.style, "plain")  # the default

    def test_conventional_takes_its_type_from_the_tasks_kind(self):
        # Conventional Commits 1.0.0: `feat` adds a feature, `fix` patches a bug; any other type may be used
        for kind, first in (("bug", "fix(#12): Tidy the scan"), ("feature", "feat(#12): Tidy the scan"),
                            ("upkeep", "upkeep(#12): Tidy the scan")):
            with self.subTest(kind=kind):
                said = self.message("conventional", kind=kind)
                self.assertEqual(said.splitlines()[0], first)
                self.assertIn("Build, in quick-change run r1, step 3: ok.", said)  # the step, in the body
                self.assertTrue(said.endswith("Part of #12"))

    def test_the_subject_is_the_works_name_whole_and_the_body_names_every_file(self):
        """git's convention: the subject is the first line, whatever its length; the body names every changed file."""
        cfg = config.parse(ROOT, '[commits]\nstyle = "plain"\n', ROOT / ".factory.toml")
        run = mock.Mock(id="r1", process="quick-change", target="task", subject="12")
        long = "Tidy the scan " * 12
        found = targets.Subject(id="12", title=long, value="bug")
        files = [{"path": f"src/m{i}.py", "kind": "code"} for i in range(30)]
        with mock.patch.object(targets, "naming", return_value=("#12", "Part of #12")), \
                mock.patch.object(targets, "found", return_value=found):
            said = flow.commit_message(mock.Mock(cfg=cfg), run, mock.Mock(seq=3, attempt=1), {"name": "Build"}, True,
                                       files)
        self.assertEqual(said.splitlines()[0], f"#12 Build: {long.strip()}")
        for f in files:
            self.assertIn(f["path"], said)
        self.assertNotIn("more", said)

    def test_conventional_with_no_task_takes_the_flow_as_its_type(self):
        self.assertEqual(self.message("conventional", target="project").splitlines()[0], "quick-change: Build")

    def title(self, style: str, target: str = "task", kind: str = "bug", readable: bool = True) -> str:
        cfg = config.parse(ROOT, f'[commits]\nstyle = "{style}"\n', ROOT / ".factory.toml")
        run = mock.Mock(id="r1", process="feature-delivery", target=target, subject="12" if target == "task" else "")
        found = targets.Subject(id="12", title="Tidy the scan", value=kind) if readable else None
        with mock.patch.object(targets, "naming", return_value=("#12", "Part of #12") if target == "task" else ("", "")), \
                mock.patch.object(targets, "found", return_value=found if target == "task" else None):
            return delivery.headline(cfg, run)

    def test_the_prs_title_names_the_work_as_its_commits_do(self):
        # one source for both: the run's subject and its task's title, in the project's style; never the flow's id
        self.assertEqual(self.title("plain"), "#12 Tidy the scan")
        self.assertEqual(self.title("conventional", kind="feature"), "feat(#12): Tidy the scan")
        self.assertEqual(self.title("plain", readable=False), "")  # unread: the PR takes its last commit's subject
        self.assertEqual(self.title("plain", target="project"), "")

    def test_a_style_it_does_not_know_is_refused(self):
        with self.assertRaisesRegex(config.ConfigError, "commits.style is plain or conventional"):
            config.parse(ROOT, '[commits]\nstyle = "angular"\n', ROOT / ".factory.toml")


if __name__ == "__main__":
    unittest.main()
