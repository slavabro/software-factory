"""CI for every project (sfactory/ci): settings, the routing policy, stuck rules, the pipeline graph, the GitHub Actions
provider against a fake `gh`, the router workflow, and CI control's ticks. Standard library only, no network."""

from __future__ import annotations

import json
from datetime import datetime, timezone
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import config  # noqa: E402
from sfactory import engine as install  # noqa: E402
from sfactory.ci import cli, control, github, graph, policy, providers, view, write  # noqa: E402
from sfactory.ui import fmt  # noqa: E402
from sfactory.ci.model import Health, Job, Kind, Pipeline, Runner, Snapshot, State, queue  # noqa: E402
from sfactory.ci.providers import Provider  # noqa: E402
from sfactory.ci.settings import CiSettings, CiSettingsError, hosted, parse, pool  # noqa: E402

NOW = 1_800_000_000.0
FO = {"provider": "github-actions", "order": ["pool", "hosted"], "gate": "CI OK", "fail_over_minutes": 40,
      "targets": {"pool": {"kind": "pool", "label": "app-ci"},
                  "hosted": {"kind": "hosted", "light": "ubuntu-slim", "heavy": "ubuntu-latest"}}}


def settings(**over) -> CiSettings:
    return parse({**FO, **over}, "f.toml", "App")


def job(name="j", state=State.PASSED, created=NOW - 600, started=NOW - 590, finished=NOW - 500, labels=(), **kw):
    return Job(id=name, name=name, state=state, created=created, started=started, finished=finished,
               labels=tuple(labels), **kw)


def pipe(pid="1", state=State.PASSED, jobs=(), workflow="Tests", branch="main", created=NOW - 700, **kw):
    return Pipeline(id=pid, workflow=workflow, state=state, branch=branch, commit="abc", event="push", title="t",
                    created=created, updated=NOW - 100, jobs=tuple(jobs), **kw)


POOL = ("self-hosted", "app-ci")


class RefusalHold(unittest.TestCase):
    """A billing refusal is a state: the target is refused from the run that showed it until a run there starts, a
    person sets the order, or `[ci] refused_retry_minutes` passes and it is tried once (GitHub says nothing when a
    limit is raised or a billing cycle resets)."""

    RETRY = 180 * 60

    def hold(self, refused, started, held, seen, now):
        from sfactory.ci import policy
        from sfactory.ci.model import Health
        health = {"hosted": Health("hosted", True, "GitHub reports Actions: operational"), "pool": Health("pool", True, "ok")}
        return policy.hold_refused(health, refused, started, held, seen, now, self.RETRY)

    def test_a_refusal_holds_with_no_started_run_and_says_when_it_is_tried_again(self):
        import time
        health, held, seen = self.hold({"hosted": 900.0}, {}, {}, {}, 1000.0)
        self.assertTrue(health["hosted"].refused)
        self.assertFalse(health["hosted"].ok)
        self.assertTrue(health["pool"].ok)
        later, held, seen = self.hold({"hosted": 900.0}, {}, held, seen, 1000.0 + 20 * 60)  # its evidence unchanged
        self.assertFalse(later["hosted"].ok)
        self.assertIn(f"tries there again at {time.strftime('%H:%M', time.localtime(1000.0 + self.RETRY))}",
                      later["hosted"].why)
        self.assertIn("or now if you set the order", later["hosted"].why)
        gone, held, seen = self.hold({}, {}, held, seen, 1000.0 + 21 * 60)  # the refused runs aged out: still held
        self.assertFalse(gone["hosted"].ok)

    def test_a_run_there_that_starts_clears_it(self):
        _, held, seen = self.hold({"hosted": 900.0}, {}, {}, {}, 1000.0)
        health, held, seen = self.hold({"hosted": 900.0}, {"hosted": 950.0}, held, seen, 1100.0)
        self.assertTrue(health["hosted"].ok)
        self.assertEqual(held, {})
        again, held, _ = self.hold({"hosted": 900.0}, {"hosted": 950.0}, held, seen, 1200.0)
        self.assertTrue(again["hosted"].ok)  # the refusal it already counted does not hold it again

    def test_it_is_tried_once_after_the_setting_and_a_new_refusal_holds_it_again(self):
        _, held, seen = self.hold({"hosted": 900.0}, {}, {}, {}, 1000.0)
        trial, held, seen = self.hold({"hosted": 900.0}, {}, held, seen, 1000.0 + self.RETRY)
        self.assertTrue(trial["hosted"].ok)  # one trial: CI may go back
        refused, held, seen = self.hold({"hosted": 1000.0 + self.RETRY + 30}, {}, held, seen, 1000.0 + self.RETRY + 60)
        self.assertFalse(refused["hosted"].ok)  # refused again: held from now


class SettingsTest(unittest.TestCase):
    def test_without_ci_a_project_runs_on_hosted_runners(self):
        s = parse(None, "f.toml", "x")
        self.assertEqual(s.order, ("hosted",))
        self.assertEqual(s.targets["hosted"].light, ("ubuntu-slim",))
        self.assertFalse(s.declared)

    def test_a_pool_and_hosted_in_order(self):
        s = settings()
        self.assertEqual(s.order, ("pool", "hosted"))
        self.assertEqual(s.targets["pool"].runs_on("heavy"), list(POOL))
        self.assertEqual(s.targets["hosted"].runs_on("heavy"), "ubuntu-latest")
        self.assertEqual((s.gate, s.fail_over_minutes, s.stall_minutes), ("CI OK", 40, 10))

    def test_a_pool_label_defaults_from_the_repo_name(self):
        s = parse({"targets": {"pool": {"kind": "pool"}}, "order": ["pool"]}, "f.toml", "My Repo")
        self.assertEqual(s.targets["pool"].label, "my-repo-ci")

    def test_every_mistake_names_the_file_and_the_key(self):
        cases = [
            ({"colour": 1}, "unknown key ci.colour"),
            ({"provider": "jenkins"}, "ci.provider must be one of"),
            ({"order": ["gpu"]}, "no target gpu"),
            ({"order": ["pool", "pool"]}, "names a target twice"),
            ({"order": []}, "names no target"),
            ({"targets": {"pool": {"kind": "farm"}}, "order": ["pool"]}, "kind must be one of"),
            ({"targets": {"pool": {"kind": "pool", "label": "self-hosted"}}, "order": ["pool"]}, "label"),
            ({"targets": {"pool": {"kind": "pool", "light": "x"}}, "order": ["pool"]}, "light is not a key of a pool"),
            ({"targets": {"Big": {"kind": "hosted"}}, "order": ["Big"]}, "lowercase"),
            ({"targets": {"a": {"kind": "pool", "label": "l"}, "b": {"kind": "pool", "label": "l"}}, "order": ["a"]},
             "already has the label"),
            ({"stall_minutes": 0}, "stall_minutes"),
            ({"refused_retry_minutes": 0}, "refused_retry_minutes"),
            ({"listed_hours": "a day"}, "listed_hours"),
            ({"fail_over_minutes": True}, "fail_over_minutes"),
        ]
        for raw, words in cases:
            with self.subTest(raw=raw), self.assertRaises(CiSettingsError) as caught:
                parse({**FO, **raw}, "f.toml", "x")
            self.assertIn("f.toml", str(caught.exception))
            self.assertIn(words, str(caught.exception))

    def test_factory_toml_carries_ci(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["git", "init", "-q", d], check=True)
            subprocess.run(["git", "remote", "add", "origin", "git@github.com:acme/App.git"], cwd=d, check=True)
            Path(d, ".factory.toml").write_text('[ci]\norder = ["pool", "hosted"]\n'
                                                '[ci.targets.pool]\nkind = "pool"\n[ci.targets.hosted]\nkind = "hosted"\n')
            cfg = config.load(Path(d))
            self.assertEqual(cfg.ci.targets["pool"].label, "app-ci")
            Path(d, ".factory.toml").write_text("[ci]\norder = [\"nowhere\"]\n")
            with self.assertRaises(config.ConfigError):
                config.load(Path(d))

    def test_every_provider_name_has_a_class(self):
        self.assertEqual(set(providers.PROVIDERS), set(providers.providers()))


def up(name, why="ok"):
    return Health(name, True, why)


def down(name, why="down"):
    return Health(name, False, why)


