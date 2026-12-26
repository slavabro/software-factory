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
import time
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
from engine import attributes
from engine import actions, api, ops, schedules
from engine.cli import COMMANDS, cmd_table, parser
from engine.desk import flows_pages, pages, repos
from engine.desk.server import Desk
from engine.factory import flow as factory_flow
from engine.factory import display, flowlib, flowstats, flowsteps, install, runlog, sdlc, ui_fmt
from engine.readings import READERS, Reading
from engine.settings import NAMESPACE, EngineSettings
from engine.worker import make_worker
from tests.test_desk import Isolated, Served
from tests import worker_fixture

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


UPGRADE = ["plan", "upgrade", "file-tasks", "moved", "deprecations.run", "open-pr", "checks"]  # the shipped flow's plan


def text(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


class FlowsPageTest(Fixture, unittest.TestCase):
    def test_every_flow_by_department_with_the_projects_that_have_it(self):
        """Test 8: sections, filters, counts from the library's own sizes, an open attach PR, the New flow form."""
        open_pr = repos.PR(5, "Attach", "https://example.test/pr/5", "factory/flows/attach/efficiency/r1", False,
                           "2026-12-01T08:00:00Z")
        self.desk((open_pr,))
        view = ops.flows_view(self.settings)
        everywhere, library = len(sdlc.action_flows()), len(sdlc.starters())  # the library holds the action flows
        own_flows = 3  # web's mine, called and caller
        self.assertEqual(len(view.entries), library + own_flows)
        body = self.page("/flows?view=cards&group=department")
        unused = library - everywhere - 1  # upgrade is the one attached
        self.assertIn(f"{library + own_flows} flows · {unused} attached to no project", text(body))
        self.assertIn(f"By where they come from: {everywhere} in every project, {library - everywhere} more in the "
                      f"library, {own_flows} a project’s own.", text(body))
        names = dict(view.departments)
        for dept in {x.department for x in view.entries}:
            self.assertIn(f'id="department-{dept or "none"}"', body)
            if dept:
                self.assertIn(names[dept], body)
        self.assertIn('data-facet="department"', body)
        self.assertIn('data-facet="project"', body)
        self.assertIn(f'All<span class="note">{library + own_flows}</span></a>', body)
        self.assertIn("Attach Efficiency to web: applies once merged.", text(body))  # open, never done
        self.assertIn('action="/setup"', body)
        self.assertEqual(body.count('<option value="local/'), 2)  # one per readable project
        # a project's filter: the flows it has; the finding still counts the whole library
        web = self.page("/flows?view=cards&group=department&project=local/web")
        web_has = everywhere + 1 + own_flows  # the action flows, upgrade, its own three
        self.assertEqual(web.count('class="flow-card"'), web_has)
        self.assertIn("No flow matches.", self.page("/flows?view=cards&group=department&project=local/web&department=nobody"))
        self.assertIn('href="/flows?view=cards&amp;group=department">Show all</a>', self.page("/flows?view=cards&group=department&project=local/web&department=nobody"))
        # an own flow whose department the org lacks shows once, under No department
        commit(self.web, {flow_file("odd"): own("Odd", {"id": "a", "block": "repo:make"}, department="nowhere")})
        self.desk.readings.of("flows.catalogue").expire()  # kept: a merge made elsewhere shows once it is read again
        odd = self.page("/flows?view=cards&group=department")
        self.assertEqual(odd.count(">Odd<"), 1)
        self.assertLess(odd.index('id="department-none"'), odd.index(">Odd<"))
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
            body = self.page("/flows?view=cards&group=department")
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
        head = body.split('<dl class="facts">')[1].split("</dl>")[0]  # the header names them, by the one component
        self.assertIn('<dt>Projects</dt><dd><span class="projects">', head)
        self.assertIn('href="/flow?project=local%2Fweb&amp;process=upgrade">web</a>', head)
        self.assertIn('class="flow-key"', body)
        self.assertIn('class="flowchart"', body)
        self.assertNotIn("<details", body.split('class="picker"')[1].split("</form>")[0].split('class="picks"')[0])
        self.assertEqual(body.count('name="pick.'), 2)  # every readable project once
        self.assertIn("follows the library", body)
        self.assertIn("changed here", body)
        self.assertIn('href="/flow?project=local%2Fweb&amp;process=upgrade">Open steps</a>', body)
        self.assertIn("Needs setup", body)  # api has no [verify] commands
        self.assertIn('name="set.local/api.verify"', body)
        self.assertNotIn('name="set.local/web.verify"', body.split("<main")[1].split("<details")[0])  # set: folded behind Change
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
        self.assertEqual([x["id"] for x in ops.base_flow_view(self.settings, broken, entry).plan], UPGRADE)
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
            shown = self.page(f"/flows?view=cards&group=department&project=local/web&department={dept or 'none'}")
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
        body = self.page("/flows?view=cards&group=department&project=local/web")
        ours = [x for x in ops.flows_view(self.settings).entries if x.home == WEB]
        self.assertEqual(len(ours), 40)
        self.assertEqual(body.count('class="flowline"'), body.count('class="flow-card"'))
        self.assertIn("Calls Called", text(body))
        self.assertIn("Called by Caller", text(body))
        caller = next(x for x in ours if x.id == "caller")
        self.assertEqual(flows_pages.steps_words(replace(caller, shape=("script", "agent", "human", "flow"))),
                         "4 steps, 1 runs another flow")


def figures_of(by_flow: dict[tuple[str, str], factory_flow.Figures], unread: tuple[str, ...] = ()
               ) -> Reading[ops.FlowsFigures]:
    """A reading of the Flows page's figures, read just now."""
    return Reading(ops.FlowsFigures(datetime.now(timezone.utc) - timedelta(days=30), by_flow, unread), time.time())


def card_names(page: str) -> list[str]:
    return [html.unescape(n) for n in re.findall(r'<a class="flow-card-title" href="[^"]*">([^<]*)</a>', page)]


def row_names(page: str) -> list[str]:
    return [html.unescape(n) for n in
            re.findall(r'<td class="title"><a href="[^"]*" title="[^"]*">([^<]*)</a>', page)]


def names_in(page: str) -> list[str]:
    return card_names(page) + row_names(page)


def section(page: str, anchor: str) -> str:
    """One group, from its anchor to the next group."""
    return page.split(f'id="{anchor}" ')[1].split("data-group")[1]


def items(page: str) -> dict[str, tuple[str, str]]:
    """Each flow shown, by name: the words its row or card is also found by, and its HTML."""
    out = {}
    for attrs, body in re.findall(r"<(?:tr|li)\b([^>]*\bdata-row\b[^>]*)>(.*?)</(?:tr|li)>", page, re.S):
        hidden = re.search(r'data-search="([^"]*)"', attrs)
        [name] = names_in(body)
        out[name] = (html.unescape(hidden[1]) if hidden else "", body)
    return out


def cells(page: str, name: str) -> dict[str, str]:
    """A row's values as read, by its columns' names."""
    return {label: text(value) for label, value in
            re.findall(r'<td[^>]* data-label="([^"]+)">(.*?)</td>', items(page)[name][1], re.S)}


FIGURES = ("Runs", "Tokens", "Cost", "Tokens/run", "Cost/run")
SEEN = factory_flow.Figures(runs=2, tokens=3000, plan=0.16, billed=0.04, counted=1)  # $0.20, $0.10 a run, 1,500 a run
TIMES = ("Median time", "Finished", "Sent back")  # the timing columns (flowstats.METRICS of the whole flow)


def timed(walls: tuple[float, ...], ended: int, answers: dict[str, int]) -> factory_flow.Figures:
    """Figures whose timing is given: each finished run's start to finish, how many runs ended, a person's answers."""
    approve = flowstats.StepTimes(runs=sum(answers.values()), attempts=sum(answers.values()), answers=answers)
    times = flowstats.FlowTimes(ended, ended, len(walls), tuple(flowstats.Span(w, f"r{i}") for i, w in enumerate(walls)),
                                {"approve": approve}, {"approve": "human"})
    return factory_flow.Figures(runs=ended, counted=1, times=times)


# 15000 s over 10 finished runs of 23 that ended, 13 of 35 answers sent back
WORKED = timed((15000.0,) * 10, 23, {"approved": 20, "changes": 13, "rejected": 2})


class FlowsFiguresPageTest(Fixture, unittest.TestCase):
    """The Flows page's views, groupings, sort and figures (#380): `flows_page` given a built reading (unit), and the
    served Desk with a usage store and run log seeded (integration)."""

    def setUp(self) -> None:  # type: ignore[override]
        super().setUp()
        self.view = ops.flows_view(self.settings)

    def page_of(self, args: dict[str, str], figures: Reading[ops.FlowsFigures] | None, *, plain: bool = False) -> str:
        """The page for `args`; unless `plain`, as the cards by department, which most of these tests read (#744: the
        page itself opens as the table in one list)."""
        args = args if plain else {"view": "cards", "group": "department", **args}
        return flows_pages.flows_page(self.settings, self.view, {}, args, "", figures)

    def entry(self, flow_id: str) -> flowlib.Entry:
        return next(x for x in self.view.entries if x.id == flow_id)

    def with_entries(self, *changed: flowlib.Entry) -> None:
        """The view with these entries in place of the ones with their ids."""
        new = {x.id: x for x in changed}
        self.view = replace(self.view, entries=tuple(new.get(x.id, x) for x in self.view.entries))

    def test_the_default_is_the_table_in_one_list(self):
        """#744: no view or group in the address is the table, not grouped; the others are one choice away."""
        read = figures_of({})
        body = self.page_of({}, read, plain=True)
        self.assertEqual(body.count("<table"), 1)
        self.assertNotIn('class="flow-card"', body)
        self.assertNotIn('class="band', body)
        self.assertEqual(len(row_names(body)), len(self.view.entries))
        self.assertEqual(body, self.page_of({"view": "table", "group": "none"}, read, plain=True))
        for args in ({"view": "cards"}, {"group": "department"}, {"group": "starts"}, {"group": "from"}):
            self.assertNotEqual(self.page_of(args, read, plain=True), body, args)
        self.assertIn('class="flow-card"', self.page_of({"view": "cards"}, read, plain=True))
        self.assertIn('id="department-engineering"', self.page_of({"group": "department"}, read, plain=True))

    def test_cards_by_department_with_the_figures_and_the_window(self):
        """Test 5."""
        body = self.page_of({}, figures_of({(WEB, "mine"): SEEN}))
        self.assertIn('class="flow-card"', body)
        self.assertNotIn("<table", body)
        for dept in {x.department for x in self.view.entries}:
            self.assertIn(f'id="department-{dept or "none"}"', body)
        self.assertIn("2 runs · $0.20 · $0.10 a run · $0.04 billed", text(body))
        self.assertIn("Spend at list rates so far, read just now", text(body))

    def test_the_toggle_draws_a_table_or_the_cards(self):
        """Test 6."""
        read = figures_of({})
        table = self.page_of({"view": "table"}, read, plain=True)
        self.assertEqual(table.count("<table"), 1)  # one table, whatever the groups
        self.assertNotIn('class="flow-card"', table)
        self.assertIn('<a href="/flows" aria-current="true">Table</a>', table)
        cards = self.page_of({"view": "cards"}, read, plain=True)
        self.assertIn('<a href="/flows?view=cards" aria-current="true">Cards</a>', cards)
        for page in (table, cards):
            self.assertIn('data-filter="[data-row]" data-list-search', page)
            self.assertEqual(len(items(page)), len(self.view.entries))  # what the search reads: every flow, in both
        self.assertEqual(self.page_of({"view": "sideways"}, read, plain=True), table)  # an unknown view is the default

    def test_both_views_list_the_same_flows_under_the_same_filters(self):
        """Test 7."""
        read = figures_of({})
        for args in ({}, {"department": "engineering"}, {"project": WEB}, {"project": WEB, "department": "none"}):
            cards = sorted(card_names(self.page_of(args, read)))
            rows = sorted(row_names(self.page_of({**args, "view": "table"}, read)))
            self.assertTrue(cards, args)
            self.assertEqual(cards, rows, args)

    def test_each_grouping_holds_every_flow_once(self):
        """Test 8; #398 test 20: a flow that names no trigger is started by hand, in its group and in its words."""
        self.with_entries(replace(self.entry("called"), triggers=()))
        read = figures_of({})
        every = len(self.view.entries)
        starts = self.page_of({"group": "starts"}, read)
        self.assertEqual(len(card_names(starts)), every)
        self.assertIn("Called", card_names(section(starts, "starts-manual")))
        self.assertIn("Starts by hand", text(items(starts)["Called"][1]))
        self.assertNotIn("Only started by another flow", starts)
        self.assertIn("Mine", card_names(section(starts, "starts-manual")))
        self.assertIn("Upgrade", card_names(section(starts, "starts-schedule")))  # its first kind: before by hand
        self.assertLess(starts.index('id="starts-schedule"'), starts.index('id="starts-manual"'))
        who = self.page_of({"group": "from", "view": "table"}, read)
        self.assertEqual(len(row_names(who)), every)
        self.assertEqual(sorted(row_names(section(who, "from-own-local/web"))), ["Called", "Caller", "Mine"])
        self.assertIn("Upgrade", row_names(section(who, "from-some")))
        self.assertIn("Every project", who)
        self.assertIn("Library: no project", who)
        self.assertEqual(self.page_of({"group": "kind"}, read, plain=True), self.page_of({}, read, plain=True))  # unknown: the default

    def test_the_figures_as_a_card_and_a_row_show_them(self):
        """Test 9: $0.16 + $0.04 = $0.20 over 2 runs, $0.10 a run; 3,000 tokens, 1,500 a run."""
        self.assertEqual(flows_pages.figures_words(SEEN, 30), "2 runs · $0.20 · $0.10 a run · $0.04 billed")
        page = self.page_of({"view": "table"}, figures_of({("", "upgrade"): SEEN}))
        shown = cells(page, "Upgrade")
        self.assertEqual({k: shown[k] for k in (*FIGURES, "Billed")},
                         {"Runs": "2", "Tokens": "3K", "Cost": "$0.20", "Tokens/run": "1.5K", "Cost/run": "$0.10",
                          "Billed": "$0.04"})
        self.assertEqual(cells(page, "Mine")["Billed"], "—")
        plan = self.page_of({"view": "table"}, figures_of({("", "upgrade"): replace(SEEN, billed=0.0)}))
        self.assertNotIn("Billed", cells(plan, "Upgrade"))  # nothing billed on the page: no column

    def test_a_flow_that_decides_at_its_trigger_says_what_its_reads_found_as_a_card_and_a_row(self):
        """#593's reads at the trigger, on the list too (CLAUDE.md rule 12); a flow that reads none says nothing."""
        got = ops.TriggerReads(looked=5, started=1, idle=4, last_at="2026-12-01T00:00:00+00:00", last_said="idle")
        read = Reading(ops.FlowsFigures(datetime.now(timezone.utc) - timedelta(days=30), {("", "upgrade"): SEEN}, (),
                                        reads={("", "upgrade"): got}), time.time())
        said = "decides at its trigger: looked 5 times, 1 started a run, 4 found nothing to do"
        self.assertIn(said.capitalize(), text(self.page_of({}, read)))
        table = self.page_of({"view": "table"}, read)
        self.assertIn(said, items(table)["Upgrade"][1])
        self.assertNotIn("decides at its trigger", items(table)["Mine"][1])

    def test_a_flow_with_no_runs_says_so_never_a_zero(self):
        """Test 10."""
        none = factory_flow.Figures(counted=1)
        self.assertEqual(flows_pages.figures_words(none, 30), "No runs in the last 30 days")
        table = self.page_of({"view": "table"}, figures_of({(WEB, "mine"): none}))
        shown = cells(table, "Mine")
        self.assertEqual([shown[k] for k in FIGURES], ["0", "—", "—", "—", "—"])
        self.assertIn('<span title="No run so far">0</span>', items(table)["Mine"][1])
        self.assertNotIn("$0", table)
        self.assertNotIn("$0", self.page_of({}, figures_of({(WEB, "mine"): none})))

    def test_list_columns_sorts_cards(self):
        """#450 test 17: 15000 s → "4 h 10 min", 10 of 23 → "43%", 13 of 35 → "37%"; "—" (not a link) with no run;
        largest first with no figure last; the card's line, a figure with no value left off, none for a flow with none."""
        read = figures_of({("", "upgrade"): WORKED, (WEB, "mine"): factory_flow.Figures(counted=1)})
        table = self.page_of({"view": "table"}, read)
        self.assertEqual({k: cells(table, "Upgrade")[k] for k in TIMES},
                         {"Median time": "4 h 10 min", "Finished": "43%", "Sent back": "37%"})
        for key in ("wall", "finish", "sent-back"):  # a list row's runs: every project the row sums
            self.assertIn(html.escape(f"/runs?home=&process=upgrade&figure={key}"), items(table)["Upgrade"][1])
        self.assertEqual([cells(table, "Mine")[k] for k in TIMES], ["—"] * 3)
        self.assertNotIn("/runs?", items(table)["Mine"][1])
        head = table.split("<thead>")[1].split("</thead>")[0]
        for label in TIMES:
            self.assertRegex(head, rf'<a href="/flows[^"]*">{re.escape(label)}( ↓)?</a>')
        here = Reading(ops.FlowsFigures(datetime.now(timezone.utc) - timedelta(days=30), {}, (),
                                        {(WEB, WEB, "mine"): WORKED}), time.time())
        mine = self.page_of({"view": "table", "project": WEB}, here)  # a project's own place: its own runs
        self.assertIn(html.escape("/runs?" + urlencode({"project": WEB, "process": "mine", "figure": "wall"})),
                      items(mine)["Mine"][1])
        sorted_ = figures_of({(WEB, "caller"): timed((3600.0,), 1, {}), (WEB, "mine"): timed((15000.0,), 1, {}),
                              (WEB, "called"): factory_flow.Figures(counted=1)})
        for view in ("table", "cards"):
            page = self.page_of({"group": "from", "sort": "wall", "view": view}, sorted_)
            self.assertEqual(names_in(section(page, "from-own-local/web")), ["Mine", "Caller", "Called"])
        cards = self.page_of({}, figures_of({("", "upgrade"): WORKED, (WEB, "mine"): timed((60.0,) * 4, 4, {}),
                                             (WEB, "caller"): factory_flow.Figures(counted=1)}))
        self.assertIn("4 h 10 min median time · 43% finished · 37% sent back", text(items(cards)["Upgrade"][1]))
        self.assertIn(html.escape("/runs?home=&process=upgrade&figure=wall"), items(cards)["Upgrade"][1])
        mine_card = text(items(cards)["Mine"][1])
        self.assertIn("1 min median time · 100% finished", mine_card)
        self.assertNotIn("sent back", mine_card)  # no answer: left off
        self.assertNotIn("median time", text(items(cards)["Caller"][1]))  # none of the three: no line

    def test_list_few_runs_shows_count(self):
        """#450 test 18: a median of two runs carries "2 runs"; a sent-back share of two answers carries "2 answers"."""
        few = timed((14000.0, 16000.0), 2, {"approved": 1, "changes": 1})
        shown = cells(self.page_of({"view": "table"}, figures_of({("", "upgrade"): few})), "Upgrade")
        self.assertEqual({k: shown[k] for k in TIMES},
                         {"Median time": "4 h 10 min 2 runs", "Finished": "100% 2 runs", "Sent back": "50% 2 answers"})

    def test_zero_and_nothing_read_apart(self):
        """#398 test 23: 29 runs of a flow that runs no agent spend 0 tokens, and the cell says why."""
        script, agent, idle = (replace(self.entry("mine"), shape=("script", "script")),
                               replace(self.entry("caller"), shape=("script", "agent")), self.entry("called"))
        self.with_entries(*(replace(x, triggers=({"manual": True},)) for x in self.view.entries))
        self.with_entries(script, agent)
        ran = factory_flow.Figures(runs=29, counted=1)
        page = self.page_of({"view": "table"}, figures_of({(WEB, "mine"): ran, (WEB, "caller"): ran,
                                                           (WEB, "called"): factory_flow.Figures(counted=1)}))
        self.assertEqual([cells(page, script.name)[k] for k in FIGURES], ["29", "no agent", "$0", "no agent", "$0"])
        self.assertEqual([cells(page, agent.name)[k] for k in FIGURES], ["29", "0", "$0", "0", "$0"])
        self.assertEqual([cells(page, idle.name)[k] for k in FIGURES], ["0", "—", "—", "—", "—"])
        self.assertNotIn(">None<", page)
        self.assertNotIn(">Starts</th>", page)  # one value in every group: each group's line says it, no column
        groups = re.findall(r'<tr class="band">(.*?)</tr>', page)
        self.assertTrue(groups)
        for group in groups:
            self.assertIn("by hand", text(group))

    def test_before_the_first_read_and_when_it_fails_every_flow_is_listed_in_words(self):
        """Test 11."""
        every = len(self.view.entries)
        for figures in (None, Reading()):
            cards = self.page_of({}, figures)
            self.assertEqual(len(card_names(cards)), every)
            self.assertIn("Spend at list rates so far is being read", text(cards))
            self.assertEqual(text(cards).count("Spend is being read"), every)  # once a card
            table = self.page_of({"view": "table"}, figures)
            self.assertEqual(len(row_names(table)), every)
            for name in row_names(table):
                self.assertEqual([cells(table, name)[k] for k in FIGURES], ["—"] * 5, name)
            self.assertNotIn("$0", table)

    def test_a_failed_read_says_so_everywhere(self):
        """#398 test 18."""
        failed = Reading(error="the usage store is <locked>", tried_at=time.time())
        cards, table = self.page_of({}, failed), self.page_of({"view": "table"}, failed)
        for page in (cards, table):
            self.assertIn("Spend at list rates so far could not be read : the usage store is <locked>", text(page))
            self.assertNotIn("being read", text(page))
            self.assertEqual(len(items(page)), len(self.view.entries))
        for name, (_, body) in items(cards).items():
            self.assertIn("Spend could not be read", text(body), name)
        for name in row_names(table):
            self.assertEqual([cells(table, name)[k] for k in FIGURES], ["—"] * 5, name)

    def test_the_finding_is_one_line_and_the_method_folded(self):
        """#398 test 19: 6 flows by hand: 2 every project has, 3 of the library (2 of them attached to none), 1 own."""
        use, some = (flowlib.Use(WEB, flowlib.AS_IS),), self.entry("upgrade")
        six = [replace(some, id="e1", name="E1", everywhere=True, uses=use),
               replace(some, id="e2", name="E2", everywhere=True, uses=use), replace(some, id="l1", name="L1", uses=use),
               replace(some, id="l2", name="L2", uses=()), replace(some, id="l3", name="L3", uses=()),
               replace(some, id="o1", name="O1", home=WEB, uses=use)]
        self.view = replace(self.view, entries=tuple(six))
        body = self.page_of({}, figures_of({}))
        self.assertIn("<p>6 flows · 2 attached to no project</p>", body)
        self.assertEqual(card_names(self.page_of({"project": "none"}, figures_of({}))), ["L2", "L3"])
        method = re.search(r'<details class="menu about" name="toolbar">(.*?)</details>', body, re.S)
        assert method is not None
        said = "By where they come from: 2 in every project, 3 more in the library, 1 a project’s own."
        self.assertIn(said, text(method[1]))
        self.assertIn("Cost is at API list rates", text(method[1]))
        self.assertNotIn("list rates: plan usage", text(body.replace(method[0], "")))
        self.assertNotIn('class="lede"', body)
        self.view = replace(self.view, entries=tuple(x for x in six if x.uses))
        self.assertIn("<p>4 flows, each attached to a project</p>", self.page_of({}, figures_of({})))
        self.view = replace(self.view, entries=())
        empty = self.page_of({}, figures_of({}))
        self.assertIn("<p>No flows yet.</p>", empty)
        for gone in ('class="toolbar"', "data-live", "<details", "No flow matches"):
            self.assertNotIn(gone, empty)

    def test_the_list_and_its_age_are_live(self):
        """#398 test 16: both regions asked for again when a first read ends; the toolbar in neither."""
        reader = READERS["flows.figures"]
        for figures, every in ((Reading(reader=reader), 0), (replace(figures_of({}), reader=reader), int(reader.fresh))):
            for view in ("cards", "table"):
                page = self.page_of({"view": view}, figures)
                age, bar, flows = (page.index(x) for x in ('<div class="live" id="live-flows-as-of"', '<div class="toolbar">',
                                                           '<div class="live" id="live-flows-list"'))
                self.assertEqual(page.count(f'data-live data-every="{every}"'), 2)
                self.assertLess(page.index("</div>", age), bar)  # its region is closed before the toolbar
                self.assertLess(bar, flows)
                self.assertEqual(len(items(page[flows:])), len(self.view.entries))

    def test_a_row_holds_what_the_search_reads(self):
        """#398 test 15."""
        read = figures_of({})
        table = items(self.page_of({"view": "table"}, read))
        self.assertIn("api (changed here) · web", text(table["Upgrade"][1]))  # two are named; the search knows each
        self.assertLessEqual({"web", "api"}, set(table["Upgrade"][0].split("\n")))
        self.assertIn("Called", table["Caller"][0].split("\n"))
        self.assertIn("Caller", table["Called"][0].split("\n"))
        self.assertLessEqual({"web", "api"}, set(items(self.page_of({}, read))["Upgrade"][0].split("\n")))
        department = dict(self.view.departments)["engineering"]
        theirs = {x.name for x in self.view.entries if x.department == "engineering"}
        self.assertTrue(theirs)
        for group in ("department", "starts", "from", "none"):
            for view in ("cards", "table"):
                found = items(self.page_of({"group": group, "view": view}, read))
                by_word = {n for n, (hidden, body) in found.items() if department.lower() in f"{hidden} {text(body)}".lower()}
                self.assertEqual(by_word, theirs, (group, view))
                said = {n for n, (hidden, _) in found.items() if department in hidden.split("\n")}
                # a card shows its department unless its group does; a table's rows always carry the list's own words
                self.assertEqual(said, theirs if group == "department" or view == "table" else set(), (group, view))

    def test_enter_finds_what_typing_does(self):
        """`?q=` (the server's search) finds a flow by every word its card or its row shows."""
        read = figures_of({("", "upgrade"): replace(SEEN, tokens=3000)})
        for view in ("cards", "table"):
            for name, (_, body) in items(self.page_of({"view": view}, read)).items():
                for word in set(re.findall(r"[^\s()·,:]+", text(body))) - {"→", "—", "○"}:
                    found = names_in(self.page_of({"view": view, "q": word}, read))
                    self.assertIn(name, found, (view, word))
        self.assertEqual(names_in(self.page_of({"q": "nothing-says-this"}, read)), [])
        self.assertIn("Show all", self.page_of({"q": "nothing-says-this"}, read))

    def test_a_projects_tab_counts_only_that_project(self):
        """Its flows, its spend and its New flow form; the whole factory's stay on the Flows page."""
        entry = self.entry("upgrade")
        self.assertEqual(sorted(u.project for u in entry.uses), sorted(self.view.projects))  # two projects have it
        api = next(p for p in self.view.projects if p != WEB)
        ours, theirs = factory_flow.Figures(2, 3000, 0.2, 0.0, 1), factory_flow.Figures(5, 9000, 7.0, 0.0, 1)
        read = figures_of({("", "upgrade"): ours + theirs})
        assert read.value is not None
        read = replace(read, value=replace(read.value, by_project={(WEB, "", "upgrade"): ours, (api, "", "upgrade"): theirs}))
        self.assertIn("$7.20", self.page_of({"view": "table"}, read))
        for project, cost, runs in ((WEB, "$0.20", "2"), (api, "$7.00", "5")):
            page = self.page_of({"view": "table", "project": project}, read)
            self.assertEqual((cells(page, "Upgrade")["Cost"], cells(page, "Upgrade")["Runs"]), (cost, runs))
            here = sum(any(u.project == project for u in x.uses) for x in self.view.entries)
            name = project.rsplit("/", 1)[-1]
            self.assertIn(f"<p>{here} flow{'s' if here != 1 else ''} on {name}</p>", page)
            self.assertIn(f"Spend on {name} at list rates so far", text(page))
            form = flows_pages.flows_page(self.settings, self.view, {}, {"project": project}, "tok", read)
            self.assertEqual(re.findall(r'<option value="([^"]*)" selected>', form), [project])
        whole = flows_pages.flows_page(self.settings, self.view, {}, {}, "tok", read)
        self.assertIn(f"<p>{len(self.view.entries)} flows", whole)

    def test_the_sort_orders_each_group_in_both_views(self):
        """Test 15: by cost, largest first; no runs and not counted last, by name."""
        read = figures_of({(WEB, "caller"): factory_flow.Figures(1, 10, 3.0, 0.0, 1),
                           (WEB, "mine"): factory_flow.Figures(4, 10, 1.0, 0.0, 1),
                           (WEB, "called"): factory_flow.Figures(counted=1)})
        own = "from-own-local/web"

        def order(sort: str, figures: Reading[ops.FlowsFigures]) -> list[str]:
            cards = card_names(section(self.page_of({"group": "from", "sort": sort}, figures), own))
            rows = row_names(section(self.page_of({"group": "from", "sort": sort, "view": "table"}, figures), own))
            self.assertEqual(cards, rows)
            return rows

        self.assertEqual(order("cost", read), ["Caller", "Mine", "Called"])
        self.assertEqual(order("runs", read), ["Mine", "Caller", "Called"])
        self.assertEqual(order("name", read), ["Called", "Caller", "Mine"])
        # #398 test 22: a flow not counted and one not read come last, by name
        unknown = figures_of({(WEB, "caller"): factory_flow.Figures(missing=(WEB,)),
                              (WEB, "mine"): factory_flow.Figures(4, 10, 1.0, 0.0, 1)})
        self.assertEqual(order("cost", unknown), ["Mine", "Called", "Caller"])
        # 4,000 tokens over 4 runs at $8 (1,000 and $2 a run) against 2,000 over 1 at $1
        rates = figures_of({(WEB, "caller"): factory_flow.Figures(4, 4000, 8.0, 0.0, 1),
                            (WEB, "mine"): factory_flow.Figures(1, 2000, 1.0, 0.0, 1)})
        for sort in ("runs", "tokens", "cost", "avg"):
            self.assertEqual(order(sort, rates), ["Caller", "Mine", "Called"], sort)
        self.assertEqual(order("avg_tokens", rates), ["Mine", "Caller", "Called"])
        table = self.page_of({"group": "from", "sort": "cost", "view": "table"}, figures_of({(WEB, "mine"): SEEN}),
                             plain=True)
        self.assertIn('aria-sort="descending" title="At API list rates">'
                      '<a href="/flows?group=from&amp;sort=cost">Cost ↓</a>', table)
        head = table.split("<thead>")[1].split("</thead>")[0]
        for label in ("Flow", *FIGURES):
            self.assertRegex(head, rf'<a href="/flows[^"]*">{re.escape(label)}( ↓)?</a>')
        self.assertIn(">Billed</th>", head)
        self.assertIn('aria-sort="ascending"', self.page_of({"view": "table"}, read))

    def test_one_list_sorts_every_flow_together(self):
        """#398 test 22a: the costliest and the third are one department's, the second another's."""
        named = dict(self.view.departments)
        ours = [x for x in self.view.entries if x.department == "engineering"][:2]
        other = next(x for x in self.view.entries if x.department != "engineering")
        costly = [ours[0], other, ours[1]]
        read = figures_of({(x.home, x.id): factory_flow.Figures(1, 10, cost, 0.0, 1)
                           for x, cost in zip(costly, (9.0, 5.0, 2.0))})
        rest = sorted((x.name for x in self.view.entries if x not in costly), key=str.lower)
        for view in ("table", "cards"):
            page = self.page_of({"view": view, "group": "none", "sort": "cost"}, read)
            self.assertEqual(names_in(page), [x.name for x in costly] + rest)
            self.assertNotIn("data-group", page)
            for group in ("none", "starts", "from"):
                page = self.page_of({"view": view, "group": group}, read)
                for x in self.view.entries:
                    department = named.get(x.department, "No department")
                    if view == "table":
                        self.assertEqual(cells(page, x.name)["Department"], department)
                    else:
                        self.assertIn(f'<div class="flow-card-line">{html.escape(department)} · ', items(page)[x.name][1])
            default = self.page_of({"view": view}, read)
            self.assertIn('id="department-engineering"', default)
            for x in self.view.entries:  # its band says it
                self.assertNotIn('data-label="Department"', items(default)[x.name][1])
                self.assertNotIn(f'line">{html.escape(named.get(x.department, "No department"))} · ', items(default)[x.name][1])

    def test_a_cell_names_its_projects_shortly(self):
        """#398 test 23a."""
        upgrade = self.entry("upgrade")

        def shown(n: int, how: str = flowlib.AS_IS) -> str:
            uses = tuple(flowlib.Use(f"local/{p}", how if p == "a" else flowlib.AS_IS) for p in "abcde"[:n])
            return text(flows_pages.flow_projects(replace(upgrade, uses=uses), 5, "row"))

        self.assertEqual([shown(n) for n in (0, 1, 2)], ["No project", "a", "a · b"])
        self.assertIn("5 of 5", shown(5).replace("All 5 projects", "5 of 5"))
        glance = display.glance()  # by name up to a glance (the one display setting), a count past it
        self.assertEqual(shown(glance), " · ".join("abcde"[:glance]))
        self.assertRegex(shown(glance + 1), rf"^(All {glance + 1}|{glance + 1} of 5) projects for Upgrade")
        self.assertEqual(shown(2, flowlib.CHANGED), "a (changed here) · b")
        for missing, said in (("ab", "a, b not counted"), ("abc", "3 projects not counted")):
            cell = flows_pages.name_cell(upgrade, replace(SEEN, missing=tuple(f"local/{p}" for p in missing)))
            self.assertEqual(text(cell), f"Upgrade {said}")
            self.assertIn(f'class="tag" title="{", ".join(missing)}"', cell)
        self.assertNotIn("tag", flows_pages.name_cell(upgrade, SEEN))

    def test_on_a_phone_every_figure_is_labelled_and_the_name_is_the_title(self):
        """Test 14."""
        table = self.page_of({"view": "table", "group": "none"}, figures_of({(WEB, "mine"): SEEN}))
        for name, (_, body) in items(table).items():
            tds = re.findall(r"<td([^>]*)>", body)
            self.assertNotIn("data-label", tds[0], name)  # the flow's name: the row's title
            self.assertTrue(all("data-label=" in attrs for attrs in tds[1:]), name)
            self.assertLessEqual({*FIGURES, "Billed"}, set(cells(table, name)))

    def test_a_project_not_counted_is_named_and_its_flows_say_so(self):
        """Test 16: an unopenable project in `unread`; a flow only it has is "Not counted"; a flow it shares names it;
        a flow that can't be planned in one project is missing there."""
        gone = "local/gone"
        upgrade = next(x for x in self.view.entries if x.id == "upgrade")
        lonely = replace(next(x for x in self.view.entries if x.id == "efficiency"), uses=(flowlib.Use(gone, flowlib.AS_IS),))
        shared = replace(upgrade, uses=(*upgrade.uses, flowlib.Use(gone, flowlib.AS_IS)))
        view = replace(self.view, roots={**self.view.roots, gone: str(self.base / "gone")},
                       entries=tuple(lonely if x.id == "efficiency" else shared if x is upgrade else x
                                     for x in self.view.entries))
        got = ops.flows_figures(self.settings, view)
        self.assertEqual(len(got.unread), 1)
        self.assertTrue(got.unread[0].startswith("gone: "), got.unread)
        self.assertTrue(got.by_flow[("", "efficiency")].uncounted)
        self.assertEqual((got.by_flow[("", "upgrade")].counted, got.by_flow[("", "upgrade")].missing), (2, (gone,)))
        real = factory_flow.project_spend

        def unplannable(project, pid, *a, **kw):
            if project.cfg.project == API and pid == "upgrade":
                raise factory_flow.FlowError("upgrade: its block is gone")
            return real(project, pid, *a, **kw)

        with mock.patch.object(factory_flow, "project_spend", side_effect=unplannable):
            planned = ops.flows_figures(self.settings, self.view)
        self.assertEqual((planned.by_flow[("", "upgrade")].counted, planned.by_flow[("", "upgrade")].missing),
                         (1, (API,)))
        self.view = view
        body = text(self.page_of({}, Reading(got, time.time())))
        self.assertIn(f"Spend not counted for {got.unread[0]}", body)
        self.assertIn("Not counted", body)
        self.assertIn("No runs so far (gone not counted)", body)
        table = self.page_of({"view": "table"}, Reading(got, time.time()))
        self.assertEqual([cells(table, lonely.name)[k] for k in FIGURES], ["—"] * 5)
        self.assertEqual([cells(table, shared.name)[k] for k in FIGURES], ["0", "—", "—", "—", "—"])
        for name in (lonely.name, shared.name):
            self.assertIn('<span class="tag" title="gone">gone not counted</span>', items(table)[name][1])


def jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def typed(ts: str, cwd: Path, command: str, sid: str) -> dict[str, Any]:
    """A person types a slash command: it sets the stage of the turns after it."""
    return {"type": "user", "sessionId": sid, "cwd": str(cwd), "timestamp": ts, "message": {
        "role": "user", "content": f"<command-name>/{command}</command-name><command-args></command-args>"}}


def turn(mid: str, ts: str, cwd: Path, sid: str, inp: int) -> dict[str, Any]:
    return {"type": "assistant", "sessionId": sid, "cwd": str(cwd), "gitBranch": "main", "timestamp": ts,
            "isSidechain": False, "uuid": f"u-{mid}", "message": {
                "id": mid, "model": "claude-opus-5-5", "role": "assistant", "content": [{"type": "text", "text": "ok"}],
                "usage": {"input_tokens": inp, "output_tokens": 0, "cache_creation_input_tokens": 0,
                          "cache_read_input_tokens": 0}}}


class FlowsFiguresServedTest(Fixture, unittest.TestCase):
    """The figures through the served Desk: the usage store and the run log seeded inside the window (real clock)."""

    def setUp(self) -> None:  # type: ignore[override]
        super().setUp()
        from sfactory import costconfig, usage
        self.transcripts = self.base / "transcripts"
        for target, name, value in ((usage, "PROJECTS", self.transcripts), (usage, "DB", self.base / "usage.db"),
                                    (costconfig, "USER_CONFIG", self.base / "user.toml")):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_flows_figures_are_its_flow_pages_totals_summed(self):
        """Test 12: upgrade in web and api, one $4 turn each (1M input tokens of Opus at $4 a million), one run in web;
        twin (web's own, the same upgrade skill) counts web's turn too."""
        commit(self.web, {flow_file("twin"): own("Twin", {"id": "u", "block": "factory:upgrade"})})
        day = (datetime.now(timezone.utc) - timedelta(days=2)).replace(microsecond=0)
        at = lambda minute: (day + timedelta(minutes=minute)).isoformat().replace("+00:00", "Z")  # noqa: E731
        for repo, sid in ((self.web, "w1"), (self.api, "a1")):
            jsonl(self.transcripts / sid / f"{sid}.jsonl",
                  [typed(at(0), repo, "factory:upgrade", sid), turn(f"t-{sid}", at(1), repo, sid, 1_000_000)])
        run = runlog.start(WEB, str(self.web), "upgrade", session="w-run")
        runlog.finish(run.id, "ok")
        self.desk()
        body = self.page("/flows?view=cards&group=department")
        got = self.desk.readings.of("flows.figures").peek(None).value  # type: ignore[attr-defined]
        since = got.since
        totals = []
        for root in (self.web, self.api):
            with factory_flow.at_ref(root, "origin/main") as project:
                totals.append(factory_flow.project_spend(project, "upgrade", since)["total"])
        upgrade = got.by_flow[("", "upgrade")]
        self.assertEqual((upgrade.runs, upgrade.tokens, upgrade.counted), (1, sum(t["tokens"] for t in totals), 2))
        self.assertAlmostEqual(upgrade.cost, sum(t["cost"]["plan"] + t["cost"]["billed"] for t in totals), places=6)
        self.assertAlmostEqual(upgrade.cost, 8.0, places=6)
        twin = got.by_flow[(WEB, "twin")]
        self.assertEqual((twin.runs, twin.tokens), (0, 1_000_000))  # the shared turn counts in each
        self.assertIn("1 run · $8.00 · $8.00 a run", text(body))
        self.assertIn("A turn two flows share counts in each.", text(body))
        self.assertNotIn("<tfoot>", self.page("/flows?view=table"))  # no sum over flows

    def test_the_reads_at_the_trigger_are_counted_in_each_project_and_summed(self):
        """A flow that decides at its trigger (sdlc.trigger_read) in web and api: the figures name it, and its reads,
        counted by the engine after them (`flows_with_reads`), are in each and summed."""
        got = ops.TriggerReads(looked=2, started=1, idle=1, last_at="2026-12-01T00:00:00+00:00", last_said="idle")

        async def fake_reads(client: Any, project: str, pid: str, days: int | None) -> ops.TriggerReads:
            return got
        with mock.patch.object(ops.factory_sdlc, "trigger_read", lambda project, pid: {"id": "look"}
                               if pid == "upgrade" else None), \
                mock.patch.object(ops, "trigger_reads_figure", fake_reads):
            plain = ops.flows_figures(self.settings, ops.flows_view(self.settings))
            figures = asyncio.run(ops.flows_with_reads(None, plain))  # type: ignore[arg-type]  # the count is faked
        self.assertEqual((plain.reads, set(plain.deciding)), ({}, {(WEB, "", "upgrade"), (API, "", "upgrade")}))
        self.assertEqual(set(figures.reads), {("", "upgrade")})
        self.assertEqual(figures.reads["", "upgrade"].looked, 4)
        self.assertEqual(figures.reads_by_project[WEB, "", "upgrade"], got)

    def seed(self, now: datetime) -> None:
        """upgrade in web and api, two days before `now`: one turn of 1M Opus input tokens each, at $4 a million; one
        run, in web."""
        at = lambda minute: (now - timedelta(days=2) + timedelta(minutes=minute)).isoformat().replace("+00:00", "Z")  # noqa: E731
        for repo, sid in ((self.web, "w1"), (self.api, "a1")):
            jsonl(self.transcripts / sid / f"{sid}.jsonl",
                  [typed(at(0), repo, "factory:upgrade", sid), turn(f"t-{sid}", at(1), repo, sid, 1_000_000)])
        runlog.finish(runlog.start(WEB, str(self.web), "upgrade", session="w-run").id, "ok")

    def test_the_cli_waits_for_the_figures(self):
        """#398 test 11: 2 turns x 1M tokens x $4 a million = $8.00."""
        self.seed(datetime.now(timezone.utc).replace(microsecond=0))

        def got(path: str) -> Any:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = asyncio.run(cmd_table(None, self.settings, parser().parse_args(["get", path])))  # type: ignore[arg-type]
            self.assertEqual(code, 0, out.getvalue())
            return json.loads(out.getvalue())["data"]

        flows = got("/flows")
        upgrade = next(x for x in flows["entries"] if x["id"] == "upgrade")["figures"]
        self.assertIsNotNone(upgrade, "the CLI answered before its read was in")
        self.assertEqual((upgrade["runs"], upgrade["tokens"]), (1, 2_000_000))
        self.assertAlmostEqual(upgrade["plan"] + upgrade["billed"], 8.0, places=6)
        self.assertEqual((flows["figures_unread"], flows["figures_error"]), ([], ""))
        self.assertIsNotNone(flows["figures_as_of"])
        self.assertIn("figures_as_of", json.dumps(got("/")))  # the list of reads says what it holds

    def test_one_projects_failure_never_fails_the_reading(self):
        """#398 test 17: api can't be worked out; upgrade is counted in web alone (1M tokens at $4 a million)."""
        now = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
        self.seed(now)
        view = ops.flows_view(self.settings)
        for name in ("flow_figures", "stage_skills"):
            real = getattr(factory_flow, name)

            def broken(project: Any, *a: Any, real: Any = real, **kw: Any) -> Any:
                if project.cfg.project == API:
                    raise ValueError("cannot read this one")
                return real(project, *a, **kw)

            with self.subTest(name), mock.patch.object(factory_flow, name, side_effect=broken):
                got = ops.flows_figures(self.settings, view, now=now)
                self.assertEqual(got.unread, ("api: cannot read this one",))
                upgrade = got.by_flow[("", "upgrade")]
                self.assertEqual((upgrade.runs, upgrade.counted, upgrade.missing), (1, 1, (API,)))
                self.assertAlmostEqual(upgrade.cost, 4.0, places=6)

    def test_the_desk_warms_the_figures(self):
        """#398 test 21: 2 turns x 1M tokens x $4 a million = $8.00, kept before any page asks."""
        self.seed(datetime.now(timezone.utc).replace(microsecond=0))
        no_github(self)
        desk = Desk(load_settings=lambda: self.settings, github=repos.GitHub(background=False), background=False)
        self.addCleanup(desk.close)
        with mock.patch.object(ops, "ci_snapshot", side_effect=repos.GhError("gh: offline in tests")):
            desk.warm()
        kept = desk.readings.of("flows.figures").peek(None)
        self.assertEqual(kept.error, "")
        assert kept.value is not None, "the figures were not read as the desk started"
        upgrade = kept.value.by_flow[("", "upgrade")]
        self.assertEqual((upgrade.runs, upgrade.tokens), (1, 2_000_000))
        self.assertAlmostEqual(upgrade.cost, 8.0, places=6)

    def test_one_read_of_the_store_per_page(self):
        """Test 13: 30 own flows over the two projects, one `session_records` call."""
        commit(self.web, {flow_file(f"f{i:02}"): own(f"Flow {i:02}", {"id": "a", "block": "repo:make"})
                          for i in range(27)})
        from sfactory import cost
        self.desk()
        with mock.patch.object(cost, "session_records", wraps=cost.session_records) as read:
            self.page("/flows")
            self.page("/flows?view=table")
        self.assertEqual(read.call_count, 1)
        self.assertGreaterEqual(len([x for x in ops.flows_view(self.settings).entries if x.home]), 30)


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
        boxes = re.findall(r'<a class="fc-node kind-(?!flow)[^>]*href="#step-([^"]+)"', chart)
        self.assertEqual(sorted(boxes), sorted(ids))  # a side step is drawn off the step that routes to it
        for sid in ids:
            self.assertEqual(page.count(f'<aside class="drawer" id="step-{sid}"'), 1, sid)
            one = page.split(f'<aside class="drawer" id="step-{sid}"')[1].split("</header>")[0]
            self.assertIn('<a class="scrim" href="#"', one)
            self.assertIn('<a class="close" href="#" aria-label="Close" data-close>×</a>', one)
        self.assertEqual(self.page("/flows/one?id=feature-delivery#step-review"), page)  # the anchor stays the client's

    def test_the_place_indicator_numbers_agree_with_the_picture(self):
        """#379: the "n of N" the panel says is the number the picture (ui.flowgraph) draws, stage by stage, on the
        shipped flow. The label's own rules are pinned on a hand-built flow (#508, test_flow_desk)."""
        from engine.factory import flowgraph
        view = ops.base_flow_view(self.settings, ops.flows_view(self.settings), self.entry("feature-delivery"))
        side = {x["id"] for x in view.plan if x.get("side")}
        self.assertTrue(side, "the shipped flow has a side step to compare")
        drawn = flowgraph.numbers(flowgraph.nodes(view.plan, view.stages, view.title_of))
        before = 0  # the normal steps of the stages before this one
        for _, ids in view.stages:
            normal = [i for i in ids if i not in side]
            for sid in normal:
                panel = pages.place_html(view, next(x for x in view.plan if x["id"] == sid), "tok")
                said = re.search(r'<span class="sub-fact">[^<]*?(\d+) of (\d+)</span>', panel)
                self.assertEqual((int(said.group(1)), int(said.group(2))),
                                 (normal.index(sid) + 1, len(normal)), sid)
                self.assertEqual(drawn[sid][0], before + normal.index(sid) + 1, sid)  # the picture's number
            before += len(normal)

    def test_the_base_panel_shows_the_flows_facts_and_none_of_a_projects(self):
        """Test 2: every section about the step, from the library; what depends on a project, pointed to."""
        settings = self.settings
        view = ops.base_flow_view(settings, ops.flows_view(settings), self.entry("feature-delivery"))
        gate = next(x for x in view.plan if x["id"] == "approve")
        gate.update(asks="until-trusted", trusted_since="2026-11-30")
        next(x for x in view.plan if x["id"] == "docs")["does"] = ""
        page = pages.flow_body(settings, view, None, "", [])
        design = drawer_of(page, "design")
        for part in ('<div class="lede">', '<span class="sub-title">Settings', "<code>/factory:design-task</code>", "Designs a task by key", "What it’s asked", "Checks around it",
                     '<span class="sub-title">Inputs', '<span class="sub-title">Output'):
            self.assertIn(part, design)
        self.assertIn("On a task, code hands it the task first", design)  # what code gives it, not the skill
        self.assertNotIn("Default: set by the factory", design)  # every setting of it is the step's own
        start = drawer_of(page, "start")  # a setting tagged as the project page tags it, then the note, once
        self.assertIn(' · default</div>', start)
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
                                   drawer_of(page, sid)).group(1) for sid in ("design", "checks", "approve")}
        self.assertEqual(facts_of, {"design": "spend, runs, access, last output", "checks": "runs, last output",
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
        self.assertIn('href="/flow?project=local%2Fapi&amp;process=upgrade">api</a> <span class="note">(changed here)', said)
        self.assertIn('href="/flow?project=local%2Ftools&amp;process=upgrade">tools</a> <span class="note">(its own copy)',
                      said)
        self.assertNotIn("gone", said)
        self.assertIn('<div>Open this step in: <span class="projects">', said)
        unused = ops.base_flow_view(settings, catalogue, self.entry("efficiency", view=catalogue))
        self.assertIn("No project has this flow yet.", pages.flow_body(settings, unused, None, "", []))

    def test_no_edit_controls_and_the_old_line_is_gone(self):
        """Test 4: the page has a form token (the picker uses it), the drawers and the picture none."""
        self.desk()
        page = self.page("/flows/one?id=feature-delivery")
        self.assertIn('action="/confirm"', page)  # the Projects picker: signed in, with a token
        the_flow = page.split("<h2>The flow</h2>")[1].split("<h2>Projects</h2>")[0]
        for control in ("<form", "/act", "/confirm", 'class="add"', "/add-step"):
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
        self.assertEqual(([x["id"] for x in lone.plan], lone.used_by), (UPGRADE, ()))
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
        self.env = await local_env(search_attributes=attributes.KEYS,
                                   namespace=NAMESPACE, data_converter=data_converter())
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
        await worker_fixture.current(self, self.client, self.settings, self.build)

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


class WordsSayWhatTheNumbersShow(unittest.TestCase):
    """A sentence about a figure follows the figure as shown, not a share or a change chosen in the code."""

    def test_peoples_waiting_is_said_whenever_there_is_any(self):
        from engine.desk import figures

        for waiting, said in ((0.1, True), (0.01, True), (0.0, False)):
            found = flowstats.Finding("build", 0.6, "agent", waiting, 5)
            with self.subTest(waiting=waiting), mock.patch.object(flowstats, "finding", return_value=found):
                words = figures.finding_words(flowstats.FlowTimes(finished=5), {}, {}, None)
                self.assertEqual("People's waiting is" in words, said, words)

    def test_spend_is_about_the_same_only_when_its_change_shows_as_none(self):
        for this, before, same in ((100.4, 100.0, True), (103.0, 100.0, False), (97.0, 100.0, False)):
            view = ops.CostsView(None, {}, 0.0, [], [], [], [], [], [], weeks={"p": (this, before)})
            with self.subTest(this=this):
                said = html.unescape(pages.spend_cell("p", Reading(view))[1])
                self.assertEqual("about the same" in said, same, said)
                if not same:
                    self.assertIn("3%", said)


if __name__ == "__main__":
    unittest.main()
