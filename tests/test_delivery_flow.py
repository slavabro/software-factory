"""The delivery flow's foundation (docs/designs/delivery-flow.md): a repo's skill of the same name replaces a factory
block's, the project's lenses and what they call for, and holding a pull request by the label the gate reads.
Run: python3 -m unittest discover -s tests"""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import config, flow, lenses, sdlc  # noqa: E402
from sfactory.merge import land  # noqa: E402
from sfactory.merge.forge import ForgeError  # noqa: E402
from test_merge import FakeForge, pr  # noqa: E402


def repo_with(test: unittest.TestCase, text: str = "", skills: tuple[str, ...] = ()) -> config.Config:
    root = Path(test.enterContext(tempfile.TemporaryDirectory())).resolve()
    (root / ".factory.toml").write_text(text)
    for name in skills:
        (root / ".claude/skills" / name).mkdir(parents=True)
        (root / ".claude/skills" / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Does {name}.\n---\nbody\n")
    return config.load(root)


class LensConfig(unittest.TestCase):
    def test_lenses_are_declared_in_order_and_default_to_none(self):
        self.assertEqual(repo_with(self).lenses, [])
        cfg = repo_with(self, '[[delivery.lens]]\nskill = "data-layer"\nwhen = ["db/**"]\n[[delivery.lens]]\nskill = "testing"\n')
        self.assertEqual([(lens.skill, lens.when) for lens in cfg.lenses], [("data-layer", ["db/**"]), ("testing", [])])
        self.assertEqual(cfg.designs, "docs/designs")

    def test_a_malformed_lens_is_refused_by_name(self):
        for text, said in (('[[delivery.lens]]\nwhen = ["a/**"]\n', "skill must be a skill's name"),
                           ('[[delivery.lens]]\nskill = "Bad Name"\n', "skill must be a skill's name"),
                           ('[[delivery.lens]]\nskill = "x"\nwhen = ["/abs/**"]\n', "repo-relative path globs"),
                           ('[[delivery.lens]]\nskill = "x"\nwhen = ["../up/**"]\n', "repo-relative path globs"),
                           ('[[delivery.lens]]\nskill = "x"\nmore = 1\n', "unknown key more"),
                           ('[[delivery.lens]]\nskill = "x"\n[[delivery.lens]]\nskill = "x"\n', "must be distinct"),
                           ('[delivery]\ndesigns = "../out"\n', "folder inside the repo"),
                           ('[delivery]\nunknown = 1\n', "unknown key delivery.unknown")):
            with self.subTest(text=text), self.assertRaises(config.ConfigError) as caught:
                repo_with(self, text)
            self.assertIn(said, str(caught.exception))


class WhatALensCallsFor(unittest.TestCase):
    CFG = '[[delivery.lens]]\nskill = "data"\nwhen = ["db/**", "*.sql"]\n[[delivery.lens]]\nskill = "ui"\nwhen = ["web/**"]\n[[delivery.lens]]\nskill = "tests"\n'

    def test_a_lens_runs_when_a_path_it_covers_changed_and_says_why(self):
        found = lenses.calls_for(repo_with(self, self.CFG), ["db/models/a.py", "README.md"])
        self.assertEqual([(x["skill"], x["why"]) for x in found["lenses"]],
                         [("data", "covers db/models/a.py"), ("tests", "reviews every change")])
        self.assertEqual([x["skill"] for x in found["skipped"]], ["ui"])

    def test_a_star_star_crosses_folders_and_a_bare_glob_matches_the_root_only(self):
        self.assertEqual(lenses.matching(["db/**"], ["db/a/b/c.py", "other/db/x.py"]), ["db/a/b/c.py"])
        self.assertEqual(lenses.matching(["*.sql"], ["x.sql", "db/y.sql"]), ["x.sql"])

    def test_a_design_names_paths_in_backticks_only_once(self):
        text = "Change `db/models/a.py` and `web/page.jsx`, then `db/models/a.py` again; plain db/ignored.py; `Makefile`; `x.sql`."
        self.assertEqual(lenses.named_paths(text), ["db/models/a.py", "web/page.jsx", "x.sql"])

    def test_the_command_prints_words_and_json(self):
        cfg = repo_with(self, self.CFG)
        design = cfg.root / "design.md"
        design.write_text("touches `web/app.jsx`")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(lenses.main(["--design", str(design)], cfg), 0)
        self.assertEqual(out.getvalue().splitlines(),
                         ["runs     ui: covers web/app.jsx", "runs     tests: reviews every change",
                          "skipped  data: no path it covers is in this change"])
        out = io.StringIO()
        with redirect_stdout(out):
            lenses.main(["--design", str(design), "--json"], cfg)
        self.assertEqual([x["skill"] for x in json.loads(out.getvalue())["lenses"]], ["ui", "tests"])

    def test_no_lenses_says_so_and_a_missing_design_is_an_error(self):
        cfg = repo_with(self)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(lenses.main(["--design", str(cfg.root / "design.md")], cfg), 1)
            self.assertEqual(lenses.main(["--design", str(cfg.root / ".factory.toml")], cfg), 0)
        self.assertIn("no design file", out.getvalue())
        self.assertIn("declares no lenses", out.getvalue())


class ASkillOfTheSameNameWins(unittest.TestCase):
    """`factory:skills-review` runs the plugin's skill; a repo with a skill of that name runs its own."""

    def plan_skill(self, cfg: config.Config) -> str:
        project = sdlc.load(cfg)
        return flow.invoked(project, project.blocks["factory:skills-review"])

    def test_the_factorys_skill_runs_unless_the_repo_has_one_of_the_name(self):
        self.assertEqual(self.plan_skill(repo_with(self)), "factory:skills-review")
        self.assertEqual(self.plan_skill(repo_with(self, skills=("other",))), "factory:skills-review")
        self.assertEqual(self.plan_skill(repo_with(self, skills=("skills-review",))), "skills-review")

    def test_a_repo_block_and_a_repo_skill_run_as_they_are(self):
        cfg = repo_with(self, skills=("mine",))
        project = sdlc.load(cfg)
        self.assertEqual(flow.invoked(project, project.blocks["skill:mine"]), "mine")

    def test_the_card_says_which_one_runs(self):
        project = sdlc.load(repo_with(self))
        self.assertIn("the factory's", sdlc.card(project, "factory:skills-review")["runs_skill"])
        project = sdlc.load(repo_with(self, skills=("skills-review",)))
        said = sdlc.card(project, "factory:skills-review")["runs_skill"]
        self.assertIn("this repo's", said)
        self.assertIn("replaces the factory's", said)


class Holding(unittest.TestCase):
    def say(self, forge, on, number=7, label="hold"):
        out = []
        code = land.hold(forge, number, label, on, out.append)
        return code, out[0]

    def test_a_pull_request_is_held_and_released_by_the_configured_label(self):
        forge = FakeForge(pr())
        self.assertEqual(self.say(forge, True, label="wait-for-me"), (0, "#7 held: `wait-for-me` is on"))
        self.assertEqual(forge.labelled, [(7, "wait-for-me", True)])

    def test_holding_what_is_held_and_releasing_what_is_free_change_nothing(self):
        forge = FakeForge(pr(labels=("hold",)))
        self.assertEqual(self.say(forge, True)[0], 0)
        self.assertEqual(self.say(FakeForge(pr()), False)[0], 0)
        self.assertEqual(forge.labelled, [])
        released = FakeForge(pr(labels=("hold",)))
        self.assertEqual(self.say(released, False), (0, "#7 released: `hold` is off"))
        self.assertEqual(released.labelled, [(7, "hold", False)])

    def test_a_closed_pull_request_and_a_refusing_forge_are_said_in_words(self):
        self.assertEqual(self.say(FakeForge(pr(state="MERGED")), True), (1, "#7 is merged: nothing to hold"))
        code, said = self.say(FakeForge(pr(), label_error="the forge said no"), True)
        self.assertEqual((code, said), (1, "#7: the forge said no"))


if __name__ == "__main__":
    unittest.main()
