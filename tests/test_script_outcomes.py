"""A script step reports a named outcome and routes it through `exits` (sfactory/flow.py `_after`, `cause`, `_reasons`;
outputs.py `read_outcome`; runlog.py `Run.caused`, `Run.routed`): the word is the row's cause, the table says where it goes,
and the same word come again the same way asks a person (`_failed_again`); any other failure takes `on_fail` as before. Through the real layers: a temp
run log, a real git repo, the real flow runner; no model is called.
Run: python3 -m unittest discover -s tests"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import brief, config, engine, flow, outputs, runlog, sdlc  # noqa: E402
from test_flow import SHOP, Base, git, make_project  # noqa: E402

# The gate's command reads "<word> <exit code>" from $GATE_CTL: it writes the word ("-" for none) to its result file
# beside a summary, then exits with the code.
GATE = """read w c < "$GATE_CTL"
[ "$w" != - ] && printf '{"summary": "the gate says %s", "outcome": "%s"}' "$w" "$w" > "$FACTORY_RESULT"
echo "gate: $w"
exit "${c:-1}"
"""


def flow_of(*steps: dict) -> dict:
    return {"name": "Route", "description": "Routes a script's outcome.", "runs_in": ["session"],
            "triggers": [{"manual": True}], "steps": list(steps)}


ROUTE = flow_of(
    {"id": "work", "block": "repo:ok", "stage": "Work"},
    {"id": "name", "block": "repo:ok"},  # the normal pass falls through past the side steps
    {"id": "sync", "block": "repo:build", "description": "Sync", "side": True},
    {"id": "recheck", "block": "repo:ok", "side": True, "exits": {"ok": "check"}},
    {"id": "check", "block": "repo:gate", "description": "Check", "exits": {"conflict": "sync"},
     "on_fail": {"back_to": "work"}},
    {"id": "land", "block": "repo:ok"},
)
# the same word the block reports, with no exit for it: a plain failure
NO_EXIT = flow_of(
    {"id": "work", "block": "repo:ok"},
    {"id": "check", "block": "repo:gate", "on_fail": {"back_to": "work"}},
    {"id": "land", "block": "repo:ok"},
)
# a word routed to `end`: the run ends failed
TO_END = flow_of(
    {"id": "work", "block": "repo:ok"},
    {"id": "check", "block": "repo:gate", "exits": {"conflict": "end"}, "on_fail": {"back_to": "work"}},
    {"id": "land", "block": "repo:ok"},
)
# a word that leads back to earlier work, reported by a step that passes
BACK = flow_of(
    {"id": "work", "block": "repo:ok"},
    {"id": "check", "block": "repo:gate", "exits": {"conflict": "work"}},
    {"id": "land", "block": "repo:ok"},
)
# a routed step that must make a file: a command that passes but leaves no file is a plain failure, whatever it said
MAKES = flow_of(
    {"id": "work", "block": "repo:ok"},
    {"id": "check", "block": "repo:gate", "makes": ["gate.md"], "exits": {"conflict": "work"},
     "on_fail": {"back_to": "work"}},
    {"id": "land", "block": "repo:ok"},
)
# a routed step the world may also fail: each cause is its own
MIXED = flow_of(
    {"id": "work", "block": "repo:ok"},
    {"id": "sync", "block": "repo:build", "description": "Sync"},
    {"id": "check", "block": "repo:gate", "exits": {"conflict": "sync"}, "transient_exits": [75],
     "on_fail": {"back_to": "work"}},
    {"id": "land", "block": "repo:ok"},
)
# two agent steps with a continue and a transient script between: what starts a round of the catch-up merge
ROUND = flow_of(
    {"id": "work", "block": "repo:build", "description": "Work"},
    {"id": "check", "block": "repo:plain", "on_fail": {"back_to": "work"}},
    {"id": "go-on", "block": "repo:plain", "description": "Go on", "on_fail": "continue"},
    {"id": "flaky", "block": "repo:plain", "description": "Flaky", "transient_exits": [75]},
    {"id": "brief", "block": "repo:build", "description": "Brief"},
)
# a side step first in the list: the run starts on the normal pass, and reaches it only by its route
SIDE_FIRST = flow_of(
    {"id": "fix", "block": "repo:ok", "side": True, "exits": {"ok": "land"}},
    {"id": "check", "block": "repo:gate", "exits": {"conflict": "fix"}},
    {"id": "land", "block": "repo:ok"},
)
# what every flow did before: a script with no exits
PLAIN = flow_of(
    {"id": "work", "block": "repo:ok"},
    {"id": "check", "block": "repo:plain", "on_fail": {"back_to": "work"}},
    {"id": "go-on", "block": "repo:plain", "on_fail": "continue"},
    {"id": "flaky", "block": "repo:plain", "transient_exits": [75]},
    {"id": "land", "block": "repo:build"},
)


class Outcomes(Base):
    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, {"route": ROUTE, "no-exit": NO_EXIT, "plain": PLAIN, "to-end": TO_END, "back": BACK,
                                             "makes": MAKES, "mixed": MIXED, "round": ROUND,
                                             "side-first": SIDE_FIRST})
        script = self.base / "gate.sh"
        script.write_text(GATE)
        blocks = {
            "ok.toml": 'kind = "script"\nname = "Ok"\ndoes = "Passes."\nrun = ["true"]\nruns_in = ["session"]\n',
            "gate.toml": f'kind = "script"\nname = "Gate"\ndoes = "Gates."\nrun = ["sh {script}"]\n'
                         'runs_in = ["session"]\noutcomes = ["conflict"]\n',
            "plain.toml": f'kind = "script"\nname = "Plain"\ndoes = "Runs."\nrun = ["sh {script}"]\n'
                          'runs_in = ["session"]\n',
        }
        for name, text in blocks.items():
            (self.repo / ".factory/blocks" / name).write_text(text)
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "blocks", cwd=self.repo)
        self.ctl = self.base / "ctl"
        env = mock.patch.dict(os.environ, {"GATE_CTL": str(self.ctl)})
        env.start()
        self.addCleanup(env.stop)
        self.p = sdlc.load(config.load(self.repo))
        self.assertEqual(sdlc.check(config.load(self.repo)).errors, [])

    def start(self, process: str = "route") -> str:
        return runlog.start(SHOP, str(self.repo), process).id

    def next(self, run_id: str) -> str:
        view = flow.advance(self.p, runlog.get(run_id))
        return view["step"]["id"] if view["state"] == "step" else f"done:{view['result']}"

    def gate(self, word: str, code: int = 1) -> None:
        self.ctl.write_text(f"{word} {code}\n")

    def step(self, run_id: str, step: str) -> dict:
        """Run the step the run is at (a script executes; an agent begins and ends ok)."""
        self.assertEqual(self.next(run_id), step)
        if self.entry(run_id, step)["kind"] == "agent":
            flow.begin(self.p, run_id, step)
            return flow.end(self.p, run_id, step, "ok")
        return flow.execute(self.p, run_id, step)

    def entry(self, run_id: str, step: str) -> dict:
        return {e["id"]: e for e in flow.plan(self.p, runlog.get(run_id).process)}[step]

    def asks(self, run_id: str, step: str) -> str:
        """The question the run waits on at `step`, the same failure come again."""
        view = flow.advance(self.p, runlog.get(run_id))
        self.assertEqual((view["state"], view["step"]["id"], view["how"]), ("step", step, "ask"), view)
        self.assertEqual(view["outcomes"], [flow.CONTINUE, flow.STOP])
        return view["question"]

    def to_check(self, run_id: str) -> None:
        self.step(run_id, "work")
        self.step(run_id, "name")


# a flow whose first step reads, with no checkout, whether there is anything to do: `idle` ends it
LOOK_FIRST = flow_of(
    {"id": "look", "block": "repo:look", "exits": {"idle": "end"}},
    {"id": "work", "block": "repo:ok"},
)
LOOK_ELSEWHERE = flow_of(  # the same step, its `idle` routed elsewhere: the run decides, not the trigger
    {"id": "look", "block": "repo:look", "exits": {"idle": "work"}},
    {"id": "work", "block": "repo:ok"},
)


class AtTheTrigger(Base):
    """A flow decides at its trigger when its first step needs no checkout and routes `idle` to the end
    (sdlc.trigger_read): the engine runs that step's own commands before a run is recorded, and only their `idle`
    starts none."""

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, {"look-first": LOOK_FIRST, "look-elsewhere": LOOK_ELSEWHERE,
                                             "route": ROUTE})
        script = self.base / "gate.sh"
        script.write_text(GATE)
        blocks = {
            "ok.toml": 'kind = "script"\nname = "Ok"\ndoes = "Passes."\nrun = ["true"]\nruns_in = ["session"]\n',
            "look.toml": f'kind = "script"\nname = "Look"\ndoes = "Looks."\nrun = ["sh {script}"]\n'
                         'runs_in = ["session"]\noutcomes = ["idle"]\ncheckout = false\n',
            "gate.toml": f'kind = "script"\nname = "Gate"\ndoes = "Gates."\nrun = ["sh {script}"]\n'
                         'runs_in = ["session"]\noutcomes = ["conflict"]\n',
        }
        for name, text in blocks.items():
            (self.repo / ".factory/blocks" / name).write_text(text)
        git("add", "-A", cwd=self.repo)
        git("commit", "-qm", "blocks", cwd=self.repo)
        self.ctl = self.base / "ctl"
        self.enterContext(mock.patch.dict(os.environ, {"GATE_CTL": str(self.ctl)}))
        self.p = sdlc.load(config.load(self.repo))
        self.assertEqual(sdlc.check(config.load(self.repo)).errors, [])

    def read(self, word: str, code: int) -> tuple[bool, str] | None:
        self.ctl.write_text(f"{word} {code}\n")
        got = flow.read_at_trigger(self.p, "look-first", executor="session")
        return None if got is None else (got.idle, got.said)

    def test_only_a_checkout_free_first_step_that_routes_idle_to_the_end_decides_at_the_trigger(self):
        self.assertEqual(sdlc.trigger_read(self.p, "look-first")["id"], "look")
        self.assertEqual(sdlc.trigger_read(self.p, "landing")["id"], "look")  # the factory's own lane
        for pid in ("look-elsewhere", "route"):
            self.assertIsNone(sdlc.trigger_read(self.p, pid), pid)

    def test_the_read_is_the_steps_own_command_and_only_its_idle_starts_no_run(self):
        self.assertEqual(self.read("idle", 0), (True, "the gate says idle"))  # nothing to do: no run
        self.assertEqual(self.read("-", 0)[0], False)  # work: the run is recorded as any start
        idle, said = self.read("idle", 1)  # a read that failed is never taken for idle: the run says why
        self.assertEqual((idle, said.startswith("the read failed: ")), (False, True))
        self.assertIsNone(flow.read_at_trigger(self.p, "route", executor="session"))  # the run decides
        run_id = runlog.start(SHOP, str(self.repo), "look-first").id  # the step in a run gives the same answer
        self.ctl.write_text("idle 0\n")
        flow.execute(self.p, run_id, "look")
        view = flow.advance(self.p, runlog.get(run_id))
        self.assertEqual((view["state"], view.get("result")), ("done", "ok"))

    def test_check_names_each_flow_that_decides_at_its_trigger(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(sdlc.main(["check"], config.load(self.repo)), 0)
        self.assertIn("decides at its trigger: look-first (its step `look` reads; `idle` starts no run)", out.getvalue())
        self.assertNotIn("look-elsewhere (", out.getvalue())


class Routing(Outcomes):
    def test_an_ok_exit_jumps_and_a_pass_goes_on(self):
        run_id = self.start()
        self.step(run_id, "work")
        self.step(run_id, "name")
        self.assertEqual(self.next(run_id), "check")  # sync and recheck are passed over
        self.gate("-", 0)
        self.step(run_id, "check")
        self.step(run_id, "land")
        self.assertEqual(self.next(run_id), "done:ok")
        self.assertEqual([s.step for s in runlog.get(run_id).steps], ["work", "name", "check", "land"])

    def test_a_declared_word_is_the_failed_rows_cause_and_routes_to_its_exit(self):
        run_id = self.start()
        self.to_check(run_id)
        self.gate("conflict")
        done = self.step(run_id, "check")
        self.assertFalse(done["ok"])
        row = runlog.get(run_id).steps[-1]
        self.assertEqual((row.step, row.result, row.cause), ("check", "failed", "conflict"))
        self.assertEqual(self.next(run_id), "sync")
        run = runlog.get(run_id)
        self.assertEqual((run.caused("check", "conflict"), run.failures("check")), (1, 0))  # no on_fail retry used
        self.step(run_id, "sync")
        self.step(run_id, "recheck")
        self.gate("-", 0)
        self.step(run_id, "check")
        self.step(run_id, "land")
        self.assertEqual(self.next(run_id), "done:ok")
        self.assertEqual([s.step for s in runlog.get(run_id).steps].count("work"), 1)  # earlier work ran once

    def test_an_undeclared_word_takes_on_fail(self):
        run_id = self.start()
        self.to_check(run_id)
        self.gate("flaky")
        self.step(run_id, "check")
        row = runlog.get(run_id).steps[-1]
        self.assertEqual((row.result, row.cause), ("failed", runlog.CHANGE))
        self.assertEqual(self.next(run_id), "work")
        self.assertEqual(runlog.get(run_id).failures("check"), 1)

    def test_a_declared_word_the_step_has_no_exit_for_takes_on_fail(self):
        run_id = self.start("no-exit")
        self.step(run_id, "work")
        self.gate("conflict")
        self.step(run_id, "check")
        self.assertEqual(runlog.get(run_id).steps[-1].cause, runlog.CHANGE)  # not routed, so a plain failure
        self.assertEqual(self.next(run_id), "work")
        self.step(run_id, "work")
        self.step(run_id, "check")
        self.assertIn("`check` failed the same way again", self.asks(run_id, "check"))  # the same: a person decides

    def test_a_routed_word_that_comes_again_the_same_way_asks_and_continue_routes_it(self):
        run_id = self.start()
        self.to_check(run_id)
        self.gate("conflict")
        self.step(run_id, "check")
        self.step(run_id, "sync")
        self.step(run_id, "recheck")
        self.step(run_id, "check")
        question = self.asks(run_id, "check")
        self.assertIn("Try 1 (attempt 1): ", question)
        self.assertIn("Try 2 (attempt 2): ", question)
        flow.answer(self.p, run_id, "check", flow.CONTINUE, who="cli", person=True)
        run = runlog.get(run_id)
        self.assertEqual((run.steps[-1].result, run.steps[-1].cause), ("failed", "conflict"))
        self.assertEqual(self.next(run_id), "sync")  # as the word routes

    def test_a_passing_steps_routed_word_goes_to_its_exit(self):
        run_id = self.start()
        self.to_check(run_id)
        self.gate("conflict", 0)
        self.assertTrue(self.step(run_id, "check")["ok"])
        run = runlog.get(run_id)
        self.assertEqual((run.steps[-1].result, run.steps[-1].cause), ("ok", "conflict"))
        self.assertEqual((run.routed("check", "conflict"), run.caused("check", "conflict")), (1, 0))
        self.assertEqual(self.next(run_id), "sync")
        self.assertEqual(runlog.get(run_id).failures("check"), 0)
        self.assertFalse(flow.sent_back(self.p, run, self.entry(run_id, "sync")))  # nothing failed

    def test_a_passing_steps_undeclared_or_unrouted_word_is_ignored(self):
        for process, word in (("route", "flaky"), ("no-exit", "conflict"), ("to-end", "other")):
            with self.subTest(process):
                run_id = self.start(process)
                self.step(run_id, "work")
                if process == "route":
                    self.step(run_id, "name")
                self.gate(word, 0)
                self.assertTrue(self.step(run_id, "check")["ok"])
                self.assertEqual(runlog.get(run_id).steps[-1].cause, "")
                self.assertEqual(self.next(run_id), "land")

    def test_a_passing_steps_word_routed_to_end_ends_the_run_ok(self):
        run_id = self.start("to-end")
        self.step(run_id, "work")
        self.gate("conflict", 0)
        self.step(run_id, "check")
        self.assertEqual(self.next(run_id), "done:ok")

    def test_a_passing_steps_word_that_comes_again_the_same_way_asks_too(self):
        run_id = self.start()
        self.to_check(run_id)
        self.gate("conflict", 0)
        self.step(run_id, "check")
        self.step(run_id, "sync")
        self.step(run_id, "recheck")
        self.step(run_id, "check")
        self.asks(run_id, "check")
        flow.answer(self.p, run_id, "check", flow.CONTINUE, who="cli", person=True)
        run = runlog.get(run_id)
        self.assertEqual((run.steps[-1].result, run.steps[-1].cause), ("ok", "conflict"))  # ended as it would have
        self.assertEqual(self.next(run_id), "sync")

    def test_a_passing_word_that_leads_back_asks_when_it_comes_again_the_same_way(self):
        run_id = self.start("back")
        self.gate("conflict", 0)
        self.step(run_id, "work")
        self.step(run_id, "check")
        self.step(run_id, "work")
        self.step(run_id, "check")
        self.asks(run_id, "check")
        flow.answer(self.p, run_id, "check", flow.STOP, who="cli", person=True)
        self.assertEqual(runlog.get(run_id).result, "stopped")

    def test_a_word_routed_to_end_ends_the_run_failed(self):
        run_id = self.start("to-end")
        self.step(run_id, "work")
        self.gate("conflict")
        self.step(run_id, "check")
        self.assertEqual(runlog.get(run_id).steps[-1].cause, "conflict")
        self.assertEqual(self.next(run_id), "done:failed")
        self.assertEqual(runlog.get(run_id).result, "failed")

    def test_a_passing_command_that_made_no_file_is_a_plain_failure_whatever_it_said(self):
        run_id = self.start("makes")
        self.step(run_id, "work")
        self.gate("conflict", 0)  # the command passes and names a word, but leaves no gate.md
        done = self.step(run_id, "check")
        self.assertFalse(done["ok"])
        self.assertIn("did not make gate.md", done["outputs"]["note"])
        row = runlog.get(run_id).steps[-1]
        self.assertEqual((row.result, row.cause), ("failed", runlog.CHANGE))  # the work's failure: on_fail takes it and counts it
        self.assertEqual(self.next(run_id), "work")
        self.assertEqual(runlog.get(run_id).failures("check"), 1)

    def test_a_routed_word_and_the_worlds_failure_are_each_their_own_cause(self):
        run_id = self.start("mixed")
        self.step(run_id, "work")
        self.step(run_id, "sync")
        self.gate("-", 75)
        self.step(run_id, "check")
        self.assertEqual(self.next(run_id), "check")  # the world: the same step again
        self.gate("conflict")
        self.step(run_id, "check")
        self.assertEqual(self.next(run_id), "sync")  # the word routes: another cause than the world's
        self.step(run_id, "sync")
        self.gate("-", 75)
        self.step(run_id, "check")
        self.asks(run_id, "check")  # the world's, the same as before: a person decides
        run = runlog.get(run_id)
        self.assertEqual((run.caused("check", runlog.WORLD), run.caused("check", "conflict"), run.failures("check")), (1, 1, 0))

    def test_cause_names_only_a_word_the_block_declares_and_the_step_routes(self):
        entry = {"outcomes": ["conflict"], "exits": {"conflict": "sync"}, "transient_exits": [75]}
        failed = [{"code": 75, "blocking": True}]
        self.assertEqual(flow.cause(entry, failed, "conflict"), "conflict")
        self.assertEqual(flow.cause(entry, failed, "other"), runlog.WORLD)
        self.assertEqual(flow.cause({**entry, "exits": {}}, [{"code": 1, "blocking": True}], "conflict"), runlog.CHANGE)
        self.assertEqual(flow.cause({**entry, "outcomes": []}, [{"code": 1, "blocking": True}], "conflict"), runlog.CHANGE)


class EngineVerbs(unittest.TestCase):
    """`factory engine <verb>` inside a run is the run's own build's, whatever is current by now."""

    def test_a_verb_goes_to_the_runs_interpreter_when_it_has_one_else_to_the_current_builds(self):
        done = mock.Mock(returncode=0)
        with mock.patch.object(engine, "engine_cli", return_value=done) as cli, \
                mock.patch.object(engine, "current_build", return_value="b2"), \
                mock.patch.dict(os.environ, {"FACTORY_ENGINE_PYTHON": "/builds/b1/python"}):
            self.assertEqual(engine.main(["support", "step", "open"]), 0)
            del os.environ["FACTORY_ENGINE_PYTHON"]
            self.assertEqual(engine.main(["support", "step", "open"]), 0)
        self.assertEqual([c.args for c in cli.call_args_list], [
            (Path("/builds/b1/python"), "support", "step", "open"),
            (engine.BUILDS / "b2/.venv/bin/python", "support", "step", "open")])


class SideFirst(Outcomes):
    def test_a_run_never_starts_on_a_side_step(self):
        run_id = self.start("side-first")
        self.gate("conflict")
        self.step(run_id, "check")  # the first step of the normal pass, not `fix`
        self.step(run_id, "fix")  # entered by its route
        self.step(run_id, "land")
        self.assertEqual(self.next(run_id), "done:ok")


class SentBack(Outcomes):
    def test_a_step_first_entered_by_an_outcome_route_is_told_why(self):
        run_id = self.start()
        self.to_check(run_id)
        self.gate("conflict")
        self.step(run_id, "check")
        sync = self.entry(run_id, "sync")
        run = runlog.get(run_id)
        self.assertTrue(flow.sent_back(self.p, run, sync))
        said = flow.feedback(self.p, run, sync)
        self.assertTrue(said.startswith("This step runs again. What sent it back:\n- Check failed: "), said)
        self.assertIn("gate: conflict", said)
        began = flow.begin(self.p, run_id, "sync")
        self.assertIn(said, began["context"])
        self.assertNotIn("previous.md", began["context"])  # a first entry has no last attempt to read
        self.assertEqual(flow.reentry_files(runlog.get(run_id), sync, began["attempt"]), [])

    def test_a_first_entry_after_a_plain_failure_is_not_sent_back(self):
        run_id = self.start("plain")
        self.step(run_id, "work")
        self.gate("-", 0)
        self.step(run_id, "check")
        self.gate("conflict")  # a word its block (no `outcomes`) does not report
        self.step(run_id, "go-on")  # fails, and `continue` goes on to the next step
        run = runlog.get(run_id)
        self.assertEqual((run.steps[-1].result, run.steps[-1].cause), ("failed", runlog.CHANGE))
        self.assertEqual(self.next(run_id), "flaky")
        flaky = self.entry(run_id, "flaky")
        self.assertFalse(flow.sent_back(self.p, run, flaky))
        self.assertEqual(flow.feedback(self.p, run, flaky), "")


class CatchUp(Outcomes):
    """The catch-up merge runs before the round's first agent step: a round starts at a row that sent the run back,
    never at a failure that sent nothing back (the world's, or one `on_fail: continue` goes on past)."""

    def rows(self, *rows: tuple[str, str, str]) -> runlog.Run:
        run_id = runlog.start(SHOP, str(self.repo), "round", executor="engine").id
        for step, result, cause in rows:
            runlog.begin(run_id, step)
            runlog.end(run_id, result, cause=cause or (runlog.CHANGE if result == "failed" else ""))
        return runlog.get(run_id)

    FIRST = (("work", "ok", ""), ("check", "ok", ""), ("go-on", "ok", ""), ("flaky", "ok", ""), ("brief", "ok", ""),
             ("check", "failed", ""))  # check sends the run back to work

    def test_a_failure_that_sends_nothing_back_starts_no_round(self):
        brief = {e["id"]: e for e in flow.plan(self.p, "round")}["brief"]
        for failed, cause in (("go-on", ""), ("flaky", runlog.WORLD)):
            with self.subTest(failed):
                run = self.rows(*self.FIRST, ("work", "ok", ""), ("check", "ok", ""), (failed, "failed", cause))
                runlog.finish(run.id, "ok")
                self.assertTrue(flow.sent_back(self.p, run, brief))  # check failed since brief's last attempt
                self.assertNotIn(f"- {self.entry(run.id, failed)['name']} failed", flow.feedback(self.p, run, brief))  # it sent nothing back
                self.assertFalse(flow.catches_up(self.p, run, brief))  # work, an agent step, began after check failed

    def test_the_engines_failure_or_a_resumed_step_starts_no_round(self):
        brief = {e["id"]: e for e in flow.plan(self.p, "round")}["brief"]
        for cause in (runlog.ENGINE, runlog.RESUMED):
            with self.subTest(cause):
                run = self.rows(*self.FIRST, ("work", "ok", ""), ("check", "ok", ""), ("go-on", "ok", ""),
                                ("flaky", "ok", ""), ("brief", "failed", cause))
                runlog.finish(run.id, "ok")
                self.assertFalse(flow.sent_back(self.p, run, brief))  # it runs again, but nothing sent it back
                self.assertFalse(flow.catches_up(self.p, run, brief))

    def test_an_agent_step_skipped_has_not_begun_the_round(self):
        run = self.rows(*self.FIRST, ("work", "skipped", ""))  # its `when` unset: it did no work
        self.assertTrue(flow.catches_up(self.p, run, self.entry(run.id, "brief")))

    def test_the_rounds_first_agent_step_catches_up(self):
        run = self.rows(*self.FIRST)
        self.assertTrue(flow.catches_up(self.p, run, self.entry(run.id, "work")))
        runlog.finish(run.id, "ok")
        run = self.rows(*self.FIRST, ("work", "ok", ""), ("check", "ok", ""))
        self.assertFalse(flow.catches_up(self.p, run, self.entry(run.id, "brief")))


class ShippedBehaviour(Outcomes):
    """A script with no `exits` routes as every flow did before."""

    def test_on_fail_back_to_goes_back_and_the_same_failure_again_asks(self):
        run_id = self.start("plain")
        self.step(run_id, "work")
        self.gate("-")
        self.step(run_id, "check")
        self.assertEqual(self.next(run_id), "work")
        self.step(run_id, "work")
        self.step(run_id, "check")
        self.asks(run_id, "check")

    def test_continue_goes_on_and_a_transient_cause_runs_it_again(self):
        run_id = self.start("plain")
        self.step(run_id, "work")
        self.gate("-", 0)
        self.step(run_id, "check")
        self.gate("-")
        self.step(run_id, "go-on")
        self.assertEqual(self.next(run_id), "flaky")
        self.gate("-", 75)
        self.step(run_id, "flaky")
        self.assertEqual(runlog.get(run_id).steps[-1].cause, runlog.WORLD)
        self.assertEqual(self.next(run_id), "flaky")  # the world failed: the same step again
        self.step(run_id, "flaky")
        self.asks(run_id, "flaky")  # the same way: a person decides


# Test 1's merge gate: a real merge probe of origin/main in the run's worktree, always aborted (no merge is left open).
# A conflict writes the word `conflict` and fails; $PROBE_FAILS makes it fail with no word (the work's failure).
PROBE = """[ -n "$PROBE_FAILS" ] && { echo "the gate is red"; exit 1; }
git fetch -q origin main
if git merge -q --no-commit --no-ff origin/main > /dev/null 2>&1; then git merge --abort 2> /dev/null; exit 0; fi
git merge --abort 2> /dev/null
printf '{"summary": "merge conflict with main", "outcome": "conflict", "facts": {"against": "%s"}}' \
    "$(git rev-parse origin/main)" > "$FACTORY_RESULT"
echo "merge conflict with main at $(git rev-parse --short origin/main)"
exit 1
"""
# Test 1's flow, shaped like feature-delivery's end: the normal pass falls through past the side steps sync and
# recheck; a conflict at the gate takes them, then the push, the brief (an agent after the push) and the head-bound
# decision again
CONFLICT = {
    "name": "Conflict", "description": "A conflict at the gate takes a short path.", "runs_in": ["session", "engine"],
    "triggers": [{"manual": True}],
    "steps": [
        {"id": "work", "block": "repo:build", "description": "Build"},
        {"id": "push", "block": "repo:push", "description": "Push"},
        {"id": "name", "block": "repo:ok", "description": "Name"},
        {"id": "sync", "block": "repo:build", "description": "Resolve the conflict", "side": True},
        {"id": "recheck", "block": "repo:ok", "description": "Recheck", "side": True, "exits": {"ok": "push"}},
        {"id": "brief", "block": "repo:build", "description": "Write the brief"},
        {"id": "ask", "block": "factory:approve", "description": "Approve the merge", "asks": "always", "binds": "head",
         "exits": {"changes": "work", "rejected": "end"}},
        {"id": "check", "block": "repo:probe", "description": "Wait for the merge gate", "exits": {"conflict": "sync"},
         "on_fail": {"back_to": "work"}},
        {"id": "land", "block": "repo:ok", "description": "Land", "requires": {"ask": "approved"}},
    ],
}


class RealConflict(Base):
    """Test 1, end to end: an engine run in its own worktree, a bare origin whose main edits the line the branch edits,
    the merge gate's real merge probe, the real catch-up merge before `sync`, and the decision bound to the head. The
    test does only what an agent and a person would: edit the file, resolve it, answer."""

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, {"conflict": CONFLICT})
        self.seed = self.base / "seed"
        files = {
            "a.txt": "base\n",
            "scripts/probe.sh": PROBE,
            ".factory/blocks/ok.toml": 'kind = "script"\nname = "Ok"\ndoes = "Passes."\nrun = ["true"]\n'
                                       'runs_in = ["session", "engine"]\n',
            ".factory/blocks/push.toml": 'kind = "script"\nname = "Push"\ndoes = "Pushes."\n'
                                         'run = ["git push -q origin HEAD"]\nruns_in = ["session", "engine"]\n',
            ".factory/blocks/probe.toml": 'kind = "script"\nname = "Probe"\ndoes = "Probes the merge."\n'
                                          'run = ["sh scripts/probe.sh"]\nruns_in = ["session", "engine"]\n'
                                          'outcomes = ["conflict"]\n',
        }
        for rel, text in files.items():
            (self.seed / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.seed / rel).write_text(text)
        git("add", "-A", cwd=self.seed)
        git("commit", "-qm", "the gate", cwd=self.seed)
        git("push", "-q", "origin", "main", cwd=self.seed)
        git("fetch", "-q", "origin", cwd=self.repo)
        self.tree = self.base / "worktree"
        git("worktree", "add", "-q", "-b", "work", str(self.tree), "origin/main", cwd=self.repo)
        at = flow.at_ref(self.repo, "origin/main")
        self.p = at.__enter__()
        self.addCleanup(at.__exit__, None, None, None)
        self.assertEqual(sdlc.check(config.load(self.tree)).errors, [])  # the tree is origin's main
        self.run_id = runlog.start(SHOP, str(self.tree), "conflict", target="task", subject="T-9", executor="engine").id

    def main_moves(self, text: str) -> None:
        (self.seed / "a.txt").write_text(text)
        git("commit", "-qam", "main moves", cwd=self.seed)
        git("push", "-q", "origin", "main", cwd=self.seed)

    def next(self) -> str:
        view = flow.advance(self.p, runlog.get(self.run_id))
        return view["step"]["id"] if view["state"] == "step" else f"done:{view['result']}"

    def script(self, step: str) -> dict:
        self.assertEqual(self.next(), step)
        return flow.execute(self.p, self.run_id, step)

    def entry(self, step: str) -> dict:
        return {e["id"]: e for e in flow.plan(self.p, "conflict")}[step]

    def agent(self, step: str) -> dict:
        self.assertEqual(self.next(), step)
        began = flow.begin(self.p, self.run_id, step)
        self.assertTrue(flow.end(self.p, self.run_id, step, "ok")["ok"])
        return began

    def approve(self) -> None:
        self.assertEqual(self.next(), "ask")
        flow.answer(self.p, self.run_id, "ask", "approved", who="p", person=True)

    def head(self) -> str:
        return git("rev-parse", "HEAD", cwd=self.tree)

    def to_the_gate(self) -> str:
        """(1) the work edits the line; it is pushed, named and briefed; the person approves the head. Returns that
        head."""
        self.assertEqual(self.next(), "work")
        flow.begin(self.p, self.run_id, "work")
        (self.tree / "a.txt").write_text("branch\n")
        self.assertTrue(flow.end(self.p, self.run_id, "work", "ok")["ok"])
        self.script("push")
        self.script("name")
        self.agent("brief")
        self.approve()
        return self.head()

    def conflict_then_sync(self, resolved: str) -> dict:
        """The gate reports `conflict`; `sync` begins on the real catch-up merge, the test resolves it, sync ends."""
        done = self.script("check")
        self.assertFalse(done["ok"])
        row = runlog.get(self.run_id).steps[-1]
        self.assertEqual((row.step, row.result, row.cause), ("check", "failed", "conflict"), done)  # what it said
        self.assertEqual(self.next(), "sync")
        began = flow.begin(self.p, self.run_id, "sync")
        self.assertTrue(began["ok"], began)
        self.assertIn("UU a.txt", git("status", "--porcelain", cwd=self.tree))  # the factory's merge, left open
        (self.tree / "a.txt").write_text(resolved)
        self.assertTrue(flow.end(self.p, self.run_id, "sync", "ok")["ok"])
        return began

    def test_a_real_conflict_takes_the_short_path_and_the_person_is_asked_again(self):
        first = self.to_the_gate()
        self.main_moves("main\n")  # (2) main edits the same line
        began = self.conflict_then_sync("branch and main\n")  # (3), (4)
        self.assertIn("This step runs again. What sent it back:\n- Wait for the merge gate failed: ", began["context"])
        self.assertIn("merge conflict with main", began["context"])
        self.assertIn("The factory merges origin/main into the branch before this step", began["context"])
        merged = self.head()
        parents = git("rev-list", "--parents", "-n", "1", merged, cwd=self.tree).split()
        self.assertEqual(len(parents), 3)  # a merge commit: the branch's work and main's
        self.assertEqual((self.tree / "a.txt").read_text(), "branch and main\n")
        self.script("recheck")  # (5) the gate on the merged tree, then the push again
        self.script("push")
        self.assertEqual(git("rev-parse", "origin/work", cwd=self.tree), merged)
        self.script("name")
        self.agent("brief")
        self.assertEqual(self.next(), "ask")
        why = flow.unmet(self.p, runlog.get(self.run_id), self.entry("land"))  # (6) the old yes is for the old head
        self.assertIn(f"was given for the work at {first[:10]}, and the work is now at {merged[:10]}", why)
        self.assertIn("must be asked again", why)
        self.approve()  # (7) asked again, at the new head
        self.assertEqual(runlog.get(self.run_id).steps[-1].basis, merged)
        self.assertTrue(self.script("check")["ok"])  # main is in the branch now: the probe merges cleanly
        self.assertEqual(flow.unmet(self.p, runlog.get(self.run_id), self.entry("land")), "")
        self.assertTrue(self.script("land")["ok"])
        self.assertEqual(self.next(), "done:ok")
        ran = [s.step for s in runlog.get(self.run_id).steps]
        self.assertEqual(ran, ["work", "push", "name", "brief", "ask", "check", "sync", "recheck", "push", "name",
                               "brief", "ask", "check", "land"])  # the work before was not done again
        self.assertEqual(git("status", "--porcelain", cwd=self.tree), "")

    def test_main_moving_again_goes_round_again_and_sync_is_told_of_the_gate_again(self):
        self.to_the_gate()
        self.main_moves("main\n")
        self.conflict_then_sync("branch and main\n")
        for step in ("recheck", "push", "name"):
            self.script(step)
        self.agent("brief")
        self.main_moves("main again\n")  # (8) main moves while the person reads
        self.approve()
        began = self.conflict_then_sync("branch, main and main again\n")
        self.assertEqual(began["attempt"], 2)
        self.assertIn("- Wait for the merge gate failed: ", began["context"])  # the existing re-entry rule names it
        self.assertIn("Read also, in ", began["context"])  # a second attempt has a previous one to read

    def test_a_step_after_the_push_in_the_same_round_gets_no_catch_up_merge(self):
        self.to_the_gate()
        self.main_moves("main\n")
        self.conflict_then_sync("branch and main\n")
        for step in ("recheck", "push", "name"):
            self.script(step)
        pushed = self.head()
        (self.seed / "b.txt").write_text("elsewhere\n")  # main moves again, on another file: a merge would be clean
        git("add", "b.txt", cwd=self.seed)
        git("commit", "-qm", "main moves elsewhere", cwd=self.seed)
        git("push", "-q", "origin", "main", cwd=self.seed)
        brief = self.entry("brief")
        self.assertTrue(flow.sent_back(self.p, runlog.get(self.run_id), brief))  # it runs again, told why
        began = self.agent("brief")
        self.assertNotIn("The factory merges origin/main", began["context"])
        self.assertEqual(self.head(), pushed)  # no merge after the push: the head the person is asked for is the PR's
        self.assertEqual(git("rev-parse", "origin/work", cwd=self.tree), pushed)
        self.approve()
        self.assertEqual(runlog.get(self.run_id).steps[-1].basis, pushed)

    def test_a_transient_failure_after_the_push_starts_no_new_round(self):
        self.to_the_gate()
        self.main_moves("main\n")
        self.conflict_then_sync("branch and main\n")
        for step in ("recheck", "push"):
            self.script(step)
        pushed = self.head()
        self.assertEqual(self.next(), "name")  # the world fails `name` once (a runner gone), then it passes
        runlog.begin(self.run_id, "name")
        runlog.end(self.run_id, "failed", cause=runlog.WORLD)
        self.script("name")
        (self.seed / "b.txt").write_text("elsewhere\n")  # main moves again, on another file: a merge would be clean
        git("add", "b.txt", cwd=self.seed)
        git("commit", "-qm", "main moves elsewhere", cwd=self.seed)
        git("push", "-q", "origin", "main", cwd=self.seed)
        began = self.agent("brief")
        self.assertNotIn("The factory merges origin/main", began["context"])
        self.assertEqual(self.head(), pushed)  # no merge after the push
        self.approve()
        self.assertEqual(runlog.get(self.run_id).steps[-1].basis, pushed)

    def test_a_resume_after_the_brief_failed_after_the_push_starts_no_new_round(self):
        self.to_the_gate()
        self.main_moves("main\n")
        self.conflict_then_sync("branch and main\n")
        for step in ("recheck", "push", "name"):
            self.script(step)
        pushed = self.head()
        self.assertEqual(self.next(), "brief")  # the brief fails, the run ends failed, a person resumes it
        flow.begin(self.p, self.run_id, "brief")
        flow.end(self.p, self.run_id, "brief", "failed")
        self.assertEqual(self.next(), "done:failed")
        runlog.reopen(self.run_id)
        self.assertEqual(runlog.get(self.run_id).steps[-1].cause, "resumed:change")  # marked, its class kept
        (self.seed / "b.txt").write_text("elsewhere\n")  # main moves again, on another file: a merge would be clean
        git("add", "b.txt", cwd=self.seed)
        git("commit", "-qm", "main moves elsewhere", cwd=self.seed)
        git("push", "-q", "origin", "main", cwd=self.seed)
        began = self.agent("brief")
        self.assertNotIn("The factory merges origin/main", began["context"])
        self.assertEqual(self.head(), pushed)  # no merge after the push
        self.approve()
        self.assertEqual(runlog.get(self.run_id).steps[-1].basis, pushed)

    def test_a_failure_with_no_word_takes_on_fail(self):
        self.to_the_gate()
        self.main_moves("main\n")  # a conflict is there, but the gate fails before it looks: no word
        with mock.patch.dict(os.environ, {"PROBE_FAILS": "1"}):
            self.assertFalse(self.script("check")["ok"])
        row = runlog.get(self.run_id).steps[-1]
        self.assertEqual((row.result, row.cause), ("failed", runlog.CHANGE))
        self.assertEqual(self.next(), "work")  # on_fail: back to the work, and it counts
        self.assertEqual(runlog.get(self.run_id).failures("check"), 1)

    def test_each_conflict_with_a_main_that_moved_goes_round_again_and_asks_nobody(self):
        self.to_the_gate()
        rounds = 3  # any number: each is a conflict with another commit of main, another cause
        for n in range(rounds):
            self.main_moves(f"main {n}\n")
            self.conflict_then_sync(f"resolved {n}\n")
            for step in ("recheck", "push", "name"):
                self.script(step)
            self.agent("brief")
            self.approve()
        self.main_moves("main once more\n")
        self.assertFalse(self.script("check")["ok"])
        self.assertEqual(self.next(), "sync")
        run = runlog.get(self.run_id)
        self.assertEqual((run.caused("check", "conflict"), run.failures("check")), (rounds + 1, 0))
        self.assertNotIn(self.run_id, brief.waiting_runs())


