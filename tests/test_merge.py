"""The merge gate (sfactory/merge): the verdict for each rule, the landing loop, the code-or-world rule, and the GitHub
binding. The rules are the ones a project's own gate script was held to before the factory owned them."""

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

from sfactory import config, gh, sdlc  # noqa: E402
from sfactory.deploy import releases  # noqa: E402
from sfactory.merge import cli as merge_cli  # noqa: E402
from sfactory.merge import decide as d  # noqa: E402
from sfactory.merge import checks, github, land, settings  # noqa: E402
from sfactory.merge.forge import ForgeError  # noqa: E402
from sfactory.merge.model import (  # noqa: E402
    TEMPFAIL, BaseCi, Check, Compare, PullRequest, Snapshot, Verdict)

HEAD, SHA = "a" * 40, "m" * 40
NOW = 2_000_000_000.0
BODY = "## Review gate\n\nReviewed it.\n\n**Blocking:** none\n"
CODE, DOCS = ("src/x.py", "docs/notes.md"), ("docs/notes.md", "README.md")
POLICY = d.Policy(gate_check="CI OK", docs_only=(d.glob_regex("docs/**"), d.glob_regex("*.md")),
                  risky=(d.glob_regex("**/migrations/**"), d.glob_regex("infra/**")), light_check="Settings only",
                  review=settings.heading_review("## Review gate"), non_gating=("CI retry",))


def ok(name):
    return Check(name, True, "success")


GREEN = (ok("Tests"), ok("Skills"), ok("CI OK"))


def snap(files=CODE, behind=Compare(0, ()), base_ci=BaseCi(False), pushed=None, **over):
    base = dict(number=7, title="feat: thing", url="https://forge/pull/7", head=HEAD, base="main", branch="topic",
                body=BODY, author="dev", checks=GREEN, updated=NOW - 10_000)
    return Snapshot(pr=PullRequest(**{**base, **over}), files=tuple(files), behind=behind, base_ci=base_ci, pushed=pushed)


def verdict(policy=POLICY, fixes_base=False, **kw):
    return d.decide(snap(**kw), policy, NOW, fixes_base)


