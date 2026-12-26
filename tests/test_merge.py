"""The rules a pull request must meet to land (sfactory/merge/decide.py `permits`), waiting for the checks on its head,
the code-or-world rule, the project's `[merge]` settings and the GitHub binding. The rules are the ones a project's own
gate script was held to before the factory owned them; the lane (tests/test_lane.py) asks them."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from dataclasses import replace
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import config, gh  # noqa: E402
from sfactory.deploy import releases  # noqa: E402
from sfactory.merge import cli as merge_cli  # noqa: E402
from sfactory.merge import decide as d  # noqa: E402
from sfactory.merge import checks, github, settings  # noqa: E402
from sfactory.merge.forge import ForgeError  # noqa: E402
from sfactory.causes import TEMPFAIL  # noqa: E402
from sfactory.merge.model import BaseCi, Check, PullRequest, Verdict  # noqa: E402

HEAD = "a" * 40
RED_RERUN, WORLD_RERUN = frozenset({"failure"}), frozenset({"cancelled"})  # CI ran it again after the code, the world
NOW = 2_000_000_000.0
BODY = "## Review gate\n\nReviewed it.\n\n**Blocking:** none\n"
CODE, DOCS = ("src/x.py", "docs/notes.md"), ("docs/notes.md", "README.md")
POLICY = d.Policy(gate_check="CI OK", docs_only=(d.glob_regex("docs/**"), d.glob_regex("*.md")),
                  light_check="Settings only", review=settings.heading_review("## Review gate"),
                  non_gating=("CI retry",))


def ok(name):
    return Check(name, True, "success")


GREEN = (ok("Tests"), ok("Skills"), ok("CI OK"))


def pr(**over):
    base = dict(number=7, title="feat: thing", url="https://forge/pull/7", head=HEAD, base="main", branch="topic",
                body=BODY, author="dev", checks=GREEN, updated=NOW - 10_000)
    return PullRequest(**{**base, **over})


def permitted(policy=POLICY, files=CODE, **over):
    """None when the rules let it land, else the verdict's word."""
    denied = d.permits(pr(**over), tuple(files), policy)
    return None if denied is None else denied[0]


class PermitsTests(unittest.TestCase):
    def test_every_rule_holding_permits_it(self):
        self.assertIsNone(permitted())

    def test_the_hold_label_asks_a_person(self):
        self.assertEqual(permitted(labels=("hold",)), Verdict.ASK)
        self.assertIsNone(permitted(policy=replace(POLICY, hold_label="wait-for-me"), labels=("hold",)))

    def test_a_code_pr_without_the_review_block_is_fix_and_a_docs_one_needs_none(self):
        self.assertEqual(permitted(body="no block"), Verdict.FIX)
        self.assertEqual(permitted(body="## Review gate\n"), Verdict.FIX)  # empty
        self.assertIsNone(permitted(files=DOCS, body="no block"))

    def test_no_review_policy_asks_for_none(self):
        self.assertIsNone(permitted(policy=replace(POLICY, review=None), body=""))

    def test_a_settings_only_change_needs_no_review_block_once_ci_says_so(self):
        self.assertIsNone(permitted(body="", checks=(*GREEN, ok("Settings only"))))
        self.assertEqual(permitted(body="", checks=(*GREEN, Check("Settings only", True, "skipped"))), Verdict.FIX)

    def test_an_author_the_project_exempts_needs_no_review_block(self):
        bot = replace(POLICY, review_exempt=("dependabot[bot]",))
        self.assertIsNone(permitted(policy=bot, author="dependabot[bot]", body=""))
        self.assertEqual(permitted(policy=bot, author="dev", body=""), Verdict.FIX)

    def test_a_closed_or_draft_pr_waits(self):
        for over in ({"state": "MERGED"}, {"draft": True}):
            self.assertEqual(permitted(**over), Verdict.WAIT, over)

    def test_plumbing_names_a_workflow_and_its_jobs_are_plumbing_too(self):
        policy = replace(POLICY, non_gating=("CI retry", "skills / runner"))
        for name in ("CI retry", "CI retry / Pick runner", "skills / runner"):
            self.assertFalse(policy.gating(name), name)
        for name in ("Tests / CI OK", "CI retry plus", "Skills"):
            self.assertTrue(policy.gating(name), name)

    def test_a_glob_means_what_a_ci_path_filter_means(self):
        rx = d.glob_regex("docs/**")
        self.assertTrue(rx.match("docs/a/b.md") and not rx.match("docs2/a.md"))
        self.assertTrue(d.glob_regex("*.md").match("README.md") and not d.glob_regex("*.md").match("a/README.md"))
        self.assertTrue(d.glob_regex("**/migrations/**").match("migrations/1.sql"))


class WorldTests(unittest.TestCase):
    def test_a_check_the_world_ended_is_not_a_code_failure(self):
        red = lambda name, c: Check(name, True, c)  # noqa: E731
        for checks_, world in (((red("A", "cancelled"), red("CI OK", "failure")), True),
                               ((red("A", "timed_out"), red("B", "startup_failure")), True),
                               ((red("A", "cancelled"), red("T", "failure")), False),  # a red test is the code's
                               ((red("CI OK", "failure"),), False),  # the gate alone says nothing
                               (GREEN, False)):
            self.assertEqual(d.world_failed(checks_, POLICY), world, checks_)


