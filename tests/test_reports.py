"""sfactory/reports: the report's data contract and who may write it, which template draws it, the locked page, the text
view and the commands (docs/designs/308-reporting-to-the-principal)."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import overlay, status  # noqa: E402
from sfactory.reports import cli, layout, model, page, text  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "reports"
STARTER = (ROOT / "plugins" / "factory" / "reports" / "default.html").read_text()


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


class Folder(unittest.TestCase):
    """A reports folder of its own: outputs live beside the run log, so FACTORY_RUNS_DB moves them."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(self.tmp / "runs.db")})
        env.start()
        self.addCleanup(env.stop)
        self.path = model.path_of("task", "300")


class Contract(unittest.TestCase):
    def test_every_sample_report_holds(self):
        for name in ("live", "failed", "design"):
            with self.subTest(name):
                self.assertEqual(model.check(fixture(name)), [])

    def test_a_state_must_be_a_word_the_factory_has_a_shape_for(self):
        r = fixture("live")
        r["states"][0]["word"] = "great"
        self.assertTrue(any("not a status word" in p for p in model.check(r)))
        self.assertTrue(all(w in status.STATUSES for w in ("done", "failed", "waiting", "planned", "running")))

    def test_a_bare_number_or_hash_in_text_is_refused_but_the_folded_details_may_hold_them(self):
        for said in ("see #300", "build f8e51bc41abf failed"):
            r = fixture("live")
            r["words"] = said
            with self.subTest(said):
                self.assertTrue(any("bare number or hash" in p for p in model.check(r)))
        r = fixture("live")
        r["details"] = [{"k": "Build", "v": "f8e51bc41abf and #306"}]
        self.assertEqual(model.check(r), [])
        r["words"] = "Restart “Backlog page alignment” (a task, tag shown beside it)."
        self.assertEqual(model.check(r), [])

    def test_a_measured_failure_is_known_not_unknown(self):
        r = fixture("live")
        for bad in ("5 engine tests still fail", "3 errors in the sandbox", "12 tests failed"):
            r["unknown"] = [bad]
            with self.subTest(bad):
                self.assertTrue(any("is known, not unknown" in p for p in model.check(r)))
        r["unknown"] = ["Whether a replay of the workflow change passes"]
        self.assertEqual(model.check(r), [])

    def test_a_figure_with_a_number_says_compared_to_what(self):
        r = fixture("live")
        r["figures"] = [{"label": "Tests", "value": "439"}]
        self.assertTrue(any("compared to what" in p for p in model.check(r)))
        r["figures"] = [{"label": "Tests", "value": "439", "compare": {"kind": "before", "value": "318"}}]
        self.assertEqual(model.check(r), [])
        r["figures"] = [{"label": "Stage", "value": "Live"}]
        self.assertEqual(model.check(r), [])

    def test_a_missing_usual_is_null_and_the_shapes_of_the_blocks_are_checked(self):
        r = fixture("failed")
        self.assertIsNone(r["timeline"]["rows"][2]["usual"])
        self.assertEqual(model.check(r), [])
        r["timeline"]["rows"][0]["usual"] = "6"
        self.assertTrue(any("never 0 for missing" in p for p in model.check(r)))
        r = fixture("live")
        r["parts"]["edges"][0]["to"] = "nobody"
        self.assertTrue(any("parts.edges" in p for p in model.check(r)))
        r = fixture("live")
        r["stages"]["at"] = 99
        self.assertTrue(any(p.startswith("stages") for p in model.check(r)))

    def test_decisions_need_unique_options_one_recommendation_and_a_known_status(self):
        r = fixture("failed")
        r["decisions"][0]["options"][1]["key"] = "A"
        self.assertTrue(any("unique keys" in p for p in model.check(r)))
        r = fixture("failed")
        r["decisions"][0]["options"][1]["recommended"] = True
        self.assertTrue(any("at most one option is recommended" in p for p in model.check(r)))
        r = fixture("failed")
        r["decisions"][0]["status"] = "maybe"
        self.assertTrue(model.check(r))

    def test_an_assistant_adds_words_a_mechanism_or_a_list_never_an_engine_fact_or_a_decision(self):
        r = fixture("live")
        for kind in ("proof", "decisions", "stages", "timeline"):
            r["extra"] = [{"key": "q1", "kind": kind, "title": "t", "data": {}}]
            with self.subTest(kind):
                self.assertTrue(any("never an engine fact or a decision" in p for p in model.check(r)))
        r["extra"] = [{"key": "q1", "kind": "words", "title": "Why", "data": "Because."}]
        self.assertEqual(model.check(r), [])
        r["extra"] = [{"key": f"q{i}", "kind": "words", "title": "t", "data": "x"} for i in range(9)]
        self.assertTrue(any("at most" in p for p in model.check(r)))

    def test_the_size_limits_and_unknown_blocks_are_refused(self):
        r = fixture("live")
        r["words"] = "x" * (model.LIMITS["words"] + 1)
        self.assertTrue(any("words: over" in p for p in model.check(r)))
        r = fixture("live")
        r["secret"] = 1
        self.assertTrue(any("not a block of the contract" in p for p in model.check(r)))
        self.assertTrue(model.check([]) and model.check({"schema": 2}))


