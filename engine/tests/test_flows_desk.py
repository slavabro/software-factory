"""Flows as a first-class part of the Desk (#346): every flow across projects by department, one flow with the projects
that have it, attaching and detaching through catalog actions, the picker's answer, a flow that calls a flow, and the
pages that draw a flow. Repos are local and synthetic; GitHub is a fake `gh` (per branch) or the Desk's reads mocked;
the e2e tests run the real worker against a local Temporal server."""

from __future__ import annotations

import asyncio
import contextlib
import html
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import urlencode

from temporalio.client import Client

from factory_runtime.temporal import data_converter
from factory_runtime.testing import local_env
from engine import actions, api, ops, schedules
from engine.cli import COMMANDS, parser
from engine.desk import flows_pages, pages, repos
from engine.factory import flow as factory_flow
from engine.factory import flowlib, flowsteps, install, runlog, sdlc
from engine.settings import NAMESPACE, EngineSettings
from engine.worker import make_worker
from tests.test_desk import Isolated, Served

ROOT = Path(__file__).resolve().parents[2]

# GitHub for a run's step: `pr list --head B` answers only the PRs created for branch B; every call is kept
FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
path = os.environ["FAKE_GH_STATE"]
state = json.load(open(path)) if os.path.exists(path) else {"prs": []}
args = sys.argv[1:]
with open(path + ".calls", "a") as f:
    f.write(json.dumps([os.getcwd(), *args]) + "\n")
def opt(name, default=""):
    return args[args.index(name) + 1] if name in args else default
import subprocess
here = os.path.realpath(subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                       capture_output=True, text=True).stdout.strip())
if args[:2] == ["pr", "list"]:
    head = opt("--head")
    print(json.dumps([p for p in state["prs"] if p["repo"] == here and (not head or p["headRefName"] == head)
                      and (opt("--state", "open") == "all" or p["state"] == "OPEN")]))
elif args[:2] == ["pr", "create"]:
    n = len(state["prs"]) + 1
    pr = {"number": n, "url": f"https://example.test/pr/{n}", "headRefName": opt("--head"), "state": "OPEN",
          "title": opt("--title"), "body": opt("--body"), "mergedAt": None, "repo": here}
    state["prs"].append(pr)
    json.dump(state, open(path, "w"))
    print(pr["url"])
