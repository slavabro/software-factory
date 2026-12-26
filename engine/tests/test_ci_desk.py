"""The Desk's CI pages (engine/desk/ci_pages.py) and their changes: every state a word and a shape, the gate its own
shape, no inline style (the CSP), names escaped, and the order changed only through a confirm page and engine.ops."""

from __future__ import annotations

import asyncio
import unittest
from dataclasses import replace
from unittest import mock

from engine import ops
from engine.desk import ci_pages
from engine.readings import Reading
from engine.factory import ci_model, ci_settings, ci_view, ci_write, display
from engine.settings import EngineSettings
from tests.repo_fixture import make_repo
from tests.test_desk import Isolated, Served

M = ci_model
NOW = 1_800_000_000.0
SCRIPT = "<script>alert(1)</script>"
SETTINGS = ci_settings.parse({"order": ["pool", "hosted"], "gate": "CI OK", "targets": {
    "pool": {"kind": "pool", "label": "demo-ci"}, "hosted": {"kind": "hosted"}}}, "f", "demo")
POOL = ("self-hosted", "demo-ci")


def job(name, state=M.State.PASSED, created=NOW - 600, started=NOW - 590, finished=NOW - 500, labels=POOL, **kw):
    return M.Job(id=name, name=name, state=state, created=created, started=started, finished=finished,
                 labels=labels, runner="minipc-1", **kw)


def pipeline(pid="1", state=M.State.PASSED, jobs=None, branch="main", title="Merge #1"):
    jobs = jobs if jobs is not None else (job("Pick runner", created=NOW - 700), job("Tests", created=NOW - 650),
                                          job("CI OK", created=NOW - 400))
    return M.Pipeline(id=pid, workflow="Tests", state=state, branch=branch, commit="abcdef123456", event="push",
                      title=title, created=NOW - 700, updated=NOW - 300, url="https://example.com/r", jobs=tuple(jobs))


def snap(**kw) -> M.Snapshot:
    kw.setdefault("fields", ci_write.to_fields(SETTINGS))
    pipes = kw.get("pipelines", (pipeline(),))
    kw.setdefault("views", {p.id: ci_view.build(p, SETTINGS, ("Pick runner",)) for p in pipes})
    base = dict(project="demo", provider="github-actions", order=("pool", "hosted"), order_source="file",
                current="pool", routable=True, steered=True, problems=(), targets=dict(SETTINGS.targets),
                health={"pool": M.Health("pool", True, "3 runners online, 0 busy", 3),
                        "hosted": M.Health("hosted", True, "GitHub reports Actions: operational")},
                runners=(M.Runner("minipc-1", True, False, POOL),), pipelines=(pipeline(),), gate="CI OK",
                default_branch="main")
    base.update(kw)
    return M.Snapshot(**base)


