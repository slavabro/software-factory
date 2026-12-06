"""The Overview, the Desk's command center: what it says in each state, that every part opens the page that owns it,
and that what isn't built yet says so with its owner and never shows a figure (docs/designs/desk.md, "The Overview")."""

from __future__ import annotations

import re
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from engine import delivery, ops, schedules
from engine.desk import overview, pages, repos
from engine.factory import ci_model, runlog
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


def product(state: str | None, says: str = "", next_: tuple[Any, ...] = ()) -> Any:
    health = None if state is None else Reading(SimpleNamespace(state=state, says=says), NOW.timestamp())
    instance = SimpleNamespace(instance=SimpleNamespace(environment="production"), health=health, running=None)
    return SimpleNamespace(project="local/demo", label="demo", instances=(instance,), problem="", next=next_)


def prod(*products: Any) -> Reading[Any]:
    return Reading(SimpleNamespace(products=products, undeclared=()), NOW.timestamp())


def step(name: str, begun_ago: float, took: float | None) -> runlog.StepRow:
    """A step that began `begun_ago` seconds before NOW and took `took` seconds (None: still open)."""
    begun = NOW - timedelta(seconds=begun_ago)
    return runlog.StepRow(1, name, 1, begun.isoformat(),
                          None if took is None else (begun + timedelta(seconds=took)).isoformat(), None)


def job(state: str, waited: float, ran: float = 0.0) -> Any:
    created = NOW.timestamp() - waited - ran
    started = None if state == "queued" else created + waited
    return ci_model.Job("j", "tests", ci_model.State(state), created, started,
                        started + ran if started is not None and state != "running" else None)


def pipe(state: str, jobs: tuple[Any, ...], took: float = 0.0, workflow: str = "CI") -> Any:
    created = NOW.timestamp() - took - 60
    return ci_model.Pipeline("p", workflow, ci_model.State(state), "main", "abc", "push", "t", created,
                             created + took, jobs=jobs)


def ci(*pipes: Any, stuck: tuple[Any, ...] = (), online: int = 0, busy: int = 0) -> dict[str, Reading[Any]]:
    health = {"own": ci_model.Health("own", True, "", online, busy)} if online else {}
    snap = ci_model.Snapshot("local/demo", "github", (), "", "", True, pipelines=pipes, stuck=stuck, health=health)
    return {"local/demo": Reading(snap, NOW.timestamp())}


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
        r = reads(github={"/r/demo": gh("failing")}, production=prod(product("down", "502 from /health")),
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
        for href, title in (("/runs", "Runs per day"), ("/costs", "Spend per day"), ("/ci", "CI minutes per run"),
                            ("/runs", "Time per step"), ("/engine", "Engine"), ("/fleet", "Machines")):
            self.assertIn(f'<h2><a href="{href}">{title} <span aria-hidden="true">›</span></a></h2>', html)
        for href, title in (("/projects", "Projects"), ("/projects", "Coming up")):
            self.assertIn(f'<h2><a href="{href}">{title}</a></h2>', html)
        for href, stage in (("/backlog", "Backlog"), ("/runs", "Running"), (pages.INBOX, "Waiting for you"),
                            ("/projects", "Factory PRs"), ("/ci", "CI"), ("/production", "Release"),
                            ("/production", "Production")):
            self.assertIn(f'<a class="rail-name" href="{href}">{stage}</a>', html)
        self.assertIn('href="/run?', html)  # the latest runs open their run page
        self.assertIn(">#7</a>", html)

    def test_quick_actions_go_through_their_confirm_page_or_form_and_only_with_a_form(self):
        r = reads(backlog={"local/demo": Reading({"open": 3, "waits": 1, "blocked": 0}, NOW.timestamp())})
        html = overview.quick_actions(r, SETTINGS, "f")
        self.assertTrue(html.startswith('<section class="card" id="actions">'))  # the one boxed part: you act from it
        self.assertIn("<dt>Unattended runs</dt>", html)  # each beside what it changes now
        self.assertIn("<span>Off</span>", html)
        self.assertIn("<span>Up to date</span>", html)
        self.assertIn('action="/confirm"', html)
        self.assertIn('<option value="local/demo/qa">demo · QA</option>', html)
        self.assertIn('action="/backlog/new"', html)
        self.assertIn("Turn unattended runs on…", html)
        self.assertNotIn("Deploy", html)  # no newer code: nothing to deploy
        plan = ops.DeployPlan("~/src/factory", "a" * 40, "main", "b1", "c" * 40, None)
        self.assertIn("Deploy the engine’s newer code…", overview.quick_actions(reads(plan=plan), SETTINGS, "f"))
        self.assertEqual(overview.quick_actions(r, SETTINGS, ""), "")

    def test_the_projects_table_says_each_cell_in_words(self):
        r = reads(github={"/r/demo": gh("passing")}, production=prod(product(None)),
                  backlog={"local/demo": Reading({"open": 3, "waits": 1, "blocked": 2}, NOW.timestamp())},
                  ci=ci(pipe("running", (job("queued", 120),))))
        html = overview.projects_html(r, SETTINGS)
        self.assertIn("<span>Passing</span>", html)
        self.assertIn(">not checked</a>", html)
        self.assertIn("3 open, 1 waits for you, 2 blocked", html)
        self.assertIn(">1 queued, 1 running</a>", html)
        self.assertIn("1 project · 1 in production, 0 healthy · 1 flow, 0 on a schedule · 3 open tasks · "
                      "0 factory PRs", html)  # how many of everything, in one line
        foot = html.split("<tfoot>")[1]
        self.assertIn('<td>All</td><td data-label="Main CI">all passing</td><td data-label="CI now">1 queued</td>'
                      '<td data-label="Factory PRs">0</td>', foot)  # and the totals under
        self.assertIn('<td data-label="Tasks">3 open</td>', foot)
        being_read = overview.projects_html(reads(production=Reading(), backlog={"local/demo": Reading()},
                                                  ci={"local/demo": Reading()}), SETTINGS)
        self.assertIn("<span>Reading…</span>", being_read)

    def test_a_stopped_engine_still_renders_and_says_so(self):
        html = overview.page(SETTINGS, reads(live=pages.Live(None, "connection refused", reachable=False)))
        self.assertIn("<span>Engine stopped</span>", html)
        self.assertIn("Can’t tell while the engine isn’t answering.", html)  # never "no CI" when it can't tell
        self.assertIn('data-state="planned"', html)  # the rest of the page stands

    def test_agent_written_text_renders_escaped(self):
        script = "<script>alert(1)</script>"
        r = reads(runs=[run("failed", 1, subject=script)], waiting=[], live=pages.Live(
            snap(view((flow(True, note=script),))), pollers={"b1": NOW}))
        html = overview.page(SETTINGS, r, "f")
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)


