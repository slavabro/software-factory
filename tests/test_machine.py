"""`factory machine` (docs/designs/machines.md): a project's [machine] settings, the planner's order of stages and
parts, the record's pause, this machine's record and the CLI, against a stand-in project and host."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import config as config_mod  # noqa: E402
from sfactory import engine  # noqa: E402
from sfactory.deploy import inventory, records, releases  # noqa: E402
from sfactory.deploy.settings import Place  # noqa: E402
from sfactory.machine import cli, plan, record, settings  # noqa: E402
from sfactory.machine.core import SETUP, TEARDOWN, Done, MachineError, StepFailed  # noqa: E402
from test_machine_kinds import StandIn  # noqa: E402

PROJECT = "o/app"
CONFIG = """
[deploy]
record = "github-deployments"
order = ["production"]
[deploy.environments.production]
places = [{{ kind = "machine"{place} }}]
url = "https://{{machine}}.example"
health = {{ path = "/health" }}

[machine.production]
checkout = "{checkout}"
secrets = [".env.prod"]
pieces = ["stack", "db", "host", "own"]
[machine.production.stack]
kind = "compose"
file = "infra/compose.yml"
project = "app-prod"
env_file = ".env.prod"
[machine.production.db]
kind = "postgres"
compose = "stack"
service = "db"
[machine.production.host]
kind = "host-service"
labels = ["com.app.*"]
[machine.production.own]
kind = "commands"
backup = ["make backup"]
start = ["make smoke"]
stop = ["make deploy-uninstall"]

