"""Sample data for every page that moved onto the design system, so a look (`[look]`, desk/preview.py) and a test
open the real page function with no engine. No figure is real. A sample is built from the real `ops` types: a page that
reads a field a type no longer has fails here, not on a screen."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from engine import ops
from engine.actions import Input, Plan
from engine.backlog import SettingsView
from engine.desk import act_pages, backlog_pages, ci_pages, flows_pages, inbox_pages, pages, review_pages
from engine.desk import overview as overview_page
from engine.desk.repos import CI, PR, RepoGitHub
from engine.factory import ci_model, ci_settings, ci_view, ci_write, flowlib, flowstats, runlog
from engine.factory import config as factory_config
from engine.factory import flow as factory_flow
from engine.factory import limits as factory_limits
from engine.factory import report_layout, report_page
from engine.factory import templates as factory_templates
from engine.factory import tasks_model, tasks_port, tasks_settings, tasks_store
from engine.readings import Reading
from engine.settings import EngineSettings

NOW = datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)  # every sample's "now" and the base of its timestamps
PROJECT = "acme/shop"


def settings() -> pages.DeskSettings:
    """A fixed zone, so a look taken on any host at any time draws the same page."""
    return pages.framed(EngineSettings(time_zone="UTC"),
                        ops.FrameState(("acme/shop", "acme/site"), (("acme/shop", 1),)))


def _at(minutes: float) -> str:
    return (NOW + timedelta(minutes=minutes)).isoformat()


def _bucket(**over: Any) -> dict[str, Any]:
    """A step's spend as `flow.Usage` keeps it, empty unless told."""
    return {"tokens": 0, "input": 0, "output": 0, "cache_write": 0, "cache_read": 0,
            "cost": {"plan": 0.0, "billed": 0.0}, "models": {}, "sessions": 0, "runs": 0, **over}


def run_record(ended: bool = True, resumable: bool = False, executor: str = "session") -> dict[str, Any]:
    """A feature-delivery run on task T-7: design done, approval given, the build failed on its second attempt."""
    steps = [
        {"seq": 1, "step": "design", "attempt": 1, "begun": _at(-40), "ended": _at(-31), "result": "ok",
         "model": "opus", "cost": 0.84, "tokens": 412000, "seconds": 540.0,
         "outputs": {"summary": "Designed the checkout total: one owner of rounding.", "links": [],
                     "files": [{"path": "docs/designs/7-checkout/design.md", "kind": "docs", "change": "added",
                                "added": 120, "removed": 0}],
                     "commit_sha": "6a21797c0ffee0d1", "head": "", "note": "",
                     "kept": [{"name": "REVIEW.md", "bytes": 4200}]}},
        {"seq": 2, "step": "approve", "attempt": 1, "begun": _at(-31), "ended": _at(-22), "result": "approved",
         "model": "", "cost": 0.0, "tokens": 0, "seconds": 540.0},
        {"seq": 3, "step": "build", "attempt": 1, "begun": _at(-22), "ended": _at(-12), "result": "failed",
         "model": "sonnet", "cost": 0.41, "tokens": 238000, "seconds": 600.0},
        {"seq": 4, "step": "build", "attempt": 2, "begun": _at(-12), "ended": _at(-2) if ended else None,
         "result": "failed" if ended else None, "model": "sonnet", "cost": 0.37, "tokens": 221000,
         "seconds": 600.0 if ended else None},
    ]
    lost = (flowstats.Lost("feature-delivery-20261201-085000-1a2b", 3, "build", flowstats.FAILED, 600.0, "change"),
            flowstats.Lost("feature-delivery-20261201-085000-1a2b", 4, "build", flowstats.FAILED, 600.0, "change"))
    return {"id": "feature-delivery-20261201-085000-1a2b", "target": "task", "subject": "T-7", "who": "desk",
            "lost": flowstats.account(lost if ended else lost[:1], 1740.0 if ended else 1140.0),
            "started": _at(-40), "ended": _at(-2) if ended else None, "result": "failed" if ended else None,
            "billing": "plan", "executor": executor, "cost": 1.62, "tokens": 871000, "steps": steps,
            "why": "The build's tests failed twice: test_checkout_total expected 42.00, got 41.99." if ended else "",
            "started_because": "Approved in the backlog by the owner.", "resumable": resumable}


def flow_view() -> ops.FlowView:
    """Feature delivery in `acme/shop`: design, approve, build; one run on record."""
    plan: list[dict[str, Any]] = [
        {"id": "design", "kind": "agent", "face": "agent", "name": "Design", "skill": "design-task",
         "runs": "conversation", "block": "factory:design", "does": "Designs the task.", "model": "opus",
         "settings": {}, "before": [], "after": [], "calls": (), "group": ""},
        {"id": "approve", "kind": "human", "face": "gate", "name": "Approve the design", "asks": "always",
         "exits": {"changes": "design"}, "block": "factory:approve", "sees": {"files": []}, "settings": {},
         "calls": (), "group": ""},
        {"id": "build", "kind": "agent", "face": "agent", "name": "Build", "skill": "implement-feature",
         "runs": "subagent", "block": "factory:build", "does": "Builds the design.", "model": "sonnet",
         "settings": {"model": {"value": "sonnet", "from": "step"}}, "before": [],
         "after": [{"name": "skills check", "run": "make skills-check", "blocking": False}], "calls": (), "group": ""},
    ]
    spent = _bucket(tokens=871000, input=600000, output=271000, cost={"plan": 1.62, "billed": 0.0},
                    models={"claude-sonnet-5-5": 459000, "claude-opus-5-5": 412000}, sessions=3, runs=1)
    spend = {"steps": [{"id": "design", "spend": _bucket()}, {"id": "approve", "spend": _bucket()},
                       {"id": "build", "spend": spent}],
             "outside": _bucket(), "total": spent, "runs": [run_record()], "lost": run_record()["lost"]}
    return ops.FlowView(PROJECT, "/srv/acme/shop", "feature-delivery", "Feature delivery", "origin/main", plan, spend,
                        ("opus", "sonnet", "haiku"), stages=(("Design", ("design", "approve")), ("Build", ("build",))),
                        triggers=({"manual": True},), engine=True, default_runs_in=("engine",))