class FlowOfWorkTest(unittest.TestCase):
    def stage(self, html: str, name: str) -> str:
        return html.split(f'href="{dict(STAGES)[name]}">{name}</a>')[1].split("</li>")[0]

    def test_each_stage_counts_what_sits_in_it_and_the_longest_wait_is_marked(self):
        waiting = [{"run": "rv-1", "since": (NOW - timedelta(days=2)).isoformat()}]
        working = run(None, 0.5, id="ap-1", steps=[step("apply", 600, None)])
        at_decision = run(None, 50, id="rv-1", process="review", steps=[step("review", 2 * 86400, None)])
        pr = repos.PR(7, "t", "https://x/7", "factory/x", False, (NOW - timedelta(hours=5)).isoformat())
        r = reads(waiting=waiting, open_runs=[at_decision, working],
                  github={"/r/demo": repos.RepoGitHub(gh("passing").ci, Reading((pr,), 1.0))},
                  backlog={"local/demo": Reading({"open": 9, "blocked": 2, "by_hand": 0, "in_flow": 1}, 1.0)},
                  ci=ci(pipe("queued", (job("queued", 240),)), online=2, busy=2))
        html = overview.flow_html(r)
        self.assertIn("Work has waited longest at waiting for you: 2 days.", html)
        self.assertIn('data-state="bottleneck"', self.stage(html, "Waiting for you"))
        self.assertEqual(html.count('data-state="bottleneck"'), 1)
        self.assertIn("9 <span", self.stage(html, "Backlog"))
        self.assertIn("2 blocked", self.stage(html, "Backlog"))
        running = self.stage(html, "Running")  # the run at a decision is counted where it waits, not here
        self.assertIn('1 <span class="note">run</span>', running)
        self.assertIn("1 at apply", running)
        self.assertIn("the oldest open 5 h", self.stage(html, "Factory PRs"))
        ci_html = self.stage(html, "CI")
        self.assertIn('1 <span class="note">queued</span>', ci_html)
        self.assertIn("the longest wait 4 min", ci_html)
        self.assertIn("0 of 2 own runners free", ci_html)

    def test_a_run_in_a_step_past_twice_its_usual_is_slow(self):
        history = [run("ok", 20 + i, id=f"ap-{i}", steps=[step("apply", 3600 * (20 + i), 60)]) for i in range(3)]
        slow = run(None, 0.5, id="ap-9", steps=[step("apply", 600, None)])
        html = overview.flow_html(reads(runs=history, open_runs=[slow]))
        running = self.stage(html, "Running")
        self.assertIn("<span>1 slow</span>", running)
        self.assertIn("apply for 10 min, usually 1 min", running)
        quick = overview.flow_html(reads(runs=history, open_runs=[run(None, 0.5, id="ap-8",
                                                                      steps=[step("apply", 90, None)])]))
        self.assertNotIn("slow", self.stage(quick, "Running"))

    def test_ci_stuck_and_waiting_are_said_in_the_stage_the_finding_and_needs_you(self):
        queued = job("queued", 900)
        stuck = ci_model.Stuck(pipe("queued", (queued,)), queued, "no runner has the label it asks for",
                               "Bring a runner online, or move CI to hosted runners.")
        r = reads(ci=ci(pipe("queued", (queued,)), stuck=(stuck,)))
        self.assertIn("<span>1 stuck</span>", self.stage(overview.flow_html(r), "CI"))
        broken = overview.problems(r, SETTINGS)
        self.assertIn("CI: 1 job waits for a runner, the longest 15 min.", overview.finding(r, SETTINGS, broken))
        needs = overview.needs_html(broken)
        self.assertIn("<span>CI job stuck</span>", needs)
        self.assertIn("no runner has the label it asks for", needs)
        self.assertIn("Bring a runner online", needs)

    def test_releases_on_their_way_and_products_healthy_are_counted(self):
        nexts = (delivery.Next("staging", "waits", "waits for your yes"), delivery.Next("production", "current", ""))
        r = reads(production=prod(product("healthy", next_=nexts), product("down")))
        html = overview.flow_html(r)
        release = self.stage(html, "Release")
        self.assertIn('1 <span class="note">on the way</span>', release)
        self.assertIn("1 waits for you", release)
        production = self.stage(html, "Production")
        self.assertIn('1 of 2 <span class="note">healthy</span>', production)
        self.assertIn("<span>1 down</span>", production)
        unread = overview.flow_html(reads(production=prod(product("healthy", next_=(
            delivery.Next("production", "unknown", "not read yet"),)))))
        self.assertIn("1 can’t tell yet", self.stage(unread, "Release"))  # never "up to date" when it can't tell

    def test_with_nothing_anywhere_it_says_so_and_marks_no_stage(self):
        html = overview.flow_html(reads())
        self.assertIn("Nothing is waiting anywhere.", html)
        self.assertNotIn('data-state="bottleneck"', html)