[machine.dev]
checkout = "{checkout}"
[machine.dev.own]
kind = "commands"
install = ["make setup"]
stop = ["make dev-stop"]
"""


class FakeRecord:
    """A record that keeps instances: its pauses in `calls`, its entries by record name."""

    can = frozenset({"request", "pause", "join"})

    def __init__(self):
        self.calls, self.kept = [], {}

    def set_paused(self, root, record_name, reason):
        self.calls.append((record_name, reason))

    def entries(self, root, environment):
        return [e for e in self.kept.values() if e.environment == environment]

    def entry(self, root, record_name):
        return self.kept.get(record_name)

    def put(self, root, entry):
        self.kept[entry.record_name] = entry

    def rollouts(self, root, record_name, until=None):
        return []


class MachineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.checkout = self.tmp / "app"
        self.write_config("")
        agents = self.tmp / "home" / "Library" / "LaunchAgents"
        agents.mkdir(parents=True)
        (agents / "com.app.deployer.plist").write_text("x")
        self.record = FakeRecord()
        for target, name, value in ((engine, "CONFIG_DIR", self.tmp / "config"),
                                    (engine, "SETTINGS", self.tmp / "config" / "engine.toml"),
                                    (engine, "SHARE", self.tmp / "share" / "engine"),
                                    (engine, "CURRENT", self.tmp / "share" / "engine" / "current"),
                                    (records, "RECORDS", {"github-deployments": self.record}),
                                    (releases, "SOURCES", {"merges": lambda *a, **k: []}),
                                    (plan, "remote_config", lambda project: (self.checkout / ".factory.toml").read_text())):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        engine.CONFIG_DIR.mkdir(parents=True)
        engine.SETTINGS.write_text('machine = "m1"\n')
        self.host = StandIn(self.tmp / "home")

    def write_config(self, machine: str) -> None:
        """`machine`: the one machine production may join from ("" for any)."""
        self.checkout.mkdir(exist_ok=True)
        place = f', machine = "{machine}"' if machine else ""
        (self.checkout / ".factory.toml").write_text(CONFIG.format(place=place, checkout=str(self.checkout)))

    def hold(self, machine="m1", name="m1", generation=1):
        """The record holds production/<name> for `machine`, and the checkout says it runs it."""
        entry = inventory.Entry("production", name, Place("machine", {"machine": machine}), holder=machine,
                                generation=generation, since="2026-12-08T00:00:00Z")
        self.record.put(None, entry)
        (self.checkout / inventory.INSTANCE_FILE).write_text(json.dumps({"instance": name, "generation": generation}))
        return entry

    def plan(self, direction, part, **opts):
        return plan.build(direction, part, self.host, plan.Options(**opts), self.tmp / "backups")

    def adopt(self, part):
        record.add(record.Hosted(part, str(self.checkout)))


class Settings(MachineTest):
    def parse(self, text):
        return config_mod.parse(self.tmp, text, Path(".factory.toml"), PROJECT)

    def test_pieces_parse_in_their_order_each_by_its_kind(self):
        cfg = config_mod.load(self.checkout, PROJECT)
        prod = cfg.machine.roles["production"]
        self.assertEqual([(p.name, p.kind) for p in prod.pieces],
                         [("stack", "compose"), ("db", "postgres"), ("host", "host-service"), ("own", "commands")])
        self.assertEqual(prod.secrets, (".env.prod",))

    def test_mistakes_are_named(self):
        for text, says in (
            ('[machine.staging]\ncheckout = "~/x"', "not a role"),
            ('[machine.dev]\ncheckout = "x"\n[machine.dev.own]\nkind = "commands"\nstop = ["a"]', "~/"),
            ('[machine.dev]\ncheckout = "~/x"\nwhat = 1', "unknown what"),
            ('[machine.dev]\ncheckout = "~/x"\n[machine.dev.p]\nkind = "factory"\nrole = "member"', "kind: one of"),
            ('[machine.dev]\ncheckout = "~/x"\npieces = ["a"]\n[machine.dev.b]\nkind = "commands"\nstop = ["x"]',
             "name each piece"),
            ('[machine.dev]\ncheckout = "~/x"\nskip = ["later"]', "not a stage"),
            ('[machine.dev]\ncheckout = "~/x"\nsecrets = ["../up"]', "inside the checkout"),
            ('[machine.dev]\ncheckout = "~/x"\n[machine.dev.db]\nkind = "postgres"\ncompose = "s"\nservice = "db"',
             "not a compose piece"),
        ):
            with self.subTest(says=says), self.assertRaises(config_mod.ConfigError) as caught:
                self.parse(text)
            self.assertIn(says, str(caught.exception))

    def test_a_project_without_it_has_no_part(self):
        self.assertEqual(self.parse('[repo]\ndefault_branch = "main"').machine.roles, {})


class Planning(MachineTest):
    def test_teardown_pauses_first_backs_up_before_anything_stops_and_runs_pieces_in_reverse(self):
        self.adopt(f"{PROJECT}:production")
        self.hold()
        _, steps = self.plan(TEARDOWN, f"{PROJECT}:production")
        said = [(s.stage, s.piece) for s in steps]
        self.assertEqual(said, [("pause", ""), ("backup", "own"), ("backup", "host"), ("backup", "db"),
                                ("stop", "own"), ("stop", "stack"), ("remove", "host"), ("retire", ""),
                                ("forget", "")])

    def test_setup_checks_clones_needs_its_secrets_starts_in_order_then_resumes(self):
        _, steps = self.plan(SETUP, f"{PROJECT}:production")
        said = [(s.stage, s.piece) for s in steps]
        self.assertEqual(said, [("tools", ""), ("check", ""), ("check", "stack"), ("checkout", ""), ("checkout", ""),
                                ("checkout", ""), ("join", ""), ("start", "stack"), ("start", "own"), ("resume", ""),
                                ("record", "")])
        _, steps = self.plan(SETUP, f"{PROJECT}:production", resume=False)
        self.assertNotIn("resume", [s.stage for s in steps])

    def test_production_joins_only_from_a_place_its_environment_admits(self):
        self.write_config("m2")
        with self.assertRaises(MachineError) as caught:
            self.plan(SETUP, f"{PROJECT}:production")
        self.assertIn("admits instances from machine machine=m2, not machine m1", str(caught.exception))

    def test_an_instance_another_machine_holds_is_refused_before_anything_runs(self):
        self.hold(machine="m2", name="m1")
        with self.assertRaises(MachineError) as caught:
            self.plan(SETUP, f"{PROJECT}:production")
        self.assertIn("held by m2", str(caught.exception))
        _, steps = self.plan(SETUP, f"{PROJECT}:production", instance="second")  # another instance is free
        self.assertIn("join production as instance second", [s.says for s in steps if s.stage == "join"][0])

    def test_a_skipped_stage_is_left_out(self):
        text = (self.checkout / ".factory.toml").read_text().replace(
            'secrets = [".env.prod"]', 'secrets = [".env.prod"]\nskip = ["pause", "resume"]')
        (self.checkout / ".factory.toml").write_text(text)
        self.adopt(f"{PROJECT}:production")
        _, steps = self.plan(TEARDOWN, f"{PROJECT}:production")
        self.assertNotIn("pause", [s.stage for s in steps])

    def test_a_part_set_up_by_hand_is_left_from_where_its_config_puts_it(self):
        part, steps = self.plan(TEARDOWN, f"{PROJECT}:dev")  # nothing recorded: the config's checkout is here
        self.assertEqual(part.checkout, self.checkout)
        self.assertIn("forget", [s.stage for s in steps])
        text = (self.checkout / ".factory.toml").read_text()
        with mock.patch.object(plan, "remote_config", lambda project: text.replace(str(self.checkout), "~/not-here")):
            with self.assertRaises(MachineError) as caught:
                self.plan(TEARDOWN, f"{PROJECT}:dev")
        self.assertIn("does not host", str(caught.exception))

    def test_joining_as_another_id_sets_up_production_where_its_places_name_that_id(self):
        self.write_config("minipc")
        with self.assertRaises(MachineError):
            self.plan(SETUP, f"{PROJECT}:production")  # still m1 until it joins the fleet
        _, steps = self.plan(SETUP, f"{PROJECT}:production", machine_as="minipc")
        self.assertIn("resume", [s.stage for s in steps])

    def test_setup_installs_the_tools_the_part_and_its_store_need(self):
        text = (self.checkout / ".factory.toml").read_text().replace(
            'secrets = [".env.prod"]', 'secrets = [".env.prod"]\nrequires = ["docker", "make"]')
        (self.checkout / ".factory.toml").write_text(text + '\n[machine.secret_store]\nkind = "bitwarden"\n')
        _, steps = self.plan(SETUP, f"{PROJECT}:production")
        self.assertEqual(steps[0].says, "tools here: git, gh, docker, make, bw (each missing one is installed)")

    def test_the_factory_is_the_control_plane_unless_it_joins_one(self):
        _, steps = self.plan(SETUP, "factory")
        self.assertIn("factory engine install (Temporal, the worker, the Desk)", [s.says for s in steps])
        self.assertIn("docker", steps[0].says)
        _, steps = self.plan(SETUP, "factory", join="https://cp", machine_as="m2", code="c")
        self.assertIn("factory fleet join https://cp --as m2", [s.says for s in steps])

    def test_parts_set_up_factory_production_dev_and_tear_down_the_reverse(self):
        ids = [f"{PROJECT}:dev", "factory", f"{PROJECT}:production"]
        self.assertEqual(cli.ordered_parts(ids, SETUP), ["factory", f"{PROJECT}:production", f"{PROJECT}:dev"])
        self.assertEqual(cli.ordered_parts(ids, TEARDOWN), [f"{PROJECT}:dev", f"{PROJECT}:production", "factory"])


class Running(MachineTest):
    def test_a_teardown_pauses_the_record_runs_its_steps_retires_and_forgets_the_part(self):
        self.adopt(f"{PROJECT}:production")
        self.hold()
        planned = [self.plan(TEARDOWN, f"{PROJECT}:production")]
        self.host.loose = True
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.execute(planned, TEARDOWN, self.host), 0)
        self.assertEqual(self.record.calls, [("production/m1", "leaving m1")])
        gone = self.record.entry(None, "production/m1")
        self.assertTrue(gone.retired)
        self.assertEqual((gone.holder, gone.generation), ("", 1))
        self.assertFalse((self.checkout / inventory.INSTANCE_FILE).exists())
        self.assertIn(("sh", "make backup"), self.host.calls)
        self.assertIn(("sh", "make deploy-uninstall"), self.host.calls)
        self.assertIsNone(record.find(f"{PROJECT}:production"))
        self.assertFalse(record.path().exists())  # nothing left to say: no file

    def test_a_failed_step_stops_the_run_and_nothing_after_it_runs(self):
        self.adopt(f"{PROJECT}:production")
        self.hold()
        planned = [self.plan(TEARDOWN, f"{PROJECT}:production")]
        self.host.loose = True
        self.host.sh = lambda command, cwd=None, env=None: Done(2 if command == "make backup" else 0)
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            self.assertEqual(cli.execute(planned, TEARDOWN, self.host), 1)
        self.assertIn("stopped at [backup]", err.getvalue())
        self.assertFalse([c for c in self.host.calls if c[0] == "run" and "down" in c[1]])
        self.assertIsNotNone(record.find(f"{PROJECT}:production"))

    def test_setup_without_its_secrets_says_which_and_starts_nothing(self):
        planned = [self.plan(SETUP, f"{PROJECT}:production")]
        self.host.loose = True
        self.host.exists = lambda path: path.name == ".git"
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            self.assertEqual(cli.execute(planned, SETUP, self.host), 1)
        self.assertIn(".env.prod", err.getvalue())
        self.assertFalse([c for c in self.host.calls if c[0] == "run" and "up" in c[1]])

    def with_store(self):
        """The project keeps its secrets in a folder store under the test's directory."""
        vault = self.tmp / "vault"
        with (self.checkout / ".factory.toml").open("a") as f:
            f.write(f'\n[machine.secret_store]\nkind = "folder"\npath = "{vault}"\n')
        return vault / f"{PROJECT}:production" / ".env.prod"  # its item: {project}:{role}/{file}

    def test_a_missing_secret_is_fetched_from_its_store_before_setup_refuses(self):
        vault = self.with_store()
        planned = [self.plan(SETUP, f"{PROJECT}:production")]
        self.host.loose = True
        self.host.exists = lambda path: path.exists() or path.name == ".git"
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            self.assertEqual(cli.execute(planned, SETUP, self.host), 1)  # not in the store either
        self.assertIn(f"not in folder: {PROJECT}:production/.env.prod", err.getvalue())
        self.assertIn(f"factory machine secrets save {PROJECT}:production", err.getvalue())
        vault.parent.mkdir(parents=True)
        vault.write_text("A=1\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.execute([self.plan(SETUP, f"{PROJECT}:production")], SETUP, self.host), 0)
        got = self.checkout / ".env.prod"
        self.assertEqual((got.read_text(), got.stat().st_mode & 0o777), ("A=1\n", 0o600))

    def test_teardown_keeps_the_secrets_in_the_store_before_anything_stops(self):
        item = self.with_store()
        self.adopt(f"{PROJECT}:production")
        (self.checkout / ".env.prod").write_text("B=2\n")
        _, steps = self.plan(TEARDOWN, f"{PROJECT}:production")
        self.assertEqual([s.stage for s in steps][:2], ["backup", "backup"])
        self.assertEqual(steps[0].says, "its secrets are kept in folder: .env.prod")
        self.host.loose = True
        self.host.exists = lambda path: path.exists()
        with contextlib.redirect_stdout(io.StringIO()):
            steps[0].run(self.host)
        self.assertEqual(item.read_text(), "B=2\n")
        (self.checkout / ".env.prod").write_text("B=3\n")  # two versions: a person says which is right
        with self.assertRaises(StepFailed) as caught:
            steps[0].run(self.host)
        self.assertIn("differs", str(caught.exception))
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(cli, "Host", lambda: self.host):
            self.assertEqual(cli.main(["secrets", "save", f"{PROJECT}:production"]), 0)
        self.assertEqual(item.read_text(), "B=3\n")
        with contextlib.redirect_stdout(io.StringIO()):
            steps[0].run(self.host)  # the same now: nothing to do

    def test_setup_joins_paused_writes_the_contract_records_the_part_and_resumes(self):
        planned = [self.plan(SETUP, f"{PROJECT}:production", labels=("canary",))]
        self.host.loose = True
        self.host.exists = lambda path: True
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.execute(planned, SETUP, self.host), 0)
        self.assertEqual([c[1] for c in self.record.calls], ["joining from m1: setup resumes it when it is up", None])
        joined = self.record.entry(None, "production/m1")
        self.assertEqual((joined.holder, joined.generation, joined.labels), ("m1", 1, ("canary",)))
        contract = json.loads((self.checkout / inventory.INSTANCE_FILE).read_text())
        self.assertEqual(contract, {"environment": "production", "instance": "m1", "record_name": "production/m1",
                                    "machine": "m1", "labels": ["canary"], "url": "https://m1.example",
                                    "generation": 1})
        self.assertEqual(record.find(f"{PROJECT}:production").checkout, engine.home_form(self.checkout))

    def test_running_setup_again_keeps_the_hold_and_taking_it_moves_the_generation_on(self):
        self.hold(machine="m1", name="m1", generation=3)
        planned = [self.plan(SETUP, f"{PROJECT}:production")]
        self.host.loose, self.host.exists = True, (lambda path: True)
        with contextlib.redirect_stdout(io.StringIO()):
            cli.execute(planned, SETUP, self.host)
        self.assertEqual(self.record.entry(None, "production/m1").generation, 3)
        self.hold(machine="gone", name="m1", generation=3)
        planned = [self.plan(SETUP, f"{PROJECT}:production", take=True)]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.execute(planned, SETUP, self.host), 0)
        taken = self.record.entry(None, "production/m1")
        self.assertEqual((taken.holder, taken.generation), ("m1", 4))

    def test_a_holder_that_answers_healthy_is_not_taken_from(self):
        self.hold(machine="alive", name="m1")
        planned = [self.plan(SETUP, f"{PROJECT}:production", take=True)]
        self.host.loose, self.host.exists = True, (lambda path: True)
        err = io.StringIO()
        healthy = mock.Mock(state="healthy")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err), \
                mock.patch.object(plan.deploy_health, "probe", lambda probe: healthy):
            self.assertEqual(cli.execute(planned, SETUP, self.host), 1)
        self.assertIn("answers healthy on alive", err.getvalue())
        self.assertEqual(self.record.entry(None, "production/m1").holder, "alive")

    def test_an_instance_whose_machine_is_gone_is_retired_from_anywhere(self):
        self.hold(machine="gone", name="old")
        (self.checkout / inventory.INSTANCE_FILE).unlink()
        part, steps = self.plan(TEARDOWN, f"{PROJECT}:production", instance="old", retire_only=True)
        self.assertEqual([s.stage for s in steps], ["pause", "retire"])
        self.host.loose = True
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.execute([(part, steps)], TEARDOWN, self.host), 0)
        self.assertTrue(self.record.entry(None, "production/old").retired)


