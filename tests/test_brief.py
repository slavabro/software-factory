"""What you see (D-31 step 5): the views and starting sets in the catalog, the `review` setting and .factory.toml
[review], the brief (fact views from the record, written views from one agent pass per head commit), `factory brief`,
`factory inbox` and the form's boxes before Approve. The agent is a stand-in that logs its calls.
Run: python3 -m unittest discover -s tests"""

import json
import os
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

from sfactory import brief, config, flow, runlog, sdlc  # noqa: E402
from test_flow import git, make_project  # noqa: E402

FAKE_AGENT = """#!/bin/sh
printf 'call %s\n' "$(echo "$*" | tr '\n' ' ' | tail -c 60)" >> "$AGENT_LOG"
cat <<'JSON'
Here is the brief:
{"summary": "Adds export to CSV.", "architecture": "Not applicable", "risks": "- a large table is slow",
 "choices": "- used the standard csv module",
 "form": {"Verdict": "Approve.", "What it changes": "Export.", "Must change": "Nothing.", "Tests": "One test."}}
JSON
"""
PROCESS = {
    "name": "Ship", "description": "Build, check, decide.", "runs_in": ["session"], "triggers": [{"manual": True}],
    "steps": [
        {"id": "build", "block": "repo:build", "stage": "Build", "makes": ["notes.md"]},
        {"id": "check", "block": "factory:verify"},
        {"id": "approve", "block": "factory:approve", "exits": {"changes": "build", "rejected": "end"},
         "review": {"set": "code", "files": [{"from": "build", "file": "notes.md"}], "form": "pr-review"}},
    ],
}


