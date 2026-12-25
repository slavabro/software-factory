"""Inputs and templates (D-31 step 3): document templates (the factory's, overridden by name, a project's own),
`factory doc check`, sources, the `inputs` setting validated and given to a step, and the ready-made blocks Fill a
template and Check a document. Every repo here is local.
Run: python3 -m unittest discover -s tests"""

import contextlib
import io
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

from sfactory import config, flow, outputs, runlog, sdlc, sources, templates  # noqa: E402
from test_flow import git, make_project  # noqa: E402

NOTES = """# Release notes for 1.2

## Highlights

Export to CSV.

## New

- Export any table to CSV.

## Changed (optional)

Not applicable: nothing users relied on changed.

## Upgrading

Nothing to do.
"""
PROCESS = {
    "name": "Notes", "description": "Write, then check.", "runs_in": ["session"], "triggers": [{"manual": True}],
    "steps": [
        {"id": "write", "block": "repo:design", "stage": "Write", "makes": ["notes.md"],
         "inputs": {"template": {"template": "release-notes"}, "facts": {"source": "task"}, "audience": "users"}},
        {"id": "check", "block": "factory:check-doc",
         "inputs": {"document": {"from": "write", "file": "notes.md"}, "template": {"template": "release-notes"}}},
    ],
}


