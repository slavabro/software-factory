"""Flows on production (docs/factory-sdlc.md "Production blocks"): the factory's production blocks and their safety
rule, checked by `factory sdlc check` from the files and by the executor when the step runs; a step's `when`; the
run's data as a step's input; the incident flow; a report into a folder; an environment's facts.
Run: python3 -m unittest discover -s tests"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import config, delivery, flow, runlog, sdlc  # noqa: E402
from sfactory.deploy import facts, model, records  # noqa: E402
from sfactory.deploy import inventory  # noqa: E402
from sfactory.deploy.inventory import Entry  # noqa: E402
from sfactory.deploy.settings import Place  # noqa: E402

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
DEPLOY = """
[deploy]
record = "github-deployments"
order = ["production"]

[deploy.environments.production]
"""
PAUSE = {"id": "hold", "block": "factory:production-pause"}
APPROVE = {"id": "approve", "block": "factory:approve"}
ON_ENV = {"manual": True, "on": "environment"}


def hold_flow(*triggers: dict, steps: list | None = None) -> dict:
    return {"name": "Hold", "runs_in": ["engine"], "triggers": list(triggers) or [ON_ENV],
            "steps": steps or [PAUSE]}


class Repo(unittest.TestCase):
    """A project with [deploy] and the given flows, committed on main and pushed to its origin."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.root = self.base / "shop"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.base / "origin.git")], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.root)], check=True)
        subprocess.run([*GIT, "remote", "add", "origin", str(self.base / "origin.git")], cwd=self.root, check=True)
        self.write(".factory.toml", DEPLOY)

    def write(self, rel: str, text) -> None:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text if isinstance(text, str) else json.dumps(text))

    def flows(self, **processes: dict) -> None:
        for pid, process in processes.items():
            self.write(f".factory/processes/{pid}.json", process)

    def errors(self) -> list[str]:
        return sdlc.check(config.load(self.root)).errors

    def commit(self) -> None:
        subprocess.run([*GIT, "add", "-A"], cwd=self.root, check=True)
        subprocess.run([*GIT, "commit", "-qm", "flows"], cwd=self.root, check=True)
        subprocess.run([*GIT, "push", "-q", "origin", "main"], cwd=self.root, check=True, capture_output=True)