class DecideTests(unittest.TestCase):
    def test_merge_when_every_rule_holds(self):
        self.assertEqual(verdict().verdict, Verdict.MERGE)

    def test_risky_paths_add_a_note_never_a_stop(self):
        g = verdict(files=("db/migrations/001.sql", "src/x.py"))
        self.assertEqual((g.verdict, g.risky), (Verdict.MERGE, ["db/migrations/001.sql"]))
        self.assertIn("deploy is watched", g.notes[0])

    def test_the_hold_label_asks_a_person(self):
        g = verdict(labels=("hold",))
        self.assertEqual(g.verdict, Verdict.ASK)
        self.assertEqual(verdict(policy=replace(POLICY, hold_label="wait-for-me"), labels=("hold",)).verdict, Verdict.MERGE)

    def test_a_conflict_is_fix(self):
        self.assertEqual(verdict(mergeable="CONFLICTING").verdict, Verdict.FIX)

    def test_a_conflict_is_the_one_fix_that_names_the_outcome_conflict(self):
        self.assertEqual(verdict(mergeable="CONFLICTING").outcome, "conflict")
        red = verdict(checks=(ok("Tests"), Check("CI OK", True, "failure")))
        self.assertEqual((red.verdict, red.outcome), (Verdict.FIX, ""))
        self.assertEqual(verdict().outcome, "")
        forge = FakeForge(pr())
        forge.update_branch = lambda number: "auth failed"  # the forge could not bring it current: not a conflict
        failed = land.bring_current(forge, verdict(behind=Compare(3, ("src/y.py",))))
        self.assertEqual((failed.verdict, failed.outcome), (Verdict.FIX, ""))  # auth, network: never sent to an agent

    def test_red_ci_is_fix_and_so_is_a_red_check_beside_the_gate(self):
        for checks in ((ok("Tests"), Check("CI OK", True, "failure")), (ok("CI OK"), Check("Lint", True, "failure"))):
            self.assertEqual(verdict(checks=checks).verdict, Verdict.FIX, checks)

    def test_a_code_pr_without_the_review_block_is_fix_and_a_docs_one_needs_none(self):
        self.assertEqual(verdict(body="no block").verdict, Verdict.FIX)
        self.assertEqual(verdict(body="## Review gate\n").verdict, Verdict.FIX)  # empty
        self.assertEqual(verdict(files=DOCS, body="no block").verdict, Verdict.MERGE)

    def test_no_review_policy_asks_for_none(self):
        self.assertEqual(verdict(policy=replace(POLICY, review=None), body="").verdict, Verdict.MERGE)

    def test_a_settings_only_change_needs_no_review_block_only_once_ci_says_so(self):
        light = (*GREEN, ok("Settings only"))
        self.assertEqual(verdict(body="", checks=light).verdict, Verdict.MERGE)
        skipped = (*GREEN, Check("Settings only", True, "skipped"))
        self.assertEqual(verdict(body="", checks=skipped).verdict, Verdict.FIX)
        undecided = (ok("Tests"), Check("CI OK", False), Check("Settings only", False))
        self.assertEqual(verdict(body="", checks=undecided).verdict, Verdict.WAIT)

    def test_running_ci_waits_and_the_gate_must_be_green_on_a_code_pr(self):
        self.assertEqual(verdict(checks=(ok("Tests"), Check("CI OK", False))).verdict, Verdict.WAIT)
        self.assertEqual(verdict(checks=(ok("Tests"),)).verdict, Verdict.WAIT)
        self.assertEqual(verdict(checks=()).verdict, Verdict.WAIT)

    def test_unknown_mergeability_waits(self):
        self.assertEqual(verdict(mergeable="UNKNOWN").verdict, Verdict.WAIT)

    def test_plumbing_names_a_workflow_and_its_jobs_are_plumbing_too(self):
        policy = replace(POLICY, non_gating=("CI retry", "skills / runner"))
        for name in ("CI retry", "CI retry / Pick runner", "skills / runner"):
            self.assertFalse(policy.gating(name), name)
        for name in ("Tests / CI OK", "CI retry plus", "Skills"):
            self.assertTrue(policy.gating(name), name)

    def test_a_check_that_never_decides_never_blocks(self):
        self.assertEqual(verdict(checks=(*GREEN, Check("CI retry", True, "failure"))).verdict, Verdict.MERGE)

    def test_a_red_base_waits_without_retry_unless_this_pr_repairs_it(self):
        red = BaseCi(True, "https://forge/run/1")
        g = verdict(base_ci=red)
        self.assertEqual((g.verdict, g.retry), (Verdict.WAIT, False))
        self.assertEqual(verdict(base_ci=red, fixes_base=True).verdict, Verdict.MERGE)

    def test_a_closed_or_draft_pr_waits_without_retry(self):
        for over in ({"state": "MERGED"}, {"draft": True}):
            g = verdict(**over)
            self.assertEqual((g.verdict, g.retry), (Verdict.WAIT, False), over)

    def test_behind_in_code_is_brought_current_by_the_gate_not_a_person(self):
        g = verdict(behind=Compare(3, ("src/y.py",)))
        self.assertEqual((g.verdict, g.update), (Verdict.WAIT, True))
        self.assertEqual(verdict(behind=Compare(2, ("docs/a.md",))).verdict, Verdict.MERGE)  # docs never count
        self.assertTrue(verdict(behind=Compare(2, ("docs/a.md",), capped=True)).update)  # a full page may hide code
        self.assertEqual(verdict(files=DOCS, behind=Compare(3, ("src/y.py",))).verdict, Verdict.MERGE)

    def test_a_docs_only_pr_passes_on_its_own_checks_and_settles_first(self):
        self.assertEqual(verdict(files=DOCS, checks=(ok("Skills"),)).verdict, Verdict.MERGE)
        self.assertEqual(verdict(files=DOCS, checks=(Check("Skills", True, "failure"),)).verdict, Verdict.FIX)
        fresh = verdict(files=DOCS, checks=(), updated=NOW - 60)
        self.assertEqual(fresh.verdict, Verdict.WAIT)
        old = verdict(files=DOCS, checks=())
        self.assertEqual((old.verdict, old.ci), (Verdict.MERGE, "docs-only, no checks"))

    def test_a_push_the_forge_has_not_filed_on_the_pr_waits(self):
        g = verdict(pushed="b" * 40)
        self.assertEqual(g.verdict, Verdict.WAIT)
        self.assertIn("not yet put the push", g.reasons[0])

    def test_no_gate_check_named_means_every_check_must_pass(self):
        bare = replace(POLICY, gate_check="")
        self.assertEqual(verdict(policy=bare, checks=(ok("Tests"),)).verdict, Verdict.MERGE)
        self.assertEqual(verdict(policy=bare, checks=(ok("Tests"), Check("Lint", True, "failure"))).verdict, Verdict.FIX)

    def test_a_glob_means_what_a_ci_path_filter_means(self):
        rx = d.glob_regex("docs/**")
        self.assertTrue(rx.match("docs/a/b.md") and not rx.match("docs2/a.md"))
        self.assertTrue(d.glob_regex("*.md").match("README.md") and not d.glob_regex("*.md").match("a/README.md"))
        self.assertTrue(d.glob_regex("**/migrations/**").match("migrations/1.sql"))


class WorldTests(unittest.TestCase):
    def test_a_check_the_world_ended_is_not_a_code_failure(self):
        red = lambda name, c: Check(name, True, c)  # noqa: E731
        for checks, world in (((red("A", "cancelled"), red("CI OK", "failure")), True),
                              ((red("A", "timed_out"), red("B", "startup_failure")), True),
                              ((red("A", "cancelled"), red("T", "failure")), False),  # a red test is the code's
                              ((red("CI OK", "failure"),), False),  # the gate alone says nothing
                              (GREEN, False)):
            self.assertEqual(d.world_failed(checks, POLICY), world, checks)

    def test_the_gate_records_whether_it_is_the_worlds_and_whether_it_is_settled(self):
        g = verdict(checks=(Check("Tests", True, "cancelled"), Check("Skills", False)))
        self.assertEqual((g.verdict, g.world, g.settled), (Verdict.FIX, True, False))


class FakeForge:
    """A forge that answers from a script: each read takes the next pull request (the last repeats)."""

    def __init__(self, *states, files=CODE, behind=Compare(0, ()), base_ci=BaseCi(False), rerun=True, merge_error=None,
                 label_error=None):
        self.states, self.files_, self.behind_, self.base_ci_ = list(states), files, behind, base_ci
        self.rerun, self.merge_error, self.calls, self.comments, self.current = rerun, merge_error, [], [], states[0]
        self.label_error, self.labelled = label_error, []

    def pull_request(self, number):
        self.current = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        if isinstance(self.current, Exception):
            raise self.current
        return self.current

    def files(self, number):
        return tuple(self.files_)

    def compare(self, head, base):
        return self.behind_

    def base_ci(self, base):
        return self.base_ci_

    def pushed(self, branch):
        return None

    def update_branch(self, number):
        self.calls.append("update")
        return ""

    def noted(self, number, marker):
        return any(marker in c for c in self.comments)

    def comment(self, number, body):
        self.comments.append(body)

    def merge(self, number, head, method):
        self.calls.append(("merge", head, method))
        if self.merge_error:
            raise ForgeError(self.merge_error)
        return SHA

    def delete_branch(self, branch):
        self.calls.append(("delete", branch))
        return "branch deleted"

    def number_for(self, branch):
        return self.current.number

    def set_label(self, number, label, on):
        if self.label_error:
            raise ForgeError(self.label_error)
        self.labelled.append((number, label, on))

    def rerun_world_failures(self, head):
        self.calls.append("rerun")
        return self.rerun

    def rerun_failed(self, head):
        self.calls.append("rerun-failed")
        return self.rerun