class CiRenderTest(unittest.TestCase):
    settings = EngineSettings(time_zone="UTC")

    def project(self, s, form="x"):
        return ci_pages.ci_project_page(self.settings, "demo", Reading(s, NOW), form, "", NOW)

    def test_every_project_shows_where_ci_runs_and_its_pipelines_as_shapes(self):
        html = ci_pages.ci_page(self.settings, [("demo", Reading(snap(), NOW)), ("broken", Reading(None, None, "gh failed"))],
                                NOW)
        self.assertIn("Healthy", html)
        self.assertIn("pool → hosted", html)
        progress = html.split('class="progress"')[1].split("</td>")[0]
        self.assertIn("<span>Tests</span>", progress)  # each stage by its name; the router is plumbing, not a stage
        self.assertIn("<span>CI OK ◆</span>", progress)  # the gate by the job it is, its diamond after
        running = ci_pages.progress(ci_view.build(pipeline(state=M.State.RUNNING, jobs=(
            job("Tests", M.State.RUNNING, finished=None),)), SETTINGS, ()))
        self.assertIn("<span>Tests running</span>", running)  # a state other than passed is said in a word
        self.assertIn("gh failed", html)  # a project that can't be read says why; the others still show

    def test_a_days_runs_show_what_needs_you_and_a_glance_and_fold_the_rest(self):
        passed = [pipeline(f"p{n}", title=f"Passed {n}") for n in range(40)]
        going = [pipeline("q", M.State.QUEUED, title="Still queued"), pipeline("f", M.State.FAILED, title="Broke")]
        html = self.project(snap(pipelines=(*passed, *going)))
        top, folded = html.split("<h2>Runs</h2>", 1)[1].split("<details", 1)
        self.assertIn("Still queued", top)
        self.assertIn("Broke", top)  # what needs you is always in sight, however many passed
        self.assertEqual(sum(f"Passed {n}<" in top for n in range(40)), display.glance())
        self.assertIn(f"{40 - display.glance()} more runs", folded)  # the rest one click away, none cut

    def test_the_order_is_offered_only_where_it_can_move_ci(self):
        html = self.project(snap())
        self.assertIn('data-state="current"', html)  # the order in force, marked
        self.assertIn("hosted → pool", html)
        self.assertIn('name="action" value="ci-use"', html)  # each choice opens the confirm page
        not_steered = self.project(snap(steered=False))
        self.assertNotIn('value="ci-use"', not_steered)
        self.assertIn("no <code>[ci]</code>", not_steered)
        blocked = self.project(snap(routable=False, problems=("no workflow calls the router",)))
        self.assertNotIn('value="ci-use"', blocked)
        self.assertIn("no workflow calls the router", blocked)
        self.assertNotIn('value="ci-use"', self.project(snap(), form=""))  # read-only without the form token
        old = self.project(snap(superseded=(".github/workflows/ci.yml runs on pull requests without the factory's "
                                            "concurrency: a new push leaves its older runs going.\nconcurrency: …",)))
        self.assertIn("Old runs keep going", old)  # factory ci check's problem, on the page
        self.assertIn("ci.yml runs on pull requests without the factory&#x27;s concurrency", old)
        self.assertIn('value="ci-use"', old)  # it moves CI all the same

    def test_the_settings_form_shows_the_project_ci_and_saves_through_a_review(self):
        html = self.project(snap())
        self.assertIn('id="settings"', html)
        self.assertIn('action="/act/ci-settings"', html)
        self.assertIn('name="target.pool.label" value="demo-ci"', html)
        self.assertIn('<select id="ci-provider" name="provider"><option selected>github-actions</option>', html)
        self.assertIn("Review changes…", html)
        self.assertNotIn('action="/act/ci-settings"', self.project(snap(), form=""))  # read-only when not signed in
        self.assertNotIn('action="/act/ci-settings"', self.project(snap(steered=False)))  # no [ci]: nothing to edit
        page = ci_pages.confirm_ci_settings(self.settings, "demo", [("Stuck after (minutes)", "10", "15")],
                                            {"stall_minutes": "15"}, "x")
        self.assertIn('<td data-label="Now">10</td>', page)
        self.assertIn('name="stall_minutes" value="15"', page)
        self.assertIn("Open the PR", page)

    def test_a_down_target_and_a_stuck_job_say_why_and_what_to_do(self):
        queued = job("Tests", M.State.QUEUED, created=NOW - 900, started=None, finished=None)
        p = pipeline("9", M.State.QUEUED, (queued,))
        s = snap(health={"pool": M.Health("pool", False, "no runner online"), "hosted": M.Health("hosted", True, "ok")},
                 stuck=(M.Stuck(p, queued, "queued 15 min on pool, where CI no longer runs", "re-run it", True),),
                 current="hosted")
        html = self.project(s)
        self.assertIn('data-state="stuck"', html)
        self.assertIn("no runner online", html)
        self.assertIn("where CI no longer runs", html)
        self.assertIn('action="/act/ci-tick"', html)

    def test_a_pipeline_draws_stages_left_to_right_with_the_gate_apart_and_no_inline_style(self):
        slow = job("Frontend", created=NOW - 650, started=NOW - 300, finished=NOW - 200)
        p = pipeline(jobs=(job("Pick runner", created=NOW - 700), job("Tests", created=NOW - 650), slow,
                           job("CI OK", created=NOW - 150, started=NOW - 140, finished=NOW - 130)))
        def earlier(i: int) -> M.Pipeline:  # a run of the same workflow before it, each wait a few seconds
            t = NOW - 5000 - 100 * i
            return replace(pipeline(f"h{i}", jobs=(job("Tests", created=t, started=t + 5 + i, finished=t + 60),
                                                    job("Frontend", created=t, started=t + 5 + i, finished=t + 60))),
                           created=t)
        history = [earlier(i) for i in range(4)]
        html = ci_pages.ci_pipeline_page(self.settings, "demo", "CI OK",
                                         ci_view.build(p, SETTINGS, ("Pick runner",), history), NOW)
        self.assertIn("<h2>◆ Gate</h2>", html)
        self.assertIn("CI OK passed: all 2 checks passed in", html)  # the decision first
        self.assertIn("waited</span></span> 5 min 50 s for a runner", html)  # past how long it usually waits: marked
        self.assertIn("Jobs waited up to 5 min 50 s for a runner.", html)  # and said once in the finding
        bare = ci_pages.ci_pipeline_page(self.settings, "demo", "CI OK", ci_view.build(p, SETTINGS, ("Pick runner",)),
                                         NOW)
        self.assertNotIn("for a runner.", bare)  # no usual wait to say it against: nothing is marked
        self.assertIn("Pick runner", html.split("Technical details")[1])  # the router: mechanics, not a stage
        self.assertIn('class="seg wait ', html)  # the wait drawn dashed on the timeline (detail.timeline)
        self.assertIn('aria-label="waited 5 min 50 s, took 1 min 40 s"', html)  # and said in words
        self.assertNotIn("style=", html)

    def test_a_sharded_suite_is_one_part_with_its_shards_budget_and_proof_and_a_finding_at_the_ceiling(self):
        settings = ci_settings.parse({"suites": {"engine": {"check": "Engine", "budget_seconds": 90, "max_shards": 2}}},
                                     "f", "demo")
        jobs = [job("Engine / plan", labels=()), job("Engine / verify", labels=(), created=NOW - 100, started=NOW - 90,
                                                      finished=NOW - 50)]
        jobs += [job(f"Engine / shard ({k})", labels=(), started=NOW - 590, finished=NOW - 590 + sec)
                 for k, sec in ((1, 200), (2, 80))]
        html = ci_pages.ci_pipeline_page(self.settings, "demo", "", ci_view.build(pipeline(jobs=jobs), settings, ()), NOW)
        self.assertIn("Test suite: engine", html)
        self.assertIn("2 shards, slowest 3 min 20 s of a 1 min 30 s budget, every unit ran once", html)
        self.assertIn("raise max_shards in [ci.suites.engine]", html)  # over budget with both shards the ceiling allows

    def test_the_finding_reads_the_latest_main_run_that_ran(self):
        skipped = M.Pipeline(id="2", workflow="CI retry", state=M.State.SKIPPED, branch="main", commit="c", event="x",
                             title="t", created=NOW, updated=NOW, jobs=())
        self.assertIn("The latest run on main passed", ci_pages.finding(snap(pipelines=(skipped, pipeline()))))
        trunk = replace(pipeline(), branch="trunk")  # the project's default branch, whatever it is called
        self.assertIn("The latest run on trunk passed", ci_pages.finding(snap(pipelines=(trunk,), default_branch="trunk")))
        self.assertNotIn("latest run", ci_pages.finding(snap(pipelines=(trunk,))))  # another branch says nothing

    def test_names_from_github_are_escaped(self):
        html = ci_pages.ci_page(self.settings, [("demo", Reading(snap(pipelines=(pipeline(title=SCRIPT),)), NOW))], NOW)
        self.assertNotIn(SCRIPT, html)
        self.assertIn("&lt;script&gt;", html)

    def test_the_confirm_page_says_what_hosted_runners_cost(self):
        html = ci_pages.confirm_ci_use(self.settings, "demo", snap(), "hosted,pool", "x")
        self.assertIn("spend its minutes", html)
        self.assertIn('name="confirmed" value="yes"', html)
        self.assertNotIn("spend its minutes", ci_pages.confirm_ci_use(self.settings, "demo", snap(), "pool", "x"))


