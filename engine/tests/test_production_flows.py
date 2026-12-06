"""Flows on production, in the engine: the flows a person may start on an environment (production.flows_on), a
production block run through the Production page's own functions with the safety rule checked when it runs
(activities/flows.py flow_exec), and production's changes sent as events once (engine/watch.py). No Temporal: a
stand-in client keeps what is started."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

from engine import production, watch
from engine.activities import flows as flow_acts
from engine.factory import deploy_model, runlog
from engine.models import EmitResult, FlowRef, FlowStepInput
from engine.readings import Reading, Readings
from tests.repo_fixture import git
from tests.test_actions import PROJECT, Base, Engine
from tests.test_production import Record


def add_flow(repo: Path, pid: str, process: dict[str, Any]) -> None:
    """A flow merged on the project's default branch: what the engine reads."""
    (repo / f".factory/processes/{pid}.json").write_text(json.dumps(process))
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", f"add {pid}", cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)


class WithRecord(Base):
    def setUp(self):
        super().setUp()
        self.record = Record()
        self.record.kept = {"production/eu": [], "production/us": [], "staging/default": []}
        patch = mock.patch.dict(production.RECORDS, {"github-deployments": self.record})
        patch.start()
        self.addCleanup(patch.stop)


class EnvironmentFlowsTest(WithRecord):
    """Each catalog action on an environment whose flow takes it, then each flow of the project's that a person may
    run on it and no action names: generic, with its last run here, and why it can't start, in its place."""

    def flows(self, settings: Any, environment: str = "production") -> dict[str, production.EnvironmentFlow]:
        return {f.name: f for f in production.flows_on(settings, Path(settings.repos[0]), PROJECT, environment)}

    def test_the_actions_and_flows_on_an_environment_each_with_what_it_does(self):
        settings = self.settings()
        found = self.flows(settings)
        self.assertEqual(list(found), ["Write up an incident", "Restart", "Deploy", "Probe"])  # the catalog's order
        self.assertEqual((found["Probe"].action, found["Probe"].flow, found["Probe"].runs_agents), ("env.probe", "probe",
                                                                                                    True))
        self.assertTrue(found["Write up an incident"].touches_production)
        self.assertFalse(found["Restart"].touches_production)
        self.assertEqual(found["Restart"].does, "Restarts it")
        # staging: its Restart is bound to the careful flow; Restart's own flow doesn't take staging
        self.assertEqual(self.flows(settings, "staging")["Restart"].flow, "careful")

    def test_a_new_flow_on_an_environment_shows_with_no_change_to_the_page(self):
        settings = self.settings()
        add_flow(Path(settings.repos[0]), "drain", {
            "name": "Drain traffic", "description": "Moves users off an instance. Then waits.", "runs_in": ["engine"],
            "triggers": [{"manual": True, "on": "environment", "environments": ["production"]}],
            "steps": [{"id": "approve", "block": "factory:approve"}]})
        drain = self.flows(settings)["Drain traffic"]
        self.assertEqual((drain.action, drain.flow, drain.does, drain.refused),
                         (production.RUN_ACTION, "drain", "Moves users off an instance", ""))
        self.assertNotIn("Drain traffic", self.flows(settings, "staging"))  # its filter names production only

    def test_its_last_run_here_and_why_it_cant_start_now(self):
        settings = self.settings(unattended=False)
        done = runlog.start(PROJECT, "/x", "restart", target="environment", subject="production", executor="engine")
        runlog.finish(done.id, "failed")
        open_ = runlog.start(PROJECT, "/x", "restart", target="environment", subject="production",
                             executor="engine")
        found = self.flows(settings)
        restart = found["Restart"]
        self.assertEqual((restart.last_run, restart.last_result), (open_.id, ""))  # the newest: still running
        self.assertIn("restart is still running on environment production", restart.refused)  # already running
        self.assertTrue(found["Probe"].waits_for_spend)  # the switch is off: it starts; its agents wait
        self.assertEqual(found["Probe"].refused, "")
        runlog.finish(open_.id, "failed")
        self.assertEqual(self.flows(settings)["Restart"].last_result, "failed")

    def test_a_record_that_cant_do_what_an_action_needs_refuses_it_in_words(self):
        found = self.flows(self.settings(record="factory-engine"))
        self.assertEqual(found["Deploy"].refused, "its deploy record (factory-engine) can't take a deploy request")

    def test_a_read_that_fails_is_unknown_with_why_never_a_failed_page(self):
        settings = self.settings()
        readings = Readings(background=False)
        with mock.patch.object(production, "flows_on", side_effect=RuntimeError("the run log is locked")):
            got = production.environment_flows(settings, readings, Path(settings.repos[0]), PROJECT, "production")
        self.assertEqual((got.value, got.error), (None, "the run log is locked"))


