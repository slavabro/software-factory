"""A wait on a pull request is heard from the pull request's own event stream (`gh event listen`), not a poll: the step
names what its wait is about (its result's `about`, the PR's url), the run log keeps it beside the wait, the forge
says how to listen to it (none off github.com), and a read of that one PR gives the same events, under the same ids,
as the event reader's poll, so a word heard twice starts nothing twice. Run:
python3 -m unittest discover -s tests -p test_pr_events.py"""

import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import events, flow, runlog  # noqa: E402
from sfactory.merge import cli as merge_cli  # noqa: E402
from sfactory.merge.github import GitHubForge  # noqa: E402
from test_flow import SHOP, Base  # noqa: E402
from test_merge import Check, FakeForge, pr  # noqa: E402
import test_step_waits  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
URL = "https://github.com/acme/app/pull/4"
# A gh that answers each `<command> <subcommand>` from a JSON state file, and writes what it was asked
GH = """#!/usr/bin/env python3
import json, os, sys
state = json.load(open(os.environ["FAKE_GH_STATE"]))
args = sys.argv[1:]
with open(os.environ["FAKE_GH_STATE"] + ".calls", "a") as f:
    f.write(" ".join(args) + "\\n")
print(json.dumps(state.get(" ".join(args[:2]), [])))
"""


def ci_run(id_, conclusion="success", branch="factory/fix", head="h1", attempt=1):
    return {"databaseId": id_, "status": "completed", "conclusion": conclusion, "workflowName": "CI", "headSha": head,
            "headBranch": branch, "url": "r", "attempt": attempt, "updatedAt": "2026-12-01T08:00:00Z"}


def a_pr(state="OPEN", branch="factory/fix", head="h1", **more):
    return {"number": 4, "state": state, "headRefName": branch, "headRefOid": head, "title": "fix", "url": URL,
            "mergedAt": "2026-12-01T09:00:00Z" if state == "MERGED" else None, "updatedAt": "2026-12-01T09:00:00Z",
            **more}


def a_listed_pr(state="OPEN", branch="factory/fix", head="h1"):
    """The same pull request as the REST list the poll reads gives it."""
    return {"number": 4, "state": "open" if state == "OPEN" else "closed", "head": {"ref": branch, "sha": head},
            "title": "fix", "html_url": URL, "merged_at": "2026-12-01T09:00:00Z" if state == "MERGED" else None,
            "updated_at": "2026-12-01T09:00:00Z", "created_at": "2026-12-01T08:00:00Z"}


class ReadOnePullRequest(Base):
    def gh(self, state):
        path = self.base / "gh-state.json"
        path.write_text(json.dumps(state))
        gh = self.base / "gh"
        gh.write_text(GH)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        env = mock.patch.dict(os.environ, {"FAKE_GH_STATE": str(path)})
        env.start()
        self.addCleanup(env.stop)
        return str(gh)

    def calls(self):
        return (self.base / "gh-state.json.calls").read_text().splitlines()

    def test_its_ci_is_the_event_the_poll_would_send_under_the_same_id(self):
        runs = [ci_run(9, "success"), ci_run(8, "failure", attempt=2)]
        gh = self.gh({"pr view": a_pr(), "run list": runs, "pr list": [a_pr()]})
        wanted = set(events.CI_BRANCH)
        heard = events.read_pr(self.base, 4, wanted, gh=gh)
        polled = events.read(self.base, "main", wanted, gh=gh)
        self.assertEqual([(e.name, e.id, e.data) for e in heard], [(e.name, e.id, e.data) for e in polled])
        self.assertEqual([e.id for e in heard], ["ci.branch_passed:9", "ci.branch_failed:8/2"])
        self.assertIn("run list --commit h1", " | ".join(self.calls()))  # only the runs on the PR's own head

    def test_merged_and_closed_are_its_state_as_the_poll_says_it(self):
        for state, name in (("MERGED", "pr.merged"), ("CLOSED", "pr.closed")):
            with self.subTest(state=state):
                gh = self.gh({"pr view": a_pr(state), "api -X": [a_listed_pr(state)]})
                wanted = {"pr.merged", "pr.closed"}
                heard = events.read_pr(self.base, 4, wanted, gh=gh)
                self.assertEqual([(e.name, e.id) for e in heard], [(name, f"{name}:#4")])
                self.assertEqual(heard[0].data["branch"], "factory/fix")  # what a checks wait matches on
                self.assertEqual([(e.id, e.data) for e in heard],
                                 [(e.id, e.data) for e in events.read(self.base, "main", wanted, gh=gh)])

    def test_a_pull_request_merged_after_the_cursor_is_heard_by_the_list_however_far_down_it_is(self):
        # the list is read from where its last read reached to its end: #4, merged since, is far down it, past the
        # 30 a list once held
        others = [{**a_listed_pr(), "number": n, "updated_at": "2026-12-01T09:30:00Z"} for n in range(100, 160)]
        gh = self.gh({"api -X": [*others, a_listed_pr("MERGED")], "pr view": a_pr("MERGED")})
        wanted = {"pr.merged", "pr.closed"}
        heard = events.read(self.base, "main", wanted, gh=gh, since={"pr": "2026-12-01T08:30:00Z"})
        self.assertEqual([e.id for e in heard], ["pr.merged:#4"])
        self.assertFalse(any(c.startswith("pr view") for c in self.calls()))  # no second read of it by its number
        self.assertEqual([(e.id, e.data) for e in heard], [(e.id, e.data) for e in events.read_pr(self.base, 4, wanted, gh=gh)])

    def test_the_pull_requests_runs_wait_on_are_known_by_their_number(self):
        self.assertEqual(events.pr_numbers([URL, "https://github.com/acme/app/pull/12/", "https://x/issues/3", ""]),
                         sorted({int(URL.rsplit("/", 1)[1]), 12}))

    def test_an_open_pull_request_says_nothing_of_its_state(self):
        gh = self.gh({"pr view": a_pr(), "pr list": [a_pr()]})
        self.assertEqual(events.read_pr(self.base, 4, {"pr.merged", "pr.closed"}, gh=gh), [])


