"""The desk's Flow page (engine/desk, engine/ops.py over sfactory/flow.py): a process's steps in order with their
settings, actions and spend; a step's model changed through a confirm page into a PR. The repo, its origin, the
transcripts and `gh` are local and synthetic; the engine's Temporal is down, which this page never needs."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from engine import ops
from engine import settings as settings_mod
from engine.desk import pages
from engine.desk.repos import PR, Read
from engine.factory import install
from tests.repo_fixture import git, make_repo
from tests.test_desk import Isolated, Served

usage = sys.modules["sfactory.usage"]
costconfig = sys.modules["sfactory.costconfig"]

BLOCKS = {
    "design.toml": 'kind = "agent"\nname = "Design"\ndoes = "Designs."\nskill = "design-task"\nruns_in = ["session"]\n',
    "build.toml": 'kind = "agent"\nname = "Build"\ndoes = "Builds."\nskill = "implement-feature"\nruns_in = ["session"]\n',
}
FEATURE = {
    "name": "Feature delivery", "runs_in": ["session"], "triggers": [{"manual": {}}],
    "stages": [{"name": "All", "steps": ["design", "approve", "build"]}],
    "steps": [
        {"id": "design", "type": "agent", "block": "repo:design",
         "before": [{"name": "task is ready", "script": "scripts/ready.sh"}]},
        {"id": "approve", "type": "human", "block": "factory:approve"},
        {"id": "build", "type": "agent", "block": "repo:build", "fresh_context": True, "model": "sonnet",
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
                       "isDraft": False} for b in branches]))
elif args[:2] == ["run", "list"]:
    print("[]")
"""


def add_sdlc(repo: Path) -> None:
    for name, text in BLOCKS.items():
        (repo / ".factory/blocks").mkdir(parents=True, exist_ok=True)
        (repo / ".factory/blocks" / name).write_text(text)
    (repo / ".factory/processes").mkdir(parents=True, exist_ok=True)
    (repo / ".factory/processes/feature.json").write_text(json.dumps(FEATURE, indent=2) + "\n")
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
         "model": "sonnet", "settings": {}, "before": [{"name": "task is ready", "script": "scripts/ready.sh"}],
         "after": []},
        {"id": "approve", "kind": "human", "name": "Human step", "asks": "always", "exits": {"changes": "design"},
         "settings": {}},
        {"id": "build", "kind": "agent", "name": "Build", "skill": "implement-feature", "runs": "subagent",
         "model": plan_models, "settings": {"model": {"value": plan_models, "from": "step"}}, "before": [],
         "after": [{"name": "skills check", "run": "make skills-check", "blocking": False}]},
    ]
    return ops.FlowView("demo", "/tmp/demo", "feature", "Feature delivery", "origin/main", plan, {
        "steps": [{"id": "design", "spend": bucket}, {"id": "approve", "spend": bucket}, {"id": "build", "spend": spent}],
        "outside": bucket, "total": spent}, ("opus", "sonnet", "haiku"))


