"""A failure has a cause and the cause picks the remedy; a decision is of a version of the work; a gate nothing requires
is refused (sfactory/flow.py `cause`, `version`, `unmet`; sfactory/sdlc.py `gate_problems`). Every one is a setting a
step, a block or the catalog's defaults can change, none a constant."""

import contextlib
import json
import sys
import signal
import tempfile
import threading
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_flow import FEATURE, SHOP, Base, make_project  # noqa: E402

from sfactory import agentsession, causes, config, flow, outputs, runlog, sdlc  # noqa: E402


EVAL_RESULT = Path(__file__).parent / "fixtures" / "plugin-eval-result.json"  # what `claude plugin eval` wrote, recorded once


def process(**changes) -> dict:
    """The feature flow with settings changed per step id: {"verify": {"on_fail": …}} or {"approve": {"binds": …}}."""
    proc = json.loads(json.dumps(FEATURE))
    for step in proc["steps"]:
        step.update(changes.get(step["id"], {}))
    return proc


class Cases(Base):
    made = 0

    def project(self, proc: dict, verify: str, tiers: str = "") -> Path:
        self.made += 1  # a project of its own each time: its origin, its checkout
        return make_project(self.base / str(self.made), {"feature": proc},
                            f'[verify]\ncommands = ["{verify}"]\n{tiers}')

    @contextlib.contextmanager
    def merged(self, repo: Path):
        with flow.at_ref(repo, "origin/main") as project:
            yield project

    def to_verify(self, p, run, work: str = ""):
        """Design, the decision, build (writing `work` when given), up to the verify step."""
        flow.begin(p, run.id, "design")
        flow.end(p, run.id, "design", "ok")
        flow.answer(p, run.id, "approve", "approved")
        flow.begin(p, run.id, "build")
        if work:
            (Path(run.root) / work).write_text("x\n")
        flow.end(p, run.id, "build", "ok")