class ChooseTest(unittest.TestCase):
    ORDER = ("pool", "hosted")

    def test_the_first_healthy_target_when_none_is_set(self):
        d = policy.choose(self.ORDER, {"pool": up("pool"), "hosted": up("hosted")}, "", None, NOW, 600)
        self.assertEqual((d.target, d.moved), ("pool", True))
        d = policy.choose(self.ORDER, {"pool": down("pool"), "hosted": up("hosted")}, "", None, NOW, 600)
        self.assertEqual(d.target, "hosted")

    def test_a_target_in_use_that_goes_down_keeps_ci_for_the_fail_over_time(self):
        h = {"pool": down("pool", "no runner online"), "hosted": up("hosted")}
        stay = policy.choose(self.ORDER, h, "pool", NOW - 300, NOW, 600)
        self.assertEqual((stay.target, stay.moved), ("pool", False))
        self.assertIn("moves in about 5 min", stay.why)
        move = policy.choose(self.ORDER, h, "pool", NOW - 601, NOW, 600)
        self.assertEqual((move.target, move.moved), ("hosted", True))
        self.assertIn("no runner online", move.why)

    def test_a_target_the_ci_system_refuses_loses_ci_at_once_not_after_the_grace(self):
        order = ("hosted", "pool")
        h = {"hosted": Health("hosted", False, "GitHub refused 5 runs on billing", refused=True), "pool": up("pool")}
        move = policy.choose(order, h, "hosted", NOW - 60, NOW, 2400)  # down a minute, a 40-minute grace
        self.assertEqual((move.target, move.moved), ("pool", True))
        wait = policy.choose(order, {"hosted": down("hosted", "an outage"), "pool": up("pool")}, "hosted", NOW - 60, NOW, 2400)
        self.assertEqual((wait.target, wait.moved), ("hosted", False))  # a blip still waits its grace
        none = policy.choose(order, {"hosted": h["hosted"], "pool": down("pool")}, "hosted", NOW - 60, NOW, 2400)
        self.assertEqual((none.target, none.moved), ("hosted", False))  # nowhere healthy to go: jobs wait

    def test_ci_moves_back_to_an_earlier_target_at_once(self):
        d = policy.choose(self.ORDER, {"pool": up("pool"), "hosted": up("hosted")}, "hosted", None, NOW, 600)
        self.assertEqual((d.target, d.moved), ("pool", True))
        d = policy.choose(self.ORDER, {"pool": up("pool"), "hosted": down("hosted")}, "hosted", NOW, NOW, 600)
        self.assertEqual((d.target, d.moved), ("pool", True))

    def test_with_nothing_healthy_ci_stays_and_jobs_wait(self):
        d = policy.choose(self.ORDER, {"pool": down("pool"), "hosted": down("hosted")}, "pool", NOW - 9999, NOW, 600)
        self.assertEqual((d.target, d.moved), ("pool", False))
        self.assertIn("jobs wait", d.why)

    def test_a_target_dropped_from_the_order_is_left(self):
        d = policy.choose(("hosted",), {"pool": up("pool"), "hosted": up("hosted")}, "pool", None, NOW, 600)
        self.assertEqual((d.target, d.moved), ("hosted", True))


class SuiteRunTest(unittest.TestCase):
    """A sharded suite as a run shows it: its shards, the slowest against the budget, and whether the shards were proven whole."""

    CHECK = "Engine (Temporal workflows)"

    def run_of(self, shard_seconds, ceiling=3, verify=State.PASSED, budget=90):
        suites = {"engine": {"check": self.CHECK, "budget_seconds": budget, "max_shards": ceiling}}
        cfg = settings(suites=suites)
        jobs = [job(f"{self.CHECK} / plan", started=NOW - 600, finished=NOW - 570)]
        jobs += [job(f"{self.CHECK} / shard ({k})", started=NOW - 560, finished=NOW - 560 + sec)
                 for k, sec in enumerate(shard_seconds, 1)]
        if verify is not None:
            jobs.append(job(f"{self.CHECK} / verify", state=verify, started=NOW - 400, finished=NOW - 360))
        return view.build(pipe(jobs=jobs), cfg, ()).suites

    def test_a_suite_is_its_shards_the_slowest_against_the_budget_and_the_proof(self):
        [run] = self.run_of([70, 66, 88])
        self.assertEqual((run.name, run.shards, run.slowest, run.proof, run.over), ("engine", 3, 88.0, State.PASSED, False))
        self.assertEqual(run.finding, "")
        self.assertIn("3 shards, slowest 1 min 28 s of a 1 min 30 s budget, every unit ran once", run.says)

    def test_a_finding_only_when_only_a_person_can_help_over_budget_with_every_shard_the_ceiling_allows(self):
        [over] = self.run_of([200, 80, 70], ceiling=3)
        self.assertTrue(over.over)
        self.assertIn("raise max_shards in [ci.suites.engine]", over.finding)
        [room] = self.run_of([200, 80], ceiling=3)  # over budget, but the next run plans more shards by itself
        self.assertTrue(room.over)
        self.assertEqual(room.finding, "")
        [noise] = self.run_of([100, 90, 80], ceiling=3)  # a tenth over is the machines' noise, not a finding
        self.assertFalse(noise.over)

    def test_a_shard_set_that_was_not_proven_whole_is_said_so(self):
        [bad] = self.run_of([60, 60], verify=State.FAILED)
        self.assertIn("NOT the suite", bad.says)
        [none] = self.run_of([60, 60], verify=None)
        self.assertNotIn("every unit", none.says)

    def test_a_run_without_the_suites_jobs_shows_none_and_the_summary_carries_them(self):
        cfg = settings(suites={"engine": {"check": self.CHECK}})
        self.assertEqual(view.build(pipe(jobs=[job("Tests")]), cfg, ()).suites, [])
        v = view.build(pipe(jobs=[job(f"{self.CHECK} / shard (1)"), job(f"{self.CHECK} / verify")]), cfg, ())
        out = control.view_summary(v, "", NOW)
        self.assertEqual([(r["name"], r["shards"], r["proof"]) for r in out["suites"]], [("engine", 1, "passed")])
        self.assertIn("suite engine: 1 shard", cli.pipeline_text(v, "", NOW))


class StuckTest(unittest.TestCase):
    T = settings().targets
    H = {"pool": up("pool"), "hosted": up("hosted")}

    def queued(self, labels, waited=900):
        return job("Tests", State.QUEUED, created=NOW - waited, started=None, finished=None, labels=labels)

    def test_a_job_left_on_a_target_ci_moved_from_is_rescued(self):
        p = pipe(state=State.QUEUED, jobs=[self.queued(POOL)])
        found = policy.stuck([p], self.T, self.H, "hosted", NOW, 600)
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].rescue)
        self.assertIn("where CI no longer runs", found[0].why)
        self.assertEqual(policy.rescues(found, [p]), [p])
        rerun = replace(p, attempt=2)  # a re-run stuck again: once for each cause, it is a person's
        self.assertEqual(policy.rescues(policy.stuck([rerun], self.T, self.H, "hosted", NOW, 600), [rerun]), [])

    def test_a_job_waiting_for_a_down_target_in_use_is_stuck_but_not_rescued(self):
        p = pipe(state=State.QUEUED, jobs=[self.queued(POOL)])
        found = policy.stuck([p], self.T, {**self.H, "pool": down("pool", "no runner online")}, "pool", NOW, 600)
        self.assertFalse(found[0].rescue)
        self.assertIn("no runner online", found[0].why)

    def test_a_short_wait_is_not_stuck(self):
        p = pipe(state=State.QUEUED, jobs=[self.queued(POOL, waited=60)])
        self.assertEqual(policy.stuck([p], self.T, self.H, "hosted", NOW, 600), [])

    def test_labels_no_target_carries(self):
        p = pipe(state=State.QUEUED, jobs=[self.queued(("self-hosted", "old-pool"))])
        found = policy.stuck([p], self.T, self.H, "pool", NOW, 600)
        self.assertIn("no target", found[0].why)

    def test_a_refused_run_is_rescued_once_ci_runs_elsewhere_and_only_the_newest(self):
        refused = job("Tests", State.FAILED, labels=("ubuntu-latest",), refused="spending limit")
        old = pipe("1", State.FAILED, [refused], created=NOW - 900)
        new = pipe("2", State.FAILED, [refused], created=NOW - 300)
        found = policy.stuck([new, old], self.T, self.H, "pool", NOW, 600)
        self.assertTrue(all(s.rescue for s in found))
        self.assertEqual([p.id for p in policy.rescues(found, [new, old])], ["2"])
        still = policy.stuck([new], self.T, self.H, "hosted", NOW, 600)
        self.assertFalse(still[0].rescue)


