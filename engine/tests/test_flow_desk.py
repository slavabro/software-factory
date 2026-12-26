"""The desk's Flow page (engine/desk, engine/ops.py over sfactory/flow.py): a process's steps in order with their
settings, actions and spend; a step's model changed through a confirm page into a PR. The repo, its origin, the
transcripts and `gh` are local and synthetic; the engine's Temporal is down, which this page never needs."""

from __future__ import annotations

import dataclasses
import hashlib
import importlib.util
import inspect
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import urlencode

from engine import ops, schedules
from engine import settings as settings_mod
from engine.desk import assets, inbox_pages, overview, pages
from engine.desk import server as desk_server
from engine.desk.repos import PR
from engine.readings import Reading
from engine.factory import flow as factory_flow
from engine.factory import display, flowstats, goals, install, runlog, tasks_model, tasks_store
from engine.factory import usage as usage_mod
from engine.factory import sdlc as factory_sdlc
from tests.repo_fixture import git, make_repo
from tests.test_actions import settings_change_here
from tests.test_desk import Isolated, Served

usage = sys.modules["sfactory.usage"]
costconfig = sys.modules["sfactory.costconfig"]

BLOCKS = {
    "design.toml": 'kind = "agent"\nname = "Design"\ndoes = "Designs."\nskill = "design-task"\nruns_in = ["session"]\n',
    "build.toml": 'kind = "agent"\nname = "Build"\ndoes = "Builds."\nskill = "implement-feature"\nruns_in = ["session"]\n',
}
FEATURE = {
    "name": "Feature delivery", "runs_in": ["session"], "triggers": [{"manual": True}],
    "steps": [
        {"id": "design", "block": "repo:design",
         "before": [{"name": "task is ready", "script": "scripts/ready.sh"}]},
        {"id": "approve", "block": "factory:approve"},
        {"id": "build", "block": "repo:build", "model": "sonnet",
         "after": [{"name": "skills check", "run": "true", "blocking": False}]},
    ],
}
FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
log = os.environ["FAKE_GH_LOG"]
with open(log, "a") as f:
    f.write(json.dumps(args) + "\\n")
if args[:2] == ["pr", "create"]:
    print("https://github.com/o/demo/pull/7")
elif args[:2] == ["pr", "list"]:
    branches = [json.loads(l)[5] for l in open(log) if json.loads(l)[:2] == ["pr", "create"]]
    print(json.dumps([{"number": 7, "title": "t", "url": "https://github.com/o/demo/pull/7", "headRefName": b,
                       "isDraft": False, "createdAt": "2026-11-29T08:00:00Z"} for b in branches]))
elif args[:2] == ["run", "list"]:
    print("[]")
"""


def add_sdlc(repo: Path) -> None:
    for name, text in BLOCKS.items():
        (repo / ".factory/blocks").mkdir(parents=True, exist_ok=True)
        (repo / ".factory/blocks" / name).write_text(text)
    (repo / ".factory/processes").mkdir(parents=True, exist_ok=True)
    (repo / ".factory/processes/feature.json").write_text(json.dumps(FEATURE, indent=2) + "\n")
    (repo / ".claude/skills/implement-feature").mkdir(parents=True, exist_ok=True)
    (repo / ".claude/skills/implement-feature/SKILL.md").write_text(
        "---\nname: implement-feature\ndescription: Builds. Use when asked.\n---\n\nBuild it <carefully>.\n")
    (repo / "scripts").mkdir(exist_ok=True)
    (repo / "scripts/ready.sh").write_text("#!/bin/sh\ntrue\n")
    (repo / "scripts/ready.sh").chmod(0o755)
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "sdlc", cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)


def view(plan_models: str = "sonnet") -> ops.FlowView:
    bucket = {"tokens": 0, "input": 0, "output": 0, "cache_write": 0, "cache_read": 0,
              "cost": {"plan": 0.0, "billed": 0.0}, "models": {}, "sessions": 0, "runs": 0}
    spent = dict(bucket, tokens=1500, input=1000, output=500, cost={"plan": 1.25, "billed": 0.5},
                 models={"claude-sonnet-5-5": 1500}, sessions=2, runs=1)
    plan = [
        {"id": "design", "kind": "agent", "name": "Design", "skill": "design-task", "runs": "conversation",
         "block": "repo:design", "does": "Designs.",
         "model": "sonnet", "settings": {}, "before": [{"name": "task is ready", "script": "scripts/ready.sh"}],
         "after": []},
        {"id": "approve", "kind": "human", "name": "Human step", "asks": "always", "exits": {"changes": "design"},
         "block": "factory:approve", "settings": {}, "sees": {"files": []}},
        {"id": "build", "kind": "agent", "name": "Build", "skill": "implement-feature", "runs": "subagent",
         "block": "repo:build", "does": "Builds.",
         "model": plan_models, "settings": {"model": {"value": plan_models, "from": "step"}}, "before": [],
         "after": [{"name": "skills check", "run": "make skills-check", "blocking": False}]},
    ]
    run = {"id": "feature-1", "target": "task", "subject": "T-7", "who": "desk",
           "started": "2026-11-29T10:00:00+00:00", "ended": "2026-11-29T10:04:00+00:00",
           "result": "ok", "billing": "plan", "executor": "session", "cost": 0.07, "tokens": 480000, "steps": [
               {"seq": 1, "step": "design", "attempt": 1, "begun": "2026-11-29T10:00:00+00:00",
                "ended": "2026-11-29T10:01:00+00:00", "result": "ok", "model": "haiku", "cost": 0.01, "tokens": 240000,
                "seconds": 60.0},
               {"seq": 2, "step": "build", "attempt": 1, "begun": "2026-11-29T10:01:00+00:00",
                "ended": "2026-11-29T10:04:00+00:00", "result": "ok", "model": "sonnet", "cost": 0.06, "tokens": 240000,
                "seconds": 180.0}]}
    estimate = {"tokens": 750, "per_model": {"opus": 0.02, "sonnet": 0.01, "haiku": 0.0}}
    plan[2]["face"], plan[0]["face"], plan[1]["face"] = "agent", "agent", "gate"
    return ops.FlowView("demo", "/tmp/demo", "feature", "Feature delivery", "origin/main", plan, {
        "steps": [{"id": "design", "spend": bucket}, {"id": "approve", "spend": bucket},
                  {"id": "build", "spend": spent, "estimate": estimate}],
        "outside": bucket, "total": spent, "runs": [run]}, ("opus", "sonnet", "haiku"), default_runs_in=("engine",))


def pinned_view() -> ops.FlowView:
    """The shared fixture with a human step trusted until it isn't and a called agent step: what test 9 pins."""
    v = view()
    gate = next(x for x in v.plan if x["id"] == "approve")
    gate.update(asks="until-trusted", trusted_since="2026-11-30")
    v.plan.append({"id": "check", "kind": "agent", "name": "Check", "skill": "verify", "runs": "subagent",
                   "block": "factory:verify", "does": "Checks.", "model": "haiku", "settings": {}, "before": [],
                   "after": [], "face": "agent", "calls": [("run-checks", "checks")]})
    v.spend["steps"].append({"id": "check", "spend": v.spend["steps"][0]["spend"]})
    return v


# sha256 of the project page's HTML for pinned_view(), captured before #367 moved a line of it: a change that alters
# a project's panel or body re-pins here, in the same change, on purpose
PINNED = {
    "build/": "a4253fc9c496c402cb16575106018f515d58e7d8531f4a3f451bf63d50965759",  # #434: on the design system's components; #450: Time and rework; values F: the window is the person's; code hands an agent step on a task its task file
    "build/tok": "aa09804ec1662c9fff4697d4647ff6c345f0694f464758f8210a053fdb4a0ba1",  # #434: on the design system's components; #450: Time and rework; values F: the window is the person's; code hands an agent step on a task its task file
    "approve/": "0b751d48588dce5479472107eb36224a8fc124ac27d2c46fdecf4d39f1111591",  # #434: on the design system's components; #456: the Revise section; #450: Time and rework; values F: the window is the person's
    "approve/tok": "5dc4a599f62b03e511109f8fbc65e9972260e0a9169decda60db5e4f4cac9ecd",  # #434: on the design system's components; #456; #450: Time and rework; values F: the window is the person's
    "check/": "d5c6043d8fbdb8be887714620894cee5896681e05e334c0282ed31be4f1efd29",  # #434: on the design system's components; values F: the window is the person's
    "check/tok": "5be4d1cd0e325db27cf4d29320d7d57f5890bd5378da89c642daba12fd018973",  # #434: on the design system's components; values F: the window is the person's
    "body/": "0dafd90995fb61c303d4d5a4e46f9660bddc8f31f6115852fb2c66cfc51cf12c",  # #434: on the design system's components; #456; #450: Time and rework; values F: the window is the person's; code hands an agent step on a task its task file
    "body/tok": "6a7ab5cddbb50b2e0c5db5a1ec947d42f0565c473a54ddab53220f6833929eb6",  # #434: on the design system's components; #456; #450: Time and rework; values F: the window is the person's; code hands an agent step on a task its task file
}


def digest(html: str) -> str:
    return hashlib.sha256(html.encode()).hexdigest()


class PinnedClock(datetime):
    """The page writes a run's age ("19 days ago") from the clock: the pinned HTML is read on one fixed day."""

    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc).astimezone(tz)


class OnePageTest(unittest.TestCase):
    """#367: one flow page in two scopes. A project's page is what it was; the base scope's forms are off by the one
    switch; the panel, its sections and the picture exist once."""

    def panels(self, v: ops.FlowView, form: str) -> dict[str, str]:
        settings = settings_mod.EngineSettings(time_zone="UTC")
        spends, estimates = pages.step_spends(v)
        names = {x["id"]: x["name"] for x in v.plan}
        return {sid: pages._panel(v, next(x for x in v.plan if x["id"] == sid), spends[sid], estimates.get(sid), [],
                                  names, form, settings) for sid in ("build", "approve", "check")}

    def test_the_project_page_is_unchanged(self):
        """Test 9: the pinned HTML, and the promises it holds by name."""
        settings = settings_mod.EngineSettings(time_zone="UTC")
        self.enterContext(mock.patch.object(pages, "datetime", PinnedClock))
        for form in ("", "tok"):
            for sid, html in self.panels(pinned_view(), form).items():
                self.assertEqual(digest(html), PINNED[f"{sid}/{form}"], f"{sid} panel, form {form!r}")
            body = pages.flow_body(settings, pinned_view(), None, form, [])
            self.assertEqual(digest(body), PINNED[f"body/{form}"], f"page body, form {form!r}")
            self.assertIn(body, pages.flow_page(settings, pinned_view(), None, form=form))
        shown = self.panels(pinned_view(), "tok")
        for part in ('<span class="sub-title">Access', '<span class="sub-title">Spend',
                     '<span class="sub-title">Recent runs', "Not run yet."):  # its output: no run left one yet
            self.assertIn(part, shown["build"])
        self.assertIn("Approves itself since 2026-11-30.", shown["approve"])
        self.assertIn("Stop trusting", shown["approve"])
        self.assertFalse([sid for sid, html in shown.items() if "Depends on the project" in html])

    def test_the_switch(self):
        """Test 11: `can_edit` reads the service's answer; a view that may not be changed renders no form, even
        given a token; a project's does."""
        settings = settings_mod.EngineSettings(time_zone="UTC")
        project = view()
        locked = replace(project, editable=False)
        self.assertEqual((pages.can_edit(project), pages.can_edit(locked)), (True, False))
        self.assertNotIn("<form", pages.flow_body(settings, locked, None, "tok", []))
        self.assertIn("<form", pages.flow_body(settings, project, None, "tok", []))

    def test_one_component(self):
        """Test 12: the Flows page holds no panel code; the old second assembler and read are gone."""
        from engine.desk import flows_pages
        source = inspect.getsource(flows_pages)
        for markup in ("<details", "<aside", 'class="sub"', 'class="panel"', 'class="settings"', "drawer("):
            self.assertNotIn(markup, source)
        self.assertIn("flow_body(", source)
        self.assertEqual(inspect.getsource(pages).count("ui.flowchart(flowgraph.nodes(view.plan"), 1)
        self.assertIn("ui.flowchart(flowgraph.nodes(view.plan", inspect.getsource(pages.flow_body))
        self.assertFalse(hasattr(ops, "entry_plan"))
        self.assertFalse(hasattr(pages, "flow_page_panel") or hasattr(pages, "StepSubject"))
        for gone in ("engine.desk.step_panel", "engine.desk.markup"):
            self.assertIsNone(importlib.util.find_spec(gone), gone)