STAGES = (("Backlog", "/backlog"), ("Running", "/runs"), ("Waiting for you", pages.INBOX),
          ("Factory PRs", "/projects"), ("CI", "/ci"), ("Release", "/production"), ("Production", "/production"))


class TrendsTest(unittest.TestCase):
    def test_runs_per_day_draw_what_didnt_finish_hollow_and_say_so_in_words(self):
        html = overview.runs_trend(reads(runs=[run("ok", 1), run("failed", 2), run("ok", 30)]), SETTINGS)
        self.assertIn('3 <span class="note">in 14 days · 1 didn’t finish</span>', html)
        self.assertIn('class="hollow"', html)
        self.assertIn("didn’t finish</span>", html)  # the legend names the shape

    def test_time_per_step_says_which_took_the_most_and_counts_an_open_step_to_now(self):
        runs = [run("ok", 3, steps=[step("check", 3 * 3600, 60), step("review", 3 * 3600 - 60, 540)])]
        waiting = run(None, 1, id="rv", steps=[step("review", 3600, None)])
        html = overview.steps_trend(reads(runs=runs, open_runs=[waiting]))
        self.assertIn('review <span class="note">took the most, 99%</span>', html)
        self.assertIn("one still open", html)
        self.assertIn("too few to say what is usual", html)

    def test_ci_minutes_draw_the_wait_for_a_runner_apart_or_say_how_few(self):
        few = overview.ci_trend(reads(ci=ci(pipe("passed", (job("passed", 30, 300),), 330))))
        self.assertIn("1 finished run so far: too few to draw.", few)
        three = overview.ci_trend(reads(ci=ci(*(pipe("passed", (job("passed", 120, 300),), 420) for _ in range(3)))))
        self.assertIn('class="hollow"', three)
        self.assertIn("waiting for a runner", three)
        self.assertIn("a usual run", three)


if __name__ == "__main__":
    unittest.main()