class CancelledTests(unittest.TestCase):
    """A pull request's run that a newer push cancelled (CI's concurrency) is never red for the head that superseded
    it: the head is judged on its own commit's checks, and on one commit a run that goes or passed after the cancel
    stands for it (`decide.standing`). A cancelled run makes no CI event either, so nothing is told it failed."""

    def test_a_cancelled_run_is_never_red_for_the_head_after_it(self):
        old, new = "a" * 40, "b" * 40
        superseded = Check("Tests", True, "cancelled", "t1")
        head = pr(checks=GREEN)  # the head's own commit: its checks only, the cancelled run is the old head's
        self.assertEqual(checks.read(replace(head, head=new), new, ("src/a.py",), POLICY).state, checks.State.PASSED)
        going = (superseded, Check("Tests", False, "", "t2"), ok("Skills"), Check("CI OK", False, "", "t2"))
        self.assertEqual(checks.judge(going, POLICY).state, checks.State.WAIT)  # the same commit run again: it goes
        passed = (superseded, Check("Tests", True, "success", "t2"), ok("Skills"), ok("CI OK"))
        self.assertEqual(checks.judge(passed, POLICY).state, checks.State.PASSED)
        from sfactory import events
        run = {"status": "completed", "conclusion": "cancelled", "headBranch": "lane/7", "databaseId": 1,
               "headSha": old, "workflowName": "CI"}
        self.assertEqual(events._ci([run], events.CI_BRANCH, "", set(events.CI_BRANCH), "t"), [])


class FakeForge:
    """A forge that answers from a script: each read takes the next pull request (the last repeats). `reran`: CI's
    record of how the attempts it already ran again had ended (RED_RERUN, WORLD_RERUN), as a forge read afresh after a
    re-run sees it; the re-runs this forge took are added to it."""

    def __init__(self, *states, files=CODE, base_ci=BaseCi(False), rerun=True, reran=frozenset()):
        self.states, self.files_, self.base_ci_ = list(states), files, base_ci
        self.rerun, self.reran_, self.calls, self.current = rerun, reran, [], states[0]

    def pull_request(self, number):
        self.current = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        if isinstance(self.current, Exception):
            raise self.current
        return self.current

    def files(self, number):
        return tuple(self.files_)

    def base_ci(self, base):
        return self.base_ci_

    def pushed(self, branch):
        return None

    def rerun_world_failures(self, head):
        self.calls.append("rerun")
        return self.rerun

    def rerun_failed(self, head):
        self.calls.append("rerun-failed")
        return self.rerun

    def reran(self, head):
        if isinstance(self.reran_, Exception):
            raise self.reran_
        if self.reran_ is None:  # a re-run still goes
            return None
        took = {"rerun": "cancelled", "rerun-failed": "failure"}  # how what it ran again had ended
        return frozenset(self.reran_) | {took[c] for c in self.calls if c in took and self.rerun}


