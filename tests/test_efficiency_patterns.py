"""The efficiency review's patterns, made by code from the scan (engineering rules §7): findings grouped by the
department that owns the fix and by detector, ranked by what they cost and how often they recur, capped at
`[efficiency] max_tasks`, each with its typical fix and the timeline of its worst session; a scan error is a finding
too. The agent confirms each cause and writes the exact fix.
Run: python3 -m unittest discover -s tests"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

from sfactory import efficiency, sdlc  # noqa: E402
from sfactory.efficiency import Finding, Report  # noqa: E402


def found(detector, department, session, usd, count=1, items=()):
    return Finding(detector, "shop", department, session, usd, int(usd * 1000), count, f"{detector} in {session}",
                   items=list(items))


def report(findings, errors=()):
    return Report("2026-12-18", "repo", 40, 3, 6, 120.0, 9_000_000, 0.8, findings, [], [], errors=list(errors))


class Patterns(unittest.TestCase):
    def show(self, session):
        return f"timeline of {session}"

    def test_findings_group_by_owner_and_detector_and_rank_by_cost_then_recurrence(self):
        made = efficiency.patterns(report([
            found("repeat-read", "Engineering", "s1", 2.0, items=["a.py"]),
            found("repeat-read", "Engineering", "s2", 3.0, items=["a.py", "b.py"]),
            found("polling", "Release", "s3", 4.0),
            found("big-read", "Engineering", "s4", 0.5),
            found("permission-prompts", "Direct", "s5", 0.0, count=12),
        ]), max_tasks=3, show=self.show)
        top = made["patterns"]
        self.assertEqual([(p["department"], p["detector"]) for p in top],
                         [("Engineering", "repeat-read"), ("Release", "polling"), ("Engineering", "big-read")])
        first = top[0]
        self.assertEqual((first["usd"], first["sessions"], first["items"]), (5.0, ["s2", "s1"], ["a.py", "b.py"]))
        self.assertEqual(first["worst"], {"session": "s2", "timeline": "timeline of s2"})
        self.assertIn("read once", first["fix"])
        self.assertEqual(made["left"], 1)  # beyond max_tasks: said, for the next run
        self.assertEqual(made["outcome"], "found")

    def test_a_scan_error_is_a_finding_of_its_own(self):
        made = efficiency.patterns(report([], errors=["runtime_usage: exit 1"]), max_tasks=5, show=self.show)
        self.assertEqual([(p["detector"], p["items"]) for p in made["patterns"]], [("scan-error", ["runtime_usage: exit 1"])])

    def test_nothing_found_ends_the_run_without_an_agent(self):
        self.assertEqual(efficiency.patterns(report([]), max_tasks=5, show=self.show)["outcome"], "nothing")

    def test_every_detector_has_its_typical_fix(self):
        self.assertEqual(set(efficiency.FIXES),
                         {d for d in efficiency.DETECTORS if not d.startswith("runtime-")} | {"runtime-*", "scan-error"})

    def test_the_step_writes_the_patterns_for_the_review(self):
        out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        made = efficiency.patterns(report([found("polling", "Release", "s3", 4.0)]), max_tasks=5, show=self.show)
        summary = efficiency.write_patterns(made, out)
        self.assertEqual(json.loads((out / "patterns.json").read_text())["patterns"][0]["detector"], "polling")
        text = (out / "patterns.md").read_text()
        for said in ("# Efficiency patterns", "since 2026-12-18", "Release", "polling", "timeline of s3"):
            self.assertIn(said, text)
        self.assertIn("1 pattern", summary)


class TheFlow(unittest.TestCase):
    def test_code_finds_the_patterns_first_and_a_quiet_week_ends_before_the_agent(self):
        steps = sdlc.shipped("efficiency")["steps"]
        self.assertEqual([(s["id"], s["block"]) for s in steps[:2]],
                         [("patterns", "factory:efficiency-patterns"), ("efficiency", "factory:efficiency")])
        self.assertEqual(steps[0]["exits"], {"nothing": "end"})
        self.assertEqual(steps[1]["inputs"]["patterns"], {"from": "patterns", "file": "patterns.md"})


if __name__ == "__main__":
    unittest.main()
