"""sfactory/reports: the report's data contract and who may write it, which template draws it, the locked page, the text
view and the commands (docs/designs/308-reporting-to-the-principal)."""

from __future__ import annotations

import contextlib
import copy
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import cli as factory_cli  # noqa: E402
from sfactory import overlay, status  # noqa: E402
from sfactory.reports import cli, layout, model, page, text  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "reports"
PROJECT = "local/demo"
STARTER = (ROOT / "plugins" / "factory" / "reports" / "default.html").read_text()


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def need_node() -> None:
    """Node runs the pages' own scripts. Where it is missing the test is skipped, except in CI, where it must be there."""
    if not shutil.which("node"):
        if os.environ.get("CI"):
            raise AssertionError("node is needed in CI: the report page's scripts are run by it")
        raise unittest.SkipTest("node is needed to run the report page's scripts")


class Folder(unittest.TestCase):
    """A reports folder of its own: outputs live beside the run log, so FACTORY_RUNS_DB moves them."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(self.tmp / "runs.db")})
        env.start()
        self.addCleanup(env.stop)
        self.path = model.path_of(PROJECT, "task", "300")


class Contract(unittest.TestCase):
    def test_every_sample_report_holds(self):
        for name in ("live", "failed", "design"):
            with self.subTest(name):
                self.assertEqual(model.check(fixture(name)), [])

    def test_a_state_must_be_a_word_the_factory_has_a_shape_for(self):
        r = fixture("live")
        r["states"][0]["word"] = "great"
        self.assertTrue(any("not a status word" in p for p in model.check(r)))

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

    def test_the_shapes_of_the_blocks_are_checked(self):
        r = fixture("failed")
        self.assertIsNone(r["timeline"]["rows"][2]["usual"])  # a missing usual is null
        self.assertEqual(model.check(r), [])
        r["timeline"]["rows"][0]["usual"] = "6"
        self.assertTrue(any("never 0 for missing" in p for p in model.check(r)))
        r = fixture("failed")
        r["timeline"]["total"] = 0
        self.assertTrue(any(p.startswith("timeline") for p in model.check(r)))
        r = fixture("live")
        r["parts"]["edges"][0]["to"] = "nobody"
        self.assertTrue(any("parts.edges" in p for p in model.check(r)))
        r = fixture("live")
        r["stages"]["at"] = 99
        self.assertTrue(any(p.startswith("stages") for p in model.check(r)))

    def test_decisions_need_unique_options_one_recommendation_a_known_status_a_safe_id_and_a_typed_undo(self):
        def broken(mutate):
            r = fixture("failed")
            mutate(r["decisions"][0])
            return model.check(r)
        self.assertTrue(any("unique keys" in p for p in broken(lambda a: a["options"][1].update(key="A"))))
        self.assertTrue(any("at most one option is recommended" in p for p in broken(lambda a: a["options"][1].update(recommended=True))))
        self.assertTrue(broken(lambda a: a.update(status="maybe")))
        self.assertTrue(any("letters, digits, dashes" in p for p in broken(lambda a: a.update(id='x"]y'))))
        self.assertTrue(any("`undo` is true or false" in p for p in broken(lambda a: a["options"][0].update(undo="yes"))))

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

    def test_context_is_what_a_reader_needs_to_follow_without_remembering_anything(self):
        r = fixture("live")
        self.assertEqual(model.check(r), [])
        for mutate, said in ((lambda c: c.update(about=""), "context.about"), (lambda c: c.update(terms=[{"term": "x"}]), "context.terms"),
                             (lambda c: c.update(terms=[{"term": "a", "meaning": "b"}] * 41), "context.terms"),
                             (lambda c: c["built"].update(pieces=[{"name": "x"}]), "context.built"), (lambda c: c.update(extra=1), "{about, terms, built}")):
            broken = fixture("live")
            mutate(broken["context"])
            with self.subTest(said):
                self.assertTrue(any(said in p for p in model.check(broken)), model.check(broken))
        r["context"]["about"] = "See #300 for the history."
        self.assertTrue(any("bare number" in p for p in model.check(r)))
        r = fixture("live")
        r["context"]["built"]["pieces"][0]["where"] = "docs/designs/308-reporting/design.md f8e51bc41abf"  # a place may hold paths and hashes
        self.assertEqual(model.check(r), [])
        r["decisions"][0]["why"] = "x" * 1501
        self.assertTrue(any("`why`" in p for p in model.check(r)))

    def test_the_size_limits_and_unknown_blocks_are_refused(self):
        r = fixture("live")
        r["words"] = "x" * (model.LIMITS["words"] + 1)
        self.assertTrue(any("words: over" in p for p in model.check(r)))
        r = fixture("live")
        r["secret"] = 1
        self.assertTrue(any("not a block of the contract" in p for p in model.check(r)))
        self.assertTrue(model.check([]) and model.check({"schema": 2}))


class Where(Folder):
    def test_two_projects_with_a_task_300_each_have_their_own_report(self):
        a, b = model.path_of("owner/one", "task", "300"), model.path_of("owner/two", "task", "300")
        self.assertNotEqual(a, b)
        model.set_block(a, "assistant", "words", "one", create=("task", "300", "A"))
        model.set_block(b, "assistant", "words", "two", create=("task", "300", "B"))
        self.assertEqual((model.read(a)["words"], model.read(b)["words"]), ("one", "two"))
        with self.assertRaisesRegex(model.ReportError, "belongs to a project"):
            model.path_of("", "task", "300")
        with self.assertRaisesRegex(model.ReportError, "not a project id"):  # a report has a home only under a real `owner/repo`
            model.path_of("demo", "task", "300")

    def test_a_subject_is_a_word_and_a_safe_key(self):
        for kind, key in (("Task", "1"), ("task", "../x"), ("task", ""), ("task", "a b")):
            with self.subTest((kind, key)), self.assertRaises(model.ReportError):
                model.path_of(PROJECT, kind, key)


class Writers(Folder):
    CREATE = ("task", "300", "Backlog page alignment")

    def test_several_blocks_of_one_owner_land_in_one_write_or_none_do(self):
        model.set_blocks(self.path, "engine", {"states": [{"word": "done", "text": "Done"}], "details": [{"k": "a", "v": "b"}]}, create=self.CREATE)
        self.assertEqual(model.read(self.path)["states"][0]["word"], "done")
        before = self.path.read_text()
        with self.assertRaisesRegex(model.ReportError, "written by the assistant"):
            model.set_blocks(self.path, "engine", {"details": [{"k": "x", "v": "y"}], "words": "not mine"})
        self.assertEqual(self.path.read_text(), before)  # the engine's valid block was not half-written
        model.set_blocks(self.path, "engine", {"details": None})  # None takes a block away
        self.assertNotIn("details", model.read(self.path))

    def test_a_writer_changes_only_the_blocks_it_owns(self):
        model.set_block(self.path, "assistant", "words", "Plain words.", create=self.CREATE)
        model.set_block(self.path, "engine", "details", [{"k": "Run", "v": "x"}])
        for block, owner in model.OWNER.items():
            wrong = "engine" if owner == "assistant" else "assistant"
            with self.subTest(f"{wrong} writes {block}"), self.assertRaisesRegex(model.ReportError, "is written by the"):
                model.set_block(self.path, wrong, block, {})

    def test_what_is_not_a_block_cannot_be_written_as_one(self):
        model.set_block(self.path, "assistant", "words", "x", create=self.CREATE)
        for name in ("answer", "stale", "asks_for_more", "subject", "schema", "updated"):
            with self.subTest(name), self.assertRaisesRegex(model.ReportError, "is not a block"):
                model.set_block(self.path, "engine", name, "x")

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

    def test_a_report_that_cannot_be_read_is_never_replaced_by_an_empty_one(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not json")
        with self.assertRaisesRegex(model.ReportError, "cannot be read"):
            model.set_block(self.path, "assistant", "words", "x", create=self.CREATE)
        self.assertEqual(self.path.read_text(), "{not json")

    def test_a_second_writer_waits_for_the_first_so_both_land(self):
        """Forced overlap: the first writer holds the report open while the second starts. Without the lock the second reads
        the old report and its write erases the first's block."""
        model.set_block(self.path, "assistant", "words", "start", create=self.CREATE)
        inside, release = threading.Event(), threading.Event()

        def slow(report):
            inside.set()
            release.wait(5)
            report["details"] = [{"k": "first", "v": "wrote"}]

        first = threading.Thread(target=lambda: model.update(self.path, slow))
        first.start()
        self.assertTrue(inside.wait(5))
        second = threading.Thread(target=lambda: model.set_block(self.path, "assistant", "words", "second"))
        second.start()
        time.sleep(0.2)  # the second is now waiting on the lock, not racing the first
        release.set()
        first.join(5)
        second.join(5)
        report = model.read(self.path)
        self.assertEqual((report["words"], report["details"]), ("second", [{"k": "first", "v": "wrote"}]))

    def test_an_answered_decision_cannot_be_reworded_removed_or_given_other_options_by_an_assistant(self):
        model.set_block(self.path, "assistant", "decisions", fixture("failed")["decisions"], create=self.CREATE)
        model.apply_answer(self.path, "next", option="A")
        asks = fixture("failed")["decisions"]
        reworded = copy.deepcopy(asks)
        reworded[0]["question"] = "Reworded?"
        relabelled = copy.deepcopy(asks)
        relabelled[0]["options"][0]["label"] = "Something else entirely"
        dropped_option = copy.deepcopy(asks)
        dropped_option[0]["options"].pop(0)
        for name, new, said in (("rewording", reworded, "cannot be reworded"), ("a changed option", relabelled, "cannot be reworded"),
                                ("a dropped option", dropped_option, "cannot be reworded"), ("removing it", [], "cannot be removed")):
            with self.subTest(name), self.assertRaisesRegex(model.ReportError, said):
                model.set_block(self.path, "assistant", "decisions", new)
        kept = model.read(self.path)["decisions"][0]
        self.assertEqual((kept["status"], kept["answer"]["option"], kept["question"]), ("answered", "A", "What now?"))

    def test_an_assistant_may_change_an_open_ask_withdraw_it_and_add_new_ones_but_not_forge_an_answer(self):
        model.set_block(self.path, "assistant", "decisions", fixture("failed")["decisions"], create=self.CREATE)
        changed = copy.deepcopy(fixture("failed")["decisions"])
        changed[0]["question"] = "Reworded while still open?"
        model.set_block(self.path, "assistant", "decisions", changed)
        changed[0]["status"] = "withdrawn"
        model.set_block(self.path, "assistant", "decisions", changed)
        self.assertEqual(model.read(self.path)["decisions"][0]["status"], "withdrawn")
        forged = copy.deepcopy(changed)
        forged.append({**copy.deepcopy(changed[0]), "id": "new", "status": "answered", "answer": {"option": "A", "who": "you"}})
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

    def test_the_principals_own_words_are_kept_apart_capped_free_of_the_reference_rule_and_final(self):
        model.apply_answer(self.path, "next", words="  same as #300, after the review step is fixed ")  # their words, their numbers
        a = self.ask()["answer"]
        self.assertEqual((a["option"], a["words"]), ("", "same as #300, after the review step is fixed"))
        with self.assertRaisesRegex(model.ReportError, "cannot be taken back"):  # an assistant may already be acting on words
            model.undo_answer(self.path, "next")
        with self.assertRaisesRegex(model.ReportError, "already answered"):
            model.apply_answer(self.path, "next", words="and again")
        model.undo_answer  # noqa: B018 — the function exists; the refusal above is its rule
        fresh = model.path_of(PROJECT, "task", "301")
        model.set_block(fresh, "assistant", "decisions", fixture("failed")["decisions"], create=("task", "301", "Other"))
        with self.assertRaisesRegex(model.ReportError, "over 2000"):
            model.apply_answer(fresh, "next", words="x" * 2001)

    def test_nothing_to_answer_with_an_unknown_ask_an_unknown_option_or_no_words(self):
        for kwargs, said in (({"ask_id": "zzz", "option": "A"}, "no decision"), ({"ask_id": "next", "option": "Z"}, "no option"),
                             ({"ask_id": "next"}, "answer with an option or with your own words")):
            with self.subTest(said), self.assertRaisesRegex(model.ReportError, said):
                model.apply_answer(self.path, **kwargs)

    def test_an_answer_can_be_taken_back_inside_its_window_only_and_only_where_its_option_allows(self):
        model.apply_answer(self.path, "next", option="A", now=1000.0)
        model.undo_answer(self.path, "next", now=1000.0 + model.UNDO_SECONDS)
        self.assertEqual((self.ask()["status"], self.ask()["answer"]), ("open", None))
        model.apply_answer(self.path, "next", option="A", now=1000.0)
        with self.assertRaisesRegex(model.ReportError, "too late"):
            model.undo_answer(self.path, "next", now=1000.0 + model.UNDO_SECONDS + 1)
        with self.assertRaisesRegex(model.ReportError, "nothing to take back"):
            model.undo_answer(self.path, "zzz")
        fresh = model.path_of(PROJECT, "task", "302")
        model.set_block(fresh, "assistant", "decisions", fixture("failed")["decisions"], create=("task", "302", "Other"))
        model.apply_answer(fresh, "next", option="C", now=1000.0)  # "Drop the task": undo is false
        with self.assertRaisesRegex(model.ReportError, "cannot be taken back"):
            model.undo_answer(fresh, "next", now=1000.0)

    def test_a_decision_answered_by_someone_else_is_its_own_status_and_closes_the_buttons(self):
        model.record_answered_elsewhere(self.path, "next", option="A", who="a flow", now=5.0)
        self.assertEqual((self.ask()["status"], self.ask()["answer"]["who"]), ("answered-elsewhere", "a flow"))
        with self.assertRaisesRegex(model.ReportError, "already answered by a flow"):
            model.apply_answer(self.path, "next", option="B")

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

    def test_questions_are_capped_where_their_answers_are(self):
        for i in range(model.LIMITS["extra_blocks"]):
            model.add_question(self.path, f"question {i}")
        with self.assertRaisesRegex(model.ReportError, "at most 8 questions"):
            model.add_question(self.path, "one more")

    def test_an_answer_to_a_question_cannot_be_an_engine_fact(self):
        model.add_question(self.path, "What does it cost?")
        with self.assertRaisesRegex(model.ReportError, "never an engine fact"):
            model.answer_question(self.path, "q1", {"kind": "proof", "title": "Fabricated", "data": {}})

    def test_only_the_reports_own_rules_and_the_flows_that_call_them_reach_the_principals_functions(self):
        """No face in sfactory/ answers for the principal: the four functions are reached only inside sfactory/reports (rule 9)."""
        names = re.compile(r"\b(?:apply_answer|undo_answer|add_question|answer_question|record_answered_elsewhere)\b")
        outside = [str(p.relative_to(ROOT)) for p in (ROOT / "plugins" / "factory" / "sfactory").rglob("*.py")
                   if "reports" not in p.relative_to(ROOT / "plugins" / "factory" / "sfactory").parts and names.search(p.read_text())]
        self.assertEqual(outside, [])


