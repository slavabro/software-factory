"""Runs a unittest suite in a process of its own: `python -P unitrunner.py list|run SPEC.json` (sfactory/ci/suites.py starts it).

A project's tests may do their setup when they are *imported* (the engine's point the engine's own state folders at a temp
dir, so no test can touch the real settings, and it must happen before anything imports the code that reads them). So a
suite is never discovered or run inside the factory's process, which has imported modules of its own; it runs here, in a
clean interpreter started in the suite's folder, exactly as `python -m unittest discover` would be. This file imports
nothing of the factory (it is started with `-P`, so its own folder is not on the path either): the suite sees only itself.

SPEC.json: {"workdir", "start", "top", "out", "units": [...]}; the answer is written to `out` (stdout is the tests').
"""

from __future__ import annotations

import json
import os
import sys
import time
import unittest
from pathlib import Path


def tests_of(suite: unittest.TestSuite):  # type: ignore[no-untyped-def]
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from tests_of(item)
        else:
            yield item


def unit_of(test: unittest.TestCase) -> str:
    cls = type(test)
    return f"{cls.__module__}.{cls.__qualname__}"


class Timed(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        super().__init__(*args, **kwargs)
        self.spent: dict[str, float] = {}
        self._began = 0.0

    def startTest(self, test):  # type: ignore[no-untyped-def]
        self._began = time.monotonic()
        super().startTest(test)

    def stopTest(self, test):  # type: ignore[no-untyped-def]
        super().stopTest(test)
        unit = unit_of(test)
        self.spent[unit] = self.spent.get(unit, 0.0) + time.monotonic() - self._began


def discover(spec: dict) -> unittest.TestSuite:  # type: ignore[type-arg]
    where = Path(spec["workdir"]).resolve()
    os.chdir(where)  # the project's tests read paths from where they run
    top = (where / spec["top"]).resolve()
    sys.path.insert(0, str(top))
    return unittest.defaultTestLoader.discover(str((where / spec["start"]).resolve()), top_level_dir=str(top))


def main(argv: list[str]) -> int:
    what, spec = argv[0], json.loads(Path(argv[1]).read_text())
    suite = discover(spec)
    if what == "list":
        Path(spec["out"]).write_text(json.dumps({"units": sorted({unit_of(t) for t in tests_of(suite)})}))
        return 0
    wanted = set(spec["units"])
    result = unittest.TextTestRunner(verbosity=2, resultclass=Timed).run(
        unittest.TestSuite(t for t in tests_of(suite) if unit_of(t) in wanted))
    code = 0 if result.wasSuccessful() else 1
    Path(spec["out"]).write_text(json.dumps({"code": code, "seconds": result.spent}))  # type: ignore[attr-defined]
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
