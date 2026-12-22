"""Every page that moved onto the design system (#434), drawn from its sample (desk/samples.py) by the real page
function: in the one frame, with no stylesheet, inline style or colour of its own, and every state in a word and a
shape. The looks (`/sample/<key>`, desk/preview.py) open the same samples."""

from __future__ import annotations

import re
import unittest

from engine.desk import flows_pages, pages, preview, samples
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


if __name__ == "__main__":
    unittest.main()