def pr(**over):
    return snap(**over).pr


class Clock(land.Clock):
    def __init__(self):
        self.t = NOW
        super().__init__(now=lambda: self.t, sleep=self._sleep)

    def _sleep(self, seconds):
        self.t += seconds


def run_land(forge, wait=3600, policy=POLICY, method="merge", deploy=None, **kw):
    """Wait for the gate, merge, watch: the merge gate's own steps in a row."""
    said = []
    code, g = land.await_merge(forge, 7, policy, Clock(), wait, said.append, **kw)
    if code:
        return code, said
    code, sha = land.merge_now(forge, g, method, said.append)
    if not code and deploy is not None and not (g.docs_only and not g.risky):
        code = deploy(sha)
    return code, said


class LandTests(unittest.TestCase):
    def test_it_waits_for_ci_then_merges_pinned_to_the_head(self):
        running = pr(checks=(ok("Tests"), Check("CI OK", False)))
        forge = FakeForge(running, pr())
        code, said = run_land(forge)
        self.assertEqual(code, 0)
        self.assertIn(("merge", HEAD, "merge"), forge.calls)
        self.assertTrue(any(s.startswith("MERGED #7 as mmmmmmm") for s in said))

    def test_it_uses_the_method_the_project_chose(self):
        forge = FakeForge(pr())
        run_land(forge, method="squash")
        self.assertIn(("merge", HEAD, "squash"), forge.calls)

    def test_it_stops_on_a_fix_an_ask_or_a_wait_that_will_not_clear(self):
        for over in ({"mergeable": "CONFLICTING"}, {"labels": ("hold",)}, {"draft": True}):
            forge = FakeForge(pr(**over))
            code, said = run_land(forge)
            self.assertEqual(code, 1, over)
            self.assertTrue(said[-1].startswith("NOT MERGED"))
            self.assertFalse([c for c in forge.calls if isinstance(c, tuple)])

    def test_it_gives_up_after_the_wait(self):
        code, said = run_land(FakeForge(pr(checks=(Check("CI OK", False),))), wait=90)
        self.assertEqual(code, 2)
        self.assertIn("still WAIT", said[-1])

    def test_a_behind_branch_is_brought_current_then_waited_on(self):
        forge = FakeForge(pr(), behind=Compare(0, ()))
        forge.behind_ = Compare(1, ("src/y.py",))
        original = forge.update_branch

        def update(number):
            forge.behind_ = Compare(0, ())  # the new head catches up
            return original(number)
        forge.update_branch = update
        code, _ = run_land(forge)
        self.assertEqual(code, 0)
        self.assertEqual(forge.calls[0], "update")

    def test_a_failed_update_is_fix(self):
        forge = FakeForge(pr(), behind=Compare(1, ("src/y.py",)))
        forge.update_branch = lambda number: "conflicts"
        code, said = run_land(forge)
        self.assertEqual(code, 1)
        self.assertIn("updating the branch failed (conflicts)", "\n".join(said))

    def test_risky_paths_are_noted_once_and_a_docs_only_merge_watches_nothing(self):
        forge = FakeForge(pr(), files=("infra/a.yml", "src/x.py"))
        watched = []
        run_land(forge, deploy=lambda sha: watched.append(sha) or 0)
        run_land(forge)
        self.assertEqual(len(forge.comments), 1)
        self.assertEqual(watched, [SHA])
        docs = FakeForge(pr(files=DOCS, checks=(ok("Skills"),)), files=DOCS)
        watched.clear()
        run_land(docs, deploy=lambda sha: watched.append(sha) or 0)
        self.assertEqual(watched, [])

    def test_a_failed_merge_is_reported(self):
        code, said = run_land(FakeForge(pr(), merge_error="head moved"))
        self.assertEqual(code, 1)
        self.assertIn("MERGE FAILED #7: head moved", said[-1])

    def test_a_forge_that_cannot_be_read_waits_it_never_guesses(self):
        code, said = run_land(FakeForge(ForgeError("down")), wait=60)
        self.assertEqual(code, 2)
        self.assertIn("the forge could not be read: down", "\n".join(said))

    def test_the_ci_system_re_running_it_is_waited_on(self):
        red = pr(checks=(Check("Tests", True, "failure"), Check("CI OK", True, "failure")))
        forge = FakeForge(red, red, pr())
        answers = iter([(True, "billing: re-running elsewhere"), None])
        code, said = run_land(forge, hold=lambda head: next(answers, None))
        self.assertEqual(code, 1)  # a failing test is still the code's once the CI system stops re-running it
        self.assertIn("CI SYSTEM: billing: re-running elsewhere", said)

    def test_what_the_world_ended_is_re_run_once_then_it_says_run_it_again(self):
        cancelled = pr(checks=(Check("Lint", True, "cancelled"), ok("Tests"), Check("CI OK", True, "failure")))
        forge = FakeForge(cancelled)
        code, said = run_land(forge)
        self.assertEqual(code, TEMPFAIL)
        self.assertEqual(forge.calls.count("rerun"), 1)
        self.assertFalse([c for c in forge.calls if isinstance(c, tuple)])

    def test_a_re_run_the_forge_refused_is_the_worlds_failure_at_once(self):
        cancelled = pr(checks=(Check("Lint", True, "cancelled"), Check("CI OK", True, "failure")))
        code, _ = run_land(FakeForge(cancelled, rerun=False))
        self.assertEqual(code, TEMPFAIL)

    def test_it_waits_for_what_still_runs_before_calling_a_red_check_the_worlds(self):
        mid = pr(checks=(Check("Lint", True, "cancelled"), Check("Tests", False)))
        red = pr(checks=(Check("Lint", True, "cancelled"), Check("Tests", True, "failure")))
        forge = FakeForge(mid, red)
        code, _ = run_land(forge)
        self.assertEqual(code, 1)  # a red test showed up: the code's, no re-run
        self.assertNotIn("rerun", forge.calls)

    def test_a_re_run_that_goes_green_merges(self):
        cancelled = pr(checks=(Check("Lint", True, "cancelled"), Check("CI OK", True, "failure")))
        forge = FakeForge(cancelled, pr())
        code, _ = run_land(forge)
        self.assertEqual(code, 0)
        self.assertEqual(forge.calls.count("rerun"), 1)


