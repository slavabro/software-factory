"""`closed.covering`: a table over a closed list stops at definition when it and the list disagree.
Run: python3 -m unittest discover -s tests"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import closed  # noqa: E402


class Covering(unittest.TestCase):
    def test_a_table_must_have_a_row_for_every_value_and_none_besides(self):
        self.assertEqual(closed.covering("t", ("a", "b"), {"a": 1, "b": 2}), {"a": 1, "b": 2})
        with self.assertRaisesRegex(TypeError, "t: no row for b"):
            closed.covering("t", ("a", "b"), {"a": 1})
        with self.assertRaisesRegex(TypeError, "unknown c"):
            closed.covering("t", ("a",), {"a": 1, "c": 2})


if __name__ == "__main__":
    unittest.main()
