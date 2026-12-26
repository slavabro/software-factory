"""The SDLC layer: the factory catalog, blocks and templates, a project's processes, and the CLI.
Run: python3 -m unittest discover -s tests"""

import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from dataclasses import fields
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import cli, config, flow, runlog, sdlc, starts  # noqa: E402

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


class WorkThatNothingLands(Project):
    """A block whose work other blocks take up (`needs_after`): the upgrade, which prepares a PR and opens none, and
    keeps tasks it cannot file."""
    ALONE = [{"id": "upgrade", "block": "factory:upgrade"}]
    WHY = "step `upgrade` leaves work for a later step (\"Open the PR\")"
    UNFILED = "step `upgrade` leaves work for a later step (\"File the tasks\")"

    def start_problem(self, pid):
        return starts.check(sdlc.load(config.load(self.root)), pid, "engine", "project", "")

    def test_a_lone_upgrade_step_is_a_warning_and_does_not_start(self):
        self.proc("up", process(steps=self.ALONE))
        found = sdlc.check(config.load(self.root))
        self.assertEqual(found.errors, [])
        self.assertTrue(any(self.WHY in w for w in found.warnings), found.warnings)
        self.assertIn(self.WHY, self.start_problem("up"))
        self.proc("up", process(steps=[*self.ALONE, {"id": "open-pr", "block": "factory:open-pr"}]))
        self.assertFalse(any(self.WHY in w for w in sdlc.check(config.load(self.root)).warnings))
        self.assertIn(self.UNFILED, self.start_problem("up"))  # its kept tasks.json: nothing would file it (#519)
        self.proc("up", process(steps=[*self.ALONE, {"id": "file-tasks", "block": "factory:task-file"},
                                       {"id": "open-pr", "block": "factory:open-pr"}]))
        self.assertEqual(self.start_problem("up"), "")

    def test_a_lone_efficiency_step_does_not_start_with_nothing_to_file_its_tasks(self):
        self.proc("eff", process(steps=[{"id": "efficiency", "block": "factory:efficiency"}]))
        self.assertIn("step `efficiency` leaves work for a later step (\"File the tasks\")", self.start_problem("eff"))
        self.proc("eff", process(steps=[{"id": "efficiency", "block": "factory:efficiency"},
                                        {"id": "file-tasks", "block": "factory:task-file"}]))
        self.assertEqual(self.start_problem("eff"), "")

    def test_needs_after_is_one_block_or_a_list_of_them(self):
        self.assertEqual(sdlc._needs_after({"needs_after": "factory:open-pr"}), ["factory:open-pr"])
        self.assertEqual(sdlc._needs_after({"needs_after": ["a", "b"]}), ["a", "b"])
        self.assertEqual(sdlc._needs_after({"needs_after": 3}), [])

    def test_a_condition_on_a_step_the_flow_lacks_does_not_start(self):
        self.proc("odd", process(steps=[{"id": "verify", "block": "factory:verify"},
                                        {"id": "moved", "block": "factory:changed-since", "inputs": {"step": "gate"}}]))
        self.assertIn("inputs.step: `gate` is not an earlier step", self.start_problem("odd"))

    def test_an_old_upgrade_run_that_is_resumed_is_refused_at_its_step_and_starts_no_agent(self):
        """What the refusal raises is what the engine ends the run `failed` with (engine/workflows/flow.py, `flow_fail`)."""
        self.proc("upgrade", process(steps=self.ALONE))
        project = sdlc.load(config.load(self.root))
        run = runlog.start("old", str(self.root), "upgrade", executor="engine")
        runlog.begin(run.id, "upgrade", "m")
        runlog.end(run.id, "failed", cause=runlog.CHANGE)
        runlog.finish(run.id, "failed")
        runlog.reopen(run.id)
        self.assertEqual(flow.advance(project, runlog.get(run.id))["step"]["id"], "upgrade")
        with self.assertRaisesRegex(flow.FlowError, re.escape(self.WHY)):
            flow.begin(project, run.id, "upgrade", own_session=True)
        after = runlog.get(run.id)
        self.assertEqual((len(after.steps), after.open_step), (1, None))

    def test_a_delivery_run_recorded_with_the_old_step_ids_goes_on_after_its_answer(self):
        with flow.at_library() as library:
            run = runlog.start("old", str(self.root), "feature-delivery", target="task", subject="7")
            for step in ("build", "docs", "verify", "gate", "open-pr", "recheck", "report-merge"):
                runlog.begin(run.id, step)
                runlog.end(run.id, "ok")
            self.assertEqual(flow.advance(library, runlog.get(run.id))["step"]["id"], "approve-merge")
            runlog.begin(run.id, "approve-merge")
            runlog.end(run.id, "approved", person=True)
            self.assertEqual(flow.advance(library, runlog.get(run.id))["step"]["id"], "queue")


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

    def test_every_shipped_flow_looks_once_after_the_review_gate(self):
        """The look step runs outside the agent's box (a script block), once, after the review gate, so it sees the head
        the merge approval binds; the merge report and its approval show it. Complete reads no look."""
        self.assertEqual(sdlc.factory_blocks()["factory:look"].kind, "script")
        for name in sdlc.starters():
            looks = [s for s in sdlc.shipped(name).get("steps", []) if s.get("block") == "factory:look"]
            self.assertLessEqual(len(looks), 1, name)
        flow = sdlc.shipped("feature-delivery")
        steps = {s["id"]: s for s in flow["steps"]}
        order = [s["id"] for s in flow["steps"]]
        self.assertGreater(order.index("look"), order.index("checks"))  # it looks at the head CI judged
        self.assertEqual((steps["look"]["block"], steps["look"]["makes"]), ("factory:look", ["looks.md"]))
        self.assertEqual(steps["look"]["on_fail"]["back_to"], "build")
        self.assertNotIn("inputs", steps["complete"])
        self.assertEqual(steps["report-merge"]["inputs"]["looks"], {"from": "look", "file": "looks.md"})
        self.assertIn({"from": "look", "file": "looks.md"}, steps["approve-merge"]["review"]["files"])

    def test_every_step_that_writes_the_design_is_followed_by_the_design_checks(self):
        """The design's rules belong to the blocks that write it (design, its revision, its review), so a review that
        breaks the looks is re-asked in its own session, never caught later by look-plan after a second design."""
        catalog, blocks = sdlc.load_catalog(), sdlc.factory_blocks()
        for ref in ("factory:design-task", "factory:review-design"):
            with self.subTest(ref):  # one check that judges from the run: there, its looks, its scope
                self.assertEqual([h["run"] for h in blocks[ref].defaults.get("after", [])][:2],
                                 ["factory task step scope", "factory task step review-files"])
        for name in sdlc.starters():
            for step in sdlc.shipped(name).get("steps", []):
                if step.get("block") in ("factory:design-task", "factory:review-design"):
                    with self.subTest(flow=name, step=step["id"]):
                        after, where = sdlc.resolve(step, blocks[step["block"]], catalog)["after"]
                        self.assertEqual(where, "block")  # never a flow's own copy that drifts
        # the build and Complete write it too (the checklist, the Files table when the build needs more): a table a
        # later step can't read ended a run at scope, one CI pass from landing
        for ref in ("factory:implement-feature", "factory:complete-feature"):
            with self.subTest(ref):
                self.assertEqual([h["run"] for h in blocks[ref].defaults.get("after", [])][:1], ["factory task step scope"])
        # sync-docs also runs where no design is, so the design flow's Docs step, which edits its design, says it
        docs = {s["id"]: s for s in sdlc.shipped("feature-delivery")["steps"]}["docs"]
        after, _ = sdlc.resolve(docs, blocks[docs["block"]], catalog)["after"]
        self.assertEqual([h["run"] for h in after][:2], ["factory task step scope", "factory skillcheck . --strict"])

    def test_feature_delivery_says_before_the_design_approval_what_will_be_looked_at(self):
        self.assertEqual(sdlc.factory_blocks()["factory:look-plan"].kind, "script")
        flow = sdlc.shipped("feature-delivery")
        steps = {s["id"]: s for s in flow["steps"]}
        order = [s["id"] for s in flow["steps"]]
        self.assertEqual(order[order.index("review") + 1], "look-plan")
        self.assertLess(order.index("look-plan"), order.index("report"))
        self.assertEqual((steps["look-plan"]["block"], steps["look-plan"]["makes"]), ("factory:look-plan", ["looks.md"]))
        self.assertEqual(steps["look-plan"]["on_fail"]["back_to"], "design")
        self.assertEqual(steps["report"]["inputs"]["looks"], {"from": "look-plan", "file": "looks.md"})
        self.assertIn({"from": "look-plan", "file": "looks.md"}, steps["approve"]["review"]["files"])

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

    def test_a_retired_count_of_tries_still_loads_and_is_said_with_what_decides_now(self):
        steps = [{"id": "build", "block": "factory:verify", "transient_retries": 2},
                 {"id": "verify", "block": "factory:verify", "on_fail": {"back_to": "build", "retries": 3}}]
        for bad in (2, -1, "x"):  # any value: it is not read
            with self.subTest(value=bad):
                self.proc("sample", process(limits={"check_retries": bad}, steps=steps))
                report = sdlc.check(config.load(self.root))
                self.assertEqual(report.errors, [])
                said = "\n".join(report.warnings)
                for key in ("limits.check_retries", "step `build`: transient_retries", "step `verify`: on_fail.retries"):
                    self.assertIn(f"{key} is no longer read", said)
                self.assertIn("the same cause again asks you", said)

    def test_block_must_exist_and_run_where_the_process_runs(self):
        self.proc("sample", process(steps=[{"id": "verify", "block": "factory:nope"}]))
        self.assertProblem("block `factory:nope` not found")
        self.proc("sample", process(runs_in=["ci"], steps=[{"id": "up", "block": "factory:upgrade"}]))
        self.assertProblem("runs_in: unknown executor `ci`")

    def test_settings_are_checked_against_the_catalog(self):
        self.proc("sample", process(steps=[{"id": "up", "block": "factory:upgrade", "model": "gpt"}]))
        self.assertProblem("model: `gpt`")

    def test_nothing_the_factory_ships_sets_a_retired_setting(self):
        import tomllib

        root = Path(__file__).resolve().parents[1]
        for path in sorted([*(root / "plugins/factory/sdlc").rglob("*.json"), *(root / "plugins/factory/sdlc").rglob("*.toml"),
                            *(root / ".factory/processes").glob("*.json")]):
            data = json.loads(path.read_text()) if path.suffix == ".json" else tomllib.loads(path.read_text())

            def keys(node: object, at: str = "") -> set[str]:
                if isinstance(node, dict):
                    return {f"{at}{k}" for k in node} | {x for k, v in node.items() for x in keys(v, f"{at}{k}.")} \
                        | {x for v in node.values() for x in keys(v)}
                if isinstance(node, list):
                    return {x for v in node for x in keys(v)}
                return set()
            with self.subTest(path=str(path.relative_to(root))):
                self.assertEqual(keys(data) & set(sdlc.RETIRED_SETTINGS), set())

    def test_nothing_the_factory_ships_caps_a_runs_cost(self):
        """A run's cost cap is the person's (`limits.budget_usd`): a big task costs what it costs, so no flow, block or
        process the factory ships sets one for them."""
        root = Path(__file__).resolve().parents[1]
        for path in sorted((root / "plugins/factory/sdlc").rglob("*.json")):
            data = json.loads(path.read_text())
            with self.subTest(path=str(path.relative_to(root))):
                self.assertNotIn("budget_usd", data.get("limits", {}) if isinstance(data, dict) else {})
                steps = data.get("steps", []) if isinstance(data, dict) else []
                self.assertFalse([s.get("id") for s in steps if isinstance(s, dict) and "budget_usd" in s])

    def test_a_retired_setting_loads_and_is_said_once_with_what_decides_instead(self):
        """No wall time bounds an agent step now: a flow or block that still sets one loads, and the check says to
        delete it, by the one table of retired settings (sdlc.RETIRED_SETTINGS)."""
        self.proc("sample", {**process(steps=[{"id": "up", "block": "factory:upgrade", "budget_minutes": 0}]),
                             "limits": {"budget_minutes": 30}})
        report = sdlc.check(config.load(self.root))
        self.assertEqual(report.errors, [])
        for key in ("step `up`: budget_minutes", "limits.budget_minutes"):
            self.assertEqual(sum(key in w and "no longer read" in w for w in report.warnings), 1, (key, report.warnings))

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

    def test_a_schedule_may_say_why_only_a_person_chooses_it_and_nothing_else_may(self):
        self.proc("sample", process(triggers=[{"schedule": "0 6 * * 1", "chosen": "no event asks for it"}]))
        self.assertEqual(self.errors(), [])
        self.proc("sample", process(triggers=[{"schedule": "0 6 * * 1", "chosen": " "}]))
        self.assertProblem("`chosen`: why only a person can choose it, in words")
        self.proc("sample", process(triggers=[{"event": "pr.merged", "chosen": "no event asks for it"}]))
        self.assertProblem("unknown key `chosen`")  # an event says when: there is nothing to choose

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
        steps = [{"id": "a", "block": "factory:verify", "on_fail": {"back_to": "b"}},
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


class ScriptOutcomes(Project):
    """A script block declares the words it may report (`outcomes`); its step routes `ok` and those words (`exits`)."""

    def gate(self, outcomes='["conflict"]'):
        self.write(".factory/blocks/gate.toml", 'kind = "script"\nname = "Gate"\ndoes = "Gates."\nrun = ["true"]\n'
                                                f'runs_in = ["engine"]\noutcomes = {outcomes}\n')

    def steps(self, exits):
        return [{"id": "fix", "block": "factory:verify"}, {"id": "g", "block": "repo:gate", "exits": exits}]

    def test_a_script_routes_ok_and_the_words_its_block_reports(self):
        self.gate()
        self.proc("sample", process(steps=self.steps({"ok": "end", "conflict": "fix"})))
        self.assertEqual(self.errors(), [])

    def test_a_word_the_block_does_not_report_is_refused(self):
        self.gate()
        self.proc("sample", process(steps=self.steps({"flaky": "fix"})))
        self.assertProblem("exits: `flaky` is not `ok` or a word block `repo:gate` reports (conflict)")
        self.proc("sample", process(steps=[{"id": "v", "block": "factory:verify", "exits": {"conflict": "end"}}]))
        self.assertProblem("exits: `conflict` is not `ok` or a word block `factory:verify` reports (none)")

    def test_a_scripts_exit_target_is_a_step(self):
        self.gate()
        self.proc("sample", process(steps=self.steps({"conflict": "nowhere"})))
        self.assertProblem("exits.conflict: `nowhere` is not a step of this process")

    def test_a_bad_outcomes_word_is_refused(self):
        for bad in ('"conflict"', '["Conflict"]', '["world"]', '["change"]', '["engine"]', '["resumed"]', '["ok"]', '["failed"]',
                    '["a", "a"]', "[1]"):
            self.gate(bad)
            self.proc("sample", process(steps=self.steps({"ok": "end"})))
            self.assertProblem("`outcomes`")
        self.write(".factory/blocks/gate.toml", 'kind = "agent"\nname = "G"\ndoes = "g"\nskill = "upgrade"\n'
                                                'runs_in = ["engine"]\noutcomes = ["conflict"]\n')
        self.proc("sample", process(steps=[{"id": "g", "block": "repo:gate"}]))
        self.assertProblem("only a script block has `outcomes`")

    def test_a_human_steps_exits_are_checked_as_before(self):
        self.proc("sample", process(steps=[{"id": "b", "block": "factory:approve", "exits": {"conflict": "end"}}]))
        self.assertProblem("exits: `conflict` is not an outcome (approved")

    def test_a_scripts_routes_are_its_steps_never_a_default(self):
        self.write(".factory/blocks/gate.toml", 'kind = "script"\nname = "Gate"\ndoes = "Gates."\nrun = ["true"]\n'
                                                'runs_in = ["engine"]\noutcomes = ["conflict"]\n'
                                                '[defaults]\nexits = {conflict = "fix"}\n')
        self.proc("sample", process(steps=self.steps({"ok": "end"})))
        self.assertProblem("defaults.exits: a script's routes name its flow's steps")

    def test_a_lap_that_passes_with_no_person_in_it_is_refused(self):
        lap = [{"id": "v", "block": "factory:verify"}, {"id": "w", "block": "factory:verify", "exits": {"ok": "v"}}]
        self.proc("sample", process(steps=lap))
        self.assertProblem("steps `v` → `w` → `v` go round when each passes, with no person in the lap")
        asked = [lap[0], {"id": "ask", "block": "factory:approve"}, lap[1]]
        self.proc("sample", process(steps=asked))
        self.assertEqual(self.errors(), [])
        maybe = [lap[0], {"id": "ask", "block": "factory:approve", "when": "hold_releases"}, lap[1]]
        self.proc("sample", process(steps=maybe))  # a person who may be skipped gates nothing
        self.assertProblem("steps `v` → `ask` → `w` → `v` go round")
        forward = [lap[0], {"id": "w", "block": "factory:verify", "exits": {"ok": "end"}}]
        self.proc("sample", process(steps=forward))
        self.assertEqual(self.errors(), [])

    def test_a_lap_whose_only_person_may_not_be_asked_is_refused(self):
        for asks in ("until-trusted", "never"):
            with self.subTest(asks=asks):
                self.proc("sample", process(steps=[{"id": "v", "block": "factory:verify"},
                                                   {"id": "ask", "block": "factory:approve", "asks": asks},
                                                   {"id": "w", "block": "factory:verify", "exits": {"ok": "v"}}]))
                self.assertProblem("steps `v` → `ask` → `w` → `v` go round")

    def test_a_lap_with_no_side_step_and_no_scripts_ok_exit_is_checked_as_before(self):
        # Only the edges #365 added can lap: a lap of a person's own routes passed before and passes still.
        z = {"id": "z", "block": "factory:verify"}
        for ask in ({"id": "ask", "block": "factory:approve", "when": "hold_releases", "exits": {"approved": "a"}},
                    {"id": "ask", "block": "factory:approve", "asks": "until-trusted",
                     "exits": {"approved": "a", "changes": "end"}},
                    {"id": "ask", "block": "factory:approve", "asks": "never", "exits": {"approved": "a"}}):
            with self.subTest(ask=ask):
                self.proc("sample", process(steps=[{"id": "a", "block": "factory:verify"}, ask, z]))
                self.assertEqual(self.errors(), [])

    def test_a_lap_through_a_side_step_is_refused(self):
        self.proc("sample", process(steps=[
            {"id": "a", "block": "factory:verify"},
            {"id": "ask", "block": "factory:approve", "asks": "never", "exits": {"approved": "fix"}},
            {"id": "b", "block": "factory:verify"},
            {"id": "fix", "block": "factory:verify", "side": True},
            {"id": "fix2", "block": "factory:approve", "side": True, "asks": "never", "exits": {"approved": "a"}}]))
        self.assertProblem("steps `a` → `ask` → `fix` → `fix2` → `a` go round")

    def test_a_lap_through_a_called_flow_is_refused(self):
        self.proc("inner", process(name="Inner", steps=[{"id": "x", "block": "factory:verify"}]))
        self.proc("sample", process(steps=[{"id": "v", "block": "factory:verify"},
                                           {"id": "c", "block": "factory:flow", "flow": "inner"},
                                           {"id": "w", "block": "factory:verify", "exits": {"ok": "v"}}]))
        self.assertProblem("steps `v` → `c.x` → `w` → `v` go round")

    def test_a_replaced_blocks_missing_word_names_the_block_that_runs(self):
        self.write(".factory.toml", "[verify]\ncommands = ['true']\n[sdlc]\nreplace = { \"factory:landed\" = "
                                    "\"repo:mygate\" }\n")
        self.write(".factory/blocks/mygate.toml", 'kind = "script"\nname = "G"\ndoes = "g"\nrun = ["true"]\n'
                                                  'runs_in = ["engine", "session"]\n')
        self.proc("sample", process(steps=[{"id": "fix", "block": "factory:verify"},
                                           {"id": "g", "block": "factory:landed", "exits": {"conflict": "fix"}}]))
        self.assertProblem("exits: `conflict` is not `ok` or a word block `repo:mygate` (in place of "
                           "`factory:landed`) reports (none)")


class HandsOver(Project):
    """A script block names the catalog's actions its step may start (`hands_over`)."""

    def block(self, hands_over, kind="script"):
        rest = 'run = ["true"]' if kind == "script" else 'skill = "upgrade"'
        self.write(".factory/blocks/give.toml", f'kind = "{kind}"\nname = "Give"\ndoes = "Gives."\n{rest}\n'
                                                f'runs_in = ["engine"]\nhands_over = {hands_over}\n')
        self.proc("sample", process(steps=[{"id": "give", "block": "repo:give"}]))

    def test_a_script_hands_over_the_catalogs_actions_on_any_target(self):
        self.block('["task.start", "settings.change"]')
        self.assertEqual(self.errors(), [])
        self.assertEqual(sdlc.load(config.load(self.root)).blocks["repo:give"].hands_over, ["task.start", "settings.change"])

    def test_an_agent_an_empty_list_and_an_unknown_action_are_refused(self):
        self.block('["task.start"]', kind="agent")
        self.assertProblem("only a script block has `hands_over`")
        for bad in ("[]", '["task.nope"]', '"task.start"', "[1]"):
            self.block(bad)
            self.assertProblem("`hands_over` must be a list of the catalog's actions")


class Preapproved(Project):
    """A human step may pass on a run's own data, when an earlier step kept a file that says so."""

    def ask(self, rule):
        self.proc("sample", process(steps=[{"id": "check", "block": "factory:verify"},
                                           {"id": "ask", "block": "factory:approve", "preapproved": rule}]))

    def test_the_rule_names_the_data_and_the_file(self):
        self.ask({"data": "design_preapproved", "if_kept": {"from": "check", "file": "auto-ok.md"}})
        self.assertEqual(self.errors(), [])

    def test_a_rule_with_no_file_or_an_extra_key_is_refused(self):
        kept = {"from": "check", "file": "auto-ok.md"}
        for bad in ({"data": "x"}, {"data": "x", "if_kept": kept, "always": True}, {"kept": kept}, "yes",
                    {"data": "X y", "if_kept": kept}, {"data": "x", "if_kept": {"from": "check"}},
                    {"data": "x", "if_kept": {**kept, "file": "../a"}}):
            self.ask(bad)
            self.assertProblem('preapproved: {"data"')


    def test_with_no_data_only_a_script_steps_file_may_pass_it(self):
        self.ask({"if_kept": {"from": "check", "file": "yes.md"}})  # a command applied the project's rule
        self.assertEqual(self.errors(), [])
        self.proc("sample", process(steps=[{"id": "think", "block": "factory:quick-change", "model": "sonnet"},
                                           {"id": "ask", "block": "factory:approve",
                                            "preapproved": {"if_kept": {"from": "think", "file": "yes.md"}}}]))
        self.assertProblem("with no `data`, `if_kept.from` names an earlier script step (`think` is not one)")


class Revisions(Project):
    """A `resume` step is the resumed step again (#456): checked for the flow's author, filled in from that step, and
    offered at a decision only where a route leads to it."""

    STEPS = [
        {"id": "design", "block": "factory:design-task", "model": "opus", "makes": ["design.md"],
         "instructions": "Write it."},
        {"id": "approve", "block": "factory:approve",
         "exits": {"revise": "revise-design", "changes": "design", "rejected": "end"}},
        {"id": "revise-design", "block": "factory:design-task", "side": True, "resume": "design",
         "instructions": "Only that.", "exits": {"ok": "approve"}},
        {"id": "verify", "block": "factory:verify"},
    ]

    def with_steps(self, **changed):
        """STEPS with step `id` changed (a value of None drops the key)."""
        steps = json.loads(json.dumps(self.STEPS))
        for sid, over in changed.items():
            step = next(s for s in steps if s["id"] == sid.replace("_", "-"))
            step.update(over)
            for key in [k for k, v in over.items() if v is None]:
                del step[key]
        self.proc("sample", process(steps=steps, runs_in=["session", "engine"]))

    def test_a_revise_route_and_its_step_check_clean(self):
        self.with_steps()
        self.assertEqual(self.errors(), [])

    def test_each_mistake_is_named_for_the_flows_author(self):
        for changed, words in (
            ({"revise_design": {"exits": {"ok": "approve", "done": "verify"}}}, "exits: `done` is not `ok`"),
            ({"revise_design": {"resume": "approve"}}, "resume: `approve` is not an earlier agent step"),
            ({"revise_design": {"block": "factory:implement-feature"}},
             "resume: `design` runs block `factory:design-task`, and this step `factory:implement-feature`"),
            ({"revise_design": {"side": None}}, "resume: only an answer or a failure leads to it: set `side: true`"),
            ({"approve": {"exits": {"revise": "verify", "changes": "design"}}},
             "exits.revise: `verify` is not a step that resumes another"),
        ):
            with self.subTest(changed=changed):
                self.with_steps(**changed)
                self.assertProblem(words)

    def test_a_revise_path_that_cannot_end_where_it_should_is_said_in_words(self):
        # a side path of the resume step and a check after it: each step says where the run goes on
        steps = json.loads(json.dumps(self.STEPS))
        del steps[2]["exits"]
        steps.insert(3, {"id": "recheck", "block": "factory:verify", "side": True, "exits": {"ok": "approve"}})
        self.proc("sample", process(steps=steps, runs_in=["session", "engine"]))
        self.assertProblem("step `revise-design`: resume: say where the run goes on when it is done: `exits.ok`")
        # alone, the path is left out with the route to it, as any side path that cannot run (a note, not an error)
        for changed, words in (({"revise_design": {"resume": "nowhere"}}, "resumes `nowhere`, which this flow does not have"),
                               ({"revise_design": {"exits": None}}, "end its side path with a step whose `exits.ok`")):
            with self.subTest(changed=changed):
                self.with_steps(**changed)
                report = sdlc.check(config.load(self.root))
                self.assertEqual(report.errors, [])
                self.assertTrue(any("`approve` exits.revise → `revise-design` is left out" in w and words in w
                                    for w in report.warnings), report.warnings)

    def test_a_resume_step_takes_the_resumed_steps_settings_unless_it_sets_its_own(self):
        made = {s["id"]: s for s in sdlc.resumed_steps(self.STEPS)}
        revise = made["revise-design"]
        self.assertEqual((revise["model"], revise["makes"], revise["block"]),
                         ("opus", ["design.md"], "factory:design-task"))
        self.assertEqual(revise["instructions"], "Write it.\n\nOnly that.")  # the step's own after the resumed one's
        self.assertEqual(made["design"], self.STEPS[0])  # every other step as it was
        own = sdlc.resumed_steps([self.STEPS[0], {**self.STEPS[2], "model": "haiku", "instructions": ""}])
        self.assertEqual((own[1]["model"], own[1]["instructions"]), ("haiku", "Write it."))
        self.assertEqual(sdlc.resumed_steps([{"id": "x", "resume": "gone"}]), [{"id": "x", "resume": "gone"}])
        self.assertEqual(self.STEPS[2]["instructions"], "Only that.")  # pure: the input is not changed

    def test_a_patch_that_skips_the_resumed_step_checks_clean_and_offers_no_revise_there(self):
        from sfactory import flow
        patch = json.loads(sdlc.starters()["design-to-main"].read_text())["patch"]  # the file, before it is applied
        del patch["set"]["revise-merge"]  # a project's copy from before #456: build is skipped, revise-merge resumes it
        self.write(".factory.toml", '[verify]\ncommands = ["true"]\n[ci]\ngate = "Tests"\n')
        self.proc("lean", {"extends": "factory:feature-delivery", "name": "Lean", "patch": patch})
        report = sdlc.check(config.load(self.root))
        self.assertEqual(report.errors, [])
        self.assertTrue(any("resumes `build`, which this flow does not have" in w for w in report.warnings),
                        report.warnings)
        outcomes = {e["id"]: e["outcomes"] for e in flow.plan(sdlc.load(config.load(self.root)), "lean")
                    if e["kind"] == "human"}
        self.assertNotIn("revise", outcomes["approve-merge"])
        self.assertIn("revise", outcomes["approve"])  # the design is still there to revise

    def test_every_shipped_flow_checks_clean_and_offers_revise_as_designed(self):
        from sfactory import flow
        self.write(".factory.toml", '[verify]\ncommands = ["true"]\n[ci]\ngate = "Tests"\n')
        project = sdlc.load(config.load(self.root))
        for fid in sdlc.starters():  # a flow a project copies (a document's) is checked as the project's copy
            if fid not in project.processes:
                self.proc(fid, sdlc.shipped(fid))
        self.assertEqual(self.errors(), [])
        project = sdlc.load(config.load(self.root))
        # (flow, decision) -> (the step it resumes, where the run goes on): the design's table
        designed = {
            ("feature-delivery", "approve"): ("design", "report"),
            ("feature-delivery", "approve-merge"): ("build", "gate"),  # reviewed, pushed, and CI runs on it
            ("quick-change", "approve-merge"): ("build", "gate"),
            ("incident", "approve"): ("write", "check"),  # a revision is checked against the template like the first
            ("architecture-doc", "approve"): ("write", "check"),
            ("release-notes", "approve"): ("write", "check"),
            ("task-intake", "approve"): ("draft", "check"),
            ("quality-fix", "approve"): ("design", "report"),
            ("design-to-main", "approve-merge"): ("design", "complete"),
        }
        for fid in sdlc.starters():
            plan = {e["id"]: e for e in flow.plan(project, fid)}
            for (pid, step), (resumes, then) in designed.items():
                if pid != fid:
                    continue
                with self.subTest(flow=fid, step=step):
                    self.assertIn("revise", plan[step]["outcomes"])
                    side = plan[plan[step]["exits"]["revise"]]
                    self.assertEqual((side["resume"], side["exits"]["ok"], side["side"]), (resumes, then, True))
                    self.assertEqual(side["block"], plan[resumes]["block"])
        move = [e for e in flow.plan(project, "move-tasks") if e["kind"] == "human"]
        self.assertTrue(move)
        self.assertFalse([e["id"] for e in move if "revise" in e["outcomes"]])  # no author agent: no Revise


class Coalesce(Project):
    """A flow that runs one at a time, woken by its events, turned off by its schedule."""

    def flow(self, **over):
        self.proc("sample", process(**{"coalesce": True, "triggers": [{"event": "task.approved"},
                                                                      {"schedule": "*/30 * * * *"}], **over}))

    def test_a_project_flow_with_a_schedule_may_coalesce(self):
        self.flow()
        self.assertEqual(self.errors(), [])

    def test_what_a_coalesced_flow_cannot_be_is_named(self):
        self.flow(coalesce="yes")
        self.assertProblem("`coalesce` is true or false")
        self.flow(triggers=[{"event": "task.approved", "on": "task"}, {"schedule": "*/30 * * * *"}])
        self.assertProblem("a `coalesce` flow runs on the project")
        self.flow(triggers=[{"event": "task.approved"}])
        self.assertProblem("has a `schedule` trigger")
        self.flow(steps=[{"id": "ask", "block": "factory:approve"}])
        self.assertProblem("a `coalesce` flow has no human step")


class Preceding(unittest.TestCase):
    """`sdlc.preceding`: the earlier steps of a step, whose files it may take. A side step is entered only by a route,
    so it is an earlier step only of a later step on its own side path."""

    def test_preceding_skips_side_steps_for_the_normal_pass(self):
        ids, side = ["a", "b", "s", "c"], {"s"}
        self.assertEqual(sdlc.preceding(ids, side, "c"), ["a", "b"])
        self.assertEqual(sdlc.preceding(ids, side, "a"), [])
        with self.assertRaises(ValueError):
            sdlc.preceding(ids, side, "gone")

    def test_preceding_gives_a_side_step_its_own_path(self):
        ids, side = ["a", "s1", "s2", "b"], {"s1", "s2"}
        self.assertEqual(sdlc.preceding(ids, side, "s2"), ["a", "s1"])
        self.assertEqual(sdlc.preceding(ids, side, "s1"), ["a"])
        self.assertEqual(sdlc.preceding(["a", "s1", "b", "s2"], side, "s2"), ["a", "b"])  # two paths


class SideSteps(Project):
    """A side step (`"side": true`) is entered only by a route; a pass from a step of the normal pass falls through
    past it. A side step the flow cannot reach, or cannot run, is left out of what runs (callflow.expand)."""

    PATH = [{"id": "a", "block": "factory:verify", "exits": {"ok": "end"}},
            {"id": "b", "block": "factory:verify"},
            {"id": "fix", "block": "factory:verify", "side": True, "exits": {"ok": "b"}}]
    GATE = 'kind = "script"\nname = "Gate"\ndoes = "Gates."\nrun = ["true"]\nruns_in = ["engine", "session"]\n' \
           'outcomes = ["conflict"]\n'

    def made(self, pid="sample"):
        project = sdlc.load(config.load(self.root))
        return sdlc.process_steps(project, pid, project.processes[pid])["steps"]

    def steps(self, pid="sample"):
        return [s["id"] for s in self.made(pid)]

    def report(self):
        return sdlc.check(config.load(self.root))

    def test_side_is_true_or_false_on_every_kind_and_never_inside_a_group(self):
        self.proc("inner", process(name="Inner", steps=[{"id": "x", "block": "factory:verify"}]))
        for step in ({"id": "s", "block": "factory:verify", "side": "yes"},
                     {"id": "s", "block": "factory:approve", "side": 1},
                     {"id": "s", "block": "factory:flow", "flow": "inner", "side": "yes"}):
            with self.subTest(step=step):
                self.proc("sample", process(steps=[{"id": "v", "block": "factory:verify"}, step]))
                self.assertProblem("side: true or false")
        self.proc("sample", process(steps=[{"id": "p", "steps": [{"id": "x", "block": "factory:verify", "side": True},
                                                                 {"id": "y", "block": "factory:verify"}]}]))
        self.assertProblem("a step inside a parallel group is on its group's path")

    def test_a_parallel_group_is_never_a_side_step_nor_inside_a_side_call(self):
        group = {"id": "grp", "side": True, "steps": [{"id": "x", "block": "factory:verify"},
                                                      {"id": "y", "block": "factory:verify"}]}
        self.proc("sample", process(steps=[{"id": "a", "block": "factory:approve", "exits": {"changes": "grp"}},
                                           group, {"id": "b", "block": "factory:verify"}]))
        self.assertProblem("step `grp`: side: a parallel group is never a side step")
        from sfactory import flow
        project = sdlc.load(config.load(self.root))
        self.assertEqual([(e["id"], e["side"]) for e in flow.plan(project, "sample")],
                         [("a", False), ("x", False), ("y", False), ("b", False)])  # read on the normal pass
        self.proc("inner", process(name="Inner", steps=[{k: v for k, v in group.items() if k != "side"}]))
        self.proc("sample", process(steps=[{"id": "a", "block": "factory:approve", "exits": {"changes": "c"}},
                                           {"id": "b", "block": "factory:verify"},
                                           {"id": "c", "block": "factory:flow", "flow": "inner", "side": True}]))
        self.assertProblem("step `c`: a side call runs single steps: `inner` has the parallel group `c.grp`")

    def test_a_routed_side_step_stays_and_a_pass_falls_through_past_it(self):
        self.write(".factory/blocks/gate.toml", self.GATE)
        self.proc("sample", process(steps=[{"id": "g", "block": "repo:gate", "exits": {"conflict": "fix"}},
                                           *self.PATH[1:]]))
        self.assertEqual(self.report().errors, [])
        self.assertEqual(self.steps(), ["g", "b", "fix"])

    def test_a_side_step_nothing_routes_to_is_left_out_silently(self):
        self.proc("sample", process(steps=self.PATH))
        report = self.report()
        self.assertEqual((report.errors, [w for w in report.warnings if "fix" in w]), ([], []))
        self.assertEqual(self.steps(), ["a", "b"])

    def test_a_side_step_that_cannot_run_is_left_out_with_its_path_and_the_route_to_it(self):
        self.write(".factory.toml", "")  # no [verify] commands
        self.write(".factory/blocks/gate.toml", self.GATE)
        self.proc("sample", process(steps=[
            {"id": "g", "block": "repo:gate", "exits": {"conflict": "first"}},
            {"id": "first", "block": "repo:gate", "side": True},  # falls through to `fix`, which cannot run
            {"id": "fix", "block": "factory:verify", "side": True, "exits": {"ok": "g"}}]))
        report = self.report()
        self.assertEqual(report.errors, [])
        self.assertTrue(any("side step `fix`" in w and "needs `verify`" in w for w in report.warnings), report.warnings)
        made = self.made()
        self.assertEqual([s["id"] for s in made], ["g"])
        self.assertEqual(made[0]["exits"], {})  # the route to the path is gone: the word is a plain failure again

    def test_a_side_step_that_routes_to_a_step_the_flow_lacks_is_left_out(self):
        self.write(".factory/blocks/gate.toml", self.GATE)
        self.proc("sample", process(steps=[{"id": "g", "block": "repo:gate", "exits": {"conflict": "fix"}},
                                           {"id": "fix", "block": "factory:verify", "side": True,
                                            "exits": {"ok": "gone"}}]))
        report = self.report()
        self.assertEqual(report.errors, [])
        self.assertTrue(any("side step `fix` routes to `gone`" in w for w in report.warnings), report.warnings)
        self.assertEqual(self.steps(), ["g"])

    def test_a_side_path_that_runs_off_its_end_onto_the_normal_pass_is_left_out_with_a_warning(self):
        self.write(".factory/blocks/gate.toml", self.GATE)
        for last in ({"id": "fix", "block": "factory:verify", "side": True},  # no exits.ok: it passes on to `b`
                     {"id": "fix", "block": "factory:approve", "side": True}):  # a person's yes goes on, too
            with self.subTest(last=last["block"]):
                self.proc("sample", process(steps=[{"id": "g", "block": "repo:gate", "exits": {"conflict": "first"}},
                                                   {"id": "first", "block": "factory:verify", "side": True}, last,
                                                   {"id": "b", "block": "factory:verify"}]))
                report = self.report()
                self.assertEqual(report.errors, [])
                self.assertTrue(any("side step `fix` passes on to `b`, a step of the normal pass" in w
                                    for w in report.warnings), report.warnings)
                made = self.made()
                self.assertEqual([s["id"] for s in made], ["g", "b"])
                self.assertEqual(made[0]["exits"], {})  # the route is dropped: the word is a plain failure again
        self.proc("sample", process(steps=[{"id": "g", "block": "repo:gate", "exits": {"conflict": "fix"}},
                                           {"id": "b", "block": "factory:verify"},
                                           {"id": "fix", "block": "factory:verify", "side": True}]))  # the last step
        report = self.report()
        self.assertEqual(report.errors, [])
        self.assertTrue(any("side step `fix` runs off the end of the flow" in w for w in report.warnings),
                        report.warnings)  # a failure there would have ended the run ok
        made = self.made()
        self.assertEqual(([s["id"] for s in made], made[0]["exits"]), (["g", "b"], {}))
        ended = {"id": "fix", "block": "factory:verify", "side": True, "exits": {"ok": "end"}}
        self.proc("sample", process(steps=[{"id": "g", "block": "repo:gate", "exits": {"conflict": "fix"}}, ended,
                                           {"id": "b", "block": "factory:verify"}]))
        self.assertEqual(self.steps(), ["g", "fix", "b"])  # a path that says where it ends stays

    def test_a_routed_side_step_left_out_always_says_so_and_names_the_route(self):
        self.write(".factory.toml", "")  # no [verify] commands
        self.write(".factory/blocks/gate.toml", self.GATE)
        self.proc("sample", process(steps=[{"id": "g", "block": "repo:gate", "exits": {"conflict": "fix"}},
                                           {"id": "fix", "block": "factory:verify", "side": True,
                                            "exits": {"ok": "g"}}]))
        warnings = self.report().warnings
        self.assertTrue(any("`g` exits.conflict → `fix` is left out" in w for w in warnings), warnings)

    def test_a_side_step_left_out_is_still_checked_for_what_it_says(self):
        self.proc("sample", process(steps=[*self.PATH[:2], {"id": "fix", "block": "repo:nope", "side": True},
                                           {"id": "odd", "block": "factory:verify", "side": True, "colour": "red"}]))
        self.assertEqual(self.steps(), ["a", "b"])  # left out: nothing routes to them
        self.assertProblem("step `fix`: block `repo:nope` not found")
        self.assertProblem("step `odd`: unknown key `colour`")

    def test_a_normal_step_that_needs_a_side_step_left_out_is_refused(self):
        self.proc("sample", process(steps=[*self.PATH[:2],
                                           {"id": "ask", "block": "factory:approve", "side": True},
                                           {"id": "land", "block": "factory:verify", "requires": {"ask": "approved"}}]))
        self.assertProblem("step `land`: requires: `ask` is not an earlier step")

    def test_check_refuses_a_side_steps_file_for_a_normal_step(self):
        self.write(".factory/blocks/gate.toml", self.GATE)
        given = {"from": "fix", "file": "x.md"}
        path = [{"id": "g", "block": "repo:gate", "exits": {"conflict": "fix"}},
                {"id": "fix", "block": "factory:verify", "side": True, "makes": ["x.md"]},
                {"id": "fix2", "block": "factory:verify", "side": True, "inputs": {"notes": given},
                 "exits": {"ok": "g"}}]  # on the side step's own path: it ran
        self.proc("sample", process(steps=path))
        self.assertEqual(self.errors(), [])
        self.proc("sample", process(steps=[*path, {"id": "b", "block": "factory:verify", "inputs": {"notes": given}},
                                           {"id": "ask", "block": "factory:approve", "review": {"files": [given]}}]))
        self.assertProblem("step `b`: inputs.notes: `fix` is a side step off this step's path")
        self.assertProblem("step `ask`: review.files: `fix` is a side step off this step's path")

    def test_a_side_path_that_routes_into_another_is_left_out_with_a_warning(self):
        self.write(".factory/blocks/gate.toml", self.GATE)
        self.proc("sample", process(steps=[
            {"id": "g", "block": "repo:gate", "exits": {"conflict": "one"}},
            {"id": "one", "block": "factory:verify", "side": True, "exits": {"ok": "two"}},  # into the other path
            {"id": "b", "block": "factory:verify"},
            {"id": "two", "block": "factory:verify", "side": True, "exits": {"ok": "g"}}]))
        report = self.report()
        self.assertEqual(report.errors, [])
        said = [w for w in report.warnings if "`g` exits.conflict → `one` is left out" in w]
        self.assertTrue(said and "routes to `two`, a step of another side path" in said[0], report.warnings)
        self.assertEqual(self.steps(), ["g", "b"])  # `two`: nothing on the normal pass routes to it any more

    def test_a_route_from_the_normal_pass_to_a_step_the_flow_lacks_is_still_refused(self):
        self.proc("sample", process(steps=[{"id": "a", "block": "factory:approve", "exits": {"changes": "gone"}}]))
        self.assertProblem("exits.changes: `gone` is not a step of this process")

    def test_a_call_that_is_a_side_step_makes_its_steps_side_steps(self):
        self.proc("inner", process(name="Inner", steps=[{"id": "x", "block": "factory:verify"},
                                                         {"id": "y", "block": "factory:verify"}]))
        self.proc("sample", process(steps=[
            {"id": "a", "block": "factory:approve", "exits": {"changes": "c"}},
            {"id": "b", "block": "factory:verify"},
            {"id": "c", "block": "factory:flow", "flow": "inner", "side": True},
            {"id": "back", "block": "factory:verify", "side": True, "exits": {"ok": "b"}}]))  # where the path goes
        self.assertEqual(self.report().errors, [])
        self.assertEqual([(s["id"], s.get("side", False)) for s in self.made()],
                         [("a", False), ("b", False), ("c.x", True), ("c.y", True), ("back", True)])

    def test_the_plan_numbers_the_normal_pass_and_says_how_a_side_step_is_entered(self):
        self.write(".factory/blocks/gate.toml", self.GATE)
        self.proc("sample", process(runs_in=["engine", "session"], steps=[
            {"id": "g", "block": "repo:gate", "exits": {"conflict": "fix"}}, {"id": "b", "block": "factory:verify"},
            {"id": "fix", "block": "factory:verify", "side": True},
            {"id": "re", "block": "factory:verify", "side": True, "exits": {"ok": "g"}}]))
        code, out, _ = self.run_cli("plan", "sample")
        self.assertEqual(code, 0, out)
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith(" 1 g ") and "conflict → fix" in lines[0], lines)
        self.assertTrue(lines[1].startswith(" 2 b "), lines)
        self.assertTrue(lines[2].startswith(" ↳ fix ") and "side: from g (conflict)" in lines[2], lines)
        self.assertTrue(lines[3].startswith(" ↳ re ") and "side: after fix" in lines[3] and "ok → g" in lines[3],
                        lines)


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


