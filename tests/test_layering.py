"""The layers keep to their own side (software-factory engineering rules): the factory's plugin is standard library only
and never reaches into the runtime, which ships apart from it and has its own dependencies."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "factory"
IMPORT = re.compile(r"^\s*(?:from|import)\s+factory_runtime\b", re.M)


class Layering(unittest.TestCase):
    def test_nothing_under_the_plugin_imports_the_runtime(self):
        found = [str(p.relative_to(PLUGIN)) for p in PLUGIN.rglob("*.py") if IMPORT.search(p.read_text())]
        self.assertEqual(found, [], "plugins/factory is standard library only: the runtime's OS facts are host.py's")


if __name__ == "__main__":
    unittest.main()