class GraphTest(unittest.TestCase):
    """A job made ready after one of the stage before it finished may need it: a new stage. One made ready while the
    whole stage was still going can't: the same stage. No tolerance in seconds."""

    def test_jobs_ready_together_are_one_stage_and_the_gate_stands_alone(self):
        def ran(name, at, took):
            return job(name, created=NOW + at, started=NOW + at + 1, finished=NOW + at + took)
        jobs = [ran("pick", 0, 10), ran("sdlc", 11, 30), ran("skills", 40, 5),  # skills ready late, sdlc still going
                ran("db", 47, 20), ran("py", 47, 30), ran("CI OK", 103, 2)]
        st = graph.stages(jobs, gate="CI OK")
        self.assertEqual([[j.name for j in s.jobs] for s in st], [["pick"], ["sdlc", "skills"], ["db", "py"], ["CI OK"]])
        self.assertEqual([s.gate for s in st], [False, False, False, True])

    def test_a_job_ready_the_moment_one_before_it_finished_starts_a_stage_and_one_still_waiting_has_none_after(self):
        a = job("a", created=NOW, started=NOW + 1, finished=NOW + 5)
        b = job("b", created=NOW + 5, started=None, finished=None, state=State.QUEUED)  # ready as a finished
        c = job("c", created=NOW + 6, started=None, finished=None, state=State.QUEUED)  # b still waits: b's stage
        self.assertEqual([[j.name for j in s.jobs] for s in graph.stages([c, a, b])], [["a"], ["b", "c"]])

    def test_a_recorded_sharded_run_reads_as_its_four_stages(self):
        recorded = json.loads((Path(__file__).parent / "fixtures" / "ci" / "sharded-run-jobs.json").read_text())
        p = github.GitHubActions(Path("."), settings(), run=FakeGh(gh_routes(), set()), status=lambda: "operational")
        jobs = [p._job(j) for j in recorded["jobs"]]
        st = [[j.name.split(" / ")[-1] for j in s.jobs] for s in graph.stages(jobs)]
        self.assertEqual(st[0], ["Pick runner"])
        self.assertEqual(sorted(st[1]), ["Runtime (Temporal core)", "Tests + self-check", "plan"])
        self.assertEqual(sorted(st[2]), [f"shard ({n})" for n in range(1, 7)])
        self.assertEqual(st[3], ["verify"])
        self.assertEqual(len(st), 4)

    def test_a_stage_reads_as_its_worst_job(self):
        self.assertEqual(graph.rollup([State.PASSED, State.FAILED, State.RUNNING]), State.FAILED)
        self.assertEqual(graph.rollup([State.PASSED, State.SKIPPED]), State.PASSED)
        self.assertEqual(graph.rollup([State.SKIPPED]), State.SKIPPED)

    def test_wait_and_time_of_a_job(self):
        j = job(created=NOW - 100, started=NOW - 40, finished=NOW - 10)
        self.assertEqual((j.waited(NOW), j.took(NOW)), (60, 30))
        q = job(state=State.QUEUED, created=NOW - 100, started=None, finished=None)
        self.assertEqual((q.waited(NOW), q.took(NOW)), (100, None))
        self.assertIsNone(job(state=State.SKIPPED).took(NOW))


class FakeGh:
    """`gh api` answers by path and method; records every change."""

    def __init__(self, routes: dict, missing: set[str] = frozenset()):
        self.routes, self.missing, self.calls = routes, set(missing), []

    def __call__(self, cmd, **kw):
        assert cmd[:3] == ["gh", "api", "-X"], cmd
        method, path = cmd[3], cmd[4]
        fields = dict(cmd[i + 1].split("=", 1) for i, a in enumerate(cmd) if a == "-f")
        self.calls.append((method, path, fields))
        name = path.rsplit("/", 1)[-1]
        if method in ("PATCH", "DELETE", "GET") and name in self.missing:
            return subprocess.CompletedProcess(cmd, 1, "", "gh: Not Found (HTTP 404)")
        for (m, prefix), answer in sorted(self.routes.items(), key=lambda r: -len(r[0][1])):  # the closest route
            if m == method and path.startswith(prefix):
                out = answer(path) if callable(answer) else answer
                return subprocess.CompletedProcess(cmd, 0, json.dumps(out) if out is not None else "", "")
        if method != "GET":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 1, "", f"no route {path}")

    def changes(self):
        return [c for c in self.calls if c[0] != "GET"]


RUNS = {"workflow_runs": [
    {"id": 7, "name": "Tests", "status": "completed", "conclusion": "failure", "head_branch": "main",
     "head_sha": "abc123", "event": "push", "display_title": "Merge #200", "created_at": "2027-01-15T08:00:00Z",
     "run_started_at": "2027-01-15T08:00:00Z", "updated_at": "2027-01-15T08:02:00Z", "html_url": "u", "run_attempt": 1},
    {"id": 6, "name": "Tests", "status": "queued", "conclusion": None, "head_branch": "pr", "head_sha": "def",
     "event": "pull_request", "display_title": "x", "created_at": "2027-01-15T07:00:00Z",
     "updated_at": "2027-01-15T07:00:00Z", "html_url": "u", "run_attempt": 1}]}
JOBS = {"jobs": [
    {"id": 70, "name": "Pick runner", "status": "completed", "conclusion": "success", "created_at": "2027-01-15T08:00:01Z",
     "started_at": "2027-01-15T08:00:03Z", "completed_at": "2027-01-15T08:00:12Z", "labels": ["ubuntu-slim"],
     "runner_id": 5, "runner_name": "GitHub Actions 1", "steps": [{}]},
    {"id": 71, "name": "Tests", "status": "completed", "conclusion": "failure", "created_at": "2027-01-15T08:00:13Z",
     "started_at": "2027-01-15T08:00:13Z", "completed_at": "2027-01-15T08:00:13Z", "labels": ["ubuntu-latest"],
     "runner_id": 0, "runner_name": None, "steps": []}]}
RUNNERS = {"runners": [
    {"name": "minipc-1", "status": "online", "busy": True, "labels": [{"name": "self-hosted"}, {"name": "app-ci"}]},
    {"name": "minipc-2", "status": "offline", "busy": False, "labels": [{"name": "self-hosted"}, {"name": "app-ci"}]}]}


def gh_routes(over=None):
    routes = {
        ("GET", "repos/{owner}/{repo}/actions/runs?"): RUNS,
        ("GET", "repos/{owner}/{repo}/actions/runs/7/jobs"): JOBS,
        ("GET", "repos/{owner}/{repo}/actions/runs/6/jobs"): {"jobs": []},
        ("GET", "repos/{owner}/{repo}/check-runs/71/annotations"): [
            {"message": "The job was not started because your spending limit needs to be increased."}],
        ("GET", "repos/{owner}/{repo}/actions/runners"): RUNNERS,
        ("GET", "repos/{owner}/{repo}/actions/variables"): {"variables": []},
    }
    routes.update(over or {})
    return routes