class CodeOverAgent(Project):
    """Engineering rules §7: what code can do is never an agent's work. The one case a check tells without guessing: an
    agent told to run a command its own step's before or after action already runs."""

    def warnings(self):
        return sdlc.check(config.load(self.root)).warnings

    def test_an_agent_told_to_run_what_its_after_action_runs_is_flagged(self):
        self.write(".claude/skills/tidy/SKILL.md", "---\nname: tidy\ndescription: Tidies.\n---\n\nTidy the code. "
                                                   "Run `make lint FILES` before you finish, and fix what it reports.\n")
        after = [{"name": "lint", "run": "make lint \"$FACTORY_SUBJECT\" > /dev/null"}]
        self.proc("sample", process(runs_in=["session"], steps=[{"id": "tidy", "block": "skill:tidy", "after": after}]))
        flagged = [w for w in self.warnings() if "`make lint`" in w]
        self.assertEqual(len(flagged), 1, self.warnings())
        self.assertIn("step `tidy`", flagged[0])
        self.assertIn("after", flagged[0])
        self.assertEqual(self.errors(), [])

    def test_instructions_count_and_other_commands_do_not(self):
        self.write(".claude/skills/tidy/SKILL.md", "---\nname: tidy\ndescription: Tidies.\n---\n\nNever run `make lint`"
                                                   " yourself. Run `make format` first.\n")
        after = [{"name": "lint", "run": "make lint"}]
        self.proc("sample", process(runs_in=["session"], steps=[{"id": "tidy", "block": "skill:tidy", "after": after}]))
        self.assertEqual([w for w in self.warnings() if "already runs" in w], [])  # a ban is not an order; format is not lint
        self.proc("sample", process(runs_in=["session"], steps=[{"id": "tidy", "block": "skill:tidy", "after": after,
                                                                 "instructions": "Run `make lint` at the end."}]))
        self.assertEqual(len([w for w in self.warnings() if "already runs" in w]), 1)

    def test_what_check_says_of_one_flow_is_what_its_page_shows(self):
        self.write(".claude/skills/tidy/SKILL.md", "---\nname: tidy\ndescription: Tidies.\n---\n\nRun `make lint`.\n")
        after = [{"name": "lint", "run": "make lint"}]
        self.proc("sample", process(runs_in=["session"], steps=[{"id": "tidy", "block": "skill:tidy", "after": after}]))
        self.proc("other", process(runs_in=["session"]))
        found = sdlc.flow_findings(config.load(self.root), "sample")
        self.assertEqual(found["errors"], [])
        self.assertEqual(len(found["warnings"]), 1)
        self.assertTrue(found["warnings"][0].startswith("step `tidy`"), found)  # in the flow's own words, no path
        self.assertEqual(sdlc.flow_findings(config.load(self.root), "other"), {"errors": [], "warnings": []})

    def test_no_shipped_flow_asks_an_agent_to_run_its_own_actions(self):
        project = sdlc.load(config.load(self.root))
        for name in sdlc.starters():
            with self.subTest(flow=name):
                data = sdlc.shipped(name)
                self.assertEqual(sdlc.agent_runs_its_actions(project, data), [])