def run() -> str:
    """The run page for one finished run: four steps, the last that failed with a reason."""
    return pages.run_page(settings(), flow_view(), run_record(), [], None)


def run_going() -> str:
    """A run still going and resumable: the page shows Stop, Resume and the log behind "More actions"."""
    return pages.run_page(settings(), flow_view(), run_record(ended=False, resumable=True, executor="engine"), [], None)


# ---- the flow designer and the pages under it -------------------------------------------------------------------

TOKEN = "sample-token"  # a form token: the pages draw their forms


def flow() -> str:
    """The flow page, signed in, with a draft not yet published: Build's model changed (its box marked "changed"), a
    weekly schedule with its next run, and Build's panel saying the change went into the draft."""
    view = flow_view()
    changed = factory_flow.Done(factory_flow.Change("build", "model", "opus"), "sonnet", "Runs on · Build", "Sonnet",
                                "Opus")
    view = replace(view, draft=(changed,), marks={"build": "changed"}, triggers=({"schedule": "0 6 * * 1"},),
                   limits={"budget_usd": 5}, session=True,
                   tools=(("Read", "Edit", "Write", "Grep", "Bash(make test)", "WebFetch", "Skill"), ("WebSearch",)))
    weekly = ops.FlowSchedule(PROJECT, "feature-delivery", 0, ops.ScheduleView(
        "schedule/acme-shop/flow-feature-delivery-0", PROJECT, "flow-feature-delivery-0", False, "",
        NOW + timedelta(days=6)))
    return pages.flow_page(settings(), view, None, form=TOKEN, scheduled=[weekly], just_added="build")


def add_step() -> str:
    """Adding a step to the flow's first stage: the choices by kind, each with its one line, then where it goes."""
    choices = [("Skills", [ops.Choice("skill:design-task", "Design", "agent", "Designs a task by key."),
                           ops.Choice("skill:review-code", "Review the code", "agent",
                                      "Reviews a branch's diff through fresh-context lenses.")]),
               ("Scripts", [ops.Choice("factory:verify", "Verify", "script", "The repo's own checks."),
                            ops.Choice("factory:open-pr", "Open the PR", "script", "Pushes the branch, opens its PR.")]),
               ("You decide", [ops.Choice("factory:approve", "Approve", "human",
                                          "Approve, ask for changes or reject.")])]
    return pages.add_step_page(settings(), flow_view(), "0", choices, TOKEN)


def skill() -> str:
    """A step's skill as the factory has it, read from the default branch."""
    text = ("---\nname: design-task\ndescription: Designs a task by key.\n---\n\n# Design a task\n\n"
            "1. Read the task and the code it touches.\n2. Settle the questions; write the design file.\n")
    return pages.skill_page(settings(), flow_view(), "design", "design-task", "the factory", text)


def setup() -> str:
    """Setting up a new flow from the repo's own skills: the form, then what it can use."""
    skills = {"design-task": "Designs a task by key.", "implement-feature": "Builds an approved design.",
              "review-code": "Reviews a branch's diff."}
    scripts = {"factory:skillcheck": "Lints the repo's skills, commands, subagents and CLAUDE.md files.",
               "factory:verify": "Runs the project's [verify] commands."}
    return pages.setup_page(settings(), PROJECT, skills, scripts, TOKEN)


def templates() -> str:
    """The project's templates: two of the factory's, one overridden here and changed since, one the project's own."""
    def one(name: str, source: str, purpose: str, changed: bool = False) -> factory_templates.Template:
        return factory_templates.Template(
            name, Path(f".factory/templates/{name}.md"), source, purpose,
            (factory_templates.Section("Summary", "What changed, for whom.", False),), ("Read it",), "# " + name,
            factory_changed=changed)
    found = [one("design", "factory", "A task's design: what, why and how."),
             one("release-notes", "overridden", "What a release changes, for its users.", changed=True),
             one("review", "factory", "What a reviewer checked."),
             one("runbook", "project", "How to run the shop's checkout by hand.")]
    return pages.templates_page(settings(), PROJECT, found, TOKEN)


# ---- CI, Flows and the Overview ----------------------------------------------------------------------------------

def _read_now() -> float:
    """When a sample's live value was read, for a page that ages it against the clock (`as_of` with no `now`): just
    now, so its look says "current" on any day, never "read weeks ago"."""
    return datetime.now(timezone.utc).timestamp()


_T = NOW.timestamp()
_CI = ci_settings.parse({"order": ["pool", "hosted"], "gate": "CI OK",
                         "targets": {"pool": {"kind": "pool", "label": "shop-ci"}, "hosted": {"kind": "hosted"}},
                         "stages": [{"name": "Checks", "jobs": ["Lint", "Tests"]}, {"name": "Build", "jobs": ["Web"]}],
                         "checks": {"Lint": "the code reads to the rules", "Tests": "every unit test passes",
                                    "Web": "the site builds"}}, ".factory.toml", PROJECT)
_POOL = ("self-hosted", "shop-ci")


def _job(name: str, created: float, waited: float, ran: float | None,
         state: ci_model.State = ci_model.State.PASSED) -> ci_model.Job:
    """A job ready `created` seconds before NOW, that waited `waited` s for a runner and ran `ran` s (None: still runs)."""
    started = _T - created + waited
    return ci_model.Job(name, name, state, _T - created, started, None if ran is None else started + ran, _POOL,
                        "pool-2", f"https://ci.example/acme/shop/job/{name.lower().replace(' ', '-')}")


def _pipeline(pid: str, state: ci_model.State, jobs: tuple[ci_model.Job, ...], ago: float, took: float,
              title: str, branch: str = "main") -> ci_model.Pipeline:
    return ci_model.Pipeline(pid, "Tests", state, branch, f"{pid}a21797c0ffee", "push", title, _T - ago,
                             _T - ago + took, f"https://ci.example/acme/shop/run/{pid}", jobs=jobs)