class Brief(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        agent = self.base / "agent"
        agent.write_text(FAKE_AGENT)
        agent.chmod(0o755)
        self.log = self.base / "agent.log"
        env = mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(self.base / "state" / "runs.db"),
                                           "AGENT_LOG": str(self.log),
                                           "PATH": f"{ROOT / 'home/bin'}:{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)
        toml = (f'[verify]\ncommands = ["true"]\n[agent]\ncommand = ["{agent}", "{{prompt}}"]\n'
                '[review]\nset = "quick"\n')
        self.repo = make_project(self.base, {"ship": PROCESS}, toml)

    def tearDown(self):
        self.tmp.cleanup()

    def project(self):
        return sdlc.load(config.load(self.repo))

    def waiting_run(self):
        run = runlog.start("shop", str(self.repo), "ship", target="task", subject="2.1")
        with flow.at_ref(self.repo, "origin/main") as p:
            began = flow.begin(p, run.id, "build")
            (self.repo / "src").mkdir()
            (self.repo / "src/export.py").write_text("import csv\n\ndef export(rows):\n    return rows\n")
            (self.repo / "tests").mkdir()
            (self.repo / "tests/test_export.py").write_text("def test_export():\n    assert True\n")
            (self.repo / "db").mkdir()
            (self.repo / "db/001_export.sql").write_text("CREATE TABLE export(id int);\n")
            (Path(began["out"]) / "notes.md").write_text("# Notes\n\nExport to CSV.\n")
            (Path(began["out"]) / "mockup.html").write_text("<p>export</p>")
            flow.end(p, run.id, "build", "ok")
            self.assertTrue(flow.execute(p, run.id, "check")["ok"])
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "approve")
        runlog.begin(run.id, "approve")
        return runlog.get(run.id)

    def test_the_catalog_lists_the_views_and_starting_sets(self):
        catalog = self.project().catalog
        self.assertEqual(list(catalog.views), ["summary", "mockup", "architecture", "stored_data", "blast_radius",
                                               "code_diff", "tests_ci", "risks", "choices", "cost"])
        self.assertEqual({v["group"] for v in catalog.views.values()}, set(sdlc.VIEW_GROUPS))
        self.assertEqual([s["name"] for s in catalog.review_sets.values()],
                         ["Quick look", "Document review", "Design review", "Code review", "Everything"])

    def test_review_and_the_projects_defaults_are_checked(self):
        bad = json.loads(json.dumps(PROCESS))
        bad["steps"][2]["review"] = {"set": "huge", "views": ["summary", "gossip"], "detail": "medium",
                                     "files": [{"from": "check", "file": "notes.md"}], "form": "nope", "colour": 1}
        found = "\n".join(sdlc.validate_process(self.project(), "ship", bad))
        for needle in ("review.colour: unknown", "review.set: `huge` is not a starting set",
                       "review.views: a list of views", "review.detail: short or everything",
                       "review.files: step `check` doesn't make `notes.md`", "review.form: no template `nope`"):
            self.assertIn(needle, found)
        (self.repo / ".factory.toml").write_text('[review]\nset = "big"\nform = "gone"\n')
        errors = "\n".join(sdlc.check(config.load(self.repo)).errors)
        self.assertIn("[review].set: `big` is not a starting set", errors)
        self.assertIn("[review] form: no template `gone`", errors)
        (self.repo / ".factory.toml").write_text('[review]\ndetail = 3\n')
        with self.assertRaisesRegex(config.ConfigError, "review.detail must be str"):
            config.load(self.repo)

    def test_glance_quotes_the_first_line_of_the_views_that_apply(self):
        def view(name, text, applies=True, **more):
            return {"name": name, "text": text, "applies": applies, **more}
        shown = {"views": [view("A", "## Adds export\nmore"), view("B", "", False), view("C", "", pending="not written"),
                           view("D", "3 files"), view("E", "x"), view("F", "y")]}
        self.assertEqual(brief.glance(shown), [{"name": "A", "text": "Adds export"}, {"name": "D", "text": "3 files"},
                                              {"name": "E", "text": "x"}])
        self.assertEqual(brief.glance(None), [])

    def test_deliverables_name_the_kept_files_and_changed_paths(self):
        rec = {"outputs": [], "files": [{"path": f"f{i}"} for i in range(10)]}
        kept = [{"name": "design.md", "from": "design", "seq": 2, "path": "p"}]
        with mock.patch.object(brief, "record", return_value=rec), mock.patch.object(brief, "_kept", return_value=kept):
            got = brief.deliverables(mock.Mock(id="r1"))
        self.assertEqual(got["kept"], [{"name": "design.md", "from": "design", "seq": 2}])
        self.assertEqual((len(got["changed"]), got["more"]), (brief.CHANGED_SHOWN, 2))

    def test_what_a_decision_shows_falls_back_from_step_to_project_to_quick_look(self):
        project = self.project()
        entry = {"review": {"set": "design"}}
        self.assertEqual(sdlc.effective_review(project, entry)["views"],
                         ["summary", "mockup", "architecture", "risks", "choices"])
        self.assertEqual(sdlc.effective_review(project, {})["set_name"], "Quick look")  # .factory.toml [review]
        self.assertEqual(sdlc.effective_review(project, {"review": {"views": ["cost", "summary"]}})["views"],
                         ["summary", "cost"])  # in the catalog's order

    def test_the_brief_shows_facts_written_views_files_and_the_form(self):
        run = self.waiting_run()
        with flow.at_ref(self.repo, "origin/main") as p:
            made = brief.build(p, run, "approve", records=None)
            views = {v["id"]: v for v in made["views"]}
            self.assertEqual(list(views), ["summary", "stored_data", "blast_radius", "code_diff", "tests_ci", "risks",
                                           "cost"])
            self.assertEqual(views["summary"]["text"], "Adds export to CSV.")
            self.assertIn("3 files (1 code · 1 test · 1 schema), +7 −0 lines", views["blast_radius"]["text"])
            self.assertIn("src/export.py", views["code_diff"]["text"])
            self.assertNotIn("```diff", views["code_diff"]["text"])  # short: the stat only
            self.assertIn("CREATE TABLE export", views["stored_data"]["text"])
            self.assertIn("Tests changed (1): `tests/test_export.py`", views["tests_ci"]["text"])
            self.assertIn("- Check: ok\n- true (a command of check): passed", views["tests_ci"]["text"])
            self.assertFalse(views["cost"]["applies"])  # no usage records: nothing to show
            self.assertEqual(made["files"][0]["text"], "# Notes\n\nExport to CSV.\n")
            self.assertEqual(made["form"]["sections"][0], {"title": "Verdict", "answer": "Approve."})
            self.assertEqual(made["form"]["boxes"], ["Tests cover the change", "No rule of the repository is broken"])
            self.assertEqual(made["answer"], f"factory sdlc run answer {run.id} approve OUTCOME --repo {self.repo}")
            # the written pass ran once for this head commit; asking again reads what it kept
            brief.build(p, run, "approve", records=None)
            self.assertEqual(len(self.log.read_text().splitlines()), 1)
            self.assertIn("--model haiku", self.log.read_text())
            printed = brief.text(made)
            for needle in ("Approve · Ship · shop · 2.1", "== The change ==", "## Summary\nAdds export to CSV.",
                           "== notes.md from build ==", "[ ] Tests cover the change", "## Cost: doesn't apply"):
                self.assertIn(needle, printed)
            facts = brief.build(p, run, "approve", write=False, records=None)
            self.assertIn("written when the brief is built", {v["id"]: v for v in facts["views"]}["summary"]["pending"])

    def test_with_the_spend_switch_off_the_brief_is_built_without_its_agent_pass_and_says_so(self):
        run = self.waiting_run()
        with flow.at_ref(self.repo, "origin/main") as p:
            made = brief.build(p, run, "approve", write=False, unwritten=brief.SPEND_OFF, records=None)
        self.assertFalse(self.log.exists() and self.log.read_text().strip())  # no agent ran
        self.assertEqual(made["written"], brief.SPEND_OFF)
        self.assertEqual({v["id"]: v for v in made["views"]}["summary"]["pending"], brief.SPEND_OFF)
        self.assertIn("blast_radius", {v["id"] for v in made["views"] if v["applies"]})  # the facts are all there

    def test_everything_shows_the_whole_diff_and_the_mockup(self):
        run = self.waiting_run()
        with flow.at_ref(self.repo, "origin/main") as p:
            p.processes["ship"]["steps"][2]["review"] = {"set": "everything"}
            made = brief.build(p, run, "approve", records=None)
        views = {v["id"]: v for v in made["views"]}
        self.assertIn("```diff", views["code_diff"]["text"])
        self.assertIn("+def export(rows):", views["code_diff"]["text"])
        self.assertEqual([i["name"] for i in views["mockup"]["items"]], ["mockup.html"])
        self.assertFalse(views["architecture"]["applies"])  # the agent said "Not applicable"

    def test_the_terminal_prints_the_brief_lists_the_inbox_and_asks_for_the_boxes(self):
        run = self.waiting_run()
        factory = str(ROOT / "home/bin/factory")
        done = subprocess.run([factory, "brief", run.id], cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Code review (short)", done.stdout)
        self.assertTrue(brief.path_for(run.id, "approve").is_file())  # kept, for when the checkout is gone
        inbox = json.loads(subprocess.run([factory, "inbox", "--json"], cwd=self.base, capture_output=True,
                                          text=True).stdout)
        self.assertEqual([(i["run"], i["step"], i["step_name"]) for i in inbox], [(run.id, "approve", "Approve")])
        refused = subprocess.run([factory, "sdlc", "run", "answer", run.id, "approve", "approved"], cwd=self.repo,
                                 capture_output=True, text=True)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("tick every box of the form before you approve (then --ticked): Tests cover the change",
                      refused.stderr)
        sent_back = subprocess.run([factory, "sdlc", "run", "answer", run.id, "approve", "changes"], cwd=self.repo,
                                   capture_output=True, text=True)
        self.assertEqual(sent_back.returncode, 0, sent_back.stderr)  # only Approve needs the boxes
        self.assertEqual(runlog.get(run.id).steps[-1].step, "approve")

    def test_a_run_with_no_checkout_shows_the_brief_kept_when_it_started_waiting(self):
        run = self.waiting_run()
        with flow.at_ref(self.repo, "origin/main") as p:
            brief.save(brief.build(p, run, "approve", write=False, records=None))
        folder = self.base / "light-run"  # a light run's own folder: no checkout in it
        folder.mkdir()
        runlog.set_root(run.id, str(folder))
        done = subprocess.run([str(ROOT / "home/bin/factory"), "brief", run.id], cwd=self.base, capture_output=True,
                              text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Approve · Ship · shop", done.stdout)

    def test_unticked_boxes(self):
        with flow.at_ref(self.repo, "origin/main") as p:
            self.assertEqual(brief.unticked(p, "ship", "approve", "approved", {0}), ["No rule of the repository is broken"])
            self.assertEqual(brief.unticked(p, "ship", "approve", "approved", {0, 1}), [])
            self.assertEqual(brief.unticked(p, "ship", "approve", "rejected", set()), [])
            self.assertEqual(brief.unticked(p, "ship", "approve", "approved", True), [])


if __name__ == "__main__":
    unittest.main()