class StaticRule(Repo):
    """`factory sdlc check`: only the factory's production blocks change production, each acts on the run's
    environment, and a run no person started reaches one only after a human step that always asks."""

    def test_the_production_blocks_are_the_factorys_and_touch_production(self):
        blocks = sdlc.factory_blocks()
        for act in sdlc.PRODUCTION_ACTS:
            block = blocks[f"factory:production-{act}"]
            self.assertEqual((block.kind, block.production, block.touches, block.runs_in, block.run),
                             ("script", act, "production", ["engine"], []))
        self.assertEqual(blocks["factory:production-facts"].production, "")  # it only reads

    def test_no_block_of_a_projects_changes_production(self):
        self.flows(hold=hold_flow())
        for raw in ('touches = "production"\n', 'production = "pause"\ntouches = "production"\n'):
            self.write(".factory/blocks/deploy.toml", 'kind = "script"\nname = "Deploy"\ndoes = "x"\n'
                                                      'run = ["./deploy.sh"]\nruns_in = ["engine"]\n' + raw)
            self.assertTrue(any("only the factory's production blocks" in e for e in self.errors()), raw)

    def test_a_flow_started_by_hand_on_an_environment_may_change_it(self):
        self.flows(hold=hold_flow())
        self.assertEqual(self.errors(), [])

    def test_a_production_step_acts_on_an_environment(self):
        self.flows(hold=hold_flow({"manual": True}))
        self.assertTrue(any("every trigger of its flow is on one" in e for e in self.errors()), self.errors())

    def test_an_event_or_a_schedule_reaches_production_only_after_a_person_decides(self):
        for trigger in ({"event": "production.down", "on": "environment"},
                        {"schedule": "0 6 * * 1", "on": "environment", "environments": ["production"]}):
            self.flows(hold=hold_flow(ON_ENV, trigger))
            self.assertTrue(any("put a human step that always asks" in e for e in self.errors()), trigger)
            self.flows(hold=hold_flow(ON_ENV, trigger, steps=[APPROVE, PAUSE]))
            self.assertEqual(self.errors(), [], trigger)
            self.flows(hold=hold_flow(ON_ENV, trigger, steps=[{**APPROVE, "asks": "never"}, PAUSE]))
            self.assertTrue(any("put a human step that always asks" in e for e in self.errors()), trigger)
            self.flows(hold=hold_flow(ON_ENV, trigger, steps=[PAUSE, APPROVE]))  # the decision comes too late
            self.assertTrue(any("put a human step that always asks" in e for e in self.errors()), trigger)
            self.flows(hold=hold_flow(ON_ENV, trigger, steps=[{**APPROVE, "when": "ask"}, PAUSE]))  # may be skipped
            self.assertTrue(any("put a human step that always asks" in e for e in self.errors()), trigger)

    def test_a_release_names_what_it_asks_for(self):
        self.flows(ship=hold_flow(steps=[{"id": "ship", "block": "factory:production-request"}]))
        self.assertTrue(any("takes inputs `release`" in e for e in self.errors()), self.errors())
        self.flows(ship=hold_flow(steps=[{"id": "ship", "block": "factory:production-request",
                                          "inputs": {"release": {"data": "release"}}}]))
        self.assertEqual(self.errors(), [])

    def test_when_and_the_runs_data_are_checked_for_their_shape(self):
        self.flows(hold=hold_flow(steps=[{**PAUSE, "when": "Hold it"}]))
        self.assertTrue(any("when: the name of the run's data" in e for e in self.errors()), self.errors())
        self.flows(hold=hold_flow(steps=[{**PAUSE, "inputs": {"reason": {"data": "why", "else": "x"}}}]))
        self.assertTrue(any("the run's data is" in e for e in self.errors()), self.errors())
        self.flows(hold=hold_flow(steps=[{**PAUSE, "when": "hold", "inputs": {"reason": {"data": "why",
                                                                                         "default": "x"}}}]))
        self.assertEqual(self.errors(), [])

    def test_the_incident_flow_passes_check_and_takes_every_environment(self):
        project = sdlc.load(config.load(self.root))
        self.assertIn("incident", project.factory_flows)
        self.assertEqual(self.errors(), [])
        incident = project.processes["incident"]
        self.assertEqual(incident["triggers"], [ON_ENV])  # bound to no event by default
        entries = {e["id"]: e for e in flow.plan(project, "incident")}
        self.assertEqual(list(entries), ["facts", "write", "check", "approve", "revise-write", "hold", "add", "open-pr"])
        # code checks every section of the template is answered before a person reads it (engineering rules §7)
        self.assertEqual((entries["check"]["block"], entries["check"]["inputs"]["template"]),
                         ("factory:check-doc", {"template": "incident-report"}))
        self.assertEqual((entries["hold"]["face"], entries["hold"]["when"]), ("production", "hold_releases"))
        self.assertEqual(project.catalog.actions["environment.incident"]["flow"], "incident")
        # a project binds it to production's events in its own copy: a decision comes before the hold
        own = json.loads(json.dumps(incident))
        own["triggers"] += [{"event": "production.down", "on": "environment"},
                            {"event": "rollout.failed", "on": "environment"}]
        self.flows(incident=own)
        self.assertEqual(self.errors(), [])