def ci_pipeline_record() -> ci_model.Pipeline:
    """A finished run on main: the router, two checks (Tests waited 3 min for a runner, then took 4 min), the site's
    build and the gate."""
    return _pipeline("42", ci_model.State.PASSED, (
        _job("Pick runner", 900, 5, 10), _job("Lint", 880, 10, 70), _job("Tests", 880, 180, 240),
        _job("Web", 880, 20, 150), _job("CI OK", 455, 15, 10)), 900, 470, "Checkout total: one owner of rounding")


def ci_snapshot() -> ci_model.Snapshot:
    """`acme/shop`'s CI on its own pool: healthy, its order from the file, one job stuck on the hosted target."""
    queued = ci_model.Job("Tests", "Tests", ci_model.State.QUEUED, _T - 1100, None, None, ("ubuntu-latest",))
    going = _pipeline("43", ci_model.State.QUEUED, (_job("Pick runner", 1200, 5, 10), queued), 1200, 0,
                      "Bump the payment client", branch="upgrade/payments")
    pipes = (ci_pipeline_record(), going)
    return ci_model.Snapshot(
        PROJECT, "github-actions", ("pool", "hosted"), "file", "pool", True, True, (), dict(_CI.targets),
        {"pool": ci_model.Health("pool", True, "3 runners online, 1 busy", 3, 1),
         "hosted": ci_model.Health("hosted", True, "GitHub reports Actions: operational")},
        (ci_model.Runner("pool-1", True, False, _POOL), ci_model.Runner("pool-2", True, True, _POOL),
         ci_model.Runner("pool-3", True, False, _POOL)), pipes,
        (ci_model.Stuck(going, queued, "queued 18 min on hosted, where CI no longer runs",
                        "re-run it on the pool", True),),
        views={p.id: ci_view.build(p, _CI, ("Pick runner",)) for p in pipes},
        fields=ci_write.to_fields(_CI), gate="CI OK", default_branch="main")


def ci() -> str:
    """One project's CI page, signed in: where CI runs, the order's choices (the one in force a pill), the settings
    form with its sticky submit, a stuck job, its runs; after an order was set (a live notice)."""
    snap = ci_snapshot()
    return ci_pages.ci_project_page(settings(), PROJECT, Reading(snap, _read_now()), "sample-token",
                                    ci_pages.ci_notice("ci-use", snap), _T)


def ci_pipeline() -> str:
    """One pipeline: the stages as a flowchart, each stage's checks, and the timeline with a job that waited."""
    return ci_pages.ci_pipeline_page(settings(), PROJECT, "CI OK", ci_view.build(ci_pipeline_record(), _CI,
                                                                                 ("Pick runner",)), _T)


def flows_view() -> ops.FlowsView:
    """Three flows: one in every project, one attached to one project, one that project's own."""
    entries = (
        flowlib.Entry("feature-delivery", "", "Feature delivery", "From a task to a merged pull request.", "build",
                      ({"manual": True},), (flowlib.Use(PROJECT, flowlib.AS_IS), flowlib.Use("acme/site", flowlib.CHANGED)),
                      everywhere=True, shape=("agent", "human", "agent", "script")),
        flowlib.Entry("upgrade", "", "Upgrade", "Moves the dependencies one tested step.", "build",
                      ({"schedule": "0 6 * * 1"},), (flowlib.Use(PROJECT, flowlib.AS_IS),), shape=("agent", "script")),
        flowlib.Entry("release-notes", PROJECT, "Release notes", "Writes what shipped this week.", "",
                      ({"event": "release"},), (flowlib.Use(PROJECT, flowlib.OWN),), shape=("agent",)),
    )
    return ops.FlowsView(entries, (PROJECT, "acme/site"), {PROJECT: "/srv/acme/shop", "acme/site": "/srv/acme/site"},
                         (("build", "Build"),), ())


def flows() -> str:
    """The Flows list as cards, after an attach was sent (the "Sent" notice, announced), with a month's figures."""
    view = flows_view()
    figures = ops.FlowsFigures(None, {
        ("", "feature-delivery"): factory_flow.Figures(runs=12, tokens=9_400_000, plan=18.4, counted=2),
        ("", "upgrade"): factory_flow.Figures(runs=4, tokens=1_100_000, plan=2.1, counted=1),
        (PROJECT, "release-notes"): factory_flow.Figures(counted=1)}, ())
    return flows_pages.flows_page(settings(), view, {}, {"done": "act", "what": "Attach Upgrade to site"},
                                  "sample-token", Reading(figures, _read_now()))


