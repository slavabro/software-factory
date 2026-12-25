"""What the dispatch flow may start (sfactory/dispatch.py) and its two steps (sfactory/dispatch_steps.py): the queue in
the board's order with why each other task is held, the guard on the agent's triage, and `look` and `start` on a real
run log and task store (the in-memory tracker, a stand-in `gh` first on PATH). Every repo is local.
Run: python3 -m unittest discover -s tests"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(ROOT / "tests"))

from sfactory import board, config, dispatch, dispatch_steps, engine, flow, outputs, runlog, sdlc  # noqa: E402
from sfactory.config import Dispatch  # noqa: E402
from sfactory.tasks.model import Task  # noqa: E402
from sfactory.tasks.providers import memory  # noqa: E402
from sfactory.tasks.store import TaskStore  # noqa: E402
from test_flow import SHOP, Base, git, make_project  # noqa: E402

MAIN = "feature-delivery"
DISPATCH = "dispatch"  # the shipped dispatch flow's id, as these tests run it
FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
found = Path(__file__).with_name("prs.json")
if not found.exists():
    sys.exit("no network")
print(json.dumps([{"headRefName": f"b{n}", "number": n} for n in json.loads(found.read_text())]))
"""


def mark(result: str, pid: str = MAIN, ended: str = "x", run: str = "r") -> board.RunMark:
    return board.RunMark(run, pid, pid, "", "", False, result, "x", ended)


def failed(why: str, cls: str = "change") -> board.RunMark:
    """A failed delivery run on record, failing with `why`."""
    run = runlog.start("local/demo", "/nowhere", MAIN, executor="engine", subject=f"s-{runlog.now()}")
    runlog.begin(run.id, "check")
    runlog.end(run.id, "failed", cause=cls)
    runlog.finish(run.id, "failed", says=why)
    return mark("failed", run=run.id)


def card(key: str, kind: str = "feature", runs: tuple[board.RunMark, ...] = (), **values: Any) -> board.Card:
    given = {"blocked": (), "run": None, "unmapped": (), "department": "", **values}
    return board.Card(task=Task(key=key, title=f"Task {key}", updated="", kind=kind), column=board.APPROVED,
                      kind_name="", stopped=None, runs=runs, design="", lane="", **given)


def queue(*cards: board.Card, cfg: Dispatch | None = None, free: int = 9, bound: dict[str, str] | None = None,
          asks: tuple[str, ...] = (MAIN, "quality-fix"), cannot: tuple[str, ...] = (), stop: str = "") -> dispatch.Queue:
    flows = {"bug": "quality-fix", **(bound or {})}
    return dispatch.queue(cards, lambda kind: flows.get(kind, MAIN), MAIN, ["feature", "bug", "chore"],
                          cfg or Dispatch(flows=["quick-change"]), lambda pid, key: pid not in cannot,
                          lambda pid: pid in asks, free, 0, free, stop)


def pick(task: str, pid: str = MAIN, level: str = "simple", *flags: str) -> dict[str, Any]:
    return {"task": task, "flow": pid, "level": level, "flags": list(flags), "why": "one file"}


