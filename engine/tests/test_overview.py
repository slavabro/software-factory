"""The Overview, the Desk's command center: what it says in each state, that every part opens the page that owns it,
and that what isn't built yet says so with its owner and never shows a figure (docs/designs/desk.md, "The Overview")."""

from __future__ import annotations

import re
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

from engine import delivery, ops, readings, schedules
from engine.desk import overview, pages, repos
from engine.factory import ci_model, runlog
from engine.readings import READERS, Reading
from engine.settings import EngineSettings

NOW = datetime(2026, 11, 18, 9, 0, tzinfo=timezone.utc)
SETTINGS = EngineSettings(time_zone="UTC", unattended=False)


def view(flows: tuple[ops.FlowSchedule, ...] = (), problem: Any = None) -> ops.RepoView:
    return ops.RepoView("/r/demo", "/r/demo", "local/demo", processes={"qa": "QA"}, flows=flows,
                        problem=problem)


def snap(*repos_: ops.RepoView) -> ops.EngineSnapshot:
    build = ops.BuildView("b1", "f00d", True, ops.BuildStatus("b1", True, True))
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


def now_run(id_: str, step: str = "Apply the change", since: float = 600, **kw: Any) -> ops.FlowRunNow:
    """An open run as ops.open_flow_runs names it: its step `since` seconds ago."""
    fields = dict(id=id_, process="qa", flow="QA", target="project", subject="", step=step, waits_for_you=False,
                  since=(NOW - timedelta(seconds=since)).isoformat(), step_id="apply")
    return ops.FlowRunNow(**{**fields, **kw})


def running(*runs_: ops.FlowRunNow) -> dict[str, Reading[Any]]:
    return {"local/demo": Reading(list(runs_), NOW.timestamp())}


def tasks(**counts: int) -> Reading[Any]:
    return Reading(overview.Tasks({"open": 0, "waits": 0, "blocked": 0, "by_hand": 0, "in_flow": 0, **counts}),
                   NOW.timestamp())


def gh(state: str) -> repos.RepoGitHub:
    return repos.RepoGitHub(repos.Reading(repos.CI(state, "abc", "https://ci/1", ("tests",)), NOW.timestamp() - 120),
                            repos.Reading((), NOW.timestamp() - 120))