class Writers(Folder):
    CREATE = ("task", "300", "Backlog page alignment")

    def test_a_writer_changes_only_the_blocks_it_owns(self):
        model.set_block(self.path, "assistant", "words", "Plain words.", create=self.CREATE)
        model.set_block(self.path, "engine", "details", [{"k": "Run", "v": "x"}])
        for owner, block in (("assistant", "proof"), ("assistant", "stages"), ("engine", "words"), ("engine", "decisions")):
            with self.subTest(f"{owner} writes {block}"), self.assertRaisesRegex(model.ReportError, "is written by the"):
                model.set_block(self.path, owner, block, {})
        with self.assertRaisesRegex(model.ReportError, "is not a block"):
            model.set_block(self.path, "assistant", "answer", {})

    def test_a_change_that_breaks_the_contract_writes_nothing(self):
        model.set_block(self.path, "assistant", "words", "Plain.", create=self.CREATE)
        before = self.path.read_text()
        with self.assertRaises(model.ReportError):
            model.set_block(self.path, "assistant", "words", "see #300")
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_no_report_and_no_create_is_an_error_not_an_empty_file(self):
        with self.assertRaisesRegex(model.ReportError, "no report"):
            model.set_block(self.path, "assistant", "words", "x")
        self.assertFalse(self.path.exists())

    def test_two_writers_changing_different_blocks_both_land(self):
        model.set_block(self.path, "assistant", "words", "start", create=self.CREATE)
        errors = []

        def engine():
            try:
                for i in range(25):
                    model.set_block(self.path, "engine", "details", [{"k": "n", "v": str(i)}])
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        def assistant():
            try:
                for i in range(25):
                    model.set_block(self.path, "assistant", "words", f"words {i}")
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=engine), threading.Thread(target=assistant)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        report = model.read(self.path)
        self.assertEqual((errors, report["words"], report["details"][0]["v"]), ([], "words 24", "24"))

    def test_an_assistant_rewriting_the_asks_never_changes_what_was_answered(self):
        model.set_block(self.path, "assistant", "decisions", fixture("failed")["decisions"], create=self.CREATE)
        model.apply_answer(self.path, "next", option="A")
        again = copy.deepcopy(fixture("failed")["decisions"])
        again[0]["question"] = "Reworded?"
        report = model.set_block(self.path, "assistant", "decisions", again)
        self.assertEqual((report["decisions"][0]["status"], report["decisions"][0]["answer"]["option"], report["decisions"][0]["question"]),
                         ("answered", "A", "Reworded?"))
        forged = copy.deepcopy(fixture("failed")["decisions"])
        forged[0]["id"] = "new"
        forged[0]["status"], forged[0]["answer"] = "answered", {"option": "A", "who": "you"}
        with self.assertRaisesRegex(model.ReportError, "only an answer records one"):
            model.set_block(self.path, "assistant", "decisions", forged)