class TriggerReadTest(unittest.TestCase):
    """A flow that decides at its trigger says so on its page, with what its reads found; any other flow says nothing."""

    def test_the_page_says_it_decides_at_its_trigger_and_what_its_reads_found(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        self.assertNotIn("Decides at its trigger", pages.flow_page(settings, view(), None))
        reads = ops.TriggerReads(looked=5, started=1, idle=4, last_at="2026-01-01T00:00:00+00:00",
                                 last_said="nothing is approved")
        html = pages.flow_page(settings, replace(view(), trigger_read="look", trigger_reads=reads), None)
        self.assertIn("<strong>Decides at its trigger.</strong> Its step <code>look</code> reads first", html)
        self.assertIn("looked 5 times: 1 started a run, 4 found nothing to do (last ", html)
        self.assertIn(": nothing is approved).", html)


class EveryKeyHasAFace(unittest.TestCase):
    """CLAUDE.md rule 12, for flows: every key a step of each kind takes (sdlc.KIND_SETTINGS, sdlc.COMMON_KEYS) and
    every key a flow takes (sdlc.PROCESS_KEYS) is a field of its form on the Desk and the API (step_fields,
    flow_fields), an op of its own (ops.STEP_BY_OP, the structure ops), or says why no face changes it
    (flow.STEP_FIXED, flow.FLOW_FIXED); a retired one is read by nothing (sdlc.RETIRED_SETTINGS)."""

    def test_every_key_of_every_step_kind_and_of_the_flow_is_changed_by_a_face_or_says_why_not(self):
        base = view()
        for kind, keys in factory_sdlc.KIND_SETTINGS.items():
            with self.subTest(kind):
                entry = {"id": "x", "kind": kind, "name": "X", "settings": {}, "block": "repo:x"}
                v = dataclasses.replace(base, plan=[*base.plan, entry], engine=True)
                faced = ({f.key for f in [*ops.step_fields(v, entry), *ops.more_fields(v, entry)]}
                         | ops.STEP_BY_OP.keys() | factory_flow.STEP_FIXED.keys() | factory_sdlc.RETIRED_SETTINGS.keys())
                self.assertEqual((keys | factory_sdlc.COMMON_KEYS) - faced, set())
        v = dataclasses.replace(base, engine=True)
        flow_faced = ({f.key.split(".")[0] for f in [*ops.flow_fields(v), *ops.more_fields(v, None)]}
                      | factory_flow.FLOW_FIXED.keys())
        self.assertEqual(factory_sdlc.PROCESS_KEYS - flow_faced, set())

    def test_a_route_a_condition_and_the_flows_triggers_are_fields_that_come_back_as_changes(self):
        v = view()
        verify = {"id": "verify", "kind": "script", "name": "Verify", "block": "factory:verify", "settings": {
            "transient_exits": {"value": [75], "from": "catalog"}}}
        v = dataclasses.replace(v, plan=[*v.plan, verify], raw={
            "triggers": [{"manual": True}], "steps": [{"id": "verify", "block": "factory:verify", "when": "ready"}]})
        fields = {f.key: f for f in ops.more_fields(v, verify)}
        self.assertEqual(ops.field_now(v, verify, fields["when"]), ("ready", ""))  # as the file writes it
        self.assertEqual(ops.field_now(v, verify, fields["transient_exits"]), ("[75]", "default"))
        made = ops.form_changes(v, "verify", {"f.exits": '{"red": "build"}', "f.when": "ready", "f.side": "true"})
        self.assertEqual([(c.key, c.value) for c in made], [("exits", {"red": "build"}), ("side", True)])
        gone = ops.form_changes(v, "", {"f.triggers": '[{"manual": true}, {"event": "rollout.failed"}]'})
        self.assertEqual([(c.key, c.value) for c in gone], [("triggers", [{"manual": True},
                                                                          {"event": "rollout.failed"}])])
        self.assertIn('name="f.exits"', pages.more_settings(v, verify, "tok"))


class ScriptFieldsTest(unittest.TestCase):
    """A script step's settings on the Desk (D-31): if it fails (stop, go on, or back to an earlier step) and what it
    announces, as fields and back as changes."""

    def view(self, on_fail: object) -> ops.FlowView:
        v = view()
        verify = {"id": "verify", "kind": "script", "name": "Verify", "block": "factory:verify", "face": "script",
                  "commands": ["make test"], "on_fail": on_fail, "announce": "",
                  "settings": {"on_fail": {"value": on_fail, "from": "step"}}}
        return ops.FlowView(v.project_id, v.root, v.process, v.name, v.ref, [*v.plan, verify], v.spend, v.models)

    def test_if_it_fails_and_announce_are_fields_and_come_back_as_changes(self):
        v = self.view({"back_to": "build"})
        entry = v.plan[-1]
        fields = {f.key: f for f in ops.step_fields(v, entry)}
        self.assertEqual([o for o, _ in fields["on_fail"].options], ["stop", "continue", "back:design", "back:build"])
        self.assertEqual(ops.field_now(v, entry, fields["on_fail"])[0], "back:build")
        self.assertNotIn("on_fail.retries", fields)  # no count: the same failure again asks you
        self.assertIn("announce", fields)
        self.assertIn("once for each cause", pages.step_sentence(v, entry, {"build": "Build"}))
        go_on = ops.form_changes(v, "verify", {"f.on_fail": "continue"})
        self.assertEqual([(c.key, c.value) for c in go_on], [("on_fail", "continue")])
        back = ops.form_changes(v, "verify", {"f.on_fail": "back:design", "f.announce": "demo.checked"})
        self.assertEqual([(c.key, c.value) for c in back],
                         [("on_fail", {"back_to": "design"}), ("announce", "demo.checked")])
        made = ops.form_changes(v, "verify", {"f.makes": "notes.md, plan.md"})
        self.assertEqual([(c.key, c.value) for c in made], [("makes", ["notes.md", "plan.md"])])
        self.assertIn('name="f.makes"', pages.settings_form(v, entry, "tok"))
        stop = self.view("stop")
        sentence = pages.step_sentence(stop, stop.plan[-1], {"build": "Build"})
        self.assertIn("a failure stops the flow", sentence)


class FlowRenderTest(unittest.TestCase):
    def test_the_finding_and_the_flow_as_blocks_that_open(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        html = pages.flow_page(settings, view(), None, form="tok")
        self.assertIn("3 steps, from Design to Build", html)  # the finding first
        self.assertIn("<strong>Build</strong> takes the most, 100% of $1.75 so far", html)
        above = html.split("<main")[1].split("<h1>")[0]  # the way back, above the title
        self.assertIn('<a class="back" href="/flows?project=demo">', above)
        blocks = html.split('<div class="flowchart">')[1].split("</div>")[0]  # the steps, in order
        self.assertLess(blocks.index('href="#step-design"'), blocks.index('href="#step-approve"'))
        self.assertLess(blocks.index('href="#step-approve"'), blocks.index('href="#step-build"'))
        self.assertEqual(html.count('<aside class="drawer" id="step-'), 3)  # each opens its panel from the right
        self.assertIn('<a class="close" href="#" aria-label="Close" data-close>×</a><h2 id="step-build-title">Build</h2>', html)
        self.assertIn('Tools it would have in the engine', html)  # access, per agent step
        self.assertIn("F-72", html)
        self.assertIn('<details class="info">', html)  # the explanations, behind an ⓘ
        # each block opens on one sentence, then parts that show one fact closed; settings open first
        self.assertIn("Runs <code>/design-task</code> in your conversation, on its model.", html)
        self.assertIn("Runs <code>/implement-feature</code> on Sonnet in its own context.", html)
        self.assertIn("Asks you to decide: approve → the next step, changes → Design.", html)
        self.assertEqual(html.count('<details class="sub" open><summary><span class="sub-title">Settings'), 3)
        self.assertIn('<span class="sub-title">Checks around it</span><span class="sub-fact">1 before</span>', html)
        self.assertIn("<strong>task is ready</strong><br><code>scripts/ready.sh</code>", html)
        self.assertIn("script · blocks the step when it fails", html)
        self.assertIn("command · doesn&#x27;t block", html)
        self.assertIn('<span class="sub-title">Recent runs</span><span class="sub-fact">1 run · last done</span>', html)
        self.assertIn('$1.75 so far <span class="meter"', html)  # plan and billed together, per step, in its panel
        self.assertIn("$1.75 so far", html)  # the spend part's fact
        self.assertIn("2 sessions · 1 run</dd>", html)
        self.assertIn('<span class="fill" data-pct="100">', html)  # the share bar: a class, no inline style (CSP)
        self.assertNotIn("style=", html)
        self.assertIn("Sonnet 5.5 1.5K", html)  # model names and counts in words
        self.assertEqual(html.count('<select name="f.model"'), 2)  # every agent step: its model, or its default
        self.assertIn('<option value="sonnet" selected>Sonnet</option>', html)
        self.assertIn('<option value="" selected>Your conversation</option>', html)  # design: no model of its own
        self.assertIn('href="/skill?project=demo&amp;process=feature&amp;step=build"', html)
        self.assertNotIn("<script>", html)

    def test_kinds_runs_a_run_page_and_the_estimate_before_a_change(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        v = view()
        html = pages.flow_page(settings, v, None, form="tok")
        self.assertIn('<svg class="shape kind-human" viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 3h7L15 8l-3.5 5h-7L1 8Z"/></svg> You decide</span>', html)
        self.assertIn('href="/run?project=demo&amp;process=feature&amp;id=feature-1">T-7</a>', html)  # runs, newest first
        self.assertIn("2 of 3", html)
        self.assertIn("One session on each model", html)
        run_html = pages.run_page(settings, v, v.spend["runs"][0], [
            {"seq": 2, "phase": "after", "name": "skills check", "kind": "command", "code": 0, "seconds": 1.5,
             "ts": "x"}, {"seq": 2, "phase": "woke", "name": "lane.landed", "kind": "event", "code": 0, "seconds": 90.0,
                          "ts": "2026-12-24T21:00:00+00:00"}])
        self.assertIn("<dt>Flow</dt><dd>Feature delivery</dd><dt>On</dt><dd><strong>task T-7</strong></dd>", run_html)
        self.assertIn("<dt>Took</dt><dd>4 min</dd>", run_html)
        self.assertIn("after: skills check · exit 0 · 2 s", run_html)
        self.assertIn("woke: <code>lane.landed</code> came ", run_html)  # its own time, and the lag to hear it
        self.assertIn(" · heard 1 min 30 s later</li>", run_html)
        self.assertIn('<a class="back" href="/runs?project=demo">', run_html.split("<main")[1].split("<h1>")[0])
        shown = ops.ChangePreview((("Model · Build", "Sonnet", "Haiku"),), True,
                                  (factory_flow.Change("build", "model", "haiku"),))
        confirm = pages.confirm_flow_change(settings, v, "build", shown, {"project": "demo"}, "tok")
        self.assertIn("about <strong>$0.01</strong> now and <strong>$0</strong> after: $0.01 less", confirm)
        self.assertIn("Settings only", confirm)
        build = next(x for x in v.plan if x["id"] == "build")
        prod = dict(build, kind="script", face="production", touches="deploy: production", commands=["make deploy"])
        self.assertIn("Runs <code>make deploy</code>; a failure stops the flow. It touches production.",
                      pages.step_sentence(v, prod, {}))

    def test_the_run_page_says_first_where_its_machine_time_was_lost_and_marks_each_lost_attempt(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        v = view()
        run = dict(v.spend["runs"][0])
        lost = (flowstats.Lost("feature-1", 2, "build", flowstats.REPEATED, 120.0, "bar", "Not done: 1 finding."),)
        run["lost"] = flowstats.account(lost, 240.0)
        html = pages.run_page(settings, v, run, [])
        self.assertIn("<div class=\"lede\">2 min of 4 min lost: 2 min to a round sent back by bar "
                      "(cause: Not done: 1 finding.)</div>", html)
        self.assertLess(html.index("2 min of 4 min lost"), html.index("<dt>Flow</dt>"))  # the finding first
        self.assertIn('<span class="note">Lost, repeated: to a round sent back by bar</span>', html)
        self.assertNotIn("lost", pages.run_page(settings, v, v.spend["runs"][0], []).split("<main")[1].lower()
                         .split("<table")[0])  # a run with no account says nothing of it
        flow_html = pages.flow_page(settings, replace(v, spend={**v.spend, "lost": run["lost"]}), None)
        self.assertIn("Over every run: 2 min of 4 min lost: 2 min to a round sent back by bar", flow_html)  # no window
        flow_html = pages.flow_page(settings, replace(v, spend={**v.spend, "lost": run["lost"]}, days=30), None)
        self.assertIn("In the last 30 days: 2 min of 4 min lost: 2 min to a round sent back by bar", flow_html)

    def test_a_session_at_work_says_what_it_was_last_heard_doing_and_whether_it_is_overdue(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        v = view()
        run = v.spend["runs"][0]
        self.assertNotIn("Last heard", pages.run_page(settings, v, run, []))
        heard = ops.Heard("build", "a Bash call in flight: make all", "2026-12-01T00:00:00+00:00", 2520)
        self.assertIn("<dt>Last heard</dt><dd>42 min ago: a Bash call in flight: make all</dd>",
                      pages.run_page(settings, v, run, [], heard=heard))
        overdue = ops.Heard("build", "a Bash call in flight: make all", "2026-12-01T00:00:00+00:00", 2520, True)
        self.assertIn("past the bound its own call declared", pages.run_page(settings, v, run, [], heard=overdue))

    def test_a_run_sleep_held_up_says_so_beside_how_long_it_took(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        v = view()
        run = v.spend["runs"][0]
        self.assertNotIn("Machine slept", pages.run_page(settings, v, run, []))
        page = pages.run_page(settings, v, run, [], slept=ops.Slept(step="build", slept=5976, awake=90))
        self.assertIn("<dt>Machine slept</dt><dd>1 h 39 min during Build", page)
        self.assertIn("awake 1 min 30 s of that step)", page)
        on_battery = ops.Slept(step="build", slept=5976, awake=90, power="on battery: it sleeps whatever is asked")
        self.assertIn("of that step; on battery: it sleeps whatever is asked)",
                      pages.run_page(settings, v, run, [], slept=on_battery))  # why, once, where the sleep is said

    def test_what_each_step_left_on_the_run_page_its_block_and_its_panel(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        v = view()
        build = v.spend["runs"][0]["steps"][1]
        build["outputs"] = {"seq": 2, "step": "build", "attempt": 1, "base": "a", "after": "b", "head": "c",
                            "commit_sha": "0123456789abcdef", "summary": "Built the export.",
                            "links": [{"label": "PR #4", "url": "https://example.com/pr/4"}], "note": "",
                            "files": [{"path": "src/export.py", "kind": "code", "change": "added", "added": 40,
                                       "removed": 0},
                                      {"path": "tests/test_export.py", "kind": "tests", "change": "added", "added": 12,
                                       "removed": 0}],
                            "kept": [{"name": "plan.md", "bytes": 2048, "sha256": "x"}]}
        run_html = pages.run_page(settings, v, v.spend["runs"][0], [])
        self.assertIn("Changed 1 code · 1 test in commit <code>0123456789</code>", run_html)
        self.assertIn('href="/kept?run=feature-1&amp;seq=2&amp;name=plan.md"', run_html)
        self.assertIn("Built the export.", run_html)
        self.assertIn('href="https://example.com/pr/4"', run_html)
        glance = display.glance()  # every link is kept; a glance of them shows, the rest fold
        build["outputs"]["links"] = [{"label": f"PR #{n}", "url": f"https://example.com/pr/{n}"} for n in range(glance + 3)]
        out = pages.output_html("feature-1", build)
        shown, rest = out.split("<details", 1)
        self.assertEqual(len(re.findall(r'href="https://example.com/pr/', shown)), glance)
        self.assertIn("3 more links", rest)
        self.assertEqual(len(re.findall(r'href="https://example.com/pr/', rest)), 3)
        page = pages.flow_page(settings, v, None, form="tok")
        self.assertIn('<span class="sub-fact">last changed 1 code · 1 test</span>', page)  # in the step's panel
        self.assertIn('<span class="sub-fact">makes repo changes</span>', page)  # Design: nothing recorded yet
        self.assertIn('<span class="sub-title">Output</span>', page)
        v.plan[0]["makes"] = ["design.md"]
        self.assertIn("makes 📄 design.md", pages.flow_page(settings, v, None, form="tok"))

    def test_a_decision_nobody_made_never_reads_as_a_persons_and_the_page_says_why_the_run_started(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        v = view()
        run = v.spend["runs"][0]
        plan = ops.EntryPlan(tuple(v.plan), (("Build", ("design", "approve", "build")),))
        self.assertNotIn("Why it started", pages.run_page(settings, v, run, [], plan))
        run["started_because"] = "dispatch judged it simple: one <file>"
        step = {**run["steps"][0], "step": "approve", "seq": 9, "model": "", "result": "approved",
                "outputs": {"seq": 9, "step": "approve", "attempt": 1, "base": "", "after": "", "head": "", "commit_sha": "",
                            "summary": "", "links": [], "note": "", "files": [], "kept": []}}
        for auto, word, other in ((True, "<span>Approved automatically</span>", "<span>Approved</span>"),
                                  (False, "<span>Approved</span>", "Approved automatically")):
            with self.subTest(auto=auto):
                run["steps"] = [{**step, "auto": auto}]
                for page in (pages.run_page(settings, v, run, [], plan), pages.output_part(v, v.plan[1], settings)):
                    self.assertIn(word, page)
                    self.assertNotIn(other, page)
                self.assertEqual("Approved automatically" in pages.run_picture(plan, run["steps"]), auto)
        self.assertIn('<p class="note">Why it started: dispatch judged it simple: one &lt;file&gt;</p>',
                      pages.run_page(settings, v, run, [], plan))

    def test_every_input_form_reads_in_words_and_the_flow_page_shows_it(self):
        from sfactory import sdlc
        samples = {"text": "plain", "from": {"from": "design", "file": "design.md"}, "template": {"template": "t"},
                   "source": {"source": "s"}, "path": {"path": "p"}, "data": {"data": "d"},
                   "decision": {"decision": "approve"}}
        self.assertEqual(set(samples), set(sdlc.INPUT_FORMS), "give the new form a sample here")
        names = {"approve": "Approve", "design": "Design"}
        for form, item in samples.items():
            self.assertTrue(ops.input_words(item, names), form)
        self.assertIn("Approve", ops.input_words(samples["decision"], names))
        settings = settings_mod.EngineSettings(time_zone="UTC")
        v = view()
        v.plan[2]["inputs"] = {f"in_{f}": i for f, i in samples.items()}
        page = pages.flow_page(settings, v, None, form="tok")
        for form in samples:
            self.assertIn(f"in_{form}", page)

    def test_inputs_are_picked_from_lists_and_come_back_as_one_change(self):
        v = view()
        v.plan[0]["makes"] = ["design.md"]
        v = ops.FlowView(**{**v.__dict__, "templates": (("release-notes", "factory", "For users."),),
                            "sources": (("task", "the run's task"),)})
        build = v.plan[2]
        build["takes"], build["inputs"] = ["template"], {}
        picks = [p for p, _, _ in ops.input_choices(v, build)]
        self.assertEqual(picks, ["file:design:design.md", "template:release-notes", "source:task", "path", "text"])
        self.assertEqual(ops.input_choices(v, v.plan[0])[0][0], "template:release-notes")  # nothing earlier makes a file
        made = ops.form_changes(v, "build", {"op": "set-input", "name": "Design", "pick": "file:design:design.md"})
        self.assertEqual([(c.key, c.value) for c in made], [("inputs", {"design": {"from": "design",
                                                                                   "file": "design.md"}})])
        build["inputs"] = {"design": {"from": "design", "file": "design.md"}, "tone": "plain"}
        gone = ops.form_changes(v, "build", {"op": "remove-input", "name": "tone"})
        self.assertEqual(gone[0].value, {"design": {"from": "design", "file": "design.md"}})
        with self.assertRaisesRegex(ops.OpError, "pick what the input is from the list"):
            ops.form_changes(v, "build", {"op": "set-input", "name": "x", "pick": "file:approve:x.md"})
        with self.assertRaisesRegex(ops.OpError, "give the text"):
            ops.form_changes(v, "build", {"op": "set-input", "name": "x", "pick": "text"})
        page = pages.flow_page(settings_mod.EngineSettings(time_zone="UTC"), v, None, form="tok")
        self.assertIn("📄 design.md from Design", page)
        self.assertIn("the text “plain”", page)
        self.assertIn("Give it an input…", page)
        build["inputs"] = {}
        self.assertIn("its block takes <code>template</code>", pages.flow_page(
            settings_mod.EngineSettings(time_zone="UTC"), v, None, form="tok"))

    @staticmethod
    def side_view() -> ops.FlowView:
        """`view()` with `design` making a file and a side path of two steps after it, the first making one too."""
        v = view()
        v.plan[0]["makes"] = ["design.md"]
        side = {"kind": "agent", "skill": "fix", "runs": "subagent", "block": "repo:build", "does": "Fixes.",
                "model": "sonnet", "settings": {}, "before": [], "after": [], "face": "agent", "side": True}
        v.plan[1:1] = [{**side, "id": "fix", "name": "Fix", "makes": ["fix.md"]}, {**side, "id": "fix2", "name": "Fix 2"}]
        catalog = factory_sdlc.load_catalog()
        return ops.FlowView(**{**v.__dict__, "templates": (("pr-review", "factory", "A verdict."),),
                               "views": tuple((vid, x["name"], x["group"], x["does"])
                                              for vid, x in catalog.views.items()),
                               "review_sets": tuple((sid, r["name"], tuple(r["views"]), r["detail"])
                                                    for sid, r in catalog.review_sets.items())})

    def test_a_side_steps_files_are_not_offered_to_the_normal_pass(self):
        v = self.side_view()
        plan = {x["id"]: x for x in v.plan}
        files = [p for p, _, _ in ops.input_choices(v, plan["build"]) if p.startswith("file:")]
        self.assertEqual(files, ["file:design:design.md"])  # `fix` may not have run
        files = [p for p, _, _ in ops.input_choices(v, plan["fix2"]) if p.startswith("file:")]
        self.assertEqual(files, ["file:design:design.md", "file:fix:fix.md"])  # on its own side path
        self.assertEqual(ops.earlier_steps(v, {"id": "gone"}), [])

    def test_a_side_steps_files_are_not_offered_for_review(self):
        v = self.side_view()
        gate = next(x for x in v.plan if x["id"] == "approve")
        gate["sees"] = {"set": "quick", "set_name": "Quick look", "views": ["summary"], "detail": "short", "files": [],
                        "form": ""}
        html = pages.review_html(v, gate, "tok")
        self.assertIn('name="file-design:design.md"', html)
        self.assertNotIn('name="file-fix:fix.md"', html)
        kept = ops.review_change(v, gate, {"set": "code", "file-design:design.md": "on", "file-fix:fix.md": "on"})
        self.assertEqual(kept["files"], [{"from": "design", "file": "design.md"}])

    def test_the_place_label_numbers_the_normal_pass_and_names_a_side_step(self):
        """#508: on a flow this test builds, a stage's "n of N" counts its normal steps only and a side step says what it is."""
        v = replace(self.side_view(), stages=(("Build", ("design", "fix", "fix2", "approve", "build")),))
        plan = {x["id"]: x for x in v.plan}
        label = lambda sid: re.search(r'<span class="sub-fact">([^<]*)</span>', pages.place_html(v, plan[sid], "tok")).group(1)
        self.assertEqual([label(s) for s in ("design", "approve", "build")],
                         ["Build · 1 of 3", "Build · 2 of 3", "Build · 3 of 3"])
        side = "Build · side step, runs only when another step sends work here"
        self.assertEqual([label("fix"), label("fix2")], [side, side])
        unnamed = replace(v, stages=((("", ("design", "fix", "fix2", "approve", "build"))),))
        self.assertEqual(re.search(r'<span class="sub-fact">([^<]*)</span>',
                                   pages.place_html(unnamed, plan["fix"], "tok")).group(1),
                         "Stage · side step, runs only when another step sends work here")

    def test_numbers_read_at_the_precision_a_decision_needs(self):
        self.assertEqual([pages.usd(x) for x in (0, 0.004, 0.97, 432.78, 3428.81)],
                         ["$0", "&lt;$0.01", "$0.97", "$433", "$3,429"])
        self.assertEqual([pages.count(n) for n in (950, 1349817, 58003894, 867461268, 8658939923)],
                         ["950", "1.35M", "58M", "867M", "8.66B"])
        self.assertEqual((pages.model_word("claude-opus-5-5"), pages.model_word("haiku")), ("Opus 5.5", "Haiku"))

    def test_an_open_pr_replaces_the_menu_and_no_form_means_read_only(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        prs = Reading((PR(7, "t", "https://x/7", "factory/sdlc-feature-build-model-20261129-1", False,
                       "2026-11-29T08:00:00Z"),), 0.0)
        html = pages.flow_page(settings, view(), prs, form="tok")
        self.assertIn("change open", html)
        self.assertIn("PR #7", html)
        self.assertIn("Change open", html)
        read_only = pages.flow_page(settings, view(), None, form="")
        self.assertNotIn("<form", read_only)
        self.assertNotIn("Review the change", read_only)


class FlowSettingsTest(unittest.TestCase):
    def test_the_flows_own_settings_become_changes_and_show_closed_in_one_line(self):
        from dataclasses import replace
        v = replace(view(), triggers=({"schedule": "0 6 * * 1"}, {"manual": True}), engine=True,
                    limits={"budget_usd": 5.0}, tools=(("Read", "Edit"), ("Bash(sudo *)",)))
        C = factory_flow.Change
        self.assertEqual(ops.form_changes(v, "", {"f.schedule.0": "0 7 * * 1", "f.limits.budget_usd": "5",
                                                  "f.limits.budget_minutes": "45", "f.runs_in": "engine"}),
                         [C("", "schedule.0", "0 7 * * 1"), C("", "runs_in", ["engine"])])
        # the cap is unchanged: left out; a time budget is no field of the flow's (no wall time bounds a step)
        for form, reason in (({"f.limits.budget_usd": "0"}, "more than 0"), ({"f.limits.budget_usd": "x"}, "a number"),
                             ({"f.schedule.0": ""}, "pause it instead"), ({"f.runs_in": "cloud"}, "not one of"),
                             ({"f.runs_in": "both"}, "nothing changes")):
            with self.assertRaisesRegex(ops.OpError, reason):
                ops.form_changes(v, "", form)
        html = pages.flow_settings_html(v, [], settings_mod.EngineSettings(time_zone="UTC"), "tok")
        self.assertIn('<span class="sub-fact">Mondays 06:00 · cost cap $5 · engine or session</span>', html)
        self.assertIn('name="f.limits.budget_usd"', html)
        self.assertNotIn("why a person chooses it", html)  # no reason given: none shown
        why = replace(v, triggers=({"schedule": "0 6 * * 1", "chosen": "no event asks for it"}, {"manual": True}))
        said = pages.flow_settings_html(why, [], settings_mod.EngineSettings(time_zone="UTC"), "tok")
        self.assertIn("Mondays 06:00: why a person chooses it: no event asks for it", said)

    def test_runs_in_offers_the_project_default_and_a_flow_can_go_back_to_it(self):
        C = factory_flow.Change
        defaulted = replace(view(), runs_in_own=False, default_runs_in=("engine",), engine=True, session=False)
        field = next(f for f in ops.flow_fields(defaulted) if f.key == "runs_in")
        self.assertEqual(field.options[0], ("default", "Project default (engine)"))
        self.assertEqual(ops.field_now(defaulted, None, field), ("default", "default"))  # shown as inherited
        with self.assertRaisesRegex(ops.OpError, "nothing changes"):  # saved as it is: it stays on the default
            ops.form_changes(defaulted, "", {"f.runs_in": "default"})
        self.assertEqual(ops.form_changes(defaulted, "", {"f.runs_in": "session"}), [C("", "runs_in", ["session"])])
        own = replace(view(), runs_in_own=True, default_runs_in=("engine",), engine=True, session=True)
        self.assertEqual(ops.field_now(own, None, field), ("both", ""))
        self.assertEqual(ops.form_changes(own, "", {"f.runs_in": "default"}), [C("", "runs_in", None)])  # removed

    def test_a_defaulted_flow_is_offered_only_blocks_that_run_where_the_project_says(self):
        from tempfile import TemporaryDirectory

        from tests.test_flow_engine import make_flow_repo

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = make_flow_repo(Path(tmp.name).resolve())
        (repo / ".factory/blocks/here.toml").write_text(
            'kind = "script"\nname = "Here"\ndoes = "Runs in a session."\nrun = ["true"]\nruns_in = ["session"]\n')
        (repo / ".factory/processes/plain.json").write_text(json.dumps(
            {"name": "Plain", "triggers": [{"manual": True}], "steps": [{"id": "note", "block": "factory:verify"}]}))
        settings = settings_mod.EngineSettings(repos=(str(repo),), time_zone="UTC")

        def offered() -> set[str]:
            git("add", "-A", cwd=repo)
            git("commit", "-q", "-m", "change", cwd=repo)
            git("push", "-q", "origin", "main", cwd=repo)
            return {c.ref for _, found in ops.step_choices(settings, "local/demo", "plain") for c in found}

        under_engine = offered()
        self.assertIn("repo:plan", under_engine)  # it runs in both: offered under the default, the engine
        self.assertNotIn("repo:here", under_engine)  # a session-only block is not
        (repo / ".factory.toml").write_text((repo / ".factory.toml").read_text() + '\n[sdlc]\nruns_in = ["session"]\n')
        self.assertLessEqual({"repo:plan", "repo:here"}, offered())


class ReviseSectionTest(unittest.TestCase):
    """#456 (T12): a human step's Revise on the flow page: on, off, no author and read only, with the defaults its form
    first shows, into the draft as one `set-revise` change."""

    def on(self) -> ops.FlowView:
        """The shared fixture with Revise on: Design revises, then the run goes on from Build."""
        v = view()
        gate = next(x for x in v.plan if x["id"] == "approve")
        gate["exits"] = {"changes": "design", "revise": "revise-approve"}
        v.plan.insert(2, {"id": "revise-approve", "kind": "agent", "name": "Revise the design", "block": "repo:design",
                          "side": True, "resume": "design", "exits": {"ok": "build"}, "face": "agent", "settings": {},
                          "before": [], "after": []})
        v.spend["steps"].append({"id": "revise-approve", "spend": v.spend["steps"][0]["spend"]})
        return v

    def gate(self, v: ops.FlowView) -> dict:
        return next(x for x in v.plan if x["id"] == "approve")

    def picked(self, html: str, name: str) -> str:
        """The option a select of the form shows chosen."""
        select = html[html.index(f'<select name="{name}"'):]
        select = select[:select.index("</select>")]
        return select[select.rindex('<option value="', 0, select.index(" selected>")):].split('"')[1]

    def test_on_shows_who_revises_and_where_the_run_goes_on_ticked(self):
        v = self.on()
        self.assertEqual(pages.revise_fact(v, self.gate(v)), "On: Design revises")
        html = pages.revise_html(v, self.gate(v), "tok")
        self.assertIn('<input type="checkbox" name="on" value="yes" checked> Offer Revise', html)
        self.assertEqual((self.picked(html, "by"), self.picked(html, "then")), ("design", "build"))
        self.assertIn('name="op" value="set-revise"', html)
        self.assertIn(">Add to the draft</button>", html)
        self.assertNotIn('value="revise-approve"', html)  # the side step is never offered as an author or a place
        page = pages.flow_page(settings_mod.EngineSettings(time_zone="UTC"), v, None, form="tok")
        self.assertIn('<span class="sub-title">Revise</span><span class="sub-fact">On: Design revises</span>', page)

    def test_off_is_unticked_with_its_defaults_ready(self):
        v = view()
        self.assertEqual(pages.revise_fact(v, self.gate(v)), "Off")
        html = pages.revise_html(v, self.gate(v), "tok")
        self.assertIn('<input type="checkbox" name="on" value="yes"> Offer Revise', html)
        self.assertIn("A small change goes through Ask for changes.", html)
        # no reviewed file and no report: the step changes go back to, and the decision itself
        self.assertEqual((self.picked(html, "by"), self.picked(html, "then")), ("design", "approve"))

    def test_the_defaults_follow_the_report_and_a_decision_bound_to_the_head(self):
        v = view()
        v.plan.insert(1, {"id": "report", "kind": "agent", "name": "Report", "block": "factory:report", "role": "report",
                          "face": "agent",
                          "settings": {}, "before": [], "after": []})
        html = pages.revise_html(v, self.gate(v), "tok")
        self.assertEqual((self.picked(html, "by"), self.picked(html, "then")), ("design", "report"))
        self.assertNotIn('<option value="report"', html[html.index('name="by"'):html.index('name="then"')])
        v = view()
        v.plan.append({"id": "verify", "kind": "script", "name": "Verify", "block": "factory:verify", "role": "verify",
                       "face": "script", "settings": {}})
        self.gate(v)["binds"] = "head"
        html = pages.revise_html(v, self.gate(v), "tok")
        self.assertEqual((self.picked(html, "by"), self.picked(html, "then")), ("design", "verify"))  # proved again

    def test_with_no_agent_step_before_it_there_is_nobody_to_revise(self):
        v = view()
        v = replace(v, plan=[x for x in v.plan if x["id"] != "design"])
        self.gate(v)["exits"] = {}
        self.assertEqual(pages.revise_fact(v, self.gate(v)), "No agent step before it")
        for form in ("tok", ""):
            html = pages.revise_html(v, self.gate(v), form)
            self.assertEqual(html, '<p class="note">No agent step comes before this one, so there is nobody to '
                                   'revise.</p>')  # nothing to press

    def test_without_the_form_token_it_reads_in_words(self):
        v = self.on()
        self.assertEqual(pages.revise_html(v, self.gate(v), ""),
                         "<p>Design revises, then the run goes on from Build.</p>")
        off = view()
        self.assertEqual(pages.revise_html(off, self.gate(off), ""),
                         '<p class="note">Off: a small change goes through Ask for changes.</p>')
        self.assertNotIn('value="set-revise"', pages.flow_page(settings_mod.EngineSettings(time_zone="UTC"), self.on(),
                                                               None, form=""))

    def test_the_form_comes_back_as_one_change(self):
        v = view()
        self.assertEqual(ops.form_ops(v, "approve", {"op": "set-revise", "on": "yes", "by": "design",
                                                     "then": "approve"}),
                         [factory_flow.SetRevise("approve", "design", "approve")])
        self.assertEqual(ops.form_ops(v, "approve", {"op": "set-revise", "by": "design", "then": "approve"}),
                         [factory_flow.SetRevise("approve", "", "")])  # unticked: off
        with self.assertRaisesRegex(ops.OpError, "choose who revises and where the run goes on"):
            ops.form_ops(v, "approve", {"op": "set-revise", "on": "yes", "by": "", "then": "approve"})


def csp(headers: dict[str, str]) -> dict[str, list[str]]:
    """The policy a page was served with, as a browser reads it: each directive and its values."""
    parts = [d.split() for d in headers["content-security-policy"].split(";") if d.strip()]
    return {name: values for name, *values in parts}


def fold(html: str, summary: str = "Everything else") -> tuple[str, str, str]:
    """What is before, inside and after one <details>, found by its summary; the ones nested in it are inside."""
    start = html.rindex("<details", 0, html.index(summary))
    depth, at = 0, start
    while True:
        opened, closed = html.find("<details", at), html.index("</details>", at)
        if 0 <= opened < closed:
            depth, at = depth + 1, opened + 1
        else:
            depth, at = depth - 1, closed + len("</details>")
            if not depth:
                return html[:start], html[start:at], html[at:]


class InboxRenderTest(unittest.TestCase):
    settings = settings_mod.EngineSettings(time_zone="UTC")
    item = {"run": "demo-1", "project": "demo", "process": "feature", "name": "Feature delivery", "target": "task",
            "subject": "7", "who": "desk", "step": "approve", "step_name": "Approve the design",
            "shows": "the design and its review", "outcomes": ["approved", "changes", "rejected", "timeout"],
            "exits": {}, "executor": "engine", "since": "2026-11-29T10:00:00+00:00", "title": "CSV export <b>",
            "case": {"headline": "Adds a CSV export button", "words": "Nothing is built yet.", "question": "Build it?",
                     "why": "It changes a page.", "unknown": ["How big a file gets"],
                     "options": [{"label": "Approve as written", "effect": "Build starts", "reversible": "yes",
                                  "recommended": True}]}}
    detail = {"outputs": {"kept": [{"name": "context.json", "from": "report", "seq": 3}],
                          "documents": [{"path": "docs/x/design.md", "title": "The export design", "kind": "text"}],
                          "other": 2},
              "views": [{"name": "Risks", "applies": True, "text": "- a <script> risk"}],
              "files": [{"name": "draft.md", "from": "check", "seq": 2, "missing": False,
                         "text": "# The drafted task\n\nthe <script> body"}]}

    def page(self, items, open_="", chosen=None, form="tok"):
        return inbox_pages.inbox_page(self.settings, items, [], form, "", chosen or {}, open_, self.detail)

    def test_a_row_says_what_is_decided_opens_it_and_answers_in_place(self):
        html = self.page([self.item, dict(self.item, run="demo-2", executor="session")])
        self.assertIn('<span class="count">2</span>', html)
        self.assertIn('href="/inbox?open=demo-1.approve"', html)
        self.assertIn('<span class="q-title">CSV export &lt;b&gt;</span>', html)
        self.assertIn("Adds a CSV export button", html)
        self.assertIn("answered in a developer’s session", html)
        self.assertEqual(html.count('action="/act/answer"'), 2)  # a row: approve and changes; the rest on its panel
        self.assertNotIn('<summary>Reject…</summary>', html)  # #456: a row's short set, then the decision
        self.assertIn('<a href="/inbox?open=demo-1.approve">More answers</a>', html)
        narrow = self.page([self.item], chosen={"project": "demo"})
        self.assertIn('name="keep" value="project=demo"', narrow)  # an answer from a row keeps the filter
        self.assertNotIn("context.json", html)
        self.assertIn('<a href="/inbox">Waiting for you</a>', inbox_pages.inbox_html([self.item]))  # elsewhere
        self.assertEqual(inbox_pages.inbox_html([]), "")  # nothing waits: the overview's finding says so
        self.assertIn("Nothing waits for you.", overview.finding(overview.Reads(pages.Live(None, "down")),
                                                                 self.settings, []))
        self.assertIn("by hand", pages.trigger_words(view()))

    def test_a_run_whose_wait_could_not_be_read_is_listed_unknown_with_why_and_offers_no_answer(self):
        unread = {k: self.item[k] for k in ("project", "process", "name", "target", "subject", "step", "step_name",
                                            "executor", "since")} | {"run": "demo-3", "shows": "", "outcomes": [],
                                                                     "exits": {}, "unread": "its checkout is removed"}
        html = self.page([self.item, unread], "demo-3.approve")
        self.assertIn("Whether it waits for you is unknown: its checkout is removed", html)
        self.assertIn("1 decision waits for you", html)  # the unknown one is never counted as one, nor as nothing
        self.assertIn("Whether 1 more run waits for you couldn’t be read.", html)
        self.assertEqual(html.count('action="/act/answer"'), 2)  # only the read decision's row answers
        self.assertNotIn('id="decision"', html)  # opening it opens no panel to answer from
        only = self.page([unread])
        self.assertNotIn("Nothing waits for you", only)
        self.assertIn("Whether 1 run waits for you couldn’t be read.", only)

    def test_the_open_decision_leads_with_the_case_and_folds_the_machines_files(self):
        html = self.page([self.item, dict(self.item, run="demo-2")], "demo-1.approve")
        panel = html[html.index('<aside class="drawer is-open" id="decision"'):]
        order = ["Adds a CSV export button", "Build it?", "Approve as written", "The drafted task",
                 "The export design",
                 "Not known yet", "Risks", "Files the steps kept", "context.json", 'class="panel-foot"']
        self.assertEqual(sorted(order, key=panel.index), order)
        self.assertIn("★ Recommended", panel)
        self.assertIn("a &lt;script&gt; risk", panel)
        self.assertIn("the &lt;script&gt; body", panel)  # what is reviewed is read in the panel, not linked
        self.assertIn('<a href="/changed?run=demo-1&amp;path=docs%2Fx%2Fdesign.md">The export design</a>', panel)
        self.assertEqual(panel.count('action="/act/answer"'), 3)  # approve, changes, reject
        self.assertIn('<textarea required ', panel)
        self.assertIn("<summary>Reject…</summary>", panel)  # a second press
        self.assertIn('name="then" value="demo-2.approve"', panel)  # the next one opens after the answer
        self.assertIn('rel="next" href="/inbox?open=demo-2.approve"', panel)
        self.assertNotIn('action="/act/answer"', self.page([dict(self.item, executor="session")], "demo-1.approve"))

    page_file = {"name": "brief.html", "from": "report", "seq": 3, "missing": False, "text": None, "kind": "page"}
    looks = {"name": "looks.md", "from": "look", "seq": 4, "missing": False, "text": "# The looks", "kind": "text"}
    EXPLAINS = ("You are deciding", "Why this is asked", "What each answer does", "Nothing is built yet.")

    def drawn(self, item=None, files=None, form="tok", **case):
        """The open panel of a decision whose report step made a page."""
        item = item or dict(self.item)
        item = dict(item, case={**item["case"], "finding": "Approve the CSV export.", **case})
        detail = dict(self.detail, files=files or [self.page_file, self.looks])
        html = inbox_pages.inbox_page(self.settings, [item], [], form, "", {}, "demo-1.approve", detail)
        return html[html.index('<aside class="drawer'):]

    def test_a_report_page_is_drawn_under_the_ask_with_the_rest_in_one_fold(self):
        panel = self.drawn()
        before, inside, after = fold(panel)
        order = ["Approve the CSV export.", "Open the page full size", '<iframe class="kept-page"']
        self.assertEqual(sorted(order, key=before.index), order)
        self.assertIn('title="Report page: what you are deciding"', before)
        self.assertIn("has-page", before[:before.index(">")])
        for text in (*self.EXPLAINS, "The looks", "Risks", "context.json", "Open the whole brief", "Open the run"):
            self.assertIn(text, inside)
            self.assertNotIn(text, before + after)
        self.assertIn('class="answers q-acts"', after)
        self.assertEqual(after.count('action="/act/answer"'), 3)
        self.assertNotIn("allow-scripts", panel)
        self.assertNotIn("allow-same-origin", panel)

    def test_with_no_finding_the_ask_is_the_steps_name_and_what_it_shows_is_folded(self):
        before, inside, _ = fold(self.drawn(finding=""))
        self.assertIn('<p class="finding">Approve the design</p>', before)
        self.assertNotIn("Adds a CSV export button", before)  # the summary says what was done, not what is asked
        self.assertIn("<p>The design and its review.</p>", inside)

    def test_a_page_that_was_not_kept_is_said_so_and_nothing_is_folded(self):
        panel = self.drawn(files=[dict(self.page_file, missing=True, seq=0)])
        self.assertIn("Not kept in this run.", panel)
        for gone in ("<iframe", "has-page", "Everything else"):
            self.assertNotIn(gone, panel)

    def test_beside_a_page_the_boxes_link_stays_open_and_a_run_answered_elsewhere_has_no_form(self):
        before, inside, after = fold(self.drawn(dict(self.item, boxes=["Tests cover the change"])))
        self.assertIn("Review and approve…", after)
        self.assertNotIn("Review and approve…", before + inside)
        self.assertNotIn('value="approved"', after)
        before, inside, after = fold(self.drawn(dict(self.item, executor="session")))
        self.assertIn("in a developer’s session", after)
        self.assertNotIn('action="/act/answer"', before + inside + after)
        self.assertEqual((before + inside + after).count("Open the whole brief"), 1)
        self.assertIn("Open the whole brief", inside)
        panel = self.drawn(form="")
        self.assertNotIn('action="/act/answer"', panel)
        self.assertEqual(panel.count("Open the whole brief"), 1)
        self.assertNotIn("panel-foot", panel)

    def test_the_decision_page_draws_the_report_and_folds_the_rest_but_not_a_form(self):
        case = {**self.item["case"], "finding": "Approve the CSV export."}
        b = {**self.item, "written": "no agent", "answer": "x", "case": case, "files": [self.looks, self.page_file],
             "views": [{"id": "risks", "name": "Risks", "group_name": "The change", "applies": True, "text": "- slow"},
                       {"id": "cost", "name": "Cost", "group_name": "Money", "applies": False, "text": ""}],
             "form": {"template": "pr-review", "sections": [{"title": "Verdict", "answer": "Approve."}],
                      "boxes": ["Tests cover the change"]}}
        before, inside, after = fold(inbox_pages.decide_page(self.settings, b, "tok", waiting=True))
        self.assertLess(before.index("Approve the CSV export."), before.index('<iframe class="kept-page"'))
        for text in (*self.EXPLAINS, "Risks", "The looks", "Nothing to show for: Cost."):
            self.assertIn(text, inside)
            self.assertNotIn(text, before + after)
        self.assertIn("Some parts could not be written", before)
        self.assertLess(after.index("Form: pr-review"), after.index('class="card confirm"'))
        self.assertIn('class="actions q-acts"', after)
        self.assertIn('name="box-0"', after)
        nameless = inbox_pages.decide_page(self.settings, dict(b, case={**case, "finding": ""}), "tok", waiting=True)
        before, inside, _ = fold(nameless)
        self.assertIn('<p class="finding">Approve the design</p>', before)
        self.assertIn("<p>The design and its review.</p>", inside)
        plain = inbox_pages.decide_page(self.settings, dict(b, files=[self.looks]), "tok", waiting=True)
        order = ["Some parts could not be written", "Risks", "The looks", "Form: pr-review", "Nothing to show for",
                 'class="card confirm"']
        self.assertEqual(sorted(order, key=plain.index), order)  # with no page, as it always was
        self.assertNotIn("Everything else", plain)

    def test_a_long_queue_can_be_narrowed_and_searched(self):
        items = [dict(self.item, run=f"demo-{n}", step_name="Approve the merge" if n % 3 == 0 else "Approve the design")
                 for n in range(30)]
        html = self.page(items)
        self.assertIn('data-filter=".queue li"', html)
        self.assertIn('href="/inbox?step_name=Approve+the+merge"><span class="menu-tick" aria-hidden="true"></span>'
                      'Approve the merge<span class="note">10</span>', html)  # the list toolbar's Add filter
        self.assertNotIn('data-facet="project"', html)  # one project: nothing to choose
        narrow = self.page(items, chosen={"step_name": "Approve the merge"})
        self.assertEqual(narrow.count('class="queue-row"'), 10)
        self.assertIn('aria-label="Remove filter Decision: Approve the merge"', narrow)  # the filter in use, a tag
        self.assertIn('href="/inbox?step_name=Approve+the+merge&amp;open=demo-0.approve"', narrow)
        self.assertEqual(self.page(items[:1], chosen={"step_name": "Gone"}).count('class="queue-row"'), 1)

    def test_a_step_that_can_be_trusted_says_so_in_its_panel(self):
        trusted = dict(self.item, asks="until-trusted", streak=10)
        html = self.page([trusted], "demo-1.approve")
        self.assertIn("Approved as is 10 times in a row: it can stop asking", html)
        self.assertIn('name="f.trusted_since"', html)
        few = self.page([dict(trusted, streak=3)], "demo-1.approve")  # the record says; the person decides, no count
        self.assertIn("Approved as is 3 times in a row: it can stop asking", few)
        self.assertIn('name="f.trusted_since"', few)
        lost = {"at": "2026-12-01T09:00:00+00:00", "reason": "run r-9 ended failed after this step approved itself",
                "run": "r-9"}
        again = self.page([dict(trusted, streak=0, trust_lost=lost)], "demo-1.approve")
        self.assertIn("Asks again since 2026-12-01: run r-9 ended failed after this step approved itself.", again)

    def test_a_decision_with_a_form_is_approved_on_its_page_with_its_boxes(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        item = {"run": "demo-1", "project": "demo", "process": "feature", "name": "Feature delivery", "target": "task", "subject": "T-7", "who": "desk",
                "step": "approve", "step_name": "Approve", "outcomes": ["approved", "changes", "rejected"],
                "executor": "engine", "since": "2026-11-29T10:00:00+00:00", "boxes": ["Tests cover the change"]}
        html = inbox_pages.inbox_page(settings, [item], [], "tok", open_="demo-1.approve")
        self.assertNotIn('value="approved"', html)  # approved on the decision's page, boxes ticked
        self.assertIn('href="/decide?run=demo-1&amp;step=approve">Review and approve…', html)
        b = {"run": "demo-1", "project": "demo", "process": "feature", "name": "Feature delivery", "target": "task", "subject": "T-7", "who": "desk",
             "executor": "engine", "step": "approve", "step_name": "Approve", "shows": "", "set_name": "Code review",
             "detail": "short", "written": "", "outcomes": ["approved", "changes", "rejected"],
             "answer": "factory engine flow answer demo-1 approve OUTCOME",
             "views": [{"id": "summary", "name": "Summary", "group_name": "The change", "applies": True,
                        "text": "Adds <b>export</b>."},
                       {"id": "cost", "name": "Cost", "group_name": "Judgement and money", "applies": False, "text": ""},
                       {"id": "mockup", "name": "Mockup", "group_name": "The change", "applies": True, "text": "x",
                        "items": [{"name": "m.html", "from": "design", "seq": 1}]},
                       {"id": "documents", "name": "Documents", "group_name": "The change", "applies": True, "text": "x",
                        "items": [{"path": "docs/x/design.md", "title": "The export design", "kind": "text"}]}],
             "files": [{"name": "notes.md", "from": "write", "text": "# Notes", "missing": False, "seq": 1}],
             "form": {"template": "pr-review", "sections": [{"title": "Verdict", "answer": "Approve."}],
                      "boxes": ["Tests cover the change"]}}
        page = inbox_pages.decide_page(settings, b, "tok", waiting=True)
        self.assertIn("Adds &lt;b&gt;export&lt;/b&gt;.", page)  # an agent's words are text, never markup
        self.assertIn("Nothing to show for: Cost.", page)  # said once, not a heading each
        self.assertNotIn("Doesn’t apply to this run.", page)
        self.assertIn('<a href="/changed?run=demo-1&amp;path=docs%2Fx%2Fdesign.md">The export design</a>', page)
        self.assertIn('href="/kept?run=demo-1&amp;seq=1&amp;name=m.html"', page)
        self.assertIn('<input type="checkbox" name="box-0">Tests cover the change', page)
        self.assertIn('name="outcome" value="approved"', page)
        self.assertIn("This run is in a developer’s session", inbox_pages.decide_page(settings, dict(b, executor="session"),
                                                                              "tok", waiting=True))
        self.assertIn("no longer waiting", inbox_pages.decide_page(settings, b, "tok", waiting=False))

    # #456 (T12): a decision with a Revise route, as answer_facts describes it
    revisable = dict(item, outcomes=["approved", "revise", "changes", "rejected", "timeout"], approve_note=True,
                     author="Design", goes_on="Report", goes_to="Design", discuss=True)
    BUTTONS = ('>Approve</button>', "<summary>Approve with a note…</summary>", "<summary>Revise…</summary>",
               'action="/act/discuss"', "<summary>Ask for changes…</summary>", "<summary>Reject…</summary>")

    def foot(self, item) -> str:
        html = self.page([item], "demo-1.approve")
        return html[html.index('<footer class="panel-foot">'):]

    def test_each_decision_offers_the_answers_its_step_takes_in_order(self):
        foot = self.foot(self.revisable)
        self.assertEqual(sorted(self.BUTTONS, key=foot.index), list(self.BUTTONS))  # all of them, in this order
        self.assertIn('name="outcome" value="revise"', foot)
        self.assertIn('<textarea id="note-ok-demo-1" name="note" rows="3">', foot)  # the note is not required
        merge = self.foot(dict(self.revisable, approve_note=False))  # bound to the head: nothing changes after it
        self.assertNotIn("Approve with a note", merge)
        self.assertIn("<summary>Revise…</summary>", merge)
        no_route = self.foot(dict(self.revisable, outcomes=["approved", "changes", "rejected", "timeout"], author=""))
        for gone in ("<summary>Revise…</summary>", 'action="/act/discuss"', 'value="revise"'):
            self.assertNotIn(gone, no_route)
        self.assertIn("<summary>Ask for changes…</summary>", no_route)
        talkless = self.foot(dict(self.revisable, discuss=False))  # a client with no interactive command
        self.assertNotIn('action="/act/discuss"', talkless)
        self.assertIn("<summary>Revise…</summary>", talkless)

    def test_a_row_shows_the_first_answers_then_leads_to_the_rest(self):
        no_route = dict(self.revisable, run="demo-2", outcomes=["approved", "changes", "rejected"])
        html = self.page([self.revisable, no_route])
        rows = html[html.index('class="queue"'):]
        first, second = rows.split('class="queue-row"')[1:3]
        order = [">Approve</button>", "<summary>Revise…</summary>", ">More answers</a>"]
        self.assertEqual(sorted(order, key=first.index), order)
        for rest in ("Approve with a note", "Ask for changes…", 'action="/act/discuss"', "Reject…"):
            self.assertNotIn(rest, first)  # on the decision's panel and page
        order = [">Approve</button>", "<summary>Ask for changes…</summary>", ">More answers</a>"]
        self.assertEqual(sorted(order, key=second.index), order)  # where there is no Revise
        self.assertIn('<a href="/inbox?open=demo-2.approve">More answers</a>', second)

    def test_revise_and_ask_for_changes_say_what_they_do_above_their_box(self):
        effect = inbox_pages.effect
        self.assertEqual(effect(self.revisable, "revise"),
                         "The agent of “Design” changes only this. The run goes on from “Report” and asks you again.")
        self.assertEqual(effect(dict(self.revisable, goes_on=""), "revise"),
                         "The agent of “Design” changes only this. Then you are asked again.")
        self.assertEqual(effect(self.revisable, "changes"),
                         "The work goes back to “Design” and through every step after it. Then you are asked again.")
        self.assertIn("goes back to an earlier step", effect(dict(self.revisable, goes_to=""), "changes"))
        foot = self.foot(self.revisable)
        for outcome in ("revise", "changes"):
            said = f'<p class="note">{effect(self.revisable, outcome)}</p>'
            self.assertLess(foot.index(said), foot.index(f'<textarea required id="note-{outcome}-demo-1"'))

    def test_a_discussion_takes_the_place_of_the_answers_in_both_its_states(self):
        settings = settings_mod.EngineSettings(time_zone="UTC", machine="home-mbp")
        for state, says, more in (
                ("open", "In discussion on home-mbp: exit the session there to go on.", None),
                ("unrecorded", "A discussion left changes that are not recorded yet.",
                 '<code class="cmd">factory engine flow discuss demo-1</code>')):
            with self.subTest(state=state):
                item = dict(self.revisable, discussion=state)
                html = inbox_pages.inbox_page(settings, [item], [], "tok", "", {}, "demo-1.approve", self.detail)
                self.assertEqual(html.count(says), 2)  # its row and its panel
                self.assertNotIn('action="/act/answer"', html)
                self.assertIn('role="status"><strong><span class="mark ', html)  # a word and a shape (a callout)
                page = inbox_pages.decide_page(settings, dict(self.decision, discussion=state), "tok", waiting=True)
                self.assertIn(says, page)
                self.assertNotIn('action="/act/answer"', page)
                if more:
                    for shown in (html, page):
                        self.assertIn(more, shown)
                        self.assertIn('action="/act/discuss"', shown)
                        self.assertIn(">Continue the discussion</button>", shown)
                else:
                    self.assertNotIn('action="/act/discuss"', html + page)

    decision = {**revisable, "shows": "", "written": "", "answer": "factory engine flow answer demo-1 approve OUTCOME",
                "views": [], "files": [], "form": None}

    def test_the_decision_page_keeps_two_boxes_each_sent_with_its_own_answers(self):
        page = inbox_pages.decide_page(self.settings, self.decision, "tok", waiting=True)
        answers = page[page.index('class="decide"'):]
        self.assertIn('>A note for later steps (sent with Approve)</label><textarea id="note-ok-demo-1" '
                      'name="approve_note"', answers)
        self.assertIn('>What to change (sent with Revise or Ask for changes)</label><textarea id="note-demo-1" '
                      'name="note"', answers)
        self.assertIn('<p class="note effect">Revise: the agent of “Design” changes only this.', answers)
        self.assertIn('<p class="note effect">Ask for changes: the work goes back to “Design”', answers)
        self.assertLess(answers.index("</form>"), answers.index('action="/act/discuss"'))  # its own form, after
        merge = inbox_pages.decide_page(self.settings, dict(self.decision, approve_note=False), "tok", waiting=True)
        self.assertNotIn('name="approve_note"', merge)
        no_route = inbox_pages.decide_page(self.settings, dict(self.decision, outcomes=["approved", "changes"]), "tok",
                                           waiting=True)
        self.assertIn("What to change (sent with Ask for changes)", no_route)
        self.assertNotIn('action="/act/discuss"', no_route)
        self.assertNotIn('value="revise"', no_route)
        kept = inbox_pages.decide_page(self.settings, self.decision, "tok", waiting=True,
                                       typed={"note": "Rename <it>", "approve_note": "Mind the docs"},
                                       refused=inbox_pages.CHANGE_WORDS)
        self.assertIn(inbox_pages.CHANGE_WORDS, kept)
        self.assertIn('name="note" rows="3">Rename &lt;it&gt;</textarea>', kept)  # as typed, escaped
        self.assertIn('name="approve_note" rows="3">Mind the docs</textarea>', kept)

    def test_words_in_the_box_the_answer_does_not_send_are_refused_never_dropped(self):
        words = desk_server.answer_words
        with self.assertRaisesRegex(ops.OpError, "You wrote what to change"):
            words({"outcome": "approved", "approve_note": "", "note": "Rename it"})
        for outcome in ("revise", "changes", "rejected"):
            with self.assertRaisesRegex(ops.OpError, "Your words are in the note for later steps"):
                words({"outcome": outcome, "approve_note": "Mind the docs", "note": "Rename it"})
        for outcome in ("revise", "changes"):
            with self.assertRaisesRegex(ops.OpError, "say what to change"):
                words({"outcome": outcome, "approve_note": "", "note": "  "})
            with self.assertRaisesRegex(ops.OpError, "say what to change"):
                words({"outcome": outcome})  # a row's form sends one box
        self.assertEqual(words({"outcome": "approved", "approve_note": " Mind the docs ", "note": ""})["note"],
                         "Mind the docs")
        self.assertEqual(words({"outcome": "revise", "approve_note": "", "note": "Rename it"}),
                         {"outcome": "revise", "note": "Rename it"})
        self.assertEqual(words({"outcome": "approved", "note": "from a row's note box"})["note"], "from a row's note box")

    def test_a_decision_asked_again_leads_with_what_the_revision_did(self):
        revised = {**self.item["case"], "revised": "Shortened the summary."}
        said = "<p>Revised as you asked: Shortened the summary.</p>"
        panel = self.page([dict(self.item, case=revised)], "demo-1.approve")
        self.assertEqual(panel.count(said), 1)
        self.assertLess(panel.index(said), panel.index('<p class="finding"><span class="clamp" title="Adds a CSV export button'))
        before, inside, _ = fold(self.drawn(revised="Shortened the summary."))
        self.assertIn(said, before)  # beside a report page: above the ask
        self.assertLess(before.index(said), before.index('<p class="finding">Approve the CSV export.'))
        self.assertNotIn("Revised as you asked", inside)
        page = inbox_pages.decide_page(self.settings, dict(self.decision, case=revised), "tok", waiting=True)
        self.assertEqual(page.count(said), 1)
        self.assertNotIn("Revised as you asked", self.page([self.item], "demo-1.approve"))  # not asked again

    def test_what_pressing_discuss_did_is_said_with_the_command_to_run(self):
        opened = pages.discuss_notice(True, "home-mbp", "factory engine flow discuss demo-1")
        self.assertIn("Opened on home-mbp: talk to the agent, then exit.", opened)
        self.assertNotIn("<code", opened)
        there = pages.discuss_notice(False, "home-<mbp>", "factory engine flow discuss demo-1")
        self.assertIn("Cannot be opened from here. On home-&lt;mbp&gt;, run:"
                      '<code class="cmd">factory engine flow discuss demo-1</code></div>', there)
        self.assertIn('data-state="degraded"><svg', there)  # a word and a shape, never colour alone
        self.assertIn("<span>Not opened</span>", there)

    def test_the_answer_boxes_are_big_enough_that_a_phone_does_not_zoom(self):
        rule = assets.STYLE[assets.STYLE.index("details.answer textarea,form.decide textarea{"):]
        self.assertIn("font-size:var(--size-input)", rule[:rule.index("}")])
        self.assertIn("--size-input:16px", assets.STYLE)
        self.assertIn('<details class="answer"><summary>Revise…</summary><form', self.foot(self.revisable))
        self.assertIn('<form method="post" action="/act/answer" class="decide">',
                      inbox_pages.decide_page(self.settings, self.decision, "tok", waiting=True))

    def test_what_a_decision_shows_is_picked_in_its_panel(self):
        v = view()
        v.plan[0]["makes"] = ["design.md"]
        catalog = factory_sdlc.load_catalog()
        v = ops.FlowView(**{**v.__dict__, "templates": (("pr-review", "factory", "A verdict."),),
                            "views": tuple((vid, x["name"], x["group"], x["does"]) for vid, x in catalog.views.items()),
                            "review_sets": tuple((sid, r["name"], tuple(r["views"]), r["detail"])
                                                 for sid, r in catalog.review_sets.items())})
        gate = next(x for x in v.plan if x["id"] == "approve")
        gate["sees"] = {"set": "quick", "set_name": "Quick look", "views": ["summary"], "detail": "short", "files": [],
                        "form": ""}
        made = ops.form_changes(v, "approve", {"op": "set-review", "set": "code", "view-summary": "on",
                                               "view-blast_radius": "on", "file-design:design.md": "on",
                                               "detail": "everything", "form": "pr-review"})
        self.assertEqual([(c.key, c.value) for c in made], [("review", {
            "set": "code", "views": ["summary", "blast_radius"], "detail": "everything",
            "files": [{"from": "design", "file": "design.md"}], "form": "pr-review"})])
        same = ops.form_changes(v, "approve", {"op": "set-review", "set": "design", "detail": "short", **{
            f"view-{x}": "on" for x in catalog.review_sets["design"]["views"]}})
        self.assertEqual(same[0].value, {"set": "design"})  # only what differs from the set
        with self.assertRaisesRegex(ops.OpError, "pick a starting set"):
            ops.form_changes(v, "approve", {"op": "set-review", "set": "huge"})
        page = pages.flow_page(settings_mod.EngineSettings(time_zone="UTC"), v, None, form="tok")
        self.assertIn("Quick look, 1 views", page)
        self.assertIn('name="view-blast_radius"', page)
        self.assertIn('name="file-design:design.md"', page)

    def test_a_trusted_block_can_stop_being_trusted_and_says_why_it_asks_again(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        v = view()
        gate = next(x for x in v.plan if x["id"] == "approve")
        gate.update(asks="until-trusted", trusted_since="2026-11-30")
        html = pages.flow_page(settings, v, None, form="tok")
        self.assertIn("Approves itself since 2026-11-30.", html)
        self.assertIn('action="/act/trust-stop"', html)
        self.assertIn("trust-stop", pages.ACTIONS)
        gate["trust_lost"] = {"at": "2026-12-01T09:00:00+00:00", "reason": "stopped by you on the Desk", "run": ""}
        html = pages.flow_page(settings, v, None, form="tok")
        self.assertIn("Asks again since 2026-12-01: stopped by you on the Desk.", html)
        self.assertNotIn('action="/act/trust-stop"', html)


class FlowScheduleTest(unittest.TestCase):
    def test_a_paused_flow_schedule_needs_you_and_its_page_says_so_with_resume(self):
        from datetime import datetime, timezone
        from engine import schedules
        settings = settings_mod.EngineSettings(time_zone="UTC")
        sid = "schedule/demo/flow-nightly-check-1"
        found = ops.flow_schedules("/r/demo", {
            sid: ops.ScheduleView(sid, "demo", "flow-nightly-check-1", True, schedules.NEW_FLOW_NOTE, None, "/r/demo"),
            "schedule/demo/qa": ops.ScheduleView("schedule/demo/qa", "demo", "qa", False, "", None, "/r/demo"),
            "schedule/other/flow-x-0": ops.ScheduleView("schedule/other/flow-x-0", "other", "flow-x-0", False, "", None,
                                                        "/r/other")})  # another checkout's: not this repo's
        self.assertEqual([(f.process, f.index) for f in found], [("nightly-check", 1)])  # a dash in the id is fine
        repo = ops.RepoView("/r/demo", "/r/demo", "demo", flows=found)
        snap = ops.EngineSnapshot(settings, (repo,), (), (), "b1")
        html = overview.needs_html(overview.problems(overview.Reads(pages.Live(snap)), settings, "tok"))
        self.assertIn("<span>Waits for a first run by hand</span></span> <strong>", html)
        self.assertIn("demo · nightly-check</a></strong>", html)
        self.assertIn("flow-run", html)  # Run once now…, through its confirm page
        self.assertIn('name="schedule" value="schedule/demo/flow-nightly-check-1"', html)
        line = pages.schedule_words(list(found), settings, "tok")
        self.assertIn("Schedule paused", line)
        self.assertIn('action="/act/resume"', line)
        running = ops.FlowSchedule("demo", "nightly-check", 1, ops.ScheduleView(
            sid, "demo", "x", False, "", datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc)))
        line = pages.schedule_words([running], settings, "tok")
        self.assertIn("Scheduled", line)
        self.assertIn('action="/act/pause"', line)
        confirm = pages.confirm_flow_run(settings, "demo", "nightly-check", "tok")
        self.assertIn("this spends money", confirm)
        self.assertIn("flow-run", pages.CONFIRM)


class TimingRenderTest(unittest.TestCase):
    """#450: the flow page's "Time and rework", a step's section, the run page's step anchor and reason; every figure
    worked by hand from runs built in memory at fixed times."""

    T0 = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
    KINDS = {"design": "agent", "approve": "human", "build": "agent"}

    def at(self, seconds: float) -> str:
        return (self.T0 + timedelta(seconds=seconds)).isoformat()

    def finished(self, rid: str, start: float, build: float, wait: float) -> runlog.Run:
        """A run whose Build took `build` seconds and whose approval waited `wait` for a person."""
        return runlog.Run(id=rid, project="demo", root="", process="feature", target="task", subject="T-1", who="",
                          session="", executor="engine", billing="plan", started=self.at(start),
                          ended=self.at(start + build + wait), result="ok", steps=[
                              runlog.StepRow(1, "build", 1, self.at(start), self.at(start + build), "ok"),
                              runlog.StepRow(2, "approve", 1, self.at(start + build), self.at(start + build + wait),
                                             "approved", who="desk", person=True)])

    def timed(self, runs: list[runlog.Run], reasons: dict[tuple[str, int], str] | None = None) -> ops.FlowView:
        v = view()
        times = flowstats.measure(runs, self.KINDS, reasons or {})
        v.spend["times"] = times
        for step in v.spend["steps"]:
            step["times"] = times.steps[step["id"]]
        return v

    def enough(self) -> list[runlog.Run]:
        """Three finished runs and one failed: Build 3 × 1200 = 3600 s of 6000 s of step time, waits 3 × 800 = 2400."""
        return [self.finished("a", 0, 1200, 800), self.finished("b", 5000, 1200, 800),
                self.finished("c", 10000, 1200, 800),
                runlog.Run(id="d", project="demo", root="", process="feature", target="task", subject="T-2", who="",
                           session="", executor="engine", billing="plan", started=self.at(20000),
                           ended=self.at(20100), result="failed")]

    def test_flow_page_finding_and_goals(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        lede = pages.flow_page(settings, view(), None).split('<div class="lede">')[1].split("</div>")[0]
        page = pages.flow_page(settings, self.timed(self.enough()), None)
        self.assertEqual(page.split('<div class="lede">')[1].split("</div>")[0], lede)  # the cost finding stays first
        part = page.split("<h2>Time and rework")[1].split("</section>")[0]
        self.assertLess(page.index('class="head-meta"'), page.index("<h2>Time and rework"))
        self.assertLess(page.index("<h2>Time and rework"), page.index('<div class="flowchart">'))
        self.assertIn("Build, an agent step, takes 60% of the time spent in steps over 4 runs so far. "
                      "People&#x27;s waiting is 40% of all step time.", part)
        for key, shown in (("wall", "33 min"), ("finish", "75%"), ("sent-back", "0%")):
            self.assertIn(f'<a href="/runs?project=demo&amp;process=feature&amp;figure={key}">{shown}</a>', part)
        few = pages.flow_page(settings, self.timed(self.enough()[:2]), None)
        self.assertIn("over 2 runs so far.", few)  # however few: it says how many it rests on
        bare = [replace(r, steps=[]) for r in self.enough()]
        self.assertIn("No step time was recorded so far.", pages.flow_page(settings, self.timed(bare), None))
        flow = "feature"
        tracked = (
            ops.GoalView("1", "Faster build", "/backlog?project=demo&task=1",
                         goals.Goal(flow, "build", "took", 5400, 2700), "Build", 4050),
            ops.GoalView("2", "Finish more", "u2", goals.Goal(flow, "", "finish", 0.4, 0.8), "", 0.9),
            ops.GoalView("3", "Quicker runs", "u3", goals.Goal(flow, "", "wall", 2000, 1000), "", 2000),
            ops.GoalView("4", "Fewer sent back", "u4", goals.Goal(flow, "", "sent-back", 0.2, 0.1), "", 0.3),
            ops.GoalView("5", "Answer sooner", "u5", goals.Goal(flow, "approve", "wait", 800, 400), "Human step", None))
        page = pages.flow_page(settings, self.timed(self.enough()), None,
                               goals=(tracked, ("#6 Broken: figure.metric is one of wall",)))
        part = page.split("<h2>Time and rework")[1].split("</section>")[0]
        for words in ("Moved 50% of the way", "Target reached", "Not moved", "Moved the other way", "No figure yet",
                      "median time of Build", "typical wait of Human step", "#6 Broken: figure.metric is one of wall"):
            self.assertIn(words, part)
        self.assertIn('<a href="/backlog?project=demo&amp;task=1">Faster build ↗</a>', part)
        self.assertEqual(part.count('<div class="goal">'), 5)
        self.assertNotIn('class="goal"', page.split("</section>", 1)[1].split('<aside class="drawer"', 1)[1])

    def test_flow_goals_read_the_tasks_projection(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, {"FACTORY_TASKS_DB": str(base / "tasks.db")}))
        block = ('```toml\n[figure]\nflow = "feature"\nstep = "build"\nmetric = "took"\nbaseline = 2400\n'
                 'target = 600\n```')
        Task = tasks_model.Task
        tasks_store.TaskStore().apply("demo", "memory", [
            Task("1", "Faster build", body=block, url="https://example.test/1"),
            Task("2", "Done one", status="done", body=block.replace("2400", "3000")),
            Task("3", "Dropped one", status="dropped", body=block),
            Task("4", "Another flow", body=block.replace('"feature"', '"other"')),
            Task("5", "Broken", body='```toml\n[figure]\nflow = "feature"\nmetric = "speed"\n```'),
            Task("6", "Broken elsewhere", body='```toml\n[figure]\nflow = "other"\nmetric = "speed"\n```'),
            Task("7", "No block")])
        rows, unusable = ops.flow_goals(settings_mod.EngineSettings(), self.timed(self.enough()))
        self.assertEqual(sorted((g.key, g.url, g.step_name, g.now) for g in rows),
                         [("1", "https://example.test/1", "Build", 1200.0),
                          ("2", "/backlog?project=demo&task=2", "Build", 1200.0)])
        self.assertEqual(len(unusable), 1)
        self.assertTrue(unusable[0].startswith("#5 Broken: figure.metric is one of"), unusable)

    def test_step_section(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        runs = self.enough()
        runs[3] = replace(runs[3], steps=[
            runlog.StepRow(1, "build", 1, self.at(20000), self.at(20030), "failed"),
            runlog.StepRow(2, "build", 2, self.at(20030), self.at(20090), "failed")])
        runs.append(replace(self.finished("e", 30000, 600, 100), id="e"))
        runs[4].steps[1] = replace(runs[4].steps[1], result="changes")
        v = self.timed(runs, {("d", 2): "the tests did not pass"})
        page = pages.flow_page(settings, v, None, form="tok")
        build = page.split('id="step-build"')[1].split('<aside class="drawer"')[0]
        section = build.split('<span class="sub-title">Time and rework</span>')[1]
        self.assertLess(build.index("Time and rework"), build.index('<span class="sub-title">Settings'))
        # Build took 30, 60, 600, 1200, 1200, 1200 s: median 900; 2 of its 6 attempts failed
        self.assertIn('<span class="sub-fact">median time 15 min · failed 33%</span>', section)
        for key in ("took", "slowest", "failed", "retried"):
            self.assertIn(f'href="/runs?project=demo&amp;process=feature&amp;figure={key}&amp;step=build"', section)
        self.assertIn("<dt>Slowest</dt>", section)
        self.assertIn('<a href="/run?project=demo&amp;process=feature&amp;id=d#step-2"><code>d</code></a>: '
                      '<span class="clamp" title="the tests did not pass" tabindex="0">the tests did not pass</span>',
                      section)  # the screen clamps a long reason, never a count of characters: all of it is there
        self.assertIn('<code>d</code></a>: <span class="note">no reason recorded</span>', section)
        # the settings that move these and are offered (ops.step_fields)
        self.assertIn("Settings that move these, just below: runs on, extra instructions, must make.", section)
        approve = page.split('id="step-approve"')[1].split('<aside class="drawer"')[0]
        mine = approve.split('<span class="sub-title">Time and rework</span>')[1]
        self.assertIn('<span class="sub-fact">typical wait 13 min · sent back 25%</span>', mine)
        self.assertIn("<dt>Answers</dt><dd>Approved 3 · "
                      '<a href="/runs?project=demo&amp;process=feature&amp;figure=step-sent-back&amp;step=approve">'
                      "Changes asked 1</a> · Rejected 0</dd>", mine)
        self.assertIn("Settings that move these, just below: asks you.", mine)
        design = page.split('id="step-design"')[1].split('<aside class="drawer"')[0]
        self.assertIn("This step has not run so far.", design)
        base = replace(v, project_id="")
        self.assertNotIn("Time and rework", pages.flow_body(settings, base, None, "", []))

    def test_run_page_step_anchor_and_reason(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        v = view()
        run = v.spend["runs"][0]

        def left(seq: int, note: str) -> dict[str, object]:
            return {"seq": seq, "step": "design", "attempt": 1, "base": "a", "after": "a", "head": "", "commit_sha": "",
                    "files": [], "kept": [], "summary": "", "links": [], "note": note}

        run["steps"] = [
            {**run["steps"][0], "seq": 1, "result": "failed", "outputs": left(1, "the tests did not pass")},
            {**run["steps"][0], "seq": 2, "result": "failed", "outputs": None},
            {**run["steps"][0], "seq": 3, "step": "approve", "result": "changes", "person": True,
             "outputs": left(3, "Split the migration out.")},
            {**run["steps"][1], "seq": 4}]
        html = pages.run_page(settings, v, run, [])
        for seq in (1, 2, 3, 4):
            self.assertIn(f'<a id="step-{seq}"></a>{seq}', html)
        self.assertIn('<p class="note">Why: the tests did not pass</p>', html)
        self.assertIn('<p class="note">Why: Split the migration out.</p>', html)
        self.assertEqual(html.count('<p class="note">Why: no reason recorded</p>'), 1)  # the ok step has none

    def test_figures_imports_no_page(self):
        code = ("import sys, engine.desk.figures; "
                "print(sorted(m for m in sys.modules if m.startswith('engine.desk.')))")
        out = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], check=True,
                             capture_output=True, text=True).stdout.strip()
        self.assertEqual(out, "['engine.desk.figures']")
        source = (Path(__file__).resolve().parents[1] / "engine" / "desk" / "figures.py").read_text()
        self.assertNotRegex(source, r"(from|import) engine\.desk")


class RunsPageTest(unittest.TestCase):
    def test_flow_runs_come_first_with_where_they_ran_and_what_started_them(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        done = runlog.Run(id="f-1", project="demo", root="/x", process="feature", target="task", subject="T-7", who="", session="s",
                          executor="session", billing="plan", started="2026-11-29T10:00:00+00:00",
                          ended="2026-11-29T10:04:00+00:00", result="ok")
        waiting = runlog.Run(id="f-2", project="demo", root="/y", process="after", target="project", subject="", who="", session="",
                             executor="engine", billing="plan", started="2026-11-30T09:00:00+00:00", event="pr.merged")
        html = pages.runs_page(settings, [waiting, done])
        self.assertLess(html.index("<h2>Flow runs"), html.index("f-2"))
        self.assertIn('href="/run?project=demo&amp;process=feature&amp;id=f-1">T-7</a>', html)
        self.assertIn("engine · pr.merged", html)
        self.assertIn("Waiting", html)  # an open run with no open step waits for a person
        self.assertIn("4 min", html)
        self.assertIn("No flow has run yet", pages.runs_page(settings, []))

    def test_a_filter_narrows_the_runs_and_the_address_keeps_it(self):
        """#402: the list narrows by flow, project and state, and every choice's address carries the filter."""
        settings = settings_mod.EngineSettings(time_zone="UTC")
        done = runlog.Run(id="f-1", project="demo", root="/x", process="feature", target="task", subject="T-7", who="",
                          session="s", executor="session", billing="plan", started="2026-11-29T10:00:00+00:00",
                          ended="2026-11-29T10:04:00+00:00", result="ok")
        failed = runlog.Run(id="f-3", project="web", root="/z", process="nightly", target="project", subject="",
                            who="", session="", executor="engine", billing="plan",
                            started="2026-11-30T08:00:00+00:00", ended="2026-11-30T08:02:00+00:00", result="failed")
        for args, kept, gone in (({"flow": "feature"}, "id=f-1", "id=f-3"), ({"project": "web"}, "id=f-3", "id=f-1"),
                                 ({"state": "didnt_finish"}, "id=f-3", "id=f-1")):
            html = pages.flow_runs_html([failed, done], settings, args=args)
            self.assertIn(kept, html, args)
            self.assertNotIn(gone, html, args)
            [(key, value)] = args.items()
            self.assertIn(f"/runs?group=flow&amp;{key}={value}", html)  # grouping keeps the filter
        self.assertIn("Flow: feature", pages.runs_page(settings, [failed, done], args={"flow": "feature"}))


class CostsRenderTest(unittest.TestCase):
    def test_the_costs_list_groups_narrows_and_sorts_by_the_address(self):
        """#403: one list of where the spend went, grouped by what it is counted by, narrowed to one kind, sorted."""
        settings = settings_mod.EngineSettings(time_zone="UTC")
        t = {"cost": 30.0, "tokens": 1_500_000, "sessions": 3, "cache_hit": 0.9}
        view = ops.CostsView(days=3, total={**t, "cost": 40.0}, today=5.0, by_day=[("2026-11-30", 40.0)],
                             by_department=[("Engineering", t), ("Upkeep", dict(t, cost=10.0, tokens=9_000_000))],
                             by_project=[("demo", t)], by_model=[("claude-opus-5-5", t)], by_task=[], meters=[])
        grouped = pages.costs_page(settings, view)
        self.assertLess(grouped.index("By department"), grouped.index("By project"))
        self.assertLess(grouped.index('<td class="title">Engineering'), grouped.index('<td class="title">Upkeep'))
        models = pages.costs_page(settings, view, args={"by": "model"})
        self.assertIn('<td class="title">Opus 5.5', models)
        self.assertNotIn('<td class="title">Engineering', models)
        self.assertIn('href="/costs?days=3&amp;sort=tokens&amp;by=model"', models)  # a sort keeps the filter and the window
        by_tokens = pages.costs_page(settings, view, args={"sort": "tokens"})
        self.assertLess(by_tokens.index('<td class="title">Upkeep'), by_tokens.index('<td class="title">Engineering'))

    def test_the_costs_view_keeps_every_group_and_the_list_pages_them(self):
        """No cut is a count: every project, model and task the window spent on is in the view (and the API); the
        Desk's list pages them."""
        from engine.factory import cost as factory_cost, usage as factory_usage
        settings = settings_mod.EngineSettings(time_zone="UTC")
        now = datetime.now(timezone.utc)
        records = [factory_usage.UsageRecord(ts=now, project=f"p{i:02}", department="engineering", agent="claude",
                                             process="", task=f"T-{i}", model="claude-opus-5-5", input_tokens=1,
                                             output_tokens=1, cache_write_tokens=0, cache_read_tokens=0,
                                             cost_usd=float(i + 1), session_id=f"s{i}") for i in range(30)]
        with mock.patch.object(factory_cost, "load", return_value=factory_cost.Settings()), \
                mock.patch.object(factory_cost, "session_records", return_value=records), \
                mock.patch.object(factory_cost, "evaluate", return_value=([], [])):
            view = ops.costs_view(settings)
        self.assertEqual((len(view.by_project), len(view.by_task)), (30, 30))

    def test_the_costs_view_states_the_finding_and_reads_by_day_and_department(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        t = {"cost": 30.0, "tokens": 1_500_000, "sessions": 3, "cache_hit": 0.9}
        view = ops.CostsView(days=3, total={**t, "cost": 40.0}, today=5.0,
                             by_day=[("2026-11-28", 10.0), ("2026-11-29", 0.0), ("2026-11-30", 30.0)],
                             by_department=[("Engineering", t), ("Upkeep", dict(t, cost=10.0))],
                             by_project=[("demo", t)], by_model=[("claude-opus-5-5", t)], by_task=[("demo · T-1", t)],
                             meters=[{"label": "Engineering", "window": "this month", "state": "near", "word": "Near limit",
                                      "shape": "!", "used": "$90", "limit": "$100", "pct": 90.0, "hard": True}])
        html = pages.costs_page(settings, view)
        self.assertIn("agents used <strong>$40</strong> across 3 sessions; <strong>Engineering</strong> took the most, 75%",
                      html)
        self.assertIn('aria-label="Spend per day, 2026-11-28 to 2026-11-30, the most $30"', html)
        self.assertIn("11-28 to 11-30 · most in a day: $30", html)  # ui.bars: the chart's span and peak in words
        self.assertIn("Near limit", html)
        self.assertIn("$90 of $100 · stops runs", html)
        self.assertIn("Opus 5.5", html)
        self.assertIn('href="/costs"', html)
        self.assertNotIn("style=", html)

    def test_costs_count_every_day_spent_until_the_person_picks_a_window(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        now = datetime.now(timezone.utc)
        long_ago = now - timedelta(days=400)

        def spent(at: datetime, usd: float) -> usage_mod.UsageRecord:
            return usage_mod.UsageRecord(at, "demo", "eng", "a", "p", "", "claude-opus-5-5", 1, 1, 0, 0, usd)
        read = [spent(long_ago, 7.0), spent(now, 3.0)]

        def records(cs: Any, since: datetime | None = None, **kw: Any) -> list[usage_mod.UsageRecord]:
            return [r for r in read if since is None or r.ts >= since]
        with mock.patch.object(ops.factory_cost, "load"), \
                mock.patch.object(ops.factory_cost, "evaluate", return_value=(None, [])), \
                mock.patch.object(ops.factory_cost, "session_records", records):
            every = ops.costs_view(settings)
            recent = ops.costs_view(settings, days=30)
        self.assertEqual((every.days, every.total["cost"], every.by_day[0][0]),
                         (None, 10.0, long_ago.strftime("%Y-%m-%d")))  # from the first day anything was spent
        self.assertEqual(len(every.by_day), 401)  # every day of it, the quiet ones too
        self.assertEqual((recent.days, recent.total["cost"], len(recent.by_day)), (30, 3.0, 30))
        html = pages.costs_page(settings, every)
        self.assertIn(f"Since {long_ago.strftime('%Y-%m-%d')} agents used <strong>$10</strong>", html)
        self.assertIn('<a href="/costs" aria-current="true">All</a>', html)
        self.assertIn('<a href="/costs?days=30">30 days</a>', html)
        picked = pages.costs_page(settings, recent, args={"days": "30"})
        self.assertIn("In the last 30 days agents used <strong>$3.00</strong>", picked)
        self.assertIn('<a href="/costs?days=30" aria-current="true">30 days</a>', picked)
        self.assertIn('href="/costs?days=30&amp;by=model"', picked)  # the list's own choices keep the window


class ProjectsListTest(unittest.TestCase):
    def test_the_projects_are_searched_and_grouped_by_the_address(self):
        """#404: a search narrows the projects, a grouping bands them, and each choice's address keeps the other."""
        settings = settings_mod.EngineSettings(time_zone="UTC")
        broken = schedules.Problem("settings", "its settings are refused", "bad key", "Fix .factory.toml")
        shop = ops.RepoView("~/shop", "/r/shop", "acme/shop", processes={"feature": "Feature delivery"})
        site = ops.RepoView("~/site", "/r/site", "acme/site", problem=broken)
        live = pages.Live(ops.EngineSnapshot(settings, (shop, site), (), (), None))
        found = pages.projects(settings, live, {}, {}, args={"q": "feature"})
        self.assertIn('id="repo-acme~shop"', found)
        self.assertNotIn('id="repo-acme~site"', found)
        self.assertIn("Search: feature", found)
        grouped = pages.projects(settings, live, {}, {}, args={"group": "state"})
        self.assertLess(grouped.index("Can’t be read"), grouped.index('id="repo-acme~site"'))
        self.assertLess(grouped.index('id="repo-acme~site"'), grouped.index("No schedule paused"))
        self.assertIn('href="/projects?group=state&amp;sort=flows"', grouped)  # a sort keeps the grouping

    def test_each_repo_card_links_its_processes_or_says_why_not(self):
        repo = ops.RepoView("~/x", "/x", "demo", processes={"feature": "Feature", "doctor": "Doctor"},
                            departments={"feature": "build", "doctor": ""})
        line = pages.processes_html(repo, (("build", "Build"),))  # the count and each department's, to /flows
        self.assertIn('href="/flows?project=demo">2 flows</a>:', line)
        self.assertIn('href="/flows?project=demo&amp;department=build">Build 1</a>', line)
        self.assertIn('href="/flows?project=demo&amp;department=none">No department 1</a>', line)
        none = pages.processes_html(replace(repo, processes={}), ())
        self.assertIn('href="/setup?project=demo">New flow…', none)
        self.assertIn("none yet", none)  # genuinely none: said, with the way to add one
        broken = replace(repo, problem=schedules.Problem("flows", "its flows can't be read", "bad.json", "Fix it."))
        self.assertEqual(pages.processes_html(broken, ()), '<span class="note">not read while its flows can&#x27;t be read '
                                                       '(above)</span>')


class FlowDeskTest(unittest.TestCase, Isolated, Served):
    def setUp(self):
        self.base = self.isolate(self)
        self.repo, self.state, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        add_sdlc(self.repo)
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        self.gh_log = self.base / "gh.log"
        self.gh_log.write_text("")
        env = mock.patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_GH_LOG": str(self.gh_log),
                                           "FACTORY_ENGINE_STATE": str(self.state)})
        env.start()
        self.addCleanup(env.stop)
        for target, name, value in ((usage, "PROJECTS", self.base / "projects"), (usage, "DB", self.base / "usage.db"),
                                    (costconfig, "USER_CONFIG", self.base / "user.toml")):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nserver_port = 1\n')
        self.serve(self)
        self.sign_in()

    def test_the_flow_page_and_a_model_change_through_a_pr(self):
        status, _, body = self.get("/flow?project=local/demo&process=feature")
        self.assertEqual(status, 200, body)
        self.assertIn("<h1>Feature delivery</h1>", body)
        from engine.factory import runlog
        run = runlog.start("local/demo", str(self.repo), "feature", target="task", subject="T-9", session="s-none")
        runlog.begin(run.id, "design")
        runlog.end(run.id, "ok")
        status, _, page = self.get(f"/run?project=local/demo&process=feature&id={run.id}")
        self.assertEqual(status, 200, page)
        self.assertIn("<dt>On</dt><dd><strong>task T-9</strong></dd>", page)
        self.assertEqual(self.get("/run?project=local/demo&process=feature&id=nope")[0], 404)
        self.assertIn("<strong>task is ready</strong>", body)  # the check before Design, in full
        self.assertIn("<code>scripts/ready.sh</code>", body)
        self.assertEqual(self.get("/flow?project=local/demo&process=nope")[0], 404)
        status, headers, script = self.get("/desk.js")  # Esc closes a panel; served by the desk, so the CSP allows it
        self.assertEqual((status, headers["content-type"].split(";")[0]), (200, "text/javascript"))
        self.assertIn('ev.key === "Escape"', script)
        self.assertIn("form[data-dirty]", script)  # a save comes alive once something in its form changes
        self.assertIn("f.dataset.sent", script)  # a change is sent once, and its button says it is working
        self.assertIn('b.setAttribute("aria-busy", "true")', script)
        # the skill, read from the default branch by step, never by path
        status, _, skill = self.get("/skill?project=local/demo&process=feature&step=build")
        self.assertEqual(status, 200, skill)
        self.assertIn("Build it &lt;carefully&gt;.", skill)
        self.assertEqual(self.get("/skill?project=local/demo&process=feature&step=approve")[0], 404)

        def confirm(**fields: str) -> tuple[int, str]:
            status, _, page = self.get("/confirm?" + urlencode({"action": "flow-change", "project": "local/demo",
                                                                "process": "feature", **fields}))
            return status, page
        # refused on the confirm page, with the reason: a model the catalog doesn't know and a change to the value it
        # already has
        for fields, reason in (({"step": "build", "f.model": "gpt"}, "not one of the choices"),
                               ({"step": "build", "f.description": "Build", "f.model": "sonnet"}, "nothing changes")):
            status, page = confirm(**fields)
            self.assertEqual(status, 409, fields)
            self.assertIn(reason, page)
        # two settings at once: before and after, and how it lands; nothing changes yet
        status, page = confirm(step="build", **{"f.model": "haiku", "f.instructions": "Keep it small."})
        self.assertEqual(status, 200, page)
        self.assertIn('<td data-label="Now">Sonnet</td><td data-label="After"><strong>Haiku</strong>', page)
        self.assertIn('<td data-label="Now">none</td><td data-label="After"><strong>Keep it small.</strong>', page)
        self.assertIn("Changes what runs", page)  # instructions change what runs: reviewed as code
        self.assertNotIn('"create"', self.gh_log.read_text())
        light = confirm(step="build", **{"f.model": "haiku"})[1]
        self.assertIn("Settings only", light)
        # confirmed: one PR with only the process file changed, logged, and the page says so
        body = self.follow("flow-change", project="local/demo", process="feature", step="build",
                           **{"f.model": "haiku", "f.instructions": "Keep it small.", "confirmed": "yes"})
        self.assertIn("PR open", body)
        created = [json.loads(line) for line in self.gh_log.read_text().splitlines() if line.startswith('["pr", "create"')]
        self.assertEqual(len(created), 1)
        branch = created[0][5]
        changed = subprocess.run(["git", "diff", "--name-only", "origin/main", f"origin/{branch}"], cwd=self.repo,
                                 capture_output=True, text=True).stdout.split()
        self.assertEqual(changed, [".factory/processes/feature.json"])
        shown = json.loads(subprocess.run(["git", "show", f"origin/{branch}:.factory/processes/feature.json"],
                                          cwd=self.repo, capture_output=True, text=True).stdout)
        self.assertEqual((shown["steps"][2]["model"], shown["steps"][2]["instructions"]), ("haiku", "Keep it small."))
        logged = [json.loads(line) for line in (self.state / ops.ACTIONS_LOG).read_text().splitlines()]
        self.assertEqual((logged[-1]["who"], logged[-1]["action"], logged[-1]["after"]["pr"]),
                         ("desk", "flow-change", "https://github.com/o/demo/pull/7"))
        # a check added and one removed, each through the same confirm page
        status, page = confirm(step="build", op="add-action", phase="before", name="tests pass", how="run",
                               command="make test", blocking="yes", timeout="600")
        self.assertEqual(status, 200, page)
        self.assertIn('<td data-label="Now">none</td><td data-label="After"><strong>tests pass</strong>', page)
        status, page = confirm(step="build", op="remove-action", phase="after", index="0")
        self.assertIn('<td data-label="Now">skills check</td><td data-label="After"><strong>none</strong>', page)
        self.assertEqual(confirm(step="build", op="remove-action", phase="after", index="5")[0], 409)
        # merged, the page reads the new model from the default branch
        git("fetch", "-q", "origin", cwd=self.repo)
        git("merge", "-q", "--ff-only", f"origin/{branch}", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        self.assertIn("on Haiku in its own context", ops_page(self))

    def test_a_kept_file_opens_from_its_runs_record_and_nothing_else(self):
        from engine.factory import outputs
        run = runlog.start("local/demo", str(self.repo), "feature", target="task", subject="T-1", session="s-none")
        row = runlog.begin(run.id, "design")
        runlog.output_begin(run.id, row.seq, "design", 1, "")
        folder = outputs.folder(run.id, "design", 1)
        folder.mkdir(parents=True)
        (folder / "plan.md").write_text("# Plan <b>bold</b>\n")
        (folder / "mockup.html").write_text('<p>mockup</p><img src="shot.png"><script>alert(1)</script>')
        (folder / "shot.png").write_bytes(b"png")
        runlog.output_end(run.id, row.seq, kept=outputs.kept(folder))
        runlog.end(run.id, "ok")
        status, _, body = self.get("/kept?" + urlencode({"run": run.id, "seq": 1, "name": "plan.md"}))
        self.assertEqual(status, 200, body)
        self.assertIn("<h4>Plan &lt;b&gt;bold&lt;/b&gt;</h4>", body)  # a document reads as one, escaped
        status, headers, body = self.get("/kept?" + urlencode({"run": run.id, "seq": 1, "name": "mockup.html"}))
        self.assertEqual(status, 200)
        self.assertTrue(headers["content-security-policy"].startswith("sandbox"), headers)
        self.assertIn('<img src="data:image/png;base64,', body)  # the picture beside it, inlined
        kept = csp(headers)
        self.assertEqual(kept["frame-ancestors"], ["'self'"])
        with mock.patch.object(desk_server.factory_brief, "changed_file", return_value=b"<p>mockup</p>"):
            status, headers, _ = self.get("/changed?" + urlencode({"run": run.id, "path": "docs/x/mockup.html"}))
        self.assertEqual(status, 200)
        changed = csp(headers)
        self.assertFalse([flag for flag in changed["sandbox"] if "popups" in flag], changed)
        for policy in (kept, changed):
            self.assertFalse({"allow-scripts", "allow-same-origin"} & set(policy["sandbox"]), policy)
            self.assertEqual(policy["default-src"], ["'none'"])
        for bad in ({"run": run.id, "seq": 1, "name": "../../runs.db"}, {"run": run.id, "seq": 9, "name": "plan.md"},
                    {"run": "nope", "seq": 1, "name": "plan.md"}):
            self.assertEqual(self.get("/kept?" + urlencode(bad))[0], 404, bad)

    def test_the_flows_of_one_project_share_one_read_of_its_transcripts(self):
        (self.repo / ".factory/processes/caller.json").write_text(json.dumps(
            {"name": "Caller", "runs_in": ["session"], "triggers": [{"manual": True}],
             "steps": [{"id": "last", "block": "factory:verify"}]}))
        git("add", "-A", cwd=self.repo)
        git("commit", "-q", "-m", "a second flow", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        with mock.patch.object(ops, "flow_usage", wraps=ops.flow_usage) as read:
            for process in ("feature", "caller", "feature"):
                self.assertEqual(self.get(f"/flow?project=local/demo&process={process}")[0], 200)
        self.assertEqual([c.args[1:3] for c in read.call_args_list], [("local/demo", None)])  # one read, by the project and window

    def test_a_draft_change_never_reads_the_transcripts_again(self):
        self.assertEqual(self.get("/flow?project=local/demo&process=feature")[0], 200)  # the one slow read
        with mock.patch.object(ops, "flow_usage", side_effect=AssertionError("read again")) as read:
            self.follow("draft-add", project="local/demo", process="feature", step="build", **{"f.model": "haiku"})
            self.follow("draft-undo", project="local/demo", process="feature", index="0")
            self.follow("draft-add", project="local/demo", process="feature", step="build", op="move", to="earlier")
            body = self.follow("draft-discard", project="local/demo", process="feature")
        self.assertEqual(read.call_count, 0)
        self.assertNotIn("not published", body)

    def test_a_draft_gathers_structure_and_settings_then_publishes_as_one_pr(self):
        status, _, page = self.get("/add-step?project=local/demo&process=feature&stage=0")
        self.assertEqual(status, 200, page)
        self.assertIn("<legend>Scripts (", page)
        self.assertIn('value="factory:verify"', page)
        self.assertIn("<legend>You decide (", page)
        # a check added in a new stage, Build moved earlier, a setting: each into the draft, nothing published
        body = self.follow("draft-add", project="local/demo", process="feature", step="", op="insert", block="factory:verify",
                           stage="new", new_stage="Prove", name="Prove it")
        self.assertIn("2 changes not published", body)  # the step, then its new stage
        self.follow("draft-add", project="local/demo", process="feature", step="build", op="move", to="earlier")
        body = self.follow("draft-add", project="local/demo", process="feature", step="build", **{"f.model": "haiku"})
        # the panel the change was made in says so, with the draft's count and Review, not only the bar behind it
        panel = body.split('<aside class="drawer" id="step-build"')[1].split("</aside>")[0]
        self.assertIn("Added to the draft</span></span></strong> Runs on · Build: Sonnet → <strong>Haiku</strong>", panel)
        self.assertIn("4 changes not published", panel)
        self.assertIn('name="action" value="draft-publish"', panel)
        self.assertIn("4 changes not published", body)  # the insert is two: the step, then its stage
        self.assertIn('data-state="draft"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M17 3a2.85 2.85 0 0 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/><path d="m15 5 4 4"/></svg><span>new</span>', body)
        self.assertIn('<span>moved</span></span>', body)
        self.assertIn('<h3 class="fc-stage">Prove', body)
        self.assertNotIn('"create"', self.gh_log.read_text())
        # undo the model change; a refused edit says why and leaves the draft as it was
        body = self.follow("draft-undo", project="local/demo", process="feature", index="3")
        self.assertIn("3 changes not published", body)
        page = self.follow("draft-add", project="local/demo", process="feature", step="design", op="move", to="earlier")
        panel = page.split('<aside class="drawer" id="step-design"')[1].split("</aside>")[0]
        self.assertIn("Not added</span></span></strong> it is the first step already", panel)  # in its own panel
        again = self.get("/flow?project=local/demo&process=feature&done=refused&step=design")[2]
        self.assertNotIn("Not added", again)  # shown once, never read from the URL
        # reviewed, then one PR with the new shape
        status, _, review = self.get("/confirm?action=draft-publish&project=local/demo&process=feature")
        self.assertEqual(status, 200, review)
        self.assertIn("Open a PR for these 3 changes?", review)
        self.assertIn("Changes what runs", review)
        body = self.follow("draft-publish", project="local/demo", process="feature", confirmed="yes")
        self.assertIn("PR open", body)
        self.assertNotIn("not published", body)  # the draft is cleared
        created = [json.loads(line) for line in self.gh_log.read_text().splitlines() if line.startswith('["pr", "create"')]
        branch = created[-1][5]
        shown = json.loads(subprocess.run(["git", "show", f"origin/{branch}:.factory/processes/feature.json"],
                                          cwd=self.repo, capture_output=True, text=True).stdout)
        self.assertEqual([s["id"] for s in shown["steps"]], ["design", "build", "approve", "verify"])
        self.assertEqual(shown["steps"][3], {"id": "verify", "block": "factory:verify", "description": "Prove it",
                                             "stage": "Prove"})
        # discard drops a draft without publishing anything
        self.follow("draft-add", project="local/demo", process="feature", step="approve", **{"f.asks": "never"})
        body = self.follow("draft-discard", project="local/demo", process="feature")
        self.assertNotIn("not published", body)

    def test_a_called_flow_is_moved_and_removed_from_its_first_steps_panel(self):
        script = {"block": "factory:verify"}
        two = {"name": "Two checks", "runs_in": ["session"], "triggers": [{"manual": True}],
               "steps": [{"id": "one", **script}, {"id": "other", **script}]}
        caller = {**two, "name": "Caller", "steps": [{"id": "pair", "block": "factory:flow", "flow": "two"},
                                                     {"id": "suite", "block": "factory:flow", "flow": "test-suite"},
                                                     {"id": "last", **script}]}
        for pid, flow in (("two", two), ("caller", caller)):
            (self.repo / f".factory/processes/{pid}.json").write_text(json.dumps(flow))
        git("add", "-A", cwd=self.repo)
        git("commit", "-q", "-m", "a flow that calls another", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)

        def panel(page: str, step: str) -> str:
            return page.split(f'<aside class="drawer" id="step-{step}"')[1].split("</aside>")[0]

        # a call of the QA flow has its box, and its panel removes the call by the flow's name
        page = self.get("/flow?project=local/demo&process=caller")[2]
        shown = panel(page, "suite.run")
        self.assertIn("Remove Full test suite from the flow", shown)
        self.assertIn('name="step" value="suite"', shown)
        self.assertIn('href="#step-suite.run"', page.split('<div class="flowchart">')[1])
        # a call of two steps is one step of this flow: the first panel says so, the second has no button
        page = self.get("/flow?project=local/demo&process=caller")[2]
        self.assertIn("Remove Two checks (all 2 steps) from the flow", panel(page, "pair.one"))
        self.assertNotIn("Remove", panel(page, "pair.other"))
        # a refused move comes back with the call's id, which no panel has: said at the top of the page
        page = self.follow("draft-add", project="local/demo", process="caller", step="pair", op="move", to="earlier")
        top = page.split('<div class="flowchart">')[0]
        self.assertIn("Not added</span></span></strong> it is the first step already", top)
        # an accepted one is in the draft
        page = self.follow("draft-add", project="local/demo", process="caller", step="pair", op="move", to="later")
        self.assertIn("1 change not published", page)
        self.assertNotIn("Not added", page)
        page = self.follow("draft-add", project="local/demo", process="caller", step="pair", op="remove")
        self.assertIn("2 changes not published", page)
        self.assertNotIn('id="step-pair.one"', page)

    def test_the_flow_page_shows_what_sdlc_check_says_of_it(self):
        """A finding is seen where the flow is managed: the page and the API read it from the one check."""
        (self.repo / ".claude/skills/tidy").mkdir(parents=True)
        (self.repo / ".claude/skills/tidy/SKILL.md").write_text(
            "---\nname: tidy\ndescription: Tidies. Use when asked.\n---\n\nRun `make lint` before you finish.\n")
        (self.repo / ".factory/processes/tidy.json").write_text(json.dumps({
            "name": "Tidy", "runs_in": ["session"], "triggers": [{"manual": True}],
            "steps": [{"id": "tidy", "block": "skill:tidy", "after": [{"name": "lint", "run": "make lint"}]}]}))
        git("add", "-A", cwd=self.repo)
        git("commit", "-q", "-m", "tidy", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        status, _, body = self.get("/flow?project=local/demo&process=tidy")
        self.assertEqual(status, 200, body)
        self.assertIn("says of this flow, as merged", body)
        self.assertIn("which the step&#x27;s after action (lint) already runs", body)
        self.assertEqual(len(ops.flow_view(settings_mod.load(), "local/demo", "tidy").findings["warnings"]), 1)

    def test_add_a_flow_from_the_repos_skills_through_a_preview_and_a_pr(self):
        for skill in ("write-plan", "ship-it"):
            (self.repo / ".claude/skills" / skill).mkdir(parents=True)
            (self.repo / ".claude/skills" / skill / "SKILL.md").write_text(
                f"---\nname: {skill}\ndescription: Does {skill}. Use when asked.\n---\n")
        git("add", "-A", cwd=self.repo)
        git("commit", "-q", "-m", "skills", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        status, _, body = self.get("/setup?project=local/demo")
        self.assertEqual(status, 200, body)
        self.assertIn('<code>write-plan</code></td><td data-label="What it does">Does write-plan.</td>', body)
        self.assertIn("<code>approve</code>", body)
        self.assertIn("<code>factory:skillcheck</code>", body)  # what code can do is a script step (rules §7)
        status, _, body = self.get("/confirm?" + urlencode({"action": "sdlc-init", "project": "local/demo",
                                                           "process": "tidy", "name": "T",
                                                           "steps": "write-plan, factory:skillcheck"}))
        self.assertEqual(status, 200, body)
        self.assertIn("Code: Skillcheck", body)  # a script step, by its block's name
        # a step that is no skill of the repo, and a flow that exists, are refused on the preview
        for steps, process in (("write-plan,nope", "quick"), ("write-plan", "feature")):
            status, _, _ = self.get("/confirm?" + urlencode({"action": "sdlc-init", "project": "local/demo", "process": process,
                                                            "name": "Q", "steps": steps}))
            self.assertEqual(status, 409, steps)
        fields = {"project": "local/demo", "process": "quick", "name": "Quick", "steps": "write-plan, approve, ship-it:haiku"}
        status, headers, _ = self.post("sdlc-init", **fields)
        self.assertEqual(status, 303)
        status, _, body = self.get(headers["location"])
        self.assertIn("Agent, on its own context · Haiku", body)
        # each step is named by its block: the PR step every flow ends with is code opening the PR, not a verify check
        self.assertIn("You decide", body)
        self.assertIn("Code: Open the PR", body)
        self.assertNotIn("[verify] commands", body)
        self.assertNotIn('"create"', self.gh_log.read_text())
        body = self.follow("sdlc-init", confirmed="yes", **fields)
        self.assertIn("PR opened", body)  # on the project's Setup, where the flow will show
        self.assertIn("<title>demo setup · Solo Desk</title>", body)
        self.assertRegex(body, r'aria-current="page">Setup')
        branch = next(json.loads(line)[5] for line in self.gh_log.read_text().splitlines()
                      if line.startswith('["pr", "create"'))
        changed = set(subprocess.run(["git", "diff", "--name-only", "origin/main", f"origin/{branch}"], cwd=self.repo,
                                     capture_output=True, text=True).stdout.split())
        self.assertEqual(changed, {".factory/processes/quick.json"})
        logged = json.loads((self.state / ops.ACTIONS_LOG).read_text().splitlines()[-1])
        self.assertEqual((logged["action"], logged["after"]["steps"]), ("sdlc-init", "write-plan, approve, ship-it:haiku"))


    def test_words_in_the_wrong_box_come_back_on_the_decision_page_as_typed(self):
        """#456 (T12): the server sends `approve_note` with Approve and `note` with the rest; words in the box the
        answer does not send are refused on the same page, both boxes as they were, and the run still waits."""
        run = runlog.start("local/demo", str(self.repo), "feature", target="task", subject="T-9", executor="engine")
        runlog.begin(run.id, "approve")
        sent = {"run": run.id, "step": "approve"}
        for outcome, note, kept, said, box in (
                ("approved", "Rename the <button>", "", inbox_pages.CHANGE_WORDS,
                 'name="note" rows="3">Rename the &lt;button&gt;</textarea>'),
                ("changes", "", "Mind the docs", inbox_pages.NOTE_WORDS,
                 'name="approve_note" rows="3">Mind the docs</textarea>')):
            with self.subTest(outcome=outcome):
                status, _, page = self.post("answer", **sent, outcome=outcome, note=note, approve_note=kept)
                self.assertEqual(status, 409, page)
                self.assertIn(said, page)
                self.assertIn("<span>Not sent</span>", page)
                self.assertIn(box, page)
                self.assertIn('<form method="post" action="/act/answer" class="decide">', page)  # answer it again here
        still = runlog.get(run.id)
        assert still is not None and still.open_step is not None
        self.assertEqual((still.open_step.step, still.open_step.result), ("approve", None))
        self.assertFalse((self.state / ops.ACTIONS_LOG).exists()
                         and "flow-answer" in (self.state / ops.ACTIONS_LOG).read_text())

    def test_what_discuss_did_is_said_from_its_own_answer_never_from_the_url(self):
        self.desk._discussed["feature-7"] = {"opened": False, "machine": "home-mbp",
                                             "command": "factory engine flow discuss feature-7"}
        status, _, page = self.get("/inbox?done=discuss&run=feature-7")
        self.assertEqual(status, 200, page)
        self.assertIn('Cannot be opened from here. On home-mbp, run:<code class="cmd">factory engine flow discuss '
                      'feature-7</code>', page)
        made_up = self.get("/inbox?" + urlencode({"done": "discuss", "run": "other", "command": "rm -rf ~"}))[2]
        self.assertNotIn("Cannot be opened", made_up)
        self.assertNotIn("rm -rf", made_up)

    def test_revise_is_turned_on_into_the_draft_as_one_change(self):
        body = self.follow("draft-add", project="local/demo", process="feature", step="approve", op="set-revise",
                           on="yes", by="design", then="approve")
        self.assertIn("1 change not published", body)
        panel = body.split('<aside class="drawer" id="step-approve"')[1].split("</aside>")[0]
        self.assertIn("Added to the draft", panel)
        self.assertIn('<span class="sub-fact">On: Design revises</span>', panel)

    def test_templates_listed_previewed_and_overridden_through_a_pr(self):
        settings_change_here(self)  # the settings.change run, here: no Temporal server
        status, _, body = self.get("/templates?project=local/demo")
        self.assertEqual(status, 200, body)
        self.assertIn("10 templates, all the factory’s.", body)
        self.assertIn('href="/template?project=local%2Fdemo&amp;name=release-notes"', body)
        status, _, body = self.get("/template?project=local/demo&name=release-notes")
        self.assertEqual(status, 200, body)
        self.assertIn("<strong>Changed</strong> <span class=note>(optional)</span>", body)
        self.assertIn('<code>{"template": "release-notes"}</code>', body)
        self.assertEqual(self.get("/template?project=local/demo&name=nope")[0], 404)
        status, headers, _ = self.post("template-override", project="local/demo", name="release-notes")
        self.assertEqual(status, 303)
        self.assertIn("Override release-notes for demo?", self.get(headers["location"])[2])
        body = self.follow("template-override", confirmed="yes", project="local/demo", name="release-notes")
        self.assertIn("release-notes: the change runs now; its PR is opened in a moment", body)  # never waits on its run
        branch = next(json.loads(line)[5] for line in self.gh_log.read_text().splitlines()
                      if line.startswith('["pr", "create"'))
        changed = set(subprocess.run(["git", "diff", "--name-only", "origin/main", f"origin/{branch}"], cwd=self.repo,
                                     capture_output=True, text=True).stdout.split())
        self.assertEqual(changed, {".factory/templates/release-notes.md"})


def ops_page(case: FlowDeskTest) -> str:
    return case.get("/flow?project=local/demo&process=feature")[2]


if __name__ == "__main__":
    unittest.main()
