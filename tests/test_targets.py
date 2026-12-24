"""What a flow acts on (sfactory/targets.py): the registry, a trigger's `on` and its filter, which flows take a subject,
the bindings by filter value (sfactory/bindings.py), the listeners an event starts on its subject, and the run log's
target, subject, who and hold (sfactory/runlog.py)."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from record_fixture import read_only_record  # noqa: E402
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import bindings, config, flow, runlog, sdlc, stores, targets  # noqa: E402
from sfactory.deploy import records  # noqa: E402
from sfactory.deploy.inventory import Entry  # noqa: E402
from sfactory.deploy.settings import Place  # noqa: E402
from sfactory.tasks.store import TaskStore  # noqa: E402
from test_backlog import TASKS_TOML, task  # noqa: E402
from test_flow import git, make_project  # noqa: E402

DEPLOY = """
[deploy]
record = "{record}"
order = ["staging", "production"]

[deploy.environments.staging]

[deploy.environments.production]
"""
EVENTS = {"rollout.failed", "task.created", "pr.merged"}
RESTART = {"name": "Restart", "runs_in": ["engine"],
           "triggers": [{"manual": True, "on": "environment", "environments": ["production"]},
                        {"event": "rollout.failed", "on": "environment", "environments": ["production"]}],
           "steps": [{"id": "approve", "block": "factory:approve"}]}
TRIAGE = {"name": "Triage", "runs_in": ["engine"],
          "triggers": [{"manual": True, "on": "task", "kinds": ["bug"]}, {"event": "task.created", "on": "task"}],
          "steps": [{"id": "approve", "block": "factory:approve"}]}


class Registry(unittest.TestCase):
    def test_each_target_says_its_subject_filter_port_and_page(self):
        self.assertEqual(targets.KEYS, ("project", "task", "environment"))
        got = {t.key: (t.label, t.data, t.filter, t.port.key if t.port else "", t.page) for t in targets.TARGETS}
        self.assertEqual(got, {"project": ("the project", "", "", "", "/projects"),
                               "task": ("a task", "task", "kinds", "tracker", "/backlog"),
                               "environment": ("an environment", "environment", "environments", "record",
                                               "/production")})
        self.assertEqual(sdlc.ACTION_TARGETS, targets.KEYS)  # the catalog's `on` comes from the registry
        self.assertEqual({t.key: t.exclusive for t in targets.TARGETS},
                         {"project": False, "task": True, "environment": False})  # an incident never blocks a flow
        self.assertEqual((targets.TASK.display("12"), targets.TASK.display("F-1"), targets.ENVIRONMENT.display("eu")),
                         ("#12", "F-1", "eu"))
        self.assertEqual(targets.ENVIRONMENT.url("o/r"), "/production/project?project=o%2Fr")
        self.assertIn("instances", sdlc.ACTION_CHOICES)

    def test_a_needs_names_its_port_by_its_target_else_by_what_it_offers(self):
        self.assertIs(targets.port_of(targets.TASK, "update"), targets.TRACKER)
        self.assertIs(targets.port_of(targets.ENVIRONMENT, "request"), targets.RECORD)
        self.assertIs(targets.port_of(targets.PROJECT, "create"), targets.TRACKER)  # task.create: on the project
        self.assertIsNone(targets.port_of(targets.PROJECT, "fly"))

    def test_a_flow_takes_a_subject_by_a_manual_trigger_on_its_target(self):
        self.assertTrue(targets.takes({"triggers": [{"manual": True, "on": "task"}]}, "task", "bug"))
        self.assertTrue(targets.takes(TRIAGE, "task", "bug"))
        self.assertFalse(targets.takes(TRIAGE, "task", "feature"))  # its kinds leave features out
        self.assertFalse(targets.takes({"triggers": [{"manual": True}]}, "task", "bug"))  # on the project
        self.assertTrue(targets.takes({"triggers": [{"manual": True}]}, "project"))
        self.assertTrue(targets.takes(RESTART, "environment", "production"))
        self.assertFalse(targets.takes(RESTART, "environment", "staging"))
        self.assertFalse(targets.takes({"triggers": [{"event": "rollout.failed", "on": "environment"}]},
                                       "environment", "production"))  # by hand only through a manual trigger
        self.assertFalse(targets.takes(RESTART, "nowhere", "production"))

    def test_a_schedule_on_a_target_runs_on_the_one_subject_it_names(self):
        self.assertEqual(targets.scheduled_on({"schedule": "0 6 * * 1", "on": "environment",
                                               "environments": ["production"]}), ("environment", "production"))
        self.assertEqual(targets.scheduled_on({"schedule": "0 6 * * 1"}), ("project", ""))


class Triggers(unittest.TestCase):
    def problems(self, *triggers: dict) -> list[str]:
        return sdlc._trigger_problems(list(triggers), EVENTS)

    def test_every_trigger_kind_takes_on_and_its_targets_filter(self):
        self.assertEqual(self.problems({"manual": True, "on": "task", "kinds": ["bug"]},
                                       {"manual": True, "on": "environment", "environments": ["production"]},
                                       {"event": "rollout.failed", "on": "environment"},
                                       {"event": "task.created", "on": "task", "kinds": ["feature"]},
                                       {"schedule": "0 6 * * 1", "on": "environment", "environments": ["staging"]},
                                       {"manual": True, "on": "project"}, {"manual": True}), [])

    def test_the_old_tasks_key_is_unknown(self):
        [found] = self.problems({"manual": True, "tasks": {"kinds": ["bug"]}})
        self.assertIn("unknown key `tasks`", found)

    def test_a_filter_belongs_to_its_target_and_is_a_list_of_names(self):
        self.assertIn("unknown key `environments`", " ".join(self.problems({"manual": True, "on": "task",
                                                                             "environments": ["production"]})))
        self.assertIn("unknown key `kinds`", " ".join(self.problems({"manual": True, "kinds": ["bug"]})))
        self.assertIn("`kinds`: a list of names", " ".join(self.problems({"manual": True, "on": "task", "kinds": []})))
        self.assertIn("`on`: one of project, task, environment",
                      " ".join(self.problems({"manual": True, "on": "galaxy"})))

    def test_a_schedule_on_a_target_names_one_subject(self):
        self.assertIn("runs on one: name it", " ".join(self.problems(
            {"schedule": "0 6 * * 1", "on": "environment"})))
        self.assertIn("runs on one: name it", " ".join(self.problems(
            {"schedule": "0 6 * * 1", "on": "environment", "environments": ["staging", "production"]})))
        self.assertIn("can't be named by its `kinds`", " ".join(self.problems(
            {"schedule": "0 6 * * 1", "on": "task", "kinds": ["bug"]})))


class Actions(unittest.TestCase):
    def action(self, **over: object) -> dict:
        return {"name": "Restart", "does": "restarts it", "on": "environment", "flow": "restart", **over}

    def test_an_actions_needs_is_a_capability_of_its_port(self):
        self.assertEqual(sdlc.action_problems(self.action(needs="request")), [])
        self.assertEqual(sdlc.action_problems(self.action(on="project", needs="create")), [])
        self.assertIn("the deploy record (request, pause, join, address)", " ".join(sdlc.action_problems(self.action(needs="create"))))
        self.assertIn("`on` is one of project, task, environment",
                      " ".join(sdlc.action_problems(self.action(on="galaxy"))))

    def test_instances_are_a_choice_for_an_action_on_an_environment_and_data_names_are_kept(self):
        which = {"name": "instance", "label": "Which", "type": "choice", "of": "instances"}
        self.assertEqual(sdlc.action_problems(self.action(inputs=[which])), [])
        self.assertIn("a choice of instances is for an action on environment",
                      " ".join(sdlc.action_problems(self.action(on="task", inputs=[which]))))
        self.assertIn("keeps `environment` for itself", " ".join(sdlc.action_problems(self.action(
            inputs=[{"name": "environment", "label": "Where", "type": "text"}]))))

    def test_the_factory_catalog_and_flows_hold(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(sdlc.check(config.load(root)).errors, [])


class Project(unittest.TestCase):
    """A project with tasks, environments and flows on each: its ports, its bindings and the flows its events start."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        patch = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                             "FACTORY_TASKS_DB": str(self.base / "tasks.db")})
        patch.start()
        self.addCleanup(patch.stop)

    def project(self, record: str = "github-deployments", actions: str = "") -> sdlc.Project:
        repo = make_project(self.base, {"restart": RESTART, "triage": TRIAGE},
                            toml='[verify]\ncommands = ["true"]\n' + DEPLOY.format(record=record))
        (repo / ".factory/tasks.toml").write_text(TASKS_TOML)
        if actions:
            (repo / ".factory/actions.toml").write_text(actions)
        git("add", "-A", cwd=repo)
        git("commit", "-qm", "settings", cwd=repo)
        return sdlc.load(config.load(repo))

    def test_an_environments_port_is_its_deploy_record(self):
        cfg = self.project().cfg
        opened = targets.RECORD.open(cfg, "production")
        self.assertEqual((opened.can, opened.where),
                         (frozenset({"request", "pause", "join"}), "its deploy record (github-deployments)"))
        with self.assertRaisesRegex(targets.TargetError, "names no environment 'qa' \\(it has staging, production\\)"):
            targets.RECORD.open(cfg, "qa")
        self.assertEqual(targets.ENVIRONMENT.find(cfg, "production").value, "production")
        live = [Entry("production", n, Place("machine", {"machine": n}), holder=n, since=str(i))
                for i, n in enumerate(("eu", "us"))] + [Entry("staging", "mini", Place("machine", {"machine": "mini"}))]
        github = records.RECORDS["github-deployments"]
        with mock.patch.object(type(github), "entries", lambda self, root, env: [e for e in live if e.environment == env]):
            self.assertEqual(targets.CHOICE_BY_OF["instances"].options(cfg, "production"), (("eu", "eu"), ("us", "us")))

    def test_a_record_that_takes_no_requests_offers_nothing(self):
        cfg = self.project(record=read_only_record(self)).cfg
        self.assertEqual(targets.RECORD.open(cfg, "production").can, frozenset())

    def test_a_tasks_subject_is_found_in_the_projection_with_its_kind(self):
        cfg = self.project().cfg
        TaskStore().apply(cfg.project, "memory", [task("7", kind="bug", title="Crash")])
        got = targets.TASK.find(cfg, "7")
        self.assertEqual((got.title, got.value), ("Crash", "bug"))
        with self.assertRaisesRegex(targets.TargetError, "no task 8"):
            targets.TASK.find(cfg, "8")

    def test_bindings_key_by_the_targets_filter_value_and_are_checked(self):
        actions = ('[task.start]\nbug = "triage"\nfeature = "triage"\nchore = "review"\n'
                   '[task.create]\nbug = "task-apply"\n')
        project = self.project(actions=actions)
        found = bindings.problems(project.cfg, project)
        self.assertIn("doesn't take feature (a task)", " ".join(found))  # triage takes bugs only
        self.assertIn("`chore` is not one of its kinds (feature, bug)", " ".join(found))
        self.assertIn("an action on the project binds one flow, under `\"*\"`", " ".join(found))
        self.assertFalse(any("[task.start]: flow `triage` doesn't take bug" in p for p in found))

    def test_an_event_starts_a_flow_on_the_subject_its_data_names_when_the_filter_lets_it_in(self):
        project = self.project()

        def on_environments(data):  # the shipped landing flow also starts on it, on the project
            return [heard for heard in flow.listeners(project, "rollout.failed", data) if heard[1] == "environment"]
        self.assertEqual(on_environments({"environment": "production"}), [("restart", "environment", "production")])
        self.assertEqual(on_environments({"environment": "staging"}), [])
        self.assertEqual(on_environments({}), [])  # no subject named: nothing to act on
        self.assertEqual(flow.listeners(project, "task.created", {"task": "7"}), [("triage", "task", "7")])