class ProductionStepTest(WithRecord):
    """A production block in an engine run: the deploy record is asked through the Production page's own functions,
    and only in a run a person started or once a person approved a step of it."""

    def setUp(self):
        super().setUp()
        self.settings_ = self.settings()
        self.repo = Path(self.settings_.repos[0])
        add_flow(self.repo, "guard", {
            "name": "Guard", "runs_in": ["engine"],
            "triggers": [{"manual": True, "on": "environment"}, {"event": "rollout.failed", "on": "environment"}],
            "steps": [{"id": "approve", "block": "factory:approve"},
                      {"id": "hold", "block": "factory:production-pause", "inputs": {"reason": "a bad rollout"}},
                      {"id": "ship", "block": "factory:production-request", "inputs": {"release": {"data": "release"}}},
                      {"id": "go", "block": "factory:production-resume"}]})
        self.engine = Engine()
        self.acts = flow_acts.FlowActivities(self.engine, self.settings_)  # type: ignore[arg-type]

    def step(self, run: runlog.Run, step: str) -> Any:
        ref = FlowRef(repo=str(self.repo), project_id=PROJECT, process="guard")
        return asyncio.run(self.acts.flow_exec(FlowStepInput(ref=ref, run_id=run.id, step=step)))

    def run_of(self, **kw: Any) -> runlog.Run:
        folder = self.base / "run"
        folder.mkdir(exist_ok=True)
        return runlog.start(PROJECT, str(folder), "guard", target="environment", subject="production",
                            executor="engine", data={"release": "abc1234"}, **kw)

    def test_after_a_persons_yes_it_pauses_releases_asks_for_one_and_resumes_as_the_page_does(self):
        run = self.run_of(trigger="event", event="rollout.failed")
        runlog.begin(run.id, "approve")
        runlog.end(run.id, "approved")
        held = self.step(run, "hold")
        self.assertTrue(held.ok, held.message)
        self.assertEqual(self.record.pauses, {"production/eu": "a bad rollout", "production/us": "a bad rollout"})
        refused = self.step(run, "ship")  # a release into a paused environment is refused, as on the page
        self.assertFalse(refused.ok)
        self.assertEqual(self.engine.started, [])
        out = runlog.outputs(run.id)[-1]
        self.assertIn("paused, so its deployer would act on nothing", out["summary"])

    def test_a_release_starts_its_rollout_wave_by_wave_and_is_logged_as_the_flows(self):
        run = self.run_of(trigger="manual", person=True, who="desk")
        runlog.begin(run.id, "approve")
        runlog.end(run.id, "approved")
        runlog.begin(run.id, "hold")
        runlog.end(run.id, "ok")
        shipped = self.step(run, "ship")
        self.assertTrue(shipped.ok, shipped.message)
        [(wid, inp)] = self.engine.started
        self.assertEqual((wid, inp.version, inp.yes), (f"rollout/{PROJECT}/production", "abc1234", 1))
        self.assertIn("flow guard run", inp.by)
        self.assertIn("(desk)", inp.by)
        self.assertTrue(self.step(run, "go").ok)  # nothing paused: resuming is no failure

    def test_without_a_persons_start_or_yes_the_step_fails_saying_why_and_production_is_untouched(self):
        run = self.run_of(trigger="event", event="rollout.failed")
        runlog.begin(run.id, "approve")
        runlog.end(run.id, "approved", auto=True)  # a trusted step that approved itself
        failed = self.step(run, "hold")
        self.assertFalse(failed.ok)
        self.assertEqual(self.record.pauses, {})
        self.assertIn("an event started this run, not a person", runlog.outputs(run.id)[-1]["summary"])