def overview_reads() -> overview_page.Reads:
    """A working morning: one run going, two finished, one failed; CI with a stuck job; spend nearing a budget."""
    shop = ops.ScheduleView("schedule/acme/shop/flow-upgrade-0", PROJECT, "flow-upgrade-0", False, "",
                            NOW + timedelta(hours=3))
    site = ops.ScheduleView("schedule/acme/site/flow-upgrade-0", "acme/site", "flow-upgrade-0", True,
                            "paused after 3 failed runs in a row; last: run upgrade-7", None)
    repos = (ops.RepoView("/srv/acme/shop", "/srv/acme/shop", PROJECT,
                          flows=(ops.FlowSchedule(PROJECT, "upgrade", 0, shop),),
                          processes={"feature-delivery": "Feature delivery", "upgrade": "Upgrade"}),
             ops.RepoView("/srv/acme/site", "/srv/acme/site", "acme/site",
                          flows=(ops.FlowSchedule("acme/site", "upgrade", 0, site),), processes={"upgrade": "Upgrade"}))
    build = ops.BuildView("b7", "6a21797c0ffee0d1", True, ops.BuildStatus("b7", True, True))
    snap = ops.EngineSnapshot(EngineSettings(time_zone="UTC"), repos, (shop, site), (build,), "b7")

    def ran(rid: str, hours: float, result: str | None, process: str = "feature-delivery",
            project: str = PROJECT, says: str = "") -> runlog.Run:
        start = NOW - timedelta(hours=hours)
        steps = [runlog.StepRow(1, "design", 1, start.isoformat(), (start + timedelta(minutes=9)).isoformat(), "ok"),
                 runlog.StepRow(2, "build", 1, (start + timedelta(minutes=9)).isoformat(),
                                None if result is None else (start + timedelta(minutes=30)).isoformat(), result)]
        return runlog.Run(rid, project, f"/srv/{project}", process, "task", "T-7", "desk", "", "engine", "plan",
                          start.isoformat(), None if result is None else (start + timedelta(minutes=30)).isoformat(),
                          result, steps=steps, says=says)

    runs = [ran("feature-delivery-1", 0.5, None), ran("feature-delivery-2", 3, "ok"),
            ran("upgrade-7", 6, "failed", "upgrade", "acme/site",
                says="step `build` failed: the payment client's tests need a newer Python"), ran("feature-delivery-3", 30, "ok"),
            ran("feature-delivery-4", 54, "ok"), ran("feature-delivery-5", 80, "ok")]
    by_day = [((NOW - timedelta(days=13 - i)).date().isoformat(), v)
              for i, v in enumerate((2.1, 3.4, 1.8, 0.0, 0.0, 4.2, 3.9, 2.6, 5.1, 3.0, 0.4, 0.0, 3.3, 4.6))]
    meter = {"label": "Monthly spend", "window": "this month", "state": "near", "word": "Near its limit",
             "shape": "", "used": "$86", "limit": "$100", "pct": 86, "hard": False}
    costs = ops.CostsView(30, {}, 4.6, by_day, [], [], [], [], [meter])
    gh = RepoGitHub(Reading(CI("passing", "6a21797"), _T - 300),
                    Reading((PR(51, "Checkout total", "https://github.example/acme/shop/pull/51",
                                "factory/feature-delivery/T-7", False, (NOW - timedelta(hours=5)).isoformat()),), _T - 300))
    going = ops.FlowRunNow("feature-delivery-1", "feature-delivery", "Feature delivery", "task", "T-7", "Build", False,
                           (NOW - timedelta(minutes=21)).isoformat(), step_id="build")
    return overview_page.Reads(
        live=pages.Live(snap, pollers={"b7": NOW}), github={"/srv/acme/shop": gh}, answered_today=2, runs=runs,
        running={PROJECT: Reading([going], _T)},
        steps={PROJECT: Reading({"feature-delivery": {"design": "Design", "build": "Build"}}, _T),
               "acme/site": Reading({"upgrade": {"design": "Plan the move", "build": "Upgrade"}}, _T)},
        ci={PROJECT: Reading(ci_snapshot(), _T)}, costs=Reading(costs, _T),
        backlog={PROJECT: Reading(overview_page.Tasks({"open": 9, "in_flow": 2, "by_hand": 1, "blocked": 1, "waits": 0},
                                                      {"T-7": "Checkout total: one owner of rounding"}), _T)},
        now=_T)


def overview() -> str:
    """The Overview, signed in, after the switch was turned off (a live notice)."""
    return overview_page.page(settings(), overview_reads(), "sample-token",
                              pages.notice("paused", "Turned off", "Unattended runs are off: no flow starts an agent "
                                           "session."))


# ---- the report page ---------------------------------------------------------------------------------------------

def report_record() -> dict[str, Any]:
    """Task T-7's report as the engine writes it (sfactory/reports/model.py): the build failed at its second try and
    waits for the owner; the stage rail, the step times against their usual, the proof and the facts."""
    return {"schema": 2, "updated": _at(-2), "subject": {"kind": "task", "key": "7",
                                                          "title": "Checkout total: one owner of rounding"},
            "states": [{"word": "failed", "text": "Failed at Build"},
                       {"word": "waiting", "text": "Needs you: decide what to do with the build"}],
            "stages": {"items": ["Idea", "Design", "Build", "Review", "Merge", "Live"], "at": 2, "failed": True,
                       "note": "step Build"},
            "timeline": {"claim": "Build took 20 minutes against a usual 9: two tries that failed the same test.",
                         "usual_note": "Black tick: that step’s usual, the median of 8 earlier runs.", "total": 38,
                         "rows": [{"step": "Design", "start": 0, "duration": 9, "usual": 8, "flag": ""},
                                  {"step": "Approve the design (you)", "start": 9, "duration": 9, "usual": None,
                                   "flag": "you"},
                                  {"step": "Build", "start": 18, "duration": 20, "usual": 9, "flag": "slow"}]},
            "proof": {"bars": [{"label": "Steps that passed", "ok": 2, "bad": 1, "total": 3,
                                "note": "2 of 3; Build failed"}]},
            "details": [{"k": "Run", "v": "feature-delivery-20261201-085000-1a2b"},
                        {"k": "Failed step", "v": "Build, attempts 1 and 2"}]}


def report() -> str:
    """The report page as the Desk serves it (engine/reports.py `page`): the factory's starter template drawing T-7's
    report in its locked frame, under the host's crumbs."""
    starter = report_layout.FACTORY_REPORTS / "default.html"
    return str(report_page.render(report_record(), starter.read_text(), file=starter.name, source="the factory's",
                                  back=("/", "Desk")))


# ---- System (Engine, Deploy, Fleet), Production, Costs, and the confirm, message and error pages -----------------

_COMMIT, _NEWER = "6a21797c0ffee0d1aa55", "7c0ffee6a21797d2bb66"


def _builds() -> pages.Live:
    """The engine answering: build b7 current with its worker polling, b6 draining two runs pinned to it."""
    builds = (ops.BuildView("b7", _COMMIT, True, ops.BuildStatus("b7", True, True)),
              ops.BuildView("b6", "5b10c2e9aa01", False, ops.BuildStatus("b6", True, False, pinned=2)))
    snap = ops.EngineSnapshot(EngineSettings(time_zone="UTC"), (), (), builds, "b7")
    return pages.Live(snap, pollers={"b7": NOW, "b6": NOW - timedelta(minutes=3)})


def _deploy(state: str = "done", code: int | None = 0) -> ops.DeployRun:
    meta = {"source": "~/.local/state/factory-engine/deploy-source", "head": _NEWER, "branch": "main", "build": "b7",
            "commit": _COMMIT, "started": _T - 600}
    log = ("fetching origin/main\nbuilding b8 from 7c0ffee\nrunning the replay check: 214 histories, all pass\n"
           + ("worker b8 polling; new runs go to b8\nb6 drained: retired\n" if state == "done" else
              "smoke test: the worker did not poll within 60 s\nupgrade stopped; b7 stays current\n"))
    return ops.DeployRun("20261201T092000Z", log, state, code, meta)


