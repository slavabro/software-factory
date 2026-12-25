"""REVIEW.md's file lists are drawn from the design's Files table by code (designscope.review_lists), after every
step that writes the design (`factory task step review-files`): the agent writes the prose, never the lists.
Run: python3 -m unittest discover -s tests -p 'test_review_files.py'"""

import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import designscope  # noqa: E402
from test_designcheck import whole  # noqa: E402

REVIEW = """# Review: #7 — x

**Design:** [design.md](design.md)

## What This Does

It does a thing.

## Modified Files

- `stale.py`
  An agent's copy, out of date.

Totals: 0 new, 1 modified

## Key Decisions

- Why? Because.
"""


class TheLists(unittest.TestCase):
    def rows(self) -> list[designscope.Row]:
        text = whole(("app.py", "lib/new.py", "old.py"))
        text = text.replace("| `lib/new.py` | Modify | why |", "| `lib/new.py` | Create | The new reader. |")
        text = text.replace("| `old.py` | Modify | why |", "| `old.py` | Delete | Nothing reads it now. |")
        return designscope.table(text)[0]

    def test_the_lists_are_the_tables_rows_by_action_with_their_totals(self):
        self.assertEqual(designscope.review_lists(self.rows()),
                         "## New Files\n\n- `lib/new.py`\n  The new reader.\n\n"
                         "## Modified Files\n\n- `app.py`\n  why\n\n"
                         "## Deleted Files\n\n- `old.py`\n  Nothing reads it now.\n\n"
                         "Totals: 1 new, 1 modified, 1 deleted\n")

    def test_they_replace_the_old_lists_in_place_and_keep_the_prose(self):
        drawn = designscope.with_lists(REVIEW, designscope.review_lists(self.rows()))
        self.assertNotIn("stale.py", drawn)
        self.assertIn("It does a thing.\n\n## New Files", drawn)
        self.assertIn("Totals: 1 new, 1 modified, 1 deleted\n\n## Key Decisions", drawn)
        self.assertEqual(designscope.with_lists(drawn, designscope.review_lists(self.rows())), drawn)  # once


if __name__ == "__main__":
    unittest.main()
