"""The line's limits and the stop rule (sfactory/limits.py, `[limits]` in config.py, the `limits` settings kind): each
setting with its default, its refusals and `factory config`; the reading over the last tasks, with known answers worked
out by hand; and `read` over a fixture repo and run store.
Run: python3 -m unittest discover -s tests"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import cli, config, limits, runlog, sdlc, settingskinds  # noqa: E402

from test_flow import git, make_project  # noqa: E402
from test_ruler import SHIP  # noqa: E402
from test_runlog import write_run  # noqa: E402

UNTIL = dt.datetime(2026, 12, 1, 1, 40, tzinfo=dt.timezone.utc)  # test_ruler's: a time is seconds before it
H = 3600
PLAN = [{"id": "build", "kind": "agent"}, {"id": "approve", "kind": "human"},
        {"id": "merge", "kind": "script", "touches": "deploy:merge"},
        {"id": "watch", "kind": "script", "block": "factory:verify"}]


def run(rid: str, subject: str, started: float, ended: float | None, result: str | None, *steps: tuple,
        process: str = "ship") -> runlog.Run:
    """A run on a task, its times in hours before UNTIL; a step: (id, begun, ended, result[, cause])."""
    def at(hours: float | None) -> str | None:
        return None if hours is None else (UNTIL - dt.timedelta(hours=hours)).isoformat(timespec="microseconds")

    out = runlog.Run(rid, "o/shop", "", process, "task", subject, "desk", "", "engine", "plan", at(started) or "",
                     at(ended), result)
    out.steps = [runlog.StepRow(n, st[0], 1, at(st[1]) or "", at(st[2]), st[3], cause=st[4] if len(st) > 4 else "")
                 for n, st in enumerate(steps, 1)]
    return out


class TheSettings(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def parse(self, text: str) -> config.Config:
        return config.parse(self.root, text, self.root / ".factory.toml", "o/shop")

    def test_each_limit_and_the_window_has_its_default_and_a_project_overrides_one(self) -> None:
        self.assertEqual(config.Limits(), config.Limits(window=20, lead_hours=8, open_hours=10, failed_percent=20,
                                                        repeated_percent=30, rollout_failed_percent=10))
        got = self.parse("[limits]\nwindow = 30\nopen_hours = 6\n").limits
        self.assertEqual((got.window, got.open_hours, got.lead_hours), (30, 6, 8))
        self.assertEqual(set(config.LIMIT_WORDS) | {"window"}, {f for f in config.SECTIONS["limits"]})

    def test_a_limit_that_is_no_whole_number_from_1_or_a_share_over_100_is_refused(self) -> None:
        for text, said in (("window = 0", "limits.window is a whole number of at least 1"),
                           ("failed_percent = 101", "limits.failed_percent .* at most 100"),
                           ("lead_hours = 7.5", "limits.lead_hours must be int"),
                           ("open_hours = true", "limits.open_hours must be int"),
                           ("open = 3", "unknown key limits.open")):
            with self.subTest(text), self.assertRaisesRegex(config.ConfigError, said):
                self.parse(f"[limits]\n{text}\n")

    def test_factory_config_shows_the_values_in_force(self) -> None:
        (self.root / ".factory.toml").write_text("[limits]\nrepeated_percent = 25\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.chdir(self.root):
            self.assertEqual(cli.main(["config"]), 0)
        self.assertEqual(json.loads(out.getvalue())["limits"], {
            "window": 20, "lead_hours": 8, "open_hours": 10, "failed_percent": 20, "repeated_percent": 25,
            "rollout_failed_percent": 10})

    def test_each_is_a_setting_a_form_writes_through_the_limits_kind(self) -> None:
        names = {n for n, f in config.WRITABLE_FACTS.items() if f.kind == "limits"}
        self.assertEqual(names, {f"limits.{k}" for k in config.SECTIONS["limits"]})
        self.assertEqual(config.WRITABLE_FACTS["limits.open_hours"].label, "Limit on the oldest open change (hours)")
        tree = self.root
        settingskinds.KINDS["limits"].change(config.Config(tree), "", {"open_hours": "6", "window": "25"})(tree)
        got = config.load(tree).limits
        self.assertEqual((got.open_hours, got.window), (6, 25))
        for fields, said in (({"open_hours": "0"}, "at least 1"), ({"open_hours": "six"}, "whole number"),
                             ({"failed_percent": "150"}, "at most 100"), ({"stop": "1"}, "takes window"),
                             ({}, "takes window"), ({"open_hours": "6"}, "nothing to change")):
            with self.subTest(fields), self.assertRaisesRegex(settingskinds.REFUSALS, said):
                settingskinds.KINDS["limits"].change(config.Config(tree), "", fields)(tree)


class TheReading(unittest.TestCase):
    """`judge` over runs whose answers are worked out by hand, its window read from a run log that holds them."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(Path(tmp.name) / "state")})
        env.start()
        self.addCleanup(env.stop)

    def judge(self, runs: dict[str, list[runlog.Run]], lane: tuple = (), **given: int) -> limits.Reading:
        con = runlog.connect()
        try:
            for r in (r for rs in runs.values() for r in rs):
                runlog._insert(con, r)
            con.commit()
        finally:
            con.close()
        settings = config.Limits(**given)
        window = [s for s, _ in runlog.latest_subjects("o/shop", sorted(runs), "task", UNTIL, settings.window)]
        return limits.judge(runs, {pid: PLAN for pid in runs}, settings, UNTIL, window, lane=lane)

    def test_the_window_is_the_last_tasks_started_and_each_number_is_read_against_its_limit(self) -> None:
        ship = [
            # task 1, before the window: its failure does not count
            run("a", "1", 30, 29, "failed", ("build", 30, 29, "failed", "change")),
            # task 2: 4 h, a build repeated, lands; the lane's record says its rollout failed
            run("b", "2", 20, 16, "ok", ("build", 20, 19, "ok"), ("build", 19, 18, "ok"), ("merge", 18, 17, "ok"),
                ("watch", 17, 16, "failed")),
            # task 3: two runs, the first failed on the world; 14 h from its first start to its last end
            run("c1", "3", 18, 17, "failed", ("build", 18, 17, "failed", "world")),
            run("c2", "3", 6, 4, "ok", ("build", 6, 5, "ok"), ("merge", 5, 4, "ok")),
        ]
        quick = [  # task 4, in another delivery flow: 2 h; task 5 open for 12 h, waiting for a person
            run("d", "4", 10, 8, "ok", ("build", 10, 9, "ok"), ("merge", 9, 8, "ok"), process="quick"),
            run("e", "5", 12, None, None, ("build", 12, 11, "ok"), ("approve", 11, None, None), process="quick"),
        ]
        from sfactory.merge.queue import Entry

        lane = (Entry("p", 2, by="b", state="landed", rollout_state="failed"),)
        got = self.judge({"ship": ship, "quick": quick}, lane, window=4)
        self.assertEqual(got.tasks, ("2", "3", "5", "4"))  # by first start; task 1 is left out
        figures = {f.key: (round(f.value, 2) if f.value is not None else None, f.backing, f.over) for f in got.figures}
        self.assertEqual(figures, {
            "lead_hours": (4.0, 3, False),  # median of 4, 14 and 2 h
            "open_hours": (12.0, 1, True),  # one change open 12 h: over 10
            "failed_percent": (25.0, 4, False),  # c1 of b, c1, c2, d: over 20, but c1 alone carries it there
            "repeated_percent": (20.0, 4, False),  # b's second build and c2's build: 2 h of 4 + 3 + 2 + 1 h
            "rollout_failed_percent": (round(100 / 3, 2), 3, False),  # b's rollout, of 3 landings: b alone
        })
        self.assertEqual([f.key for f in got.over], ["open_hours"])
        self.assertEqual(got.says().split("; ")[0], "the oldest open change is 12.0 h, over its limit of 10 h")
        self.assertEqual(got.as_dict()["over"], ["open_hours"])
        said = got.as_dict()  # the window's time lost is shown beside the figures, against no limit
        self.assertEqual((said["machine"], said["lost"]),
                         (10 * H, {"failed": 2 * H, "route": 0, "noop": 0, "repeated": 2 * H}))  # b's watch, c1's
        # build; b's second build and c2's build (a later run builds again)

    def test_one_task_in_two_delivery_flows_is_one_task_from_its_first_start_to_its_last_end(self) -> None:
        got = self.judge({"ship": [run("a", "1", 30, 28, "ok", ("build", 30, 28, "ok"))],
                          "quick": [run("b", "1", 10, 9, "ok", ("build", 10, 9, "ok"))]}, lead_hours=1)
        lead = next(f for f in got.figures if f.key == "lead_hours")
        self.assertEqual((got.tasks, lead.value, lead.backing), (("1",), 21.0, 1))

    def failed(self, bad: int, n: int) -> limits.Figure:
        """failed_percent over n tasks, the first `bad` of them failed."""
        tasks = [run(f"r{i}", str(i), 30 - i, 29 - i, "failed" if i < bad else "ok",
                     ("build", 30 - i, 29 - i, *(("failed", "change") if i < bad else ("ok",)))) for i in range(n)]
        return next(f for f in self.judge({"ship": tasks}).figures if f.key == "failed_percent")

    def test_a_share_is_judged_once_enough_back_it_that_no_one_task_carries_it_over(self) -> None:
        self.assertEqual([limits.least(p) for p in (20, 30, 10, 100, 33)], [5, 4, 10, 1, 4])  # one of n is 100/n %
        got = self.failed(2, 5)
        self.assertEqual((got.value, got.backing, got.least, got.over), (40.0, 5, 5, True))

    def test_a_share_one_task_alone_carries_over_its_limit_crosses_nothing(self) -> None:
        got = self.failed(1, 4)
        self.assertEqual((got.value, got.backing, got.over), (25.0, 4, False))  # over 20, by one task alone

    def test_a_number_too_few_back_crosses_nothing_and_an_empty_line_is_under_every_limit(self) -> None:
        got = self.judge({"ship": [run("a", "1", 30, 1, "failed", ("build", 30, 1, "failed", "change"))]})
        failed = next(f for f in got.figures if f.key == "failed_percent")
        self.assertEqual((failed.value, failed.backing, failed.over, got.says()), (100.0, 1, False, ""))
        empty = self.judge({})
        self.assertEqual((empty.tasks, empty.over, [f.value for f in empty.figures]), ((), (), [None] * 5))

    def test_a_fix_to_the_line_is_a_task_of_a_department_the_org_says_fixes_it(self) -> None:
        """Which department's tasks fix the line is the org's word (`fixes_line`), which the user file may change."""
        from sfactory import org

        self.assertEqual(limits.fixers(), {"release"})
        self.assertEqual(limits.fixers(org.load({"departments": [{"id": "quality", "fixes_line": True}]})),
                         {"release", "quality"})
        with self.assertRaisesRegex(org.OrgError, "fixes_line is true or false"):
            org.load({"departments": [{"id": "quality", "fixes_line": "yes"}]})
        self.assertTrue(next(d for d in org.load().as_dict()["organization"]["departments"]
                             if d["id"] == "release")["fixes_line"])