class ComposeTests(unittest.TestCase):
    """What a flow does as separate steps: wait for the gate, then merge."""

    def test_waiting_then_merging_is_landing(self):
        forge = FakeForge(pr(checks=(ok("Tests"), Check("CI OK", False))), pr())
        code, g = land.await_merge(forge, 7, POLICY, Clock(), 3600, lambda s: None)
        self.assertEqual((code, g.verdict), (0, Verdict.MERGE))
        self.assertFalse([c for c in forge.calls if isinstance(c, tuple)])  # waiting merged nothing
        self.assertEqual(land.merge_now(forge, g, "squash", lambda s: None), (0, SHA))
        self.assertIn(("merge", HEAD, "squash"), forge.calls)

    def test_the_gate_step_ends_the_way_a_flow_reads_it(self):
        for state, code in ((pr(), 0), (pr(labels=("hold",)), 1), (pr(mergeable="CONFLICTING"), 1)):
            self.assertEqual(land.await_merge(FakeForge(state), 7, POLICY, Clock(), 0, lambda s: None)[0], code)

    def test_a_merge_the_gate_would_refuse_is_not_made(self):
        forge = FakeForge(pr(labels=("hold",)))
        code, g = land.await_merge(forge, 7, POLICY, Clock(), 0, lambda s: None)
        self.assertEqual(code, 1)
        self.assertFalse([c for c in forge.calls if isinstance(c, tuple)])