class CliTests(unittest.TestCase):
    """`factory pr checks` over a fake forge: the exit codes a flow's step reads."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        (self.repo / ".factory.toml").write_text('[ci]\ngate = "CI OK"\n')

    def run_cli(self, forge, *argv):
        out = io.StringIO()
        with mock.patch.object(merge_cli, "GitHubForge", lambda *a, **k: forge), contextlib.redirect_stdout(out):
            code = merge_cli.main([*argv, "--repo", str(self.repo)])
        return code, out.getvalue()

    def test_the_old_merge_path_is_gone(self):
        for action in ("gate", "merge", "watch", "hold", "release"):
            with self.subTest(action=action), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit):
                merge_cli.main([action, "7", "--repo", str(self.repo)])

    def test_checks_exits_0_green_1_red_with_the_log_and_75_for_the_world(self):
        red = pr(checks=(ok("Tests"), Check("CI OK", True, "failure", "t1")))
        cancelled = pr(checks=(Check("Lint", True, "cancelled", "t1"), Check("CI OK", True, "failure", "t1")))
        again = pr(checks=(Check("Lint", True, "cancelled", "t2"), Check("CI OK", True, "failure", "t2")))
        out = self.repo / "out"
        with mock.patch.object(merge_cli, "ci_log", lambda cfg: lambda head: f"the log of {head[:7]}"), \
                mock.patch.dict("os.environ", {"FACTORY_OUT": str(out)}):
            self.assertEqual(self.run_cli(FakeForge(pr()), "checks", "7")[0], 0)
            self.assertEqual(self.run_cli(FakeForge(red), "checks", "7")[0], TEMPFAIL)  # its one re-run asked: not yet
            code, text = self.run_cli(FakeForge(replace(red, checks=(ok("Tests"), Check("CI OK", True, "failure", "t2"))),
                                                reran=RED_RERUN), "checks", "7")
            self.assertEqual((code, text.rstrip().endswith("the log of aaaaaaa")), (1, True))  # red again: it counts
            self.assertEqual(self.run_cli(FakeForge(cancelled), "checks", "7")[0], TEMPFAIL)
            self.assertEqual(self.run_cli(FakeForge(again, reran=WORLD_RERUN), "checks", "7")[0], TEMPFAIL)

    def test_a_merged_pull_request_is_the_goal_the_step_hands_it_to_the_landing(self):
        # merged by a person: never red, never back to the build; the step says `merged`, which its flow routes on
        result = self.repo / "result.json"
        with mock.patch.dict("os.environ", {"FACTORY_RESULT": str(result)}):
            code, text = self.run_cli(FakeForge(pr(state="MERGED", checks=())), "checks", "7")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(result.read_text())["outcome"], "merged")
        self.assertIn("merged", text)
        result.unlink()
        with mock.patch.dict("os.environ", {"FACTORY_RESULT": str(result)}):
            self.assertEqual(self.run_cli(FakeForge(pr(state="CLOSED", checks=())), "checks", "7")[0], 1)
        self.assertFalse(result.exists())  # closed without merging: it ends red, by state

    def test_not_yet_a_step_waits_for_ci_to_finish_on_the_branch_and_by_hand_it_says_run_it_again(self):
        running = FakeForge(pr(checks=(ok("Tests"), Check("CI OK", False))))
        code, text = self.run_cli(running, "checks", "7")
        self.assertEqual(code, TEMPFAIL)
        self.assertIn("NOT YET: #7 waits for CI to finish on topic", text)
        result = self.repo / "result.json"
        with mock.patch.dict("os.environ", {"FACTORY_RESULT": str(result)}):
            self.assertEqual(self.run_cli(running, "checks", "7")[0], 0)
        self.assertEqual(json.loads(result.read_text())["waits"], {"branch": "topic"})

    def test_passed_checks_are_kept_for_the_step_naming_the_commit_they_ran_on(self):
        out = self.repo / "out"
        with mock.patch.dict("os.environ", {"FACTORY_OUT": str(out)}):
            self.assertEqual(self.run_cli(FakeForge(pr()), "checks", "7")[0], 0)
            self.assertEqual((out / "checks.md").read_text(),  # what CI said, on which pull request and commit
                             f"CI on pull request #7 passed on commit {HEAD}: passed (3/3).\n")
            red, again = (pr(checks=(Check("Tests", True, "failure", at),)) for at in ("t1", "t2"))
            (out / "checks.md").unlink()
            self.assertEqual(self.run_cli(FakeForge(red), "checks", "7")[0], TEMPFAIL)  # its re-run asked: not yet
            self.assertEqual(self.run_cli(FakeForge(again, reran=RED_RERUN), "checks", "7")[0], 1)
            self.assertFalse((out / "checks.md").exists())  # only a pass is kept: red goes back to the build

    def test_red_checks_name_the_head_they_failed_on_as_a_fact_for_the_steps_cause(self):
        red, again = (pr(checks=(Check("Tests", True, "failure", at),)) for at in ("t1", "t2"))
        result = self.repo / "result.json"
        with mock.patch.dict("os.environ", {"FACTORY_OUT": str(self.repo / "out"), "FACTORY_RESULT": str(result)}):
            self.assertEqual(self.run_cli(FakeForge(red), "checks", "7")[0], 0)  # its re-run asked: the step waits
            self.assertNotIn("facts", json.loads(result.read_text()))
            self.assertEqual(self.run_cli(FakeForge(again, reran=RED_RERUN), "checks", "7")[0], 1)
        self.assertEqual(json.loads(result.read_text())["facts"], {"head": HEAD})


def run_checks(forge, reads=None, log=lambda head: "FAILED tests/test_x.py::test_y - assert 1 == 2", out=None,
               **kw):
    """`factory pr checks` as a waiting step runs it: one read, and one more each time CI's word comes, up to `reads`
    (each state the forge was given, by default). (exit, or None while it still waits; what it said; reads)."""
    said, n, code = [], 0, None
    reads = reads or len(forge.states)
    while code is None and n < reads:
        code, _, _ = checks.check_once(forge, 7, kw.get("policy", POLICY), said.append, log, kw.get("hold", lambda h: None),
                                       out=out, configured=kw.get("configured", lambda: True))
        n += 1
    return code, "\n".join(said)


class ChecksTests(unittest.TestCase):
    """The checks on the head are read once each time CI's word comes: passed, red with the failed jobs' log, or the
    world ended a job; not known yet, the step waits for the next. Nothing about holds, reviews or conflicts."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "out"

    def test_it_waits_for_the_checks_then_passes(self):
        running = pr(checks=(ok("Tests"), Check("CI OK", False)))
        self.assertEqual(run_checks(FakeForge(running))[0], None)  # read once: not known yet, it waits
        code, said = run_checks(FakeForge(running, pr()))
        self.assertEqual(code, 0)
        self.assertIn("passed (3/3)", said)

    def test_holds_reviews_and_conflicts_are_not_its_business(self):
        for over in ({"labels": ("hold",)}, {"body": ""}):
            with self.subTest(over=over):
                self.assertEqual(run_checks(FakeForge(pr(**over)))[0], 0)

    def test_red_checks_run_again_before_they_count_so_a_flaky_test_does_not_send_the_work_back(self):
        red = pr(checks=(Check("Tests", True, "failure", "t1"), Check("CI OK", True, "failure", "t1")))
        running = pr(checks=(Check("Tests", False), Check("CI OK", False)))
        forge = FakeForge(red, red, running, pr())  # woken before the re-run shows: still the run before it
        self.assertEqual(run_checks(forge, out=self.out)[0], 0)
        self.assertEqual(forge.calls.count("rerun-failed"), 1)
        again = pr(checks=(Check("Tests", True, "failure", "t2"), Check("CI OK", True, "failure", "t2")))
        forge = FakeForge(red, running, again)
        code, said = run_checks(forge, out=Path(str(self.out) + "2"))
        self.assertEqual((code, forge.calls.count("rerun-failed")), (1, 1))  # red again: it counts, with the log
        self.assertIn("running the failed jobs again, once", said)
        self.assertEqual(json.loads((Path(str(self.out) + "2") / checks.ASKED).read_text()),
                         {HEAD: {"since": None}})  # the file keeps only the wait: whether it was re-run is CI's

    def test_by_hand_with_no_folder_a_red_head_is_re_run_once_however_often_it_is_read(self):
        red = pr(checks=(Check("Tests", True, "failure", "t1"), Check("CI OK", True, "failure", "t1")))
        forge = FakeForge(red)  # its re-run asked, CI's record says so: the next read by hand counts it
        codes = [checks.check_once(forge, 7, POLICY, lambda line: None, lambda head: "log")[0] for _ in range(2)]
        self.assertEqual((codes, forge.calls), ([None, 1], ["rerun-failed"]))

    def test_a_re_run_that_still_goes_is_waited_on_and_none_more_is_asked(self):
        red = pr(checks=(Check("Tests", True, "failure", "t1"),))
        forge = FakeForge(red, reran=None)
        self.assertEqual((run_checks(forge)[0], forge.calls), (None, []))
        forge = FakeForge(red, reran=ForgeError("offline"))  # never a guessed answer
        self.assertEqual((run_checks(forge)[0], forge.calls), (TEMPFAIL, []))

    def test_a_job_the_world_ended_and_red_checks_each_have_their_own_one_re_run(self):
        red = pr(checks=(Check("Tests", True, "failure", "t2"), Check("CI OK", True, "failure", "t2")))
        cancelled = pr(checks=(Check("Lint", True, "cancelled", "t2"), ok("Tests"), Check("CI OK", True, "failure", "t2")))
        forge = FakeForge(red, reran=WORLD_RERUN)  # the world's re-run had, then a flaky test: the red gets its own
        self.assertEqual((run_checks(forge, reads=1)[0], forge.calls), (None, ["rerun-failed"]))
        forge = FakeForge(cancelled, reran=RED_RERUN)  # red's re-run had, then a runner lost: the world gets its own
        self.assertEqual((run_checks(forge, reads=1)[0], forge.calls), (None, ["rerun"]))
        for state, ended in ((red, RED_RERUN | WORLD_RERUN), (cancelled, RED_RERUN | WORLD_RERUN)):
            forge = FakeForge(state, reran=ended)  # each had its one: red counts, the world's says run it again
            with self.subTest(state=state.checks[0].conclusion):
                self.assertEqual((run_checks(forge)[0], forge.calls), (1 if state is red else TEMPFAIL, []))

    def test_red_checks_hand_back_the_failed_jobs_log_and_exit_1(self):
        red = pr(checks=(Check("Tests", True, "failure"), Check("CI OK", True, "failure")))
        asked = []
        code, said = run_checks(FakeForge(red, rerun=False),  # red once its one re-run is had (here refused): it counts
                                log=lambda head: asked.append(head) or "FAILED test_y - assert 1 == 2")
        self.assertEqual((code, asked), (1, [HEAD]))
        self.assertIn("failed: CI OK, Tests", said)
        self.assertTrue(said.rstrip().endswith("FAILED test_y - assert 1 == 2"), said)  # the log last: a step's tail shows it

    def test_a_log_that_cannot_be_read_is_said_and_the_checks_are_still_red(self):
        red = pr(checks=(Check("Tests", True, "failure"),))

        def broken(head):
            raise RuntimeError("gh: not logged in")

        code, said = run_checks(FakeForge(red, rerun=False), log=broken)
        self.assertEqual(code, 1)
        self.assertIn("the log could not be read: gh: not logged in", said)

    def test_it_judges_only_once_nothing_runs(self):
        mid = pr(checks=(Check("Tests", True, "failure"), Check("Lint", False)))
        red = pr(checks=(Check("Tests", True, "failure"), ok("Lint")))
        forge = FakeForge(mid, red, rerun=False)
        self.assertEqual(run_checks(forge)[0], 1)
        self.assertEqual(forge.states, [red])  # read twice: it waited for Lint

    def test_what_the_world_ended_is_re_run_once_then_it_says_run_it_again(self):
        cancelled = pr(checks=(Check("Lint", True, "cancelled", "t1"), ok("Tests"), Check("CI OK", True, "failure", "t1")))
        again = pr(checks=(Check("Lint", True, "cancelled", "t2"), ok("Tests"), Check("CI OK", True, "failure", "t2")))
        forge = FakeForge(cancelled, cancelled, again)
        self.assertEqual(run_checks(forge, out=self.out)[0], TEMPFAIL)
        self.assertEqual(forge.calls.count("rerun"), 1)
        forge = FakeForge(cancelled, pr())
        self.assertEqual(run_checks(forge, out=Path(str(self.out) + "2"))[0], 0)  # the re-run went green
        self.assertEqual(run_checks(FakeForge(cancelled, rerun=False))[0], TEMPFAIL)

    def test_no_time_ends_a_wait_for_checks_that_never_report(self):
        code, said = run_checks(FakeForge(pr(checks=(Check("CI OK", False),))), reads=50)
        self.assertIsNone(code)  # however many times it is woken: what it reads decides, never a deadline
        self.assertNotIn("TEMPFAIL", said)

    def test_a_head_with_no_checks_waits_for_ci_unless_it_is_docs_only_or_no_ci_could_ever_judge_it(self):
        self.assertIsNone(run_checks(FakeForge(pr(checks=())))[0])  # CI is on: its run has not shown yet
        self.assertEqual(run_checks(FakeForge(pr(checks=()), files=DOCS))[0], 0)  # the paths CI skips: none is a pass
        asked = []
        none = run_checks(FakeForge(pr(checks=())), configured=lambda: asked.append(1) or False,
                          policy=replace(POLICY, gate_check=""))
        self.assertEqual((none[0], len(asked)), (0, 1))  # no workflow is on: read once, nothing to wait for
        self.assertIn("no CI is configured here", none[1])
        gated = run_checks(FakeForge(pr(checks=())), configured=lambda: False)
        self.assertEqual(gated[0], 1)  # a gate check named that can never pass: it ends, and says why
        self.assertIn("'CI OK' ([ci] gate) can never pass", gated[1])

    def test_a_push_the_forge_has_not_filed_waits_and_a_closed_pr_fails(self):
        class Pushed(FakeForge):
            def __init__(self, *states, at):
                super().__init__(*states)
                self.at = at

            def pushed(self, branch):
                return self.at.pop(0) if len(self.at) > 1 else self.at[0]

        forge = Pushed(pr(), pr(), at=["b" * 40, HEAD])
        self.assertEqual(run_checks(forge)[0], 0)
        self.assertEqual(run_checks(FakeForge(pr(state="CLOSED", checks=())))[0], 1)  # closed: ends by state

    def test_a_forge_that_cannot_be_read_is_the_worlds(self):
        self.assertEqual(run_checks(FakeForge(ForgeError("offline"), pr()), reads=1)[0], TEMPFAIL)

    def test_the_ci_system_re_running_it_is_waited_on(self):
        red = pr(checks=(Check("Tests", True, "failure"),))
        answers = iter([(True, "billing: re-running elsewhere")] * 2)
        code, said = run_checks(FakeForge(red, red, pr()), hold=lambda head: next(answers, None))
        self.assertEqual(code, 0)
        self.assertIn("CI SYSTEM: billing: re-running elsewhere", said)

    def test_it_never_sleeps_or_reads_a_clock(self):
        import ast
        import inspect

        tree = ast.parse(inspect.getsource(checks))
        names = {n.attr if isinstance(n, ast.Attribute) else n.id for n in ast.walk(tree)
                 if isinstance(n, (ast.Attribute, ast.Name))}
        self.assertFalse(names & {"sleep", "time", "monotonic", "Clock", "await_checks"}, names & {"sleep", "time"})