class CauseTests(Cases):
    def failing(self, code: int, **changes):
        """Run until the verify step fails with `code`; the project, the run and what runs next."""
        repo = self.project(process(**changes), f"exit {code}")
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            self.to_verify(p, run)
            flow.execute(p, run.id, "verify")
            return p, run, flow.advance(p, runlog.get(run.id))

    def test_a_failure_the_world_caused_runs_the_same_step_again_not_the_work_before_it(self):
        p, run, nxt = self.failing(75)
        self.assertEqual(nxt["step"]["id"], "verify")  # not `build`, where its on_fail goes back to
        self.assertEqual((runlog.get(run.id).failures("verify"), runlog.get(run.id).caused("verify", runlog.WORLD)), (0, 1))
        self.assertTrue(flow.world_retry(runlog.get(run.id), "verify"))  # after a pause, in the engine

    def test_every_failure_records_its_class_where_it_happens(self):
        _, run, _ = self.failing(1)
        self.assertEqual(runlog.get(run.id).steps[-1].cause, runlog.CHANGE)  # a check of the change, counted
        self.assertFalse(flow.world_retry(runlog.get(run.id), "verify"))
        with self.assertRaisesRegex(runlog.RunLogError, "records its class"):
            runlog.begin(run.id, "build")
            runlog.end(run.id, "failed")  # no failure without one

    def test_an_agent_step_that_failed_with_no_class_named_is_the_changes_and_a_named_one_is_kept(self):
        repo = self.project(process(), "true")
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "failed")
            self.assertEqual(runlog.get(run.id).steps[-1].cause, runlog.CHANGE)
        run = runlog.start(SHOP, str(repo), "feature", target="task", subject="2")
        with self.merged(repo) as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "failed", cause=runlog.WORLD)
            self.assertEqual(runlog.get(run.id).steps[-1].cause, runlog.WORLD)

    def test_the_world_failing_it_the_same_way_again_asks_a_person(self):
        p, run, _ = self.failing(75)
        flow.execute(p, run.id, "verify")
        nxt = flow.advance(p, runlog.get(run.id))
        self.assertEqual((nxt["step"]["id"], nxt["how"], nxt["outcomes"]), ("verify", "ask", ["continue", "stop"]))
        self.assertIn("`verify` failed the same way again", nxt["question"])
        flow.answer(p, run.id, "verify", "continue", who="cli", person=True)
        row = runlog.get(run.id).steps[-1]
        self.assertEqual((row.result, row.cause), ("failed", runlog.WORLD))  # ended as it would have
        self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "verify")  # the same step again

    def test_an_agent_step_the_world_failed_runs_again_and_the_same_failure_again_asks_saying_so(self):
        # its session timed out (the machine slept through Temporal's own tries): the world's, not the change's
        repo = self.project(process(), "true")
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "failed", problem="activity Heartbeat timeout", cause=runlog.WORLD)
            nxt = flow.advance(p, runlog.get(run.id))
            self.assertEqual(nxt["step"]["id"], "design")  # the same step, never earlier work
            self.assertTrue(flow.world_retry(runlog.get(run.id), "design"))  # after a pause, in its own session
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "failed", problem="activity Heartbeat timeout", cause=runlog.WORLD)
            nxt = flow.advance(p, runlog.get(run.id))
            self.assertEqual((nxt["step"]["id"], nxt["how"]), ("design", "ask"))
            self.assertIn("activity Heartbeat timeout", nxt["question"])  # a person reads why it stopped for them
            flow.answer(p, run.id, "design", "stop", who="cli", person=True)
        self.assertEqual(runlog.get(run.id).result, "stopped")

    def test_a_failure_of_the_work_still_goes_back(self):
        _, _, nxt = self.failing(1)
        self.assertEqual(nxt["step"]["id"], "build")

    def test_a_step_can_say_no_exit_code_means_the_world_failed(self):
        _, _, nxt = self.failing(75, verify={"on_fail": {"back_to": "build"}, "transient_exits": []})
        self.assertEqual(nxt["step"]["id"], "build")  # none: 75 is the work's failure here

    def test_a_step_can_name_its_own_exit_codes(self):
        _, _, nxt = self.failing(3, verify={"on_fail": {"back_to": "build"}, "transient_exits": [3]})
        self.assertEqual(nxt["step"]["id"], "verify")

    def test_a_step_a_signal_stopped_failed_by_the_world_and_runs_again_not_the_work_before_it(self):
        # a shutdown, a restart or a stop ends the command, not the change: whatever exit codes the step names
        for n, command in enumerate(("kill -TERM $$", "sh -c 'kill -TERM $$'")):  # killed (-15), or a shell's child (143)
            with self.subTest(command=command):
                repo = self.project(process(verify={"on_fail": {"back_to": "build"}, "transient_exits": []}), command)
                run = runlog.start(SHOP, str(repo), "feature", target="task", subject=str(n))
                with self.merged(repo) as p:
                    self.to_verify(p, run)
                    flow.execute(p, run.id, "verify")
                    nxt = flow.advance(p, runlog.get(run.id))
                self.assertEqual(runlog.get(run.id).steps[-1].cause, runlog.WORLD)
                self.assertEqual(nxt["step"]["id"], "verify")  # not `build`, where its on_fail goes back to
                self.assertEqual(runlog.get(run.id).failures("verify"), 0)

    def test_a_command_that_crashed_on_a_signal_of_its_own_is_the_changes(self):
        repo = self.project(process(verify={"on_fail": {"back_to": "build"}}), "kill -SEGV $$")
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            self.to_verify(p, run)
            flow.execute(p, run.id, "verify")
            nxt = flow.advance(p, runlog.get(run.id))
        self.assertEqual((runlog.get(run.id).steps[-1].cause, nxt["step"]["id"]), (runlog.CHANGE, "build"))

    def test_a_retired_count_of_tries_is_not_read(self):
        p, run, nxt = self.failing(75, verify={"transient_retries": 0})
        self.assertEqual(nxt["step"]["id"], "verify")  # the world's first: the same step again, whatever it said

    def test_a_command_the_factory_stopped_at_its_limit_says_so_and_no_command_can_end_that_way(self):
        self.assertLess(causes.TIMED_OUT, -max(signal.Signals))  # below a signal's end, outside 0 to 255
        self.assertEqual((causes.said(causes.TIMED_OUT), causes.said(124)), ("timed out", "exit 124"))

    def test_the_worlds_exit_has_one_owner_that_the_catalogs_reader_gives_every_script_step(self):
        # sysexits' EX_TEMPFAIL is a fact of the outside world, named once (causes.TEMPFAIL): the catalog's file does not
        # write it again, and its reader gives it to every script step that names no codes of its own
        written = tomllib.loads((sdlc.FACTORY_DIR / "catalog.toml").read_text())["defaults"]["script"]
        self.assertNotIn("transient_exits", written)
        self.assertEqual(sdlc.load_catalog().defaults["script"]["transient_exits"], [causes.TEMPFAIL])

    def test_the_settings_are_checked(self):
        catalog = sdlc.load_catalog()
        for key, bad in (("transient_exits", [0]), ("transient_exits", "75"), ("binds", "sometimes")):
            self.assertTrue(sdlc._setting_problems("script" if key != "binds" else "human", key, bad, catalog, None), (key, bad))
        for key, good in (("transient_exits", []), ("transient_exits", [75, 111]), ("binds", "head")):
            self.assertEqual(sdlc._setting_problems("script" if key != "binds" else "human", key, good, catalog, None), [])