class Answers(Folder):
    def setUp(self):
        super().setUp()
        model.set_block(self.path, "assistant", "decisions", fixture("failed")["decisions"], create=("task", "300", "Backlog page alignment"))

    def ask(self):
        return model.read(self.path)["decisions"][0]

    def test_one_answer_by_option_and_a_second_is_refused_with_who_gave_the_first(self):
        model.apply_answer(self.path, "next", option="A", who="you")
        self.assertEqual(self.ask()["status"], "answered")
        with self.assertRaisesRegex(model.ReportError, "already answered by you"):
            model.apply_answer(self.path, "next", option="C", who="a flow")

    def test_not_now_leaves_the_question_open_and_it_can_be_answered_later(self):
        model.apply_answer(self.path, "next", option="D")
        self.assertEqual(self.ask()["status"], "left-open")
        model.apply_answer(self.path, "next", option="A")
        self.assertEqual(self.ask()["status"], "answered")

    def test_the_principals_own_words_are_kept_apart_and_capped(self):
        model.apply_answer(self.path, "next", words="  start it, but after the review step is fixed ")
        a = self.ask()["answer"]
        self.assertEqual((a["option"], a["words"]), ("", "start it, but after the review step is fixed"))
        with self.assertRaisesRegex(model.ReportError, "cannot be taken back"):  # an assistant may already be acting on words
            model.undo_answer(self.path, "next")
        with self.assertRaisesRegex(model.ReportError, "already answered"):
            model.apply_answer(self.path, "next", words="and again")
        with self.assertRaisesRegex(model.ReportError, "over 2000"):
            model.apply_answer(self.path, "next", words="x" * 2001)

    def test_nothing_to_answer_with_an_unknown_ask_an_unknown_option_or_no_words(self):
        for kwargs, said in (({"ask_id": "zzz", "option": "A"}, "no decision"), ({"ask_id": "next", "option": "Z"}, "no option"),
                             ({"ask_id": "next"}, "answer with an option or with your own words")):
            with self.subTest(said), self.assertRaisesRegex(model.ReportError, said):
                model.apply_answer(self.path, **kwargs)

    def test_an_answer_can_be_taken_back_inside_its_window_and_not_after_it_or_when_irreversible(self):
        model.apply_answer(self.path, "next", option="A", now=1000.0)
        model.undo_answer(self.path, "next", now=1000.0 + model.UNDO_SECONDS)
        self.assertEqual((self.ask()["status"], self.ask()["answer"]), ("open", None))
        model.apply_answer(self.path, "next", option="A", now=1000.0)
        with self.assertRaisesRegex(model.ReportError, "too late"):
            model.undo_answer(self.path, "next", now=1000.0 + model.UNDO_SECONDS + 1)
        with self.assertRaisesRegex(model.ReportError, "nothing to take back"):
            model.undo_answer(self.path, "zzz")

    def test_a_question_for_more_is_its_own_record_and_an_assistants_answer_replaces_not_adds(self):
        model.add_question(self.path, "Show me the code change")
        q = model.read(self.path)["asks_for_more"][0]
        self.assertEqual((q["id"], q["status"]), ("q1", "open"))
        model.answer_question(self.path, "q1", {"kind": "words", "title": "The change", "data": "Four files."})
        model.answer_question(self.path, "q1", {"kind": "words", "title": "The change", "data": "Five files."})
        r = model.read(self.path)
        self.assertEqual(([b["data"] for b in r["extra"]], r["asks_for_more"][0]["status"]), (["Five files."], "answered"))
        with self.assertRaisesRegex(model.ReportError, "no question"):
            model.answer_question(self.path, "q9", {"kind": "words", "title": "t", "data": "x"})
        with self.assertRaisesRegex(model.ReportError, "1 to 2000"):
            model.add_question(self.path, "   ")

    def test_an_answer_to_a_question_cannot_be_an_engine_fact(self):
        model.add_question(self.path, "What does it cost?")
        with self.assertRaisesRegex(model.ReportError, "never an engine fact"):
            model.answer_question(self.path, "q1", {"kind": "proof", "title": "Fabricated", "data": {}})


