"""A run's id is unique by construction: `<flow>-<UTC second>-<machine>-<n>`. The machine is its fleet id (unique in
the fleet), so two machines' runs never share one though their branches meet in one origin; n is the next number of
that flow in that second, named by the machine's run log under the write lock that records the run, so runs started
at once never share one either. And a run log is made whole before anyone opens it, so many first opens of a new file
at once all succeed. No clock or randomness is patched."""

import collections
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import engine, runlog  # noqa: E402

FACTORY = Path(__file__).resolve().parents[1] / "plugins" / "factory"

RUNS = 1200  # from 8 threads at once: many share a second (the test checks that they did); by chance, some collide


def started(n: int) -> str:
    if n % 2:  # both ways a run is recorded: started, and refused (skipped)
        return runlog.refused("p", "ship", target="task", subject=str(n), who="t", trigger="event", says="busy").id
    return runlog.start("p", "/", "ship", target="task", subject=str(n), who="t", parallel=True).id


class RunIds(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(Path(self.tmp.name) / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.machine = engine.machine_id()

    def test_runs_of_one_flow_started_at_once_in_the_same_second_never_share_an_id(self):
        with ThreadPoolExecutor(8) as pool:
            ids = list(pool.map(started, range(RUNS)))
        self.assertEqual(len(set(ids)), RUNS)
        seconds = collections.Counter(i.rsplit("-", 1)[0] for i in ids)
        self.assertGreater(max(seconds.values()), 1)  # some did share a second: the case the test is about
        for i in ids:  # the readable shape a person and a branch see
            self.assertRegex(i, rf"^ship-\d{{8}}-\d{{6}}-{re.escape(self.machine)}-[0-9a-f]{{4,}}$")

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
        self.assertTrue(re.fullmatch(rf"land-\d{{8}}-\d{{6}}-{re.escape(self.machine)}-0000", other), other)

    def test_many_first_opens_of_a_new_run_log_at_once_all_succeed(self):
        for k in range(20):  # each round a new file, opened by 16 threads released together
            with mock.patch.dict(os.environ, {"FACTORY_RUNS_DB": str(Path(self.tmp.name) / f"new-{k}.db")}):
                gate, failed = threading.Barrier(16), []

                def opens():
                    gate.wait()
                    try:
                        runlog.connect().close()
                    except Exception as e:  # noqa: BLE001 — any failure is the finding
                        failed.append(repr(e))
                threads = [threading.Thread(target=opens) for _ in range(16)]
                for th in threads:
                    th.start()
                for th in threads:
                    th.join()
                self.assertEqual(failed, [])
                self.assertEqual(runlog.connect().execute("PRAGMA journal_mode").fetchone()[0], "wal")


CHILD = """
import sys
from sfactory import runlog
sys.stdin.readline()  # go: both machines start together
for n in range(400):
    print(runlog.start("p", "/", "ship", target="task", subject=str(n), who="t", parallel=True).id)
"""


def together(homes: list[tuple[str, Path, Path]]) -> list[list[str]]:
    """The ids each child made: one per (machine, state folder, run log), all started together."""
    children = []
    for machine, state, log in homes:
        state.mkdir(exist_ok=True)
        (state / "engine.toml").write_text(f'machine = "{machine}"\n')
        env = {**os.environ, "PYTHONPATH": str(FACTORY), "FACTORY_ENGINE_CONFIG": str(state / "engine.toml"),
               "FACTORY_ENGINE_STATE": str(state), "FACTORY_RUNS_DB": str(log)}
        children.append(subprocess.Popen([sys.executable, "-c", CHILD], env=env, text=True,
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE))
    for child in children:
        child.stdin.write("go\n")
        child.stdin.flush()
    made = [child.communicate()[0].split() for child in children]
    assert [child.returncode for child in children] == [0] * len(children)
    return made


class ManyLogs(unittest.TestCase):
    def assert_apart(self, made: list[list[str]]) -> None:
        a, b = made
        self.assertEqual(len(set(a) | set(b)), len(a) + len(b))
        stamps = [{i.rsplit("-", 2)[0] for i in ids} for ids in made]
        self.assertTrue(stamps[0] & stamps[1])  # they did start runs in the same second: the case the test is about

    def test_two_machines_starting_one_flow_in_the_same_second_never_share_an_id(self):
        with tempfile.TemporaryDirectory() as tmp:  # each its own engine.toml and run log, as two machines are
            made = together([(m, Path(tmp) / m, Path(tmp) / m / "runs.db") for m in ("mac-a", "mac-b")])
        self.assert_apart(made)
        self.assertTrue(all("-mac-a-" in i for i in made[0]) and all("-mac-b-" in i for i in made[1]))

    def test_two_run_logs_of_one_machine_in_the_same_second_never_share_an_id(self):
        """A run log's version change: the build still finishing on the old file and the new one, at once."""
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            made = together([("mac", state, state / "runs.v5.db"), ("mac", state, state / "runs.v6.db")])
        self.assert_apart(made)


if __name__ == "__main__":
    unittest.main()