class StartCheck(Project):
    """Item: every start passes one check (targets.check): the subject exists and the flow takes it."""

    def test_a_missing_environment_or_one_the_flow_doesnt_take_is_refused(self):
        project = self.project()
        cfg, restart = project.cfg, project.processes["restart"]
        self.assertEqual(targets.check(cfg, restart, "restart", "environment", "production").id, "production")
        with self.assertRaisesRegex(targets.TargetError, "names no environment 'qa'"):
            targets.check(cfg, restart, "restart", "environment", "qa")
        with self.assertRaisesRegex(targets.TargetError, "doesn't take an environment \\(staging\\)"):
            targets.check(cfg, restart, "restart", "environment", "staging")
        with self.assertRaisesRegex(targets.TargetError, "names it \\(an environment name\\)"):
            targets.check(cfg, restart, "restart", "environment", "")
        with self.assertRaisesRegex(targets.TargetError, "doesn't take the project"):
            targets.check(cfg, restart, "restart", "project", "")
        with self.assertRaisesRegex(targets.TargetError, "`galaxy` is not a target"):
            targets.check(cfg, restart, "restart", "galaxy", "x")

    def test_a_tasks_kind_must_be_one_the_flow_takes_and_a_schedule_counts_as_by_hand(self):
        project = self.project()
        TaskStore().apply(project.cfg.project, "memory", [task("7", kind="bug"), task("8", kind="feature")])
        triage = project.processes["triage"]
        self.assertEqual(targets.check(project.cfg, triage, "triage", "task", "7").value, "bug")
        with self.assertRaisesRegex(targets.TargetError, "doesn't take a task \\(#8\\)"):
            targets.check(project.cfg, triage, "triage", "task", "8")
        nightly = {"triggers": [{"schedule": "0 6 * * 1", "on": "environment", "environments": ["staging"]}]}
        self.assertIsNotNone(targets.check(project.cfg, nightly, "nightly", "environment", "staging"))  # Run once now
        with self.assertRaises(targets.TargetError):
            targets.check(project.cfg, nightly, "nightly", "environment", "staging", ("manual",))