class ReviewFindingsTests(unittest.TestCase):
    """What an independent review of the port found: each is pinned so it cannot come back."""

    def test_the_review_block_ends_at_the_next_heading(self):
        check = settings.heading_review("## Review gate")
        self.assertEqual(check("## Review gate\n\n## Summary\nfoo", "a")[0], False)  # empty, then another section
        self.assertEqual(check("## Review gate\nfine\n## Summary\nfoo", "a"), (True, ""))
        self.assertEqual(check("Review gate\nfine", "a")[0], False)  # the heading as written

    def test_a_review_command_that_hangs_fails_the_review(self):
        check = settings.command_review("sleep 5", Path("."))
        with mock.patch.object(settings.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 60)):
            self.assertEqual(check("body", "a")[0], False)

    def test_the_review_block_and_the_review_command_are_two_ways_set_one(self):
        with self.assertRaisesRegex(config.ConfigError, "set one"):
            config.parse(Path("."), '[merge]\nreview_block = "## R"\nreview_check = "true"\n', Path("x"), "p")


class HoldAndHeadingTests(unittest.TestCase):
    def test_a_deeper_heading_stays_inside_the_review_block_a_shallower_or_equal_one_ends_it(self):
        check = settings.heading_review("## Review gate")
        self.assertEqual(check("## Review gate\n### Findings\nnone\n## Summary\nx", "a"), (True, ""))
        self.assertEqual(check("## Review gate\n\n## Summary\nx", "a")[0], False)  # nothing before the next section
        self.assertEqual(check("## Review gate\nfine\n# Title\n", "a"), (True, ""))
        self.assertEqual(check("## Review gate\n# Title\ntext", "a")[0], False)
        deep = settings.heading_review("### Notes")
        self.assertEqual(deep("### Notes\n#### sub\ntext\n## Next", "a"), (True, ""))

    def test_the_projects_ci_hold_command_says_whether_its_ci_system_is_re_running_it(self):
        hold = settings.command_hold('echo "runner lost: $MERGE_HEAD"; exit $CODE', Path("."))
        for code, want in (("0", (True, f"runner lost: {HEAD}")), ("2", (False, f"runner lost: {HEAD}")), ("1", None)):
            with mock.patch.dict("os.environ", {"CODE": code}):
                self.assertEqual(hold(HEAD), want, code)

    def test_a_hold_command_that_hangs_gives_no_word(self):
        with mock.patch.object(settings.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 120)):
            self.assertIsNone(settings.command_hold("hang", Path("."))(HEAD))