class RuntimeRule(Repo):
    """The executor, when a production step runs: it acts only in a run a person started by hand, or after a person
    approved a step of it; else the step fails, saying why, and nothing is asked of production."""

    def setUp(self):
        super().setUp()
        self.flows(hold=hold_flow(ON_ENV, {"event": "production.down", "on": "environment"},
                                  steps=[APPROVE, {**PAUSE, "when": "hold_it"}]),
                   now=hold_flow())
        self.commit()
        self.acted: list[tuple[str, str]] = []

    def act(self, entry, run, given):
        self.acted.append((entry["production"], run.subject))
        return True, f"Paused releases into {run.subject}"

    def run_of(self, process: str, **kw) -> runlog.Run:
        return runlog.start("local/shop", str(self.root), process, target="environment", subject="production",
                            executor="engine", **kw)

    def test_a_person_who_started_it_by_hand_lets_it_act(self):
        run = self.run_of("now", trigger="manual", person=True)
        with flow.at_ref(self.root, "origin/main") as p:
            done = flow.execute(p, run.id, "hold", self.act)
        self.assertTrue(done["ok"])
        self.assertEqual(self.acted, [("pause", "production")])
        self.assertEqual(done["outputs"]["summary"], "Paused releases into production")

    def test_a_script_token_or_an_event_without_a_persons_yes_is_refused_in_words(self):
        for kw in ({"trigger": "manual", "person": False}, {"trigger": "event", "event": "production.down"},
                   {"trigger": "schedule"}):
            run = self.run_of("now", **kw)
            with flow.at_ref(self.root, "origin/main") as p:
                done = flow.execute(p, run.id, "hold", self.act)
                self.assertFalse(done["ok"], kw)
                self.assertIn("it runs only in a run a person started, or after a person approved a step of it",
                              done["outputs"]["summary"])
                self.assertEqual(flow.advance(p, runlog.get(run.id))["result"], "failed")
        self.assertEqual(self.acted, [])

    def test_a_persons_approval_lets_an_events_run_act_and_a_self_approval_does_not(self):
        run = self.run_of("hold", trigger="event", event="production.down", data={"hold_it": "yes"})
        with flow.at_ref(self.root, "origin/main") as p:
            flow.answer(p, run.id, "approve", "approved", who="desk", person=True)
            self.assertEqual((runlog.get(run.id).steps[0].who, runlog.get(run.id).steps[0].person), ("desk", True))
            self.assertTrue(flow.execute(p, run.id, "hold", self.act)["ok"])
        self.assertEqual(len(self.acted), 1)
        scripted = self.run_of("hold", trigger="event", event="production.down", data={"hold_it": "yes"})
        with flow.at_ref(self.root, "origin/main") as p:
            flow.answer(p, scripted.id, "approve", "approved", who="token:ci", person=False)  # a script's token
            self.assertFalse(flow.execute(p, scripted.id, "hold", self.act)["ok"])
        self.assertEqual(len(self.acted), 1)
        auto = self.run_of("hold", trigger="event", event="production.down", data={"hold_it": "yes"})
        runlog.begin(auto.id, "approve")
        runlog.end(auto.id, "approved", auto=True)  # a trusted step approved itself: no person's yes
        with flow.at_ref(self.root, "origin/main") as p:
            self.assertFalse(flow.execute(p, auto.id, "hold", self.act)["ok"])
        self.assertEqual(len(self.acted), 1)

    def test_a_session_never_changes_production(self):
        run = self.run_of("now", trigger="manual", person=True)
        with flow.at_ref(self.root, "origin/main") as p:
            done = flow.execute(p, run.id, "hold")
            self.assertEqual(flow.session_problems(flow.plan(p, "now")),
                             ["step `hold`: it changes production, and only the engine does that"])
        self.assertFalse(done["ok"])
        self.assertIn("only the engine changes production", done["outputs"]["summary"])

    def test_an_attempt_run_again_never_acts_twice(self):
        run = self.run_of("now", trigger="manual", person=True)
        row = runlog.begin(run.id, "hold")
        mark = flow.inputs_folder(run.id, "hold", row.attempt) / "production-act.json"
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text(json.dumps({"acting": "pause"}))  # an earlier try began acting, and the engine stopped
        with flow.at_ref(self.root, "origin/main") as p:
            done = flow.execute(p, run.id, "hold", self.act)
        self.assertEqual((done["ok"], self.acted), (False, []))
        self.assertIn("look at the Production page before running it again", done["outputs"]["summary"])

    def test_a_flow_step_can_neither_answer_nor_act_through_the_cli(self):
        from sfactory import cli
        run = self.run_of("hold", trigger="manual", person=True)
        with mock.patch.dict(os.environ, {flow.IN_FLOW: "some-run"}), \
                mock.patch("sys.stderr", new_callable=__import__("io").StringIO) as err:
            code = cli.main(["--repo", str(self.root), "sdlc", "run", "answer", run.id, "approve", "approved"])
        self.assertEqual(code, 1)
        self.assertIn("a flow step (run some-run) can't answer a decision", err.getvalue())
        self.assertEqual(runlog.get(run.id).steps, [])
        with flow.at_ref(self.root, "origin/main") as p:
            env = flow._env(runlog.get(run.id), "hold", "run", 1)
        self.assertEqual(env[flow.IN_FLOW], run.id)  # every step's commands and actions run with it set

    def test_the_variable_counts_even_empty(self):
        with mock.patch.dict(os.environ, {flow.IN_FLOW: ""}):
            self.assertEqual(flow.inside_step(), "unnamed")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(flow.IN_FLOW, None)
            self.assertEqual(flow.inside_step(), "")

    def test_a_session_cant_answer_an_engine_runs_step(self):
        from sfactory import cli
        run = self.run_of("hold", trigger="manual", person=True)  # an engine run
        with mock.patch("sys.stderr", new_callable=__import__("io").StringIO) as err:
            code = cli.main(["--repo", str(self.root), "sdlc", "run", "answer", run.id, "approve", "approved"])
        self.assertEqual(code, 1)
        self.assertIn("runs in the engine: answer it on the Desk", err.getvalue())

    def test_every_agent_is_denied_answering_and_production_and_the_brief_writer_has_no_bash(self):
        from sfactory import brief, runner
        cfg = config.load(self.root)
        for argv in (runner.agent_argv(cfg, "/x"), runner.agent_argv(cfg, "/x", tools=["Read"])):
            denied = argv[argv.index("--disallowedTools") + 1].split(",")
            for rule in ("Bash(factory engine flow answer*)", "Bash(factory sdlc run answer*)",
                         "Bash(factory engine do production-*)", "Bash(env *)", "Bash(*FACTORY_FLOW_RUN*)"):
                self.assertIn(rule, denied)
        self.write(".factory.toml", DEPLOY + '\n[agent]\ndisallowed_tools = ["Bash(rm *)"]\n')  # a project's own list
        argv = runner.agent_argv(config.load(self.root), "/x")
        self.assertIn("Bash(factory engine do production-*)", argv[argv.index("--disallowedTools") + 1])
        run = self.run_of("now", trigger="manual", person=True)
        seen: dict = {}

        def fake(argv, **kw):
            seen.update(argv=argv, env=kw.get("env"))
            return subprocess.CompletedProcess(argv, 0, '{"summary": "x"}', "")

        with flow.at_ref(self.root, "origin/main") as p, mock.patch.object(brief.subprocess, "run", fake):
            brief.written(p, run, {"head": "abc", "base": "", "after": "", "files": [], "outputs": []}, [], None)
        allowed = seen["argv"][seen["argv"].index("--allowedTools") + 1].split(",")
        self.assertFalse([t for t in allowed if t.startswith("Bash")])
        self.assertIn("Bash", seen["argv"][seen["argv"].index("--disallowedTools") + 1].split(","))
        self.assertEqual(seen["env"][flow.IN_FLOW], run.id)

    def test_a_step_whose_when_isnt_set_is_skipped_and_the_run_goes_on(self):
        run = self.run_of("hold", trigger="manual", person=True)  # no hold_it in its data
        with flow.at_ref(self.root, "origin/main") as p:
            flow.answer(p, run.id, "approve", "approved")
            self.assertEqual(flow.advance(p, runlog.get(run.id)), {"state": "done", "result": "ok", "run": run.id, "events": []})
        self.assertEqual([(s.step, s.result) for s in runlog.get(run.id).steps],
                         [("approve", "approved"), ("hold", "skipped")])
        self.assertEqual(self.acted, [])


