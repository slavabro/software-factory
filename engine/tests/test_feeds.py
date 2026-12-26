"""Feeds (engine/feeds.py, feedkinds.py, hooks.py): one mechanism for every source of change. A kind is declared once; push
(a signed webhook), pull and reconcile are the same for all. Nothing here needs a Temporal server: the client is a recorder."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from temporalio.service import RPCError, RPCStatusCode

from engine import feedkinds, feeds, hooks, ops
from engine.factory import install
from engine.models import MACHINE, FeedRef
from engine.settings import EngineSettings
from tests import STATE


class RecordingClient:
    """The engine's client as far as a webhook uses it: which feeds were told to read now."""

    def __init__(self, running: set[str]) -> None:
        self.running, self.told, self.args = running, [], []

    def get_workflow_handle(self, workflow_id: str) -> Any:
        client = self

        class Handle:
            async def signal(self, name: Any, *args: Any) -> None:
                if workflow_id not in client.running:
                    raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")
                client.told.append((workflow_id, getattr(name, "__name__", str(name))))
                client.args.append(args)
        return Handle()


def sign(secret: bytes, body: bytes) -> dict[str, str]:
    return {"x-hub-signature-256": "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()}


class KindsTest(unittest.TestCase):
    """What every kind keeps, so a new one is held to it without a test of its own."""

    def test_every_kind_is_declared_with_its_words_and_known_providers_and_no_interval_of_its_own(self):
        self.assertTrue({"tasks", "delivery"} <= set(feeds.kinds()))
        for kind in feeds.kinds().values():
            self.assertTrue(kind.says and kind.name, kind)
            self.assertFalse(hasattr(kind, "pull") or hasattr(kind, "reconcile"), kind.name)  # the engine's, once
            self.assertTrue(set(kind.hooks) <= set(hooks.PROVIDERS), f"{kind.name} names a provider hooks.py lacks")

    def test_a_feeds_name_is_its_subject_and_kind_and_a_project_id_may_hold_slashes(self):
        self.assertEqual(FeedRef(repo="/r", project_id="owner/repo", kind="tasks").workflow_id, "feed/owner/repo/tasks")
        self.assertEqual(FeedRef(kind="delivery").workflow_id, f"feed/{MACHINE}/delivery")
        self.assertEqual(ops.feed_id("owner/repo/tasks"), ("owner/repo", "tasks"))
        self.assertEqual(ops.feed_id("machine/delivery"), (MACHINE, "delivery"))
        for bad in ("tasks", "owner/repo/nothing", "/tasks"):
            with self.assertRaises(ops.OpError):
                ops.feed_id(bad)

    def test_intervals_come_from_the_feed_then_its_subject_then_the_engines_each_key_on_its_own(self):
        kind = feeds.kinds()["tasks"]
        engine = EngineSettings(poll_seconds=45, feed_reconcile_seconds=900)  # the one tick, and the full read
        self.assertEqual(feeds.intervals(engine, kind, "a/b"), (45, 900))
        self.assertEqual(FeedRef().pull_seconds, EngineSettings.poll_seconds)  # one owner of the default
        subject = EngineSettings(feeds={"a/b": {"pull_seconds": 30, "reconcile_seconds": 90}})
        self.assertEqual(feeds.intervals(subject, kind, "a/b"), (30, 90))  # the subject's, for each of its feeds
        both = EngineSettings(feeds={"a/b": {"pull_seconds": 30, "reconcile_seconds": 90},
                                     "a/b/tasks": {"reconcile_seconds": 600}})
        self.assertEqual(feeds.intervals(both, kind, "a/b"), (30, 600))  # the feed's own key wins; the rest is the subject's
        self.assertEqual(feeds.intervals(both, feeds.kinds()["delivery"], "a/b"), (30, 90))  # another kind: not the tasks'


class HooksOfKindsTest(unittest.TestCase):
    def setUp(self):
        served = mock.patch.object(feedkinds, "repo_refs", lambda settings: [(Path("/r"), "Owner/Repo")])
        served.start()
        self.addCleanup(served.stop)
        self.settings = EngineSettings()

    def hook(self, kind: str, event: str, payload: dict[str, Any]) -> list[str]:
        return feeds.kinds()[kind].hooks["github"](self.settings, event, payload)

    def repo(self, name: str = "owner/repo") -> dict[str, Any]:
        return {"full_name": name, "default_branch": "main"}

    def test_a_merge_to_a_served_repos_default_branch_makes_delivery_read_now_and_a_topic_push_does_not(self):
        self.assertEqual(self.hook("delivery", "push", {"repository": self.repo(), "ref": "refs/heads/main"}), [MACHINE])
        self.assertEqual(self.hook("delivery", "push", {"repository": self.repo(), "ref": "refs/heads/topic"}), [])

    def test_a_finished_ci_run_does_and_one_still_going_does_not(self):
        for event in ("check_suite", "workflow_run"):
            done = {"repository": self.repo(), "action": "completed"}
            self.assertEqual(self.hook("delivery", event, done), [MACHINE])
            self.assertEqual(self.hook("delivery", event, {**done, "action": "requested"}), [])

    def test_a_repo_the_engine_does_not_serve_and_an_event_nobody_follows_concern_no_feed(self):
        self.assertEqual(self.hook("delivery", "push", {"repository": self.repo("other/repo"), "ref": "refs/heads/main"}), [])
        self.assertEqual(self.hook("delivery", "star", {"repository": self.repo()}), [])
        self.assertEqual(self.hook("tasks", "star", {"repository": self.repo()}), [])

    def stale(self, event: str, payload: dict[str, Any]) -> list[tuple[str, str]]:
        return feeds.kinds()["delivery"].stale["github"](self.settings, event, payload)

    def test_an_event_names_the_readings_it_made_stale_by_the_name_the_engine_knows_its_project_by(self):
        self.assertEqual(self.stale("deployment_status", {"repository": self.repo("owner/repo")}),
                         [("deploy.record", "Owner/Repo")])
        for event in ("push", "check_suite", "workflow_run", "status"):
            self.assertEqual(self.stale(event, {"repository": self.repo()}), [("deploy.releases", "Owner/Repo")])
        self.assertEqual(self.stale("deployment_status", {"repository": self.repo("other/repo")}), [])

    def test_an_issue_event_concerns_that_projects_tasks_feed_by_the_name_the_engine_knows_it_by(self):
        self.assertEqual(self.hook("tasks", "issues", {"repository": self.repo("owner/repo")}), ["Owner/Repo"])
        self.assertEqual(self.hook("tasks", "issue_comment", {"repository": self.repo("OWNER/REPO")}), ["Owner/Repo"])
        self.assertEqual(self.hook("tasks", "issues", {"repository": self.repo("other/repo")}), [])


class StaleReadTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_read_first_reads_again_what_it_was_told_is_stale_and_a_full_read_everything(self):
        from engine.activities.feeds import FeedActivities
        from engine.models import FeedResult, FeedState

        settings, n = EngineSettings(), {"v": 1}

        async def read(ctx: Any, ref: Any, full: bool) -> tuple[FeedResult, list[Any]]:
            got = ctx.readings.get("deploy.record", ("o/f", "production/eu"), lambda: n["v"]).value
            return FeedResult(ok=True, message=str(got)), []

        kind = feeds.Kind("fake", "a stand-in", subjects=None, read=read)  # type: ignore[arg-type]
        acts = FeedActivities(None, settings, load=lambda: settings)  # type: ignore[arg-type]
        ref = FeedRef(project_id="o/f", kind="fake")
        with mock.patch.dict(feeds.KINDS, {"fake": kind}):
            self.assertEqual((await acts.feed_read(FeedState(ref=ref, reconciled_at=1.0))).message, "1")
            n["v"] = 2
            self.assertEqual((await acts.feed_read(FeedState(ref=ref, reconciled_at=1.0))).message, "1")  # kept
            told = FeedState(ref=ref, reconciled_at=1.0, stale=[["deploy.record", "o/f"]])
            self.assertEqual((await acts.feed_read(told)).message, "2")  # a pushed event said it changed
            n["v"] = 3
            self.assertEqual((await acts.feed_read(FeedState(ref=ref, reconciled_at=0.0))).message, "3")  # full


class WebhookTest(unittest.IsolatedAsyncioTestCase):
    """The receiver: a signature or nothing, only the feeds that are running are told, and push is off until it can work."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        patch = mock.patch.object(hooks, "SECRET", self.dir / "hooks.secret")
        patch.start()
        self.addCleanup(patch.stop)
        served = mock.patch.object(feedkinds, "repo_refs", lambda settings: [(Path("/r"), "owner/repo")])
        served.start()
        self.addCleanup(served.stop)
        self.settings = EngineSettings(public_url="https://desk.example.ts.net")
        self.secret = hooks.new_secret().encode()
        self.push = json.dumps({"repository": {"full_name": "owner/repo", "default_branch": "main"},
                                "ref": "refs/heads/main"}).encode()

    async def receive(self, body: bytes, headers: dict[str, str], client: RecordingClient | None = None,
                      settings: EngineSettings | None = None) -> hooks.Received:
        return await hooks.receive(client or RecordingClient({f"feed/{MACHINE}/delivery"}),  # type: ignore[arg-type]
                                   settings or self.settings, "github", headers, body)

    async def test_a_signed_merge_tells_the_running_delivery_feed_to_read_now(self):
        client = RecordingClient({f"feed/{MACHINE}/delivery"})
        got = await self.receive(self.push, {**sign(self.secret, self.push), "x-github-event": "push"}, client)
        self.assertEqual((got.status, got.body["data"]["told"]), (202, [f"{MACHINE}/delivery"]))
        self.assertEqual({wid for wid, _ in client.told}, {f"feed/{MACHINE}/delivery"})
        self.assertEqual([name for _, name in client.told], ["stale", "poke"])  # a read now, never a full one
        self.assertEqual(client.args[0], ([["deploy.releases", "owner/repo"]],))  # what a merge changed: what ships

    async def test_a_deployment_status_tells_the_feed_what_it_made_stale_then_to_read_now(self):
        body = json.dumps({"repository": {"full_name": "owner/repo", "default_branch": "main"},
                           "deployment_status": {"state": "success"}}).encode()
        client = RecordingClient({f"feed/{MACHINE}/delivery"})
        got = await self.receive(body, {**sign(self.secret, body), "x-github-event": "deployment_status"}, client)
        self.assertEqual(got.status, 202)
        self.assertEqual([name for _, name in client.told], ["stale", "poke"])
        self.assertEqual(client.args[0], ([["deploy.record", "owner/repo"]],))

    async def test_a_feed_that_is_not_running_is_not_started_by_a_webhook(self):
        client = RecordingClient(set())
        got = await self.receive(self.push, {**sign(self.secret, self.push), "x-github-event": "push"}, client)
        self.assertEqual((got.status, got.body["data"]["told"], client.told), (202, [], []))

    async def test_a_wrong_or_missing_signature_is_refused_and_tells_no_one(self):
        client = RecordingClient({f"feed/{MACHINE}/delivery"})
        forged = {**sign(b"not the secret", self.push), "x-github-event": "push"}
        for headers in (forged, {"x-github-event": "push"}):
            got = await self.receive(self.push, headers, client)
            self.assertEqual(got.status, 401)
        tampered = await self.receive(self.push + b" ", {**sign(self.secret, self.push), "x-github-event": "push"}, client)
        self.assertEqual((tampered.status, client.told), (401, []))  # a body changed after signing

    async def test_a_ping_answers_and_a_body_that_is_not_an_object_is_refused(self):
        ping = json.dumps({"zen": "x"}).encode()
        got = await self.receive(ping, {**sign(self.secret, ping), "x-github-event": "ping"})
        self.assertEqual((got.status, got.body["data"]), (200, {"pong": True}))
        bad = b"[1]"
        self.assertEqual((await self.receive(bad, {**sign(self.secret, bad), "x-github-event": "push"})).status, 400)

    async def test_push_is_off_without_a_secret_or_without_an_address_a_provider_can_call(self):
        headers = {**sign(self.secret, self.push), "x-github-event": "push"}
        no_address = EngineSettings(public_url="")
        self.assertEqual((await self.receive(self.push, headers, settings=no_address)).status, 404)
        self.assertIn("public", hooks.mode(no_address)[1].lower())
        loopback = EngineSettings(public_url="http://localhost:8245")
        self.assertEqual((await self.receive(self.push, headers, settings=loopback)).status, 404)
        hooks.SECRET.unlink()
        self.assertEqual((await self.receive(self.push, headers)).status, 404)
        self.assertEqual(hooks.mode(self.settings)[0], False)
        self.assertIn("secret", hooks.mode(self.settings)[1])

    async def test_an_unknown_provider_is_not_found(self):
        got = await hooks.receive(RecordingClient(set()), self.settings, "nowhere", {}, b"{}")  # type: ignore[arg-type]
        self.assertEqual(got.status, 404)

    def test_the_secret_is_kept_private_to_its_owner_and_replaced_by_a_new_one(self):
        self.assertEqual(stat.S_IMODE(os.stat(hooks.SECRET).st_mode), 0o600)
        first = hooks.secret()
        hooks.new_secret()
        self.assertNotEqual(hooks.secret(), first)
        self.assertEqual(stat.S_IMODE(os.stat(hooks.SECRET).st_mode), 0o600)


class FeedSettingsTest(unittest.TestCase):
    """An interval is changed by one action for every face, in engine.toml, keeping everything else there."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        for name, value in (("SETTINGS", base / "engine.toml"),):
            patch = mock.patch.object(install, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        os.environ["FACTORY_ENGINE_STATE"] = str(base / "state")
        self.addCleanup(os.environ.__setitem__, "FACTORY_ENGINE_STATE", STATE)
        install.SETTINGS.write_text('repos = ["~/a"]\nunattended = false\n\n[feeds."owner/repo"]\npull_seconds = 45\n')
        from engine import settings as settings_mod
        self.settings = settings_mod.load()

    def test_setting_a_feed_keeps_the_other_keys_and_the_tables_already_there_and_is_logged(self):
        change = ops.set_feed(self.settings, "machine/delivery", {"pull_seconds": 15}, who="desk")
        self.assertEqual((change.who, change.action, change.after), ("desk", "feed-setting", {"pull_seconds": 15}))
        from engine import settings as settings_mod
        now = settings_mod.load()
        self.assertEqual(now.feeds, {"owner/repo": {"pull_seconds": 45}, "machine/delivery": {"pull_seconds": 15}})
        self.assertFalse(now.unattended)  # the rest is as it was
        ops.set_feed(now, "machine/delivery", {"reconcile_seconds": 900})
        self.assertEqual(settings_mod.load().feeds["machine/delivery"], {"pull_seconds": 15, "reconcile_seconds": 900})

    def test_a_name_or_an_interval_it_cannot_take_is_refused_and_writes_nothing(self):
        before = install.SETTINGS.read_text()
        for feed, values in (("tasks", {"pull_seconds": 30}), ("machine/nothing", {"pull_seconds": 30}),
                             ("machine/delivery", {"pull_seconds": 0}), ("machine/delivery", {"speed": 60}),
                             ("machine/delivery", {})):
            with self.assertRaises(ops.OpError, msg=f"{feed} {values}"):
                ops.set_feed(self.settings, feed, values)
        self.assertEqual(install.SETTINGS.read_text(), before)

    def test_how_often_a_feed_reads_is_the_persons_to_choose_down_to_a_second(self):
        ops.set_feed(self.settings, "machine/delivery", {"pull_seconds": 1})
        from engine import settings as settings_mod
        self.assertEqual(settings_mod.load().feeds["machine/delivery"], {"pull_seconds": 1})

    def test_the_cli_sets_a_feed_and_says_how_push_is_set_up_without_showing_a_secret_twice(self):
        import contextlib
        import io
        from engine import cli
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.cmd_feeds_set(self.settings, cli.parser().parse_args(
                ["feeds", "set", "machine/delivery", "pull_seconds=20"])), 0)
        self.assertIn("machine/delivery", out.getvalue())
        with self.assertRaises(ops.OpError):
            cli.cmd_feeds_set(self.settings, cli.parser().parse_args(["feeds", "set", "machine/delivery", "pull_seconds=soon"]))
        with mock.patch.object(hooks, "SECRET", Path(self.settings.state) / "hooks.secret"):
            shown = io.StringIO()
            with contextlib.redirect_stdout(shown):
                cli.cmd_hooks(self.settings, cli.parser().parse_args(["hooks"]))
            self.assertIn("push: off", shown.getvalue())  # no secret yet: every feed pull only, with the reason
            made = io.StringIO()
            with contextlib.redirect_stdout(made):
                cli.cmd_hooks(self.settings, cli.parser().parse_args(["hooks", "new-secret"]))
            secret = hooks.secret()
            assert secret is not None
            self.assertIn(secret.decode(), made.getvalue())  # shown when made, to give to the provider
            again = io.StringIO()
            with contextlib.redirect_stdout(again):
                cli.cmd_hooks(self.settings, cli.parser().parse_args(["hooks"]))
            self.assertNotIn(secret.decode(), again.getvalue())  # and never again


class RescueTest(unittest.TestCase):
    """A repo merged ahead of the engine is one delivery cannot read: the engine ships itself to it, once, and only safely."""

    NEWER, RUNNING = "b" * 40, "a" * 40

    def setUp(self):
        from engine import schedules
        self.schedules = schedules
        self.started: list[str] = []
        self.logged: list[Any] = []
        self.refreshed = 0
        self.tried: list[Any] = []
        self.behind = True
        self.head: str | None = self.NEWER
        self.ci = [mock.Mock(version=self.NEWER, ci="passed"), mock.Mock(version=self.RUNNING, ci="passed")]
        self.descends = True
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
            if case.behind:
                want.unreadable["/r"] = ("x/y", schedules.behind("a key it predates"))
            else:
                want.unreadable["/r"] = ("x/y", schedules.Problem("settings", "refused", "bad", "fix it"))
            return want

        def start(state: Any, commit: Any = None, wait: float = 0.0) -> Any:
            case.started.append(commit)
            return mock.Mock(deploy_id="20261216T200000Z", meta={"source": "~/clone", "commit": self.RUNNING})

        patches = [
            mock.patch.object(schedules, "desired", desired),
            mock.patch.object(feedkinds.install, "deploy_source", lambda cfg=None: Source()),
            mock.patch.object(feedkinds.install, "current_build", lambda: "b1"),
            mock.patch.object(feedkinds.install, "build_commit", lambda build: case.RUNNING),
            mock.patch.object(feedkinds.deploy_releases, "merges", lambda root, branch, gate, running=(): case.ci),
            mock.patch.object(feedkinds.enginedeploy, "newest", lambda state: iter(case.tried)),
            mock.patch.object(feedkinds.enginedeploy, "start", start),
            mock.patch.object(feedkinds.ops, "log_action", lambda *a: case.logged.append(a)),
            mock.patch.object(feedkinds.enginesource, "git",
                              lambda root, *a, **k: mock.Mock(returncode=0 if case.descends else 1)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.settings = EngineSettings(state=Path(tempfile.mkdtemp()))

    def test_a_product_ahead_of_the_engine_gets_the_newest_commit_that_passed_every_check_once(self):
        said = feedkinds.rescue(self.settings)
        self.assertEqual((self.started, len(said), "x/y is ahead of the engine" in said[0]), ([self.NEWER], 1, True))
        self.assertEqual((self.refreshed, self.logged[0][2]), (1, "deploy"))  # fetched first; logged as the engine's own
        self.tried = [mock.Mock(commit=self.NEWER)]  # that deploy exists now: whatever came of it, a person decides
        self.assertEqual(feedkinds.rescue(self.settings), [])
        self.assertEqual(self.started, [self.NEWER])

    def test_a_stale_source_is_fetched_before_a_repo_is_judged_wrong_or_ahead(self):
        # The real case (a new [ci.suites] key): the repo is refused, and the deploy source's tree was last fetched before the
        # merge, so it cannot read the key either: judged now, the repo is "merely wrong" and nothing would ever fetch.
        # The source must be brought up to date first, and the judgement made against what it then has.
        fetched = []
        self.behind_after_fetch = True
        def desired(settings: Any) -> Any:
            want = self.schedules.Wanted()
            behind = fetched and self.behind_after_fetch
            want.unreadable["/r"] = ("x/y", self.schedules.behind("a key it predates") if behind
                                     else self.schedules.Problem("settings", "refused", "bad", "fix it"))
            return want
        refresh = feedkinds.install.deploy_source().refresh
        with mock.patch.object(self.schedules, "desired", desired), \
                mock.patch.object(feedkinds.install, "deploy_source", lambda cfg=None: mock.Mock(
                    root=Path("/clone"), refresh=lambda: (fetched.append(1), refresh())[1], head=lambda: self.head,
                    branch=lambda: "main")):
            said = feedkinds.rescue(self.settings)
        self.assertEqual((fetched, self.started), ([1], [self.NEWER]))  # fetched, then judged, then shipped
        self.assertIn("ahead of the engine", said[0])

    def test_it_does_nothing_while_no_repo_is_ahead_and_a_repo_that_is_merely_wrong_is_left_to_its_owner(self):
        self.behind = False  # unreadable, and the deploy source (fetched to be sure) refuses it too: the repo's own mistake
        self.assertEqual(feedkinds.rescue(self.settings), [])
        self.assertEqual((self.started, self.refreshed), ([], 1))  # one fetch to be sure, and nothing shipped

    def test_while_every_repo_reads_nothing_is_fetched_and_nothing_is_asked_of_anyone(self):
        with mock.patch.object(self.schedules, "desired", lambda settings: self.schedules.Wanted()):
            self.assertEqual(feedkinds.rescue(self.settings), [])
        self.assertEqual((self.started, self.refreshed), ([], 0))  # the usual case costs nothing

    def test_it_waits_for_checks_and_never_ships_what_runs_or_goes_back(self):
        self.ci = [mock.Mock(version=self.NEWER, ci="running"), mock.Mock(version=self.RUNNING, ci="passed")]
        self.assertEqual(feedkinds.rescue(self.settings), [])  # the newest has not passed: the one that runs is no news
        self.ci = [mock.Mock(version=self.NEWER, ci="passed")]
        self.head = self.RUNNING
        self.assertEqual(feedkinds.rescue(self.settings), [])  # the source is what runs
        self.head = self.NEWER
        self.descends = False
        self.assertEqual(feedkinds.rescue(self.settings), [])  # the running commit is not in its history: not guessed at
        self.assertEqual(self.started, [])

    def test_a_source_or_github_that_cannot_be_reached_or_a_deploy_already_running_changes_nothing(self):
        with mock.patch.object(feedkinds.deploy_releases, "merges", side_effect=RuntimeError("gh: not logged in")):
            self.assertEqual(feedkinds.rescue(self.settings), [])
        with mock.patch.object(feedkinds.enginedeploy, "start", side_effect=feedkinds.enginedeploy.DeployError("busy")):
            self.assertEqual(feedkinds.rescue(self.settings), [])
        self.assertEqual(self.logged, [])  # nothing started, nothing said


class DeliveryKindTest(unittest.IsolatedAsyncioTestCase):
    """The delivery feed is the machine's, and each read is the turn delivery control used to take every minute."""

    async def test_it_exists_while_some_product_ships_or_a_repo_cannot_be_read_and_not_otherwise(self):
        from engine import schedules
        for wants, unreadable, subjects in ((True, False, [MACHINE]), (False, True, [MACHINE]), (False, False, [])):
            want = schedules.Wanted()
            want.delivery = wants
            if unreadable:
                want.unreadable["/r"] = ("x/y", schedules.behind("a key it predates"))
            with mock.patch.object(schedules, "desired", lambda s, want=want: want):
                got = await feeds.kinds()["delivery"].subjects(EngineSettings())
            self.assertEqual([s.id for s in got], subjects, (wants, unreadable))

    async def test_a_read_is_one_turn_of_delivery_and_what_watch_saw_and_fires_no_event_of_its_own(self):
        async def deliver(client: Any, settings: Any, readings: Any) -> list[str]:
            return ["slavabro/x/production: started #323"]

        async def watch(client: Any, settings: Any, readings: Any) -> list[str]:
            return ["production.down sent"]
        with mock.patch.object(feedkinds.delivery, "deliver", deliver), mock.patch.object(feedkinds.watch, "watch", watch):
            ctx = feeds.Context(None, EngineSettings(), None)  # type: ignore[arg-type]
            result, events = await feeds.kinds()["delivery"].read(ctx, FeedRef(kind="delivery"), False)
        self.assertEqual((result.ok, result.changed, events), (True, 2, []))
        self.assertIn("started #323", result.message)


class TasksReadTest(unittest.TestCase):
    def test_every_change_a_read_finds_is_told_however_many(self):
        import contextlib
        from types import SimpleNamespace

        moved = [SimpleNamespace(event="task.approved", task=SimpleNamespace(key=f"T-{n}")) for n in range(120)]

        class Store:
            def feed(self, project):
                return SimpleNamespace(read_at="2026-12-01", source="here", cursor="c")

            def apply(self, *a, **k):
                return moved

        class Tracker:
            can = frozenset({"changes"})

            def where(self):
                return "here"

            def changes(self, cursor):
                return [m.task for m in moved], "d"

        @contextlib.contextmanager
        def merged(ref):
            yield SimpleNamespace(cfg=SimpleNamespace(root=Path("/r")))
        with mock.patch.object(feedkinds, "merged", merged), \
                mock.patch.object(feedkinds.tasks_settings, "load", lambda cfg: SimpleNamespace(tracker_kind="x")), \
                mock.patch.object(feedkinds.tasks_port, "open_tracker", lambda *a: Tracker()), \
                mock.patch.object(feedkinds.tasks_store, "TaskStore", Store):
            result, emits = asyncio.run(feedkinds._tasks_read(None, FeedRef(repo="/r", project_id="o/r", kind="tasks"),
                                                              False))
        self.assertEqual([e.data["task"] for e in emits], [f"T-{n}" for n in range(120)])
        self.assertEqual(len(result.events), 120)


if __name__ == "__main__":
    unittest.main()