class FindingTest(unittest.TestCase):
    def test_a_quiet_day_says_so_in_one_sentence(self):
        said = overview.finding(reads(), SETTINGS, [])
        self.assertEqual(said, "Nothing waits for you. Nothing is broken. No run in the last 24 h. "
                               "Unattended runs are off.")

    def test_nothing_is_broken_only_once_every_read_problems_uses_came_back(self):
        for unread in (reads(costs=Reading()), reads(github={"/r/demo": repos.RepoGitHub(Reading(), Reading())}),
                       reads(production=Reading())):
            said = overview.finding(unread, SETTINGS, [])
            self.assertIn("What is broken is being read.", said)
            self.assertNotIn("Nothing is broken.", said)
            self.assertIn(f"what is broken: {pages.FIRST_READ}", overview.vitals(unread, SETTINGS, []))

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


    def test_the_queue_sentence_comes_from_one_helper(self):
        queue = READERS["inbox"]
        cases = {
            "waiting": (reads(waiting=[{"since": NOW.isoformat()}]), "1 decision waits for you."),
            "never read": (reads(), "Nothing waits for you."),  # given as it is (no kept read): known
            "being read": (reads(inbox=Reading(reader=queue)), "What waits for you is being read."),
            "failed": (reads(inbox=Reading(error="locked", tried_at=1.0, reader=queue)),
                       "What waits for you couldn’t be read."),
            "read and empty": (reads(inbox=Reading(([], []), NOW.timestamp(), reader=queue)), "Nothing waits for you."),
        }
        for name, (r, sentence) in cases.items():
            self.assertEqual(overview.waits_sentence(r), sentence, name)
            self.assertTrue(overview.finding(r, SETTINGS, []).startswith(sentence), name)  # the finding says it
            tile = overview.vitals(r, SETTINGS, []).split('href="#needs"')[0]  # the vitals' Waiting for you
            self.assertEqual("Reading…" in tile, "being read" in sentence, name)  # the vitals agree
            self.assertEqual("Couldn’t read" in tile, "couldn’t" in sentence, name)

    def test_what_is_broken_unread_says_under_way_or_which_part_failed(self):
        runs, costs_ = READERS["overview.runs"], READERS["costs"]
        failed_runs = Reading(error="database is locked", tried_at=1.0, reader=runs)
        cases = {
            "the engine being read": (reads(live=pages.Live(None, reading=True)), (True, "", "")),
            "a first read under way": (reads(costs=Reading(reader=costs_)), (True, "", "")),
            "the run log failed": (reads(runs_read=failed_runs), (False, "the run log", "database is locked")),
            "a problem read failed": (reads(costs=Reading(error="transcripts unreadable", tried_at=1.0, reader=costs_)),
                                      (False, "the session transcripts", "transcripts unreadable")),
            "one under way, one failed": (reads(runs_read=failed_runs, costs=Reading(reader=costs_)), (True, "", "")),
        }
        for name, (r, want) in cases.items():
            got = overview.broken_unread(r)
            self.assertIsNotNone(got, name)
            assert got is not None
            self.assertEqual((got.reading, got.part, got.why), want, name)
        self.assertIsNone(overview.broken_unread(reads(runs_read=Reading([], NOW.timestamp(), reader=runs),
                                                       costs=costs(1.0, [1.0]))))  # all read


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
        r = reads(backlog={"local/demo": tasks(open=3, waits=1)})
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
                  backlog={"local/demo": tasks(open=3, waits=1, blocked=2)},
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
        working = now_run("ap-1")
        at_decision = now_run("rv-1", "Approve the review", 2 * 86400, waits_for_you=True)
        pr = repos.PR(7, "t", "https://x/7", "factory/x", False, (NOW - timedelta(hours=5)).isoformat())
        r = reads(waiting=waiting, running=running(at_decision, working),
                  github={"/r/demo": repos.RepoGitHub(gh("passing").ci, Reading((pr,), 1.0))},
                  backlog={"local/demo": tasks(open=9, blocked=2, in_flow=1)},
                  ci=ci(pipe("queued", (job("queued", 240),)), online=2, busy=2))
        html = overview.flow_html(r)
        self.assertIn("Work has waited longest at Waiting for you: 2 days.", html)
        self.assertIn('data-state="bottleneck"', self.stage(html, "Waiting for you"))
        self.assertEqual(html.count('data-state="bottleneck"'), 1)
        self.assertIn("9 <span", self.stage(html, "Backlog"))
        self.assertIn("2 blocked", self.stage(html, "Backlog"))
        running_ = self.stage(html, "Running")  # the run at a decision is counted where it waits, not here
        self.assertIn('1 <span class="note">run</span>', running_)
        self.assertIn("1 at Apply the change", running_)  # the step's name, never its id
        self.assertIn("the oldest ready for review open 5 h", self.stage(html, "Factory PRs"))
        ci_html = self.stage(html, "CI")
        self.assertIn('1 <span class="note">queued</span>', ci_html)
        self.assertIn("the longest wait 4 min", ci_html)
        self.assertIn("0 of 2 own runners free", ci_html)

    def test_a_run_in_a_step_past_how_far_its_usual_strays_is_slow(self):
        history = [run("ok", 20 + i, id=f"ap-{i}", steps=[step("apply", 3600 * (20 + i), took)])
                   for i, took in enumerate((30, 60, 90, 120))]  # usually 75 s, straying up to 225 s
        html = overview.flow_html(reads(runs=history, running=running(now_run("ap-9"))))
        stage = self.stage(html, "Running")
        self.assertIn("<span>1 slow</span>", stage)
        self.assertIn("Apply the change for 10 min, usually 1 min", stage)
        quick = overview.flow_html(reads(runs=history, running=running(now_run("ap-8", since=90))))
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

    def test_a_product_reads_as_its_worst_instance_the_production_pages_way(self):
        stale = Reading(SimpleNamespace(state="healthy", says=""), NOW.timestamp() - 3600,
                        reader=readings.READERS["instance.health"])
        old = SimpleNamespace(instance=SimpleNamespace(environment="production"), health=stale, running=None)
        p = SimpleNamespace(project="local/demo", label="demo", instances=(old,), problem="", next=())
        self.assertEqual(overview.product_health(p), "unknown")  # a stale reading can't say it is healthy
        degraded, down = product("degraded"), product("down")
        both = SimpleNamespace(**{**vars(down), "instances": degraded.instances + down.instances})
        self.assertEqual(overview.product_health(both), pages.serving_state(both.instances))
        self.assertEqual(overview.product_health(both), "down")

    def test_with_nothing_anywhere_it_says_so_and_marks_no_stage(self):
        html = overview.flow_html(reads())
        self.assertIn("Nothing is waiting anywhere.", html)
        self.assertNotIn('data-state="bottleneck"', html)


