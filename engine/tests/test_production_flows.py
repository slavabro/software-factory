"""Flows on production, in the engine: the flows a person may start on an environment (production.flows_on), a
production block run through the Production page's own functions with the safety rule checked when it runs
(activities/flows.py flow_exec), and production's changes sent as events once (engine/watch.py). No Temporal: a
stand-in client keeps what is started."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from temporalio.service import RPCError, RPCStatusCode

from engine import production, watch
from engine.activities import flows as flow_acts
from engine.factory import deploy_model, runlog
from engine.models import EmitResult, FlowRef, FlowStepInput, RolloutCheck
from engine.workflows.rollout import rollout_id
from engine.readings import Reading, Readings
from engine.settings import EngineSettings
from tests.repo_fixture import git, read_only_record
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
        self.record.members = {"production": ["eu", "us"], "staging": ["default"]}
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
        self.assertEqual((restart.running_run, restart.running_name), (open_.id, "Restart"))  # linked, by its name
        self.assertNotIn(open_.id, restart.refused)  # no run id as text
        self.assertTrue(found["Probe"].waits_for_spend)  # the switch is off: it starts; its agents wait
        self.assertEqual(found["Probe"].refused, "")
        runlog.finish(open_.id, "failed")
        self.assertEqual(self.flows(settings)["Restart"].last_result, "failed")

    def test_a_record_that_cant_do_what_an_action_needs_refuses_it_in_words(self):
        found = self.flows(self.settings(record=read_only_record(self)))
        self.assertEqual(found["Deploy"].refused, "its deploy record (read-only) can't take a deploy request")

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
        runlog.end(run.id, "approved", who="desk", person=True)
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
        runlog.end(run.id, "approved", who="desk", person=True)
        runlog.begin(run.id, "hold")
        runlog.end(run.id, "ok")
        shipped = self.step(run, "ship")
        self.assertTrue(shipped.ok, shipped.message)
        [(wid, inp)] = self.engine.started
        # a flow's request is no person's yes to the first wave: the rollout's own gates still ask
        self.assertEqual((wid, inp.version, inp.yes), (f"rollout/{PROJECT}/production", "abc1234", 0))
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
         error: str = "", rollouts_error: str = "") -> production.InstanceView:
    env, name = key.split("/")
    inst = mock.Mock(key=key, environment=env)
    inst.name = name
    return production.InstanceView(
        inst, Reading(None if rollouts_error else (rollouts or []), error=rollouts_error or error),
        Reading(deploy_model.Health(health), error=error) if health else None,
        Reading(paused, error=error) if paused is not None else None)


def failed(rid: str, version: str = "f" * 40) -> deploy_model.Rollout:
    return deploy_model.Rollout(version, "2026-12-06T10:00:00+00:00", "failed", says="migration failed", id=rid, pr=7)


T0 = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
KEPT = timedelta(days=EngineSettings().retention_days)  # the retention: how far back a rollout is news and remembered


def minutes(n: float) -> datetime:
    return T0 + timedelta(minutes=n)


def deployed(rid: str, started: datetime) -> deploy_model.Rollout:
    return deploy_model.Rollout("a" * 40, started.isoformat(), "deployed", id=rid)


class AtT0(datetime):
    """The turn's clock: a turn of `watch` reads the time once, and the tests' rollouts are dated by T0, never by today."""

    @classmethod
    def now(cls, tz: Any = None) -> Any:
        return T0


class WatchTest(WithRecord):
    """Production's changes as events: once per change, never per read; each kind takes stock on its first good
    read; a worse health counts once two reads agree; a cool-down per instance and kind; none while the last one's
    run is open; kept by the engine, so the next turn or a restart sends nothing twice, and what wasn't sent is sent
    again under the same id."""

    def setUp(self):
        super().setUp()

        async def none(client: Any, project: str, environment: str) -> Any:
            return None  # no rollout runs: none asked anything
        for patch in (mock.patch.object(production, "rollout_run", none), mock.patch.object(watch, "datetime", AtT0)):
            patch.start()
            self.addCleanup(patch.stop)

    def turns(self, *views: list[Any], quiet: Any = None) -> list[list[str]]:
        state: dict[str, Any] = {}
        out = []
        for i, v in enumerate(views):
            events, state = watch.changes(v, state, minutes(i), KEPT, quiet or (lambda e, env: False))
            out.append([e["event"] for e in events if e.get("flows", True)])  # what starts flows
        return out

    def test_a_steady_change_fires_once_and_a_single_bad_read_never(self):
        eu = "production/eu"
        self.assertEqual(self.turns([view(eu, "healthy", "")], [view(eu, "down", "")], [view(eu, "down", "")],
                                    [view(eu, "down", "")], [view(eu, "healthy", "")], [view(eu, "down", "")],
                                    [view(eu, "healthy", "")]),
                         [[], [], ["production.down"], [], [], [], []])

    def test_a_flapping_health_check_starts_nothing(self):
        eu = "production/eu"
        flaps = [[view(eu, s, "")] for s in ("healthy", "down", "degraded", "down", "degraded", "down")]
        self.assertEqual(self.turns(*flaps), [[]] * 6)

    def test_every_change_is_told_when_it_happens_and_no_timer_keeps_one_quiet(self):
        # Events fire on a change of state (debounced by agreeing reads), never on a clock: a second fall after a
        # recovery is a change like the first, and starts flows like it.
        eu = "production/eu"
        reads = [[view(eu, s, "")] for s in ("healthy", "down", "down", "healthy", "healthy", "down", "down")]
        self.assertEqual(sum(self.turns(*reads), []),
                         ["production.down", "production.recovered", "production.down"])

    def test_every_healthy_rollout_is_told_once_whatever_came_before_it(self):
        # The lane records a change's rollout on this event: each deployed rollout is news, not only the first after
        # one that failed; one superseded before a turn saw it deployed is still told (it went out healthy).
        eu = "production/eu"
        good = [deploy_model.Rollout("a" * 40, "2026-12-06T11:00:00+00:00", "deployed", id=str(n)) for n in (42, 43, 44)]
        gone = replace(good[0], outcome="superseded")
        self.assertEqual(self.turns([view(eu, rollouts=[])], [view(eu, rollouts=[good[0]])],
                                    [view(eu, rollouts=[good[1], gone])], [view(eu, rollouts=[good[1], gone])],
                                    [view(eu, rollouts=[failed("45"), good[1], gone])],
                                    [view(eu, rollouts=[good[2], failed("45"), good[1], gone])]),
                         [[], ["rollout.succeeded"], ["rollout.succeeded"], [], ["rollout.failed"],
                          ["rollout.succeeded"]])
        self.assertEqual(self.turns([view(eu, rollouts=[good[0]])]), [[]])  # the first read takes stock

    def test_what_it_remembers_is_every_rollout_told_inside_the_retention_however_many_go_by(self):
        # Each failed rollout is told once, however many come; what is kept to tell that is every rollout told that
        # started inside the retention (`retention_days`), not the last read's window and not a count.
        eu = "production/eu"
        days = KEPT.days
        many = [replace(failed(str(n)), started=(T0 + timedelta(days=n - 2 * days)).isoformat()) for n in range(1, 2 * days + 1)]
        state: dict[str, Any] = {}
        told = []
        for n in range(len(many) + 1):
            shown = many[:n][::-1][:8]  # the record's newest few
            now = T0 + timedelta(days=n - 2 * days)
            events, state = watch.changes([view(eu, rollouts=shown)], state, now, KEPT, lambda e, env: False)
            told += [e["event"] for e in events]
        self.assertEqual(told, ["rollout.failed"] * len(many))
        inside = {watch._key(r) for r in many if datetime.fromisoformat(r.started) >= T0 - KEPT}
        self.assertEqual(set(state["seen"][eu]["told"]), inside)  # bounded by the retention
        self.assertNotIn("failed", state["seen"][eu])  # the last window is no longer what it remembers

    def test_the_same_rollout_read_twice_or_twice_in_one_read_is_one_event(self):
        eu = "production/eu"
        one = deployed("42", minutes(-30))
        self.assertEqual(self.turns([view(eu, rollouts=[])], [view(eu, rollouts=[one])], [view(eu, rollouts=[one])]),
                         [[], ["rollout.succeeded"], []])
        self.assertEqual(self.turns([view(eu, rollouts=[])], [view(eu, rollouts=[one, one])]), [[], ["rollout.succeeded"]])

    def test_two_rollouts_told_out_of_the_order_they_started_are_both_sent(self):
        # The later-told one started earlier (a record that lists a slow rollout after a quick one): an id is news, a
        # start time is no mark that skips it.
        eu = "production/eu"
        quick, slow = deployed("43", minutes(-10)), deployed("42", minutes(-60))
        self.assertEqual(self.turns([view(eu, rollouts=[])], [view(eu, rollouts=[quick])], [view(eu, rollouts=[quick, slow])]),
                         [[], ["rollout.succeeded"], ["rollout.succeeded"]])

    def test_a_read_that_widens_sends_no_rollout_told_before(self):
        # The engine switch of 26 Dec: the record listed only the newest few, then, at a switch, its whole history (it
        # could not find where to stop). Every rollout it lists was told when it came: none is sent again.
        eu = "production/eu"
        hundred = [deployed(str(n), minutes(n - 200)) for n in range(100)]
        state: dict[str, Any] = {}
        sent = []
        for n in range(len(hundred) + 1):
            events, state = watch.changes([view(eu, rollouts=hundred[:n][::-1][:3])], state, minutes(n - 100), KEPT)
            sent += [e["id"] for e in events]
        self.assertEqual(len(sent), 100)  # each told once as it came (the first read, of none, took stock)
        events, state = watch.changes([view(eu, rollouts=hundred[::-1])], state, minutes(1), KEPT)  # widened
        self.assertEqual(events, [])
        new = deployed("100", minutes(1))
        events, state = watch.changes([view(eu, rollouts=[new, *hundred[::-1]])], state, minutes(2), KEPT)
        self.assertEqual([e["id"] for e in events], ["rollout.succeeded:production/eu:100"])

    def test_an_older_engines_memory_seeds_what_was_told_and_a_rollout_new_at_the_upgrade_is_sent_once(self):
        eu = "production/eu"
        told, new = deployed("41", minutes(-60)), deployed("42", minutes(-1))
        older = {"seen": {eu: {"healthy": ["41"], "failed": [], "outcomes": {"41": "deployed"}}}, "looks": []}
        events, state = watch.changes([view(eu, rollouts=[new, told])], older, minutes(0), KEPT)
        self.assertEqual([e["id"] for e in events], ["rollout.succeeded:production/eu:42"])  # in the first read: sent
        self.assertEqual(set(state["seen"][eu]["told"]), {"41", "42"})
        self.assertNotIn("healthy", state["seen"][eu])
        events, _ = watch.changes([view(eu, rollouts=[new, told])], state, minutes(1), KEPT)
        self.assertEqual(events, [])  # once
        events, state = watch.changes([view(eu, rollouts=[new, told])], {}, minutes(0), KEPT)
        self.assertEqual(events, [])  # an instance with neither memory never read rollouts: it takes stock
        self.assertEqual(set(state["seen"][eu]["told"]), {"41", "42"})

    def test_the_read_at_the_upgrade_sends_none_of_the_history_an_older_engine_had_passed(self):
        # The upgrade to this build is itself an engine switch: the record's read widens to the whole history while the
        # older engine's memory holds its last window (3 ids). What ended before that window's newest started was past
        # when it was written: none of it is sent. A rollout that ended after that start was not yet told: sent once.
        eu = "production/eu"
        history = [replace(deployed(str(n), minutes(n * 10 - 1000)), ended=minutes(n * 10 - 995).isoformat())
                   for n in range(100)]
        late = replace(deployed("50b", minutes(-520)), ended=minutes(-5).isoformat())  # slow: ended after the window's
        older = {"seen": {eu: {"healthy": ["97", "98", "99"], "failed": [], "outcomes": {}}}, "looks": []}
        events, state = watch.changes([view(eu, rollouts=[*history[::-1], late])], older, minutes(0), KEPT)
        self.assertEqual([e["id"] for e in events], ["rollout.succeeded:production/eu:50b"])
        self.assertEqual(len(state["seen"][eu]["told"]), 101)
        events, _ = watch.changes([view(eu, rollouts=[*history[::-1], late])], state, minutes(1), KEPT)
        self.assertEqual(events, [])

    def test_a_start_with_no_zone_is_utc_and_ages_out_like_any_other(self):
        eu = "production/eu"
        naive = deploy_model.Rollout("a" * 40, minutes(-1).replace(tzinfo=None).isoformat(), "deployed", id="41")
        events, state = watch.changes([view(eu, rollouts=[])], {}, minutes(0), KEPT)
        events, state = watch.changes([view(eu, rollouts=[naive])], state, minutes(1), KEPT)
        self.assertEqual([e["id"] for e in events], ["rollout.succeeded:production/eu:41"])  # sent once
        events, state = watch.changes([view(eu, rollouts=[naive])], state, minutes(2), KEPT)
        self.assertEqual(events, [])
        events, state = watch.changes([view(eu, rollouts=[naive])], state, minutes(0) + KEPT, KEPT)
        self.assertEqual((events, state["seen"][eu]["told"]), ([], {}))  # past the retention: not news, not kept

    def test_a_start_that_cannot_be_read_is_kept_never_dropped(self):
        eu = "production/eu"
        unread = deploy_model.Rollout("a" * 40, "sometime on Tuesday", "deployed", id="41")
        events, state = watch.changes([view(eu, rollouts=[])], {}, minutes(0), KEPT)
        events, state = watch.changes([view(eu, rollouts=[unread])], state, minutes(1), KEPT)
        self.assertEqual([e["id"] for e in events], ["rollout.succeeded:production/eu:41"])  # news, once
        far = minutes(0) + 10 * KEPT
        events, state = watch.changes([view(eu, rollouts=[unread])], state, far, KEPT)
        self.assertEqual((events, list(state["seen"][eu]["told"])), ([], ["41"]))  # kept: never sent twice

    def test_an_older_engines_told_id_gone_from_the_read_is_kept_from_now_then_dropped(self):
        eu = "production/eu"
        older = {"seen": {eu: {"healthy": ["40"], "failed": ["39"], "outcomes": {}}}, "looks": []}
        events, state = watch.changes([view(eu, rollouts=[])], older, minutes(0), KEPT)
        self.assertEqual(events, [])  # seeded, not sent
        self.assertEqual(state["seen"][eu]["told"], {"39": minutes(0).isoformat(), "40": minutes(0).isoformat()})
        events, state = watch.changes([view(eu, rollouts=[])], state, minutes(0) + KEPT - timedelta(minutes=1), KEPT)
        self.assertEqual(set(state["seen"][eu]["told"]), {"39", "40"})
        events, state = watch.changes([view(eu, rollouts=[])], state, minutes(1) + KEPT, KEPT)
        self.assertEqual(state["seen"][eu]["told"], {})  # dropped after the retention, counted from when it was seeded

    def test_a_rollout_older_than_the_retention_is_not_news_and_is_dropped(self):
        eu = "production/eu"
        recent, old = deployed("41", minutes(-1)), deployed("40", T0 - KEPT - timedelta(minutes=1))
        events, state = watch.changes([view(eu, rollouts=[recent])], {}, minutes(0), KEPT)
        events, state = watch.changes([view(eu, rollouts=[recent, old])], state, minutes(1), KEPT)
        self.assertEqual(events, [])  # older than the retention: not news
        self.assertEqual(set(state["seen"][eu]["told"]), {"41"})  # nor kept
        events, state = watch.changes([view(eu, rollouts=[recent])], state, minutes(0) + KEPT + timedelta(minutes=1), KEPT)
        self.assertEqual((events, state["seen"][eu]["told"]), ([], {}))  # a told id past the retention is dropped
        self.assertEqual(watch.stores.path(Path("/s"), "production-events").name, "production-events.v2")  # no new version

    def test_no_new_event_while_the_last_ones_run_is_open_there(self):
        eu = "production/eu"
        self.assertEqual(self.turns([view(eu, "healthy", "", [])], [view(eu, "healthy", "", [failed("41")])],
                                    quiet=lambda e, env: e == "rollout.failed" and env == "production"),
                         [[], []])

    def test_each_kind_takes_stock_on_its_first_good_read(self):
        eu = "production/eu"
        history = [failed("41"), failed("40")]
        # the record unreadable at first, readable next: its history is taken stock of, not sent
        self.assertEqual(self.turns([view(eu, "healthy", "", rollouts_error="GitHub is down")],
                                    [view(eu, "healthy", "", history)],
                                    [view(eu, "healthy", "", history)]),
                         [[], [], []])
        self.assertEqual(self.turns([view(eu, "healthy", "", [])], [view(eu, "healthy", "a migration", [failed("41")])]),
                         [[], ["release.paused", "rollout.failed"]])

    def test_a_failed_rollout_without_a_record_id_is_known_by_its_release_and_start(self):
        eu = "production/eu"
        self.assertEqual(self.turns([view(eu, rollouts=[failed("", "a" * 40)])],
                                    [view(eu, rollouts=[failed("", "b" * 40), failed("", "a" * 40)])]),
                         [[], ["rollout.failed"]])

    def turn(self, settings: Any, sent: list[Any], fail: bool = False) -> list[str]:
        async def emit(client: Any, settings_: Any, inp: Any) -> EmitResult:
            if fail:
                raise RuntimeError("the engine isn't answering")
            sent.append((inp.event, inp.id, inp.data))
            return EmitResult(started=["flow/x"])

        with mock.patch.object(flow_acts, "emit", emit):  # a new Readings: the next minute, or a restarted engine
            return asyncio.run(watch.watch(Engine(), settings, Readings(background=False)))

    def test_kept_by_the_engine_so_the_next_turn_or_a_restart_sends_nothing_twice(self):
        settings = self.settings()  # its restart and watch flows listen for rollout.failed
        sent: list[Any] = []
        self.assertEqual(self.turn(settings, sent), [])  # taking stock
        self.record.kept["production/us"] = [failed("51")]
        self.assertEqual(self.turn(settings, sent), ["local/demo/production/us: rollout.failed, started 1"])
        self.assertEqual(sent[0][2]["environment"], "production")  # `on: environment` runs on it
        self.assertEqual(self.turn(settings, sent), [])
        self.assertEqual(len(sent), 1)
        path = watch.state_path(settings, PROJECT)
        self.assertEqual(list(json.loads(path.read_text())["seen"]["production/us"]["told"]), ["51"])
        self.assertFalse(path.with_name(path.name + ".tmp").exists())  # written whole, then moved into place

    def test_an_event_not_sent_is_sent_next_turn_under_the_same_id(self):
        settings = self.settings()
        sent: list[Any] = []
        self.turn(settings, sent)
        self.record.kept["production/us"] = [failed("51")]
        said = self.turn(settings, sent, fail=True)
        self.assertIn("rollout.failed not sent yet: the engine isn't answering", said[0])
        self.assertEqual(len(list(flow_acts.owed_folder(settings).glob("*.json"))), 1)  # the one outbox keeps it
        self.assertNotIn("unsent", json.loads(watch.state_path(settings, PROJECT).read_text()))
        self.turn(settings, sent)
        self.assertEqual([(e, i) for e, i, _ in sent], [("rollout.failed", "rollout.failed:production/us:51")])
        self.assertEqual(list(flow_acts.owed_folder(settings).glob("*.json")), [])

    def test_an_older_engines_unsent_news_moves_to_the_outbox_once_and_is_sent(self):
        settings = self.settings()
        sent: list[Any] = []
        self.turn(settings, sent)  # taking stock
        path = watch.state_path(settings, PROJECT)
        kept = json.loads(path.read_text())
        old = {"id": "rollout.failed:production/us:50", "event": "rollout.failed", "at": "2026-12-01T08:00:00+00:00",
               "data": {"environment": "production", "instance": "us", "release": "50"}}
        path.write_text(json.dumps({**kept, "unsent": [old]}))  # as an engine before the one outbox left it
        self.turn(settings, sent)
        self.assertEqual([i for _, i, _ in sent], ["rollout.failed:production/us:50"])
        self.assertNotIn("unsent", json.loads(path.read_text()))  # moved once
        self.turn(settings, sent)
        self.assertEqual(len(sent), 1)  # never twice

    def test_an_unreadable_record_is_set_aside_said_once_and_stock_taken_again(self):
        settings = self.settings()
        sent: list[Any] = []
        self.turn(settings, sent)
        path = watch.state_path(settings, PROJECT)
        path.write_text("{half a fi")
        self.record.kept["production/us"] = [failed("51")]
        self.assertEqual(self.turn(settings, sent), [])  # taking stock again: nothing sent
        self.assertEqual(len(watch.findings(settings, PROJECT)), 1)
        self.assertIn("couldn't be read", watch.findings(settings, PROJECT)[0])
        self.assertEqual(self.turn(settings, sent), [])

    def test_no_product_is_read_when_no_flow_listens_and_its_record_takes_no_requests(self):
        settings = self.settings()
        with mock.patch.object(watch, "listening", return_value=set()), \
                mock.patch.object(self.record, "can", frozenset({"pause"})), \
                mock.patch.object(production, "read", side_effect=AssertionError("read")):
            self.assertEqual(asyncio.run(watch.watch(Engine(), settings, Readings(background=False))), [])

    def look(self, settings: Any, engine: Any) -> list[str]:
        with mock.patch.object(flow_acts, "emit", side_effect=AssertionError("no flow listens: nothing is sent")):
            return asyncio.run(watch.watch(engine, settings, Readings(background=False)))

    def test_a_record_that_takes_requests_is_held_for_its_rollouts_though_no_flow_listens(self):
        # A rollout reads what the feed holds, never the record itself: each instance's rollouts by their id, its
        # debounced health, its pause.
        settings = self.settings()
        with mock.patch.object(watch, "listening", return_value=set()):
            self.look(settings, Engine())
            self.record.kept["production/us"] = [failed("51")]
            self.look(settings, Engine())
        self.assertEqual(watch.held(settings, PROJECT, "production/us", "51"),
                         RolloutCheck(outcome="failed", health="unchecked"))
        self.assertEqual(watch.held(settings, PROJECT, "production/eu", "51").outcome, "none")  # not its rollout
        self.assertEqual(watch.held(settings, PROJECT, "production/nowhere", "51").outcome, "none")  # not read yet

    def test_an_asked_rollout_the_record_no_longer_lists_is_read_by_its_id(self):
        # A deployer given more deployments than the record lists while a rollout waits: its id is read by itself.
        from engine.models import RolloutProgress
        settings = self.settings()
        self.record.by_id = {"99": deploy_model.Rollout("a" * 40, "2026-12-06T09:00:00+00:00", "deployed", id="99")}

        async def running(client: Any, project: str, environment: str) -> Any:
            return (RolloutProgress(version="a" * 40, by="desk", doing="deploying", asked={"production/us": "99"})
                    if environment == "production" else None)
        with mock.patch.object(watch, "listening", return_value=set()), \
                mock.patch.object(production, "rollout_run", running):
            self.record.kept["production/us"] = [failed(str(n)) for n in range(8)]
            self.look(settings, Engine())
        self.assertEqual(watch.held(settings, PROJECT, "production/us", "99").outcome, "deployed")
        self.assertEqual(watch.held(settings, PROJECT, "production/eu", "99").outcome, "none")  # not asked there

    def test_a_change_to_what_is_held_tells_that_environments_rollout_to_look_once(self):
        settings = self.settings()
        engine = Engine()
        with mock.patch.object(watch, "listening", return_value=set()):
            self.look(settings, engine)  # taking stock
            engine.signalled.clear()
            self.record.kept["production/us"] = [failed("51")]
            self.look(settings, engine)
            self.look(settings, engine)  # nothing changed since: no look
        self.assertEqual(engine.signalled, [(rollout_id(PROJECT, "production"), "look")])

    def test_a_look_not_sent_is_sent_next_turn_and_one_with_no_rollout_there_is_dropped(self):
        settings = self.settings()

        class Down(Engine):
            def get_workflow_handle(self, workflow_id: str) -> Any:
                async def signal(name: Any, *_: Any) -> None:
                    raise RPCError("the engine isn't answering", RPCStatusCode.UNAVAILABLE, b"")
                return SimpleNamespace(signal=signal)

        class NoRollout(Engine):
            def get_workflow_handle(self, workflow_id: str) -> Any:
                async def signal(name: Any, *_: Any) -> None:
                    raise RPCError("workflow not found", RPCStatusCode.NOT_FOUND, b"")
                return SimpleNamespace(signal=signal)

        engine = Engine()
        with mock.patch.object(watch, "listening", return_value=set()):
            self.look(settings, engine)
            self.record.kept["production/us"] = [failed("51")]
            said = self.look(settings, Down())
            self.assertIn("production: look not sent yet", said[0])
            engine.signalled.clear()
            self.look(settings, engine)
            self.assertEqual(engine.signalled, [(rollout_id(PROJECT, "production"), "look")])
            self.record.kept["production/us"] = [failed("52"), failed("51")]
            self.look(settings, NoRollout())  # nothing waits there: dropped
            engine.signalled.clear()
            self.look(settings, engine)
        self.assertEqual(engine.signalled, [])


class SentOnceTest(Base):
    """An event sent again under its id starts each listening flow once: Temporal refuses the second start."""

    def test_the_same_id_starts_a_flow_once(self):
        from temporalio.exceptions import WorkflowAlreadyStartedError

        from engine.models import EmitInput
        settings = self.settings()

        class Once(Engine):
            async def start_workflow(self, fn: Any, inp: Any, id: str, **kw: Any) -> None:  # noqa: A002
                if any(i == id for i, _ in self.started):
                    raise WorkflowAlreadyStartedError(id, "FlowWorkflow")
                self.policy = kw.get("id_reuse_policy")
                self.started.append((id, inp))

        engine = Once()
        ev = EmitInput(event="rollout.failed", repo=settings.repos[0], data={"environment": "production"}, id="x:1")
        first = asyncio.run(flow_acts.emit(engine, settings, ev))  # type: ignore[arg-type]
        again = asyncio.run(flow_acts.emit(engine, settings, ev))  # type: ignore[arg-type]
        self.assertEqual(first.started, again.started)
        self.assertEqual(len(engine.started), len(first.started))
        self.assertEqual(engine.policy.name, "REJECT_DUPLICATE")


class PersonOnlyTest(Base):
    """Production changed directly, and a decision's yes, are a person's: a script's token, or the CLI inside a flow
    step, is refused."""

    def test_the_production_actions_refuse_a_script(self):
        from engine import api
        settings = self.settings()
        ctx = api.Ctx(settings, "token:ci", lambda op: self.fail("nothing reaches the engine"), person=False)
        for action in ("production-deploy", "production-approve", "production-rollback", "production-pause",
                       "production-resume"):
            with self.assertRaisesRegex(api.Refused, "only a person changes production directly"):
                api.run(api.ACTIONS[action], ctx, {"project": PROJECT, "environment": "production", "version": "x",
                                                   "wave": "1", "instance": "production/eu", "reason": "x"})

    def test_a_scripts_approval_is_refused(self):
        from engine import ops
        settings = self.settings()
        with self.assertRaisesRegex(ops.OpError, "an approval is a person's"):
            asyncio.run(ops.answer_flow(Engine(), settings, "r1", "approve", "approved", person=False))  # type: ignore[arg-type]

    def test_the_cli_inside_a_flow_step_is_no_person(self):
        from engine import cli
        from engine.factory import flow as factory_flow
        with mock.patch.dict("os.environ", {factory_flow.IN_FLOW: "r1"}):
            with self.assertRaisesRegex(SystemExit, "a flow step \\(run r1\\) can't answer a decision"):
                asyncio.run(cli.cmd_flow(Engine(), self.settings(), mock.Mock(  # type: ignore[arg-type]
                    flow_action="answer", run="r2", step="approve", outcome="approved", ticked=False)))
