"""The one rule for running work again (sfactory/flow.py `_failed_again`; docs/factory-sdlc.md, "A failure has a
cause"): a failure runs work again once for each cause, and a cause the step already had in the run goes to a person.
No setting counts tries, and no wall time bounds a step. Each test pins the principle, not an instance of it.
Run: python3 -m unittest discover -s tests"""

import ast
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import agentsession, brief, config, flow, runlog, sdlc  # noqa: E402
from test_flow import FEATURE, SHOP, Base, make_project  # noqa: E402

# verify prints what build left in why.txt and fails: each build says how the next check fails
LOOP = json.loads(json.dumps(FEATURE))
LOOP["steps"][3] = {"id": "verify", "block": "factory:verify", "on_fail": {"back_to": "build"}}
CHECK = 'cat why.txt; exit 1'


class Rule(Base):
    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, {"feature": LOOP}, f'[verify]\ncommands = ["{CHECK}"]\n')
        self.run_ = runlog.start(SHOP, str(self.repo), "feature")
        self.p = flow.at_ref(self.repo, "origin/main").__enter__()
        flow.begin(self.p, self.run_.id, "design")
        flow.end(self.p, self.run_.id, "design", "ok")
        flow.answer(self.p, self.run_.id, "approve", "approved")

    def build_then_verify(self, why: str) -> dict:
        """One build that leaves the next failure's words in why.txt, then verify, which prints them and fails. Next."""
        flow.begin(self.p, self.run_.id, "build")
        (Path(self.run_.root) / "why.txt").write_text(why)
        flow.end(self.p, self.run_.id, "build", "ok")
        flow.execute(self.p, self.run_.id, "verify")
        return flow.advance(self.p, runlog.get(self.run_.id))

    def test_a_failure_whose_cause_changes_each_time_goes_back_each_time_and_asks_nobody(self):
        for n, why in enumerate(("test_alpha failed: expected 1, got 2", "test_beta failed: no such file",
                                 "test_gamma failed: a timeout after 30.5 s", "lint: unused import os")):
            nxt = self.build_then_verify(why)
            self.assertEqual((nxt["step"]["id"], nxt["how"]), ("build", "subagent"), n)  # back to the build
        self.assertEqual(brief.waiting_runs(), set())  # nobody was asked

    def test_a_way_round_that_changes_nothing_asks_once_per_return_and_one_that_changes_the_work_does_not(self):
        """No progress, decided exactly: the build starts on the very tree its last attempt started on, with no
        person's answer since. The first time a failure sends the work back to it, it is told that failure, which it
        never read: it runs. After that, a new cause each round does not make it progress (the check's words here
        come from a file git ignores, so the tree never moves)."""
        exclude = Path(self.run_.root) / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text(exclude.read_text() + "\nwhy.txt\n" if exclude.exists() else "why.txt\n")
        self.assertEqual(self.build_then_verify("test_alpha failed")["step"]["id"], "build")  # the first time round
        self.assertEqual(self.build_then_verify("test_beta failed")["step"]["id"], "build")  # told it once: it ran
        began = flow.begin(self.p, self.run_.id, "build")  # back with the work as it was: asked, nothing runs
        self.assertFalse(began["ok"])
        self.assertIn("Came back to `build` with nothing changed since its last attempt (attempt 2)", began["asks"])
        nxt = flow.advance(self.p, runlog.get(self.run_.id))
        self.assertEqual((nxt["step"]["id"], nxt["how"], nxt["open"], nxt["outcomes"]), ("build", "ask", True,
                                                                                         ["continue", "stop"]))
        self.assertEqual(brief.waiting_runs(), {self.run_.id})
        flow.answer(self.p, self.run_.id, "build", "continue", who="cli", person=True)
        self.assertTrue(flow.begin(self.p, self.run_.id, "build")["ok"])  # the same open attempt runs, asked once
        (Path(self.run_.root) / "why.txt").write_text("test_gamma failed")
        flow.end(self.p, self.run_.id, "build", "ok")
        flow.execute(self.p, self.run_.id, "verify")
        self.assertIn("asks", flow.begin(self.p, self.run_.id, "build"))  # back again, still nothing changed: asked again

    def test_a_step_its_own_check_sends_back_is_told_why_once_and_runs(self):
        """Its work failed downstream (a malformed answer the next step can't use): the first return gives it that
        failure to read, so it runs even though its tree and inputs are as they were."""
        exclude = Path(self.run_.root) / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text(exclude.read_text() + "\nwhy.txt\n" if exclude.exists() else "why.txt\n")
        self.build_then_verify("the answer is malformed")
        self.assertTrue(flow.begin(self.p, self.run_.id, "build")["ok"])

    def test_a_person_s_answer_since_the_last_attempt_is_not_a_return_with_no_progress(self):
        exclude = Path(self.run_.root) / ".git" / "info" / "exclude"
        exclude.write_text(exclude.read_text() + "\nwhy.txt\n" if exclude.exists() else "why.txt\n")
        flow.begin(self.p, self.run_.id, "build")
        flow.end(self.p, self.run_.id, "build", "ok")
        row = runlog.begin(self.run_.id, "verify")
        runlog.hook(self.run_.id, row.seq, runlog.WAITED, "a person's answer to its question", "person", 0, 1.0)
        runlog.end(self.run_.id, "failed", cause=runlog.CHANGE)
        self.assertTrue(flow.begin(self.p, self.run_.id, "build")["ok"])

    def test_the_same_cause_twice_asks_a_person_naming_both_tries_and_why(self):
        self.build_then_verify("test_alpha failed: expected 1, got 2 (in 0.31 s, at 2026-12-25T10:00:01Z)")
        nxt = self.build_then_verify("test_alpha failed: expected 1, got 2 (in 0.47 s, at 2026-12-25T10:09:41Z)")
        self.assertEqual((nxt["step"]["id"], nxt["how"], nxt["open"]), ("verify", "ask", True))  # not back to build
        self.assertEqual(nxt["outcomes"], ["continue", "stop"])
        question = nxt["question"]
        for said in ("failed the same way again", "Try 1 (attempt 1)", "Try 2 (attempt 2)", "test_alpha failed"):
            self.assertIn(said, question)
        [item] = brief.waiting()
        self.assertEqual((item["run"], item["step"], item["outcomes"]), (self.run_.id, "verify", ["continue", "stop"]))
        self.assertEqual(brief.waiting_runs(), {self.run_.id})

    def test_continue_goes_back_as_the_failure_routes_and_the_cause_counts_afresh(self):
        self.build_then_verify("the same failure")
        self.build_then_verify("the same failure")
        flow.answer(self.p, self.run_.id, "verify", "continue", who="cli", person=True)
        run = runlog.get(self.run_.id)
        self.assertEqual((run.steps[-1].step, run.steps[-1].result, run.steps[-1].cause), ("verify", "failed", "change"))
        self.assertEqual(flow.advance(self.p, run)["step"]["id"], "build")  # back, as its on_fail says
        self.assertEqual(self.build_then_verify("the same failure")["step"]["id"], "build")  # forgiven: once more
        self.assertEqual(self.build_then_verify("the same failure")["how"], "ask")  # and then asked again

    def test_stop_stops_the_run_where_it_is(self):
        self.build_then_verify("the same failure")
        self.build_then_verify("the same failure")
        flow.answer(self.p, self.run_.id, "verify", "stop", who="cli", person=True)
        run = runlog.get(self.run_.id)
        self.assertEqual((run.result, run.steps[-1].result), ("stopped", "stopped"))
        self.assertEqual(brief.waiting(), [])

    def test_a_world_failure_runs_the_same_step_again_and_never_goes_back(self):
        world = json.loads(json.dumps(LOOP))
        repo = make_project(self.base / "w", {"feature": world}, '[verify]\ncommands = ["cat why.txt; exit 75"]\n')
        run = runlog.start(SHOP, str(repo), "feature", target="task", subject="W")
        with flow.at_ref(repo, "origin/main") as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            flow.answer(p, run.id, "approve", "approved")
            flow.begin(p, run.id, "build")
            flow.end(p, run.id, "build", "ok")
            (Path(run.root) / "why.txt").write_text("the forge could not be read")
            flow.execute(p, run.id, "verify")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "verify")  # never back to build
            flow.execute(p, run.id, "verify")  # the same again
            nxt = flow.advance(p, runlog.get(run.id))
            self.assertEqual(nxt["how"], "ask")
            self.assertIn("failed the same way again", nxt["question"])