class TheQueue(unittest.TestCase):
    def test_the_boards_order_is_kept_and_each_other_task_is_held_with_why(self):
        got = queue(card("9"), card("1", blocked=(("7", "Seven", "Open"),)), card("2", unmapped=("no kind `odd`",)),
                    card("3", run=mark("", ended="")), card("4", kind="chore"),
                    card("5", runs=(mark("stopped"),)), card("6", runs=(mark("rejected"),)), card("8", runs=(mark("ok"),)),
                    card("2b"),
                    cfg=Dispatch(kinds=["feature", "bug"]))
        self.assertEqual([c.key for c in got.ready], ["9", "2b"])
        self.assertEqual({h.key: h.why for h in got.held}, {
            "1": "blocked by #7", "2": "no kind `odd`", "3": "a run is going", "4": "its kind is not dispatched",
            "5": "its last run ended stopped: start it by hand", "6": "its last run ended rejected: start it by hand",
            "8": "its last run ended ok: start it by hand"})

    def test_a_task_is_left_alone_once_a_run_fails_the_way_an_earlier_one_in_the_row_did(self):
        """The rule across runs: once for each cause. A new way of failing is tried again; a way it failed before in the
        row (its class and its words, what differs between two tries masked) is the person's."""
        a, b = failed("test_alpha failed after 3.2 s"), failed("lint: unused import os")
        self.assertEqual([c.key for c in queue(card("1", runs=(b, a))).ready], ["1"])  # a new cause: tried again
        again = failed("test_alpha failed after 4.7 s")
        for runs in ((again, b, a), (again, mark("interrupted"), b, a)):  # a sleep's run neither counts nor ends it
            [held] = queue(card("1", runs=runs)).held
            self.assertEqual(held.why, "its last run failed the way an earlier one in a row did: start it by hand")
        world = failed("test_alpha failed after 3.2 s", cls="world")  # the world's, not the change's: another cause
        self.assertEqual([c.key for c in queue(card("1", runs=(world, a))).ready], ["1"])

    def test_one_failure_may_be_tried_again_and_runs_that_deliver_nothing_do_not_count(self):
        [again] = queue(card("1", runs=(mark("failed"),))).ready
        self.assertEqual((again.last, again.flows), (f"{MAIN} failed", (MAIN,)))  # no second go in the quick flow
        for runs in ((mark("skipped"),), (mark("ok", "task-apply"),)):
            [c] = queue(card("1", runs=runs)).ready
            self.assertEqual(c.last, "")
        [ended] = queue(card("1", runs=(mark("failed"), mark("ok"), mark("failed")))).ready  # one in a row
        self.assertEqual(ended.key, "1")

    def test_over_a_limit_only_a_fix_to_the_line_starts(self):
        """Plan item 10, the stop rule: dispatch holds every task but one whose kind is the release department's."""
        over = "the oldest open change is 11.0 h, over its limit of 10 h"
        got = queue(card("1"), card("2", department="release"), card("3", kind="bug", department="quality"), stop=over)
        self.assertEqual(([c.key for c in got.ready], got.stop), (["2"], over))
        self.assertEqual({h.key: h.why for h in got.held}, {
            k: f"the line is over a limit, and only a fix to it starts: {over}" for k in ("1", "3")})
        self.assertEqual([c.key for c in queue(card("1"), card("2", department="release")).ready], ["1", "2"])

    def test_a_flow_that_cannot_start_holds_the_task(self):
        self.assertEqual(queue(card("1"), cannot=(MAIN,)).held[0].why, f"its flow `{MAIN}` cannot start here")

    def test_the_flows_offered_are_the_kinds_the_main_one_and_the_ones_for_a_simple_task(self):
        [bug] = queue(card("1", kind="bug")).ready
        self.assertEqual((bug.flows, bug.simple_only, bug.asks),
                         (("quality-fix", MAIN, "quick-change"), ("quick-change",), ("quality-fix", MAIN)))
        [asked] = queue(card("1"), cfg=Dispatch(ask_kinds=["feature"])).ready
        self.assertEqual((asked.flows, asked.may_skip), ((MAIN,), False))
        [bound] = queue(card("1", kind="chore"), bound={"chore": "quick-change"}).ready
        self.assertEqual((bound.flows, bound.simple_only, bound.asks), (("quick-change", MAIN), (), (MAIN,)))