class Choosing(Folder):
    def project(self) -> Path:
        project = self.tmp / "sdlc"
        (project / "reports").mkdir(parents=True)
        return project

    def test_the_names_a_report_could_be_drawn_by_come_from_its_state_then_its_stage(self):
        self.assertEqual(layout.names_for(fixture("failed")), ["failed", "build", "default"])
        self.assertEqual(layout.names_for(fixture("design")), ["waiting", "design", "default"])
        self.assertEqual(layout.names_for(fixture("live")), ["waiting", "live", "default"])  # the most urgent state decides
        self.assertEqual(layout.names_for({"subject": {}}), ["default"])

    def test_the_first_name_with_a_file_draws_it_and_a_project_beats_the_factory(self):
        project = self.project()
        self.assertEqual(layout.choose(project, fixture("failed")).path.parent, layout.FACTORY_REPORTS)
        (project / "reports" / "failed.html").write_text(STARTER)
        self.assertEqual(layout.choose(project, fixture("failed")).path, project / "reports" / "failed.html")
        (project / "reports" / "default.html").write_text(STARTER)
        self.assertEqual(layout.choose(project, fixture("design")).path, project / "reports" / "default.html")

    def test_a_template_that_fails_the_lint_is_never_used_and_the_page_says_which_it_skipped(self):
        project = self.project()
        (project / "reports" / "failed.html").write_text("<script>fetch('/x'); window.REPORT</script>")
        found, skipped = layout.usable(project, fixture("failed"))
        self.assertEqual(found.path.parent, layout.FACTORY_REPORTS)
        self.assertEqual(len(skipped), 1)
        self.assertIn("failed.html", skipped[0])

    def test_the_starter_is_clean_and_each_refused_thing_is_named(self):
        self.assertEqual(layout.lint(STARTER), [])
        refused = {
            "<form action=x>": "form", "<iframe src=a>": "iframe", "<script src=\"a.js\"></script>": "script loaded",
            "<img src=\"https://x/y.png\">": "address", "body{background:url(https://x/y)}": "address", "@import 'a';": "@import",
            "fetch('/x')": "network call", "new XMLHttpRequest()": "network call", "new WebSocket('ws://x')": "network call",
            "navigator.sendBeacon('x')": "network call", "eval('1')": "eval", "document.cookie": "storage", "localStorage.x": "storage",
            "window.open('x')": "way out", "top.location": "way out", "<meta http-equiv=refresh>": "meta", "<base href=x>": "base", "import('x')": "dynamic import",
        }
        for snippet, said in refused.items():
            with self.subTest(snippet):
                problems = layout.lint(f"REPORT {snippet}")
                self.assertTrue(any(said in p for p in problems), problems)
        self.assertTrue(any("never reads the report" in p for p in layout.lint("<p>hi</p>")))
        self.assertTrue(any("KB" in p for p in layout.lint("REPORT" + "x" * layout.MAX_BYTES)))
        self.assertEqual(layout.lint("REPORT parent.postMessage(1,'*')"), [])  # the one door out is not refused

    def test_a_name_that_would_never_be_chosen_is_flagged_with_the_nearest_one(self):
        project = self.project()
        (project / "reports" / "faild.html").write_text(STARTER)
        (project / "reports" / "waiting.html").write_text(STARTER)
        (project / "reports" / "quarterly.html").write_text(STARTER)
        said = "\n".join(layout.name_problems(project))
        self.assertIn("faild.html: no state or stage is called `faild`", said)
        self.assertIn("did you mean `failed`?", said)
        self.assertIn("quarterly.html", said)
        self.assertNotIn("waiting.html", said)


