"""`factory engine` install helpers (sfactory/engine.py): standard library only, no Docker or Temporal needed."""

from __future__ import annotations

import contextlib
import io
import json
import os
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import engine, hostos, stores  # noqa: E402

SERVER_UP = engine.server_up  # the real one: each test's setUp stands a no-op in for it

ROOT = Path(__file__).resolve().parents[1]


def git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class EngineInstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)]))
        patches = {
            "CONFIG_DIR": self.tmp / "config", "SHARE": self.tmp / "share", "BUILDS": self.tmp / "share" / "builds",
            "CURRENT": self.tmp / "share" / "current", "ENV_FILE": self.tmp / "config" / "engine.env",
            "SETTINGS": self.tmp / "config" / "engine.toml", "DEPLOY_LOCK": self.tmp / "share" / "deploy.lock",
            "SOURCE": self.tmp / "share" / "source", "DEPLOY_SOURCE": self.tmp / "share" / "deploy-source.toml", "DEPLOY_CLONE": self.tmp / "share" / "deploy-clone", "DESK_TOKEN": self.tmp / "config" / "desk.token",
        }
        real_run = engine._run

        def no_services(cmd, **kw):  # this machine's launchd and systemd are never touched (tests mock them)
            if any(tool in " ".join(cmd) for tool in ("launchctl", "systemctl", "loginctl", "systemd-run")):
                raise AssertionError(f"a test reached the service manager: {cmd}")
            return real_run(cmd, **kw)

        patches["_run"] = no_services
        patches["server_up"] = lambda file=None: None  # no container is started by a test; those that look re-patch it
        for name, value in patches.items():
            p = mock.patch.object(engine, name, value)
            p.start()
            self.addCleanup(p.stop)
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.tmp / "state")})
        env.start()
        self.addCleanup(env.stop)
        home = mock.patch.object(hostos, "_home", lambda: self.tmp / "home")  # service files: never the real home
        home.start()
        self.addCleanup(home.stop)

    def checkout(self) -> Path:
        repo = self.tmp / "factory"
        for rel, text in (("engine/engine/a.py", "x = 1\n"), ("engine/requirements.lock", "temporalio==1\n"),
                          ("runtime/factory_runtime/b.py", "y = 2\n"), ("plugins/factory/sfactory/c.py", "z = 3\n"),
                          ("docs/d.md", "docs\n")):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text(text)
        git("init", "-q", "-b", "main", str(repo), cwd=self.tmp)
        for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
            git("config", key, value, cwd=repo)
        git("add", ".", cwd=repo)
        git("commit", "-qm", "init", cwd=repo)
        return repo

    def test_settings_keep_other_keys_and_add_repos_once(self):
        engine.CONFIG_DIR.mkdir(parents=True)
        engine.SETTINGS.write_text('repos = ["~/a"]\nserver_port = 17243\nunattended = false\n')
        before, after = engine.add_repos(["~/b", "~/a"])
        self.assertEqual(before["repos"], ["~/a"])
        self.assertEqual(engine.settings(), after)
        self.assertEqual(after, {"repos": ["~/a", "~/b"], "server_port": 17243, "unattended": False})

    def test_a_repo_is_one_entry_whether_typed_with_a_tilde_or_absolute(self):
        engine.add_repos(["~/Dev/x"])
        engine.add_repos([str(Path.home() / "Dev" / "x")])
        self.assertEqual(engine.settings()["repos"], ["~/Dev/x"])
        engine.remove_repo(str(Path.home() / "Dev" / "x"))
        self.assertEqual(engine.settings()["repos"], [])

    def test_removing_a_repo_keeps_the_rest_and_an_unknown_one_is_refused(self):
        engine.add_repos(["~/a", "~/b"])
        engine.set_setting("unattended", False)
        before, after = engine.remove_repo("~/a")
        self.assertEqual((before["repos"], after), (["~/a", "~/b"], {"repos": ["~/b"], "unattended": False}))
        with self.assertRaises(KeyError):
            engine.remove_repo("~/a")
        self.assertEqual(engine.settings(), {"repos": ["~/b"], "unattended": False})  # a refused change writes nothing

    def test_set_a_key_and_odd_strings_round_trip(self):
        engine.set_setting("server_port", 9000)
        engine.set_setting("server_host", 'C:\\a "quoted"\nhost')
        self.assertEqual(engine.settings(), {"server_port": 9000, "server_host": 'C:\\a "quoted"\nhost'})
        with self.assertRaises(TypeError):
            engine.set_setting("ratio", 0.5)  # type: ignore[arg-type]
        self.assertNotIn("ratio", engine.settings())

    def test_a_symlinked_settings_file_is_written_through_the_link(self):
        real = self.tmp / "dotfiles" / "engine.toml"
        real.parent.mkdir()
        real.write_text("unattended = true\n")
        engine.CONFIG_DIR.mkdir(parents=True)
        engine.SETTINGS.symlink_to(real)
        engine.set_setting("unattended", False)
        self.assertTrue(engine.SETTINGS.is_symlink())
        self.assertEqual(real.read_text(), "unattended = false\n")

    def test_the_settings_write_is_atomic_and_keeps_the_file_mode(self):
        engine.add_repos(["~/a"])
        os.chmod(engine.SETTINGS, 0o600)
        with mock.patch.object(engine.os, "replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            engine.add_repos(["~/b"])
        self.assertEqual(engine.settings()["repos"], ["~/a"])  # the old file stands whole
        self.assertEqual(sorted(p.name for p in engine.CONFIG_DIR.iterdir()), ["engine.toml", "engine.toml.lock"])
        engine.add_repos(["~/b"])
        self.assertEqual(stat.S_IMODE(engine.SETTINGS.stat().st_mode), 0o600)

    def test_writers_at_once_lose_no_change(self):
        import threading

        threads = [threading.Thread(target=engine.add_repos, args=([f"~/r{i}"],)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(engine.settings()["repos"]), sorted(f"~/r{i}" for i in range(12)))

    def test_paths_under_home_are_kept_in_tilde_form(self):
        self.assertEqual(engine.home_form(Path.home() / "Dev" / "solo"), "~/Dev/solo")
        self.assertEqual(engine.home_form(Path("/opt/factory")), str(Path("/opt/factory").resolve()))

    def test_upgrade_holds_the_deploy_lock_and_says_who_holds_it(self):
        held = []
        with mock.patch.object(engine, "server_up"), \
             mock.patch.object(engine, "deploy", lambda: held.append(engine.deploy_running()) or []):
            self.assertEqual(engine.main(["upgrade"]), 0)
        self.assertTrue(held[0].startswith(f"upgrade (pid {os.getpid()}) since "))
        self.assertIsNone(engine.deploy_running())  # released when it ends
        self.assertNotIn("source", engine.settings())  # never in engine.toml: older builds would refuse the key

    def test_a_deploy_brings_the_server_up_from_the_build_it_deploys_before_anything_else(self):
        """An upgrade used the previous build's Compose file, so a merged image change applied one upgrade late."""
        order = []

        def cli(python, *args, capture=False):
            order.append(args[0])
            return subprocess.CompletedProcess(args, 0, "", "")

        build_dir = self.tmp / "b2"
        with mock.patch.object(engine, "snapshot", return_value=("b2", build_dir)), \
             mock.patch.object(engine, "server_up", lambda file=None: order.append(("server_up", file))), \
             mock.patch.object(engine, "ensure_venv", lambda d: order.append("venv") or self.tmp / "py"), \
             mock.patch.object(engine, "_service_present", return_value=True), \
             mock.patch.object(engine, "current_build", return_value="b1"), mock.patch.object(engine, "start_worker"), \
             mock.patch.object(engine, "engine_cli", cli), mock.patch.object(engine, "retire", return_value=[]), \
             mock.patch.object(engine, "start_desk", return_value=None):
            engine.deploy()
        self.assertEqual(order[:2], [("server_up", build_dir / engine.COMPOSE), "venv"])

    def test_docker_is_found_outside_path_and_its_absence_is_said_in_words(self):
        with mock.patch.object(hostos, "find_tool", lambda name: "/apps/bin/docker"), \
             mock.patch.object(engine, "ENV_FILE", self.tmp / "e.env"):
            cmd, env = engine._compose_call(("ps",), self.tmp / "c.yml")
        self.assertEqual(cmd[:2], ["/apps/bin/docker", "compose"])
        self.assertTrue(env["PATH"].startswith("/apps/bin"))  # its helpers live beside it
        with mock.patch.object(hostos, "find_tool", lambda name: None), self.assertRaises(SystemExit) as caught:
            engine._compose_call(("ps",), None)
        self.assertIn("Docker is required", str(caught.exception))

    def test_the_server_is_up_once_its_one_shots_have_exited_each_exit_waited_for_not_polled(self):
        calls = []

        def compose(*args, check=True, file=None):
            calls.append(args)
            said = {"temporal-schema": "0", "temporal-setup": self.setup_exit}.get(args[-1], "") if args[0] == "wait" else ""
            return subprocess.CompletedProcess(args, 0, said + "\n", "")

        self.setup_exit = "0"
        with mock.patch.object(engine, "compose", compose), \
                mock.patch.object(engine.time, "sleep", side_effect=AssertionError("a wait is an event, not a look")):
            SERVER_UP()
            self.assertEqual([c[0] for c in calls], ["up", "wait", "wait"])
            self.setup_exit = "1"
            with self.assertRaises(SystemExit) as caught:
                SERVER_UP()
        self.assertIn("temporal-setup failed", str(caught.exception))

    def test_a_deploy_makes_its_build_current_once_temporal_has_it_for_as_long_as_its_worker_runs(self):
        """No count of tries and no clock: the worker's first poll registers the build, and a worker that stopped
        never will, which ends the deploy at once."""
        tries, running = [], [True]

        def cli(python, *args, capture=False):
            if args[0] == "set-current":
                tries.append(1)
                return subprocess.CompletedProcess(args, 0 if len(tries) > 200 else 1, "", "no such version yet")
            return subprocess.CompletedProcess(args, 0, "", "")

        with mock.patch.object(engine, "snapshot", return_value=("b1", self.tmp / "b1")), \
             mock.patch.object(engine, "ensure_venv", return_value=self.tmp / "py"), \
             mock.patch.object(engine, "_service_present", return_value=True), \
             mock.patch.object(engine, "current_build", return_value="b1"), \
             mock.patch.object(hostos, "running", lambda label, run=None: running[0]), \
             mock.patch.object(hostos, "time", types.SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda s: None)), \
             mock.patch.object(engine, "engine_cli", cli), mock.patch.object(engine, "retire", return_value=[]), \
             mock.patch.object(engine, "start_desk", return_value=None):
            engine.deploy()
            self.assertEqual(len(tries), 201)  # more than any count of tries a deploy once allowed
            tries.clear()
            running[0] = False
            with self.assertRaises(SystemExit) as caught:
                engine.deploy()
        self.assertIn("its worker stopped", str(caught.exception))

    def test_a_deploy_records_the_source_once_its_build_is_current(self):
        order = []

        def cli(python, *args, capture=False):
            order.append((args[0], engine.recorded_source()))
            return subprocess.CompletedProcess(args, 0, "", "")

        with mock.patch.object(engine, "snapshot", return_value=("b1", self.tmp / "b1")), \
             mock.patch.object(engine, "ensure_venv", return_value=self.tmp / "py"), \
             mock.patch.object(engine, "_service_present", return_value=True), \
             mock.patch.object(engine, "current_build", return_value="b1"), \
             mock.patch.object(engine, "engine_cli", cli), mock.patch.object(engine, "retire", return_value=[]), \
             mock.patch.object(engine, "start_desk", return_value=None):
            engine.deploy()
        self.assertEqual(order[0], ("set-current", None))  # not yet: the build is not current
        self.assertEqual(engine.recorded_source(), engine.home_form(engine.main_worktree(engine.FACTORY)))

    def test_a_deploy_restarts_the_desk_on_the_new_build_before_it_retires_any(self):
        order = []

        def cli(python, *args, capture=False):
            order.append(args[0])
            return subprocess.CompletedProcess(args, 0, "", "")

        with mock.patch.object(engine, "snapshot", return_value=("b2", self.tmp / "b2")), \
             mock.patch.object(engine, "ensure_venv", return_value=self.tmp / "py"), \
             mock.patch.object(engine, "_service_present", return_value=True), \
             mock.patch.object(engine, "current_build", return_value="b1"), \
             mock.patch.object(engine, "start_worker", return_value="launchd w"), \
             mock.patch.object(engine, "engine_cli", cli), \
             mock.patch.object(engine, "start_desk", lambda build: order.append(f"desk on {build}") or "launchd d"), \
             mock.patch.object(engine, "retire", lambda python, keep, wait=True: order.append("retire") or []):
            out = engine.deploy()
        # upkeep moved, then retire, then the server's records of the retired builds
        self.assertEqual(order, ["set-current", "desk on b2", "reconcile", "retire", "forget-versions"])
        self.assertIn("desk: launchd d", out)
        self.assertNotIn("", out)  # reconcile said nothing (nothing changed): no empty line

    def test_the_desk_service_runs_the_current_builds_desk_with_the_workers_path(self):
        build_dir = Path("/b/my builds/abc")
        svc = engine.desk_service(build_dir, build_dir / ".venv/bin/python")
        self.assertEqual(svc.label, f"{engine.LABEL}.desk")
        self.assertEqual(svc.label, engine.DESK_LABEL)
        self.assertEqual(svc.argv, ["/b/my builds/abc/.venv/bin/python", "-m", "engine.desk"])
        self.assertEqual(svc.env, engine.worker_service("abc", build_dir, build_dir / ".venv/bin/python").env)
        self.assertEqual(svc.env["PATH"], os.environ["PATH"])  # gh is found
        self.assertEqual(svc.env["FACTORY_ENGINE_STATE"], str(self.tmp / "state"))
        self.assertIs(svc.restart, hostos.Restart.ALWAYS)  # restarted when it crashes
        self.assertEqual(svc.log, self.tmp / "state" / "desk.log")
        self.assertTrue(plistlib.loads(hostos.Launchd().render(svc)[f"{svc.label}.plist"])["KeepAlive"])
        unit = hostos.Systemd().render(svc)[f"{svc.label}.service"].decode()
        self.assertIn('ExecStart="/b/my builds/abc/.venv/bin/python" "-m" "engine.desk"', unit)
        self.assertIn("Restart=always", unit)
        # Only the desk is signalled: the upgrade it started (same control group) restarts it and must live on.
        # As the worker's: the upgrade the desk starts is outside its reach (its own unit, `spawn_detached`).
        self.assertIn("KillMode=mixed", unit)
        self.assertIn(f"StandardOutput=append:{self.tmp / 'state' / 'desk.log'}", unit)

    def services(self, platform: str, gone_after: int = 0, bootstrap_fails: int = 0,
                 bootstrap_code: int = 0) -> list[list[str]]:
        """Service-manager calls recorded, not made, against a fake launchd whose bootout takes `gone_after` more
        `print`s to finish (it is asynchronous) and whose first `bootstrap_fails` bootstraps fail; the plist and unit
        files in the temp dir."""
        calls: list[list[str]] = []
        loaded: dict[str, int] = {}  # label → prints left until it is gone (-1: loaded and staying)
        fails = [bootstrap_fails]

        def run(cmd, **kw):
            calls.append(cmd)
            if cmd[:2] == ["launchctl", "bootout"]:
                label = cmd[2].rpartition("/")[2]
                if label in loaded:
                    loaded[label] = gone_after
            elif cmd[:2] == ["launchctl", "print"]:
                label = cmd[2].rpartition("/")[2]
                left = loaded.get(label)
                if left is None:
                    return subprocess.CompletedProcess(cmd, 113, "", "not found")
                if left == 0:
                    del loaded[label]
                    return subprocess.CompletedProcess(cmd, 113, "", "not found")
                if left > 0:
                    loaded[label] = left - 1
            elif cmd[:2] == ["launchctl", "bootstrap"]:
                if fails[0]:
                    fails[0] -= 1
                    return subprocess.CompletedProcess(cmd, 5, "", "Bootstrap failed: 5: Input/output error")
                if bootstrap_code:
                    return subprocess.CompletedProcess(cmd, bootstrap_code, "", f"Bootstrap failed: {bootstrap_code}")
                loaded[Path(cmd[3]).stem] = -1
            return subprocess.CompletedProcess(cmd, 0, "", "")  # systemd: every step works, every unit active

        for target, name, value in ((engine, "_run", run), (hostos, "PLATFORM", platform)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        w = mock.patch.object(engine.shutil, "which", lambda name: f"/usr/bin/{name}")
        w.start()
        self.addCleanup(w.stop)
        clock = [0.0]  # the service manager's waits on a clock of the test's own: a sleep moves it, nothing waits
        z = mock.patch.object(hostos, "time", types.SimpleNamespace(
            monotonic=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds)))
        z.start()
        self.addCleanup(z.stop)
        return calls

    def test_a_desk_restart_waits_for_launchd_to_let_go_and_for_its_tearing_down_answer_to_end(self):
        calls = self.services("darwin", gone_after=3, bootstrap_fails=2)
        self.assertEqual(engine.start_desk("b1"), f"launchd {engine.DESK_LABEL} on build b1")
        self.assertEqual(sum(1 for c in calls if c[1:2] == ["bootstrap"]), 3)  # still tearing down twice, then it took
        calls.clear()
        self.assertEqual(engine.start_desk("b2"), f"launchd {engine.DESK_LABEL} on build b2")
        verbs = [c[1] for c in calls if c[0] == "launchctl"]
        first = verbs.index("bootstrap")
        self.assertEqual(verbs[:first].count("print"), 4)  # bootout returned at once; it was gone on the 4th look

    def test_a_long_teardown_is_waited_out_with_no_stop_wait_of_ours(self):
        """launchd's own ExitTimeOut bounds the job's stop; what it says while it tears the job down is waited out."""
        calls = self.services("darwin", bootstrap_fails=10 ** 3)
        self.assertEqual(engine.start_desk("b1"), f"launchd {engine.DESK_LABEL} on build b1")
        self.assertEqual(sum(1 for c in calls if c[1:2] == ["bootstrap"]), 10 ** 3 + 1)

    def test_a_desk_that_wont_start_is_said_and_the_deploy_goes_on(self):
        calls = self.services("darwin", bootstrap_code=78)  # launchd refuses it for another reason
        said = engine.start_desk("b1")
        self.assertIn("did not start on build b1", said)
        self.assertEqual(sum(1 for c in calls if c[1:2] == ["bootstrap"]), 1)  # no use asking again
        order = []
        with mock.patch.object(engine, "snapshot", return_value=("b1", self.tmp / "b1")), \
             mock.patch.object(engine, "ensure_venv", return_value=self.tmp / "py"), \
             mock.patch.object(engine, "_service_present", return_value=True), \
             mock.patch.object(engine, "current_build", return_value="b1"), \
             mock.patch.object(engine, "engine_cli", lambda python, *a, capture=False: order.append(a[0]) or
                               subprocess.CompletedProcess(a, 0, "", "")), \
             mock.patch.object(engine, "retire", lambda python, keep, wait=True: order.append("retire") or []):
            out = engine.deploy()
        self.assertEqual(order, ["set-current", "reconcile", "retire", "forget-versions"])
        self.assertTrue(any(line.startswith("desk: did not start on build b1") for line in out), out)

    def test_a_worker_restart_waits_for_launchd_too(self):
        calls = self.services("darwin", gone_after=2, bootstrap_fails=1)
        engine.start_worker("b1", self.tmp / "b1", self.tmp / "py")
        engine.start_worker("b1", self.tmp / "b1", self.tmp / "py")
        second = [c[1] for c in calls if c[0] == "launchctl"]
        second = second[len(second) - second[::-1].index("bootout") - 1:]  # the restart of a loaded worker
        self.assertEqual(second, ["bootout", "print", "print", "print", "bootstrap"])
        self.assertEqual(sum(1 for c in calls if c[1:2] == ["bootstrap"]), 3)  # 1 failure, then two starts
        self.services("darwin", bootstrap_code=78)  # launchd refuses it
        with self.assertRaises(SystemExit) as caught:
            engine.start_worker("b2", self.tmp / "b2", self.tmp / "py")
        self.assertIn("did not start", str(caught.exception))

    def test_on_systemd_a_running_worker_is_never_restarted_from_under_its_runs(self):
        calls = self.services("linux")
        engine.start_worker("b1", self.tmp / "b1", self.tmp / "py")
        self.assertIn(["systemctl", "--user", "start", f"{engine.service_label('b1')}.service"], calls)
        self.assertFalse([c for c in calls if "restart" in c])

    def test_an_agent_that_does_not_start_fails_the_join(self):
        self.services("darwin", bootstrap_code=78)  # launchd refuses it
        with self.assertRaises(SystemExit) as caught:
            engine.start_agent()
        self.assertIn("the agent did not start", str(caught.exception))

    def test_on_systemd_a_deploy_from_the_desk_is_a_unit_of_its_own(self):
        calls = self.services("linux")
        log = self.tmp / "d.log"
        spawned = engine.spawn_detached("factory-deploy-20261118T090000Z", ["sh", "-c", "true"], self.tmp, log)
        self.assertEqual((spawned.how, spawned.unit), ("systemd unit factory-deploy-20261118T090000Z",
                                                       "factory-deploy-20261118T090000Z"))
        (cmd,) = calls
        self.assertEqual(cmd[:4], ["systemd-run", "--user", "--unit=factory-deploy-20261118T090000Z", "--collect"])
        self.assertIn(f"StandardOutput=append:{log}", cmd)
        self.assertIn(f"--working-directory={self.tmp}", cmd)
        self.assertIn(f"--setenv=PATH={os.environ['PATH']}", cmd)
        self.assertEqual(cmd[cmd.index("--") + 1:], ["sh", "-c", "true"])

    @unittest.skipIf(isolation.IN_A_RUN, "a flow step's box refuses `ps`: this test reads the process group through it")
    def test_elsewhere_a_deploy_from_the_desk_is_a_session_of_its_own(self):
        log = self.tmp / "d.log"
        with mock.patch.object(hostos, "PLATFORM", "darwin"):
            spawned = engine.spawn_detached("x", ["sh", "-c", "ps -o pgid= -p $$; echo $$"], self.tmp, log)
        self.assertIn("its own session", spawned.how)
        for _ in range(100):
            lines = log.read_text().split() if log.is_file() else []
            if len(lines) == 2:
                break
            time.sleep(0.05)
        self.assertEqual(len(lines), 2, lines)
        self.assertEqual(lines[0], lines[1])  # it leads a process group (and session) of its own…
        self.assertNotEqual(int(lines[0]), os.getpgrp())  # …not this process's, which a service manager stops

    def test_the_desk_restarts_only_when_its_service_changes(self):
        for platform in ("darwin", "linux"):
            with self.subTest(platform):
                calls = self.services(platform)
                self.assertIsNotNone(engine.start_desk("b1"))
                restart = ["bootstrap"] if platform == "darwin" else ["restart"]
                self.assertTrue(any(c[1:2] == restart or c[2:3] == restart for c in calls), calls)
                calls.clear()
                self.assertIsNone(engine.start_desk("b1"))  # already runs exactly this: left alone
                self.assertFalse([c for c in calls if "bootstrap" in c or "restart" in c])
                self.assertIsNotNone(engine.start_desk("b2"))  # a new build: restarted onto it
                self.assertTrue(any("bootstrap" in c or "restart" in c for c in calls))
                engine.stop_desk()
                folder = hostos.MANAGERS[platform].folder(self.tmp / "home")
                self.assertFalse([p for p in folder.glob(f"{engine.DESK_LABEL}.*")])

    def test_the_desk_is_never_taken_for_a_worker(self):
        calls = self.services("darwin")
        for build in ("b1", "b2", "desk"):  # a stray directory named like the desk is not a build
            (engine.BUILDS / build).mkdir(parents=True)
        self.assertEqual(engine.installed_builds(), ["b1", "b2"])
        with self.assertRaises(ValueError):
            engine.service_label("desk")
        for build in ("b1", "b2"):
            engine.worker_log(build).parent.mkdir(parents=True, exist_ok=True)
            engine.worker_log(build).write_text("started\n")
        drained = subprocess.CompletedProcess([], 0, json.dumps({"b1": {"may_stop": True, "said": "drained"}}), "")
        with mock.patch.object(engine, "engine_cli", return_value=drained) as cli:
            self.assertEqual(engine.retire(self.tmp / "py", keep="b2"), ["retired build b1 (drained)"])
        # every old build asked once, at once: one not drained yet is kept for a later upgrade, never waited for
        cli.assert_called_once_with(self.tmp / "py", "drained", "--build-id", "b1", "--json", capture=True)
        self.assertFalse(engine.worker_log("b1").exists())  # a retired build's log leaves the live ones
        self.assertEqual((engine.retired_logs() / "worker-b1.log").read_text(), "started\n")  # kept: a stall can be read
        self.assertTrue(engine.worker_log("b2").exists())
        (engine.BUILDS / "b3").mkdir(parents=True)
        engine.worker_log("b3").write_text("started\n")
        pinned = subprocess.CompletedProcess([], 1, json.dumps({"b3": {"may_stop": False, "said": "1 open run(s)"}}), "")
        with mock.patch.object(engine, "engine_cli", return_value=pinned) as cli:
            self.assertEqual(engine.retire(self.tmp / "py", keep="b2"),
                             ["build b3 kept: 1 open run(s); it is retired at an upgrade after that"])
        cli.assert_called_once_with(self.tmp / "py", "drained", "--build-id", "b3", "--json", capture=True)
        unreadable = subprocess.CompletedProcess([], 2, "", "no server")
        with mock.patch.object(engine, "engine_cli", return_value=unreadable):
            self.assertEqual(engine.retire(self.tmp / "py", keep="b2"),
                             ["builds b3 kept: whether they are drained could not be read (no server)"])
        self.assertTrue(engine.worker_log("b3").exists())  # a build that still runs keeps its log
        with mock.patch.object(engine, "compose"):
            engine.main(["stop"])
        workers = [c for c in calls if c[:2] == ["launchctl", "bootout"] and not c[2].endswith(".desk")]
        self.assertEqual([c[2].rpartition("/")[2] for c in workers],
                         [f"{engine.LABEL}.b1", f"{engine.LABEL}.b2", f"{engine.LABEL}.b3"])
        self.assertTrue([c for c in calls if c[:2] == ["launchctl", "bootout"] and c[2].endswith("/" + engine.DESK_LABEL)])

    def build_with_stores(self, build: str, stores_py: str | None) -> None:
        sf = engine.BUILDS / build / "plugins" / "factory" / "sfactory"
        sf.mkdir(parents=True)
        if stores_py is not None:
            (sf / "stores.py").write_text(stores_py)

    def test_an_upgrade_deletes_the_stores_files_no_installed_build_uses_and_says_which(self):
        own = (ROOT / "plugins/factory/sfactory/stores.py").read_text()
        runs = stores.BY_NAME["runs"].version
        state = engine.state_dir()
        state.mkdir(parents=True)
        current = {s.name: s.file for s in stores.STORES}
        for name in (f"runs.v{runs - 1}.db", f"runs.v{runs - 1}.db-wal", f"runs.v{runs - 1}.db-shm", current["runs"],
                     "api.db", current["api"], "tasks.db", "registry.db", "actions.jsonl"):
            (state / name).write_text("x")
        (state / current["production-events"]).mkdir()
        self.build_with_stores("b2", own)
        older = own.replace(f'Store("runs", {runs}, ', f'Store("runs", {runs - 1}, ')
        self.assertNotEqual(older, own)
        self.build_with_stores("b1", older)  # an older build still installed: its run log stays
        self.assertEqual(engine.prune_stores("b2"), ["deleted old store files: api.db"])
        self.assertTrue((state / f"runs.v{runs - 1}.db").exists())
        self.build_with_stores("b0", None)  # a build older than stores.py: which files it uses can't be told
        self.assertEqual(engine.prune_stores("b2"), ["store files kept: build b0 can't say which it uses"])
        self.build_with_stores("bx", "class Store:\n    pass\nSTORES = (Store(),)\n")  # another shape of Store
        subprocess.run(["rm", "-rf", str(engine.BUILDS / "b0")], check=True)
        self.assertEqual(engine.prune_stores("b2"), ["store files kept: build bx can't say which it uses"])
        self.assertEqual(engine.prune_stores("b0"), ["store files kept: build b0's stores can't be read"])
        self.assertTrue((state / f"runs.v{runs - 1}.db-wal").exists())
        for build in ("bx", "b1"):
            subprocess.run(["rm", "-rf", str(engine.BUILDS / build)], check=True)
        self.assertEqual(engine.prune_stores("b2"),  # only the current build is left: nothing older stays
                         [f"deleted old store files: runs.v{runs - 1}.db, runs.v{runs - 1}.db-shm, "
                          f"runs.v{runs - 1}.db-wal"])
        self.assertEqual(sorted(p.name for p in state.iterdir()),
                         sorted([current["runs"], current["api"], current["production-events"], "tasks.db",
                                 "registry.db", "actions.jsonl"]))
        self.assertEqual(engine.prune_stores("b2"), [])  # nothing left to delete: nothing said

    def test_a_store_file_a_services_environment_names_is_never_deleted(self):
        self.build_with_stores("b2", (ROOT / "plugins/factory/sfactory/stores.py").read_text())
        state = engine.state_dir()
        state.mkdir(parents=True)
        (state / "runs.db").write_text("x")
        (state / "api.db").write_text("x")
        svc = engine.worker_service("b2", engine.BUILDS / "b2", self.tmp / "py")
        svc.env["FACTORY_RUNS_DB"] = str(state / "runs.db")
        label = engine.service_label("b2")
        for platform, sm in hostos.MANAGERS.items():
            folder = sm.folder(self.tmp / "home")
            folder.mkdir(parents=True)
            for name, content in sm.render(svc).items():
                (folder / name).write_bytes(content)
        for platform in ("darwin", "linux"):
            with mock.patch.object(hostos, "PLATFORM", platform), \
                 mock.patch.object(engine.shutil, "which", lambda name: f"/usr/bin/{name}"):
                self.assertEqual(engine._service_env(label)["FACTORY_RUNS_DB"], str(state / "runs.db"))
                self.assertEqual(engine._engine_labels(), [label])
                if platform == "darwin":
                    self.assertEqual(engine.prune_stores("b2"), ["deleted old store files: api.db"])
        self.assertTrue((state / "runs.db").exists())  # the service's run log, though no longer this one's name

    def test_a_deploy_whose_reconcile_failed_says_so_and_still_retires_what_is_drained(self):
        retired = []
        with mock.patch.object(engine, "snapshot", return_value=("b1", self.tmp / "b1")), \
             mock.patch.object(engine, "ensure_venv", return_value=self.tmp / "py"), \
             mock.patch.object(engine, "_service_present", return_value=True), \
             mock.patch.object(engine, "current_build", return_value="b1"), \
             mock.patch.object(engine, "engine_cli", lambda python, *a, capture=False: subprocess.CompletedProcess(
                               a, 1 if a[0] == "reconcile" else 0, "", "no server" if a[0] == "reconcile" else "")), \
             mock.patch.object(engine, "start_desk", return_value=None), \
             mock.patch.object(engine, "retire", lambda python, keep: retired.append(keep) or []), \
             mock.patch.object(engine, "prune_stores", return_value=[]):
            out = engine.deploy()
        self.assertEqual(retired, ["b1"])  # read once either way: nothing is waited for
        self.assertIn("reconcile failed, so the engine's upkeep was not moved: old builds it holds are kept", out)

    def test_a_deploy_ends_by_deleting_old_store_files(self):
        with mock.patch.object(engine, "snapshot", return_value=("b1", self.tmp / "b1")), \
             mock.patch.object(engine, "ensure_venv", return_value=self.tmp / "py"), \
             mock.patch.object(engine, "_service_present", return_value=True), \
             mock.patch.object(engine, "current_build", return_value="b1"), \
             mock.patch.object(engine, "engine_cli", lambda python, *a, capture=False: subprocess.CompletedProcess(
                               a, 0, "deleted 1 old build version(s) from the server: b0\n" if a[0] == "forget-versions"
                               else "", "")), \
             mock.patch.object(engine, "start_desk", return_value=None), \
             mock.patch.object(engine, "retire", return_value=["retired build b0 (drained)"]), \
             mock.patch.object(engine, "prune_stores", return_value=["deleted old store files: runs.v3.db"]):
            out = engine.deploy()
        self.assertEqual(out[-3:], ["retired build b0 (drained)", "deleted 1 old build version(s) from the server: b0",
                                    "deleted old store files: runs.v3.db"])

    def test_start_starts_the_desk_on_the_current_build(self):
        engine.SHARE.mkdir(parents=True)
        engine.CURRENT.write_text("b1")
        with mock.patch.object(engine, "server_up"), mock.patch.object(engine, "start_desk") as desk:
            engine.main(["start"])
        desk.assert_called_once_with("b1")

    def test_the_source_is_the_main_worktree_never_a_linked_one(self):
        repo = self.checkout()
        linked = self.tmp / "agent-worktree"
        git("worktree", "add", "-q", "-b", "agent", str(linked), cwd=repo)
        self.assertEqual(engine.main_worktree(linked), repo.resolve())
        engine.record_source(linked)
        self.assertEqual(engine.recorded_source(), engine.home_form(repo))
        self.assertEqual(engine.main_worktree(self.tmp), self.tmp.resolve())  # not a checkout: itself

    def test_a_holder_that_died_is_not_running(self):
        engine.SHARE.mkdir(parents=True)
        dead = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
        engine.DEPLOY_LOCK.write_text(f"upgrade (pid {dead.stdout.strip()}) since then\n")
        self.assertIsNone(engine.deploy_running())
        # A line whose pid is alive (reused after a reboot, or a kill -9 left it) is not a holder either: the lock is.
        engine.DEPLOY_LOCK.write_text(f"upgrade (pid {os.getpid()}) since then\n")
        self.assertIsNone(engine.deploy_running())
        with engine.deploy_lock("upgrade"):  # and the lock itself is free
            pass

    def test_asking_who_deploys_never_makes_a_deploy_fail(self):
        engine.SHARE.mkdir(parents=True)
        stop = threading.Event()

        def ask():
            while not stop.is_set():
                engine.deploy_running()

        askers = [threading.Thread(target=ask) for _ in range(4)]
        for t in askers:
            t.start()
        try:
            for _ in range(50):
                with engine.deploy_lock("upgrade"):
                    pass
        finally:
            stop.set()
            for t in askers:
                t.join()

    def test_a_deploy_is_refused_only_by_a_deploy_never_by_one_asking_and_with_no_time_of_its_own(self):
        """Asking who deploys and taking the deploy lock pass one at a time through the gate, held by either only for
        an instant: so a refusal means a deploy holds the lock, decided by the lock alone, with no waiting time."""
        import inspect

        self.assertFalse(hasattr(engine, "LOCK_PATIENCE"))
        self.assertNotIn("timeout", inspect.signature(engine.newer_reads).parameters)  # its activity bounds it
        self.assertNotIn("sleep", inspect.getsource(engine.deploy_lock))
        engine.SHARE.mkdir(parents=True)
        with engine.deploy_lock("upgrade"):
            with self.assertRaises(SystemExit):  # the gate is free, the lock is held: refused at once
                with engine.deploy_lock("upgrade"):
                    pass
            with engine.locks.held(engine.DEPLOY_GATE):  # a deploy's check waits out an asker in the gate
                self.assertIsNotNone(engine.DEPLOY_GATE)
        got: list[str | None] = []
        with engine.locks.held(engine.DEPLOY_GATE):  # someone in the gate: the next one waits for them, then checks
            asker = threading.Thread(target=lambda: got.append(engine.deploy_running()))
            asker.start()
            asker.join(0.3)
            self.assertTrue(asker.is_alive())
        asker.join()
        self.assertEqual(got, [None])

    def test_start_and_stop_are_refused_while_a_deploy_runs(self):
        with engine.deploy_lock("upgrade"):
            for cmd in ("start", "stop"):
                with mock.patch.object(engine, "server_up") as up, mock.patch.object(engine, "compose") as comp, \
                     self.assertRaises(SystemExit) as caught:
                    engine.main([cmd])
                up.assert_not_called()
                comp.assert_not_called()
                self.assertIn("upgrade (pid", str(caught.exception))

    def test_host_commands_answer_help_and_refuse_what_they_dont_take(self):
        """`upgrade --help` once ran an upgrade: a host command never acts on arguments it doesn't know."""
        for argv in (["upgrade", "--help"], ["install", "-h"], ["start", "--help"], ["stop", "-h"]):
            with mock.patch.object(engine, "server_up") as up, mock.patch.object(engine, "compose") as comp, \
                 mock.patch.object(engine, "deploy") as dep, mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(engine.main(argv), 0, argv)
            for m in (up, comp, dep):
                m.assert_not_called()
            self.assertIn("factory engine upgrade", out.getvalue())
        for argv in (["upgrade", "now"], ["install", "--repos", "x"], ["start", "--all"], ["stop", "x"]):
            with mock.patch.object(engine, "server_up") as up, mock.patch.object(engine, "compose") as comp, \
                 self.assertRaises(SystemExit) as caught:
                engine.main(argv)
            up.assert_not_called()
            comp.assert_not_called()
            self.assertIn("doesn't take", str(caught.exception))

    def test_a_second_deploy_is_refused_while_one_runs(self):
        with engine.deploy_lock("upgrade"):
            with mock.patch.object(engine, "server_up") as up, self.assertRaises(SystemExit) as caught:
                engine.main(["upgrade"])
            up.assert_not_called()
            self.assertIn(f"upgrade (pid {os.getpid()}) since", str(caught.exception))
            # Another process sees it too (flock is per open file, and goes with its holder).
            probe = subprocess.run([sys.executable, "-c", (
                "import fcntl, os, sys; fd = os.open(sys.argv[1], os.O_RDWR)\n"
                "try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\nexcept BlockingIOError: sys.exit(3)"),
                str(engine.DEPLOY_LOCK)])
            self.assertEqual(probe.returncode, 3)
        with engine.deploy_lock("upgrade"):  # free again
            pass

    def test_the_database_password_is_made_once_and_private(self):
        engine.ensure_env_file()
        first = engine.ENV_FILE.read_text()
        engine.ensure_env_file()
        self.assertEqual(engine.ENV_FILE.read_text(), first)
        self.assertTrue(first.startswith("ENGINE_DB_PASSWORD=") and len(first) > 30)
        self.assertEqual(stat.S_IMODE(engine.ENV_FILE.stat().st_mode), 0o600)

    def test_the_desk_token_is_made_once_and_private(self):
        self.assertIsNone(engine.read_desk_token())  # reading never makes it
        self.assertFalse(engine.DESK_TOKEN.exists())
        token = engine.desk_token()
        self.assertEqual(engine.desk_token(), token)
        self.assertGreaterEqual(len(token), 40)
        self.assertEqual(engine.DESK_TOKEN.parent, engine.CONFIG_DIR)
        self.assertEqual(stat.S_IMODE(engine.DESK_TOKEN.stat().st_mode), 0o600)
        engine.DESK_TOKEN.chmod(0o644)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(engine.read_desk_token(), token)  # a loose mode is repaired, and said
        self.assertEqual(stat.S_IMODE(engine.DESK_TOKEN.stat().st_mode), 0o600)
        self.assertIn("made it 0600", err.getvalue())
        engine.DESK_TOKEN.write_text("")  # emptied by hand: a new token, private again
        fresh = engine.desk_token()
        self.assertNotEqual(fresh, token)
        self.assertEqual(stat.S_IMODE(engine.DESK_TOKEN.stat().st_mode), 0o600)

    def test_the_source_head_is_read_with_local_git(self):
        self.assertIsNone(engine.source_head())  # no deploy recorded one yet
        repo = self.checkout()
        engine.record_source(repo)
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
        with mock.patch.object(engine.subprocess, "run", wraps=engine.subprocess.run) as run:
            self.assertEqual(engine.source_head(), (engine.home_form(repo), head, "main"))
        self.assertFalse([c for c in run.call_args_list if "fetch" in c.args[0]])
        git("checkout", "-q", "--detach", cwd=repo)
        self.assertEqual(engine.source_head(), (engine.home_form(repo), head, None))

    def stub_source(self, reads: bool, ci: bool = True) -> Path:
        """A source checkout whose `sfactory` reads any ref (or refuses every one), recorded as the deploy source; with
        `ci` False its Config has no `[ci]` as this build knows it (a later factory reshaped it)."""
        repo = self.checkout()
        pkg = repo / "plugins" / "factory" / "sfactory"
        (pkg / "merge").mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text("")
        (pkg / "config.py").write_text(  # a reading answers with the repo's [ci], as the real reader's Config has it
            "from types import SimpleNamespace\n\ndef load_ref(root, ref):\n"
            + (("    return SimpleNamespace(ci=SimpleNamespace(gate='CI OK', plumbing=('CI retry',)))\n" if ci
                else "    return SimpleNamespace(checks=SimpleNamespace())\n") if reads
               else "    raise ValueError('no')\n"))
        (pkg / "flow.py").write_text("import contextlib\n\n@contextlib.contextmanager\ndef at_ref(root, ref):\n    yield None\n")
        (pkg / "merge" / "__init__.py").write_text("")
        (pkg / "merge" / "settings.py").write_text(  # the source's own mapping of [ci], as merge_settings.ci_fields
            "def ci_fields(cfg):\n    return {'gate_check': cfg.ci.gate, 'non_gating': tuple(cfg.ci.plumbing)}\n")
        git("add", "-A", cwd=repo)
        git("commit", "-qm", "stub", cwd=repo)
        engine.record_source(repo)
        engine.set_deploy_source({"from": "checkout", "path": str(repo)})  # what a deploy would build: this tree
        return repo

    def test_a_repo_ahead_of_the_engine_is_told_from_one_that_is_wrong(self):
        self.assertFalse(engine.newer_reads(self.tmp, "origin/main"))  # no source on disk: nothing can be said
        self.stub_source(reads=True)
        self.assertTrue(engine.newer_reads(self.tmp, "origin/main"))  # the source reads it, the running build did not
        self.stub_source(reads=False)
        self.assertFalse(engine.newer_reads(self.tmp, "origin/main"))  # the source refuses it too: the repo's own

    def test_what_the_source_reads_of_a_repo_is_its_ci_gate_from_the_one_run_of_its_code(self):
        self.assertIsNone(engine.source_reads(self.tmp, "origin/main"))  # no source on disk: nothing can be said
        self.stub_source(reads=True)
        with mock.patch.object(engine.subprocess, "run", wraps=engine.subprocess.run) as run:
            self.assertEqual(engine.source_reads(self.tmp, "origin/main"),
                             engine.SourceRead({"gate_check": "CI OK", "non_gating": ["CI retry"]}))
        self.assertEqual(len([c for c in run.call_args_list if engine.READS_CODE in c.args[0]]), 1)  # one process
        self.stub_source(reads=False)
        self.assertIsNone(engine.source_reads(self.tmp, "origin/main"))  # refused by the source too
        import inspect
        self.assertEqual(inspect.getsource(engine).count("READS_CODE, "), 1)  # the one runner of the source's code

    def test_a_source_that_reads_the_repo_still_reads_it_when_its_ci_cannot_be_said(self):
        # Whether the source's code reads the repo is `load_ref` and `at_ref` alone: a later factory that reshapes [ci]
        # leaves the repo "ahead of the engine", with no CI fields and why, never "its settings are refused".
        self.stub_source(reads=True, ci=False)
        got = engine.source_reads(self.tmp, "origin/main")
        assert got is not None
        self.assertIsNone(got.ci)
        self.assertIn("AttributeError", got.ci_problem)
        self.assertTrue(engine.newer_reads(self.tmp, "origin/main"))

    def test_what_the_source_printed_is_read_without_raising(self):
        for out in ("", "a line of its own\n", "[1, 2]", '{"ci": "CI OK"}', '{"ci": null, "problem": "KeyError: ci"}'):
            with self.subTest(out=out):
                got = engine._said_ci(out)
                self.assertIsNone(got.ci)
                self.assertTrue(got.ci_problem)
        self.assertEqual(engine._said_ci('noise\n{"ci": {"gate_check": ""}}\n'), engine.SourceRead({"gate_check": ""}))

    def test_a_retired_builds_log_is_kept_for_the_run_log_retention(self):
        engine.retired_logs().mkdir(parents=True)
        old, young = engine.retired_logs() / "worker-b1.log", engine.retired_logs() / "worker-b2.log"
        old.write_text("the stall\n")
        young.write_text("the build before\n")
        days = engine.Shared.retention_days  # the run log's retention, as engine.toml has it by default
        past = time.time() - (days * 86400 + 60)
        os.utime(old, (past, past))
        self.assertEqual(engine.prune_retired_logs(days), ["worker-b1.log"])
        self.assertEqual([p.name for p in engine.retired_logs().iterdir()], ["worker-b2.log"])
        self.assertEqual(engine.prune_retired_logs(days), [])
        shutil.rmtree(engine.retired_logs())
        self.assertEqual(engine.prune_retired_logs(days), [])  # none retired yet: nothing to do

    def test_a_source_at_the_running_commit_is_never_ahead(self):
        repo = self.stub_source(reads=True)
        head = engine.source_head()[1]
        with mock.patch.object(engine, "current_build", lambda: "b1"), \
                mock.patch.object(engine, "build_commit", lambda build: head):
            self.assertFalse(engine.newer_reads(self.tmp, "origin/main"))
        self.assertTrue(repo.is_dir())

    def test_a_check_that_cannot_run_says_nothing(self):
        self.stub_source(reads=True)
        with mock.patch.object(engine.subprocess, "run", side_effect=OSError("python is gone")):
            self.assertFalse(engine.newer_reads(self.tmp, "origin/main"))

    def test_the_build_id_of_a_commit_is_what_deploying_it_would_make(self):
        repo = self.checkout()
        head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        before = engine.commit_build_id(repo, head)
        self.assertEqual(before, engine.snapshot(repo)[0])  # the same answer without making a build
        (repo / "docs" / "d.md").write_text("only docs changed\n")
        git("commit", "-qam", "docs", cwd=repo)
        docs = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(engine.commit_build_id(repo, docs), before)  # a merge that changes no worker file: same build
        (repo / "engine" / "engine" / "a.py").write_text("x = 2\n")
        git("commit", "-qam", "code", cwd=repo)
        self.assertNotEqual(engine.commit_build_id(repo, "HEAD"), before)
        self.assertEqual(list(engine.BUILDS.glob("staging-*")), [])  # asking leaves nothing behind

    def test_engine_toml_keeps_a_hand_written_table_when_a_machine_edits_it(self):
        # `[feeds."owner/repo"]` was never writable: the first CLI or Desk edit after one would have crashed
        engine.CONFIG_DIR.mkdir(parents=True)
        engine.SETTINGS.write_text('repos = ["~/a"]\n\n[feeds."owner/repo"]\npull_seconds = 45\n'
                                   '\n[feeds."machine/delivery"]\npull_seconds = 15\nreconcile_seconds = 900\n')
        engine.add_repos(["~/b"])
        engine.set_setting("unattended", False)
        self.assertEqual(engine.settings(), {"repos": ["~/a", "~/b"], "unattended": False,
                                             "feeds": {"owner/repo": {"pull_seconds": 45},
                                                       "machine/delivery": {"pull_seconds": 15, "reconcile_seconds": 900}}})
        self.assertNotIn('"pull_seconds"', engine.SETTINGS.read_text())  # a plain key is written bare

    def test_the_deploy_source_is_one_file_beside_the_builds_and_defaults_to_a_clone_of_origin(self):
        self.assertEqual(engine.deploy_source_config().source, "origin")
        before, after = engine.set_deploy_source({"from": "checkout"})
        self.assertEqual((before.source, after.source), ("origin", "checkout"))
        self.assertEqual(engine.DEPLOY_SOURCE.read_text(), 'from = "checkout"\n')
        self.assertFalse(engine.SETTINGS.exists())  # engine.toml never learned a key an older build would refuse
        with self.assertRaises(engine.enginesource.SourceError):
            engine.set_deploy_source({"from": "ftp"})
        self.assertEqual(engine.DEPLOY_SOURCE.read_text(), 'from = "checkout"\n')  # a refused change writes nothing
        engine.set_deploy_source({"from": "origin"})
        self.assertFalse(engine.DEPLOY_SOURCE.exists())

    def test_the_default_source_clones_the_origin_of_the_checkout_the_engine_came_from(self):
        repo = self.checkout()
        remote = self.tmp / "remote.git"
        git("init", "-q", "--bare", str(remote), cwd=self.tmp)
        git("remote", "add", "origin", str(remote), cwd=repo)
        git("push", "-q", "origin", "main", cwd=repo)
        engine.record_source(repo)
        source = engine.deploy_source()
        self.assertEqual((source.url, source.root), (str(remote), engine.DEPLOY_CLONE))
        source.refresh()
        self.assertEqual(source.head(), subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True,
                                                      text=True).stdout.strip())
        self.assertIsInstance(engine.deploy_source(engine.enginesource.Config(source="checkout")), engine.enginesource.Checkout)

    def test_a_snapshot_is_the_committed_code_named_by_its_build_id(self):
        repo = self.checkout()
        (repo / "engine/engine/a.py").write_text("x = 'uncommitted'\n")  # not in HEAD: not in the build
        build, path = engine.snapshot(repo)
        self.assertEqual((path / "engine/engine/a.py").read_text(), "x = 1\n")
        self.assertTrue((path / "plugins/factory/sfactory/c.py").is_file())
        self.assertFalse((path / "docs").exists())
        self.assertEqual(build, engine.build_id(path))
        self.assertEqual(engine.snapshot(repo), (build, path))  # same commit, same build, nothing new
        self.assertEqual(engine.installed_builds(), [build])

    def test_each_build_records_the_latest_commit_it_was_taken_from(self):
        repo = self.checkout()

        def head() -> str:
            return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()

        build, path = engine.snapshot(repo)
        self.assertEqual(engine.build_commit(build), head())
        (repo / "docs/d.md").write_text("more docs\n")
        git("commit", "-qam", "docs", cwd=repo)
        self.assertEqual(engine.snapshot(repo), (build, path))  # docs only: the same build ...
        self.assertEqual(engine.build_commit(build), head())  # ... now known to match the newer commit
        self.assertEqual(engine.build_id(path), build)  # COMMIT is not an input of the Build ID
        self.assertEqual((path / engine.COMMIT).read_text(), head() + "\n")

    def test_a_docs_change_is_the_same_build_and_a_runner_change_is_not(self):
        repo = self.checkout()
        first = engine.build_id(repo)
        (repo / "docs/d.md").write_text("more docs\n")
        self.assertEqual(engine.build_id(repo), first)
        (repo / "plugins/factory/sfactory/c.py").write_text("z = 4\n")
        self.assertNotEqual(engine.build_id(repo), first)

    def test_what_the_build_reads_at_run_time_is_part_of_its_id_not_only_the_code(self):
        repo = self.checkout()
        first = engine.build_id(repo)
        for rel in ("plugins/factory/reports/default.html", "plugins/factory/templates/readme.md", "plugins/factory/sdlc/flows/x.json",
                    "engine/infra/docker-compose.yml"):  # the server's images: each deploy applies its build's copy
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("one\n")
            made = engine.build_id(repo)
            self.assertNotEqual(made, first, rel)  # a changed template, flow or image is a new build, never the old copy relabelled
            path.write_text("two\n")
            self.assertNotEqual(engine.build_id(repo), made, rel)
            first = engine.build_id(repo)
        (repo / "plugins/factory/sfactory/__pycache__").mkdir()
        (repo / "plugins/factory/sfactory/__pycache__/c.pyc").write_text("cache")
        self.assertEqual(engine.build_id(repo), first)  # a cache is not part of it

    def test_the_worker_service_runs_its_own_build_and_may_stop_gracefully(self):
        svc = engine.worker_service("abc123", Path("/b/abc123"), Path("/b/abc123/.venv/bin/python"))
        self.assertEqual(svc.argv, ["/b/abc123/.venv/bin/python", "-m", "engine.worker", "--build-id", "abc123"])
        self.assertEqual(svc.cwd, Path("/b/abc123"))
        self.assertIs(svc.restart, hostos.Restart.ALWAYS)
        # the worker's own graceful shutdown (stop_grace), then a cancelled activity's stop of its children (stop_grace)
        self.assertEqual(svc.stop_timeout, 2 * engine.shared().stop_grace)
        self.assertNotIn("ThrottleInterval", plistlib.loads(hostos.Launchd().render(svc)[f"{svc.label}.plist"]))
        self.assertIn("PATH", svc.env)
        plist = plistlib.loads(hostos.Launchd().render(svc)[f"{svc.label}.plist"])
        self.assertTrue(plist["KeepAlive"])
        self.assertEqual(plist["ExitTimeOut"], svc.stop_timeout)

    def test_repos_are_stored_absolute_unless_typed_with_a_tilde(self):
        engine.add_repos([".", "~/Dev/x"])
        self.assertEqual(engine.settings()["repos"], [str(Path(".").resolve()), "~/Dev/x"])

    def test_an_interrupted_environment_build_is_redone_not_used(self):
        build = self.tmp / "b"
        build.mkdir()
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            if cmd[1:3] == ["-m", "venv"]:
                (build / ".venv" / "bin").mkdir(parents=True)
                (build / ".venv" / "bin" / "python").write_text("")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.CompletedProcess(cmd, 1, "", "network down")  # pip fails

        with mock.patch.object(engine, "_run", run), self.assertRaises(SystemExit):
            engine.ensure_venv(build)
        self.assertFalse((build / ".venv").exists())
        with mock.patch.object(engine, "_run", lambda cmd, **kw: (run(cmd) if "venv" in cmd else
                                                                   subprocess.CompletedProcess(cmd, 0, "", ""))):
            python = engine.ensure_venv(build)
        self.assertTrue((build / ".venv" / ".complete").is_file())
        self.assertEqual(python, build / ".venv" / "bin" / "python")

    def test_the_systemd_unit_lets_the_worker_stop_its_agents_and_quotes_paths(self):
        svc = engine.worker_service("abc", Path("/b/my builds/abc"), Path("/b/my builds/abc/.venv/bin/python"))
        unit = hostos.Systemd().render(svc)[f"{svc.label}.service"].decode()
        self.assertIn("KillMode=mixed", unit)
        self.assertIn('ExecStart="/b/my builds/abc/.venv/bin/python" "-m" "engine.worker"', unit)
        self.assertIn('WorkingDirectory="/b/my builds/abc"', unit)
        self.assertIn(f"TimeoutStopSec={svc.stop_timeout}", unit)
        self.assertNotIn("RestartSec", unit)  # the manager's own crash throttle

    def test_start_leaves_running_workers_alone(self):
        engine.BUILDS.mkdir(parents=True)
        (engine.BUILDS / "abc").mkdir()
        with mock.patch.object(engine, "server_up"), mock.patch.object(engine, "_service_present", return_value=True), \
             mock.patch.object(engine, "start_worker") as start:
            engine.main(["start"])
        start.assert_not_called()

    def test_engine_commands_need_an_install(self):
        with self.assertRaises(SystemExit) as caught:
            engine.main(["status"])
        self.assertIn("not installed", str(caught.exception))