class Inputs(Repo):
    def test_the_runs_data_is_an_input_with_a_default(self):
        self.flows(hold=hold_flow(steps=[{**PAUSE, "inputs": {"reason": {"data": "why", "default": "no reason"}}}]))
        self.commit()
        with flow.at_ref(self.root, "origin/main") as p:
            entry = flow.plan(p, "hold")[0]
            given = runlog.start("local/shop", str(self.root), "hold", data={"why": "a bad release"}, trigger="event")
            bare = runlog.start("local/shop", str(self.root), "hold", trigger="event")
            self.assertEqual(flow.input_values(p, given, entry, 1), {"reason": "a bad release"})
            self.assertEqual(flow.input_values(p, bare, entry, 1), {"reason": "no reason"})

    def test_a_report_into_a_folder_is_named_after_the_day_and_the_subject(self):
        run = runlog.start("local/shop", str(self.root), "incident", target="environment", subject="production")
        (self.root / "docs/incidents").mkdir(parents=True)  # a folder that exists, named without its /
        for folder in ("docs/incidents/", "docs/incidents"):
            self.assertEqual(delivery.named_in(folder, run, "2026-12-06"), "docs/incidents/2026-12-06-production.md")
        src = self.base / "incident.md"
        src.write_text("# Incident: production down\n\nWhat happened.\n")
        path = delivery.add_to_file(self.root, src, delivery.named_in("docs/incidents/", run, "2026-12-06"))
        self.assertEqual(path.read_text(), "# Incident: production down\n\nWhat happened.\n")