class CliTests(unittest.TestCase):
    """`factory pr gate|merge|watch|land` over a fake forge: the exit codes a flow's steps read."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        (self.repo / ".factory.toml").write_text('[ci]\ngate = "CI OK"\n[merge]\nwatch_deploy = "echo up"\n')

    def run_cli(self, forge, *argv):
        out = io.StringIO()
        with mock.patch.object(merge_cli, "GitHubForge", lambda *a, **k: forge), contextlib.redirect_stdout(out):
            code = merge_cli.main([*argv, "--repo", str(self.repo)])
        return code, out.getvalue()

    def test_gate_exits_1_for_a_person_and_2_for_nothing_to_do_yet(self):
        self.assertEqual(self.run_cli(FakeForge(pr(mergeable="CONFLICTING")), "gate", "7")[0], 1)
        self.assertEqual(self.run_cli(FakeForge(pr(checks=(Check("CI OK", False),))), "gate", "7")[0], 2)

    def test_gate_writes_the_outcome_conflict_for_the_flow_with_and_without_waiting(self):
        result = self.repo / "result.json"
        with mock.patch.dict("os.environ", {"FACTORY_RESULT": str(result)}), mock.patch.object(land, "Clock", Clock):
            for wait in ((), ("--wait-minutes", "5")):
                with self.subTest(wait=wait):
                    result.unlink(missing_ok=True)
                    code, _ = self.run_cli(FakeForge(pr(mergeable="CONFLICTING")), "gate", "7", *wait)
                    said = json.loads(result.read_text())
                    self.assertEqual((code, said["outcome"]), (1, "conflict"))
                    self.assertIn("merge conflict with main", said["summary"])
            red = pr(checks=(ok("Tests"), Check("CI OK", True, "failure")))
            for wait in ((), ("--wait-minutes", "5")):
                with self.subTest(red=wait):
                    result.unlink(missing_ok=True)
                    self.assertEqual(self.run_cli(FakeForge(red), "gate", "7", *wait)[0], 1)
                    self.assertFalse(result.exists())  # red CI is the code's: no word, so on_fail takes it
            self.assertEqual(self.run_cli(FakeForge(pr()), "gate", "7")[0], 0)
            self.assertFalse(result.exists())  # a pass writes no word either: it goes to the next step

    def test_checks_exits_0_green_1_red_with_the_log_and_75_for_the_world(self):
        red = pr(checks=(ok("Tests"), Check("CI OK", True, "failure")))
        cancelled = pr(checks=(Check("Lint", True, "cancelled"), Check("CI OK", True, "failure")))
        with mock.patch.object(land, "Clock", Clock), \
                mock.patch.object(merge_cli, "ci_log", lambda cfg: lambda head: f"the log of {head[:7]}"):
            self.assertEqual(self.run_cli(FakeForge(pr()), "checks", "7", "--wait-minutes", "5")[0], 0)
            running = pr(checks=(ok("Tests"), Check("CI OK", False)))
            forge = FakeForge(red, running, red)  # red, its re-run runs, red again: the project's one re-run is used
            code, text = self.run_cli(forge, "checks", "7", "--wait-minutes", "5")
            self.assertEqual((code, text.rstrip().endswith("the log of aaaaaaa")), (1, True))
            self.assertEqual(forge.calls.count("rerun-failed"), 1)
            self.assertEqual(self.run_cli(FakeForge(cancelled), "checks", "7", "--wait-minutes", "5")[0], TEMPFAIL)

    def test_merge_refuses_a_head_the_decision_was_not_for(self):
        forge = FakeForge(pr())
        code, text = self.run_cli(forge, "merge", "7", "--head", "b" * 40)
        self.assertEqual((code, "ask again" in text), (1, True))
        self.assertFalse([c for c in forge.calls if isinstance(c, tuple)])
        self.assertEqual(self.run_cli(FakeForge(pr()), "merge", "7", "--head", HEAD[:10])[0], 0)

    def test_gate_says_the_verdict_and_its_exit(self):
        code, text = self.run_cli(FakeForge(pr()), "gate", "7")
        self.assertEqual((code, "GATE #7 MERGE" in text), (0, True))
        code, text = self.run_cli(FakeForge(pr(labels=("hold",))), "gate", "7", "--json")
        self.assertEqual((code, json.loads(text)["verdict"]), (1, "ASK"))

    def test_gate_can_wait_and_says_75_when_the_world_ended_a_job_twice(self):
        cancelled = pr(checks=(Check("Lint", True, "cancelled"), Check("CI OK", True, "failure")))
        with mock.patch.object(land, "Clock", Clock):
            self.assertEqual(self.run_cli(FakeForge(cancelled), "gate", "7", "--wait-minutes", "5")[0], TEMPFAIL)

    def test_merge_merges_what_the_gate_passes_and_nothing_else(self):
        forge = FakeForge(pr())
        self.assertEqual(self.run_cli(forge, "merge", "7")[0], 0)
        self.assertIn(("merge", HEAD, "merge"), forge.calls)
        held = FakeForge(pr(labels=("hold",)))
        self.assertEqual(self.run_cli(held, "merge", "7")[0], 1)
        self.assertFalse([c for c in held.calls if isinstance(c, tuple)])

    def test_watch_ships_nothing_for_documentation_unless_it_is_risky(self):
        merged = pr(merge_commit=SHA)
        (self.repo / ".factory.toml").write_text(
            '[ci]\ngate = "CI OK"\n[merge]\nwatch_deploy = "echo up"\ndocs_only = ["docs/**", "*.md"]\n')
        code, text = self.run_cli(FakeForge(merged, files=DOCS), "watch", "7")
        self.assertEqual((code, "docs-only, nothing to ship" in text, "DEPLOY: up" in text), (0, True, False))
        (self.repo / ".factory.toml").write_text(
            '[ci]\ngate = "CI OK"\n[merge]\nwatch_deploy = "echo up"\ndocs_only = ["docs/**", "*.md"]\nrisky = ["README.md"]\n')
        code, text = self.run_cli(FakeForge(merged, files=DOCS), "watch", "7")
        self.assertEqual((code, "DEPLOY: up" in text, "docs-only" in text), (0, True, False))  # watched whatever else changed

    def test_passed_checks_are_kept_for_the_step_naming_the_commit_they_ran_on(self):
        out = self.repo / "out"
        with mock.patch.dict("os.environ", {"FACTORY_OUT": str(out)}), mock.patch.object(land, "Clock", Clock):
            self.assertEqual(self.run_cli(FakeForge(pr()), "checks", "7")[0], 0)
            self.assertEqual((out / "checks.md").read_text(),  # what CI said, on which pull request and commit
                             f"CI on pull request #7 passed on commit {HEAD}: passed (3/3).\n")
            red = pr(checks=(Check("Tests", True, "failure"),))
            (out / "checks.md").unlink()
            self.assertEqual(self.run_cli(FakeForge(red), "checks", "7")[0], 1)
            self.assertFalse((out / "checks.md").exists())  # only a pass is kept: red goes back to the build

    def test_watch_polls_the_projects_command_for_the_merge_commit(self):
        self.assertEqual(self.run_cli(FakeForge(pr(merge_commit=SHA)), "watch", "7")[0], 0)  # CODE files
        code, text = self.run_cli(FakeForge(pr()), "watch", "7")
        self.assertEqual((code, "is not merged" in text), (1, True))


def run_checks(forge, wait=3600, log=lambda head: "FAILED tests/test_x.py::test_y - assert 1 == 2", **kw):
    said = []
    code = checks.await_checks(forge, 7, kw.pop("policy", POLICY), Clock(), wait, said.append, log, **kw)
    return code, "\n".join(said)


class ChecksTests(unittest.TestCase):
    """Waiting for the checks on the head is its own part, apart from whether it may merge: it says passed, red with
    the failed jobs' log, or that the world ended a job; nothing about holds, reviews or conflicts."""

    def test_it_waits_for_the_checks_then_passes(self):
        running = pr(checks=(ok("Tests"), Check("CI OK", False)))
        code, said = run_checks(FakeForge(running, pr()))
        self.assertEqual(code, 0)
        self.assertIn("passed (3/3)", said)

    def test_holds_reviews_and_conflicts_are_not_its_business(self):
        for over in ({"labels": ("hold",)}, {"body": ""}, {"mergeable": "CONFLICTING"}):
            with self.subTest(over=over):
                self.assertEqual(run_checks(FakeForge(pr(**over)))[0], 0)

    def test_red_checks_run_again_before_they_count_so_a_flaky_test_does_not_send_the_work_back(self):
        red = pr(checks=(Check("Tests", True, "failure"), Check("CI OK", True, "failure")))
        running = pr(checks=(Check("Tests", False), Check("CI OK", False)))
        forge = FakeForge(red, red, running, pr())  # the re-run shows a moment later, then goes green
        self.assertEqual(run_checks(forge, reruns=1)[0], 0)
        self.assertEqual(forge.calls.count("rerun-failed"), 1)
        forge = FakeForge(red, running, red)
        code, said = run_checks(forge, reruns=1)
        self.assertEqual((code, forge.calls.count("rerun-failed")), (1, 1))  # red again: it counts, with the log
        self.assertIn("running the failed jobs again (1 of 1)", said)

    def test_red_checks_hand_back_the_failed_jobs_log_and_exit_1(self):
        red = pr(checks=(Check("Tests", True, "failure"), Check("CI OK", True, "failure")))
        asked = []
        code, said = run_checks(FakeForge(red), log=lambda head: asked.append(head) or "FAILED test_y - assert 1 == 2")
        self.assertEqual((code, asked), (1, [HEAD]))
        self.assertIn("failed: CI OK, Tests", said)
        self.assertTrue(said.rstrip().endswith("FAILED test_y - assert 1 == 2"), said)  # the log last: a step's tail shows it

    def test_a_log_that_cannot_be_read_is_said_and_the_checks_are_still_red(self):
        red = pr(checks=(Check("Tests", True, "failure"),))

        def broken(head):
            raise RuntimeError("gh: not logged in")

        code, said = run_checks(FakeForge(red), log=broken)
        self.assertEqual(code, 1)
        self.assertIn("the log could not be read: gh: not logged in", said)

    def test_it_judges_only_once_nothing_runs(self):
        mid = pr(checks=(Check("Tests", True, "failure"), Check("Lint", False)))
        red = pr(checks=(Check("Tests", True, "failure"), ok("Lint")))
        forge = FakeForge(mid, red)
        self.assertEqual(run_checks(forge)[0], 1)
        self.assertEqual(forge.states, [red])  # read twice: it waited for Lint

    def test_what_the_world_ended_is_re_run_once_then_it_says_run_it_again(self):
        cancelled = pr(checks=(Check("Lint", True, "cancelled"), ok("Tests"), Check("CI OK", True, "failure")))
        forge = FakeForge(cancelled)
        self.assertEqual(run_checks(forge)[0], TEMPFAIL)
        self.assertEqual(forge.calls.count("rerun"), 1)
        forge = FakeForge(cancelled, pr())
        self.assertEqual(run_checks(forge)[0], 0)  # the re-run went green
        self.assertEqual(run_checks(FakeForge(cancelled, rerun=False))[0], TEMPFAIL)

    def test_not_known_by_the_deadline_is_the_worlds_never_the_codes(self):
        code, said = run_checks(FakeForge(pr(checks=(Check("CI OK", False),))), wait=120)
        self.assertEqual(code, TEMPFAIL)
        self.assertIn("still running after 2 min", said)

    def test_a_head_with_no_checks_waits_unless_it_is_docs_only_and_settled(self):
        self.assertEqual(run_checks(FakeForge(pr(checks=())), wait=60)[0], TEMPFAIL)
        docs = FakeForge(pr(checks=(), updated=NOW - 10), files=DOCS)
        self.assertEqual(run_checks(docs)[0], 0)  # its checks are given a moment to appear, then none is a pass

    def test_a_push_the_forge_has_not_filed_waits_and_a_closed_pr_fails(self):
        class Pushed(FakeForge):
            def __init__(self, *states, at):
                super().__init__(*states)
                self.at = at

            def pushed(self, branch):
                return self.at.pop(0) if len(self.at) > 1 else self.at[0]

        forge = Pushed(pr(), at=["b" * 40, HEAD])
        self.assertEqual(run_checks(forge)[0], 0)
        self.assertEqual(run_checks(FakeForge(pr(state="MERGED")))[0], 1)

    def test_a_forge_that_cannot_be_read_waits(self):
        self.assertEqual(run_checks(FakeForge(ForgeError("offline"), pr()))[0], 0)

    def test_the_ci_system_re_running_it_is_waited_on(self):
        red = pr(checks=(Check("Tests", True, "failure"),))
        answers = iter([(True, "billing: re-running elsewhere")] * 2)
        code, said = run_checks(FakeForge(red, red, pr()), hold=lambda head: next(answers, None))
        self.assertEqual(code, 0)
        self.assertIn("CI SYSTEM: billing: re-running elsewhere", said)


