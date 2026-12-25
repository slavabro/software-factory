"""A step that runs a flow (sfactory/callflow.py): the one expansion of a call into the steps that run, its rules, a run
through a call in a session, and the shipped flows unchanged by it. Every repo here is local and synthetic.
Run: python3 -m unittest discover -s tests"""

import dataclasses
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # test_flow's fixtures

from sfactory import callflow, config, flow, runlog, sdlc  # noqa: E402
from test_flow import SHOP, make_project  # noqa: E402

MAKE = 'kind = "script"\nname = "Make"\ndoes = "Makes a file."\nrun = ["true"]\nruns_in = ["session", "engine"]\n'
DEPLOY = ('kind = "script"\nname = "Ship"\ndoes = "Ships it."\nrun = ["true"]\nruns_in = ["session", "engine"]\n'
          'touches = "deploy"\n')
MANUAL = [{"manual": True}]


def flow_of(*steps, triggers=None, name="A flow"):
    return {"name": name, "runs_in": ["session", "engine"], "triggers": triggers or MANUAL, "steps": list(steps)}


# The called flow: one step for each reference kind `_rewrite` re-points, and a parallel group with one inside it.
LAND = flow_of(
    {"id": "write", "block": "repo:make", "makes": ["notes.md"], "stage": "Its own stage"},
    {"id": "check", "block": "repo:make", "on_fail": {"back_to": "write"},
     "inputs": {"notes": {"from": "write", "file": "notes.md"}}},
    {"id": "approve", "block": "factory:approve", "exits": {"changes": "write", "rejected": "end"},
     "review": {"files": [{"from": "write", "file": "notes.md"}]}},
    {"id": "use", "block": "repo:make", "inputs": {"said": {"decision": "approve"}}, "requires": {"approve": "approved"}},
    {"id": "both", "steps": [{"id": "left", "block": "repo:make", "on_fail": {"back_to": "write"}},
                             {"id": "right", "block": "repo:make"}]},
    name="Land")
MAIN = flow_of(
    {"id": "start", "block": "repo:make", "stage": "Begin"},
    {"id": "land", "block": "factory:flow", "flow": "land", "stage": "Land"},
    {"id": "after", "block": "repo:make", "inputs": {"d": {"decision": "land.approve"}}, "on_fail": {"back_to": "land"}},
    name="Main")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.tmp.cleanup)

    def project(self, **flows) -> sdlc.Project:
        """A project folder (no git) with the `make` and `deploy` blocks and the flows given."""
        root = self.base / "p"
        files = {".factory.toml": '[verify]\ncommands = ["true"]\n', ".factory/blocks/make.toml": MAKE,
                 ".factory/blocks/deploy.toml": DEPLOY,
                 **{f".factory/processes/{k}.json": json.dumps(v) for k, v in flows.items()}}
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text)
        return sdlc.load(config.load(root))