class Facts(Repo):
    def test_an_environments_facts_say_what_runs_its_health_its_pause_and_its_rollouts(self):
        class Record:
            can = frozenset({"request", "pause"})

            def rollouts(self, root, name, until=None):
                return [model.Rollout("b" * 40, "2026-12-06T10:00:00+00:00", "failed", "2026-12-06T10:05:00+00:00",
                                      "migration failed", pr=12, title="Add exports"),
                        model.Rollout("a" * 40, "2026-12-05T10:00:00+00:00", "deployed", "2026-12-05T10:04:00+00:00",
                                      pr=11, title="Fix login")]

            def paused(self, root, name):
                return "a failed deploy"

            def entries(self, root, environment):
                return [Entry(environment, "home", Place("machine", {"machine": "home"}), ("canary",), holder="home",
                              generation=2, since="2026-12-06T09:00:00Z", seen=inventory.now()),
                        Entry(environment, "gone", Place("machine", {"machine": "gone"}), holder="gone",
                              generation=1, since="2026-12-01T09:00:00Z", seen="2026-12-01T10:00:00Z")]

        with mock.patch.dict(records.RECORDS, {"github-deployments": Record()}):
            text = facts.gather(config.load(self.root), "production")
        self.assertIn("## Instance production/home", text)
        self.assertIn("held by home since 2026-12-06 09:00 UTC (generation 2); labels canary", text)
        self.assertIn("- Silent: not seen since 2026-12-01 10:00 UTC (releases skip it", text)
        self.assertIn("- Running: #11 Fix login (aaaaaaaaaaaa)", text)
        self.assertIn("- Releases: paused (a failed deploy)", text)
        self.assertIn("#12 Add exports (bbbbbbbbbbbb) failed after 5.0 min: migration failed", text)
        self.assertIn("- Health: not checked", text)
        with self.assertRaisesRegex(facts.FactsError, "names no environment 'qa'"):
            facts.gather(config.load(self.root), "qa")


if __name__ == "__main__":
    unittest.main()
