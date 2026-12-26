"""The Desk's frame, its places and `/design` (docs/designs/design-system.md): what the sidebar and top bar show on
every page, which place each page lights, every component drawn from sample data, and the preview that serves it."""

from __future__ import annotations

import contextlib
import html
import http.client
import os
import re
import threading
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from engine import ops, schedules
from engine.desk import assets, design_page, pages, preview, repos
from engine.desk.server import Desk, make_server
from engine.factory import flow as factory_flow, runlog, ui, ui_frame
from engine.settings import EngineSettings
from tests import STATE
from tests.repo_fixture import git, make_repo
from tests.test_backlog_engine import make_backlog_repo
from tests.test_ci_desk import SETTINGS as CI_SETTINGS, snap as ci_snap
from tests.test_desk import Isolated, Served
from tests.test_flow_desk import view as flow_view

ROOT = Path(__file__).resolve().parents[2]
SHOP, SITE, LAB = "acme/shop", "acme/site", "acme/lab"
GATE = ('{"name": "Gate", "runs_in": ["engine"], "triggers": [{"manual": true}],'
        ' "steps": [{"id": "approve", "block": "factory:approve"}]}')
COSTS = ops.CostsView(30, {"cost": 0.0, "tokens": 0, "sessions": 0, "cache_hit": 0}, 0.0, [], [], [], [], [], [])


def main_of(page: str) -> str:
    return page.split("<main", 1)[1]


def top_of(page: str) -> str:
    return page.split('<header class="top">', 1)[1].split("</header>")[0]


def sidebar(page: str) -> dict[str, tuple[str, str]]:
    """Each sidebar item: address → (what it says without its icon, its count or "")."""
    nav = page.split('<nav class="side"', 1)[1].split("</nav>")[0]
    out = {}
    for href, body in re.findall(r'<a href="([^"]*)"[^>]*>(.*?)</a>', nav, re.S):
        count = re.search(r'<span class="count">(\d+)', body)
        out[href] = (re.sub(r"<[^>]+>", "", re.sub(r"<svg.*?</svg>|<span class=\"count\">.*", "", body)).strip(),
                     count[1] if count else "")
    return out


def lit(page: str) -> list[str]:
    nav = page.split('<nav class="side"', 1)[1].split("</nav>")[0]
    return re.findall(r'<a href="([^"]*)" aria-current="page"', nav)


def tabs_of(page: str, label: str) -> list[tuple[str, bool]]:
    """The tabs of one row, by name, and which is current; [] when the page has none."""
    found = re.search(rf'<nav[^>]*aria-label="{label}"[^>]*>(.*?)</nav>', main_of(page), re.S)
    return [(re.sub(r"<[^>]+>", "", said).strip(), "aria-current" in attrs)
            for attrs, said in re.findall(r"<a\b([^>]*)>(.*?)</a>", found[1], re.S)] if found else []


def backs(page: str) -> list[str]:
    return re.findall(r'<a class="back" href="([^"]*)"', main_of(page))