class FlowTests(unittest.TestCase):
    """A flow built from the merge blocks passes the factory's own checks, and the gate rule holds for them."""

    def errors(self, steps):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / ".factory" / "processes").mkdir(parents=True)
            (repo / ".factory.toml").write_text('[ci]\ngate = "CI OK"\n[merge]\nwatch_deploy = "make deploy-status"\n')
            (repo / ".factory" / "processes" / "p.json").write_text(json.dumps(
                {"name": "P", "description": "d", "runs_in": ["engine"], "triggers": [{"manual": True, "on": "project"}],
                 "steps": steps}))
            return sdlc.check(config.load(repo)).errors

    GATE = {"id": "approve-merge", "block": "factory:approve", "binds": "head"}

    def test_the_gate_the_merge_and_the_watch_are_steps_a_flow_orders_and_settles_itself(self):
        errors = self.errors([
            self.GATE,
            {"id": "gate", "block": "factory:merge-gate", "inputs": {"wait_minutes": "20"},
             "transient_retries": 3, "on_fail": {"back_to": "approve-merge", "retries": 1}},
            {"id": "merge", "block": "factory:merge", "env": "production", "requires": {"approve-merge": "approved"}},
            {"id": "watch", "block": "factory:watch-deploy", "on_fail": "continue"}])
        self.assertEqual(errors, [])

    def test_the_merge_step_must_require_the_decision(self):
        text = "\n".join(self.errors([self.GATE, {"id": "merge", "block": "factory:merge", "env": "production"}]))
        self.assertIn("step `merge`: it touches deploy after the decision at `approve-merge` but requires none", text)

    def test_the_all_in_one_block_is_still_there(self):
        self.assertEqual(self.errors([self.GATE, {"id": "land", "block": "factory:land-pr", "env": "production",
                                                  "requires": {"approve-merge": "approved"}}]), [])


