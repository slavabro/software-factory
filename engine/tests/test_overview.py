"""The Overview, the Desk's command center: what it says in each state, that every part opens the page that owns it,
and that what isn't built yet says so with its owner and never shows a figure (docs/designs/desk.md, "The Overview")."""

from __future__ import annotations

import re
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from engine import ops, schedules
from engine.desk import overview, pages, repos
from engine.factory import runlog
from engine.readings import Reading
from engine.settings import EngineSettings

NOW = datetime(2026, 11, 18, 9, 0, tzinfo=timezone.utc)
SETTINGS = EngineSettings(time_zone="UTC", unattended=False)


def view(flows: tuple[ops.FlowSchedule, ...] = (), problem: Any = None) -> ops.RepoView:
    return ops.RepoView("/r/demo", "/r/demo", "local/demo", processes={"qa": "QA"}, flows=flows,
                        problem=problem)


def snap(*repos_: ops.RepoView) -> ops.EngineSnapshot:
    build = ops.BuildView("b1", "f00d", True, ops.BuildStatus("b1", True, True, "unspecified", False))
    return ops.EngineSnapshot(SETTINGS, repos_ or (view(),), (), (build,), "b1")


def flow(paused: bool, note: str = "", process: str = "qa") -> ops.FlowSchedule:
    sid = f"schedule/demo/flow-{process}-0"
    return ops.FlowSchedule("demo", process, 0, ops.ScheduleView(sid, "demo", f"flow-{process}-0", paused, note,
                                                                  NOW + timedelta(hours=1)))


def run(result: str | None, hours_ago: float, **kw: Any) -> runlog.Run:
    started = (NOW - timedelta(hours=hours_ago)).isoformat()
    return runlog.Run(**{**dict(id=f"qa-{hours_ago}", project="local/demo", root="/r/demo", process="qa",
                                target="task", subject="7", who="", session="", executor="engine", billing="plan", started=started,
                                ended=None if result is None else started, result=result), **kw})


def costs(today: float, days: list[float], meters: list[dict[str, Any]] | None = None) -> Reading[Any]:
    by_day = [(f"2026-11-{i + 1:02d}", v) for i, v in enumerate(days + [today])]
    return Reading(ops.CostsView(30, {}, today, by_day, [], [], [], [], meters or []), NOW.timestamp())


def product(state: str | None, says: str = "") -> Any:
    health = None if state is None else Reading(SimpleNamespace(state=state, says=says), NOW.timestamp())
    instance = SimpleNamespace(instance=SimpleNamespace(environment="production"), health=health, running=None)
    return SimpleNamespace(project="local/demo", label="demo", instances=(instance,), problem="")


def reads(**kw: Any) -> overview.Reads:
    live = kw.pop("live", None) or pages.Live(snap(), pollers={"b1": NOW})
    return overview.Reads(live=live, now=NOW.timestamp(), **kw)


def gh(state: str) -> repos.RepoGitHub:
    return repos.RepoGitHub(repos.Reading(repos.CI(state, "abc", "https://ci/1", ("tests",)), 1.0),
                            repos.Reading((), 1.0))


class FindingTest(unittest.TestCase):
    def test_a_quiet_day_says_so_in_one_sentence(self):
        said = overview.finding(reads(), SETTINGS, [])
        self.assertEqual(said, "Nothing waits for you. Nothing is broken. No run in the last 24 h. "
                               "Unattended runs are off.")

    def test_it_counts_what_waits_what_is_broken_the_runs_and_the_spend_against_a_usual_day(self):
        r = reads(waiting=[{"since": NOW.isoformat()}] * 2,
                  runs=[run("ok", 1), run("failed", 2), run(None, 3), run("ok", 30)],
                  costs=costs(4.0, [2.0, 3.0, 2.0, 2.0]))
        broken = overview.problems(reads(github={"/r/demo": gh("failing")}), SETTINGS)
        said = overview.finding(r, EngineSettings(unattended=True), broken)
        self.assertIn("2 decisions wait for you.", said)
        self.assertIn("1 thing is broken (below).", said)
        self.assertIn("3 runs in the last 24 h, 1 didn’t finish, 1 still open.", said)  # the 30 h old one isn't
        self.assertIn("$4.00 spent today; a usual day is $2.00.", said)
        self.assertIn("Unattended runs are on.", said)