'''


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def own(name: str, *steps: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"name": name, "runs_in": ["session", "engine"], "triggers": [{"manual": True}], "steps": list(steps),
            **more}


MAKE = 'kind = "script"\nname = "Make"\ndoes = "Makes."\nrun = ["true"]\nruns_in = ["session", "engine"]\n'


def make_project(base: Path, name: str, files: dict[str, Any] | None = None, verify: bool = True) -> Path:
    """A checkout `local/<name>` with an origin, the `make` block, and the files given (a dict is written as JSON)."""
    origin, repo = base / f"{name}.git", base / name
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=base)
    git("init", "-q", "-b", "main", str(repo), cwd=base)
    for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git("config", key, value, cwd=repo)
    agent = '[agent]\ncommand = ["true"]\n'  # no model is ever called: a step that would run one runs `true`
    every = {".factory.toml": ('[verify]\ncommands = ["true"]\n' if verify else "") + agent,
             ".factory/blocks/make.toml": MAKE, **(files or {})}
    for rel, text in every.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text if isinstance(text, str) else json.dumps(text, indent=2))
    (repo / ".factory/processes").mkdir(parents=True, exist_ok=True)
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    git("remote", "add", "origin", str(origin), cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)
    return repo


def commit(repo: Path, files: dict[str, Any], message: str = "change") -> None:
    for rel, text in files.items():
        path = repo / rel
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if isinstance(text, str) else json.dumps(text, indent=2))
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", message, cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)


def flow_file(fid: str) -> str:
    return f".factory/processes/{fid}.json"


WEB, API, TOOLS = "local/web", "local/api", "local/tools"
MINE = own("Mine", {"id": "a", "block": "repo:make"}, department="engineering")
CALLED = own("Called", {"id": "x", "block": "repo:make"}, {"id": "ok", "block": "factory:approve"})
CALLER = own("Caller", {"id": "first", "block": "repo:make", "stage": "Make"},
             {"id": "go", "block": "factory:flow", "flow": "called"})


def no_github(case: unittest.TestCase, prs: tuple[repos.PR, ...] = ()) -> None:
    """The Desk's GitHub reads, answered without GitHub: passing CI, the PRs given."""
    ci = repos.CI("passing", "c0ffee", "https://github.com/x/y/actions/runs/1")
    for patch in (mock.patch.object(repos, "read_ci", return_value=ci),
                  mock.patch.object(repos, "read_prs", return_value=prs),
                  mock.patch.object(repos, "run_gh", side_effect=repos.GhError("gh: offline in tests")),
                  mock.patch.object(ops, "flow_usage", return_value=factory_flow.Usage(
                      datetime.now(timezone.utc) - timedelta(days=30), ()))):
        patch.start()
        case.addCleanup(patch.stop)


class Fixture(Isolated, Served):
    """Two projects: web has `upgrade` attached as is and its own `mine` (department build) and `caller`; api has a
    changed `upgrade`. Each test reads them through the Desk served in-process."""

    def setUp(self) -> None:  # type: ignore[override]
        self.base = self.isolate(self).resolve()  # type: ignore[arg-type]
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                           "FACTORY_RUNS_DB": str(self.base / "runs.db")})
        env.start()
        self.addCleanup(env.stop)  # type: ignore[attr-defined]
        self.web = make_project(self.base, "web", {flow_file("upgrade"): {"extends": "factory:upgrade"},
                                                   flow_file("mine"): MINE, flow_file("called"): CALLED,
                                                   flow_file("caller"): CALLER})
        self.api = make_project(self.base, "api", {flow_file("upgrade"): {
            "extends": "factory:upgrade", "patch": {"set": {}}, "description": "Ours"}}, verify=False)
        self.settings = EngineSettings(repos=(str(self.web), str(self.api)), time_zone="UTC")
        install.SETTINGS.write_text(f'repos = ["{self.web}", "{self.api}"]\ntime_zone = "UTC"\n')

    def desk(self, prs: tuple[repos.PR, ...] = ()) -> None:
        no_github(self, prs)  # type: ignore[arg-type]
        self.serve(self, self.settings)  # type: ignore[arg-type]
        self.sign_in()

    def page(self, target: str) -> str:
        status, _, body = self.get(target)
        assert status == 200, (status, body[:2000])
        return body


def text(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


class FlowsPageTest(Fixture, unittest.TestCase):
    def test_every_flow_by_department_with_the_projects_that_have_it(self):
        """Test 8: sections, chips, counts from the library's own sizes, an open attach PR, the New flow form."""
        open_pr = repos.PR(5, "Attach", "https://example.test/pr/5", "factory/flows/attach/efficiency/r1", False,
                           "2026-12-01T08:00:00Z")
        self.desk((open_pr,))
        view = ops.flows_view(self.settings)
        everywhere, library = len(sdlc.action_flows()), len(sdlc.starters())  # the library holds the action flows
        own_flows = 3  # web's mine, called and caller
        self.assertEqual(len(view.entries), library + own_flows)
        body = self.page("/flows")
        self.assertIn(f"{library + own_flows} flows: {everywhere} every project has, {library - everywhere} more in "
                      f"the library, {own_flows} a project’s own;", text(body))
        unused = library - everywhere - 1  # upgrade is the one attached
        self.assertIn(f"{unused} attached to no project.", text(body))
        names = dict(view.departments)
        for dept in {x.department for x in view.entries}:
            self.assertIn(f'id="dept-{dept or "none"}"', body)
            if dept:
                self.assertIn(names[dept], body)
        self.assertIn('<nav class="filters" aria-label="Department">', body)
        self.assertIn('<nav class="filters" aria-label="Project">', body)
        self.assertIn(f'>All <span class="note">{library + own_flows}</span></a>', body)
        self.assertIn("Attach Efficiency to web: applies once merged.", text(body))  # open, never done
        self.assertIn('action="/setup"', body)
        self.assertEqual(body.count('<option value="local/'), 2)  # one per readable project
        # a project's chip: the flows it has; the lede still counts the whole library
        web = self.page("/flows?project=local/web")
        web_has = everywhere + 1 + own_flows  # the action flows, upgrade, its own three
        self.assertEqual(web.count('class="flow-card"'), web_has)
        self.assertIn("No flow matches.", self.page("/flows?project=local/web&department=nobody"))
        self.assertIn('href="/flows">Show all</a>', self.page("/flows?project=local/web&department=nobody"))
        # an own flow whose department the org lacks shows once, under No department
        commit(self.web, {flow_file("odd"): own("Odd", {"id": "a", "block": "repo:make"}, department="nowhere")})
        odd = self.page("/flows")
        self.assertEqual(odd.count(">Odd<"), 1)
        self.assertLess(odd.index('id="dept-none"'), odd.index(">Odd<"))
        # without the form token: no New flow form
        self.cookie = ""
        status, _, signed_out = self.get("/flows")
        self.assertNotIn('action="/setup"', signed_out if status == 200 else "")

    def test_a_repo_whose_flows_cant_be_listed_is_named_and_the_rest_are_listed(self):
        """Test 8a: the catalogue's fault stays on the page; reconcile's read of that repo is untouched."""
        self.desk()
        real = flowlib.read

        def broken(project, *a, **k):
            if project.cfg.project == API:
                raise ValueError("cannot read this one")
            return real(project, *a, **k)

        with mock.patch.object(flowlib, "read", broken):
            body = self.page("/flows")
        self.assertIn("Not listed: api: its flows can't be listed (cannot read this one)", text(body))
        self.assertIn(">Mine<", body)
        self.assertIsNone(schedules.read_committed(self.api).problem)

    def test_one_flow_with_its_projects_in_the_picker(self):
        """Test 9: unknown id, the picture, the picker's rows, disabled rows with why, Needs setup, no form token."""
        self.desk()
        status, _, body = self.get("/flows/one?id=nothing")
        self.assertEqual(status, 404)
        self.assertIn("no such flow", body)
        body = self.page("/flows/one?id=upgrade")
        self.assertIn("Used by 2 of 2 projects.", text(body))
        self.assertIn('class="flow-key"', body)
        self.assertIn('class="flowchart"', body)
        self.assertNotIn("<details", body.split('class="picker"')[1].split("</form>")[0].split('class="picks"')[0])
        self.assertEqual(body.count('name="pick.'), 2)  # every readable project once
        self.assertIn("follows the library", body)
        self.assertIn("changed here", body)
        self.assertIn('href="/flow?project=local%2Fweb&amp;process=upgrade">Open steps</a>', body)
        self.assertIn("Needs setup", body)  # api has no [verify] commands
        self.assertIn('name="set.local/api.verify"', body)
        self.assertNotIn('name="set.local/web.verify"', body.split("<details")[0])  # set: folded behind Change
        self.assertIn("· Change</summary>", body)
        # a starter attached nowhere is still drawn
        drawn = self.page("/flows/one?id=efficiency")
        self.assertIn('class="flowchart"', drawn)
        self.assertIn("Used by 0 of 2 projects.", text(drawn))
        # an own flow: the other project can't have it, and says why by name, with no file name or id
        mine = self.page("/flows/one?id=mine&home=local/web")
        self.assertIn("only web: it runs that repo’s own skills", mine.replace("'", "’"))
        self.assertNotIn(".json", mine.split('class="picks"')[1])
        # a caller: its call node says how many steps it holds
        caller = self.page("/flows/one?id=caller&home=local/web")
        self.assertIn("<summary>2 steps</summary>", caller)
        # an action flow: every row disabled
        acted = self.page("/flows/one?id=task-apply")
        self.assertIn("every project has it", acted)
        # a library flow is read from the library: a project's checkout that can't be read changes nothing
        view = ops.flows_view(self.settings)
        entry = next(x for x in view.entries if x.id == "upgrade")
        broken = replace(view, roots={WEB: str(self.base / "gone"), API: str(self.base / "gone")})
        self.assertEqual([x["id"] for x in ops.base_flow_view(self.settings, broken, entry).plan], ["upgrade"])
        # no form token: the same rows, no box
        html = flows_pages.flow_entry_page(self.settings, view, entry, ops.base_flow_view(self.settings, view, entry),
                                           "", [], {}, {}, "")
        self.assertNotIn('type="checkbox"', html)
        self.assertNotIn('name="set.', html)
        self.assertIn(">api<", html)
        self.assertIn(">web<", html)

    def test_the_department_is_read_not_set(self):
        """Test 10: an own flow's department shows on its flow page and on /flows; no page offers to set it."""
        self.desk()
        names = dict(ops.flows_view(self.settings).departments)
        page = self.page("/flow?project=local/web&process=mine")
        self.assertIn(names["engineering"], text(page))
        self.assertNotIn('name="f.department"', page)
        self.assertNotIn('name="department"', page)
        view = ops.flow_view(self.settings, WEB, "mine", usage=factory_flow.Usage(datetime.now(timezone.utc), ()))
        self.assertEqual(view.department, names["engineering"])

    def test_the_project_card_counts_flows_by_department(self):
        """Test 11: the count and one link per department, each count what /flows shows for it."""
        self.desk()
        names = ops._departments()
        repo = ops._repo_view(self.settings, str(self.web), {}, frozenset(d for d, _ in names))
        line = pages.processes_html(repo, names)
        self.assertNotIn(">Mine<", line)
        self.assertIn(f'href="/flows?project=local%2Fweb">{len(repo.processes)} flows</a>', line)
        for dept, count in {d: list(repo.departments.values()).count(d) for d in set(repo.departments.values())}.items():
            label = dict(names).get(dept, "No department")
            self.assertIn(f">{label} {count}</a>", line)
            shown = self.page(f"/flows?project=local/web&department={dept or 'none'}")
            self.assertEqual(shown.count('class="flow-card"'), count, dept)
        now = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)

        def scheduled(i: int, paused: bool = False) -> ops.FlowSchedule:
            view = ops.ScheduleView(schedule_id=f"schedule/{WEB}/flow-f{i}-0", project_id=WEB, name=f"flow-f{i}-0",
                                    paused=paused, note="",
                                    next_run=now + timedelta(hours=i), checkout=str(self.web))
            return ops.FlowSchedule(WEB, f"f{i}", 0, view)

        many = replace(repo, flows=(scheduled(4), scheduled(1), scheduled(9, paused=True), scheduled(2)))
        line = text(pages.schedules_html(many, self.settings))
        self.assertLess(line.index("f9"), line.index("f1"))  # the paused one named first, then the soonest
        self.assertIn("2 more on a schedule", line)
        self.assertLess(line.index("2 more"), line.index("f2") if "f2" in line else len(line))
        self.assertIn("none yet", pages.processes_html(replace(repo, processes={}), names))

    def test_the_api_lists_every_flow(self):
        """Test 12: GET /api/v1/flows."""
        ctx = api.Ctx(self.settings, "cli", lambda op: self.fail("a read needs no engine"))
        entry, values, _ = api.match("GET", "/flows")
        shown = api.run(entry, ctx, values)
        upgrade = next(x for x in shown["entries"] if x["id"] == "upgrade")
        self.assertEqual({(u["project"], u["how"]) for u in upgrade["uses"]},
                         {(WEB, flowlib.AS_IS), (API, flowlib.CHANGED)})
        broken = replace(self.settings, repos=(*self.settings.repos, str(self.base / "gone")))
        self.assertEqual(len(api.run(entry, api.Ctx(broken, "cli", lambda op: None), values)["unreadable"]), 1)

    def test_the_flow_page_draws_the_flow_and_the_panels_hold_the_rest(self):
        """Test 20: the box holds its number, name and kind; the panel the rest; a caller's call node; Add a step."""
        self.desk()
        page = self.page("/flow?project=local/web&process=caller")
        boxes = re.findall(r'<a class="fc-node[^"]*"[^>]*>(.*?)</a>', page)
        self.assertTrue(boxes)
        for box in boxes:
            self.assertEqual(set(re.findall(r'class="(fc-[a-z]+)"', box)) - {"fc-face"}, {"fc-n", "fc-title", "fc-kind"}
                             if "fc-n" in box else {"fc-title", "fc-kind"})
            self.assertNotIn("$", box)
        self.assertIn('<li class="fc-end">Start</li>', page)
        self.assertIn('<details class="fc-call"', page)
        self.assertIn('href="/flow?project=local%2Fweb&amp;process=called"', page)
        called_panel = page.split('id="step-go.x"')[1].split("</aside>")[0]
        self.assertIn("Part of Called.", called_panel)
        self.assertIn("Open it to change this step", called_panel)
        self.assertNotIn('<span class="sub-title">Settings', called_panel)
        own_panel = page.split('id="step-first"')[1].split("</aside>")[0]
        self.assertIn("Runs <code>true</code>", own_panel)  # the commands: in the panel, not on the box
        # Add a step: a Flows group, without the flow itself and without a bare factory:flow block
        groups = dict(ops.step_choices(self.settings, WEB, "caller"))
        self.assertIn("Flows", groups)
        offered = {c.ref for c in groups["Flows"]}
        self.assertIn("flow:mine", offered)
        self.assertNotIn("flow:caller", offered)
        self.assertNotIn("factory:flow", {c.ref for found in groups.values() for c in found})
        # inserting one drafts a call step
        view = ops.flow_view(self.settings, WEB, "caller", usage=factory_flow.Usage(datetime.now(timezone.utc), ()))
        [op] = ops.form_ops(view, "", {"op": "insert", "block": "flow:mine", "stage": "0"})
        self.assertEqual(op.step, {"id": "mine", "block": "factory:flow", "flow": "mine"})

    def test_dozens_of_flows(self):
        """Test 21: 40 own flows, each a card with its flowline; Calls and Called by on the two that compose."""
        many = {flow_file(f"f{i:02}"): own(f"Flow {i:02}", {"id": "a", "block": "repo:make"},
                                           {"id": "b", "block": "repo:make"}) for i in range(38)}
        commit(self.web, {**many, flow_file("mine"): None, flow_file("called"): own(
            "Called", {"id": "x", "block": "repo:make"}, {"id": "y", "block": "repo:make"})})
        self.desk()
        body = self.page("/flows?project=local/web")
        ours = [x for x in ops.flows_view(self.settings).entries if x.home == WEB]
        self.assertEqual(len(ours), 40)
        self.assertEqual(body.count('class="flowline"'), body.count('class="flow-card"'))
        self.assertIn("Calls Called", text(body))
        self.assertIn("Called by Caller", text(body))
        caller = next(x for x in ours if x.id == "caller")
        self.assertEqual(flows_pages.steps_words(replace(caller, shape=("script", "agent", "human", "flow"))),
                         "4 steps, 1 runs another flow")


def drawer_of(page: str, step: str) -> str:
    """One step's drawer, from its anchor to its end."""
    return page.split(f'<aside class="drawer" id="step-{step}"')[1].split("</aside>")[0]


def drawers(page: str) -> str:
    return "".join(drawer_of(page, sid) for sid in re.findall(r'<aside class="drawer" id="step-([^"]+)"', page))


class BaseFlowPageTest(Fixture, unittest.TestCase):
    """The Flows page is the flow page in the base scope (#367): the same body, panels and sections as a project's,
    read from the library (or a project's own flow at its home) with no project chosen, and no form."""

    def entry(self, fid: str, home: str = "", view: ops.FlowsView | None = None) -> flowlib.Entry:
        return next(x for x in (view or ops.flows_view(self.settings)).entries if x.id == fid and x.home == home)

    def test_every_box_opens_its_panel_and_the_address_reopens_it(self):
        """Tests 1 and 10: each non-call box links its step's drawer; ×, the scrim and Esc close it; the address
        opens it again (CSS :target), so a served page holds every drawer under a stable id."""
        self.desk()
        view = ops.base_flow_view(self.settings, ops.flows_view(self.settings), self.entry("feature-delivery"))
        page = self.page("/flows/one?id=feature-delivery")
        chart = page.split('<div class="flowchart">')[1]
        ids = [x["id"] for x in view.plan]
        self.assertEqual(re.findall(r'<a class="fc-node kind-(?!flow)[^>]*href="#step-([^"]+)"', chart), ids)
        for sid in ids:
            self.assertEqual(page.count(f'<aside class="drawer" id="step-{sid}"'), 1, sid)
            one = page.split(f'<aside class="drawer" id="step-{sid}"')[1].split("</header>")[0]
            self.assertIn('<a class="scrim" href="#"', one)
            self.assertIn('<a class="close" href="#" aria-label="Close" data-close>×</a>', one)
        self.assertEqual(self.page("/flows/one?id=feature-delivery#step-review"), page)  # the anchor stays the client's

    def test_the_base_panel_shows_the_flows_facts_and_none_of_a_projects(self):
        """Test 2: every section about the step, from the library; what depends on a project, pointed to."""
        settings = self.settings
        view = ops.base_flow_view(settings, ops.flows_view(settings), self.entry("feature-delivery"))
        gate = next(x for x in view.plan if x["id"] == "approve")
        gate.update(asks="until-trusted", trusted_since="2026-11-30")
        next(x for x in view.plan if x["id"] == "docs")["does"] = ""
        page = pages.flow_body(settings, view, None, "", [])
        design = drawer_of(page, "design")
        for part in ('<p class="sentence">', '<span class="sub-title">Settings', "<code>/factory:design-task</code>", "Designs a task by key", "What it’s asked", "Checks around it",
                     '<span class="sub-title">Inputs', '<span class="sub-title">Output'):
            self.assertIn(part, design)
        self.assertNotIn("Default: set by the factory", design)  # every setting of it is the step's own
        start = drawer_of(page, "start")  # a setting tagged as the project page tags it, then the note, once
        self.assertIn('<span class="src">default</span>', start)
        self.assertEqual(start.count("Default: set by"), 1)
        self.assertIn('</div><p class="note">Default: set by the factory. A project may set its own.</p>', start)
        self.assertIn("It must make <code>build.md</code>.", drawer_of(page, "build"))
        for gone in ("Spend", "Recent runs", "Access", "Not run yet", "Read the whole skill"):
            self.assertNotIn(gone, drawers(page))
        self.assertIn("<p>—</p>", drawer_of(page, "docs"))  # a block with no `does`
        approve = drawer_of(page, "approve")
        for gone in ("Approves itself", "Stop trusting", "Asks again"):
            self.assertNotIn(gone, approve)
        names = {x["id"]: x["name"] for x in view.plan}
        project = pages._panel(replace(view, project_id=WEB, editable=True), gate, {}, None, [], names, "tok", settings)
        self.assertIn("Approves itself since 2026-11-30.", project)
        self.assertIn("Stop trusting", project)
        facts_of = {sid: re.search(r'Depends on the project</span><span class="sub-fact">([^<]*)<',
                                   drawer_of(page, sid)).group(1) for sid in ("design", "verify", "approve")}
        self.assertEqual(facts_of, {"design": "spend, runs, access, last output", "verify": "runs, last output",
                                    "approve": "runs"})
        self.assertIn("Its recent runs depend on the project", text(approve))

    def test_depends_on_the_project_links_the_step_in_each_project_that_has_the_flow(self):
        """Test 3: as is links the step; patched and copied link the flow and say so; an unreadable one is left
        out; a flow no project has says so."""
        tools = make_project(self.base, "tools", {flow_file("upgrade"): sdlc.shipped("upgrade")})
        gone = make_project(self.base, "gone", {flow_file("upgrade"): {"extends": "factory:upgrade"}})
        settings = replace(self.settings, repos=(*self.settings.repos, str(tools), str(gone)))
        catalogue = ops.flows_view(settings)
        catalogue = replace(catalogue, roots={k: v for k, v in catalogue.roots.items() if k != "local/gone"})
        view = ops.base_flow_view(settings, catalogue, self.entry("upgrade", view=catalogue))
        self.assertEqual(dict(view.used_by), {WEB: flowlib.AS_IS, API: flowlib.CHANGED, "local/tools": flowlib.COPY})
        said = drawer_of(pages.flow_body(settings, view, None, "", []), "upgrade")
        self.assertIn('href="/flow?project=local%2Fweb&amp;process=upgrade#step-upgrade"', said)
        self.assertIn('href="/flow?project=local%2Fapi&amp;process=upgrade">api</a> (patched)', said)
        self.assertIn('href="/flow?project=local%2Ftools&amp;process=upgrade">tools</a> (its own copy)', said)
        self.assertNotIn("gone", said)
        self.assertIn('<p class="actions">Open this step in:', said)
        unused = ops.base_flow_view(settings, catalogue, self.entry("efficiency", view=catalogue))
        self.assertIn("No project has this flow yet.", pages.flow_body(settings, unused, None, "", []))

    def test_no_edit_controls_and_the_old_line_is_gone(self):
        """Test 4: the page has a form token (the picker uses it), the drawers and the picture none."""
        self.desk()
        page = self.page("/flows/one?id=feature-delivery")
        self.assertIn('action="/confirm"', page)  # the Projects picker: signed in, with a token
        the_flow = page.split("<h2>The flow</h2>")[1].split("<h2>Projects</h2>")[0]
        for control in ("<form", "/act", "/confirm", "add-tile", "add-stage"):
            self.assertNotIn(control, the_flow)
        self.assertNotIn("Read only here: open it in a project to change a step.", page)

    def test_a_called_step_and_a_call_box_link_the_called_flow_in_the_same_scope(self):
        """Test 5: in the base scope the called flow's base page, with its home; in a project, the project's page."""
        commit(self.api, {flow_file("called"): CALLED, flow_file("caller"): CALLER})
        commit(self.web, {flow_file("lib-caller"): own("Lib caller", {"id": "first", "block": "repo:make"},
                                                       {"id": "doc", "block": "factory:flow", "flow": "doctor"})})
        self.desk()
        for home, quoted in ((WEB, "local%2Fweb"), (API, "local%2Fapi")):
            page = self.page(f"/flows/one?id=caller&home={home}")
            url = f'href="/flows/one?id=called&amp;home={quoted}"'
            self.assertIn(f'<a class="fc-node kind-flow" data-state="" {url}', page)
            panel = drawer_of(page, "go.x")
            self.assertIn("Part of Called.", panel)
            self.assertIn(f'<a {url}>Open it to read this step</a>', panel)
        library = self.page(f"/flows/one?id=lib-caller&home={WEB}")
        self.assertIn('href="/flows/one?id=doctor"', library)
        project = self.page(f"/flow?project={WEB}&process=caller")
        self.assertIn('href="/flow?project=local%2Fweb&amp;process=called">Open it to change this step</a>', project)

    def test_a_flow_that_cant_be_drawn_says_why(self):
        """Test 6: an own flow whose home can't be read: the problem line names it, and no drawer."""
        self.desk()
        real = ops.flows_view
        with mock.patch.object(ops, "flows_view", lambda s: replace(real(s), roots={API: str(self.api)})):
            page = self.page(f"/flows/one?id=mine&home={WEB}")
        self.assertIn(f"Its steps can’t be drawn: {WEB} can’t be read", text(page).replace("'", "’"))
        self.assertNotIn('<aside class="drawer"', page)

    def test_the_base_is_the_librarys_definition_and_nothing_of_a_project(self):
        """Test 7: a project's patch and guidance stay on its own page; no readable project still draws a library
        flow; a project's own flow is drawn from its home, without the factory-default note."""
        skill = sdlc.factory_blocks()["factory:upgrade"].skill
        commit(self.api, {flow_file("upgrade"): {"extends": "factory:upgrade", "patch": {
            "set": {"upgrade": {"model": "haiku"}}}},
            f".factory/guidance/{skill}.md": "OUR-OWN-GUIDANCE for this stage."})
        self.desk()
        base = drawer_of(self.page("/flows/one?id=upgrade"), "upgrade")
        self.assertNotIn("Haiku", base)
        self.assertNotIn("OUR-OWN-GUIDANCE", base)
        theirs = self.page(f"/flow?project={API}&process=upgrade")
        self.assertIn('<option value="haiku" selected>', theirs)
        self.assertIn("OUR-OWN-GUIDANCE", theirs)
        nobody = replace(self.settings, repos=())
        alone = ops.flows_view(nobody)
        lone = ops.base_flow_view(nobody, alone, self.entry("upgrade", view=alone))
        self.assertEqual(([x["id"] for x in lone.plan], lone.used_by), (["upgrade"], ()))
        self.assertIn('<aside class="drawer" id="step-upgrade"', pages.flow_body(nobody, lone, None, "", []))
        mine = self.page(f"/flows/one?id=mine&home={WEB}")
        self.assertIn('<aside class="drawer" id="step-a"', mine)
        self.assertNotIn("Default: set by the factory", mine)

    def test_base_flow_view(self):
        """Test 8: the base view's fields; an unreadable home and a loader's failure come back as OpError."""
        catalogue = ops.flows_view(self.settings)
        view = ops.base_flow_view(self.settings, catalogue, self.entry("upgrade", view=catalogue))
        self.assertEqual((view.project_id, view.base, view.editable, view.home, view.spend, view.draft),
                         ("", True, False, "", {}, ()))
        self.assertEqual(dict(view.used_by), {WEB: flowlib.AS_IS, API: flowlib.CHANGED})
        shipped = sdlc.shipped("upgrade")
        self.assertEqual((view.engine, view.session), ("engine" in shipped["runs_in"], "session" in shipped["runs_in"]))
        caller = ops.base_flow_view(self.settings, catalogue, self.entry("caller", WEB, catalogue))
        self.assertEqual((caller.project_id, caller.home, caller.call_homes), ("", WEB, {"called": WEB}))
        with self.assertRaisesRegex(ops.OpError, "local/web can't be read"):
            ops.base_flow_view(self.settings, replace(catalogue, roots={}), self.entry("mine", WEB, catalogue))
        with mock.patch.object(factory_flow, "at_library", side_effect=ValueError("x" * 500)):
            with self.assertRaises(ops.OpError) as said:
                ops.base_flow_view(self.settings, catalogue, self.entry("upgrade", view=catalogue))
        self.assertEqual(str(said.exception), "x" * 200)


class PlanTest(Fixture, unittest.TestCase):
    def test_a_refused_preview_starts_nothing(self):
        """Test 7: attaching a flow already there is refused with the choices; an unreadable actions.toml says why."""
        made = actions.plan(self.settings, WEB, "flow.attach", given={"flow_id": "upgrade"})
        self.assertTrue(made.refused)
        self.assertNotIn("`", made.refused)
        commit(self.web, {".factory/actions.toml": "[task.start\n"})
        with self.assertRaisesRegex(ops.OpError, "actions.toml"):  # the bindings are read before any choice list
            actions.plan(self.settings, WEB, "flow.attach", given={"flow_id": "efficiency"})
        self.assertEqual(runlog.recent(), [])

    def test_the_confirm_page_names_the_librarys_department(self):
        """Test 10a's plan part: a copy of upgrade that names another department still shows the library's."""
        commit(self.api, {flow_file("upgrade"): {**sdlc.shipped("upgrade"), "department": "release"}})
        names = dict(ops._departments())
        library = sdlc.shipped("upgrade")["department"]
        made = actions.plan(self.settings, API, "flow.configure", flow="upgrade",
                            given={"flow_id": "upgrade", "setting": "verify", "value": "true"})
        self.assertEqual(made.flow, "upgrade")
        self.assertEqual(made.flow_department, names[library])


def run_picture_view(entries: list[dict[str, Any]], stages: tuple[tuple[str, tuple[str, ...]], ...],
                     calls: dict[str, str] | None = None) -> ops.EntryPlan:
    return ops.EntryPlan(tuple(entries), stages, calls or {})


def entry(eid: str, kind: str, name: str, calls: tuple[tuple[str, str], ...] = ()) -> dict[str, Any]:
    return {"id": eid, "kind": kind, "name": name, "calls": calls}


def step_row(step: str, result: str | None, attempt: int = 1) -> dict[str, Any]:
    return {"step": step, "result": result, "attempt": attempt}


class RunPictureTest(unittest.TestCase):
    def test_a_run_is_drawn_with_each_steps_state(self):
        """Test 20's run page: done, decided by its answer, waiting, unmarked; a call holding the wait unfolded."""
        plan = run_picture_view([entry("make", "script", "Make"), entry("approve", "human", "Approve"),
                                 entry("go.x", "script", "X", (("go", "called"),)),
                                 entry("go.ok", "human", "OK", (("go", "called"),)), entry("last", "script", "Last")],
                                (("", ("make", "approve", "go.x", "go.ok", "last")),), {"called": "Called"})
        page = pages.run_picture(plan, [step_row("make", "ok"), step_row("approve", "changes"),
                                        step_row("approve", "approved", 2), step_row("go.x", "ok"),
                                        step_row("go.ok", None)])
        self.assertIn('data-state="done"', page)
        self.assertIn("Approved", page)
        self.assertIn("attempt 2", page)
        self.assertIn('<details class="fc-call" open>', page)  # live state is never folded away
        self.assertEqual(page.count("Waiting for you"), 2)  # the step, and the call holding it
        last = page.split("Last")[0].rsplit('<a class="fc-node', 1)[-1] if '<a class="fc-node' in page else \
            page.split(">Last<")[0].rsplit("<div", 1)[-1]
        self.assertIn('data-state=""', last)  # never run: no mark
        # a run whose flow changed since it started: drawn from its own plan, so a later step isn't there
        self.assertNotIn("Later", page)
        self.assertEqual(pages.run_picture(ops.EntryPlan(problem="Its steps can't be drawn: gone"), []),
                         '<p class="note">Its steps can&#x27;t be drawn: gone</p>')


class EngineFlowsTest(unittest.IsolatedAsyncioTestCase, Isolated, Served):
    """Attaching, detaching and setting a flow's setting through the real worker: each a light run of flow-apply whose
    one step opens one PR (the fake `gh`); a flow that calls a flow runs as one run."""

    async def asyncSetUp(self) -> None:
        self.base = self.isolate(self).resolve()
        self.env = await local_env(namespace=NAMESPACE, data_converter=data_converter())
        self.addAsyncCleanup(self.env.shutdown)
        self.client: Client = self.env.client
        self.web = make_project(self.base, "web", {flow_file("upgrade"): {"extends": "factory:upgrade"},
                                                   flow_file("mine"): MINE, flow_file("called"): CALLED,
                                                   flow_file("caller"): {**CALLER, "runs_in": ["engine"]}})
        self.api = make_project(self.base, "api", {flow_file("upgrade"): {
            "extends": "factory:upgrade", "patch": {"set": {}}, "description": "Ours"}})
        self.tools = make_project(self.base, "tools", verify=False)
        repos_ = (str(self.web), str(self.api), str(self.tools))
        install.SETTINGS.write_text("repos = [" + ", ".join(f'"{r}"' for r in repos_) + ']\ntime_zone = "UTC"\n'
                                    "unattended = true\n")
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        (bin_dir / "factory").symlink_to(ROOT / "home" / "bin" / "factory")  # what flow-apply's step runs
        (bin_dir / "gh").write_text(FAKE_GH)
        (bin_dir / "gh").chmod(0o755)
        env = mock.patch.dict(os.environ, {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "FACTORY_ENGINE_CONFIG": str(install.SETTINGS),
            "FACTORY_ENGINE_STATE": str(self.base / "state"), "FACTORY_RUNS_DB": str(self.base / "runs.db"),
            "FAKE_GH_STATE": str(self.base / "gh.json")})
        env.start()
        self.addCleanup(env.stop)
        host, port = self.client.service_client.config.target_host.rsplit(":", 1)
        self.settings = EngineSettings(repos=repos_, time_zone="UTC", unattended=True, server_host=host,
                                       server_port=int(port))
        self.build = f"test-{uuid.uuid4().hex[:8]}"
        self.worker = make_worker(self.client, self.settings, build=self.build)

    async def current(self) -> None:
        args = parser().parse_args(["set-current", "--build-id", self.build])
        for _ in range(50):
            try:
                await COMMANDS["set-current"](self.client, self.settings, args)
                return
            except Exception:  # noqa: BLE001
                await asyncio.sleep(0.2)
        self.fail("the worker's build never became current")

    async def result(self, workflow_id: str) -> dict[str, Any]:
        res = await asyncio.wait_for(self.client.get_workflow_handle(workflow_id).result(), timeout=120)
        return res.model_dump() if hasattr(res, "model_dump") else dict(res)

    def prs(self) -> list[dict[str, Any]]:
        path = self.base / "gh.json"
        return json.loads(path.read_text())["prs"] if path.exists() else []

    def changed(self, repo: Path, branch: str) -> list[str]:
        git("fetch", "-q", "origin", cwd=repo)
        return git("diff", "--name-only", "origin/main", f"origin/{branch}", cwd=repo).splitlines()

    async def test_attach_and_detach_each_open_one_pr_and_write_nothing_in_the_checkout(self):
        """Tests 6, 6b, 6c, 6d, 6e: attach in two projects, detach a library flow and an own one, through the Desk,
        the API and the CLI; a step that finds the flow there already fails in words."""
        heads = {r: git("rev-parse", "HEAD", cwd=r) for r in (self.web, self.api, self.tools)}
        async with self.worker:
            await self.current()
            for project, repo in ((WEB, self.web), (API, self.api)):  # 6: two projects, one PR each
                made = await actions.act(self.client, self.settings, project, "flow.attach",
                                         given={"flow_id": "efficiency"})
                self.assertTrue(made.plan.light)
                done = await self.result(made.workflow_id)
                self.assertEqual(done["state"], "ok", done)
                [pr] = [p for p in self.prs() if p["headRefName"].endswith(made.workflow_id.split("/")[-1])
                        or p["headRefName"].startswith("factory/flows/attach/efficiency/")
                        and p["repo"] == str((repo / ".git").resolve())]
                self.assertEqual(self.changed(repo, pr["headRefName"]), [flow_file("efficiency")])
            for fid, how in (("upgrade", flowlib.AS_IS), ("mine", flowlib.OWN)):  # 6b
                made = await actions.act(self.client, self.settings, WEB, "flow.detach", given={"flow_id": fid})
                self.assertEqual((await self.result(made.workflow_id))["state"], "ok")
                pr = next(p for p in self.prs() if p["headRefName"].startswith(f"factory/flows/detach/{fid}/"))
                self.assertEqual(self.changed(self.web, pr["headRefName"]), [flow_file(fid)])
                self.assertIn(flowlib.detach_words(how, False)[1], pr["body"])
            # 6c: the Desk and the API start runs and never write the checkout
            self.serve(self, self.settings)
            self.sign_in()
            no_github(self)
            status, _, body = await asyncio.to_thread(self.post, "act", project=TOOLS, act="flow.attach",
                                                      confirmed="yes", **{"in.flow_id": "skills-review"})
            self.assertEqual(status, 303, body)
            loop = asyncio.get_running_loop()
            ctx = api.Ctx(self.settings, "cli",
                          lambda op: asyncio.run_coroutine_threadsafe(op(self.client), loop).result())
            await asyncio.to_thread(api.perform, api.ACTIONS["act"], ctx,
                                    {"project": TOOLS, "act": "flow.attach", "in.flow_id": "release-notes"})
            started = {(r.project, r.data.get("action"), r.data.get("flow_id")) for r in runlog.recent(50)}
            self.assertIn((TOOLS, "flow.attach", "skills-review"), started)
            self.assertIn((TOOLS, "flow.attach", "release-notes"), started)
            for repo, head in heads.items():
                self.assertEqual(git("rev-parse", "HEAD", cwd=repo), head)
                self.assertEqual(git("status", "--porcelain", cwd=repo), "")
            # 6d: the CLI's act starts a run that holds flow_id
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = await COMMANDS["act"](self.client, self.settings, parser().parse_args(
                    ["act", "--project", TOOLS, "--action", "flow.attach", "--input", "flow_id=architecture-doc",
                     "--json"]))
            self.assertEqual(code, 0, out.getvalue())
            self.assertIn((TOOLS, "flow.attach", "architecture-doc"),
                          {(r.project, r.data.get("action"), r.data.get("flow_id")) for r in runlog.recent(50)})
            # the runs 6c and 6d started finish first: one still syncing the checkout would show the flow below early
            for r in runlog.recent(50):
                if r.project == TOOLS and r.data.get("action") == "flow.attach" and r.workflow:
                    await self.result(r.workflow)
            # 6e: the flow arrived on main after the preview: the step fails and says why
            other = self.base / "other"
            git("clone", "-q", str(self.base / "tools.git"), str(other), cwd=self.base)
            for key, value in (("user.email", "t@example.com"), ("user.name", "t")):
                git("config", key, value, cwd=other)
            commit(other, {flow_file("efficiency"): {"extends": "factory:efficiency"}})
            made = await actions.act(self.client, self.settings, TOOLS, "flow.attach", given={"flow_id": "efficiency"})
            failed = await self.result(made.workflow_id)
            self.assertEqual(failed["state"], "failed", failed)
            self.assertIn("has its own flow called Efficiency", runlog.why(runlog.get(failed["run_id"])))  # its words

    async def test_the_pickers_answer_starts_one_run_per_project(self):
        """Tests 9d and 9e: one tick and one untick confirm as two rows and start two runs; an open PR refuses the
        same tick again; a tick with its setting is one attach whose PR also sets it; a changed setting configures."""
        async with self.worker:
            await self.current()
            self.serve(self, self.settings)
            self.sign_in()
            no_github(self)
            picked = {"flow_id": "upgrade", "flow_name": "Upgrade", "home": "", "back": "/flows/one?id=upgrade",
                      f"was.{WEB}": "yes", f"was.{API}": "yes", f"pick.{WEB}": "yes", f"pick.{TOOLS}": "yes",
                      f"set.{TOOLS}.verify": "make test"}
            status, _, confirm = await asyncio.to_thread(
                self.get, "/confirm?" + urlencode({"action": "flow-projects", **picked}))
            self.assertEqual(status, 200, confirm)
            self.assertIn("Change which projects have Upgrade?", confirm)
            self.assertNotIn("<th>Setting</th>", confirm)
            said = text(confirm)
            self.assertIn("api has it doesn’t have it", said)
            self.assertIn("tools doesn’t have it has it, with commands that prove the code works set", said)
            self.assertIn("Open the PRs", confirm)
            status, headers, body = await asyncio.to_thread(self.post, "flow-projects", confirmed="yes", **picked)
            self.assertEqual(status, 303, body)
            self.assertIn("2+projects+to+change", headers["location"])
            runs = [r for r in runlog.recent(50) if r.process == "flow-apply"]
            self.assertEqual(sorted((r.project, r.data.get("action")) for r in runs),
                             [(API, "flow.detach"), (TOOLS, "flow.attach")])
            for r in runs:
                await self.result(r.workflow)
            attach = next(p for p in self.prs() if p["headRefName"].startswith("factory/flows/attach/upgrade/"))
            self.assertEqual(sorted(self.changed(self.tools, attach["headRefName"])),
                             [".factory.toml", flow_file("upgrade")])
            # the same tick again, straight to the API: refused in open_words's words, no run
            loop = asyncio.get_running_loop()
            ctx = api.Ctx(self.settings, "cli",
                          lambda op: asyncio.run_coroutine_threadsafe(op(self.client), loop).result())
            runs_before = len(runlog.recent(50))
            with self.assertRaisesRegex(api.Refused, "PR #1 to detach it is still open"):
                await asyncio.to_thread(api.perform, api.ACTIONS["flow-projects"], ctx,
                                        {"flow_id": "upgrade", f"was.{WEB}": "yes", f"pick.{WEB}": "yes",
                                         f"was.{API}": "yes"})
            self.assertEqual(len(runlog.recent(50)), runs_before)  # no run started
            # nothing ticked differently: refused
            with self.assertRaisesRegex(api.Refused, "nothing to change"):
                await asyncio.to_thread(api.perform, api.ACTIONS["flow-projects"], ctx,
                                        {"flow_id": "upgrade", f"was.{WEB}": "yes", f"pick.{WEB}": "yes"}, True)
            # a changed setting on a project that keeps the flow: one configure, its PR only .factory.toml
            before = len([r for r in runlog.recent(50) if r.process == "flow-apply"])
            done = await asyncio.to_thread(api.perform, api.ACTIONS["flow-projects"], ctx,
                                           {"flow_id": "upgrade", f"was.{WEB}": "yes", f"pick.{WEB}": "yes",
                                            f"set.{WEB}.verify": "make check"})
            self.assertEqual(len(done), 1)
            self.assertEqual(done[0].plan.action, "flow.configure")
            await self.result(done[0].workflow_id)
            self.assertEqual(len([r for r in runlog.recent(50) if r.process == "flow-apply"]), before + 1)
            configure = next(p for p in self.prs() if p["headRefName"].startswith("factory/flows/configure/"))
            self.assertEqual(self.changed(self.web, configure["headRefName"]), [".factory.toml"])

    async def test_a_flow_that_calls_a_flow_runs_as_one_run(self):
        """Test 16a: the called steps run inside the caller's run, its decision waits and resumes there; rejected
        there ends the run; no other run starts."""
        async with self.worker:
            await self.current()
            wid = await ops.run_flow(self.client, self.settings, str(self.web), "caller")
            waiting = await self.result(wid)
            self.assertEqual(waiting["state"], "waiting", waiting)
            [run] = runlog.recent(10)
            self.assertEqual([s.step for s in runlog.get(run.id).steps], ["first", "go.x", "go.ok"])
            await ops.answer_flow(self.client, self.settings, run.id, "go.ok", "approved", ticked=True)
            for _ in range(100):
                if (got := runlog.get(run.id)) is not None and got.ended:
                    break
                await asyncio.sleep(0.2)
            self.assertEqual(runlog.get(run.id).result, "ok")
            wid = await ops.run_flow(self.client, self.settings, str(self.web), "caller")
            await self.result(wid)
            second = next(r for r in runlog.recent(10) if r.id != run.id)
            await ops.answer_flow(self.client, self.settings, second.id, "go.ok", "rejected")
            for _ in range(100):
                if (got := runlog.get(second.id)) is not None and got.ended:
                    break
                await asyncio.sleep(0.2)
            self.assertEqual(runlog.get(second.id).result, "rejected")
            self.assertEqual(len(runlog.recent(10)), 2)


if __name__ == "__main__":
    unittest.main()