class GitHubTest(unittest.TestCase):
    def setUp(self):
        github._finished.clear()

    def provider(self, routes=None, status="operational", missing=()):
        fake = FakeGh(routes or gh_routes(), set(missing))
        return github.GitHubActions(Path("."), settings(), run=fake, status=lambda: status, sleep=lambda s: None), fake

    def test_runs_jobs_and_runners_read_into_the_model(self):
        p, _ = self.provider()
        runs = p.pipelines(NOW)
        self.assertEqual([(r.id, r.state) for r in runs], [("7", State.FAILED), ("6", State.QUEUED)])
        jobs = p.jobs(runs[0])
        self.assertEqual([j.state for j in jobs], [State.PASSED, State.FAILED])
        self.assertEqual(jobs[0].runner, "GitHub Actions 1")
        self.assertIn("spending limit", jobs[1].refused)
        self.assertEqual(jobs[0].waited(0), 2.0)
        self.assertEqual([(r.name, r.online, r.busy) for r in p.runners()], [("minipc-1", True, True),
                                                                             ("minipc-2", False, False)])

    def test_one_run_is_read_by_its_id_and_a_gone_one_is_none(self):
        p, fake = self.provider(gh_routes({("GET", "repos/{owner}/{repo}/actions/runs/7"): RUNS["workflow_runs"][0]}),
                                missing={"404"})
        self.assertEqual((p.pipeline("7").id, p.pipeline("7").state), ("7", State.FAILED))
        self.assertEqual(fake.calls[0][1], "repos/{owner}/{repo}/actions/runs/7")
        self.assertIsNone(p.pipeline("404"))  # GitHub says it is not there

    def test_the_runs_asked_for_are_read_page_by_page_to_the_last(self):
        one = dict(RUNS["workflow_runs"][0])
        pages = {1: [{**one, "id": n} for n in range(100)], 2: [{**one, "id": n} for n in range(100, 130)]}

        def page(path):
            return {"workflow_runs": pages[int(path.rsplit("page=", 1)[1])]}
        p, fake = self.provider(gh_routes({("GET", "repos/{owner}/{repo}/actions/runs?head_sha=abc123&"): page}))
        got = p.pipelines_where(commit="abc123")
        self.assertEqual(len(got), 130)
        self.assertEqual([c[1] for c in fake.calls], [
            "repos/{owner}/{repo}/actions/runs?head_sha=abc123&per_page=100&page=1",
            "repos/{owner}/{repo}/actions/runs?head_sha=abc123&per_page=100&page=2"])

    def test_runs_of_a_branch_since_a_time_ask_github_for_just_those(self):
        p, fake = self.provider(gh_routes({("GET", "repos/{owner}/{repo}/actions/runs?branch="): RUNS}))
        p.pipelines_where(branch="main", since=NOW)
        stamp = datetime.fromtimestamp(NOW, timezone.utc).strftime("%Y-%m-%dT%H%%3A%M%%3A%SZ")
        self.assertEqual(fake.calls[0][1], f"repos/{{owner}}/{{repo}}/actions/runs?branch=main&created=%3E%3D{stamp}"
                                           "&per_page=100&page=1")

    def test_the_runs_now_are_every_unfinished_one_and_every_one_since_the_oldest_of_those(self):
        old = {**RUNS["workflow_runs"][1], "id": 5, "created_at": "2027-01-01T07:00:00Z"}  # queued for two weeks

        def runs(path):
            if "status=queued" in path:
                return {"workflow_runs": [old]}
            return {"workflow_runs": [] if "status=" in path else RUNS["workflow_runs"]}
        p, fake = self.provider(gh_routes({("GET", "repos/{owner}/{repo}/actions/runs?"): runs}))
        got = p.pipelines(NOW)
        self.assertEqual([r.id for r in got], ["7", "6", "5"])
        asked = [c[1] for c in fake.calls]
        self.assertTrue(any("created=%3E%3D2027-01-01T07%3A00%3A00Z" in a for a in asked), asked)  # from the oldest going
        self.assertTrue(all(any(f"status={s}" in a for a in asked) for s in github.UNFINISHED))

    def test_a_finished_runs_jobs_are_read_once(self):
        p, fake = self.provider()
        run = p.pipelines(NOW)[0]
        p.jobs(run)
        again, fake2 = self.provider()
        again.jobs(run)
        self.assertFalse(any("runs/7/jobs" in c[1] for c in fake2.calls))

    def test_lists_are_read_to_the_last_page_routing_runners_and_jobs_alike(self):
        many = [{"name": f"OTHER_{n}", "value": "x"} for n in range(100)]
        pages = {1: many, 2: [{"name": github.VAR_TARGET, "value": "pool"}]}
        runner = RUNNERS["runners"][0]
        runners = {1: [{**runner, "name": f"r{n}"} for n in range(100)], 2: [{**runner, "name": "last"}]}

        def page(of, key):
            return lambda path: {key: of[int(path.rsplit("page=", 1)[1])]}
        p, _ = self.provider(gh_routes({("GET", "repos/{owner}/{repo}/actions/variables"): page(pages, "variables"),
                                        ("GET", "repos/{owner}/{repo}/actions/runners"): page(runners, "runners")}))
        self.assertEqual(p.live()["target"], "pool")  # past GitHub's first page of variables
        self.assertEqual(len(p.runners()), 101)

    def test_kept_jobs_are_those_of_the_runs_the_last_list_read_shows(self):
        p, _ = self.provider()
        run = p.pipelines(NOW)[0]
        p.jobs(run)
        github._finished[(".", "gone", 1)] = ()  # a run no list shows any more
        self.provider()[0].pipelines(NOW)  # the next list read: what it shows is what is worth keeping
        self.assertEqual(sorted(k[1] for k in github._finished), ["7"])

    def test_a_pool_is_healthy_while_a_runner_of_its_label_is_online(self):
        p, _ = self.provider()
        s = settings()
        h = p.health(s.targets["pool"], p.runners(), NOW)
        self.assertTrue(h.ok)
        self.assertEqual((h.online, h.busy), (1, 1))
        h = p.health(s.targets["pool"], [Runner("m", False, False, POOL)], NOW)
        self.assertFalse(h.ok)
        self.assertIn("none of its 1 runners is online", h.why)
        self.assertIn("no runner with the label", p.health(s.targets["pool"], [], NOW).why)

    def test_hosted_is_down_in_an_actions_outage_and_its_status_is_read_once_a_pass(self):
        p, _ = self.provider(status="major_outage")
        self.assertFalse(p.health(settings().targets["hosted"], [], NOW).ok)
        asked: list[int] = []
        fake = FakeGh(gh_routes(), set())
        p = github.GitHubActions(Path("."), settings(), run=fake, status=lambda: asked.append(1) or "operational")
        for _ in range(3):
            self.assertTrue(p.health(settings().targets["hosted"], [], NOW).ok)  # a refusal is CI control's state
        self.assertEqual(len(asked), 1)  # one provider is one pass: the status page read once, not kept a time

    def test_routing_writes_the_labels_then_the_name_and_only_what_changed(self):
        live = {"variables": [{"name": "FACTORY_CI_LIGHT", "value": '["self-hosted","app-ci"]'}]}
        p, fake = self.provider(gh_routes({("GET", "repos/{owner}/{repo}/actions/variables"): live}),
                                missing={"FACTORY_CI_HEAVY", "FACTORY_CI_TARGET"})
        p.route(settings().targets["pool"])
        changes = [(m, path.rsplit("/", 1)[-1], f.get("value")) for m, path, f in fake.changes()]
        self.assertEqual(changes, [
            ("PATCH", "FACTORY_CI_HEAVY", '["self-hosted","app-ci"]'),
            ("POST", "variables", '["self-hosted","app-ci"]'),
            ("PATCH", "FACTORY_CI_TARGET", "pool"), ("POST", "variables", "pool")])

    def test_a_live_order_is_set_and_cleared(self):
        p, fake = self.provider(missing={"FACTORY_CI_ORDER"})
        p.set_order(("hosted", "pool"))
        p.set_order(None)  # absent already: nothing to clear, no error
        self.assertEqual([c[0] for c in fake.changes()], ["PATCH", "POST", "DELETE"])

    def test_the_failed_jobs_log_is_read_whole_and_an_unreadable_one_says_why(self):
        asked = []

        def run(answer):
            def go(cmd, **kw):
                asked.append(cmd)
                if isinstance(answer, Exception):
                    raise answer
                return subprocess.CompletedProcess(cmd, *answer)
            return github.GitHubActions(Path("."), settings(), run=go)
        self.assertEqual(run((0, "one\ntwo\nthree\n", "")).failed_log("7"), "one\ntwo\nthree\n")
        self.assertEqual(asked, [["gh", "run", "view", "7", "--log-failed"]])
        self.assertEqual(run((0, "", "")).failed_log("7"), "")
        for answer in ((1, "", "log not found"), subprocess.TimeoutExpired("gh", 120), FileNotFoundError("no gh")):
            with self.subTest(str(answer)), self.assertRaisesRegex(providers.ProviderError, "gh run view failed: "):
                run(answer).failed_log("7")

    def test_a_rerun_cancels_a_run_still_waiting_first(self):
        states = iter(["queued", "in_progress", "completed"])
        routes = gh_routes({("GET", "repos/{owner}/{repo}/actions/runs/6"): lambda _: {"status": next(states)}})
        p, fake = self.provider(routes)
        p.rerun(pipe("6"))
        self.assertEqual([path.rsplit("/", 1)[-1] for m, path, _ in fake.changes()], ["cancel", "rerun"])