class TheGuard(unittest.TestCase):
    def test_only_a_level_within_auto_approve_skips_the_design_approval(self):
        skips = {"": (), "simple": ("simple",), "standard": ("simple", "standard")}
        for allowed, levels in skips.items():
            for level in dispatch.LEVELS:
                with self.subTest(auto_approve=allowed, level=level):
                    [start], refused = dispatch.check({"starts": [pick("#1", MAIN, level)]},
                                                      queue(card("1"), cfg=Dispatch(auto_approve=allowed)))
                    self.assertEqual((start["data"], refused),
                                     ({"design_preapproved": "yes"} if level in levels else {}, {}))
                    self.assertEqual((start["action"], start["subject"], start["flow"]), ("task.start", "1", MAIN))

    def test_the_choosing_agent_reads_each_body_whole_and_a_why_is_kept_whole(self):
        """queue.json is a file the agent reads, and the note a start carries is the run's record: neither is cut."""
        body = "the detail " * 500
        got = queue(replace(card("1"), task=replace(card("1").task, body=body)))
        self.assertEqual(got.ready[0].ask, body)
        why = "because " * 100
        [start], _ = dispatch.check({"starts": [{**pick("1"), "why": why}]}, got)
        self.assertTrue(start["note"].endswith(why))

    def test_a_red_flag_makes_a_simple_task_complex_and_says_so(self):
        [start], _ = dispatch.check({"starts": [pick("1", MAIN, "simple", "money", "data")]}, queue(card("1")))
        self.assertEqual((start["level"], start["data"]), ("complex", {}))
        self.assertEqual(start["note"], "dispatch judged it complex (money, data): one file")

    def test_a_kind_that_always_asks_never_skips(self):
        [start], _ = dispatch.check({"starts": [pick("1")]}, queue(card("1"), cfg=Dispatch(ask_kinds=["feature"])))
        self.assertEqual(start["data"], {})

    def test_the_quick_flow_is_for_a_simple_task_only(self):
        now = queue(card("1"))
        self.assertEqual(dispatch.check({"starts": [pick("1", "quick-change")]}, now)[0][0]["flow"], "quick-change")
        for item in (pick("1", "quick-change", "standard"), pick("1", "quick-change", "simple", "security")):
            starts, refused = dispatch.check({"starts": [item]}, now)
            self.assertEqual((starts, refused), ([], {"1": "flow `quick-change` is only for a simple task with no red flag"}))

    def test_a_complex_task_is_refused_in_a_flow_that_shows_nobody_its_design(self):
        now = queue(card("1", kind="chore"), bound={"chore": "quick-change"})
        starts, refused = dispatch.check({"starts": [pick("1", "quick-change", "complex")]}, now)
        self.assertEqual((starts, refused), ([], {
            "1": f"complex, and flow `quick-change` shows nobody the design: use {MAIN}"}))
        self.assertEqual(len(dispatch.check({"starts": [pick("1", MAIN, "complex")]}, now)[0]), 1)
        nobody = queue(card("1"), asks=())
        self.assertIn("use Start, by hand", dispatch.check({"starts": [pick("1", MAIN, "complex")]}, nobody)[1]["1"])

    def test_code_routes_a_task_the_triage_names_no_flow_for(self):
        """Engineering rules §7: the route follows from the level; only a simple task's choice of a `simple_only` flow
        is the agent's judgement."""
        def unnamed(key, level, *flags):
            return {k: v for k, v in pick(key, MAIN, level, *flags).items() if k != "flow"}
        now = queue(card("1"), card("2"), card("3", kind="chore"), bound={"chore": "quick-change"})
        starts, refused = dispatch.check({"starts": [unnamed("1", "standard"), unnamed("2", "simple"),
                                                     unnamed("3", "complex")]}, now)
        self.assertEqual(([(s["subject"], s["flow"]) for s in starts], refused),
                         ([("1", MAIN), ("2", MAIN), ("3", MAIN)], {}))  # the task's own; complex: one that asks
        _, refused = dispatch.check({"starts": [unnamed("1", "complex")]}, queue(card("1"), asks=()))
        self.assertIn("use Start, by hand", refused["1"])

    def test_what_the_queue_does_not_offer_is_refused_by_name_and_the_rest_start(self):
        now = queue(card("1"), card("2"), card("3"), card("4"), free=2)
        starts, refused = dispatch.check({"starts": [
            pick("99"), pick("1", "nope"), pick("2"), pick("#2"), pick("3"), pick("4")]}, now)
        self.assertEqual([s["subject"] for s in starts], ["2", "3"])
        self.assertEqual(refused, {"99": "not ready to start", "1": f"flow `nope` is not one of {MAIN}, quick-change",
                                   "2": "not ready to start", "4": "no free slot"})

    def test_a_triage_of_another_shape_is_refused_whole(self):
        for bad in (None, [], {}, {"starts": "1"}, {"starts": ["1"]}, {"starts": [{"task": "1"}]},
                    {"starts": [pick("1", MAIN, "tiny")]}, {"starts": [pick("1", MAIN, "simple", "odd")]},
                    {"starts": [{**pick("1"), "flags": "money"}]}, {"starts": [{**pick("1"), "why": None}]},
                    {"starts": [], "skipped": None}, {"starts": [], "skipped": "1"}):
            with self.subTest(bad=bad), self.assertRaisesRegex(dispatch.DispatchError, "triage.json is"):
                dispatch.check(bad, queue(card("1")))