class TrustedConfigTests(unittest.TestCase):
    def test_a_pull_request_cannot_change_the_gate_it_is_judged_by(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            run = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=repo,  # noqa: E731
                                            check=True, capture_output=True)
            run("init", "-q", "-b", "main")
            (repo / ".factory.toml").write_text('[merge]\nreview_block = "## Review gate"\n')
            run("add", "-A")
            run("commit", "-qm", "main")
            run("update-ref", "refs/remotes/origin/main", "HEAD")
            (repo / ".factory.toml").write_text("[merge]\n")  # the branch under review drops the requirement
            cfg = merge_cli.trusted_config(repo)
            self.assertEqual(cfg.merge.review_block, "## Review gate")
            run("update-ref", "-d", "refs/remotes/origin/main")
            self.assertEqual(merge_cli.trusted_config(repo).merge.review_block, "")  # no default branch ref: its own


class SettingsTests(unittest.TestCase):
    def test_a_projects_merge_section_becomes_the_policy(self):
        text = ('[ci]\ngate = "CI OK"\nplumbing = ["CI retry"]\n[merge]\nreview_block = "## Review gate"\n'
                'docs_only = ["docs/**"]\nlight_check = "Settings only"\n')
        pol = settings.policy(config.parse(Path("."), text, Path("x"), "p"))
        self.assertEqual((pol.gate_check, pol.light_check, pol.hold_label), ("CI OK", "Settings only", "hold"))
        self.assertTrue(pol.is_docs_only(["docs/a.md"]) and not pol.gating("CI retry") and pol.gating("Tests"))
        self.assertEqual(pol.review("## Review gate\nfine", "a"), (True, ""))

    def test_nothing_set_asks_for_nothing_beyond_the_hold(self):
        pol = settings.policy(config.parse(Path("."), "[merge]\n", Path("x"), "p"))
        self.assertIsNone(pol.review)
        self.assertIsNone(permitted(policy=pol, body=""))

    def test_a_review_command_judges_the_body(self):
        text = '[merge]\nreview_check = "grep -q APPROVED && echo ok || (echo needs APPROVED; exit 1)"\n'
        pol = settings.policy(config.parse(Path("."), text, Path("x"), "p"))
        self.assertEqual(pol.review("APPROVED", "a")[0], True)
        self.assertEqual(pol.review("nope", "a"), (False, "needs APPROVED"))

    def test_the_section_is_checked(self):
        for text, needle in (("[merge]\ndocs_only = [1]\n", "merge.docs_only"),
                             ("[merge]\nextra = 1\n", "unknown key merge.extra")):
            with self.assertRaisesRegex(config.ConfigError, needle):
                config.parse(Path("."), text, Path("x"), "p")