class TheForgeSaysHowToListen(unittest.TestCase):
    def test_a_github_com_pull_request_is_listened_to_and_any_other_is_left_to_the_net(self):
        argv = GitHubForge(ROOT).listen(URL)
        self.assertEqual(argv[:3], ["gh", "event", "listen"])
        self.assertEqual(argv[argv.index("--resource") + 1], URL)
        self.assertIn("--follow", argv)
        kinds = argv[argv.index("--event") + 1].split(",")
        self.assertIn("com.github.pull_request.check_suite.status.changed.v1", kinds)
        self.assertIn("com.github.pull_request.state.changed.v1", kinds)
        for other in ("https://ghe.example.com/acme/app/pull/4", "https://gitlab.com/acme/app/-/merge_requests/4"):
            self.assertIsNone(GitHubForge(ROOT).listen(other), other)


class AWaitSaysWhatItIsAbout(test_step_waits.StepWaits):
    """Its step (StepWaits' setUp), not its tests, which are its own module's."""
    test_not_yet_the_step_stays_open_and_the_run_waits_holding_no_place = None
    test_run_again_after_the_event_it_reads_anew_and_ends_with_nothing_holding_the_run = None
    test_a_block_whose_events_are_not_the_catalogs_is_refused = None

    def test_the_wait_keeps_what_it_is_about_and_the_run_log_lists_it_while_it_waits(self):
        script = self.base / "wait.sh"
        script.write_text(f"""if [ "$(cat "$STATE")" = "not yet" ]; then
  printf '{{"summary": "#7 is not settled", "waits": {{"pr": "7"}}, "about": "{URL}"}}' > "$FACTORY_RESULT"
fi
""")
        self.state.write_text("not yet")
        run_id = self.started()
        done = flow.execute(self.p, run_id, "landed")
        self.assertEqual((done["waits"]["about"], done["waits"]["match"]), (URL, {"pr": "7"}))
        self.assertEqual(runlog.waiting(runlog.get(run_id)).about, URL)
        self.assertEqual(runlog.listened(SHOP), {URL})
        self.state.write_text("landed")
        flow.execute(self.p, run_id, "landed")
        self.assertEqual(runlog.listened(SHOP), set())  # the step went on: nothing waits on it

    def test_a_wait_about_nothing_is_listened_to_by_no_one(self):
        self.state.write_text("not yet")
        run_id = self.started()
        self.assertNotIn("about", flow.execute(self.p, run_id, "landed")["waits"])
        self.assertEqual(runlog.listened(SHOP), set())


class ChecksWaitOnThePullRequest(unittest.TestCase):
    def test_checks_say_their_wait_is_about_the_pull_request_and_wake_when_it_closes(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tmp / ".factory.toml").write_text('[ci]\ngate = "CI OK"\n')
        result = tmp / "result.json"
        running = FakeForge(pr(checks=(Check("CI OK", False),)))
        with mock.patch.object(merge_cli, "GitHubForge", lambda *a, **k: running), \
                mock.patch.dict(os.environ, {"FACTORY_RESULT": str(result)}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(merge_cli.main(["checks", "7", "--repo", str(tmp)]), 0)
        said = json.loads(result.read_text())
        self.assertEqual((said["waits"], said["about"]), ({"branch": "topic"}, "https://forge/pull/7"))
        block = tomllib.loads((ROOT / "plugins/factory/sdlc/blocks/ci-checks.toml").read_text())
        self.assertLessEqual({"ci.branch_passed", "ci.branch_failed", "pr.merged", "pr.closed"}, set(block["waits"]))
        catalog = tomllib.loads((ROOT / "plugins/factory/sdlc/catalog.toml").read_text())
        self.assertIn("pr.closed", catalog["events"])
        self.assertIn("pr.closed", events.GITHUB_EVENTS)


if __name__ == "__main__":
    unittest.main()