class Choosing(Folder):
    def project(self) -> Path:
        project = self.tmp / "sdlc"
        (project / "reports").mkdir(parents=True)
        return project

    def test_the_names_a_report_could_be_drawn_by_come_from_its_most_urgent_state_then_its_stage(self):
        self.assertEqual(layout.names_for(fixture("failed")), ["failed", "build", "default"])
        self.assertEqual(layout.names_for(fixture("design")), ["waiting", "design", "default"])
        self.assertEqual(layout.names_for(fixture("live")), ["waiting", "live", "default"])
        self.assertEqual(layout.names_for({"subject": {}}), ["default"])

    def test_urgency_follows_the_tone_the_status_vocabulary_gives_each_state(self):
        for words, expect in ((["done", "failed"], "failed"), (["failed", "waiting"], "failed"), (["done", "waiting"], "waiting"),
                              (["done", "running"], "running"), (["done"], "done"), (["running", "waiting"], "waiting"), ([], "")):
            with self.subTest(words):
                self.assertEqual(layout.primary_state({"states": [{"word": w, "text": "x"} for w in words]}), expect)
        self.assertEqual(set(layout.TONES), {status.NEGATIVE, status.ATTENTION, status.INFO, status.NEUTRAL})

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

    def test_a_template_that_is_not_text_is_skipped_not_a_crash(self):
        project = self.project()
        (project / "reports" / "failed.html").write_bytes(b"\xff\xfe REPORT \x80\x81")
        found, _ = layout.usable(project, fixture("failed"))
        self.assertIsNotNone(found)

    def test_the_starter_is_clean_and_each_refused_thing_is_named(self):
        self.assertEqual(layout.lint(STARTER), [])
        refused = {
            "<form action=x>": "form", "<iframe src=a>": "iframe", "<script src=\"a.js\"></script>": "script loaded",
            "<img src=\"https://x/y.png\">": "address", "body{background:url(https://x/y)}": "address", "@import 'a';": "@import",
            "fetch('/x')": "network call", "fetch ('/x')": "network call", "new XMLHttpRequest()": "network call",
            "new WebSocket('ws://x')": "network call", "navigator.sendBeacon('x')": "network call", "eval('1')": "eval",
            "new Function('x')": "eval", "document.cookie": "storage", "localStorage.x": "storage", "window.open('x')": "way out",
            "top.location": "way out", "top ['location']": "way out", "<meta http-equiv=refresh>": "meta", "<base href=x>": "base",
            "import('x')": "dynamic import", "<FORM action=x>": "form", "location = 'x'": "way out",
        }
        for snippet, said in refused.items():
            with self.subTest(snippet):
                problems = layout.lint(f"REPORT {snippet}")
                self.assertTrue(any(said in p for p in problems), problems)
        self.assertTrue(any("never reads the report" in p for p in layout.lint("<p>hi</p>")))
        self.assertTrue(any("KB" in p for p in layout.lint("REPORT" + "x" * layout.MAX_BYTES)))

    def test_ordinary_text_and_the_one_door_out_are_not_refused(self):
        for snippet in ("it is at the top. Then more", "the parent. Each", "Function (the heading)", "parent.postMessage(1,'*')",
                        "background:url(data:image/png;base64,AAAA)", "a fetch of the data is not made", "location.hash is read-only here",
                        "if (a === b) {}", "x.location == 'y'"):
            with self.subTest(snippet):
                self.assertEqual(layout.lint(f"REPORT {snippet}"), [])

    def test_what_the_lint_cannot_see_is_stopped_by_the_box_not_the_lint(self):
        """Text built at run time slips past any pattern: `window['fe'+'tch']` is not refused. That is by design: the lint is for
        the author, the wall is the frame (no network at all, no same-origin, a CSP with no connect-src), tested in `Page`."""
        self.assertEqual(layout.lint("REPORT window['fe'+'tch']('/x')"), [])
        self.assertNotIn("connect-src", page.CSP)
        self.assertIn("default-src 'none'", page.CSP)

    def test_a_name_that_would_never_be_chosen_is_flagged_with_the_nearest_one(self):
        project = self.project()
        for name in ("faild", "waiting", "quarterly"):
            (project / "reports" / f"{name}.html").write_text(STARTER)
        said = "\n".join(layout.name_problems(project, stages=set()))
        self.assertIn("faild.html: no state or stage is called `faild`", said)
        self.assertIn("did you mean `failed`?", said)
        self.assertIn("quarterly.html", said)
        self.assertNotIn("waiting.html", said)

    def test_a_stage_a_report_here_uses_is_a_name_that_will_be_chosen(self):
        project = self.project()
        (project / "reports" / "quarterly.html").write_text(STARTER)
        model.set_block(self.path, "engine", "stages", {"items": ["Plan", "Quarterly", "Done"], "at": 1, "failed": False, "note": ""},
                        create=("task", "300", "x"))
        self.assertEqual(layout.seen_stages(), {"plan", "quarterly", "done"})
        self.assertNotIn("quarterly.html", "\n".join(layout.name_problems(project)))