class Runner:
    """Stands in for subprocess.run: answers by the longest command prefix, records every call."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, argv, **kw):
        self.calls.append(argv)
        for prefix in sorted(self.answers, key=len, reverse=True):
            if tuple(argv[:len(prefix) - 1]) == prefix[:-1] and len(argv) >= len(prefix) \
                    and argv[len(prefix) - 1].startswith(prefix[-1]):  # the last word may be the start of a path
                code, out = self.answers[prefix]
                return subprocess.CompletedProcess(argv, code, out if isinstance(out, str) else json.dumps(out), "")
        return subprocess.CompletedProcess(argv, 1, "", f"unexpected: {argv}")


def check_run(id_, name, conclusion=None, started="2026-12-24T18:05:00Z"):
    """A check run as GitHub's commit check-runs list gives it; no conclusion: still going."""
    return {"id": id_, "name": name, "status": "completed" if conclusion else "in_progress", "conclusion": conclusion,
            "started_at": started, "html_url": f"https://ci/{id_}"}


class OneVerdictTests(unittest.TestCase):
    """Every reader of a commit's CI result gives the same answer for the same check runs: the lane judging its
    candidate, the lane and the merge gate reading the default branch, and a release's verdict."""

    POL = d.Policy(gate_check="CI OK", non_gating=("runner / *",))
    LANE, MAIN, LATER = "2026-12-24T18:05:00Z", "2026-12-24T18:13:00Z", "2026-12-24T18:20:00Z"
    WORDS = {checks.State.PASSED: "passed", checks.State.RED: "failed", checks.State.WORLD: "failed",
             checks.State.WAIT: "running", checks.State.NONE: "none"}

    def cases(self):
        lane = [check_run(1, "tests", "success", self.LANE), check_run(2, "CI OK", "success", self.LANE)]
        return {
            "landed, tested again on main, still going": (lane + [check_run(3, "tests", None, self.MAIN)], "passed"),
            "passed as the candidate, failed on main (f396ecf)": (
                lane + [check_run(3, "tests", "failure", self.MAIN), check_run(4, "CI OK", "success", self.MAIN)],
                "failed"),
            "failed, and its re-run goes": ([check_run(1, "tests", "failure"), check_run(2, "CI OK", "failure"),
                                            check_run(3, "tests", None, self.MAIN)], "running"),
            "failed, then passed on a re-run": ([check_run(1, "tests", "failure"), check_run(2, "tests", "success",
                                                                                              self.MAIN),
                                                check_run(3, "CI OK", "success", self.MAIN)], "passed"),
            "a check besides the gate failed": ([check_run(1, "tests", "failure"), check_run(2, "CI OK", "success")],
                                                "failed"),
            "only CI's plumbing failed": (lane + [check_run(3, "runner / Pick runner", "failure")], "passed"),
            "every check passed, the gate has not run yet": ([check_run(1, "tests", "success")], "running"),
            "the world ended a job": ([check_run(1, "tests", "cancelled"), check_run(2, "CI OK", "failure")], "failed"),
            "CI skipped the commit": ([], "none"),
        }

    def readers(self, runs):
        def api(root, *args, **kw):
            return [{"sha": "c1"}] if "/commits?sha=" in args[-1] else {"check_runs": runs}
        with mock.patch.object(gh, "api", api):
            forge = github.GitHubForge(Path("."), policy=self.POL)
            candidate = self.WORDS[checks.judge(forge.commit_checks("c1"), self.POL, "c1").state]
            red = forge.base_ci("main").red
            release = releases.ci(Path("."), "c1", self.POL)
        return candidate, red, release

    def test_every_reader_gives_the_same_answer_for_the_same_check_runs(self):
        world = {"the world ended a job"}  # no verdict on the code: the base reads the commit before (none here)
        for what, (runs, said) in self.cases().items():
            with self.subTest(what):
                self.assertEqual(self.readers(runs), (said, said == "failed" and what not in world, said))

    def test_a_red_base_names_the_failed_run(self):
        runs = self.cases()["passed as the candidate, failed on main (f396ecf)"][0]
        with mock.patch.object(gh, "api", lambda root, *a, **k: [{"sha": "c1"}] if "/commits?sha=" in a[-1]
                               else {"check_runs": runs}):
            self.assertEqual(github.GitHubForge(Path("."), policy=self.POL).base_ci("main"), BaseCi(True, "https://ci/3"))