class OneDriver(Rule):
    """A run moves in one engine workflow at a time, the one its log names (`runlog.Run.workflow`). The step that fails
    the same way again records its question as it ends, so a person may answer it before the workflow that ran the
    step has come to its wait; the answer goes on in a workflow of its own. Whatever the order, the workflow that is no
    longer the run's moves nothing: its next read (`advance`) and its wait (`wait_for_person`) find the run gone on."""

    def asking(self) -> str:
        runlog.set_workflow(self.run_.id, "first")
        self.build_then_verify("the same failure")
        nxt = self.build_then_verify("the same failure")
        self.assertEqual((nxt["step"]["id"], nxt["how"]), ("verify", "ask"))
        return nxt["question"]

    def test_an_answer_before_the_wait_takes_the_run_over_and_the_first_workflow_moves_nothing(self):
        question = self.asking()
        flow.answer(self.p, self.run_.id, "verify", "continue", who="cli", person=True, workflow="answer")
        after = runlog.get(self.run_.id)
        asks = agentsession.asks(self.run_.id, "verify")
        with self.assertRaises(flow.Moved) as moved:
            flow.wait_for_person(self.run_.id, "verify", self.p, question=question, workflow="first")
        self.assertEqual(moved.exception.workflow, "answer")
        with self.assertRaises(flow.Moved):
            flow.advance(self.p, runlog.get(self.run_.id), workflow="first")
        self.assertEqual((runlog.get(self.run_.id), agentsession.asks(self.run_.id, "verify")), (after, asks))
        self.assertEqual(flow.advance(self.p, after, workflow="answer")["step"]["id"], "build")  # the answer's goes on

    def test_a_wait_before_the_answer_waits_and_the_answer_then_takes_the_run_over(self):
        question = self.asking()
        flow.wait_for_person(self.run_.id, "verify", self.p, question=question, workflow="first")
        self.assertEqual(flow.advance(self.p, runlog.get(self.run_.id), workflow="first")["how"], "ask")
        flow.answer(self.p, self.run_.id, "verify", "continue", who="cli", person=True, workflow="answer")
        self.assertEqual(runlog.get(self.run_.id).workflow, "answer")
        with self.assertRaises(flow.Moved):
            flow.advance(self.p, runlog.get(self.run_.id), workflow="first")

    def test_an_answer_refused_takes_nothing_over(self):
        self.asking()
        with self.assertRaises(flow.FlowError):
            flow.answer(self.p, self.run_.id, "verify", "approved", who="cli", person=True, workflow="answer")
        self.assertEqual(runlog.get(self.run_.id).workflow, "first")
        self.assertEqual(flow.advance(self.p, runlog.get(self.run_.id), workflow="first")["how"], "ask")


