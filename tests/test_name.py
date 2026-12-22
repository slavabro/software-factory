"""The project is named Solo: its old name stays gone."""
import subprocess
import unittest
from pathlib import Path

import isolation  # noqa: F401 — every test module takes it (tests/isolation.py)

ROOT = Path(__file__).resolve().parents[1]


class OldName(unittest.TestCase):
    def test_no_tracked_file_uses_it(self):
        found = subprocess.run(["git", "grep", "-IlE", "[Ss]oftware[-_ ]?[Ff]actory|[Ff]actory " + "Desk"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(found.stdout, "")
