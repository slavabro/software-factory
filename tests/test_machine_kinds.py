"""The conformance suite every machine kind passes (docs/designs/machines.md §4): run for each entry of KINDS, with a
stand-in host, so a new framework is proven the same way as the first ones."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory.machine.core import SETUP, STAGES, TEARDOWN, Done, Host, MachineError, Part, Piece  # noqa: E402
from sfactory.machine.kinds import KINDS  # noqa: E402

STACK = Piece("stack", "compose", {"file": "c.yml", "project": "p", "env_file": ".env", "build": False, "wait_seconds": 600})
SAMPLES = {  # one valid configuration per kind; a new kind adds its own here
    "commands": {"kind": "commands", "install": ["make setup"], "start": ["make smoke"], "backup": ["make backup"],
                 "stop": ["make stop"], "remove": ["make uninstall"]},
    "compose": {"kind": "compose", "file": "c.yml", "project": "p", "env_file": ".env"},
    "postgres": {"kind": "postgres", "compose": "stack", "service": "db", "user": "app", "database": "app"},
    "host-service": {"kind": "host-service", "labels": ["com.example.app.*"]},
    "factory": {"kind": "factory", "role": "control-plane"},
}
BEFORE = {"stack": STACK}


class StandIn(Host):
    """Records every command and file change; answers like a machine where everything is installed."""

    def __init__(self, home: Path, platform: str = "darwin"):
        self.home, self.platform, self.calls = home, platform, []
        self.loose = False  # while False, any action fails the test: building steps must only read

    def _act(self, what):
        if not self.loose:
            raise AssertionError(f"acted while building steps: {what}")
        self.calls.append(what)

    def run(self, argv, cwd=None, env=None, stdout=None):
        self._act(("run", tuple(argv)))
        return Done(0, "")

    def sh(self, command, cwd=None, env=None):
        self._act(("sh", command))
        return Done(0)

    def copy(self, src, dst):
        self._act(("copy", src.name))

    def remove(self, path):
        self._act(("remove", path))

    def mkdir(self, path):
        self._act(("mkdir", path))

    def which(self, tool):
        return True

    def ok(self, command):
        return True

    def exists(self, path):
        return False


class KindConformance(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        agents = self.tmp / "Library" / "LaunchAgents"
        agents.mkdir(parents=True)
        (agents / "com.example.app.deployer.plist").write_text("x")
        (agents / "com.other.thing.plist").write_text("x")
        self.part = Part("o/r:production", self.tmp / "checkout", self.tmp / "backups", "m1", [STACK])

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_every_kind_has_a_sample(self):
        self.assertEqual(sorted(SAMPLES), sorted(KINDS))

    def test_a_setting_it_does_not_know_is_refused_and_the_known_ones_named(self):
        for name, kind in KINDS.items():
            with self.subTest(kind=name), self.assertRaises(MachineError) as caught:
                kind.parse({**SAMPLES[name], "nonsense": 1}, "here", BEFORE)
            self.assertIn("nonsense", str(caught.exception))
            self.assertIn("known:", str(caught.exception))

    def test_steps_use_only_their_directions_stages_and_building_them_acts_on_nothing(self):
        for name, kind in KINDS.items():
            piece = Piece("x", name, kind.parse(SAMPLES[name], "here", BEFORE))
            for direction in (SETUP, TEARDOWN):
                with self.subTest(kind=name, direction=direction):
                    host = StandIn(self.tmp)
                    for step in kind.steps(piece, direction, self.part, host):  # a dry run is exactly this
                        self.assertIn(step.stage, STAGES[direction])
                        self.assertTrue(step.says.strip())
                    self.assertEqual(host.calls, [])

    def test_in_teardown_nothing_stops_or_removes_before_the_backup(self):
        order = STAGES[TEARDOWN]
        for name, kind in KINDS.items():
            piece = Piece("x", name, kind.parse(SAMPLES[name], "here", BEFORE))
            stages = [s.stage for s in kind.steps(piece, TEARDOWN, self.part, StandIn(self.tmp))]
            with self.subTest(kind=name):
                self.assertEqual(stages, sorted(stages, key=order.index))

    def test_teardown_never_deletes_a_volume_a_checkout_or_a_backup(self):
        for name, kind in KINDS.items():
            if name == "factory":
                continue  # the engine's uninstall backs up first and is tested with the engine (test_engine_install)
            piece = Piece("x", name, kind.parse(SAMPLES[name], "here", BEFORE))
            host = StandIn(self.tmp)
            steps = kind.steps(piece, TEARDOWN, self.part, host)
            host.loose = True
            for step in steps:
                step.run(host)
            with self.subTest(kind=name):
                for call in host.calls:
                    if call[0] == "run":
                        self.assertNotIn("--volumes", call[1])
                        self.assertNotIn("-v", call[1])
                        self.assertNotIn("rm", call[1][:1])
                    if call[0] == "remove":
                        self.assertFalse(str(call[1]).startswith((str(self.part.checkout), str(self.part.backups))))


class KindBehaviour(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.part = Part("o/r:production", self.tmp / "checkout", self.tmp / "backups", "m1", [STACK])

    def run_all(self, piece, direction, host):
        steps = KINDS[piece.kind].steps(piece, direction, self.part, host)
        host.loose = True
        for s in steps:
            s.run(host)
        return steps

    def test_compose_comes_up_waiting_and_goes_down_keeping_volumes(self):
        host = StandIn(self.tmp)
        self.run_all(STACK, SETUP, host)
        self.run_all(STACK, TEARDOWN, host)
        cmds = [c[1] for c in host.calls if c[0] == "run" and "compose" in c[1] and "version" not in c[1]]
        self.assertEqual(cmds[0][-5:], ("up", "-d", "--wait", "--wait-timeout", "600"))
        self.assertIn(str(self.tmp / "checkout" / "c.yml"), cmds[0])
        self.assertIn(str(self.tmp / "checkout" / ".env"), cmds[0])
        self.assertEqual(cmds[1][-2:], ("down", "--remove-orphans"))

    def test_compose_waits_a_bounded_time(self):
        with self.assertRaises(MachineError):
            KINDS["compose"].parse({**SAMPLES["compose"], "wait_seconds": 0}, "here", {})
        got = KINDS["compose"].parse({**SAMPLES["compose"], "wait_seconds": 120}, "here", {})
        self.assertEqual(got["wait_seconds"], 120)
        for chosen in (5, 7200):  # how long is the person's: any whole number of seconds
            self.assertEqual(KINDS["compose"].parse({**SAMPLES["compose"], "wait_seconds": chosen}, "here", {})
                             ["wait_seconds"], chosen)

    def test_postgres_must_live_in_a_compose_piece_listed_before_it(self):
        with self.assertRaises(MachineError):
            KINDS["postgres"].parse(SAMPLES["postgres"], "here", {})

    def test_postgres_dumps_inside_its_service_and_starts_none_on_setup(self):
        piece = Piece("db", "postgres", KINDS["postgres"].parse(SAMPLES["postgres"], "here", BEFORE))
        self.assertEqual(KINDS["postgres"].steps(piece, SETUP, self.part, StandIn(self.tmp)), [])
        host = StandIn(self.tmp)
        self.run_all(piece, TEARDOWN, host)
        dump = [c[1] for c in host.calls if c[0] == "run" and "pg_dump" in c[1]][0]
        self.assertEqual(dump[-8:], ("exec", "-T", "db", "pg_dump", "-Fc", "-U", "app", "app"))

    def test_host_services_match_their_labels_only_and_their_files_are_kept_first(self):
        agents = self.tmp / "Library" / "LaunchAgents"
        agents.mkdir(parents=True)
        for name in ("com.example.app.deployer", "com.example.app.watchdog", "com.other.thing"):
            (agents / f"{name}.plist").write_text("x")
        piece = Piece("host", "host-service", {"labels": ["com.example.app.*"]})
        host = StandIn(self.tmp)
        steps = self.run_all(piece, TEARDOWN, host)
        self.assertEqual([s.stage for s in steps], ["backup", "remove"])
        removed = sorted(c[1].name for c in host.calls if c[0] == "remove")
        self.assertEqual(removed, ["com.example.app.deployer.plist", "com.example.app.watchdog.plist"])

    def test_host_services_on_linux_are_systemd_user_units(self):
        units = self.tmp / ".config" / "systemd" / "user"
        units.mkdir(parents=True)
        (units / "app-deployer.timer").write_text("x")
        (units / "app-deployer.service").write_text("x")
        piece = Piece("host", "host-service", {"labels": ["app-*"]})
        host = StandIn(self.tmp, platform="linux")
        self.run_all(piece, TEARDOWN, host)
        self.assertIn(("run", ("systemctl", "--user", "disable", "--now", "app-deployer.timer")), host.calls)
        self.assertIn(("run", ("systemctl", "--user", "daemon-reload")), host.calls)

    def test_commands_run_in_the_checkout_by_stage(self):
        piece = Piece("own", "commands", KINDS["commands"].parse(SAMPLES["commands"], "here", BEFORE))
        steps = KINDS["commands"].steps(piece, TEARDOWN, self.part, StandIn(self.tmp))
        self.assertEqual([(s.stage, s.says.split("`")[1]) for s in steps],
                         [("backup", "make backup"), ("stop", "make stop"), ("remove", "make uninstall")])

    def test_commands_with_none_at_all_are_refused(self):
        with self.assertRaises(MachineError):
            KINDS["commands"].parse({"kind": "commands"}, "here", {})

    def test_joining_needs_its_address_id_and_code(self):
        piece = Piece("factory", "factory", KINDS["factory"].parse({"role": "member", "url": "https://cp"}, "f", {}))
        with self.assertRaises(MachineError) as caught:
            KINDS["factory"].steps(piece, SETUP, self.part, StandIn(self.tmp))
        self.assertIn("--code", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
