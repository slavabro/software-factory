"""The factory CLI: config, versions, manifests, scan (fake registries), deprecations, runner.
Run: python3 -m unittest discover -s tests"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import cli, config, deprecations, guard, manifests, runlog, runner, upgrade, versions  # noqa: E402
from sfactory.runenv import REPORT_REL  # noqa: E402



def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(text).lstrip("\n"))


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def track(self):
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)


class OutsideTests(unittest.TestCase):
    """runner.outside, the one door for an outside command: unheard for the liveness bound, it is taken as gone; a git
    transfer that keeps reporting its progress is heard, however long it runs."""

    def bound(self, seconds: float):
        return mock.patch.object(runner, "liveness_bound", lambda: seconds)

    def test_a_command_that_keeps_talking_past_the_bound_is_not_ended(self):
        talks = ["sh", "-c", "for i in 1 2 3 4 5 6; do echo moving >&2; sleep 0.2; done; echo done"]
        with self.bound(0.6):
            done = runner.streamed(talks)  # 1.2 s in all, twice the bound, never 0.6 s quiet
        self.assertEqual((done.returncode, done.stdout), (0, "done\n"))

    def test_a_silent_command_is_ended_with_its_group_at_the_bound(self):
        pids = Path(tempfile.mkdtemp()) / "pids"
        silent = ["sh", "-c", f"sleep 60 & echo $! > {pids}; wait"]
        with self.bound(0.5), mock.patch.object(runner, "stop_grace", lambda: 0.5):
            with self.assertRaises(subprocess.TimeoutExpired):
                runner.streamed(silent)
        child = int(pids.read_text())
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(child)], capture_output=True, text=True).stdout.strip()
        self.assertTrue(not state or state.startswith("Z"), state)  # its group went with it (a zombie has exited)

    def test_a_git_transfer_reports_its_progress_and_anything_else_is_one_answer(self):
        calls = []
        with mock.patch.object(runner, "streamed", lambda argv, cwd=None, env=None: calls.append(("streamed", argv))), \
                mock.patch.object(subprocess, "run", lambda argv, **kw: calls.append(("run", argv, kw["timeout"]))), \
                self.bound(9):
            runner.outside(["git", "-C", "/repo", "fetch", "-q", "origin", "main"])
            runner.outside(["git", "push", "--quiet", "origin", "HEAD"])
            runner.outside(["git", "-C", "/repo", "rev-parse", "HEAD"])
            runner.outside(["gh", "api", "repos/o/r"])
        self.assertEqual(calls, [("streamed", ["git", "-C", "/repo", "fetch", "--progress", "origin", "main"]),
                                 ("streamed", ["git", "push", "--progress", "origin", "HEAD"]),
                                 ("run", ["git", "-C", "/repo", "rev-parse", "HEAD"], 9),
                                 ("run", ["gh", "api", "repos/o/r"], 9)])

    def test_a_failed_transfer_says_its_reason_without_its_progress(self):
        bare = Path(tempfile.mkdtemp()) / "r.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        clone = bare.parent / "c"
        self.assertEqual(runner.outside(["git", "clone", "-q", f"file://{bare}", str(clone)]).returncode, 0)
        done = runner.outside(["git", "-C", str(clone), "fetch", "-q", "origin", "nope"])
        self.assertNotEqual(done.returncode, 0)
        self.assertTrue(done.stderr.startswith("fatal: "), done.stderr)


class OutsideBoundTests(unittest.TestCase):
    """Every HTTP request and OS query waits for the one liveness bound (heartbeat_timeout_seconds): unanswered that
    long, the other side is taken as gone. None names a time of its own."""

    BOUND = 9.0

    def setUp(self):
        self.enterContext(mock.patch.object(runner, "liveness_bound", lambda: self.BOUND))
        self.timeouts: list[float] = []

    def ran(self, argv, **kw):  # noqa: ANN001
        self.timeouts.append(kw.get("timeout"))
        return subprocess.CompletedProcess(argv, 0, b"" if not kw.get("text") else "1", b"" if not kw.get("text") else "")

    def opened(self, *a, **kw):  # noqa: ANN001
        self.timeouts.append(kw.get("timeout"))
        raise OSError("not reached")

    def test_os_queries_wait_for_the_bound(self):
        from sfactory import engine, hostos
        with mock.patch.object(hostos.subprocess, "run", self.ran):
            hostos.run_here(["launchctl", "list"])
            hostos._sysctl()
        with mock.patch.object(engine.subprocess, "run", self.ran):
            engine.default_machine.cache_clear()
            engine.default_machine()
            engine.default_machine.cache_clear()
        with mock.patch.object(engine, "_run", self.ran):
            engine._ran(["launchctl", "list"])
        self.assertEqual(self.timeouts, [self.BOUND] * 4)

    def test_http_requests_wait_for_the_bound(self):
        from types import SimpleNamespace

        from sfactory import registries, usage
        from sfactory.ci import github as ci_github
        from sfactory.deploy import health
        from sfactory.deploy.settings import HealthRule
        from sfactory.tasks.providers import jira
        with mock.patch.object(ci_github.subprocess, "run", self.ran):
            ci_github._fetch("https://example.invalid/")
        with mock.patch("urllib.request.urlopen", self.opened):
            with contextlib.suppress(OSError):
                registries.fetch_json("https://example.invalid/")
            tracker = object.__new__(jira.JiraTracker)
            tracker.settings, tracker.url = SimpleNamespace(tracker={"user_env": "U", "token_env": "T"}), "https://x"
            with mock.patch.dict(os.environ, {"U": "u", "T": "t"}), contextlib.suppress(Exception):
                tracker._call("GET", "/rest")
            health.probe(HealthRule("/health").at("https://example.invalid"))
        with mock.patch.object(usage.subprocess, "run", self.ran):
            with contextlib.suppress(Exception):
                usage.runtime_records("true", "o/r", __import__("datetime").datetime.now())
        self.assertEqual(self.timeouts, [self.BOUND] * 5)

    def test_a_projects_config_is_read_from_github_within_the_bound(self):
        from sfactory import gh
        from sfactory.machine import plan
        with mock.patch.object(gh.subprocess, "run", self.ran):
            plan.remote_config("o/r")
        self.assertEqual(self.timeouts, [self.BOUND])

    def test_a_cancelled_ci_run_that_never_stops_is_given_up_at_the_bound(self):
        from sfactory.ci import github as ci_github
        actions = object.__new__(ci_github.GitHubActions)
        actions._sleep = lambda _: None
        actions.gh = lambda path, method="GET": {"status": "in_progress"}
        clock = iter(range(1000))
        with mock.patch.object(ci_github.time, "monotonic", lambda: float(next(clock))), \
                self.assertRaises(ci_github.ProviderError) as said:
            actions.rerun(SimpleNamespace(id=7))
        self.assertIn(f"{self.BOUND:g} s", str(said.exception))


class LongCommandTests(unittest.TestCase):
    """A command that answers once (a version, a project's review or tracker command, its usage rows) waits for the
    liveness bound; a project's worktree setup for the build limit, as every environment build; an agent session runs
    until it ends, as an engine agent step does, and a person or the run's stop ends one that hangs."""

    BOUND = 9.0

    def setUp(self):
        self.enterContext(mock.patch.object(runner, "liveness_bound", lambda: self.BOUND))
        self.timeouts: list = []

    def ran(self, argv, **kw):  # noqa: ANN001
        self.timeouts.append(kw.get("timeout", "none"))
        return subprocess.CompletedProcess(argv, 0, "[]" if kw.get("text") else b"", "" if kw.get("text") else b"")

    def opened(self, *a, **kw):  # noqa: ANN001
        self.timeouts.append(kw.get("timeout", "none"))
        raise OSError("not reached")

    def test_a_command_that_answers_once_waits_for_the_bound(self):
        from sfactory import agent, agentprobe, efficiency
        from sfactory.merge import settings as merge_settings
        from sfactory.tasks.providers import commands
        with mock.patch.object(agent.install, "FACTORY", Path(tempfile.mkdtemp())), \
                mock.patch.object(agent.subprocess, "run", self.ran):
            agent.factory_version()
        with mock.patch("urllib.request.urlopen", self.opened), contextlib.suppress(Exception):
            agent._call("https://example.invalid", "/x", None)
        with mock.patch.object(agentprobe.subprocess, "run", self.ran):
            agentprobe._version(["claude"])
        with mock.patch.object(efficiency.subprocess, "run", self.ran):
            efficiency.read_runtime(SimpleNamespace(efficiency=SimpleNamespace(runtime_usage="true"), root="."), 0.0)
        with mock.patch.object(merge_settings.subprocess, "run", self.ran):
            merge_settings.command_review("true", Path("."))("body", "a")
            merge_settings.command_hold("true", Path("."))("abc")
        tracker = object.__new__(commands.CommandsTracker)
        tracker.commands, tracker.root = {"get": "true"}, Path(".")
        with mock.patch.object(commands.subprocess, "run", self.ran), contextlib.suppress(Exception):
            tracker._run("get", {})
        self.assertEqual(self.timeouts, [self.BOUND] * 7)

    def test_a_worktree_setup_waits_for_the_build_limit_and_an_agent_session_until_it_ends(self):
        from sfactory import agentprobe, envcache
        cfg = SimpleNamespace(agent_sandbox=SimpleNamespace(must_run=["x"]), worktree_setup=["make env"])
        with mock.patch.object(envcache, "build_limit", lambda: 77.0), \
                mock.patch.object(agentprobe.subprocess, "run", self.ran):
            agentprobe.prepare(cfg, Path("."), {})
        with mock.patch.object(agentprobe, "probes", lambda *a: []), mock.patch.object(agentprobe, "table", lambda *a: ("", 0)), \
                mock.patch.object(agentprobe.runner, "agent_invocation", lambda *a, **k: (["agent"], {})), \
                mock.patch.object(agentprobe.subprocess, "run", self.ran):
            agentprobe.probe_in(SimpleNamespace(), Path("."), Path("."), {}, model="m")
        self.assertEqual(self.timeouts, [77.0, "none"])


class StopGraceTests(unittest.TestCase):
    """How long stopped work gets to save: engine.toml's stop_grace, one value for every stop the factory makes."""

    def test_it_is_read_from_engine_toml_and_has_a_chosen_default(self):
        from sfactory import engine as install

        with tempfile.TemporaryDirectory() as tmp:
            toml = Path(tmp) / "engine.toml"
            with mock.patch.object(install, "SETTINGS", toml):
                self.assertEqual(runner.stop_grace(), install.Shared().stop_grace)  # no file: the default
                toml.write_text("stop_grace = 3\n")
                self.assertEqual(runner.stop_grace(), 3)

    def test_the_liveness_bound_is_engine_tomls_one_setting_for_every_wait(self):
        """How long anything the factory waits on (a browser, an app's page, a worker) may go unheard:
        heartbeat_timeout_seconds, read by the factory's own processes as by the engine."""
        from sfactory import engine as install

        with tempfile.TemporaryDirectory() as tmp:
            toml = Path(tmp) / "engine.toml"
            with mock.patch.object(install, "SETTINGS", toml):
                self.assertEqual(runner.liveness_bound(), install.Shared().heartbeat_timeout_seconds)
                toml.write_text("heartbeat_timeout_seconds = 7\n")
                self.assertEqual(runner.liveness_bound(), 7)

    def test_a_group_that_ignores_term_is_killed_once_the_grace_has_passed(self):
        child = subprocess.Popen(["sh", "-c", "trap '' TERM; sleep 60"], start_new_session=True)
        self.addCleanup(lambda: child.poll() is None and child.kill())
        import time

        time.sleep(0.3)
        began = time.monotonic()
        with mock.patch.object(runner, "stop_grace", lambda: 0.5):
            runner.stop_group(child)
        child.wait(timeout=10)
        self.assertLess(time.monotonic() - began, 10)

    def test_a_stop_returns_once_the_child_has_ended_however_busy_the_machine(self):
        """The child's end is what a stop waits for, not a moment: once it returns the child is gone and reaped, so
        what follows (a profile removed, a port read again) never meets it still running."""
        for script in ("sleep 60", "trap '' TERM; sleep 60"):  # ends on TERM; ignores it until KILL
            with self.subTest(script=script):
                child = subprocess.Popen(["sh", "-c", script], start_new_session=True)
                self.addCleanup(lambda child=child: child.poll() is None and child.kill())
                runner.stop_group(child, grace=0)
                self.assertIsNotNone(child.returncode)  # waited for: no poll of ours made it so


class VersionTests(unittest.TestCase):
    def test_releases_and_prereleases_per_ecosystem(self):
        cases = {
            "pip": (["1.2.3", "2.0", "2.0.post1", "2025.8.3"], ["2.0.0rc1", "1.0.0a1", "1.0.0alpha1", "1.0.0.dev3", "1.0b2"]),
            "npm": (["19.3.1", "1.0"], ["6.0.0-insiders.1", "2.0.0-0", "1.0.0-pr.12", "4.0.0-next.3", "5.0.0-beta.1"]),
            "docker": (["16-alpine", "16-bookworm", "3.13-slim", "1.32.1"], ["17-rc-alpine", "3.15.0rc1-slim", "2.0-experimental"]),
        }
        for eco, (good, bad) in cases.items():
            for v in good:
                self.assertTrue(versions.is_release(v, eco), (eco, v))
            for v in bad:
                self.assertFalse(versions.is_release(v, eco), (eco, v))

    def test_plain_release_wins_a_tie_and_calver_is_never_major(self):
        self.assertEqual(versions.newer("5.9.0", ["6.0.0-insiders.1", "6.0.0"], "npm"), ["6.0.0"])
        self.assertEqual(versions.bump("2025.8.3", "2026.10.23"), "minor")
        self.assertEqual(versions.bump("2025.8.3", "2025.10.1"), "patch")
        self.assertEqual([versions.is_calver(v) for v in ("2025.8.3", "1990.1", "250.1.0", "12.0")],
                         [True, True, False, False])

    def test_bump_classes(self):
        self.assertEqual(versions.bump("1.2.3", "1.2.4"), "patch")
        self.assertEqual(versions.bump("1.2.3", "1.4.0"), "minor")
        self.assertEqual(versions.bump("1.2.3", "2.0.0"), "major")
        self.assertEqual(versions.bump("0.13.0", "0.14.0"), "major")  # 0.x minor is breaking
        self.assertEqual(versions.bump("2.0.0", "1.9.0"), "none")

    def test_docker_tags_compete_only_with_the_same_shape(self):
        tags = ["17-alpine", "17", "16.4-alpine", "18-alpine", "17-bookworm", "19-alpine-rc"]
        self.assertEqual(versions.newer("16-alpine", tags, "docker"), ["17-alpine", "18-alpine"])


class ManifestTests(Repo):
    def test_reads_every_ecosystem(self):
        write(self.root, "requirements.txt", "requests==2.31.0\nuvicorn[standard]==0.30.1 ; python_version>'3'\n# c\n-e .\n")
        write(self.root, "pyproject.toml", '[project]\nname="x"\ndependencies=["httpx>=0.27.0", "rich"]\n')
        write(self.root, "web/package.json", '{"dependencies":{"react":"^18.2.0","local":"file:../x"},"devDependencies":{"vite":"~5.0.0"}}')
        write(self.root, "web/package-lock.json", '{"packages":{"node_modules/react":{"version":"18.3.1"}}}')
        write(self.root, "docker-compose.yml", "services:\n  db:\n    image: postgres:16-alpine\n  x:\n    image: ghcr.io/o/x:1.0\n  y:\n    image: app:${TAG}\n")
        write(self.root, "Dockerfile", "FROM python:3.13-slim AS base\n")
        self.track()
        got = {(d.ecosystem, d.name): d.current for d in manifests.read(self.root)}
        self.assertEqual(got, {
            ("pip", "requests"): "2.31.0", ("pip", "uvicorn"): "0.30.1", ("pip", "httpx"): "0.27.0",
            ("npm", "react"): "18.3.1", ("npm", "vite"): "5.0.0",
            ("docker", "postgres"): "16-alpine", ("docker", "python"): "3.13-slim",
        })


    def test_reads_a_requirements_lock(self):
        write(self.root, "engine/requirements.lock", "temporalio==1.40.0\nnexus-rpc==1.1.0 \\\n    --hash=sha256:abc\n")
        write(self.root, "web/yarn.lock", "react@^18:\n  version \"18.3.1\"\n")
        write(self.root, "Cargo.lock", "[[package]]\nname = \"serde\"\nversion = \"1.0.0\"\n")
        self.track()
        self.assertEqual(manifests.detect(self.root), ["engine/requirements.lock"])
        got = {(d.name, d.current, d.spec, d.floor) for d in manifests.read(self.root)}
        self.assertEqual(got, {("temporalio", "1.40.0", "==", False), ("nexus-rpc", "1.1.0", "==", False)})

    def test_reads_requirements_folder_pins(self):
        write(self.root, "requirements/base.txt", "requests==2.31.0\n")
        write(self.root, "requirements/dev.in", "pytest\n")
        self.track()
        self.assertEqual(manifests.detect(self.root), ["requirements/base.txt"])
        got = [(d.name, d.current, d.manifest) for d in manifests.read(self.root)]
        self.assertEqual(got, [("requests", "2.31.0", "requirements/base.txt")])

    def test_listed_lock_is_read(self):
        write(self.root, "engine/requirements.lock", "protobuf==6.31.1\n")
        write(self.root, "requirements.txt", "requests==2.31.0\n")
        write(self.root, ".factory.toml", '[upgrade]\nmanifests = ["engine/requirements.lock"]\n')
        self.track()
        cfg = config.load(self.root)
        got = [(d.name, d.current, d.manifest) for d in manifests.read(self.root, cfg.upgrade.manifests)]
        self.assertEqual(got, [("protobuf", "6.31.1", "engine/requirements.lock")])


class ScanTests(Repo):
    def test_scan_classifies_with_fake_registries(self):
        write(self.root, "requirements.txt", "requests==2.31.0\nflask==3.0.0\nskipme==1.0\n")
        write(self.root, "docker-compose.yml", "services:\n  db:\n    image: postgres:16-alpine\n")
        write(self.root, ".factory.toml", '[upgrade]\nrisky = ["postgres"]\nignore = ["skipme"]\n')
        self.track()
        pages = {
            "https://pypi.org/pypi/requests/json": {"releases": {"2.31.0": [{}], "2.32.3": [{}], "3.0.0rc1": [{}]},
                                                    "info": {"project_urls": {"Changelog": "https://c", "Source": "https://github.com/psf/requests"}}},
            "https://pypi.org/pypi/flask/json": {"releases": {"3.0.0": [{}]}, "info": {"requires_dist": ["requests>=2", "x ; extra == 'dev'"]}},
        }

        def fetch(url):
            if "hub.docker.com" in url:
                return {"results": [{"name": "17-alpine"}, {"name": "16-alpine"}], "next": None}
            return pages[url]

        result = upgrade.scan(config.load(self.root), fetch=fetch)
        by = {c.name: c for c in result.candidates}
        self.assertEqual(set(by), {"requests", "postgres"})
        self.assertEqual((by["requests"].latest, by["requests"].bump, by["requests"].risky), ("2.32.3", "minor", False))
        self.assertIn("https://github.com/psf/requests/releases", by["requests"].notes)
        self.assertEqual(by["requests"].required_by, ["flask"])
        self.assertEqual(by["requests"].locations, ["requirements.txt:1"])
        self.assertTrue(by["postgres"].risky)
        self.assertEqual(result.candidates[-1].name, "postgres")  # risky sorts last
        self.assertEqual(result.up_to_date, 1)

    def test_a_failed_lookup_is_reported_not_fatal(self):
        write(self.root, "requirements.txt", "a==1.0\nb==1.0\n")
        self.track()

        def fetch(url):
            if "/a/" in url:
                raise OSError("boom")
            return {"releases": {"1.0": [{}], "1.1": [{}]}, "info": {}}

        result = upgrade.scan(config.load(self.root), fetch=fetch)
        self.assertEqual([c.name for c in result.candidates], ["b"])
        self.assertTrue(any("boom" in e for e in result.errors))


    def test_pin_hides_floor_and_lone_floor_is_marked(self):
        write(self.root, "pyproject.toml", '[project]\nname="x"\ndependencies=["temporalio>=1.36,<2", "pydantic>=2.10", "attrs~=23.1", "react>=1.0"]\n')
        write(self.root, "engine/requirements.lock", "temporalio==1.40.0\n")
        write(self.root, "web/package.json", '{"dependencies":{"react":"18.3.1"}}')  # an npm pin: another ecosystem
        self.track()
        pages = {
            "https://pypi.org/pypi/temporalio/json": {"releases": {"1.36": [{}], "1.40.0": [{}], "1.41.0": [{}]}, "info": {}},
            "https://pypi.org/pypi/pydantic/json": {"releases": {"2.10": [{}], "2.14.3": [{}]}, "info": {}},
            "https://pypi.org/pypi/attrs/json": {"releases": {"23.1": [{}], "25.3.0": [{}]}, "info": {}},
            "https://pypi.org/pypi/react/json": {"releases": {"1.0": [{}], "1.1": [{}]}, "info": {}},
            "https://registry.npmjs.org/react": {"versions": {"18.3.1": {}, "19.0.0": {}}},
        }
        result = upgrade.scan(config.load(self.root), fetch=lambda url: pages[url])
        by = {(c.ecosystem, c.name): c for c in result.candidates}
        self.assertEqual(set(by), {("pip", "temporalio"), ("pip", "pydantic"), ("pip", "attrs"), ("pip", "react"), ("npm", "react")})
        t = by[("pip", "temporalio")]
        # one candidate at the pin; the capped range's line stays in locations, so a bump moves it too
        self.assertEqual((t.current, t.floor, t.locations), ("1.40.0", False, ["engine/requirements.lock:1", "pyproject.toml:3"]))
        self.assertEqual((by[("pip", "pydantic")].current, by[("pip", "pydantic")].floor), ("2.10", True))
        self.assertTrue(by[("pip", "react")].floor)  # an npm pin does not hide a pip floor
        self.assertFalse(by[("npm", "react")].floor)
        table = upgrade.markdown(result)
        self.assertIn("| pydantic | pip | >= 2.10 | 2.14.3 |", table)
        self.assertIn("| temporalio | pip | 1.40.0 | 1.41.0 |", table)
        self.assertIn("| attrs | pip | >= 23.1 | 25.3.0 |", table)  # `~=` is a floor too
        self.assertTrue(upgrade.ScanResult.as_dict(result)["candidates"][0].keys() >= {"floor"})

    def test_a_floor_joins_every_pin_group_of_its_package(self):
        write(self.root, "pyproject.toml", '[project]\nname="x"\ndependencies=["temporalio>=1.36,<2"]\n')
        write(self.root, "engine/requirements.lock", "temporalio==1.40.0\n")
        write(self.root, "worker/requirements.lock", "temporalio==1.39.0\n")
        self.track()
        pages = {"https://pypi.org/pypi/temporalio/json": {"releases": {"1.39.0": [{}], "1.40.0": [{}], "1.41.0": [{}]}, "info": {}}}
        result = upgrade.scan(config.load(self.root), fetch=lambda url: pages[url])
        by = {c.current: c.locations for c in result.candidates}
        # which group the range serves is unknowable: its line is listed in both, and moves only when a bump leaves it
        self.assertEqual(by, {"1.40.0": ["engine/requirements.lock:1", "pyproject.toml:3"],
                              "1.39.0": ["worker/requirements.lock:1", "pyproject.toml:3"]})

class DeprecationTests(Repo):
    def test_only_our_files_count(self):
        write(self.root, "app/core.py", "")
        write(self.root, "web/src/a.ts", "")
        root = self.root
        log = "\n".join([
            f"  {root}/app/core.py:12: DeprecationWarning: utcnow() is deprecated",
            "  /x/.venv/lib/python3.13/site-packages/lib.py:3: DeprecationWarning: theirs",
            "  app/core.py:20: FutureWarning: changes soon",
            "npm warn deprecated glob@7.2.3: Glob versions prior to v9 are no longer supported",
            "(node:123) [DEP0040] DeprecationWarning: The `punycode` module is deprecated.",
            "web/src/a.ts:4:7 - warning: 'foo' is deprecated.",
        ])
        found = deprecations.parse(log, root)
        ours = [(d.file, d.line) for d in found if d.kind == "ours"]
        self.assertEqual(ours, [("app/core.py", 12), ("app/core.py", 20), ("web/src/a.ts", 4)])
        self.assertEqual({d.kind for d in found}, {"ours", "dependency", "runtime"})


class ConfigAndTaskTests(Repo):
    def test_unknown_key_or_wrong_type_is_an_error(self):
        write(self.root, ".factory.toml", '[upgrade]\nriksy = ["postgres"]\n')
        with self.assertRaises(config.ConfigError):
            config.load(self.root)
        write(self.root, ".factory.toml", '[dispatch]\nmax_parallel = "3"\n')
        with self.assertRaises(config.ConfigError):
            config.load(self.root)

    def test_the_default_branch_is_read_leniently_from_the_checkout(self):
        write(self.root, ".factory.toml", '[repo]\ndefault_branch = "trunk"\n[teams.qa]\nprompt = "/x"\n')
        self.assertEqual(config.default_branch(self.root), "trunk")  # an unknown key doesn't stop this read
        write(self.root, ".factory.toml", "not = [toml")
        self.assertEqual(config.default_branch(self.root), "main")

    def test_default_tools_deny_merge_and_default_branch_push(self):
        argv = runner.agent_argv(config.load(self.root), "/x")
        denied = argv[argv.index("--disallowedTools") + 1]
        allowed = argv[argv.index("--allowedTools") + 1]
        for rule in ("Bash(gh pr merge*)", "Bash(gh api graphql*)", "Bash(git push*--force*)"):
            self.assertIn(rule, denied)
        for blanket in ("Bash(git *)", "Bash(gh *)", "Bash(python3 *)", "Bash(npx *)", "Bash(make *)", "Bash(find *)"):
            self.assertNotIn(blanket, allowed.split(","))

    def test_task_values_are_shell_quoted(self):
        from sfactory import cli

        out = self.root / "out.txt"
        write(self.root, ".factory.toml", f'[tasks]\nnew = "printf %s {{title}} > {out}"\n')
        body = self.root / "b.md"
        body.write_text("x")
        title = 'Upgrade "postgres" $HOME 16 → 18; rm -rf x'
        self.assertEqual(cli.main(["task", "new", "--title", title, "--body-file", str(body), "--repo", str(self.root)]), 0)
        self.assertEqual(out.read_text(), title)


class GuardTests(unittest.TestCase):
    def test_blocks_merges_default_branch_pushes_and_writes(self):
        for cmd in ["gh pr merge 12 --squash", "git push origin main", "git push origin HEAD:main",
                    "make ci && git push -u origin main", "git push --force origin factory/x", "git push origin +factory/x",
                    "gh api -X PUT repos/o/r/pulls/3/merge", "gh api repos/o/r/merges -f base=main", "gh repo delete o/r",
                    "git push", "git push origin --delete factory/x", "git -C . push origin main", "git -c a=b push origin main",
                    "gh -R o/r pr merge 3", "gh api graphql -f query='mutation { mergePullRequest(input:{}) { clientMutationId } }'",
                    "find . -name x -exec rm {} ;", "git push -u origin HEAD"]:
            with tempfile.TemporaryDirectory() as d:  # not this checkout: its own branch may be factory/*
                self.assertIsNotNone(guard.check(cmd, "main", d), cmd)

    def test_head_push_only_from_a_factory_branch(self):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["git", "init", "-q", "-b", "main", d], check=True)
            self.assertIsNotNone(guard.check("git push -u origin HEAD", "main", d))
            subprocess.run(["git", "checkout", "-q", "-b", "factory/upgrade-1-deps"], cwd=d, check=True)
            self.assertIsNone(guard.check("git push -u origin HEAD", "main", d))

    def test_fails_closed_inside_a_run(self):
        import os
        proc = subprocess.run([sys.executable, "-m", "sfactory.guard"], input="not json", text=True, capture_output=True,
                              env={**os.environ, "FACTORY_RUN": "x", "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "plugins" / "factory")})
        self.assertEqual(proc.returncode, 2)

    def test_allows_the_normal_flow(self):
        for cmd in ["git push -u origin factory/upgrade-20261031-deps", "factory step open-pr --branch factory/x --body-file f",
                    "gh api repos/psf/requests/releases --paginate", "git merge origin/main", "git log origin/main..HEAD",
                    "gh pr checks 12 --watch", "git push origin factory/upgrade-1-maintenance-tasks"]:
            self.assertIsNone(guard.check(cmd, "main"), cmd)


class TheFullSuiteIsRefusedInAnAgentStep(Repo):
    """The guard's second rule (suite.py), by where the call comes from: an unattended run, or a chat that has an agent
    step of a run open. Every other session runs what it likes."""
    SUITE = "python3 -m unittest discover -s tests"
    PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "factory"

    def setUp(self):
        super().setUp()
        write(self.root, ".factory.toml", '[verify]\ncommands = ["make ci"]\n[agent.sandbox]\nmust_run = ["make ci"]\n')
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.root)], check=True)
        self.addCleanup(lambda: [m.unlink() for m in runlog.driven_dir().glob("*")])

    def verdict(self, command: str, session: str = "", tool: str = "Bash") -> tuple[int, str]:
        event = json.dumps({"tool_name": tool, "tool_input": {"command": command}, "session_id": session, "cwd": str(self.root)})
        err = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(event)), contextlib.redirect_stderr(err):
            return guard.main(), err.getvalue()

    def open_step(self) -> str:
        run = runlog.start("shop", str(self.root), "feature", subject=self.id())
        runlog.begin(run.id, "build", "m")
        return run.id

    def test_an_unattended_step_is_refused_and_told_to_name_its_tests(self):
        with mock.patch.dict(os.environ, {"FACTORY_RUN": "x"}):
            for tool in ("Bash", "Monitor"):
                code, said = self.verdict(self.SUITE, tool=tool)
                self.assertEqual(code, 2)
                self.assertIn("run only the tests you name", said)
            self.assertEqual(self.verdict("python3 -m unittest tests.test_a")[0], 0)
            self.assertEqual(self.verdict("make ci")[0], 0)  # the project lists it under must_run
            self.assertEqual(self.verdict("make ci V=1")[0], 2)  # that very command only

    def test_a_chat_is_refused_while_it_has_an_agent_step_open_and_says_how_to_end_it(self):
        run = self.open_step()
        runlog.drive(run, "chat-1")
        code, said = self.verdict(self.SUITE, "chat-1")
        self.assertEqual(code, 2)
        self.assertIn(f"factory sdlc run stop {run}", said)
        self.assertEqual(self.verdict(self.SUITE, "chat-2")[0], 0)
        self.assertEqual(self.verdict("git push origin main", "chat-1")[0], 0)  # the git rules are the unattended run's
        runlog.end(run, "ok")
        self.assertEqual(self.verdict(self.SUITE, "chat-1")[0], 0)  # a human step, or none, is open now
        self.assertEqual(list(runlog.driven_dir().glob("*")), [])

    def test_a_run_resumed_in_another_chat_is_that_chats(self):
        run = self.open_step()
        runlog.drive(run, "chat-1")
        runlog.drive(run, "chat-2")
        self.assertEqual([self.verdict(self.SUITE, s)[0] for s in ("chat-1", "chat-2")], [0, 2])

    def test_an_ended_run_and_a_marker_left_behind_hold_no_chat(self):
        run = self.open_step()
        runlog.drive(run, "chat-1")
        runlog.finish(run, "stopped")
        self.assertEqual(self.verdict(self.SUITE, "chat-1")[0], 0)
        (runlog.driven_dir() / "chat-1").write_text(run)  # as a crash would leave it
        self.assertEqual(self.verdict(self.SUITE, "chat-1")[0], 0)
        (runlog.driven_dir() / "chat-1").write_text("no-such-run")
        self.assertEqual(self.verdict(self.SUITE, "chat-1")[0], 0)

    def test_the_hook_starts_no_python_until_a_chat_drives_a_step(self):
        hooks = json.loads((self.PLUGIN / "hooks/hooks.json").read_text())["hooks"]["PreToolUse"]
        command = hooks[0]["hooks"][0]["command"]
        fake, ran = self.root / "plugin", self.root / "ran"
        fake.mkdir()
        (fake / "launch").write_text(f'echo "$@" >> "{ran}"\n')
        env = {**os.environ, "CLAUDE_PLUGIN_ROOT": str(fake)}

        def hook(**more: str) -> None:
            done = subprocess.run(["sh", "-c", command], env={**env, **more}, input="{}", capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

        hook()
        self.assertFalse(ran.exists())
        hook(FACTORY_RUN="x")
        self.assertEqual(ran.read_text(), "sfactory.guard\n")
        runlog.drive(self.open_step(), "chat-1")
        hook()
        self.assertEqual(ran.read_text(), "sfactory.guard\n" * 2)


class RunnerAndScheduleTests(Repo):
    def test_agent_command_is_configurable(self):
        write(self.root, ".factory.toml", '[agent]\ncommand = ["my-agent", "--task", "{prompt}"]\nextra_allowed_tools = ["Bash(./x *)"]\n')
        cfg = config.load(self.root)
        self.assertEqual(runner.agent_argv(cfg, "/factory:upgrade"), ["my-agent", "--task", "/factory:upgrade"])
        self.assertIn("Bash(./x *)", cfg.agent_allowed_tools)
        self.assertIn("Read", cfg.agent_allowed_tools)

    def test_a_resumed_prompt_appends_the_clients_resume_args(self):
        write(self.root, ".factory.toml", '[agent]\ncommand = ["my-agent", "{prompt}"]\n')
        cfg = config.load(self.root)
        # its own command and no keys that say how: no session, so a resume is a fresh prompt (never `--continue`)
        self.assertEqual(runner.agent_argv(cfg, "fix it", session="s-1", resume=True), ["my-agent", "fix it"])
        self.assertEqual(runner.agent_argv(cfg, "fix it", session="s-1"), ["my-agent", "fix it"])
        write(self.root, ".factory.toml", '[agent]\ncommand = ["my-agent", "{prompt}"]\nresume_args = ["--resume", "{session}"]\n'
                                          'session_args = ["--session-id", "{session}"]\n')
        cfg = config.load(self.root)
        self.assertEqual(runner.agent_argv(cfg, "fix it", "haiku", session="s-1", resume=True),
                         ["my-agent", "fix it", "--model", "haiku", "--resume", "s-1"])
        self.assertEqual(runner.agent_argv(cfg, "fix it", "haiku", session="s-1"),
                         ["my-agent", "fix it", "--model", "haiku", "--session-id", "s-1"])
        write(self.root, ".factory.toml", "")
        default = runner.agent_argv(config.load(self.root), "fix it", session="s-2", resume=True)
        self.assertEqual(default[default.index("--resume") + 1], "s-2")  # the default client, Claude, by its ID
        self.assertNotIn("--session-id", default)

    def test_agent_keys_without_a_client_keep_their_arguments_and_wrong_ones_are_refused_in_words(self):
        """T2b: a project's own command gets the arguments it always had; what cannot hold is refused, saying why."""
        write(self.root, ".factory.toml", '[agent]\ncommand = ["my-agent", "{prompt}"]\n')
        cfg = config.load(self.root)
        self.assertEqual((cfg.agent_client, cfg.agent_model_args, cfg.agent_dir_args, cfg.agent_isolation,
                          cfg.agent_isolation_args, cfg.agent_plugin_args, cfg.agent_result),
                         ("custom", ["--model", "{model}"], ["--add-dir", "{dir}"], "allowlist",
                          ["--settings", "{settings}", "--permission-mode", "dontAsk"], [], "text"))
        self.assertEqual((cfg.agent_session_args, cfg.agent_resume_args, cfg.agent_interactive_command), ([], [], []))
        write(self.root, ".factory.toml", '[agent]\nclient = "claude"\nmodel_args = ["-m", "{model}"]\n')
        cfg = config.load(self.root)
        self.assertEqual((cfg.agent_command[0], cfg.agent_model_args, cfg.agent_resume_args),
                         ("claude", ["-m", "{model}"], ["--resume", "{session}"]))  # an explicit key wins
        for body, words in (
            ('client = "codex"', "agent.client `codex` cannot run a step yet: its commands do not carry the deny list"),
            ('client = "gemini"', "agent.client must be one of claude, codex, custom"),
            ('client = "custom"', "agent.client `custom` needs agent.command"),
            ('resume_args = ["--continue"]', "agent.resume_args must name {session}"),
            ('command = ["x"]\nisolation = "sandbox"\nisolation_args = []', 'needs {settings} in agent.isolation_args'),
        ):
            with self.subTest(body):
                write(self.root, ".factory.toml", f"[agent]\n{body}\n")
                with self.assertRaises(config.ConfigError) as said:
                    config.load(self.root)
                self.assertIn(words, str(said.exception))

    def _origin(self, files: dict[str, str]):
        """A bare origin with one commit on main holding `files`, and self.root cloned from it."""
        origin = self.root / "origin.git"
        seed = self.root / "seed"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
        for rel, text in files.items():
            write(seed, rel, text)
        for cmd in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "seed", "--allow-empty"],
                    ["remote", "add", "origin", str(origin)], ["push", "-q", "origin", "main"]):
            subprocess.run(["git", *cmd], cwd=seed, check=True)
        repo = self.root / "repo"
        subprocess.run(["git", "clone", "-q", str(origin), str(repo)], check=True)
        return repo

    def test_factory_run_is_gone_its_capabilities_are_flows(self):
        """The legacy runner ran a capability outside any flow; each is a flow now (efficiency, upgrade), run by the
        engine or a session like any other."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as said:
            cli.main(["run", "efficiency"])
        self.assertEqual(said.exception.code, 2)
        self.assertFalse(hasattr(runner, "PROMPTS") or hasattr(runner, "run"))

    def test_the_report_file_in_the_worktree_is_collected_else_what_the_agent_said(self):
        tree, logs = self.root / "tree", self.root / "logs"
        (tree / REPORT_REL).parent.mkdir(parents=True)
        logs.mkdir()
        log = logs / "r.log"
        runner.agent_output_path(log).write_text("said\n")
        report = logs / "r.report.md"
        runner.collect_report(tree, log, report)
        self.assertEqual(report.read_text(), "said\n")  # no digest written: the agent's last message
        (tree / REPORT_REL).write_text("digest\n")
        runner.collect_report(tree, log, report)
        self.assertEqual(report.read_text(), "digest\n")

    def test_the_run_folder_is_excluded_and_the_sdlc_folder_never_is(self):
        repo = self._origin({".factory.toml": "", ".factory/processes/p.json": "{}\n"})
        exclude = repo / ".git" / "info" / "exclude"
        exclude.write_text("# mine\n*.log\n")  # the user's own lines
        runner.ignore_report_dir(repo)
        runner.ignore_report_dir(repo)  # idempotent
        lines = exclude.read_text().splitlines()
        self.assertEqual(lines.count("/.factory-run/"), 1)
        self.assertIn("*.log", lines)
        (repo / ".factory" / "processes" / "q.json").write_text("{}\n")
        status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout
        self.assertIn(".factory/processes/q.json", status)  # the SDLC folder is seen by git
        self.assertNotIn(".factory-run", status)  # the run's own folder never is

    def test_unpushed_work_is_kept_not_deleted(self):
        repo = self._origin({".factory.toml": ""})
        cfg = config.load(repo)
        for name, commit in (("kept", True), ("gone", False)):
            tree = self.root / name
            subprocess.run(["git", "worktree", "add", "-q", "-b", f"factory/{name}", str(tree), "origin/main"], cwd=repo,
                           check=True)
            if commit:
                (tree / "f").write_text("x\n")
                subprocess.run(["git", "add", "f"], cwd=tree, check=True)
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "wip"], cwd=tree,
                               check=True)
            said = runner.cleanup(cfg, tree, f"factory/{name}")
            self.assertEqual((tree.is_dir(), said.startswith("kept")), (commit, commit), said)

    def test_stale_lock_is_taken_over_live_one_is_not(self):
        lock = self.root / "x.lock"
        lock.write_text("999999")  # no such process
        self.assertTrue(runner.acquire(lock))
        self.assertFalse(runner.acquire(lock))  # held by us, alive
        lock.unlink()

    def test_the_runners_own_ends_are_never_a_code_a_command_ends_with(self):
        # a command that exits 124 or 125 itself was not stopped at the spend cap
        log = (self.root / "c.log").open("w")
        for code in (124, 125, 126):
            got = runner._sh([sys.executable, "-c", f"raise SystemExit({code})"], self.root, dict(os.environ), log)
            self.assertEqual(got, code)
            self.assertNotEqual(got, runner._TIMED_OUT)

    def test_no_wall_time_bounds_an_agent_session(self):
        """A session runs until it ends (the engine's agent activity reads what it prints, never a clock): the old
        wall-time setting is retired, said by name."""
        self.assertNotIn("timeout_minutes", config.SECTIONS["agent"])
        self.assertIn("agent.timeout_minutes", config.RETIRED_KEYS)


if __name__ == "__main__":
    unittest.main()