class TheSteps(Base):
    """`look` and `start` as a dispatch run calls them."""

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, toml='[verify]\ncommands = ["true"]\n[ci]\ngate = "CI OK"\n'
                                                 '[dispatch]\nmax_parallel = 1\n')  # one run place
        (self.repo / ".factory/tasks.toml").write_text(
            '[tracker]\nkind = "memory"\nboard = "shop"\n\n[[kinds]]\nid = "feature"\ndepartment = "engineering"\n')
        self.push()
        memory.BOARDS.clear()
        gh = self.base / "bin"
        gh.mkdir()
        (gh / "gh").write_text(FAKE_GH)
        (gh / "gh").chmod(0o755)
        self.prs = gh / "prs.json"
        self.prs.write_text("[5, 4]")
        toml = self.base / "engine.toml"
        toml.write_text(f'repos = ["{self.repo}"]\nmax_parallel = 4\n')
        for patch in (mock.patch.object(engine, "SETTINGS", toml),
                      mock.patch.dict(os.environ, {"FACTORY_TASKS_DB": str(self.base / "tasks.db"),
                                                   "PATH": f"{gh}:{os.environ['PATH']}"})):
            patch.start()
            self.addCleanup(patch.stop)
        self.tasks("1", "2")

    def push(self) -> None:
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "change", cwd=self.repo)
        git("push", "-q", "origin", "HEAD:main", cwd=self.repo)

    def tasks(self, *keys: str) -> None:
        TaskStore().apply(SHOP, "memory", [Task(key=k, title=f"Task {k}", kind="feature", status="approved",
                                                updated="2026-12-01T00:00:00Z") for k in keys], full=True)

    def step(self, run: runlog.Run, name: str, **env: str) -> dict[str, str]:
        out = outputs.folder(run.id, name, 1)
        out.mkdir(parents=True, exist_ok=True)
        return {"FACTORY_RUN": run.id, "FACTORY_OUT": str(out), "FACTORY_RESULT": str(outputs.result_path(out)), **env}

    def keep(self, run: runlog.Run, name: str, result: str = "ok", **files: Any) -> None:
        """The step's row ended, with the files in its folder recorded as kept."""
        out = outputs.folder(run.id, name, 1)
        out.mkdir(parents=True, exist_ok=True)
        for file, body in files.items():
            (out / f"{file}.json").write_text(body if isinstance(body, str) else json.dumps(body))
        row = runlog.begin(run.id, name)
        runlog.output_begin(run.id, row.seq, name, 1, "")
        runlog.output_end(run.id, row.seq, kept=[{"name": p.name, "bytes": p.stat().st_size, "sha256": ""}
                                                 for p in sorted(out.iterdir())])
        runlog.end(run.id, result)

    def look(self, trigger: str = "schedule", triage: dict[str, Any] | str | None = None,
             result: str = "ok", refused: dict[str, str] | None = None) -> dict[str, Any]:
        """A dispatch run to its end: what `look` reported, with its queue; the triage, when it asked for one."""
        run = runlog.start(SHOP, "", DISPATCH, executor="engine", trigger=trigger)
        env = self.step(run, "look")
        light = self.base / "light"  # where a light run's steps work: no checkout
        light.mkdir(exist_ok=True)
        dispatch_steps.look(env, light)
        said = json.loads(Path(env["FACTORY_RESULT"]).read_text())
        self.keep(run, "look")
        if not said["outcome"] and triage is not None:
            self.keep(run, "triage", triage=triage)
            if result == "ok":
                self.keep(run, "start", refused=refused or {})
        runlog.finish(run.id, result)
        return {**said, "queue": dispatch.kept(run, "queue.json")}

    def test_look_writes_the_queue_for_the_agent(self):
        got = self.look()
        self.assertEqual((got["outcome"], got["summary"]), ("", "2 ready, 0 held, 1 free of 1"))
        queue_ = got["queue"]
        self.assertEqual([c["key"] for c in queue_["ready"]], ["1", "2"])
        self.assertEqual((queue_["ready"][0]["flows"], queue_["ready"][0]["asks"]), ([MAIN, "quick-change"], [MAIN]))
        self.assertEqual((queue_["free"], queue_["prs"], queue_["auto_approve"]), (1, [4, 5], "standard"))

    def test_look_is_idle_with_nothing_approved_no_free_slot_or_no_tracker(self):
        holder = runlog.start(SHOP, "", MAIN, target="task", subject="1", data={runlog.SLOT: "yes"})
        got = self.look()
        self.assertEqual((got["outcome"], got["queue"]["free"], got["queue"]["prs"]), ("idle", 0, None))  # gh not asked
        runlog.finish(holder.id, "ok")
        self.tasks()
        self.assertEqual((self.look()["outcome"], self.look()["summary"]), ("idle", "nothing is approved"))
        (self.repo / ".factory/tasks.toml").unlink()
        self.push()
        got = self.look()
        self.assertEqual(got["outcome"], "idle")
        self.assertIn("keeps no tasks in a tracker yet", got["summary"])

    def test_pull_requests_that_cannot_be_read_are_said_and_do_not_stop_it(self):
        self.prs.unlink()
        got = self.look()
        self.assertEqual((got["outcome"], got["queue"]["prs"]), ("", None))

    def test_the_same_queue_is_put_to_the_agent_again_only_when_it_changes_never_by_the_clock(self):
        none = {"starts": [], "skipped": [{"task": "1", "why": "its files are in PR 4"}]}
        self.assertEqual(self.look(triage=none)["outcome"], "")
        for trigger in ("schedule", "event"):
            got = self.look(trigger)
            self.assertEqual((got["outcome"], "unchanged since the last triage" in got["summary"]), ("idle", True))
        self.assertEqual(self.look("manual")["outcome"], "")  # a person who starts it is answered
        self.assertEqual(self.look()["outcome"], "idle")  # however long since: the same queue asks no question
        self.prs.write_text("[4]")
        self.assertEqual(self.look()["outcome"], "")  # a pull request closed: it may start now

    def test_at_the_trigger_before_a_run_is_recorded_it_reads_the_same(self):
        """flow.read_at_trigger runs `look` with no run yet: the step's environment names the project and the flow, and an
        event's or a schedule's read answers as the step would in its run."""
        def ahead() -> dict[str, Any]:
            out = self.base / "trigger" / "look-1"
            out.mkdir(parents=True, exist_ok=True)
            env = {"FACTORY_RUN": "", "FACTORY_PROJECT": SHOP, "FACTORY_PROCESS": DISPATCH, "FACTORY_OUT": str(out),
                   "FACTORY_RESULT": str(outputs.result_path(out))}
            dispatch_steps.look(env, self.base)
            return json.loads(Path(env["FACTORY_RESULT"]).read_text())

        self.assertEqual(ahead()["outcome"], "")  # work: the run is recorded
        self.look(triage={"starts": [], "skipped": [{"task": "1", "why": "its files are in PR 4"}]})
        read, ran = ahead(), self.look("event")
        self.assertEqual((read["outcome"], read["summary"]), (ran["outcome"], ran["summary"]))
        self.assertEqual(read["outcome"], "idle")  # unchanged since the last triage: no run
        self.assertEqual(len(runlog.runs(SHOP, DISPATCH)), 2)  # the reads recorded none

    def test_a_failed_triage_is_asked_again(self):
        self.look(triage={"starts": []}, result="failed")
        self.assertEqual(self.look()["outcome"], "")

    def test_a_triage_that_was_not_json_stops_neither_the_next_look_nor_the_page(self):
        self.look(triage="I chose 1", result="failed")
        self.assertEqual(self.passed_over(), {})
        self.assertEqual(self.look()["outcome"], "")  # asked again, as after any failed triage

    def test_a_chosen_task_still_ready_is_triaged_once_more_then_waits(self):
        chose = {"starts": [pick("#1")]}
        self.assertEqual([self.look(triage=chose)["outcome"] for _ in range(3)], ["", "", "idle"])

    def test_start_hands_over_what_holds_and_keeps_why_the_rest_does_not(self):
        run = runlog.start(SHOP, "", DISPATCH, executor="engine")
        file = self.base / "triage.json"
        file.write_text(json.dumps({"starts": [pick("1"), pick("2"), pick("7")]}))
        env = self.step(run, "start", FACTORY_IN_TRIAGE=str(file))
        dispatch_steps.start(env, self.base)
        said = json.loads(Path(env["FACTORY_RESULT"]).read_text())
        self.assertEqual([(s["subject"], s["data"]) for s in outputs.read_starts(Path(env["FACTORY_RESULT"]).parent / "start-1")],
                         [("1", {"design_preapproved": "yes"})])
        self.assertEqual(said["summary"], f"1 → {MAIN} (simple); 2: no free slot; 7: not ready to start")
        self.assertEqual(json.loads(Path(env["FACTORY_OUT"], "refused.json").read_text()),
                         {"2": "no free slot", "7": "not ready to start"})

    def test_a_triage_that_is_not_json_fails_the_step_by_name(self):
        run = runlog.start(SHOP, "", DISPATCH, executor="engine")
        bad = self.base / "triage.json"
        bad.write_text("I chose 1")
        with mock.patch.dict(os.environ, self.step(run, "start", FACTORY_IN_TRIAGE=str(bad))), \
                mock.patch("sys.stderr") as err:
            self.assertEqual(dispatch_steps.main(["start"]), 1)
        self.assertIn("factory dispatch start: triage.json:", err.write.call_args_list[0].args[0])

    def passed_over(self, minutes: int = 0) -> dict[str, str]:
        return dispatch.passed_over(SHOP, DISPATCH, dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=minutes))

    def test_the_last_triage_says_why_a_task_was_left(self):
        self.assertEqual(self.passed_over(), {})  # no triage yet
        self.look(triage={"starts": [pick("1"), pick("#2")], "skipped": [{"task": "#3", "why": "after 1"}, {"task": "4"}]},
                  refused={"2": "no free slot"})
        self.assertEqual(self.passed_over(), {"1": "it could not start: see dispatch's last run", "2": "no free slot",
                                              "3": "passed over: after 1"})
        self.assertEqual(self.passed_over(24 * 60 + 1), {})  # a day later it says nothing
        began = runlog.start(SHOP, "", MAIN, target="task", subject="1")
        runlog.finish(began.id, "failed")
        self.assertEqual(sorted(self.passed_over()), ["2", "3"])  # it started: its failure is the board's to say
        self.look("manual", triage={"starts": []}, result="failed")
        self.assertEqual(self.passed_over(), {})