def engine() -> str:
    """The System page, signed in: two builds (one draining), newer code to deploy, one deploy done, two feeds."""
    from engine import feeds
    plan = ops.DeployPlan("~/.local/state/factory-engine/deploy-source", _NEWER, "main", "b7", _COMMIT, None)
    running = [feeds.FeedView("delivery", "studio", "every product's record and health", 30, 600, True, "", 2,
                              _T - 40, False, "the control plane has no public address"),
               feeds.FeedView("tasks", PROJECT, "the project's tasks", 60, 900, False, "GitHub answered 502", 0,
                              _T - 300, True, "")]
    return pages.engine_page(settings(), _builds(), plan, [_deploy()], TOKEN, running)


def deploy() -> str:
    """One deploy from the Desk that failed its smoke test: its facts and its log."""
    return pages.deploy_page(settings(), _deploy("failed", 3))


def _machines() -> list[Any]:
    """The control plane reporting, a CI box overloaded, a laptop silent for hours."""
    from engine import registry

    def at(minutes: float) -> str:
        return (NOW - timedelta(minutes=minutes)).isoformat()

    return [registry.Machine("studio", "Studio Mac mini", (registry.CONTROL_PLANE, "agents"), at(60 * 24 * 30), at(0.5),
                             {"cores": 10, "load": 3.2, "memory_bytes": 32 * 2**30, "system": "macOS 26.1",
                              "factory": _COMMIT}),
            registry.Machine("ci-box", "CI box", ("ci",), at(60 * 24 * 20), at(1),
                             {"cores": 8, "load": 14.5, "memory_bytes": 16 * 2**30, "system": "Ubuntu 24.04",
                              "factory": _COMMIT}),
            registry.Machine("travel-mbp", "Travel MacBook", ("dev",), at(60 * 24 * 9), at(60 * 5),
                             {"cores": 12, "load": 0.4, "memory_bytes": 24 * 2**30, "system": "macOS 26.1",
                              "factory": "5b10c2e9aa01"})]


def fleet() -> str:
    """The machines, signed in, after one was changed (a live notice)."""
    return pages.fleet_page(settings(), _machines(), TOKEN, _T, None,
                            pages.notice("done", "Done", "The machine is changed."))


def _product() -> Any:
    """`acme/shop` on GitHub's record: staging on the studio, up to date; production in two waves on two instances,
    the newest release waiting for a yes, eu degraded."""
    from engine import delivery, production
    from engine.factory import deploy_model, deploy_releases, deploy_settings
    live = _read_now()
    env = deploy_settings.Environment
    deploy = deploy_settings.DeploySettings(
        True, "github-deployments", environments=(env("staging"), env("production", gate="ask", soak_minutes=15,
                                                                    waves=(("internal",), ("eu",)))))

    def rolled(pr: int, outcome: str, hours: float) -> Any:
        version = f"{pr}a21797c0ffee{pr}"
        return deploy_model.Rollout(version, (NOW - timedelta(hours=hours)).isoformat(), outcome,
                                    (NOW - timedelta(hours=hours, minutes=-6)).isoformat(), pr=pr,
                                    title={50: "Bump the payment client", 51: "Checkout total: one owner of rounding",
                                           52: "Faster product search"}[pr],
                                    steps=(deploy_model.Step("Build", "passed"), deploy_model.Step("Smoke test", "passed")))

    def instance(environment: str, name: str, health: str, says: str = "", *rollouts: Any) -> Any:
        probe = deploy_settings.HealthProbe(f"https://{name}.{environment}.shop.example/health")
        inst = deploy_settings.Instance(environment, name, (deploy_settings.Place("machine", {"machine": "studio"}),),
                                        f"{environment}/{name}", url=f"https://{name}.{environment}.shop.example",
                                        health=probe, since="2026-11-02T08:00:00Z")
        parts = {"web": "healthy", "worker": "degraded" if health == "degraded" else "healthy"}
        return production.InstanceView(inst, Reading(list(rollouts), live),
                                       Reading(deploy_model.Health(health, says, parts), live), Reading("", live))

    views = (instance("staging", "main", "healthy", "", rolled(52, "deployed", 2), rolled(51, "superseded", 26)),
             instance("production", "internal", "healthy", "", rolled(51, "deployed", 20), rolled(50, "superseded", 70)),
             instance("production", "eu", "degraded", "worker: queue 4 min behind", rolled(51, "deployed", 19)))
    newest = deploy_releases.Release("52a21797c0ffee52", deploy_releases.PASSED, 52, "Faster product search")
    return production.ProductView(
        PROJECT, "shop", deploy, views, releases=Reading([newest], live), ci_gate="CI OK",
        next=(delivery.Next("staging", "current", "staging runs #52, the newest release that passed CI"),
              delivery.Next("production", "waits", "#52 waits for your yes before wave 1 (internal)",
                            newest.version, "#52", newest.title)))


def production() -> str:
    """One product's production console, signed in: each environment's strip and actions, its instances, the
    rollouts, how releases reach each environment."""
    p = _product()
    spend = Reading(ops.CostsView(30, {}, 0.0, [], [], [], [], [], [], weeks={PROJECT: (14.2, 9.8)}), _read_now())
    going = ops.FlowRunNow("feature-delivery-1", "feature-delivery", "Feature delivery", "task", "T-7", "Build",
                           False, (NOW - timedelta(minutes=21)).isoformat())
    return pages.product_production_page(settings(), p, {"studio": "Studio Mac mini"}, "studio", TOKEN, "",
                                         _machines(), spend, Reading([going], _read_now()), _T)


def production_list() -> str:
    """Every product's production in one table, one product not declared yet."""
    from engine import production as production_reads
    return pages.production_page(settings(), production_reads.Production((_product(),), ("acme/docs",)),
                                 {"studio": "Studio Mac mini"})