class BoundDecisionTests(Cases):
    GATED = {"approve": {"binds": "head"}, "verify": {"requires": {"approve": ["approved"]}}}

    def run_to(self, work: str = "", **changes):
        repo = self.project(process(**(changes or self.GATED)), "true")
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            self.to_verify(p, run, work)
            entry = {e["id"]: e for e in flow.plan(p, "feature")}["verify"]
            return p, run, entry

    def test_a_decision_for_the_work_as_it_was_stands_while_the_work_is_unchanged(self):
        p, run, entry = self.run_to()
        approved = next(s for s in runlog.get(run.id).steps if s.step == "approve")
        self.assertEqual(approved.basis, flow.version(runlog.get(run.id)) or approved.basis)
        self.assertTrue(approved.basis)
        self.assertEqual(flow.unmet(p, runlog.get(run.id), entry), "")

    def test_it_is_asked_again_once_the_work_changed_after_it(self):
        p, run, entry = self.run_to(work="new.txt")  # build commits a file after the approval
        why = flow.unmet(p, runlog.get(run.id), entry)
        self.assertIn("was given for the work at", why)
        self.assertIn("must be asked again", why)
        done = flow.execute(p, run.id, "verify")
        self.assertFalse(done["ok"])  # the step does not run on work nobody approved
        self.assertIn("asked again", done["outputs"]["note"])

    def test_a_decision_that_binds_to_nothing_stands_whatever_changed(self):
        p, run, entry = self.run_to(work="new.txt", verify={"requires": {"approve": ["approved"]}})
        self.assertEqual(flow.unmet(p, runlog.get(run.id), entry), "")
        self.assertEqual([s.basis for s in runlog.get(run.id).steps if s.step == "approve"], [""])


TIER = '[[verify.tier]]\nname = "slow"\nwhen = ["slow/**", "*.sql"]\ncommands = ["exit 9"]\n'


DOCS = '[[verify.tier]]\nname = "docs"\nwhen = ["docs/**"]\ncommands = []\n'


