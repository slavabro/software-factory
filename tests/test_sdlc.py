"""The SDLC layer: the factory catalog, blocks and templates, a project's processes, and the CLI.
Run: python3 -m unittest discover -s tests"""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from dataclasses import fields
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import cli, config, sdlc  # noqa: E402

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "factory"


def process(**over):
    """A minimal valid process: one script step, started by hand."""
    base = {"name": "Sample", "runs_in": ["engine"], "triggers": [{"manual": True}],
            "steps": [{"id": "verify", "block": "factory:verify"}]}
    base.update(over)
    return base


class Project(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        self.write(".factory.toml", "[verify]\ncommands = ['true']\n")  # a flow that verifies needs the project's own gate

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text if isinstance(text, str) else json.dumps(text))

    def proc(self, pid, data):
        self.write(f".factory/processes/{pid}.json", data)

    def errors(self):
        return sdlc.check(config.load(self.root)).errors

    def assertProblem(self, needle):
        errors = self.errors()
        self.assertTrue(any(needle in e for e in errors), f"{needle!r} not in {errors}")

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--repo", str(self.root), "sdlc", *argv])
        return code, out.getvalue(), err.getvalue()


class FactoryLayer(unittest.TestCase):
    def test_catalog_and_blocks_load(self):
        catalog = sdlc.load_catalog()
        blocks = sdlc.factory_blocks(catalog)
        self.assertIn("factory:upgrade", blocks)
        self.assertEqual({b.kind for b in blocks.values()} - set(sdlc.KINDS), set())
        self.assertEqual(catalog.executors, ["session", "engine"])  # only what runs flows

    def test_every_agent_runs_a_skill_that_exists(self):
        for block in sdlc.factory_blocks().values():
            if block.kind == "agent":
                self.assertTrue((PLUGIN / "skills" / block.skill / "SKILL.md").is_file(), block.ref)

    def test_run_from_names_a_config_setting(self):
        names = {f.name for f in fields(config.Config)}
        for block in sdlc.factory_blocks().values():
            if block.run_from:
                self.assertIn(block.run_from, names, block.ref)

    def test_every_template_validates_in_a_plain_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = sdlc.load(config.load(Path(tmp)))
            events = set(project.catalog.events)
            for tid in sdlc.starters():
                data = sdlc.shipped(tid)  # a variant of the main flow is a patch: judged whole
                found = sdlc.process_problems(data, project, events | sdlc.emitted(data, project.blocks))
                # what a starter needs of a project (its `[verify]`) is asked when a run starts, not of a plain repo
                self.assertEqual([x for x in found if sdlc.NEEDS_UNSET not in x], [], tid)

    def test_feature_delivery_looks_after_verify_and_again_after_gate(self):
        """The look step runs outside the agent's box (a script block); Complete reads the first look, the merge report
        and its approval the second, taken at the head the approval binds."""
        self.assertEqual(sdlc.factory_blocks()["factory:look"].kind, "script")
        flow = sdlc.shipped("feature-delivery")
        steps = {s["id"]: s for s in flow["steps"]}
        order = [s["id"] for s in flow["steps"]]
        self.assertEqual(order[order.index("verify") + 1], "look")
        self.assertEqual(order[order.index("gate") + 1], "look-again")
        for sid in ("look", "look-again"):
            self.assertEqual((steps[sid]["block"], steps[sid]["makes"]), ("factory:look", ["looks.md"]))
            self.assertEqual(steps[sid]["on_fail"]["back_to"], "build")
        self.assertEqual(steps["complete"]["inputs"]["looks"], {"from": "look", "file": "looks.md"})
        self.assertEqual(steps["report-merge"]["inputs"]["looks"], {"from": "look-again", "file": "looks.md"})
        self.assertIn({"from": "look-again", "file": "looks.md"}, steps["approve-merge"]["review"]["files"])
        self.assertTrue(any("factory look --check" in h["run"] for h in steps["design"]["after"]))

    def test_every_shipped_variant_fits_the_shipped_main_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".factory.toml").write_text("[verify]\ncommands = ['true']\n")
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            report = sdlc.check(config.load(Path(tmp)))
        self.assertEqual([w for w in report.warnings if "does not fit" in w], [])

    def test_a_broken_catalog_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = (sdlc.FACTORY_DIR / "catalog.toml").read_text().replace("[defaults.script]", "[defaults.script]\nautonomy = 1")
            (Path(tmp) / "catalog.toml").write_text(text)
            with self.assertRaisesRegex(sdlc.SdlcError, "autonomy: not a script setting"):
                sdlc.load_catalog(Path(tmp))


