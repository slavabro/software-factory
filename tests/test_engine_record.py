"""The engine's deploy record (sfactory/deploy/records.py `EngineBuilds`): how delivery control ships the factory's own
release like any product's. A request starts the deploy of that commit (enginedeploy.py); each deploy is a rollout with
its own id, read back from what the deploy left on disk, so the rollout workflow can follow it to its end."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import engine, enginedeploy, hostos  # noqa: E402
from sfactory.deploy import model, records  # noqa: E402

RECORD = records.RECORDS["factory-engine"]
ROOT = Path("/nowhere")  # the product's checkout: the record never reads it for the engine's own deploys


class EngineRecordTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)]))
        for name, value in (("SHARE", self.tmp / "share"), ("BUILDS", self.tmp / "share" / "builds"),
                            ("CURRENT", self.tmp / "share" / "current"), ("SOURCE", self.tmp / "share" / "source"),
                            ("DEPLOY_LOCK", self.tmp / "share" / "deploy.lock")):
            patch = mock.patch.object(engine, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.tmp / "state")})
        env.start()
        self.addCleanup(env.stop)
        pr = mock.patch.object(records, "pr_of", lambda root, sha: None)  # no GitHub here
        pr.start()
        self.addCleanup(pr.stop)
        self.state = engine.state_dir()
        self.n = 0

    def build(self, name: str, commit: str, current: bool = False) -> None:
        (engine.BUILDS / name).mkdir(parents=True)
        (engine.BUILDS / name / engine.COMMIT).write_text(commit + "\n")
        if current:
            engine.CURRENT.write_text(name)

    def deploy(self, commit: str, ended: str | None, age: int = 0, pid: int = 0) -> str:
        """A deploy as it is left on disk: its log (ending with the upgrade's exit status once it ended) and its meta.
        `age`: seconds ago it started; ids are one per second, so each is made a little older than the next."""
        self.n += 1
        when = time.time() - age - 1000 + self.n  # later calls are newer; none is fresh unless age says so
        deploy_id = datetime.fromtimestamp(when, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        folder = enginedeploy.folder(self.state)
        folder.mkdir(parents=True, exist_ok=True)
        text = f"deploying {commit}\n" + (f"{enginedeploy.EXIT_MARK}{ended}\n" if ended is not None else "")
        (folder / f"{deploy_id}.log").write_text(text)
        spawned = hostos.Spawned("its own session", pid, boot=hostos.boot_time()).to_json() if pid else None
        (folder / f"{deploy_id}.json").write_text(json.dumps({"head": commit, "started": when, "spawned": spawned}) + "\n")
        return deploy_id

    def outcomes(self) -> list[tuple[str, str]]:
        return [(r.version, r.outcome) for r in RECORD.rollouts(ROOT, "production/engine")]

    def test_a_record_a_product_may_name_is_exactly_what_the_registry_has(self):
        from sfactory.deploy import settings as deploy_settings
        self.assertEqual(deploy_settings.known_records(), tuple(records.RECORDS))  # one owner of what exists

    def test_the_engine_instance_is_at_the_desks_own_address_so_the_generic_health_probe_can_reach_it(self):
        from sfactory.deploy import settings as deploy_settings
        toml = self.tmp / "engine.toml"
        with mock.patch.object(engine, "SETTINGS", toml):
            self.assertEqual(RECORD.entries(ROOT, "production")[0].url, "http://localhost:8245")  # the default listen
            toml.write_text('listen = "127.0.0.1:9001"\n')
            [entry] = RECORD.entries(ROOT, "production")
            self.assertEqual(entry.url, "http://localhost:9001")
            toml.write_text('public_url = "https://desk.example.ts.net/"\n')
            [entry] = RECORD.entries(ROOT, "production")
        probe = deploy_settings.HealthRule("/api/v1/health", parts="services").at(entry.url)
        assert probe is not None
        self.assertEqual((probe.url, probe.parts), ("https://desk.example.ts.net/api/v1/health", "services"))

    def test_the_factory_declares_its_engines_health_and_a_soak_in_its_own_deploy_config(self):
        from sfactory import config
        env = config.load(Path(__file__).resolve().parents[1]).deploy.environment("production")
        assert env is not None and env.health is not None
        self.assertEqual((env.health.path, env.health.parts), ("/api/v1/health", "services"))  # engine/health.py's answer
        self.assertGreater(env.soak_minutes, 0)  # else nothing waits to see the new build healthy

    def test_it_takes_requests_but_has_no_pause_and_names_one_instance_on_this_machine(self):
        self.assertEqual(RECORD.can, frozenset({"request", "address"}))
        self.assertIsNone(RECORD.paused(ROOT, "production/engine"))
        with self.assertRaises(NotImplementedError):
            RECORD.set_paused(ROOT, "production/engine", "why")
        [entry] = RECORD.entries(ROOT, "production")
        self.assertEqual(entry.instance, "engine")

    def test_a_deploy_ends_by_telling_the_delivery_feed_so_its_rollout_hears_at_once(self):
        """Its rollout reads what the delivery feed holds and looks when the feed tells it: the deploy's end, done or
        failed, asks the feed to read now; the log still ends with the exit status."""
        for code in (0, 3):
            calls, log = self.tmp / f"calls-{code}", self.tmp / f"deploy-{code}.log"
            factory = self.tmp / f"factory-{code}"
            factory.write_text(f'#!/bin/sh\necho "$*" >> {calls}\n[ "$2" = upgrade ] && exit {code}\nexit 0\n')
            factory.chmod(0o755)
            with open(log, "w") as out:
                ran = subprocess.run(["sh", "-c", enginedeploy.DEPLOY_SCRIPT, "factory-deploy", str(factory)],
                                     stdout=out, stderr=subprocess.STDOUT)
            self.assertEqual(ran.returncode, code)
            self.assertEqual(calls.read_text().splitlines(),
                             ["engine upgrade", f"engine do {enginedeploy.TELL_DELIVERY}"])
            self.assertEqual(log.read_text().splitlines()[-1], f"{enginedeploy.EXIT_MARK}{code}")

    def test_a_deploy_is_read_by_its_id_however_many_came_after_it(self):
        self.build("b1", "a" * 40, current=True)
        first = self.deploy("a" * 40, "0", age=900)
        for n in range(60):  # more than any listing keeps
            self.deploy(f"{n:02d}" + "b" * 38, "3")
        got = RECORD.rollout(ROOT, "production/engine", first)
        self.assertEqual((got.id, got.outcome, got.version), (first, "deployed", "a" * 40))
        self.assertEqual(RECORD.rollout(ROOT, "production/engine", self.deploy("c" * 40, "1")).outcome, "failed")
        self.assertEqual(RECORD.rollout(ROOT, "production/engine", self.deploy("a" * 40, "0")).outcome, "deployed")
        self.assertEqual(RECORD.rollout(ROOT, "production/engine", first).outcome, "superseded")  # a newer one runs it
        self.assertIsNone(RECORD.rollout(ROOT, "production/engine", "20261201T000000Z"))

    def test_a_deploy_is_deployed_only_while_its_commit_is_what_runs(self):
        self.build("b2", "bbb", current=True)
        self.deploy("aaa", "0")
        self.deploy("bbb", "0")
        self.assertEqual(dict(self.outcomes()), {"bbb": "deployed", "aaa": "superseded"})  # the newest that runs
        self.build("b1", "aaa")
        engine.CURRENT.write_text("b1")  # a person rolled back to the older build
        self.assertEqual(dict(self.outcomes()), {"bbb": "superseded", "aaa": "deployed"})  # what runs is what is deployed

    def test_a_failed_a_killed_and_a_running_deploy_are_each_read_for_what_they_are(self):
        self.build("b1", "aaa", current=True)
        self.deploy("fff", "1")  # the upgrade exited with 1
        self.deploy("kkk", None)  # never said how it ended, and it is not the newest: killed
        alive = subprocess.Popen(["sh", "-c", "read line"], stdin=subprocess.PIPE)  # its upgrade, before it holds the lock
        self.addCleanup(alive.wait)
        self.addCleanup(alive.kill)
        running = self.deploy("rrr", None, pid=alive.pid)  # however long ago it started: its process runs
        got = dict(self.outcomes())
        self.assertEqual((got["fff"], got["kkk"], got["rrr"]), ("failed", "failed", "running"))
        [one] = [r for r in RECORD.rollouts(ROOT, "production/engine") if r.id == running]
        self.assertIsNone(one.ended)  # a running one has not ended
        self.assertFalse(hasattr(enginedeploy, "SPAWN_GRACE"))
        alive.kill()
        alive.wait()
        self.assertEqual(dict(self.outcomes())["rrr"], "failed")  # its process gone with no exit status: killed

    def test_a_release_asked_during_a_deploy_starts_when_that_deploy_ends_and_a_persons_is_refused_at_once(self):
        """The deploy's own end is the event: its process exits, then the deploy lock is free. No look again, no time."""
        self.assertFalse(hasattr(enginedeploy, "BUSY_POLL"))
        self.assertFalse(hasattr(records, "REQUEST_WAIT"))
        alive = subprocess.Popen(["sh", "-c", "read line"], stdin=subprocess.PIPE)
        self.addCleanup(alive.wait)
        self.addCleanup(alive.kill)
        self.deploy("rrr", None, pid=alive.pid)
        started: list[str] = []
        with mock.patch.object(enginedeploy, "_start", lambda state, commit: started.append(commit) or commit):
            enginedeploy.start(self.state, "ppp")  # a person's goes straight to the check, which refuses it
            self.assertEqual(started, ["ppp"])
            started.clear()
            asked = threading.Thread(target=lambda: enginedeploy.start(self.state, "ccc", wait=True))
            asked.start()
            asked.join(0.5)
            self.assertTrue(asked.is_alive())
            self.assertEqual(started, [])
            alive.communicate(b"done\n")  # the deploy ends
            asked.join(10)
        self.assertEqual(started, ["ccc"])

    def test_a_build_no_deploy_started_is_still_what_runs(self):
        self.build("b1", "aaa", current=True)  # a person ran `factory engine upgrade` themselves
        self.assertEqual(self.outcomes(), [("aaa", "deployed")])

    def test_a_read_of_what_runs_stops_at_it_however_many_deploys_came_before(self):
        self.build("b1", "aaa", current=True)
        for n in range(60):  # older than any count the record once read
            self.deploy(f"old{n}", "0")
        self.deploy("aaa", "0")
        self.deploy("ccc", "1")  # failed after it
        read = enginedeploy.read
        opened = []

        def counted(state, deploy_id):
            opened.append(deploy_id)
            return read(state, deploy_id)
        with mock.patch.object(enginedeploy, "read", counted):
            got = RECORD.rollouts(ROOT, "production/engine", model.through_running)
        self.assertEqual([(r.version, r.outcome) for r in got], [("ccc", "failed"), ("aaa", "deployed")])
        self.assertEqual(len(opened), 2)  # no deploy older than what runs is opened
        self.assertEqual(len(RECORD.rollouts(ROOT, "production/engine")), 62)  # with no bound, every one

    def test_a_deploy_that_starts_during_a_read_is_never_also_a_build_no_deploy_started(self):
        self.build("b1", "aaa", current=True)
        self.deploy("aaa", "0")
        listed = enginedeploy.ids

        alive = subprocess.Popen(["sh", "-c", "read line"], stdin=subprocess.PIPE)
        self.addCleanup(alive.wait)
        self.addCleanup(alive.kill)

        def starts_meanwhile(state):  # the deploys are listed, then a deploy starts and makes its build
            ids = listed(state)
            self.deploy("bbb", None, pid=alive.pid)
            self.build("b2", "bbb")
            return ids

        with mock.patch.object(enginedeploy, "ids", starts_meanwhile):
            got = RECORD.rollouts(ROOT, "production/engine")
        self.assertEqual([(r.version, r.outcome) for r in got], [("aaa", "deployed")])  # the new one: next read
        self.assertEqual(self.outcomes(), [("bbb", "running"), ("aaa", "deployed")])

    def test_a_deploy_says_which_build_it_made_not_how_it_tidied_up_after(self):
        text = ("factory engine: worker for build b9: launchd x\nfactory engine: current build: b9 (was b8)\n"
                "factory engine: retired build b8 (drained)\nfactory engine: deleted 2 old build version(s) from the server: x\n"
                f"{enginedeploy.EXIT_MARK}0\n")
        run = enginedeploy.Run("20261216T200000Z", text, "done", 0, {"head": "ccc"})
        self.assertEqual(run.says, "current build: b9 (was b8)")
        self.assertEqual(enginedeploy.Run("20261216T200001Z", "deploying ccc\n", "running", None, {}).says, "deploying ccc")

    def test_a_request_starts_the_deploy_of_that_commit_and_answers_with_the_deploys_own_id(self):
        run = enginedeploy.Run("20261216T200000Z", "", "running", None, {"head": "ccc"})
        with mock.patch.object(enginedeploy, "start", return_value=run) as start:
            made = RECORD.request(ROOT, "production/engine", "ccc", False, "the factory", wait=True)
        self.assertEqual(made, {"id": "20261216T200000Z", "commit": "ccc", "url": ""})
        self.assertEqual(start.call_args.args[1], "ccc")
        self.assertIs(start.call_args.kwargs["wait"], True)  # a rollout's release asked during a deploy waits for it
        with mock.patch.object(enginedeploy, "start", return_value=run) as start:
            RECORD.request(ROOT, "production/engine", "ccc", True, "a person")
        self.assertIs(start.call_args.kwargs["wait"], False)  # a person's rollback is refused at once

    def test_a_request_that_cannot_start_says_why(self):
        with mock.patch.object(enginedeploy, "start", side_effect=enginedeploy.DeployError("another is running")):
            with self.assertRaises(enginedeploy.DeployError) as caught:
                RECORD.request(ROOT, "production/engine", "ccc", False, "the factory")
        self.assertIn("another is running", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
