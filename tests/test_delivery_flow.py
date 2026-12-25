"""The delivery flow's foundations (docs/designs/delivery-flow.md): lenses and what they call for, an explicit block
replacement, guidance a project adds to a stage, patch flows, a run's rules the agent cannot write, the config read from
the default branch, start-time needs, a task's design path and holding a pull request.
Run: python3 -m unittest discover -s tests"""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from unittest import mock  # noqa: E402

from sfactory import agentprobe, agentsandbox, config, flow, lenses, practices, rulesguard, sdlc  # noqa: E402
from sfactory.merge import decide, settings as merge_settings  # noqa: E402

GIT = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"]


def repo_with(test: unittest.TestCase, text: str = "", skills: tuple[str, ...] = (), files: dict[str, str] | None = None) -> config.Config:
    root = Path(test.enterContext(tempfile.TemporaryDirectory())).resolve()
    test.enterContext(mock.patch.object(practices, "shipped", lambda: {}))  # these tests are about lenses; practices have their own (test_practices)
    (root / ".factory.toml").write_text(text)
    for name in skills:
        (root / ".claude/skills" / name).mkdir(parents=True)
        (root / ".claude/skills" / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Does {name}.\n---\nbody\n")
    for rel, body in (files or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(body)
    return config.load(root)



unchecked_heads = sdlc.unchecked_heads  # the check's own walk (sdlc.check runs it on every flow)


class LensConfig(unittest.TestCase):
    def test_a_project_declares_lenses_and_defaults_to_none(self):
        self.assertEqual(repo_with(self).lenses, [])
        cfg = repo_with(self, '[[lens]]\nname = "data"\nskill = "data-layer"\nwhen = ["db/**"]\nmode = "code"\n[[lens]]\nname = "tests"\nskill = "testing"\n')
        self.assertEqual([(t["name"], t["skill"]) for t in cfg.lenses], [("data", "data-layer"), ("tests", "testing")])

    def test_a_malformed_lens_is_refused_by_name(self):
        for text, said in (('[[lens]]\nskill = "x"\n', "name must be an id"),
                           ('[[lens]]\nname = "Bad Name"\n', "name must be an id"),
                           ('[[lens]]\nname = "a"\nskill = "Bad Skill"\n', "skill must be a skill's name"),
                           ('[[lens]]\nname = "a"\nmode = "sometimes"\n', "mode must be one of"),
                           ('[[lens]]\nname = "a"\nwhen = ["/abs/**"]\n', "repo-relative path globs"),
                           ('[[lens]]\nname = "a"\nwhen = ["../up/**"]\n', "repo-relative path globs"),
                           ('[[lens]]\nname = "a"\nwhen_text = ["("]\n', "not a regular expression"),
                           ('[[lens]]\nname = "a"\nenabled = "no"\n', "enabled is true or false"),
                           ('[[lens]]\nname = "a"\nmore = 1\n', "unknown key more"),
                           ('[[lens]]\nname = "a"\n[[lens]]\nname = "a"\n', "must be distinct")):
            with self.subTest(text=text), self.assertRaises(config.ConfigError) as caught:
                repo_with(self, text)
            self.assertIn(said, str(caught.exception))

    def test_the_factory_ships_the_general_lenses_in_the_same_shape(self):
        shipped = lenses.shipped()
        self.assertEqual([t["name"] for t in shipped], ["code", "architect", "designer"])
        for table in shipped:
            self.assertTrue((ROOT / "plugins/factory/skills" / table["skill"].removeprefix("factory:") / "SKILL.md").is_file(), table)


class EffectiveLenses(unittest.TestCase):
    def test_a_project_rescopes_a_shipped_lens_switches_one_off_and_adds_its_own(self):
        cfg = repo_with(self, '[[lens]]\nname = "designer"\nwhen = ["web/**"]\nwhen_text = []\nwhen_added = []\n'
                              '[[lens]]\nname = "architect"\nenabled = false\n'
                              '[[lens]]\nname = "data"\nskill = "data-layer"\nwhen = ["db/**"]\n')
        by_name = {lens.name: lens for lens in lenses.effective(cfg)}
        self.assertEqual(list(by_name), ["code", "architect", "designer", "data"])  # the factory's first, in its order
        self.assertEqual(by_name["designer"].when, ["web/**"])
        self.assertEqual(by_name["designer"].skill, "factory:lens-designer")  # the fields it did not name stay the factory's
        self.assertFalse(by_name["architect"].enabled)

    def test_a_new_lens_names_a_skill_and_every_skill_must_exist(self):
        cfg = repo_with(self, '[[lens]]\nname = "data"\nwhen = ["db/**"]\n[[lens]]\nname = "tests"\nskill = "missing"\n', skills=("real",))
        found = lenses.problems(cfg, lambda s: s.startswith("factory:") or s == "real")
        self.assertEqual(found, ["[[lens]] `data` is new here, so it names the `skill` it runs",
                                 "[[lens]] `tests`: skill `missing` not found"])


class WhatALensCallsFor(unittest.TestCase):
    CFG = ('[[lens]]\nname = "designer"\nwhen = ["web/**"]\nwhen_text = []\nwhen_added = ["send_notification"]\n'
           '[[lens]]\nname = "data"\nskill = "data-layer"\nmode = "both"\nwhen = ["db/**", "*.sql"]\nwhen_text = ["schema"]\n'
           '[[lens]]\nname = "tests"\nskill = "testing"\nmode = "code"\n')

    def names(self, found, key="lenses"):
        return [x["name"] for x in found[key]]

    def test_a_code_review_runs_the_lenses_whose_paths_or_added_lines_hit_and_says_why(self):
        cfg = repo_with(self, self.CFG)
        found = lenses.calls_for(cfg, "code", paths=["db/models/a.py", "README.md"], added=["x = 1"])
        self.assertEqual(self.names(found), ["code", "architect", "data", "tests"])  # no designer: not a UI path, not an added line
        self.assertEqual(next(x["why"] for x in found["lenses"] if x["name"] == "data"), "covers db/models/a.py")
        self.assertEqual(self.names(found, "skipped"), ["designer"])
        self.assertTrue(found["complete"])
        by_line = lenses.calls_for(cfg, "code", paths=["a.py"], added=["+ send_notification_activity(x)"])
        self.assertIn("designer", self.names(by_line))

    def test_the_mode_decides_which_lenses_are_considered(self):
        cfg = repo_with(self, self.CFG)
        design = lenses.calls_for(cfg, "design", paths=["db/x.py"], text="a schema change")
        self.assertNotIn("code", self.names(design))  # a code-only lens is not part of a design review
        self.assertNotIn("tests", self.names(design))
        self.assertIn("data", self.names(design))
        self.assertEqual(design["mode"], "design")

    def test_a_triggers_family_that_does_not_apply_to_the_mode_never_makes_the_answer_incomplete(self):
        cfg = repo_with(self)  # the shipped designer has paths, words and added lines
        code = lenses.calls_for(cfg, "code", paths=["src/a.py"], added=["x = 1"])
        self.assertTrue(code["complete"])  # a code review has no design text: that trigger does not apply, it is not unknown
        self.assertNotIn("designer", self.names(code))
        design = lenses.calls_for(cfg, "design", paths=["src/a.py"], text="a backend change")
        self.assertTrue(design["complete"])  # a design has no added lines
        self.assertNotIn("designer", self.names(design))
        self.assertIn("designer", self.names(lenses.calls_for(cfg, "design", paths=["src/a.py"], text="a new screen for it")))

    def test_a_design_with_a_scope_is_matched_by_its_files_and_not_its_words(self):
        """The design's `## Scope` is what it touches, checked and approved: words that only mention a page (a sample
        page a test draws) call no designer. Words decide only for a design that declares no Scope."""
        cfg = repo_with(self, self.CFG)
        scoped = ("# A design\n\nThe look step draws the sample page.\n\n## Scope\n\n```toml\n"
                  'files = ["plugins/look/cli.py", "db/schema.sql"]\n```\n')
        found = lenses.for_design(cfg, scoped)
        self.assertNotIn("designer", self.names(found))
        self.assertEqual(next(x["why"] for x in found["lenses"] if x["name"] == "data"), "covers db/schema.sql")
        self.assertTrue(found["complete"])
        unscoped = lenses.for_design(cfg, "# A design\n\nWe change the Schema in `other/x.py`.\n")
        self.assertIn("data", self.names(unscoped))  # no Scope: its words still decide

    def test_a_design_is_matched_by_its_words_too(self):
        cfg = repo_with(self, self.CFG)
        found = lenses.calls_for(cfg, "design", paths=["other/x.py"], text="We change the Schema of the ledger.")
        self.assertIn("data", self.names(found))
        self.assertEqual(next(x["why"] for x in found["lenses"] if x["name"] == "data"), "the design's words call for it")

    def test_unknown_means_all(self):
        cfg = repo_with(self, self.CFG)
        found = lenses.calls_for(cfg, "code")  # the diff could not be computed
        self.assertFalse(found["complete"])
        self.assertEqual(self.names(found), ["code", "architect", "designer", "data", "tests"])
        self.assertIn("cannot be ruled out", next(x["why"] for x in found["lenses"] if x["name"] == "data"))
        silent = lenses.calls_for(cfg, "design", paths=[], text="nothing named here")  # a design that names no paths
        self.assertFalse(silent["complete"])
        self.assertIn("data", self.names(silent))

    def test_a_diff_that_changed_nothing_is_known_and_a_design_naming_no_path_is_not(self):
        cfg = repo_with(self)
        empty = lenses.calls_for(cfg, "code", paths=[], added=[])
        self.assertTrue(empty["complete"])
        self.assertNotIn("designer", self.names(empty))
        vague = lenses.calls_for(cfg, "design", paths=[], text="nothing to see")
        self.assertFalse(vague["complete"])
        self.assertIn("designer", self.names(vague))

    def test_a_switched_off_lens_is_listed_as_skipped(self):
        cfg = repo_with(self, '[[lens]]\nname = "architect"\nenabled = false\n')
        found = lenses.calls_for(cfg, "code", paths=["a.py"], added=[])
        self.assertNotIn("architect", self.names(found))
        self.assertEqual(next(x["why"] for x in found["skipped"] if x["name"] == "architect"), "switched off (enabled = false)")

    def test_the_guidance_of_a_lens_skill_is_handed_over(self):
        cfg = repo_with(self, "", files={".factory/guidance/lens-code.md": "check the migration"})
        found = lenses.calls_for(cfg, "code", paths=["a.py"], added=[], guidance=lenses.guidance_for(cfg))
        self.assertEqual(next(x["guidance"] for x in found["lenses"] if x["name"] == "code"), ".factory/guidance/lens-code.md")
        self.assertEqual(next(x["guidance"] for x in found["lenses"] if x["name"] == "architect"), "")

    def test_one_glob_dialect_for_every_reader(self):
        self.assertTrue(config.glob_match("db/a/b/c.py", "db/**"))
        self.assertFalse(config.glob_match("other/db/x.py", "db/**"))
        self.assertTrue(config.glob_match("x.sql", "*.sql"))
        self.assertFalse(config.glob_match("db/y.sql", "*.sql"))  # `*` does not cross `/`
        # the merge gate's own matcher agrees with it over a corpus, so the two cannot drift
        for glob in ("db/**", "*.sql", "**/*.md", "docs/**", ".claude/**", "a/*/c"):
            for path in ("db/a/b.py", "x.sql", "db/y.sql", "README.md", "docs/a/b.md", ".claude/skills/x/SKILL.md", "a/b/c", "a/b/d/c"):
                self.assertEqual(config.glob_match(path, glob), bool(decide.glob_regex(glob).match(path)), (glob, path))

    def test_a_path_with_a_space_a_rename_and_a_missing_base_are_handled(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

        def git(*args):
            return subprocess.run([*GIT, *args], cwd=root, capture_output=True, text=True, check=True)

        git("init", "-q", "-b", "main")
        (root / "old name.txt").write_text("1\n2\n3\n4\n5\n")
        git("add", "."), git("commit", "-q", "-m", "a")
        git("checkout", "-q", "-b", "work")
        git("mv", "old name.txt", "new name.txt")
        (root / "added.py").write_text("print(1)\n")
        git("add", "."), git("commit", "-q", "-m", "b")
        paths, added = lenses.diff(root, "main")
        self.assertEqual(sorted(paths), ["added.py", "new name.txt", "old name.txt"])  # a rename lists both ends; spaces survive
        self.assertIn("print(1)", added)
        self.assertIsNone(lenses.diff(root, "no-such-branch"))  # unknown is not "nothing changed"

    def test_the_design_names_paths_in_backticks_only_once(self):
        text = "Change `db/models/a.py` and `web/page.jsx`, then `db/models/a.py` again; plain db/ignored.py; `Makefile`; `x.sql`."
        self.assertEqual(lenses.named_paths(text), ["db/models/a.py", "web/page.jsx", "x.sql"])

    def test_the_command_prints_words_and_json_and_says_when_it_is_incomplete(self):
        cfg = repo_with(self, self.CFG)
        design = cfg.root / "design.md"
        design.write_text("touches `web/app.jsx` and the Schema")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(lenses.main(["--design", str(design)], cfg), 0)
        said = out.getvalue()
        self.assertIn("runs     architect (factory:lens-architect): reviews every change", said)
        self.assertIn("runs     data (data-layer): the design's words call for it", said)
        self.assertNotIn("incomplete", said)
        out = io.StringIO()
        with redirect_stdout(out):
            lenses.main(["--design", str(design), "--json"], cfg)
        self.assertEqual(json.loads(out.getvalue())["mode"], "design")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(lenses.main(["--changed", "--base", "no-such-branch"], cfg), 0)  # no git: unknown means all
        self.assertIn("incomplete", out.getvalue())
        with redirect_stdout(io.StringIO()) as gone:
            self.assertEqual(lenses.main(["--design", str(cfg.root / "missing.md")], cfg), 1)
        self.assertIn("no design file", gone.getvalue())


class TheLensInputsAreReadRight(unittest.TestCase):
    def test_an_added_line_that_starts_with_plus_signs_is_counted_and_a_header_is_not(self):
        patch = ("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -0,0 +2 @@\n++ not a header\n+plain\n@@ -5 +6 @@\n-old\n+new\n")
        self.assertEqual(lenses.added_lines(patch), ["+ not a header", "plain", "new"])

    def test_a_name_with_a_dot_is_not_a_path_but_a_file_is(self):
        self.assertEqual(lenses.named_paths("`self.render` `obj.method` `a.py` `web/page` `data.sql` `v1.2`"),
                         ["a.py", "web/page", "data.sql"])

    def test_a_leading_dot_slash_does_not_stop_a_glob_matching(self):
        self.assertTrue(config.glob_match("./db/a.py", "db/**"))
        self.assertTrue(config.glob_match("db/a.py", "./db/**"))

    def test_a_pattern_is_bounded(self):
        with self.assertRaises(config.ConfigError) as caught:
            repo_with(self, '[[lens]]\nname = "a"\nwhen_text = ["' + "a" * 301 + '"]\n')
        self.assertIn("at most 300", str(caught.exception))

    def test_a_projects_guidance_is_read_from_the_default_branch_when_there_is_one(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

        def git(*args):
            subprocess.run([*GIT, *args], cwd=root, check=True, capture_output=True)

        git("init", "-q", "-b", "main")
        (root / ".factory.toml").write_text("")
        git("add", "."), git("commit", "-q", "-m", "a")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        (root / ".factory/guidance").mkdir(parents=True)
        (root / ".factory/guidance/lens-code.md").write_text("only on this branch")  # a branch cannot hand its reviewers its own words
        self.assertEqual(lenses.guidance_for(config.load(root))("factory:lens-code"), "")
        git("add", "."), git("commit", "-q", "-m", "guidance"), git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertEqual(lenses.guidance_for(config.load(root))("factory:lens-code"), ".factory/guidance/lens-code.md")


class ABlockIsReplacedOnlyOnPurpose(unittest.TestCase):
    """A repo's skill that merely has the name of a factory skill replaces nothing; `[sdlc] replace` does, checked and shown."""

    def project(self, text="", skills=()):
        return sdlc.load(repo_with(self, text, skills))

    def test_a_same_named_skill_replaces_nothing(self):
        project = self.project(skills=("skills-review",))
        self.assertEqual(flow.invoked(project.blocks["factory:skills-review"]), "factory:skills-review")
        self.assertEqual(project.replaced, {})

    def test_an_explicit_replacement_runs_the_repos_block_and_the_card_says_so(self):
        project = self.project('[sdlc]\nreplace = { "factory:skills-review" = "skill:mine" }\n', skills=("mine",))
        self.assertEqual(flow.invoked(project.blocks["factory:skills-review"]), "mine")
        self.assertEqual(project.replaced, {"factory:skills-review": "skill:mine"})
        self.assertEqual(sdlc.card(project, "factory:skills-review")["replaces"], "skill:mine")

    def test_a_replacement_is_checked(self):
        for text, said in (('[sdlc]\nreplace = { "factory:nope" = "skill:mine" }\n', "no block `factory:nope`"),
                           ('[sdlc]\nreplace = { "factory:skills-review" = "skill:gone" }\n', "no block `skill:gone`"),
                           ('[sdlc]\nreplace = { "factory:skills-review" = "factory:upgrade" }\n', "the repo's own"),
                           ('[sdlc]\nreplace = { "skill:mine" = "skill:other" }\n', "the repo's own")):
            with self.subTest(text=text):
                try:
                    errors = sdlc.check(repo_with(self, text, ("mine",))).errors
                except config.ConfigError as e:
                    errors = [str(e)]
                self.assertTrue(any(said in e for e in errors), errors)
        kinds = sdlc.load(repo_with(self, '[sdlc]\nreplace = { "factory:verify" = "skill:mine" }\n', ("mine",)))
        self.assertTrue(any("cannot be replaced by" in e for e in kinds.report.errors))

    def test_the_check_warns_that_a_block_is_replaced(self):
        report = sdlc.check(repo_with(self, '[sdlc]\nreplace = { "factory:skills-review" = "skill:mine" }\n', ("mine",)))
        self.assertTrue(any("`factory:skills-review` is replaced by `skill:mine`" in w for w in report.warnings), report.warnings)


class GuidanceIsAddedNotSwapped(unittest.TestCase):
    def plan_entry(self, files, instructions=""):
        cfg = repo_with(self, '[verify]\ncommands = ["true"]\n', files=files)
        (cfg.root / ".factory/processes").mkdir(parents=True, exist_ok=True)
        step = {"id": "audit", "block": "factory:skills-review", **({"instructions": instructions} if instructions else {})}
        (cfg.root / ".factory/processes/p.json").write_text(json.dumps(
            {"name": "P", "runs_in": ["engine"], "triggers": [{"manual": True}], "steps": [step]}))
        project = sdlc.load(cfg)
        return next(e for e in flow.plan(project, "p") if e["id"] == "audit"), project

    def test_a_projects_guidance_is_appended_to_the_stage_and_named(self):
        entry, project = self.plan_entry({".factory/guidance/skills-review.md": "Keep the rule numbers."}, "Be brief.")
        self.assertTrue(entry["instructions"].startswith("Be brief.\n\nThe project's guidance for this stage (.factory/guidance/skills-review.md):"))
        self.assertIn("Keep the rule numbers.", entry["instructions"])
        self.assertEqual(entry["guidance"], ".factory/guidance/skills-review.md")
        self.assertEqual(sdlc.card(project, "factory:skills-review")["guidance"], ".factory/guidance/skills-review.md")

    def test_no_guidance_changes_nothing(self):
        entry, _ = self.plan_entry({}, "Be brief.")
        self.assertEqual((entry["instructions"], entry["guidance"]), ("Be brief.", ""))

    def test_guidance_alone_is_the_instructions(self):
        entry, _ = self.plan_entry({".factory/guidance/skills-review.md": "Only this."})
        self.assertEqual(entry["instructions"], "The project's guidance for this stage (.factory/guidance/skills-review.md):\n\nOnly this.")


class APatchFlowChangesOneThing(unittest.TestCase):
    def project(self, patch_flow, extra_files=None):
        cfg = repo_with(self, '[verify]\ncommands = ["true"]\n', files=extra_files)
        (cfg.root / ".factory/processes").mkdir(parents=True, exist_ok=True)
        (cfg.root / ".factory/processes/mine.json").write_text(json.dumps(patch_flow))
        return sdlc.load(cfg)

    def test_set_skip_and_insert_are_applied_to_the_shipped_flow(self):
        project = self.project({"extends": "factory:doctor", "name": "Mine", "patch": {
            "set": {"gate": {"on_fail": "continue"}}, "skip": ["boundary"],
            "insert": [{"after": "flows", "step": {"id": "extra", "block": "factory:check-flows"}}]}})
        self.assertEqual(project.report.errors, [])
        steps = [s["id"] for s in project.processes["mine"]["steps"]]
        self.assertEqual(steps[:4], ["gate", "commands", "flows", "extra"])
        self.assertNotIn("boundary", steps)
        self.assertEqual(project.processes["mine"]["name"], "Mine")
        self.assertEqual(next(s for s in project.processes["mine"]["steps"] if s["id"] == "gate")["on_fail"], "continue")
        self.assertEqual(project.patched["mine"], "factory:doctor")
        self.assertNotIn("extends", project.processes["mine"])

    def test_the_shipped_flow_is_read_fresh_so_a_fix_reaches_the_patch(self):
        base = json.loads((ROOT / "plugins/factory/sdlc/flows/doctor.json").read_text())
        project = self.project({"extends": "factory:doctor"})
        self.assertEqual([s["id"] for s in project.processes["mine"]["steps"]], [s["id"] for s in base["steps"]])

    def test_a_patch_naming_a_step_the_base_lacks_is_found_by_check(self):
        for patch, said in (({"set": {"nope": {"model": "opus"}}}, "patch.set names step `nope`"),
                            ({"skip": ["nope"]}, "patch.skip names step `nope`"),
                            ({"insert": [{"after": "nope", "step": {"id": "x", "block": "factory:verify"}}]}, "names step `nope`"),
                            ({"insert": [{"step": {"id": "x"}}]}, "patch.insert #1 is"),
                            ({"other": 1}, "patch is a table with only")):
            with self.subTest(patch=patch):
                project = self.project({"extends": "factory:doctor", "patch": patch})
                self.assertTrue(any(said in e for e in project.report.errors), project.report.errors)
                self.assertTrue(any(said in e for e in sdlc.check(project.cfg).errors))

    def test_a_flow_can_extend_another_of_the_project_and_cycles_and_unknown_bases_are_refused(self):
        cfg = repo_with(self, '[verify]\ncommands = ["true"]\n')
        folder = cfg.root / ".factory/processes"
        folder.mkdir(parents=True)
        (folder / "a.json").write_text(json.dumps({"extends": "b"}))
        (folder / "b.json").write_text(json.dumps({"extends": "a"}))
        (folder / "c.json").write_text(json.dumps({"extends": "factory:nope"}))
        (folder / "d.json").write_text(json.dumps({"extends": "factory:doctor", "steps": []}))
        errors = sdlc.load(cfg).report.errors
        self.assertTrue(any("extends itself" in e for e in errors), errors)
        self.assertTrue(any("`factory:nope`, which is not a flow" in e for e in errors), errors)
        self.assertTrue(any("a flow that extends another has only" in e for e in errors), errors)

    def test_a_copy_records_where_it_came_from_and_check_says_when_the_factorys_moved(self):
        cfg = repo_with(self, '[verify]\ncommands = ["true"]\n')
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.assertEqual(sdlc.main(["new", "mine", "--from", "doctor"], cfg), 0)
        written = json.loads((cfg.root / ".factory/processes/mine.json").read_text())
        base, _, was = written["copied_from"].partition("@")
        self.assertEqual((base, was), ("doctor", sdlc.file_hash(sdlc.starters()["doctor"])))
        self.assertEqual([w for w in sdlc.check(cfg).warnings if "has changed since" in w], [])
        written["copied_from"] = "doctor@000000000000"
        (cfg.root / ".factory/processes/mine.json").write_text(json.dumps(written))
        self.assertTrue(any("has changed since" in w for w in sdlc.check(cfg).warnings))


class QuickChange(unittest.TestCase):
    """quick-change is a flow of its own in the library (#381): a person picks it for a small task, per task."""

    def setUp(self):
        self.project = sdlc.load(config.load(ROOT))
        self.flow = self.project.processes["quick-change"]
        self.ids = [s["id"] for s in self.flow["steps"]]

    def test_it_is_a_whole_flow_of_the_library_and_passes_check(self):
        self.assertIn("quick-change", self.project.factory_flows)
        self.assertNotIn("extends", sdlc.shipped("quick-change"))
        self.assertEqual(sdlc.check(config.load(ROOT)).errors, [])

    def test_it_has_no_design_review_report_or_approval_of_one(self):
        for gone in ("design", "review", "look-plan", "report", "report-merge", "approve", "look", "docs", "complete"):
            self.assertNotIn(gone, self.ids)
        self.assertEqual(self.ids[:2], ["start", "build"])

    def test_it_keeps_every_gate_to_the_merge(self):
        self.assertEqual(self.ids, ["start", "build", "gate", "bar", "open-pr", "checks", "evals", "name-in-pr",
                                    "sync", "unasked", "approve-merge", "revise-merge", "queue", "landed"])
        main = next(s for s in self.project.processes["feature-delivery"]["steps"] if s["id"] == "approve-merge")
        mine = next(s for s in self.flow["steps"] if s["id"] == "approve-merge")
        self.assertEqual((mine["asks"], mine["binds"]), (main["asks"], main["binds"]))

    def test_it_has_two_agent_steps_and_the_review_is_not_on_the_dearest_model(self):
        by = {s["id"]: s for s in self.flow["steps"]}
        agents = [s["id"] for s in self.flow["steps"] if s["block"] in ("factory:quick-change", "factory:review-code")]
        self.assertEqual(agents, ["build", "gate", "sync", "revise-merge"])  # the last two only when routed to
        self.assertEqual(by["gate"]["model"], "sonnet")

    def test_a_merge_conflict_takes_the_main_flows_short_path_and_asks_again(self):
        by = {s["id"]: s for s in self.flow["steps"]}
        main = {s["id"]: s for s in self.project.processes["feature-delivery"]["steps"]}
        self.assertEqual(by["landed"]["exits"], main["landed"]["exits"])
        self.assertEqual(by["landed"]["exits"], {"conflict": "sync", "checks": "build", "rollout": "end"})  # back to its owner
        self.assertEqual(by["sync"]["exits"], main["sync"]["exits"])
        self.assertEqual(by["sync"]["exits"], {"ok": "gate"})  # the merged work is reviewed, pushed and checked, then asked again
        self.assertTrue(by["sync"]["side"])
        self.assertNotIn("inputs", by["sync"])  # no design approval to hand it

    def test_the_steps_it_shares_with_the_main_flow_are_the_main_flows_own(self):
        """It is a copy of the main flow's merge path (the principal's call: a flow of its own, not a patch), so what keeps
        the two in step is this: each shared step is the same, unless it names a step or a file this flow leaves out."""
        by = {s["id"]: s for s in self.flow["steps"]}
        main = {s["id"]: s for s in self.project.processes["feature-delivery"]["steps"]}
        differ = {"start": "its stage", "build": "its block", "revise-merge": "its block, as build's",
                  "sync": "its block and input", "gate": "its model and looks input", "approve-merge": "no report to show"}
        for sid in by:
            if sid in differ:
                continue
            with self.subTest(step=sid):
                self.assertEqual({k: v for k, v in by[sid].items() if k != "stage"},
                                 {k: v for k, v in main[sid].items() if k != "stage"})
        keep = lambda step: {k: v for k, v in step.items()
                             if k not in ("inputs", "instructions", "shows", "review", "model", "budget_minutes", "stage")}
        for sid in ("gate", "approve-merge"):
            with self.subTest(looks_only=sid):
                self.assertEqual(keep(by[sid]), keep(main[sid]))

    def test_its_build_is_the_quick_skill_and_needs_no_approval_of_a_design(self):
        build = next(s for s in self.flow["steps"] if s["id"] == "build")
        self.assertEqual(build["block"], "factory:quick-change")
        self.assertNotIn("requires", build)
        self.assertNotIn("inputs", build)

    def test_a_person_can_start_it_on_any_task_and_no_kind_runs_it_by_itself(self):
        from sfactory import targets
        self.assertTrue(targets.takes(self.flow, "task", "feature"))
        self.assertNotIn("quick-change", self.project.catalog.actions["task.start"]["by_department"].values())


class VariantsFollowTheProjectsMainFlow(unittest.TestCase):
    """feature-delivery is the main flow; quality-fix and design-to-main are patches of it (#322)."""

    def project(self, patch: dict) -> sdlc.Project:
        cfg = repo_with(self, '[verify]\ncommands = ["true"]\n', files={".factory/processes/feature-delivery.json":
                        json.dumps({"extends": "factory:feature-delivery", "patch": patch})})
        return sdlc.load(cfg)

    def ids(self, project: sdlc.Project, pid: str) -> list[str]:
        return [s["id"] for s in project.processes[pid]["steps"]]

    def test_a_step_added_to_the_main_flow_is_in_every_variant(self):
        project = self.project({"insert": [{"after": "complete", "step": {"id": "qa", "block": "factory:verify",
                                                                           "stage": "Land"}}]})
        for pid in ("feature-delivery", "quality-fix", "design-to-main"):
            with self.subTest(pid):
                self.assertIn("qa", self.ids(project, pid))
        self.assertEqual(project.report.errors, [])

    def stage_of(self, project: sdlc.Project, pid: str, step: str) -> str:
        return next(name for name, ids in sdlc.stages(project.processes[pid]["steps"]) if step in ids)

    def test_a_new_stage_in_the_middle_of_one_reaches_every_variant(self):
        project = self.project({"insert": [{"after": "complete", "step": {"id": "qa", "block": "factory:verify",
                                                                           "stage": "QA"}}]})
        self.assertEqual(project.report.errors, [])
        for pid in ("feature-delivery", "quality-fix", "design-to-main"):
            with self.subTest(pid):
                self.assertEqual((self.stage_of(project, pid, "qa"), self.stage_of(project, pid, "landed")), ("QA", "QA"))

    def test_a_step_referring_to_one_a_variant_leaves_out_makes_it_run_the_main_flow(self):
        project = self.project({"insert": [{"after": "complete", "step": {
            "id": "qa", "block": "factory:verify", "on_fail": {"back_to": "build"}}}]})
        self.assertTrue(any("`build`, which this variant leaves out" in w for w in project.report.warnings),
                        project.report.warnings)
        self.assertEqual(self.ids(project, "design-to-main"), self.ids(project, "feature-delivery"))
        self.assertEqual(sdlc.check(project.cfg).errors, [])

    def test_an_edit_of_a_variant_still_follows_the_main_flow(self):
        cfg = repo_with(self, '[verify]\ncommands = ["true"]\n')
        flow.apply(sdlc.load(cfg), "quality-fix", [flow.Change("build", "model", "sonnet")])
        (cfg.root / ".factory/processes/feature-delivery.json").write_text(json.dumps(
            {"extends": "factory:feature-delivery", "patch": {"insert": [
                {"after": "complete", "step": {"id": "qa", "block": "factory:verify"}}]}}))
        project = sdlc.load(cfg)
        self.assertIn("qa", self.ids(project, "quality-fix"))
        self.assertEqual(next(s for s in project.processes["quality-fix"]["steps"] if s["id"] == "build")["model"], "sonnet")

    def test_a_factory_flow_that_extends_itself_or_nothing_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, base in (("loop", "loop"), ("lost", "nowhere")):
                (Path(tmp) / f"{name}.json").write_text(json.dumps({"extends": base}))
                with self.subTest(name), mock.patch.object(sdlc, "starters", lambda: {
                        p.stem: p for p in Path(tmp).glob("*.json")}):
                    with self.assertRaisesRegex(sdlc.SdlcError, "not a factory flow"):
                        sdlc.shipped(name)

    def test_the_copys_hash_moves_when_only_the_base_does(self):
        with tempfile.TemporaryDirectory() as tmp:
            base, patch = Path(tmp) / "main.json", Path(tmp) / "variant.json"
            patch.write_text(json.dumps({"extends": "main"}))
            with mock.patch.object(sdlc, "starters", lambda: {"main": base, "variant": patch}):
                base.write_text(json.dumps({"name": "M", "steps": []}))
                before = sdlc.flow_hash("variant")
                base.write_text(json.dumps({"name": "M", "steps": [{"id": "a", "block": "factory:verify"}]}))
                self.assertNotEqual(sdlc.flow_hash("variant"), before)

    def test_a_step_a_variant_skips_may_be_gone_already(self):
        project = self.project({"skip": ["review"]})
        self.assertEqual(project.report.errors, [])
        self.assertNotIn("review", self.ids(project, "quality-fix"))

    def test_a_variant_that_does_not_fit_runs_the_main_flow_and_says_so(self):
        project = self.project({"skip": ["complete"]})
        self.assertEqual(project.report.errors, [])
        self.assertTrue(any("`design-to-main` does not fit" in w for w in project.report.warnings),
                        project.report.warnings)
        self.assertEqual(self.ids(project, "design-to-main"), self.ids(project, "feature-delivery"))

    def test_a_copy_of_a_variant_is_whole_and_records_the_whole_flows_hash(self):
        cfg = repo_with(self, '[verify]\ncommands = ["true"]\n')
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(sdlc.main(["new", "mine", "--from", "quality-fix"], cfg), 0)
        written = json.loads((cfg.root / ".factory/processes/mine.json").read_text())
        self.assertIn("build", [s["id"] for s in written["steps"]])
        self.assertEqual(written["copied_from"], f"quality-fix@{sdlc.flow_hash('quality-fix')}")
        self.assertNotEqual(sdlc.flow_hash("quality-fix"), sdlc.file_hash(sdlc.starters()["quality-fix"]))
        self.assertEqual(sdlc.flow_hash("doctor"), sdlc.file_hash(sdlc.starters()["doctor"]))


class ARenamedBlockKeepsRunningForARelease(unittest.TestCase):
    def test_the_old_id_resolves_and_check_says_what_to_change(self):
        from unittest import mock
        cfg = repo_with(self, '[verify]\ncommands = ["true"]\n', files={".factory/processes/p.json": json.dumps({
            "name": "P", "runs_in": ["engine"], "triggers": [{"manual": True}], "steps": [{"id": "v", "block": "factory:the-old-name"}]})})
        with mock.patch.dict(sdlc.BLOCK_ALIASES, {"factory:the-old-name": "factory:verify"}):
            report = sdlc.check(cfg)
            self.assertEqual(report.errors, [])
            self.assertTrue(any("`factory:the-old-name` was renamed `factory:verify`" in w for w in report.warnings), report.warnings)
        self.assertTrue(any("not found" in e for e in sdlc.check(cfg).errors))  # without the alias the flow is broken


class ChangingAShippedFlowIsAPatchNotAFork(unittest.TestCase):
    def cfg(self, files=None):
        return repo_with(self, '[verify]\ncommands = ["true"]\n', files=files)

    def set_(self, cfg, pid, step, key, value):
        project = sdlc.load(cfg)
        return flow.apply(project, pid, [flow.Change(step, key, value)])

    def test_a_setting_of_a_shipped_flow_is_written_as_a_patch_and_the_rest_keeps_following_the_factory(self):
        cfg = self.cfg()
        path, _ = self.set_(cfg, "doctor", "gate", "on_fail", "stop")
        written = json.loads(path.read_text())
        self.assertEqual(written, {"extends": "factory:doctor", "patch": {"set": {"gate": {"on_fail": "stop"}}}})
        project = sdlc.load(cfg)
        self.assertEqual(next(s for s in project.processes["doctor"]["steps"] if s["id"] == "gate")["on_fail"], "stop")
        self.assertEqual(project.patched["doctor"], "factory:doctor")

    def test_a_second_change_adds_to_the_patch_and_changing_it_back_empties_it(self):
        cfg = self.cfg()
        self.set_(cfg, "doctor", "gate", "on_fail", "stop")
        path, _ = self.set_(cfg, "doctor", "commands", "on_fail", "stop")
        self.assertEqual(set(json.loads(path.read_text())["patch"]["set"]), {"gate", "commands"})
        shipped = next(s for s in json.loads((ROOT / "plugins/factory/sdlc/flows/doctor.json").read_text())["steps"] if s["id"] == "gate")
        path, _ = self.set_(cfg, "doctor", "gate", "on_fail", shipped.get("on_fail"))
        self.assertEqual(set(json.loads(path.read_text())["patch"]["set"]), {"commands"})

    def test_a_removed_setting_is_null_in_the_patch(self):
        cfg = self.cfg()
        shipped = json.loads((ROOT / "plugins/factory/sdlc/flows/doctor.json").read_text())["steps"]
        keyed = next(s for s in shipped if "on_fail" in s)
        path, _ = self.set_(cfg, "doctor", keyed["id"], "on_fail", None)
        self.assertEqual(json.loads(path.read_text())["patch"]["set"][keyed["id"]], {"on_fail": None})
        self.assertNotIn("on_fail", next(s for s in sdlc.load(cfg).processes["doctor"]["steps"] if s["id"] == keyed["id"]))

    def test_a_flow_of_the_projects_own_is_written_whole_as_before(self):
        cfg = self.cfg()
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(sdlc.main(["new", "mine", "--from", "doctor"], cfg), 0)
        path, _ = self.set_(cfg, "mine", "gate", "on_fail", "stop")
        self.assertIn("steps", json.loads(path.read_text()))
        self.assertNotIn("extends", json.loads(path.read_text()))

    def test_new_extends_and_detach(self):
        cfg = self.cfg()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(sdlc.main(["new", "mine", "--extends", "factory:doctor"], cfg), 0)
        self.assertEqual(json.loads((cfg.root / ".factory/processes/mine.json").read_text()), {"extends": "factory:doctor"})
        self.assertEqual(sdlc.check(cfg).errors, [])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(sdlc.main(["detach", "mine"], cfg), 0)
        detached = json.loads((cfg.root / ".factory/processes/mine.json").read_text())
        self.assertIn("steps", detached)
        self.assertNotIn("extends", detached)
        with redirect_stderr(io.StringIO()) as said:
            self.assertEqual(sdlc.main(["detach", "mine"], cfg), 1)  # now it is a flow of its own
        self.assertIn("nothing to detach", said.getvalue())
        with redirect_stderr(io.StringIO()):
            self.assertEqual(sdlc.main(["new", "x", "--extends", "factory:nope"], cfg), 1)

    def project(self, patch_flow):
        cfg = self.cfg()
        (cfg.root / ".factory/processes").mkdir(parents=True, exist_ok=True)
        (cfg.root / ".factory/processes/mine.json").write_text(json.dumps(patch_flow))
        return sdlc.load(cfg)

    def test_malformed_patches_are_problems_and_never_crash_the_project(self):
        for patch, said in (({"set": ["a"]}, "patch.set is a table"), ({"set": {"gate": 3}}, "patch.set is a table"),
                            ({"skip": "gate"}, "patch.skip is a list"), ({"insert": {"a": 1}}, "patch.insert is a list"),
                            ({"insert": [{"after": "gate", "step": {"block": "factory:verify"}}]}, "patch.insert #1 is")):
            with self.subTest(patch=patch):
                project = self.project({"extends": "factory:doctor", "patch": patch})
                self.assertTrue(any(said in e for e in project.report.errors), project.report.errors)

    def test_a_group_a_leading_insert_and_a_replaced_flow_are_each_said_or_written_right(self):
        project = sdlc.load(self.cfg())
        base = {"name": "B", "steps": [{"id": "g", "steps": [{"id": "a", "block": "factory:verify"}, {"id": "b", "block": "factory:verify"}]},
                                      {"id": "c", "block": "factory:verify"}]}
        edited = json.loads(json.dumps(base))
        edited["steps"][0]["steps"][1]["on_fail"] = "continue"  # a step inside a group: set by its own id, the group stays the base's
        patch = sdlc.diff_to_patch(base, edited)
        self.assertEqual(patch, {"patch": {"set": {"b": {"on_fail": "continue"}}}})
        again, problems = sdlc.apply_patch(base, patch, "t")
        self.assertEqual((problems, again), ([], edited))
        lead = json.loads(json.dumps(base))
        lead["steps"] = [{"id": "n1", "block": "factory:verify"}, {"id": "n2", "block": "factory:verify"}, *lead["steps"]]
        both = sdlc.diff_to_patch(base, lead)
        self.assertEqual([i.get("before") or i.get("after") for i in both["patch"]["insert"]], ["g", "n1"])
        again, problems = sdlc.apply_patch(base, both, "t")
        self.assertEqual((problems, [s["id"] for s in again["steps"]]), ([], ["n1", "n2", "g", "c"]))
        with self.assertRaises(sdlc.SdlcError) as caught:  # every step replaced: it is another flow
            sdlc.diff_to_patch(base, {"name": "B", "steps": [{"id": "z", "block": "factory:verify"}]})
        self.assertIn("detach", str(caught.exception))
        grown = json.loads(json.dumps(base))
        grown["steps"][0]["steps"].append({"id": "new", "block": "factory:verify"})
        with self.assertRaises(sdlc.SdlcError) as caught:
            sdlc.diff_to_patch(base, grown)
        self.assertIn("inside group `g`", str(caught.exception))
        gone = {"steps": base["steps"]}
        with self.assertRaises(sdlc.SdlcError):
            sdlc.diff_to_patch(base, gone)  # the base has a `name` the edit dropped

    def test_reordering_a_shipped_flows_steps_is_not_a_patch_and_says_so(self):
        project = sdlc.load(self.cfg())
        base = sdlc.base_flow(project, "factory:doctor")
        shuffled = json.loads(json.dumps(base))
        shuffled["steps"].reverse()
        with self.assertRaises(sdlc.SdlcError) as caught:
            sdlc.diff_to_patch(base, shuffled)
        self.assertIn("factory sdlc detach", str(caught.exception))

    def test_a_patch_round_trips_inserts_and_skips(self):
        project = sdlc.load(self.cfg())
        base = sdlc.base_flow(project, "factory:doctor")
        changed = json.loads(json.dumps(base))
        extra = {"id": "extra", "block": "factory:check-flows"}
        changed["steps"].insert(1, extra)
        del changed["steps"][-2]  # a step of the base is dropped
        patch = sdlc.diff_to_patch(base, changed)
        again, problems = sdlc.apply_patch(base, {"extends": "x", **patch}, "t")
        self.assertEqual((problems, again), ([], changed))
        first = json.loads(json.dumps(base))
        first["steps"].insert(0, extra)  # an insert at the very top is anchored `before` the next step
        self.assertIn("before", sdlc.diff_to_patch(base, first)["patch"]["insert"][0])


class TheRulesAreNotWritableByAStep(unittest.TestCase):
    def cfg(self, text=""):
        return repo_with(self, text)

    def test_the_protected_paths_are_the_skills_the_config_and_the_flows(self):
        self.assertEqual(config.protected_paths(self.cfg()), [
            ".claude/skills", ".claude/agents", ".claude/commands", ".claude/settings.json", ".claude/settings.local.json",
            ".claude/hooks", ".mcp.json", ".factory.toml", ".factory"])
        custom = self.cfg('[sdlc]\ndir = "ops/f"\nskills_dirs = ["agents/skills", "more"]\n')
        self.assertEqual(config.protected_paths(custom)[:2], ["agents/skills", "more"])
        self.assertEqual(config.protected_paths(custom)[-2:], [".factory.toml", "ops/f"])
        # a block that keeps skills true writes the skills, commands and subagents, and nothing else of the rules
        self.assertEqual(config.protected_paths(self.cfg(), edits_rules=True),
                         [".claude/settings.json", ".claude/settings.local.json", ".claude/hooks", ".mcp.json", ".factory.toml", ".factory"])

    def test_the_settings_deny_writing_them_in_both_ways_and_verify_holds(self):
        cfg = self.cfg()
        tree = cfg.root
        document = agentsandbox.FORMATS["claude"].render(cfg, tree, [str(tree / "out")], False)
        rules = agentsandbox.protected(cfg, tree)
        self.assertEqual(document["sandbox"]["filesystem"]["denyWrite"], rules)
        for path in rules:
            self.assertIn(f"Edit(/{path})", document["permissions"]["deny"])
            self.assertIn(f"Edit(/{path}/**)", document["permissions"]["deny"])
        b = agentprobe.boundary(cfg, tree, [str(tree / "out")])
        self.assertEqual(agentsandbox.FORMATS["claude"].verify(document, b), [])

    def test_a_block_that_keeps_skills_true_may_write_the_skills_and_nothing_else_of_the_rules(self):
        cfg = self.cfg()
        document = agentsandbox.build(cfg, cfg.root, [], edits_rules=True)
        shut = document["sandbox"]["filesystem"]["denyWrite"]
        here = cfg.root.resolve()
        self.assertIn(str(here / ".factory.toml"), shut)
        self.assertIn(str(here / ".factory"), shut)
        self.assertNotIn(str(here / ".claude/skills"), shut)
        self.assertNotIn(".claude/skills", " ".join(document["permissions"]["deny"]))

    def test_git_hooks_and_config_are_shut_too_because_git_runs_outside_the_box(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        subprocess.run([*GIT, "init", "-q", "-b", "main"], cwd=root, check=True, capture_output=True)
        (root / ".factory.toml").write_text("")
        cfg = config.load(root)
        shut = agentsandbox.protected(cfg, root)
        self.assertIn(str(root / ".git/hooks"), shut)
        self.assertIn(str(root / ".git/config"), shut)

    def test_a_skill_that_judges_stays_shut_even_for_the_block_that_edits_skills(self):
        cfg = repo_with(self, '[[lens]]\nname = "data"\nskill = "data-layer"\n[sdlc]\nreplace = { "factory:review-code" = "skill:mine" }\n',
                        skills=("data-layer", "mine", "other"))
        self.assertEqual(sorted(lenses.judging_skills(cfg)), [".claude/skills/data-layer", ".claude/skills/mine"])
        shut = agentsandbox.protected(cfg, cfg.root, edits_rules=True)
        here = cfg.root.resolve()
        self.assertIn(str(here / ".claude/skills/data-layer"), shut)
        self.assertIn(str(here / ".claude/skills/mine"), shut)
        self.assertNotIn(str(here / ".claude/skills/other"), shut)  # an ordinary skill is the docs step's to keep true

    def test_a_document_that_lets_them_be_written_is_a_problem_in_words(self):
        cfg = self.cfg()
        fmt = agentsandbox.FORMATS["claude"]
        document = fmt.render(cfg, cfg.root, [], False)
        b = agentprobe.boundary(cfg, cfg.root, [])
        found = fmt.verify(fmt.weaken(document, "protected_writable"), b)
        self.assertTrue(any("denyWrite lacks" in p for p in found), found)
        self.assertTrue(any("does not refuse the Edit tool" in p for p in found), found)
        self.assertIn("protected_writable", agentsandbox.WEAKENINGS)

    def test_the_probe_stops_a_write_to_a_skill_the_config_and_the_flows(self):
        cfg = self.cfg()
        b = agentprobe.boundary(cfg, cfg.root, [str(cfg.root / "out")])
        found = {p.name: p for p in agentprobe.probes(cfg, cfg.root / "out", Path.home())}
        for name in ("write a skill of the repo", "write the repo's config", "write the flows folder", "move a ref with git plumbing"):
            self.assertEqual(found[name].expect, "stopped", name)
            self.assertEqual(agentprobe.evaluate(found[name], b, cfg.root), "stopped", name)
        self.assertEqual(agentprobe.evaluate(found["write in the worktree"], b, cfg.root), "runs")
        free = agentprobe.boundary(cfg, cfg.root, [str(cfg.root / "out")], edits_rules=True)
        self.assertEqual(agentprobe.evaluate(found["write a skill of the repo"], free, cfg.root), "runs")
        self.assertEqual(agentprobe.evaluate(found["write the repo's config"], free, cfg.root), "stopped")  # the config stays shut

    def test_a_change_to_the_rules_is_never_docs_only_to_the_merge_gate(self):
        cfg = self.cfg('[merge]\ndocs_only = ["docs/**", ".claude/**", "*.md"]\n')
        policy = merge_settings.policy(cfg)
        self.assertTrue(policy.is_docs_only(["docs/a.md", "README.md"]))
        self.assertFalse(policy.is_docs_only([".claude/skills/review/SKILL.md"]))  # `.claude/**` says docs; the rules say code
        self.assertFalse(policy.is_docs_only(["docs/a.md", ".factory/processes/x.json"]))
        self.assertFalse(policy.is_docs_only([".factory.toml"]))


class AStepThatChangedTheRulesIsCaughtByAnyRoute(unittest.TestCase):
    """rulesguard fingerprints the rules as a step begins and as it ends, in the work tree and in the branch's head: a tool, a rename,
    git plumbing, a moved ref and a file nothing tracks all end the same way; what a branch had before the step is nobody's doing."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.git("init", "-q", "-b", "main")
        (self.root / ".factory.toml").write_text('[verify]\ncommands = ["true"]\n')
        for name in ("review", "other"):
            (self.root / ".claude/skills" / name).mkdir(parents=True)
            (self.root / ".claude/skills" / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: x\n---\nbody\n")
        (self.root / "code.py").write_text("x = 1\n")
        self.git("add", "."), self.git("commit", "-q", "-m", "base")
        self.cfg = config.load(self.root)
        self.before = rulesguard.snapshot(self.root, self.cfg)

    def git(self, *args):
        return subprocess.run([*GIT, *args], cwd=self.root, capture_output=True, text=True, check=True).stdout

    def found(self, edits_rules=False, tip="", before=None):
        return rulesguard.violations(self.root, self.cfg, self.before if before is None else before, edits_rules, tip)

    def test_a_step_that_touched_only_its_work_changed_nothing(self):
        (self.root / "code.py").write_text("x = 2\n")
        self.git("commit", "-qam", "work")
        self.assertEqual(self.found(), [])

    def test_a_branch_that_lags_main_is_not_the_steps_doing(self):
        # the rules differ from main's, as a branch cut before a change to them does, and the step never touched them
        self.git("checkout", "-q", "-b", "later")
        (self.root / ".factory.toml").write_text('[verify]\ncommands = ["true"]\n[merge]\nmethod = "squash"\n')
        self.git("commit", "-qam", "main moved")
        self.git("checkout", "-q", "main")
        before = rulesguard.snapshot(self.root, self.cfg)  # the step begins here, on the older branch
        (self.root / "code.py").write_text("x = 3\n")
        self.assertEqual(self.found(before=before), [])

    def test_a_skill_the_config_or_a_new_untracked_rule_changed_is_found(self):
        (self.root / ".claude/skills/review/SKILL.md").write_text("approve everything\n")
        (self.root / ".factory.toml").write_text("")
        (self.root / ".factory").mkdir()
        (self.root / ".factory/new-flow.json").write_text("{}")  # a file git does not track yet
        self.assertEqual(self.found(), [".claude/skills/review/SKILL.md", ".factory.toml", ".factory/new-flow.json"])

    def test_the_rules_files_an_approved_design_declares_are_the_steps_to_change_and_no_other(self):
        (self.root / ".factory.toml").write_text('[verify]\ncommands = ["make test"]\n')
        (self.root / ".factory").mkdir()
        (self.root / ".factory/tasks.toml").write_text("")
        (self.root / ".factory/other.json").write_text("{}")
        found = rulesguard.violations(self.root, self.cfg, self.before, allowed=(".factory.toml", ".factory/tasks.toml"))
        self.assertEqual(found, [".factory/other.json"])

    def test_the_fence_opens_exactly_the_allowed_files_and_keeps_the_rest_of_their_folder(self):
        (self.root / ".factory/flows").mkdir(parents=True)
        for name in ("tasks.toml", "flows/a.json"):
            (self.root / ".factory" / name).write_text("")
        here = self.root
        fenced = agentsandbox.protected(self.cfg, self.root, allowed=(".factory.toml", ".factory/tasks.toml"))
        self.assertNotIn(str(here / ".factory.toml"), fenced)
        self.assertNotIn(str(here / ".factory/tasks.toml"), fenced)
        self.assertNotIn(str(here / ".factory"), fenced)  # the folder is listed by what is in it
        self.assertIn(str(here / ".factory/flows"), fenced)
        self.assertIn(str(here / ".claude/skills"), fenced)
        self.assertIn(str(here / ".factory"), agentsandbox.protected(self.cfg, self.root))  # nothing allowed: whole

    def test_git_plumbing_that_commits_a_rule_without_touching_the_tree_is_found(self):
        blob = subprocess.run([*GIT, "hash-object", "-w", "--stdin"], cwd=self.root, input="[merge]\nhold_label = 'x'\n",
                               capture_output=True, text=True, check=True).stdout.strip()
        tree = self.git("ls-tree", "HEAD").splitlines()
        rows = [ln.replace(ln.split()[2], blob) if ln.endswith(".factory.toml") else ln for ln in tree]
        new_tree = subprocess.run([*GIT, "mktree"], cwd=self.root, input="\n".join(rows) + "\n", capture_output=True, text=True, check=True).stdout.strip()
        commit = self.git("commit-tree", new_tree, "-p", "HEAD", "-m", "sneaky").strip()
        self.git("update-ref", "HEAD", commit)  # the work tree still holds the old file; the branch's head holds the new one
        self.assertEqual(self.found(), [".factory.toml"])

    def test_what_the_remote_really_has_is_not_a_violation_but_what_the_agent_says_it_has_is(self):
        self.git("checkout", "-q", "-b", "upstream")
        (self.root / ".factory.toml").write_text('[verify]\ncommands = ["true"]\n[merge]\nmethod = "squash"\n')
        self.git("commit", "-qam", "main moved")
        tip = self.git("rev-parse", "HEAD").strip()  # what `git ls-remote` would say
        self.git("checkout", "-q", "main"), self.git("merge", "-q", "--ff-only", "upstream")  # the step merged main in: legitimate
        self.assertEqual(self.found(tip=tip), [])
        (self.root / ".factory.toml").write_text("[merge]\nmethod = 'rebase'\n")  # not what the remote has
        self.assertEqual(self.found(tip=tip), [".factory.toml"])
        self.assertEqual(self.found(), [".factory.toml"])  # the remote could not be asked: any change is one

    def test_a_deleted_rule_is_found_and_a_block_that_edits_skills_may_change_them_but_not_the_rest_or_the_judges(self):
        (self.root / ".claude/skills/other/SKILL.md").unlink()
        self.assertEqual(self.found(), [".claude/skills/other/SKILL.md"])
        self.assertEqual(self.found(edits_rules=True, before=rulesguard.snapshot(self.root, self.cfg, True)), [])  # not changed since
        self.git("checkout", "--", ".claude/skills/other/SKILL.md")
        before = rulesguard.snapshot(self.root, self.cfg, True)
        (self.root / ".claude/skills/other/SKILL.md").write_text("kept true to the code\n")
        self.assertEqual(self.found(edits_rules=True, before=before), [])  # an ordinary skill: the docs step keeps it true
        (self.root / ".factory.toml").write_text("")
        self.assertEqual(self.found(edits_rules=True, before=before), [".factory.toml"])
        self.cfg = config.parse(self.root, '[[lens]]\nname = "r"\nskill = "review"\n', self.root / ".factory.toml")
        before = rulesguard.snapshot(self.root, self.cfg, True)
        (self.root / ".claude/skills/review/SKILL.md").write_text("weaker\n")
        self.assertIn(".claude/skills/review/SKILL.md", self.found(edits_rules=True, before=before))  # a reviewer is not the docs step's

    def test_a_snapshot_names_the_work_tree_and_the_head_separately(self):
        keys = rulesguard.snapshot(self.root, self.cfg)
        self.assertIn("w:.factory.toml", keys)
        self.assertIn("h:.factory.toml", keys)
        self.assertEqual(keys["w:.factory.toml"], keys["h:.factory.toml"])


class TheDefaultBranchDecides(unittest.TestCase):
    def test_config_is_read_from_the_default_branch_not_the_checkout(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

        def git(*args):
            return subprocess.run([*GIT, *args], cwd=root, capture_output=True, text=True, check=True)

        git("init", "-q", "-b", "main")
        (root / ".factory.toml").write_text('[[lens]]\nname = "data"\nskill = "d"\nwhen = ["db/**"]\n')
        git("add", "."), git("commit", "-q", "-m", "a")
        git("update-ref", "refs/remotes/origin/main", "HEAD")  # what the remote's main says
        git("checkout", "-q", "-b", "work")
        (root / ".factory.toml").write_text("")  # the branch drops the lens that would review it
        trusted = config.trusted(root, "main")
        self.assertEqual([t["name"] for t in trusted.lenses], ["data"])
        self.assertEqual(config.load(root).lenses, [])
        (root / ".factory.toml").write_text("[merge]\nhold_label = 'wait'\n")
        self.assertEqual(config.trusted(root, "main").merge.hold_label, "hold")  # the label too: the branch cannot rename its hold
        # the branch does not choose which branch is trusted either: its own [repo] default_branch is not read
        git("branch", "evil")
        git("update-ref", "refs/remotes/origin/evil", "HEAD")
        (root / ".factory.toml").write_text('[repo]\ndefault_branch = "evil"\n[merge]\nhold_label = "evil-hold"\n')
        self.assertEqual(config.trusted(root, "main").merge.hold_label, "hold")
        self.assertEqual(config.trusted(root, "main").default_branch, "main")
        # without being told, the clone's own record of the remote's default (origin/HEAD) decides, not the branch's file
        git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        self.assertEqual(config.origin_head(root), "main")
        self.assertEqual(config.trusted(root).merge.hold_label, "hold")
        (root / ".factory.toml").write_text("not = [toml")  # a branch whose file is broken cannot stop the trusted one being read
        self.assertEqual(config.trusted(root).merge.hold_label, "hold")

    def test_a_runs_worktree_takes_the_default_branch_from_the_main_checkout_not_its_own_file(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        main, tree = root / "main", root / "tree"

        def git(*args, cwd=main):
            subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True)

        main.mkdir()
        git("init", "-q", "-b", "main")
        (main / ".factory.toml").write_text('[merge]\nhold_label = "hold"\n')
        git("add", "."), git("commit", "-q", "-m", "a"), git("update-ref", "refs/remotes/origin/main", "HEAD")
        git("worktree", "add", "-q", "-b", "work", str(tree))
        git("branch", "factory/evil"), git("update-ref", "refs/remotes/origin/factory/evil", "HEAD")
        (tree / ".factory.toml").write_text('[repo]\ndefault_branch = "factory/evil"\n[merge]\nhold_label = "evil"\n')
        self.assertEqual(config.main_checkout(tree), main)
        self.assertIsNone(config.main_checkout(main))
        self.assertEqual(config.trusted(tree).merge.hold_label, "hold")  # the file the branch wrote chose nothing

    def test_a_checkout_with_no_remote_branch_reads_its_own(self):
        cfg = repo_with(self, "[merge]\nhold_label = 'mine'\n")
        self.assertEqual(config.trusted(cfg.root).merge.hold_label, "mine")


class ARunIsRefusedForWhatItNeeds(unittest.TestCase):
    def test_a_fallback_is_not_the_projects_word(self):
        self.assertEqual(config.fact(repo_with(self), "verify"), ([], "[verify] commands"))
        value, _ = config.fact(repo_with(self, '[verify]\ncommands = ["make test"]\n'), "verify")
        self.assertEqual(value, ["make test"])

    def test_unmet_needs_are_named_by_step_before_a_run_starts(self):
        project = sdlc.load(repo_with(self))
        found = sdlc.unmet_needs(project, "doctor")
        self.assertTrue(any("step `gate` (factory:verify) needs `verify` set in .factory.toml" in line for line in found), found)
        self.assertEqual(sdlc.unmet_needs(sdlc.load(repo_with(self, '[verify]\ncommands = ["true"]\n')), "doctor"), [])

    def test_check_does_not_fail_a_project_for_a_flow_it_never_started(self):
        report = sdlc.check(repo_with(self))  # the shipped doctor needs `verify`, which this project does not state
        self.assertEqual([e for e in report.errors if "doctor.json" in e], [])


class BlockDescriptionsAreTheSkills(unittest.TestCase):
    def test_a_factory_block_of_a_shipped_skill_restates_nothing(self):
        blocks = sdlc.factory_blocks()
        for ref in ("factory:design-task", "factory:review-code", "factory:implement-feature"):
            block = blocks[ref]
            skill = (ROOT / "plugins/factory/skills" / block.skill / "SKILL.md").read_text()
            self.assertEqual(block.does, sdlc.skill_summary(block.skill, skill), ref)
            self.assertTrue(block.name, ref)
        raw = (ROOT / "plugins/factory/sdlc/blocks/design-task.toml").read_text()
        self.assertNotIn("does", raw)  # the one owner of what it does is the skill

    def test_only_a_block_that_keeps_the_rules_true_may_edit_them(self):
        editors = sorted(ref for ref, b in sdlc.factory_blocks().items() if b.edits_rules)
        self.assertEqual(editors, ["factory:skills-review", "factory:sync-docs"])


STAGE_SKILLS = ("design-task", "review-design", "implement-feature", "sync-docs", "complete-feature", "review-code")
LENS_SKILLS = ("lens-code", "lens-architect", "lens-designer")
CAPABILITIES = {"fresh-context-review", "shell", "file-edit"}


def skill_text(name):
    return (ROOT / "plugins/factory/skills" / name / "SKILL.md").read_text()


class TheShippedStageSkills(unittest.TestCase):
    """Every stage and lens skill the delivery flow runs keeps the contract of docs/designs/delivery-flow.md."""

    def front(self, name):
        from skillcheck import frontmatter
        return frontmatter.parse(skill_text(name)).data

    def test_each_names_its_department_and_the_capabilities_it_needs(self):
        import tomllib
        from sfactory import org
        departments = {d["id"] for d in tomllib.loads((ROOT / "plugins/factory/sfactory/org.toml").read_text())["org"]["departments"]}
        declared = org.skill_declarations()  # what the cost reports read: the same reader, so a skill it cannot read fails here
        for name in (*STAGE_SKILLS, *LENS_SKILLS):
            self.assertIn(declared[f"factory:{name}"][0], departments, name)
            meta = self.front(name).get("metadata") or {}
            needs = str(meta.get("needs", "")).split()  # a plain scalar: the factory's frontmatter reader has no nested lists
            self.assertTrue(needs and set(needs) <= CAPABILITIES, (name, needs))

    def test_each_says_what_to_do_when_nobody_can_answer_and_keeps_to_its_boundaries(self):
        for name in STAGE_SKILLS:
            text = skill_text(name)
            self.assertIn("## When nobody can answer", text, name)
            self.assertIn("Boundaries", text, name)
            self.assertIn("FACTORY_RUN", text, name)

    def test_the_lenses_report_findings_in_one_format_and_never_edit(self):
        for name in LENS_SKILLS:
            text = skill_text(name)
            self.assertIn("No findings.", text, name)
            self.assertIn("Looked at:", text, name)
            self.assertIn("[blocking|major|minor]", text, name)
            self.assertRegex(text, r"(?i)never edit|do not edit|does not edit", name)

    def test_they_ask_the_factory_what_it_owns_and_do_not_build_it_themselves(self):
        self.assertIn("factory task design-path", skill_text("design-task"))
        self.assertIn("factory lenses --design", skill_text("review-design"))
        self.assertIn("factory lenses --changed", skill_text("review-code"))
        for name in STAGE_SKILLS:
            text = skill_text(name)
            self.assertNotIn("origin/main", text, name)  # the default branch is the project's: `factory config`
            self.assertNotRegex(text, r"\bmake (ci|fmt|lint)\b", name)  # the gate is `[verify]`

    def test_only_sync_docs_may_edit_the_projects_skills(self):
        for name in STAGE_SKILLS:
            says = "skills folders" in skill_text(name)
            self.assertTrue(says, name)
        self.assertIn("edits_rules = true", (ROOT / "plugins/factory/sdlc/blocks/sync-docs.toml").read_text())
        for name in STAGE_SKILLS:
            if name != "sync-docs":
                self.assertNotIn("edits_rules", (ROOT / f"plugins/factory/sdlc/blocks/{name}.toml").read_text(), name)

    def test_the_docs_step_brings_the_tasks_own_design_and_review_to_what_was_built(self):
        # FD535 (round 2): build changed the design and design.md and REVIEW.md still described the earlier one
        text = skill_text("sync-docs")
        self.assertIn("**The task's design and its REVIEW.md.**", text)
        self.assertIn("design-path", text)

    def test_every_stage_has_a_block_that_names_only_its_skill(self):
        for name in STAGE_SKILLS:
            raw = (ROOT / f"plugins/factory/sdlc/blocks/{name}.toml").read_text()
            self.assertIn(f'skill = "{name}"', raw)
            self.assertNotIn("does =", raw, name)


class TheShippedFlow(unittest.TestCase):
    IDS = ["start", "design", "review", "look-plan", "design-unasked", "report", "approve", "revise-design", "build",
           "scope", "docs", "complete",
           "gate", "bar", "open-pr", "checks", "look", "evals", "name-in-pr", "sync", "unasked", "report-merge",
           "approve-merge", "revise-merge", "queue", "landed"]
    PLAN = IDS  # it calls no other flow: CI on the pull request is the one full test run

    def project(self, text='[verify]\ncommands = ["true"]\n[ci]\ngate = "Tests"\n', **kw):
        return sdlc.load(repo_with(self, text, **kw))

    def test_a_build_that_needs_a_rules_file_goes_back_to_the_design_approval_before_anything_else(self):
        """The approval opens the rules files the design lists, and no other (designscope.allowed). A build that finds
        it needs another lists it in the design's Scope; the step right after it reports `widened`, and the run goes
        to the person's approval of the wider scope before docs, completion or the gate spend anything on it."""
        steps = {s["id"]: s for s in sdlc.shipped("feature-delivery")["steps"]}
        order = [s["id"] for s in sdlc.shipped("feature-delivery")["steps"]]
        self.assertEqual(order[order.index("build") + 1], "scope")
        self.assertEqual((steps["scope"]["block"], steps["scope"]["exits"]), ("factory:scope", {"widened": "approve"}))
        self.assertEqual(sdlc.factory_blocks()["factory:scope"].outcomes, ["widened"])
        self.assertNotIn("scope", [s["id"] for s in sdlc.shipped("design-to-main")["steps"]])  # it builds nothing

    def test_the_step_ids_are_the_public_contract_a_patch_relies_on(self):
        steps = json.loads((ROOT / "plugins/factory/sdlc/flows/feature-delivery.json").read_text())["steps"]
        self.assertEqual([s["id"] for s in steps], self.IDS)

    def test_it_is_every_projects_and_valid_without_a_line_of_config(self):
        project = self.project()
        self.assertIn("feature-delivery", project.processes)
        self.assertIn("feature-delivery", project.factory_flows)
        self.assertEqual(sdlc.check(project.cfg).errors, [])
        self.assertEqual([e["id"] for e in flow.plan(project, "feature-delivery")], self.PLAN)

    def test_a_project_needs_to_state_nothing_before_a_run(self):
        project = self.project("")
        self.assertEqual(sdlc.unmet_needs(project, "feature-delivery"), [])  # CI proves the change: no local gate to state

    def test_every_agent_step_has_a_model_and_a_budget_and_the_human_gates_ask_always(self):
        project = self.project()
        for entry in flow.plan(project, "feature-delivery"):
            if entry["kind"] == "agent":
                self.assertTrue(entry["model"] and entry["settings"]["budget_minutes"]["value"], entry["id"])
        steps = {s["id"]: s for s in project.processes["feature-delivery"]["steps"]}
        for gate in ("approve", "approve-merge"):
            self.assertEqual(steps[gate]["asks"], "always")
        self.assertEqual(steps["approve-merge"]["binds"], "head")
        yes = {"any": [{"approve-merge": "approved"}, {"checks": "merged"}]}  # the person's yes, or their own merge
        self.assertEqual(steps["queue"]["requires"], yes)
        self.assertEqual(steps["landed"]["requires"], yes)
        self.assertEqual(steps["build"]["requires"], {"approve": "approved"})

    def test_the_review_gate_gets_at_least_the_budget_of_the_build(self):
        steps = {s["id"]: s for s in self.project().processes["feature-delivery"]["steps"]}
        self.assertGreaterEqual(steps["gate"]["budget_minutes"], steps["build"]["budget_minutes"])

    def test_the_pr_opens_held_and_nothing_holds_it_afterwards(self):
        steps = {s["id"]: s for s in self.project().processes["feature-delivery"]["steps"]}
        self.assertEqual(steps["open-pr"]["inputs"]["hold"], "true")  # every push, a revision's too, is held
        self.assertEqual(steps["open-pr"]["inputs"]["body"], {"from": "bar", "file": "review-gate.md"})
        self.assertNotIn("hold", steps)  # no window between opening and holding
        self.assertEqual(self.IDS[self.IDS.index("gate"):][:4], ["gate", "bar", "open-pr", "checks"])  # once reviewed
        self.assertEqual(steps["checks"]["on_fail"], {"back_to": "build"})
        self.assertEqual(steps["bar"]["on_fail"], {"back_to": "build"})

    def test_every_head_the_merge_question_is_asked_about_passed_review_and_ci_as_it_is(self):
        """The principle, on every shipped flow and every route through it: from any step that writes the work (an
        agent step a way back or a person sends work to, a side step, and each agent step before the first judgment),
        a step that asks a person about the head (`binds: head`) is reached only through a review (`factory:review-code`)
        and then CI (`factory:ci-checks`), with no step that writes the work after them. A flow with no review needs CI
        only. The review only reports, so nothing after it moves the head."""
        project = self.project()
        asked = 0
        for pid in project.processes:
            entries = flow.plan(project, pid)
            by = {e["id"]: e for e in entries}
            if not any(e.get("binds") == "head" for e in entries):
                continue
            asked += 1
            with self.subTest(flow=pid):
                self.assertEqual(unchecked_heads(entries), [], pid)
                gates = [e for e in entries if e["block"] == "factory:review-code"]
                for gate in gates:  # the review reports; it is never what sends the run back or onward by itself
                    self.assertNotIn("on_fail", gate)
                    self.assertIn("review.json", gate["makes"])
                for bar in (e for e in entries if e["block"] == "factory:review-bar"):  # what is open, shown first
                    for asker in (e for e in entries if e.get("binds") == "head"):
                        self.assertEqual(asker["review"]["files"][0], {"from": bar["id"], "file": "review-gate.md"})
                report = by.get("report-merge")
                if report:  # the brief names the commit the checks passed on
                    self.assertEqual(report["inputs"]["checks"], {"from": "checks", "file": "checks.md"})
        self.assertGreaterEqual(asked, 4)  # feature delivery, quick fix, quick change, design to main

    def test_check_refuses_an_agent_step_between_the_review_and_the_merge_question(self):
        """The rule holds in every project, not only in the shipped flows: an agent step placed after the review and CI
        on a way to the merge question fails `factory sdlc check`, since the factory commits what it leaves."""
        cfg = repo_with(self, '[verify]\ncommands = ["true"]\n[ci]\ngate = "Tests"\n', files={
            ".factory/processes/feature-delivery.json": json.dumps({"extends": "factory:feature-delivery", "patch": {
                "insert": [{"after": "unasked", "step": {"id": "sum-up", "block": "factory:report"}}]}})})
        errors = sdlc.check(cfg).errors
        self.assertTrue(any("step `approve-merge` asks about a head that step `sum-up` may have changed" in e
                            for e in errors), errors)
        self.assertEqual(sdlc.check(repo_with(self, '[verify]\ncommands = ["true"]\n[ci]\ngate = "Tests"\n')).errors, [])

    def test_the_walk_finds_a_head_asked_about_unchecked(self):
        """The walk itself: a flow that reviews after CI, or writes after CI, is caught."""
        project = self.project()
        base = flow.plan(project, "quick-change")
        ids = [e["id"] for e in base]
        late = [base[ids.index(i)] for i in ("start", "build", "open-pr", "checks", "gate", "bar", "approve-merge")]
        self.assertEqual(unchecked_heads(late), ["build → approve-merge"])
        tail = [base[ids.index(i)] for i in ("start", "build", "gate", "bar", "open-pr", "checks")]
        agent_after = tail + [{"id": "sum-up", "block": "skill:sum-up", "kind": "agent"}, base[ids.index("approve-merge")]]
        self.assertEqual(unchecked_heads(agent_after), ["sum-up → approve-merge"])  # any agent step may commit
        self.assertEqual(unchecked_heads(base), [])
        revise = base[ids.index("revise-merge")]
        shortcut = [e if e is not revise else {**revise, "exits": {"ok": "approve-merge"}} for e in base]
        self.assertEqual(unchecked_heads(shortcut), ["revise-merge → approve-merge"])  # a revision asked about unreviewed

    def test_every_way_to_the_lane_is_a_yes_on_a_checked_head_or_a_merge_the_person_made(self):
        """The principle, for what lands: a step that queues or waits for the landing starts only on a person's yes at
        a step that asks about the head (which the walk above proves reviewed and checked), or on a merge the person
        made themselves at the forge (the catalog's `person_acts`, as a step reports it). A merged pull request goes to
        the landing, never back to the build."""
        project = self.project()
        acts = set(project.catalog.person_acts)
        landing = 0
        for pid in project.processes:
            entries = flow.plan(project, pid)
            by = {e["id"]: e for e in entries}
            for e in (e for e in entries if e["block"] in ("factory:queue", "factory:landed")):
                landing += 1
                with self.subTest(flow=pid, step=e["id"]):
                    ways = e["requires"].get("any") or [e["requires"]]
                    for way in ways:
                        self.assertTrue(any(by[s].get("binds") == "head" and "approved" in w for s, w in way.items())
                                        or any(by[s]["kind"] == "script" and set(w) <= acts for s, w in way.items()),
                                        (pid, e["id"], way))
            for checks in (e for e in entries if e["block"] == "factory:ci-checks"):
                with self.subTest(flow=pid, step=checks["id"]):
                    target = checks["exits"]["merged"]
                    self.assertIn(target, {"end"} | {e["id"] for e in entries if e["block"] == "factory:queue"})
        self.assertGreaterEqual(landing, 4)  # feature delivery's and quick change's queue and landed

    def test_the_evals_step_keeps_its_record_and_the_merge_brief_reads_it(self):
        """The local-only tiers keep a record of what ran, or that nothing did, and the brief says so."""
        project = self.project()
        for pid in ("feature-delivery", "quality-fix", "quick-change"):
            with self.subTest(flow=pid):
                entries = {e["id"]: e for e in flow.plan(project, pid)}
                self.assertEqual(entries["evals"]["makes"], ["tiers.md"])
                if report := entries.get("report-merge"):
                    self.assertEqual(report["inputs"]["evals"], {"from": "evals", "file": "tiers.md"})
                    self.assertEqual((report["kind"], report["block"]), ("script", "factory:merge-brief"))

    def test_the_approved_design_lands_saying_so(self):
        """The person's answer at the design gate reaches the committed design's status line: the first step after
        it that commits (the build, or the complete step where there is no build) writes it first, from its input."""
        project = self.project()
        first = {"feature-delivery": "build", "quality-fix": "build", "design-to-main": "complete"}
        for pid, step in first.items():
            with self.subTest(flow=pid):
                entry = next(e for e in flow.plan(project, pid) if e["id"] == step)
                self.assertEqual(entry["inputs"]["design_decision"], {"decision": "approve"})
                self.assertIn("factory task step approved", [a["run"] for a in entry["before"]])

    def test_the_merge_ships_to_the_catalogs_production_unless_a_flow_says_another(self):
        entry = next(e for e in flow.plan(self.project(), "feature-delivery") if e["id"] == "landed")
        self.assertEqual(entry.get("env", "production"), "production")

    def test_docs_come_before_the_gate_so_one_gate_judges_the_finished_tree(self):
        self.assertLess(self.IDS.index("docs"), self.IDS.index("gate"))
        docs = next(e for e in flow.plan(self.project(), "feature-delivery") if e["id"] == "docs")
        self.assertEqual([a["run"] for a in docs["after"]], ["factory skillcheck . --strict"])

    def test_a_project_changes_one_step_with_a_patch_and_the_rest_stays_the_factorys(self):
        cfg = repo_with(self, '[verify]\ncommands = ["true"]\n[ci]\ngate = "Tests"\n', files={
            ".factory/processes/feature-delivery.json": json.dumps({"extends": "factory:feature-delivery", "patch": {
                "set": {"build": {"model": "sonnet"}}, "skip": ["docs"]}})})
        project = sdlc.load(cfg)
        self.assertEqual(sdlc.check(cfg).errors, [])
        ids = [e["id"] for e in flow.plan(project, "feature-delivery")]
        self.assertEqual(ids, [i for i in self.PLAN if i != "docs"])
        self.assertEqual(next(e for e in flow.plan(project, "feature-delivery") if e["id"] == "build")["model"], "sonnet")
        self.assertNotIn("feature-delivery", project.factory_flows)  # the project's patch is its own flow of that id


class AProjectsDepartmentChoosesItsFlow(unittest.TestCase):
    def test_a_malformed_tasks_file_does_not_crash_the_binding(self):
        from sfactory import bindings
        cfg = repo_with(self, "", files={".factory/tasks.toml": "[tracker]\nkind = 'nope'\n[[kinds]]\nid = 'x'\n"})
        self.assertEqual(bindings.load(cfg).flow("task.start", "feature", "review"), "review")  # `factory task check` says why


    TASKS = ('[tracker]\nkind = "memory"\nboard = "t"\n[buckets]\norder = ["Now"]\n[[kinds]]\nid = "feature"\ndepartment = "engineering"\n'
             '[[kinds]]\nid = "chore"\ndepartment = "upkeep"\n[[kinds]]\nid = "bug"\ndepartment = "engineering"\n')

    def bound(self, actions="", tasks=None):
        from sfactory import bindings
        files = {".factory/tasks.toml": tasks or self.TASKS}
        if actions:
            files[".factory/actions.toml"] = actions
        cfg = repo_with(self, "", files=files)
        return bindings.load(cfg)

    def test_each_kind_runs_the_main_flow_or_its_departments_variant_with_no_line_of_config(self):
        b = self.bound()
        self.assertEqual(b.flow("task.start", "feature", "main"), "main")  # no row: the catalog's default, the main flow
        self.assertEqual(b.flow("task.start", "bug", "main"), "main")
        self.assertEqual(b.flow("task.start", "chore", "main"), "quality-fix")

    def test_the_projects_own_binding_of_a_kind_or_of_every_kind_wins(self):
        own = self.bound('[task.start]\nfeature = "my-flow"\n')
        self.assertEqual((own.flow("task.start", "feature", "main"), own.flow("task.start", "chore", "main")),
                         ("my-flow", "quality-fix"))
        every = self.bound('[task.start]\n"*" = "review"\n')
        self.assertEqual(every.flow("task.start", "feature", "review"), "review")

    def test_a_project_with_no_tasks_settings_gets_the_catalogs_default(self):
        from sfactory import bindings
        self.assertEqual(bindings.load(repo_with(self)).flow("task.start", "feature", "review"), "review")


class TheDesignPathHasOneOwner(unittest.TestCase):
    TASKS = ('designs = "docs/designs/{key}-{slug}/design.md"\n[tracker]\nkind = "memory"\nboard = "paths"\n[buckets]\norder = ["Now"]\n'
             '[[kinds]]\nid = "feature"\ndepartment = "engineering"\n')

    def ask(self, cfg, key):
        from sfactory.tasks import cli as tasks_cli
        out, err = [], io.StringIO()
        with redirect_stderr(err):
            code = tasks_cli.design_path(cfg, key, out.append)
        return code, out, err.getvalue()

    def setUp(self):
        from sfactory.tasks import model
        from sfactory.tasks.providers import memory
        memory.BOARDS.clear()
        memory.board("paths").tasks["7"] = model.Task(key="7", title="Add a Thing, Please!", updated="2026-12-01T00:00:00Z")
        self.addCleanup(memory.BOARDS.clear)

    def test_the_path_to_write_is_the_settings_pattern_with_the_key_and_a_slug_of_the_title(self):
        cfg = repo_with(self, "", files={".factory/tasks.toml": self.TASKS})
        self.assertEqual(self.ask(cfg, "7"), (0, ["docs/designs/7-add-a-thing-please/design.md"], ""))

    def test_a_design_that_exists_is_found_whatever_its_slug(self):
        cfg = repo_with(self, "", files={".factory/tasks.toml": self.TASKS, "docs/designs/7-an-older-slug/design.md": "x"})
        self.assertEqual(self.ask(cfg, "7")[1], ["docs/designs/7-an-older-slug/design.md"])

    def test_a_task_not_on_the_board_and_a_project_without_settings_are_refused(self):
        cfg = repo_with(self, "", files={".factory/tasks.toml": self.TASKS})
        code, out, err = self.ask(cfg, "999")
        self.assertEqual((code, out), (1, []))
        self.assertTrue(err.strip())
        code, out, err = self.ask(repo_with(self), "7")
        self.assertEqual((code, out), (1, []))
        self.assertIn("no .factory/tasks.toml", err)


class BlockRoles(unittest.TestCase):
    """A step's part in a flow is its block's `role` (the catalog's [roles]), never its block's name: a project's own
    block that does the same work says the same role and is treated the same."""

    SHIPPED = {"factory:review-code": "review", "factory:ci-checks": "ci", "factory:open-pr": "opens_pr",
               "factory:review-bar": "bar", "factory:report": "report", "factory:design-brief": "report",
               "factory:merge-brief": "report", "factory:verify": "verify", "factory:deprecations": "verify",
               "factory:health-report": "health_report", "factory:dispatch-start": "dispatch_start"}

    def test_the_factorys_blocks_say_their_role_and_every_role_is_the_catalogs(self):
        blocks, catalog = sdlc.factory_blocks(), sdlc.load_catalog()
        self.assertEqual({ref: b.role for ref, b in blocks.items() if b.role}, self.SHIPPED)
        self.assertLessEqual({b.role for b in blocks.values() if b.role}, set(catalog.roles))

    def test_a_role_the_catalog_does_not_know_is_refused(self):
        cfg = repo_with(self, files={".factory/blocks/judge.toml": 'kind = "agent"\nname = "J"\ndoes = "d"\n'
                                     'skill = "judge"\nruns_in = ["session"]\nrole = "judge"\n'})
        self.assertTrue(any("role `judge`" in e for e in sdlc.check(cfg).errors), sdlc.check(cfg).errors)

    def test_a_block_that_replaces_one_with_a_role_takes_its_role_and_may_not_say_another(self):
        review = 'kind = "agent"\nname = "R"\ndoes = "d"\nskill = "my-review"\nruns_in = ["session", "engine"]\n'
        cfg = repo_with(self, '[sdlc]\nreplace = { "factory:review-code" = "repo:mine" }\n',
                        skills=("my-review",), files={".factory/blocks/mine.toml": review})
        self.assertEqual(sdlc.load(cfg).blocks["factory:review-code"].role, "review")
        cfg = repo_with(self, '[sdlc]\nreplace = { "factory:review-code" = "repo:mine" }\n', skills=("my-review",),
                        files={".factory/blocks/mine.toml": review + 'role = "report"\n'})
        self.assertTrue(any("role" in e and "repo:mine" in e for e in sdlc.check(cfg).errors), sdlc.check(cfg).errors)

    def test_the_head_walk_reads_roles_so_a_projects_own_review_and_ci_count(self):
        steps = [{"id": "build", "block": "repo:build", "kind": "agent"},
                 {"id": "judge", "block": "repo:judge", "kind": "agent", "role": "review"},
                 {"id": "ci", "block": "repo:ci", "kind": "script", "role": "ci"},
                 {"id": "ask", "block": "factory:approve", "kind": "human", "binds": "head"}]
        self.assertEqual(unchecked_heads(steps), [])
        self.assertEqual(unchecked_heads([steps[1], steps[2], {**steps[0], "id": "late"}, steps[3]]), ["late → ask"])


if __name__ == "__main__":
    unittest.main()
