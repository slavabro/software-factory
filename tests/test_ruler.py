"""The ruler (sfactory/flow.py `ruler`, flowstats.rule): a fixture run store and a fixture repo with known answers,
worked out by hand below, and the command line that prints it.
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
from unittest import mock

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import agentsession, config, flow, flowstats, runlog, sdlc  # noqa: E402

from test_flow import SHOP, git, make_project  # noqa: E402
from test_runlog import write_run  # noqa: E402

BASE = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)  # the window: BASE to BASE + 6000 s
UNTIL = BASE + dt.timedelta(seconds=6000)
SHIP = {
    "name": "Ship", "description": "Build, verify, approve, merge, watch.", "runs_in": ["engine"],
    "triggers": [{"manual": True, "on": "task"}],
    "steps": [
        {"id": "build", "block": "repo:build"},
        {"id": "verify", "block": "factory:verify"},
        {"id": "approve", "block": "factory:approve"},
        {"id": "merge", "block": "factory:landed"},
        {"id": "watch", "block": "factory:verify", "on_fail": "continue"},
    ],
}


def s(step: str, begun: float, ended: float | None, result: str | None, **kw: object) -> dict:
    """A step at seconds after BASE."""
    return {"step": step, "begun": 6000 - begun, "ended": None if ended is None else 6000 - ended, "result": result,
            **kw}


def r(rid: str, started: float, ended: float | None, result: str | None, steps: list[dict], **kw: object) -> dict:
    return {"id": rid, "project": SHOP, "process": "ship", "started": 6000 - started,
            "ended": None if ended is None else 6000 - ended, "result": result, "steps": steps, **kw}


def task(subject: str) -> dict[str, str]:
    return {"target": "task", "subject": subject}


STORE = [
    # task 1, one run: a failed verify sends it back through build (both repeats: 100 + 60 s), a person approves
    # (300 s), it lands, and a check after it fails (a failed step after a landing is no failed rollout: only the
    # lane's record says how a rollout went, LaneLandings). Machine 520, person 300, queue 1000 - 820 = 180, repeated 160.
    r("a1", 0, 1000, "ok", [s("build", 0, 100, "ok"), s("verify", 100, 160, "failed", cause="change"), s("build", 160, 260, "ok"),
                            s("verify", 260, 320, "ok"), s("approve", 400, 700, "approved", person=True),
                            s("merge", 700, 710, "ok"), s("watch", 710, 900, "failed")], **task("1")),
    # task 2, two runs: the first fails on the world (a row of before the class had its name: `transient`), the second builds again (a repeat: 100 s) and
    # lands. Elapsed 3500 - 2000 = 1500, machine 200 + 100 + 50 + 10 + 40 = 400, person 100, queue 1000, repeated 100.
    r("b1", 2000, 2300, "failed", [s("build", 2000, 2200, "failed", cause="transient")], **task("2")),
    r("b2", 3000, 3500, "ok", [s("build", 3000, 3100, "ok"), s("verify", 3100, 3150, "ok"),
                               s("approve", 3150, 3250, "approved", person=True), s("merge", 3250, 3260, "ok"),
                               s("watch", 3260, 3300, "ok")], **task("2")),
    # a run on no task: its own unit, failed on the contract (no result). Elapsed 100, machine 50, queue 50.
    r("c1", 4000, 4100, "failed", [s("build", 4000, 4050, "failed", cause="contract")]),
    # task 3, open at the window's end: a person has had the approval for 900 s. Elapsed 1000, machine 100.
    r("d1", 5000, None, None, [s("build", 5000, 5100, "ok"), s("approve", 5100, None, None)], **task("3")),
    # left out: a refused start, a run before the window, a run after it, and another flow's run
    r("e1", 5500, 5500, "skipped", []),
    r("f1", -100, -50, "failed", [s("build", -100, -50, "failed")], **task("9")),
    r("g1", 6100, 6200, "failed", [s("build", 6100, 6200, "failed")], **task("9")),
    {**r("h1", 10, 20, "failed", [s("build", 10, 20, "failed")]), "process": "other"},
]


class RulerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(base / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.repo = make_project(base, {"ship": SHIP, "other": SHIP})
        # settings changes: three inside the window (the config, a flow, a pull request merged), one after it, and a
        # change to code; the pull request's commit (its branch's) is not one of main's own
        for at, rel, title in ((1000, ".factory.toml", "ci: run the tiers"),
                               (2000, "src/app.py", "fix the app"),
                               (3000, ".factory/processes/ship.json", "sdlc(ship): build on opus"),
                               (4000, ".factory/tasks.toml", "on a branch"),
                               (4500, "", "Merge pull request #7 from x/tasks\n\nTasks: a new bucket"),
                               (7000, ".factory.toml", "after the window")):
            when = (BASE + dt.timedelta(seconds=at)).isoformat()
            with mock.patch.dict(os.environ, {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}):
                if not rel:
                    git("checkout", "-q", "main", cwd=self.repo)
                    git("merge", "-q", "--no-ff", "-m", title, "tasks", cwd=self.repo)
                    continue
                if rel.endswith("tasks.toml"):
                    git("checkout", "-q", "-b", "tasks", cwd=self.repo)
                path = self.repo / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(path.read_text() + "\n" if path.exists() else "x\n")
                git("add", rel, cwd=self.repo)
                git("commit", "-qm", title, cwd=self.repo)
        git("push", "-q", "origin", "main", cwd=self.repo)
        write_run(STORE, UNTIL)
        self.project = sdlc.load(config.load(self.repo))

    def test_the_ruler_gives_the_known_answers_of_the_fixture_store(self) -> None:
        got = flow.ruler(self.project, self.repo, BASE, UNTIL)
        self.assertEqual((got["project"], got["since"], got["until"]),
                         (SHOP, "2026-12-01T00:00:00+00:00", "2026-12-01T01:40:00+00:00"))
        ship = got["flows"]["ship"]
        tasks = {t["unit"]: t for t in ship["tasks"]}
        self.assertEqual(set(tasks), {"task 1", "task 2", "c1", "task 3"})
        figures = ("runs", "seconds", "machine", "person", "queue", "repeated", "landed", "ended")
        self.assertEqual({u: tuple(t[k] if k != "ended" else bool(t[k]) for k in figures) for u, t in tasks.items()}, {
            "task 1": (("a1",), 1000, 520, 300, 180, 160, True, True),
            "task 2": (("b1", "b2"), 1500, 400, 100, 1000, 100, True, True),
            "c1": (("c1",), 100, 50, 0, 50, 0, False, True),
            "task 3": (("d1",), 1000, 100, 900, 0, 0, False, False),
        })
        self.assertEqual((ship["runs"], ship["tasks_ended"]), (5, 3))
        self.assertEqual(ship["median"], {"seconds": 1000, "machine": 400, "person": 100, "queue": 180})
        self.assertEqual((ship["runs_ended"], ship["runs_failed"], ship["failed_share"]), (4, 2, 0.5))
        self.assertEqual(ship["classes"], {"world": 1, "contract": 1})
        self.assertAlmostEqual(ship["repeated_share"], 260 / 1070)
        self.assertEqual((ship["landings"], ship["rollouts_failed"], ship["rollout_failed_share"]), (2, 0, 0.0))
        steps = {k: (v["kind"], v["attempts"], v["failed"], v["classes"], v["seconds"], v["waited"])
                 for k, v in ship["steps"].items()}
        self.assertEqual(steps, {
            "build": ("agent", 6, 2, {"world": 1, "contract": 1}, 650, 0),
            "verify": ("script", 3, 1, {"change": 1}, 170, 0),
            "approve": ("human", 3, 0, {}, 0, 400),
            "merge": ("script", 2, 0, {}, 20, 0),
            "watch": ("script", 2, 1, {flowstats.UNCLASSIFIED: 1}, 230, 0),
        })
        self.assertEqual((got["flows"]["other"]["runs"], got["flows"]["other"]["runs_failed"]), (1, 1))  # its own
        self.assertEqual([c["title"] for c in got["settings_changes"]], ["ci: run the tiers", "sdlc(ship): build on opus",
                                                                       "Tasks: a new bucket"])
        self.assertEqual(got["settings_changes"][0]["landed"], "2026-12-01T00:16:40+00:00")

    def test_with_no_window_the_ruler_measures_every_run_and_every_settings_change(self) -> None:
        """A window is the person's: none asked for is every run (F), never a week counted for them."""
        whole = flow.ruler(self.project, self.repo, None, UNTIL)
        windowed = flow.ruler(self.project, self.repo, BASE, UNTIL)
        self.assertEqual(whole["since"], "")
        self.assertGreater(whole["flows"]["ship"]["runs"], windowed["flows"]["ship"]["runs"])  # the store's earlier run
        self.assertEqual([c["commit"] for c in whole["settings_changes"]][-len(windowed["settings_changes"]):],
                         [c["commit"] for c in windowed["settings_changes"]])
        self.assertEqual([flow.since_window(v) for v in ("", "all")], [None, None])

    def test_an_agent_steps_wait_for_a_persons_answer_is_the_persons_time(self) -> None:
        build = runlog.get("a1").steps[0]
        runlog.hook("a1", build.seq, runlog.WAITED, "a person's answer to its question", "person", 0, 40.0)
        ship = flow.ruler(self.project, self.repo, BASE, UNTIL)["flows"]["ship"]
        one = next(t for t in ship["tasks"] if t["unit"] == "task 1")
        self.assertEqual((one["machine"], one["person"], one["queue"]), (480, 340, 180))  # 40 s moved, the queue kept
        self.assertEqual(ship["steps"]["build"]["seconds"], 610)

    def test_a_failure_a_person_resumed_keeps_its_class(self) -> None:
        runlog.reopen("c1")  # the run on no task failed on the contract; a person resumes it, its build runs again
        self.assertEqual(runlog.get("c1").steps[-1].cause, "resumed:contract")
        ship = flow.ruler(self.project, self.repo, BASE, UNTIL)["flows"]["ship"]
        self.assertEqual(ship["steps"]["build"]["classes"], {"world": 1, "contract": 1})  # never "unclassified"
        self.assertEqual(flow._after(runlog.get("c1"), {e["id"]: e for e in flow.plan(self.project, "ship")},
                                     [e["id"] for e in flow.plan(self.project, "ship")]), "build")

    def test_a_question_no_one_has_answered_yet_is_the_persons_time_up_to_the_windows_end(self) -> None:
        write_run([r("i1", 5000, None, None, [s("build", 5000, None, None)], **task("4"))], UNTIL)
        with mock.patch.object(runlog, "now", return_value=(BASE + dt.timedelta(seconds=5200)).isoformat()):
            agentsession.ask("i1", "build", "Which of the two pages?")  # asked 200 s into the step, still waiting
        ship = flow.ruler(self.project, self.repo, BASE, UNTIL)["flows"]["ship"]
        four = next(t for t in ship["tasks"] if t["unit"] == "task 4")
        self.assertEqual((four["seconds"], four["machine"], four["person"]), (1000, 200, 800))
        later = flow.ruler(self.project, self.repo, BASE, UNTIL - dt.timedelta(seconds=500))["flows"]["ship"]
        four = next(t for t in later["tasks"] if t["unit"] == "task 4")
        self.assertEqual((four["machine"], four["person"]), (200, 300))  # an earlier window's end: counted to there

    def test_a_question_still_waiting_when_its_step_ends_is_kept_as_the_persons_wait(self) -> None:
        write_run([r("i1", 5000, None, None, [s("build", 5000, None, None)], **task("4"))], UNTIL)
        with mock.patch.object(runlog, "now", return_value=(BASE + dt.timedelta(seconds=5200)).isoformat()):
            agentsession.ask("i1", "build", "Which of the two pages?")
        row = runlog.get("i1").open_step
        with mock.patch.object(runlog, "now", return_value=(BASE + dt.timedelta(seconds=5900)).isoformat()):
            agentsession.settle("i1", "build", row.seq)  # the step ends (a stop) with the question unanswered
        self.assertEqual(runlog.waits(SHOP), {("i1", row.seq): 700.0})
        self.assertEqual(agentsession.asks("i1", "build"), [])

    def test_one_flow_and_an_empty_window(self) -> None:
        got = flow.ruler(self.project, self.repo, BASE, UNTIL, "other")
        self.assertEqual(list(got["flows"]), ["other"])
        empty = flow.ruler(self.project, self.repo, UNTIL + dt.timedelta(days=1), UNTIL + dt.timedelta(days=2))
        ship = empty["flows"]["ship"]
        self.assertEqual((ship["runs"], ship["tasks"], ship["failed_share"], ship["repeated_share"]), (0, [], None, None))
        self.assertEqual(ship["median"], {"seconds": None, "machine": None, "person": None, "queue": None})
        self.assertEqual(empty["settings_changes"], [])

    def test_the_command_line_prints_the_same_numbers(self) -> None:
        cfg = config.load(self.repo)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = sdlc.main(["ruler", "--since", BASE.isoformat(), "--until", UNTIL.isoformat(), "--json"], cfg)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue()), json.loads(json.dumps(flow.ruler(self.project, self.repo, BASE, UNTIL))))
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            sdlc.main(["ruler", "--since", BASE.isoformat(), "--until", UNTIL.isoformat()], cfg)
        printed = text.getvalue()
        self.assertIn("runs failed 2 of 4 (50%) · by class: contract 1, world 1 · stopped by a person mid-session 0",
                      printed)
        self.assertIn("landings 2, rollout failed 0 (0%)", printed)
        self.assertIn("Settings changes that landed in the window: 3", printed)


    def test_the_ruler_reads_where_time_was_lost_from_the_outputs_and_cause_records(self) -> None:
        a1 = runlog.get("a1")
        build_again = next(x for x in a1.steps if x.step == "build" and x.attempt == 2)
        runlog.output_end("a1", build_again.seq, after="")  # unknown: its tree was not recorded
        ship = flow.ruler(self.project, self.repo, BASE, UNTIL)["flows"]["ship"]
        one = next(t for t in ship["tasks"] if t["unit"] == "task 1")
        self.assertEqual(one["lost"], {"failed": 250, "route": 0, "noop": 0, "repeated": 160})  # verify 60, watch 190
        self.assertEqual((one["machine"], one["value"]), (520, 110))
        con = runlog.connect()  # the build the check sent the work back to left the tree as it found it
        con.execute("UPDATE outputs SET base='t1', after='t1' WHERE run='a1' AND seq=?", (build_again.seq,))
        con.commit()
        con.close()
        ship = flow.ruler(self.project, self.repo, BASE, UNTIL)["flows"]["ship"]
        one = next(t for t in ship["tasks"] if t["unit"] == "task 1")
        self.assertEqual(one["lost"], {"failed": 250, "route": 100, "noop": 0, "repeated": 60})
        self.assertEqual(ship["lost"]["route"], 100)  # the window's, summed over its tasks
        self.assertEqual(ship["machine"], sum(t["machine"] for t in ship["tasks"]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sdlc.main(["ruler", "--since", BASE.isoformat(), "--until", UNTIL.isoformat()], config.load(self.repo))
        self.assertIn("  time lost: ", out.getvalue())
        self.assertIn("    task 1: 6 min 50 s of 8 min 40 s lost: 3 min 10 s failed at watch (unclassified), "
                      "1 min 40 s to a wrong route after verify", out.getvalue())

    def test_the_cause_each_failure_was_kept_with_is_read_back_for_the_ruler(self) -> None:
        a1 = runlog.get("a1")
        failed = next(x for x in a1.steps if x.result == "failed")
        flow._keep_cause("a1", failed.step, {"cause": "change\nthe test", "attempt": failed.attempt})
        flow._keep_cause("a1", failed.step, {"go_on": True})  # a person's go on names no cause
        self.assertEqual(flow.cause_keys([a1]), {("a1", "verify", 1): "change\nthe test"})


class LaneLandings(unittest.TestCase):
    """The lane's record says which change a run landed, how its rollout went and whether a revert undid it."""

    @staticmethod
    def run_of(rid: str) -> runlog.Run:
        run = runlog.Run(rid, SHOP, "/", "ship", "task", rid, "cli", "", "engine", "plan", "2026-12-01T00:00:00+00:00",
                         "2026-12-01T01:00:00+00:00", "ok")
        run.steps = [runlog.StepRow(1, "merge", 1, "2026-12-01T00:00:00+00:00", "2026-12-01T00:10:00+00:00", "ok")]
        return run

    def test_a_revert_and_a_failed_rollout_each_count_once_against_the_landing(self) -> None:
        from sfactory.merge.queue import Entry

        plan = [{"id": "merge", "kind": "script", "block": "factory:landed", "touches": "deploy"}]
        lane = [Entry(SHOP, 1, by="r1", state="landed", rollout_state="healthy"),
                Entry(SHOP, 2, by="r2", state="landed", rollout_state="failed"),
                Entry(SHOP, 3, by="r3", state="landed", rollout_state="failed"),
                Entry(SHOP, 4, by="r4", state="landed", rollout_state="healthy"),
                Entry(SHOP, 5, by="person", state="landed", revert_of=3),  # undoes #3, whose rollout failed too
                Entry(SHOP, 6, by="r6", state="out")]
        got = flowstats.rule([self.run_of(f"r{n}") for n in (1, 2, 3, 4)], plan, BASE + dt.timedelta(days=1),
                             lane=lane)
        self.assertEqual((got.landings, got.rollouts_failed, got.reverted, got.troubled), (4, 2, 1, 2))
        self.assertEqual(got.rollout_failed_share, 0.5)  # #3 failed and was reverted: one troubled landing


class SessionsStopped(unittest.TestCase):
    """A person's Stop while an agent step's session worked is counted: what a wedged session costs, with no bound."""

    def test_a_run_stopped_in_an_agent_step_counts_and_one_stopped_at_a_human_step_does_not(self) -> None:
        plan = [{"id": "build", "kind": "agent", "block": "repo:build"},
                {"id": "approve", "kind": "human", "block": "factory:approve"}]

        def run_of(rid: str, result: str, *steps: str) -> runlog.Run:
            run = runlog.Run(rid, SHOP, "/", "ship", "task", rid, "cli", "", "engine", "plan",
                             "2026-12-01T00:00:00+00:00", "2026-12-01T01:00:00+00:00", result)
            run.steps = [runlog.StepRow(n, step, 1, "2026-12-01T00:00:00+00:00", "2026-12-01T00:10:00+00:00",
                                        result) for n, step in enumerate(steps, 1)]
            return run

        got = flowstats.rule([run_of("r1", "stopped", "build"), run_of("r2", "stopped", "build", "approve"),
                              run_of("r3", "failed", "build")], plan, BASE + dt.timedelta(days=1))
        self.assertEqual(got.sessions_stopped, 1)
        self.assertEqual(got.as_dict()["sessions_stopped"], 1)


class FailureClass(unittest.TestCase):
    """A failed run's class is the one its failed step recorded where it failed: never read from words."""

    @staticmethod
    def run_of(*steps: tuple[str, str, str]) -> runlog.Run:
        run = runlog.Run("r", SHOP, "/", "ship", "task", "1", "cli", "", "engine", "plan", "2026-12-01", "2026-12-01",
                         "failed")
        run.steps = [runlog.StepRow(n, step, 1, "2026-12-01", "2026-12-01", result, cause=cause)
                     for n, (step, result, cause) in enumerate(steps, 1)]
        return run

    def test_each_class_is_read_as_recorded_and_a_blocks_word_is_the_changes(self) -> None:
        for cause, want in (("world", "world"), ("budget", "budget"), ("contract", "contract"), ("change", "change"),
                            ("engine", "world"), ("transient", "world"), ("conflict", "change"),
                            ("", flowstats.UNCLASSIFIED), ("resumed", flowstats.UNCLASSIFIED),
                            ("resumed:change", "change"), ("resumed:engine", "world"), ("resumed:conflict", "change")):
            with self.subTest(cause=cause or "none"):
                run = self.run_of(("build", "failed", "change"), ("build", "ok", ""), ("verify", "failed", cause))
                self.assertEqual(flowstats.failure_class(run), want)  # the last failed step's

    def test_a_run_that_failed_outside_any_step_is_the_worlds(self) -> None:
        self.assertEqual(flowstats.failure_class(self.run_of(("build", "ok", ""))), "world")



class TimeLost(unittest.TestCase):
    """The machine time that brought no value, by class (flowstats.lost): decided from the run log, the outputs record
    and the cause record alone, each attempt in one class, so the classes and the value add up to the machine time."""

    KINDS = {"design": "agent", "build": "agent", "docs": "agent", "gate": "agent", "bar": "script",
             "checks": "script", "approve": "human"}
    PLAN = [{"id": k, "kind": v, "block": "x"} for k, v in KINDS.items()]

    @staticmethod
    def run_of(rid: str, *steps: tuple, subject: str = "1", result: str = "ok") -> runlog.Run:
        """A run of steps, each (step, seconds, result[, cause[, person]]), one after another from BASE."""
        run = runlog.Run(rid, SHOP, "/", "ship", "task", subject, "cli", "", "engine", "plan", BASE.isoformat(),
                         None, result)
        at, seen = 0.0, {}
        for n, (step, took, res, *more) in enumerate(steps, 1):
            seen[step] = seen.get(step, 0) + 1
            begun, at = BASE + dt.timedelta(seconds=at), at + took
            run.steps.append(runlog.StepRow(n, step, seen[step], begun.isoformat(),
                                            (BASE + dt.timedelta(seconds=at)).isoformat(), res,
                                            cause=more[0] if more else "", person=bool(more[1:] and more[1])))
        run.ended = (BASE + dt.timedelta(seconds=at)).isoformat()
        return run

    @staticmethod
    def out(rid: str, seq: int, base: str = "t1", after: str = "t2", files: tuple = ("x.py",), kept: tuple = (),
            commit: str = "", summary: str = "") -> tuple[tuple[str, int], dict]:
        """An attempt's outputs record: the tree it began on and left, what it changed, kept and committed."""
        return (rid, seq), {"base": base, "after": after, "files": [{"path": p} for p in files],
                            "kept": [{"name": n, "sha256": h} for n, h in kept], "commit_sha": commit, "summary": summary}

    def classes(self, run: runlog.Run, **found: object) -> list[tuple[int, str, float, str, str]]:
        return [(x.seq, x.kind, x.seconds, x.about, x.cause)
                for x in flowstats.lost(run, self.KINDS, UNTIL, **found)]  # type: ignore[arg-type]

    def test_a_round_the_review_sent_back_is_repeated_under_its_sender_with_its_cause(self) -> None:
        run = self.run_of("a", ("build", 100, "ok"), ("gate", 50, "ok"), ("bar", 1, "failed", "change"),
                          ("build", 60, "ok"), ("gate", 40, "ok"), ("bar", 1, "ok"))
        outputs = dict((self.out("a", 1), self.out("a", 3, files=(), summary="Not done: 1 finding at the bar. Fix it."),
                        self.out("a", 4, "t2", "t3")))
        self.assertEqual(self.classes(run, outputs=outputs), [
            (3, "failed", 1, "change", ""),
            (4, "repeated", 60, "bar", "Not done: 1 finding at the bar."),  # the summary's first sentence
            (5, "repeated", 40, "bar", "Not done: 1 finding at the bar."),
            (6, "repeated", 1, "bar", "Not done: 1 finding at the bar."),  # the sender's own next try is its round's
        ])

    def test_a_round_whose_step_left_the_work_as_it_found_it_is_a_wrong_route(self) -> None:
        # a check failed as the change's while CI still ran; the build it went back to changed nothing; the check
        # passes on its next try: the round's work was a wrong route, the check's next try a repeat
        run = self.run_of("b", ("build", 100, "ok"), ("checks", 30, "failed", "change"), ("build", 20, "ok"),
                          ("gate", 40, "ok"), ("checks", 30, "ok"))
        outputs = dict((self.out("b", 1), self.out("b", 3, "t2", "t2", files=(), kept=(("build.md", "h"),))))
        reasons = {("b", 2): "CI running (6/10 finished)\nwait"}
        self.assertEqual(self.classes(run, outputs=outputs, reasons=reasons), [
            (2, "failed", 30, "change", ""),
            (3, "route", 20, "checks", "CI running (6/10 finished)"),
            (4, "route", 40, "checks", "CI running (6/10 finished)"),
            (5, "repeated", 30, "checks", "CI running (6/10 finished)"),
        ])

    def test_a_round_after_which_the_sender_failed_for_the_same_cause_is_a_wrong_route(self) -> None:
        run = self.run_of("c", ("build", 100, "ok"), ("bar", 1, "failed", "change"), ("build", 50, "ok"),
                          ("bar", 1, "failed", "change"), ("build", 30, "ok"), ("bar", 1, "ok"))
        outputs = dict((self.out("c", 1), self.out("c", 3, "t2", "t3"), self.out("c", 5, "t3", "t4")))
        same = {("c", "bar", 1): "change\nthe finding", ("c", "bar", 2): "change\nthe finding"}
        self.assertEqual([(s, k) for s, k, *_ in self.classes(run, outputs=outputs, keys=same)],
                         [(2, "failed"), (3, "route"), (4, "failed"), (5, "repeated"), (6, "repeated")])
        other = {**same, ("c", "bar", 2): "change\nanother finding"}  # a new cause: the round mended the first
        self.assertEqual([(s, k) for s, k, *_ in self.classes(run, outputs=outputs, keys=other)],
                         [(2, "failed"), (3, "repeated"), (4, "failed"), (5, "repeated"), (6, "repeated")])

    def test_an_attempt_that_left_nothing_or_found_nothing_to_do_is_a_no_op(self) -> None:
        run = self.run_of("d", ("design", 100, "ok"), ("docs", 20, "ok"), ("gate", 50, "ok"), ("checks", 5, "ok", "idle"),
                          ("bar", 1, "failed", "change"), ("build", 30, "ok"), ("gate", 40, "ok"), ("bar", 1, "ok"))
        outputs = dict((self.out("d", 1), self.out("d", 2, "t2", "t2", files=()),
                        self.out("d", 3, "t2", "t2", files=(), kept=(("review.json", "h1"),)),  # a verdict: value
                        self.out("d", 6, "t2", "t3"),
                        self.out("d", 7, "t3", "t3", files=(), kept=(("review.json", "h1"),))))  # the same one again
        self.assertEqual([(s, k) for s, k, *_ in self.classes(run, outputs=outputs)],
                         [(2, "noop"), (4, "noop"), (5, "failed"), (7, "noop"), (8, "repeated")])
        self.assertEqual([(s, k) for s, k, *_ in self.classes(run)], [(4, "noop"), (5, "failed"), (7, "repeated"),
                                                                     (8, "repeated")])  # with no outputs record,
        # nothing is called a no-op that the record can't show (the idle outcome is the run log's own)

    def test_a_persons_time_is_never_lost_and_a_stop_is_a_failure_of_its_own(self) -> None:
        run = self.run_of("e", ("design", 100, "ok"), ("approve", 900, "changes", "", True), ("design", 40, "ok"),
                          ("approve", 600, "approved", "", True), ("build", 70, "stopped"), result="stopped")
        outputs = dict((self.out("e", 1), self.out("e", 3, "t2", "t3")))
        self.assertEqual(self.classes(run, outputs=outputs, reasons={("e", 2): "Name the page. Then it is right."}),
                         [(3, "repeated", 40, "approve", "Name the page."), (5, "failed", 70, flowstats.STOPPED, "")])

    def test_the_ruler_adds_up_each_task_and_the_window_and_a_later_run_repeats_what_an_earlier_one_ran(self) -> None:
        one = self.run_of("f1", ("design", 100, "ok"), ("build", 200, "failed", "world"), result="failed")
        two = self.run_of("f2", ("design", 50, "ok"), ("build", 150, "ok"))
        two.started = one.ended or ""
        got = flowstats.rule([one, two], self.PLAN, UNTIL, outputs=dict((self.out("f2", 2),)))
        task, = got.tasks
        self.assertEqual([(x.run, x.kind, x.seconds, x.about) for x in task.lost],
                         [("f1", "failed", 200, "world"), ("f2", "repeated", 50, ""), ("f2", "repeated", 150, "")])
        self.assertEqual((task.machine, task.value, task.repeated), (500, 100, 200))  # the limit's figure stays
        said = got.as_dict()
        self.assertEqual((said["machine"], said["value"]), (500, 100))
        self.assertEqual(said["lost"], {"failed": 200, "route": 0, "noop": 0, "repeated": 200})
        self.assertEqual([(p["kind"], p["step"], p["seconds"]) for p in said["lost_parts"]],
                         [("failed", "build", 200), ("repeated", "build", 150), ("repeated", "design", 50)])
        parts = [flowstats.Part(**p) for p in said["lost_parts"]]
        self.assertEqual(flowstats.lost_said(parts, said["machine"], lambda s: f"{s:.0f} s"),
                         "400 s of 500 s lost: 200 s failed at build (world), 150 s repeated at build, "
                         "50 s repeated at design")
        self.assertEqual(flowstats.lost_said([], 60, lambda s: f"{s:.0f} s"), "Nothing of 60 s lost.")

    def test_a_window_sums_each_senders_rounds_whatever_their_causes(self) -> None:
        rounds = [self.run_of(f"g{n}", ("build", 100, "ok"), ("bar", 1, "failed", "change"), ("build", 50, "ok"),
                              ("bar", 1, "ok"), subject=str(n)) for n in (1, 2)]
        outputs = {k: v for n in (1, 2) for k, v in (self.out(f"g{n}", 1), self.out(f"g{n}", 3, "t2", "t3"))}
        reasons = {("g1", 2): "one finding", ("g2", 2): "another finding"}
        said = flowstats.rule(rounds, self.PLAN, UNTIL, outputs=outputs, reasons=reasons).as_dict()
        self.assertEqual([(p["kind"], p["step"], p["about"], p["cause"], p["seconds"], p["attempts"])
                          for p in said["lost_parts"]],
                         [("repeated", "", "bar", "", 102, 4), ("failed", "bar", "change", "", 2, 2)])
        self.assertEqual([t["lost_parts"][0]["cause"] for t in said["tasks"]], ["one finding", "another finding"])


if __name__ == "__main__":
    unittest.main()