class Page(unittest.TestCase):
    def render(self, name="failed", template=STARTER, **kw):
        return page.render(fixture(name), template, **kw)

    def test_the_template_runs_in_a_locked_frame_with_no_network_and_no_way_back_to_the_host(self):
        out = self.render()
        self.assertIn('sandbox="allow-scripts"', out)
        for forbidden in ("allow-same-origin", "allow-forms", "allow-popups", "allow-top-navigation"):
            self.assertNotIn(forbidden, out)
        self.assertEqual(out.count("Content-Security-Policy"), 2)  # the host's, and the page's inside the frame
        for needed in ("default-src &#x27;none&#x27;", "form-action &#x27;none&#x27;", "frame-src about:"):
            self.assertIn(needed, out)
        self.assertNotIn("connect-src", out)  # nothing may connect anywhere

    def test_the_host_listens_to_its_own_frame_and_nobody_else_and_never_trusts_a_message_for_what_to_say(self):
        self.assertIn("ev.source !== frame.contentWindow", page.HOST_JS)
        self.assertIn("m.source !== \"report\"", page.HOST_JS)
        self.assertIn("textContent", page.HOST_JS)
        self.assertNotIn("innerHTML", page.HOST_JS)  # what a message says is never put in as markup
        self.assertIn("find(m.ask)", page.HOST_JS)  # the confirm text comes from the report's own option, not from the message

    def test_data_cannot_close_the_script_or_the_attribute_it_sits_in(self):
        r = fixture("live")
        r["finding"] = "</script><script>alert(1)</script> <!-- \"quote\" & \u2028"
        out = page.render(r, STARTER)
        self.assertNotIn("</script><script>alert(1)", out)
        self.assertNotIn("<!-- \"quote\"", out)
        self.assertIn("\\u003c/script\\u003e", out)
        self.assertEqual(out.count("<script"), out.count("</script>"))

    def test_the_host_draws_the_decision_line_the_stale_notice_and_the_skipped_file_whatever_the_template_does(self):
        bare = "<main>REPORT draws nothing at all</main>"
        out = self.render("failed", bare, skipped=["failed.html: it has a form tag"])
        host = out.split('<iframe')[0]
        self.assertIn("1 decision waits for you", host)
        self.assertIn("What now?", host)
        self.assertIn("Not refreshed for 41 minutes", host)
        self.assertIn("Skipped failed.html", host)
        model.apply_answer_to = None  # nothing in the module state changes between renders
        done = fixture("failed")
        done["decisions"][0].update(status="answered", answer={"option": "A", "who": "you", "at": 1.0})
        self.assertNotIn("waits for you", page.render(done, bare).split("<iframe")[0])

    def test_states_arrive_with_their_shape_and_word_from_the_one_vocabulary(self):
        data = page.enrich(fixture("failed"), mode="standalone")
        self.assertEqual((data["states"][0]["glyph"], data["states"][0]["label"]), ("✕", "Failed"))
        self.assertEqual(data["states"][1]["glyph"], status.status("waiting").glyph)
        self.assertEqual(page.enrich(fixture("live"))["parts"]["nodes"][0]["glyph"], "✓")

    def test_a_report_that_breaks_the_contract_or_a_template_that_fails_the_lint_is_refused(self):
        bad = fixture("live")
        bad["words"] = "see #300"
        with self.assertRaisesRegex(model.ReportError, "bare number"):
            page.render(bad, STARTER)
        with self.assertRaisesRegex(model.ReportError, "form tag"):
            page.render(fixture("live"), "REPORT <form>")

    def test_a_template_with_its_own_doctype_does_not_nest_a_second_one(self):
        out = self.render(template="<!DOCTYPE html><html><body>REPORT</body></html>")
        framed = out.split('srcdoc="')[1].split('"')[0]
        self.assertEqual(framed.lower().count("&lt;!doctype"), 1)

    def test_every_sample_draws_with_the_starter(self):
        for name in ("live", "failed", "design"):
            with self.subTest(name):
                self.assertIn("<iframe", self.render(name))