class RouterTest(unittest.TestCase):
    def files(self, s=None, **extra):
        s = s or settings()
        return {github.ROUTER_PATH: github.render_router(s),
                ".github/workflows/test.yml": "jobs:\n  runner:\n    uses: ./" + github.ROUTER_PATH + "\n"
                "  t:\n    runs-on: ${{ fromJSON(needs.runner.outputs.heavy) }}\n", **extra}

    def test_the_router_keeps_forks_off_the_pool_and_falls_back_to_the_first_target(self):
        text = github.render_router(settings())
        self.assertIn("github.event.pull_request.head.repo.full_name != github.repository", text)
        self.assertIn("vars.FACTORY_CI_LIGHT || '[\"self-hosted\",\"app-ci\"]'", text)
        self.assertIn("'\"ubuntu-slim\"'", text)  # a fork's runner
        self.assertIn("name: Pick runner", text)  # the check name deployers and gates already know
        self.assertNotIn("${{ vars", text.split("run: |")[1])  # values reach the shell through env, never inline

    def test_a_project_that_follows_the_router_has_no_problems(self):
        self.assertEqual(github.router_problems(settings(), self.files()), [])

    def test_what_keeps_jobs_from_moving_is_named(self):
        edited = self.files()
        edited[github.ROUTER_PATH] += "# edited\n"
        self.assertIn("differs", github.router_problems(settings(), edited)[0])
        missing = self.files()
        del missing[github.ROUTER_PATH]
        self.assertIn("missing", github.router_problems(settings(), missing)[0])
        fixed = self.files(**{".github/workflows/x.yml": "jobs:\n  a:\n    # runs-on: ubuntu-latest\n"
                                                         "    runs-on: ubuntu-latest\n"})
        problems = github.router_problems(settings(), fixed)
        self.assertEqual(len(problems), 1)
        self.assertIn("x.yml:4 names its runner itself", problems[0])
        handed = self.files(**{".github/workflows/r.yml": "    runs-on: ${{ fromJSON(inputs.runs-on) }}\n"})
        self.assertEqual(github.router_problems(settings(), handed), [])

    def test_ci_that_never_runs_on_the_lanes_branches_is_named(self):
        on = lambda block: {".github/workflows/ci.yml": f"name: CI\non:\n{block}jobs: {{}}\n"}  # noqa: E731
        runs = ("  push:\n    branches: [main, 'lane/**']  # the lane\n", "  push:\n    branches:\n      - main\n"
                "      - \"lane/**\"\n", "  pull_request:\n  push:\n")
        for block in runs:
            with self.subTest(block=block):
                self.assertEqual(github.branch_problems(on(block), "lane/7"), [])
        self.assertEqual(github.branch_problems({"a.yml": "on: [push, pull_request]\n"}, "lane/7"), [])
        for block in ("  push:\n    branches: [main]\n", "  pull_request:\n", "  push:\n    branches: ['lane/*/x']\n"):
            with self.subTest(block=block):
                self.assertIn("'lane/**'", github.branch_problems(on(block), "lane/7")[0])

    def test_this_repos_ci_runs_on_the_lanes_branches(self):
        root = Path(__file__).resolve().parents[1]
        files = {p.name: p.read_text() for p in (root / ".github" / "workflows").glob("*.yml")}
        from sfactory.merge import lane
        self.assertEqual(github.branch_problems(files, f"{lane.BRANCH}12"), [])

    def test_a_pull_requests_superseded_runs_are_cancelled_and_a_pushs_never_are(self):
        """Every workflow a pull request starts carries the factory's concurrency: a new push cancels that pull
        request's older runs, and a push (the default branch, the lane's candidates) is its own group, never cancelled.
        The reusable workflows the factory writes set none: their callers' group covers them."""
        bare = {".github/workflows/ci.yml": "name: CI\non:\n  pull_request:\n  push:\n    branches: [main]\njobs: {}\n"}
        [problem] = github.concurrency_problems(bare)
        self.assertIn("ci.yml runs on pull requests", problem)
        self.assertIn(github.CONCURRENCY, problem)  # what to add, word for word
        given = {".github/workflows/ci.yml": "name: CI\non:\n  pull_request:\n" + github.CONCURRENCY + "jobs: {}\n"}
        self.assertEqual(github.concurrency_problems(given), [])
        pushes = {".github/workflows/main.yml": "on:\n  push:\n    branches: [main]\njobs: {}\n",
                  ".github/workflows/short.yml": "on: [push]\njobs: {}\n"}
        self.assertEqual(github.concurrency_problems(pushes), [])  # no pull request starts them: nothing to cancel
        self.assertEqual(len(github.concurrency_problems({"a.yml": "on: [push, pull_request]\njobs: {}\n"})), 1)
        # a pull request is its own group; a push is its branch's (one going, the newest waiting), never cancelled
        self.assertIn("group: ${{ github.workflow }}-${{ github.event_name == 'pull_request' && format('pr-{0}', "
                      "github.event.pull_request.number) || github.ref }}", github.CONCURRENCY)
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", github.CONCURRENCY)
        old = ("concurrency:\n  group: ${{ github.workflow }}-${{ github.event_name == 'pull_request' && format('pr-{0}', "
               "github.event.pull_request.number) || github.run_id }}\n"
               "  cancel-in-progress: ${{ github.event_name == 'pull_request' }}\n")
        [problem] = github.concurrency_problems({".github/workflows/ci.yml": "on:\n  pull_request:\n" + old + "jobs: {}\n"})
        self.assertIn(github.CONCURRENCY, problem)  # a repo with the old block is told the new one, word for word
        for text in (github.render_router(settings()), github.render_suite()):
            self.assertNotIn("concurrency", text)
        written = {**self.files(), github.SUITE_PATH: github.render_suite()}
        self.assertEqual([p for p in github.concurrency_problems(written) if "factory-ci-" in p], [])

    def test_this_repos_pull_request_runs_cancel_their_superseded_ones(self):
        root = Path(__file__).resolve().parents[1]
        files = {str(p.relative_to(root)): p.read_text() for p in (root / ".github" / "workflows").glob("*.yml")}
        self.assertEqual(github.concurrency_problems(files), [])

    def test_a_pool_only_project_still_sends_forks_to_hosted_runners(self):
        s = parse({"order": ["pool"], "targets": {"pool": {"kind": "pool", "label": "p"}}}, "f", "x")
        text = github.render_router(s)
        self.assertIn("LIGHT='\"ubuntu-slim\"'", text)


class FakeProvider(Provider):
    name = "fake"

    def __init__(self, s: CiSettings, health: dict[str, bool], pipelines=(), live=None, problems=()):
        super().__init__(Path("."), s)
        self._health, self._pipelines, self._problems = dict(health), list(pipelines), list(problems)
        self.state = dict(live or {"order": "", "target": "", "light": "", "heavy": ""})
        self.reran: list[str] = []

    def pipelines(self, since):
        unfinished = [p for p in self._pipelines if not p.state.finished]
        start = min([since, *(p.created or 0.0 for p in unfinished)])
        return [replace(p, jobs=None) for p in self._pipelines if not p.state.finished or (p.created or 0.0) >= start]

    def pipeline(self, pipeline_id):
        return next((replace(p, jobs=None) for p in self._pipelines if p.id == pipeline_id), None)

    def pipelines_where(self, commit="", branch="", since=None, failed=False, enough=None):
        return [replace(p, jobs=None) for p in self._pipelines
                if (not commit or p.commit == commit) and (not branch or p.branch == branch)
                and (since is None or (p.created or 0) >= since) and (not failed or p.state is State.FAILED)]

    def jobs(self, p):
        return next(x.jobs for x in self._pipelines if x.id == p.id)

    def runners(self):
        return []

    def health(self, target, runners, now):
        return Health(target.name, self._health[target.name], "up" if self._health[target.name] else "no runner online")

    def live(self):
        return dict(self.state)

    def routes_to(self, live, target):
        return github.GitHubActions.routes_to(self, live, target)  # type: ignore[arg-type]

    def route(self, target):
        self.state.update(target=target.name, light=github.runs_on_json(target, "light"),
                          heavy=github.runs_on_json(target, "heavy"))

    def set_order(self, order):
        self.state["order"] = ",".join(order) if order else ""

    def rerun(self, p):
        self.reran.append(p.id)

    def failed_log(self, pipeline_id):
        return ""

    def plumbing(self):
        return ("Pick runner",)

    def router_files(self):
        return {}

    def router_problems(self, files):
        return list(self._problems)

    def ci_files(self, ref):
        return {}

    def configured(self):
        return True