# verify prints the commit it failed against, in words a number mask would take, and says it as a fact too
AGAINST = ('printf "conflict with main at %s\\n" "$(cat against.txt)"; '
           'printf \'{"facts": {"against": "%s"}}\' "$(cat against.txt)" > "$FACTORY_RESULT"; exit 1')


class Facts(Base):
    """What a step knows about its failure (its result file's `facts`: the commit it failed against) is part of the
    cause as it is, never masked: two failures against two commits are two causes, whatever their characters."""

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, {"feature": LOOP}, "[verify]\ncommands = [" + json.dumps(AGAINST) + "]\n")
        self.run_ = runlog.start(SHOP, str(self.repo), "feature")
        self.p = flow.at_ref(self.repo, "origin/main").__enter__()
        flow.begin(self.p, self.run_.id, "design")
        flow.end(self.p, self.run_.id, "design", "ok")
        flow.answer(self.p, self.run_.id, "approve", "approved")

    def against(self, commit: str) -> dict:
        flow.begin(self.p, self.run_.id, "build")
        (Path(self.run_.root) / "against.txt").write_text(commit)
        flow.end(self.p, self.run_.id, "build", "ok")
        flow.execute(self.p, self.run_.id, "verify")
        return flow.advance(self.p, runlog.get(self.run_.id))

    def test_two_failures_against_two_commits_are_two_causes_whatever_their_characters(self):
        for commit in ("1234567", "7654321"):  # all digits: the free text's mask reads both as a number
            nxt = self.against(commit)
            self.assertEqual((nxt["step"]["id"], nxt["how"]), ("build", "subagent"), commit)
        self.assertEqual(brief.waiting_runs(), set())

    def test_the_same_failure_against_the_same_commit_twice_is_one_cause(self):
        self.against("1234567")
        nxt = self.against("1234567")
        self.assertEqual((nxt["step"]["id"], nxt["how"]), ("verify", "ask"))
        self.assertEqual(brief.waiting_runs(), {self.run_.id})

    def test_a_fact_is_kept_as_it_is_and_only_the_words_are_masked(self):
        self.assertNotEqual(flow.cause_key("change", "red", {"against": "1234567"}),
                            flow.cause_key("change", "red", {"against": "7654321"}))
        self.assertEqual(flow.cause_key("change", "red in 0.3 s", {"against": "1234567"}),
                         flow.cause_key("change", "red in 0.9 s", {"against": "1234567"}))
        self.assertEqual(flow.cause_key("change", "red", {}), flow.cause_key("change", "red"))


