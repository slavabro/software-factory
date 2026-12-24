"""Every page that moved onto the design system (#434), drawn from its sample (desk/samples.py) by the real page
function: in the one frame, with no stylesheet, inline style or colour of its own, and every state in a word and a
shape. The looks (`/sample/<key>`, desk/preview.py) open the same samples."""

from __future__ import annotations

import ast
import inspect
import re
import unittest

from engine.desk import flows_pages, pages, preview, samples, server
from engine.factory import report_page

KEYS = ("run", "run-going", "flow", "add-step", "skill", "setup", "templates", "overview", "flows", "ci", "ci-pipeline",
        "engine", "deploy", "production", "fleet", "costs", "confirm", "confirm-settings", "message", "error", "act",
        "new-task", "settings", "decide", "report")  # the design's sample keys; each has a look
HEX = re.compile(r"(?<![&\w])#(?:(?=[0-9]*[a-fA-F])[0-9a-fA-F]{3,8}|[0-9]{6}|[0-9]{8})\b")  # not "#209", a task


class EverySamplePageTest(unittest.TestCase):
    def test_every_moved_page_has_a_sample_and_the_preview_serves_it(self):
        self.assertEqual(sorted(set(KEYS) - set(samples.PAGES)), [])
        for key in samples.PAGES:
            with self.subTest(key):
                served = preview.answer(f"/sample/{key}")
                self.assertIsNotNone(served)
                self.assertEqual(served[1], "text/html")
        self.assertIsNone(preview.answer("/sample/no-such-page"))

    def test_the_overview_is_at_its_own_path_and_each_route_serves_its_sample(self):
        served = preview.answer("/")
        self.assertIsNotNone(served)
        self.assertEqual(served, (samples.PAGES["overview"](), "text/html"))
        self.assertNotEqual(served, preview.answer("/design"))  # the design page stays at /design only
        self.assertIn("Sample runs", preview.answer("/design")[0])
        for path, key in samples.ROUTES.items():
            with self.subTest(path):
                self.assertIn(key, samples.PAGES)
                self.assertEqual(preview.answer(path), (samples.PAGES[key](), "text/html"))
        self.assertIsNone(preview.answer("/no-such-page"))

    def test_the_report_page_and_its_frame_are_sent_the_policy_the_desk_gives_them(self):
        for address in ("/sample/report", "/kept"):
            with self.subTest(address):
                self.assertEqual(preview.policy(address), report_page.HOST_CSP)
        self.assertEqual(preview.policy("/design"), "default-src 'self'")

    def test_every_page_a_sample_frames_is_served_too(self):
        # a look fails a page when a frame in it answers 404, so the preview serves each frame's address
        for key, build in samples.PAGES.items():
            for src in re.findall(r'<iframe[^>]* src="([^"]*)"', build()):
                with self.subTest(key, src=src):
                    served = preview.answer(src.replace("&amp;", "&"))
                    self.assertIsNotNone(served)
                    self.assertEqual(served[1], "text/html")

    def test_each_page_is_in_the_one_frame_and_styles_nothing_itself(self):
        for key, build in samples.PAGES.items():
            if key == "report":  # a document of its own: the report frame's host (test below)
                continue
            with self.subTest(key):
                page = build()
                self.assertEqual(page.count('<main class="wrap"'), 1)
                self.assertEqual(page.count("<h1"), 1)
                self.assertNotIn("style=", page)
                self.assertNotIn("<style", page)
                body = page.split("<body>", 1)[1]
                self.assertEqual(HEX.findall(re.sub(r'href="[^"]*"|id="[^"]*"', "", body)), [])

    def test_the_report_host_takes_its_look_from_the_tokens(self):
        """The host serves the template in a sandboxed frame (its CSP allows no stylesheet link, so the host's own
        frame rules are inline); what the host draws itself has no colour and no inline style."""
        host = re.sub(r'srcdoc="[^"]*"', "", samples.PAGES["report"]())
        self.assertNotIn("style=", host)
        outside = re.sub(r"<style>.*?</style>", "", host, flags=re.S)
        self.assertEqual(HEX.findall(re.sub(r'href="[^"]*"|id="[^"]*"', "", outside)), [])
        self.assertIn("var(--", host)

    def test_no_old_class_is_written(self):
        old = ("alert", "notice", "draft-mark", "draft-strip", "draft-bar", "sticky-submit", "chips", "meta",
               "schedule", "trow-svg", "add-tile", "add-stage", "with-unit", "field", "boxes", "row", "links", "needs")
        for key, build in samples.PAGES.items():
            classes = {c for found in re.findall(r'class="([^"]+)"', build()) for c in found.split()}
            with self.subTest(key):
                self.assertEqual(sorted(classes & set(old)), [])

    def test_the_failed_run_says_its_state_in_a_word(self):
        page = samples.run()
        self.assertIn("Failed", page)
        self.assertIn('role="note"', page)  # why it ended, a callout before the steps
        self.assertIn("Why it ended", page)

    def test_a_running_run_is_a_detail_page_with_its_actions_behind_more(self):
        page = samples.run_going()
        main = page.split('<main class="wrap"', 1)[1]
        self.assertIn('class="back" href="/runs?project=acme%2Fshop"', main)
        head = main.split("</h1>", 1)[0]
        self.assertRegex(head, r'class="mark \w+ pill"')  # its state, a pill
        self.assertIn('<dl class="facts grid">', main)
        more = main.split("More actions", 1)[1].split("</details>", 1)[0]
        for action in ("Stop…", "Resume…", "The run’s log"):
            self.assertIn(action, more)

    def test_the_changed_step_carries_the_draft_mark_with_its_word(self):
        page = samples.PAGES["flow"]()
        self.assertRegex(page, r'data-state="draft"><svg[^>]*>.*?</svg><span>(?:new|changed|moved)</span>')
        self.assertNotIn("Unknown", page.split('data-state="draft"', 1)[1][:400])


