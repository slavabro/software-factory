"""The engine's rescue (engine/rescue.py): a repo merged ahead of the engine is one delivery cannot read, so the engine
ships itself to it, once and only safely, or says the one reason it does not. Every reason is a typed value with its
facts, kept by the delivery feed as its verdict and shown on the Desk's "engine is older" finding; none is silent.
Nothing here needs a Temporal server or GitHub: the client's reads and the check runs are stubbed."""

from __future__ import annotations

import asyncio
import html
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from engine import feeds, ops, rescue, schedules
from engine.desk import pages
from engine.factory import deploy_releases, enginedeploy, enginesource, install
from engine.factory import merge_github, merge_settings
from engine.models import MACHINE
from engine.rescue import Reason, Verdict
from engine.settings import EngineSettings
from tests.repo_fixture import git, make_repo

NEWER, RUNNING = "b" * 40, "a" * 40
GATE, PLUMBING = "CI OK", ("CI retry",)


def ours(gate: str = GATE, plumbing: tuple[str, ...] = PLUMBING) -> install.SourceRead:
    """What the deploy source's code says of a repo's CI, as it comes through JSON (`merge_settings.ci_fields`)."""
    return install.SourceRead({"gate_check": gate, "non_gating": list(plumbing)})


def check(name: str, conclusion: str) -> Any:
    from sfactory.merge.model import Check
    return Check(name, True, conclusion, "2026-12-25T09:00:00+00:00")