class StagesUnderAPatch(unittest.TestCase):
    BASE = {"steps": [{"id": "a", "block": "x", "stage": "Design"}, {"id": "b", "block": "x"},
                      {"id": "c", "block": "x", "stage": "Build"}, {"id": "d", "block": "x", "stage": "Land"},
                      {"id": "e", "block": "x"}]}

    def stages(self, **patch) -> list:
        got, problems = sdlc.apply_patch(self.BASE, {"patch": patch}, "p")
        self.assertEqual(problems, [])
        return sdlc.stages(got["steps"])

    def test_skipping_the_step_that_starts_a_stage_keeps_the_stage(self):
        self.assertEqual(self.stages(skip=["d"]), [("Design", ["a", "b"]), ("Build", ["c"]), ("Land", ["e"])])
        self.assertEqual(self.stages(skip=["c"]), [("Design", ["a", "b"]), ("Land", ["d", "e"])])

    def test_a_new_stage_inside_one_takes_the_rest_of_it(self):
        got = self.stages(insert=[{"after": "d", "step": {"id": "q", "block": "x", "stage": "QA"}}])
        self.assertEqual(got, [("Design", ["a", "b"]), ("Build", ["c"]), ("Land", ["d"]), ("QA", ["q", "e"])])

    def test_a_renamed_stage_is_renamed_for_what_follows_even_past_a_skip(self):
        self.assertEqual(self.stages(set={"d": {"stage": "Ship"}}, skip=["d"])[-1], ("Land", ["e"]))  # gone with it
        self.assertEqual(self.stages(set={"d": {"stage": "Ship"}})[-1], ("Ship", ["d", "e"]))

    def test_every_edit_of_the_stages_round_trips_as_a_patch(self):
        def flow(*pairs):
            return {"steps": [{"id": i, "block": "x", **({"stage": s} if s else {})} for i, s in pairs]}

        for name, changed in {
            "merge": flow(("a", "Design"), ("b", ""), ("c", ""), ("d", "Land"), ("e", "")),
            "split": flow(("a", "Design"), ("b", "Plan"), ("c", "Build"), ("d", "Land"), ("e", "")),
            "rename": flow(("a", "Think"), ("b", ""), ("c", "Build"), ("d", "Land"), ("e", "")),
            "remove a start": flow(("a", "Design"), ("b", ""), ("d", "Land"), ("e", "")),
            "merge then remove": flow(("a", "Design"), ("b", ""), ("d", "Land"), ("e", "")),
            "remove, staying in the stage before": flow(("a", "Design"), ("b", ""), ("c", "Build"), ("e", "")),
        }.items():
            with self.subTest(name):
                made = sdlc.diff_to_patch(self.BASE, changed)
                again, problems = sdlc.apply_patch(self.BASE, made, "p")
                self.assertEqual((again, problems), (changed, []))


class Cron(unittest.TestCase):
    def test_valid(self):
        for cron in ("0 6 * * 1", "*/15 * * * *", "0 2 1-7 * 0,6", "30 22 * 1-12/3 7"):
            self.assertIsNone(sdlc.cron_problem(cron), cron)

    def test_invalid(self):
        for cron in ("0 6 * *", "60 * * * *", "0 24 * * *", "0 0 0 * *", "* * * * 8", "a * * * *", "*/0 * * * *", 5):
            self.assertIsNotNone(sdlc.cron_problem(cron), cron)