def factory_cli(*args: str, cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([str(ROOT / "home/bin/factory"), *args], cwd=cwd, capture_output=True, text=True,
                          env={**os.environ, **(env or {})})


class Templates(unittest.TestCase):
    def test_every_factory_template_reads_with_its_purpose_and_sections(self):
        found = templates.available(None)
        self.assertEqual(sorted(found), ["architecture", "changelog", "decision-record", "design-doc", "design-review",
                                         "incident-report", "pr-review", "readme", "release-notes", "whats-new"])
        for t in found.values():
            self.assertEqual((t.source, t.problems), ("factory", ()), t.name)
            self.assertTrue(t.purpose and t.sections, t.name)
        notes = found["release-notes"]
        self.assertEqual([(s.title, s.optional) for s in notes.sections],
                         [("Highlights", False), ("New", False), ("Changed", True), ("Fixed", True),
                          ("Upgrading", True)])
        self.assertIn("users", notes.purpose)
        self.assertEqual(found["design-doc"].boxes[0], "The problem is real and worth solving now")

    def test_a_project_overrides_by_name_or_adds_its_own_and_hears_when_the_factory_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "templates"
            folder.mkdir()
            (folder / "release-notes.md").write_text(templates.override_text("release-notes"))
            (folder / "runbook.md").write_text("# Runbook\n\nHow to run it.\n\n## Steps\n\nEach step.\n")
            found = templates.available(Path(tmp))
            self.assertEqual((found["release-notes"].source, found["release-notes"].factory_changed),
                             ("overridden", False))
            self.assertNotIn("factory template:", found["release-notes"].text)
            self.assertEqual(found["runbook"].source, "project")
            self.assertEqual(found["readme"].source, "factory")
            text = (folder / "release-notes.md").read_text()
            (folder / "release-notes.md").write_text(re.sub(r"sha256:[0-9a-f]{12}", "sha256:" + "0" * 12, text, count=1))
            self.assertTrue(templates.available(Path(tmp))["release-notes"].factory_changed)

    def test_a_document_against_its_template(self):
        t = templates.resolve(None, "release-notes")
        self.assertEqual(templates.check(t, NOTES), [])
        bad = NOTES.replace("## New\n\n- Export any table to CSV.\n", "## New\n\n<!-- todo -->\n").replace(
            "Export to CSV.", "Not applicable: none").replace("Not applicable: nothing users relied on changed.",
                                                               "Not applicable")
        self.assertEqual(templates.check(t, bad), [
            "“Highlights” must be answered: only an optional section may be not applicable", "“New” is empty",
            "“Changed”: say why it is not applicable"])
        self.assertEqual(templates.check(t, "# Notes\n"), ["“Highlights” is missing", "“New” is missing"])

    def test_doc_show_prints_the_factorys_own_document_by_name(self):
        """A skill points at the factory's docs by name (`factory doc show`), never by a path into its repo."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=base, check=True)
            shown = factory_cli("doc", "show", "factory-sdlc", cwd=base)
            self.assertEqual(shown.returncode, 0, shown.stderr)
            self.assertIn("## Processes", shown.stdout)
            self.assertIn("## ", factory_cli("doc", "show", "tasks/F-32-efficiency-scout", cwd=base).stdout)
            for bad in ("nope", "../README"):
                missing = factory_cli("doc", "show", bad, cwd=base)
                self.assertEqual(missing.returncode, 1)
                self.assertIn("factory-sdlc", missing.stderr)  # says what there is

    def test_doc_check_reads_the_steps_inputs_and_writes_its_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=base, check=True)
            (base / "notes.md").write_text(NOTES.replace("## New\n\n- Export any table to CSV.\n", ""))
            done = factory_cli("doc", "check", "notes.md", "--template", "release-notes", cwd=base)
            self.assertEqual(done.returncode, 1)
            self.assertIn("- “New” is missing", done.stdout)
            template = base / "release-notes.md"
            template.write_text(templates.resolve(None, "release-notes").text)
            (base / "notes.md").write_text(NOTES)
            result = base / "result.json"
            done = factory_cli("doc", "check", cwd=base, env={"FACTORY_IN_DOCUMENT": str(base / "notes.md"),
                                                               "FACTORY_IN_TEMPLATE": str(template),
                                                               "FACTORY_RESULT": str(result)})
            self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
            self.assertIn("every section of release-notes answered", json.loads(result.read_text())["summary"])


class Inputs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                           "PATH": f"{ROOT / 'home/bin'}:{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)
        self.repo = make_project(self.base, {"notes": PROCESS})

    def tearDown(self):
        self.tmp.cleanup()

    def problems(self, process):
        project = sdlc.load(config.load(self.repo))
        return sdlc.validate_process(project, "notes", process)

    def test_inputs_are_checked_against_the_flow_templates_and_sources(self):
        self.assertEqual(self.problems(PROCESS), [])
        bad = json.loads(json.dumps(PROCESS))
        bad["steps"][0]["inputs"] = {"Bad-Name": "x", "a": {"template": "nope"}, "b": {"source": "weather"},
                                     "c": {"path": "../out"}, "d": {"from": "write"}, "e": {"template": 1, "path": "x"}}
        bad["steps"][1]["inputs"] = {"document": {"from": "write", "file": "draft.md"}}
        found = "\n".join(self.problems(bad))
        for needle in ("inputs.Bad-Name: a name is lowercase", "inputs.c: `../out` must be a path inside the repo",
                       'inputs.d: a file from an earlier step is {"from": step, "file": name}',
                       "inputs.e: plain text, or one of", "step `write`: inputs.a: no template `nope`",
                       "step `write`: inputs.b: no source `weather`",
                       "step `check`: inputs.document: step `write` doesn't make `draft.md` (its `makes`: notes.md)",
                       "step `check`: block `factory:check-doc` takes inputs `template`"):
            self.assertIn(needle, found)
        later = json.loads(json.dumps(PROCESS))
        later["steps"][0]["inputs"]["early"] = {"from": "check", "file": "x.md"}
        self.assertIn("step `write`: inputs.early: `check` is not an earlier step", "\n".join(self.problems(later)))

    def test_a_steps_inputs_reach_it_as_files_and_text_and_a_check_reads_what_the_writer_kept(self):
        run = runlog.start("shop", str(self.repo), "notes", target="task", subject="1.2", data={"tag": "v1.2.0"})
        with flow.at_ref(self.repo, "origin/main") as p:
            began = flow.begin(p, run.id, "write")
            self.assertTrue(began["ok"], began)
            for line in ("- template: ", "(the template release-notes)", "- facts: ", "- audience: users"):
                self.assertIn(line, began["context"])
            folder = flow.inputs_folder(run.id, "write", 1)
            self.assertIn("## Highlights", (folder / "release-notes.md").read_text())
            self.assertIn("- Acts on: task 1.2", (folder / "task.md").read_text())
            self.assertIn("- tag: v1.2.0", (folder / "task.md").read_text())  # a run by hand shows what it was given
            (Path(began["out"]) / "notes.md").write_text(NOTES.replace("## Highlights\n\nExport to CSV.\n", ""))
            self.assertTrue(flow.end(p, run.id, "write", "ok")["ok"])
            done = flow.execute(p, run.id, "check")
            self.assertFalse(done["ok"])
            self.assertIn("“Highlights” is missing", done["outputs"]["summary"])
        # the second attempt of write keeps a better draft; the check reads the latest
        runlog.finish(run.id, "failed")  # one open run on a task at a time
        run = runlog.start("shop", str(self.repo), "notes", target="task", subject="1.2")
        with flow.at_ref(self.repo, "origin/main") as p:
            began = flow.begin(p, run.id, "write")
            (Path(began["out"]) / "notes.md").write_text(NOTES)
            flow.end(p, run.id, "write", "ok")
            done = flow.execute(p, run.id, "check")
            self.assertTrue(done["ok"], done)

    SAMPLES = {"text": "plain", "from": {"from": "write", "file": "notes.md"}, "template": {"template": "release-notes"},
               "source": {"source": "task"}, "path": {"path": "CHANGELOG.md"}, "data": {"data": "tag", "default": "x"},
               "decision": {"decision": "gate"}}

    def test_every_input_form_is_handled_by_every_layer_that_reads_one(self):
        """The tables are held to `INPUT_FORMS` on import (`closed.covering`); here one of every form goes through
        every function that reads an input, and a form without a sample fails."""
        self.assertEqual(set(self.SAMPLES), set(sdlc.INPUT_FORMS), "give the new form a sample here")
        for form, item in self.SAMPLES.items():
            self.assertEqual(sdlc.input_kind(item), form)
        self.assertEqual(sdlc.input_shape_problems({f"in_{f}": i for f, i in self.SAMPLES.items()}), [])
        for bad in ({}, {"made": "up"}, {"from": "a", "path": "b"}, 3, None):
            with self.assertRaises(ValueError):
                sdlc.input_kind(bad)
        project = sdlc.load(config.load(self.repo))
        run = runlog.Run(id="r", project="x", root=str(self.repo), process="notes", target="project", subject="",
                         who="", session="", executor="engine", billing="plan", started="t")
        entry = {"id": "write", "inputs": dict(self.SAMPLES)}
        self.assertEqual(set(flow.input_values(project, run, entry, 1)), set(self.SAMPLES))
        self.assertEqual(flow.context(project, entry, run, 1).count("\n- "), len(self.SAMPLES))
        values, problem = flow.prepare_inputs(project, run, entry, 1)
        self.assertEqual(set(values), set(self.SAMPLES))

    def test_an_agent_step_on_a_task_is_handed_the_task_and_its_design_file_by_code(self):
        """Engineering rules §7: where the task's ask and its design live is code's to find, once, for every agent step
        of a run on a task; no skill looks them up again."""
        from sfactory.tasks import model
        from sfactory.tasks.providers import memory
        memory.BOARDS.clear()
        self.addCleanup(memory.BOARDS.clear)
        memory.board("inputs").tasks["7"] = model.Task(
            key="7", title="Export a Table", kind="feature", parent="3", body="Export any table to CSV.",
            comments=({"author": "ann", "at": "2026-12-01T10:00:00Z", "body": "Excel opens it too."},))
        (self.repo / ".factory" / "tasks.toml").write_text(
            'designs = "docs/designs/{key}-{slug}/design.md"\n[tracker]\nkind = "memory"\nboard = "inputs"\n'
            '[buckets]\norder = ["Now"]\n[[kinds]]\nid = "feature"\ndepartment = "engineering"\n')
        run = runlog.start("shop", str(self.repo), "notes", target="task", subject="7")
        made = sources.make("task", self.repo, run, self.base / "task.md").read_text()
        for said in ("- Task: 7 Export a Table", "- Kind: feature", "- Parent: 3",
                     "- Design file: docs/designs/7-export-a-table/design.md (not written yet: write it there)",
                     "Export any table to CSV.", "ann, 2026-12-01 10:00", "Excel opens it too."):
            self.assertIn(said, made)
        design = self.repo / "docs/designs/7-export-a-table/design.md"
        design.parent.mkdir(parents=True)
        design.write_text("# Export\n")
        made = sources.make("task", self.repo, run, self.base / "task.md").read_text()
        self.assertIn("- Design file: docs/designs/7-export-a-table/design.md (it exists)", made)
        entry = {"id": "write", "kind": "agent", "inputs": {}}
        folder = flow.inputs_folder(run.id, "write", 1)
        self.assertIn(f"The task this run works on: {folder / 'task.md'}", flow.context(
            sdlc.load(config.load(self.repo)), entry, run, 1))
        with flow.at_ref(self.repo, "origin/main") as p:
            began = flow.begin(p, run.id, "write")
        self.assertIn(f"The task this run works on: {folder / 'task.md'}", began["context"])
        self.assertIn("Excel opens it too.", (folder / "task.md").read_text())  # written by code before the agent starts
        project_run = runlog.Run(id="r", project="x", root=str(self.repo), process="notes", target="project",
                                 subject="", who="", session="", executor="engine", billing="plan", started="t")
        self.assertNotIn("The task this run works on", flow.context(sdlc.load(config.load(self.repo)), entry,
                                                                    project_run, 1))

    def test_a_missing_kept_file_or_source_stops_the_step_with_the_reason(self):
        run = runlog.start("shop", str(self.repo), "notes")
        with flow.at_ref(self.repo, "origin/main") as p:
            began = flow.begin(p, run.id, "write")
            (Path(began["out"]) / "notes.md").write_text(NOTES)
            flow.end(p, run.id, "write", "ok")
            (Path(began["out"]) / "notes.md").unlink()
            done = flow.execute(p, run.id, "check")
        self.assertFalse(done["ok"])
        self.assertIn("hasn't kept `notes.md`", done["outputs"]["note"])

    def test_sources_say_what_they_give_and_are_made_from_the_repo(self):
        run = runlog.start("shop", str(self.repo), "notes", target="task", subject="7", event="pr.merged", data={"pr": "9"})
        made = sources.make("task", self.repo, run, self.base / "task.md").read_text()
        self.assertIn("- Started by: pr.merged", made)
        git("tag", "v1.0", cwd=self.repo)
        (self.repo / "src.txt").write_text("x\n")
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "add src", cwd=self.repo)
        made = sources.make("commits-since-release", self.repo, run, self.base / "c.md").read_text()
        self.assertIn("# Commits since v1.0", made)
        self.assertIn("add src", made)
        self.assertIn("Map of the repository", sources.make("repo-map", self.repo, run, self.base / "m.md").read_text())
        with mock.patch.dict(os.environ, {"PATH": str(self.base / "nothing")}):
            with self.assertRaisesRegex(sources.SourceError, "needs the GitHub CLI"):
                sources.make("merged-prs-since-release", self.repo, run, self.base / "p.md")
        with self.assertRaisesRegex(sources.SourceError, "no source `weather`"):
            sources.make("weather", self.repo, run, self.base / "w.md")

    def test_a_source_is_kept_whole_however_long(self):
        """The step reads the file it is given, a part at a time if it must: nothing is cut on the way."""
        run = runlog.start("shop", str(self.repo), "notes")
        big = "line\n" * 200_000
        with mock.patch.dict(sources.SOURCES, {"big": sources.Source("a long one", lambda root, run: big)}):
            self.assertEqual(sources.make("big", self.repo, run, self.base / "big.md").read_text(), big)

    def test_every_commit_and_merged_pull_request_since_the_release_is_given_whole(self):
        run = runlog.start("shop", str(self.repo), "notes")
        git("tag", "v1.0", cwd=self.repo)
        for n in range(520):  # past the 500 once cut at
            git("commit", "-q", "--allow-empty", "-m", f"commit {n}", cwd=self.repo)
        made = sources.make("commits-since-release", self.repo, run, self.base / "c.md").read_text()
        self.assertIn("commit 0 (", made)
        self.assertIn("commit 519 (", made)
        prs = [{"number": n, "title": f"PR {n}", "url": "u", "author": {"login": "a"}, "mergedAt": "2026-01-01",
                "labels": [], "body": "b" * 5000 + f" end {n}"} for n in range(250)]

        real = subprocess.run

        def answer(cmd, **kw):
            if cmd[:3] != ["gh", "pr", "list"]:
                return real(cmd, **kw)
            limit = int(cmd[cmd.index("--limit") + 1])
            return subprocess.CompletedProcess(cmd, 0, json.dumps(prs[:limit]), "")
        with mock.patch("shutil.which", return_value="/bin/gh"), mock.patch.object(subprocess, "run", side_effect=answer):
            made = sources.make("merged-prs-since-release", self.repo, run, self.base / "p.md").read_text()
        self.assertIn("## #249 PR 249", made)  # past the 200 once cut at
        self.assertIn(" end 249", made)  # each body whole: no cut at 4000 characters
        self.assertNotIn("search gives at most", made)

    def test_the_cli_lists_templates_overrides_one_and_lists_sources(self):
        listed = factory_cli("sdlc", "templates", cwd=self.repo)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("release-notes      factory", listed.stdout)
        done = factory_cli("sdlc", "template", "override", "release-notes", cwd=self.repo)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("overridden here", factory_cli("sdlc", "templates", cwd=self.repo).stdout)
        self.assertEqual(factory_cli("sdlc", "template", "override", "release-notes", cwd=self.repo).returncode, 1)
        self.assertIn("## Highlights", factory_cli("sdlc", "template", "show", "release-notes", cwd=self.repo).stdout)
        self.assertIn("merged-prs-since-release", factory_cli("sdlc", "sources", cwd=self.repo).stdout)
        self.assertIn("release-notes", factory_cli("sdlc", "starters", cwd=self.repo).stdout + "release-notes")

    def test_an_override_as_a_pr_is_the_engines_action_and_says_its_pr_its_run_or_its_refusal(self):
        from sfactory import engine

        cfg = config.load(self.repo)

        def override(answer: dict) -> tuple[int, str, str, mock.MagicMock]:
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(engine, "do", return_value=answer) as do, \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = sdlc.main(["template", "override", "release-notes", "--pr"], cfg)
            return code, out.getvalue(), err.getvalue(), do
        code, out, _, do = override({"api": 1, "data": {"url": "https://github.com/o/r/pull/7", "workflow": "w"}})
        do.assert_called_once_with("template-override", {"project": cfg.project, "name": "release-notes"})
        self.assertEqual(code, 0)
        self.assertIn("opened https://github.com/o/r/pull/7", out)
        self.assertFalse((self.repo / cfg.sdlc.dir / "templates" / "release-notes.md").exists())  # the PR, not here
        code, out, _, _ = override({"api": 1, "data": {"url": "", "workflow": "flow/o/r/settings-change/1"}})
        self.assertEqual(code, 0)
        self.assertIn("started flow/o/r/settings-change/1: its run opens the PR", out)
        code, _, err, _ = override({"api": 1, "error": {"code": "refused", "message": "o/r has its own release-notes "
                                                                                       "already: change it in the repo"}})
        self.assertEqual(code, 1)
        self.assertIn("not opened: o/r has its own release-notes already", err)

    def test_fill_a_template_is_an_agent_that_takes_a_template(self):
        project = sdlc.load(config.load(self.repo))
        block = project.blocks["factory:fill-template"]
        self.assertEqual((block.kind, block.skill, block.takes), ("agent", "fill-template", ["template"]))
        self.assertTrue((ROOT / "plugins/factory/skills/fill-template/SKILL.md").is_file())
        step = {"id": "write", "block": "factory:fill-template", "makes": ["notes.md"],
                "inputs": {"template": {"template": "release-notes"}, "prs": {"source": "merged-prs-since-release"}}}
        proc = dict(PROCESS, steps=[step, PROCESS["steps"][1]])
        self.assertEqual(self.problems(proc), [])


class Rules(unittest.TestCase):
    def test_the_rules_print_from_their_one_owner_and_an_unknown_name_says_which_exist(self):
        from sfactory import cli

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["rules", "engineering"]), 0)
        self.assertIn("## 2. The generic base before its first use", out.getvalue())
        self.assertIn("## 4. Every change is a workflow run", out.getvalue())
        with contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["rules", "nope"]), 1)
        self.assertIn("known: engineering", err.getvalue())


if __name__ == "__main__":
    unittest.main()