class CauseFromStructure(unittest.TestCase):
    """A failure's cause is the failing command and the whole of what it printed, with what differs between two runs
    of the same failure masked by one function (`flow.normal`): never a window of its last lines."""

    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def failed(self, text: str) -> dict:
        (self.base / "out.txt").write_text(text)
        return flow.run_action(self.base, {"run": "cat out.txt; exit 1", "name": "check"}, {"PATH": "/usr/bin:/bin"},
                               lines=20)

    def key(self, text: str) -> str:
        return flow.cause_key(runlog.CHANGE, flow.failure_cause([self.failed(text)]))

    def test_two_runs_of_the_same_failure_with_different_noise_are_one_cause(self):
        def noise(at: str, tmp: str, pid: int, took: str, addr: str, uid: str) -> str:
            return (f"{at} starting, pid {pid}\nwrote {tmp}/build.log\n"
                    f"<Widget object at {addr}> request {uid}\nFAILED test_cart.py::test_total\n"
                    f"1 failed, 41 passed in {took}\n")
        one = noise("2026-12-25T10:00:01.123Z", "/private/var/folders/np/T/tmpa1", 4312, "3.21s", "0x7f3a2b10",
                    "1b4e28ba-2fa1-11d2-883f-0016d3cca427")
        two = noise("2026-12-25 11:42:09+02:00", "/tmp/tmpzz9", 77, "12ms", "0x10e4c0",
                    "6fa459ea-ee8a-3ca4-894e-db77e160355e")
        self.assertEqual(flow.normal(one), flow.normal(two))
        self.assertEqual(self.key(one), self.key(two))

    def test_two_failures_that_differ_before_the_last_lines_are_two_causes(self):
        after = "".join(f"teardown {n} of the fixtures\n" for n in range(60))  # the same long end on both
        self.assertNotEqual(self.key("FAILED test_cart.py::test_total\n" + after),
                            self.key("FAILED test_cart.py::test_tax\n" + after))

    def test_what_a_person_reads_says_where_it_was_cut(self):
        done = self.failed("".join(f"line {n}\n" for n in range(100)))
        why = flow._why([done])
        self.assertIn("last 20 of 100 lines", why)
        self.assertTrue(why.endswith("line 99"), why)
        self.assertNotIn("of 3 lines", flow._why([self.failed("a\nb\nc\n")]))  # nothing cut: nothing said

    def test_a_cause_is_the_same_size_whatever_the_output(self):
        small, large = self.key("FAILED x\n"), self.key("".join(f"line {chr(97 + n % 26)}\n" for n in range(20000)))
        self.assertEqual(len(small), len(large))