class Page(unittest.TestCase):
    def render(self, name="failed", template=STARTER, **kw):
        return page.render(fixture(name), template, **kw)

    @staticmethod
    def frame_of(out: str) -> str:
        return html.unescape(out.split('srcdoc="')[1].split('"></iframe>')[0])

    def test_the_template_runs_in_a_locked_frame_with_no_network_and_no_way_back_to_the_host(self):
        out = self.render()
        tag = re.search(r"<iframe[^>]*>", out).group()
        self.assertIn('sandbox="allow-scripts"', tag)
        for forbidden in ("allow-same-origin", "allow-forms", "allow-popups", "allow-top-navigation", "allow-modals"):
            self.assertNotIn(forbidden, tag)
        host, frame = out.split("<iframe")[0], self.frame_of(out)
        policy = lambda doc: html.unescape(re.search(r'http-equiv="Content-Security-Policy" content="([^"]*)"', doc).group(1))  # noqa: E731
        self.assertEqual(policy(frame), page.CSP)
        self.assertEqual(policy(host), page.HOST_CSP)
        for doc in (policy(frame), policy(host)):
            self.assertIn("default-src 'none'", doc)
            self.assertIn("form-action 'none'", doc)
            self.assertNotIn("connect-src", doc)
        self.assertNotIn("frame-src", policy(frame))
        self.assertIn("frame-src about:", policy(host))

    def test_what_a_message_does_is_decided_by_the_host_from_the_report_not_by_the_message(self):
        need_node()
        r = self.run_host(
            "ev({source: other, data: {source: 'report', type: 'answer', ask: 'next', option: 'A'}})  // another window\n"
            "snap('other window')\n"
            "ev({source: win, data: {source: 'report', type: 'answer', ask: 'nope', option: 'A'}})  // an ask that is not there\n"
            "snap('unknown ask')\n"
            "ev({source: win, data: {source: 'report', type: 'answer', ask: 'next', option: 'Z'}})  // an option that is not there\n"
            "snap('unknown option')\n"
            "ev({source: win, data: {source: 'report', type: 'answer', ask: 'next', option: 'A', text: 'EVIL <b>', confirm: 'EVIL'}})\n"
            "snap('a real answer')\n"
            "ev({source: win, data: {source: 'report', type: 'answer', ask: 'next', option: 'C'}})  // swapped while a confirm shows\n"
            "snap('swap attempt')\n"
            "click('Confirm'); snap('confirmed')\n")
        steps = {s["name"]: s for s in r["steps"]}
        for name in ("other window", "unknown ask", "unknown option"):
            self.assertTrue(steps[name]["hidden"], name)
        real = steps["a real answer"]
        self.assertFalse(real["hidden"])
        self.assertIn("Start “Backlog page alignment” again?", real["text"])  # the report's own confirm for option A
        self.assertNotIn("EVIL", real["text"])
        self.assertEqual(real["posted"], [])  # nothing is said to the host's parent before Confirm
        self.assertEqual(steps["swap attempt"]["text"], real["text"])  # a message cannot change what is being confirmed
        self.assertEqual(steps["confirmed"]["posted"], [{"source": "report-host", "type": "answer", "ask": "next", "option": "A", "words": ""}])
        self.assertTrue(steps["confirmed"]["hidden"])

    def test_own_words_are_shown_as_a_quote_capped_and_empty_ones_are_ignored(self):
        need_node()
        r = self.run_host(
            "ev({source: win, data: {source: 'report', type: 'answer', ask: 'next', option: '', words: '   '}}); snap('empty')\n"
            "ev({source: win, data: {source: 'report', type: 'answer', ask: 'next', option: '', words: 'x'.repeat(5000)}}); snap('long')\n"
            "click('Confirm'); snap('sent')\n")
        steps = {s["name"]: s for s in r["steps"]}
        self.assertTrue(steps["empty"]["hidden"])
        self.assertEqual(len(steps["sent"]["posted"][0]["words"]), 2000)

    def test_a_copy_of_the_page_never_acts_and_the_height_of_the_frame_is_kept_sane(self):
        need_node()
        r = self.run_host(
            "ev({source: win, data: {source: 'report', type: 'answer', ask: 'next', option: 'A'}}); snap('standalone answer')\n"
            "ev({source: win, data: {source: 'report', type: 'ask', text: 'Why?'}}); snap('standalone ask')\n"
            "ev({source: win, data: {source: 'report', type: 'height', value: 5}}); snap('small')\n"
            "ev({source: win, data: {source: 'report', type: 'height', value: 99999}}); snap('huge')\n"
            "ev({source: win, data: {source: 'report', type: 'height', value: 640}}); snap('fine')\n", mode="standalone")
        steps = {s["name"]: s for s in r["steps"]}
        for name in ("standalone answer", "standalone ask"):
            self.assertFalse(steps[name]["hidden"], name)
            self.assertIn("it cannot act", steps[name]["text"])
            self.assertFalse(steps[name]["has_confirm_button"], name)
            self.assertEqual(steps[name]["posted"], [])
        self.assertEqual((steps["small"]["height"], steps["huge"]["height"], steps["fine"]["height"]), ("", "", "640px"))

    HOST = r"""
const fs = require("fs");
const html = fs.readFileSync(process.argv[2], "utf8"), steps = [], posted = [];
const script = html.match(/<script>(?:(?!<\/script>)[\s\S])*frame\.contentWindow[\s\S]*?<\/script>/)[0].replace(/^<script>|<\/script>$/g, "");
const data = fs.readFileSync(process.argv[3], "utf8");
function el(tag) { const e = { tag, children: [], handlers: {}, hidden: false, className: "", style: {}, _text: "",
  set textContent(v) { this._text = String(v); if (v === "") this.children = []; }, get textContent() { return this._text; },
  appendChild(c) { this.children.push(c); return c; }, addEventListener(n, f) { this.handlers[n] = f; }, focus() {}, scrollIntoView() {} }; return e; }
const win = { postMessage() {} }, other = {}, frame = Object.assign(el("iframe"), { contentWindow: win }), box = Object.assign(el("div"), { hidden: true });
const hostData = Object.assign(el("script"), { _text: data });
let handler;
global.document = { getElementById: id => ({ "host-data": hostData, frame, confirm: box, go: null })[id] || null, createElement: tag => el(tag) };
global.window = { addEventListener: (n, f) => { if (n === "message") handler = f; } };
global.parent = { postMessage: m => posted.push(m) };
const ev = d => handler(d);
function all(e) { return [e, ...e.children.flatMap(all)]; }
function click(label) { const b = all(box).find(x => x.tag === "button" && x._text === label); b.handlers.click(); }
function snap(name) { steps.push({ name, hidden: box.hidden, text: all(box).map(x => x._text).join(" | "), posted: posted.splice(0), height: frame.style.height || "",
  has_confirm_button: all(box).some(x => x.tag === "button" && x._text === "Confirm") }); }
new Function("ev", "click", "snap", "win", "other", script + "\n" + fs.readFileSync(process.argv[4], "utf8"))(ev, click, snap, win, other);
console.log(JSON.stringify({ steps }));
"""

    def run_host(self, scenario: str, mode: str = "desk") -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            out = page.render(fixture("failed"), STARTER, mode=mode)
            (tmp / "page.html").write_text(out)
            (tmp / "host.js").write_text(self.HOST)
            (tmp / "data.json").write_text(json.dumps(page.enrich(fixture("failed"), mode=mode)))
            (tmp / "scenario.js").write_text(scenario)
            done = subprocess.run(["node", str(tmp / "host.js"), str(tmp / "page.html"), str(tmp / "data.json"), str(tmp / "scenario.js")],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)

    def test_data_cannot_close_the_script_or_the_attribute_it_sits_in(self):
        hostile = "</script><script>alert(1)</script> <!-- \"quote\" & \u2028 <img src=x onerror=alert(1)>"
        r = fixture("live")
        r["finding"], r["subject"]["title"], r["stale"] = hostile, hostile, hostile
        out = page.render(r, STARTER, skipped=[hostile], file=hostile, source=hostile)
        host = out.split("<iframe")[0]
        for doc in (out, host):
            self.assertNotIn("<script>alert(1)", doc)
            self.assertNotIn("<img src=x", doc)
        self.assertNotIn("onerror=alert(1)>", host)
        self.assertIn("\\u003c/script\\u003e", out)
        self.assertEqual(out.count("<script"), out.count("</script>"))

    def test_the_host_draws_the_decision_line_the_stale_notice_and_the_skipped_file_whatever_the_template_does(self):
        bare = "<main>REPORT draws nothing at all</main>"
        out = self.render("failed", bare, skipped=["failed.html: it has a form tag"])
        host = out.split("<iframe")[0]
        self.assertIn("1 decision waits for you", host)
        self.assertIn("What now?", host)
        self.assertIn("Not refreshed for 41 minutes", host)
        self.assertIn("Skipped failed.html", host)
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
        framed = self.frame_of(self.render(template="<!DOCTYPE html><html><body>REPORT</body></html>"))
        self.assertEqual(framed.lower().count("<!doctype"), 1)

    def test_an_override_with_its_marker_line_is_drawn_without_the_marker_and_with_its_own_doctype_handled(self):
        override = overlay.override_text(layout.KIND, "default")
        framed = self.frame_of(self.render(template=override))
        self.assertNotIn("factory report template:", framed)
        self.assertEqual(framed.lower().count("<!doctype"), 1)
        marked = layout.KIND.marker.format(name="x", hash="a" * 12) + "\n<!DOCTYPE html><html><body>REPORT</body></html>"
        self.assertEqual(self.frame_of(self.render(template=marked)).lower().count("<!doctype"), 1)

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

    def test_what_waits_for_the_reader_comes_right_after_what_happened(self):
        out = text.render(fixture("failed"))
        self.assertLess(out.index("Decision: What now?"), out.index("Where it is:"))
        self.assertLess(out.index("Decision: What now?"), out.index("Where the time went"))

    def test_a_status_is_in_plain_words_and_an_option_missing_a_part_leaves_no_stray_separator(self):
        r = fixture("failed")
        r["decisions"][0]["options"][2] = {"key": "C", "label": "Drop the task"}
        out = text.render(r)
        self.assertIn("(waits for you)", out)
        self.assertNotIn("[open]", out)
        self.assertIn("  C  Drop the task\n", out)
        self.assertNotIn("; ;", out)

    def test_an_answered_decision_reads_back_the_option_by_name(self):
        r = fixture("failed")
        r["decisions"][0].update(status="answered", answer={"option": "A", "who": "you", "at": 1.0})
        self.assertIn("Answered: Start it again", text.render(r))

    def test_durations_read_as_words(self):
        r = fixture("failed")
        for minutes, said in ((1, "1 minute"), (0.99, "59 seconds"), (0.02, "1 second"), (2.5, "2.5 minutes")):
            r["timeline"]["rows"][0]["duration"] = minutes
            with self.subTest(minutes):
                self.assertIn(said, text.render(r))

    def test_the_context_is_in_the_text_so_nothing_has_to_be_remembered(self):
        out = text.render(fixture("live"))
        for said in ("What this is:", "The words used here:", "Sandbox: The locked box", "How it is built:", "runtime/factory_runtime/host.py",
                     "Starting it again runs the same flow"):
            self.assertIn(said, out)

    def test_every_sample_renders(self):
        for name in ("live", "failed", "design"):
            self.assertIn("Decision:", text.render(fixture(name)))