class Cli(Project):
    def test_new_from_a_template_then_check_and_show(self):
        code, out, _ = self.run_cli("new", "upgrade", "--from", "upgrade")
        self.assertEqual(code, 0, out)
        written = json.loads((self.root / ".factory/processes/upgrade.json").read_text())
        self.assertEqual([(s["id"], s.get("flow", s["block"])) for s in written["steps"]], [
            ("plan", "factory:upgrade-plan"), ("upgrade", "factory:upgrade"), ("file-tasks", "factory:task-file"),
            ("moved", "factory:changed-since"),
            ("deprecations", "deprecation-check"), ("open-pr", "factory:open-pr"), ("checks", "factory:ci-checks")])
        self.assertEqual(self.run_cli("check")[0], 0)
        code, out, _ = self.run_cli("show", "upgrade", "--json")
        step = json.loads(out)["steps"][1]  # after the plan, code's
        self.assertEqual((step["type"], step["settings"]["model"]), ("agent", {"value": "sonnet", "from": "block"}))
        self.assertEqual(self.run_cli("new", "upgrade", "--from", "upgrade")[0], 1)  # never overwrites

    def test_block_card_lists_where_it_is_used(self):
        self.proc("sample", process())
        code, out, _ = self.run_cli("block", "factory:verify", "--json")
        used = json.loads(out)["used_by"]  # the project's flows, then the factory's own
        self.assertEqual(used[:2], ["sample:verify", "doctor:gate"])
        self.assertEqual(json.loads(out)["role"], "verify")  # its part in a flow, seen where the block is
        self.assertIn("Role:      verify", self.run_cli("block", "factory:verify")[1])
        self.assertTrue({"support-sync:verify", "test-suite:run"} <= set(used))
        self.assertFalse([u for u in used if u.split(":")[0] in ("feature-delivery", "quality-fix", "quick-change")])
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