class FailedLogsTest(unittest.TestCase):
    def test_a_commits_failed_pipelines_hand_back_their_logs_under_their_names(self):
        class Logged(FakeProvider):
            def failed_log(self, pipeline_id):
                return f"log of {pipeline_id}"

        p = Logged(settings(), {}, pipelines=[
            pipe("1", State.FAILED, workflow="Tests", url="https://ci/1"), pipe("2", State.PASSED, workflow="Lint"),
            pipe("3", State.FAILED, workflow="Engine"), replace(pipe("4", State.FAILED), commit="other")])
        self.assertEqual(p.failed_logs("abc", 50), "Tests (https://ci/1):\nlog of 1\n\nEngine (3):\nlog of 3")
        self.assertEqual(p.failed_logs("nothing-failed", 50), "")

    def test_a_long_failed_log_is_its_excerpt_naming_the_run_where_the_whole_is(self):
        class Logged(FakeProvider):
            def failed_log(self, pipeline_id):
                return "\n".join(["FAILED tests/test_a.py::test_x - boom", *(f"n{i}" for i in range(99))])

        p = Logged(settings(), {}, pipelines=[pipe("1", State.FAILED, workflow="Tests", url="https://ci/1")])
        got = p.failed_logs("abc", 3).splitlines()
        self.assertEqual(got[:3], ["Tests (https://ci/1):", "(3 of 100 lines: the 1 that name a failure, then the "
                                   "last 2; whole: https://ci/1)", "FAILED tests/test_a.py::test_x - boom"])
        self.assertEqual(got[3:], ["…", "n97", "n98"])


class ControlTest(unittest.TestCase):
    def refused_on_hosted(self, retry: int = 30):
        s = settings(order=["hosted", "pool"], refused_retry_minutes=retry)
        self.proj = control.Project(Path("."), "acme/App", s, "main")
        p = FakeProvider(s, {"pool": True, "hosted": True})
        control.tick(Path("."), p, NOW)
        self.assertEqual(p.state["target"], "hosted")
        no = job("Tests", State.FAILED, created=NOW + 30, started=None, finished=NOW + 31, labels=("ubuntu-latest",),
                 refused="the spending limit")
        p._pipelines.append(pipe("r1", State.FAILED, [no], created=NOW + 30))  # GitHub refuses its jobs: billing
        self.assertIn("CI now runs on pool", control.tick(Path("."), p, NOW + 60)[0])  # at once, no grace
        return p

    def test_a_refused_target_holds_with_no_started_run_then_is_tried_once_after_the_setting(self):
        p = self.refused_on_hosted(retry=30)
        p._pipelines = [replace(x, jobs=()) if x.id == "r1" else x for x in p._pipelines]  # its runs rescued or gone
        self.assertEqual(control.tick(Path("."), p, NOW + 20 * 60), [])  # CI stays where it works
        self.assertEqual(p.state["target"], "pool")
        self.assertIn("tries there again at", control.snapshot(Path("."), p, NOW + 20 * 60).health["hosted"].why)
        control.tick(Path("."), p, NOW + 60 + 30 * 60)  # the setting's wait is over: one trial
        self.assertEqual(p.state["target"], "hosted")

    def test_a_person_setting_the_order_clears_a_refusal(self):
        p = self.refused_on_hosted(retry=600)
        control.use(Path("."), ["hosted", "pool"], "desk", p, NOW + 120)  # e.g. after raising the spending limit
        self.assertEqual(p.state["target"], "hosted")

    def test_a_run_that_starts_on_the_refused_target_clears_it(self):
        p = self.refused_on_hosted(retry=600)
        ran = job("Tests", State.PASSED, created=NOW + 200, started=NOW + 201, finished=NOW + 260,
                  labels=("ubuntu-latest",), runner="GitHub Actions 3")
        p._pipelines.append(pipe("r2", State.PASSED, [ran], created=NOW + 200))  # a person re-ran it there: it ran
        control.tick(Path("."), p, NOW + 300)
        self.assertEqual(p.state["target"], "hosted")

    def setUp(self):
        self.state = tempfile.mkdtemp()
        os.environ["FACTORY_ENGINE_STATE"] = self.state
        self.addCleanup(os.environ.__setitem__, "FACTORY_ENGINE_STATE", isolation.STATE)  # back to the tests' own
        self.proj = control.Project(Path("."), "acme/App", settings(), "main")
        patcher = mock.patch.object(control, "project", lambda root: self.proj)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_finished_runs_jobs_are_asked_once_and_held_for_the_records_window(self):
        day = 86400

        def ran(pid: str, created: float) -> Pipeline:
            return pipe(pid, jobs=[job("Tests", created=created, started=created + 2, finished=created + 42)],
                        created=created)

        class Counted(FakeProvider):
            asked: list[str] = []

            def jobs(self, p):
                self.asked.append(p.id)
                return super().jobs(p)

        kept = install.Shared().retention_days
        history = [ran(f"h{i}", NOW - (i + 1) * day) for i in range(4)]
        p = Counted(settings(), {"pool": True, "hosted": True},
                    pipelines=[ran("old", NOW - (kept + 1) * day), *history, ran("now", NOW)])
        control.update_memory("acme/App", lambda m: {**m, control.HELD: {"gone": {"at": NOW - (kept + 2) * day,
                                                                                  "jobs": []}}})
        _, v = control.pipeline(Path("."), "now", p)
        assert v is not None and v.checks()[0].usual is not None
        self.assertEqual(sorted(p.asked), ["h0", "h1", "h2", "h3", "now"])  # the old run is past the window: unread
        self.assertEqual(v.checks()[0].usual.median, 40)
        control.tick(Path("."), p, NOW)  # a tick writes the memory too, and keeps what a view held
        p.asked.clear()
        control.pipeline(Path("."), "now", p)
        self.assertEqual(p.asked, ["now"])  # every earlier run's jobs are held: only the run viewed is asked
        self.assertEqual(sorted(control.read_memory("acme/App")[control.HELD]), ["h0", "h1", "h2", "h3"])  # gone: let go

    def test_the_first_tick_routes_to_the_first_healthy_target_and_says_why(self):
        p = FakeProvider(settings(), {"pool": True, "hosted": True})
        report = control.tick(Path("."), p, NOW)
        self.assertEqual(p.state["target"], "pool")
        self.assertIn("CI now runs on pool", report[0])
        self.assertEqual(control.tick(Path("."), p, NOW + 60), [])  # nothing changed: nothing said, nothing written
        self.assertEqual(control.moves("acme/App")[0]["to"], "pool")

    def test_a_pool_that_stays_down_hands_ci_to_hosted_after_the_fail_over_time_and_gets_it_back(self):
        p = FakeProvider(settings(), {"pool": True, "hosted": True})
        control.tick(Path("."), p, NOW)
        p._health["pool"] = False
        self.assertEqual(control.tick(Path("."), p, NOW + 60), [])
        self.assertEqual(p.state["target"], "pool")
        control.tick(Path("."), p, NOW + 60 + 40 * 60)
        self.assertEqual(p.state["target"], "hosted")
        p._health["pool"] = True
        control.tick(Path("."), p, NOW + 60 + 41 * 60)
        self.assertEqual(p.state["target"], "pool")
        self.assertEqual([m["to"] for m in control.moves("acme/App")], ["pool", "hosted", "pool"])

    def test_a_live_order_takes_effect_at_once_and_default_returns_to_the_file(self):
        p = FakeProvider(settings(), {"pool": True, "hosted": True})
        control.tick(Path("."), p, NOW)
        said = control.use(Path("."), ["hosted", "pool"], "desk", p, NOW + 5)
        self.assertEqual((p.state["order"], p.state["target"]), ("hosted,pool", "hosted"))
        self.assertIn("order: hosted → pool", said[0])
        control.use(Path("."), None, "desk", p, NOW + 10)
        self.assertEqual((p.state["order"], p.state["target"]), ("", "pool"))
        with self.assertRaises(CiSettingsError):
            control.use(Path("."), ["gpu"], "desk", p, NOW)
        whos = [m.get("who") for m in control.moves("acme/App") if "order" in m]
        self.assertEqual(whos, ["desk", "desk"])

    def test_stuck_runs_are_rescued_only_where_the_jobs_follow_the_router(self):
        queued = job("Tests", State.QUEUED, created=NOW - 900, started=None, finished=None, labels=POOL)
        stuck = pipe("9", State.QUEUED, [queued])
        live = {"order": "hosted", "target": "", "light": "", "heavy": ""}
        p = FakeProvider(settings(), {"pool": True, "hosted": True}, [stuck], live)
        report = control.tick(Path("."), p, NOW)
        self.assertEqual(p.reran, ["9"])
        self.assertTrue(any("re-ran Tests" in line for line in report))
        q = FakeProvider(settings(), {"pool": True, "hosted": True}, [stuck], dict(live), problems=["no router"])
        control.tick(Path("."), q, NOW)
        self.assertEqual(q.reran, [])

    def test_a_stuck_run_behind_many_newer_ones_is_still_seen_and_rescued(self):
        queued = job("Tests", State.QUEUED, created=NOW - 900, started=None, finished=None, labels=POOL)
        newer = [pipe(f"n{n}", State.PASSED, [job()], workflow=f"Other {n}", created=NOW - n) for n in range(1, 31)]
        old = pipe("9", State.QUEUED, [queued], created=NOW - 3 * 86400)  # far older than any window, still queued
        live = {"order": "hosted", "target": "", "light": "", "heavy": ""}
        p = FakeProvider(settings(), {"pool": True, "hosted": True}, [*newer, old], live)
        snap = control.snapshot(Path("."), p, NOW)
        self.assertEqual(len(snap.pipelines), 31)  # every one since the oldest still going, none cut at a count
        self.assertIsNotNone(next(x for x in snap.pipelines if x.id == "9").jobs)  # its jobs read: what stuck reads
        control.tick(Path("."), p, NOW)
        self.assertEqual(p.reran, ["9"])

    def test_a_snapshot_marks_rescued_only_what_the_next_tick_re_runs(self):
        refused = job("Tests", State.FAILED, labels=("ubuntu-latest",), refused="spending limit")
        young, spent = pipe("1", State.FAILED, [refused]), pipe("2", State.FAILED, [refused], branch="b", attempt=2)
        live = {"order": "", "target": "pool", "light": "", "heavy": ""}
        snap = control.snapshot(Path("."), FakeProvider(settings(), {"pool": True, "hosted": False}, [young, spent],
                                                         live), NOW)
        self.assertEqual({s.pipeline.id: s.rescue for s in snap.stuck}, {"1": True, "2": False})
        data = control.summary(snap, NOW)["stuck"][0]
        self.assertEqual((data["commit"], data["refused"]), ("abc", "spending limit"))

    def test_a_snapshot_has_health_stuck_and_moves(self):
        queued = job("Tests", State.QUEUED, created=NOW - 900, started=None, finished=None, labels=POOL)
        p = FakeProvider(settings(), {"pool": False, "hosted": True}, [pipe("9", State.QUEUED, [queued])],
                         {"order": "", "target": "pool", "light": "", "heavy": ""})
        snap = control.snapshot(Path("."), p, NOW)
        self.assertEqual((snap.current, snap.order, snap.order_source), ("pool", ("pool", "hosted"), "file"))
        self.assertFalse(snap.health["pool"].ok)
        self.assertEqual(len(snap.stuck), 1)
        text = cli.status_text(snap, NOW)
        self.assertIn("✕ down: no runner online", text)
        self.assertIn("! Stuck", text)
        data = control.summary(snap, NOW)
        self.assertEqual(data["pipelines"][0]["stages"][0]["checks"][0]["state"], "queued")
        self.assertEqual(data["superseded"], [])
        bare = {".github/workflows/ci.yml": "on:\n  pull_request:\njobs: {}\n"}
        with mock.patch.object(FakeProvider, "ci_files", lambda self, ref: bare), \
                mock.patch.object(FakeProvider, "concurrency_problems",
                                  lambda self, files: github.concurrency_problems(files), create=True):
            snap = control.snapshot(Path("."), p, NOW)
        self.assertIn("ci.yml runs on pull requests", snap.superseded[0])  # the Desk, the API and status show it
        self.assertIn("superseded   ✕ .github/workflows/ci.yml runs on pull requests", cli.status_text(snap, NOW))
        self.assertEqual(len(control.summary(snap, NOW)["superseded"]), 1)

    def test_an_unusable_live_order_is_reported_and_the_file_order_holds(self):
        order, source, note = control.order_in_force(settings(), {"order": "gpu,pool"})
        self.assertEqual((order, source), (("pool", "hosted"), "file"))
        self.assertIn("not usable", note)