class SupportOn(Base):
    """With support on, the engine's run that fails the same way again is support's case (engine/engine/support):
    the person is asked once, by the case, so the inbox does not list the step's question beside it."""

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, {"feature": LOOP},
                                 f'[verify]\ncommands = ["{CHECK}"]\n\n[support]\nenabled = true\n')
        self.p = flow.at_ref(self.repo, "origin/main").__enter__()

    def asking(self, executor: str) -> str:
        run = runlog.start(SHOP, str(self.repo), "feature", executor=executor, subject=executor)
        flow.begin(self.p, run.id, "design")
        flow.end(self.p, run.id, "design", "ok")
        flow.answer(self.p, run.id, "approve", "approved")
        for _ in (1, 2):
            flow.begin(self.p, run.id, "build")
            flow.end(self.p, run.id, "build", "ok")
            flow.execute(self.p, run.id, "verify")
        self.assertEqual(flow.asks_again(runlog.get(run.id)), "verify")
        return run.id

    def test_the_engine_s_run_waits_on_its_case_and_its_question_is_not_listed_beside_it(self):
        engine = self.asking("engine")
        self.assertEqual((brief.waiting(), brief.waiting_runs()), ([], {engine}))  # it waits: its place is free
        [item] = brief.waiting(handled=True)
        self.assertEqual((item["run"], item["handled"]), (engine, "support"))

    def test_a_session_s_run_asks_the_person_itself(self):
        session = self.asking("session")  # support takes the engine's runs only: their signals are the engine's
        [item] = brief.waiting()
        self.assertEqual((item["run"], item["handled"]), (session, ""))


class RetryAfter(unittest.TestCase):
    """A failure may say when it may be tried again (its result file's `retry_after`, a service's own Retry-After):
    the world's rerun waits for that in place of the engine's pause."""

    def test_the_result_file_s_retry_after_is_read_and_anything_else_is_none(self):
        import tempfile

        from sfactory import outputs

        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "check-1"
            out.mkdir()
            self.assertEqual(outputs.read_retry_after(out), "")  # no result file
            for given, read in (("2026-12-25T10:02:00+00:00", "2026-12-25T10:02:00+00:00"), (120, ""), ("", "")):
                outputs.result_path(out).write_text(json.dumps({"ok": False, "retry_after": given}))
                self.assertEqual(outputs.read_retry_after(out), read, given)