class Commands(Folder):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "repo"
        (self.root / ".factory").mkdir(parents=True)
        self.cfg = types.SimpleNamespace(root=self.root, project=PROJECT, sdlc=types.SimpleNamespace(dir=".factory"))

    def run_cli(self, *argv: str, stdin: str = "") -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, "stdin", io.StringIO(stdin)):
            code = cli.main(list(argv), self.cfg)
        return code, out.getvalue(), err.getvalue()

    def make(self, subject="task-300", title="Backlog page alignment"):
        words = self.tmp / "w.txt"
        words.write_text("A few plain words.")
        self.assertEqual(self.run_cli("write", subject, "words", "--file", str(words), "--create", title)[0], 0)

    def test_check_written_fails_for_a_report_that_holds_only_the_engines_facts(self):
        path = model.path_of(PROJECT, "task", "300")
        model.set_blocks(path, "engine", {"states": [{"word": "running", "text": "Running"}]}, create=("task", "300", "Backlog page alignment"))
        self.assertEqual(self.run_cli("check", "task-300")[0], 0)  # a valid report
        code, out, _ = self.run_cli("check", "--written", "task-300")
        self.assertEqual((code, "only the engine's facts" in out), (1, True))  # but a step that was to write the words has not
        model.set_block(path, "assistant", "finding", "It is built.")
        self.assertEqual(self.run_cli("check", "--written", "task-300")[0], 0)

    def test_write_show_render_and_check_a_report(self):
        self.make()
        code, out, _ = self.run_cli("show", "task-300")
        self.assertEqual((code, "A few plain words." in out), (0, True))
        target = self.tmp / "page.html"
        code, out, _ = self.run_cli("render", "task-300", "-o", str(target))
        self.assertEqual((code, "default.html" in out), (0, True))
        self.assertIn('sandbox="allow-scripts"', target.read_text())
        code, out, _ = self.run_cli("check", "task-300")
        self.assertEqual((code, "fine" in out), (0, True))

    def test_show_json_render_to_stdout_a_named_template_and_a_block_from_stdin(self):
        self.make()
        self.assertEqual(self.run_cli("write", "task-300", "finding", "--file", "-", stdin="It is done.")[0], 0)
        code, out, _ = self.run_cli("show", "task-300", "--json")
        self.assertEqual((code, json.loads(out)["finding"]), (0, "It is done."))
        code, out, _ = self.run_cli("render", "task-300")
        self.assertEqual((code, out.startswith("<!doctype html>")), (0, True))
        code, out, _ = self.run_cli("render", "task-300", "--template", "default")
        self.assertEqual(code, 0)
        code, _, err = self.run_cli("render", "task-300", "--template", "nope")
        self.assertEqual((code, "no template `nope`" in err), (1, True))

    def test_check_names_the_template_it_skipped(self):
        self.make()
        folder = self.root / ".factory" / "reports"
        folder.mkdir()
        (folder / "waiting.html").write_text("REPORT <form>")
        self.run_cli("write", "task-300", "states", "--file", "-", stdin="[]")  # an engine block: refused for an assistant
        code, out, _ = self.run_cli("check", "task-300")
        self.assertEqual(code, 0)
        self.assertIn("drawn by: default.html", out)

    def test_the_command_is_reachable_through_the_factory_cli_and_reads_that_projects_report(self):
        from sfactory import config

        repo = self.tmp / "gitrepo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        (repo / ".factory.toml").write_text('[repo]\ndefault_branch = "main"\n')
        mine = config.load(repo).project
        model.set_block(model.path_of(mine, "task", "300"), "assistant", "words", "A few plain words.", create=("task", "300", "Backlog page alignment"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = factory_cli.main(["--repo", str(repo), "report", "show", "task-300"])
        self.assertEqual((code, "A few plain words." in out.getvalue()), (0, True))
        self.make()  # a report of the same number in another project is not this project's
        other = io.StringIO()
        with contextlib.redirect_stdout(other), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(factory_cli.main(["--repo", str(repo), "report", "show", "task-301"]), 1)

    def test_an_assistant_cannot_write_an_engine_block_from_the_command_line(self):
        code, _, err = self.run_cli("write", "task-300", "proof", "--file", "-", stdin=json.dumps({"bars": [], "facts": []}), *["--create", "x"])
        self.assertEqual(code, 1)
        self.assertIn("written by the engine", err)

    def test_a_missing_report_is_said_not_a_traceback(self):
        code, _, err = self.run_cli("show", "task-999")
        self.assertEqual((code, "no report for task-999" in err), (1, True))
        self.assertEqual(self.run_cli("show", "nonsense")[0], 1)

    def test_add_a_template_checks_it_names_it_and_flags_a_name_nothing_will_use(self):
        good = self.tmp / "failed.html"
        good.write_text(STARTER)
        self.assertEqual(self.run_cli("template", "add", str(good))[0], 0)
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
        self.assertEqual(self.run_cli("template", "override", "default")[0], 0)
        copy_ = self.root / ".factory" / "reports" / "default.html"
        self.assertTrue(copy_.read_text().startswith("<!-- factory report template: default sha256:"))
        self.assertEqual(self.run_cli("template", "override", "default")[0], 1)
        self.assertEqual(self.run_cli("template", "override", "nope")[0], 1)
        self.assertIn("overridden", self.run_cli("template", "list")[1])
        self.make()
        self.assertEqual(self.run_cli("render", "task-300", "-o", str(self.tmp / "o.html"))[0], 0)  # the marked copy still draws

    def test_check_with_no_subject_lints_every_template_and_fails_on_a_bad_one(self):
        self.assertEqual(self.run_cli("check")[0], 0)
        folder = self.root / ".factory" / "reports"
        folder.mkdir()
        (folder / "failed.html").write_text("REPORT fetch('/x')")
        code, out, _ = self.run_cli("check")
        self.assertEqual((code, "network call" in out), (1, True))


class StarterRuns(unittest.TestCase):
    """The starter template's own script runs against each sample report, in a stand-in page, without an error."""

    HARNESS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8"), report = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const script = src.match(/<script>([\s\S]*)<\/script>/)[1];
const app = { innerHTML: "", listeners: {}, addEventListener(e, f) { this.listeners[e] = f; }, querySelector() { return null; }, querySelectorAll() { return []; } };
const sent = [];
global.window = { REPORT: report, reportHost: { answer: (...a) => sent.push(["answer", ...a]), ask: t => sent.push(["ask", t]) }, addEventListener() {} };
global.document = { getElementById: id => id === "app" ? app : { value: "" }, querySelectorAll: () => [] };
new Function(script)();
const h = app.innerHTML;
const click = (data) => app.listeners.click({ target: { closest: () => ({ dataset: data, id: data.id || "" }) } });
click({ ask: "x", opt: "A" }); click({ q: "Why?" });
console.log(JSON.stringify({ h1: (h.match(/<h1>([^<]*)<\/h1>/) || [])[1], cards: (h.match(/class="card"/g) || []).length, folds: (h.match(/class="fold"/g) || []).length,
  rail: h.includes('class="rail"'), tl: h.includes('class="tl"'), svgs: (h.match(/<svg/g) || []).length, bad: /undefined|NaN|Infinity|\[object/.test(h),
  summaries: [...h.matchAll(/class="sm">([^<]*)</g)].map(m => m[1]), why: h.includes('class="why"'), sent }));
"""

    def run_node(self, name, mutate=None):
        need_node()
        report = page.enrich(fixture(name), mode="desk")
        if mutate:
            mutate(report)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "h.js").write_text(self.HARNESS)
            (Path(tmp) / "r.json").write_text(json.dumps(report))
            done = subprocess.run(["node", str(Path(tmp) / "h.js"), str(ROOT / "plugins" / "factory" / "reports" / "default.html"), str(Path(tmp) / "r.json")],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_each_sample_draws_its_finding_and_its_blocks_without_an_error(self):
        live, failed, design = (self.run_node(n) for n in ("live", "failed", "design"))
        self.assertEqual(live["h1"], "The agent sandbox fix is live. One task waits for your restart.")
        self.assertTrue(live["rail"] and not live["tl"] and live["svgs"] == 2)  # one mechanism, drawn for a desk and for a phone
        self.assertTrue(failed["rail"] and failed["tl"])  # the timeline appears only when there are steps
        self.assertEqual(failed["cards"], 5)  # four options and "Something else"
        self.assertEqual(design["cards"], 4)
        for r in (live, failed, design):
            self.assertFalse(r["bad"])
            self.assertEqual(r["sent"], [["answer", "x", "A", ""], ["ask", "Why?"]])  # a click reaches the host only as a message

    def test_the_context_folds_appear_only_when_there_is_context_and_say_what_is_inside_them(self):
        live, failed = self.run_node("live"), self.run_node("failed")
        said = " ".join(live["summaries"])
        self.assertIn("2 words explained", said)
        self.assertIn("2 pieces", said)
        self.assertNotIn("words explained", " ".join(failed["summaries"]))
        self.assertTrue(live["why"] and not failed["why"])

    def test_every_fold_has_a_one_line_summary_and_none_says_a_missing_usual_is_fine(self):
        failed = self.run_node("failed")
        self.assertTrue(all(s.strip() for s in failed["summaries"]), failed["summaries"])
        self.assertTrue(any("Complete took 40 minutes ▲ usually 6 minutes" in s for s in failed["summaries"]))

        def no_usual(r):
            for row in r["timeline"]["rows"]:
                row["usual"], row["flag"] = None, ""
        self.assertTrue(any("No usual yet for these" in s for s in self.run_node("failed", no_usual)["summaries"]))

        def slow_without_usual(r):
            r["timeline"]["rows"][-1]["usual"] = None
        said = " ".join(self.run_node("failed", slow_without_usual)["summaries"])
        self.assertIn("▲ slower than usual", said)
        self.assertNotIn("usually 0", said)


if __name__ == "__main__":
    unittest.main()