class ReviewFindingsTests(unittest.TestCase):
    """What an independent review of the port found: each is pinned so it cannot come back."""

    def test_a_forks_branch_is_never_deleted_by_name(self):
        forge = FakeForge(pr(cross_repo=True, branch="release-1"))
        code, g = land.await_merge(forge, 7, POLICY, Clock(), 0, lambda s: None)
        self.assertTrue(g.fork)
        land.merge_now(forge, g, "merge", lambda s: None)
        self.assertNotIn(("delete", "release-1"), forge.calls)
        own = FakeForge(pr())
        land.merge_now(own, land.await_merge(own, 7, POLICY, Clock(), 0, lambda s: None)[1], "merge", lambda s: None)
        self.assertIn(("delete", "topic"), own.calls)

    def test_a_conflict_beside_a_cancelled_job_is_the_authors_not_the_worlds(self):
        both = pr(mergeable="CONFLICTING", checks=(Check("Lint", True, "cancelled"), Check("CI OK", True, "failure")))
        self.assertFalse(d.decide(snap(mergeable="CONFLICTING", checks=both.checks), POLICY, NOW).world)
        code, _ = run_land(FakeForge(both))
        self.assertEqual(code, 1)  # "resolve the conflict", not "run it again"

    def test_a_code_pr_with_no_check_yet_waits_even_when_no_gate_is_named(self):
        bare = replace(POLICY, gate_check="")
        self.assertEqual(verdict(policy=bare, checks=()).verdict, Verdict.WAIT)

    def test_the_review_block_ends_at_the_next_heading(self):
        check = settings.heading_review("## Review gate")
        self.assertEqual(check("## Review gate\n\n## Summary\nfoo", "a")[0], False)  # empty, then another section
        self.assertEqual(check("## Review gate\nfine\n## Summary\nfoo", "a"), (True, ""))
        self.assertEqual(check("Review gate\nfine", "a")[0], False)  # the heading as written

    def test_an_author_the_project_exempts_needs_no_review_block(self):
        bot = replace(POLICY, review_exempt=("dependabot[bot]",))
        self.assertEqual(verdict(policy=bot, author="dependabot[bot]", body="").verdict, Verdict.MERGE)
        self.assertEqual(verdict(policy=bot, author="dev", body="").verdict, Verdict.FIX)

    def test_a_merge_the_forge_was_slow_to_confirm_is_not_a_failure_when_it_landed(self):
        landed = pr(state="MERGED", merge_commit=SHA)
        forge = FakeForge(pr(), merge_error="took longer than 20 s")
        _, g = land.await_merge(forge, 7, POLICY, Clock(), 0, lambda s: None)
        forge.states = [landed]
        self.assertEqual(land.merge_now(forge, g, "merge", lambda s: None), (0, SHA))

    def test_a_forge_that_cannot_note_or_re_run_ends_in_an_exit_not_a_traceback(self):
        forge = FakeForge(pr(), files=("infra/a.yml",))
        forge.noted = lambda number, marker: (_ for _ in ()).throw(ForgeError("down"))
        self.assertEqual(run_land(forge)[0], 0)  # the note is a courtesy
        cancelled = pr(checks=(Check("Lint", True, "cancelled"), Check("CI OK", True, "failure")))
        broken = FakeForge(cancelled)
        broken.rerun_world_failures = lambda head: (_ for _ in ()).throw(ForgeError("down"))
        self.assertEqual(run_land(broken)[0], TEMPFAIL)

    def test_a_deploy_command_that_hangs_is_not_yet_not_a_traceback(self):
        with mock.patch.object(land.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 300)):
            said = []
            self.assertEqual(land.watch("hang", SHA, Clock(), 30, said.append), 1)
        self.assertIn("not live after", said[-1])

    def test_a_review_command_that_hangs_fails_the_review(self):
        check = settings.command_review("sleep 5", Path("."))
        with mock.patch.object(settings.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 60)):
            self.assertEqual(check("body", "a")[0], False)

    def test_the_binding_gives_a_merge_longer_than_a_read(self):
        seen = {}

        def runner(argv, **kw):
            seen[tuple(argv[:4])] = kw["timeout"]
            return subprocess.CompletedProcess(argv, 0, json.dumps({"sha": SHA}), "")
        forge = github.GitHubForge(Path("."), runner, d.Policy(gate_check="CI OK"))
        forge.merge(7, HEAD, "merge")
        self.assertEqual(seen[("gh", "api", "-X", "PUT")], github.WRITE)
        self.assertGreater(github.WRITE, github.READ)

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

    def test_the_cli_waits_while_the_ci_system_re_runs_a_red_head(self):
        red = pr(checks=(Check("Tests", True, "failure"), Check("CI OK", True, "failure")))
        forge = FakeForge(red, red, pr())
        answers = iter([(True, "re-running elsewhere"), (True, "re-running elsewhere"), None])
        code, said = run_land(forge, hold=lambda head: next(answers, None))
        self.assertEqual(code, 0)  # the third look is green
        self.assertEqual(said.count("CI SYSTEM: re-running elsewhere"), 1)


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


