"""The Solo Desk (engine/desk): every state as a word and a shape, agent text escaped, the safety checks on every
request, a run's log by its run only, `gh` failures that never fail a page, and the pages against a real local
Temporal server."""

from __future__ import annotations

import asyncio
import contextlib
import http.client
import http.server
import io
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import urlencode

from temporalio.client import Client
from temporalio.service import RPCError

from factory_runtime.support.core import model
from factory_runtime.support.core.operations import Operation
from factory_runtime.support.core.signals import stamp
from factory_runtime.temporal import data_converter
from factory_runtime.testing import local_env
from engine import attributes
from engine import ops, production, registry, schedules, settings as settings_mod, tokens
from engine.desk import inbox_pages, overview, pages, repos
from engine import cli
from engine.desk import server as desk_server
from engine.desk.server import Desk, EngineDown, make_server
from engine.readings import READERS, Kept, Reader, Readings, every
from engine.factory import enginedeploy, install, runlog
from engine.settings import NAMESPACE, EngineSettings
from engine.support import service
from engine.worker import make_worker
from tests import IN_A_RUN, STATE, test_support as support_tests
from tests.repo_fixture import PROJECT, QA_SCHEDULE, git, make_repo

SCRIPT = "<script>alert(1)</script>"
SID = QA_SCHEDULE
NOW = datetime(2026, 11, 18, 9, 0, tzinfo=timezone.utc)


def flow_run(result: str | None = "ok", task: str = "T-1", **kw: object) -> runlog.Run:
    fields: dict[str, object] = dict(id=f"qa-{uuid.uuid4().hex[:6]}", project="demo", root="/r/demo", process="qa",
                                     target="task", subject=task, who="desk", session="", executor="engine", billing="plan",
                                     started=NOW.isoformat(), ended=None if result is None else NOW.isoformat(),
                                     result=result)
    fields.update(kw)
    return runlog.Run(**fields)  # type: ignore[arg-type]


def schedule(paused: bool, note: str = "", process: str = "qa") -> ops.FlowSchedule:
    sid = f"schedule/demo/flow-{process}-0"
    return ops.FlowSchedule("demo", process, 0, ops.ScheduleView(sid, "demo", f"flow-{process}-0", paused, note,
                                                                  NOW + timedelta(hours=1)))


def snapshot(flows: tuple[ops.FlowSchedule, ...] = (), settings: EngineSettings | None = None) -> ops.EngineSnapshot:
    settings = settings or EngineSettings(time_zone="UTC")
    repo = ops.RepoView("/r/demo", "/r/demo", "demo", flows=flows)
    build = ops.BuildView("b1", "f00d", True, ops.BuildStatus("b1", True, True))
    return ops.EngineSnapshot(settings, (repo,), tuple(f.schedule for f in flows), (build,), "b1")


class RenderTest(unittest.TestCase):
    settings = EngineSettings(time_zone="UTC")

    def test_every_run_state_shows_a_word_and_a_shape(self):
        cases = [(flow_run("ok"), "done", "Done"), (flow_run("failed"), "failed", "Failed"),
                 (flow_run("interrupted"), "interrupted", "Interrupted"), (flow_run("stopped"), "stopped", "Stopped"),
                 (flow_run("budget"), "stopped", "Cost cap reached"),
                 (flow_run(None), "paused", "Waiting")]  # open, no step open: a person's answer
        for view, key, word in cases:
            html = pages.flow_runs_html([view], self.settings)
            self.assertIn(f'data-state="{key}"', html, word)
            self.assertIn("<svg", html, word)
            self.assertIn(f"<span>{word}</span>", html)

    def test_the_inbox_lists_what_waits_and_what_was_answered_here(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = EngineSettings(time_zone="UTC", state=Path(tmp))
            ops.log_action(settings, "desk", "flow-answer", "owner/demo/qa/qa-1.approve", None, "approved")
            ops.log_action(settings, "cli", "pause", "schedule/owner/demo/flow-qa-0", False, True)  # not an answer
            [answer] = ops.answered(settings)
            self.assertEqual((answer["project"], answer["process"], answer["run"], answer["step"], answer["outcome"],
                              answer["who"]), ("owner/demo", "qa", "qa-1", "approve", "approved", "desk"))
            item = {"run": "qa-2", "project": "owner/demo", "process": "qa", "name": "QA", "target": "task", "subject": "T-2",
                    "step": "approve", "step_name": "Approve", "outcomes": ["approved", "rejected"],
                    "since": NOW.isoformat(), "executor": "engine"}
            page = inbox_pages.inbox_page(settings, [item], ops.answered(settings), "tok", open_="qa-2.approve")
        self.assertIn("<title>Inbox · Solo Desk</title>", page)
        self.assertRegex(page, r'<a href="/inbox" aria-current="page">(?:(?!</a>).)*<span>Inbox</span>')
        self.assertIn("1 decision waits for you", page)
        self.assertIn('action="/act/answer"', page)  # answered with one click
        self.assertIn("/run?project=owner%2Fdemo&amp;process=qa&amp;id=qa-1", page)  # what was answered, and its run
        empty = inbox_pages.inbox_page(self.settings, [], [])
        self.assertIn("Nothing waits for you.", empty)
        self.assertIn("Nothing answered here so far.", empty)  # every answer by default: no window counted for the person
        self.assertIn('<a href="/inbox?days=30">30 days</a>', empty)  # the window is the person's to pick
        picked = inbox_pages.inbox_page(self.settings, [], [], answered_days=30)
        self.assertIn("Nothing answered here in the last 30 days.", picked)
        self.assertIn('<a href="/inbox">All</a>', picked)
        self.assertIn('<a href="/inbox?days=30" aria-current="true">30 days</a>', picked)

    def test_an_answer_from_long_ago_is_listed_until_the_person_picks_a_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = EngineSettings(time_zone="UTC", state=Path(tmp))
            ops.log_action(settings, "desk", "flow-answer", "owner/demo/qa/qa-1.approve", None, "approved")
            log = settings.state / "actions.jsonl"
            log.write_text(log.read_text().replace(f'"{datetime.now(timezone.utc).year}-', '"2001-', 1))
            self.assertEqual([a["run"] for a in ops.answered(settings)], ["qa-1"])
            self.assertEqual(ops.answered(settings, days=365), [])

    def test_a_refused_change_goes_back_to_the_page_it_came_from(self):
        came = desk_server.came_from
        self.assertEqual(came("http://localhost:8245/flow?project=a%2Fb&process=qa", "http", "localhost:8245"),
                         "/flow?project=a%2Fb&process=qa")
        self.assertEqual(came("http://evil.test/flow", "http", "localhost:8245"), "/")  # another site
        self.assertEqual(came("http://localhost:9999/flow", "http", "localhost:8245"), "/")  # another port
        self.assertEqual(came("http://localhost:8245/act/pause", "http", "localhost:8245"), "/")  # never a change
        self.assertEqual(came(None, "http", "localhost:8245"), "/")
        page = pages.error_page(self.settings, "Not done", "refused", "/ci?x=1")
        self.assertIn('<a href="/ci?x=1">Back</a>', page)

    def test_engine_health_is_a_word_and_a_shape(self):
        snap = snapshot()
        cases = [
            (pages.Live(None, "connection refused", reachable=False), "stopped", "Engine stopped"),
            (pages.Live(None, "boom"), "degraded", "Engine degraded"),
            (pages.Live(snap), "degraded", "Engine degraded"),  # no worker polling
            (pages.Live(snap, pollers={"b1": NOW}), "running", "Engine running"),
        ]
        for live, key, word in cases:
            self.assertEqual(pages.health(live)[:2], (key, word))
            html = overview.page(self.settings, overview.Reads(live))
            self.assertIn(f'data-state="{key}"><svg', html)
            self.assertIn(f"<span>{word}</span>", html)

    def test_schedule_and_spend_states_are_words_and_shapes(self):
        self.assertIn('data-state="active"', pages.schedule_words([schedule(paused=False)], self.settings, ""))
        paused = pages.schedule_words([schedule(paused=True, note="by hand")], self.settings, "")
        self.assertIn('data-state="paused"', paused)
        self.assertIn("by hand", paused)

    def test_agent_written_text_renders_escaped(self):
        live = pages.Live(snapshot((schedule(True, note=SCRIPT),)), pollers={"b1": NOW})
        runs = [flow_run("failed", task=SCRIPT), flow_run(None, task=SCRIPT, event=SCRIPT)]
        gh = repos.RepoGitHub(repos.Reading(repos.CI("failing", "abc", "https://x/1", (SCRIPT,)), 1.0),
                              repos.Reading((repos.PR(7, SCRIPT, "https://x/7", "factory/qa/x", False, "2026-11-18T08:00:00Z"),), 1.0))
        reads = overview.Reads(live, github={"/r/demo": gh}, runs=runs, now=NOW.timestamp())
        for html in (overview.page(self.settings, reads, "f"),
                     pages.projects(self.settings, live, {"/r/demo": gh}, {}),
                     pages.runs_page(self.settings, runs),
                     pages.text_page(self.settings, "Log", "/", SCRIPT)):
            self.assertNotIn("<script>", html)  # no inline script; desk.js is the one, from the desk
            self.assertLessEqual(html.count("<script"), 1)
            self.assertIn("&lt;script&gt;", html)

    def test_change_pages_escape_what_they_show_and_need_no_script(self):
        deploy = ops.DeployRun("20261118T090000Z", SCRIPT, "failed", 2, {"source": SCRIPT, "branch": SCRIPT})
        plan = ops.DeployPlan(SCRIPT, "a" * 40, SCRIPT, "b1", "c" * 40, None)
        live = pages.Live(snapshot((schedule(True, note=SCRIPT),)), pollers={"b1": NOW})
        for html in (pages.deploy_page(self.settings, deploy), pages.confirm_deploy(self.settings, plan, "f"),
                     pages.engine_page(self.settings, live, plan, [deploy], "f"),
                     pages.confirm_remove_repo(self.settings, live, SCRIPT, "f"),
                     pages.error_page(self.settings, "Not done", SCRIPT),
                     overview.needs_html(overview.problems(overview.Reads(live), self.settings, "f"))):
            self.assertNotIn("<script>", html)  # no inline script; desk.js is the one, from the desk
            self.assertLessEqual(html.count("<script"), 1)
            self.assertIn("&lt;script&gt;", html)
        self.assertIn('data-state="failed"><svg', pages.deploy_page(self.settings, deploy))
        self.assertIn("<span>Failed (exit 2)</span>", pages.deploy_page(self.settings, deploy))

    def test_deploys_show_what_needs_you_then_a_glance_and_fold_the_rest(self):
        """The newest deploy, failed, always shows; a deploy still running too; then a glance of the rest, newest
        first, and every other one under "N more"."""
        def deploy(n: int, state: str = "done") -> ops.DeployRun:
            return ops.DeployRun(f"202611{n:02}T090000Z", "", state, 2 if state == "failed" else 0, {})
        deploys = [deploy(20, "failed"), *(deploy(n) for n in range(19, 9, -1))]
        plan = ops.DeployPlan("~/src", "a" * 40, "main", "b1", "a" * 40, None)
        html = pages.source_section(plan, deploys, "f", glance=3)
        shown, rest = html.split("<details", 1)
        self.assertEqual(re.findall(r"id=(2026\d+)T", shown), ["20261120", "20261119", "20261118", "20261117"])
        self.assertIn("7 more deploys", rest)
        self.assertEqual(len(re.findall(r"id=2026\d+T", rest)), 7)
        older_failure = [deploy(20), deploy(19, "failed"), *(deploy(n) for n in range(18, 9, -1))]
        self.assertNotIn("20261119", pages.source_section(plan, older_failure, "f", glance=1).split("<details")[0])

    def test_a_gh_failure_reads_unknown_with_the_reason_and_the_last_value(self):
        never = pages.ci_mark(repos.Reading(error="gh failed: no network"))
        self.assertIn('data-state="unknown"', never)
        self.assertIn("gh failed: no network", never)
        failed = repos.Reading(repos.CI("passing"), time.time() - 1500, "gh took longer than 15 s")
        self.assertNotIn("15 s", pages.ci_mark(failed))  # in a table: the shape and word; the section says why once
        stale = pages.ci_mark(failed, quiet=False)
        self.assertIn("Passing", stale)  # the last good value, still shown
        self.assertIn("Not current", stale)
        self.assertIn("read 25 min ago; the last try failed: gh took longer than 15 s", stale)
        self.assertIn('data-state="unknown"', pages.prs_html(repos.Reading(error="gh failed")))

    def test_what_started_a_run_and_the_schedule_in_words(self):
        self.assertIn("engine · pr.merged", pages.flow_runs_html([flow_run(event="pr.merged")], self.settings))
        self.assertEqual(pages.cron_words("0 6 * * 1"), "Mondays 06:00")
        self.assertEqual(pages.cron_words("30 2 * * *"), "Daily 02:30")
        self.assertEqual(pages.cron_words("*/5 * * * *"), "*/5 * * * *")
        self.assertIn("Mon 16 Nov 06:00", pages.when(datetime(2026, 11, 16, 4, 0, tzinfo=timezone.utc),
                                                    EngineSettings(time_zone="Asia/Jerusalem")))


class KeptTest(unittest.TestCase):
    """A page waits only for a read it has never made; after that it gets the last answer at once."""

    def test_only_the_first_read_waits_and_a_stale_one_is_refreshed_behind_the_page(self):
        kept: Kept[int] = Kept(Reader("t", "a test", fresh=0, bound=60))  # every read is due again at once
        calls, gate = [], threading.Event()

        def fetch() -> int:
            calls.append(1)
            if len(calls) > 1:
                gate.wait(5)  # a slow refresh
            return len(calls)

        self.assertEqual(kept.get("k", fetch).value, 1)  # the first read is waited for
        started = time.time()
        self.assertEqual(kept.get("k", fetch).value, 1)  # the last answer, at once, while the refresh runs
        self.assertEqual(kept.get("k", fetch).value, 1)  # one refresh at a time
        self.assertLess(time.time() - started, 1)
        gate.set()
        for _ in range(100):
            if kept.peek("k").value == 2:
                break
            time.sleep(0.02)
        self.assertEqual((kept.peek("k").value, len(calls)), (2, 2))

    def test_a_failed_refresh_keeps_the_last_answer_with_why(self):
        kept: Kept[str] = Kept(Reader("t", "a test", fresh=0, bound=60), background=False)
        self.assertEqual(kept.get("k", lambda: "good").value, "good")

        def broken() -> str:
            raise RuntimeError("offline")

        got = kept.get("k", broken)
        self.assertEqual((got.value, got.error), ("good", "offline"))
        self.assertIsNotNone(got.read_at)


class GitHubReadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_ci_counts_each_workflow_of_the_latest_commit_once(self):
        rows = [{"headSha": "b", "workflowName": "CI", "status": "completed", "conclusion": "success", "url": "u1"},
                {"headSha": "b", "workflowName": "Lint", "status": "in_progress", "conclusion": "", "url": "u2"},
                {"headSha": "a", "workflowName": "CI", "status": "completed", "conclusion": "failure", "url": "u3"}]
        self.assertEqual(repos.ci_from_runs(rows).state, "running")
        rows[1]["conclusion"], rows[1]["status"] = "failure", "completed"
        ci = repos.ci_from_runs(rows)
        self.assertEqual((ci.state, ci.failing, ci.url), ("failing", ("Lint",), "u2"))
        self.assertEqual(repos.ci_from_runs([]).state, "none")

    def test_ci_reads_every_run_of_the_latest_commit_however_many_workflows_it_has(self):
        head = [{"headSha": "b", "workflowName": f"W{n}", "status": "completed", "conclusion": "success", "url": "u"}
                for n in range(30)]
        head[-1]["conclusion"] = "failure"  # the 30th workflow of the newest commit failed
        rows = [*head, *({"headSha": "a", "workflowName": "CI", "status": "completed", "conclusion": "success",
                          "url": "o"} for _ in range(500))]
        asked = []

        def run_gh(root, *args):
            limit = int(args[args.index("--limit") + 1])
            asked.append(limit)
            return rows[:limit]
        with mock.patch.object(repos, "run_gh", run_gh), mock.patch.object(repos, "default_branch", return_value="main"):
            ci = repos.read_ci(self.root)
        self.assertEqual((ci.state, ci.failing), ("failing", ("W29",)))
        self.assertLess(max(asked), len(rows))  # no further than the commit before it

    def test_a_failed_read_keeps_the_last_value_and_is_cached(self):
        readers = {k: Reader(k, "GitHub", fresh=60, bound=540) for k in ("github.ci", "github.prs")}
        readings = Readings(background=False, readers=readers)
        gh = repos.GitHub(readings)
        with mock.patch.object(repos, "run_gh", return_value=[]), \
             mock.patch.object(repos, "default_branch", return_value="main"):
            first = gh.repo(self.root)
        for kind in readers:
            readings.of(kind).expire(wait=False)  # old: the next look reads again
        self.assertEqual((first.ci.value, first.prs.value, first.ci.error), (repos.CI("none"), (), ""))
        with mock.patch.object(repos, "run_gh", side_effect=repos.GhError("gh failed: offline")) as gh_call, \
             mock.patch.object(repos, "default_branch", return_value="main"):
            second = gh.repo(self.root)
            third = gh.repo(self.root)
        self.assertEqual((second.ci.value, second.ci.error), (repos.CI("none"), "gh failed: offline"))
        self.assertIsNotNone(second.ci.read_at)
        self.assertEqual(third, second)
        self.assertEqual(gh_call.call_count, 2)  # one try per read; the failure is not retried at once

    def test_gh_has_a_timeout_and_a_missing_gh_is_a_reason(self):
        from engine.factory import gh, runner
        with mock.patch.object(gh.subprocess, "run", side_effect=FileNotFoundError) as call:
            with self.assertRaisesRegex(repos.GhError, "not installed"):
                repos.run_gh(self.root, "pr", "list")
        self.assertEqual(call.call_args.kwargs["timeout"], runner.liveness_bound())  # the one liveness bound

    def test_pages_loading_at_once_run_gh_once(self):
        gh, calls = repos.GitHub(), []

        def slow(root: Path) -> repos.CI:
            calls.append(root)
            time.sleep(0.2)
            return repos.CI("passing")

        threads = [threading.Thread(target=gh._get, args=(self.root, "ci", slow)) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(calls), 1)

    def test_the_pins_read_are_of_the_repository_the_factorys_manifest_names(self):
        """What a repo pins the factory by is the factory's own repository, as its plugin.json says: no name in code."""
        from engine.factory import org

        def git(*args: str) -> None:
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=self.root, check=True,
                           capture_output=True)
        git("init", "-q", "-b", "main")
        (self.root / "requirements.txt").write_text("x @ git+https://github.com/o/plant@1234567abc\n"
                                                    "y @ git+https://github.com/o/solo@7654321abc\n")
        git("add", "-A")
        git("commit", "-qm", "pins")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertEqual(org.factory_repository().rsplit("/", 1)[-1], "solo")
        with mock.patch.object(repos, "default_branch", return_value="main"):
            self.assertEqual(repos.factory_pins(self.root), ("7654321abc",))
            with mock.patch.object(org, "factory_repository", return_value="https://github.com/o/plant"):
                self.assertEqual(repos.factory_pins(self.root), ("1234567abc",))

    def test_only_factory_branches_are_factory_prs(self):
        rows = [{"number": 1, "title": "t", "url": "u", "headRefName": "factory/upgrade-1", "isDraft": False,
                 "createdAt": "2026-11-18T08:00:00Z"},
                {"number": 2, "title": "t", "url": "u", "headRefName": "feature/x", "isDraft": False,
                 "createdAt": "2026-11-18T08:00:00Z"}]
        with mock.patch.object(repos, "run_gh", return_value=rows):
            self.assertEqual([p.number for p in repos.read_prs(self.root)], [1])