class ExpansionTests(Base):
    def test_a_call_is_its_flows_steps_with_prefixed_ids_and_references(self):
        project = self.project(land=LAND, main=MAIN)
        made = callflow.expand(project, "main")
        self.assertEqual(made.problems, [])
        self.assertEqual([s["id"] for s in made.steps],
                         ["start", "land.write", "land.check", "land.approve", "land.use", "land.both", "after"])
        by = {s["id"]: s for s in made.steps}
        self.assertEqual([s["id"] for s in by["land.both"]["steps"]], ["land.left", "land.right"])
        # each reference kind, written out by hand
        self.assertEqual(by["land.check"]["on_fail"], {"back_to": "land.write"})
        self.assertEqual(by["land.check"]["inputs"], {"notes": {"from": "land.write", "file": "notes.md"}})
        self.assertEqual(by["land.approve"]["exits"], {"changes": "land.write", "rejected": "end"})
        self.assertEqual(by["land.approve"]["review"], {"files": [{"from": "land.write", "file": "notes.md"}]})
        self.assertEqual(by["land.use"]["inputs"], {"said": {"decision": "land.approve"}})
        self.assertEqual(by["land.use"]["requires"], {"land.approve": "approved"})
        self.assertEqual(by["land.both"]["steps"][0]["on_fail"], {"back_to": "land.write"})
        # a reference to the call step means its first step; the caller's stage holds them, the called one's is dropped
        self.assertEqual(by["after"]["on_fail"], {"back_to": "land.write"})
        self.assertEqual(by["land.write"]["stage"], "Land")
        self.assertEqual(sdlc.stages(made.steps)[1], ("Land", ["land.write", "land.check", "land.approve", "land.use",
                                                             "land.both", "after"]))
        self.assertEqual(made.origins["land.right"], callflow.Origin("land", "right", (("land", "land"),)))
        self.assertEqual(made.origins["start"], callflow.Origin("main", "start", ()))
        # the caller validates: the expanded `inputs.decision` passes is_step_ref
        self.assertEqual(sdlc.validate_process(project, "main", MAIN), [])
        self.assertTrue(sdlc.is_step_ref("land.approve"))
        self.assertFalse(sdlc.is_step_ref("land..approve"))
        self.assertEqual(callflow.calls(MAIN), ("land",))

    def test_a_call_two_deep(self):
        top = flow_of({"id": "go", "block": "factory:flow", "flow": "main"})
        project = self.project(land=LAND, main=MAIN, top=top)
        made = callflow.expand(project, "top")
        self.assertEqual(made.problems, [])
        self.assertEqual([s["id"] for s in made.steps][:3], ["go.start", "go.land.write", "go.land.check"])
        self.assertEqual(made.origins["go.land.write"],
                         callflow.Origin("land", "write", (("go", "main"), ("go.land", "land"))))
        by = {s["id"]: s for s in made.steps}
        self.assertEqual(by["go.after"]["on_fail"], {"back_to": "go.land.write"})
        self.assertEqual(by["go.after"]["inputs"]["d"], {"decision": "go.land.approve"})


    def test_a_called_flows_revision_resumes_its_own_prefixed_step_with_that_steps_settings(self):
        """#456: `resume` and `exits.revise` are references like any other, and the resume step is the resumed step
        again (sdlc.resumed_steps), its inputs already pointing at the called flow's prefixed steps."""
        blocks = self.base / "p" / ".factory" / "blocks"
        blocks.mkdir(parents=True)
        (blocks / "author.toml").write_text('kind = "agent"\nname = "Author"\ndoes = "Writes a report."\n'
                                            'skill = "fill-template"\nruns_in = ["session", "engine"]\n')
        report = flow_of(
            {"id": "facts", "block": "repo:make", "makes": ["facts.md"]},
            {"id": "write", "block": "repo:author", "model": "opus", "budget_minutes": 20, "makes": ["report.md"],
             "instructions": "Write the report.", "inputs": {"facts": {"from": "facts", "file": "facts.md"}}},
            {"id": "approve", "block": "factory:approve",
             "exits": {"revise": "revise-write", "changes": "write", "rejected": "end"}},
            {"id": "revise-write", "block": "repo:author", "side": True, "resume": "write",
             "instructions": flow.REVISE_ONLY, "exits": {"ok": "approve"}},
            name="Report")
        caller = flow_of({"id": "start", "block": "repo:make"},
                         {"id": "report", "block": "factory:flow", "flow": "report"}, name="Caller")
        project = self.project(report=report, caller=caller)
        made = callflow.expand(project, "caller")
        self.assertEqual(made.problems, [])
        by = {s["id"]: s for s in made.steps}
        self.assertEqual(by["report.approve"]["exits"],
                         {"revise": "report.revise-write", "changes": "report.write", "rejected": "end"})
        side = by["report.revise-write"]
        self.assertEqual((side["resume"], side["exits"]), ("report.write", {"ok": "report.approve"}))
        self.assertEqual({k: side.get(k) for k in sdlc.INHERITED},
                         {"model": "opus", "budget_minutes": 20, "makes": ["report.md"], "before": None, "after": None,
                          "inputs": {"facts": {"from": "report.facts", "file": "facts.md"}}})
        self.assertEqual(side["instructions"], "Write the report.\n\n" + flow.REVISE_ONLY)
        self.assertEqual(made.left_out, [])  # the resumed step is there under its new id: the side path stays
        self.assertEqual(sdlc.validate_process(project, "caller", caller), [])
        self.assertIn("revise", {e["id"]: e for e in flow.plan(project, "caller")}["report.approve"]["outcomes"])


