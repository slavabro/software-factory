"""A run's id is unique by construction: the store names it under the write lock that records it (`<flow>-<UTC
second>-<n>`, n the next number of that flow in that second), so runs of one flow started in the same second, at once,
from many threads or processes, never share an id. No clock or randomness is patched: the store alone decides."""

import collections
import os
import re
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import runlog  # noqa: E402

RUNS = 1200  # from 8 threads at once: many share a second (the test checks that they did); by chance, some collide


def started(n: int) -> str:
    if n % 2:  # both ways a run is recorded: started, and refused (skipped)
        return runlog.refused("p", "ship", target="task", subject=str(n), who="t", trigger="event", says="busy").id
    return runlog.start("p", "/", "ship", target="task", subject=str(n), who="t", parallel=True).id


class RunIds(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(Path(self.tmp.name) / "runs.db")})
        env.start()
        self.addCleanup(env.stop)
        runlog.connect().close()  # the store exists, as on any machine that has run something: the ids are the subject

    def test_runs_of_one_flow_started_at_once_in_the_same_second_never_share_an_id(self):
        with ThreadPoolExecutor(8) as pool:
            ids = list(pool.map(started, range(RUNS)))
        self.assertEqual(len(set(ids)), RUNS)
        seconds = collections.Counter(i.rsplit("-", 1)[0] for i in ids)
        self.assertGreater(max(seconds.values()), 1)  # some did share a second: the case the test is about
        for i in ids:
            self.assertRegex(i, r"^ship-\d{8}-\d{6}-[0-9a-f]{4,}$")  # the readable shape a person and a branch see

    def test_the_number_is_the_next_one_of_that_flow_in_that_second(self):
        ids = [started(2 * k) for k in range(5)]
        by_second = collections.defaultdict(list)
        for i in ids:
            stamp, n = i.rsplit("-", 1)
            by_second[stamp].append(int(n, 16))
        for numbers in by_second.values():
            self.assertEqual(numbers, list(range(numbers[0], numbers[0] + len(numbers))))
            self.assertEqual(numbers[0], 0)
        other = runlog.start("p", "/", "land", target="task", subject="x", who="t", parallel=True).id
        self.assertTrue(re.fullmatch(r"land-\d{8}-\d{6}-0000", other), other)  # another flow counts on its own


if __name__ == "__main__":
    unittest.main()