class UnreadTest(unittest.TestCase):
    """A read that failed says so, with why; one that hasn't come back says it is being read; a part read from some
    projects only says how many: never a zero the page doesn't know."""

    def stage(self, html: str, name: str) -> str:
        return FlowOfWorkTest.stage(self, html, name)  # type: ignore[arg-type]

    def two(self, first: Reading[Any], second: Reading[Any]) -> dict[str, Reading[Any]]:
        return {"local/demo": first, "local/other": second}

    def test_every_stage_says_it_couldnt_read_with_why(self):
        down = Reading(error="gh: HTTP 502")
        r = reads(backlog={"local/demo": Reading(error="tracker: 401")},
                  github={"/r/demo": repos.RepoGitHub(gh("passing").ci, down)},
                  ci={"local/demo": Reading(error="GitHub Actions: rate limited")},
                  production=Reading(error="deploy record unreadable"),
                  running={"local/demo": Reading(error="run log locked")})
        html = overview.flow_html(r)
        for name, why in (("Backlog", "tracker: 401"), ("Factory PRs", "gh: HTTP 502"), ("CI", "rate limited"),
                          ("Release", "deploy record unreadable"), ("Production", "deploy record unreadable"),
                          ("Running", "run log locked")):
            stage = self.stage(html, name)
            self.assertIn("<span>Couldn’t read</span>", stage, name)
            self.assertIn(why, stage, name)
            self.assertNotIn("Reading…", stage, name)
        self.assertIn("Couldn’t read Backlog, Running, Factory PRs, CI, Release, Production.", html)
        self.assertNotIn("Nothing is waiting anywhere", html)

    def test_a_read_under_way_says_so_and_some_read_says_how_many(self):
        html = overview.flow_html(reads(backlog={"local/demo": Reading()}))
        self.assertIn("<span>Reading…</span>", self.stage(html, "Backlog"))
        some = overview.flow_html(reads(
            backlog=self.two(tasks(open=4), Reading(error="tracker: 401")),
            ci={**ci(pipe("passed", ())), "local/other": Reading(error="rate limited")},
            running={**running(now_run("a")), "local/other": Reading(error="locked")}))
        self.assertIn("1 of 2 read", self.stage(some, "Backlog"))
        self.assertIn("4 <span", self.stage(some, "Backlog"))
        self.assertIn("1 of 2 read", self.stage(some, "CI"))
        self.assertIn("1 of 2 read", self.stage(some, "Running"))

    def test_a_run_log_that_cant_be_read_is_said_where_runs_show(self):
        failed = Reading(error="database is locked", tried_at=1.0, reader=READERS["overview.runs"])
        r = reads(runs_read=failed)
        self.assertIn("The run log couldn’t be read, so the runs are unknown.", overview.finding(r, SETTINGS, []))
        vitals = overview.vitals(r, SETTINGS, [])
        self.assertIn("<span>Couldn’t read</span>", vitals)
        self.assertIn("database is locked", vitals)
        for tile in (overview.runs_trend(r, SETTINGS), overview.steps_trend(r)):
            self.assertIn("<span>Couldn’t read</span>", tile)
            self.assertIn("the run log: database is locked", tile)
            self.assertNotIn("No ", tile)  # never "no run" when it can't tell
        stage = FlowOfWorkTest.stage(self, overview.flow_html(  # type: ignore[arg-type]
            reads(runs_read=failed, running=running(now_run("a")))), "Running")
        self.assertIn("the run log couldn’t be read", stage)