def costs_view() -> ops.CostsView:
    """A fortnight of spend: two departments, two projects, three models, three tasks; one budget near its limit."""
    def t(cost: float, tokens: int, sessions: int) -> dict[str, Any]:
        return {"cost": cost, "tokens": tokens, "sessions": sessions, "cache_hit": 0.82}

    by_day = [((NOW - timedelta(days=13 - i)).date().isoformat(), v)
              for i, v in enumerate((2.1, 3.4, 1.8, 0.0, 0.0, 4.2, 3.9, 2.6, 5.1, 3.0, 0.4, 0.0, 3.3, 4.6))]
    meters = [{"label": "Monthly spend", "window": "this month", "state": "near", "word": "Near limit", "shape": "!",
               "used": "$86", "limit": "$100", "pct": 86.0, "hard": False},
              {"label": "Engineering", "window": "today", "state": "within", "word": "Within budget", "shape": "✓",
               "used": "$4.60", "limit": "$20", "pct": 23.0, "hard": True}]
    return ops.CostsView(
        14, t(34.4, 18_200_000, 41), 4.6, by_day,
        by_department=[("Engineering", t(29.1, 15_400_000, 33)), ("Upkeep", t(5.3, 2_800_000, 8))],
        by_project=[(PROJECT, t(26.0, 13_900_000, 30)), ("acme/site", t(8.4, 4_300_000, 11))],
        by_model=[("claude-opus-5-5", t(21.7, 6_100_000, 12)), ("claude-sonnet-5-5", t(11.9, 10_800_000, 25)),
                  ("claude-haiku-5", t(0.8, 1_300_000, 4))],
        by_task=[("shop · T-7", t(9.6, 5_200_000, 9)), ("shop · T-5", t(6.2, 3_100_000, 6)),
                 ("site · T-2", t(3.1, 1_700_000, 4))],
        meters=meters, project_names={PROJECT: "shop", "acme/site": "site"})


def costs() -> str:
    """The Desk's costs page: the finding, the figures, per day, the budgets, and where the spend went by kind."""
    return pages.costs_page(settings(), costs_view(), Reading(costs_view(), _read_now()))


def confirm() -> str:
    """A confirm step that takes a reason with its yes: pausing releases into one instance."""
    return pages.confirm_preview(settings(), "pause releases into production/eu", "production-pause",
                                 {"instance": "production/eu", "now": "#51, degraded"},
                                 {"project": PROJECT, "instance": "production/eu"}, TOKEN,
                                 pages.project_url(PROJECT, "production"))


def message() -> str:
    """One sentence, under the page it answers."""
    return pages.message_page(settings(), "Nothing to change", "The settings already say that: no PR to open.",
                              pages.project_url(PROJECT, "ci"))


def error() -> str:
    """An action that did not happen, and why, with the way back."""
    return pages.error_page(settings(), "Not done", "The record refused the rollback: production/eu has no earlier "
                            "release to go back to.", pages.project_url(PROJECT, "production"))


# ---- the task forms, the Tasks settings and a decision -------------------------------------------------------------

def _plan(action: str, name: str, does: str, inputs: tuple[Input, ...], **over: Any) -> Plan:
    """An action on `acme/shop` as `actions.plan` shows it before anything runs: the factory's task flow, light."""
    base: dict[str, Any] = dict(project=PROJECT, action=action, action_name=name, does=does, target="project",
                                target_label="the project", subject="", subject_title="", flow="task-change",
                                flow_name="Apply a task change", flow_department="", flow_factory=True,
                                steps=("Apply the change", "Read the tracker"), light=True, spends=False,
                                spend_switch=True, inputs=inputs)
    return Plan(**{**base, **over})


def act() -> str:
    """Change task T-7: its inputs hold what the task has now (a text, a choice, a long text, a flag)."""
    p = _plan("task.update", "Change", "change a task’s fields", (
        Input("title", "Title", "text", True, "", value="Checkout total: one owner of rounding"),
        Input("priority", "Priority", "choice", False, "", (("P0", "P0"), ("P1", "P1"), ("P2", "P2")), value="P1"),
        Input("body", "What it asks", "long", False, "Markdown; the tracker keeps it as written.",
              value="Round once, at the total."),
        Input("notify", "Tell the watchers", "flag", False, "A comment on the task says what changed.")),
        target="task", target_label="a task", subject="7", subject_title="Checkout total: one owner of rounding")
    return act_pages.confirm_act(settings(), p, TOKEN, backlog_pages.backlog_url(PROJECT))


def new_task() -> str:
    """A new task: the fields made on submit (nothing spent), and the agent draft from your own words beside it."""
    made = _plan("task.create", "New task", "add a task to the tracker", (
        Input("title", "Title", "text", True, ""), Input("kind", "Kind", "choice", False, "",
                                                         (("feature", "Feature"), ("bug", "Bug"))),
        Input("body", "What it asks", "long", False, "")))
    words = _plan("task.capture", "Draft a task", "draft a task from your words", (
        Input("words", "In your own words", "long", True, "What you want, as you would say it."),),
        flow="task-draft", flow_name="Draft the task", light=False, spends=True)
    return backlog_pages.new_task_page(settings(), made, TOKEN, words)


def tasks_view() -> SettingsView:
    """`acme/shop`'s Tasks settings: GitHub Issues, two kinds, a plan of two milestones, one kind found unnamed."""
    ts = tasks_settings.TaskSettings(".factory/tasks.toml", "github", {"repo": "acme/shop"}, {"bucket": "milestone"},
                                     order=("Now", "Next"), kinds=(tasks_settings.Kind("feature", "build"),
                                                                    tasks_settings.Kind("bug", "build", "Bug fix")))
    tasks = (tasks_model.Task("7", "Checkout total: one owner of rounding", "in_progress", kind="feature",
                              bucket="Now", priority="P1"),
             tasks_model.Task("8", "Refund rounding", kind="bug", bucket="Now", priority="P0"),
             tasks_model.Task("9", "Export orders as CSV", kind="chore", bucket="Next"))
    read = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    return SettingsView(PROJECT, ".factory/tasks.toml", True, tuple(tasks_port.kinds()), ts, "GitHub Issues · acme/shop",
                        "https://github.example/acme/shop/issues", frozenset({"create", "update"}), (),
                        tasks_store.Feed(PROJECT, "GitHub Issues · acme/shop", read_at=read), 60, 900, tasks,
                        (tasks_port.Bucket("Now", "2026-12-15"), tasks_port.Bucket("Next")), (("build", "Build"),))


