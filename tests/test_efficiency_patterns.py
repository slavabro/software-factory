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


def found(detector, department, session, usd, count=1, items=(), seconds=0.0):
    return Finding(detector, "shop", department, session, usd, int(usd * 1000), count, f"{detector} in {session}",
                   items=list(items), seconds=seconds)


def report(findings, errors=()):
    return Report("2026-12-18", "repo", 40, 3, 6, 120.0, 9_000_000, 0.8, findings, [], [], errors=list(errors))


class Patterns(unittest.TestCase):
    def show(self, session):
        return f"timeline of {session}"

    def test_findings_group_by_owner_and_detector_and_rank_by_time_lost_then_recurrence_never_by_dollars(self):
        made = efficiency.patterns(report([
            found("repeat-read", "Engineering", "s1", 2.0, items=["a.py"], seconds=120),
            found("repeat-read", "Engineering", "s2", 3.0, items=["a.py", "b.py"], seconds=60),
            found("polling", "Release", "s3", 9.0, seconds=30),  # the most $, the least time: ranked by time
            found("permission-prompts", "Direct", "s5", 0.0, count=12, seconds=600),
            found("big-read", "Engineering", "s4", 0.5),
            found("big-read", "Engineering", "s6", 0.5),
        ]), max_tasks=3, show=self.show)
        top = made["patterns"]
        self.assertEqual([(p["department"], p["detector"]) for p in top],
                         [("Direct", "permission-prompts"), ("Engineering", "repeat-read"), ("Release", "polling")])
        second = top[1]
        self.assertEqual((second["seconds"], second["usd"], second["sessions"], second["items"], second["lost"]),
                         (180, 5.0, ["s1", "s2"], ["a.py", "b.py"], "repeated"))  # its worst: the most time
        self.assertEqual(top[0]["lost"], "wait")
        first = second  # the worst session of a pattern is the one that lost the most time
        self.assertEqual(first["worst"], {"session": "s1", "timeline": "timeline of s1"})
        self.assertIn("read once", first["fix"])
        self.assertEqual(made["left"], 1)  # big-read: no time measured; beyond max_tasks, said for the next run
        later = made["later"]  # folded, not cut: each one kept on a line, without the worst session's timeline
        self.assertEqual([(p["department"], p["detector"], p["sessions"]) for p in later],
                         [("Engineering", "big-read", ["s4", "s6"])])
        self.assertNotIn("worst", later[0])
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
        made = efficiency.patterns(report([found("polling", "Release", "s3", 4.0, seconds=300),
                                           found("big-read", "Engineering", "s4", 0.5)]), max_tasks=1, show=self.show)
        summary = efficiency.write_patterns(made, out)
        self.assertEqual(json.loads((out / "patterns.json").read_text())["patterns"][0]["detector"], "polling")
        text = (out / "patterns.md").read_text()
        for said in ("# Efficiency patterns", "since 2026-12-18", "Release", "polling", "timeline of s3",
                     "Time at stake: 5 min (wait)", "$4.00", "Left for the next run", "Engineering: big-read"):
            self.assertIn(said, text)
        self.assertIn("1 pattern", summary)


class TimeAtStake(unittest.TestCase):
    def test_a_call_is_charged_the_time_until_the_next_request_shared_with_the_calls_made_beside_it(self):
        from sfactory.efficiency import Call, Session, Turn
        s = Session("s", "p", turns=[Turn(0.0, "m", n_tools=2), Turn(100.0, "m", n_tools=1), Turn(130.0, "m")],
                    calls=[Call("a", "Bash", 10.0, 0, "k"), Call("b", "Bash", 10.0, 0, "k2"),
                           Call("c", "Bash", 105.0, 1, "k3", sleep=60.0)])
        self.assertEqual([efficiency.call_seconds(s, c) for c in s.calls], [45.0, 45.0, 60.0])  # sleep: at least
        self.assertEqual(efficiency._sum(s, s.calls)[2], 150.0)

    def test_each_detector_names_its_class_of_time_lost_where_one_applies(self):
        self.assertEqual({d: efficiency.LOST_CLASS.get(d, "") for d in ("repeat-call", "retry-unchanged", "polling",
                                                                         "permission-prompts", "big-read")},
                         {"repeat-call": "repeated", "retry-unchanged": "failed", "polling": "wait",
                          "permission-prompts": "wait", "big-read": ""})


class TheFlow(unittest.TestCase):
    def test_code_finds_the_patterns_first_and_a_quiet_week_ends_before_the_agent(self):
        steps = sdlc.shipped("efficiency")["steps"]
        self.assertEqual([(s["id"], s["block"]) for s in steps[:2]],
                         [("patterns", "factory:efficiency-patterns"), ("efficiency", "factory:efficiency")])
        self.assertEqual(steps[0]["exits"], {"nothing": "end"})
        self.assertEqual(steps[1]["inputs"]["patterns"], {"from": "patterns", "file": "patterns.md"})


if __name__ == "__main__":
    unittest.main()
