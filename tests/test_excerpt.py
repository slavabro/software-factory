"""The part of a long output a reader is told (sfactory/excerpt.py): what names a failure first, then the end, and
how much there was and where the whole is."""

import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
from sfactory import excerpt  # noqa: E402


class Excerpt(unittest.TestCase):
    def test_an_output_that_fits_is_told_whole_with_no_note(self):
        self.assertEqual(excerpt.excerpt("a\nb\nc", 3, "/log.txt"), "a\nb\nc")

    def test_a_long_output_is_its_end_and_says_how_much_and_where_the_whole_is(self):
        text = "\n".join(f"line {n}" for n in range(100))
        got = excerpt.excerpt(text, 10, "/runs/x/log.txt")
        self.assertEqual(got.splitlines()[0], "(last 10 of 100 lines; whole: /runs/x/log.txt)")
        self.assertEqual(got.splitlines()[1:], [f"line {n}" for n in range(90, 100)])
        self.assertEqual(excerpt.excerpt(text, 10).splitlines()[0], "(last 10 of 100 lines)")

    def test_the_lines_that_name_a_failure_come_first_then_the_end(self):
        lines = [f"noise {n}" for n in range(200)]
        lines[12] = "FAIL: test_total (tests.test_money.Totals)"  # unittest
        lines[40] = "FAILED tests/test_cart.py::test_add - AssertionError"  # pytest
        lines[41] = "--- FAIL: TestParse (0.00s)"  # go test
        lines[60] = "src/app.py:12: error: Incompatible return value type"  # mypy
        lines[70] = "Tests\tRun tests\t2026-12-01T10:00:00.0Z ##[error]Process completed with exit code 1."  # GitHub
        got = excerpt.excerpt("\n".join(lines), 8, "https://ci/1").splitlines()
        self.assertEqual(got[0], "(8 of 200 lines: the 5 that name a failure, then the last 3; whole: https://ci/1)")
        self.assertEqual(got[1:6], [lines[12], lines[40], lines[41], lines[60], lines[70]])
        self.assertEqual(got[6:], ["…", "noise 197", "noise 198", "noise 199"])

    def test_more_failures_than_room_keeps_the_first_ones_and_says_so(self):
        lines = [f"FAIL: test_{n} (t.T)" for n in range(30)]
        got = excerpt.excerpt("\n".join(lines), 5).splitlines()
        self.assertEqual(got[0], "(5 of 30 lines: the first 5 of the 30 that name a failure)")
        self.assertEqual(got[1:], lines[:5])


if __name__ == "__main__":
    unittest.main()
