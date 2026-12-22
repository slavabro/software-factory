"""Where a discussion opens (sfactory/terminals.py, engine.toml `discuss_in`): every opener passes the same contract,
through a recorded runner; no window is opened and no tool is run.
Run: python3 -m unittest discover -s tests"""

import contextlib
import shlex
import sys
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import hostos, terminals  # noqa: E402

FOLDER = Path("/work/the run's tree")  # a space and a quote: both must reach the shell as they are
ARGV = ["factory", "engine", "flow", "discuss", "run-7"]


class Recorded:
    def __init__(self, code: int = 0):
        self.calls, self.code = [], code

    def __call__(self, argv):
        self.calls.append(argv)
        return self.code, "" if self.code == 0 else "said no"


@contextlib.contextmanager
def tools(found: bool):
    """Every tool an opener looks for is there (or none is), on an OS with a terminal."""
    where = (lambda t: f"/bin/{t}") if found else (lambda t: None)
    with mock.patch.object(hostos, "PLATFORM", "linux"), mock.patch.object(hostos.shutil, "which", where), \
            mock.patch.object(hostos, "find_tool", where):
        yield


class OpenerContractTest(unittest.TestCase):
    def test_every_opener_opens_the_command_in_its_folder(self):
        for where in terminals.OPENERS:
            with self.subTest(where), tools(True):
                run = Recorded()
                self.assertTrue(terminals.open_in(where, FOLDER, ARGV, "Discuss: run-7", run))
                self.assertEqual(len(run.calls), 1)
                line = next(a for a in run.calls[0] if a.startswith("cd "))
                self.assertEqual(shlex.split(line), ["cd", str(FOLDER), "&&", *ARGV])

    def test_an_opener_whose_tool_is_missing_opens_nothing_and_says_so(self):
        for where in terminals.OPENERS:
            with self.subTest(where), tools(False):
                run = Recorded()
                self.assertFalse(terminals.open_in(where, FOLDER, ARGV, "Discuss: run-7", run))
                self.assertEqual(run.calls, [])

    def test_an_opener_whose_command_failed_says_so(self):
        for where in terminals.OPENERS:
            with self.subTest(where), tools(True):
                self.assertFalse(terminals.open_in(where, FOLDER, ARGV, "Discuss: run-7", Recorded(code=1)))


if __name__ == "__main__":
    unittest.main()