class RuleTests(Base):
    def problems(self, project, steps, triggers=None):
        made = callflow.expand(project, "caller", flow_of(*steps, triggers=triggers))
        return made

    def assertRefused(self, made, words):
        self.assertTrue(any(words in p for p in made.problems), made.problems)

    def test_each_refusal_says_why_and_brings_no_steps(self):
        tasked = flow_of({"id": "a", "block": "repo:make"}, triggers=[{"manual": True, "on": "task"}])
        project = self.project(land=LAND, main=MAIN, tasked=tasked)
        call = {"id": "c", "block": "factory:flow", "flow": "land"}
        cases = [
            ([{**call, "flow": "nope"}], None, "no flow `nope` here or in the factory's library"),
            ([{**call, "model": "opus"}], None, "unknown key `model`"),
            ([{"id": "c", "block": "factory:flow"}], None, "needs `flow`"),
            ([{**call, "flow": "tasked"}], None, "`tasked` doesn't act on project"),
            ([{**call, "when": "hold"}], None, None),  # accepted: no step of land has its own `when`
            ([{"id": "g", "steps": [call, {"id": "x", "block": "repo:make"}]}], None, "a parallel step can't call a flow"),
        ]
        for steps, triggers, words in cases:
            made = self.problems(project, steps, triggers)
            if words is None:
                self.assertEqual(made.problems, [])
                self.assertTrue(all(s.get("when") == "hold" for s in made.steps if "steps" not in s))
                continue
            self.assertRefused(made, words)
            self.assertFalse(any(s["id"].startswith("c.") for s in made.steps))
        whenever = dataclasses.replace(project, processes={**project.processes, "w": flow_of(
            {"id": "a", "block": "repo:make", "when": "x"})})
        self.assertRefused(callflow.expand(whenever, "caller", flow_of({**call, "flow": "w", "when": "y"})),
                           "`when` on the call and on a step of `w`: keep one")

    def test_a_flow_that_acts_on_the_project_can_be_called_by_any_flow(self):
        project = self.project(land=LAND)
        made = self.problems(project, [{"id": "c", "block": "factory:flow", "flow": "land"}],
                             [{"manual": True, "on": "task"}])
        self.assertEqual(made.problems, [])
        self.assertEqual(made.steps[0]["id"], "c.write")

    def test_recursion_and_depth(self):
        project = self.project(land=LAND)
        self.assertRefused(callflow.expand(project, "selfie", flow_of(
            {"id": "c", "block": "factory:flow", "flow": "selfie"})), "leads back to itself (selfie → selfie)")
        ping = flow_of({"id": "c", "block": "factory:flow", "flow": "pong"})
        pong = flow_of({"id": "c", "block": "factory:flow", "flow": "ping"})
        mutual = dataclasses.replace(project, processes={**project.processes, "ping": ping, "pong": pong})
        self.assertRefused(callflow.expand(mutual, "ping"), "leads back to itself (ping → pong → ping)")
        chain = {f"d{n}": flow_of({"id": "c", "block": "factory:flow", "flow": f"d{n + 1}"}) for n in range(4)}
        chain["d4"] = flow_of({"id": "leaf", "block": "repo:make"})
        deep = dataclasses.replace(project, processes={**project.processes, **chain})
        self.assertEqual(deep.catalog.call_depth, 3)
        self.assertEqual(callflow.expand(deep, "d1").problems, [])  # d1 → d2 → d3 → d4: three deep
        self.assertEqual([s["id"] for s in callflow.expand(deep, "d1").steps], ["c.c.c.leaf"])
        self.assertRefused(callflow.expand(deep, "d0"), "calls nest at most 3 deep")

    def test_requires_reaches_every_called_step_so_a_deploy_inside_stays_behind_the_decision(self):
        ship = flow_of({"id": "push", "block": "repo:deploy", "env": "staging"})
        project = self.project(ship=ship)
        approve = {"id": "approve", "block": "factory:approve"}
        call = {"id": "ship", "block": "factory:flow", "flow": "ship"}
        gated = flow_of(approve, {**call, "requires": {"approve": "approved"}})
        self.assertEqual(sdlc.validate_process(project, "caller", gated), [])
        self.assertEqual(callflow.expand(project, "caller", gated).steps[1]["requires"], {"approve": "approved"})
        loose = sdlc.validate_process(project, "caller", flow_of(approve, call))
        self.assertTrue(any("ship.push" in p and "touches deploy" in p for p in loose), loose)

    def test_a_called_steps_alternatives_are_renamed_and_a_calls_requirement_holds_in_each(self):
        land = flow_of({"id": "approve", "block": "factory:approve"}, {"id": "check", "block": "repo:make"},
                       {"id": "use", "block": "repo:make",
                        "requires": {"any": [{"approve": "approved"}, {"check": ["ok"]}]}})
        project = self.project(land=land)
        made = callflow.expand(project, "caller", flow_of({"id": "land", "block": "factory:flow", "flow": "land"}))
        self.assertEqual(made.problems, [])
        self.assertEqual(made.steps[2]["requires"], {"any": [{"land.approve": "approved"}, {"land.check": ["ok"]}]})
        gate = {"id": "gate", "block": "factory:approve"}
        gated = flow_of(gate, {"id": "land", "block": "factory:flow", "flow": "land", "requires": {"gate": "approved"}})
        steps = callflow.expand(project, "caller", gated).steps
        self.assertEqual(steps[1]["requires"], {"gate": "approved"})
        self.assertEqual(steps[3]["requires"], {"any": [{"land.approve": "approved", "gate": "approved"},
                                                        {"land.check": ["ok"], "gate": "approved"}]})

    def test_an_authored_dotted_id_is_refused(self):
        project = self.project(land=LAND)
        said = sdlc.validate_process(project, "caller", flow_of({"id": "a.b", "block": "repo:make"}))
        self.assertIn("step id `a.b`: letters, digits and dashes only", said)
        said = sdlc.validate_process(project, "caller", flow_of(
            {"id": "a", "block": "repo:make", "inputs": {"d": {"decision": "x.y"}}}))
        self.assertTrue(any("`x.y` is not an earlier human step" in p for p in said), said)

    def test_the_flow_kind_belongs_to_factory_flow_alone(self):
        root = self.base / "p"
        (root / ".factory/blocks").mkdir(parents=True)
        (root / ".factory.toml").write_text("")
        (root / ".factory/blocks/sub.toml").write_text(
            'kind = "flow"\nname = "Sub"\ndoes = "Runs a flow."\nruns_in = ["session"]\n')
        project = sdlc.load(config.load(root))
        self.assertTrue(any("belongs to factory:flow alone" in p for p in project.report.errors))
        self.assertNotIn("repo:sub", project.blocks)
        self.assertEqual(project.blocks["factory:flow"].kind, "flow")

    def test_an_empty_called_flow_and_a_reference_to_a_refused_call_each_say_so(self):
        project = self.project(land=LAND)
        empty = dataclasses.replace(project, processes={**project.processes, "empty": {**flow_of(), "steps": []}})
        self.assertRefused(callflow.expand(empty, "caller", flow_of({"id": "c", "block": "factory:flow",
                                                                     "flow": "empty"})), "`empty` has no steps")
        said = sdlc.validate_process(project, "caller", flow_of(
            {"id": "c", "block": "factory:flow", "flow": "nope"},
            {"id": "x", "block": "repo:make", "on_fail": {"back_to": "c"}},
            {"id": "y", "block": "repo:make", "requires": {"c": "approved"}}))
        self.assertTrue(any("no flow `nope`" in p for p in said), said)
        self.assertTrue(any("back_to: `c` is not an earlier step" in p for p in said), said)
        self.assertTrue(any("requires: `c` is not an earlier step" in p for p in said), said)