class RunCountTest(unittest.TestCase):
    """The Overview counts runs the Runs page's way (pages.run_outcome)."""

    def test_stopped_and_rejected_didnt_finish_and_a_refused_run_didnt_start(self):
        day = [run("ok", 1), run("stopped", 2), run("rejected", 3), run("skipped", 4), run(None, 5)]
        said = overview.finding(reads(runs=day), SETTINGS, [])
        self.assertIn("5 runs in the last 24 h, 2 didn’t finish, 1 didn’t start, 1 still open.", said)
        self.assertIn("2 didn’t finish, 1 didn’t start", overview.vitals(reads(runs=day), SETTINGS, []))
        trend = overview.runs_trend(reads(runs=day), SETTINGS)
        self.assertIn('class="dashed"', trend)  # didn't start: a shape of its own
        self.assertIn("didn’t start</span>", trend)
        page = pages.runs_page(SETTINGS, day)
        self.assertIn("5 runs: 2 didn’t finish, 1 didn’t start, 1 still open.", page)

    def test_a_run_waiting_for_you_or_the_spend_switch_waits_outside_running(self):
        r = reads(waiting=[{"run": "d", "since": (NOW - timedelta(hours=1)).isoformat()}],
                  running=running(now_run("w"), now_run("d", "Approve", waits_for_you=True),
                                  now_run("h", "", 3 * 3600, held="spend", step_id="")))
        html = overview.flow_html(r)
        self.assertIn('1 <span class="note">run</span>', FlowOfWorkTest.stage(self, html, "Running"))  # type: ignore[arg-type]
        waiting = FlowOfWorkTest.stage(self, html, "Waiting for you")  # type: ignore[arg-type]
        self.assertIn('2 <span class="note">waiting</span>', waiting)
        self.assertIn("1 run waits for the spend switch", waiting)
        self.assertIn("the oldest has waited 3 h", waiting)

    def test_running_and_drafts_take_no_part_in_the_longest_wait(self):
        draft = repos.PR(8, "t", "https://x/8", "factory/y", True, (NOW - timedelta(days=9)).isoformat())
        r = reads(running=running(now_run("old", since=30 * 86400)),
                  github={"/r/demo": repos.RepoGitHub(gh("passing").ci, Reading((draft,), 1.0))},
                  ci=ci(pipe("queued", (job("queued", 240),))))
        html = overview.flow_html(r)
        self.assertIn("Work has waited longest at CI: 4 min.", html)
        self.assertIn('data-state="bottleneck"', FlowOfWorkTest.stage(self, html, "CI"))  # type: ignore[arg-type]

    def test_a_run_on_a_task_is_named_by_its_title_and_its_project_when_there_are_several(self):
        board = Reading(overview.Tasks({"open": 1}, {"7": "Export the ledger"}), NOW.timestamp())
        one = overview.runs_trend(reads(runs=[run("ok", 1)], backlog={"local/demo": board}), SETTINGS)
        self.assertIn(">Export the ledger</a>", one)
        self.assertIn('<span class="note">QA · ', one)  # the flow's name, never its id
        other = ops.RepoView("/r/other", "/r/other", "local/other", processes={})
        several = overview.runs_trend(reads(runs=[run("ok", 1)], backlog={"local/demo": board},
                                            live=pages.Live(snap(view(), other), pollers={"b1": NOW})), SETTINGS)
        self.assertIn(">demo · Export the ledger</a>", several)

    def test_a_decision_names_its_task_by_title_linked_and_its_project_by_name(self):
        item = {"run": "d", "project": "local/demo", "process": "qa", "name": "QA", "step": "approve",
                "step_name": "Approve the design", "target": "task", "subject": "7", "executor": "engine",
                "since": NOW.isoformat()}
        board = Reading(overview.Tasks({"open": 1}, {"7": "Export the ledger"}), NOW.timestamp())
        html = overview.waiting_part(reads(waiting=[item], backlog={"local/demo": board}), SETTINGS, "f")
        self.assertIn('<span class="q-title">Export the ledger</span>', html)
        self.assertIn("Approve the design · QA · demo · #7", html)
        self.assertNotIn("local/demo ·", html)
        unread = overview.waiting_part(reads(waiting=[item]), SETTINGS, "f")
        self.assertIn("Approve the design: #7", unread)  # the title not read yet: the step and the task's number

    def test_a_sections_age_is_taken_at_the_pages_moment_never_from_the_epoch(self):
        html = overview.projects_html(reads(github={"/r/demo": gh("passing")}), SETTINGS)
        self.assertIn("2 min ago", html)
        self.assertNotIn("days ago", html)

    def test_the_day_charts_label_today_and_the_peak(self):
        runs_ = [run("ok", 1)] + [run("ok", 48 + i, id=f"p{i}") for i in range(3)]
        self.assertIn("Today 1 · the peak 3, Mon 16 Nov", overview.runs_trend(reads(runs=runs_), SETTINGS))
        spend = overview.spend_trend(reads(costs=costs(4.0, [2.0, 9.0, 2.0])))
        self.assertIn("Today $4.00 · the peak $9.00, Mon 2 Nov", spend)
        self.assertNotIn("Today", overview.spend_trend(reads(costs=Reading(ops.CostsView(30, {}, 0.0, [], [], [], [], [], []),
                                                                         NOW.timestamp()))))  # no day: no label

    def test_a_day_is_the_engines_day(self):
        late = run("ok", 10)  # 23:00 UTC the day before: already today in Tokyo
        utc = overview.runs_trend(reads(runs=[late]), EngineSettings(time_zone="UTC"))
        tokyo = overview.runs_trend(reads(runs=[late]), EngineSettings(time_zone="Asia/Tokyo"))
        self.assertIn("Today 0", utc)
        self.assertIn("Today 1", tokyo)


