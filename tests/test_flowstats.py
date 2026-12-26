"""The flow figures' model (sfactory/flowstats.py): every figure worked out by hand from runs built in memory with
fixed timestamps; no store.
Run: python3 -m unittest discover -s tests"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import flowstats, runlog, sdlc  # noqa: E402

BASE = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
KINDS = {"build": "agent", "approve": "human"}


def ts(seconds: float) -> str:
    return (BASE + dt.timedelta(seconds=seconds)).isoformat(timespec="microseconds")


def step(seq: int, name: str, begun: float, ended: float | None, result: str | None, *, person: bool = False,
         auto: bool = False) -> runlog.StepRow:
    return runlog.StepRow(seq=seq, step=name, attempt=1, begun=ts(begun), ended=None if ended is None else ts(ended),
                          result=result, person=person, auto=auto, who="desk" if person else "")


def run(rid: str, start: float, end: float | None, result: str | None, steps: list[runlog.StepRow],
        project: str = "p") -> runlog.Run:
    return runlog.Run(id=rid, project=project, root="", process="flow", target="project", subject="", who="desk",
                      session="", executor="engine", billing="plan", started=ts(start),
                      ended=None if end is None else ts(end), result=result, steps=steps)


def fixture() -> list[runlog.Run]:
    """Every case at once: a retry, a failure, an interrupted attempt, an auto-approval, a step the plan no longer has
    (with a `changes` answer), a refused start and an open run."""
    return [
        run("r1", 0, 1000, "ok", [step(1, "build", 0, 60, "ok"),
                                  step(2, "approve", 60, 160, "approved", person=True)]),
        run("r2", 2000, 3500, "ok", [step(1, "build", 2000, 2120, "failed"), step(2, "build", 2120, 2240, "ok"),
                                     step(3, "approve", 2240, 2540, "changes", person=True),
                                     step(4, "approve", 2540, 2600, "approved", person=True)]),
        run("r3", 4000, 5000, "failed", [step(1, "build", 4000, 4050, "interrupted"),
                                         step(2, "build", 4050, 4650, "failed")]),
        run("r4", 6000, 6100, "stopped", [step(1, "approve", 6000, 6001, "approved", auto=True),
                                          step(2, "gone", 6001, 6050, "changes", person=True)]),
        run("r5", 7000, 7000, "skipped", []),
        run("r6", 8000, None, None, [step(1, "build", 8000, 8030, "ok"), step(2, "approve", 8030, None, None)]),
    ]


class MeasureTest(unittest.TestCase):
    def test_median_slowest_and_wait(self) -> None:
        runs = [run("a", 0, 1000, "ok", [step(1, "build", 0, 60, "ok"), step(2, "approve", 60, 160, "approved", person=True)]),
                run("b", 2000, 3000, "ok", [step(1, "build", 2000, 2120, "ok"),
                                            step(2, "approve", 2120, 2420, "approved", person=True)]),
                run("c", 4000, 5000, "ok", [step(1, "build", 4000, 4600, "ok")])]
        times = flowstats.measure(runs, KINDS, {})
        build, approve = times.steps["build"], times.steps["approve"]
        self.assertEqual(build.median_took, 120)
        self.assertEqual(build.slowest, flowstats.Span(600, "c"))
        self.assertEqual(approve.median_wait, 200)
        self.assertEqual(approve.took, ())  # a person's step has waits, not work time
        self.assertEqual(times.median_wall, 1000)

    def test_finish_share_counts_ended_ok(self) -> None:
        runs = ([run(f"ok{i}", i, i + 10, "ok", []) for i in range(10)]
                + [run(f"f{i}", i, i + 10, "failed", []) for i in range(11)]
                + [run(f"s{i}", i, i + 10, "stopped", []) for i in range(2)]
                + [run("open", 0, None, None, []), run("refused", 0, 0, "skipped", [])])
        times = flowstats.measure(runs, KINDS, {})
        self.assertEqual((times.finished, times.ended, times.started), (10, 23, 24))
        self.assertAlmostEqual(times.finish_share or 0, 10 / 23)

    def test_sent_back_is_persons_answers_only(self) -> None:
        steps = ([step(i + 1, "approve", 0, 1, "changes", person=True) for i in range(13)]
                 + [step(14 + i, "approve", 0, 1, "approved", person=True) for i in range(22)]
                 + [step(40, "approve", 0, 1, "approved", auto=True)])
        times = flowstats.measure([run("a", 0, 10, "ok", steps)], KINDS, {})
        self.assertEqual(times.steps["approve"].answered, 35)
        self.assertAlmostEqual(times.sent_back_share or 0, 13 / 35)
        self.assertAlmostEqual(times.steps["approve"].sent_back_share or 0, 13 / 35)

    def test_failed_and_retried_shares(self) -> None:
        runs = [run("a", 0, 500, "ok", [step(1, "build", 0, 10, "failed"), step(2, "build", 10, 20, "ok")]),
                run("b", 600, 700, "ok", [step(1, "build", 600, 610, "ok")])]
        build = flowstats.measure(runs, KINDS, {}).steps["build"]
        self.assertEqual((build.attempts, build.failed, build.runs, build.retried), (3, 1, 2, 1))
        self.assertAlmostEqual(build.failed_share or 0, 1 / 3)
        self.assertEqual(build.retried_share, 0.5)

    def test_interrupted_attempt_has_no_time(self) -> None:
        runs = [run("a", 0, 500, "ok", [step(1, "build", 0, 300, "interrupted"), step(2, "build", 300, 330, "ok")])]
        build = flowstats.measure(runs, KINDS, {}).steps["build"]
        self.assertEqual(build.took, (flowstats.Span(30, "a"),))
        self.assertEqual(build.attempts, 2)

    def test_unknown_is_none(self) -> None:
        times = flowstats.measure([], KINDS, {})
        for value in (times.median_wall, times.finish_share, times.sent_back_share):
            self.assertIsNone(value)
        for t in times.steps.values():
            for value in (t.median_took, t.slowest, t.median_wait, t.failed_share, t.retried_share, t.sent_back_share):
                self.assertIsNone(value)
        for m in flowstats.METRICS:
            self.assertIsNone(m.value(times if not m.step else times.steps["build"]))

    def test_sum_keeps_samples(self) -> None:
        one = flowstats.measure([run("a", 0, 100, "ok", [step(1, "build", 0, 10, "failed"),
                                                         step(2, "build", 10, 20, "ok")])], KINDS, {("a", 1): "boom"})
        two = flowstats.measure([run("b", 500, 800, "ok", [step(1, "build", 500, 600, "ok")], project="q"),
                                 run("c", 900, 1100, "ok", [step(1, "build", 900, 920, "failed"),
                                                            step(2, "build", 920, 1020, "ok")], project="q")],
                                KINDS, {})
        both = one + two
        self.assertEqual(both.median_wall, 200)  # of 100, 200, 300: a median of medians would be (100 + 250) / 2
        self.assertEqual(both.steps["build"].median_took, 20)  # of 10, 10, 100, 20, 100 (a failed attempt took time too)
        self.assertEqual((both.started, both.finished), (3, 3))
        self.assertEqual([(w.project, w.run) for w in both.steps["build"].whys], [("q", "c"), ("p", "a")])
        self.assertEqual(both.kinds, KINDS)

    def test_whys_carry_the_words(self) -> None:
        runs = [run("a", 0, 100, "failed", [step(1, "build", 0, 10, "failed")]),
                run("b", 200, 300, "failed", [step(1, "build", 200, 210, "failed")])]
        whys = flowstats.measure(runs, KINDS, {("a", 1): "the tests did not pass"}).steps["build"].whys
        self.assertEqual([(w.run, w.text) for w in whys], [("b", ""), ("a", "the tests did not pass")])
        self.assertEqual(whys[0].result, "failed")


class FindingTest(unittest.TestCase):
    def test_finding_names_top_step_and_says_how_many_runs_it_rests_on(self) -> None:
        def finished(rid: str, start: float, build: float, wait: float) -> runlog.Run:
            return run(rid, start, start + build + wait, "ok", [
                step(1, "build", start, start + build, "ok"),
                step(2, "approve", start + build, start + build + wait, "approved", person=True)])

        two = [finished("a", 0, 1200, 800), finished("b", 5000, 1200, 800)]
        few = flowstats.finding(flowstats.measure(two, KINDS, {}), KINDS)
        assert few is not None
        self.assertEqual((few.step, few.runs), ("build", 2))  # however few: the page says how many
        runs = [*two, finished("c", 10000, 1200, 800), run("d", 20000, 20100, "failed", [])]
        found = flowstats.finding(flowstats.measure(runs, KINDS, {}), KINDS)
        assert found is not None
        # step time: build 3 × 1200 = 3600, waits 3 × 800 = 2400, of 6000
        self.assertEqual((found.step, found.kind, found.runs), ("build", "agent", 4))
        self.assertAlmostEqual(found.share, 0.6)
        self.assertAlmostEqual(found.waiting, 0.4)
        bare = [run(rid, i * 10, i * 10 + 5, "ok", []) for i, rid in enumerate("xyz")]
        self.assertIsNone(flowstats.finding(flowstats.measure(bare, KINDS, {}), KINDS))


class MetricsTest(unittest.TestCase):
    def test_metrics_contract(self) -> None:
        self.assertEqual(flowstats.KINDS, sdlc.KINDS)
        self.assertEqual(len(flowstats.BY_KEY), len(flowstats.METRICS))
        empty = flowstats.measure([], KINDS, {})
        filled = flowstats.measure(fixture(), KINDS, {("r3", 2): "boom"})
        for m in flowstats.METRICS:
            with self.subTest(m.key):
                self.assertIn(m.unit, ("seconds", "share"))
                self.assertLessEqual(set(m.kinds), set(flowstats.KINDS))
                for times in (empty, filled):
                    level = times.steps["build" if "agent" in m.kinds else "approve"] if m.step else times
                    self.assertIsInstance(m.backing(level), int)
                    value = m.value(level)
                    self.assertTrue(value is None or isinstance(value, (int, float)))
                    self.assertIsInstance(m.behind(fixture()[0], "build", level), bool)
        for kind in flowstats.KINDS:
            self.assertTrue(flowstats.of_kind(kind), kind)
        self.assertEqual(set(flowstats.summary(filled, step=False)), {m.key for m in flowstats.METRICS if not m.step})
        self.assertEqual(set(flowstats.summary(filled.steps["build"], step=True)),
                         {m.key for m in flowstats.METRICS if m.step})
        for data in (filled.as_dict(), filled.steps["build"].as_dict(), filled.steps["approve"].as_dict()):
            json.dumps(data)  # plain data
            self.assertFalse({"waits", "walls"} & set(data))
            # every figure (`took` too) is its value and backing, never the samples
            self.assertTrue(all(set(v) == {"value", "backing"} for k, v in data.items() if k not in ("answers", "whys")))
        self.assertEqual(filled.steps["build"].as_dict()["whys"][0]["project"], "p")
        behind = flowstats.runs_behind(flowstats.BY_KEY["took"], fixture(), "build", filled.steps["build"])
        self.assertEqual([r.id for r in behind], ["r6", "r3", "r2", "r1"])

    def test_runs_behind_agree_with_measure(self) -> None:
        runs = fixture()
        times = flowstats.measure(runs, KINDS, {})
        build, approve = times.steps["build"], times.steps["approve"]
        # worked by hand from `fixture`
        self.assertEqual((times.started, times.ended, times.finished), (5, 4, 2))
        self.assertEqual((build.runs, build.attempts, build.failed, build.retried), (4, 6, 2, 2))
        self.assertEqual(sorted(s.seconds for s in build.took), [30, 60, 120, 120, 600])
        self.assertEqual(build.slowest, flowstats.Span(600, "r3"))
        self.assertEqual((approve.runs, approve.answers), (4, {"approved": 2, "changes": 1}))
        self.assertEqual(sorted(s.seconds for s in approve.waits), [60, 100, 300])
        self.assertAlmostEqual(times.sent_back_share or 0, 1 / 3)  # the step the plan no longer has counts no answer
        expected = {"wall": ({"r1", "r2"}, ""), "finish": ({"r3", "r4"}, ""), "sent-back": ({"r2"}, ""),
                    "took": ({"r1", "r2", "r3", "r6"}, "build"), "slowest": ({"r3"}, "build"),
                    "failed": ({"r2", "r3"}, "build"), "retried": ({"r2", "r3"}, "build"),
                    "wait": ({"r1", "r2"}, "approve"), "step-sent-back": ({"r2"}, "approve")}
        self.assertLessEqual(set(flowstats.BY_KEY), set(expected))  # every figure worked by hand here
        for key, (ids, name) in expected.items():
            with self.subTest(key):
                m = flowstats.BY_KEY[key]
                level = times.steps[name] if name else times
                self.assertEqual({r.id for r in flowstats.runs_behind(m, runs, name, level)}, ids)
        # the counts each list stands for
        self.assertEqual(len({s.run for s in build.took}), 4)
        self.assertEqual(times.ended - times.finished, 2)
        self.assertEqual(build.retried, 2)


if __name__ == "__main__":
    unittest.main()
