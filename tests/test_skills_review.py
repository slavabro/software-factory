"""The skills review as a flow (engineering rules §7): code takes the inventory (what loads, its token cost, what names
each skill, skillcheck's findings), an agent judges and writes the report, a person approves which fixes to apply at a
human step (no agent asks a question nobody in the engine can answer), and an agent applies them.
Run: python3 -m unittest discover -s tests"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

from sfactory import sdlc, skillsinventory  # noqa: E402

SKILL = "---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\n\n{body}\n"


class Inventory(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        skills = self.root / ".claude" / "skills"
        (skills / "ship" / "references").mkdir(parents=True)
        (skills / "ship" / "SKILL.md").write_text(SKILL.format(
            name="ship", desc="Ships a change end to end. Use when asked to ship.", body="Push it." * 50))
        (skills / "ship" / "references" / "steps.md").write_text("# Steps\n\n" + "Step. " * 200)
        (skills / "tidy").mkdir()
        (skills / "tidy" / "SKILL.md").write_text(SKILL.format(name="tidy", desc="", body="Then run `/ship`."))
        (self.root / "CLAUDE.md").write_text("# Rules\n\nUse the `ship` skill to land.\n")

    def test_code_lists_what_loads_its_cost_what_names_it_and_skillchecks_findings(self):
        text, record = skillsinventory.inventory(self.root)
        by = {row["path"]: row for row in record["files"]}
        self.assertEqual(set(by), {".claude/skills/ship/SKILL.md", ".claude/skills/tidy/SKILL.md", "CLAUDE.md"})
        ship = by[".claude/skills/ship/SKILL.md"]
        self.assertEqual(ship["kind"], "skill")
        self.assertEqual(ship["tokens"], len((self.root / ".claude/skills/ship/SKILL.md").read_bytes()) // 4)
        self.assertEqual(ship["reference_tokens"],
                         len((self.root / ".claude/skills/ship/references/steps.md").read_bytes()) // 4)
        self.assertEqual(ship["named_by"], [".claude/skills/tidy/SKILL.md", "CLAUDE.md"])
        self.assertTrue(any(f["rule"] == "SC002" and f["path"] == ".claude/skills/tidy/SKILL.md"
                            for f in record["findings"]), record["findings"])
        for said in ("| `.claude/skills/ship/SKILL.md` | skill |", "SC002", "add a description",
                     "3 files load", "Named by"):
            self.assertIn(said, text)

    def test_the_step_writes_the_inventory_for_the_review(self):
        out = self.root / "out"
        out.mkdir()
        summary = skillsinventory.write(self.root, out)
        self.assertIn("3 files", summary)
        self.assertEqual(json.loads((out / "inventory.json").read_text())["files"][0]["path"],
                         ".claude/skills/ship/SKILL.md")  # the costliest first
        self.assertTrue((out / "inventory.md").read_text().startswith("# Skills inventory"))


class TheFlow(unittest.TestCase):
    def test_a_person_approves_the_fixes_at_a_human_step_before_any_is_applied(self):
        steps = sdlc.shipped("skills-review")["steps"]
        blocks = [(s["id"], s["block"]) for s in steps]
        self.assertEqual(blocks[:4], [("inventory", "factory:skills-inventory"), ("review", "factory:skills-review"),
                                      ("approve", "factory:approve"), ("apply", "factory:skills-review")])
        by = {s["id"]: s for s in steps}
        self.assertEqual(by["review"]["inputs"]["inventory"], {"from": "inventory", "file": "inventory.md"})
        self.assertEqual(by["approve"]["review"]["files"], [{"from": "review", "file": "skills-review.md"}])
        self.assertEqual(by["apply"]["inputs"]["report"], {"from": "review", "file": "skills-review.md"})
        self.assertEqual(sdlc.factory_blocks()["factory:skills-inventory"].kind, "script")

    def test_the_skill_asks_a_question_only_when_a_person_runs_it_by_hand(self):
        text = (ROOT / "plugins/factory/skills/skills-review/SKILL.md").read_text()
        asks = [para for para in text.split("\n\n") if "AskUserQuestion" in para]
        self.assertTrue(asks and all("Run by hand, ask" in para for para in asks), asks)
        self.assertIn("input `inventory`", text)


if __name__ == "__main__":
    unittest.main()