class ViewTest(unittest.TestCase):
    """What a pipeline means: plumbing folded, stages named, a matrix as one check, usual times."""

    def jobs(self, engine_313=600.0):
        t = NOW - 1000
        return [job("Pick runner", created=t, started=t + 2, finished=t + 9),
                job("Tests (3.11)", created=t + 10, started=t + 12, finished=t + 40),
                job("Tests (3.13)", created=t + 10, started=t + 12, finished=t + 42),
                job("Engine (3.11)", created=t + 10, started=t + 12, finished=t + 110),
                job("Engine (3.13)", created=t + 11, started=t + 12, finished=t + 12 + engine_313),
                job("Full (manual)", State.SKIPPED, created=t + 10, started=t + 10, finished=t + 10),
                job("CI OK", created=t + 700, started=t + 701, finished=t + 710)]

    def test_plumbing_is_folded_a_matrix_is_one_check_and_the_gate_stands_apart(self):
        v = view.build(pipe(jobs=self.jobs()), settings(), ("Pick runner",))
        self.assertEqual([j.name for j in v.plumbing], ["Pick runner"])
        self.assertEqual([(s.name, s.gate) for s in v.stages], [("Engine and Tests", False), ("Gate", True)])
        engine = next(c for c in v.checks() if c.name == "Engine")
        self.assertEqual([x.label for x in engine.variants], ["3.11", "3.13"])
        self.assertEqual(engine.took(NOW), 600)  # its slowest variant
        self.assertEqual([c.name for c in v.skipped], ["Full (manual)"])  # a lone job, not a matrix
        self.assertEqual(v.slowest(NOW).name, "Engine")

    def test_a_lone_job_named_with_brackets_is_not_a_matrix_and_a_plumbing_workflow_folds_whole(self):
        jobs = [job("Full Integration Tests (manual)", created=NOW - 900), job("Tests (3.11)", created=NOW - 900),
                job("Tests (3.13)", created=NOW - 900)]
        v = view.build(pipe(jobs=jobs), settings(), ("Pick runner",))
        self.assertEqual(sorted(c.name for c in v.checks()), ["Full Integration Tests (manual)", "Tests"])
        retry = view.build(pipe(workflow="CI retry", jobs=[job("Re-run the jobs the runner ended")]),
                           settings(plumbing=["CI retry"]), ("Pick runner",))
        self.assertEqual((retry.stages, len(retry.plumbing)), ([], 1))
        with self.assertRaises(CiSettingsError):
            settings(stages=[{"name": "A", "jobs": ["x"]}, {"name": " A ", "jobs": ["y"]}])

    def test_the_project_names_its_stages_and_says_what_a_check_proves(self):
        s = settings(stages=[{"name": "Lint and unit", "jobs": ["Tests*"]}],
                     checks={"Engine*": "the engine's workflows pass"}, plumbing=["CI retry"])
        v = view.build(pipe(jobs=self.jobs()), s, ("Pick runner",))
        self.assertEqual([st.name for st in v.stages], ["Lint and unit", "Engine", "Gate"])
        self.assertEqual(next(c for c in v.checks() if c.name == "Engine").proves, "the engine's workflows pass")
        with self.assertRaises(CiSettingsError):
            settings(stages=[{"name": "A", "jobs": ["x"]}, {"name": "A", "jobs": ["y"]}])

    def test_usual_times_come_from_earlier_passing_runs_and_slow_is_said(self):
        history = [pipe(f"h{i}", jobs=self.jobs(engine_313=100.0 + i), created=NOW - 5000 - i) for i in range(4)]
        v = view.build(pipe(jobs=self.jobs()), settings(), ("Pick runner",), history)
        engine = next(c for c in v.checks() if c.name == "Engine")
        assert engine.usual is not None
        self.assertEqual(engine.usual.median, 101.5)
        self.assertEqual(fmt.against(engine.took(NOW), engine.usual), ("usual 1 min 42 s", True))  # 600 s: far outside
        self.assertEqual(view.build(pipe(jobs=self.jobs()), settings(), ("Pick runner",), history[:3]).checks()[0].usual,
                         None)  # fewer than four: no usual

    def test_a_wait_for_a_runner_is_marked_only_past_how_long_that_check_usually_waits(self):
        def ran(waited: float, pid: str = "1") -> Pipeline:
            t = NOW - 1000
            return pipe(pid, jobs=[job("Tests", created=t, started=t + waited, finished=t + waited + 30)],
                        created=NOW - 5000 - len(pid))
        history = [ran(w, f"h{w}") for w in (2.0, 3.0, 4.0, 3.0, 2.0)]
        v = view.build(ran(5.0), settings(), (), history)
        tests = v.checks()[0]
        self.assertFalse(tests.waited_long(NOW))  # 5 s against waits of 2 to 4 s: within how they stray
        self.assertTrue(view.build(ran(60.0), settings(), (), history).checks()[0].waited_long(NOW))
        self.assertFalse(view.build(ran(60.0), settings(), (), history[:3]).checks()[0].waited_long(NOW))  # no usual
        assert v.usual_wait is not None
        self.assertEqual(v.usual_wait.median, 3.0)

    def test_the_verdict_is_the_decision(self):
        ok = view.build(pipe(jobs=self.jobs()), settings(), ("Pick runner",))
        self.assertTrue(view.verdict(ok, "CI OK", NOW).startswith("CI OK passed: all 4 checks passed in"))
        bad = self.jobs()
        bad[4] = replace(bad[4], state=State.FAILED)
        failed = view.build(pipe(state=State.FAILED, jobs=bad), settings(), ("Pick runner",))
        self.assertEqual(view.verdict(failed, "CI OK", NOW), "Failed: Engine (3.13); 1 other check passed.")