def view(key: str, health: str | None = None, paused: str | None = None, rollouts: list[Any] | None = None,
         error: str = "") -> production.InstanceView:
    env, name = key.split("/")
    inst = mock.Mock(key=key, environment=env)
    inst.name = name
    return production.InstanceView(
        inst, Reading(rollouts or [], error=error),
        Reading(deploy_model.Health(health), error=error) if health else None,
        Reading(paused, error=error) if paused is not None else None)


def failed(rid: str) -> deploy_model.Rollout:
    return deploy_model.Rollout("f" * 40, "2026-12-06T10:00:00+00:00", "failed", says="migration failed", id=rid, pr=7)


class WatchTest(WithRecord):
    """Production's changes as events: once per change, never per read; the first read takes stock; a failed read
    changes nothing; what was seen is kept by the engine, so a restart sends nothing twice."""

    def test_a_change_fires_once_and_a_steady_state_never(self):
        seen: dict[str, Any] = {}
        events, seen = watch.changes([view("production/eu", "healthy", "")], seen)
        self.assertEqual(events, [])  # the first read takes stock
        events, seen = watch.changes([view("production/eu", "down", "")], seen)
        self.assertEqual(events, [("production.down", {"environment": "production", "instance": "eu",
                                                       "health": "down", "was": "healthy", "says": ""})])
        events, seen = watch.changes([view("production/eu", "down", "")], seen)
        self.assertEqual(events, [])  # still down: no news
        events, seen = watch.changes([view("production/eu", "degraded", "")], seen)
        self.assertEqual(events, [])  # better, not worse
        events, seen = watch.changes([view("production/eu", "healthy", "a migration")], seen)
        self.assertEqual([n for n, _ in events], ["release.paused"])
        events, seen = watch.changes([view("production/eu", "degraded", "a migration", [failed("41")])], seen)
        self.assertEqual([(n, d.get("release")) for n, d in events], [("production.degraded", None),
                                                                      ("rollout.failed", "#7")])
        events, seen = watch.changes([view("production/eu", "unknown", "", [failed("41")], error="GitHub is down")],
                                     seen)
        self.assertEqual(events, [])  # a read that failed changes nothing

    def test_kept_by_the_engine_so_the_next_turn_or_a_restart_sends_nothing_twice(self):
        settings = self.settings()  # its restart and watch flows listen for rollout.failed
        sent: list[tuple[str, dict[str, str]]] = []

        async def emit(client: Any, settings_: Any, inp: Any) -> EmitResult:
            sent.append((inp.event, inp.data))
            return EmitResult(started=["flow/x"])

        def turn() -> list[str]:  # a new Readings each turn: what the next minute (or a restarted engine) reads
            with mock.patch.object(flow_acts, "emit", emit):
                return asyncio.run(watch.watch(Engine(), settings, Readings(background=False)))

        self.assertEqual(turn(), [])  # taking stock
        self.record.kept["production/us"] = [failed("51")]
        said = turn()
        self.assertEqual(said, ["local/demo/production/us: rollout.failed, started 1"])
        self.assertEqual(sent[0][1]["environment"], "production")  # `on: environment` runs on it
        self.assertEqual(turn(), [])
        self.assertEqual(turn(), [])
        self.assertEqual(len(sent), 1)
        kept = json.loads((settings.state / "production-events" / "local~demo.json").read_text())
        self.assertEqual(kept["production/us"]["failed"], ["51"])

    def test_no_product_is_read_when_no_flow_listens(self):
        settings = self.settings()
        with mock.patch.object(watch, "listening", return_value=set()), \
                mock.patch.object(production, "read", side_effect=AssertionError("read")):
            self.assertEqual(asyncio.run(watch.watch(Engine(), settings, Readings(background=False))), [])