class Terminal(unittest.TestCase):
    def test_each_state_is_a_shape_and_a_word_and_the_title_comes_before_the_tag(self):
        out = text.render(fixture("failed"))
        self.assertTrue(out.startswith("Backlog page alignment  [task-300]"))
        self.assertIn("[✕ FAILED       ] Failed at Complete", out)
        self.assertIn("[◆ WAITS FOR YOU] Needs you:", out)
        self.assertIn("▲ slower than usual", out)
        self.assertIn("no usual yet", out)
        self.assertIn("A  Start it again  (recommended)", out)
        self.assertNotIn("\x1b[", out)  # no colour is assumed

    def test_an_answered_decision_reads_back_the_option_by_name(self):
        r = fixture("failed")
        r["decisions"][0].update(status="answered", answer={"option": "A", "who": "you", "at": 1.0})
        self.assertIn("Answered: Start it again", text.render(r))

    def test_every_sample_renders(self):
        for name in ("live", "failed", "design"):
            self.assertIn("Decision:", text.render(fixture(name)))


class Commands(Folder):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "repo"
        (self.root / ".factory").mkdir(parents=True)
        self.cfg = types.SimpleNamespace(root=self.root, sdlc=types.SimpleNamespace(dir=".factory"))

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv), self.cfg)
        return code, out.getvalue(), err.getvalue()

    def test_write_show_render_and_check_a_report(self):
        words = self.tmp / "w.txt"
        words.write_text("A few plain words.")
        self.assertEqual(self.run_cli("write", "task-300", "words", "--file", str(words), "--create", "Backlog page alignment")[0], 0)
        code, out, _ = self.run_cli("show", "task-300")
        self.assertEqual(code, 0)
        self.assertIn("A few plain words.", out)
        target = self.tmp / "page.html"
        code, out, _ = self.run_cli("render", "task-300", "-o", str(target))
        self.assertEqual(code, 0)
        self.assertIn("default.html", out)
        self.assertIn('sandbox="allow-scripts"', target.read_text())
        code, out, _ = self.run_cli("check", "task-300")
        self.assertEqual((code, "fine" in out), (0, True))

    def test_an_assistant_cannot_write_an_engine_block_from_the_command_line(self):
        facts = self.tmp / "f.json"
        facts.write_text(json.dumps({"bars": [], "facts": []}))
        code, _, err = self.run_cli("write", "task-300", "proof", "--file", str(facts), "--create", "x")
        self.assertEqual(code, 1)
        self.assertIn("written by the engine", err)

    def test_a_missing_report_is_said_not_a_traceback(self):
        code, _, err = self.run_cli("show", "task-999")
        self.assertEqual((code, "no report for task-999" in err), (1, True))
        self.assertEqual(self.run_cli("show", "nonsense")[0], 1)

    def test_add_a_template_checks_it_names_it_and_flags_a_name_nothing_will_use(self):
        good = self.tmp / "failed.html"
        good.write_text(STARTER)
        code, out, _ = self.run_cli("template", "add", str(good))
        self.assertEqual(code, 0)
        self.assertTrue((self.root / ".factory" / "reports" / "failed.html").is_file())
        typo = self.tmp / "faild.html"
        typo.write_text(STARTER)
        _, out, _ = self.run_cli("template", "add", str(typo))
        self.assertIn("did you mean `failed`?", out)
        bad = self.tmp / "bad.html"
        bad.write_text("REPORT <form>")
        code, _, err = self.run_cli("template", "add", str(bad))
        self.assertEqual((code, "cannot be a template" in err), (1, True))

    def test_override_copies_the_factorys_file_with_its_marker_and_refuses_to_overwrite(self):
        code, out, _ = self.run_cli("template", "override", "default")
        self.assertEqual(code, 0)
        copy_ = self.root / ".factory" / "reports" / "default.html"
        self.assertTrue(copy_.read_text().startswith("<!-- factory report template: default sha256:"))
        self.assertEqual(self.run_cli("template", "override", "default")[0], 1)
        self.assertEqual(self.run_cli("template", "override", "nope")[0], 1)
        _, out, _ = self.run_cli("template", "list")
        self.assertIn("overridden", out)

    def test_check_with_no_subject_lints_every_template_and_fails_on_a_bad_one(self):
        self.assertEqual(self.run_cli("check")[0], 0)
        folder = self.root / ".factory" / "reports"
        folder.mkdir()
        (folder / "failed.html").write_text("REPORT fetch('/x')")
        code, out, _ = self.run_cli("check")
        self.assertEqual((code, "network call" in out), (1, True))