class ShippedFlows(Base):
    """Test 4: the shipped flows take the route they mean, through `flow.advance` on their own plans and a real run log
    (each step's row written as it would end; nothing runs)."""

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base)
        self.p = sdlc.load(config.load(self.repo))

    def walk(self, run_id: str, steps: list[str], result: str = "ok") -> None:
        """Each step in turn is the one `advance` names, and ends (a human step approved)."""
        kinds = {e["id"]: e["kind"] for e in flow.plan(self.p, runlog.get(run_id).process)}
        for step in steps:
            self.assertEqual(self.next(run_id), step)
            runlog.begin(run_id, step)
            runlog.end(run_id, "approved" if kinds[step] == "human" else result,
                       cause=runlog.CHANGE if result == "failed" else "")

    def next(self, run_id: str) -> str:
        view = flow.advance(self.p, runlog.get(run_id))
        return view["step"]["id"] if view["state"] == "step" else f"done:{view['result']}"

    def fails(self, run_id: str, step: str, cause: str = "") -> None:
        self.assertEqual(self.next(run_id), step)
        runlog.begin(run_id, step)
        runlog.end(run_id, "failed", cause=cause or runlog.CHANGE)

    def test_the_shipped_flows_pass_the_check(self):
        self.assertEqual(sdlc.check(config.load(self.repo)).errors, [])

    def test_a_conflict_at_the_merge_gate_takes_the_short_path_in_feature_delivery_and_quality_fix(self):
        for pid in ("feature-delivery", "quality-fix"):
            with self.subTest(pid):
                order = [e["id"] for e in flow.plan(self.p, pid) if not e["side"]]  # a side step is entered by a route
                before = order[:order.index("name-in-pr") + 1]
                run_id = runlog.start(SHOP, str(self.repo), pid).id
                self.walk(run_id, before)
                self.assertEqual(self.next(run_id), "unasked")  # the normal pass falls through past the side steps
                self.walk(run_id, ["unasked", "report-merge", "approve-merge", "queue"])
                self.fails(run_id, "landed", "conflict")  # the lane put it out: git could not merge it
                self.walk(run_id, ["sync", "gate", "bar", "open-pr", "checks", "look", "evals", "name-in-pr", "unasked",
                                   "report-merge", "approve-merge", "queue", "landed"])  # review and CI before you are asked
                ran = [s.step for s in runlog.get(run_id).steps]
                for done in ("build", "docs", "complete"):
                    self.assertLessEqual(ran.count(done), 1, done)  # the work before is not done again
                runlog.finish(run_id, "ok")

    def test_design_to_main_has_no_short_path_and_a_conflict_still_goes_back_to_design(self):
        plan = {e["id"]: e for e in flow.plan(self.p, "design-to-main")}
        self.assertFalse({"sync"} & set(plan))
        self.assertEqual(plan["landed"]["exits"], {"rollout": "end"})
        self.assertEqual(flow.cause(plan["landed"], [], "conflict"), runlog.CHANGE)  # the word is not routed: a plain failure
        order = [i for i, e in plan.items() if not e["side"]]  # a side step is entered by a route
        run_id = runlog.start(SHOP, str(self.repo), "design-to-main").id
        self.walk(run_id, order[:order.index("landed")])
        self.fails(run_id, "landed")
        self.assertEqual(self.next(run_id), "design")

    def test_a_patch_that_puts_the_side_path_on_the_normal_pass_is_refused(self):
        (self.repo / ".factory/processes/feature-delivery.json").write_text(json.dumps(
            {"extends": "factory:feature-delivery", "patch": {"set": {"sync": {"side": None}}}}))
        errors = sdlc.check(config.load(self.repo)).errors
        self.assertTrue(any("`gate` → `bar` → `open-pr` → `checks` → `look` → `evals` → `name-in-pr` → `sync` → `gate` go "
                            "round when each passes" in e
                            for e in errors), errors)

    def test_sync_is_told_the_design_decision_and_to_resolve_the_merge_only(self):
        sync = {e["id"]: e for e in flow.plan(self.p, "feature-delivery")}["sync"]
        self.assertEqual(sync["inputs"], {"design_decision": {"decision": "approve"}})
        self.assertTrue(sync["side"])
        for words in ("resolve the open merge", "nothing else", "run no full test suite"):
            self.assertIn(words, sync["instructions"])
        self.assertNotIn("factory verify", sync["instructions"])