class EngineRepos(MachineTest):
    def test_a_dev_checkout_is_given_to_the_engine_only_when_the_engine_runs_here(self):
        current = engine.CURRENT  # in this test's folder (MachineTest)
        for installed in (False, True):
            if installed:
                current.parent.mkdir(parents=True, exist_ok=True)
                current.write_text("b1")
            host = StandIn(self.tmp / "home")
            with mock.patch.object(engine, "CURRENT", current):
                _, steps = plan.build(SETUP, f"{PROJECT}:dev", host, plan.Options(), self.tmp / "backups")
                host.loose = True
                host.exists = lambda path: True
                for s in steps:
                    s.run(host)
            added = [c for c in host.calls if c[0] == "run" and c[1][1:4] == ("engine", "repo", "add")]
            with self.subTest(installed=installed):
                self.assertEqual(len(added), 1 if installed else 0)

    def test_a_dev_checkout_the_engine_already_has_is_read_again_so_new_flows_get_their_schedules(self):
        current = engine.CURRENT
        current.parent.mkdir(parents=True, exist_ok=True)
        current.write_text("b1")
        host = StandIn(self.tmp / "home")
        with mock.patch.object(engine, "CURRENT", current), \
                mock.patch.object(engine, "settings", lambda *a: {"repos": [str(self.tmp / "dev")]}), \
                mock.patch.object(engine, "same_repo", lambda a, b: True):
            step = plan._engine_repo("add", self.tmp / "dev")
            host.loose = True
            step(host)
            plan._engine_repo("remove", self.tmp / "other")(host)  # a remove still runs only for a listed repo
        runs = [c[1][1:4] for c in host.calls if c[0] == "run"]
        self.assertEqual(runs, [("engine", "repo", "add"), ("engine", "repo", "remove")])


