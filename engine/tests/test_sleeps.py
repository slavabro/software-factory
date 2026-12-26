"""One record of the machine's sleeps, from the OS's own record (engine/sleeps.py): every question about sleep reads it,
and no step keeps evidence of its own."""

from __future__ import annotations

import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import isolation
from engine import sleeps
from engine.factory import hostos

ENGINE = Path(__file__).resolve().parents[1] / "engine"


class RecordTest(unittest.TestCase):
    def setUp(self) -> None:
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.addCleanup(isolation.SLEPT.clear)
        self.state = Path(state.name)

    def test_a_sleep_is_kept_once_whoever_reads_it_and_with_why_a_hold_may_not_have_held_it(self) -> None:
        one, two = sleeps.Record(self.state, 30), sleeps.Record(self.state, 30)  # two workers on one machine
        self.assertIsNone(one.tick())
        now = time.time()
        isolation.slept(now - 600, now - 60)
        with mock.patch.object(sleeps.process, "sleeps_anyway", return_value="on battery"):
            seen = one.tick()
            self.assertIsNone(two.tick())  # the same sleep: in the record once
            self.assertIsNone(one.tick())
        self.assertEqual((seen.seconds, seen.power), (540, "on battery"))
        self.assertEqual(len(self.state.joinpath(sleeps.NAME).read_text().splitlines()), 1)

    def test_what_slept_between_two_times_is_read_after_the_os_is_read_again(self) -> None:
        record, now = sleeps.Record(self.state, 30), time.time()
        start = now - 3600
        isolation.slept(now - 600, now - 60)  # not yet read by anyone: the reader reads it first
        self.assertAlmostEqual(record.slept(start, now), 540, places=3)
        self.assertAlmostEqual(record.slept(now - 300, now), 240, places=3)  # only the part inside
        self.assertEqual(record.slept(now - 30, now), 0)
        self.assertEqual(record.between(now - 7200, now - 3600), [])

    def test_where_the_os_keeps_only_a_count_the_sleep_lies_between_two_readings(self) -> None:
        record = sleeps.Record(self.state, 30)
        with mock.patch.object(hostos, "last_sleep", return_value=hostos.LastSleep("boot:1")), \
                mock.patch.object(sleeps.time, "time", return_value=1000.0):
            self.assertIsNotNone(record.tick())  # the first reading: when it began is not known, so at the reading
        with mock.patch.object(hostos, "last_sleep", return_value=hostos.LastSleep("boot:2")), \
                mock.patch.object(sleeps.time, "time", return_value=2000.0):
            seen = record.tick()
        self.assertEqual((seen.began, seen.ended), (1000.0, 2000.0))

    def test_an_os_with_no_record_says_whether_it_slept_is_unknown_and_nothing_is_guessed(self) -> None:
        record = sleeps.Record(self.state, 30)
        with mock.patch.object(hostos, "knows_sleep", return_value=False), \
                mock.patch.object(hostos, "last_sleep", return_value=None):
            self.assertFalse(record.known)
            self.assertEqual(record.slept(time.time() - 3600), 0)
        self.assertFalse(self.state.joinpath(sleeps.NAME).exists())

    def test_a_line_cut_short_leaves_the_others_standing(self) -> None:
        record, now = sleeps.Record(self.state, 30), time.time()
        isolation.slept(now - 600, now - 60)
        record.tick()
        with open(self.state / sleeps.NAME, "a") as out:
            out.write('{"mark": "half')
        self.assertAlmostEqual(record.slept(now - 3600, now), 540, places=3)


    def test_a_sleep_older_than_the_retention_is_let_go_when_the_next_is_written(self) -> None:
        record, now = sleeps.Record(self.state, 30), time.time()
        day = 86400
        isolation.slept(now - 40 * day, now - 40 * day + 60)
        record.tick()
        isolation.slept(now - 10 * day, now - 10 * day + 60)
        record.tick()
        self.assertEqual(len(self.state.joinpath(sleeps.NAME).read_text().splitlines()), 1)  # only the newer one
        self.assertAlmostEqual(record.slept(now - 11 * day, now), 60, places=3)


class NoEvidenceOfItsOwnTest(unittest.TestCase):
    def test_no_activity_keeps_sleep_evidence_of_its_own_and_one_module_reads_the_os(self) -> None:
        """A sleep is the machine's: no step writes a marker, carries clock readings in its heartbeat or reads the
        OS's record itself. engine/sleeps.py keeps the record; the holder (engine/awake.py) is the one that wakes."""
        for path in sorted(ENGINE.rglob("*.py")):
            rel, text = path.relative_to(ENGINE).as_posix(), path.read_text()
            if rel != "sleeps.py":
                self.assertIsNone(re.search(r"\blast_sleep\b|\bprocess\.sleeps_anyway\b", text), rel)
            if rel not in ("awake.py", "process.py"):
                self.assertIsNone(re.search(r"\bwake_up\b", text), rel)
            if rel.startswith(("activities/", "workflows/")) or rel == "models.py":
                self.assertIsNone(re.search(r"SleepWatch|\"\.slept\"|\"(mono|wall|slept|awake)\"|heartbeat:", text), rel)


if __name__ == "__main__":
    unittest.main()