class Facts(unittest.TestCase):
    """The state `judge` reads, each fact a field a test changes: which repo is refused, the deploy source, the running
    build, CI on the source's commits, the deploys tried, the history."""

    def setUp(self):
        self.started: list[str] = []
        self.logged: list[Any] = []
        self.refreshed = 0
        self.tried: list[Any] = []
        self.behind = True
        self.level = False
        self.head: str | None = NEWER
        self.ci = [mock.Mock(version=NEWER, ci="passed"), mock.Mock(version=RUNNING, ci="passed")]
        self.descends = True
        self.policies: list[Any] = []
        self.own = schedules.Committed(Path("/clone"), "x/y", "origin/main", problem=schedules.behind("a key it predates"),
                                       source_ci=ours())
        case = self

        class Source:
            root = Path("/clone")

            def refresh(self_) -> None:
                case.refreshed += 1

            def head(self_) -> str | None:
                return case.head

            def branch(self_) -> str:
                return "main"

        def desired(settings: Any) -> Any:
            want = schedules.Wanted()
            if case.level:
                return want
            if case.behind:
                want.unreadable["/r"] = ("x/y", schedules.behind("a key it predates"))
            else:
                want.unreadable["/r"] = ("x/y", schedules.Problem("settings", "refused", "bad", "fix it"))
            return want

        def merges(root: Any, branch: Any, policy: Any, running: Any = ()) -> Any:
            case.policies.append(policy)
            return case.ci

        def start(state: Any, commit: Any = None, wait: float = 0.0) -> Any:
            case.started.append(commit)
            return mock.Mock(deploy_id="20261216T200000Z", meta={"source": "~/clone", "commit": RUNNING})

        patches = [
            mock.patch.object(schedules, "desired", desired),
            mock.patch.object(schedules, "read_committed", lambda root: case.own),
            mock.patch.object(install, "deploy_source", lambda cfg=None: Source()),
            mock.patch.object(install, "current_build", lambda: "b1"),
            mock.patch.object(install, "build_commit", lambda build: RUNNING),
            mock.patch.object(deploy_releases, "merges", merges),
            mock.patch.object(enginedeploy, "newest", lambda state: iter(case.tried)),
            mock.patch.object(enginedeploy, "start", start),
            mock.patch.object(ops, "log_action", lambda *a: case.logged.append(a)),
            mock.patch.object(enginesource, "git", lambda root, *a, **k: mock.Mock(returncode=0 if case.descends else 1)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.settings = EngineSettings(state=Path(tempfile.mkdtemp()), repos=("/r",))

    def judged(self, reason: Reason, *facts: str) -> Verdict:
        """`judge` returns `reason` with each fact in its words; only `shipping` starts a deploy; the verdict's line is
        what the Desk's "engine is older" finding then says."""
        verdict = rescue.judge(self.settings)
        self.assertIs(verdict.reason, reason, verdict)
        for fact in facts:
            self.assertIn(fact, verdict.detail)
        self.assertEqual(bool(self.started), reason is Reason.SHIPPING, self.started)
        self.on_the_desk(verdict)
        return verdict

    def snapshot(self, verdict: str, problem: schedules.Problem, news: str = "") -> ops.EngineSnapshot:
        """`ops.snapshot` with one repo that has `problem` and the delivery feed's last read having held `verdict`
        (`FeedResult.verdict`), its message being the verdict and then `news`."""
        async def none(client: Any) -> list[Any]:
            return []

        async def views(client: Any, settings: Any) -> list[feeds.FeedView]:
            said = "; ".join(x for x in (verdict, news) if x)
            return [feeds.FeedView("delivery", MACHINE, "", 60, 600, True, said, 1, None, False, "", verdict)]
        with mock.patch.object(ops, "schedule_views", none), mock.patch.object(ops, "builds", none), \
                mock.patch.object(ops, "feed_views", views), mock.patch.object(ops, "_departments", lambda: ()), \
                mock.patch.object(ops, "_repo_view", lambda settings, entry, by_id, known: ops.RepoView(
                    entry, entry, "x/y", problem)):
            return asyncio.run(ops.snapshot(None, self.settings))  # type: ignore[arg-type]

    def on_the_desk(self, verdict: Verdict) -> None:
        (repo,) = self.snapshot(verdict.line, schedules.behind("a key it predates")).repos
        assert repo.problem is not None
        if verdict.reason is Reason.LEVEL:
            self.assertEqual(repo.problem, schedules.behind("a key it predates"))  # nothing is ahead: nothing added
            return
        self.assertIn(verdict.line, repo.problem.detail)
        self.assertIn(verdict.line, repo.problem.fix)
        self.assertIn(html.escape(verdict.line), pages.problem_html(repo.problem))  # the engine page says it


class ReasonTest(Facts):
    """One test per reason (`test_reason_<value>`): each cause returns its reason with its facts, and the Desk says it."""

    def test_every_reason_has_its_test(self):
        missing = [r.value for r in Reason if not hasattr(self, f"test_reason_{r.value}")]
        self.assertEqual(missing, [], "a reason with no test: add test_reason_<value>")

    def test_reason_level(self):
        self.level = True
        verdict = self.judged(Reason.LEVEL)
        self.assertEqual((verdict.line, self.refreshed), ("", 0))  # the usual case says nothing and fetches nothing

    def test_reason_source(self):
        def refused(cfg: Any = None) -> Any:
            raise enginesource.SourceError("the deploy clone is not a clone")
        with mock.patch.object(install, "deploy_source", refused):
            self.judged(Reason.SOURCE, "the deploy clone is not a clone")

    def test_reason_repo(self):
        self.behind = False  # unreadable, and the deploy source (fetched to be sure) refuses it too: the repo's own mistake
        self.judged(Reason.REPO, "its own settings are at fault")
        self.assertEqual(self.refreshed, 1)

    def test_reason_nohead(self):
        self.head = None
        self.judged(Reason.NOHEAD, "no commit")

    def test_reason_current(self):
        self.head = RUNNING
        self.assertEqual(self.judged(Reason.CURRENT, RUNNING[:7]).commit, RUNNING)

    def test_reason_gate(self):
        self.own = schedules.Committed(Path("/clone"), "x/y", "origin/main", problem=schedules.Problem(
            "settings", "its settings are refused", "unknown section [land]", "fix it"))
        self.judged(Reason.GATE, "unknown section [land]")
        self.assertEqual(self.policies, [])  # never a default policy to carry on with

    def test_a_source_that_reads_the_repo_but_cannot_say_its_ci_is_gate(self):
        # The source's code reads the repo (it is ahead of the engine), but its [ci] mapping failed: the read stands,
        # and the rescue says `gate` rather than calling the repo's settings wrong or judging by a default.
        self.own = schedules.Committed(Path("/clone"), "x/y", "origin/main", problem=schedules.behind("a key"),
                                       source_ci=install.SourceRead(None, "AttributeError: no attribute 'gate'"))
        self.judged(Reason.GATE, "AttributeError: no attribute 'gate'")
        self.own = schedules.Committed(Path("/clone"), "x/y", "origin/main", problem=schedules.behind("a key"),
                                       source_ci=install.SourceRead({"gate_check": GATE, "quorum": 2}))
        self.judged(Reason.GATE, "a field this build cannot judge by", "quorum")  # never dropped to judge on
        self.assertEqual(self.policies, [])

    def test_reason_github(self):
        with mock.patch.object(deploy_releases, "merges", side_effect=RuntimeError("gh: not logged in")):
            self.judged(Reason.GITHUB, "gh: not logged in")

    def test_reason_unpassed(self):
        self.ci = [mock.Mock(version=NEWER, ci="running"), mock.Mock(version=RUNNING, ci="passed")]
        self.judged(Reason.UNPASSED, f"past {RUNNING[:7]}", f"gate {GATE}", "1 plumbing", f"{NEWER[:7]} running")

    def test_reason_tried(self):
        for state in ("failed", "unknown", "done"):  # whatever came of it, a person decides
            with self.subTest(state):
                self.tried = [mock.Mock(commit=NEWER, deploy_id="20261225T091738Z", state=state)]
                self.assertEqual(self.judged(Reason.TRIED, NEWER[:7], "20261225T091738Z", state).commit, NEWER)

    def test_a_deploy_of_it_under_way_is_busy_not_for_a_person(self):
        # The read after `shipping`: the deploy it started runs, as planned. Nothing for a person to decide yet.
        self.tried = [mock.Mock(commit=NEWER, deploy_id="20261225T091738Z", state="running")]
        verdict = self.judged(Reason.BUSY, NEWER[:7], "under way", "20261225T091738Z")
        self.assertNotIn("a person", verdict.detail)

    def test_reason_history(self):
        self.descends = False  # the running commit is not in its history: never back, never guessed at
        self.judged(Reason.HISTORY, RUNNING[:7], NEWER[:7])

    def test_reason_busy(self):
        with mock.patch.object(enginedeploy, "start", side_effect=enginedeploy.DeployError("a deploy is running")):
            self.judged(Reason.BUSY, "a deploy is running")
        self.assertEqual(self.logged, [])  # nothing started, nothing logged

    def test_reason_shipping(self):
        verdict = self.judged(Reason.SHIPPING, "x/y is ahead of the engine", NEWER[:7], "20261216T200000Z")
        self.assertEqual((self.started, verdict.commit), ([NEWER], NEWER))
        self.assertEqual((self.refreshed, self.logged[0][2]), (1, "deploy"))  # fetched first; logged as the engine's own
        self.tried = [mock.Mock(commit=NEWER, deploy_id="20261216T200000Z", state="running")]  # that deploy runs now
        self.assertIs(rescue.judge(self.settings).reason, Reason.BUSY)
        self.tried = [mock.Mock(commit=NEWER, deploy_id="20261216T200000Z", state="failed")]  # and failed
        self.assertIs(rescue.judge(self.settings).reason, Reason.TRIED)
        self.assertEqual(self.started, [NEWER])  # once per commit

    def test_a_held_verdict_is_never_silent(self):
        for reason in Reason:
            line = Verdict(reason, detail="why").line
            self.assertEqual(line == "", reason is Reason.LEVEL, reason)
            if line:
                self.assertTrue(line.startswith(f"engine rescue {reason.value}: "), line)

    def test_a_stale_source_is_fetched_before_a_repo_is_judged_wrong_or_ahead(self):
        # The real case (a new key): the repo is refused, and the deploy source's tree was last fetched before the merge,
        # so it cannot read the key either: judged now, the repo is "merely wrong" and nothing would ever fetch. The
        # source is brought up to date first, and the judgement made against what it then has.
        fetched: list[int] = []

        def desired(settings: Any) -> Any:
            want = schedules.Wanted()
            want.unreadable["/r"] = ("x/y", schedules.behind("a key it predates") if fetched
                                     else schedules.Problem("settings", "refused", "bad", "fix it"))
            return want
        with mock.patch.object(schedules, "desired", desired), \
                mock.patch.object(install, "deploy_source", lambda cfg=None: mock.Mock(
                    root=Path("/clone"), refresh=lambda: fetched.append(1), head=lambda: self.head,
                    branch=lambda: "main")):
            verdict = rescue.judge(self.settings)
        self.assertEqual((fetched, self.started, verdict.reason), ([1], [NEWER], Reason.SHIPPING))

    def test_any_other_finding_and_a_feed_that_said_nothing_are_left_as_they_are(self):
        refused = schedules.Problem("settings", "its settings are refused", "bad", "fix it")
        (repo,) = self.snapshot("engine rescue unpassed: no commit past aaaaaaa has passed its checks", refused).repos
        self.assertEqual(repo.problem, refused)  # the repo's own mistake: the rescue says nothing of it
        (repo,) = self.snapshot("", schedules.behind("a key it predates")).repos
        self.assertEqual(repo.problem, schedules.behind("a key it predates"))
        self.assertIsNone(rescue.explain(None, "engine rescue busy: x"))

    def test_the_finding_shows_the_verdict_and_never_the_feeds_other_news(self):
        # The feed's message also carries other products' delivery: none of it is the reason the engine has not shipped.
        news = "slavabro/x/production: started #323"
        (repo,) = self.snapshot("", schedules.behind("a key it predates"), news).repos  # a read with no verdict
        self.assertEqual(repo.problem, schedules.behind("a key it predates"))
        line = "engine rescue unpassed: no commit past aaaaaaa has passed its checks"
        (repo,) = self.snapshot(line, schedules.behind("a key it predates"), news).repos
        assert repo.problem is not None
        self.assertIn(line, repo.problem.fix)
        self.assertNotIn(news, repo.problem.detail + repo.problem.fix)


class GateTest(Facts):
    """CI is judged by the repo's own gate and plumbing, as delivery judges it: the real verdict (`deploy_releases.ci`)
    over stubbed check runs."""

    def setUp(self):
        super().setUp()
        self.checks: dict[str, tuple[Any, ...]] = {
            RUNNING: (check(GATE, "success"), check("tests", "success"), check("CI retry", "success")),
        }
        patch = mock.patch.object(merge_github.GitHubForge, "commit_checks", lambda forge, sha: self.checks[sha])
        patch.start()
        self.addCleanup(patch.stop)

        def merges(root: Any, branch: Any, policy: Any, running: Any = ()) -> Any:  # the real verdict on each commit
            self.policies.append(policy)
            return [deploy_releases.Release(v, deploy_releases.ci(root, v, policy)) for v in (NEWER, RUNNING)]
        patch = mock.patch.object(deploy_releases, "merges", merges)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_plumbing_check_red_ships_and_a_gating_check_red_holds(self):
        self.checks[NEWER] = (check(GATE, "success"), check("tests", "success"), check("CI retry", "failure"))
        self.judged(Reason.SHIPPING, NEWER[:7])
        self.assertEqual((self.policies[0].gate_check, self.policies[0].non_gating), (GATE, PLUMBING))
        self.started.clear()
        self.checks[NEWER] = (check(GATE, "failure"), check("tests", "success"), check("CI retry", "success"))
        self.judged(Reason.UNPASSED, f"gate {GATE}", f"{NEWER[:7]} failed")

    def test_the_25_dec_state_held_on_unpassed_and_ships_now(self):
        # 25 Dec: main green by its own gate on almost every merge, a plumbing check red. The old rescue judged CI by
        # the default policy (every check gates), so the newest commit was "failed" for the rescue alone, every minute.
        self.checks[NEWER] = (check(GATE, "success"), check("tests", "success"), check("CI retry", "failure"))
        self.assertEqual(deploy_releases.ci(Path("/clone"), NEWER, deploy_releases.Policy()), deploy_releases.FAILED)
        self.own = schedules.Committed(Path("/clone"), "x/y", "origin/main", problem=schedules.behind("a key"),
                                       source_ci=ours("", ()))  # what the old rescue judged by
        self.judged(Reason.UNPASSED, "gate every check", "0 plumbing", f"{NEWER[:7]} failed")
        self.own = schedules.Committed(Path("/clone"), "x/y", "origin/main", problem=schedules.behind("a key"),
                                       source_ci=ours())  # the repo's own gate
        self.judged(Reason.SHIPPING, NEWER[:7])

    def test_the_policy_is_delivery_s_own_when_this_build_reads_the_sources_settings(self):
        # Delivery compiles a repo's policy with `merge_settings.policy`: the rescue judges by that very policy.
        self.checks[NEWER] = (check(GATE, "success"), check("tests", "success"), check("CI retry", "failure"))
        cfg = SimpleNamespace(ci=SimpleNamespace(gate=GATE, plumbing=list(PLUMBING)))
        compiled = deploy_releases.Policy(**merge_settings.ci_fields(cfg))
        self.own = schedules.Committed(Path("/clone"), "x/y", "origin/main", cfg=cfg)
        with mock.patch.object(merge_settings, "policy", lambda got: compiled if got is cfg else None):
            self.judged(Reason.SHIPPING, NEWER[:7])
        self.assertIs(self.policies[0], compiled)

    def test_the_sources_fields_make_the_policy_delivery_would_compile(self):
        cfg = SimpleNamespace(ci=SimpleNamespace(gate=GATE, plumbing=list(PLUMBING)))
        self.own = schedules.Committed(Path("/clone"), "x/y", "origin/main", problem=schedules.behind("a key"),
                                       source_ci=install.SourceRead(dict(merge_settings.ci_fields(cfg))))
        self.checks[NEWER] = (check(GATE, "success"), check("tests", "success"), check("CI retry", "success"))
        self.judged(Reason.SHIPPING, NEWER[:7])
        self.assertEqual((self.policies[0].gate_check, self.policies[0].non_gating), (GATE, PLUMBING))


class KeptWithTheReadTest(unittest.TestCase):
    """The source's [ci] is what its code read, carried on the repo's one kept read: one subprocess per repo commit and
    source commit."""

    def test_a_refused_repo_carries_the_sources_ci_and_is_read_once_per_commit(self):
        repo, _, tmp = make_repo(self, "true")
        self.addCleanup(tmp.cleanup)
        toml = repo / ".factory.toml"
        toml.write_text(toml.read_text() + '\n[land]\nwith = "skill:land"\n')  # refused by this build
        git("commit", "-qam", "a key this build predates", cwd=repo)
        git("push", "-q", "origin", "main", cwd=repo)
        asked: list[tuple[Path, str]] = []

        def source_reads(root: Path, ref: str) -> install.SourceRead:
            asked.append((root, ref))
            return ours()
        with mock.patch.object(schedules.install, "source_reads", source_reads), \
                mock.patch.object(schedules.install, "deploy_source_commit", lambda: "s1"), \
                mock.patch.dict(schedules._COMMITTED, clear=True):
            first = schedules.read_committed(repo)
            again = schedules.read_committed(repo)
        assert first.problem is not None
        self.assertEqual((first.problem.kind, first.source_ci), (schedules.BEHIND, ours()))
        self.assertIs(again, first)
        self.assertEqual(asked, [(repo.resolve(), "origin/main")])  # one run of the source's code for both reads


if __name__ == "__main__":
    unittest.main()