def tasks_settings_page() -> str:
    """The Tasks settings: the source as a choice, the fields beside what the tasks hold, kinds, the plan."""
    return backlog_pages.settings_page(settings(), tasks_view(), None, TOKEN, {})


def confirm_settings() -> str:
    """The Tasks settings change, before its PR: two changes, the file after folded."""
    before = '[tracker]\nkind = "github"\nrepo = "acme/shop"\n'
    after = before + '\n[plan]\norder = ["Now", "Next"]\n'
    return backlog_pages.confirm_settings(settings(), PROJECT, before, after,
                                          [("The plan", "—", "Now, Next"), ("Kind bug", "Bug", "Bug fix")],
                                          {"order": "Now,Next"}, TOKEN)


PROJECT_TOML = """[verify]
commands = ["make test"]

[limits]
window = 30

[landing]
unasked = ["quick-change", "fix"]
"""


def project_settings() -> str:
    """A project's Settings tab: every setting of its .factory.toml, three set by the project, the rest defaults."""
    from engine.desk import settings_pages
    from engine.factory import config, settingskinds

    root = Path("/sample/acme-shop")
    cfg = config.parse(root, PROJECT_TOML, root / config.CONFIG_NAME, project=PROJECT)
    rows = [r | {"writable": settingskinds.writable(r["name"])} for r in config.settings_shown(cfg, PROJECT_TOML)]
    view = {"project": PROJECT, "ref": "origin/main", "settings": rows}
    return settings_pages.settings_page(settings(), PROJECT, view, "", TOKEN, "")


def _figure(key: str, words: str, value: float | None, backing: int, unit: str = "hours") -> dict[str, Any]:
    """One figure as the `limits` read gives it, against the project's default limit of that key."""
    limit = getattr(factory_config.Limits(), key)
    least = factory_limits.least(limit) if unit == "percent" else factory_limits.MEDIAN_LEAST
    return {"key": key, "words": words, "unit": unit, "value": value, "limit": limit, "backing": backing,
            "least": least, "over": value is not None and backing >= least and value > limit}


def line() -> str:
    """A project's Line tab: one limit crossed so dispatch holds, the lane held on red checks, two runs in their
    places and one waiting, and a week of the ruler."""
    from engine.desk import line_pages

    window = factory_config.Limits().window
    lead = _figure("lead_hours", "lead time", factory_config.Limits().lead_hours * 1.5, window)
    limits = {"window": window, "tasks": ["1.1", "1.2", "1.3"], "until": "", "over": ["lead_hours"],
              "stops": ["lead_hours"], "ended": None,
              "says": f"lead time is {lead['value']:.1f} h, over its limit of {lead['limit']} h",
              "figures": [lead, _figure("failed_percent", "failed", factory_config.Limits().failed_percent / 2, window,
                                        "percent"),
                          _figure("open_hours", "open", None, 0)]}
    landing = {"held": "main's checks are red", "since": _at(-40),
               "queue": [{"pr": 71, "title": "Fix the flaky checkout test", "state": "queued", "priority": 1,
                          "reason": "", "outcome": "", "updated": _at(-12)},
                         {"pr": 69, "title": "Export orders as CSV", "state": "queued", "priority": 0,
                          "reason": "waits for main", "outcome": "", "updated": _at(-30)}],
               "recent": [{"pr": 66, "title": "Round the total once", "state": "landed", "priority": 0,
                           "reason": "", "outcome": "merged", "updated": _at(-90)}]}
    run = ops.PlaceRun("feature-delivery-20261201-085000-1a2b", "feature-delivery", "task", "7", _at(-40))
    places = ops.RunPlaces(4, 3, (ops.ProjectPlaces(PROJECT, 2, (run, replace(run, run="fix-20261201-091000-3c4d",
                                                                              flow="fix", subject="12",
                                                                              since=_at(-20))),
                                                    (replace(run, run="feature-delivery-20261201-092000-5e6f",
                                                             subject="9", since=_at(-10), resume=True),)),))
    median = {"seconds": 5400, "machine": 3000, "person": 1800, "queue": 600}
    ruler = {"until": _at(0), "settings_changes": [], "flows": {
        "feature-delivery": {"name": "Feature delivery", "runs": 9, "median": median, "failed_share": 0.11,
                             "classes": {"flaky": 1}, "repeated_share": 0.22, "landings": 7,
                             "rollout_failed_share": 0.0},
        "fix": {"name": "Fix", "runs": 4, "median": {k: v / 3 for k, v in median.items()}, "failed_share": 0.0,
                "classes": {},
                "repeated_share": 0.0, "landings": 4, "rollout_failed_share": 0.25}}}
    return line_pages.line_page(settings(), PROJECT, "7d", {"limits": (limits, ""), "landing": (landing, ""),
                                                            "places": (places, ""), "ruler": (ruler, "")})