class FilterValues(Project):
    def test_a_triggers_filter_names_only_what_the_project_has(self):
        project = self.project()
        found = sdlc._trigger_problems([{"manual": True, "on": "environment", "environments": ["prod"]},
                                        {"manual": True, "on": "task", "kinds": ["bug", "chore"]},
                                        {"manual": True, "on": "environment", "environments": ["production"]}],
                                       EVENTS, project.cfg)
        self.assertEqual(found, ["triggers[1]: `environments`: `prod` is not one of the project's (staging, production)",
                                 "triggers[2]: `kinds`: `chore` is not one of the project's (feature, bug)"])
        self.assertEqual(targets.ENVIRONMENT.values(project.cfg), ["staging", "production"])
        self.assertEqual(targets.TASK.values(project.cfg), ["feature", "bug"])


class Busy(unittest.TestCase):
    """One owner of the one-at-a-time rule (runlog.busy), checked with the insert."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(Path(tmp.name) / "state")})
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_task_takes_one_run_at_a_time_whatever_its_flow(self):
        first = runlog.start("o/r", "/x", "review", target="task", subject="7")
        with self.assertRaises(runlog.Busy) as e:
            runlog.start("o/r", "/x", "build", target="task", subject="7")
        self.assertEqual(e.exception.run.id, first.id)
        self.assertIsNotNone(runlog.busy("o/r", "build", "task", "7"))
        runlog.start("o/r", "/x", "build", target="task", subject="8")  # another task: its own
        runlog.finish(first.id, "ok")
        runlog.start("o/r", "/x", "build", target="task", subject="7")

    def test_an_environment_keeps_back_only_the_same_flow(self):
        runlog.start("o/r", "/x", "incident", target="environment", subject="production")
        runlog.start("o/r", "/x", "restart", target="environment", subject="production")  # another flow goes on
        with self.assertRaises(runlog.Busy):
            runlog.start("o/r", "/x", "incident", target="environment", subject="production")

    def test_an_events_run_is_never_kept_back_and_keeps_none_back(self):
        runlog.start("o/r", "/x", "review", target="task", subject="7", trigger="event", event="task.created")
        runlog.start("o/r", "/x", "review", target="task", subject="7", trigger="event", event="task.created")
        runlog.start("o/r", "/x", "review", target="task", subject="7")  # by hand: the events' runs don't count
        self.assertIsNone(runlog.busy("o/r", "review", "task", "7", trigger="event"))

    def test_a_retry_of_the_same_workflow_execution_gets_its_own_run_back(self):
        first = runlog.start("o/r", "", "review", target="task", subject="7", executor="engine", execution="exec-1")
        again = runlog.start("o/r", "", "review", target="task", subject="7", executor="engine", execution="exec-1")
        self.assertEqual(again.id, first.id)  # the attempt that died had recorded it: never Busy on itself
        with self.assertRaises(runlog.Busy) as e:  # another execution on the same task waits
            runlog.start("o/r", "", "review", target="task", subject="7", executor="engine", execution="exec-2")
        self.assertEqual(e.exception.stop_command, f"factory engine flow stop {first.id}")
        mine = runlog.start("o/r", "/x", "notes", target="task", subject="8", executor="session")
        with self.assertRaises(runlog.Busy) as e:
            runlog.start("o/r", "/x", "notes", target="task", subject="8", executor="session")
        self.assertEqual(e.exception.stop_command, f"factory sdlc run stop {mine.id}")

    def test_a_run_keeps_what_started_it_and_who_and_a_refused_one_says_why(self):
        run = runlog.start("o/r", "/x", "qa", trigger="schedule", who="factory")
        got = runlog.get(run.id)
        self.assertEqual((got.trigger, got.who, got.person), ("schedule", "factory", False))
        mine = runlog.get(runlog.start("o/r", "/x", "deploy", who="token:laptop", person=True).id)
        self.assertTrue(mine.person)
        no = runlog.refused("o/r", "nightly", target="project", subject="", who="factory", trigger="schedule",
                            says="the spend switch is off")
        got = runlog.get(no.id)
        self.assertEqual((got.result, got.says, got.trigger, got.ended is not None),
                         ("skipped", "the spend switch is off", "schedule", True))
        with self.assertRaises(runlog.RunLogError):
            runlog.start("o/r", "/x", "qa", trigger="answer")


class RunLog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "runs.db"
        patch = mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(self.db)})
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_run_keeps_its_target_subject_who_workflow_and_hold(self):
        run = runlog.start("o/r", "/x", "restart", target="environment", subject="production", who="token:ops",
                           executor="engine", workflow="flow/o/r/restart/environment-production")
        runlog.hold(run.id, "spend")
        got = runlog.get(run.id)
        self.assertEqual((got.target, got.subject, got.who, got.workflow, got.held, got.about, got.on("task")),
                         ("environment", "production", "token:ops", "flow/o/r/restart/environment-production",
                          "spend", "environment production", ""))
        self.assertEqual(json.loads(json.dumps(got.as_dict()))["subject"], "production")
        runlog.hold(run.id, "")
        runlog.set_subject(run.id, "task", "9")
        self.assertEqual((runlog.get(run.id).held, runlog.get(run.id).on("task")), ("", "9"))
        with self.assertRaises(runlog.RunLogError):
            runlog.hold(run.id, "coffee")

    def test_each_schema_has_its_own_file_and_a_log_of_another_schema_is_left_untouched(self):
        state = self.db.parent / "state"
        state.mkdir()
        old = state / "runs.db"  # schema 1, as older code keeps writing it
        con = sqlite3.connect(old)
        con.execute("CREATE TABLE runs(id TEXT PRIMARY KEY, task TEXT)")
        con.execute("INSERT INTO runs VALUES('old', 'T-1')")
        con.commit()
        con.close()
        before = old.read_bytes()
        with mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(state)}):
            os.environ.pop("FACTORY_RUNS_DB")
            self.assertEqual(runlog.db_path(), state / stores.BY_NAME["runs"].file)
            run = runlog.start("o/r", "/x", "qa")
            self.assertEqual([r.id for r in runlog.recent()], [run.id])
        self.assertEqual(old.read_bytes(), before)  # never renamed, read or written
        self.assertEqual(sorted(p.name for p in state.iterdir() if p.name.startswith("runs.") and
                                p.suffix == ".db"), ["runs.db", stores.BY_NAME["runs"].file])
        con = sqlite3.connect(old)
        self.assertEqual(con.execute("SELECT id, task FROM runs").fetchall(), [("old", "T-1")])
        con.close()

    def test_a_steps_environment_names_the_runs_subject(self):
        run = runlog.start("o/r", "/x", "restart", target="environment", subject="production", data={"action": "x"})
        env = flow._env(runlog.get(run.id), "s", "before", 1)
        self.assertEqual((env["FACTORY_TARGET"], env["FACTORY_SUBJECT"], env["FACTORY_DATA_ENVIRONMENT"],
                          env["FACTORY_DATA_ACTION"]), ("environment", "production", "production", "x"))
        self.assertNotIn("FACTORY_TASK", env)


if __name__ == "__main__":
    unittest.main()