class NoBudget(Base):
    """A way back with no budget on it (scripts alone) is still bounded, with no number: each time round after the
    first asks the person, however new the cause."""

    def test_a_way_back_through_scripts_alone_asks_at_its_second_time_round_whatever_the_cause(self):
        loop = json.loads(json.dumps(FEATURE))
        loop["steps"].insert(3, {"id": "lint", "block": "factory:verify"})
        loop["steps"][4] = {"id": "verify", "block": "factory:verify", "on_fail": {"back_to": "lint"}}
        # lint passes when the file says so; verify prints it and fails
        repo = make_project(self.base, {"feature": loop},
                            '[verify]\ncommands = ["test ! -f why.txt || cat why.txt; test -f lint.ok || exit 1"]\n')
        run = runlog.start(SHOP, str(repo), "feature")
        with flow.at_ref(repo, "origin/main") as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            flow.answer(p, run.id, "approve", "approved")
            flow.begin(p, run.id, "build")
            (Path(run.root) / "lint.ok").write_text("")
            flow.end(p, run.id, "build", "ok")
            flow.execute(p, run.id, "lint")
            (Path(run.root) / "lint.ok").unlink()
            (Path(run.root) / "why.txt").write_text("test_alpha failed")
            flow.execute(p, run.id, "verify")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "lint")  # the first time round
            (Path(run.root) / "lint.ok").write_text("")
            flow.execute(p, run.id, "lint")
            (Path(run.root) / "lint.ok").unlink()
            (Path(run.root) / "why.txt").write_text("test_beta failed: another cause")
            flow.execute(p, run.id, "verify")
            nxt = flow.advance(p, runlog.get(run.id))
            self.assertEqual((nxt["step"]["id"], nxt["how"]), ("verify", "ask"))  # a new cause, and still asked
            self.assertIn("its way back to `lint` has no agent step", nxt["question"])
            self.assertIn("test_alpha failed", nxt["question"])
            self.assertIn("test_beta failed", nxt["question"])

    def test_the_world_failing_a_script_again_asks_whatever_the_cause(self):
        repo = make_project(self.base, {"feature": LOOP}, '[verify]\ncommands = ["cat why.txt; exit 75"]\n')
        run = runlog.start(SHOP, str(repo), "feature")
        with flow.at_ref(repo, "origin/main") as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            flow.answer(p, run.id, "approve", "approved")
            flow.begin(p, run.id, "build")
            flow.end(p, run.id, "build", "ok")
            (Path(run.root) / "why.txt").write_text("the forge could not be read")
            flow.execute(p, run.id, "verify")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["step"]["id"], "verify")
            (Path(run.root) / "why.txt").write_text("a CI job was cancelled by its runner")
            flow.execute(p, run.id, "verify")
            self.assertEqual(flow.advance(p, runlog.get(run.id))["how"], "ask")


class Sleep(Base):
    def test_a_step_the_machine_slept_through_runs_again_after_every_sleep_and_never_asks(self):
        repo = make_project(self.base, {"feature": LOOP}, '[verify]\ncommands = ["exit 1"]\n')
        run = runlog.start(SHOP, str(repo), "feature")
        with flow.at_ref(repo, "origin/main") as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            flow.answer(p, run.id, "approve", "approved")
            flow.begin(p, run.id, "build")
            flow.end(p, run.id, "build", "ok")
            for _ in range(6):  # each a sleep the OS recorded inside the attempt: a new one each time, by its mark
                flow.execute(p, run.id, "verify", slept=lambda begun: True)
                nxt = flow.advance(p, runlog.get(run.id))
                self.assertEqual((nxt["step"]["id"], nxt["how"]), ("verify", "exec"))
        self.assertEqual(brief.waiting_runs(), set())
        self.assertEqual({s.result for s in runlog.get(run.id).steps if s.step == "verify"}, {"interrupted"})


class WayBack(Base):
    """A way back runs the work again once for each cause; no wall time bounds the steps on it (a person's cost cap and
    their Stop do), and a way round with no agent or person on it is said."""

    def test_a_way_back_through_scripts_alone_is_said_and_one_through_an_agent_is_not(self):
        bad = json.loads(json.dumps(FEATURE))
        bad["steps"].insert(3, {"id": "lint", "block": "factory:verify"})
        bad["steps"][4] = {"id": "verify", "block": "factory:verify", "on_fail": {"back_to": "lint"}}
        report = sdlc.check(config.load(make_project(self.base / "bad", {"feature": bad})))
        self.assertEqual(report.errors, [])
        self.assertTrue(any("step `verify` goes back to `lint` with no agent or person's step on the way round" in w
                            for w in report.warnings), report.warnings)
        good = sdlc.check(config.load(make_project(self.base / "good", {"feature": LOOP})))
        self.assertFalse(any("goes back" in w for w in good.warnings), good.warnings)