class CiServedTest(unittest.TestCase, Isolated, Served):
    def setUp(self):
        self.base = self.isolate(self)
        self.repo, _, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        self.settings = EngineSettings(repos=(str(self.repo),), time_zone="UTC", server_port=1)
        self.serve(self, self.settings)
        self.sign_in()
        for name, fake in (("ci_snapshot", lambda settings, name: snap()),
                           ("ci_settings_preview", mock.MagicMock(return_value=[("Stuck after (minutes)", "10", "15")])),
                           ("ci_settings_save", mock.AsyncMock(return_value={"workflow": "w"})),
                           ("ci_use", mock.MagicMock(return_value=["order: hosted → pool"])),
                           ("ci_tick", mock.MagicMock(return_value=[]))):
            patch = mock.patch.object(ops, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_ci_pages_are_served_and_a_stranger_repo_is_not(self):
        status, _, body = self.get("/ci")
        self.assertEqual(status, 200)
        self.assertRegex(body, r'<a href="/ci" aria-current="page">(?:(?!</a>).)*<span>CI</span>')
        self.assertEqual(self.get("/ci/project?project=local/demo")[0], 200)
        self.assertEqual(self.get("/ci/project?project=elsewhere")[0], 404)

    def test_the_ci_pages_stay_current_and_an_unchanged_page_costs_nothing(self):
        status, headers, body = self.get("/ci/project?project=local/demo")
        self.assertIn('id="live-ci-now" data-live', body)  # the finding and targets, read again while open
        self.assertIn('id="live-ci-runs" data-live', body)
        settings_form = body.index('id="settings"')
        self.assertNotIn("data-live", body[settings_form:body.index('id="live-ci-runs"')])  # a form is never live
        again = self.get("/ci/project?project=local/demo", headers={"If-None-Match": headers["etag"]})
        self.assertEqual((again[0], again[2]), (304, ""))
        self.assertNotIn("content-type", again[1])  # a 304 has no body to describe
        self.assertEqual(self.get("/ci/project?project=local/demo", headers={"If-None-Match": '"other"'})[0], 200)
        refused = self.post("ci-tick", project="local/demo")
        self.assertNotIn("etag", refused[1])  # only a page read again is ever answered as unchanged

    def test_buttons_never_sit_in_a_live_region(self):
        _, _, body = self.get("/ci/project?project=local/demo")
        for region in body.split('data-live')[1:]:
            inside = region.split("</div>", 1)[0]
            self.assertNotIn("<form", inside)
            self.assertNotIn("<button", inside)

    def test_the_order_changes_only_after_its_confirm_page_and_as_the_desk(self):
        status, headers, _ = self.post("ci-use", project="local/demo", order="hosted,pool")
        self.assertEqual(status, 303)
        self.assertTrue(headers["location"].startswith("/confirm?"))
        ops.ci_use.assert_not_called()  # type: ignore[attr-defined]
        status, _, body = self.get(headers["location"])
        self.assertIn("Change where CI runs?", body)
        page = self.follow("ci-use", project="local/demo", order="hosted,pool", confirmed="yes")
        ops.ci_use.assert_called_once_with(self.settings, "local/demo", ["hosted", "pool"], who="desk")  # type: ignore[attr-defined]
        self.assertIn("Order set", page)
        self.follow("ci-use", project="local/demo", order="default", confirmed="yes")
        self.assertEqual(ops.ci_use.call_args.args[2], None)  # type: ignore[attr-defined]

    def test_ci_settings_open_a_pr_only_after_the_review_and_as_the_desk(self):
        from engine.desk import server
        engine = mock.patch.object(server.Desk, "on_engine", lambda desk, settings, op, *a: asyncio.run(op(None)))
        engine.start()  # the save runs on the engine (its settings.change run): here, with no client
        self.addCleanup(engine.stop)
        status, headers, _ = self.post("ci-settings", project="local/demo", stall_minutes="15")
        self.assertEqual(status, 303)
        _, _, review = self.get(headers["location"])
        self.assertIn("Stuck after (minutes)", review)
        ops.ci_settings_save.assert_not_called()  # type: ignore[attr-defined]
        page = self.follow("ci-settings", project="local/demo", stall_minutes="15", confirmed="yes")
        ops.ci_settings_save.assert_called_once_with(None, self.settings, "local/demo", {"stall_minutes": "15"},  # type: ignore[attr-defined]
                                                     who="desk", person=True)
        self.assertIn("its PR is opened in a moment", page)  # started: the page never waits on its run
        ops.ci_settings_preview.return_value = []  # type: ignore[attr-defined]
        status, headers, _ = self.post("ci-settings", project="local/demo", stall_minutes="10")
        self.assertIn("Nothing to change", self.get(headers["location"])[2])

    def test_rerunning_what_is_stuck_needs_no_confirm(self):
        page = self.follow("ci-tick", project="local/demo")
        ops.ci_tick.assert_called_once_with(self.settings, "local/demo", who="desk")  # type: ignore[attr-defined]
        self.assertIn("Checked", page)


if __name__ == "__main__":
    unittest.main()
