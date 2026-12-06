"""Every Temporal test server in this repo's tests starts through `factory_runtime.testing` (`local_env`,
`time_skipping_env`), which stops it however its test run ends; a direct SDK start would outlive a killed run."""

from __future__ import annotations

import re
import unittest
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRECT = re.compile(r"WorkflowEnvironment\s*\.\s*start_(local|time_skipping)\s*\(")
KIT = ROOT / "runtime" / "factory_runtime" / "testing" / "servers.py"  # the one place that may


class TestServersKitTest(unittest.TestCase):
    def test_no_test_starts_a_temporal_server_around_the_kit(self):
        found = [f"{path.relative_to(ROOT)}:{text[:m.start()].count(chr(10)) + 1}"
                 for path in sorted((ROOT / "runtime").rglob("*.py")) + sorted((ROOT / "engine").rglob("*.py"))
                 if path != KIT and ".venv" not in path.parts
                 for text in [path.read_text(errors="replace")] for m in DIRECT.finditer(text)]
        self.assertEqual(found, [], "start it with factory_runtime.testing.local_env / time_skipping_env")


if __name__ == "__main__":
    unittest.main()