class Reads(Base):
    """What a step reads is the tree and its `inputs`: a build sent back that answers in its kept build.md and changes
    no code gives the step that judges that answer something new, so it runs; the same answer again is no progress."""

    def judged_after(self, answer: str) -> dict:
        """The first build changes the code and says so; the check sends it back; the second build changes no code
        and leaves `answer` in its build.md. What the judge's second begin says."""
        flows = {"feature": {**FEATURE, "steps": [
            *FEATURE["steps"][:2],
            {"id": "build", "block": "repo:build", "stage": "Build", "makes": ["build.md"]},
            {"id": "judge", "block": "repo:design", "inputs": {"author": {"from": "build", "file": "build.md"}}},
            {"id": "verify", "block": "factory:verify", "on_fail": {"back_to": "build"}}]}}
        repo = make_project(self.base, flows, '[verify]\ncommands = ["exit 1"]\n')
        run = runlog.start(SHOP, str(repo), "feature")
        with flow.at_ref(repo, "origin/main") as p:
            flow.begin(p, run.id, "design")
            flow.end(p, run.id, "design", "ok")
            flow.answer(p, run.id, "approve", "approved")
            for said, code in (("Built it.\n", True), (answer, False)):
                began = flow.begin(p, run.id, "build")
                self.assertTrue(began["ok"])
                if code:
                    (Path(run.root) / "work.txt").write_text("the work\n")
                (Path(began["out"]) / "build.md").write_text(said)
                flow.end(p, run.id, "build", "ok")
                judged = flow.begin(p, run.id, "judge")
                if code:
                    flow.end(p, run.id, "judge", "ok")
                    flow.execute(p, run.id, "verify")
        return judged

    def test_a_new_answer_on_the_same_tree_is_judged(self):
        self.assertTrue(self.judged_after("The finding stands: the name is the domain's.\n")["ok"])

    def test_the_same_answer_on_the_same_tree_asks(self):
        judged = self.judged_after("Built it.\n")
        self.assertIn("Came back to `judge` with nothing changed since its last attempt", judged["asks"])


class NoCountLeft(unittest.TestCase):
    """No flow, catalog or code sets how many times work runs again: the rule decides."""

    COUNTS = re.compile(r"\b(retries|transient_retries|sleep_retries|max_retries|check_retries)\b")

    def test_no_shipped_flow_or_the_catalog_counts_tries(self):
        sdlc_dir = ROOT / "plugins/factory/sdlc"
        for path in [sdlc_dir / "catalog.toml", *sdlc_dir.glob("blocks/*.toml"), *sdlc_dir.glob("flows/*.json"),
                     *sdlc_dir.rglob("processes/*.json")]:
            text = "\n".join(line for line in path.read_text().splitlines() if not line.lstrip().startswith("#"))
            self.assertIsNone(self.COUNTS.search(text), path)

    def test_no_code_reads_a_count_of_tries(self):
        code = ROOT / "plugins/factory/sfactory"
        for path in [*code.rglob("*.py"), *(ROOT / "engine/engine").rglob("*.py")]:
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" \
                        and node.args and isinstance(node.args[0], ast.Constant) \
                        and isinstance(node.args[0].value, str) and self.COUNTS.fullmatch(node.args[0].value):
                    self.fail(f"{path.relative_to(ROOT)}:{node.lineno} reads `{node.args[0].value}`")


if __name__ == "__main__":
    unittest.main()
