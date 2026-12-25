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

from sfactory import brief, config, flow, outputs, runlog, sdlc  # noqa: E402
from test_flow import git, make_project  # noqa: E402

BRIEF_TEXTS = {"summary": "Adds export to CSV.", "architecture": "Not applicable", "risks": "- a large table is slow",
               "choices": "- used the standard csv module",
               "form": {"Verdict": "Approve.", "What it changes": "Export.", "Must change": "Nothing.",
                        "Tests": "One test."}}
# the client's real output format (`claude -p --output-format json`): the reply is the envelope's "result"
ENVELOPE = {"type": "result", "is_error": False, "permission_denials": [], "total_cost_usd": 0.01,
            "result": "Here is the brief:\n" + json.dumps(BRIEF_TEXTS)}
FAKE_AGENT = f"""#!/bin/sh
printf 'call %s\\n' "$(echo "$*" | tr '\\n' ' ' | tail -c 60)" >> "$AGENT_LOG"
cat <<'JSON'
{json.dumps(ENVELOPE)}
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
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                           "AGENT_LOG": str(self.log),
                                           "PATH": f"{ROOT / 'home/bin'}:{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)
        toml = (f'[verify]\ncommands = ["true"]\n[agent]\ncommand = ["{agent}", "{{prompt}}"]\nresult = "claude-json"\n'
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
        self.assertEqual(list(catalog.views), ["summary", "documents", "mockup", "scope", "architecture", "stored_data",
                                               "blast_radius", "code_diff", "tests_ci", "risks", "choices", "cost"])
        self.assertEqual({v["group"] for v in catalog.views.values()}, set(sdlc.VIEW_GROUPS))
        self.assertEqual([s["name"] for s in catalog.review_sets.values()],
                         ["Quick look", "Document review", "Design review", "Code review", "Draft", "Everything"])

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

    def test_the_first_sentence_is_what_the_text_says_not_its_headings(self):
        text = "Task 311 (flow quality-fix), in plain words.\n\n## Summary\n\nWhat the run changed: two **documents** only."
        self.assertEqual(brief.first_sentence(text), "Two documents only.")
        self.assertEqual(brief.first_sentence("```\ncode\n```\nNot applicable."), "")
        long = "Saving opens the pull request itself, which breaks the rule. " + "word " * 100
        self.assertEqual(brief.first_sentence(long), "Saving opens the pull request itself, which breaks the rule.")

    def test_with_no_report_or_summary_the_case_leads_with_the_file_under_review(self):
        files = [{"name": "draft.md", "text": "# Show all flows\n\nThe task."}]
        found = brief.case(self.waiting_run(), {"views": [], "files": files})
        self.assertEqual(found["headline"], "Show all flows")

    def test_deliverables_title_the_documents_and_count_the_other_changes(self):
        rec = {"outputs": [], "files": [{"path": f"src/f{i}.py"} for i in range(10)]}
        kept = [{"name": "design.md", "from": "design", "seq": 2, "path": "p"}]
        docs = [{"path": "docs/d/design.md", "title": "Design", "kind": "text", "bytes": 9}]
        with mock.patch.object(brief, "record", return_value=rec), mock.patch.object(brief, "_kept", return_value=kept), \
                mock.patch.object(brief, "written_files", return_value=docs):
            got = brief.deliverables(mock.Mock(), mock.Mock(id="r1"))
        self.assertEqual(got, {"kept": [{"name": "design.md", "from": "design", "seq": 2}], "documents": docs,
                               "other": 10})

    def test_documents_are_found_by_kind_titled_and_opened_from_the_record_never_by_name(self):
        run = self.waiting_run()
        with flow.at_ref(self.repo, "origin/main") as p:
            d = self.repo / "docs" / "designs" / "7-x"
            d.mkdir(parents=True)
            (d / "design.md").write_text("# The export design\n\nIt adds CSV.\n")
            (d / "anything-else.md").write_text("no heading here\n")
            (d / "mockup.html").write_text("<p>screen</p>")
            git("add", "-A", cwd=self.repo)
            git("commit", "-qm", "docs", cwd=self.repo)
            rec = brief.record(run)
            head = git("rev-parse", "HEAD", cwd=self.repo).strip()
            rec = {**rec, "head": head, "files": [{"path": f"docs/designs/7-x/{n}", "kind": "docs", "added": 1,
                                                     "removed": 0} for n in ("design.md", "anything-else.md",
                                                                             "mockup.html")]}
            found = {f["path"]: f for f in brief.written_files(run, rec)}
            self.assertEqual(found["docs/designs/7-x/design.md"]["title"], "The export design")
            self.assertEqual(found["docs/designs/7-x/anything-else.md"]["title"], "Anything else")
            self.assertEqual(found["docs/designs/7-x/mockup.html"]["kind"], "page")
            view = brief._documents(rec, run)
            self.assertEqual([i["path"] for i in view["items"]],
                             ["docs/designs/7-x/design.md", "docs/designs/7-x/anything-else.md"])  # text only
            self.assertIn("The export design (docs/designs/7-x/design.md)", view["text"])
            mock_up = brief._mockup([], rec, run)  # a mockup written in the repo is a mockup
            self.assertEqual([i["name"] for i in mock_up["items"]], ["Mockup"])
            with mock.patch.object(brief, "record", return_value=rec):
                self.assertIn(b"screen", brief.changed_file(run, "docs/designs/7-x/mockup.html"))
                self.assertIsNone(brief.changed_file(run, "../../etc/passwd"))  # only what the record lists
                self.assertIsNone(brief.changed_file(run, "src/export.py"))

    def test_a_check_that_failed_then_passed_in_one_attempt_shows_only_its_last_state(self):
        run = runlog.Run("r", "p", "/r", "f", "task", "7", "cli", "", "session", "plan", "now")
        run.steps = [runlog.StepRow(seq=1, step="design", attempt=1, model="", begun="now", result="ok"),
                     runlog.StepRow(seq=2, step="design", attempt=2, model="", begun="now", result="ok")]
        hooks = [{"seq": 1, "phase": "after", "name": "the design is there", "code": 1},
                 {"seq": 1, "phase": "after", "name": "the design is there", "code": 0},  # the agent fixed it
                 {"seq": 2, "phase": "after", "name": "the design is there", "code": 2}]  # another attempt: its own
        with mock.patch.object(runlog, "hooks", return_value=hooks):
            text = brief._tests_ci({"files": []}, run, [{"id": "design", "kind": "agent", "name": "Design"}])["text"]
        self.assertEqual(text.splitlines(), ["- the design is there (after design): passed",
                                             "- the design is there (after design, attempt 2): failed (exit 2)"])

    def test_the_written_pass_reads_the_clients_reply_not_its_envelope(self):
        run = self.waiting_run()
        with flow.at_ref(self.repo, "origin/main") as p:
            made = brief.build(p, run, "approve", records=None)
        summary = {v["id"]: v for v in made["views"]}["summary"]
        self.assertEqual((summary["text"], summary.get("pending")), ("Adds export to CSV.", None))

    def test_what_a_decision_shows_falls_back_from_step_to_project_to_quick_look(self):
        project = self.project()
        entry = {"review": {"set": "design"}}
        self.assertEqual(sdlc.effective_review(project, entry)["views"],
                         ["summary", "documents", "mockup", "scope", "architecture", "risks", "choices"])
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

    def test_the_writer_reads_the_whole_change_inline_when_it_fits_its_models_window(self):
        run = self.waiting_run()
        long = "".join(f"+# line {n}\n" for n in range(5000))  # past the 60 KB the patch was once cut at
        with flow.at_ref(self.repo, "origin/main") as p, mock.patch.object(brief, "_patch", return_value=long):
            rec, kept = brief.record(run), brief._kept(p, run)
            prompt = brief._prompt(p, run, rec, kept, None)
        self.assertEqual(p.catalog.windows["haiku"], (1_000_000, 128_000))  # the catalog's one owner of the fact
        self.assertIn("# line 4999", prompt)  # the patch whole: no cut at 60 KB
        self.assertIn("Export to CSV.", prompt)  # notes.md, kept by build
        self.assertNotIn("cut at", prompt)

    def test_what_does_not_fit_is_given_as_a_path_and_size_the_stat_first(self):
        run = self.waiting_run()
        with flow.at_ref(self.repo, "origin/main") as p:
            rec, kept = brief.record(run), brief._kept(p, run)
            p.catalog.windows["haiku"] = (len(brief._prompt(p, run, rec, kept, None).encode()) - 1, 0)
            prompt = brief._prompt(p, run, rec, kept, None)
        self.assertIn("src/export.py", prompt)  # the stat: what changed, always inline
        patch = outputs.root() / run.id / "brief-change.diff"
        self.assertIn(f"The whole patch is in {patch} (", prompt)
        self.assertIn("import csv", patch.read_text())
        self.assertNotIn("```diff", prompt)
        self.assertIn("Read what you need of it", prompt)

    def test_the_writer_runs_on_the_catalogs_cheap_model_whatever_a_project_adds(self):
        run = self.waiting_run()
        with flow.at_ref(self.repo, "origin/main") as p:
            p.catalog.models = [*p.catalog.models, "projects-own"]
            brief.build(p, run, "approve", records=None)
        self.assertIn(f"--model {p.catalog.cheap_model}", self.log.read_text())

    def test_a_file_the_decision_lists_but_the_run_did_not_keep_is_said_missing_not_blank(self):
        run = self.waiting_run()
        with flow.at_ref(self.repo, "origin/main") as p, mock.patch.object(brief, "_kept", return_value=[]):
            made = brief.build(p, run, "approve", write=False, records=None)
        self.assertTrue(made["files"][0]["missing"])
        self.assertIn("== notes.md from build: not kept in this run ==", brief.text(made))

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

    def reported_run(self):
        """A run that waits for its approval with a report page: the report step's page and picture, another step's
        mockup, and the finding."""
        process = {**PROCESS, "steps": [
            {**PROCESS["steps"][0], "makes": ["mockup.html"]},
            {"id": "report", "block": "repo:build", "makes": ["brief.html"]},
            {**PROCESS["steps"][2], "exits": {"changes": "build", "rejected": "end"},
             "review": {"set": "design", "files": [{"from": "report", "file": "brief.html"}]}}]}
        base = self.base / "reported"
        base.mkdir()
        repo = make_project(base, {"ship": process}, (self.repo / ".factory.toml").read_text())
        run = runlog.start("shop", str(repo), "ship", target="task", subject="2.1")
        with flow.at_ref(repo, "origin/main") as p:
            for step, files in (("build", {"mockup.html": "<p>screen</p>"}),
                                ("report", {"brief.html": "<p>page</p>", "chart.png": "png",
                                            "finding.txt": "Approve the CSV export.\n"})):
                out = Path(flow.begin(p, run.id, step)["out"])
                for name, body in files.items():
                    (out / name).write_text(body)
                self.assertTrue(flow.end(p, run.id, step, "ok")["ok"])
            runlog.begin(run.id, "approve")
            run = runlog.get(run.id)
            return run, brief.build(p, run, "approve", write=False, records=None)

    def test_a_report_page_leads_with_its_finding_and_is_not_a_mockup(self):
        run, made = self.reported_run()
        self.assertEqual(made["finding"], "Approve the CSV export.")
        self.assertEqual(brief.case(run, made)["finding"], "Approve the CSV export.")
        mockup = {v["id"]: v for v in made["views"]}["mockup"]
        self.assertEqual([(i["from"], i["name"]) for i in mockup["items"]], [("build", "mockup.html")])
        printed = brief.text(made)
        self.assertLess(printed.index("Approve the CSV export."), printed.index("== The change =="))
        self.assertIn(f"== brief.html from report: open {made['files'][0]['path']} ==", printed)
        older = {k: v for k, v in made.items() if k != "finding"}  # a brief kept before the finding was in it
        self.assertEqual(brief.text(older), printed.replace("Approve the CSV export.\n\n", "", 1))

    def test_with_only_a_summary_there_is_no_finding(self):
        run = self.waiting_run()
        with flow.at_ref(self.repo, "origin/main") as p:
            made = brief.build(p, run, "approve", records=None)
        case = brief.case(run, made)
        self.assertEqual((made["finding"], case["finding"], case["headline"]), ("", "", "Adds export to CSV."))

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

    def test_a_revisions_kept_file_is_shown_once_in_the_place_of_the_work_it_revises(self):
        """#456: a `revise-write` that resumes `write` keeps a new incident.md: the brief and the deliverables show
        its text once, as write's; `revised` is the revision's summary, "" before it."""
        process = {"name": "Incident", "description": "Write, approve or revise.", "runs_in": ["session"],
                   "triggers": [{"manual": True}], "steps": [
                       {"id": "write", "block": "repo:build", "stage": "Write", "makes": ["incident.md"]},
                       {"id": "approve", "block": "factory:approve",
                        "exits": {"revise": "revise-write", "changes": "write", "rejected": "end"},
                        "review": {"set": "document", "files": [{"from": "write", "file": "incident.md"}]}},
                       {"id": "revise-write", "block": "repo:build", "side": True, "resume": "write",
                        "instructions": flow.REVISE_ONLY, "exits": {"ok": "approve"}}]}
        base = self.base / "revised"
        base.mkdir()
        repo = make_project(base, {"incident": process}, (self.repo / ".factory.toml").read_text())
        run_id = runlog.start("shop", str(repo), "incident", target="task", subject="9").id
        with flow.at_ref(repo, "origin/main") as p:
            out = Path(flow.begin(p, run_id, "write")["out"])
            (out / "incident.md").write_text("# Outage\n\nThe first draft.\n")
            self.assertTrue(flow.end(p, run_id, "write", "ok")["ok"])
            runlog.begin(run_id, "approve")
            self.assertEqual(brief.revised(p, runlog.get(run_id), "approve"), "")  # no revision yet
            flow.answer(p, run_id, "approve", "revise", who="desk", person=True, note="Name the root cause.")
            self.assertEqual(brief.revised(p, runlog.get(run_id), "approve"), "")  # asked for, not yet done
            self.assertEqual(flow.advance(p, runlog.get(run_id))["step"]["id"], "revise-write")
            out = Path(flow.begin(p, run_id, "revise-write")["out"])
            (out / "incident.md").write_text("# Outage\n\nThe root cause was the expired certificate.\n")
            outputs.result_path(out).write_text(json.dumps({"summary": "Named the root cause."}))
            self.assertTrue(flow.end(p, run_id, "revise-write", "ok")["ok"])
            self.assertEqual(flow.advance(p, runlog.get(run_id))["step"]["id"], "approve")
            runlog.begin(run_id, "approve")
            run = runlog.get(run_id)
            made = brief.build(p, run, "approve", write=False, records=None)
            got = brief.deliverables(p, run)
        revision = next(s.seq for s in run.steps if s.step == "revise-write")
        self.assertEqual([(f["from"], f["name"], f["seq"], f["text"]) for f in made["files"]],
                         [("write", "incident.md", revision, "# Outage\n\nThe root cause was the expired certificate.\n")])
        printed = brief.text(made)
        self.assertEqual(printed.count("== incident.md from write =="), 1)
        self.assertNotIn("The first draft.", printed)
        self.assertEqual(got["kept"], [{"name": "incident.md", "from": "write", "seq": revision}])
        self.assertEqual((made["revised"], brief.revised(p, run, "approve")),
                         ("Named the root cause.", "Named the root cause."))
        self.assertEqual(brief.case(run, made)["revised"], "Named the root cause.")
        flow.answer(p, run_id, "approve", "approved", who="desk", person=True)
        self.assertEqual(brief.revised(p, runlog.get(run_id), "approve"), "")  # answered since: nothing new to say

    def test_unticked_boxes(self):
        with flow.at_ref(self.repo, "origin/main") as p:
            self.assertEqual(brief.unticked(p, "ship", "approve", "approved", {0}), ["No rule of the repository is broken"])
            self.assertEqual(brief.unticked(p, "ship", "approve", "approved", {0, 1}), [])
            self.assertEqual(brief.unticked(p, "ship", "approve", "rejected", set()), [])
            self.assertEqual(brief.unticked(p, "ship", "approve", "approved", True), [])


if __name__ == "__main__":
    unittest.main()