class VitalsTest(unittest.TestCase):
    def test_each_figure_opens_its_page(self):
        html = overview.vitals(reads(costs=costs(1.0, [1.0] * 5)), SETTINGS, [], "tok")
        for href in (pages.INBOX, "#needs", "/runs", "/costs", "/engine", "#actions"):
            self.assertIn(f'href="{href}"', html)

    def test_the_switch_reads_as_a_word_and_a_shape(self):
        off = overview.vitals(reads(), EngineSettings(unattended=False), [])
        self.assertIn('data-state="paused"', off)
        self.assertIn("<span>Off</span>", off)
        on = overview.vitals(reads(), EngineSettings(unattended=True), [])
        self.assertIn('data-state="active"', on)
        self.assertIn('href="/engine"', off)  # no form, no Quick actions on the page: the label opens Engine

    def test_spend_being_read_says_so_and_a_failed_read_says_why(self):
        reading = overview.vitals(reads(costs=Reading()), SETTINGS, [])
        self.assertIn("<span>Reading…</span>", reading)
        failed = overview.vitals(reads(costs=Reading(error="transcripts unreadable")), SETTINGS, [])
        self.assertIn("<span>Couldn’t read</span>", failed)
        self.assertIn("transcripts unreadable", failed)


class NeedsYouTest(unittest.TestCase):
    def test_main_ci_failing_a_product_down_and_a_budget_near_each_need_you_with_their_page(self):
        meter = {"state": "near", "word": "Near its limit", "label": "Monthly spend", "window": "this month",
                 "used": "$90", "limit": "$100", "hard": True}
        r = reads(github={"/r/demo": gh("failing")}, production=Reading(SimpleNamespace(
            products=(product("down", "502 from /health"),), undeclared=()), NOW.timestamp()),
                  costs=costs(1.0, [1.0], [meter]))
        html = overview.needs_html(overview.problems(r, SETTINGS))
        self.assertIn("<span>Main’s CI fails</span>", html)
        self.assertIn('href="/ci/project?project=local%2Fdemo"', html)
        self.assertIn("<span>Down</span>", html)
        self.assertIn("production: 502 from /health", html)
        self.assertIn('href="/costs"', html)
        self.assertIn("$90 of $100 · stops runs", html)

    def test_new_flows_and_flows_paused_after_failures_need_you_with_their_note_and_ways_out(self):
        new = flow(True, note=schedules.NEW_FLOW_NOTE)
        failing = flow(True, note="paused after 3 failed runs in a row; last: run qa-1", process="upgrade")
        r = reads(live=pages.Live(snap(view((new, failing))), pollers={"b1": NOW}))
        html = overview.needs_html(overview.problems(r, SETTINGS, "f"))
        self.assertIn("demo · qa", html)
        self.assertIn("<span>Waits for a first run by hand</span>", html)
        self.assertIn("demo · upgrade", html)
        self.assertIn("paused after 3 failed runs in a row; last: run qa-1", html)
        self.assertIn('action="/act/resume"', html)
        self.assertIn("flow-run", html)  # Run once now…, through its confirm page
        self.assertIn("Nothing needs you", overview.needs_html(overview.problems(reads(), SETTINGS)))