class DeskOf(unittest.TestCase, Isolated, Served):
    """A Desk over three projects with no engine to reach: acme/shop keeps tasks, acme/site and acme/lab have none."""

    def setUp(self) -> None:
        self.addCleanup(os.environ.__setitem__, "FACTORY_ENGINE_STATE", STATE)  # back to the tests' own
        base = self.isolate(self).resolve()
        shop = make_backlog_repo(base)
        (shop / ".factory/processes/gate.json").write_text(GATE)
        git("add", "-A", cwd=shop)
        git("commit", "-qm", "a gate", cwd=shop)
        git("push", "-q", "origin", "main", cwd=shop)
        self.roots = {SHOP: shop}
        for project in (SITE, LAB):
            repo, _, tmp = make_repo(self, "true")
            self.addCleanup(tmp.cleanup)
            (repo / ".factory/processes/gate.json").write_text(GATE)
            git("add", "-A", cwd=repo)
            git("commit", "-qm", "a gate", cwd=repo)
            git("push", "-q", "origin", "main", cwd=repo)
            self.roots[project] = repo
        for project, repo in self.roots.items():
            git("remote", "set-url", "origin", f"git@github.com:{project}.git", cwd=repo)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(base / "state"),
                                           "FACTORY_RUNS_DB": str(base / "runs.db"),
                                           "FACTORY_TASKS_DB": str(base / "tasks.db")})
        env.start()
        self.addCleanup(env.stop)
        self.settings = EngineSettings(repos=tuple(str(r) for r in self.roots.values()), time_zone="UTC",
                                       server_port=1, unattended=True)
        since = datetime.now(timezone.utc) - timedelta(days=30)
        for target, name, fake in (
                (repos, "run_gh", mock.MagicMock(side_effect=repos.GhError("offline"))),
                (ops, "ci_snapshot", lambda settings, name: ci_snap()),
                (ops, "costs_view", lambda settings, days=None, kept=None: COSTS),
                (ops, "flow_usage", lambda *a, **kw: factory_flow.Usage(since, ()))):  # not this machine's transcripts
            patch = mock.patch.object(target, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        self.serve(self, self.settings)
        self.sign_in()

    def page(self, target: str, status: int = 200) -> str:
        got, _, body = self.get(target)
        self.assertEqual(got, status, (target, body[-600:]))
        return body

    def waits(self, project: str, subject: str) -> runlog.Run:
        run = runlog.start(project, str(self.roots[project]), "gate", target="task", subject=subject, executor="engine")
        runlog.begin(run.id, "approve")
        return run


class FrameTest(DeskOf):
    def test_the_sidebar_lists_the_projects_and_what_waits_in_each(self) -> None:
        """Test 11: two decisions in one project, one in a second, none in a third."""
        first = self.waits(SHOP, "T-1")
        self.waits(SHOP, "T-2")
        self.waits(SITE, "T-3")
        page = self.page("/costs")
        items = sidebar(page)
        shop, site, lab = (pages.project_url(p) for p in (SHOP, SITE, LAB))
        self.assertEqual((items[shop], items[site], items[lab]), (("shop", "2"), ("site", "1"), ("lab", "")))
        self.assertEqual(items["/inbox"], ("Inbox", "3"))
        self.assertIn("<span>3 wait for you</span>", top_of(page))
        self.assertEqual(lit(page), ["/costs"])
        runlog.end(first.id, "approved")
        self.desk.readings.changed()  # what every change made on the Desk does
        page = self.page("/costs")
        self.assertEqual((sidebar(page)[shop][1], sidebar(page)["/inbox"][1]), ("1", "2"))
        self.assertIn("<span>2 wait for you</span>", top_of(page))

    def test_the_top_bar_says_when_runs_are_off_and_how_the_engine_is(self) -> None:
        for target in ("/", "/inbox", "/costs", "/runs", "/flows", "/design", "/engine"):
            top = top_of(self.page(target))
            self.assertNotIn("Runs off", top)
            self.assertIn('href="/engine"', top, target)  # the engine's health, on every page
        self.assertIn("Engine stopped", top_of(self.page("/costs")))
        self.settings = EngineSettings(repos=self.settings.repos, time_zone="UTC", server_port=1,
                                       unattended=False)
        self.serve(self, self.settings)
        self.sign_in()
        self.assertIn("<span>Runs off</span>", top_of(self.page("/costs")))

    def test_a_page_outside_the_server_draws_no_projects(self) -> None:
        page = pages.layout("Costs", "/costs", EngineSettings(time_zone="UTC", unattended=True), None, "<p>x</p>",
                            project=SHOP, tab="runs")
        self.assertEqual(sidebar(page), {x.href: (x.label, "") for section in pages.NAV for x in section.items})
        self.assertNotIn("<a", top_of(page))
        self.assertEqual((lit(page), tabs_of(page, "Project")), (["/costs"], []))

    def test_a_page_never_waits_for_the_engines_health(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)

        def slow(desk: Desk, settings: EngineSettings) -> pages.Live:
            release.wait(30)
            return pages.Live(None, "connection refused", reachable=False)

        desk = Desk(load_settings=lambda: self.settings, github=repos.GitHub(background=False), background=True)
        self.addCleanup(desk.close)
        with mock.patch.object(Desk, "live", slow):
            server = make_server(desk, 0)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.port = server.server_port
            self.sign_in()
            self.assertIn("Engine being read", top_of(self.page("/runs")))  # answers while the engine does not
            release.set()
            for _ in range(200):
                if "Engine being read" not in (top := top_of(self.page("/runs"))):
                    break
                time.sleep(0.05)
            self.assertIn("Engine stopped", top)
            release.clear()  # the engine is slow again, and the next page is drawn after a change
            desk.readings.changed()
            started = time.monotonic()
            self.assertIn("Engine stopped", top_of(self.page("/runs")))
            self.assertLess(time.monotonic() - started, 10)  # `slow` holds the engine's answer for 30 s
            release.set()

    def test_a_frame_that_cant_be_read_says_so_and_comes_back(self) -> None:
        """Test 21."""
        with mock.patch.object(ops, "frame_state", side_effect=OSError("the run log is locked")):
            self.desk.readings.changed()
            page = self.page(f"/runs?project={quote(SHOP, safe='')}")
            self.assertEqual((lit(page), tabs_of(page, "Project")), (["/runs"], []))
            self.assertNotIn(pages.project_url(SHOP), sidebar(page))
            self.assertIn("What waits is not read", top_of(page))
            self.page(f"/production/project?project={quote(SITE, safe='')}", 404)
        self.desk.readings.changed()
        page = self.page(f"/runs?project={quote(SHOP, safe='')}")
        self.assertEqual(lit(page), [pages.project_url(SHOP)])
        self.assertEqual(len(tabs_of(page, "Project")), len(pages.PROJECT_TABS))
        self.assertNotIn("not read", top_of(page).replace("Engine being read", ""))

    def test_a_frame_read_that_fails_after_a_good_one_never_shows_the_old_count(self) -> None:
        self.waits(SHOP, "T-1")
        self.desk.readings.changed()
        self.assertIn("<span>1 waits for you</span>", top_of(self.page("/runs")))
        with mock.patch.object(ops, "frame_state", side_effect=OSError("the run log is locked")):
            self.desk.readings.changed()
            page = self.page(f"/runs?project={quote(SHOP, safe='')}")
        self.assertIn("What waits is not read", top_of(page))
        self.assertNotIn("waits for you", page)
        self.assertEqual({count for _, count in sidebar(page).values()}, {""})
        self.assertEqual(lit(page), [pages.project_url(SHOP)])  # the projects last read can still be opened

    def test_a_project_that_cant_be_read_keeps_its_place_and_says_so(self) -> None:
        lab = self.roots[LAB]
        (lab / ".factory.toml").write_text("[nonsense\n")
        git("commit", "-qam", "break it", cwd=lab)
        git("update-ref", "refs/remotes/origin/main", "HEAD", cwd=lab)
        self.desk.readings.changed()
        page = self.page("/costs")
        setup = pages.project_url(LAB, "setup")
        self.assertEqual(sidebar(page)[setup][0], "lab")  # it opens on what is wrong
        self.assertIn("1 project can’t be read", top_of(page))
        for key, label, path in pages.PROJECT_TABS:
            with self.subTest(label):
                page = self.page(f"{path}?project={quote(LAB, safe='')}")
                self.assertEqual(lit(page), [setup])
                self.assertIn((label, True), tabs_of(page, "Project"))
                if key in ("backlog", "ci", "production"):
                    self.assertIn("See what is wrong and how to fix it", main_of(page))
        self.assertEqual(lit(self.page(f"/runs?project={quote(SHOP, safe='')}")), [pages.project_url(SHOP)])


class PlacesTest(DeskOf):
    """Test 18: a page about one project lights that project, whichever list it was opened from."""

    def setUp(self) -> None:
        super().setUp()
        self.shop = quote(SHOP, safe="")
        self.place = pages.project_url(SHOP)

    def test_a_projects_six_tabs(self) -> None:
        self.waits(SHOP, "T-1")
        for key, label, path in pages.PROJECT_TABS:
            with self.subTest(label):
                page = self.page(f"{path}?project={self.shop}")
                self.assertEqual(lit(page), [self.place])
                self.assertEqual(tabs_of(page, "Project"), [(name, name == label) for _, name, _ in pages.PROJECT_TABS])
                self.assertEqual(backs(page), [])
                head = main_of(page).split('<nav')[0]
                self.assertIn("<h1>shop</h1>", head)
                self.assertIn(f'<a href="/inbox?project={self.shop}">', head)
                self.assertIn("<span>1 waits for you</span>", head)
        shown = pages.framed(self.settings, ops.frame_state(self.settings))  # what a page adds stays beside the name
        page = pages.layout("shop runs", "/runs", shown, None, "", project=SHOP, tab="runs",
                            head=partial(ui_frame.page_head, primary=ui.button_link("Start a run", "/flows")))
        head = main_of(page).split("<nav")[0]
        self.assertIn("<h1>shop</h1>", head)
        self.assertIn(">Start a run</a>", head)
        self.assertIn("<span>1 waits for you</span>", head)

    def test_a_projects_tab_shows_only_its_rows(self) -> None:
        for project, subject in ((SHOP, "T-10"), (SITE, "T-20")):
            runlog.finish(runlog.start(project, str(self.roots[project]), "gate", target="task", subject=subject,
                                       executor="engine").id, "ok")
        page = main_of(self.page(f"/runs?project={self.shop}"))
        self.assertIn("T-10", page)
        self.assertNotIn("T-20", page)
        self.assertIn("No flow has run on lab yet.", self.page(f"/runs?project={quote(LAB, safe='')}"))
        views = tuple(ops.RepoView(str(root), str(root), project, processes={"gate": f"Gate of {project}"})
                      for project, root in self.roots.items())
        live = pages.Live(ops.EngineSnapshot(self.settings, views, (), (), None))
        with mock.patch.object(Desk, "live", lambda desk, settings: live):
            one = main_of(self.page(f"/projects?project={self.shop}"))
            every = main_of(self.page("/projects"))
        self.assertIn(f'id="{pages.anchor(SHOP)}"', one)
        self.assertNotIn(f'id="{pages.anchor(SITE)}"', one)
        self.assertNotIn('action="/act/add-repo"', one)
        for project in self.roots:
            self.assertIn(f'id="{pages.anchor(project)}"', every)
        self.assertIn('action="/act/add-repo"', every)

    def test_a_page_below_a_project_has_one_way_back(self) -> None:
        view = self.desk.flow(self.settings, SHOP, "gate")
        flow = pages.flow_url(SHOP, "gate")
        template = ops.templates_view(self.settings, SHOP)[0].name
        below = {f"/flow?project={self.shop}&process=gate": pages.project_url(SHOP, "flows"),
                 f"/setup?project={self.shop}": pages.project_url(SHOP, "flows"),
                 f"/add-step?project={self.shop}&process=gate": flow,
                 f"/templates?project={self.shop}": pages.project_url(SHOP, "setup"),
                 f"/template?project={self.shop}&name={quote(template)}": pages.templates_url(SHOP),
                 f"/backlog/new?project={self.shop}": self.place,
                 f"/backlog/settings?project={self.shop}": self.place,
                 f"/ci/pipeline?project={self.shop}&id=1": pages.project_url(SHOP, "ci")}
        view_of_1 = ci_snap().views["1"]
        with mock.patch.object(ops, "ci_pipeline", return_value=(CI_SETTINGS, view_of_1)):
            drawn = {target: self.page(target) for target in below}
        shown = pages.framed(self.settings, ops.frame_state(self.settings))
        kept = replace(flow_view(), project_id=SHOP)
        drawn["the run"] = pages.run_page(shown, kept, kept.spend["runs"][0], [])
        below["the run"] = pages.project_url(SHOP, "runs")
        drawn["the skill"] = pages.skill_page(shown, view, "approve", "a-skill", "the repo", "Do it.")
        below["the skill"] = flow
        for target, page in drawn.items():
            with self.subTest(target):
                self.assertEqual(lit(page), [self.place])
                self.assertEqual([b.replace("&amp;", "&").split("#")[0] for b in backs(page)], [below[target]])
                self.assertEqual(tabs_of(page, "Project"), [])

    def test_a_confirm_or_an_error_lights_what_it_goes_back_to(self) -> None:
        shown = pages.framed(self.settings, ops.frame_state(self.settings))
        for back, here in ((pages.flow_url(SHOP, "gate"), self.place), (pages.templates_url(SHOP), self.place),
                           ("/fleet", "/engine"), ("/deploy?id=1", "/engine"), ("/decide?run=1", "/inbox"),
                           ("/flow?project=x/unknown", "/flows"), ("/", "/")):
            for page in (pages.confirm_page(shown, "Sure?", "<p>x</p>", "pause", {}, "Pause", "tok", back),
                         pages.error_page(shown, "Not done", "refused", back)):
                self.assertEqual(lit(page), [here], back)
        self.assertEqual(lit(self.page("/confirm?action=spend-on")), ["/"])
        for page, here in ((pages.message_page(shown, "Nothing to change", "x", pages.project_url(SHOP, "ci")), self.place),
                           (pages.message_page(shown, "Nothing to change", "x", "/flows/one?id=a"), "/flows")):
            self.assertEqual(lit(page), [here])
        self.assertEqual(lit(self.page("/nowhere", 404)), [])

    def test_what_names_no_project_is_no_place(self) -> None:
        for target, here in (("/flows?project=none", "/flows"), ("/runs?project=x/unknown", "/runs"),
                             ("/projects?project=x/unknown", "/projects")):
            page = self.page(target)
            self.assertEqual((lit(page), tabs_of(page, "Project")), ([here], []), target)
        site = self.page(f"/production/project?project={quote(SITE, safe='')}")
        self.assertIn("This project declares no [deploy]", site)
        self.assertEqual(lit(site), [pages.project_url(SITE)])
        missing = self.page("/production/project?project=x/unknown", 404)
        self.assertEqual(lit(missing), [])  # nowhere in the sidebar

    def test_the_system_is_one_item_with_its_tabs(self) -> None:
        for target, current in (("/engine", "Engine"), ("/fleet", "Machines"), ("/rules", "Rules")):
            page = self.page(target)
            self.assertEqual(lit(page), ["/engine"])
            self.assertEqual(tabs_of(page, "System"), [(x, x == current) for x in ("Engine", "Machines", "Rules")])


class DesignPageTest(DeskOf):
    def test_every_component_is_drawn_from_the_sample_rows(self) -> None:
        """Test 11: the page's figures are the ones counted from its rows."""
        page = self.page("/design")
        body = main_of(page)
        for part in (' pill" data-state="', 'class="tabs"', 'aria-label="Quick views"', 'class="table-foot"',
                     'class="bulk-form"', ' row-panel" id="row-', 'data-keep="fold:Design"', 'class="toolbar"'):
            self.assertIn(part, body)
        rows = design_page.ROWS
        self.assertIn(f"<h1>{len(rows)} Sample runs</h1>", body)
        self.assertIn(f"1–25 of {len(rows)} runs", body)
        for key, word in design_page.STATES.items():
            n = sum(x[1] == key for x in rows)
            self.assertRegex(body, rf'href="/design\?state={key}"[^>]*>(?:(?!</a>).)*{n} {word.lower()}')
        self.assertEqual(lit(page), [])
        second = self.page("/design?page=2")
        self.assertIn(f"26–{len(rows)} of {len(rows)} runs", second)
        self.assertEqual(len(re.findall(r"<tr[^>]* data-row[ >]", second)), len(rows) - 25)

    def test_the_design_systems_components_each_have_a_sample(self) -> None:
        """Test 13: each function its components section names is called on `/design`."""
        text = (ROOT / "docs/designs/design-system.md").read_text()
        section = text.split("## Components")[1].split("\n## ")[0]
        named = {n for row in re.findall(r"^\| (.*?) \|", section, re.M) for n in re.findall(r"`(\w+)`", row)}
        named |= set(re.findall(r"`(\w+)`", text.split("## The frame")[1].split("\n## ")[0]))
        known = {n for n in named if callable(getattr(design_page.ui, n, None)) or callable(getattr(design_page.ui_frame, n, None))}
        self.assertLessEqual({"pill", "status_counts", "button_link", "menu", "row_menu", "tabs", "Fold", "page_head"}, known)
        source = Path(design_page.__file__).read_text()
        drawn = {n for n in known if re.search(rf"\b(?:ui|ui_frame)\.{n}\(", source)}
        self.assertEqual(known - drawn - {"row_menu", "frame"}, set())  # the frame is every page's; a row's menu is the list's
        self.assertIn(' row-panel" id="row-', design_page.body({}))

    def test_a_decisions_answers_its_discussions_and_a_steps_revise_each_have_a_sample(self) -> None:
        """The parts the looks inbox-answers and flow-revise see, drawn as the inbox and a flow's page draw them."""
        body = main_of(self.page("/design"))
        answers = body.split("<h2>Answering a decision</h2>")[1].split("</section></section>")[0]
        for said in ("<summary>Approve with a note…</summary>", "<summary>Revise…</summary>",
                     "<summary>Ask for changes…</summary>", ">Discuss</button>",
                     'name="approve_note"', 'value="revise" class=secondary>Revise</button>'):
            self.assertIn(said, answers)
        self.assertIn("The agent of “Design” changes only this.", answers)  # each says what it does before the words
        self.assertIn("The work goes back to “Design” and through every step after it.", answers)
        ids = re.findall(r' id="([^"]+)"', body)
        self.assertEqual(len(ids), len(set(ids)))  # the panel's and the page's boxes are told apart
        discussions = body.split("<h2>In discussion</h2>")[1].split("</section>")[0]
        self.assertIn("In discussion on build-mac: exit the session there to go on.", discussions)
        self.assertIn(">Continue the discussion</button>", discussions)
        self.assertIn('<code class="cmd">factory engine flow discuss sample</code>', discussions)
        self.assertNotIn("<summary>Revise…</summary>", discussions)  # in place of the answers
        revise = body.split("<h2>A human step&#x27;s Revise</h2>")[1]
        self.assertIn('<span class="sub-fact">On: Design revises</span>', revise)
        self.assertIn('<input type="checkbox" name="on" value="yes" checked> Offer Revise', revise)
        self.assertIn('<option value="report" selected>Report</option>', revise)


    def test_design_samples_figures(self) -> None:
        """#450 test 29: `/design` holds every state of the flow figures the Looks name, and their links answer it."""
        body = main_of(self.page("/design"))
        for words in ("Moved 50% of the way", "Target reached", "Not moved", "Moved the other way", "No figure yet",
                      "#46 Speed up review: figure.metric is one of", "of the time spent in steps over 3 runs", "2 runs", "2 answers",
                      "no reason recorded", "This step has not run", "Answers Approved 20", "Listed:",
                      "4 h 10 min median time · 43% finished · 37% sent back", "Settings that move these"):
            self.assertIn(words, " ".join(html.unescape(re.sub(r"<[^>]+>", " ", body)).split()))
        self.assertRegex(body, r'data-label="Median time">—</td>')  # a flow with no figure: a dash, no link
        self.assertIn('<span class="clamp" title="The tests did not pass', body)  # the long reason: whole, clamped
        timing = body.split("<h2>Flow figures, cards")[1]
        links = re.findall(r'href="([^"]*)"', timing)
        self.assertTrue(links)
        self.assertEqual({h for h in links if h != "/design"}, set())  # every figure and reason link answers /design
        for href in re.findall(r'<td[^>]*data-label="(?:Median time|Finished|Sent back)">(.*?)</td>', body):
            self.assertNotRegex(href, r'href="(?!/design")')

class PreviewTest(unittest.TestCase):
    def test_a_part_of_the_design_page_is_served_alone_and_is_short_enough_to_look_at(self) -> None:
        whole, part = design_page.body({}), design_page.body({"part": "answering"})
        self.assertIn("Answering a decision", part)
        self.assertNotIn("Pills", part)
        self.assertIn(part, whole)
        self.assertEqual(design_page.body({"part": "no-such-part"}), whole)

    def test_the_preview_serves_the_design_page_and_a_sample_inbox_as_the_desk_draws_them(self) -> None:
        """Test 12."""
        server = preview.server(0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.assertEqual(server.server_address[0], "127.0.0.1")

        def get(target: str) -> tuple[int, str]:
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=30)
            with contextlib.closing(conn):
                conn.request("GET", target)
                resp = conn.getresponse()
                return resp.status, resp.read().decode()

        status, page = get("/design")  # the design page; `/` is the Overview, as on the Desk (test_desk_samples)
        self.assertEqual(status, 200)
        self.assertIn("Sample runs</h1>", page)
        self.assertIn(pages.project_url(SHOP), sidebar(page))
        self.assertEqual(get("/desk.css"), (200, assets.STYLE))
        self.assertEqual(get("/desk.js"), (200, assets.SCRIPT))
        status, inbox = get("/inbox")  # the Inbox's look: a decision, a support case in each state, what support may do
        self.assertEqual(status, 200)
        self.assertIn("1 decision waits for you", inbox)
        self.assertIn("<h2>Open support cases</h2>", inbox)
        self.assertEqual([re.sub("<[^>]+>", "", c) for c in re.findall(r'<td data-label="State">(.*?)</td>', inbox)],
                         ["being handled", "checking it holds until Wed 18 Nov 14:01", "waits for you"])
        self.assertEqual([re.sub("<[^>]+>", "", c) for c in re.findall(r'<td data-label="Tried">(.*?)</td>', inbox)],
                         ["automatic action", "automatic action", "nothing yet"])  # model.handled's own words
        self.assertIn("CI workflow lint failed on main", inbox)  # the catalog's own sentence
        self.assertIn("What support may do", inbox)
        self.assertEqual(get("/no-such-page")[0], 404)
        desk = Desk(load_settings=lambda: EngineSettings(time_zone="UTC"), background=False)
        self.addCleanup(desk.close)
        shown = pages.framed(EngineSettings(time_zone="UTC"), ops.FrameState())
        self.assertEqual((desk.page("/desk.css", {}, shown, "").body, desk.page("/desk.js", {}, shown, "").body),
                         (assets.STYLE, assets.SCRIPT))


if __name__ == "__main__":
    unittest.main()
