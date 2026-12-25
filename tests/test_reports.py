"""sfactory/reports: the engine's report (its data contract and its one writer), which template draws it, the locked page, the
text view and the commands (docs/designs/308-reporting-to-the-principal, amended by 368)."""

from __future__ import annotations

import contextlib
import copy
import dataclasses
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
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
from isolation import need_node  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import cli as factory_cli  # noqa: E402
from sfactory import config, overlay, status  # noqa: E402
from sfactory.reports import cli, layout, model, page, text  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "reports"
PROJECT = "local/demo"
STARTER = (ROOT / "plugins" / "factory" / "reports" / "default.html").read_text()


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


class Folder(unittest.TestCase):
    """A reports folder of its own: outputs live beside the run log, in its own state folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.tmp / "state")})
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

    def test_only_the_engines_blocks_are_blocks_of_the_contract(self):
        for block in ("finding", "words", "context", "parts", "unknown", "decisions", "extra", "figures", "asks_for_more", "stale", "secret"):
            r = fixture("live")
            r[block] = "x"
            with self.subTest(block):
                self.assertTrue(any(f"{block}: not a block of the contract" in p for p in model.check(r)), model.check(r))
        self.assertEqual(set(model.BLOCKS), {"states", "stages", "timeline", "proof", "details", "runs"})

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
        r["stages"]["at"] = 99
        self.assertTrue(any(p.startswith("stages") for p in model.check(r)))
        r = fixture("live")
        r["proof"]["bars"][0]["ok"] = "many"
        self.assertTrue(any(p.startswith("proof") for p in model.check(r)))
        r = fixture("live")
        r["details"] = [{"k": "Run"}]
        self.assertTrue(any(p.startswith("details") for p in model.check(r)))

    def test_the_size_limits_and_a_wrong_schema_are_refused(self):
        r = fixture("live")
        r["details"] = [{"k": "k", "v": "v"}] * (model.LIMITS["details"] + 1)
        self.assertTrue(any(p.startswith("details: at most") for p in model.check(r)))
        r = fixture("live")
        r["schema"] = 1
        self.assertTrue(any("schema must be" in p for p in model.check(r)))
        self.assertTrue(model.check([]) and model.check({"schema": model.SCHEMA}))


class Where(Folder):
    def test_two_projects_with_a_task_300_each_have_their_own_report(self):
        a, b = model.path_of("owner/one", "task", "300"), model.path_of("owner/two", "task", "300")
        self.assertNotEqual(a, b)
        model.set_blocks(a, {"details": [{"k": "who", "v": "one"}]}, create=("task", "300", "A"))
        model.set_blocks(b, {"details": [{"k": "who", "v": "two"}]}, create=("task", "300", "B"))
        self.assertEqual((model.read(a)["details"][0]["v"], model.read(b)["details"][0]["v"]), ("one", "two"))
        with self.assertRaisesRegex(model.ReportError, "belongs to a project"):
            model.path_of("", "task", "300")
        with self.assertRaisesRegex(model.ReportError, "not a project id"):  # a report has a home only under a real `owner/repo`
            model.path_of("demo", "task", "300")

    def test_a_subject_is_a_word_and_a_safe_key(self):
        for kind, key in (("Task", "1"), ("task", "../x"), ("task", ""), ("task", "a b")):
            with self.subTest((kind, key)), self.assertRaises(model.ReportError):
                model.path_of(PROJECT, kind, key)


class Writer(Folder):
    CREATE = ("task", "300", "Backlog page alignment")

    def test_several_blocks_land_in_one_write_or_none_do(self):
        model.set_blocks(self.path, {"states": [{"word": "done", "text": "Done"}], "details": [{"k": "a", "v": "b"}]}, create=self.CREATE)
        self.assertEqual(model.read(self.path)["states"][0]["word"], "done")
        before = self.path.read_text()
        with self.assertRaisesRegex(model.ReportError, "is not a block"):
            model.set_blocks(self.path, {"details": [{"k": "x", "v": "y"}], "words": "not a block"}, create=self.CREATE)
        self.assertEqual(self.path.read_text(), before)  # the valid block was not half-written
        model.set_blocks(self.path, {"details": None}, create=self.CREATE)  # None takes a block away
        self.assertNotIn("details", model.read(self.path))

    def test_what_is_not_a_block_cannot_be_written_as_one(self):
        model.set_blocks(self.path, {"runs": ["r1"]}, create=self.CREATE)
        for name in ("answer", "stale", "asks_for_more", "subject", "schema", "updated", "finding"):
            with self.subTest(name), self.assertRaisesRegex(model.ReportError, "is not a block"):
                model.set_blocks(self.path, {name: "x"}, create=self.CREATE)

    def test_a_change_that_breaks_the_contract_writes_nothing(self):
        model.set_blocks(self.path, {"states": [{"word": "done", "text": "Done"}]}, create=self.CREATE)
        before = self.path.read_text()
        with self.assertRaises(model.ReportError):
            model.set_blocks(self.path, {"states": [{"word": "great", "text": "x"}]}, create=self.CREATE)
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_a_file_that_cannot_be_read_or_is_of_another_schema_is_not_shown_and_the_next_write_replaces_it(self):
        self.path.parent.mkdir(parents=True)
        for body in ("{not json", json.dumps({"schema": 1, "subject": {"kind": "task", "key": "300", "title": "Old"}, "finding": "old words"})):
            with self.subTest(body[:12]):
                self.path.write_text(body)
                self.assertIsNone(model.read(self.path))
                model.set_blocks(self.path, {"states": [{"word": "done", "text": "Done"}]}, create=self.CREATE)
                written = model.read(self.path)
                self.assertEqual((written["schema"], written["subject"]["title"], "finding" in written), (model.SCHEMA, "Backlog page alignment", False))

    def test_a_second_writer_waits_for_the_first_so_both_land(self):
        """Forced overlap: the first writer holds the report open while the second starts. Without the lock the second reads
        the old report and its write erases the first's block."""
        model.set_blocks(self.path, {"runs": ["r1"]}, create=self.CREATE)
        inside, release = threading.Event(), threading.Event()

        def slow(report):
            inside.set()
            release.wait(5)
            report["details"] = [{"k": "first", "v": "wrote"}]

        first = threading.Thread(target=lambda: model.update(self.path, slow, create=self.CREATE))
        first.start()
        self.assertTrue(inside.wait(5))
        second = threading.Thread(target=lambda: model.set_blocks(self.path, {"runs": ["r2"]}, create=self.CREATE))
        second.start()
        time.sleep(0.2)  # the second is now waiting on the lock, not racing the first
        release.set()
        first.join(5)
        second.join(5)
        report = model.read(self.path)
        self.assertEqual((report["runs"], report["details"]), (["r2"], [{"k": "first", "v": "wrote"}]))

    # What was deleted with the agent-written blocks, and why each name must not come back (a second writer, or a way for a
    # face to answer for the principal, would be a second owner of the report).
    DELETED = ("apply_answer", "undo_answer", "add_question", "answer_question", "record_answered_elsewhere", "_keep_answers",
               "set_block(", "EXTRA_KINDS", "BARE_NUMBER", "MEASURED_FAILURE", "asks_for_more", "focus-decision", "report_text", "--written")
    WHERE = ("plugins/factory/sfactory/reports", "plugins/factory/sfactory/cli.py", "engine/engine/reports.py", "engine/engine/factory.py",
             "engine/engine/activities/agent.py", "engine/engine/desk/pages.py")

    def test_the_report_has_one_writer_and_nothing_that_served_the_agent_written_blocks_is_left(self):
        sources = []
        for where in self.WHERE:
            path = ROOT / where
            sources += [p for p in (path.rglob("*.py") if path.is_dir() else [path])]
        text = {str(p.relative_to(ROOT)): p.read_text() for p in sources}
        for name in self.DELETED:
            with self.subTest(name):
                self.assertEqual([f for f, body in text.items() if name in body], [])
        replacers = [f for f, body in text.items() if f.startswith("plugins/factory/sfactory/reports/") and "os.replace(" in body]
        self.assertEqual(sorted(replacers), ["plugins/factory/sfactory/reports/fill.py", "plugins/factory/sfactory/reports/model.py"])
        self.assertEqual(text["plugins/factory/sfactory/reports/model.py"].count("os.replace("), 1)  # `update`, reached by `set_blocks`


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
        self.assertEqual(sorted(status.URGENCY), sorted({s.tone for s in status.STATUSES.values()}))  # every tone, once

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
            "reportHost.answer(1)": "talk to the page", "parent.postMessage(1,'*')": "talk to the page", "window.postMessage(1)": "talk to the page",
            "import('x')": "dynamic import", "<FORM action=x>": "form", "location = 'x'": "way out",
        }
        for snippet, said in refused.items():
            with self.subTest(snippet):
                problems = layout.lint(f"REPORT {snippet}")
                self.assertTrue(any(said in p for p in problems), problems)
        self.assertTrue(any("never reads the report" in p for p in layout.lint("<p>hi</p>")))
        self.assertEqual(layout.lint("REPORT" + "x" * 1_000_000), [])  # however long a template, no size refuses it

    def test_ordinary_text_is_not_refused(self):
        for snippet in ("it is at the top. Then more", "the parent. Each", "Function (the heading)",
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

    def test_a_stage_of_the_projects_flows_is_a_name_that_will_be_chosen(self):
        """The stages a template may be named for are the flows' own (each step's `stage`), not a list in code."""
        from sfactory import sdlc

        repo = self.tmp / "repo"
        (repo / ".factory/processes").mkdir(parents=True)
        (repo / ".factory.toml").write_text("")
        (repo / ".factory/processes/ship.json").write_text(json.dumps({"name": "Ship", "steps": [
            {"id": "go", "block": "factory:verify", "stage": "Lift Off"}]}))
        stages = layout.flow_stages(sdlc.load(config.load(repo)))
        self.assertIn("lift-off", stages)
        self.assertIn("build", stages)  # the factory's own flows are the project's too
        project = self.project()
        (project / "reports" / "lift-off.html").write_text(STARTER)
        self.assertNotIn("lift-off.html", "\n".join(layout.name_problems(project, stages)))
        self.assertIn("lift-off.html", "\n".join(layout.name_problems(project, set())))

    def test_a_stage_a_report_here_uses_is_a_name_that_will_be_chosen(self):
        project = self.project()
        (project / "reports" / "quarterly.html").write_text(STARTER)
        model.set_blocks(self.path, {"stages": {"items": ["Plan", "Quarterly", "Done"], "at": 1, "failed": False, "note": ""}},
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

    def test_nothing_on_the_page_acts_it_has_no_confirm_no_decision_line_and_no_door_for_answers(self):
        out = self.render()
        host, frame = out.split("<iframe")[0], self.frame_of(out)
        for gone in ('id="confirm"', "waits for you", "Go to it", "host-data", "reportHost"):
            self.assertNotIn(gone, host, gone)
        self.assertNotIn("reportHost", frame)
        self.assertIn('type: "height"', frame)  # the frame sends its height, and only that

    HOST = r"""
const fs = require("fs");
const html = fs.readFileSync(process.argv[2], "utf8"), steps = [], posted = [];
const script = html.match(/<script>(?:(?!<\/script>)[\s\S])*frame\.contentWindow[\s\S]*?<\/script>/)[0].replace(/^<script>|<\/script>$/g, "");
const win = { postMessage() {} }, other = {}, frame = { contentWindow: win, style: {} };
let handler;
global.document = { getElementById: id => ({ frame })[id] || null, createElement() { throw new Error("the host draws nothing in answer to a message"); } };
global.window = { addEventListener: (n, f) => { if (n === "message") handler = f; } };
global.parent = { postMessage: m => posted.push(m) };
const ev = d => handler(d);
function snap(name) { steps.push({ name, height: frame.style.height || "", posted: posted.splice(0) }); }
new Function("ev", "snap", "win", "other", script + "\n" + fs.readFileSync(process.argv[3], "utf8"))(ev, snap, win, other);
console.log(JSON.stringify({ steps }));
"""

    def run_host(self, scenario: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "page.html").write_text(page.render(fixture("failed"), STARTER))
            (tmp / "host.js").write_text(self.HOST)
            (tmp / "scenario.js").write_text(scenario)
            done = subprocess.run(["node", str(tmp / "host.js"), str(tmp / "page.html"), str(tmp / "scenario.js")], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout)

    def test_the_host_hears_only_the_height_from_its_own_frame_and_keeps_it_sane(self):
        need_node()
        r = self.run_host(
            "ev({source: other, data: {source: 'report', type: 'height', value: 640}}); snap('another window')\n"
            "ev({source: win, data: {source: 'report', type: 'answer', ask: 'next', option: 'A'}}); snap('a forged answer')\n"
            "ev({source: win, data: {source: 'report', type: 'ask', text: 'Why?'}}); snap('a forged question')\n"
            "ev({source: win, data: {source: 'report', type: 'height', value: 5}}); snap('small')\n"
            "ev({source: win, data: {source: 'report', type: 'height', value: 99999}}); snap('huge')\n"
            "ev({source: win, data: {source: 'report', type: 'height', value: 640}}); snap('fine')\n")
        steps = {s["name"]: s for s in r["steps"]}
        for name in ("another window", "a forged answer", "a forged question", "small", "huge"):
            self.assertEqual((steps[name]["height"], steps[name]["posted"]), ("", []), name)  # nothing changed, nothing was said onwards
        self.assertEqual((steps["fine"]["height"], steps["fine"]["posted"]), ("640px", []))

    def test_data_cannot_close_the_script_or_the_attribute_it_sits_in(self):
        hostile = "</script><script>alert(1)</script> <!-- \"quote\" & \u2028 <img src=x onerror=alert(1)>"
        r = fixture("live")
        r["subject"]["title"], r["details"] = hostile, [{"k": hostile, "v": hostile}]
        out = page.render(r, STARTER, skipped=[hostile], file=hostile, source=hostile)
        host = out.split("<iframe")[0]
        for doc in (out, host):
            self.assertNotIn("<script>alert(1)", doc)
            self.assertNotIn("<img src=x", doc)
        self.assertNotIn("onerror=alert(1)>", host)
        self.assertIn("\\u003c/script\\u003e", out)
        self.assertEqual(out.count("<script"), out.count("</script>"))

    def test_the_host_draws_the_skipped_file_notice_whatever_the_template_does(self):
        bare = "<main>REPORT draws nothing at all</main>"
        host = self.render("failed", bare, skipped=["failed.html: it has a form tag"]).split("<iframe")[0]
        self.assertIn("Skipped failed.html", host)

    def test_states_arrive_with_their_shape_and_word_from_the_one_vocabulary(self):
        data = page.enrich(fixture("failed"))
        self.assertEqual((data["states"][0]["glyph"], data["states"][0]["label"]), ("✕", "Failed"))
        self.assertEqual(data["states"][1]["glyph"], status.status("waiting").glyph)

    def test_a_report_that_breaks_the_contract_or_a_template_that_fails_the_lint_is_refused(self):
        bad = fixture("live")
        bad["finding"] = "an assistant's block"
        with self.assertRaisesRegex(model.ReportError, "not a block"):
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

    def test_the_frame_carries_the_tokens_and_the_starter_draws_from_them(self):
        """Test 12: the frame document holds the tokens and the system's pills; the starter has no colour of its own."""
        frame = self.frame_of(self.render())
        self.assertIn("--bg:", frame)
        self.assertIn(".mark.pill.negative", frame)  # a state is drawn through the system's pill rules
        self.assertLess(frame.index("--bg:"), frame.index("<title>Report</title>"))  # the template's own rules come later
        self.assertEqual(re.findall(r"\b(?:hsla?|rgba?)\(|(?<![&\w])#[0-9a-fA-F]{3,8}\b", STARTER), [])
        self.assertNotIn(":root", STARTER.split("-->", 1)[1])
        self.assertNotRegex(STARTER, r"(?:font-size|border-radius|font):\s*[\d.]+px")  # sizes are tokens
        self.assertIn('"mark pill "', STARTER.replace("'", '"'))
        self.assertEqual(layout.lint(STARTER), [])
        own = '<style>:root { --bg: black; }</style><main id="app">REPORT</main>'  # a project's copy keeps its own colours
        self.assertIn(":root { --bg: black; }", self.frame_of(self.render(template=own)))
        self.assertEqual(page.enrich(fixture("failed"))["states"][0]["tone"], status.status("failed").tone)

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
        self.assertNotIn("\x1b[", out)  # no colour is assumed

    def test_it_holds_the_engines_facts_and_nothing_an_assistant_wrote(self):
        out = text.render(fixture("failed"))
        for said in ("Where it is:", "Where the time went:", "Proof:", "Technical details:"):
            self.assertIn(said, out)
        for gone in ("Decision:", "In plain words", "Not known", "What this is", "How it is built"):
            self.assertNotIn(gone, out)

    def test_durations_read_as_words(self):
        r = fixture("failed")
        for minutes, said in ((1, "1 minute"), (0.99, "59 seconds"), (0.02, "1 second"), (2.5, "2.5 minutes")):
            r["timeline"]["rows"][0]["duration"] = minutes
            with self.subTest(minutes):
                self.assertIn(said, text.render(r))

    def test_every_sample_renders(self):
        for name in ("live", "failed", "design"):
            self.assertIn(fixture(name)["subject"]["title"], text.render(fixture(name)))


class Commands(Folder):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "repo"
        (self.root / ".factory").mkdir(parents=True)
        (self.root / ".factory.toml").write_text("")
        self.cfg = dataclasses.replace(config.load(self.root), project=PROJECT)

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(argv), self.cfg)
            except SystemExit as e:  # argparse: an unknown command or option
                code = int(e.code)
        return code, out.getvalue(), err.getvalue()

    def make(self, subject="task-300", title="Backlog page alignment"):
        kind, key = model.parse_subject(subject)
        model.set_blocks(model.path_of(PROJECT, kind, key), {"states": [{"word": "running", "text": "Running: Build"}]}, create=(kind, key, title))

    def test_the_old_ways_to_write_a_report_are_not_commands(self):
        self.make()
        self.assertEqual(self.run_cli("write", "task-300", "words", "--file", "-", "--create", "x")[0], 2)
        self.assertEqual(self.run_cli("check", "--written", "task-300")[0], 2)

    def test_show_render_and_check_a_report(self):
        self.make()
        code, out, _ = self.run_cli("show", "task-300")
        self.assertEqual((code, "Running: Build" in out), (0, True))
        target = self.tmp / "page.html"
        code, out, _ = self.run_cli("render", "task-300", "-o", str(target))
        self.assertEqual((code, "default.html" in out), (0, True))
        self.assertIn('sandbox="allow-scripts"', target.read_text())
        code, out, _ = self.run_cli("check", "task-300")
        self.assertEqual((code, "fine" in out), (0, True))

    def test_show_json_render_to_stdout_and_a_named_template(self):
        self.make()
        code, out, _ = self.run_cli("show", "task-300", "--json")
        self.assertEqual((code, json.loads(out)["states"][0]["word"]), (0, "running"))
        code, out, _ = self.run_cli("render", "task-300")
        self.assertEqual((code, out.startswith("<!doctype html>")), (0, True))
        self.assertEqual(self.run_cli("render", "task-300", "--template", "default")[0], 0)
        code, _, err = self.run_cli("render", "task-300", "--template", "nope")
        self.assertEqual((code, "no template `nope`" in err), (1, True))

    def test_check_names_the_template_it_skipped(self):
        self.make()
        folder = self.root / ".factory" / "reports"
        folder.mkdir()
        (folder / "running.html").write_text("REPORT <form>")
        code, out, _ = self.run_cli("check", "task-300")
        self.assertEqual(code, 0)
        self.assertIn("drawn by: default.html", out)
        self.assertIn("skipped running.html", out)

    def test_the_command_is_reachable_through_the_factory_cli_and_reads_that_projects_report(self):

        repo = self.tmp / "gitrepo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        (repo / ".factory.toml").write_text('[repo]\ndefault_branch = "main"\n')
        mine = config.load(repo).project
        model.set_blocks(model.path_of(mine, "task", "300"), {"states": [{"word": "running", "text": "Running: Build"}]},
                         create=("task", "300", "Backlog page alignment"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = factory_cli.main(["--repo", str(repo), "report", "show", "task-300"])
        self.assertEqual((code, "Running: Build" in out.getvalue()), (0, True))
        self.make("task-301")  # a report of another number in another project is not this project's
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(factory_cli.main(["--repo", str(repo), "report", "show", "task-301"]), 1)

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
const app = { innerHTML: "" };
global.window = { REPORT: report };
global.document = { getElementById: id => id === "app" ? app : null };
new Function(script)();
const h = app.innerHTML;
console.log(JSON.stringify({ h1: (h.match(/<h1>([^<]*)<\/h1>/) || [])[1], folds: (h.match(/class="fold"/g) || []).length, rail: h.includes('class="rail"'),
  tl: h.includes('class="tl"'), bad: /undefined|NaN|Infinity|\[object/.test(h), buttons: (h.match(/<button/g) || []).length,
  summaries: [...h.matchAll(/class="sm">([^<]*)</g)].map(m => m[1]) }));
"""

    def run_node(self, name, mutate=None):
        need_node()
        report = page.enrich(fixture(name))
        if mutate:
            mutate(report)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "h.js").write_text(self.HARNESS)
            (Path(tmp) / "r.json").write_text(json.dumps(report))
            done = subprocess.run(["node", str(Path(tmp) / "h.js"), str(ROOT / "plugins" / "factory" / "reports" / "default.html"), str(Path(tmp) / "r.json")],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_each_sample_draws_its_title_and_its_blocks_without_an_error_and_with_nothing_to_press(self):
        live, failed, design = (self.run_node(n) for n in ("live", "failed", "design"))
        self.assertEqual(failed["h1"], "Backlog page alignment")
        self.assertTrue(failed["rail"] and failed["tl"])  # the timeline appears only when there are steps
        self.assertFalse(live["tl"])
        for r in (live, failed, design):
            self.assertFalse(r["bad"])
            self.assertEqual(r["buttons"], 0)  # nothing on the page acts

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

    def test_the_starter_draws_at_phone_width_with_its_stage_rail_timeline_and_proof_present(self):
        src = (ROOT / "plugins" / "factory" / "reports" / "default.html").read_text()
        phone = src[src.index("@media (max-width: 760px)"):src.index("@media (prefers-reduced-motion")]
        for needle in (".rail { flex-direction: column", ".tr { grid-template-columns: minmax(0, 1fr)", ".pb { grid-template-columns: 1fr"):
            self.assertIn(needle, phone)  # the rail stacks, a timeline row and a proof row become one column: nothing is clipped
        failed = self.run_node("failed")
        self.assertTrue(failed["rail"] and failed["tl"] and any(s.startswith("Steps") or "passed" in s for s in failed["summaries"]))


if __name__ == "__main__":
    unittest.main()