def support_case(id: int, **kw: Any) -> model.Case:
    at = "2026-11-18T13:31:00+00:00"
    return model.Case(**{"id": id, "project": "owner/demo", "key": f"k{id}", "kind": "run", "summary": f"Cause {id}",
                         "opened": at, "updated": at, **kw})


def support_line(case: model.Case, **kw: Any) -> service.Line:
    return service.Line(**{"case": case, "tried": "nothing yet", "asking": "", "busy": False, "spend": True,
                           "task_title": "", **kw})


class CasesTest(unittest.TestCase):
    """The Inbox's open support cases, rendered from what service.board says."""
    settings = EngineSettings(time_zone="UTC")

    def page(self, *boards: service.Board, form: str = "tok", **chosen: str) -> str:
        return inbox_pages.inbox_page(self.settings, [], [], form, chosen=chosen, support=boards)

    def board(self, *lines: service.Line, project: str = "owner/demo", **kw: Any) -> service.Board:
        return service.Board(**{"project": project, "enabled": True, "problems": (), "lines": lines, **kw})

    def test_each_state_is_said_in_words_with_its_times_worked_out(self):
        since = "2026-11-18T13:31:00+00:00"
        waiting = {"state": model.WAITING, "since": since}
        for case, line, said in (
                ({"state": model.HANDLING}, {}, "being handled"), ({}, {}, "next in line"),
                ({}, {"busy": True}, "waits: an open run is on it"), ({}, {"spend": False}, "waits: the spend switch is off"),
                # a question whose run ended with no answer; a 30-minute check begun at 13:31: 14:01
                ({**waiting, "waiting_on": model.PERSON}, {}, "its question ended with no answer; asked again"),
                # answered, or escalated, and its run not yet at the next step: it is not a question left unanswered
                ({**waiting, "waiting_on": model.PERSON}, {"running": True}, "being handled"),
                ({**waiting, "waiting_on": model.VERIFY, "until": stamp(datetime.fromisoformat(since) + timedelta(minutes=30))},
                 {}, "checking it holds until Wed 18 Nov 14:01")):
            with self.subTest(said):
                page = self.page(self.board(support_line(support_case(1, **case), **line)))
                cell = re.search(r'<td data-label="State">(.*?)</td>', page)
                self.assertEqual(re.sub("<[^>]+>", "", cell[1]), said)

    def test_a_case_names_its_cause_what_was_tried_and_how_often_with_a_label_for_the_phone(self):
        run = support_case(1, data={"run": "qa-9", "flow": "qa"}, count=3)
        ci = support_case(2, kind="ci", data={"url": "https://example.com/r/5"})
        odd = support_case(3, kind="pr", summary=SCRIPT, data={"url": "javascript:alert(1)"})
        page = self.page(self.board(support_line(run, tried="automatic action"), support_line(ci), support_line(odd)))
        self.assertIn('<a href="/run?project=owner%2Fdemo&amp;process=qa&amp;id=qa-9">Cause 1</a>', page)
        self.assertIn('<a href="https://example.com/r/5">Cause 2 ↗</a>', page)
        self.assertNotIn(SCRIPT, page)
        self.assertNotIn("javascript:alert", page)
        seen = [re.sub("<[^>]+>", "", x) for x in re.findall(r'<td data-label="Seen">(.*?)</td>', page)]
        self.assertEqual(seen[:2], ["3 times, since Wed 18 Nov 13:31", "1 time, since Wed 18 Nov 13:31"])
        for label in ("Cause", "Tried", "State", "Seen"):
            self.assertEqual(page.count(f'<td data-label="{label}">'), 3, label)
        self.assertIn('<td data-label="Tried">automatic action</td>', page)
        self.assertEqual(page.count('<td data-label="Cause"><div class="summary">'), 3)  # a long branch name wraps

    def test_the_question_and_the_task_are_links(self):
        asks = support_case(1, state=model.WAITING, waiting_on=model.PERSON, run="support-1", since=NOW.isoformat())
        fix = support_case(2, state=model.WAITING, waiting_on=model.FIX, task="12", since=NOW.isoformat())
        page = self.page(self.board(support_line(asks, asking="ask"), support_line(fix, task_title="Mend <it>")))
        self.assertIn('<a href="/decide?run=support-1&amp;step=ask">waits for you</a>', page)
        self.assertIn('waits for the fix, task 12: <a href="/backlog?project=owner%2Fdemo&amp;task=12">Mend &lt;it&gt;</a>',
                      page)

    def test_what_support_may_do_is_listed_by_project_and_the_filter_narrows_both(self):
        mends = tuple((Operation(i, f"does {i}", ("run", "ci", "pr", "feed")), mode) for i, mode in
                      (("a", "auto"), ("b", "ask"), ("c", "off")))
        mine = self.board(support_line(support_case(1)), operations=mends)
        other = self.board(support_line(support_case(2, project="owner/other")), project="owner/other")
        page = self.page(mine, other)
        self.assertIn("What support may do", page)
        for id, how in (("a", "automatic"), ("b", "asks you first"), ("c", "off")):
            self.assertIn(f'<td data-label="Operation">Does {id}</td>'
                          f'<td data-label="For">runs, CI, pull requests, feed</td>'
                          f'<td data-label="How">{how}</td>', page)
        self.assertIn("Cause 2", page)
        narrowed = self.page(mine, other, project="owner/other")
        self.assertNotIn("Cause 1", narrowed)
        self.assertNotIn("Does a", narrowed)
        self.assertIn("Cause 2", narrowed)

    def test_what_keeps_support_from_working_is_said_and_no_support_says_nothing(self):
        page = self.page(self.board(problems=("no operation 'dance'",)))
        self.assertIn("Support is not working for demo: no operation &#x27;dance&#x27;", page)
        self.assertIn("No open support cases.", page)
        for boards in ((), (self.board(enabled=False),)):
            self.assertNotIn("upport", re.sub("<style.*?</style>", "", self.page(*boards)))

    def test_cases_that_could_not_be_read_are_not_known_not_none(self):
        page = self.page(self.board(lines=None, problems=("its case log could not be read: locked",)))
        self.assertEqual(page.count("could not be read: locked"), 1)  # said once, with why
        self.assertNotIn("are not known", page)
        self.assertNotIn("No open support cases.", page)
        self.assertIn("No open support cases could be read.", page)
        self.assertIn("not known", self.page(self.board(lines=None, enabled=False)))

    def test_with_support_off_its_open_cases_say_they_stay_as_they_are(self):
        line = support_line(support_case(1, state=model.HANDLING), on=False)
        page = self.page(self.board(line, enabled=False))
        self.assertIn("Support is off for demo: its open cases stay as they are until you close them or turn support on.",
                      page)
        cell = re.search(r'<td data-label="State">(.*?)</td>', page)
        self.assertEqual(cell[1], service.OFF_WORDS)
        self.assertNotIn("being handled", page)
        self.assertNotIn("Support is off", self.page(self.board(support_line(support_case(1)))))

    def test_closing_needs_a_reason_and_the_desks_form(self):
        line = support_line(support_case(7))
        page = self.page(self.board(line), project="owner/demo")
        form = re.search(r'<form method="post" action="/act/act">(.*?)</form>', page)[1]
        for name, value in (("act", "support.close"), ("in.case", "7"), ("project", "owner/demo"),
                            ("back", "/inbox?project=owner%2Fdemo")):
            self.assertIn(f'name="{name}" value="{value}"', form)
        self.assertRegex(form, r'<textarea id="close-7" name="in.reason" rows="2" required>')
        self.assertNotIn("Close…", self.page(self.board(line), form=""))