class TierTests(Cases):
    """A project declares which of its tests go with which paths: a change runs the tiers of the paths it touches, and a
    path nobody declared runs every tier."""

    def verified(self, work: str, tiers: str = TIER):
        repo = self.project(process(), "true", tiers)
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            self.to_verify(p, run, work)
            return flow.execute(p, run.id, "verify")

    def test_a_change_to_what_a_tier_covers_runs_it(self):
        done = self.verified("one.sql")
        self.assertFalse(done["ok"])
        self.assertEqual([h["name"] for h in done["hooks"]], ["true", "exit 9"])

    def test_a_step_can_ask_for_every_tier_whatever_changed(self):
        repo = self.project(process(verify={"inputs": {"tiers": "all"}}), "true", TIER + DOCS)
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            (Path(run.root) / "docs").mkdir()
            self.to_verify(p, run, "docs/a.md")  # touches nothing a tier with commands covers
            done = flow.execute(p, run.id, "verify")
        self.assertFalse(done["ok"])
        self.assertEqual([h["name"] for h in done["hooks"]], ["true", "exit 9"])

    def named(self, work: str) -> dict:
        """The verify step asked for the tier `slow` by name, on a change to `work`."""
        repo = self.project(process(verify={"inputs": {"tiers": "slow"}}), "exit 7", TIER + DOCS)
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            (Path(run.root) / "docs").mkdir(exist_ok=True)
            self.to_verify(p, run, work)
            done = flow.execute(p, run.id, "verify")
        runlog.finish(run.id, "ok")  # one run on the project at a time
        self.run_id = run.id
        return done

    def test_a_step_that_names_a_tier_runs_only_it_when_the_change_touches_its_paths(self):
        done = self.named("one.sql")
        self.assertFalse(done["ok"])
        self.assertEqual([h["name"] for h in done["hooks"]], ["exit 9"])  # not the gate's own commands

    def test_a_step_that_names_a_tier_passes_at_once_when_the_change_does_not_touch_it(self):
        for work in ("docs/a.md", "other.txt"):  # a path nobody declared selects no named tier either
            with self.subTest(work):
                done = self.named(work)
                self.assertTrue(done["ok"], done)
                self.assertEqual(done["hooks"], [])

    def kept(self, done: dict) -> str:
        """The record a step that names its tiers keeps: which ran and how, or why none did."""
        self.assertIn("tiers.md", [k["name"] for k in done["outputs"]["kept"]])
        return (outputs.folder(self.run_id, "verify", 1) / "tiers.md").read_text()

    def test_a_step_that_names_a_tier_keeps_what_ran_and_how_it_ended(self):
        said = self.kept(self.named("one.sql"))
        self.assertIn("slow: ran", said)
        self.assertIn("`exit 9`: failed (exit 9)", said)

    def test_a_step_that_names_a_tier_it_did_not_run_keeps_that_nothing_was_selected(self):
        said = self.kept(self.named("docs/a.md"))
        self.assertIn("Nothing ran", said)
        self.assertIn("slow: not run, the change touches none of its paths (slow/**, *.sql)", said)

    def test_a_tier_the_project_does_not_have_is_nothing_to_run(self):
        repo = self.project(process(verify={"inputs": {"tiers": "evals"}}), "exit 7", TIER)
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            self.to_verify(p, run, "one.sql")
            done = flow.execute(p, run.id, "verify")
        self.assertTrue(done["ok"], done)
        self.assertEqual(done["hooks"], [])
        self.run_id = run.id
        self.assertIn("evals: not run, the project has no tier of that name", self.kept(done))

    def ran_tier(self, tier: str) -> tuple[dict, Path]:
        """The verify step asked for the tier `slow` by name, on a change it touches: its result and its folder."""
        repo = self.project(process(verify={"inputs": {"tiers": "slow"}}), "exit 7", tier)
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            self.to_verify(p, run, "one.sql")
            done = flow.execute(p, run.id, "verify")
        runlog.finish(run.id, "ok")
        self.run_id = run.id
        return done, outputs.folder(run.id, "verify", 1)

    def test_each_command_keeps_its_whole_output_and_the_record_shows_the_first_failure_first(self):
        tier = ('[[verify.tier]]\nname = "slow"\nwhen = ["*.sql"]\ncommands = [\'echo fine\', '
                '\'seq 1 300; echo "FAIL: test_a"; seq 301 400; echo "FAIL: test_b"; echo "2 failed"; exit 1\']\n')
        done, out = self.ran_tier(tier)
        self.assertFalse(done["ok"])
        kept = sorted(k["name"] for k in done["outputs"]["kept"] if k["name"].startswith("output-"))
        self.assertEqual(kept, ["output-1.txt", "output-2.txt"])  # a passing command's too
        whole = (out / "output-2.txt").read_text()
        for line in ("1", "150", "300", "FAIL: test_a", "400", "FAIL: test_b", "2 failed"):
            self.assertIn(f"\n{line}\n", whole)  # nothing cut
        said = self.kept(done)
        self.assertIn("output-2.txt", said)
        self.assertLess(said.index("FAIL: test_a"), said.index("2 failed"))  # the first failure first, then the verdict
        self.assertNotIn("\n    150\n", said)  # the view shows part: the rest is in the file

    def test_a_tier_that_declares_its_result_keeps_it_whole_and_the_record_shows_every_case(self):
        got = json.loads(EVAL_RESULT.read_text())
        case = got["cases"][0]
        missed = json.loads(json.dumps(case))
        missed["name"], missed["aggregates"] = "missed-case", {"score": 0.67, "passRate": 0}
        missed["arms"]["with"][0]["graders"][0].update(passed=False, explanation="no match for limits\\.py")
        got["cases"] = [{**case, "name": f"case-{i:02}"} for i in range(12)] + [missed]
        got["aggregates"] = {"casesTotal": 13, "casesPassed": 12, "overallScore": 0.97, "overallPassRate": 0.92}
        source = self.base / "result.json"
        source.write_text(json.dumps(got, indent=2))
        tier = ('[[verify.tier]]\nname = "slow"\nwhen = ["*.sql"]\nresult = "aggregate-result.json"\n'
                f'commands = [\'cp {source} "$FACTORY_OUT/aggregate-result.json"\']\n')
        done, out = self.ran_tier(tier)
        self.assertTrue(done["ok"], done)
        self.assertEqual((out / "aggregate-result.json").read_bytes(), source.read_bytes())  # kept whole
        said = self.kept(done)
        for i in range(12):
            self.assertIn(f"| case-{i:02} | 1.00 | 100% | 1 | $0.05 |", said)
        self.assertIn("| missed-case | 0.67 | 0% | 1 | $0.05 |", said)
        self.assertIn("missed-case: names-file: no match for limits", said)
        self.assertIn("13 cases, 12 passed", said)
        rows = [line for line in said.splitlines() if line.strip().startswith("| ") and "| case |" not in line]
        self.assertTrue(rows[0].strip().startswith("| missed-case |"))  # what missed leads; every case stays
        self.assertEqual(len(rows), 13)

    def test_a_tier_whose_declared_result_was_not_written_fails_the_step(self):
        tier = '[[verify.tier]]\nname = "slow"\nwhen = ["*.sql"]\nresult = "aggregate-result.json"\ncommands = ["true"]\n'
        done, _ = self.ran_tier(tier)
        self.assertFalse(done["ok"])
        self.assertIn("aggregate-result.json was not written", self.kept(done))

    def test_a_change_to_a_path_nobody_declared_runs_every_tier(self):
        done = self.verified("other.txt")
        self.assertFalse(done["ok"])
        self.assertEqual([h["name"] for h in done["hooks"]], ["true", "exit 9"])

    def test_a_tier_with_no_commands_declares_paths_that_need_only_the_gate(self):
        repo = self.project(process(), "true", TIER + DOCS)
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            (Path(run.root) / "docs").mkdir()
            self.to_verify(p, run, "docs/a.md")
            done = flow.execute(p, run.id, "verify")
        self.assertTrue(done["ok"])
        self.assertEqual([h["name"] for h in done["hooks"]], ["true"])

    def test_the_tiers_are_checked_when_the_config_loads(self):
        root = Path(self.tmp.name)
        for text, needle in (('[[verify.tier]]\nname = "a"\nwhen = []\ncommands = ["x"]\n', "when must be a non-empty list"),
                             ('[[verify.tier]]\nname = "a"\nwhen = ["a"]\ncommands = [""]\n', "commands must be a list of text"),
                             ('[[verify.tier]]\nname = "a"\nwhen = ["a"]\n', "commands must be a list of text"),
                             ('[[verify.tier]]\nname = "a"\nwhen = ["a"]\ncommands = ["x"]\nextra = 1\n', "unknown key extra"),
                             ('[[verify.tier]]\nname = "a"\nwhen = ["a"]\ncommands = ["x"]\nresult = "a/b.json"\n',
                              "result must be a file name"),
                             (TIER + TIER, "must be distinct")):
            with self.assertRaisesRegex(config.ConfigError, needle):
                config.parse(root, text, root / ".factory.toml", "p")

    def test_a_glob_matches_the_whole_path(self):
        cfg = config.parse(Path(self.tmp.name), TIER + DOCS, Path("x"), "p")
        names = lambda *paths: [t.name for t in config.tiers_for(cfg, list(paths))]  # noqa: E731
        self.assertEqual(names("slow/a/b.py"), ["slow"])
        self.assertEqual(names("one.sql"), ["slow"])
        self.assertEqual(names("docs/a.md"), ["docs"])
        self.assertEqual(names("docs/a.md", "slow/b.py"), ["slow", "docs"])
        self.assertEqual(names("deep/one.sql"), ["slow", "docs"])  # `*.sql` is the top folder's: undeclared, so every tier
        self.assertEqual(names(), [])  # nothing changed: no tier

    def test_with_no_tiers_declared_a_change_runs_the_gate(self):
        done = self.verified("other.txt", tiers="")
        self.assertTrue(done["ok"])
        self.assertEqual([h["name"] for h in done["hooks"]], ["true"])


class GateRuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        (self.repo / ".factory" / "processes").mkdir(parents=True)
        (self.repo / ".factory.toml").write_text("")

    def errors(self, steps) -> list[str]:
        (self.repo / ".factory" / "processes" / "p.json").write_text(json.dumps(
            {"name": "P", "description": "d", "runs_in": ["engine"], "triggers": [{"manual": True, "on": "project"}],
             "steps": steps}))
        return sdlc.check(config.load(self.repo)).errors

    DEPLOY = {"id": "ship", "block": "factory:machine", "env": "staging"}

    def test_a_step_that_deploys_after_a_decision_must_require_one(self):
        text = "\n".join(self.errors([{"id": "gate", "block": "factory:approve"}, self.DEPLOY]))
        self.assertIn("step `ship`: it touches deploy after the decision at `gate` but requires none of them", text)

    def test_requiring_it_satisfies_the_rule(self):
        errors = self.errors([{"id": "gate", "block": "factory:approve"},
                              {**self.DEPLOY, "requires": {"gate": "approved"}}])
        self.assertEqual([e for e in errors if "requires none" in e], [])

    def test_a_flow_with_no_decision_is_not_this_rules_to_judge(self):
        self.assertEqual([e for e in self.errors([self.DEPLOY]) if "requires none" in e], [])