class Processes(Project):
    def test_a_valid_process_passes(self):
        self.proc("sample", process())
        self.assertEqual(self.errors(), [])

    def test_only_what_runs_is_accepted(self):
        # a step's kind is its block's, its stage its own key; settings nothing runs are simply unknown
        self.proc("sample", process(colour="blue", stages=[]))
        self.assertProblem("unknown key `colour`")
        self.assertProblem("a step's stage is its own `stage`")
        self.proc("sample", process(steps=[{"id": "verify", "type": "check", "block": "factory:verify"}]))
        self.assertProblem("unknown key `type`")
        steps = [{"id": "up", "block": "factory:upgrade", "autonomy": "pr", "tools": [], "fresh_context": True}]
        self.proc("sample", process(steps=steps))
        for key in ("autonomy", "tools", "fresh_context"):
            self.assertProblem(f"unknown key `{key}`")
        self.proc("sample", process(limits={"concurrent": 1}))
        self.assertProblem("limits: unknown `concurrent`")

    def test_block_must_exist_and_run_where_the_process_runs(self):
        self.proc("sample", process(steps=[{"id": "verify", "block": "factory:nope"}]))
        self.assertProblem("block `factory:nope` not found")
        self.proc("sample", process(runs_in=["ci"], steps=[{"id": "up", "block": "factory:upgrade"}]))
        self.assertProblem("runs_in: unknown executor `ci`")

    def test_settings_are_checked_against_the_catalog(self):
        self.proc("sample", process(steps=[{"id": "up", "block": "factory:upgrade", "model": "gpt", "budget_minutes": 0}]))
        for needle in ("model: `gpt`", "budget_minutes"):
            self.assertProblem(needle)

    def test_a_model_means_its_own_context(self):
        # a session-capable flow may name a model on any agent step: that step runs as a fresh subagent on it
        self.proc("sample", process(runs_in=["session"], steps=[{"id": "up", "block": "factory:upgrade", "model": "opus"}]))
        self.assertEqual(self.errors(), [])

    def test_triggers(self):
        self.proc("sample", process(triggers=[{"schedule": "0 25 * * *"}]))
        self.assertProblem("outside 0-23")
        self.proc("sample", process(triggers=[{"event": "nothing.happened"}]))
        self.assertProblem("unknown event `nothing.happened`")
        self.proc("sample", process(triggers=[{"event": "pr.merged", "schedule": "0 1 * * *"}]))
        self.assertProblem("exactly one of event, schedule, manual")
        self.proc("sample", process(triggers=[{"manual": {"inputs": {"task": "task"}}}]))
        self.assertProblem('by hand is {"manual": true}')

    def test_a_steps_stage_starts_a_stage_until_the_next(self):
        steps = [{"id": "a", "block": "factory:verify", "stage": "Check"}, {"id": "b", "block": "factory:tasks"},
                 {"id": "c", "block": "factory:specs", "stage": "More"}]
        self.assertEqual(sdlc.stages(steps), [("Check", ["a", "b"]), ("More", ["c"])])
        self.assertEqual(sdlc.stages([{"id": "a"}, {"id": "b", "stage": "Later"}]), [("", ["a"]), ("Later", ["b"])])
        self.proc("sample", process(steps=steps))
        self.assertEqual(self.errors(), [])
        steps[2]["stage"] = "Check"
        self.proc("sample", process(steps=steps))
        self.assertProblem("stage `Check` starts twice")
        steps[2]["stage"] = ""
        self.proc("sample", process(steps=steps))
        self.assertProblem("stage must be a name")

    def test_human_exits_trust_and_check_on_fail(self):
        steps = [{"id": "a", "block": "factory:verify", "on_fail": {"back_to": "b", "retries": 2}},
                 {"id": "b", "block": "factory:approve", "exits": {"approved": "nowhere", "maybe": "end"},
                  "trusted_since": "2026-12-01"}]
        self.proc("sample", process(steps=steps))
        for needle in ("on_fail.back_to: `b` is not an earlier step", "exits.approved: `nowhere`", "exits: `maybe`",
                       "belongs only to a step that asks until-trusted"):
            self.assertProblem(needle)
        steps[1] = {"id": "b", "block": "factory:approve", "asks": "when"}
        self.proc("sample", process(steps=steps))
        self.assertProblem("asks: `when` is not one of always, until-trusted, never")

    def test_parallel_steps(self):
        steps = [{"id": "both", "steps": [{"id": "x", "block": "factory:verify"}]}]
        self.proc("sample", process(steps=steps))
        self.assertProblem("two or more `steps`")
        steps[0]["steps"].append({"id": "x", "block": "factory:tasks", "stage": "Inner"})
        self.proc("sample", process(steps=steps))
        self.assertProblem("step id `x` is used twice")
        self.assertProblem("takes the group's stage")

    def test_needs_a_config_setting(self):
        self.write(".factory.toml", "[verify]\ncommands = []\n")
        self.proc("sample", process())
        self.assertProblem("needs `verify` set in .factory.toml")

    def test_three_kinds_and_a_scripts_settings(self):
        # a block's kind is agent, script or human (D-31): any other is refused
        self.write(".factory/blocks/old.toml", 'kind = "check"\nname = "Old"\ndoes = "x"\nrun = ["true"]\n'
                                               'runs_in = ["session"]\n')
        self.proc("sample", process())
        self.assertProblem("`kind` must be one of agent, script, human")
        (self.root / ".factory/blocks/old.toml").unlink()
        for good in ("stop", "continue", {"back_to": "up"}):
            steps = [{"id": "up", "block": "factory:upgrade"}, {"id": "v", "block": "factory:verify", "on_fail": good}]
            self.write(".factory.toml", "[verify]\ncommands = ['true']\n")
            self.proc("sample", process(steps=steps))
            self.assertEqual(sdlc.check(config.load(self.root)).errors, [], good)
        self.proc("sample", process(steps=[{"id": "v", "block": "factory:verify", "on_fail": "sometimes"}]))
        self.assertProblem("on_fail: `stop`, `continue`")
        self.proc("sample", process(steps=[{"id": "v", "block": "factory:verify", "announce": "not an event"}]))
        self.assertProblem("announce: `not an event` is not an event name")
        self.proc("sample", process(steps=[{"id": "e", "block": "factory:emit"}]))
        self.assertProblem("a script with no commands of its own announces an event")
        self.proc("sample", process(steps=[{"id": "v", "block": "factory:verify", "blocking": False}]))
        self.assertProblem("unknown key `blocking`")

    def test_an_event_cycle_is_a_warning(self):
        def loop(on, emits):
            return process(triggers=[{"event": on}], steps=[{"id": "v", "block": "factory:verify"},
                                                            {"id": "e", "block": "factory:emit", "announce": emits}])
        self.proc("one", loop("a.done", "b.done"))
        self.proc("two", loop("b.done", "a.done"))
        report = sdlc.check(config.load(self.root))
        self.assertEqual(report.errors, [])
        self.assertEqual(len(report.warnings), 1)
        self.assertIn("one → two → one", report.warnings[0])