class Isolated:
    """The desk's token, engine.toml and builds in a temp dir, never this machine's own install; and its Desk never
    reaches this machine's own engine: a test that needs Temporal names its test server's address."""

    def isolate(self, case: unittest.TestCase) -> Path:
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        connect = desk_server.get_client

        async def never_the_machines(temporal):
            if temporal.server_url.endswith(f":{EngineSettings.server_port}"):
                raise AssertionError(f"a test's Desk must not reach this machine's engine ({temporal.server_url})")
            return await connect(temporal)

        guard = mock.patch.object(desk_server, "get_client", never_the_machines)
        guard.start()
        case.addCleanup(guard.stop)
        for name, value in (("DESK_TOKEN", base / "desk.token"), ("SETTINGS", base / "engine.toml"),
                            ("BUILDS", base / "builds"), ("CURRENT", base / "current"), ("SOURCE", base / "source"),
                            ("DEPLOY_SOURCE", base / "deploy-source.toml"), ("DEPLOY_LOCK", base / "deploy.lock")):
            patch = mock.patch.object(install, name, value)
            patch.start()
            case.addCleanup(patch.stop)
        return base


class Served:
    """A desk on a free port in this process, and a client that can set Host and Cookie."""

    def serve(self, case: unittest.TestCase, settings: EngineSettings | None = None) -> None:
        """With `settings` fixed, else read from engine.toml at each request (as the desk does)."""
        load = settings_mod.load if settings is None else (lambda: settings)
        self.desk = Desk(load_settings=load, github=repos.GitHub(background=False), background=False)
        self.server = make_server(self.desk, 0)
        self.port = self.server.server_port
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        case.addCleanup(self.desk.close)
        case.addCleanup(self.server.server_close)
        case.addCleanup(self.server.shutdown)
        self.cookie = ""

    def get(self, target: str, host: str | None = None, cookie: str | None = None, method: str = "GET",
            origin: str | None = None, body: bytes = b"", headers: dict[str, str] | None = None,
            ) -> tuple[int, dict[str, str], str]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        conn.putrequest(method, target, skip_host=True)
        conn.putheader("Host", host or f"localhost:{self.port}")
        if cookie if cookie is not None else self.cookie:
            conn.putheader("Cookie", cookie if cookie is not None else self.cookie)
        if origin is not None:
            conn.putheader("Origin", origin)
        for key, value in (headers or {}).items():
            conn.putheader(key, value)
        if method == "POST":
            conn.putheader("Content-Type", "application/x-www-form-urlencoded")
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body or None)
        resp = conn.getresponse()
        text = resp.read().decode()
        conn.close()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, text

    def sign_in(self) -> None:
        status, headers, _ = self.get(f"/?token={install.desk_token()}", cookie="")
        assert status == 303, status
        self.cookie = headers["set-cookie"].split(";")[0]

    def form(self) -> str:
        return desk_server.form_token(install.desk_token())

    def post(self, action: str, origin: str | None = "", token: str | None = "",
             **fields: str) -> tuple[int, dict[str, str], str]:
        """POST a change as the desk's own page does: its Origin and form token unless told otherwise."""
        origin = f"http://localhost:{self.port}" if origin == "" else origin
        token = self.form() if token == "" else token
        body = urlencode({**({"form": token} if token is not None else {}), **fields}).encode()
        return self.get(f"/act/{action}", method="POST", origin=origin, body=body)

    def follow(self, action: str, **fields: str) -> str:
        """POST a change, check it redirects, and load the page it redirects to."""
        status, headers, body = self.post(action, **fields)
        assert status == 303, (status, body)
        status, _, body = self.get(headers["location"])
        assert status == 200, (status, body)
        return body


class CasesOnTheInbox(support_tests.Department, Served):
    """A support question and a case's Close, on the Desk over the real engine."""

    async def test_a_question_is_read_with_its_advice_and_the_case_closed_from_its_row(self):
        token = mock.patch.object(install, "DESK_TOKEN", self.base / "desk.token")
        token.start()
        self.addCleanup(token.stop)
        async with self.worker:
            await self.current()
            run = await self.asked()
            self.serve(self)
            await asyncio.to_thread(self.sign_in)
            _, _, page = await asyncio.to_thread(self.get, f"/inbox?open={run.id}.ask")
            row = re.search(r'<a class="queue-row".*?</a>', page, re.S)[0]
            panel = page[page.index('id="decision"'):]
            self.assertIn('<span class="q-title">The bill bounced</span>', row)
            self.assertIn("the account is closed", row)
            for words in ("The bill bounced", "What should support do about it?", "Open the account", "Not known yet",
                          "since when"):
                self.assertIn(words, panel)
            case = page[page.index("<h2>Open support cases</h2>"):]
            self.assertIn(f'<a href="/decide?run={run.id}&amp;step=ask">waits for you</a>', case)
            self.assertIn('<td data-label="Tried">asked you</td>', case)
            fields = {"project": PROJECT, "act": "support.close", "in.case": "1", "back": "/inbox", "confirmed": "yes"}
            status, _, body = await asyncio.to_thread(partial(self.post, "act", **fields))
            self.assertEqual(status, 409)  # no reason given
            self.assertEqual(self.case().state, model.WAITING)
            page = await asyncio.to_thread(partial(self.follow, "act", **fields, **{"in.reason": "paid by hand"}))
            self.assertIn("Close a support case runs now.", page)  # the page never waits on the run: it says it runs
            self.assertIn("paid by hand", (await self.closed()).closed_why)
            self.desk.readings.changed(wait=False)  # the run's write: the next look past its freshness reads it again
            _, _, page = await asyncio.to_thread(self.get, "/inbox")
            self.assertIn("No open support cases.", page)