class RunThroughACallTests(Base):
    REV = {"name": "Review", "runs_in": ["session"], "triggers": MANUAL, "steps": [
        {"id": "write", "block": "repo:design"},
        {"id": "approve", "block": "factory:approve", "exits": {"changes": "write", "rejected": "end"}}]}
    OUTER = {"name": "Outer", "runs_in": ["session"], "triggers": MANUAL, "steps": [
        {"id": "review", "block": "factory:flow", "flow": "rev"}, {"id": "verify", "block": "factory:verify"}]}

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, {"rev": self.REV, "outer": self.OUTER})

    def test_the_run_walks_the_called_steps_and_a_called_decision_goes_back_inside_it(self):
        run = runlog.start(SHOP, str(self.repo), "outer")
        with flow.at_ref(self.repo, "origin/main") as p:
            self.assertTrue(flow.has_agents(p, "outer"))
            self.assertTrue(flow.needs_checkout(p, "outer"))
            self.assertEqual(flow.advance(p, run)["step"]["id"], "review.write")
            flow.begin(p, run.id, "review.write")
            flow.end(p, run.id, "review.write", "ok")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "review.approve")
            runlog.begin(run.id, "review.approve")
            self.assertEqual(flow.waiting(p, runlog.get(run.id))["streak"], 0)  # no trust offer on a called decision
            flow.answer(p, run.id, "review.approve", "changes")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "review.write")
            flow.begin(p, run.id, "review.write")
            flow.end(p, run.id, "review.write", "ok")
            flow.answer(p, run.id, "review.approve", "approved")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "verify")
            entry = next(e for e in flow.plan(p, "outer") if e["id"] == "review.approve")
            self.assertEqual((entry["home"], entry["calls"]), (("rev", "approve"), (("review", "rev"),)))
            self.assertEqual(entry["name"], "Approve")
        runlog.finish(run.id, "stopped")
        second = runlog.start(SHOP, str(self.repo), "outer")
        with flow.at_ref(self.repo, "origin/main") as p:
            flow.begin(p, second.id, "review.write")
            flow.end(p, second.id, "review.write", "ok")
            flow.answer(p, second.id, "review.approve", "rejected")
            self.assertEqual(flow.advance(p, runlog.get(second.id)), {"state": "done", "result": "rejected",
                                                                       "run": second.id, "events": []})

    def test_a_lost_trust_is_keyed_by_the_called_flow(self):
        project = sdlc.load(config.load(self.repo))
        trusted = json.loads(json.dumps(self.REV))
        trusted["steps"][1].update(asks="until-trusted", trusted_since="2026-01-01")
        project = dataclasses.replace(project, processes={**project.processes, "rev": trusted})
        run = runlog.start(SHOP, str(self.repo), "outer")
        flow.begin(project, run.id, "review.write")
        flow.end(project, run.id, "review.write", "ok")
        self.assertEqual(flow.advance(project, runlog.get(run.id))["step"]["id"], "verify")  # trusted: passed on its own
        flow.execute(project, run.id, "verify")  # `test -f built` fails: the run ends failed
        self.assertEqual(flow.advance(project, runlog.get(run.id))["result"], "failed")
        self.assertIsNotNone(runlog.trust_lost(SHOP, "rev", "approve"))
        self.assertIsNone(runlog.trust_lost(SHOP, "outer", "review.approve"))

    def test_a_trust_lost_on_or_after_the_trusted_day_asks_again(self):
        project = sdlc.load(config.load(self.repo))
        with mock.patch.object(runlog, "now", return_value="2026-12-10T12:00:00.000000+00:00"):
            runlog.lose_trust(SHOP, "rev", "approve", "a run failed")
        for since, lost in (("2026-12-09", True), ("2026-12-10", True), ("2026-12-11", False)):
            rev = json.loads(json.dumps(self.REV))
            rev["steps"][1].update(asks="until-trusted", trusted_since=since)
            shaped = dataclasses.replace(project, processes={**project.processes, "rev": rev})
            entry = next(e for e in flow.plan(shaped, "outer") if e["id"] == "review.approve")
            self.assertEqual(bool(entry["trust_lost"]), lost, since)


class ShippedTests(unittest.TestCase):
    def test_every_library_flow_expands_to_its_own_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".factory.toml").write_text('[verify]\ncommands = ["true"]\n')  # every side step can run
            project = sdlc.load(config.load(root))
            for fid in sdlc.starters():
                data = sdlc.shipped(fid)
                made = callflow.expand(project, fid, data)
                self.assertEqual(made.problems, [], fid)
                if not callflow.calls(data):  # a flow with a call holds the called flow's steps (test_suite_flows.py)
                    self.assertEqual(made.steps, sdlc.resumed_steps(data["steps"]), fid)


if __name__ == "__main__":
    unittest.main()