class EngineLeaveTest(unittest.TestCase):
    """`factory engine backup | uninstall`: a backup holds no secret, uninstall backs up first, never leaves a service
    file behind, and refuses while a worktree holds work that is on no remote."""

    def setUp(self):
        EngineInstallTest.setUp(self)  # the same isolation: every path in a temp dir, no service manager
        p = mock.patch.object(hostos, "PLATFORM", "darwin")  # its services as launchd keeps them
        p.start()
        self.addCleanup(p.stop)
        agents = hostos.Launchd().folder(self.tmp / "home")
        self.state = self.tmp / "state"
        (self.state / "worktrees").mkdir(parents=True)
        (self.state / "actions.jsonl").write_text("{}\n")
        import sqlite3

        with contextlib.closing(sqlite3.connect(self.state / "registry.db")) as con:
            con.execute("CREATE TABLE machines (id TEXT)")
            con.execute("INSERT INTO machines VALUES ('m1')")
            con.commit()
        engine.CONFIG_DIR.mkdir(parents=True)
        engine.SETTINGS.write_text('machine = "m1"\n')
        engine.ENV_FILE.write_text("ENGINE_DB_PASSWORD=secret\n")
        engine.DESK_TOKEN.write_text("token\n")
        (engine.BUILDS / "b1").mkdir(parents=True)
        (engine.BUILDS / "b1" / engine.COMMIT).write_text("c0ffee\n")
        engine.CURRENT.write_text("b1")
        agents.mkdir(parents=True)
        for label in (f"{engine.LABEL}.b1", engine.DESK_LABEL, "com.other.app"):
            (agents / f"{label}.plist").write_text("x")

    def no_docker(self):
        which = mock.patch.object(engine.shutil, "which", lambda tool: None if tool == "docker" else "/usr/bin/" + tool)
        folders = mock.patch.object(hostos, "TOOL_DIRS", {})  # no app folder has one either
        stack = contextlib.ExitStack()
        stack.enter_context(which)
        stack.enter_context(folders)
        return stack

    def test_a_backup_holds_the_state_and_settings_and_never_a_secret(self):
        import tarfile

        with self.no_docker():
            archive, said = engine.backup(self.tmp / "out")
        self.assertEqual(stat.S_IMODE(archive.stat().st_mode), 0o600)
        with tarfile.open(archive) as tar:
            names = [n.split("/", 1)[1] for n in tar.getnames() if "/" in n]
            manifest = tar.extractfile(f"{archive.name[:-7]}/MANIFEST.txt").read().decode()
        self.assertIn("state/actions.jsonl", names)
        self.assertIn("state/registry.db", names)
        self.assertIn("engine.toml", names)
        self.assertFalse([n for n in names if "token" in n or n.endswith("engine.env") or n.startswith("state/worktrees")])
        self.assertIn("machine: m1", manifest)
        self.assertIn("no Docker here", said[0])

    def test_a_dry_run_says_everything_it_would_remove_and_removes_nothing(self):
        with self.no_docker(), mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(engine.main(["uninstall", "--dry-run"]), 0)
        said = out.getvalue()
        for what in (f"{engine.LABEL}.b1", engine.DESK_LABEL, "state", "engine.toml"):
            self.assertIn(what, said)
        self.assertNotIn("com.other.app", said)
        self.assertTrue(engine.SETTINGS.exists() and (engine.BUILDS / "b1").exists())

    def test_uninstall_backs_up_first_then_leaves_no_engine_file_and_keeps_the_backups(self):
        calls = []
        with self.no_docker(), mock.patch.object(engine, "_run", lambda cmd, **kw: calls.append(cmd) or
                                                  subprocess.CompletedProcess(cmd, 0, "", "")), \
                mock.patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(engine.main(["uninstall", "--to", str(self.tmp / "kept")]), 0)
        self.assertEqual(len(list((self.tmp / "kept").glob("engine-m1-*.tar.gz"))), 1)
        for gone in (engine.SHARE, self.state, engine.CONFIG_DIR):
            self.assertFalse(gone.exists(), gone)
        agents = sorted(p.name for p in hostos.Launchd().folder(self.tmp / "home").iterdir())
        self.assertEqual(agents, ["com.other.app.plist"])
        self.assertIn(["launchctl", "bootout", f"gui/{os.getuid()}/{engine.DESK_LABEL}"], calls)

    def test_uninstall_keeps_the_machines_record_and_the_persons_settings(self):
        kept = {"machine.toml": "[[parts]]\nid = \"o/r:dev\"\n", "factory.toml": "[machine]\n", "machine.token": "t"}
        for name, text in kept.items():
            (engine.CONFIG_DIR / name).write_text(text)
        with self.no_docker(), mock.patch.object(engine, "_run", lambda cmd, **kw:
                                                  subprocess.CompletedProcess(cmd, 0, "", "")), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(engine.main(["uninstall", "--no-backup"]), 0)
        self.assertEqual(sorted(p.name for p in engine.CONFIG_DIR.iterdir()), sorted(kept))
        for gone in (engine.SETTINGS, engine.ENV_FILE, engine.DESK_TOKEN):
            self.assertFalse(gone.exists(), gone)
        self.assertNotIn("machine.toml", out.getvalue())

    def test_uninstall_refuses_while_a_worktree_holds_work_on_no_remote(self):
        tree = self.state / "worktrees" / "o~r" / "flow" / "run-1"
        tree.mkdir(parents=True)
        git("init", "-q", str(tree), cwd=self.tmp)
        (tree / "f.txt").write_text("unsaved")
        with self.no_docker(), self.assertRaises(SystemExit) as caught:
            engine.main(["uninstall"])
        self.assertIn("run-1", str(caught.exception))
        self.assertTrue(engine.SETTINGS.exists())

    def test_backup_and_uninstall_refuse_what_they_dont_take(self):
        for argv in (["backup", "--yes"], ["uninstall", "--force"], ["uninstall", "--to"]):
            with self.assertRaises(SystemExit) as caught:
                engine.main(argv)
            self.assertIn("doesn't take", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
