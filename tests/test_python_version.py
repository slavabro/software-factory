"""The factory supports one Python: `.python-version` owns it; every place that states it must agree."""
import re
import unittest
from pathlib import Path

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)

ROOT = Path(__file__).resolve().parent.parent


class OnePythonTest(unittest.TestCase):
    def setUp(self):
        self.version = (ROOT / ".python-version").read_text().strip()

    def test_packages_require_exactly_it(self):
        for name in ("pyproject.toml", "runtime/pyproject.toml", "engine/pyproject.toml"):
            self.assertIn(f'requires-python = "=={self.version}.*"', (ROOT / name).read_text(), name)

    def test_action_installs_it(self):
        self.assertIn(f'python-version: "{self.version}"', (ROOT / "action.yml").read_text())

    def test_ci_reads_it_and_has_no_python_matrix(self):
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        self.assertNotIn("matrix.python", ci)
        self.assertEqual(len(re.findall(r"python-version-file: \.python-version", ci)), ci.count("setup-python@"))

    def test_install_checks_it(self):
        self.assertIn(".python-version", (ROOT / "install.sh").read_text())


if __name__ == "__main__":
    unittest.main()