class SleepTests(Cases):
    """A step the machine's sleep cut short has no verdict: it runs again after every sleep, and never asks (each cut
    is a new sleep, one the OS recorded inside the attempt). A run an earlier version ended interrupted can be resumed
    by a person."""

    def interrupted(self, times: int):
        repo = self.project(process(), "true")
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            for _ in range(times):
                flow.begin(p, run.id, "design")
                flow.end(p, run.id, "design", "interrupted")
            return p, run, flow.advance(p, runlog.get(run.id))

    def test_a_step_the_machine_slept_through_runs_again_and_counts_as_no_failure(self):
        _, run, nxt = self.interrupted(1)
        self.assertEqual((nxt["state"], nxt["step"]["id"]), ("step", "design"))
        got = runlog.get(run.id)
        self.assertEqual((got.failures("design"), got.interruptions("design")), (0, 1))

    def test_a_script_step_the_machine_slept_through_ends_interrupted_not_failed(self):
        for code, slept, want in ((1, True, ("interrupted", "")), (1, False, ("failed", runlog.CHANGE)),
                                  (0, True, ("ok", ""))):
            with self.subTest(code=code, slept=slept):
                repo = self.project(process(), f"exit {code}")
                run = runlog.start(SHOP, str(repo), "feature", target="task", subject=f"{code}{slept}")
                asked: list[str] = []
                with self.merged(repo) as p:
                    self.to_verify(p, run)
                    flow.execute(p, run.id, "verify", slept=lambda begun: (asked.append(begun), slept)[1])
                row = runlog.get(run.id).steps[-1]
                self.assertEqual((row.result, row.cause), want)
                self.assertEqual(asked, [] if code == 0 else [row.begun])  # since the step began, asked once

    def test_a_lost_script_step_ends_as_a_script_step_not_by_the_agents_contract(self):
        """The server gave a script try up and its worker is gone (no try ends its row): its end is a script step's,
        the world's failure or, slept through, interrupted, and HEAD its command moved breaks no agent's contract."""
        class Died(Exception):
            pass

        for slept, want in ((False, ("failed", runlog.WORLD)), (True, ("interrupted", ""))):
            with self.subTest(slept=slept):
                repo = self.project(process(), "git commit --allow-empty -qm own")  # a script may commit
                run = runlog.start(SHOP, str(repo), "feature", target="task", subject=f"lost{slept}")
                asked: list[str] = []
                with self.merged(repo) as p:
                    self.to_verify(p, run)
                    began = outputs.head(Path(run.root))
                    with self.assertRaises(Died), mock.patch.object(flow, "_close_script", side_effect=Died):
                        flow.execute(p, run.id, "verify", attempt=1)  # its command ran, then the worker went
                    self.assertNotEqual(outputs.head(Path(run.root)), began)
                    ended = flow.end(p, run.id, "verify", "failed", "heartbeat timeout", attempt=1, checked=True,
                                     cause=runlog.WORLD, lost=lambda begun: (asked.append(begun), slept)[1])
                row = runlog.get(run.id).steps[-1]
                self.assertEqual((row.step, row.result, row.cause), ("verify", *want))
                self.assertNotIn("HEAD moved", ended["outputs"]["note"])
                self.assertEqual(asked, [row.begun])  # from the step's start, asked once

    def test_a_lost_script_try_still_running_ends_its_own_row_before_the_step_is_ended(self):
        """The server gave a script try up while its command still runs: the step's end waits for that try, which ends
        its own row, and says what it recorded; the next attempt begins after both, on a row of its own."""
        repo = self.project(process(), "exit 1")
        run = runlog.start(SHOP, str(repo), "feature", target="task", subject="still running")
        ending: list[dict] = []
        threads: list[threading.Thread] = []
        with self.merged(repo) as p:
            self.to_verify(p, run)

            def lost_meanwhile(pid: int) -> None:  # its command runs, holding the attempt: the step's end is asked now
                threads.append(threading.Thread(target=lambda: ending.append(flow.end(
                    p, run.id, "verify", "failed", "heartbeat timeout", attempt=1, checked=True, cause=runlog.WORLD,
                    lost=lambda begun: False))))
                threads[0].start()

            ran = flow.execute(p, run.id, "verify", attempt=1, started=lost_meanwhile)
            threads[0].join()
        self.assertEqual([(s.step, s.attempt, s.result, s.cause) for s in runlog.get(run.id).steps][-1],
                         ("verify", 1, "failed", runlog.CHANGE))  # the try's own end: its command failed
        self.assertEqual((ran["result"], ending[0]["result"], ending[0].get("already")), ("failed", "failed", True))

    def test_a_lost_script_try_that_asked_a_person_is_not_ended_a_second_time(self):
        """The server gave a script try up while its command failed the same way again: the try asks a person whether
        the step runs again, leaving its row open on purpose; the step's lost end says that and asks nothing more."""
        repo = self.project(process(), "exit 75")  # the world's, each time
        run = runlog.start(SHOP, str(repo), "feature", target="task", subject="asked")
        ending: list[dict] = []
        threads: list[threading.Thread] = []
        with self.merged(repo) as p:
            self.to_verify(p, run)
            flow.execute(p, run.id, "verify", attempt=1)
            flow.advance(p, runlog.get(run.id))

            def lost_meanwhile(pid: int) -> None:  # the second try's command runs, holding its attempt
                threads.append(threading.Thread(target=lambda: ending.append(flow.end(
                    p, run.id, "verify", "failed", "heartbeat timeout", attempt=2, checked=True, cause=runlog.WORLD,
                    lost=lambda begun: False))))
                threads[0].start()

            ran = flow.execute(p, run.id, "verify", attempt=2, started=lost_meanwhile)
            threads[0].join()
        self.assertEqual((ran["result"], ending[0]["result"]), ("asks", "asks"))
        row = runlog.get(run.id).steps[-1]
        self.assertEqual((row.step, row.attempt, row.ended), ("verify", 2, None))  # open, until a person answers
        self.assertEqual(len([a for a in agentsession.asks(run.id, "verify") if not a["answer"]]), 1)
        self.assertEqual([c["attempt"] for c in flow._cause_lines(run.id, "verify")], [1, 2])  # no try kept twice

    def test_a_lost_script_try_held_for_an_event_is_not_ended(self):
        """A script try whose commands said it waits for an event leaves its row open on purpose: lost, its end says it
        waits."""
        repo = self.project(process(), "true")
        run = runlog.start(SHOP, str(repo), "feature", target="task", subject="waits")
        with self.merged(repo) as p:
            self.to_verify(p, run)
            row = runlog.begin(run.id, "verify")
            out = outputs.folder(run.id, "verify", row.attempt)
            out.mkdir(parents=True, exist_ok=True)
            outputs.result_path(out).write_text(json.dumps({"summary": "not yet", "waits": {"pr": "1"}}))  # its word
            runlog.await_event(run.id, ["demo.came"], {"pr": "1"})
            ended = flow.end(p, run.id, "verify", "failed", "heartbeat timeout", attempt=row.attempt, checked=True,
                             cause=runlog.WORLD, lost=lambda begun: False)
        self.assertEqual(ended["result"], "waiting")
        self.assertEqual((runlog.get(run.id).steps[-1].ended, flow._cause_lines(run.id, "verify")), (None, []))

    def test_a_lost_re_read_of_a_woken_waiting_step_ends_as_lost_not_as_waiting(self):
        """A waiting step was woken and its commands read the state again (the read removed their result file) when the
        server gave the try up: the run is still held for the old wait, but this try never said it waits. Its end is
        the world's failure, kept as a cause, or, slept through, interrupted."""
        for slept, want in ((False, ("failed", runlog.WORLD)), (True, ("interrupted", ""))):
            with self.subTest(slept=slept):
                repo = self.project(process(), "true")
                run = runlog.start(SHOP, str(repo), "feature", target="task", subject=f"re-read{slept}")
                with self.merged(repo) as p:
                    self.to_verify(p, run)
                    row = runlog.begin(run.id, "verify")
                    outputs.folder(run.id, "verify", row.attempt).mkdir(parents=True, exist_ok=True)
                    runlog.await_event(run.id, ["demo.came"], {"pr": "1"})  # the old wait; its result file is gone
                    ended = flow.end(p, run.id, "verify", "failed", "heartbeat timeout", attempt=row.attempt,
                                     checked=True, cause=runlog.WORLD, lost=lambda begun: slept)
                last = runlog.get(run.id).steps[-1]
                self.assertEqual((ended["result"], last.result, last.cause), (want[0], *want))
                self.assertIsNotNone(last.ended)
                self.assertEqual(len(flow._cause_lines(run.id, "verify")), 0 if slept else 1)  # the loss is recorded

    def test_it_runs_again_after_every_sleep_and_never_ends_for_it(self):
        _, run, nxt = self.interrupted(8)  # no count: however often the machine sleeps
        self.assertEqual((nxt["state"], nxt["step"]["id"], nxt["how"]), ("step", "design", "conversation"))
        self.assertEqual(runlog.get(run.id).interruptions("design"), 8)

    def test_a_person_resumes_a_run_that_ended_interrupted_and_the_step_runs_again(self):
        p, run, _ = self.interrupted(1)
        runlog.finish(run.id, "interrupted")  # as an earlier version ended it
        ended = runlog.get(run.id)
        self.assertTrue(runlog.resumable(ended))
        runlog.reopen(run.id)
        nxt = flow.advance(p, runlog.get(run.id))
        self.assertEqual((nxt["state"], nxt["step"]["id"]), ("step", "design"))

    def test_a_resumed_run_whose_cut_step_the_flow_has_since_dropped_goes_on_after_the_last_one_it_kept(self):
        """A resume reads the flow as merged now: a step removed meanwhile is not a failed run."""
        repo = self.project(process(), "true")
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            flow.answer(p, run.id, "approve", "approved")
            flow.begin(p, run.id, "build")
            flow.end(p, run.id, "build", "interrupted")
        runlog.finish(run.id, "interrupted")  # as an earlier version ended it
        dropped = process()
        dropped["steps"] = [s for s in dropped["steps"] if s["id"] != "build"]
        dropped["steps"][-1].pop("on_fail")  # it went back to the step that is gone
        runlog.reopen(run.id)
        with self.merged(self.project(dropped, "true")) as now:
            nxt = flow.advance(now, runlog.get(run.id))
        self.assertEqual((nxt["state"], nxt["step"]["id"]), ("step", "verify"))

    def test_an_interrupted_run_whose_last_step_was_not_cut_short_is_not_resumable(self):
        repo = self.project(process(), "true")
        run = runlog.start(SHOP, str(repo), "feature")
        runlog.finish(run.id, "interrupted")
        self.assertFalse(runlog.resumable(runlog.get(run.id)))