@unittest.skipUnless(shutil.which("node"), "node is needed to run the starter template's script")
class StarterRuns(unittest.TestCase):
    """The starter's own script runs against each sample report, in a stand-in page, without an error."""

    HARNESS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8"), report = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const script = src.match(/<script>([\s\S]*)<\/script>/)[1];
const app = { innerHTML: "", listeners: {}, addEventListener(e, f) { this.listeners[e] = f; }, querySelector() { return null; }, querySelectorAll() { return []; } };
const sent = [];
global.window = { REPORT: report, reportHost: { answer: (...a) => sent.push(["answer", ...a]), ask: t => sent.push(["ask", t]) }, matchMedia: () => ({ matches: false, addEventListener() {} }), addEventListener() {} };
global.document = { getElementById: id => id === "app" ? app : { value: "" }, querySelectorAll: () => [] };
new Function(script)();
const h = app.innerHTML;
const click = (data) => app.listeners.click({ target: { closest: () => ({ dataset: data, id: data.id || "" }) } });
click({ ask: "x", opt: "A" }); click({ q: "Why?" });
console.log(JSON.stringify({ len: h.length, h1: (h.match(/<h1>([^<]*)<\/h1>/) || [])[1], cards: (h.match(/class="card"/g) || []).length,
  rail: h.includes('class="rail"'), tl: h.includes('class="tl"'), svgs: (h.match(/<svg/g) || []).length, bad: /undefined|NaN|\[object/.test(h), sent }));
"""

    def run_node(self, name):
        harness = Path(tempfile.mkdtemp()) / "h.js"
        harness.write_text(self.HARNESS)
        enriched = page.enrich(fixture(name), mode="desk")
        data = Path(tempfile.mkdtemp()) / "r.json"
        data.write_text(json.dumps(enriched))
        done = subprocess.run(["node", str(harness), str(ROOT / "plugins" / "factory" / "reports" / "default.html"), str(data)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_each_sample_draws_its_finding_and_its_blocks_without_an_error(self):
        live, failed, design = (self.run_node(n) for n in ("live", "failed", "design"))
        self.assertEqual(live["h1"], "The agent sandbox fix is live. One task waits for your restart.")
        self.assertTrue(live["rail"] and not live["tl"] and live["svgs"] >= 2)  # the mechanism has two layouts
        self.assertTrue(failed["rail"] and failed["tl"])  # the timeline appears only when there are steps
        self.assertEqual(failed["cards"], 5)  # four options and "Something else"
        self.assertEqual(design["cards"], 4)
        for r in (live, failed, design):
            self.assertFalse(r["bad"])
            self.assertEqual(r["sent"], [["answer", "x", "A", ""], ["ask", "Why?"]])  # a click reaches the host only as a message


if __name__ == "__main__":
    unittest.main()