class TheRead(unittest.TestCase):
    """`read`: the project's delivery flows (a step that lands) from its flows as merged, and the run log."""

    def test_read_measures_the_delivery_flows_of_the_run_log(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(base / "state")})
        env.start()
        self.addCleanup(env.stop)
        nothing = {**SHIP, "steps": [s for s in SHIP["steps"] if s["id"] == "build"]}
        repo = make_project(base, {"ship": SHIP, "build-only": nothing}, toml="[limits]\nopen_hours = 1\n")
        git("fetch", "-q", cwd=repo)
        project = sdlc.load(config.load(repo))
        line = limits.delivery_flows(project)
        self.assertTrue("ship" in line and "build-only" not in line)  # build-only lands nothing
        write_run([{"id": "a", "project": project.cfg.project, "process": "ship", "target": "task", "subject": "1",
                    "started": 2 * H, "ended": None, "steps": [{"step": "build", "begun": 2 * H}]},
                   {"id": "b", "project": project.cfg.project, "process": "build-only", "target": "task",
                    "subject": "2", "started": 3 * H, "ended": None, "steps": [{"step": "build", "begun": 3 * H}]}],
                  UNTIL)  # open 2 h in the line, 3 h in a flow that is not the line
        got = limits.read(project, UNTIL)
        self.assertEqual((got.tasks, [f.key for f in got.over]), (("1",), ["open_hours"]))

        # the person ends the stop (support's ask, answered): the crossing stays seen, and stops nothing
        limits.end(project.cfg.project, [f.key for f in got.over], "desk")
        ended = limits.read(project, UNTIL)
        self.assertEqual(([f.key for f in ended.over], ended.ended, ended.stops, ended.says()),
                         (["open_hours"], ("open_hours",), (), ""))
        self.assertEqual(ended.as_dict()["ended"], {"keys": ["open_hours"], "by": "desk",
                                                    "at": limits.ended(project.cfg.project)[2]})
        # once the number is back under its limit, the person's word is spent: a new crossing stops the line again
        runlog.finish("a", "ok")
        self.assertEqual(limits.read(project, UNTIL).over, ())
        self.assertEqual(limits.ended(project.cfg.project), ((), "", ""))

    def test_read_takes_the_window_from_the_run_log_and_reads_only_its_runs_and_the_open_ones(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(base / "state")})
        env.start()
        self.addCleanup(env.stop)
        repo = make_project(base, {"ship": SHIP}, toml="[limits]\nwindow = 2\n")
        git("fetch", "-q", cwd=repo)
        project = sdlc.load(config.load(repo))
        pid = project.cfg.project

        def one(rid: str, subject: str, started: float, ended: float | None, **more: Any) -> dict[str, Any]:
            return {"id": rid, "project": pid, "process": "ship", "target": "task", "subject": subject,
                    "started": started * H, "ended": None if ended is None else ended * H, "result": "ok",
                    "steps": [{"step": "build", "begun": started * H, "ended": None if ended is None else ended * H,
                               "result": "ok"}], **more}
        write_run([one("old", "0", 50, 49),  # a task long before the window...
                             one("again", "0", 0.5, None, result=None),  # ...with a run open now: not in the window
                             one("r1", "1", 10, 9), one("r2", "2", 8, 7), one("r3", "3", 6, 5),
                             one("r3b", "3", 4, 3),  # the same task again: its first start counts
                             one("t2", "4", 6, 5),  # the same first start as task 3: the later name goes last
                             one("skip", "9", 1, 1, result="skipped"),  # a start refused: not the line's
                             one("later", "8", -1, None, result=None),  # after `until`
                             {**one("chore", "", 2, 1), "target": "project"}],  # on no task
                            UNTIL)
        loaded: list[str] = []
        real = runlog.find

        def find(*args: Any, **kw: Any) -> list[runlog.Run]:
            got = real(*args, **kw)
            loaded.extend(r.id for r in got)
            return got
        with mock.patch.object(runlog, "find", find):
            got = limits.read(project, UNTIL)
        self.assertEqual(got.tasks, ("3", "4"))
        self.assertNotIn("old", loaded)  # history before the window is never loaded
        self.assertNotIn("r1", loaded)
        self.assertIn("again", loaded)  # an open run counts for how long the line holds a change open


if __name__ == "__main__":
    unittest.main()