STAGES = (("Backlog", "/backlog"), ("Running", "/runs"), ("Waiting for you", pages.INBOX),
          ("Factory PRs", "/projects"), ("CI", "/ci"), ("Release", "/production"), ("Production", "/production"))


class TrendsTest(unittest.TestCase):
    def test_runs_per_day_draw_what_didnt_finish_hollow_and_say_so_in_words(self):
        html = overview.runs_trend(reads(runs=[run("ok", 1), run("failed", 2), run("ok", 30)]), SETTINGS)
        self.assertIn(f'3 <span class="note">in {overview.Reads.days} days · 1 didn’t finish</span>', html)
        self.assertIn('class="hollow"', html)
        self.assertIn("didn’t finish</span>", html)  # the legend names the shape

    def test_time_per_step_says_which_took_the_most_and_counts_an_open_step_to_now(self):
        runs = [run("ok", 3, steps=[step("check", 3 * 3600, 60), step("review", 3 * 3600 - 60, 540)]),
                run(None, 1, id="rv", steps=[step("review", 3600, None)])]
        names = {"local/demo": Reading({"qa": {"check": "Check the build", "review": "Review the code"}}, 1.0)}
        html = overview.steps_trend(reads(runs=runs, steps=names))
        self.assertIn('Review the code <span class="note">took the most, 99%</span>', html)
        self.assertIn('Check the build <span class="note">QA</span>', html)  # the step and the flow by name
        self.assertNotIn("review <", html)
        self.assertIn("one still open", html)
        self.assertIn("From 2 runs.", html)  # what the shares rest on, however few

    def test_step_names_not_read_show_a_dash_and_why_never_an_id(self):
        runs = [run("ok", 3, steps=[step("review", 3 * 3600, 60)])]
        failed = overview.steps_trend(reads(runs=runs, steps={"local/demo": Reading(error="origin/main: not found")}))
        self.assertIn('— <span class="note">took the most', failed)
        self.assertIn("the step names couldn’t be read: origin/main: not found", failed)
        self.assertNotIn("review", failed)
        pending = overview.steps_trend(reads(runs=runs, steps={"local/demo": Reading()}))
        self.assertIn("<span>Reading…</span></span> the step names", pending)

    def test_ci_minutes_draw_the_wait_for_a_runner_apart_and_a_usual_once_there_is_one(self):
        one = overview.ci_trend(reads(ci=ci(pipe("passed", (job("passed", 30, 300),), 330))))
        self.assertIn('class="bars', one)  # drawn however few
        self.assertIn("not enough history yet · 1 run", one)
        four = overview.ci_trend(reads(ci=ci(*(pipe("passed", (job("passed", 120, 300),), 420) for _ in range(4)))))
        self.assertIn('class="hollow"', four)
        self.assertIn("waiting for a runner", four)
        self.assertIn("a usual run", four)


class FoldTest(unittest.TestCase):
    """Values E: what needs the person always shows, however many; `glance` (the one display setting) of the rest."""

    def test_every_waiting_decision_shows_on_the_overview(self):
        items = [{"run": f"qa-{i}", "project": "local/demo", "process": "qa", "name": "QA", "target": "task",
                  "subject": str(i), "step": "approve", "step_name": "Approve", "outcomes": ["approved", "rejected"],
                  "since": NOW.isoformat(), "executor": "engine"} for i in range(9)]
        html = overview.waiting_part(reads(waiting=items), SETTINGS, "f")
        self.assertEqual(html.count('action="/act/answer"'), 9)  # every one waits on you: none folded

    def test_the_runs_tile_shows_each_flows_failure_then_a_glance_of_the_rest(self):
        failed = [run("failed", h, id=f"f{h}", process=f"p{h}") for h in (1, 2, 3)]
        fine = [run("ok", 4 + h, id=f"ok{h}") for h in range(6)]
        html = overview.runs_trend(reads(runs=failed + fine, glance=2), SETTINGS)
        for x in failed:
            self.assertIn(f"id={x.id}", html)
        self.assertEqual(sum(f"id={x.id}" in html for x in fine), 2)
        self.assertIn("4 more", html)

    def test_no_list_keeps_a_count_of_its_own(self):
        self.assertFalse(hasattr(overview, "STEPS_SHOWN") or hasattr(overview, "COMING_SHOWN")
                         or hasattr(overview, "RUNS_SHOWN") or hasattr(overview, "WAITING_SHOWN")
                         or hasattr(overview, "CI_SHOWN"))  # one display setting, no count per list


if __name__ == "__main__":
    unittest.main()