class SafetyTest(unittest.TestCase, Isolated, Served):
    """Every request passes Host and token checks; the server's Temporal is down here, so pages still render."""

    def setUp(self):
        self.base = self.isolate(self)
        self.repo, self.state, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nserver_port = 1\n')  # nothing listens
        self.settings = settings_mod.load()
        self.serve(self)

    def test_a_refused_change_offers_the_way_back_to_its_page(self):
        install.desk_token()
        self.sign_in()
        here = f"http://localhost:{self.port}"
        body = urlencode({"form": self.form(), "path": "/no/such/checkout"}).encode()
        status, _, page = self.get("/act/add-repo", method="POST", origin=here, body=body,
                                   headers={"Referer": f"{here}/projects"})
        self.assertEqual(status, 503)  # the engine is down here; a refusal (409) goes back the same way
        self.assertIn('<a href="/projects">Back</a>', page)

    def test_a_request_never_makes_the_token(self):
        status, _, body = self.get("/?token=anything")
        self.assertEqual(status, 403)
        self.assertIn("factory engine desk", body)
        self.assertFalse(install.DESK_TOKEN.exists())

    def test_other_apps_malformed_cookies_dont_hide_the_desks(self):
        self.sign_in()
        mine = self.cookie
        for others in ('x={"a":1, "b":2}', 'sess=a b', 'a="x', 'broken', '"=;;'):
            status, _, _ = self.get("/desk.css", cookie=f"{others}; {mine}; later=1")
            self.assertEqual(status, 200, others)
        self.assertEqual(self.get("/desk.css", cookie='x={"a":1}; other=2')[0], 403)

    def test_the_cookie_is_derived_from_the_token_not_the_token(self):
        token = install.desk_token()
        self.sign_in()
        self.assertNotIn(token, self.cookie)
        self.assertEqual(self.cookie, f"factory_desk_{self.port}={desk_server.cookie_value(token)}")
        self.assertEqual(self.get("/desk.css", cookie=f"factory_desk_{self.port}={token}")[0], 403)

    def test_the_desk_at_its_public_address_signs_in_over_https_and_takes_changes_only_from_there(self):
        install.SETTINGS.write_text(install.SETTINGS.read_text() + 'public_url = "https://desk.example.test"\n')
        token = install.desk_token()
        status, headers, _ = self.get(f"/?token={token}", host="desk.example.test")
        self.assertEqual(status, 303)
        self.assertIn("; Secure", headers["set-cookie"])  # over https the cookie never travels in clear text
        cookie = headers["set-cookie"].split(";")[0]
        self.assertEqual(self.get("/desk.css", host="desk.example.test", cookie=cookie)[0], 200)
        self.assertEqual(self.get("/desk.css", host="desk.evil.test", cookie=cookie)[0], 403)  # DNS rebinding
        refused = self.get("/act/spend", host="desk.example.test", cookie=cookie, method="POST",
                           origin="http://desk.example.test", body=b"form=x")
        self.assertEqual(refused[0], 403)
        self.assertIn("https://desk.example.test", refused[2])  # only its own https pages
        local, headers, _ = self.get(f"/?token={token}")  # this machine's own loopback still works, without Secure
        self.assertEqual(local, 303)
        self.assertNotIn("Secure", headers["set-cookie"])
        # the token decides how long it holds: kept as long as a browser keeps any cookie (its 400-day cap)
        self.assertIn(f"Max-Age={400 * 24 * 3600}", headers["set-cookie"])

    def test_status_tells_the_desk_from_another_program_on_its_port(self):
        self.assertEqual(desk_server.probe(self.port), "up")
        quiet = type("Quiet", (http.server.BaseHTTPRequestHandler,), {"log_message": lambda *a: None})
        other = http.server.HTTPServer(("127.0.0.1", 0), quiet)  # answers 501, without the desk's header
        threading.Thread(target=other.serve_forever, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        self.assertEqual(desk_server.probe(other.server_port), "port held by something else")
        free = other.server_port + 1 if other.server_port + 1 != self.port else other.server_port + 2
        self.assertIn(desk_server.probe(free), ("not running", "port held by something else"))

    def test_a_desk_too_busy_to_answer_is_slow_not_another_program(self):
        """On a loaded machine the desk can take longer than the probe waits: that is not another program."""
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)  # accepts the connection, never answers
        self.addCleanup(listener.close)
        self.assertEqual(desk_server.probe(listener.getsockname()[1], timeout=0.3), "not answering")

    def test_the_desk_command_prints_the_sign_in_link_and_makes_the_token(self):
        out = io.StringIO()
        settings = replace(self.settings, listen=f"127.0.0.1:{self.port}")
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.cmd_desk(settings, cli.parser().parse_args(["desk"])), 0)
        token = install.read_desk_token()
        self.assertEqual(out.getvalue().strip(), f"http://localhost:{self.port}/?token={token}")
        self.assertIn("— up;", cli.desk_line(settings))
        self.assertNotIn(token or "?", cli.desk_line(settings))

    def test_the_request_log_never_holds_the_token(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
                sock.sendall(b"GET /?token=s3cret extra words HTTP/1.1\r\n\r\n")  # a bad request line is logged
                answer = sock.recv(4096)
        self.assertIn(b" 400 ", answer)
        self.assertIn("token=", err.getvalue())
        self.assertNotIn("s3cret", err.getvalue())

    def test_a_wrong_host_is_refused_before_anything_else(self):
        token = install.desk_token()
        for host in ("evil.example:%d" % self.port, f"localhost:{self.port + 1}", "localhost", "127.0.0.1"):
            status, headers, body = self.get(f"/?token={token}", host=host)
            self.assertEqual(status, 403, host)
            self.assertNotIn("set-cookie", headers)
        self.assertEqual(self.get("/", host=f"127.0.0.1:{self.port}")[0], 403)  # right host, no cookie yet

    def test_without_the_cookie_every_page_is_refused_with_how_to_get_in(self):
        for path in ("/", "/projects", "/runs", "/engine", "/desk.css", "/notebook?team=team/demo/qa", "/nope"):
            status, headers, body = self.get(path)
            self.assertEqual(status, 403, path)
            self.assertIn("factory engine desk", body)
            self.assertTrue(headers["content-type"].startswith("text/plain"))
        self.assertEqual(self.get("/", cookie=f"factory_desk_{self.port}=wrong")[0], 403)

    def test_the_token_is_traded_for_a_strict_cookie_and_a_clean_url(self):
        token = install.desk_token()
        self.assertEqual(os.stat(install.DESK_TOKEN).st_mode & 0o777, 0o600)
        status, headers, _ = self.get(f"/team?id=team%2Fdemo%2Fqa&token={token}")
        self.assertEqual(status, 303)
        self.assertEqual(headers["location"], "/team?id=team%2Fdemo%2Fqa")
        cookie = headers["set-cookie"]
        for part in ("HttpOnly", "SameSite=Strict", "Path=/", f"factory_desk_{self.port}={desk_server.cookie_value(token)}"):
            self.assertIn(part, cookie)
        self.assertEqual(self.get("/?token=not-it")[0], 403)
        self.cookie = cookie.split(";")[0]
        status, headers, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-security-policy"].split(";")[0], "default-src 'self'")
        self.assertFalse([h for h in headers if h.startswith("access-control-")])
        self.assertIn('data-state="stopped"', body)  # the server is down: the page says so, in a word and a shape
        self.assertIn("<span>Engine stopped</span>", body)
        self.assertEqual(self.get("/", method="PUT")[0], 405)

    def test_a_change_needs_the_desks_exact_origin(self):
        self.sign_in()
        for origin in (None, "null", f"http://localhost:{self.port + 1}", f"http://127.0.0.1:{self.port}",
                       f"https://localhost:{self.port}", "http://evil.example", f"http://localhost:{self.port}/"):
            status, _, body = self.post("spend-off", origin=origin)
            self.assertEqual(status, 403, origin)
            self.assertIn("Origin", body)
        self.assertTrue(settings_mod.load().unattended)  # nothing changed
        self.assertEqual(ops.read_actions(self.settings), [])

    def test_a_change_needs_the_form_token(self):
        self.sign_in()
        for token in (None, " ", "0" * 64, desk_server.cookie_value(install.desk_token()), install.desk_token()):
            status, _, body = self.post("spend-off", token=token)  # None: no form token at all
            self.assertEqual(status, 403, token)
            self.assertIn("form", body)
        self.assertEqual(self.get("/act/spend-off", method="POST", origin=f"http://localhost:{self.port}",
                                  body=b"form=" + self.form().encode(), cookie="")[0], 403)  # and the cookie

    def test_the_spend_switch_asks_before_turning_on_and_reads_back_what_changed(self):
        self.sign_in()
        overview = self.follow("spend-off")
        self.assertFalse(settings_mod.load().unattended)
        self.assertIn('role="status"', overview)  # announced (#434: a live callout)
        self.assertIn('data-state="paused"><svg', overview.split('role="status"')[1])  # a shape and a word
        self.assertIn("Unattended agent runs are off", overview)

        status, headers, _ = self.post("spend-on")  # not confirmed: to the confirm page, nothing changed
        self.assertEqual((status, headers["location"]), (303, "/confirm?action=spend-on"))
        self.assertFalse(settings_mod.load().unattended)
        status, _, confirm = self.get(headers["location"])
        self.assertEqual(status, 200)
        self.assertIn('action="/act/spend-on"', confirm)
        self.assertIn('name="confirmed" value="yes"', confirm)
        self.assertIn(f'name="form" value="{self.form()}"', confirm)
        self.assertIn("spends money", confirm)
        self.assertNotIn("<script>", confirm)

        overview = self.follow("spend-on", confirmed="yes")
        self.assertTrue(settings_mod.load().unattended)
        self.assertIn("Unattended agent runs are on", overview)
        log = ops.read_actions(self.settings)
        self.assertEqual([(c.who, c.action, c.before, c.after) for c in log],
                         [("desk", "spend", True, False), ("desk", "spend", False, True)])

    def test_a_flow_run_confirms_and_says_it_would_stop_at_once_while_spend_is_off(self):
        self.sign_in()
        install.set_setting("unattended", False)
        status, headers, _ = self.post("flow-run", project="local/demo", process="qa")
        self.assertEqual(status, 303)
        status, _, confirm = self.get(headers["location"])
        self.assertEqual(status, 200)
        self.assertIn("demo · qa", confirm)
        self.assertIn("its agent steps wait", confirm)
        self.assertIn('data-state="paused"><svg', confirm.split("<main")[1])  # the top bar says it on every page
        install.set_setting("unattended", True)
        self.assertNotIn("its agent steps wait", self.get(headers["location"])[2])
        self.assertEqual(self.get("/confirm?action=flow-run&project=local/demo&process=nobody")[0], 404)

    def test_a_change_the_engine_cant_take_is_a_page_with_the_reason(self):
        self.sign_in()
        status, _, body = self.post("pause", schedule=SID, note="holiday")
        self.assertEqual(status, 503)
        self.assertIn("not answering", body)
        self.assertIn('data-state="failed"><svg', body)
        self.assertIn("<span>Not done</span>", body)
        self.assertNotIn("Traceback", body)
        status, _, body = self.post("pause", schedule="schedule/other/flow-x-0")
        self.assertEqual(status, 409)
        self.assertIn("no such flow schedule", body)
        status, _, body = self.post("add-repo", path="  ")
        self.assertEqual(status, 409)
        self.assertIn("give the path", body)
        status, _, body = self.post("remove-repo", entry="/not/one", confirmed="yes")
        self.assertEqual(status, 409)
        self.assertEqual(self.post("format-disk")[0], 404)

    def source_checkout(self, script: str) -> Path:
        """A source checkout whose `home/bin/factory` is `script`, recorded as the one deploys come from, and a
        current build made from an older commit."""
        checkout = self.base / "factory"
        factory = checkout / "home" / "bin" / "factory"
        factory.parent.mkdir(parents=True)
        factory.write_text("#!/bin/sh\n" + script)
        factory.chmod(0o755)
        git("init", "-q", "-b", "main", str(checkout), cwd=self.base)
        for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
            git("config", key, value, cwd=checkout)
        git("add", ".", cwd=checkout)
        git("commit", "-qm", "init", cwd=checkout)
        install.SOURCE.write_text(str(checkout) + "\n")
        install.DEPLOY_SOURCE.write_text('from = "checkout"\n')  # these are about a checkout; engine/tests/test_deploy_source.py about origin
        (install.BUILDS / "b1").mkdir(parents=True)
        (install.BUILDS / "b1" / install.COMMIT).write_text("0ld\n")
        install.CURRENT.write_text("b1")
        return checkout

    def deploy_page(self, location: str, until: str) -> str:
        for _ in range(100):
            status, _, body = self.get(location)
            self.assertEqual(status, 200)
            if until in body:
                return body
            time.sleep(0.1)
        self.fail(f"the deploy page never said {until}: {body}")

    def test_deploy_confirms_runs_the_checkouts_upgrade_and_shows_its_log_by_id(self):
        self.sign_in()
        self.source_checkout('echo "upgrade asked: $*"\necho "<b>built</b>"\n')
        engine = self.get("/engine")[2]
        self.assertIn('action="/confirm"', engine)
        self.assertIn('name="action" value="deploy"', engine)
        status, headers, _ = self.post("deploy")
        self.assertEqual((status, headers["location"]), (303, "/confirm?action=deploy"))
        confirm = self.get("/confirm?action=deploy")[2]
        self.assertIn("factory engine upgrade", confirm)
        self.assertIn("0ld", confirm)

        status, headers, _ = self.post("deploy", confirmed="yes")
        self.assertEqual(status, 303)
        location = headers["location"]
        self.assertRegex(location, r"^/deploy\?id=\d{8}T\d{6}Z$")
        page = self.deploy_page(location, "<span>Deployed</span>")
        self.assertIn('data-state="done"><svg', page)
        self.assertIn("upgrade asked: engine upgrade", page)
        self.assertIn("&lt;b&gt;built&lt;/b&gt;", page)  # the log is text
        self.assertNotIn(str(self.state), page)  # a deploy is found by its ID, the page never names its log's path
        (change,) = [c for c in ops.read_actions(self.settings) if c.action == "deploy"]
        self.assertEqual((change.who, change.before), ("desk", "0ld"))
        for target in ("/deploy?id=../../secret", "/deploy?id=20261118T000000Z", f"/deploy?path={self.state}"):
            self.assertEqual(self.get(target)[0], 404, target)

    def test_a_failed_upgrade_reads_failed_with_its_exit_status(self):
        self.sign_in()
        self.source_checkout('echo "no docker"\nexit 3\n')
        status, headers, _ = self.post("deploy", confirmed="yes")
        page = self.deploy_page(headers["location"], "Failed (exit 3)")
        self.assertIn('data-state="failed"><svg', page)

    @unittest.skipIf(IN_A_RUN, "a flow step's box hides the process table: this test asks whether a deploy it started runs")
    def test_a_second_deploy_is_refused_while_one_runs(self):
        self.sign_in()
        self.source_checkout('sleep 3\n')
        with install.deploy_lock("upgrade"):
            status, _, body = self.post("deploy", confirmed="yes")
            self.assertEqual(status, 409)
            self.assertIn(f"upgrade (pid {os.getpid()})", body)
            self.assertNotIn('value="deploy"', self.get("/engine")[2])  # not offered meanwhile
            self.assertEqual(self.get("/confirm?action=deploy")[0], 409)
        # one the desk started, before it holds the lock (the fake upgrade never takes it)
        status, headers, _ = self.post("deploy", confirmed="yes")
        self.assertEqual(status, 303)
        status, _, body = self.post("deploy", confirmed="yes")
        self.assertEqual(status, 409)
        self.assertIn("is running", body)

    def test_two_deploys_at_once_start_one(self):
        self.sign_in()
        self.source_checkout('sleep 3\n')
        results: list[int] = []
        threads = [threading.Thread(target=lambda: results.append(self.post("deploy", confirmed="yes")[0]))
                   for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), [303, 409, 409, 409])

    def test_a_deploy_that_died_without_its_exit_status_blocks_nothing(self):
        self.sign_in()
        self.source_checkout("true\n")
        folder = self.state / ops.DEPLOYS
        folder.mkdir(parents=True)
        # Killed (or the machine went down) an hour ago: no exit line, and its pid may belong to anything by now.
        (folder / "20261118T080000Z.log").write_text("factory desk: deploying\nbuilding…\n")
        (folder / "20261118T080000Z.json").write_text(f'{{"started": {time.time() - 3600}, "pid": {os.getpid()}}}')
        run = ops.read_deploy(self.settings, "20261118T080000Z")
        assert run is not None
        self.assertEqual(run.state, "unknown")
        with install.deploy_lock("upgrade"):  # the newest one, while the lock is held: running
            self.assertEqual(ops.read_deploy(self.settings, "20261118T080000Z").state, "running")  # type: ignore[union-attr]
        self.assertIn("<span>Ended without an exit status</span>", self.get("/deploy?id=20261118T080000Z")[2])
        self.assertEqual(self.post("deploy", confirmed="yes")[0], 303)

    def test_browsers_send_the_origin_the_desk_checks(self):
        # Under Referrer-Policy no-referrer a browser sends `Origin: null` even on a same-origin form POST, and every
        # change would be refused; same-origin keeps the real Origin on the desk's own forms (the confirm page's too).
        self.sign_in()
        for path in ("/", "/confirm?action=spend-on", "/engine"):
            self.assertEqual(self.get(path)[1]["referrer-policy"], "same-origin", path)
        self.assertEqual(self.post("spend-off", origin="null")[0], 403)
        self.assertEqual(self.post("spend-off")[0], 303)

    def test_the_engines_settings_are_changed_from_the_system_page_after_a_review(self):
        self.sign_in()
        page = self.get("/engine")[2]
        self.assertIn('action="/act/engine-set"', page)
        self.assertIn('name="world_pause_seconds"', page)
        self.assertNotIn('name="machine"', page)  # the fleet's identity: shown, never changed here
        status, headers, _ = self.post("engine-set", world_pause_seconds="90")
        self.assertTrue(headers["location"].startswith("/confirm?action=engine-set"))
        confirm = self.get(headers["location"])[2]
        self.assertIn("Change this machine&#x27;s engine settings?", confirm)
        self.assertEqual(settings_mod.load().world_pause_seconds, EngineSettings().world_pause_seconds)  # nothing yet
        status, headers, _ = self.post("engine-set", confirmed="yes", world_pause_seconds="90")
        self.assertEqual((status, headers["location"]), (303, "/engine?done=engine-set"))
        self.assertEqual(settings_mod.load().world_pause_seconds, 90)
        (change,) = [c for c in ops.read_actions(self.settings) if c.action == "engine-setting"]
        self.assertEqual(change.who, "desk")

    def test_the_deploy_source_is_changed_from_the_desk_after_a_review_and_logged_as_the_desks(self):
        self.sign_in()
        fields = {"url": "", "path": "", "from": "checkout"}
        status, headers, _ = self.post("deploy-source-set", **fields)
        self.assertEqual(status, 303)  # a change asks first
        self.assertTrue(headers["location"].startswith("/confirm?action=deploy-source-set"))
        confirm = self.get(headers["location"])[2]
        self.assertIn("Change where the engine deploys from?", confirm)
        self.assertIn("as it is", confirm)  # the after, in words
        self.assertFalse(install.DEPLOY_SOURCE.exists())  # nothing yet
        status, headers, _ = self.post("deploy-source-set", confirmed="yes", **fields)
        self.assertEqual((status, headers["location"]), (303, "/production?done=deploy-source"))
        self.assertEqual(install.deploy_source_config().source, "checkout")
        (change,) = [c for c in ops.read_actions(self.settings) if c.action == "deploy-source-setting"]
        self.assertEqual(change.who, "desk")
        status, _, body = self.post("deploy-source-set", confirmed="yes", **{"from": "ftp"})
        self.assertEqual(status, 409)  # a refused value says what is allowed and writes nothing
        self.assertIn("one of origin, checkout", body)
        self.assertEqual(install.deploy_source_config().source, "checkout")

    def test_how_many_run_at_once_shows_each_default_and_is_changed_after_a_review(self):
        self.sign_in()
        page = self.get("/engine")[2]
        self.assertIn("How many at once", page)
        self.assertIn("default: this machine&#x27;s cores", page)  # what each default is derived from
        self.assertIn('name="streams"', page)  # every count can be changed here
        status, headers, _ = self.post("at-once-set", streams="4")
        self.assertEqual(status, 303)  # a change asks first
        confirm = self.get(headers["location"])[2]
        self.assertIn("Change how many run at once?", confirm)
        self.assertNotIn("at_once", install.settings())  # nothing yet
        status, headers, _ = self.post("at-once-set", confirmed="yes", streams="4")
        self.assertEqual((status, headers["location"]), (303, "/engine?done=at-once#at-once"))
        self.assertEqual(settings_mod.load().at_once.streams, 4)
        (change,) = [c for c in ops.read_actions(self.settings) if c.action == "at-once-setting"]
        self.assertEqual(change.who, "desk")
        self.assertIn("How many run at once is changed", self.get("/engine?done=at-once")[2])

    def test_nothing_to_deploy_when_the_build_is_the_checkouts_head(self):
        self.sign_in()
        checkout = self.source_checkout("true\n")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=checkout, capture_output=True, text=True).stdout
        (install.BUILDS / "b1" / install.COMMIT).write_text(head)
        self.assertIn("nothing to deploy", self.get("/engine")[2])
        status, _, body = self.post("deploy", confirmed="yes")
        self.assertEqual(status, 409)
        self.assertIn("already the deploy source", body)

    def test_a_runs_log_is_served_by_its_run_only(self):
        from engine.activities.flows import flow_paths
        from engine.models import FlowRef

        self.sign_in()
        run = runlog.start("local/demo", str(self.repo), "qa", executor="engine")
        log = Path(flow_paths(self.settings, FlowRef(repo=str(self.repo), project_id="local/demo", process="qa"), run.id).log)
        log.parent.mkdir(parents=True)
        log.write_text(f"the agent's log {SCRIPT}\n")
        runlog.finish(run.id, "ok")  # one open run of a flow at a time; its log is still its own
        session = runlog.start("local/demo", str(self.repo), "qa", executor="session")
        (self.base / "secret.txt").write_text("not for the desk")

        status, _, body = self.get(f"/log?run={run.id}")
        self.assertEqual(status, 200)
        self.assertIn("the agent&#x27;s log &lt;script&gt;", body)
        self.assertNotIn(SCRIPT, body)
        for target in (f"/log?run={session.id}", "/log?run=../../secret.txt", "/log?run=qa-*",
                       f"/log?path={self.base}/secret.txt", "/notebook?team=team/demo/qa", "/team?id=team/demo/qa"):
            status, _, body = self.get(target.replace(" ", "%20"))
            self.assertEqual(status, 404, target)
            self.assertNotIn("not for the desk", body)