class ConsumerPatches(Base):
    """A project's patch of feature-delivery that passed `check` before the conflict path came still passes it and
    still starts, through the real check, the real CLI and the real runner (the side path is left out, or kept, as
    the patch leaves it able to run)."""

    def project(self, patch: dict, toml: str = '[verify]\ncommands = ["true"]\n', blocks: dict | None = None) -> None:
        fd = {"extends": "factory:feature-delivery", "triggers": [{"manual": True}], "patch": patch}
        self.repo = make_project(self.base, {"feature-delivery": fd}, toml=toml)
        for name, text in (blocks or {}).items():
            (self.repo / ".factory/blocks" / name).write_text(text)
        if blocks:
            git("add", "-A", cwd=self.repo)
            git("commit", "-qm", "blocks", cwd=self.repo)
            git("push", "-q", "origin", "HEAD:main", cwd=self.repo)
        self.cfg = config.load(self.repo)
        self.p = sdlc.load(self.cfg)
        self.report = sdlc.check(self.cfg)

    def order(self, pid: str = "feature-delivery") -> list[str]:
        return [e["id"] for e in flow.plan(self.p, pid)]

    def starts(self) -> str:
        """A run started through the CLI (`factory sdlc run start`): the run's id."""
        buf = io.StringIO()
        tools = Path(__file__).resolve().parents[1] / "home" / "bin"  # `factory`, as an installed machine has it
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()) as err, \
                mock.patch.dict(os.environ, {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}):
            code = sdlc.main(["run", "start", "feature-delivery"], self.cfg)  # its preflight finds the flow's tools
        self.assertEqual(code, 0, err.getvalue())
        started = json.loads(buf.getvalue())
        self.assertEqual(started["next"]["step"]["id"], "start")
        return started["run"]

    def walk_from(self, run_id: str, after: str, expect: list[str]) -> None:
        """Each step up to `after` ends ok (a human step approved); then `advance` names each of `expect` in turn."""
        kinds = {e["id"]: e["kind"] for e in flow.plan(self.p, "feature-delivery")}
        order = [e["id"] for e in flow.plan(self.p, "feature-delivery") if not e["side"]]
        for step in order[:order.index(after) + 1]:
            runlog.begin(run_id, step)
            runlog.end(run_id, "approved" if kinds[step] == "human" else "ok")
        for step in expect:
            self.assertEqual(flow.advance(self.p, runlog.get(run_id))["step"]["id"], step)
            runlog.begin(run_id, step)
            runlog.end(run_id, "approved" if kinds[step] == "human" else "ok")

    def clean(self) -> None:
        """No error, and no factory variant made unfit by the side path (a variant may not fit for its own reasons:
        design-to-main sets `landed`, so a patch without it was never one design-to-main fits)."""
        self.assertEqual(self.report.errors, [])
        self.assertFalse([w for w in self.report.warnings if "does not fit" in w and ("sync" in w or "recheck" in w)],
                         self.report.warnings)

    def test_a_project_with_no_gate_keeps_the_short_path_and_starts(self):  # (a)
        self.project({}, toml="[ci]\n")  # CI proves the merged work: nothing on the path needs `[verify]`
        self.clean()
        self.assertIn("sync", self.order())
        self.assertEqual({e["id"]: e for e in flow.plan(self.p, "feature-delivery")}["landed"]["exits"],
                         {"conflict": "sync", "checks": "build", "rollout": "end"})
        self.assertEqual(sdlc.unmet_needs(self.p, "feature-delivery"), [])
        self.starts()

    def test_a_patch_without_the_pr_steps_passes_and_starts(self):  # (b)
        self.project({"skip": ["open-pr", "checks", "name-in-pr"],  # no checks for the report
                      "set": {"report-merge": {"inputs": {"looks": {"from": "look", "file": "looks.md"}}}}})
        self.clean()
        self.assertIn("sync", self.order())  # its way back is the review, which this patch keeps
        plan = {e["id"]: e for e in flow.plan(self.p, "feature-delivery")}
        self.assertEqual(plan["queue"]["requires"], {"approve-merge": ["approved"]})  # the way through checks is left out
        self.starts()

    def test_a_patch_that_skips_every_way_to_the_lane_is_refused_and_the_lane_stays_guarded(self):
        self.project({"skip": ["approve-merge", "checks"]})
        for sid in ("queue", "landed"):
            self.assertTrue([e for e in self.report.errors if f"`{sid}`" in e and "requires" in e
                             and "`approve-merge` is not an earlier step" in e], (sid, self.report.errors))
        plan = {e["id"]: e for e in flow.plan(self.p, "feature-delivery")}
        self.assertEqual(plan["queue"]["requires"], {"any": [{"approve-merge": ["approved"]}, {"checks": ["merged"]}]})
        nothing = runlog.Run(id="r", project="x", root=str(self.repo), process="feature-delivery", target="project",
                             subject="", who="", session="", executor="engine", billing="plan", started="t")
        self.assertNotEqual(flow.unmet(self.p, nothing, plan["queue"]), "")  # it never runs unasked

    def test_a_patch_without_the_naming_step_goes_on_past_the_side_path(self):  # (c)
        self.project({"skip": ["name-in-pr"]})
        self.clean()
        self.assertIn("sync", self.order())
        self.walk_from(self.starts(), "evals", ["unasked", "report-merge"])

    def test_a_replaced_wait_that_does_not_report_a_conflict_loses_the_side_path_with_a_warning(self):  # (d)
        self.project({}, toml='[verify]\ncommands = ["true"]\n[sdlc]\nreplace = { "factory:landed" = '
                              '"repo:mygate" }\n',
                     blocks={"mygate.toml": 'kind = "script"\nname = "G"\ndoes = "g"\nrun = ["true"]\n'
                                            'outcomes = ["checks", "rollout"]\n'
                                            'runs_in = ["session", "engine"]\n'})
        self.clean()
        self.assertTrue(any("`repo:mygate`" in w and "`conflict`" in w for w in self.report.warnings),
                        self.report.warnings)
        self.assertFalse({"sync"} & set(self.order()))
        self.starts()

    def test_a_step_inserted_after_the_naming_step_runs_on_the_normal_pass(self):  # (e)
        self.project({"insert": [{"after": "name-in-pr", "step": {"id": "qa", "block": "factory:verify"}}]})
        self.clean()
        self.walk_from(self.starts(), "name-in-pr", ["qa", "unasked", "report-merge"])

    def conflict_goes_back_to_build(self, run_id: str) -> None:
        """A conflict the lane found is a plain failure: on_fail takes it back to build, as before #365."""
        self.walk_from(run_id, "queue", [])
        runlog.begin(run_id, "landed")
        runlog.end(run_id, "failed", cause=flow.cause(
            {e["id"]: e for e in flow.plan(self.p, "feature-delivery")}["landed"], [], "conflict"))
        self.assertEqual(flow.advance(self.p, runlog.get(run_id))["step"]["id"], "build")

    def test_a_patch_without_the_syncs_way_back_leaves_the_path_out_with_a_warning(self):  # (g)
        self.project({"set": {"sync": {"exits": None}}})  # sync would pass on to unasked: a merge never pushed
        self.clean()
        self.assertTrue(any("side step `sync` passes on to `unasked`, a step of the normal pass" in w
                            for w in self.report.warnings), self.report.warnings)
        self.assertNotIn("sync", self.order())
        self.assertEqual({e["id"]: e for e in flow.plan(self.p, "feature-delivery")}["landed"]["exits"],
                         {"checks": "build", "rollout": "end"})
        self.conflict_goes_back_to_build(self.starts())

    def test_a_normal_step_inserted_after_the_sync_runs_on_the_normal_pass_and_keeps_the_path(self):  # (h)
        self.project({"insert": [{"after": "sync", "step": {"id": "qa", "block": "factory:verify"}}]})
        self.clean()
        self.assertIn("sync", self.order())  # sync says where its pass goes (the push), so a step after it is not on its path
        self.walk_from(self.starts(), "name-in-pr", ["qa", "unasked", "report-merge"])

    def test_a_patch_without_the_sync_drops_the_route_to_it_with_a_warning_and_starts(self):  # (i)
        self.project({"skip": ["sync"]})
        self.clean()
        self.assertTrue(any("`landed` exits.conflict → `sync`" in w for w in self.report.warnings),
                        self.report.warnings)
        self.assertFalse({"sync"} & set(self.order()))
        self.conflict_goes_back_to_build(self.starts())

    def test_the_same_warning_of_two_flows_is_said_once(self):
        self.project({"set": {"sync": {"exits": None}}})  # quality-fix extends feature-delivery: the same path is left out
        said = [w for w in self.report.warnings if "side step `sync` passes on to" in w]
        self.assertEqual(len(said), 1, said)
        self.assertIn("quality-fix", said[0])

    def test_a_patch_without_the_landing_wait_leaves_the_side_path_out(self):  # (f)
        self.project({"skip": ["landed"]})
        self.clean()
        self.assertFalse({"sync"} & set(self.order()))
        self.starts()


class ReadOutcome(unittest.TestCase):
    def test_the_word_and_every_shape_that_gives_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            self.assertEqual(outputs.read_outcome(out), "")  # no file
            path = outputs.result_path(out)
            for text, word in (('{"summary": "s", "outcome": "conflict"}', "conflict"), ("not json", ""),
                               ('["conflict"]', ""), ('{"outcome": 3}', ""), ('{"summary": "s"}', "")):
                path.write_text(text)
                self.assertEqual(outputs.read_outcome(out), word, text)


class Caused(Base):
    def test_caused_counts_a_steps_failures_with_one_cause_and_the_worlds_is_one_of_them(self):
        run = runlog.start("p", str(self.base), "f")
        for step, cause in (("g", "conflict"), ("g", runlog.WORLD), ("g", "conflict"), ("g", runlog.CHANGE), ("h", "conflict")):
            runlog.begin(run.id, step)
            runlog.end(run.id, "failed", cause=cause)
        got = runlog.get(run.id)
        self.assertEqual((got.caused("g", "conflict"), got.caused("g", runlog.WORLD), got.failures("g")), (2, 1, 1))


if __name__ == "__main__":
    unittest.main()