class WatchTests(unittest.TestCase):
    def watch(self, command, seconds=600):
        said = []
        return land.watch(command, SHA, Clock(), seconds, said.append), said

    def test_exit_0_is_live_1_is_failed_and_the_sha_is_given(self):
        self.assertEqual(self.watch('test "$MERGE_SHA" = ' + SHA + " && echo up")[0], 0)
        code, said = self.watch("echo broke; exit 1")
        self.assertEqual((code, said), (1, ["DEPLOY: broke"]))

    def test_the_factory_claims_nothing_the_command_did_not_say(self):
        code, said = self.watch("echo 'DEPLOY: nothing to watch here'")
        self.assertEqual((code, said), (0, ["DEPLOY: nothing to watch here"]))  # not "live"
        self.assertEqual(self.watch("true")[1], ["DEPLOY: live"])  # a command that says nothing: exit 0 is all there is

    def test_any_other_code_means_not_yet_until_the_deadline(self):
        code, said = self.watch("exit 2", seconds=70)
        self.assertEqual(code, 1)
        self.assertIn("not live after", said[-1])


class SettingsTests(unittest.TestCase):
    def test_a_projects_merge_section_becomes_the_policy(self):
        text = ('[ci]\ngate = "CI OK"\nplumbing = ["CI retry"]\n[merge]\nreview_block = "## Review gate"\n'
                'docs_only = ["docs/**"]\nrisky = ["infra/**"]\nlight_check = "Settings only"\n')
        pol = settings.policy(config.parse(Path("."), text, Path("x"), "p"))
        self.assertEqual((pol.gate_check, pol.light_check, pol.hold_label), ("CI OK", "Settings only", "hold"))
        self.assertTrue(pol.is_docs_only(["docs/a.md"]) and not pol.gating("CI retry") and pol.gating("Tests"))
        self.assertEqual(pol.review("## Review gate\nfine", "a"), (True, ""))

    def test_nothing_set_asks_for_nothing_beyond_the_hold(self):
        pol = settings.policy(config.parse(Path("."), "[merge]\n", Path("x"), "p"))
        self.assertIsNone(pol.review)
        self.assertEqual(verdict(policy=pol, body="").verdict, Verdict.MERGE)

    def test_a_review_command_judges_the_body(self):
        text = '[merge]\nreview_check = "grep -q APPROVED && echo ok || (echo needs APPROVED; exit 1)"\n'
        pol = settings.policy(config.parse(Path("."), text, Path("x"), "p"))
        self.assertEqual(pol.review("APPROVED", "a")[0], True)
        self.assertEqual(pol.review("nope", "a"), (False, "needs APPROVED"))

    def test_the_section_is_checked(self):
        for text, needle in (('[merge]\nmethod = "fast"\n', "merge.method"), ("[merge]\nrisky = [1]\n", "merge.risky"),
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
        for what, (runs, said) in self.cases().items():
            with self.subTest(what):
                self.assertEqual(self.readers(runs), (said, said == "failed", said))

    def test_a_red_base_names_the_failed_run(self):
        runs = self.cases()["passed as the candidate, failed on main (f396ecf)"][0]
        with mock.patch.object(gh, "api", lambda root, *a, **k: [{"sha": "c1"}] if "/commits?sha=" in a[-1]
                               else {"check_runs": runs}):
            self.assertEqual(github.GitHubForge(Path("."), policy=self.POL).base_ci("main"), BaseCi(True, "https://ci/3"))


RAW_PR = {"number": 7, "title": "t", "url": "u", "state": "OPEN", "isDraft": False, "isCrossRepository": False,
          "mergeable": "MERGEABLE", "headRefName": "topic", "headRefOid": HEAD, "baseRefName": "main", "body": "b",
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
        self.assertEqual((pr_.head, pr_.base, pr_.author, pr_.labels, pr_.mergeable), (HEAD, "main", "dev", ("hold",), "MERGEABLE"))
        self.assertEqual([(c.name, c.completed, c.conclusion) for c in pr_.checks], [("Tests", True, "success"), ("CI OK", False, "")])
        self.assertEqual(pr_.updated, 2_000_000_000.0)

    def test_a_forge_that_says_no_is_a_forge_error(self):
        forge, _ = self.forge({})
        with self.assertRaises(ForgeError):
            forge.pull_request(7)

    def test_files_and_the_compare_come_from_the_api(self):
        forge, _ = self.forge({("gh", "api", "-X", "GET", "--paginate", "--slurp"): (0, [[{"filename": "a"}], [{"filename": "b"}]]),
                               ("gh", "api", "-X", "GET", "repos/{owner}/{repo}/compare"): (0, {"ahead_by": 2, "files": [{"filename": "c"}]})})
        self.assertEqual(forge.files(7), ("a", "b"))
        self.assertEqual(forge.compare(HEAD, "main"), Compare(2, ("c",)))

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

    def test_a_merge_is_pinned_to_the_head_and_the_branch_deleted(self):
        forge, runner = self.forge({("gh", "api", "-X", "PUT"): (0, {"sha": SHA}), ("gh", "api", "-X", "DELETE"): (0, ""),
                                    ("git", "branch", "-d"): (0, "")})
        self.assertEqual(forge.merge(7, HEAD, "squash"), SHA)
        put = next(c for c in runner.calls if "PUT" in c)
        self.assertIn("merge_method=squash", put)
        self.assertIn(f"sha={HEAD}", put)
        self.assertEqual(forge.delete_branch("topic"), "branch deleted")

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

    def test_a_commits_checks_and_the_labelled_pull_requests_are_read(self):
        forge, _ = self.forge({
            ("gh", "api", "-X", "GET", "repos/{owner}/{repo}/commits/c1/check-runs"): (0, {"check_runs": [
                {"name": "CI OK", "status": "completed", "conclusion": "success"}, {"name": "Tests", "status": "queued"}]}),
            ("gh", "pr", "list", "--label"): (0, [{"number": 9}, {"number": 4}])})
        self.assertEqual(forge.commit_checks("c1"), (Check("CI OK", True, "success"), Check("Tests", False, "")))
        self.assertEqual(forge.labelled("landing"), (4, 9))


if __name__ == "__main__":
    unittest.main()