class KeptReadsTest(unittest.TestCase, Isolated, Served):
    """The engine's state, the inbox and production are read behind the pages (readings.py): many looks make one
    read, a change makes the next look read again, and a failed engine read is shown and never kept."""

    def setUp(self):
        self.base = self.isolate(self)
        self.repo, self.state, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nserver_port = 1\n')  # nothing listens
        self.settings = settings_mod.load()
        offline = mock.patch.object(repos, "run_gh", side_effect=repos.GhError("offline"))
        offline.start()
        self.addCleanup(offline.stop)
        self.reads: list[str] = []
        self.serve(self)
        self.sign_in()

    def engine(self, *answers: pages.Live) -> None:
        """`Desk._read` answers these in turn (the last one from then on), counting its reads."""
        said = list(answers)

        async def read(desk: Desk, settings: EngineSettings) -> pages.Live:
            self.reads.append("engine")
            return said.pop(0) if len(said) > 1 else said[0]
        patch = mock.patch.object(Desk, "_read", read)
        patch.start()
        self.addCleanup(patch.stop)

    def look(self, *targets: str, times: int = 3) -> list[str]:
        got = []
        for _ in range(times):
            for target in targets:
                status, _, body = self.get(target)
                self.assertEqual(status, 200, (target, body[:300]))
                got.append(body)
        return got

    def test_many_looks_make_one_engine_read(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        self.look("/", "/projects", "/engine")
        self.assertEqual(self.reads, ["engine"])

    def test_a_page_whose_transcript_read_is_under_way_says_so_and_comes_back_when_it_ends(self):
        """No page waits for the transcripts: a costs page whose first read has not come back says what is read, and
        that the usage store is being rebuilt while it is (once, after an update); its region asks again when a read
        ends and brings the page back. Each read after the first is handed what the last one kept (usage.Kept)."""
        from engine.readings import Unanswered
        from sfactory import usage as factory_usage

        with mock.patch.object(ops, "costs_view", side_effect=Unanswered()), \
                mock.patch.object(factory_usage, "rebuilding", return_value=True):
            status, _, body = self.get("/costs")
        self.assertEqual(status, 200, body[-600:])
        self.assertIn("being rebuilt from the session transcripts", body)
        self.assertIn('data-every="0" data-reload', body)
        with mock.patch.object(ops, "costs_view", side_effect=Unanswered()), \
                mock.patch.object(factory_usage, "rebuilding", return_value=False):
            body = self.get("/costs?days=7")[2]
        self.assertIn("the session transcripts: its first read is under way", body)
        handed: list[Any] = []

        def view(settings, days=None, kept=None):
            handed.append(kept)
            raise Unanswered()
        with mock.patch.object(ops, "costs_view", view):
            self.get("/costs?days=30")
            self.desk.readings.of("costs").fresh = 0
            self.get("/costs?days=30")
        self.assertEqual(len(handed), 2)
        self.assertIs(handed[0], handed[1])
        self.assertIsInstance(handed[0], factory_usage.Kept)

    def test_a_change_makes_the_next_look_read_the_engine_again(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        self.look("/engine")
        self.desk.readings.changed()  # what every action does
        self.look("/engine")
        self.assertEqual(self.reads, ["engine", "engine"])

    def test_a_down_engine_costs_one_read_across_pages(self):
        self.engine(pages.Live(None, "the engine is down", reachable=False), pages.Live(snapshot(settings=self.settings)))
        for body in self.look("/", "/engine", "/projects", times=5):
            self.assertIn("the engine is down", body)  # shown as down, with why
        self.assertEqual(self.reads, ["engine"])  # kept for its `fresh`: no look waits for a connect again
        kept = self.desk.readings.of("engine.state")
        kept.fresh = 0  # `fresh` is over
        self.assertIsNotNone(self.desk.live(self.settings).snap)  # the recovered engine shows
        self.assertEqual(self.reads, ["engine", "engine"])

    def test_a_healthy_engine_that_goes_down_shows_as_down_not_as_its_last_snapshot(self):
        self.engine(pages.Live(snapshot(settings=self.settings)),
                    pages.Live(None, "the engine is down", reachable=False))
        for body in self.look("/", "/engine", times=1):
            self.assertIn("<code>b1</code>", body)  # the healthy snapshot's build
        kept = self.desk.readings.of("engine.state")
        kept.fresh = 0  # its time is up: the next look reads it again
        self.desk.live(self.settings)
        kept.fresh = 60  # the down answer is kept now
        for body in self.look("/", "/engine", times=2):
            self.assertIn("Engine stopped", body)
            self.assertIn("the engine is down", body)  # with why
            self.assertNotIn("<code>b1</code>", body)  # not the snapshot from before it went down
        self.assertEqual(self.reads, ["engine", "engine"])

    def background(self) -> threading.Event:
        """The Desk reads behind its pages, as the running Desk does; returns the event that lets blocked reads end."""
        self.desk.readings = Readings()
        go = threading.Event()
        self.addCleanup(go.set)
        return go

    def settled(self, kind: str, key: Any) -> None:
        self.desk.readings.of(kind)._wait(key, 10)

    def test_an_engine_still_being_read_is_never_called_degraded(self):
        go = self.background()

        async def read(desk: Desk, settings: EngineSettings) -> pages.Live:
            go.wait(10)  # a first read slower than the reader's `first`, as after a start or a rollout
            return pages.Live(snapshot(settings=self.settings))
        patch = mock.patch.object(Desk, "_read", read)
        patch.start()
        self.addCleanup(patch.stop)
        for body in self.look("/", "/engine", times=1):
            self.assertIn("Engine being read", body)
            self.assertNotIn("Engine degraded", body)
        self.assertIn('data-every="0"', self.look("/", times=1)[0])  # the Overview asks again when a read ends
        self.look("/inbox", times=1)  # the top bar's own read of the engine
        self.settled("frame.health", "engine")
        body = self.look("/inbox", times=1)[0]
        self.assertIn("Engine being read", body)
        self.assertNotIn("Engine degraded", body)
        go.set()
        self.settled("engine.state", self.settings.repos)
        self.look("/inbox", times=1)  # being read was not kept: this look asks again
        self.settled("frame.health", "engine")
        self.assertNotIn("Engine being read", self.look("/inbox", times=1)[0])

    def slow_engine(self, go: threading.Event) -> None:
        """The engine's first read waits for `go`, as after a start or a rollout."""
        async def read(desk: Desk, settings: EngineSettings) -> pages.Live:
            go.wait(10)
            return pages.Live(snapshot(settings=self.settings))
        patch = mock.patch.object(Desk, "_read", read)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_engine_page_never_calls_an_engine_being_read_reachable(self):
        go = self.background()
        self.slow_engine(go)
        body = self.look("/engine", times=1)[0]
        self.assertIn("its first read is under way", body)
        for wrong in ("Reachable", "No build is installed", "build <code>"):
            self.assertNotIn(wrong, body)  # nothing known yet: neither reachable nor without a build
        go.set()
        self.settled("engine.state", self.settings.repos)
        self.assertIn("Reachable", self.look("/engine", times=1)[0])  # once read, it says so

    def test_the_overview_never_says_nothing_is_broken_before_its_first_reads(self):
        go = self.background()
        self.slow_engine(go)
        body = self.look("/", times=1)[0]
        self.assertIn("What is broken is being read.", body)
        self.assertIn("what is broken: its first read is under way", body)  # the Needs you figure
        for wrong in ("Nothing is broken.", "nothing broken"):
            self.assertNotIn(wrong, body)
        go.set()
        self.settled("engine.state", self.settings.repos)
        for kind in ("overview.runs", "fleet", "overview.plan"):
            self.settled(kind, self.settings.repos)
        deadline = time.monotonic() + 10  # the other reads problems uses (CI, production, costs) land behind the page
        while "What is broken is being read." in (body := self.look("/", times=1)[0]) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertNotIn("What is broken is being read.", body)  # once every read came back
        self.assertIn("What is broken couldn’t be fully read: GitHub.", body)  # GitHub is offline here: never "nothing"
        self.assertNotIn("Nothing is broken.", body)

    def test_the_overview_never_says_nothing_waits_before_the_queue_is_read(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        go = self.background()
        real = Desk._inbox_read

        def slow(desk: Desk, settings: EngineSettings) -> Any:
            go.wait(10)
            return real(desk, settings)
        with mock.patch.object(Desk, "_inbox_read", slow):
            body = self.look("/", times=1)[0]
            self.assertIn("What waits for you is being read.", body)
            self.assertIn("the queue: its first read is under way", body)  # the Waiting for you figure
            self.assertNotIn("Nothing waits for you.", body)
            go.set()
            self.settled("inbox", self.settings.repos)
            self.assertIn("Nothing waits for you.", self.look("/", times=1)[0])  # read, and nothing waits

    def test_the_overview_and_inbox_say_what_is_still_being_read(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        go = self.background()

        def blocked(value: Any) -> Any:
            def read(*args: Any, **kwargs: Any) -> Any:
                go.wait(10)
                return value(*args, **kwargs) if callable(value) else value
            return read
        # every read the page is asked to name as being read is held until `go`
        with mock.patch.object(runlog, "started_since", blocked([])), \
                mock.patch.object(ops, "answered", blocked([])), \
                mock.patch.object(ops, "fleet", blocked(ops.fleet)), \
                mock.patch.object(ops, "deploy_plan", blocked(ops.deploy_plan)):
            self.look("/", "/inbox", times=1)
            self.settled("inbox", self.settings.repos)  # not held: read behind the first look, and kept
            overview_page, inbox = self.look("/", "/inbox", times=1)
            self.assertIn("The runs are being read.", overview_page)
            self.assertIn('<div class="note">answers being read</div>', overview_page)  # the vitals' waiting figure
            self.assertIn("the deploy plan", overview_page)
            self.assertIn("the machine registry", overview_page)
            for wrong in ("Up to date", "the run log couldn", "No run in the last 24 h"):
                self.assertNotIn(wrong, overview_page)
            self.assertIn("the action log: its first read is under way", inbox)
            self.assertNotIn("Nothing answered", inbox)
            go.set()
            for kind in ("overview.runs", "fleet", "overview.plan"):
                self.settled(kind, self.settings.repos)
            self.settled("answered", None)
            self.settled("answered", 1)
            overview_page, inbox = self.look("/", "/inbox", times=1)
        self.assertIn("No run in the last 24 h", overview_page)
        self.assertIn('<div class="value">0</div><div class="note">nothing to answer</div>', overview_page)
        self.assertIn("Nothing answered", inbox)  # once it was read and came back empty

    def test_answers_that_cannot_be_read_say_why_never_none(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))

        def locked(*args: Any, **kwargs: Any) -> Any:
            raise OSError("the action log is locked")
        with mock.patch.object(ops, "answered", locked):
            overview_page, inbox = self.look("/", "/inbox", times=1)
        self.assertIn("answers couldn’t be read: the action log is locked", overview_page)
        self.assertIn("could not be read: the action log is locked", inbox)
        self.assertNotIn("Nothing answered", inbox)

    def test_the_overview_makes_no_direct_read(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        calls: dict[str, int] = {}

        def counted(name: str, value: Any) -> Any:
            def read(*args: Any, **kwargs: Any) -> Any:
                calls[name] = calls.get(name, 0) + 1
                return value
            return read
        answered: list[int] = []

        def answered_in(settings: EngineSettings, days: int | None = None) -> list[dict[str, Any]]:
            answered.append(days)
            return []
        with mock.patch.object(runlog, "started_since", counted("runs", [])), \
                mock.patch.object(ops, "fleet", counted("fleet", [])), \
                mock.patch.object(ops, "deploy_plan", counted("plan", None)), \
                mock.patch.object(ops, "answered", answered_in):
            self.look("/", "/inbox", times=3)
        self.assertEqual(calls, {"runs": 1, "fleet": 1, "plan": 1})
        self.assertEqual(sorted(answered, key=str), [1, None])  # one read for each look-back, shared

    def test_a_page_being_read_hears_from_the_desk_when_a_read_ends(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        self.desk.readings = Readings()
        go = threading.Event()
        self.addCleanup(go.set)
        self.assertEqual(self.get("/settled")[0], 204)  # nothing being read: at once
        self.desk.readings.of("costs").refresh("k", lambda: (go.wait(5), 1)[1])
        answered: list[int] = []
        asking = threading.Thread(target=lambda: answered.append(self.get("/settled")[0]))
        asking.start()
        go.set()
        asking.join(10)
        self.assertEqual((answered, self.desk.readings.of("costs").peek("k").value), ([204], 1))
        self.assertNotEqual(self.get("/settled", cookie="")[0], 204)  # the Desk's own pages only

    def test_an_api_change_does_not_make_a_page_wait(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        os.environ["FACTORY_ENGINE_STATE"] = str(self.base / "state")
        self.addCleanup(os.environ.__setitem__, "FACTORY_ENGINE_STATE", STATE)
        act = tokens.make(settings_mod.load(), "script", "act", "script")  # in the state the Desk now reads
        # behind the pages, as the running Desk reads; the inbox's read is held, so a wait would show
        self.desk.readings = Readings()
        slow, said = threading.Event(), ["first"]
        self.addCleanup(slow.set)

        def inbox(settings: EngineSettings) -> list[dict[str, Any]]:
            if said[0] == "slow":
                slow.wait(5)
            return [{"run": "r1", "project": "p", "process": "qa", "name": "QA", "target": "task", "subject": said[0],
                     "step": "s1", "step_name": "Approve", "outcomes": ["approved"], "since": NOW.isoformat(),
                     "executor": "engine"}]
        with mock.patch.object(ops, "inbox", inbox), mock.patch.object(Desk, "support", lambda *a: []):
            self.look("/inbox", times=2)  # every reading kept
            status, _, _ = self.get("/api/v1/engine/spend/off", method="POST", cookie="", body=b"{}", headers={
                "Authorization": f"Bearer {act}", "Content-Type": "application/json", "Idempotency-Key": "k-1"})
            self.assertEqual(status, 200)
            said[0] = "slow"
            started = time.monotonic()
            self.look("/inbox", times=1)
            took = time.monotonic() - started
        self.assertLess(took, 2)  # the page didn't wait for the flow's change to be read

    def test_the_inbox_and_support_are_read_once_for_every_page(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))

        def inbox(settings: EngineSettings) -> list[dict[str, Any]]:
            self.reads.append("inbox")
            return []

        def support(desk: Desk, settings: EngineSettings, waiting: list[dict[str, Any]]) -> list[service.Board]:
            self.reads.append("support")
            return []
        with mock.patch.object(ops, "inbox", inbox), mock.patch.object(Desk, "support", support):
            self.look("/inbox", "/")
            self.assertEqual([r for r in self.reads if r != "engine"], ["inbox", "support"])
            self.desk.readings.changed()  # answering a decision: it leaves the page at once
            self.look("/inbox", times=1)
        self.assertEqual([r for r in self.reads if r != "engine"], ["inbox", "support", "inbox", "support"])

    def test_production_is_composed_once_for_its_pages(self):
        def read(desk: Desk, settings: EngineSettings) -> production.Production:
            self.reads.append("production")
            return production.Production()
        with mock.patch.object(Desk, "production_read", read):
            self.look("/production")
            self.desk.after("production-pause", {"project": "p"}, {}, self.settings)  # a production action
            self.look("/production", times=1)
        self.assertEqual(self.reads, ["production", "production"])  # composed again, from what it changed

    def test_a_production_view_that_cannot_be_composed_says_why(self):
        def read(desk: Desk, settings: EngineSettings) -> production.Production:
            raise OSError("the deploy record is gone")
        with mock.patch.object(Desk, "production_read", read):
            status, _, body = self.get("/production")
        self.assertEqual(status, 500)
        self.assertIn("the deploy record is gone", body)

    def test_the_flows_catalogue_is_read_once_for_its_pages(self):
        real = ops.flows_view

        def catalogue(settings: EngineSettings) -> ops.FlowsView:
            self.reads.append("flows")
            return real(settings)
        with mock.patch.object(ops, "flows_view", catalogue):
            self.look("/flows")
            self.assertEqual(self.reads, ["flows"])
            self.desk.readings.changed()  # a flow edited or published: the next look shows it
            self.look("/flows", times=1)
        self.assertEqual(self.reads, ["flows", "flows"])

    def test_a_flows_catalogue_that_cannot_be_read_says_why_and_is_not_kept(self):
        real = ops.flows_view
        said: list[Any] = [ops.OpError("the org file is gone")]

        def catalogue(settings: EngineSettings) -> ops.FlowsView:
            self.reads.append("flows")
            if said:
                raise said.pop(0)
            return real(settings)
        with mock.patch.object(ops, "flows_view", catalogue):
            status, _, body = self.get("/flows")
            self.assertEqual(status, 500)
            self.assertIn("the org file is gone", body)
            self.assertIsNone(self.desk.readings.of("flows.catalogue").peek(self.settings.repos).value)  # not kept
            page = self.look("/flows", times=1)[0]  # asked again at once: the flows show, with how old the read is
        self.assertIn('<p class="as-of note">Read from the repos', page)  # the kept catalogue says how old it is
        self.assertEqual(self.reads, ["flows", "flows"])

    def test_the_engine_feeds_are_read_once_for_its_page(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))

        def feeds(desk: Desk, settings: EngineSettings) -> list[Any]:
            self.reads.append("feeds")
            return []
        with mock.patch.object(Desk, "_feeds_read", feeds):
            self.look("/engine")
            self.assertEqual(self.reads, ["engine", "feeds"])
            self.desk.readings.changed()  # what every action does
            self.look("/engine", times=1)
        self.assertEqual(self.reads, ["engine", "feeds", "engine", "feeds"])

    def test_a_failed_feeds_read_is_shown_and_not_kept(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        said: list[Any] = [EngineDown("the engine said no"), []]

        def feeds(desk: Desk, settings: EngineSettings) -> list[Any]:
            self.reads.append("feeds")
            got = said.pop(0)
            if isinstance(got, Exception):
                raise got
            return got
        with mock.patch.object(Desk, "_feeds_read", feeds):
            first = self.look("/engine", times=1)[0]
            self.assertNotIn("No feed is running yet", first)  # no feed table: the engine did not answer
            self.assertIn("could not be read: the engine said no", first)  # said where the feeds would be, with why
            self.assertIsNone(self.desk.readings.of("engine.feeds").peek(self.settings.repos).value)  # not kept
            second = self.look("/engine", times=1)[0]
        self.assertIn("No feed is running yet", second)  # asked again at once: the recovered engine's feeds show
        self.assertEqual([r for r in self.reads if r == "feeds"], ["feeds", "feeds"])

    def test_the_health_probe_reads_the_engine_now(self):
        self.engine(pages.Live(snapshot(settings=self.settings)), pages.Live(None, "the engine said no"))
        self.look("/engine", times=1)  # a good read is kept for the pages
        status, _, body = self.get("/api/v1/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "degraded")  # the probe sees the engine as it is now
        self.assertEqual(self.reads, ["engine", "engine"])

    def test_the_engine_pages_say_how_old_the_kept_read_is(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        live = self.desk.live(self.settings)
        self.assertIsNotNone(live.read)
        for target in ("/engine", "/projects", "/"):
            self.assertIn(pages.as_of(live.read), self.look(target, times=1)[0], target)

    def test_a_failed_inbox_read_says_so_and_still_shows_support(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        asked: list[list[dict[str, Any]]] = []

        def inbox(settings: EngineSettings) -> list[dict[str, Any]]:
            raise OSError("the run log is locked")

        def support(desk: Desk, settings: EngineSettings, waiting: list[dict[str, Any]]) -> list[service.Board]:
            asked.append(waiting)
            return []
        with mock.patch.object(ops, "inbox", inbox), mock.patch.object(Desk, "support", support):
            body = self.look("/inbox", times=1)[0]
            self.assertEqual(self.desk.waiting(), [])  # the Overview's count: no support read for it
        self.assertIn("What waits for you couldn’t be read: the run log is locked.", body)  # unknown, never "nothing"
        self.assertNotIn("Nothing waits for you.", body)
        self.assertEqual(asked, [[]])  # every project's support is still read and shown, once, for the Inbox

    def test_a_decision_asked_since_the_last_read_is_read_again(self):
        item = {"run": "r1", "step": "s1", "project": "p"}
        said: list[list[dict[str, Any]]] = [[], [item]]

        def inbox(settings: EngineSettings) -> list[dict[str, Any]]:
            self.reads.append("inbox")
            return said.pop(0)
        with mock.patch.object(ops, "inbox", inbox), mock.patch.object(Desk, "support", lambda *a: []):
            self.assertEqual(self.desk.waiting(), [])  # kept: nothing waits
            self.assertEqual(self.desk.waiting(lambda i: i["run"] == "r1"), [item])  # opened from a fresh link
        self.assertEqual(self.reads, ["inbox", "inbox"])

    def test_a_down_engine_says_why_and_offers_to_try_again_now(self):
        self.engine(pages.Live(None, "the engine is down", reachable=False), pages.Live(snapshot(settings=self.settings)))
        live = self.desk.live(self.settings)
        assert live.read is not None
        self.assertEqual(every(live.read), READERS["engine.state"].fresh)  # its `fresh`, like any reading
        body = self.look("/engine", times=1)[0]
        self.assertIn('form="read-again"', body)  # the as-of line's Try again, posting to the one action
        self.assertIn('<form id="read-again" method="post" action="/act/reading-again"', body)
        status, headers, _ = self.post("reading-again", kind="engine.state")
        self.assertEqual((status, headers["location"]), (303, "/"))  # back where the person was (no Referer here: home)
        self.assertIn("<code>b1</code>", self.look("/engine", times=1)[0])  # read again before it is shown
        self.assertEqual(self.reads, ["engine", "engine"])

    @staticmethod
    def lede(body: str) -> str:
        found = re.search(r'<div class="lede">(.*?)</div>', body, re.S)
        assert found is not None, body[:300]
        return found.group(1)

    def test_a_first_read_of_the_run_log_that_fails_is_never_nothing_broken(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))

        def locked(*args: Any, **kwargs: Any) -> Any:
            raise OSError("locked")
        with mock.patch.object(runlog, "started_since", locked):
            body = self.look("/", times=1)[0]
        said = self.lede(body)
        self.assertIn("What is broken couldn’t be fully read: the run log.", said)
        self.assertNotIn("(locked)", said)  # the reason is said once, in the Needs you figure's note
        self.assertIn("the run log couldn’t be read (locked)", body)
        for wrong in ("Nothing is broken.", "nothing broken"):
            self.assertNotIn(wrong, body)

    def test_a_failing_part_of_the_record_says_why_and_the_others_still_show(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        started = datetime.now(timezone.utc).isoformat()
        parts = {
            "fleet": (ops, "fleet", [registry.Machine("m1", "studio-mini", ("agents",), started)], "studio-mini",
                      "the machine registry: the registry is locked"),
            "plan": (ops, "deploy_plan", enginedeploy.Plan("~/src", "abc", "main", "b1", "abc", "a deploy of abc"),
                     "a deploy of abc", "the deploy plan: the deploy record is gone"),
            "runs": (runlog, "started_since", [flow_run(process="nightly-sweep", started=started)], "nightly-sweep",
                     "the run log: the run log is locked"),
        }
        reasons = {"fleet": "the registry is locked", "plan": "the deploy record is gone",
                   "runs": "the run log is locked"}
        for failing in parts:
            with self.subTest(failing=failing):
                self.desk.readings = Readings(background=False)  # each case reads afresh
                with contextlib.ExitStack() as stack:
                    for name, (owner, attr, value, _, _) in parts.items():
                        def read(*args: Any, _value: Any = value, _name: str = name, **kwargs: Any) -> Any:
                            if _name == failing:
                                raise OSError(reasons[_name])
                            return _value
                        stack.enter_context(mock.patch.object(owner, attr, read))
                    body = self.look("/", times=1)[0]
                self.assertIn(parts[failing][4], body)  # the failing part's note, with its own reason
                for name, (_, _, _, shown, _) in parts.items():
                    if name != failing:
                        self.assertIn(shown, body, name)  # the other two still show what they read
                if failing == "plan":
                    self.assertNotIn("Up to date", body)  # never "up to date" before the plan is read

    def test_remove_repo_while_the_engine_is_being_read_says_so(self):
        go = self.background()
        self.slow_engine(go)
        body = self.look("/confirm?" + urlencode({"action": "remove-repo", "entry": str(self.repo)}), times=1)[0]
        self.assertIn("The engine’s state is still being read", body)
        self.assertNotIn("()", body)  # no empty reason
        self.assertIn('data-state="reading"', body)

    def test_the_inbox_answers_fold_is_a_live_region_that_ends_on_its_value(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        go = self.background()

        def blocked(*args: Any, **kwargs: Any) -> Any:
            go.wait(10)
            return []

        def region(body: str) -> str:
            found = re.search(r'<div class="live" id="live-answered"[^>]*>.*?</details></div>', body, re.S)
            assert found is not None, "no live region for what was answered"
            return found.group(0)
        with mock.patch.object(ops, "answered", blocked):
            reading = region(self.look("/inbox", times=1)[0])
            self.assertIn('data-every="0"', reading)  # asked again when a read ends while it is being read
            self.assertIn("the action log: its first read is under way", reading)
            go.set()
            self.settled("answered", None)
            done = region(self.look("/inbox", times=1)[0])
        self.assertIn("Nothing answered", done)  # the same region, now with its value
        self.assertNotIn("Reading…", done)

    def test_a_real_answer_kept_for_the_top_bar_is_not_dropped_by_a_reading(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))
        self.look("/inbox", times=1)
        kept = self.desk.readings.of("frame.health")
        answer = kept.peek("engine")
        self.assertIsNotNone(answer.value)  # a real answer, kept
        kept.fresh = 0  # old: the next look reads again
        with mock.patch.object(Desk, "live", lambda desk, settings: pages.Live(None, reading=True)):
            shell = self.desk.framed(self.settings).shell
        self.assertEqual(kept.peek("engine"), answer)  # "being read" is not an answer: nothing dropped or stored
        self.assertEqual(shell.health, answer.value)

    def test_pages_answer_within_a_bound_while_the_engine_is_down(self):
        go = self.background()
        connects: list[str] = []

        async def read(desk: Desk, settings: EngineSettings) -> pages.Live:
            connects.append("connect")
            if len(connects) == 1:
                return pages.Live(None, "the engine is down", reachable=False)
            while not go.is_set():  # a connect that hangs until the test ends
                await asyncio.sleep(0.05)
            return pages.Live(None, "the engine is down", reachable=False)
        patch = mock.patch.object(Desk, "_read", read)
        patch.start()
        self.addCleanup(patch.stop)
        self.desk.live(self.settings)
        self.settled("engine.state", self.settings.repos)  # the down answer is kept
        kept = self.desk.readings.of("engine.state")
        kept.fresh = 0  # every look now starts a read that hangs
        for target in ("/", "/engine", "/projects", "/inbox"):
            started = time.monotonic()
            body = self.look(target, times=1)[0]
            self.assertLess(time.monotonic() - started, 5, target)  # it came back: it never waited for the connect
            self.assertIn("Engine stopped", body, target)  # the kept answer: down, never waited for
        self.assertGreater(len(connects), 1)  # a read was under way behind the pages all along

    def test_an_engine_being_read_is_drawn_as_reading_everywhere(self):
        go = self.background()
        self.slow_engine(go)
        overview_page, engine_page = self.look("/", "/engine", times=1)
        top = re.search(r'<div class="top-right">(.*?)</div>', overview_page, re.S)
        assert top is not None
        tile = re.search(r'<a href="/engine">Engine</a></div><div class="value">(.*?)</div>', overview_page, re.S)
        window = re.search(r'<a href="/engine">Engine <span aria-hidden="true">›</span></a></h2><div class="fact">'
                           r'(.*?)</div>', overview_page, re.S)
        engine_top = re.search(r'<div class="top-right">(.*?)</div>', engine_page, re.S)
        for name, found in (("top bar", top), ("Engine tile", tile), ("engine window", window),
                            ("the engine page's top bar", engine_top)):
            assert found is not None, name
            self.assertIn('data-state="reading"', found.group(1), name)
            self.assertNotIn('data-state="unknown"', found.group(1), name)

    def test_the_overview_and_inbox_share_one_read_of_the_queue(self):
        self.engine(pages.Live(snapshot(settings=self.settings)))

        def inbox(settings: EngineSettings) -> list[dict[str, Any]]:
            self.reads.append("inbox")
            raise OSError("the run log is locked")
        with mock.patch.object(ops, "inbox", inbox), mock.patch.object(Desk, "support", lambda *a: []):
            overview_page, inbox_page = self.look("/", "/inbox", times=1)
        self.assertIn("What waits for you couldn’t be read.", self.lede(overview_page))
        self.assertIn("What waits for you couldn’t be read", inbox_page)
        self.assertEqual([r for r in self.reads if r == "inbox"], ["inbox"])  # one read, for both pages


class DeskServerTest(unittest.IsolatedAsyncioTestCase, Isolated, Served):
    """The pages against a real local Temporal server (the SDK's dev server, as test_ops uses)."""

    async def asyncSetUp(self):
        self.env = await local_env(search_attributes=attributes.KEYS,
            namespace=NAMESPACE, data_converter=data_converter())
        self.addAsyncCleanup(self.env.shutdown)
        self.client: Client = self.env.client
        self.isolate(self)
        self.repo, self.state, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        host, port = self.client.service_client.config.target_host.rsplit(":", 1)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nserver_host = "{host}"\n'
                                    f"server_port = {port}\n")
        self.settings = settings_mod.load()
        self.serve(self)  # engine.toml read at each request, as the desk does
        await asyncio.to_thread(self.sign_in)

    async def page(self, target: str) -> str:
        status, _, body = await asyncio.to_thread(self.get, target)
        self.assertEqual(status, 200, target)
        return body

    async def test_every_page_renders_from_the_real_engine(self):
        await ops.reconcile(self.client, self.settings)
        build = f"test-{uuid.uuid4().hex[:8]}"
        (install.BUILDS / build).mkdir(parents=True)
        (install.BUILDS / build / install.COMMIT).write_text("c0ffee\n")
        install.CURRENT.write_text(build)
        done = runlog.start("local/demo", str(self.repo), "qa", target="task", subject="T-1", executor="engine")
        runlog.finish(done.id, "ok")
        with mock.patch.object(repos, "run_gh", side_effect=repos.GhError("gh failed: no network")):
            async with make_worker(self.client, self.settings, build=build):
                for _ in range(50):  # the version exists once the worker has polled
                    try:
                        await ops.set_current(self.client, self.settings, build)
                        break
                    except RPCError:
                        await asyncio.sleep(0.2)
                for _ in range(100):  # the server lists a poller a moment after the worker starts polling
                    if build in await ops.pollers(self.client):
                        break
                    await asyncio.sleep(0.1)
                overview = await self.page("/")
                self.assertIn("<span>Engine running</span>", overview)
                self.assertIn("demo · qa", overview)  # needs you: new, paused until a first run by hand
                self.assertIn("waits for a first run by hand", overview)
                self.assertIn('data-state="done"', overview)  # recent runs, from the run log
                self.assertIn("gh failed: no network", overview)  # CI and PRs unknown, the page still renders

                projects = await self.page("/projects")
                self.assertIn('data-state="paused"', projects.split("<main")[1])  # its flow's schedule
                self.assertIn("/flow?project=local%2Fdemo&amp;process=qa", projects)

                flow = await self.page("/flow?project=local/demo&process=qa")
                self.assertIn("Schedule paused", flow)
                self.assertIn(schedules.NEW_FLOW_NOTE, flow)
                self.assertIn('action="/act/resume"', flow)

                runs = await self.page("/runs")
                self.assertIn('data-state="done"', runs)
                self.assertIn(f"id={done.id}", runs)

                engine = await self.page("/engine")
                self.assertIn("<span>Reachable</span>", engine)
                self.assertIn(build, engine)
                self.assertIn("c0ffee", engine)
                self.assertIn("worker polling", engine)

    async def test_a_failed_secondary_read_shows_unknown_and_keeps_the_rest(self):
        await ops.reconcile(self.client, self.settings)
        (install.BUILDS / "b1").mkdir(parents=True)  # a build, so the engine page has a worker line to show
        (install.BUILDS / "b1" / install.COMMIT).write_text("c0ffee\n")
        with mock.patch.object(repos, "run_gh", side_effect=repos.GhError("offline")), \
             mock.patch.object(ops, "pollers", side_effect=RuntimeError("pollers unreadable")):
            projects = await self.page("/projects")
            engine = await self.page("/engine")
        self.assertIn('data-state="paused"', projects.split("<main")[1])  # the snapshot is still there
        self.assertIn("offline", projects)
        self.assertIn("pollers unreadable", engine)
        self.assertIn("<span>Reachable</span>", engine)

    async def scheduled(self) -> ops.ScheduleView:
        snap = await ops.snapshot(self.client, settings_mod.load())
        return next(s for s in snap.schedules if s.schedule_id == SID)

    async def test_resume_and_pause_a_flows_schedule_from_the_desk(self):
        await ops.reconcile(self.client, self.settings)  # created paused
        page = await asyncio.to_thread(self.follow, "resume", schedule=SID, note="first run was good")
        s = await self.scheduled()
        self.assertEqual((s.paused, s.note), (False, "first run was good"))
        notice = page.split('role="status"')[1].split("</div>")[0]
        self.assertIn('data-state="active"><svg', notice)
        self.assertIn("Resumed", notice)
        self.assertIn('action="/act/pause"', page)  # the flow's page now offers the opposite

        page = await asyncio.to_thread(self.follow, "pause", schedule=SID, note="")
        s = await self.scheduled()
        self.assertEqual((s.paused, s.note), (True, "paused by hand"))
        self.assertIn('action="/act/resume"', page)
        status, _, _ = await asyncio.to_thread(self.post, "pause", schedule="schedule/other/flow-x-0")
        self.assertEqual(status, 409)  # only a flow schedule of the engine's repos
        log = ops.read_actions(self.settings)
        self.assertEqual([(c.who, c.action) for c in log if c.who == "desk"], [("desk", "resume"), ("desk", "pause")])

    async def test_add_a_repo_needs_its_factory_toml_and_remove_lists_what_goes(self):
        await ops.reconcile(self.client, self.settings)
        other, _, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        os.environ["FACTORY_ENGINE_STATE"] = str(self.state)  # make_repo pointed it at its own
        (other / ".factory.toml").unlink()
        git("commit", "-qam", "opt out", cwd=other)
        git("push", "-q", "origin", "main", cwd=other)
        status, _, body = await asyncio.to_thread(self.post, "add-repo", path=str(other))
        self.assertEqual(status, 409)
        self.assertIn("it is not opted in: origin/main has no .factory.toml. Add one in a PR", body)
        self.assertEqual(settings_mod.load().repos, (str(self.repo),))

        runlog.start("local/demo", str(self.repo), "qa", target="task", subject="T-9", executor="engine")  # still open
        entry = str(self.repo)
        status, headers, _ = await asyncio.to_thread(self.post, "remove-repo", entry=entry)
        self.assertEqual(status, 303)
        confirm = await self.page(headers["location"])
        self.assertIn(f"<code>{SID}</code>", confirm)
        self.assertIn("Runs still open", confirm)
        self.assertIn("qa · T-9", confirm)
        self.assertEqual(settings_mod.load().repos, (entry,))  # nothing changed yet

        page = await asyncio.to_thread(self.follow, "remove-repo", entry=entry, project="local/demo", confirmed="yes")
        self.assertEqual(settings_mod.load().repos, ())
        self.assertEqual((await ops.snapshot(self.client, settings_mod.load())).schedules, ())
        self.assertIn("<span>Removed</span>", page)
        self.assertIn("1 of its runs are still open: they finish", page)
        self.assertIn("<title>All projects · Solo Desk</title>", page)  # not the place of a project that is gone
        self.assertIn('action="/act/add-repo"', page)

        page = await asyncio.to_thread(self.follow, "add-repo", path=entry)
        self.assertIn("<span>Added</span>", page)
        self.assertIn("demo is one of the engine&#x27;s repos", page)
        self.assertIn("paused until each flow has run once by hand", page)
        self.assertIn("<title>All projects · Solo Desk</title>", page)
        self.assertIn('action="/act/add-repo"', page)
        s = await self.scheduled()
        self.assertEqual((s.paused, s.note), (True, schedules.NEW_FLOW_NOTE))
        self.assertEqual([(c.who, c.action) for c in ops.read_actions(self.settings) if c.action.endswith("-repo")],
                         [("desk", "remove-repo"), ("desk", "add-repo")])

    async def test_a_project_on_another_forge_is_found_by_its_id_and_shown_by_its_name(self):
        git("remote", "set-url", "origin", "git@git.example.com:team/sub/app.git", cwd=self.repo)
        flow = await self.page(pages.flow_url("git.example.com/team/sub/app", "qa"))
        self.assertIn("app", flow)
        self.assertIn('<a class="back" href="/flows?project=git.example.com%2Fteam%2Fsub%2Fapp">', flow.split("<main")[1])


class DeskRestartTest(unittest.TestCase, Served):
    """The desk as its service runs it (`python -m engine.desk`, a process group of its own, as a launchd job is),
    killed and started again while the upgrade it started runs, as the upgrade itself does to it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        config, share = base / "config", base / "share"
        config.mkdir()
        (config / "engine.toml").write_text(f'repos = []\ntime_zone = "UTC"\nserver_port = 1\nlisten = "127.0.0.1:{self.port}"\n')
        self.env = dict(os.environ, FACTORY_ENGINE_CONFIG_DIR=str(config), FACTORY_ENGINE_HOME=str(share),
                        FACTORY_ENGINE_CONFIG=str(config / "engine.toml"), FACTORY_ENGINE_STATE=str(base / "state"))
        for name, value in (("DESK_TOKEN", config / "desk.token"), ("SOURCE", share / "source")):
            patch = mock.patch.object(install, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        # The source checkout: its `factory engine upgrade` outlasts the desk's restart, then ends well.
        checkout = base / "factory"
        factory = checkout / "home" / "bin" / "factory"
        factory.parent.mkdir(parents=True)
        factory.write_text('#!/bin/sh\necho "upgrade started"\nsleep 3\necho "still here after the restart"\n')
        factory.chmod(0o755)
        git("init", "-q", "-b", "main", str(checkout), cwd=base)
        for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
            git("config", key, value, cwd=checkout)
        git("add", ".", cwd=checkout)
        git("commit", "-qm", "init", cwd=checkout)
        (share / "builds" / "b1").mkdir(parents=True)
        (share / "builds" / "b1" / "COMMIT").write_text("0ld\n")
        (share / "current").write_text("b1")
        (share / "source").write_text(f"{checkout}\n")
        (share / "deploy-source.toml").write_text('from = "checkout"\n')  # this one is about a person's checkout
        self.cookie = ""

    def start_desk(self) -> subprocess.Popen[bytes]:
        desk = subprocess.Popen([sys.executable, "-m", "engine.desk"], env=self.env, start_new_session=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                cwd=Path(__file__).resolve().parents[1])
        self.addCleanup(lambda: (desk.poll() is None and os.killpg(desk.pid, signal.SIGKILL), desk.wait()))
        for _ in range(200):
            if desk_server.probe(self.port, timeout=0.5) == "up":
                return desk
            time.sleep(0.05)
        self.fail("the desk never answered")

    def test_the_upgrade_the_desk_started_outlives_its_restart_and_its_log_shows_after(self):
        self.assertIsNone(install.read_desk_token())
        first = self.start_desk()
        self.assertIsNotNone(install.read_desk_token())  # made at the desk's startup
        self.sign_in()
        status, headers, body = self.post("deploy", confirmed="yes")
        self.assertEqual(status, 303, body)
        location = headers["location"]
        self.assertIn("upgrade started", self.deploy_text(location, "upgrade started"))

        os.killpg(first.pid, signal.SIGTERM)  # what launchd does to the desk's job when the upgrade restarts it
        first.wait(10)
        self.assertNotEqual(desk_server.probe(self.port), "up")
        self.start_desk()
        page = self.deploy_text(location, "<span>Deployed</span>")  # the same cookie: the token did not change
        self.assertIn("still here after the restart", page)
        self.assertIn(f"{ops.EXIT_MARK}0", page)

    def deploy_text(self, location: str, until: str) -> str:
        for _ in range(150):
            status, _, body = self.get(location)
            if status == 200 and until in body:
                return body
            time.sleep(0.1)
        self.fail(f"the deploy page never said {until}")


class EngineReadsTest(unittest.TestCase):
    """What the Desk asks the engine, it asks as readings (engine/readings.py): kept behind the pages, each read to its
    own end. No time of the Desk's own cuts one; a down engine is said by the client itself."""

    def setUp(self) -> None:
        self.desk = Desk(load_settings=lambda: EngineSettings(), github=repos.GitHub(background=False),
                         background=False)
        self.addCleanup(self.desk.close)
        self.asked: list[str] = []

    def on_engine(self, settings: EngineSettings, op: Any, *_: Any) -> Any:
        self.asked.append("heard")
        return ops.Heard("build", "running build's commands", "2026-12-01T00:00:00+00:00", 30)

    def test_what_a_run_was_last_heard_doing_is_a_kept_reading_its_age_counted_to_now(self) -> None:
        from types import SimpleNamespace

        run = SimpleNamespace(id="r-1", ended=None, workflow="flow-r-1")
        with mock.patch.object(self.desk, "on_engine", self.on_engine):
            first = self.desk._heard(EngineSettings(), run)
            again = self.desk._heard(EngineSettings(), run)
        self.assertEqual(self.asked, ["heard"])  # the second look, within its freshness, asks the engine nothing
        self.assertIsNotNone(first)
        self.assertEqual(self.desk.readings.of("run.heard").peek("r-1").value, first)
        assert again is not None and first is not None
        self.assertGreaterEqual(again.seconds, first.seconds)  # kept: its age goes on from when it was read
        self.assertIsNone(self.desk._heard(EngineSettings(), None))

    def test_a_silent_connection_is_let_go_at_the_engines_liveness_bound(self) -> None:
        """A client that stopped sending says nothing to the server: its connection is given back once it has been
        unheard for heartbeat_timeout_seconds, the engine's one liveness bound, and no other time."""
        desk = Desk(load_settings=lambda: EngineSettings(heartbeat_timeout_seconds=1),
                    github=repos.GitHub(background=False), background=False)
        self.addCleanup(desk.close)
        server = make_server(desk, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with socket.create_connection(("127.0.0.1", server.server_port)) as silent:
            silent.sendall(b"GET / HTTP/1.1\r\n")  # and nothing more
            silent.settimeout(30)  # the test's own bound: a server that never lets go fails rather than hangs
            self.assertEqual(silent.recv(1), b"")  # closed by the server

    def test_status_says_a_desk_that_listens_unheard_with_the_bound_it_waited(self) -> None:
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)  # accepts the connection, never answers
        self.addCleanup(listener.close)
        settings = EngineSettings(listen=f"127.0.0.1:{listener.getsockname()[1]}", heartbeat_timeout_seconds=1)
        self.assertIn("unheard for 1 s (heartbeat_timeout_seconds", cli.desk_line(settings))

    def test_an_engine_that_never_answers_ends_at_the_liveness_bound_and_the_page_goes_on(self) -> None:
        """A server that is up with its worker down or stuck keeps the connection alive and never answers: unheard
        for heartbeat_timeout_seconds, the call counts as gone, says which setting ended it, and what the page shows
        says the rest without it (a reading keeps the error, and the next look asks again)."""
        from types import SimpleNamespace

        settings = EngineSettings(heartbeat_timeout_seconds=1)

        async def connected(_: EngineSettings) -> Any:
            return object()

        async def never(*_: Any) -> Any:
            await asyncio.Event().wait()

        with mock.patch.object(self.desk, "_client", connected):
            with self.assertRaisesRegex(TimeoutError, "heartbeat_timeout_seconds"):
                self.desk.on_engine(settings, never)
            with mock.patch.object(self.desk, "_read", never):
                live = self.desk.live(settings)
            self.assertIsNone(live.snap)
            self.assertIn("heartbeat_timeout_seconds", live.error)
            with mock.patch.object(ops, "run_heard", never):
                self.assertIsNone(self.desk._heard(settings, SimpleNamespace(id="r-2")))
            forgotten = self.desk.readings.of("run.heard").peek("r-2")
            self.assertEqual((forgotten.value, forgotten.error), (None, ""))  # the next look asks again

    def test_closing_waits_for_the_engine_loop_to_end(self) -> None:
        self.desk.close()
        self.assertFalse(self.desk._thread.is_alive())
        self.assertTrue(self.desk.loop.is_closed())


if __name__ == "__main__":
    unittest.main()