class ProjectLayer(Project):
    def test_project_blocks_and_skills(self):
        self.write(".factory/blocks/design.toml", textwrap.dedent("""
            kind = "agent"
            name = "Design"
            does = "Writes a design."
            skill = "design-task"
            runs_in = ["session"]
            [defaults]
            model = "opus"
        """))
        self.proc("sample", process(runs_in=["session"], steps=[{"id": "d", "block": "repo:design"}]))
        self.assertProblem("skill `design-task` not found in .claude/skills")
        self.write(".claude/skills/design-task/SKILL.md", "---\nname: design-task\ndescription: Designs.\n---\n")
        self.assertEqual(self.errors(), [])
        self.proc("sample", process(runs_in=["session"], steps=[{"id": "d", "block": "skill:design-task"}]))
        self.assertEqual(self.errors(), [])  # the skill itself, no block file
        self.write(".factory/blocks/old.toml", 'kind = "agent"\nname = "O"\ndoes = "o"\nskill = "design-task"\n'
                                              'runs_in = ["session"]\ntools = ["github-read"]\n')
        self.assertProblem("unknown key `tools`")

    def test_sdlc_settings_extend_the_catalog(self):
        self.write(".factory.toml", '[verify]\ncommands = ["true"]\n[sdlc]\ndir = "ops/factory"\nextra_models = ["local"]\nextra_events = ["deploy.paged"]\n')
        self.write("ops/factory/processes/sample.json", json.dumps(process(
            triggers=[{"event": "deploy.paged"}], steps=[{"id": "up", "block": "factory:upgrade", "model": "local"}])))
        self.assertEqual(self.errors(), [])

    def test_sdlc_dir_must_stay_inside_the_repo(self):
        self.write(".factory.toml", '[sdlc]\ndir = "../elsewhere"\n')
        with self.assertRaisesRegex(config.ConfigError, "sdlc.dir"):
            config.load(self.root)