class NoticesStayAnnouncedTest(unittest.TestCase):
    def test_the_result_of_an_action_is_a_live_callout(self):
        started = pages.notice("running", "Started", "Feature delivery runs now.")
        self.assertIn('role="status"', started)
        sent = flows_pages.notices({"done": "act", "what": "Feature delivery"}, "")
        self.assertIn('role="status"', sent)
        self.assertIn("Sent", sent)
        self.assertIn('role="status"', pages.change_started("Tracker"))


ASSETS = {"/desk.js", "/desk.css", "/design"}  # served by the Desk and the preview alike, not a sample
PREVIEW_OWN = {"/inbox"}  # drawn by preview._inbox, not a PAGES sample


def desk_branches() -> dict[str, set[str]]:
    """Each path `Desk.page` answers, with the names of the `*page` functions its branch calls: the most specific
    branch (`path == "/production"` inside `path in ("/production", "/production/project")`), so a path drawn with
    its sibling's page does not pass on the sibling's calls."""
    tree = ast.parse(inspect.getsource(server.Desk))
    page = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "page")
    found: dict[str, set[str]] = {}
    narrowest: dict[str, int] = {}  # how many paths the branch that set `found[path]` tests
    for node in ast.walk(page):
        if not (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)):
            continue
        test = node.test
        if not (isinstance(test.left, ast.Name) and test.left.id == "path"):
            continue
        literals = {c.value for c in ast.walk(test.comparators[0]) if isinstance(c, ast.Constant)
                    and isinstance(c.value, str) and c.value.startswith("/")}
        calls = {n.func.attr for b in node.body for n in ast.walk(b)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr.endswith("page")}
        for path in literals:
            if len(literals) < narrowest.get(path, len(literals) + 1):
                found[path], narrowest[path] = set(), len(literals)
            if len(literals) == narrowest[path]:
                found[path] |= calls
    return found


class PreviewKeepsStepWithDeskTest(unittest.TestCase):
    """The preview answers a Desk path with the page the Desk draws there: a new, renamed or re-drawn Desk page fails
    here instead of a look drawing the wrong page (#512)."""

    def test_the_walk_finds_the_desks_pages(self):
        self.assertTrue({"/", "/flows", "/fleet", "/costs"} <= set(desk_branches()))  # a walk that finds nothing proves nothing

    def test_every_route_is_a_path_the_desk_answers_with_the_same_page(self):
        branches = desk_branches()
        for path, key in samples.ROUTES.items():
            with self.subTest(path):
                self.assertIn(path, branches, "the Desk answers no such path")
                drawn = {n.func.attr for n in ast.walk(ast.parse(inspect.getsource(samples.PAGES[key])))
                         if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
                self.assertTrue(branches[path] & drawn, f"{path} draws {sorted(branches[path])}, its sample {key} draws none of them")

    def test_every_desk_page_is_a_route_or_named_with_its_reason(self):
        covered = set(samples.ROUTES) | set(samples.UNSAMPLED) | ASSETS | PREVIEW_OWN
        self.assertEqual(sorted(set(desk_branches()) - covered), [], "a Desk page with no ROUTES entry and no UNSAMPLED reason")
        self.assertTrue(all(samples.UNSAMPLED.values()))
        self.assertEqual(sorted((set(samples.UNSAMPLED) | set(samples.ROUTES)) - set(desk_branches())), [], "a path the Desk no longer answers")
        self.assertEqual(sorted(set(samples.ROUTES) & set(samples.UNSAMPLED)), [])


if __name__ == "__main__":
    unittest.main()