class DispatchWakesOnEvents(unittest.TestCase):
    """Dispatch starts because what it reads changed, never because a clock ticked: a task approved while a place is
    free, and a run ending (its place freed), each start it at once; its schedule is only the net for a missed event."""

    def test_an_approval_and_a_freed_place_each_start_dispatch_without_a_tick(self):
        listened = flow.events_listened({DISPATCH: sdlc.shipped(DISPATCH)})
        for event, why in (("task.approved", "a task was approved"), ("run.ended", "a run ended: its place is free"),
                           ("run.waiting", "a run waits on a person: it holds no place")):
            with self.subTest(why):
                self.assertIn(event, listened)


class SimpleFlows(Base):
    """The flows a simple task may also take are the ones whose file says `simple`, whatever they are called; a
    project's [dispatch] flows, when it gives them, says instead."""

    def test_they_are_the_flows_marked_simple_unless_the_project_names_them(self):
        from test_flow import FEATURE

        repo = make_project(self.base, {"feature": FEATURE, "fast": {**FEATURE, "name": "Fast", "simple": True}})
        project = sdlc.load(config.load(repo))
        self.assertEqual(sdlc.check(config.load(repo)).errors, [])
        self.assertEqual(dispatch.simple_flows(project), ["fast", "quick-change"])  # its own, and the factory's
        (repo / ".factory.toml").write_text((repo / ".factory.toml").read_text() + '\n[dispatch]\nflows = ["feature"]\n')
        self.assertEqual(dispatch.simple_flows(sdlc.load(config.load(repo))), ["feature"])


class TheDispatchFlow(Base):
    """The project's dispatch flow is the one with a step that starts what the dispatch chose (role
    `dispatch_start`), whatever it is called: a project's own wins over the factory's."""

    def test_it_is_found_by_its_starting_step_not_its_name(self):
        from test_flow import FEATURE

        repo = make_project(self.base)
        self.assertEqual(dispatch.flow_id(sdlc.load(config.load(repo))), "dispatch")  # the factory's own
        pick = {**FEATURE, "name": "Pick", "steps": [{"id": "go", "block": "factory:dispatch-start"}]}
        (repo / ".factory/processes/pick.json").write_text(json.dumps(pick))
        self.assertEqual(dispatch.flow_id(sdlc.load(config.load(repo))), "pick")


if __name__ == "__main__":
    unittest.main()