def review() -> str:
    """A project's Review tab: the factory's reviewers, a practice's and the project's own; one practice that applies
    with a waiver in its addendum, one that does not apply here."""
    lens = {"skill": "", "mode": "both", "when": [], "when_text": [], "when_added": [], "enabled": True, "practice": ""}
    lenses = {"project": PROJECT, "ref": "origin/main", "lenses": [
        dict(lens, name="code", skill="factory:lens-code", **{"from": "the factory"}),
        dict(lens, name="designer", skill="factory:lens-designer", mode="design", when=["web/**"],
             **{"from": "the factory, changed by the project ([[lens]])"}),
        dict(lens, name="testing", skill="factory:lens-practice", practice="testing", when=["**/tests/**"],
             when_added=["time\\.sleep\\("], **{"from": "practice testing"}),
        dict(lens, name="payments", skill="payments-review", mode="code", when=["billing/**"], enabled=False,
             **{"from": "the project ([[lens]])"})]}
    testing = {"name": "testing", "description": "Best practice for writing tests.", "source": "factory",
               "version": "1.0", "reviewed": "2026-12-15", "mode": "both", "applies": True,
               "why": "applies to every project", "file": ".factory/practices/testing.md", "changeable": True,
               "addendum": "Owners: `tests/CLAUDE.md`.\nwaive: testing.one-tier — the shop has one tier",
               "rules": [{"id": "testing.one-tier", "rule": "Give every test exactly one tier.", "fixed": False,
                          "waived": "the shop has one tier"},
                         {"id": "testing.behaviour", "rule": "Assert behaviour, never what it returns today.",
                          "fixed": True, "waived": ""}]}
    llm = dict(testing, name="llm", description="Best practice for code that calls language models.",
               applies=False, why="none of its markers is in the repository: `dep:pip:anthropic`", addendum="",
               file=".factory/practices/llm.md",
               rules=[{"id": "llm.gateway", "rule": "One gateway for every model call.", "fixed": False,
                       "waived": ""}])
    practices = {"project": PROJECT, "ref": "origin/main", "practices": [testing, llm], "problems": [],
                 "addendum_lines": factory_config.Practices().addendum_lines}
    return review_pages.review_page(settings(), PROJECT, practices, lenses, "", TOKEN, "", "")


def rules() -> str:
    """The factory's rules, as shipped: shown only."""
    return review_pages.rules_page(settings(), ops.rules_view())


def decide() -> str:
    """A merge approval with the report's page, a form's answers and its one box to tick before Approve."""
    b = {"run": "feature-delivery-20261201-085000-1a2b", "project": PROJECT, "process": "feature-delivery",
         "name": "Feature delivery", "target": "task", "subject": "7", "who": "desk", "executor": "engine",
         "step": "approve-merge", "step_name": "Approve the merge", "shows": "the change and its review",
         "set_name": "Code review", "detail": "short", "written": "", "outcomes": ["approved", "changes", "rejected"],
         "answer": "factory engine flow answer feature-delivery-20261201-085000-1a2b approve-merge OUTCOME",
         "case": {"finding": "Approve the checkout total: one owner of rounding, all checks green."},
         "views": [{"id": "summary", "name": "Summary", "group_name": "The change", "applies": True,
                    "text": "Rounds once, at the total; the line items keep their cents."},
                   {"id": "cost", "name": "Cost", "group_name": "Judgement and money", "applies": False, "text": ""}],
         "files": [{"name": "brief.html", "from": "report", "kind": "page", "missing": False, "seq": 5, "text": None}],
         "form": {"template": "pr-review", "sections": [{"title": "Verdict", "answer": "Approve."}],
                  "boxes": ["Tests cover the change", "The release note says it"]}}
    return inbox_pages.decide_page(settings(), b, TOKEN, waiting=True)


# one entry per moved page; the build adds each as its page moves. A page that reads the clock takes NOW.
PAGES: dict[str, Callable[[], str]] = {"run": run, "run-going": run_going, "flow": flow, "add-step": add_step,
                                       "skill": skill, "setup": setup, "templates": templates,
                                       "overview": overview, "flows": flows,
                                       "ci": ci, "ci-pipeline": ci_pipeline, "report": report,
                                       "engine": engine, "deploy": deploy, "fleet": fleet, "production": production,
                                       "production-list": production_list, "costs": costs, "confirm": confirm,
                                       "message": message, "error": error,
                                       "act": act, "new-task": new_task, "settings": tasks_settings_page,
                                       "confirm-settings": confirm_settings, "decide": decide,
                                       "project-settings": project_settings, "review": review, "rules": rules,
                                       "line": line}

ROUTES: dict[str, str] = {"/": "overview", "/flows": "flows", "/engine": "engine", "/fleet": "fleet",
                          "/costs": "costs", "/production": "production-list", "/rules": "rules"}
"""The Desk's own path of each sample whose real page needs no query: a look names the path the change touched.
`/production` is the list of products (`production-list`), not the one-product console (`production`): the server
draws `pages.production_page` there, and the keep-in-step test is what found it."""

UNSAMPLED: dict[str, str] = {
    "/projects": "no sample yet: the page reads the engine's live repos",
    "/flows/one": "needs ?id and ?home: one flow of the catalogue",
    "/report": "needs ?project and ?subject: under /sample/report",
    "/decide": "needs ?run and ?step: under /sample/decide",
    "/templates": "needs ?project: under /sample/templates",
    "/template": "needs ?project and ?name: one template, no sample",
    "/setup": "needs ?project: under /sample/setup",
    "/add-step": "needs ?project and ?process: under /sample/add-step",
    "/skill": "needs ?project, ?process and ?step: under /sample/skill",
    "/run": "needs ?project, ?process and ?id: under /sample/run",
    "/flow": "needs ?project and ?process: under /sample/flow",
    "/production/project": "needs ?project: one product's console, under /sample/production",
    "/ci": "no sample yet: the `ci` sample is one project's page (/ci/project), not every project's",
    "/ci/project": "needs ?project: under /sample/ci",
    "/ci/pipeline": "needs ?project and ?id: under /sample/ci-pipeline",
    "/runs": "no sample yet: the page reads the run log",
    "/backlog": "no sample yet: with no ?project the index of every repo's backlog, with one its board",
    "/backlog/new": "needs ?project: under /sample/new-task",
    "/backlog/settings": "needs ?project: under /sample/settings",
    "/settings": "needs ?project: under /sample/project-settings",
    "/line": "needs ?project: under /sample/line",
    "/review": "needs ?project: under /sample/review",
    "/deploy": "answers 404 without ?id=: a sample is of one run, under /sample/deploy",
    "/confirm": "needs ?action: one confirm step, under /sample/confirm",
    "/log": "needs ?run: an engine run's log as text, not a page",
    "/kept": "needs ?run, ?seq and ?name: a kept file; the preview answers it with the sample report a decide frames",
    "/changed": "needs ?run and ?path: a file a run wrote, not a page",
}
"""Every other path the Desk answers with a page (`Desk.page`'s path branches, and those of the Desk methods it hands
`path` to, that are not an asset, `/design` or `/inbox`), and why a look cannot name it as a bare path. A page that needs no query and has a sample belongs in
`ROUTES`, not here."""