class PlaceholderTest(unittest.TestCase):
    def test_what_isnt_built_says_so_names_its_owner_and_shows_no_figure(self):
        html = overview.page(SETTINGS, reads(), "f")
        tiles = {re.search(r"<h2>(.*?)</h2>", t).group(1): t for t in html.split('<div class="tile planned">')[1:]}
        self.assertEqual(sorted(tiles), sorted(title for title, *_ in overview.PLANNED))
        for title, _, key, name in overview.PLANNED:
            tile = tiles[title]
            self.assertIn('data-state="planned"', tile)
            self.assertIn("<span>Not built yet</span>", tile)
            self.assertIn(f"#{key} {name}", tile)
            words = re.sub(r"<[^>]+>", " ", tile).replace(f"#{key}", "")
            self.assertIsNone(re.search(r"\d", words), f"a figure in the {title} placeholder: {words}")
        self.assertIn("#209 Control, build boxes and Run sidecars", html)


class PageTest(unittest.TestCase):
    def test_every_window_opens_the_page_that_owns_its_detail(self):
        html = overview.page(SETTINGS, reads(costs=costs(1.0, [1.0] * 5), runs=[run("ok", 1)]), "f")
        for href, title in (("/runs", "Runs, last 24 h"), ("/costs", "Spend today"), ("/production", "Production"),
                            ("/engine", "Engine"), ("/projects", "Coming up"), ("/fleet", "Machines")):
            self.assertIn(f'<h2><a href="{href}">{title} <span aria-hidden="true">›</span></a></h2>', html)
        self.assertIn('<h2><a href="/projects">Projects</a></h2>', html)
        self.assertIn('href="/run?', html)  # the latest runs open their run page
        self.assertIn(">#7</a>", html)

    def test_quick_actions_go_through_their_confirm_page_or_form_and_only_with_a_form(self):
        r = reads(backlog={"local/demo": Reading({"open": 3, "waits": 1, "blocked": 0}, NOW.timestamp())})
        html = overview.quick_actions(r, SETTINGS, "f")
        self.assertIn('action="/confirm"', html)
        self.assertIn('<option value="local/demo/qa">demo · QA</option>', html)
        self.assertIn('action="/backlog/new"', html)
        self.assertIn("Turn unattended runs on…", html)
        self.assertNotIn("Deploy", html)  # no newer code: nothing to deploy
        plan = ops.DeployPlan("~/src/factory", "a" * 40, "main", "b1", "c" * 40, None)
        self.assertIn("Deploy the engine’s newer code…", overview.quick_actions(reads(plan=plan), SETTINGS, "f"))
        self.assertEqual(overview.quick_actions(r, SETTINGS, ""), "")

    def test_the_projects_table_says_each_cell_in_words(self):
        r = reads(github={"/r/demo": gh("passing")}, production=Reading(SimpleNamespace(
            products=(product(None),), undeclared=()), NOW.timestamp()),
                  backlog={"local/demo": Reading({"open": 3, "waits": 1, "blocked": 2}, NOW.timestamp())})
        html = overview.projects_html(r, SETTINGS)
        self.assertIn("<span>Passing</span>", html)
        self.assertIn(">not checked</a>", html)
        self.assertIn("3 open, 1 waits for you, 2 blocked", html)
        being_read = overview.projects_html(reads(production=Reading(), backlog={"local/demo": Reading()}), SETTINGS)
        self.assertIn("<span>Reading…</span>", being_read)

    def test_a_stopped_engine_still_renders_and_says_so(self):
        html = overview.page(SETTINGS, reads(live=pages.Live(None, "connection refused", reachable=False)))
        self.assertIn("<span>Engine stopped</span>", html)
        self.assertIn('data-state="planned"', html)  # the rest of the page stands

    def test_agent_written_text_renders_escaped(self):
        script = "<script>alert(1)</script>"
        r = reads(runs=[run("failed", 1, subject=script)], waiting=[], live=pages.Live(
            snap(view((flow(True, note=script),))), pollers={"b1": NOW}))
        html = overview.page(SETTINGS, r, "f")
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)


if __name__ == "__main__":
    unittest.main()
