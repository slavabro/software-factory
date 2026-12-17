"""What the engine starts runs the engine's own code: loading it pins the process tree (FACTORY_CODE)."""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

from engine.factory import PLUGIN, install

ROOT = Path(__file__).resolve().parents[2]


class PinTest(unittest.TestCase):
    def test_a_command_the_engine_starts_runs_its_code(self):
        self.assertEqual(os.environ[install.CODE_VAR], str(PLUGIN))
        probe = "import sfactory; print(sfactory.__file__)"
        hook = subprocess.run(["sh", "-c", f'PYTHONPATH="${{{install.CODE_VAR}}}" python3 -c "{probe}"'],
                              capture_output=True, text=True, check=True)
        self.assertEqual(Path(hook.stdout.strip()).parents[1], PLUGIN)
        done = subprocess.run([str(ROOT / "home/bin/factory"), "--help"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