class FlowRenderTest(unittest.TestCase):
    def test_the_steps_show_in_order_with_how_each_runs_its_actions_and_spend(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        html = pages.flow_page(settings, view(), None, form="tok")
        self.assertLess(html.index("Design"), html.index("Human step"))
        self.assertLess(html.index("Human step"), html.index("Build"))
        self.assertIn("in your conversation · on its model", html)
        self.assertIn("model <strong>sonnet</strong>", html)
        self.assertIn("Before: task is ready", html)
        self.assertIn("After: skills check", html)
        self.assertIn("(does not block)", html)
        self.assertIn("1,500</strong> tokens · plan $1.25 · billed $0.50", html)
        self.assertEqual(html.count('<select name="value">'), 1)  # only the step with its own context
        self.assertIn('<option value="sonnet" selected>', html)
        self.assertNotIn("<script", html)

    def test_an_open_pr_replaces_the_menu_and_no_form_means_read_only(self):
        settings = settings_mod.EngineSettings(time_zone="UTC")
        prs = Read((PR(7, "t", "https://x/7", "factory/sdlc-feature-build-model-20261129-1", False),), 0.0)
        html = pages.flow_page(settings, view(), prs, form="tok")
        self.assertIn("PR open", html)
        self.assertNotIn('<select name="value">', html)
        self.assertNotIn("<form", pages.flow_page(settings, view(), None, form=""))


class ProjectsListTest(unittest.TestCase):
    def test_each_repo_card_links_its_processes_or_says_why_not(self):
        repo = ops.RepoView("~/x", "/x", "demo")
        self.assertIn('href="/flow?repo=demo&amp;process=feature"', pages.processes_html(repo, [("feature", "Feature")]))
        self.assertIn("none yet", pages.processes_html(repo, []))
        self.assertIn("could not be read: broken", pages.processes_html(repo, "broken"))


class FlowDeskTest(unittest.TestCase, Isolated, Served):
    def setUp(self):
        self.base = self.isolate(self)
        self.repo, self.state, tmp = make_repo("true")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.environ.pop, "FACTORY_ENGINE_STATE", None)
        add_sdlc(self.repo)
        bin_dir = self.base / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        self.gh_log = self.base / "gh.log"
        self.gh_log.write_text("")
        env = mock.patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_GH_LOG": str(self.gh_log),
                                           "FACTORY_RUNS_DB": str(self.base / "runs.db")})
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
        status, _, body = self.get("/flow?repo=demo&process=feature")
        self.assertEqual(status, 200, body)
        self.assertIn("Feature delivery · demo", body)
        self.assertIn("Before: task is ready", body)
        self.assertEqual(self.get("/flow?repo=demo&process=nope")[0], 404)
        # a conversation step, an unknown model and the model it already has are refused
        for step, value in (("design", "opus"), ("build", "gpt"), ("build", "sonnet")):
            status, _, _ = self.get(f"/confirm?action=sdlc-set&repo=demo&process=feature&step={step}&key=model&value={value}")
            self.assertEqual(status, 409, (step, value))
        # the form goes to the confirm page first; nothing changes yet
        status, headers, _ = self.post("sdlc-set", repo="demo", process="feature", step="build", key="model",
                                       value="haiku")
        self.assertEqual(status, 303)
        self.assertTrue(headers["location"].startswith("/confirm?action=sdlc-set"))
        status, _, body = self.get(headers["location"])
        self.assertIn("sonnet</strong> → <strong>haiku", body)
        self.assertNotIn('"create"', self.gh_log.read_text())  # read-only until confirmed
        # confirmed: a PR with only the process file changed, logged, and the page says so
        body = self.follow("sdlc-set", repo="demo", process="feature", step="build", key="model", value="haiku",
                           confirmed="yes")
        self.assertIn("PR open", body)
        created = [json.loads(line) for line in self.gh_log.read_text().splitlines() if line.startswith('["pr", "create"')]
        self.assertEqual(len(created), 1)
        branch = created[0][5]
        changed = subprocess.run(["git", "diff", "--name-only", "origin/main", f"origin/{branch}"], cwd=self.repo,
                                 capture_output=True, text=True).stdout.split()
        self.assertEqual(changed, [".factory/processes/feature.json"])
        shown = json.loads(subprocess.run(["git", "show", f"origin/{branch}:.factory/processes/feature.json"],
                                          cwd=self.repo, capture_output=True, text=True).stdout)
        self.assertEqual(shown["steps"][2]["model"], "haiku")
        logged = [json.loads(line) for line in (self.state / ops.ACTIONS_LOG).read_text().splitlines()]
        self.assertEqual((logged[-1]["who"], logged[-1]["action"], logged[-1]["before"], logged[-1]["after"]["value"]),
                         ("desk", "sdlc-set", "sonnet", "haiku"))
        # merged, the page reads the new model from the default branch
        git("fetch", "-q", "origin", cwd=self.repo)
        git("merge", "-q", "--ff-only", f"origin/{branch}", cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        self.assertIn("model <strong>haiku</strong>", ops_page(self))


def ops_page(case: FlowDeskTest) -> str:
    case.desk.flow(settings_mod.load(), "demo", "feature", fresh=True)
    return case.get("/flow?repo=demo&process=feature")[2]


if __name__ == "__main__":
    unittest.main()
