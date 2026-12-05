"""The fleet's registry: machines and their roles (engine/registry.py, docs/designs/fleet.md)."""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from engine import cli, ops, registry
from engine.settings import EngineSettings


class RegistryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = EngineSettings(state=Path(tmp.name), machine="home-mbp", time_zone="UTC")

    def add(self, machine_id: str, roles: list[str]) -> None:
        with registry._db(self.settings) as con:  # joining is phase 4's; here a second machine is put in directly
            con.execute("INSERT INTO machines (id, label, roles, joined_at) VALUES (?, ?, ?, '2026-12-05')",
                        (machine_id, machine_id, registry.json.dumps(roles)))

    def test_a_fleet_of_one_is_the_control_plane_itself(self):
        [me] = ops.fleet(self.settings)
        self.assertEqual((me.id, me.label, me.roles), ("home-mbp", "home-mbp", ("control-plane", "agents")))
        self.assertEqual(ops.here(self.settings), me)
        self.assertEqual(len(ops.fleet(self.settings)), 1)  # read again: registered once

    def test_label_and_roles_are_the_only_choices_and_each_is_logged(self):
        change = ops.fleet_set(self.settings, "home-mbp", label="Home MacBook Pro", roles=["agents", "control-plane"])
        self.assertEqual(change.after, {"label": "Home MacBook Pro", "roles": ["control-plane", "agents"]})
        self.assertEqual([(c.action, c.target) for c in ops.read_actions(self.settings)], [("fleet-set", "home-mbp")])
        for kwargs, words in (({"roles": ["agents"]}, "control plane"), ({"roles": ["boss"]}, "unknown role"),
                              ({"label": " "}, "1 to 60"), ({"label": "x" * 61}, "1 to 60")):
            with self.assertRaises(ops.OpError) as caught:
                ops.fleet_set(self.settings, "home-mbp", **kwargs)
            self.assertIn(words, str(caught.exception))
        with self.assertRaises(ops.OpError):
            ops.fleet_set(self.settings, "nowhere", label="x")

    def test_exactly_one_machine_is_the_control_plane(self):
        ops.fleet(self.settings)
        self.add("minipc", ["ci"])
        ops.fleet_set(self.settings, "minipc", roles=["control-plane", "ci"])
        roles = {m.id: m.roles for m in ops.fleet(self.settings)}
        self.assertEqual(roles, {"minipc": ("control-plane", "ci"), "home-mbp": ("agents",)})
        self.assertEqual([m.id for m in ops.fleet(self.settings)], ["minipc", "home-mbp"])  # the control plane first

    def test_the_cli_lists_each_machine_with_what_its_roles_mean(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.cmd_fleet(self.settings, cli.parser().parse_args(["fleet"]))
            cli.cmd_fleet(self.settings, cli.parser().parse_args(["fleet", "set", "home-mbp", "--label", "Home Mac"]))
        text = out.getvalue()
        self.assertIn("home-mbp  [home-mbp]  (this machine)", text)
        self.assertIn("control-plane: runs the schedules, the Desk and the API", text)
        self.assertIn("home-mbp: label 'home-mbp' → 'Home Mac'", text)


if __name__ == "__main__":
    unittest.main()