class GoneStepTests(Cases):
    """A flow edited while a run was down can lose the step the run stopped at: resuming goes on after the last step
    done that the flow still has, and a resume that failed can be tried again."""

    def stopped_at_a_step_the_flow_lost(self):
        repo = self.project(process(), "true")
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            runlog.begin(run.id, "a-step-since-removed")
            runlog.end(run.id, "interrupted")
            runlog.finish(run.id, "interrupted")
            runlog.reopen(run.id)
            return p, run

    def test_a_resumed_run_goes_on_after_the_last_step_done_that_the_flow_still_has(self):
        p, run = self.stopped_at_a_step_the_flow_lost()
        nxt = flow.advance(p, runlog.get(run.id))
        self.assertEqual((nxt["state"], nxt["step"]["id"]), ("step", "approve"))  # design is done; approve follows it

    def test_a_run_nobody_resumed_still_ends_failed_when_its_step_is_gone(self):
        repo = self.project(process(), "true")
        run = runlog.start(SHOP, str(repo), "feature")
        with self.merged(repo) as p:
            runlog.begin(run.id, "a-step-since-removed")
            runlog.end(run.id, "ok")
            end = flow.advance(p, runlog.get(run.id))
        self.assertEqual((end["state"], end["result"]), ("done", "failed"))

    def test_a_resume_that_failed_can_be_tried_again(self):
        _, run = self.stopped_at_a_step_the_flow_lost()
        runlog.finish(run.id, "failed")
        self.assertTrue(runlog.resumable(runlog.get(run.id)))


if __name__ == "__main__":
    unittest.main()