FO_TOML = """[repo]

[ci]
# where CI runs
order = ["pool", "hosted"]   # the free pool first
gate = "CI OK"
fail_over_minutes = 40       # an image rebuild takes up to 30 minutes

[ci.targets.pool]
kind = "pool"
label = "app-ci"    # the pool manager's label

[ci.targets.hosted]
kind = "hosted"

[[ci.stages]]
name = "Checks"
jobs = ["SDLC"]

[ci.checks]
"SDLC" = "the flows are valid"

[upgrade]
max_prs = 3
"""


class WriteTest(unittest.TestCase):
    """[ci] changed from a form: validated by the reader every run uses, written back with nothing else touched."""

    def test_a_change_rewrites_only_its_line_and_keeps_its_comment(self):
        new, after, rows = write.apply(FO_TOML, "App", {"fail_over_minutes": "30"})
        self.assertEqual(rows, [("Fail over after (minutes)", "40", "30")])
        changed = [(a, b) for a, b in zip(FO_TOML.splitlines(), new.splitlines()) if a != b]
        self.assertEqual(changed, [("fail_over_minutes = 40       # an image rebuild takes up to 30 minutes",
                                    "fail_over_minutes = 30  # an image rebuild takes up to 30 minutes")])
        self.assertIn("[upgrade]\nmax_prs = 3", new)  # the rest of the file as it was
        self.assertEqual(after.fail_over_minutes, 30)

    def test_the_refused_retry_and_the_runs_listed_are_set_from_the_form_like_the_others(self):
        new, after, rows = write.apply(FO_TOML, "App", {"refused_retry_minutes": "90", "listed_hours": "48"})
        self.assertEqual((after.refused_retry_minutes, after.listed_hours), (90, 48))
        self.assertEqual(rows, [("Try a refused target again after (minutes)", str(CiSettings.refused_retry_minutes),
                                 "90"), ("Finished runs listed (hours)", str(CiSettings.listed_hours), "48")])
        self.assertIn("refused_retry_minutes = 90", new)
        self.assertEqual(write.to_fields(after)["listed_hours"], "48")

    def test_the_form_as_shown_changes_nothing(self):
        before = parse(__import__("tomllib").loads(FO_TOML)["ci"], "f", "App")
        new, _, rows = write.apply(FO_TOML, "App", write.to_fields(before))
        self.assertEqual((new, rows), (FO_TOML, []))

    def test_stages_and_checks_are_lines_and_each_change_is_its_own_row(self):
        fields = {"stages": "Checks: SDLC, skills / *\nTests: *Tests",
                  "checks": "SDLC = the flows and the CI setup are valid\n*Tests = every tier passes",
                  "plumbing": "CI retry"}
        new, after, rows = write.apply(FO_TOML, "App", fields)
        self.assertEqual(after.stages, (("Checks", ("SDLC", "skills / *")), ("Tests", ("*Tests",))))
        self.assertEqual([r[0] for r in rows], ["Plumbing", "Stage “Checks”", "Stage “Tests”", "What “SDLC” proves",
                                                "What “*Tests” proves"])
        self.assertIn('"*Tests" = "every tier passes"', new)

    def test_a_form_the_reader_refuses_writes_nothing(self):
        for fields, words in (({"order": "pool, gpu"}, "no target gpu"), ({"stall_minutes": "soon"}, "whole number"),
                              ({"stages": "no colon here"}, "Name: job"), ({"checks": "SDLC proves it"}, "job = what"),
                              ({"target.pool.colour": "x"}, "no such setting")):
            with self.subTest(fields=fields), self.assertRaises(CiSettingsError) as caught:
                write.apply(FO_TOML, "App", fields)
            self.assertIn(words, str(caught.exception))

    def test_the_suites_and_the_provider_survive_and_change_through_the_form(self):
        """[ci.suites] is no field of the form: a change to the form keeps it as read; the provider is a field."""
        suite = '[ci.suites.engine]\ncheck = "Engine"\nkind = "unittest"\nworkdir = "engine"\n\n'
        text = FO_TOML.replace("[upgrade]", suite + "[upgrade]", 1)
        before = __import__("tomllib").loads(text)["ci"]["suites"]
        new, _, rows = write.apply(text, "App", {"fail_over_minutes": "30", "provider": "github-actions"})
        self.assertEqual(__import__("tomllib").loads(new)["ci"]["suites"], before)
        self.assertEqual([r[0] for r in rows], ["Fail over after (minutes)"])  # the provider was that already
        with self.assertRaisesRegex(CiSettingsError, "provider: one of github-actions"):
            write.apply(text, "App", {"provider": "jenkins"})

    def test_a_project_without_ci_gets_its_table(self):
        new, after, rows = write.apply('', "x", {"stall_minutes": "15"})
        self.assertIn("[ci]", new)
        self.assertEqual(after.stall_minutes, 15)
        self.assertEqual(rows, [("Stuck after (minutes)", "10", "15")])


class FmtTest(unittest.TestCase):
    def test_figures_read_one_way_everywhere(self):
        self.assertEqual([fmt.usd(x) for x in (0, 0.004, 4.5, 3954.2, None)], ["$0", "<$0.01", "$4.50", "$3,954", "—"])
        self.assertEqual([fmt.duration(x) for x in (0.4, 45, 118, 1500, 7500, None)],
                         ["<1 s", "45 s", "1 min 58 s", "25 min", "2 h 05 min", "—"])
        self.assertEqual([fmt.tokens(x) for x in (950, 21_500_000, 9_840_000_000)], ["950", "21.5M", "9.84B"])
        self.assertEqual((fmt.plural(1, "step"), fmt.plural(2, "step"), fmt.plural(2, "entry", "entries")),
                         ("1 step", "2 steps", "2 entries"))
        self.assertEqual((fmt.share(1, 300), fmt.share(0, 0), fmt.share(61, 100)), ("<1%", "—", "61%"))


class QueueTest(unittest.TestCase):
    def test_it_counts_each_job_waiting_for_a_runner_and_the_longest_wait_across_projects(self):
        waits = pipe("1", State.QUEUED, [job("a", State.QUEUED, created=NOW - 240, started=None, finished=None),
                                         job("b", State.PASSED)])
        unread = Pipeline("2", "Lint", State.QUEUED, "main", "abc", "push", "t", NOW - 900, None)  # its jobs not read
        going = pipe("3", State.RUNNING, [job("c", State.RUNNING, finished=None)])
        one = Snapshot("a", "github", (), "", "", True, pipelines=(waits, going),
                       health={"pool": Health("pool", True, "", online=3, busy=1)})
        other = Snapshot("b", "github", (), "", "", True, pipelines=(unread,))
        q = queue([one, other], NOW)
        self.assertEqual((q.waiting, q.longest, q.running, q.stuck, q.free, q.online), (2, 900.0, 1, 0, 2, 3))
        self.assertEqual(queue([], NOW).longest, None)

    def test_a_runs_wait_is_its_longest_jobs(self):
        p = pipe(jobs=[job("a", created=NOW - 600, started=NOW - 590), job("b", created=NOW - 600, started=NOW - 480)])
        self.assertEqual(p.waited(NOW), 120.0)
        self.assertEqual(pipe(jobs=[]).waited(NOW), 0.0)


class PoolAndHostedTargetsTest(unittest.TestCase):
    def test_targets_say_what_a_job_asks_for(self):
        self.assertEqual(pool("x").runs_on("light"), ["self-hosted", "x"])
        self.assertEqual(hosted().runs_on("light"), "ubuntu-slim")
        self.assertEqual(pool("x").kind, Kind.POOL)
        self.assertEqual(policy.target_of(job(labels=("ubuntu-latest",)), settings().targets), "hosted")


if __name__ == "__main__":
    unittest.main()