class Cli(Project):
    def test_new_from_a_template_then_check_and_show(self):
        code, out, _ = self.run_cli("new", "upgrade", "--from", "upgrade")
        self.assertEqual(code, 0, out)
        written = json.loads((self.root / ".factory/processes/upgrade.json").read_text())
        self.assertEqual(written["steps"], [{"id": "upgrade", "block": "factory:upgrade", "stage": "Upgrade"}])
        self.assertEqual(self.run_cli("check")[0], 0)
        code, out, _ = self.run_cli("show", "upgrade", "--json")
        step = json.loads(out)["steps"][0]
        self.assertEqual((step["type"], step["settings"]["model"]), ("agent", {"value": "sonnet", "from": "block"}))
        self.assertEqual(self.run_cli("new", "upgrade", "--from", "upgrade")[0], 1)  # never overwrites

    def test_block_card_lists_where_it_is_used(self):
        self.proc("sample", process())
        code, out, _ = self.run_cli("block", "factory:verify", "--json")
        self.assertEqual(json.loads(out)["used_by"], ["sample:verify", "doctor:gate", "feature-delivery:verify", "quality-fix:verify"])  # and the factory's own flows
        self.assertEqual(self.run_cli("block", "factory:nope")[0], 1)

    def test_check_fails_with_every_problem_named(self):
        self.proc("sample", process(runs_in=["mars"]))
        code, out, err = self.run_cli("check")
        self.assertEqual(code, 1)
        self.assertIn("sample.json: runs_in: unknown executor `mars`", out)
        self.assertIn("FAILED", err)

    def test_the_writer_refuses_an_invalid_process(self):
        project = sdlc.load(config.load(self.root))
        with self.assertRaises(sdlc.SdlcError):
            sdlc.write_process(project, "bad", process(steps=[]))
        self.assertFalse((self.root / ".factory/processes/bad.json").exists())


class ShowSays(Project):
    """`show` names, per step, the guidance a project added and the block it put in the factory's place."""

    def setUp(self):
        super().setUp()
        for name in ("mine", "design-task"):
            self.write(f".claude/skills/{name}/SKILL.md", f"---\nname: {name}\ndescription: Does {name}.\n---\n")

    def steps(self, text=""):
        self.write(".factory.toml", "[verify]\ncommands = ['true']\n" + text)
        self.proc("sample", process(runs_in=["session"], steps=[
            {"id": "design", "block": "skill:design-task"}, {"id": "review", "block": "factory:skills-review"},
            {"id": "verify", "block": "factory:verify"}]))
        code, out, _ = self.run_cli("show", "sample", "--json")
        self.assertEqual(code, 0, out)
        return {s["id"]: s for s in json.loads(out)["steps"]}

    def test_neither_prints_nothing_new(self):
        steps = self.steps()
        self.assertEqual([(s["guidance"], s["replaced_by"]) for s in steps.values()], [("", "")] * 3)
        text = self.run_cli("show", "sample")[1]
        self.assertNotIn("guidance", text)
        self.assertNotIn("replaced by", text)

    def test_guidance_is_named_on_its_step(self):
        self.write(".factory/guidance/design-task.md", "Keep it short.\n")
        steps = self.steps()
        self.assertEqual(steps["design"]["guidance"], ".factory/guidance/design-task.md")
        self.assertEqual((steps["review"]["guidance"], steps["design"]["replaced_by"]), ("", ""))
        self.assertIn("guidance .factory/guidance/design-task.md", self.run_cli("show", "sample")[1])

    def test_a_replacement_is_named_on_the_step_that_names_the_factory_block(self):
        steps = self.steps('[sdlc]\nreplace = { "factory:skills-review" = "skill:mine" }\n')
        self.assertEqual((steps["review"]["replaced_by"], steps["review"]["guidance"]), ("skill:mine", ""))
        self.assertEqual(steps["design"]["replaced_by"], "")
        self.assertIn("replaced by skill:mine", self.run_cli("show", "sample")[1])

    def test_both_name_the_replacements_own_guidance(self):
        self.write(".factory/guidance/mine.md", "Ours.\n")
        self.write(".factory/guidance/skills-review.md", "The factory skill's: not what runs.\n")
        steps = self.steps('[sdlc]\nreplace = { "factory:skills-review" = "skill:mine" }\n')
        self.assertEqual((steps["review"]["replaced_by"], steps["review"]["guidance"]),
                         ("skill:mine", ".factory/guidance/mine.md"))
        text = self.run_cli("show", "sample")[1]
        self.assertLess(text.index("replaced by skill:mine"), text.index("guidance .factory/guidance/mine.md"))


if __name__ == "__main__":
    unittest.main()
