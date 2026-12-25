"""The Desk's Line tab (desk/line_pages.py): the limits, the lane, the run places and the ruler, each drawn from the
read the API and the CLI return (CLAUDE.md rule 12)."""

from __future__ import annotations

import unittest

from engine import ops
from engine.desk import line_pages
from engine.desk.settings_pages import section_anchor
from engine.settings import EngineSettings
from tests.repo_fixture import make_repo
from tests.test_desk import Isolated, Served

PROJECT = "local/demo"


def figure(key: str, value: float | None, limit: int, backing: int = 5, least: int = 3, unit: str = "hours") -> dict:
    over = value is not None and backing >= least and value > limit
    return {"key": key, "words": key.replace("_", " "), "unit": unit, "value": value, "limit": limit,
            "backing": backing, "least": least, "over": over}


class LineServedTest(unittest.TestCase, Isolated, Served):
    def setUp(self):
        self.base = self.isolate(self)
        self.repo, _, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        self.settings = EngineSettings(repos=(str(self.repo),), time_zone="UTC", server_port=1)
        self.serve(self, self.settings)
        self.sign_in()

    def test_the_line_tab_draws_the_same_reads_the_api_returns(self):
        status, _, page = self.get(f"/line?project={PROJECT}")
        self.assertEqual(status, 200)
        self.assertIn('aria-current="page"', page)
        self.assertIn("Under every limit.", page)  # the finding first: nothing has run, nothing is over
        for f in ops.limits(self.settings, PROJECT).figures:  # every number of the read, against its limit
            self.assertIn(f.words, page)
        self.assertIn("Nothing waits in the lane.", page)
        self.assertIn("No run holds a place.", page)
        self.assertIn("No run in this window.", page)
        self.assertIn(f'href="/settings?project={PROJECT.replace("/", "%2F")}#{section_anchor("limits")}"',
                      page)  # where they change
        self.assertEqual(self.get("/line?project=elsewhere")[0], 404)
        self.assertEqual(self.get(f"/line?project={PROJECT}&since=never")[0], 200)  # a bad window: said in its part

    def test_a_crossed_limit_and_a_held_lane_are_the_finding_and_the_rest_says_why(self):
        reads = {"limits": ({"window": 20, "tasks": ["1.1", "1.2"], "until": "", "over": ["lead_hours"],
                             "stops": ["lead_hours"], "ended": None,
                             "says": "lead time is 30.0 h, over its limit of 24 h",
                             "figures": [figure("lead_hours", 30.0, 24), figure("failed_percent", 50, 20, 1),
                                         figure("open_hours", None, 48)]}, ""),
                 "landing": ({"held": "main's checks are red", "since": "2026-12-25T06:00:00+00:00",
                              "queue": [{"pr": 7, "title": "Fix the line", "state": "queued", "priority": 1,
                                         "reason": "", "outcome": "", "updated": "2026-12-25T06:01:00+00:00"}],
                              "recent": []}, ""),
                 "places": (None, "no engine"), "ruler": (None, "since: a window like 7d")}
        page = line_pages.line_page(self.settings, PROJECT, "7d", reads)
        self.assertIn("Over a limit: lead time is 30.0 h, over its limit of 24 h. Only a fix to the line starts. "
                      "The lane holds: main&#x27;s checks are red.", page)
        self.assertIn("Too few to judge", page)  # 1 run under its least of 3
        self.assertIn("Nothing to measure", page)
        self.assertIn("#7", page)
        self.assertIn("queued · first", page)
        self.assertIn("no engine", page)  # a part that couldn't be read says why, in its place

    def test_a_stop_the_person_ended_is_said_and_starts_tasks_again(self):
        reading = {"window": 20, "tasks": ["1.1"], "until": "", "over": ["lead_hours"], "stops": [], "says": "",
                   "ended": {"keys": ["lead_hours"], "by": "your answer to support", "at": "2026-12-25T06:00:00+00:00"},
                   "figures": [figure("lead_hours", 30.0, 24)]}
        page = line_pages.line_page(self.settings, PROJECT, "7d", {
            "limits": (reading, ""), "landing": (None, "x"), "places": (None, "x"), "ruler": (None, "x")})
        self.assertIn("Over a limit, but the stop was ended at 2026-12-25T06:00:00+00:00 (your answer to support)", page)
        self.assertIn("Over, stop ended", page)


if __name__ == "__main__":
    unittest.main()
