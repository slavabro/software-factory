"""The `[figure]` block of an optimisation task's body (sfactory/goals.py): its parse, its refusals, `progress`, and
the one place the docs describe it.
Run: python3 -m unittest discover -s tests"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import goals  # noqa: E402

HEAD = "## A task that moves a figure"


def body(block: str) -> str:
    return f"Make the review faster.\n\n```toml\n{block}\n```\n\nMore words."


STEP = 'flow = "f"\nstep = "review"\nmetric = "took"\nbaseline = 5400\ntarget = 2700'


class ParseTest(unittest.TestCase):
    def test_parse_goal(self) -> None:
        self.assertEqual(goals.parse(body("[figure]\n" + STEP)), goals.Goal("f", "review", "took", 5400.0, 2700.0))
        self.assertEqual(goals.parse(body('[figure]\nflow = "f"\nmetric = "finish"\nbaseline = 0.43\ntarget = 0.8')),
                         goals.Goal("f", "", "finish", 0.43, 0.8))
        self.assertIsNone(goals.parse("Nothing to measure here."))
        self.assertIsNone(goals.parse(""))
        other = "```toml\n[tool]\nname = 'x'\n```\n" + "```toml\nnot = [valid\n```\n"
        self.assertIsNone(goals.parse(other))  # other toml, even broken, is not the goal's
        self.assertEqual(goals.parse(other + body("[figure]\n" + STEP)).metric, "took")

    def test_goal_refusals(self) -> None:
        cases = {
            "unknown metric": '[figure]\nflow = "f"\nmetric = "speed"\nbaseline = 1\ntarget = 2',
            "step missing": '[figure]\nflow = "f"\nmetric = "took"\nbaseline = 1\ntarget = 2',
            "step given for a flow figure": '[figure]\nflow = "f"\nstep = "s"\nmetric = "wall"\nbaseline = 1\ntarget = 2',
            "no flow": '[figure]\nmetric = "wall"\nbaseline = 1\ntarget = 2',
            "equal": '[figure]\nflow = "f"\nmetric = "wall"\nbaseline = 2\ntarget = 2',
            "share above 1": '[figure]\nflow = "f"\nmetric = "finish"\nbaseline = 0.4\ntarget = 1.5',
            "negative seconds": '[figure]\nflow = "f"\nmetric = "wall"\nbaseline = 10\ntarget = -1',
            "a bool": '[figure]\nflow = "f"\nmetric = "wall"\nbaseline = true\ntarget = 2',
            "a string": '[figure]\nflow = "f"\nmetric = "wall"\nbaseline = "2 h"\ntarget = 2',
            "not a table": "figure = 3",
            "not valid toml": '[figure]\nflow = "f\nmetric = "wall"',
        }
        for why, block in cases.items():
            with self.subTest(why), self.assertRaises(goals.GoalError):
                goals.parse(body(block))


class ProgressTest(unittest.TestCase):
    def test_progress(self) -> None:
        down = goals.Goal("f", "s", "took", 5400, 2700)
        self.assertEqual(goals.progress(down, 4050), goals.Progress("moved", 0.5))
        self.assertEqual(goals.progress(down, 2700), goals.Progress("reached", 1.0))
        self.assertEqual(goals.progress(down, 1000), goals.Progress("reached", 1.0))
        self.assertEqual(goals.progress(down, 5400), goals.Progress("unchanged", 0.0))
        self.assertEqual(goals.progress(down, 6000), goals.Progress("worse", 0.0))
        self.assertEqual(goals.progress(down, None), goals.Progress("unknown"))
        up = goals.Goal("f", "", "finish", 0.4, 0.8)
        self.assertEqual(goals.progress(up, 0.6).state, "moved")
        self.assertAlmostEqual(goals.progress(up, 0.6).fraction or 0, 0.5)
        self.assertEqual(goals.progress(up, 0.9).state, "reached")
        self.assertEqual(goals.progress(up, 0.3).state, "worse")


class DocsTest(unittest.TestCase):
    def test_figure_block_described_once(self) -> None:
        tasks = (ROOT / "docs" / "tasks.md").read_text()
        self.assertEqual(tasks.count(HEAD), 1)
        section = tasks.split(HEAD, 1)[1].split("\n## ", 1)[0]
        example = re.search(r"```toml\n.*?```", section, re.S)
        assert example is not None, "the section shows the block"
        self.assertIsNotNone(goals.parse(example.group(0)))
        skill = (ROOT / "plugins" / "factory" / "skills" / "draft-task" / "SKILL.md").read_text()
        self.assertIn('`factory doc show tasks` says (its section "A task that moves a figure")', skill)  # by name
        self.assertIn("## A task that moves a figure", tasks)  # the section the skill names
        self.assertNotIn("[figure]\n", skill)  # pointed at, not restated


if __name__ == "__main__":
    unittest.main()
