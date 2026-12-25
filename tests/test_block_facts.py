"""A block says which project settings it needs (required) and reads (used when set); the check refuses a flow whose
project lacks a needed one or a block that names one that does not exist, and `sdlc show` says where each value is
written. The same for a block of every kind (sfactory/config.py `fact`, sfactory/sdlc.py `reads`)."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import config, sdlc  # noqa: E402


def cfg_of(text: str):
    return config.parse(Path("."), text, Path("x"), "p")


class FactTests(unittest.TestCase):
    def test_a_setting_is_found_by_its_name_with_where_it_is_written(self):
        cfg = cfg_of('[verify]\ncommands = ["make ci"]\n[ci]\ngate = "CI OK"\n[merge]\ndocs_only = ["docs/**"]\n')
        self.assertEqual(config.fact(cfg, "verify"), (["make ci"], "[verify] commands"))
        self.assertEqual(config.fact(cfg, "ci.gate"), ("CI OK", "[ci] gate"))
        self.assertEqual(config.fact(cfg, "merge.docs_only"), (["docs/**"], "[merge] docs_only"))

    def test_a_name_that_is_no_setting_is_none(self):
        cfg = cfg_of("")
        for name in ("merge.docs_onl", "nothing", "ci.", "_private", "merge.__class__"):
            self.assertIsNone(config.fact(cfg, name), name)

    def test_a_value_is_shown_as_a_person_reads_it(self):
        cfg = cfg_of('[[verify.tier]]\nname = "t"\nwhen = ["a/**"]\ncommands = ["x"]\n')
        self.assertEqual(config.plain(config.fact(cfg, "verify_tiers")[0]),
                         [{"name": "t", "when": ["a/**"], "commands": ["x"], "result": ""}])


class Project(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        (self.repo / ".factory" / "processes").mkdir(parents=True)
        (self.repo / ".factory" / "blocks").mkdir()

    def write(self, toml: str, blocks: dict[str, str] | None = None, steps=None):
        (self.repo / ".factory.toml").write_text(toml)
        for name, text in (blocks or {}).items():
            (self.repo / ".factory" / "blocks" / f"{name}.toml").write_text(text)
        (self.repo / ".factory" / "processes" / "p.json").write_text(json.dumps(
            {"name": "P", "description": "d", "runs_in": ["engine"], "triggers": [{"manual": True, "on": "project"}],
             "steps": steps or [{"id": "gate", "block": "factory:lane"}]}))
        return config.load(self.repo)


class CheckTests(Project):
    def test_a_flow_whose_project_lacks_a_needed_setting_is_refused_and_told_where_to_set_it(self):
        steps = [{"id": "gate", "block": "factory:verify"}]
        errors = "\n".join(sdlc.check(self.write("", steps=steps)).errors)
        self.assertIn("block `factory:verify` needs `verify` set in .factory.toml ([verify] commands)", errors)
        self.assertEqual(sdlc.check(self.write('[verify]\ncommands = ["true"]\n', steps=steps)).errors, [])
        # a name for the gate check is only read: a project whose bar is "every check passes" needs none
        self.assertEqual(sdlc.check(self.write("")).errors, [])

    def test_a_block_naming_a_setting_that_does_not_exist_is_refused(self):
        block = ('kind = "script"\nname = "X"\ndoes = "d"\nrun = ["true"]\nruns_in = ["engine"]\n'
                 'needs = ["ci.gat"]\nreads = ["merge.docs_onl"]\n')
        errors = "\n".join(sdlc.check(self.write("", {"x": block}, [{"id": "x", "block": "repo:x"}])).errors)
        self.assertIn("`ci.gat` is not a .factory.toml setting", errors)
        self.assertIn("`merge.docs_onl` is not a .factory.toml setting", errors)

    def test_reads_are_never_required(self):
        block = ('kind = "script"\nname = "X"\ndoes = "d"\nrun = ["true"]\nruns_in = ["engine"]\nreads = ["merge.light_check"]\n')
        self.assertEqual(sdlc.check(self.write("", {"x": block}, [{"id": "x", "block": "repo:x"}])).errors, [])

    def test_it_is_the_same_for_a_block_of_any_kind(self):
        agent = ('kind = "agent"\nname = "A"\ndoes = "d"\nskill = "s"\nruns_in = ["engine"]\n'
                 'needs = ["ci.gate"]\nreads = ["merge.light_check"]\n')
        human = 'kind = "human"\nname = "H"\ndoes = "d"\nruns_in = ["engine"]\nneeds = ["ci.gate"]\n'
        (self.repo / ".claude" / "skills" / "s").mkdir(parents=True)
        (self.repo / ".claude" / "skills" / "s" / "SKILL.md").write_text("---\nname: s\ndescription: x\n---\n")
        for name, text in (("a", agent), ("h", human)):
            errors = "\n".join(sdlc.check(self.write("", {name: text}, [{"id": "x", "block": f"repo:{name}"}])).errors)
            self.assertIn("needs `ci.gate` set in .factory.toml ([ci] gate)", errors, name)


class ShowTests(Project):
    def show(self, *flags):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = sdlc.main(["show", "p", *flags], self.write('[ci]\ngate = "CI OK"\n[merge]\nlight_check = "Settings only"\n'))
        self.assertEqual(code, 0)
        return out.getvalue()

    def test_a_step_shows_what_it_reads_and_where_it_is_written(self):
        text = self.show()
        self.assertIn("reads ci.gate = CI OK  ([ci] gate)", text)
        self.assertIn("reads merge.light_check = Settings only  ([merge] light_check)", text)

    def test_a_setting_not_set_says_so_and_that_the_default_applies(self):
        self.assertIn("reads merge.docs_only = not set, the default applies  ([merge] docs_only)", self.show())

    def test_json_carries_the_same(self):
        step = json.loads(self.show("--json"))["steps"][0]
        got = {r["name"]: r for r in step["reads"]}
        self.assertEqual((got["ci.gate"]["value"], got["ci.gate"]["required"], got["ci.gate"]["where"]), ("CI OK", False, "[ci] gate"))
        self.assertFalse(got["merge.docs_only"]["set"])

    def test_the_blocks_card_lists_them_too(self):
        card = sdlc.card(sdlc.load(self.write("")), "factory:lane")
        self.assertIn("ci.gate", card["reads"])
        self.assertIn("merge.docs_only", card["reads"])


if __name__ == "__main__":
    unittest.main()