class Cli(MachineTest):
    def call(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(cli, "Host", lambda: self.host):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_a_dry_run_prints_every_step_and_does_nothing(self):
        self.adopt(f"{PROJECT}:production")
        self.hold()
        code, out, _ = self.call("teardown", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("[pause] pause deploys of production/m1 on the record", out)
        self.assertIn("[retire] retire production/m1 on the record", out)
        self.assertIn("[stop] Compose project app-prod: down --remove-orphans (volumes kept)", out)
        self.assertEqual(self.host.calls, [])
        self.assertEqual(self.record.calls, [])

    def test_show_lists_what_this_machine_hosts(self):
        self.adopt(f"{PROJECT}:dev")
        code, out, _ = self.call("show")
        self.assertIn(f"{PROJECT}:dev at", out)
        self.assertIn("run `make dev-stop`", out)

    def test_production_flags_go_with_one_production_part_and_only_then(self):
        rule = "go with one production part"
        for argv in (("factory", "--take"), (f"{PROJECT}:dev", "--instance", "a"),
                     (f"{PROJECT}:production", "factory", f"{PROJECT}:dev", "--take")):
            with self.subTest(argv=argv):
                code, _, err = self.call("setup", *argv, "--dry-run")
                self.assertEqual(code, 1)
                self.assertIn(rule, err)
        for argv in (("factory",), ("factory", f"{PROJECT}:dev"), ()):
            with self.subTest(argv=argv):
                _, _, err = self.call("teardown" if not argv else "setup", *argv, "--dry-run")
                self.assertNotIn(rule, err)

    def test_a_part_must_be_spelled_as_one(self):
        code, _, err = self.call("setup", "app:prod", "--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("is not a part", err)

    def test_a_flow_step_takes_its_direction_and_parts_from_its_inputs(self):
        self.adopt(f"{PROJECT}:dev")
        self.host.loose = True
        with mock.patch.dict("os.environ", {"FACTORY_IN_DIRECTION": "teardown", "FACTORY_IN_PARTS": ""}):
            code, out, _ = self.call("step")
        self.assertEqual(code, 0)
        self.assertIn(("sh", "make dev-stop"), self.host.calls)
        with mock.patch.dict("os.environ", {"FACTORY_IN_DIRECTION": "sideways"}):
            code, _, err = self.call("step")
        self.assertEqual(code, 1)
        self.assertIn("setup or teardown", err)

    def test_the_block_runs_in_a_session_and_passes_the_sdlc_check(self):
        root = self.tmp / "flows"
        (root / ".factory" / "processes").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        (root / ".factory" / "processes" / "leave.json").write_text(
            '{"name": "Leave", "description": "x", "runs_in": ["session"], "triggers": [{"manual": true}], '
            '"steps": [{"id": "leave", "block": "factory:machine", "env": "production", '
            '"inputs": {"direction": "teardown"}}]}')
        from sfactory import sdlc

        cfg = config_mod.load(root, PROJECT)
        self.assertEqual(sdlc.load(cfg).blocks["factory:machine"].runs_in, ["session"])
        self.assertEqual(sdlc.check(cfg).errors, [])

    def test_nothing_hosted_is_nothing_to_tear_down(self):
        code, out, _ = self.call("teardown")
        self.assertEqual(code, 0)
        self.assertIn("name the parts", out)


class AgainstARealCompose(MachineTest):
    """A throwaway Compose project with a Postgres, through setup, teardown (with its dump) and setup again: the kinds
    against the real Docker. Skipped where Docker is not running (CI's unit job)."""

    @classmethod
    def setUpClass(cls):
        if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode:
            raise unittest.SkipTest("Docker is not running here")
        if subprocess.run(["docker", "image", "inspect", "postgres:16-alpine"], capture_output=True).returncode:
            raise unittest.SkipTest("postgres:16-alpine is not pulled here (docker pull postgres:16-alpine)")

    def test_setup_teardown_and_setup_again(self):
        from sfactory.machine.core import Host

        project = f"factory-machine-test-{self.tmp.name.lower().replace('_', '')}"[:60]
        (self.checkout / "infra").mkdir()
        (self.checkout / "infra" / "compose.yml").write_text(
            "services:\n  db:\n    image: postgres:16-alpine\n    environment:\n      POSTGRES_PASSWORD: x\n"
            "    healthcheck:\n      test: [\"CMD-SHELL\", \"pg_isready -U postgres\"]\n      interval: 2s\n"
            "      retries: 30\n    volumes: [data:/var/lib/postgresql/data]\nvolumes:\n  data: {}\n")
        (self.checkout / ".env.prod").write_text("")
        (self.checkout / ".git").mkdir()
        (self.checkout / ".factory.toml").write_text(
            f'[machine.dev]\ncheckout = "{self.checkout}"\nsecrets = [".env.prod"]\npieces = ["stack", "db"]\n'
            f'[machine.dev.stack]\nkind = "compose"\nfile = "infra/compose.yml"\nproject = "{project}"\n'
            '[machine.dev.db]\nkind = "postgres"\ncompose = "stack"\nservice = "db"\ndatabase = "postgres"\n')
        self.addCleanup(subprocess.run, ["docker", "compose", "-p", project, "-f",
                                         str(self.checkout / "infra" / "compose.yml"), "down", "--volumes"],
                        capture_output=True)
        host, part = Host(), f"{PROJECT}:dev"
        steps = lambda d: plan.build(d, part, host, plan.Options(), self.tmp / "backups")  # noqa: E731
        with contextlib.redirect_stdout(io.StringIO()):
            with mock.patch.object(plan, "_gh_login", lambda h: None):
                self.assertEqual(cli.execute([steps(SETUP)], SETUP, host), 0)
                self.assertEqual(cli.execute([steps(TEARDOWN)], TEARDOWN, host), 0)
        dumps = list((self.tmp / "backups").rglob("db-postgres-*.dump"))
        self.assertEqual(len(dumps), 1)
        self.assertGreater(dumps[0].stat().st_size, 0)
        ps = subprocess.run(["docker", "compose", "-p", project, "ps", "-q"], capture_output=True, text=True)
        self.assertEqual(ps.stdout.strip(), "")  # down
        vols = subprocess.run(["docker", "volume", "ls", "-q", "--filter", f"name={project}_data"],
                              capture_output=True, text=True)
        self.assertTrue(vols.stdout.strip())  # its data volume is kept
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(plan, "_gh_login", lambda h: None):
            self.assertEqual(cli.execute([steps(SETUP)], SETUP, host), 0)  # and it comes up again


if __name__ == "__main__":
    unittest.main()