class ProjectDefault(Project):
    """A flow with no `runs_in` runs where the project's `[sdlc] runs_in` says (docs/factory-sdlc.md, "Where a run
    executes"); `check` reads that effective set."""

    def default(self, runs_in: str):
        self.write(".factory.toml", f"[verify]\ncommands = ['true']\n[sdlc]\nruns_in = {runs_in}\n")

    def plain(self, **over):
        flow = process(**over)
        del flow["runs_in"]
        return flow

    def test_a_flow_without_runs_in_is_accepted_when_the_default_covers_its_blocks(self):
        self.proc("sample", self.plain())  # factory:verify runs in both; the default is ["engine"]
        self.assertEqual(self.errors(), [])
        self.default('["session"]')
        self.assertEqual(self.errors(), [])

    def test_a_flow_no_executor_can_run_is_reported(self):
        self.default("[]")
        self.proc("sample", self.plain())
        self.assertProblem("sample.json: no executor can run this flow: its `runs_in` is empty and [sdlc] runs_in "
                           "gives no default")

    def test_a_defaulted_flow_whose_block_lacks_the_default_executor_is_reported(self):
        self.write(".factory/blocks/here.toml", 'kind = "script"\nname = "Here"\ndoes = "Runs here."\nrun = ["true"]\n'
                                                'runs_in = ["session"]\n')
        self.proc("sample", self.plain(steps=[{"id": "here", "block": "repo:here"}]))
        self.assertProblem("block `repo:here` can't run in engine (it runs in session)")
        self.default('["session"]')
        self.assertEqual(self.errors(), [])

    def test_an_unknown_name_in_the_default_is_named_and_show_marks_the_default(self):
        self.default('["mars"]')
        self.assertProblem("[sdlc] runs_in: unknown executor `mars` (one of ")
        self.default('["session"]')
        self.proc("sample", self.plain())
        self.proc("own", process())
        self.assertIn("Sample (sample), runs in session (project default)", self.run_cli("show", "sample")[1])
        self.assertIn("Sample (own), runs in engine\n", self.run_cli("show", "own")[1])


class SupportResolve(unittest.TestCase):
    def test_the_resolver_leaves_the_tests_to_the_verify_step_after_it(self):
        """Engineering rules §7: the flow's next step runs the project's checks on the merge and sends a failure back,
        so the agent is not told to run tests itself."""
        steps = sdlc.shipped("support-sync")["steps"]
        ids = [s["id"] for s in steps]
        verify = steps[ids.index("resolve") + 1]
        self.assertEqual((verify["block"], verify["on_fail"]), ("factory:verify", {"back_to": "resolve"}))
        text = (Path(__file__).resolve().parents[1] / "plugins/factory/skills/support-resolve/SKILL.md").read_text()
        self.assertNotRegex(text, r"(?i)\brun the tests\b")
        self.assertIn("the next step runs the project's checks", text)


if __name__ == "__main__":
    unittest.main()
