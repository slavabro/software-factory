"""A catalog action on any target, checked before anything runs (engine/actions.py `plan`): an environment's action
against the project's [deploy] and its record, a task's against its tracker, the flow bound by the target's filter
value, one run per subject, and the spend switch, which holds agent steps and never refuses a run. No Temporal: a
plan starts nothing."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from engine import actions
from engine.factory import runlog, sdlc
from engine.settings import EngineSettings
from tests.repo_fixture import git

PROJECT = "local/demo"
DEPLOY = """
[deploy]
record = "{record}"
order = ["staging", "production"]

[deploy.environments.staging.instances.default]
places = [{{ kind = "machine", machine = "mini" }}]

[deploy.environments.production.instances.eu]
places = [{{ kind = "machine", machine = "eu-1" }}]

[deploy.environments.production.instances.us]
places = [{{ kind = "machine", machine = "us-1" }}]
"""
APPROVE = [{"id": "approve", "block": "factory:approve"}]
FLOWS = {
    "restart": {"name": "Restart", "runs_in": ["engine"], "steps": APPROVE,
                "triggers": [{"manual": True, "on": "environment", "environments": ["production"]}]},
    "careful": {"name": "Careful restart", "runs_in": ["engine"], "steps": APPROVE,
                "triggers": [{"manual": True, "on": "environment"}]},
    "probe": {"name": "Probe", "runs_in": ["engine"], "steps": [{"id": "look", "block": "repo:look"}],
              "triggers": [{"manual": True, "on": "environment"}]},
}
ACTIONS = {  # environment actions, beside the catalog's own
    "env.restart": {"name": "Restart", "does": "restarts it", "on": "environment", "flow": "restart",
                    "inputs": [{"name": "instance", "label": "Instance", "type": "choice", "of": "instances"}]},
    "env.deploy": {"name": "Deploy", "does": "asks for a release", "on": "environment", "flow": "careful",
                   "needs": "request"},
    "env.probe": {"name": "Probe", "does": "looks at it", "on": "environment", "flow": "probe"},
}


def make_repo(base: Path, record: str) -> Path:
    origin, repo = base / "origin.git", base / "demo"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=base)
    git("init", "-q", "-b", "main", str(repo), cwd=base)
    for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git("config", key, value, cwd=repo)
    (repo / ".factory.toml").write_text('\n[agent]\ncommand = ["true"]\n' + DEPLOY.format(record=record))
    (repo / ".factory/processes").mkdir(parents=True)
    for pid, process in FLOWS.items():
        (repo / f".factory/processes/{pid}.json").write_text(json.dumps(process))
    (repo / ".factory/blocks").mkdir()
    (repo / ".factory/blocks/look.toml").write_text('kind = "agent"\nname = "Look"\ndoes = "Looks."\n'
                                                    'skill = "look"\nruns_in = ["engine"]\n')
    (repo / ".claude/skills/look").mkdir(parents=True)
    (repo / ".claude/skills/look/SKILL.md").write_text("---\nname: look\ndescription: x\n---\n")
    (repo / ".factory/actions.toml").write_text('[env.restart]\nstaging = "careful"\n')
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    git("remote", "add", "origin", str(origin), cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)
    return repo


class ActionPlanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                           "FACTORY_RUNS_DB": str(self.base / "runs.db"),
                                           "FACTORY_TASKS_DB": str(self.base / "tasks.db")})
        env.start()
        self.addCleanup(env.stop)
        real = sdlc.load_catalog

        def with_env_actions(*a, **kw):  # noqa: ANN002,ANN003,ANN202
            catalog = real(*a, **kw)
            catalog.actions = {**catalog.actions, **ACTIONS}
            return catalog
        patch = mock.patch.object(sdlc, "load_catalog", with_env_actions)
        patch.start()
        self.addCleanup(patch.stop)

    def settings(self, record: str = "github-deployments", unattended: bool = True) -> EngineSettings:
        repo = make_repo(self.base, record)
        return EngineSettings(repos=(str(repo),), time_zone="UTC", unattended=unattended)

    def test_an_environment_action_runs_its_flow_on_a_named_environment_with_its_instances(self):
        settings = self.settings()
        p = actions.plan(settings, PROJECT, "env.restart", "production", given={"instance": "eu"})
        self.assertEqual((p.refused, p.target, p.subject, p.flow), ("", "environment", "production", "restart"))
        self.assertEqual(p.inputs[0].options, (("eu", "eu"), ("us", "us")))
        refused = actions.plan(settings, PROJECT, "env.restart", "production", given={"instance": "default"})
        self.assertEqual(refused.refused, "Instance: one of eu, us")
        # bound by the environment's name: staging runs the careful flow
        self.assertEqual(actions.plan(settings, PROJECT, "env.restart", "staging").flow, "careful")
        self.assertIn("acts on an environment: name it", actions.plan(settings, PROJECT, "env.restart").refused)

    def test_an_environment_the_deploy_section_lacks_is_refused(self):
        p = actions.plan(self.settings(), PROJECT, "env.restart", "qa")
        self.assertEqual(p.refused, "local/demo's [deploy] names no environment 'qa' (it has staging, production)")

    def test_a_flow_that_doesnt_take_the_environment_is_refused(self):
        p = actions.plan(self.settings(), PROJECT, "env.restart", "staging", flow="restart")
        self.assertIn("flow `restart` doesn't take an environment (staging)", p.refused)

    def test_needs_is_checked_against_the_environments_record(self):
        self.assertEqual(actions.plan(self.settings(), PROJECT, "env.deploy", "production").refused, "")

    def test_a_record_that_takes_no_requests_refuses_what_needs_one(self):
        p = actions.plan(self.settings(record="factory-engine"), PROJECT, "env.deploy", "production")
        self.assertEqual(p.refused, "its deploy record (factory-engine) can't take a deploy request")

    def test_a_task_action_needs_the_tracker_an_environment_action_does_not(self):
        settings = self.settings()
        self.assertIn("no task 7", actions.plan(settings, PROJECT, "task.start", "7").refused)
        self.assertIn("keeps no tasks in a tracker yet",
                      actions.plan(settings, PROJECT, "task.create", given={"title": "x"}).refused)
        self.assertEqual(actions.plan(settings, PROJECT, "env.restart", "production").refused, "")

    def test_one_run_per_subject_at_a_time(self):
        settings = self.settings()
        runlog.start(PROJECT, "/x", "careful", target="environment", subject="production", executor="engine")
        busy = actions.plan(settings, PROJECT, "env.restart", "production")
        self.assertIn("careful is running on production", busy.refused)
        self.assertIn("one run on an environment at a time", busy.refused)
        self.assertEqual(actions.plan(settings, PROJECT, "env.restart", "staging").refused, "")

    def test_the_spend_switch_off_holds_agent_steps_and_refuses_nothing(self):
        settings = self.settings(unattended=False)
        p = actions.plan(settings, PROJECT, "env.probe", "production")
        self.assertEqual((p.refused, p.spends, p.spend_switch, p.held_for_spend), ("", True, False, True))
        light = actions.plan(settings, PROJECT, "env.restart", "production")
        self.assertFalse(light.held_for_spend)  # no agent step: nothing to hold

    def test_the_workflow_key_is_the_subject(self):
        p = actions.plan(self.settings(), PROJECT, "env.restart", "production")
        self.assertEqual(actions.workflow_key(p), "environment-production")


if __name__ == "__main__":
    unittest.main()