RAW_PR = {"number": 7, "title": "t", "url": "u", "state": "OPEN", "isDraft": False, "isCrossRepository": False,
          "headRefName": "topic", "headRefOid": HEAD, "baseRefName": "main", "body": "b",
          "author": {"login": "dev"}, "labels": [{"name": "hold"}], "updatedAt": "2033-05-18T03:33:20Z",
          "statusCheckRollup": [{"name": "Tests", "status": "COMPLETED", "conclusion": "SUCCESS"},
                                {"name": "CI OK", "status": "IN_PROGRESS", "conclusion": ""}, {"context": "old-style"}]}


class GitHubTests(unittest.TestCase):
    def forge(self, answers):
        runner = Runner(answers)
        return github.GitHubForge(Path("."), runner, d.Policy(gate_check="CI OK")), runner

    def test_a_pull_request_is_read_into_the_model(self):
        forge, _ = self.forge({("gh", "pr", "view", "7"): (0, RAW_PR)})
        pr_ = forge.pull_request(7)
        self.assertEqual((pr_.head, pr_.base, pr_.author, pr_.labels), (HEAD, "main", "dev", ("hold",)))
        self.assertEqual([(c.name, c.completed, c.conclusion) for c in pr_.checks], [("Tests", True, "success"), ("CI OK", False, "")])
        self.assertEqual(pr_.updated, 2_000_000_000.0)

    def test_a_forge_that_says_no_is_a_forge_error(self):
        forge, _ = self.forge({})
        with self.assertRaises(ForgeError):
            forge.pull_request(7)

    def test_files_come_from_the_api(self):
        forge, _ = self.forge({("gh", "api", "-X", "GET", "--paginate", "--slurp"): (0, [[{"filename": "a"}], [{"filename": "b"}]])})
        self.assertEqual(forge.files(7), ("a", "b"))

    def test_a_file_moved_out_of_a_folder_counts_in_that_folder_too(self):
        forge, _ = self.forge({("gh", "api", "-X", "GET", "--paginate", "--slurp"): (0, [[
            {"filename": "docs/x.md", "previous_filename": ".claude/skills/x/SKILL.md", "status": "renamed"}, {"filename": "b"}]])})
        self.assertEqual(forge.files(7), ("docs/x.md", ".claude/skills/x/SKILL.md", "b"))

    def test_the_bases_state_is_its_newest_commit_ci_has_a_verdict_on(self):
        forge, _ = self.forge({
            ("gh", "api", "-X", "GET", "repos/{owner}/{repo}/commits?sha=main"): (0, [{"sha": "c1"}, {"sha": "c2"}]),
            ("gh", "api", "-X", "GET", "repos/{owner}/{repo}/commits/c1/check-runs"): (0, {"check_runs": [{"name": "CI OK", "status": "in_progress"}]}),
            ("gh", "api", "-X", "GET", "repos/{owner}/{repo}/commits/c2/check-runs"): (0, {"check_runs": [{"name": "CI OK", "status": "completed", "conclusion": "failure", "html_url": "u"}]})})
        self.assertEqual(forge.base_ci("main"), BaseCi(True, "u"))

    def test_the_base_is_read_down_to_a_verdict_and_a_commits_checks_whole_however_many(self):
        line = [{"sha": f"c{n}"} for n in range(250)]  # CI skipped the newest 150 (a docs-only stretch, say)
        many = [{"name": f"job {n}", "status": "completed", "conclusion": "success"} for n in range(130)]
        asked = []

        def api(root, *args, **kw):
            path = args[-1]
            asked.append(path)
            page = int(path.rsplit("page=", 1)[1])
            if "/commits?sha=" in path:
                return line[(page - 1) * gh.PER_PAGE:page * gh.PER_PAGE]
            sha = path.split("/commits/")[1].split("/")[0]
            runs = ([{"name": "CI OK", "status": "completed", "conclusion": "failure", "html_url": "u"}]
                    if sha == "c150" else many if sha == "c0" else [])
            return {"check_runs": runs[(page - 1) * gh.PER_PAGE:page * gh.PER_PAGE]}
        with mock.patch.object(gh, "api", api):
            forge = github.GitHubForge(Path("."), policy=d.Policy(gate_check="CI OK"))
            self.assertEqual(len(forge.commit_checks("c0")), 130)
            self.assertEqual(forge.base_ci("main"), BaseCi(True, "u"))
        self.assertFalse(any("c151" in a for a in asked))  # no further than the verdict
        self.assertFalse(any("commits?sha=" in a and "page=3" in a for a in asked))

    def test_a_base_commit_whose_run_the_world_ended_says_nothing_and_the_one_before_is_read(self):
        cancelled = {"check_runs": [{"name": "tests", "status": "completed", "conclusion": "cancelled", "html_url": "c"},
                                    {"name": "CI OK", "status": "completed", "conclusion": "failure", "html_url": "g"}]}
        for before, red in (({"check_runs": [{"name": "CI OK", "status": "completed", "conclusion": "success"}]},
                             BaseCi(False)),
                            ({"check_runs": [{"name": "CI OK", "status": "completed", "conclusion": "failure",
                                              "html_url": "u"}]}, BaseCi(True, "u"))):
            forge, _ = self.forge({
                ("gh", "api", "-X", "GET", "repos/{owner}/{repo}/commits?sha=main"): (0, [{"sha": "c1"}, {"sha": "c2"}]),
                ("gh", "api", "-X", "GET", "repos/{owner}/{repo}/commits/c1/check-runs"): (0, cancelled),
                ("gh", "api", "-X", "GET", "repos/{owner}/{repo}/commits/c2/check-runs"): (0, before)})
            with self.subTest(red):
                self.assertEqual(forge.base_ci("main"), red)

    def test_a_landed_branch_is_deleted_on_the_forge_and_here(self):
        forge, runner = self.forge({("gh", "api", "-X", "DELETE"): (0, ""), ("git", "branch", "-d"): (0, "")})
        self.assertEqual(forge.delete_branch("topic"), "branch deleted")
        self.assertIn(["git", "branch", "-d", "topic"], runner.calls)

    def test_only_world_failed_runs_are_re_run(self):
        runs = [{"databaseId": 1, "status": "completed", "conclusion": "cancelled"},
                {"databaseId": 2, "status": "completed", "conclusion": "failure"},
                {"databaseId": 3, "status": "in_progress", "conclusion": ""}]
        forge, runner = self.forge({("gh", "run", "list"): (0, runs), ("gh", "run", "rerun"): (0, "")})
        self.assertTrue(forge.rerun_world_failures(HEAD))
        self.assertEqual([c for c in runner.calls if "rerun" in c], [["gh", "run", "rerun", "1", "--failed"]])

    def test_every_failed_run_is_re_run_when_asked_whatever_ended_it(self):
        runs = [{"databaseId": 1, "status": "completed", "conclusion": "cancelled"},
                {"databaseId": 2, "status": "completed", "conclusion": "failure"},
                {"databaseId": 3, "status": "completed", "conclusion": "success"}]
        forge, runner = self.forge({("gh", "run", "list"): (0, runs), ("gh", "run", "rerun"): (0, "")})
        self.assertTrue(forge.rerun_failed(HEAD))
        self.assertEqual([c[3] for c in runner.calls if "rerun" in c], ["1", "2"])

    def test_whether_a_head_was_re_run_and_after_what_is_read_from_its_runs_attempts(self):
        first = {"databaseId": 1, "attempt": 1, "status": "completed"}
        third = {"databaseId": 2, "attempt": 3, "status": "completed"}
        for runs, ended in (([first], frozenset()), ([], frozenset()),
                            ([first, third], frozenset({"cancelled", "failure"})),
                            ([first, {**third, "status": "in_progress"}], None)):  # a re-run goes: not read yet
            forge, runner = self.forge({("gh", "run", "list"): (0, runs),
                                        ("gh", "run", "view", "2", "--attempt", "1"): (0, {"conclusion": "cancelled"}),
                                        ("gh", "run", "view", "2", "--attempt", "2"): (0, {"conclusion": "failure"})})
            with self.subTest(runs=runs):
                self.assertEqual(forge.reran(HEAD), ended)
                self.assertIn("databaseId,attempt,status", runner.calls[0])
        with self.assertRaises(ForgeError):
            self.forge({})[0].reran(HEAD)

    def test_a_commits_checks_and_the_labelled_pull_requests_are_read(self):
        forge, _ = self.forge({
            ("gh", "api", "-X", "GET", "repos/{owner}/{repo}/commits/c1/check-runs"): (0, {"check_runs": [
                {"name": "CI OK", "status": "completed", "conclusion": "success"}, {"name": "Tests", "status": "queued"}]}),
            ("gh", "pr", "list", "--label"): (0, [{"number": 9}, {"number": 4}])})
        self.assertEqual(forge.commit_checks("c1"), (Check("CI OK", True, "success"), Check("Tests", False, "")))
        self.assertEqual(forge.labelled("landing"), (4, 9))



if __name__ == "__main__":
    unittest.main()
